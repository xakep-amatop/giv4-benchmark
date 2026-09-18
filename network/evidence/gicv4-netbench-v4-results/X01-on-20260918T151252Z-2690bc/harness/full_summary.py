#!/usr/bin/env python3
"""Summarize saved full-suite evidence without changing qualification markers."""
import json
import math
from pathlib import Path
import re

PROFILES = ('tcp-rx-1', 'tcp-rx-4', 'udp64-rx-4')
COUNTERS = ('#IPIs', 'LPI: traps', 'LPI: doorbell', 'sched: context switches',
            'sched: runs through scheduler', 'trap: wfi')


def read(path, errors):
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError('expected a JSON object')
        return value
    except (OSError, ValueError) as error:
        errors.append(f'{path.name}: {error}')
        return {}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def tx_audit(packets, count):
    result = dict(status='unavailable', expected_queues=list(range(count)), packets=packets if isinstance(packets, dict) else None)
    if not isinstance(packets, dict) or not packets or any(not number(v) or v < 0 for v in packets.values()):
        return result
    total = sum(packets.values())
    if total <= 0 or any(str(q) not in packets for q in range(count)):
        return result
    shares = {str(q): packets[str(q)] / total for q in range(count)}
    outside = sum(v for q, v in packets.items() if q not in shares) / total
    drift = outside > .01 or any(abs(v - 1 / count) > .2 / count for v in shares.values())
    result.update(status='DRIFT' if drift else 'consistent', shares=shares, outside_share=outside)
    return result


def rx_audit(analysis):
    result = dict(status='unavailable', queues=analysis.get('queues', []))
    flows = analysis.get('flows', [])
    queues = {q['queue']: q for q in result['queues'] if 'queue' in q}
    if not queues or not flows or any(not number(q.get('rx_packets')) or q['rx_packets'] < 0 for q in queues.values()):
        return result
    total = sum(q['rx_packets'] for q in queues.values())
    if total <= 0:
        return result
    targets = {f['queue']: str(f['irq_cpu']) for f in flows if 'queue' in f and 'irq_cpu' in f}
    if len(targets) != len(flows) or any(q not in queues for q in targets):
        return result
    outside_irq = 0
    for q, cpu in targets.items():
        counts = queues[q].get('per_cpu', {})
        if cpu not in counts or any(not number(v) or v < 0 for v in counts.values()):
            return result
        outside_irq += sum(v for c, v in counts.items() if c != cpu)
    share = sum(queues[q]['rx_packets'] for q in targets) / total
    drift = share < .9 or outside_irq > 0 or any(queues[q]['rx_packets'] < 1000 for q in targets)
    result.update(status='DRIFT' if drift else 'consistent', expected=targets,
                  target_rx_share=share, outside_target_irq=outside_irq)
    return result


def trial(run, profile, config):
    errors = []
    analysis = read(run / 'analysis.json', errors)
    meta = read(run / 'meta.json', errors)
    delta = read(run / 'xen-perfc.delta.json', errors)
    metrics = analysis.get('metrics', {})
    check = analysis.get('generator_check') or read(run / 'generator-check.json', errors)
    status = 'complete' if (run / 'COMPLETE').exists() else 'incomplete' if run.exists() else 'not run'
    if (run / 'FAILED.txt').exists():
        status = 'FAILED'
    if (run / 'CONTROLS_INVALID').exists():
        status = 'CONTROLS_INVALID'
    load = ('FAIL' if (run / 'LOAD_INVALID').exists() else 'PASS' if (run / 'LOAD_VALID').exists()
            else check.get('load_status', metrics.get('generator_load_status', 'unavailable')))
    received = metrics.get('receiver_bytes')
    gib = received / 1024 ** 3 if number(received) and received > 0 else None
    counts = delta.get('counts', {}) if delta.get('status') == 'ok' else {}
    counters = {k: dict(raw=counts.get(k) if number(counts.get(k)) and counts[k] >= 0 else None) for k in COUNTERS}
    for value in counters.values():
        value['per_receiver_gib'] = value['raw'] / gib if value['raw'] is not None and gib else None
    gbps = metrics.get('receiver_gbps')
    length = meta.get('config', config).get('UDP_LENGTH')
    pps = metrics.get('ena_rx_pps_envelope')
    flows = analysis.get('flows', [])
    cpu = [dict(flow=f.get('id'), generator_cpu=f.get('gen_cpu'), receiver_cpu=f.get('server_cpu'),
                sender_pct=f.get('client_cpu_util', {}).get('host_total'),
                receiver_pct=f.get('server_cpu_util', {}).get('host_total')) for f in flows]
    if not cpu:
        cpu = [dict(flow=f.get('id'), generator_cpu=f.get('gen_cpu'), sender_pct=f.get('client_cpu_pct'))
               for f in check.get('flows', [])]
    boot_id = read(run / 'dut.before.json', errors).get('boot_id')
    return dict(profile=profile, repeat=int(run.name.split('-')[-1]), completion=status, load_status=load,
                receiver_gbps=gbps, receiver_app_mpps=gbps * 1000 / (8 * length)
                if profile.startswith('udp') and number(gbps) and number(length) and length > 0 else None,
                receiver_ena_mpps=pps / 1e6 if number(pps) else None,
                udp_loss_pct=metrics.get('iperf_udp_loss_pct'), tcp_retransmits=metrics.get('tcp_retransmits'),
                dom0_s_per_gib=metrics.get('dom0_cpu_s_per_gib'), counters=counters,
                counter_status=delta.get('status', 'unavailable'),
                counter_interval_s=delta.get('snapshot_midpoint_interval_s'),
                generator_tx=tx_audit(check.get('generator', {}).get('tx_queue_packets'), 1 if profile == 'tcp-rx-1' else 4),
                dut_placement=rx_audit(analysis), process_cpu=cpu,
                warnings=analysis.get('warnings', []) + check.get('errors', []) + errors, boot_id=boot_id)


def fmt(value):
    if value is None:
        return 'unavailable'
    return f'{value:.6g}' if isinstance(value, float) else str(value).replace('|', '/').replace('\n', ' ')


def table(lines, columns, rows):
    lines.extend(['', '| ' + ' | '.join(columns) + ' |', '| ' + ' | '.join(['---'] * len(columns)) + ' |'])
    lines.extend('| ' + ' | '.join(fmt(v) for v in row) + ' |' for row in rows)


def write_summary(session: Path):
    session = Path(session)
    errors = []
    state = read(session / 'session.json', errors)
    config = state.get('config', {})
    rows = []
    for profile in PROFILES:
        runs = {p.name: p for p in (session / profile).glob('run-*') if re.fullmatch(r'run-\d+', p.name) and p.is_dir()}
        for i in range(1, int(config.get('REPEATS', 0)) + 1):
            runs.setdefault(f'run-{i:02d}', session / profile / f'run-{i:02d}')
        rows.extend(trial(run, profile, config) for run in sorted(runs.values(), key=lambda p: int(p.name[4:])))
    info = (session / 'xl-info.txt').read_text() if (session / 'xl-info.txt').exists() else ''
    build = re.search(r'^build_id\s*:\s*(\S+)', info, re.M)
    command = state.get('xen_command_line', '')
    gate = re.search(r'(?:^|\s)gic_bench_counters=(\S+)', command)
    result = dict(schema=1, build_id=build[1] if build else None, boot_ids=sorted({r['boot_id'] for r in rows if r['boot_id']}),
                  direct_mode=state.get('gicv4_direct_lpi'), profiles=state.get('profiles', list(PROFILES)),
                  perfc=config.get('PERFC'), gic_bench_counters=gate[1] if gate else None, trials=rows, errors=errors)
    lines = ['# Full network suite', '', f"Build: {fmt(result['build_id'])}; boot: {', '.join(result['boot_ids']) or 'unavailable'}.",
             f"Direct mode: {fmt(result['direct_mode'])}; profiles: {', '.join(result['profiles'])}; PERFC: {fmt(result['perfc'])}; gic_bench_counters: {fmt(result['gic_bench_counters'])}.", '',
             'Every repeat is retained. Completion is distinct from load qualification; unpaced TCP is normally UNRATED.',
             'Xen counter deltas cover a diagnostic query envelope including setup/drain, outside the traffic measurement. They are not direct-delivery percentages.',
             'Standard perfc counters remain meaningful with gic_bench_counters=0 when present; that switch gates additional gb diagnostics. Missing values remain unavailable.',
             'Dom0 time is Xen-accounted scheduled time. Process CPU percentages exclude other kernel work. UDP app Mpps uses delivered payload bytes; ENA Mpps includes control traffic and its snapshot envelope.']
    table(lines, ['Profile / repeat', 'Completion / load', 'RX Gbps', 'UDP app Mpps', 'ENA RX Mpps', 'UDP loss %', 'TCP retransmits', 'Dom0 s/GiB'],
          ([f"{r['profile']} / {r['repeat']}", r['completion'] + ' / ' + r['load_status'], r['receiver_gbps'], r['receiver_app_mpps'],
            r['receiver_ena_mpps'], r['udp_loss_pct'], r['tcp_retransmits'], r['dom0_s_per_gib']] for r in rows))
    lines.extend(['', 'Counters are shown as raw delta / delta per delivered GiB.'])
    table(lines, ['Profile / repeat', 'Counter status', 'Envelope s', *COUNTERS],
          ([f"{r['profile']} / {r['repeat']}", r['counter_status'], r['counter_interval_s'],
            *[fmt(r['counters'][k]['raw']) + ' / ' + fmt(r['counters'][k]['per_receiver_gib']) for k in COUNTERS]] for r in rows))
    lines.extend(['', 'Queue comparisons use aggregate packet counters, which cannot identify each flow. Generator TX DRIFT means more than 1% outside the intended queues, or an intended queue share more than 20% from an equal share. Intended TX queues are q0 for TCP1 and q0–q3 for TCP4/UDP4. TCP drift prevents treating its CPU differences as an isolated GICv4 effect.',
                  'DUT placement checks require at least 90% of RX packets in the mapped queues, at least 1,000 packets per target queue, and zero target-queue interrupts on other CPUs. Consistent aggregates do not replace the individual flow probes.'])
    for row in rows:
        lines.extend(['', f"## {row['profile']} / repeat {row['repeat']}", '',
                      f"Generator TX: {row['generator_tx']['status']}; DUT RX/IRQ: {row['dut_placement']['status']}.",
                      'Actual TX packets: ' + (', '.join(f'q{k}={v}' for k, v in sorted((row['generator_tx']['packets'] or {}).items(), key=lambda p: int(p[0]))) or 'unavailable') + '.',
                      'DUT target RX share: ' + fmt(row['dut_placement'].get('target_rx_share')) + '; outside-target IRQ count: ' + fmt(row['dut_placement'].get('outside_target_irq')) + '.'])
        table(lines, ['Flow', 'Generator CPU', 'Receiver CPU', 'Sender process CPU %', 'Receiver process CPU %'],
              ([p.get(k) for k in ('flow', 'generator_cpu', 'receiver_cpu', 'sender_pct', 'receiver_pct')] for p in row['process_cpu']))
        for warning in row['warnings']:
            lines.extend(['', 'Qualification: ' + fmt(warning)])
    for error in errors:
        lines.extend(['', 'Evidence error: ' + fmt(error)])
    (session / 'full-summary.json').write_text(json.dumps(result, indent=2) + '\n')
    (session / 'full-summary.md').write_text('\n'.join(lines) + '\n')
    return result
