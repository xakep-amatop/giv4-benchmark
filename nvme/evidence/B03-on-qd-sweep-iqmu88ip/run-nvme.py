#!/usr/bin/env python3
"""Read-only NVMe experiment. Run manually on AWS; never uses SSH or changes affinity."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


base = module('nvme_base', 'base-runner.py')
preflight = module('nvme_preflight', 'nvme-preflight.py')


def case_value(value):
    match = re.fullmatch(r'(4k|16k|64k|128k):([1-9][0-9]*):([1-9][0-9]*)', value)
    if not match or int(match[2]) > 128 or int(match[3]) > 12:
        raise argparse.ArgumentTypeError('Case must be BS:QD:JOBS, e.g. 4k:4:1; QD<=128, jobs<=12')
    return match[1], int(match[2]), int(match[3])


def size_bytes(value):
    match = re.fullmatch(r'([1-9][0-9]*)([KMG]?)', value.upper())
    if not match:
        raise ValueError('Size must be positive bytes or K/M/G (binary units)')
    return int(match[1]) * 1024 ** ('KMG'.find(match[2]) + 1 if match[2] else 0)


def interrupt_rows(text):
    lines = text.splitlines()
    if not lines:
        return {}
    cpus = [int(x) for x in re.findall(r'CPU([0-9]+)', lines[0])]
    result = {}
    for line in lines[1:]:
        match = re.match(r'\s*([0-9]+):\s+(.*)', line)
        if not match:
            continue
        fields = match[2].split()
        if not cpus or len(fields) < len(cpus) or not all(x.isdigit() for x in fields[:len(cpus)]):
            continue
        result[match[1]] = {'counts': dict(zip(cpus, map(int, fields[:len(cpus)]))),
                            'label': ' '.join(fields[len(cpus):])}
    return result


def irq_evidence(before, after, identity, expected_cpus, before_affinity, after_affinity):
    """Count only this PCI function's NVMe data queues, checking actual delivery CPUs."""
    first, last = interrupt_rows(before), interrupt_rows(after)
    pattern = re.compile(r'\b' + re.escape(identity['controller']['name']) + r'q[1-9][0-9]*\b')
    evidence = {'data_irqs': {}, 'total_irqs': 0, 'errors': []}
    for irq in identity['pci']['msi_irqs']:
        a, b = first.get(irq), last.get(irq)
        if not ((a and pattern.search(a['label'])) or (b and pattern.search(b['label']))):
            continue
        if not a or not b or a['label'] != b['label'] or a['counts'].keys() != b['counts'].keys():
            evidence['errors'].append(f'IRQ {irq} identity/CPU layout changed during run')
            continue
        delta = {cpu: count - a['counts'][cpu] for cpu, count in b['counts'].items()}
        evidence['data_irqs'][irq] = {'label': b['label'], 'by_cpu': delta,
            'affinity_before': before_affinity.get(irq), 'affinity_after': after_affinity.get(irq)}
        if any(x < 0 for x in delta.values()):
            evidence['errors'].append(f'IRQ {irq} counter reset')
            continue
        evidence['total_irqs'] += sum(delta.values())
        if any(count and cpu not in expected_cpus for cpu, count in delta.items()):
            evidence['errors'].append(f'IRQ {irq} delivered outside declared --irq-cpus')
        if sum(delta.values()):
            for label, affinity in [('before', before_affinity), ('after', after_affinity)]:
                try:
                    effective = base.cpus(affinity[irq]['effective_affinity_list'])
                    if not effective or not effective <= expected_cpus:
                        raise ValueError('unexpected mask')
                except (KeyError, ValueError):
                    evidence['errors'].append(f'IRQ {irq} {label} effective affinity missing or outside declared mask')
    if not evidence['total_irqs']:
        evidence['errors'].append('No target NVMe data-queue IRQ progress; delivery path is unverified')
    return evidence


def fio_summary(data):
    if not data.get('jobs'):
        raise ValueError('fio returned no jobs')
    summaries = []
    for job in data['jobs']:
        reads = job.get('read', {})
        if job.get('error', 0) or not reads.get('total_ios'):
            raise ValueError('fio error or no completed reads')
        if any(job.get(direction, {}).get('total_ios', 0) or job.get(direction, {}).get('io_bytes', 0)
               for direction in ('write', 'trim')):
            raise ValueError('Unexpected write/trim I/O')
        summaries.append({key: reads.get(key) for key in ('iops', 'bw_bytes', 'total_ios', 'runtime',
                           'slat_ns', 'clat_ns', 'lat_ns')} | {
            'iodepth_level': job.get('iodepth_level'), 'iodepth_submit': job.get('iodepth_submit'),
            'iodepth_complete': job.get('iodepth_complete'),
            'usr_cpu': job.get('usr_cpu'), 'sys_cpu': job.get('sys_cpu'),
            'ctx': job.get('ctx'), 'p99_99_expected_upper_tail_samples': reads['total_ios'] * 0.0001})
    return {'groups': summaries, 'disk_util': data.get('disk_util'),
            'note': 'fio depth is userspace depth; clat includes completion reaping. Neither is hardware-only.'}


def check_idle_mode(xl_info, expected):
    lines = re.findall(r'^xen_commandline\s*:\s*(.*)$', xl_info, re.M)
    if len(lines) != 1:
        raise ValueError('Cannot verify Xen idle mode')
    values = [x.split('=', 1)[1] if '=' in x else '' for x in lines[0].split()
              if x == 'vwfi' or x.startswith('vwfi=')]
    if len(values) > 1 or (values and values[0] not in ('trap', 'native')):
        raise ValueError('Ambiguous/invalid Xen vwfi option')
    actual = values[0] if values else 'trap'
    if actual != expected:
        raise ValueError(f'Expected vwfi={expected}, actual {actual}')
    return actual


def identity_key(report):
    # requested_path may be a stable by-id symlink on the first call and its
    # resolved path later. Compare identity, never the spelling of that path.
    return {
        'target': {key: report['target'].get(key) for key in ('path', 'kind', 'major_minor',
                   'block_sysfs', 'inode', 'mtime_ns', 'stat_size')},
        'namespace': report['namespace']['name'],
        'controller': {key: report['controller'].get(key) for key in
                       ('name', 'serial_normalized', 'queue_count', 'sqsize')},
        'pci': {key: report['pci'].get(key) for key in ('bdf', 'driver', 'msi_irqs')},
        'queue': report['queue'], 'module_parameters': report['module_parameters']}


def save_manifest(directory):
    rows = []
    for path in sorted(directory.rglob('*')):
        if path.is_file() and path.name != 'SHA256SUMS':
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            rows.append(digest.hexdigest() + '  ' + str(path.relative_to(directory)))
    (directory / 'SHA256SUMS').write_text('\n'.join(rows) + '\n')


def stop_signal(signum, _frame):
    # Detached worker groups must still be stopped on terminal close or TERM.
    # Ignore repeat stop signals while the surrounding finally cleans up.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_IGN)
    raise InterruptedError(f'Received signal {signum}; stopping child processes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, type=Path)
    parser.add_argument('--expected-serial', required=True)
    parser.add_argument('--mode', required=True, choices=('on', 'off', 'baseline', 'baremetal'))
    parser.add_argument('--label', required=True)
    parser.add_argument('--block-id', required=True, help='Independent paired boot block, e.g. B01')
    parser.add_argument('--scenario', required=True, choices=('normal', 'native-wfi', 'stress', 'historical'))
    parser.add_argument('--cpus', required=True, help='fio Linux vCPU mask; does not set Xen pinning')
    parser.add_argument('--irq-cpus', required=True, help='Expected active NVMe data IRQ Linux vCPU mask')
    parser.add_argument('--hog-cpus', default='', help='Optional busy helper on separate Linux vCPUs')
    parser.add_argument('--observer-cpus', default='', help='Constrain this collector process to Linux vCPUs; fio sets its own mask')
    parser.add_argument('--case', action='append', type=case_value, dest='cases')
    parser.add_argument('--size', default='4G', help='Read range from offset zero; bytes or binary K/M/G')
    parser.add_argument('--runtime', type=int, default=180)
    parser.add_argument('--warmup', type=int, default=15)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--seed', type=int, default=271828)
    parser.add_argument('--output-parent', type=Path, default=Path('/dev/shm/nvme-runs'))
    parser.add_argument('--ebs-metadata', type=Path, help='Local JSON with volume provisioning/initialization; no AWS API calls')
    parser.add_argument('--vendor-stats', action='store_true', help='Try read-only nvme amzn stats before/after, outside fio')
    parser.add_argument('--dry-run', action='store_true', help='Print plan without host queries, I/O or writes')
    args = parser.parse_args()
    args.command = 'fio'
    if min(args.runtime, args.repeats) < 1 or args.warmup < 0:
        parser.error('runtime/repeats must be positive; warmup nonnegative')
    for value in (args.label, args.block_id):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', value):
            parser.error('label/block-id must contain only letters, digits, dot, underscore or dash')
    size = size_bytes(args.size)
    for mask in (args.cpus, args.irq_cpus):
        base.cpus(mask)
    if args.scenario in ('normal', 'native-wfi') and args.hog_cpus:
        parser.error('Busy helper belongs to a separate stress/historical scenario')
    args.size = str(size)  # Explicit bytes; do not depend on fio suffix interpretation.
    cases = args.cases or [('4k', 1, 1), ('4k', 4, 1), ('4k', 16, 1)]
    if len(set(cases)) != len(cases):
        parser.error('Duplicate cases; use --repeats instead')
    rng, plan = random.Random(args.seed), []
    for repeat in range(1, args.repeats + 1):
        ordered = cases.copy()
        rng.shuffle(ordered)
        plan.extend({'repeat': repeat, 'case': case} for case in ordered)
    if args.dry_run:
        print(json.dumps({'args': vars(args), 'plan': plan,
            'minimum_workload_seconds': len(plan) * (args.runtime + args.warmup),
            'changes_irq_or_xen_affinity': False, 'collector_cpu_mask': args.observer_cpus or 'inherited',
            'opens_target_for_writes': False}, default=str, indent=2))
        return
    args.target = args.target.resolve(strict=True)
    base.validate(args)
    saved_affinity = os.sched_getaffinity(0)
    if args.observer_cpus:
        observer = base.cpus(args.observer_cpus)
        if not observer <= saved_affinity:
            raise ValueError('Observer CPUs are unavailable')
        if args.scenario != 'historical' and observer & (base.cpus(args.cpus) | base.cpus(args.irq_cpus) | (base.cpus(args.hog_cpus) if args.hog_cpus else set())):
            raise ValueError('Use a separate observer vCPU; historical mode explicitly permits shared observer placement')
    if not base.cpus(args.irq_cpus) <= base.cpus(base.read('/sys/devices/system/cpu/online')):
        raise ValueError('Expected IRQ mask contains offline CPUs')
    identity = preflight.identify_target(args.target, args.expected_serial)
    if not identity['ready']:
        raise ValueError('Preflight failed: ' + json.dumps(identity['errors'] + identity['readiness_errors']))
    capacity = (identity['target']['stat_size'] if identity['target']['kind'] == 'file' else
                int(identity['target'].get('partition', identity['namespace'])['size']) * 512)
    if size > capacity:
        raise ValueError('Requested read range exceeds target capacity')
    args.target = Path(identity['target']['path'])
    metadata = json.loads(args.ebs_metadata.read_text()) if args.ebs_metadata else None
    if metadata is not None:
        if not isinstance(metadata, dict) or preflight.normalize_serial(metadata.get('volume_id')) != identity['controller']['serial_normalized']:
            raise ValueError('EBS metadata must be an object with volume_id matching target serial')
    args.output_parent.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f'{args.block_id}-{args.mode}-{args.label}-', dir=args.output_parent)).resolve()
    print('Output:', directory, flush=True)
    hogs = []
    saved_signals = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        for sig in saved_signals:
            signal.signal(sig, stop_signal)
        if args.observer_cpus:
            os.sched_setaffinity(0, observer)
        base.write_json(directory / 'run.json', {'args': vars(args) | {'target': str(args.target),
            'output_parent': str(args.output_parent), 'ebs_metadata': str(args.ebs_metadata) if args.ebs_metadata else None},
            'host': socket.gethostname(), 'boot_id': base.read('/proc/sys/kernel/random/boot_id'),
            'start': base.stamp(), 'plan': plan, 'ebs_metadata': metadata,
            'target_identity': {'serial_normalized': identity['controller']['serial_normalized'],
                'namespace': identity['namespace']['name'], 'bdf': identity['pci']['bdf'],
                'target_path': identity['target']['path']},
            'counter_window': 'Warmup excluded. Snapshots and fio launch/exit overhead included. Global counters include other devices/domains.',
            'interpretation': 'Automatic checks do not prove balanced EBS provisioning, Xen pinning, residency, or causal attribution; review protocol.'})
        for filename in ('run-nvme.py', 'base-runner.py', 'nvme-preflight.py'):
            shutil.copy2(Path(__file__).with_name(filename), directory / filename)
        base.facts(directory / 'facts', args)
        mode = base.record_mode_evidence(directory, args.mode)
        if mode['role'] == 'domu':
            raise ValueError('This suite targets physical NVMe in Dom0 or a non-Xen baseline, not PV guest block I/O')
        if args.mode != 'baremetal':
            check_idle_mode((directory / 'facts/xl-info.stdout').read_text(),
                            'native' if args.scenario == 'native-wfi' else 'trap')
        preflight.capture_facts(directory / 'preflight', identity, collect_commands=False, nvme_cli=True)
        for cpu in sorted(base.cpus(args.hog_cpus)) if args.hog_cpus else []:
            code = f'import os; os.sched_setaffinity(0, {{{cpu}}})\nwhile True: pass'
            hogs.append(subprocess.Popen([sys.executable, '-c', code], start_new_session=True))
        base.write_json(directory / 'helpers.json', [
            {'pid': proc.pid, 'linux_vcpu': cpu} for proc, cpu in zip(hogs,
                sorted(base.cpus(args.hog_cpus)) if args.hog_cpus else [])])
        for index, item in enumerate(plan, 1):
            case = item['case']
            case_dir = directory / (f'{index:03d}-r{item["repeat"]}-' + '-'.join(map(str, case)))
            case_dir.mkdir()
            print(case_dir.name, flush=True)
            current = preflight.identify_target(args.target, args.expected_serial)
            if not current['ready'] or identity_key(current) != identity_key(identity):
                raise ValueError('Target identity changed or initialization marker invalid')
            if args.warmup:
                base.run(base.fio_argv(args, case, case_dir, args.warmup, True), case_dir, 'warmup', args.warmup + 60, True)
                fio_summary(json.loads((case_dir / 'warmup.json').read_text()))
            if any(proc.poll() is not None for proc in hogs):
                raise ValueError('Requested stress helper stopped unexpectedly')
            if args.vendor_stats:
                base.run(['nvme', 'amzn', 'stats', '/dev/' + identity['namespace']['name']], case_dir, 'vendor-before')
            base.counter_snapshot(case_dir / 'before')
            base.run(base.fio_argv(args, case, case_dir, args.runtime), case_dir, 'workload', args.runtime + 60, True)
            base.counter_snapshot(case_dir / 'after')
            if any(proc.poll() is not None for proc in hogs):
                raise ValueError('Requested stress helper stopped during workload')
            if args.vendor_stats:
                base.run(['nvme', 'amzn', 'stats', '/dev/' + identity['namespace']['name']], case_dir, 'vendor-after')
            result = fio_summary(json.loads((case_dir / 'fio.json').read_text()))
            evidence = irq_evidence(base.read(case_dir / 'before/interrupts'), base.read(case_dir / 'after/interrupts'),
                identity, base.cpus(args.irq_cpus), json.loads((case_dir / 'before/irq-affinity.json').read_text()),
                json.loads((case_dir / 'after/irq-affinity.json').read_text()))
            base.write_json(case_dir / 'summary.json', result)
            base.write_json(case_dir / 'target-irq-evidence.json', evidence)
            if evidence['errors']:
                raise ValueError('IRQ controls failed; preserve run for diagnosis: ' + '; '.join(evidence['errors']))
        final_identity = preflight.identify_target(args.target, args.expected_serial)
        base.write_json(directory / 'target-after.json', final_identity)
        if not final_identity['ready'] or identity_key(final_identity) != identity_key(identity):
            raise ValueError('Target identity changed by end of suite')
        base.run(['xl', 'vcpu-list'], directory, 'xl-vcpu-list-after')
        base.run(['xl', 'dmesg'], directory, 'xl-dmesg-after')
        base.run(['dmesg'], directory, 'dmesg-after')
        base.write_json(directory / 'complete.json', {'finished': base.stamp(),
            'status': 'workloads_and_automatic_checks_passed', 'manual_comparability_review_required': True})
    except BaseException as exc:
        base.write_json(directory / 'failed.json', {'finished': base.stamp(), 'error': str(exc)})
        raise
    finally:
        for proc in hogs:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        if args.observer_cpus:
            os.sched_setaffinity(0, saved_affinity)
        save_manifest(directory)
        for sig, handler in saved_signals.items():
            signal.signal(sig, handler)
    print('Complete; review controls before comparing:', directory)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        print('ERROR:', exc, file=sys.stderr)
        sys.exit(1)
