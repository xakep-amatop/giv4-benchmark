import argparse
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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('native_udp48_runner', ROOT / 'run-native.py')
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def old_controls():
    return dict(policy={**{f'tx-{q}/xps_cpus': str((1 << 20) - 1) for q in range(8)},
                        **{f'tx-{q}/xps_rxqs': '0' for q in range(8)}},
                sysctl={}, irq={str(q): {} for q in range(8)}, irqbalance=True)


class NativeTests(unittest.TestCase):
    def test_all_eight_generator_cpus_have_one_distinct_tx_queue(self):
        before = old_controls()
        original = copy.deepcopy(before)
        target = run.generator_target(before)
        self.assertEqual(before, original)
        for cpu in range(8, 16):
            queues = [q for q in range(8) if int(target['policy'][f'tx-{q}/xps_cpus']) & (1 << cpu)]
            self.assertEqual(queues, [cpu - 8])
        for q in range(8):
            self.assertTrue(int(target['policy'][f'tx-{q}/xps_cpus']) & (1 << 18))
            self.assertEqual(target['irq'][str(q)]['effective'], str(q))

    def test_generator_with_only_four_queues_cannot_pass(self):
        controls = old_controls()
        del controls['policy']['tx-7/xps_cpus']
        with self.assertRaisesRegex(ValueError, 'eight TX queues'):
            run.generator_target(controls)

    def test_total_is_divided_by_stream_count_with_equal_paired_load(self):
        plan = run.trial_plan(run.parse_totals('800M,896M,1000M'), 3)
        self.assertEqual(len(plan), 18)
        for row in plan:
            self.assertEqual(int(row['per_flow_rate'][:-1]) * row['streams'], int(row['aggregate_rate'][:-1]))
        self.assertEqual([r['streams'] for r in plan[:6]], [4, 8, 8, 4, 4, 8])
        for count in (4, 8):
            self.assertEqual([r['run_number'] for r in plan if r['streams'] == count], list(range(1, 10)))
        self.assertEqual([r['per_flow_rate'] for r in plan[:2]], ['200M', '100M'])

    def test_bad_rates_are_rejected(self):
        for text in ('0M', '801M', '1G', '800.0M', '800M,800M', '800M,', '../800M'):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                run.parse_totals(text)

    def test_xen_rejected_before_controller_or_network(self):
        with patch.object(sys, 'argv', ['run-native.py', 'native']), \
             patch.object(run.nb, 'hypervisor', return_value='xen'), \
             patch.object(run, 'NativeController') as controller, \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run.main()
        controller.assert_not_called()

    def test_existing_native_contract_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'netbench.conf'
            config.write_text('')
            contract = Path(tmp) / 'native-contract.json'
            contract.write_text('keep exactly this\n')
            args = ['run-native.py', 'native', '--config', str(config), '--contract', str(contract), '--record']
            with patch.object(sys, 'argv', args), patch.object(run.nb, 'hypervisor', return_value='baremetal'), \
                 patch.object(run, 'NativeController') as controller, \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run.main()
            controller.assert_not_called()
            self.assertEqual(contract.read_text(), 'keep exactly this\n')

    def test_four_flow_mapping_is_exact_prefix_of_recorded_eight(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp)
            ctl = object.__new__(run.NativeController)
            ctl.record = True
            ctl.session = session
            ctl.contract = {}
            ctl.expected = {'generator': old_controls()}
            state = dict(policy={f'tx-{q}/xps_cpus': str((1 << 16) - 1) for q in range(16)})
            flows = [dict(id=i, queue=q, irq=82 + q, irq_cpu=i, server_cpu=i, gen_cpu=8+i,
                          src_port=40000 + i, dst_port=9000 + i) for i, q in enumerate((10,14,0,4,7,11,12,2))]
            ctl.control = lambda role, action, target=None: copy.deepcopy(target if target is not None else state)
            ctl.persist_restore = lambda: None
            ctl.check = lambda _: None
            ctl.log = lambda _: None
            with patch.object(run.nb.Controller, 'discover', return_value=flows):
                mapping = ctl.map_flows()
            self.assertEqual(mapping['udp64-rx-4'], mapping['udp64-rx-8'][:4])
            self.assertEqual(len({f['queue'] for f in mapping['udp64-rx-8']}), 8)
            for f in flows:
                policy = ctl.expected['dut']['policy']
                self.assertEqual([q for q in range(16) if int(policy[f'tx-{q}/xps_cpus']) & (1 << f['server_cpu'])], [f['queue']])
            self.assertNotIn('irq', ctl.contract['flows']['udp64-rx-8'][0])

    def test_summary_keeps_invalid_eight_flow_trial_and_does_not_use_it_in_median(self):
        plan = run.trial_plan(['800M'], 1)
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp)
            for row in plan:
                count = row['streams']
                p = session / row['profile'] / 'run-01'
                p.mkdir(parents=True)
                analysis = dict(metrics=dict(receiver_gbps=.8, iperf_udp_loss_pct=0,
                    generator_load_status='PASS' if count == 4 else 'FAIL'),
                    flows=[dict(id=i, queue=i, irq_cpu=i) for i in range(count)],
                    queues=[dict(queue=i, rx_packets=10000, per_cpu={str(i): 1000}) for i in range(count)],
                    generator_check=dict(generator=dict(tx_queue_packets={str(i): 10000 if i<count else 0 for i in range(8)})))
                (p / 'analysis.json').write_text(json.dumps(analysis))
                (p / 'COMPLETE').write_text('unchanged')
            text = run.summarize(session, plan)
            data = json.loads((session / 'native-summary.json').read_text())
            self.assertEqual(data['groups'][0]['qualified_repeats'], 1)
            self.assertEqual(data['groups'][1]['qualified_repeats'], 0)
            self.assertIsNone(data['groups'][1]['receiver_mpps'])
            self.assertEqual(len(data['trials']), 2)
            self.assertIn('unavailable', text)
            self.assertEqual((session / 'udp64-rx-8/run-01/COMPLETE').read_text(), 'unchanged')

    def test_smoke_records_once_full_replays_and_executes_both_actual_per_flow_rates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'netbench.conf').write_text('OUTROOT=' + str(root / 'results') + '\n')
            original = root / 'network-contract.json'
            original.write_text('existing Xen reference must survive\n')
            calls = []
            class FakeController:
                def __init__(self, config, contract, record):
                    self.c, self.contract, self.record = config, contract, record
                    self.session = None
                def setup(self, label):
                    self.session = root / 'results' / label
                    self.session.mkdir(parents=True)
                    (self.session / 'session.json').write_text(json.dumps(dict(config=self.c, status='running')))
                def map_flows(self):
                    flows = [dict(id=i, queue=i, irq_cpu=i) for i in range(8)]
                    if self.record:
                        self.contract.update(schema=1, kind='baremetal-udp48', flows={'udp64-rx-8': flows})
                    return {'udp64-rx-4': flows[:4], 'udp64-rx-8': flows}
                def check(self, label):
                    pass
                def log(self, text):
                    pass
                def run_one(self, profile, flows, repeat):
                    calls.append((self.c['DURATION'], self.c['UDP_RATE'], len(flows), self.c['PERFC']))
                    p = self.session / profile / f'run-{repeat:02d}'
                    p.mkdir(parents=True)
                    count = len(flows)
                    data = dict(metrics=dict(receiver_gbps=int(self.c['UDP_RATE'][:-1]) * count / 1000,
                        iperf_udp_loss_pct=0, generator_load_status='PASS'), flows=flows,
                        queues=[dict(queue=i, rx_packets=10000, per_cpu={str(i): 1000}) for i in range(count)],
                        generator_check=dict(generator=dict(tx_queue_packets={str(i): 10000 if i<count else 0 for i in range(8)})))
                    (p / 'analysis.json').write_text(json.dumps(data))
                    (p / 'COMPLETE').write_text('complete')
                def finish(self):
                    pass
            with patch.object(run, 'ROOT', root), patch.object(run, 'NativeController', FakeController), \
                 patch.object(run.nb, 'hypervisor', return_value='baremetal'), patch.object(run.time, 'sleep'), \
                 patch.dict(os.environ, {'DURATION': '1', 'REPEATS': '1', 'BENCH_XEN_COUNTERS': '1'}), \
                 contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sys, 'argv', ['run-native.py', 'smoke', '--record', '--totals', '800M', '--duration', '10', '--repeats', '1']):
                    run.main()
                saved = (root / 'native-udp48-contract.json').read_bytes()
                with patch.object(sys, 'argv', ['run-native.py', 'full']):
                    run.main()
            self.assertEqual(calls[:2], [(10, '200M', 4, 'off'), (10, '100M', 8, 'off')])
            self.assertEqual(len(calls), 20)
            self.assertTrue(all(duration == 30 and perfc == 'off' for duration, rate, streams, perfc in calls[2:]))
            self.assertEqual((root / 'native-udp48-contract.json').read_bytes(), saved)
            self.assertEqual(original.read_text(), 'existing Xen reference must survive\n')
            report = json.loads((root / 'results/full/native-summary.json').read_text())
            self.assertEqual([g['qualified_repeats'] for g in report['groups']], [3] * 6)


if __name__ == '__main__':
    unittest.main()
