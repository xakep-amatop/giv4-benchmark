"""Offline checks only: no Xen hypercalls, sysfs writes or network activity."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('xen_replay',ROOT/'run-xen.py')
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def info(mode):
    opts = dict(run.COMMON,gic_bench_counters='0')
    if mode!='base':opts['gicv4_direct_lpi']={'off':'0','on':'1'}[mode]
    return f'build_id : {run.BUILDS[mode]}\nnr_cpus : 16\nxen_commandline : '+' '.join(k+'='+v for k,v in opts.items())+'\n'


class XenTests(unittest.TestCase):
    def test_known_boots_and_rejection_of_mismatches(self):
        for mode in run.BUILDS:
            run.validate_boot(info(mode),mode,list(range(16)))
        for text,mode,cpus in [(info('off'),'on',list(range(16))),
                              (info('base'),'off',list(range(16))),
                              (info('on').replace('sched=credit2','sched=rtds'),'on',list(range(16))),
                              (info('on').replace('gic_bench_counters=0','gic_bench_counters=1'),'on',list(range(16))),
                              (info('on'),'on',list(range(8)))]:
            with self.subTest(mode=mode,text=text),self.assertRaises(ValueError):
                run.validate_boot(text,mode,cpus)

    def test_native_64_cpu_masks_are_safe_for_16_vcpu_dom0(self):
        native = run.read_reference()
        source = native['controls']['dut'];orig = copy.deepcopy(source)
        current_irq = {str(i):dict(requested=str(i%8),effective=str(i%8)) for i in range(16)}
        target = run.target_for_xen(source,'dut',{'irq':current_irq},list(range(16)))
        self.assertEqual(orig,source)
        for name,val in target['policy'].items():
            if name.endswith('_cpus'):
                self.assertLess(int(val),1<<16)
                self.assertEqual(int(val)&255,int(source['policy'][name])&255)
        self.assertEqual(target['rss'],source['rss'])
        self.assertEqual(target['irq'],current_irq)
        for f in native['flows']['udp64-rx-8']:
            self.assertEqual([q for q in range(16) if int(target['policy'][f'tx-{q}/xps_cpus']) & (1<<f['server_cpu'])],[f['queue']])
        gen = native['controls']['generator']
        self.assertEqual(run.target_for_xen(gen,'generator',{},list(range(16))),gen)

    def test_udp_sweep_identical_to_native_and_tcp_afterwards(self):
        udp = run.native.trial_plan(['800M','896M','1000M'],3)
        plan = run.make_plan(['800M','896M','1000M'],3,True)
        self.assertEqual(plan[:18],udp)
        self.assertEqual(len(plan),24)
        self.assertEqual([r['profile'] for r in plan[18:]],['tcp-rx-1']*3+['tcp-rx-4']*3)
        self.assertEqual(run.make_plan(['800M','896M','1000M'],3,False),udp)

    def test_first_xen_map_replays_udp_instead_of_discovering_a_new_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctl = object.__new__(run.XenController)
            ctl.record=True;ctl.tcp=False;ctl.session=Path(tmp)
            ctl.contract=copy.deepcopy(run.read_reference())
            ctl.expected={};ctl.activate=Mock()
            flows=ctl.contract['flows']['udp64-rx-8']
            def replay(obj):
                self.assertFalse(obj.record)
                self.assertEqual(obj.contract['flows']['udp64-rx-8'],flows)
                return {'udp64-rx-8':flows,'udp64-rx-4':flows[:4]}
            with patch.object(run.native.NativeController,'map_flows',replay):
                result=ctl.map_flows()
            self.assertTrue(ctl.record)
            ctl.activate.assert_called_once_with(flows)
            self.assertEqual(result['udp64-rx-4'],flows[:4])

    def test_native_mode_rejected_before_controller(self):
        with patch.object(sys,'argv',['run-xen.py','on','test']),patch.object(os,'geteuid',return_value=0), \
             patch.object(run.nb,'hypervisor',return_value='baremetal'),patch.object(run,'XenController') as ctl, \
             contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            run.main()
        ctl.assert_not_called()

    def test_recorded_tcp_uses_four_distinct_queues_and_single_flow_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctl=object.__new__(run.XenController)
            ctl.record=True;ctl.tcp=True;ctl.session=Path(tmp)
            ctl.contract=copy.deepcopy(run.read_reference());ctl.expected={};ctl.activate=Mock()
            udp=ctl.contract['flows']['udp64-rx-8']
            tcp=[dict(id=i,queue=q,irq=100+q,irq_cpu=i,server_cpu=i,gen_cpu=8+i,src_port=40010+i,dst_port=9000+i)
                 for i,q in enumerate((10,14,0,4))]
            with patch.object(run.native.NativeController,'map_flows',return_value={'udp64-rx-8':udp,'udp64-rx-4':udp[:4]}), \
                 patch.object(run.nb.Controller,'discover',return_value=tcp) as discover:
                mappings=ctl.map_flows()
            discover.assert_called_once_with(ctl,'tcp-rx-4')
            self.assertEqual(mappings['tcp-rx-1'],tcp[:1])
            self.assertEqual(len({f['queue'] for f in mappings['tcp-rx-4']}),4)
            self.assertTrue(all('irq' not in f for f in ctl.contract['flows']['tcp-rx-4']))
            ctl.activate.assert_called_once_with(udp)

    def test_saved_harness_keeps_exact_native_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'harness';run.nb.snapshot_harness(dest)
            self.assertEqual((dest/'native-reference.json').read_bytes(),(ROOT/'native-reference.json').read_bytes())
            self.assertIn('native-reference.json',(dest/'MANIFEST.sha256').read_text())

    def test_first_record_does_not_overwrite_existing_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg=Path(tmp)/'netbench.conf';cfg.write_text('')
            contract=Path(tmp)/'xen-contract.json';contract.write_text('preserve this')
            argv=['run-xen.py','off','check','--config',str(cfg),'--contract',str(contract),'--record']
            with patch.object(sys,'argv',argv),patch.object(os,'geteuid',return_value=0), \
                 patch.object(run.nb,'hypervisor',return_value='xen'),patch.object(run,'install_checks'), \
                 patch.object(run,'XenController') as ctl,contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                run.main()
            ctl.assert_not_called()
            self.assertEqual(contract.read_text(),'preserve this')

    def test_missing_counter_does_not_qualify_an_eight_flow_trial(self):
        with tempfile.TemporaryDirectory() as tmp:
            session=Path(tmp);plan=run.make_plan(['800M'],1,False)
            for case in plan:
                n=case['streams'];p=session/case['profile']/'run-01';p.mkdir(parents=True)
                (p/'COMPLETE').write_text('completed');(p/'LOAD_VALID').write_text('PASS')
                data=dict(metrics=dict(receiver_bytes=1024,receiver_gbps=.8,iperf_udp_loss_pct=0,dom0_cpu_s_per_gib=1),
                    flows=[dict(id=i,queue=i,irq_cpu=i) for i in range(n)],
                    queues=[dict(queue=i,rx_packets=10000,per_cpu={str(i):1000}) for i in range(n)],
                    generator_check=dict(load_status='PASS',generator=dict(tx_queue_packets={str(i):10000 if i<n else 0 for i in range(8)})))
                (p/'analysis.json').write_text(json.dumps(data))
                (p/'meta.json').write_text(json.dumps(dict(config=dict(UDP_LENGTH=64))))
                counts={k:0 for k in run.REQUIRED_COUNTERS}
                if n==8:del counts['LPI: doorbell']
                (p/'xen-perfc.delta.json').write_text(json.dumps(dict(status='ok',counts=counts)))
            with contextlib.redirect_stdout(io.StringIO()):run.summarize(session,plan)
            d=json.loads((session/'xen-summary.json').read_text())
            self.assertTrue(d['trials'][0]['qualified'])
            self.assertEqual(d['trials'][1]['generator_tx']['status'],'consistent')
            self.assertFalse(d['trials'][1]['qualified'])
            self.assertEqual(d['groups'][1]['qualified_repeats'],0)
            self.assertIsNone(d['groups'][1]['receiver_app_mpps'])
            self.assertTrue((session/'udp64-rx-8/run-01/COMPLETE').exists())

    def test_record_then_replay_preserves_native_reference_and_actual_rates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cfg=root/'netbench.conf';cfg.write_text(f'OUTROOT={root}/results\nPERFC=off\n')
            contract=root/'xen-contract.json'
            seen=[];reference=(ROOT/'native-reference.json').read_bytes()
            class FakeController:
                def __init__(self,c,contract,record,mode,ref,tcp):
                    self.c,self.contract,self.record,self.mode,self.tcp=c,contract,record,mode,tcp
                    self.session=None
                def setup(self,label):
                    self.session=root/'results'/label;self.session.mkdir(parents=True)
                    run.nb.save(self.session/'session.json',dict(status='running',config=self.c))
                def map_flows(self):
                    flows=[dict(id=i,queue=i) for i in range(8)]
                    if self.record:self.contract.update(schema=1,kind='xen-udp48',flows={'udp64-rx-8':flows})
                    return {'udp64-rx-8':flows,'udp64-rx-4':flows[:4],'tcp-rx-1':flows[:1],'tcp-rx-4':flows[:4]}
                def activate(self,flows):seen.append(('activate',self.mode,len(flows)))
                def check(self,label):pass
                def log(self,text):pass
                def run_one(self,profile,flows,repeat):
                    seen.append((profile,self.c['UDP_RATE'],self.c['PERFC']))
                    p=self.session/profile/f'run-{repeat:02d}';p.mkdir(parents=True)
                def finish(self):pass
            for mode,record in [('off',True),('on',False)]:
                argv=['run-xen.py',mode,'test-'+mode,'--config',str(cfg),'--contract',str(contract),
                      '--totals','800M,896M','--repeats','1','--duration','5','--cooldown','0','--udp-only']
                if record:argv.append('--record')
                with patch.object(sys,'argv',argv),patch.object(os,'geteuid',return_value=0), \
                     patch.object(run.nb,'hypervisor',return_value='xen'),patch.object(run,'XenController',FakeController), \
                     patch.object(run,'install_checks'),patch.object(run,'summarize'),contextlib.redirect_stdout(io.StringIO()):
                    run.main()
                if record:saved=contract.read_bytes()
                else:self.assertEqual(saved,contract.read_bytes())
            cases=[x for x in seen if x[0]!='activate']
            self.assertEqual(cases,[('udp64-rx-4','200M','required'),('udp64-rx-8','100M','required'),
                                   ('udp64-rx-4','224M','required'),('udp64-rx-8','112M','required')]*2)
            self.assertEqual([x[2] for x in seen if x[0]=='activate'],[8,8])
            self.assertEqual(reference,(ROOT/'native-reference.json').read_bytes())

    def test_check_only_has_no_controller_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg=Path(tmp)/'netbench.conf';cfg.write_text('OUTROOT='+tmp+'\n')
            argv=['run-xen.py','off','check','--config',str(cfg),'--check-only']
            with patch.object(sys,'argv',argv),patch.object(os,'geteuid',return_value=0), \
                 patch.object(os,'sched_getaffinity',return_value=set(range(16))), \
                 patch.object(run.nb,'hypervisor',return_value='xen'),patch.object(run.nb.agent,'must',return_value=info('off')), \
                 patch.object(run.nb.counters,'capture',return_value=dict(status='ok',totals={k:0 for k in run.REQUIRED_COUNTERS})),patch.object(run,'install_checks'),patch.object(run,'XenController') as ctl, \
                 contextlib.redirect_stdout(io.StringIO()):run.main()
            ctl.assert_not_called()


if __name__=='__main__':unittest.main()
