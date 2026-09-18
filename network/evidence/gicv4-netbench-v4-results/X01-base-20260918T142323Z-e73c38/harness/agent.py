#!/usr/bin/env python3
"""Remote worker and raw Linux snapshot collector. Python standard library only.
Never modifies IRQ affinity, kernel boot options, firewall, or an existing process.
The run protocol is JSON-lines: request -> ready -> GO -> traffic_done -> result.
"""
from __future__ import annotations
import argparse, fcntl, ipaddress, json, os, re, selectors, shutil, signal
import subprocess, sys, tempfile, time, socket, errno
from pathlib import Path

os.environ['PATH'] = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:' + os.environ.get('PATH','')
os.environ['LC_ALL'] = 'C'

VERSION = '4.1.0'
SYSCTLS = ('net.core.rmem_max', 'net.core.wmem_max')


def execute(argv, timeout=8, privileged=False):
    cmd = list(argv)
    if privileged and os.geteuid() != 0:
        cmd = ['sudo', '-n', '--'] + cmd
    t = time.monotonic()
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
        return dict(argv=cmd, rc=p.returncode, stdout=p.stdout, stderr=p.stderr,
                    begin=t, end=time.monotonic(), timed_out=False)
    except subprocess.TimeoutExpired as e:
        def dec(x):
            return x.decode(errors='replace') if isinstance(x, bytes) else (x or '')
        return dict(argv=cmd, rc=124, stdout=dec(e.stdout), stderr=dec(e.stderr),
                    begin=t, end=time.monotonic(), timed_out=True)
    except OSError as e:
        return dict(argv=cmd, rc=127, stdout='', stderr=str(e), begin=t,
                    end=time.monotonic(), timed_out=False)


def must(argv, timeout=8, privileged=False):
    r = execute(argv, timeout, privileged)
    if r['rc']:
        raise RuntimeError(f"Command failed ({r['rc']}): {argv}: {r['stderr'] or r['stdout']}")
    return r['stdout']


def timed_read(path):
    t = time.monotonic()
    try:
        text = Path(path).read_text()
        return dict(begin=t, end=time.monotonic(), text=text)
    except OSError as e:
        return dict(begin=t, end=time.monotonic(), error=str(e))


def validate_iface(iface):
    if not iface or '/' in iface or len(iface) > 64 or not Path('/sys/class/net', iface).is_dir():
        raise RuntimeError(f'Invalid/missing network interface: {iface!r}')
    return iface


def snapshot(iface, xen=False):
    validate_iface(iface)
    start = time.monotonic()
    files = {n: timed_read('/proc/' + p) for n, p in (
        ('procstat', 'stat'), ('interrupts', 'interrupts'), ('softirqs', 'softirqs'),
        ('snmp', 'net/snmp'), ('netstat', 'net/netstat'), ('softnet', 'net/softnet_stat'))}
    commands = {}
    commands['ethtool'] = execute(['ethtool', '-S', iface], privileged=True)
    commands['link'] = execute(['ip', '-j', '-s', 'link', 'show', 'dev', iface])
    commands['qdisc'] = execute(['tc', '-s', '-j', 'qdisc', 'show', 'dev', iface])
    if xen:
        commands['xl-list'] = execute(['xl', 'list', '0'], timeout=5)
        commands['xl-vcpu'] = execute(['xl', 'vcpu-list', '0'], timeout=5)
    return dict(schema='netbench-snapshot-v4', begin=start, end=time.monotonic(),
                utc=time.time(), boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                hz=os.sysconf('SC_CLK_TCK'), interface=iface, files=files, commands=commands)


def queue_info(iface, sys_net='/sys/class/net', proc='/proc'):
    """Read queue placement policy and IRQ affinities; never change them.

    Policy masks do not prove which TX queue an individual flow actually used.
    Missing/unsupported files retain their errors instead of becoming zero masks.
    """
    net = Path(sys_net, iface)
    result = dict(queues={}, irq_affinity={}, errors=[])
    try:
        queues = sorted((net/'queues').iterdir())
    except OSError as e:
        queues = []
        result['errors'].append(str(e))
    for q in queues:
        if re.fullmatch(r'tx-[0-9]+', q.name):
            names = ('xps_cpus', 'xps_rxqs')
        elif re.fullmatch(r'rx-[0-9]+', q.name):
            names = ('rps_cpus', 'rps_flow_cnt')
        else:
            continue
        result['queues'][q.name] = {n: timed_read(q/n) for n in names}
    interrupts = timed_read(Path(proc, 'interrupts'))
    result['interrupts'] = interrupts
    labels = {}
    for line in interrupts.get('text', '').splitlines():
        m = re.match(r'\s*([0-9]+):\s*(.*)', line)
        if m:
            labels[m[1]] = m[2]
    irqs = {}
    try:
        for p in (net/'device'/'msi_irqs').iterdir():
            if p.name.isdigit():
                irqs.setdefault(p.name, []).append('device/msi_irqs')
    except OSError as e:
        result['errors'].append(str(e))
    iface_label = re.compile(r'(?<![A-Za-z0-9_.-])' + re.escape(iface) + r'(?:[-:]|\s|$)')
    for irq, label in labels.items():
        if iface_label.search(label):
            irqs.setdefault(irq, []).append('interface label in /proc/interrupts')
    for irq, sources in sorted(irqs.items(), key=lambda x: int(x[0])):
        result['irq_affinity'][irq] = dict(
            sources=sources, interrupt_line=labels.get(irq),
            files={n: timed_read(Path(proc, 'irq', irq, n)) for n in
                   ('smp_affinity_list', 'effective_affinity_list', 'affinity_hint')})
    return result


def collect_info(iface, peer=None):
    validate_iface(iface)
    c = {}
    for name, cmd, privileged in (
        ('iperf-version', ['iperf3', '--version'], False),
        ('iperf-help', ['iperf3', '--help'], False),
        ('kernel', ['uname', '-a'], False),
        ('cpus', ['lscpu'], False),
        ('addr', ['ip', '-j', '-4', 'addr', 'show', 'dev', iface], False),
        ('route', ['ip', '-j', '-4', 'route'], False),
        ('driver', ['ethtool', '-i', iface], True),
        ('channels', ['ethtool', '-l', iface], True),
        ('rings', ['ethtool', '-g', iface], True),
        ('statistics', ['ethtool', '-S', iface], True),
        ('coalescing', ['ethtool', '-c', iface], True),
        ('offloads', ['ethtool', '-k', iface], True),
        ('rss', ['ethtool', '-x', iface], True),
        ('rss-tcp4', ['ethtool', '-n', iface, 'rx-flow-hash', 'tcp4'], True),
        ('rss-udp4', ['ethtool', '-n', iface, 'rx-flow-hash', 'udp4'], True),
        ('qdisc', ['tc', '-s', '-j', 'qdisc', 'show', 'dev', iface], False),
        ('sysctl', ['sysctl', *SYSCTLS, 'net.core.rmem_default', 'net.core.wmem_default',
                    'net.ipv4.tcp_rmem', 'net.ipv4.tcp_wmem', 'net.ipv4.tcp_congestion_control',
                    'net.ipv4.tcp_timestamps', 'net.ipv4.tcp_tw_reuse', 'net.ipv4.ip_local_port_range'], False),
    ):
        c[name] = execute(cmd, timeout=8, privileged=privileged)
    if peer:
        ipaddress.IPv4Address(peer)
        c['route-peer'] = execute(['ip', '-j', 'route', 'get', peer])
    return dict(version=VERSION, interface=iface, utc=time.time(),
                available_cpus=sorted(os.sched_getaffinity(0)),
                boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                commands=c, queue_placement=queue_info(iface))


def other_iperf():
    found = []
    for p in Path('/proc').glob('[0-9]*/comm'):
        try:
            if p.read_text().strip() in ('iperf3', 'netperf', 'netserver'):
                found.append(int(p.parent.name))
        except OSError:
            pass
    return found


def client_cmd(req, flow):
    cmd = ['iperf3', '-4', '-c', req['dut_ip'], '-B', req['gen_ip'],
           '-p', str(flow['dst_port']), '--cport', str(flow['src_port']),
           '-t', str(req['duration']), '-i', '1', '-J', '--get-server-output',
           '--connect-timeout', '5000', '--snd-timeout', '10000']
    if req['protocol'] == 'udp':
        cmd += ['-u', '-b', str(req['rate']), '-l', str(req['udp_length'])]
        if req.get('udp_window'):
            cmd += ['-w', str(req['udp_window'])]
    else:
        # No -l 64, no forced MSS, no -O: full-run CPU envelope matches full payload.
        if req.get('probe_rate'):
            cmd += ['-b', str(req['probe_rate'])]
        if req.get('tcp_window') not in (None, '', 'auto'):
            cmd += ['-w', str(req['tcp_window'])]
    return cmd


def send(obj):
    print(json.dumps(obj, separators=(',', ':')), flush=True)


def kill_owned(proc):
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=2)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=2)


def run_worker():
    req = json.loads(sys.stdin.readline())
    iface = validate_iface(req['interface'])
    ipaddress.IPv4Address(req['dut_ip']); ipaddress.IPv4Address(req['gen_ip'])
    if req['protocol'] not in ('tcp', 'udp') or not 1 <= int(req['duration']) <= 3600:
        raise RuntimeError('Invalid run request')
    flows = req['flows']
    if not 1 <= len(flows) <= 32:
        raise RuntimeError('Invalid flow count')
    available = os.sched_getaffinity(0)
    for f in flows:
        if int(f['gen_cpu']) not in available:
            raise RuntimeError(f"Generator CPU {f['gen_cpu']} unavailable")
        if not all(1024 <= int(f[k]) <= 65535 for k in ('src_port', 'dst_port')):
            raise RuntimeError('Invalid flow ports')
    lock = open(f'/tmp/gicv4-netbench-v4-generator-{os.getuid()}.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if other_iperf():
        raise RuntimeError('Generator already has an iperf/netperf process; no concurrent tests allowed')
    full = bool(req.get('snapshots', True))
    before = snapshot(iface) if full else None
    # Report only after generator pre-snapshot; parent then takes its pre-snapshot.
    send(dict(event='ready'))
    gate = selectors.DefaultSelector()
    gate.register(sys.stdin, selectors.EVENT_READ)
    if not gate.select(60) or sys.stdin.readline().strip() != 'GO':
        raise RuntimeError('GO handshake missing/closed')
    children, handles, logs, samples = [], [], [], []
    with tempfile.TemporaryDirectory(prefix='gicv4-clients-') as td:
        try:
            start = time.monotonic()
            for i, flow in enumerate(flows):
                logpath = Path(td, f'{i}.json'); errpath = Path(td, f'{i}.err')
                out, err = logpath.open('w'), errpath.open('w')
                handles += [out, err]
                argv = client_cmd(req, flow)
                launch = time.monotonic()
                # taskset establishes affinity before the first test instruction.
                p = subprocess.Popen(['taskset', '-c', str(flow['gen_cpu']), *argv],
                                     stdout=out, stderr=err, start_new_session=True)
                children.append(p)
                logs.append(dict(flow=flow, argv=argv, launched=launch,
                                 json_path=logpath, stderr_path=errpath))
            deadline = start + int(req['duration']) + 35
            next_sample, next_progress = start, start + 5
            while any(p.poll() is None for p in children):
                now = time.monotonic()
                if now > deadline:
                    raise RuntimeError('Generator traffic exceeded bounded run lifetime')
                # EOF on SSH stdin means controller was stopped: clean up only our children.
                if gate.select(0):
                    if sys.stdin.readline() == '':
                        raise RuntimeError('Controller disconnected')
                if now >= next_sample:
                    samples.append(timed_read('/proc/stat'))
                    next_sample = now + 1
                if now >= next_progress:
                    send(dict(event='progress', seconds=round(now-start, 1)))
                    next_progress = now + 5
                time.sleep(0.1)
            done = time.monotonic()
            send(dict(event='traffic_done', begin=start, end=done))
            after = snapshot(iface) if full else None
            for h in handles:
                h.close()
            for info, p in zip(logs, children):
                info.update(rc=p.returncode, stdout=info.pop('json_path').read_text(),
                            stderr=info.pop('stderr_path').read_text())
            send(dict(event='result', begin=start, end=done, flows=logs,
                      before=before, after=after, cpu_samples=samples))
        finally:
            for p in children:
                kill_owned(p)
            for h in handles:
                if not h.closed:
                    h.close()
            gate.close()
            lock.close()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('inspect'); p.add_argument('interface'); p.add_argument('peer')
    sub.add_parser('run')
    p = sub.add_parser('snapshot'); p.add_argument('interface')
    p = sub.add_parser('tune'); p.add_argument('minimum', type=int)
    p = sub.add_parser('restore'); p.add_argument('values')
    p = sub.add_parser('wait-ports'); p.add_argument('address'); p.add_argument('ports')
    ns = ap.parse_args()
    if ns.cmd == 'inspect':
        if other_iperf():
            raise RuntimeError('Generator has an active network benchmark; finish it first')
        send(collect_info(ns.interface, ns.peer))
    elif ns.cmd == 'snapshot':
        send(snapshot(ns.interface))
    elif ns.cmd == 'tune':
        if not 212992 <= ns.minimum <= 268435456:
            raise RuntimeError('Unsafe socket buffer bound')
        prev = {}
        for k in SYSCTLS:
            v = int(must(['sysctl', '-n', k]).strip()); prev[k] = v
            if v < ns.minimum:
                must(['sysctl', '-w', f'{k}={ns.minimum}'], privileged=True)
        send(prev)
    elif ns.cmd == 'wait-ports':
        ipaddress.IPv4Address(ns.address)
        ports = [int(x) for x in ns.ports.split(',')]
        if not ports or any(not 1024 <= p <= 65535 for p in ports):
            raise RuntimeError('Invalid source ports')
        start = time.monotonic()
        while True:
            busy = []
            for port in ports:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    try:
                        sock.bind((ns.address, port))
                    except OSError as e:
                        if e.errno != errno.EADDRINUSE:
                            raise
                        busy.append(port)
            if not busy:
                send({'ready': True, 'waited_s': time.monotonic()-start})
                break
            if time.monotonic()-start > 75:
                raise RuntimeError(f'Source ports still busy after bounded wait: {busy}')
            time.sleep(1)
    elif ns.cmd == 'restore':
        values = json.loads(ns.values)
        for k, v in values.items():
            if k not in SYSCTLS or not isinstance(v, int) or v < 0:
                raise RuntimeError('Invalid restore request')
            must(['sysctl', '-w', f'{k}={v}'], privileged=True)
        send({'restored': True})
    else:
        run_worker()

if __name__ == '__main__':
    def interrupted(signum, frame):
        raise KeyboardInterrupt('Signal '+str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        main()
    except (Exception, KeyboardInterrupt) as e:
        try:
            send(dict(event='error', error=str(e)))
        except BrokenPipeError:
            pass
        sys.exit(1)
