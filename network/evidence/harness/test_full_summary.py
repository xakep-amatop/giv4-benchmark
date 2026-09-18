"""Offline summary tests; saved benchmark evidence is never modified."""
import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import full_summary as summary

ARCHIVE = Path(__file__).resolve().parent.parent / 'aws-fixed-network-20260918/evidence/gicv4-netbench-v4-results/B01-off-20260918T095100Z-c8d2d9'


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='gicv4-full-summary-')
        self.addCleanup(self.temp.cleanup)
        self.session = Path(self.temp.name)
        self.save('session.json', dict(profiles=list(summary.PROFILES), gicv4_direct_lpi='1',
                  config=dict(REPEATS=2, UDP_LENGTH=64, PERFC='required'),
                  xen_command_line='vwfi=trap gic_bench_counters=0'))
        (self.session / 'xl-info.txt').write_text('build_id : verified-build\n')

    def save(self, name, data):
        path = self.session / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def evidence(self, profile='udp64-rx-4', repeat=1):
        prefix = f'{profile}/run-{repeat:02d}/'
        count = 1 if profile == 'tcp-rx-1' else 4
        flows = [dict(id=i, queue=q, irq_cpu=i, server_cpu=i, gen_cpu=i + 8,
                      client_cpu_util=dict(host_total=45 + i), server_cpu_util=dict(host_total=80 + i))
                 for i, q in enumerate((10, 14, 0, 4)[:count])]
        analysis = dict(metrics=dict(receiver_bytes=1024 ** 3, receiver_gbps=.9, ena_rx_pps_envelope=1700000,
                        iperf_udp_loss_pct=10, tcp_retransmits=0, dom0_cpu_s_per_gib=25), flows=flows,
                        queues=[dict(queue=f['queue'], rx_packets=10000, per_cpu={str(f['irq_cpu']): 9000, '15': 0}) for f in flows],
                        generator_check=dict(load_status='PASS', generator=dict(tx_queue_packets={str(q): 10000 if q < count else 0 for q in range(8)})))
        self.save(prefix + 'analysis.json', analysis)
        self.save(prefix + 'dut.before.json', dict(boot_id='verified-boot'))
        self.save(prefix + 'xen-perfc.delta.json', dict(status='ok', counts={'#IPIs': 300, 'LPI: doorbell': 0}, snapshot_midpoint_interval_s=31.25))
        (self.session / prefix / 'COMPLETE').write_text('original marker\n')
        return prefix, analysis

    def test_keeps_every_repeat_and_reports_failed_load_separately(self):
        prefix, _ = self.evidence()
        (self.session / prefix / 'LOAD_INVALID').write_text('original qualification\n')
        failure = self.session / 'tcp-rx-4/run-01/FAILED.txt'
        failure.parent.mkdir(parents=True)
        failure.write_text('required counter missing\n')
        before = {p: p.read_bytes() for p in self.session.rglob('*') if p.is_file()}
        result = summary.write_summary(self.session)
        self.assertEqual(len(result['trials']), 6)
        udp = next(r for r in result['trials'] if r['profile'] == 'udp64-rx-4' and r['repeat'] == 1)
        self.assertEqual((udp['completion'], udp['load_status']), ('complete', 'FAIL'))
        tcp = next(r for r in result['trials'] if r['profile'] == 'tcp-rx-4' and r['repeat'] == 1)
        self.assertEqual(tcp['completion'], 'FAILED')
        self.assertEqual(result['trials'][0]['completion'], 'not run')
        self.assertEqual(result['build_id'], 'verified-build')
        self.assertEqual(result['boot_ids'], ['verified-boot'])
        self.assertEqual(result['gic_bench_counters'], '0')
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def test_counter_values_zero_missing_and_disabled_gate_remain_distinct(self):
        self.evidence()
        result = summary.write_summary(self.session)
        row = result['trials'][4]
        self.assertEqual(row['counters']['#IPIs'], dict(raw=300, per_receiver_gib=300))
        self.assertEqual(row['counters']['LPI: doorbell'], dict(raw=0, per_receiver_gib=0))
        self.assertEqual(row['counters']['LPI: traps'], dict(raw=None, per_receiver_gib=None))
        self.assertEqual(row['counter_interval_s'], 31.25)
        self.assertAlmostEqual(row['receiver_app_mpps'], .9 * 1000 / 512)
        self.assertEqual(row['receiver_ena_mpps'], 1.7)
        self.assertEqual(row['process_cpu'][0]['sender_pct'], 45)
        self.assertEqual(row['dut_placement']['status'], 'consistent')
        text = (self.session / 'full-summary.md').read_text()
        self.assertIn('Standard perfc counters remain meaningful with gic_bench_counters=0', text)
        self.assertIn('diagnostic query envelope', text)
        self.assertIn('unavailable', text)
        self.assertNotRegex(text, r'\d{4}-\d{2}-\d{2}')

    def test_invalid_counter_pair_is_not_reported_as_valid_zero(self):
        prefix, _ = self.evidence('tcp-rx-1')
        self.save(prefix + 'xen-perfc.delta.json', dict(status='unavailable', counts={'#IPIs': 0}))
        result = summary.write_summary(self.session)['trials'][0]
        self.assertIsNone(result['counters']['#IPIs']['raw'])
        self.assertIsNone(result['receiver_app_mpps'])
        self.assertEqual(result['generator_tx']['status'], 'consistent')

    def test_tx_drift_and_rx_irq_drift_are_visible_without_reclassifying_load(self):
        prefix, analysis = self.evidence('tcp-rx-4')
        analysis['generator_check']['load_status'] = 'UNRATED'
        analysis['generator_check']['generator']['tx_queue_packets'] = {str(q): 30000 if q == 6 else 10000 if q == 0 else 0 for q in range(8)}
        analysis['queues'][0]['per_cpu']['15'] = 1
        self.save(prefix + 'analysis.json', analysis)
        result = summary.write_summary(self.session)['trials'][2]
        self.assertEqual(result['generator_tx']['status'], 'DRIFT')
        self.assertEqual(result['dut_placement']['status'], 'DRIFT')
        self.assertEqual(result['dut_placement']['outside_target_irq'], 1)
        self.assertEqual(result['load_status'], 'UNRATED')
        self.assertIn('q6=30000', (self.session / 'full-summary.md').read_text())
        self.assertIn('isolated GICv4 effect', (self.session / 'full-summary.md').read_text())

    def test_missing_or_reset_queue_evidence_is_unavailable(self):
        for packets in (None, {}, {'0': 0}, {'0': -1}, {'0': 100, '1': 100}):
            self.assertEqual(summary.tx_audit(packets, 4)['status'], 'unavailable')
        _, analysis = self.evidence()
        changed = copy.deepcopy(analysis)
        del changed['queues'][0]['per_cpu']['0']
        self.assertEqual(summary.rx_audit(changed)['status'], 'unavailable')
        analysis['queues'][0]['rx_packets'] = 0
        self.assertEqual(summary.rx_audit(analysis)['status'], 'DRIFT')

    def test_malformed_analysis_retains_failed_repeat(self):
        path = self.session / 'tcp-rx-1/run-01'
        path.mkdir(parents=True)
        (path / 'analysis.json').write_text('{invalid')
        (path / 'FAILED.txt').write_text('bad analysis\n')
        row = summary.write_summary(self.session)['trials'][0]
        self.assertEqual(row['completion'], 'FAILED')
        self.assertIsNone(row['receiver_gbps'])
        self.assertTrue(any('analysis.json:' in w for w in row['warnings']))

    @unittest.skipUnless(ARCHIVE.exists(), 'optional archived full-suite fixture is outside the bundle')
    def test_actual_archived_trials_preserve_tcp_queue_drift_and_udp_placement(self):
        for profile in summary.PROFILES:
            target = self.session / profile / 'run-01'
            target.mkdir(parents=True)
            for name in ('analysis.json', 'meta.json', 'dut.before.json', 'COMPLETE'):
                shutil.copyfile(ARCHIVE / profile / 'run-01' / name, target / name)
            self.save(f'{profile}/run-01/xen-perfc.delta.json', dict(status='ok', counts={'#IPIs': 700}))
        rows = [r for r in summary.write_summary(self.session)['trials'] if r['repeat'] == 1]
        self.assertEqual([r['generator_tx']['status'] for r in rows], ['DRIFT', 'DRIFT', 'consistent'])
        self.assertEqual([r['dut_placement']['status'] for r in rows], ['consistent'] * 3)
        self.assertGreater(rows[1]['process_cpu'][0]['sender_pct'], 0)
        for row in rows:
            self.assertEqual(row['counters']['#IPIs']['raw'], 700)
            self.assertGreater(row['counters']['#IPIs']['per_receiver_gib'], 0)


if __name__ == '__main__':
    unittest.main()
