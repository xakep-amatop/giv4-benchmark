#!/usr/bin/env python3
"""Bare-metal UDP4/UDP8 at equal aggregate rates, with recorded queue mappings."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import statistics
import subprocess
import sys
import time

import netbench as nb
import fixed_controls as fc
from full_summary import rx_audit, tx_audit

ROOT = Path(__file__).resolve().parent
PROFILES = ('udp64-rx-4', 'udp64-rx-8')
CONTROL_KEYS = ('PLACEMENT', 'IRQ_CPUS', 'GEN_CPUS', 'UDP_WINDOW', 'UDP_LENGTH',
                'SOURCE_PORT', 'DEST_PORT', 'COALESCE', 'RX_USECS', 'TX_USECS', 'SOCKET_MAX')


def generator_target(old):
    target = fc.desired(old, 'generator')
    bits = sum(1 << c for c in range(8, 16))
    for q in range(8):
        if f'tx-{q}/xps_cpus' not in target['policy']:
            raise ValueError('Generator needs eight TX queues')
    for name, value in target['policy'].items():
        if name.endswith('xps_cpus'):
            q = int(name.split('/')[0][3:])
            target['policy'][name] = str((int(value) & ~bits) | (1 << (8 + q) if q < 8 else 0))
    return target


def parse_totals(value):
    result = []
    for item in value.split(','):
        if not re.fullmatch(r'[1-9][0-9]*M', item) or int(item[:-1]) % 8:
            raise argparse.ArgumentTypeError('Aggregate rates must be integer Mbit/s divisible by 8, e.g. 800M,896M,1000M')
        if item in result:
            raise argparse.ArgumentTypeError('Repeated aggregate rate')
        result.append(item)
    return result


def trial_plan(totals, repeats):
    sequence = []
    numbers = {4: 0, 8: 0}
    for total in totals:
        for repeat in range(1, repeats + 1):
            for count in ((4, 8) if repeat % 2 else (8, 4)):
                numbers[count] += 1
                sequence.append(dict(profile=f'udp64-rx-{count}', streams=count,
                    aggregate_rate=total, per_flow_rate=f'{int(total[:-1]) // count}M',
                    case_repeat=repeat, run_number=numbers[count]))
    return sequence


class NativeController(nb.Controller):
    def __init__(self, config, contract, record):
        super().__init__(config)
        self.contract, self.record = contract, record
        self.backups, self.expected = {}, {}

    def control(self, role, action, target=None):
        iface = self.iface if role == 'dut' else self.c['GEN_IF']
        argv = ['python3', str(ROOT / 'fixed_controls.py'), action, iface]
        if role == 'generator':
            argv = [*self.ssh, shlex.join(['sudo', '-n', 'python3', self.remote_dir + '/fixed_controls.py', action, iface])]
        p = subprocess.run(argv, input=json.dumps(target) if target is not None else None,
                           text=True, capture_output=True, timeout=90)
        if p.returncode:
            raise RuntimeError(role + ' controls: ' + p.stderr + p.stdout)
        return json.loads(p.stdout)

    def check(self, label):
        for role in ('dut', 'generator'):
            actual = self.control(role, 'inspect')
            nb.save(self.session / f'{role}-fixed-{label}.json', actual)
            if actual != self.expected[role]:
                changed = [k for k in actual if actual[k] != self.expected[role].get(k)]
                raise RuntimeError(role + ' control drift: ' + ', '.join(changed))

    def setup(self, label):
        if self.hv != 'baremetal':
            raise RuntimeError('This entry point requires bare metal; Xen was detected')
        super().setup(label, PROFILES, 'baremetal')
        if not set(range(8, 16)).issubset(self.gen_info['available_cpus']):
            raise RuntimeError('Generator needs CPUs 8..15 for the eight senders')
        p = subprocess.run([*self.ssh, shlex.join(['tee', self.remote_dir + '/fixed_controls.py']) + ' >/dev/null'],
                           input=(ROOT / 'fixed_controls.py').read_text(), text=True, capture_output=True, timeout=15)
        if p.returncode:
            raise RuntimeError('Cannot install generator control helper: ' + p.stderr)
        identity = dict(dut_ip=self.dut_ip, gen_ip=self.gen_ip, dut_iface=self.iface, gen_iface=self.c['GEN_IF'])
        config = {k: self.c[k] for k in CONTROL_KEYS}
        if self.record:
            self.contract.update(schema=1, kind='baremetal-udp48', identity=identity, config=config, controls={}, flows={})
        elif (self.contract.get('schema'), self.contract.get('kind')) != (1, 'baremetal-udp48'):
            raise ValueError('Expected a separate baremetal-udp48 contract')
        elif identity != self.contract['identity'] or config != self.contract['config']:
            raise ValueError('IPs/interfaces or fixed controls differ from the native contract')
        for role in ('dut', 'generator'):
            old = self.control(role, 'inspect')
            self.backups[role] = old
            nb.save(self.session / f'{role}-fixed-original.json', old)
            target = (generator_target(old) if role == 'generator' else fc.desired(old, role)) if self.record else copy.deepcopy(self.contract['controls'][role])
            if role == 'dut':
                target['irq'] = old['irq']
            self.expected[role] = self.control(role, 'apply', target)
        self.check('prepared')

    def map_flows(self):
        profile = 'udp64-rx-8'
        if self.record:
            flows = super().discover(profile)
        else:
            flows = copy.deepcopy(self.contract['flows'][profile])
            if len(flows) != 8 or len({f['queue'] for f in flows}) != 8:
                raise ValueError('Native contract must contain eight distinct RX queues')
            folder = self.session / profile / 'contract-probes'
            folder.mkdir(parents=True)
            for f in flows:
                f['irq'] = self.irq_map[f['queue']]['irq']
                self.set_irq(f['irq'], f['irq_cpu'])
                run = folder / f'flow-{f["id"]}'
                run.mkdir()
                before = self.queue_counts()
                self.traffic(run, [f], 'udp', self.c['DISCOVERY_SECONDS'], full=False, probe=True)
                after = self.queue_counts()
                if before.keys() != after.keys():
                    raise RuntimeError('RX queue set changed')
                delta = {q: after[q] - before[q] for q in before}
                nb.save(run / 'queue.delta.json', delta)
                if min(delta.values()) < 0 or delta.get(f['queue'], 0) < 1000 or delta[f['queue']] < .9 * sum(delta.values()):
                    raise RuntimeError('Flow no longer reaches its recorded RX queue')
        state = self.control('dut', 'inspect')
        bits = 255  # All measured DUT CPUs, 0..7, in both the four- and eight-flow cases.
        for name, value in state['policy'].items():
            if name.endswith('xps_cpus'):
                q = int(name.split('/')[0][3:])
                mask = int(value) & ~bits
                for f in flows:
                    if f['queue'] == q:
                        mask |= 1 << f['server_cpu']
                state['policy'][name] = str(mask)
        self.expected['dut'] = self.control('dut', 'apply', state)
        self.persist_restore()
        self.check('mapped')
        if self.record:
            self.contract['controls'] = copy.deepcopy(self.expected)
            self.contract['flows'] = {profile: [{k: v for k, v in f.items() if k != 'irq'} for f in flows]}
        mapping = {'udp64-rx-8': flows, 'udp64-rx-4': copy.deepcopy(flows[:4])}
        for name, items in mapping.items():
            folder = self.session / name
            folder.mkdir(exist_ok=True)
            nb.save(folder / 'flow-map.json', items)
            nb.metrics.write_csv(folder / 'flow-map.csv', items)
        self.log('=== RECORDED UDP MAP; UDP4 USES THE FIRST FOUR ROWS ===')
        for f in flows:
            self.log(f'flow {f["id"]} {f["src_port"]}->{f["dst_port"]}: DUT RX q{f["queue"]}, IRQ/receiver CPU{f["irq_cpu"]}; generator CPU{f["gen_cpu"]}, target TX q{f["id"]}')
        return mapping

    def finish(self):
        errors = []
        for role, old in reversed(list(self.backups.items())):
            try:
                self.control(role, 'restore', old)
            except Exception as error:
                errors.append(str(error))
                self.log('WARNING: ' + str(error))
        if self.session:
            nb.save(self.session / 'fixed-restore-report.json', dict(errors=errors))
        super().finish()


def summarize(session, plan):
    rows = []
    for item in plan:
        run = session / item['profile'] / f'run-{item["run_number"]:02d}'
        data = json.loads((run / 'analysis.json').read_text()) if (run / 'analysis.json').exists() else {}
        m = data.get('metrics', {})
        gen = data.get('generator_check', {})
        tx = tx_audit(gen.get('generator', {}).get('tx_queue_packets'), item['streams'])
        rx = rx_audit(data)
        qualified = ((run / 'COMPLETE').exists() and m.get('generator_load_status') == 'PASS'
                     and tx['status'] == rx['status'] == 'consistent' and not (run / 'CONTROLS_INVALID').exists())
        gbps = m.get('receiver_gbps')
        rows.append(dict(item, completed=(run / 'COMPLETE').exists(), qualified=qualified,
            load_status=m.get('generator_load_status', 'unavailable'),
            receiver_gbps=gbps, receiver_mpps=gbps * 1000 / 512 if gbps is not None else None,
            udp_loss_pct=m.get('iperf_udp_loss_pct'), sender_gbps=m.get('sender_gbps'),
            linux_busy_cores=m.get('linux_accounted_busy_cores'), linux_cpu_warning=m.get('linux_cpu_accounting_warning'),
            ena_irq_per_s=m.get('ena_data_irq_per_s_envelope'), generator_tx=tx, dut_rx_irq=rx,
            errors=gen.get('errors', [])))
    groups = []
    for total in dict.fromkeys(item['aggregate_rate'] for item in plan):
        for count in (4, 8):
            good = [r for r in rows if r['aggregate_rate'] == total and r['streams'] == count and r['qualified']]
            groups.append(dict(aggregate_rate=total, streams=count, qualified_repeats=len(good),
                **{key: statistics.median(r[key] for r in good) if good else None
                   for key in ('receiver_gbps', 'receiver_mpps', 'udp_loss_pct')}))
    def fmt(v):
        return 'unavailable' if v is None else f'{v:.6g}' if isinstance(v, float) else str(v)
    lines = ['# Bare-metal UDP: four and eight flows', '',
        'Each four/eight-flow pair has the same aggregate offered rate and 64-byte payload.',
        'Eight distinct DUT RX queues are verified by traffic. Four-flow trials use the first four mappings.',
        'Generator CPUs 8..15 target TX q0..q7; generator IRQs use CPUs 0..7. Actual queues are checked separately.',
        'Xen counters are not applicable on bare metal. Native CPU accounting includes the snapshot envelope.', '',
        '| Aggregate input | Streams | Qualified repeats | Median RX Gbps | Median RX Mpps | Median UDP loss % |',
        '| --- | --- | --- | --- | --- | --- |']
    for g in groups:
        lines.append('| ' + ' | '.join(fmt(g[k]) for k in ('aggregate_rate', 'streams', 'qualified_repeats', 'receiver_gbps', 'receiver_mpps', 'udp_loss_pct')) + ' |')
    lines += ['', 'All trials, including failed or unqualified trials:', '',
        '| Input | Streams | Repeat | Complete | Qualified | Load | RX Mpps | UDP loss % | GEN TX | DUT RX/IRQ |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for r in rows:
        lines.append('| ' + ' | '.join(fmt(x) for x in (r['aggregate_rate'], r['streams'], r['case_repeat'], r['completed'], r['qualified'], r['load_status'], r['receiver_mpps'], r['udp_loss_pct'], r['generator_tx']['status'], r['dut_rx_irq']['status'])) + ' |')
    lines += ['', 'Qualification requires completed collection, valid sender results and consistent observed TX/RX/IRQ placement. Aggregate queue counters cannot prove each individual TX flow mapping.',
              'TX consistency uses at most 1% outside target queues and at most 20% deviation from equal target shares. RX requires at least 90% in mapped queues and no target IRQ delivery on another CPU.',
              'Keep the raw per-trial results for loss, sender CPU, allowance counters, queue deltas and errors. No lost samples are replaced with zero.']
    nb.save(session / 'native-summary.json', dict(trials=rows, groups=groups))
    (session / 'native-summary.md').write_text('\n'.join(lines) + '\n')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('label')
    parser.add_argument('--config', default=str(ROOT / 'netbench.conf'))
    parser.add_argument('--contract', default=str(ROOT / 'native-udp48-contract.json'))
    parser.add_argument('--record', action='store_true', help='Record the native mapping once, without overwriting')
    parser.add_argument('--totals', type=parse_totals, default=parse_totals('800M,896M,1000M'))
    parser.add_argument('--duration', type=int, default=30)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--cooldown', type=int, default=5)
    args = parser.parse_args()
    if not 5 <= args.duration <= 300 or not 1 <= args.repeats <= 10 or not 0 <= args.cooldown <= 60:
        parser.error('Allowed duration 5..300 s, repeats 1..10, cooldown 0..60 s')
    if nb.hypervisor() != 'baremetal':
        parser.error('Boot native Linux for this entry point')
    if not Path(args.config).is_file():
        parser.error('Copy your existing netbench.conf beside this script or pass --config')
    path = Path(args.contract).expanduser().resolve()
    if path.name == 'network-contract.json':
        parser.error('Use a separate native contract, not the existing Xen network-contract.json')
    if args.record and path.exists():
        parser.error('Native contract already exists; omit --record to replay it')
    if not args.record and not path.is_file():
        parser.error('First native run needs --record')
    contract = {} if args.record else json.loads(path.read_text())
    config = nb.load_config(args.config)
    config.update(DURATION=args.duration, REPEATS=args.repeats, COOLDOWN=args.cooldown,
        PLACEMENT='colocated', IRQ_CPUS='0-7', GEN_CPUS='8-15', MIN_VCPUS=9,
        UDP_RATE='100M', UDP_LENGTH=64, UDP_WINDOW='4M', TCP_WINDOW='auto',
        SOURCE_PORT=40000, DEST_PORT=9000, COALESCE='fixed', RX_USECS=0, TX_USECS=64,
        SOCKET_MAX=16777216, PERFC='off', RESTORE='1', DISCOVERY_SECONDS=2, DISCOVERY_ATTEMPTS=32)
    config['PROFILES'] = ','.join(PROFILES)
    plan = trial_plan(args.totals, args.repeats)
    ctl = NativeController(config, contract, args.record)
    def stop(*_):
        raise KeyboardInterrupt('Interrupted')
    signal.signal(signal.SIGTERM, stop)
    try:
        ctl.setup(args.label)
        mapping = ctl.map_flows()
        if args.record:
            with path.open('x') as f:
                json.dump(contract, f, indent=2)
                f.write('\n')
        nb.save(ctl.session / 'network-contract.json', contract)
        (ctl.session / 'network-contract.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest() + '\n')
        nb.save(ctl.session / 'native-plan.json', dict(args=vars(args), trials=plan))
        for i, item in enumerate(plan):
            config['UDP_RATE'] = item['per_flow_rate']
            ctl.log(f'=== {item["streams"]} × {item["per_flow_rate"]} = {item["aggregate_rate"]} aggregate; repeat {item["case_repeat"]}/{args.repeats} ===')
            marker = item['profile'] + '-' + str(item['run_number'])
            ctl.check(marker + '-before')
            ctl.run_one(item['profile'], mapping[item['profile']], item['run_number'])
            run = ctl.session / item['profile'] / f'run-{item["run_number"]:02d}'
            nb.save(run / 'native-case.json', item)
            try:
                ctl.check(marker + '-after')
            except BaseException:
                (run / 'COMPLETE').unlink(missing_ok=True)
                (run / 'CONTROLS_INVALID').write_text('Control drift; exclude this trial.\n')
                raise
            if i + 1 < len(plan):
                time.sleep(args.cooldown)
        state = json.loads((ctl.session / 'session.json').read_text())
        state.update(status='complete', generator_load_counts=nb.generator_load_counts(ctl.session))
        nb.save(ctl.session / 'session.json', state)
        (ctl.session / 'SESSION_COMPLETE').write_text('Collection completed; read native-summary and qualifications.\n')
    finally:
        failed = sys.exc_info()[0] is not None
        try:
            ctl.finish()
        finally:
            if ctl.session:
                try:
                    print(summarize(ctl.session, plan))
                    print('Saved: ' + str(ctl.session))
                except Exception as error:
                    print('Summary failed; raw evidence retained: ' + str(error), file=sys.stderr)
                    if not failed:
                        raise


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('ERROR: ' + str(error), file=sys.stderr)
        sys.exit(1)
