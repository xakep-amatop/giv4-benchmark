#!/usr/bin/env python3
"""Xen UDP4/UDP8 replay of the native rates and queues, with required counters."""
import argparse
import copy
import hashlib
import importlib.util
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

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('native_replay', ROOT / 'run-native.py')
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
nb = native.nb
import full_summary as fs
from required_counters import REQUIRED_COUNTERS, install_checks

BUILDS = {'base': 'a23d807fbb76d697f1c678bb3ba9f676358e350b',
          'off': 'b5ef836ffc2ec08250ade01177b941be157a0eef',
          'on': 'b5ef836ffc2ec08250ade01177b941be157a0eef'}
COMMON = dict(acpi='force', iommu='no', dom0_mem='64G', sched='credit2', maxcpus='16',
              dom0_max_vcpus='16', vwfi='trap', sched_ratelimit_us='1000')
REFERENCE_SHA256 = 'd37879be93e297d726d42277cac466606bc4ed7dbbbfa2320ec532d2981e72e9'


def validate_boot(info, mode, cpus):
    fields = dict(re.findall(r'^(\w+)\s*:\s*(.*)$', info, re.M))
    if fields.get('build_id') != BUILDS[mode]:
        raise ValueError(f'Expected {mode.upper()} build {BUILDS[mode]}, got {fields.get("build_id", "unavailable")}')
    options = dict(s.split('=', 1) if '=' in s else (s, '') for s in fields.get('xen_commandline', '').split())
    if {k:v for k,v in options.items() if k not in ('gicv4_direct_lpi','gic_bench_counters')} != COMMON:
        raise ValueError('Common boot options differ from the matched 16-pCPU / 16-vCPU Credit2 series')
    if options.get('gicv4_direct_lpi') != {'base':None,'off':'0','on':'1'}[mode]:
        raise ValueError('Requested mode differs from actual direct-LPI boot option')
    if options.get('gic_bench_counters', '0') != '0':
        raise ValueError('Keep gic_bench_counters=0; this runner captures standard counters')
    if fields.get('nr_cpus') != '16' or cpus != list(range(16)):
        raise ValueError('Expected 16 Xen pCPUs and Dom0 CPUs 0..15; do not restrict the launcher with taskset')
    return fields


def read_reference():
    raw = (ROOT / 'native-reference.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != REFERENCE_SHA256:
        raise ValueError('The supplied native reference changed')
    return json.loads(raw)


def target_for_xen(source, role, old, cpus):
    target = copy.deepcopy(source)
    if role == 'dut':
        # Native has 64 CPUs; the measured CPUs 0..7 keep their exact mappings.
        # CPU masks must only address the 16 CPUs that this Dom0 exposes.
        mask = sum(1 << c for c in cpus)
        for name, value in target['policy'].items():
            if name.endswith('_cpus'):
                target['policy'][name] = str(int(value) & mask)
        target['irq'] = copy.deepcopy(old['irq'])
    return target


def make_plan(totals, repeats, tcp):
    plan = native.trial_plan(totals, repeats)
    if tcp:
        for n in (1, 4):
            for i in range(1, repeats + 1):
                plan.append(dict(profile=f'tcp-rx-{n}', streams=n, aggregate_rate='unpaced',
                                 per_flow_rate=None, case_repeat=i, run_number=i))
    return plan


class XenController(native.NativeController):
    def __init__(self, config, contract, record, mode, reference, tcp):
        super().__init__(config, contract, record)
        self.wanted_mode, self.reference, self.tcp = mode, reference, tcp

    def init_xen(self):
        super().init_xen()
        validate_boot(self.xen_info or '', self.wanted_mode, self.local_cpus)

    def setup(self, label):
        if self.hv != 'xen':
            raise RuntimeError('This entry point requires Xen')
        profiles = list(native.PROFILES) + (['tcp-rx-1','tcp-rx-4'] if self.tcp else [])
        nb.Controller.setup(self, label, profiles, self.wanted_mode)
        if not set(range(8,16)).issubset(self.gen_info['available_cpus']):
            raise RuntimeError('Generator needs CPUs 8..15')
        p = subprocess.run([*self.ssh, shlex.join(['tee', self.remote_dir+'/fixed_controls.py'])+' >/dev/null'],
            input=(ROOT/'fixed_controls.py').read_text(), text=True, capture_output=True, timeout=15)
        if p.returncode:
            raise RuntimeError('Cannot install generator controls: '+p.stderr)
        identity = dict(dut_ip=self.dut_ip, gen_ip=self.gen_ip, dut_iface=self.iface, gen_iface=self.c['GEN_IF'])
        config = {k:self.c[k] for k in (*native.CONTROL_KEYS, 'TCP_WINDOW', 'PERFC')}
        if identity != self.reference['identity']:
            raise ValueError('IPs/interfaces differ from the native reference')
        if self.record:
            self.contract.update(schema=1, kind='xen-udp48', identity=identity, config=config,
                native_reference_sha256=REFERENCE_SHA256, xen_common_options=COMMON,
                controls={}, flows=copy.deepcopy(self.reference['flows']))
        elif (self.contract.get('schema'),self.contract.get('kind')) != (1,'xen-udp48'):
            raise ValueError('Expected a separate xen-udp48 contract')
        elif (self.contract['identity'] != identity or self.contract['config'] != config or
              self.contract.get('native_reference_sha256') != REFERENCE_SHA256 or
              self.contract.get('xen_common_options') != COMMON):
            raise ValueError('Recorded Xen controls or reference do not match')
        for role in ('dut','generator'):
            old = self.control(role,'inspect')
            self.backups[role] = old
            nb.save(self.session/f'{role}-fixed-original.json',old)
            source = self.reference['controls'][role] if self.record else self.contract['controls'][role]
            self.expected[role] = self.control(role,'apply',target_for_xen(source,role,old,self.local_cpus))
        self.check('prepared')

    def map_flows(self):
        # Always replay/probe native UDP ports and queues, including on the first Xen run.
        recording = self.record
        self.record = False
        try:
            mapping = super().map_flows()
        finally:
            self.record = recording
        if self.tcp:
            if recording:
                flows = nb.Controller.discover(self,'tcp-rx-4')
                self.contract['flows']['tcp-rx-4'] = [{k:v for k,v in f.items() if k!='irq'} for f in flows]
            else:
                flows = copy.deepcopy(self.contract['flows'].get('tcp-rx-4',[]))
                if len(flows) != 4:
                    raise ValueError('This contract has no TCP mapping; it was recorded for UDP only')
                folder = self.session/'tcp-rx-4'/'contract-probes'
                folder.mkdir(parents=True)
                for f in flows:
                    f['irq'] = self.irq_map[f['queue']]['irq']
                    self.set_irq(f['irq'],f['irq_cpu'])
                    run = folder/f'flow-{f["id"]}';run.mkdir()
                    self.wait_ports([f])
                    before = self.queue_counts()
                    self.traffic(run,[f],'tcp',self.c['DISCOVERY_SECONDS'],full=False,probe=True)
                    after = self.queue_counts()
                    delta = {q:after[q]-before[q] for q in before}
                    nb.save(run/'queue.delta.json',delta)
                    if (min(delta.values()) < 0 or delta.get(f['queue'],0) < 1000 or
                        delta[f['queue']] < .9*sum(delta.values())):
                        raise RuntimeError('Recorded TCP flow changed RX queue')
            mapping['tcp-rx-4'],mapping['tcp-rx-1'] = flows,copy.deepcopy(flows[:1])
            for name in ('tcp-rx-1','tcp-rx-4'):
                folder = self.session/name;folder.mkdir(exist_ok=True)
                nb.save(folder/'flow-map.json',mapping[name])
                nb.metrics.write_csv(folder/'flow-map.csv',mapping[name])
        self.activate(mapping['udp64-rx-8'])
        if recording:
            self.contract['controls'] = copy.deepcopy(self.expected)
        return mapping

    def activate(self, flows):
        for f in flows:
            self.set_irq(f['irq'],f['irq_cpu'])
        state = self.control('dut','inspect')
        for name,value in state['policy'].items():
            if name.endswith('xps_cpus'):
                q = int(name.split('/')[0][3:])
                bits = int(value) & ~255
                for f in flows:
                    if f['queue'] == q:
                        bits |= 1 << f['server_cpu']
                state['policy'][name] = str(bits)
        self.expected['dut'] = self.control('dut','apply',state)
        self.persist_restore()
        self.check('active-mapping')


def summarize(session, plan):
    state = json.loads((session/'session.json').read_text()) if (session/'session.json').exists() else {}
    info = (session/'xl-info.txt').read_text() if (session/'xl-info.txt').exists() else ''
    fields = dict(re.findall(r'^(\w+)\s*:\s*(.*)$',info,re.M))
    rows = []
    for case in plan:
        run = session/case['profile']/f'run-{case["run_number"]:02d}'
        row = fs.trial(run,case['profile'],{})
        data = json.loads((run/'analysis.json').read_text()) if (run/'analysis.json').exists() else {}
        delta = json.loads((run/'xen-perfc.delta.json').read_text()) if (run/'xen-perfc.delta.json').exists() else {}
        row['generator_tx'] = fs.tx_audit(data.get('generator_check',{}).get('generator',{}).get('tx_queue_packets'),case['streams'])
        counts = delta.get('counts',{}) if delta.get('status') == 'ok' else {}
        row['xen_counts'] = {k:counts.get(k) for k in REQUIRED_COUNTERS}
        received = data.get('metrics',{}).get('receiver_bytes')
        gib = received / 1024**3 if isinstance(received,(int,float)) and received>0 else None
        row['xen_counts_per_gib'] = {k:v/gib if v is not None and gib else None for k,v in row['xen_counts'].items()}
        row['dom0_cpu_seconds'] = data.get('metrics',{}).get('dom0_cpu_seconds')
        valid_load = row['load_status'] == 'PASS' if case['profile'].startswith('udp') else row['load_status'] in ('PASS','UNRATED')
        row.update(case, qualified=(row['completion']=='complete' and valid_load and
            row['generator_tx']['status']==row['dut_placement']['status']=='consistent' and
            row['counter_status']=='ok' and all(v is not None for v in row['xen_counts'].values())))
        rows.append(row)
    groups = []
    for key in dict.fromkeys((r['profile'],r['aggregate_rate']) for r in rows):
        good = [r for r in rows if (r['profile'],r['aggregate_rate'])==key and r['qualified']]
        item = dict(profile=key[0],aggregate_rate=key[1],qualified_repeats=len(good))
        for field in ('receiver_gbps','receiver_app_mpps','udp_loss_pct','dom0_s_per_gib','tcp_retransmits'):
            values = [r[field] for r in good if r[field] is not None]
            item[field] = statistics.median(values) if values else None
        groups.append(item)
    boot_ids = sorted({r['boot_id'] for r in rows if r.get('boot_id')})
    identity = dict(build_id=fields.get('build_id'),xen_commandline=fields.get('xen_commandline'),
        label=state.get('label'),direct_mode=state.get('gicv4_direct_lpi'),boot_ids=boot_ids)
    lines = ['# Xen UDP4/UDP8 and optional TCP', '',
        f'Label: {identity["label"]}; direct mode: {identity["direct_mode"]}; build ID: {identity["build_id"]}.',
        'DUT boot IDs: '+(', '.join(boot_ids) or 'unavailable')+'.',
        'Actual Xen command line: `'+(identity['xen_commandline'] or 'unavailable')+'`.', '',
        'UDP pairs use equal aggregate offered payload and replay the native flow-to-queue map.',
        'Standard Xen counters are mandatory. Counter envelopes include setup/drain and are not direct-delivery percentages.',
        'Dom0 time is Xen-accounted scheduled time. Native and Xen expose different total CPU counts.',
        'All trials are retained; only qualified trials enter medians. TCP is unpaced and may be LOAD_UNRATED.', '']
    fs.table(lines,['Profile','Total input','Qualified repeats','Median RX Gbps','Median RX Mpps','Median UDP loss %','Median Dom0 s/GiB'],
        ([r[k] for k in ('profile','aggregate_rate','qualified_repeats','receiver_gbps','receiver_app_mpps','udp_loss_pct','dom0_s_per_gib')] for r in groups))
    fs.table(lines,['Profile / input / repeat','State / load','Qualified','RX Gbps','RX Mpps','UDP loss %','TCP retransmits','Dom0 s/GiB','TX / RX placement'],
        ([f'{r["profile"]} / {r["aggregate_rate"]} / {r["case_repeat"]}', r['completion']+' / '+r['load_status'],r['qualified'],r['receiver_gbps'],
          r['receiver_app_mpps'],r['udp_loss_pct'],r['tcp_retransmits'],r['dom0_s_per_gib'],r['generator_tx']['status']+' / '+r['dut_placement']['status']] for r in rows))
    lines += ['', 'Each counter cell is raw delta / delta per delivered GiB. Missing counters stay unavailable.']
    fs.table(lines,['Profile / input / repeat','Counter status','Counter envelope, s',*REQUIRED_COUNTERS],
        ([f'{r["profile"]} / {r["aggregate_rate"]} / {r["case_repeat"]}',r['counter_status'],r['counter_interval_s'],
          *[fs.fmt(r['xen_counts'][k])+' / '+fs.fmt(r['xen_counts_per_gib'][k]) for k in REQUIRED_COUNTERS]] for r in rows))
    nb.save(session/'xen-summary.json',dict(identity=identity,trials=rows,groups=groups))
    (session/'xen-summary.md').write_text('\n'.join(lines)+'\n')
    print('\n'.join(lines))


def main():
    os.environ['LC_ALL'] = 'C'
    paths = os.environ.get('PATH','').split(':')
    for name in ('/usr/local/sbin','/usr/local/bin','/usr/sbin','/usr/bin','/sbin','/bin'):
        if name not in paths:paths.append(name)
    os.environ['PATH'] = ':'.join(x for x in paths if x)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=BUILDS)
    p.add_argument('label')
    p.add_argument('--config',default=str(ROOT/'netbench.conf'))
    p.add_argument('--contract',default=str(ROOT/'xen-udp48-contract.json'))
    p.add_argument('--record',action='store_true',help='Record the Xen contract once, importing native UDP queues')
    p.add_argument('--totals',type=native.parse_totals,default=native.parse_totals('800M,896M,1000M'))
    p.add_argument('--duration',type=int,default=30)
    p.add_argument('--repeats',type=int,default=3)
    p.add_argument('--cooldown',type=int,default=5)
    p.add_argument('--udp-only',action='store_true',help='Skip the supplemental TCP1/TCP4 profiles')
    p.add_argument('--check-only',action='store_true',help='Local build/options/counter check; no generator or traffic')
    args = p.parse_args()
    if os.geteuid()!=0 or nb.hypervisor()!='xen':
        p.error('Run as root in Xen Dom0')
    if not 5<=args.duration<=300 or not 1<=args.repeats<=10 or not 0<=args.cooldown<=60:
        p.error('Allowed duration 5..300, repeats 1..10, cooldown 0..60')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,80}',args.label):
        p.error('Use a short explicit label such as X01-off')
    if not Path(args.config).is_file():
        p.error('Copy your existing netbench.conf beside this script or pass --config')
    path = Path(args.contract).expanduser().resolve()
    if path.name in ('network-contract.json','native-udp48-contract.json','native-reference.json'):
        p.error('Use the separate xen-udp48-contract.json; keep existing contracts')
    c = nb.load_config(args.config)
    c.update(DURATION=args.duration,REPEATS=args.repeats,COOLDOWN=args.cooldown,
        PLACEMENT='colocated',IRQ_CPUS='0-7',GEN_CPUS='8-15',MIN_VCPUS=16,
        UDP_RATE='100M',UDP_LENGTH=64,UDP_WINDOW='4M',UDP_RATE_TOLERANCE_PCT=2,TCP_WINDOW='auto',
        SOURCE_PORT=40000,DEST_PORT=9000,COALESCE='fixed',RX_USECS=0,TX_USECS=64,
        SOCKET_MAX=16777216,PERFC='required',RESTORE='1',DISCOVERY_SECONDS=2,
        DISCOVERY_ATTEMPTS=32,COUNTER_SETTLE=0)
    install_checks(nb.counters)
    if args.check_only:
        out = Path(c['OUTROOT']).expanduser()/(args.label+'-check-'+nb.now_id());out.mkdir(parents=True)
        info = nb.agent.must(['xl','info'],10);(out/'xl-info.txt').write_text(info)
        validate_boot(info,args.mode,sorted(os.sched_getaffinity(0)))
        result = nb.counters.capture(out,'preflight',True,binary=c['XENPERF'],nr_cpus=16)
        if result['status']!='ok':
            raise RuntimeError(result.get('error','Counters unavailable')+'; saved '+str(out))
        print('PASS: matched Xen boot and all required standard counters. No traffic sent. Saved: '+str(out))
        return
    if args.record and path.exists():
        p.error('Xen contract exists; omit --record')
    if not args.record and not path.is_file():
        p.error('First Xen run needs --record')
    reference = read_reference()
    contract = {} if args.record else json.loads(path.read_text())
    plan = make_plan(args.totals,args.repeats,not args.udp_only)
    c['PROFILES'] = ','.join(dict.fromkeys(r['profile'] for r in plan))
    ctl = XenController(c,contract,args.record,args.mode,reference,not args.udp_only)
    def stop(*_): raise KeyboardInterrupt('Interrupted')
    signal.signal(signal.SIGTERM,stop)
    try:
        ctl.setup(args.label)
        mapping = ctl.map_flows()
        if args.record:
            with path.open('x') as f: json.dump(contract,f,indent=2);f.write('\n')
        nb.save(ctl.session/'network-contract.json',contract)
        (ctl.session/'network-contract.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest()+'\n')
        nb.save(ctl.session/'xen-plan.json',dict(args=vars(args),trials=plan))
        nb.save(ctl.session/'native-reference.json',reference)
        previous = None
        for i,case in enumerate(plan):
            profile = case['profile']
            # UDP4 keeps the same eight-CPU policy as UDP8, exactly as native did.
            policy = 'udp64-rx-8' if profile.startswith('udp') else profile
            if policy != previous:
                ctl.activate(mapping[policy]);previous = policy
            if case['per_flow_rate']:
                c['UDP_RATE'] = case['per_flow_rate']
            ctl.log(f'=== {profile}: {case["aggregate_rate"]} total; repeat {case["case_repeat"]}/{args.repeats} ===')
            marker = profile+'-'+str(case['run_number'])
            ctl.check(marker+'-before')
            run = ctl.session/profile/f'run-{case["run_number"]:02d}'
            try:
                ctl.run_one(profile,mapping[profile],case['run_number'])
            finally:
                if run.exists():nb.save(run/'xen-case.json',case)
            try:
                ctl.check(marker+'-after')
            except BaseException:
                (run/'COMPLETE').unlink(missing_ok=True)
                (run/'CONTROLS_INVALID').write_text('Control drift; exclude this trial.\n')
                raise
            if i+1<len(plan):time.sleep(args.cooldown)
        state = json.loads((ctl.session/'session.json').read_text())
        state.update(status='complete',generator_load_counts=nb.generator_load_counts(ctl.session))
        nb.save(ctl.session/'session.json',state)
        (ctl.session/'SESSION_COMPLETE').write_text('Read xen-summary and qualifications.\n')
    finally:
        pending = sys.exc_info()[0] is not None
        try:ctl.finish()
        finally:
            if ctl.session:
                try:
                    summarize(ctl.session,plan)
                    print('Saved: '+str(ctl.session))
                except Exception as error:
                    print('Summary failed; raw data retained: '+str(error),file=sys.stderr)
                    if not pending:raise


if __name__=='__main__':
    try:main()
    except (Exception,KeyboardInterrupt) as error:
        print('ERROR: '+str(error),file=sys.stderr);sys.exit(1)
