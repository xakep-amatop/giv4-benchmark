#!/usr/bin/env python3
"""Local-only read benchmark; never connects through SSH or reconfigures a device."""
import argparse
import csv
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time


def stamp():
    return {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'monotonic_ns': time.monotonic_ns()}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def read(path):
    try:
        return Path(path).read_text(errors='replace').strip()
    except OSError as exc:
        return 'UNAVAILABLE: ' + str(exc)


def cpus(value):
    result = set()
    for part in value.split(','):
        if re.fullmatch(r'\d+-\d+', part):
            lo, hi = map(int, part.split('-'))
            if hi < lo:
                raise ValueError('Descending CPU range')
            result.update(range(lo, hi + 1))
        elif part.isdigit():
            result.add(int(part))
        else:
            raise ValueError('Invalid CPU list: ' + value)
    return result


def verify_mode(mode, hypervisor_type, capabilities, xl_info, xl_returncode):
    """Validate boot intent; a guest cannot independently establish host mode."""
    evidence = {'requested': mode, 'hypervisor_type': hypervisor_type,
                'xen_capabilities': capabilities, 'xen_cmdline_value': None,
                'role': None, 'host_mode_verified': False,
                'note': 'Command-line intent is not activation proof. Check boot GIC/ITS logs, mapping success and counter deltas.'}
    if mode == 'baremetal':
        if hypervisor_type == 'xen':
            raise ValueError('baremetal mode requested while running on Xen')
        evidence['role'] = 'non-xen'
        return evidence
    if hypervisor_type != 'xen':
        raise ValueError('ON/OFF modes require /sys/hypervisor/type=xen')
    if capabilities.startswith('UNAVAILABLE:'):
        raise ValueError('Cannot identify Dom0/DomU: /proc/xen/capabilities is unavailable; check the xenfs mount')
    if 'control_d' not in capabilities.split():
        evidence['role'] = 'domu'
        evidence['note'] += ' DomU mode is an UNVERIFIED label: pair this run with matching Dom0 mode-evidence.json, boot ID, domain list and observer timestamps.'
        return evidence
    evidence['role'] = 'dom0'
    if xl_returncode != 0:
        raise ValueError('Dom0 ON/OFF mode requires successful xl info; run with appropriate privileges and working Xen tools')
    lines = re.findall(r'^xen_commandline[ \t]*:[ \t]*(.*)$', xl_info, re.M)
    if len(lines) != 1:
        raise ValueError('xl info must contain exactly one xen_commandline field')
    tokens = [token for token in lines[0].split() if token == 'gicv4_direct_lpi' or token.startswith('gicv4_direct_lpi=')]
    if mode == 'baseline':
        if tokens:
            raise ValueError('--mode baseline requires no gicv4_direct_lpi option')
        evidence['baseline_declared'] = True
        evidence['note'] = (
            'Operator-declared Xen baseline without the GICv4 series. '
            'Dom0 and absence of the option verified; build identity not verified. '
            'Record the source commit and loaded Xen image identity.')
        return evidence
    if len(tokens) != 1 or tokens[0] not in ('gicv4_direct_lpi=0', 'gicv4_direct_lpi=1'):
        raise ValueError('Dom0 needs exactly one explicit gicv4_direct_lpi=0 or =1 in the Xen command line; missing, duplicate or malformed values are invalid')
    value = tokens[0].rsplit('=', 1)[1]
    if mode != ('on' if value == '1' else 'off'):
        raise ValueError('Requested --mode disagrees with xl info Xen command line')
    evidence.update(xen_cmdline_value=value, host_mode_verified=True)
    return evidence


def record_mode_evidence(directory, mode):
    facts_dir = directory / 'facts'
    xl_returncode = json.loads((facts_dir / 'xl-info.command.json').read_text())['returncode']
    evidence = verify_mode(mode, read(facts_dir / 'type'), read(facts_dir / 'capabilities'),
                           (facts_dir / 'xl-info.stdout').read_text(), xl_returncode)
    write_json(directory / 'mode-evidence.json', evidence)
    if evidence['role'] == 'domu':
        print('WARNING: DomU cannot verify host ON/OFF mode. Pair this run with matching Dom0 evidence.', file=sys.stderr)
    return evidence


def run(argv, directory, name, timeout=30, required=False):
    before = stamp()
    rc = 127
    with (directory / (name + '.stdout')).open('w') as out, (directory / (name + '.stderr')).open('w') as err:
        try:
            # New process group allows timeout/interrupt cleanup of fio worker children too.
            proc = subprocess.Popen(argv, stdout=out, stderr=err, start_new_session=True)
            try:
                rc = proc.wait(timeout=timeout)
            except BaseException as exc:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=5)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
                rc = 124
                err.write('TIMEOUT\n')
        except FileNotFoundError as exc:
            err.write(str(exc) + '\n')
    write_json(directory / (name + '.command.json'), {'argv': argv, 'before': before,
               'after': stamp(), 'returncode': rc})
    if required and rc:
        raise RuntimeError(f'{name} failed ({rc}); see {directory}')
    return (directory / (name + '.stdout')).read_text()


def irq_state():
    result = {}
    for p in sorted(Path('/proc/irq').glob('[0-9]*')):
        result[p.name] = {k: read(p / k) for k in ('smp_affinity_list', 'effective_affinity_list')}
    return result


def counter_snapshot(directory, iface=None):
    directory.mkdir()
    write_json(directory / 'start.json', stamp())
    for name in ('interrupts', 'softirqs', 'stat', 'diskstats', 'net/dev', 'net/softnet_stat'):
        (directory / name.replace('/', '-')).write_text(read('/proc/' + name) + '\n')
    write_json(directory / 'irq-affinity.json', irq_state())
    if iface:
        run(['ethtool', '-S', iface], directory, 'ethtool-stats')
    # No debug-key output into the console ring during timing. No global resets.
    if shutil.which('xenperf'):
        run(['xenperf', '-f'], directory, 'xenperf')
    write_json(directory / 'end.json', stamp())


def pci_device(path):
    p = Path(path).resolve()
    for candidate in [p] + list(p.parents):
        if re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', candidate.name):
            return candidate
    return None


def device_snapshot(directory, device):
    if device is None:
        return
    write_json(directory / 'pci-device.json', {'path': str(device), 'bdf': device.name,
        'driver': str((device / 'driver').resolve()),
        'iommu_group': str((device / 'iommu_group').resolve())})
    for attr in ('vendor', 'device', 'numa_node', 'local_cpulist', 'current_link_speed', 'current_link_width'):
        (directory / ('pci-' + attr)).write_text(read(device / attr) + '\n')
    write_json(directory / 'pci-msi-irqs.json', {p.name: read(p) for p in (device / 'msi_irqs').glob('*')})


def nvme_queue_state(sys_root=Path('/sys')):
    """Record queue limits without assuming fio iodepth is the device queue depth."""
    result = {'module_parameters': {}, 'controllers': {}, 'namespaces': {}}
    for module in ('nvme', 'nvme_core'):
        for attr in (sys_root / 'module' / module / 'parameters').glob('*'):
            if attr.is_file():
                result['module_parameters'][module + '.' + attr.name] = read(attr)
    # Always expose unavailable requested I/O depth explicitly, including PV guests.
    result['module_parameters'].setdefault('nvme.io_queue_depth', 'UNAVAILABLE: no NVMe parameter')
    for ctrl in (sys_root / 'class/nvme').glob('nvme*'):
        if re.fullmatch(r'nvme\d+', ctrl.name):
            result['controllers'][ctrl.name] = {name: read(ctrl / name)
                for name in ('serial', 'model', 'transport', 'address', 'state', 'queue_count', 'sqsize')}
    for block in (sys_root / 'class/block').glob('nvme*n*'):
        if not re.fullmatch(r'nvme\d+n\d+', block.name):
            continue
        result['namespaces'][block.name] = {'queue_limits': {name: read(block / 'queue' / name)
            for name in ('nr_requests', 'scheduler', 'nomerges', 'max_sectors_kb', 'max_hw_sectors_kb',
                         'max_segments', 'logical_block_size', 'physical_block_size')},
            'hardware_contexts': {ctx.name: {name: read(ctx / name)
                for name in ('cpu_list', 'nr_tags', 'nr_reserved_tags')}
                for ctx in (block / 'mq').glob('[0-9]*')}}
    return result


def facts(directory, args):
    directory.mkdir()
    commands = [(['uname', '-a'], 'uname'), (['lscpu', '-e'], 'lscpu'),
        (['lspci', '-Dnnvv'], 'lspci'), (['lsblk', '-b', '-O', '-J'], 'lsblk'),
        (['findmnt', '-J'], 'findmnt'), (['ip', '-details', '-statistics', 'link'], 'ip-link'),
        (['ip', 'route', 'show', 'table', 'all'], 'ip-route'), (['fio', '--version'], 'fio-version'),
        (['iperf3', '--version'], 'iperf-version'), (['dmesg'], 'dmesg'),
        (['xl', 'info'], 'xl-info'), (['xl', 'list', '-l'], 'xl-list'),
        (['xl', 'vcpu-list'], 'xl-vcpu-list'), (['xl', 'cpupool-list', '-c'], 'xl-cpupool-list'),
        (['xl', 'sched-credit2'], 'xl-credit2'),
        (['xl', 'sched-rtds', '-d', '0', '-v', 'all'], 'xl-rtds-dom0'),
        (['xl', 'sched-rtds', '-v', 'all'], 'xl-rtds-all-vcpus'),
        (['xl', 'dmesg'], 'xl-dmesg'), (['pgrep', '-a', 'irqbalance'], 'irqbalance')]
    for argv, name in commands:
        run(argv, directory, name)
    for path in ('/proc/cmdline', '/proc/version', '/etc/os-release', '/sys/hypervisor/uuid',
                 '/sys/hypervisor/type', '/proc/xen/capabilities', '/proc/sys/kernel/random/boot_id'):
        (directory / Path(path).name).write_text(read(path) + '\n')
    write_json(directory / 'nvme-queue-state.json', nvme_queue_state())
    if args.command == 'network':
        for flag in ('-i', '-l', '-c', '-k', '-g', '-x', '-S'):
            run(['ethtool', flag, args.interface], directory, 'ethtool-' + flag[1:])
        net = Path('/sys/class/net') / args.interface
        device_snapshot(directory, pci_device(net / 'device'))
        queue = {}
        for p in (net / 'queues').glob('*/*'):
            if p.name in ('rps_cpus', 'rps_flow_cnt', 'xps_cpus', 'xps_rxqs'):
                queue[str(p)] = read(p)
        write_json(directory / 'network-queue-affinity.json', queue)
    elif args.command == 'fio':
        target = args.target.resolve()
        block = Path('/sys/class/block') / target.name
        device_snapshot(directory, pci_device(block / 'device') if block.exists() else None)
        if block.exists():
            for attr in ('stat', 'size', 'queue/scheduler', 'queue/nr_requests', 'queue/read_ahead_kb'):
                (directory / ('block-' + attr.replace('/', '-'))).write_text(read(block / attr) + '\n')
            ctrl = re.match(r'(nvme\d+)n\d+', target.name)
            if ctrl:
                for argv, name in [(['nvme', 'id-ctrl', '/dev/' + ctrl[1], '-H'], 'nvme-id'),
                    (['nvme', 'get-feature', '/dev/' + ctrl[1], '-f', '8', '-H'], 'nvme-coalescing')]:
                    run(argv, directory, name)


def fio_argv(args, case, directory, duration, warmup=False):
    bs, depth, jobs = case

    targets = [args.target.resolve()]

    extra = os.environ.get('NVME_EXTRA_TARGETS', '').strip()
    if extra:
        targets += [
            Path(item.strip()).resolve(strict=True)
            for item in extra.split(',')
            if item.strip()
        ]

    if len({str(target) for target in targets}) != len(targets):
        raise ValueError('Duplicate fio target in NVME_EXTRA_TARGETS')

    # Primary target is already checked by run-nvme.py.
    # Do the same prepared-file sanity check for extra targets.
    for target in targets[1:]:
        if not target.is_file():
            raise ValueError(
                f'Extra fio target must be a prepared regular file: {target}'
            )

        marker = Path(str(target) + '.initialized.json')
        if not marker.exists():
            raise ValueError(
                f'Extra fio target has no initialization marker: {target}'
            )

        info = json.loads(marker.read_text())
        st = target.stat()

        if (info['size'], info['inode'], info['mtime_ns']) != \
           (st.st_size, st.st_ino, st.st_mtime_ns):
            raise ValueError(
                f'Extra fio target changed after initialization: {target}'
            )

    argv = [
        'fio',
        '--readonly',
        '--output-format=json+',
        '--output=' + str(
            directory / ('warmup.json' if warmup else 'fio.json')
        ),
    ]

    common = [
        '--rw=randread',
        '--direct=1',
        '--ioengine=libaio',
        '--thread=1',
        '--group_reporting=1',
        '--time_based=1',
        '--runtime=' + str(duration),
        '--ramp_time=0',
        '--allow_file_create=0',
        '--size=' + args.size,
        '--bs=' + bs,
        '--iodepth=' + str(depth),
        '--numjobs=' + str(jobs),
        '--randrepeat=1',
        '--randseed=' + str(args.seed),
        '--norandommap=1',
        '--cpus_allowed=' + args.cpus,
        '--cpus_allowed_policy=shared',
        '--lat_percentiles=1',
        '--clat_percentiles=1',
        '--percentile_list=50:90:95:99:99.9:99.99',
    ]

    if not warmup:
        common += [
            '--write_hist_log=' + str(directory / 'hist'),
            '--log_hist_msec=1000',
            '--write_iops_log=' + str(directory / 'iops'),
            '--write_bw_log=' + str(directory / 'bw'),
            '--log_avg_msec=1000',
        ]

    for number, target in enumerate(targets, 1):
        argv += [
            f'--name=read{number}',
            '--filename=' + str(target),
        ] + common

    return argv


def network_argv(args, case, directory, duration, warmup=False):
    protocol, direction, streams = case
    argv = ['taskset', '-c', args.cpus, 'iperf3', '-c', args.peer, '-B', args.source_ip,
        '-p', str(args.port), '-P', str(streams), '-t', str(duration), '-O', '0', '-J',
        '--get-server-output']
    if direction == 'rx':
        argv.append('-R')
    if protocol == 'udp':
        argv += ['-u', '-l', str(args.udp_bytes), '-b', args.udp_rate]
    return argv


def validate(args):
    allowed = os.sched_getaffinity(0)
    if not cpus(args.cpus) <= allowed:
        raise ValueError(f'Requested vCPUs not available; allowed={sorted(allowed)}')
    if args.hog_cpus and (not cpus(args.hog_cpus) <= allowed or cpus(args.hog_cpus) & cpus(args.cpus)):
        raise ValueError('Hog vCPUs must be available and separate from workload vCPUs')
    for tool in (['fio'] if args.command == 'fio' else ['iperf3', 'taskset', 'ip', 'ethtool']):
        if not shutil.which(tool):
            raise ValueError('Required tool missing: ' + tool)
    if args.command == 'fio':
        mode = args.target.stat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISBLK(mode)):
            raise ValueError('fio target must be an existing regular file or block device')
        if stat.S_ISREG(mode):
            marker = Path(str(args.target) + '.initialized.json')
            if not marker.exists():
                raise ValueError('Use prepare-read-file.py first; sparse/unwritten files are invalid I/O targets')
            info = json.loads(marker.read_text())
            st = args.target.stat()
            if (info['size'], info['inode'], info['mtime_ns']) != (st.st_size, st.st_ino, st.st_mtime_ns):
                raise ValueError('Prepared file changed after initialization')
        if ':' in str(args.target) or '\n' in str(args.target):
            raise ValueError('fio target path must not contain colon/newline')
    else:
        ipaddress.ip_address(args.peer)
        ipaddress.ip_address(args.source_ip)
        if not (Path('/sys/class/net') / args.interface).exists():
            raise ValueError('Network interface does not exist')
        info = subprocess.check_output(['ethtool', '-i', args.interface], text=True)
        expected = 'ena' if args.path == 'ena' else 'vif'
        # Linux Xen netfront advertises 'vif' on some versions and 'xen-netfront' on others.
        driver = re.search(r'^driver:\s*(\S+)', info, re.M)
        accepted = {'ena'} if expected == 'ena' else {'vif', 'xen-netfront'}
        if not driver or driver[1] not in accepted:
            raise ValueError(f'{args.path} path requires {accepted}; actual: {info}')
        route = json.loads(subprocess.check_output(['ip', '-j', 'route', 'get', args.peer, 'from', args.source_ip], text=True))
        if not route or route[0].get('dev') != args.interface or route[0].get('type') == 'local':
            raise ValueError('Peer route must use the selected interface and leave this domain')
        if args.udp and (not args.udp_rate or not re.fullmatch(r'[1-9][0-9]*(?:\.[0-9]+)?[KMG]?', args.udp_rate)):
            raise ValueError('UDP requires an explicit positive --udp-rate, e.g. 100M')


def summaries(directory, args, case):
    if args.command == 'fio':
        data = json.loads((directory / 'fio.json').read_text())
        if not data.get('jobs') or any(j.get('error', 0) for j in data['jobs']):
            raise RuntimeError('fio has missing jobs or nonzero job errors')
        jobs = data['jobs']
        # group_reporting gives one merged group. Retain every group if tool behavior differs.
        result = []
        for job in jobs:
            metric = job['read']
            if not metric.get('total_ios'):
                raise RuntimeError('fio completed no reads')
            if job.get('write', {}).get('io_bytes', 0):
                raise RuntimeError('Unexpected fio write I/O')
            clat = metric.get('clat_ns', {})
            result.append({'iops': metric.get('iops'), 'bw_bytes': metric.get('bw_bytes'),
                'total_ios': metric.get('total_ios'), 'runtime_ms': metric.get('runtime'),
                'clat_mean_ns': clat.get('mean'), 'clat_percentiles_ns': clat.get('percentile'),
                'usr_cpu': job.get('usr_cpu'), 'sys_cpu': job.get('sys_cpu'),
                'p99_99_tail_ios_est': metric.get('total_ios', 0) * 0.0001})
        write_json(directory / 'summary.json', result)
    else:
        data = json.loads((directory / 'workload.stdout').read_text())
        if data.get('error') or not data.get('end'):
            raise RuntimeError('iperf reported an error/missing results')
        write_json(directory / 'summary.json', data['end'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for kind in ('fio', 'network'):
        p = sub.add_parser(kind)
        p.add_argument('--label', required=True)
        p.add_argument('--mode', choices=('baremetal', 'off', 'on', 'baseline'), required=True)
        p.add_argument('--cpus', required=True, help='Linux vCPU IDs, not Xen pCPU IDs')
        p.add_argument('--hog-cpus', default='', help='Optional separate Linux vCPUs to busy-loop')
        p.add_argument('--output-parent', type=Path, default=Path('bench-runs'))
        p.add_argument('--repeats', type=int, default=5)
        p.add_argument('--runtime', type=int, default=90)
        p.add_argument('--warmup', type=int, default=15)
        p.add_argument('--seed', type=int, default=271828)
        p.add_argument('--start-at', type=float, help='Optional common Unix UTC start time for multi-domain coordination')
        p.add_argument('--dry-run', action='store_true', help='Print plan only; no host queries or writes')
        if kind == 'fio':
            p.add_argument('--target', type=Path, required=True)
            p.add_argument('--size', default='4G')
        else:
            p.add_argument('--interface', required=True)
            p.add_argument('--path', choices=('ena', 'netfront'), default='ena')
            p.add_argument('--peer', required=True, help='External peer IP with manually started iperf3 server')
            p.add_argument('--source-ip', required=True)
            p.add_argument('--port', type=int, default=5201)
            p.add_argument('--udp', action='store_true')
            p.add_argument('--udp-rate', help='Explicit offered rate per stream; UDP uses one stream')
            p.add_argument('--udp-bytes', type=int, default=128)
    args = parser.parse_args()
    if args.repeats < 1 or args.runtime < 1 or args.warmup < 0:
        parser.error('repeats/runtime must be positive; warmup nonnegative')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', args.label):
        parser.error('label must contain only letters, digits, dot, dash or underscore')
    cases = [('4k', 1, 1), ('16k', 1, 1), ('4k', 4, 1), ('4k', 1, 4)] if args.command == 'fio' else [
        ('tcp', 'rx', 1), ('tcp', 'tx', 1), ('tcp', 'rx', 4), ('tcp', 'tx', 4)]
    if args.command == 'network' and args.udp:
        cases += [('udp', 'rx', 1), ('udp', 'tx', 1)]
    plan = []
    rng = random.Random(args.seed)
    for repeat in range(1, args.repeats + 1):
        ordered = cases.copy()
        rng.shuffle(ordered)
        plan.extend({'repeat': repeat, 'case': c} for c in ordered)
    if args.dry_run:
        print(json.dumps({'args': vars(args), 'plan': plan}, default=str, indent=2))
        return
    validate(args)
    args.output_parent.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%dT%H%M%SZ-', time.gmtime()) + args.label + '-', dir=args.output_parent)).resolve()
    print('Output:', directory, flush=True)
    write_json(directory / 'run.json', {'args': {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
        'host': socket.gethostname(), 'boot_id': read('/proc/sys/kernel/random/boot_id'), 'start': stamp(), 'plan': plan,
        'counter_window': 'Includes workload invocation and snapshot overhead; warmup excluded. Host counters include unrelated domains/devices.'})
    shutil.copy2(__file__, directory / Path(__file__).name)
    facts(directory / 'facts', args)
    record_mode_evidence(directory, args.mode)
    hogs = []
    try:
        if args.start_at:
            if time.time() > args.start_at:
                raise ValueError('--start-at already passed; choose a later common time')
            while time.time() < args.start_at:
                time.sleep(max(0, min(0.2, args.start_at - time.time())))
        for cpu in sorted(cpus(args.hog_cpus)) if args.hog_cpus else []:
            code = f'import os; os.sched_setaffinity(0, {{{cpu}}})\nwhile True: pass'
            hogs.append(subprocess.Popen([sys.executable, '-c', code], start_new_session=True))
        for index, item in enumerate(plan):
            case = item['case']
            case_dir = directory / (f'{index + 1:03d}-r{item["repeat"]}-' + '-'.join(map(str, case)))
            case_dir.mkdir()
            build = fio_argv if args.command == 'fio' else network_argv
            print(case_dir.name, flush=True)
            if args.warmup:
                run(build(args, case, case_dir, args.warmup, True), case_dir, 'warmup', args.warmup + 60, True)
                if args.command == 'network':
                    # A fresh connection follows a completed warmup; peer server must stay running.
                    warm = json.loads((case_dir / 'warmup.stdout').read_text())
                    if warm.get('error'):
                        raise RuntimeError('iperf warmup failed: ' + warm['error'])
            counter_snapshot(case_dir / 'before', getattr(args, 'interface', None))
            run(build(args, case, case_dir, args.runtime), case_dir, 'workload', args.runtime + 60, True)
            counter_snapshot(case_dir / 'after', getattr(args, 'interface', None))
            summaries(case_dir, args, case)
        write_json(directory / 'complete.json', {'finished': stamp(), 'boot_id': read('/proc/sys/kernel/random/boot_id')})
    finally:
        for proc in hogs:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=5)
            except ProcessLookupError:
                pass
        # A manifest also exists on failed runs; complete.json distinguishes success.
        rows = []
        for path in sorted(directory.rglob('*')):
            if path.is_file() and path.name != 'SHA256SUMS':
                rows.append(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + str(path.relative_to(directory)))
        (directory / 'SHA256SUMS').write_text('\n'.join(rows) + '\n')
    print('Complete:', directory)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        print('ERROR:', exc, file=sys.stderr)
        sys.exit(1)
