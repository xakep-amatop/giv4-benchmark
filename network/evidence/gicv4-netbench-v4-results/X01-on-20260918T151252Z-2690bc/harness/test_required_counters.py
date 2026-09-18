"""Offline counter checks; never query Xen, launch traffic, or contact SSH."""
import hashlib
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import Mock, mock_open, patch

import counters
import netbench
from required_counters import REQUIRED_COUNTERS, install_checks


def snapshot(raw, begin=1):
    totals, per_cpu, values = counters.parse(raw, 16)
    return dict(status='ok', totals=totals, per_cpu=per_cpu, values=values,
                boot_id='same-boot', query_begin=begin, query_end=begin + 0.1)


def full_output(value=0):
    return ''.join(f'{name:<35} T={value:10d}\n' for name in REQUIRED_COUNTERS)


class RequiredCountersTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='gicv4-required-counters-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.backend = types.SimpleNamespace(capture=counters.capture, delta=counters.delta)
        install_checks(self.backend)

    def capture_output(self, raw, side='preflight', rc=0, stderr='fixture diagnostic\n'):
        response = dict(rc=rc, stdout=raw, stderr=stderr, begin=10, end=11)
        # Use this existing file only to satisfy executable existence checks;
        # execute is mocked, so no program or Xen operation is invoked.
        with patch.object(counters, 'execute', return_value=response) as execute:
            result = self.backend.capture(self.root, side, True, binary=__file__, nr_cpus=16)
        execute.assert_called_once_with([__file__, '-f'], 10)
        self.assertEqual((self.root / f'xen-perfc.{side}.txt').read_text(), raw)
        self.assertEqual((self.root / f'xen-perfc.{side}.stderr').read_text(), stderr)
        self.assertEqual(json.loads((self.root / f'xen-perfc.{side}.json').read_text()), result)
        self.assertEqual(result['attempts'], [response])
        return result

    def test_required_names_match_standard_backend_without_gb_diagnostics(self):
        self.assertEqual(set(REQUIRED_COUNTERS), set(counters.INTERESTING))
        self.assertFalse(any(name.startswith('GB:') for name in REQUIRED_COUNTERS))

    def test_installation_is_idempotent(self):
        installed = self.backend.capture, self.backend.delta
        install_checks(self.backend)
        self.assertEqual((self.backend.capture, self.backend.delta), installed)

    def test_real_sparse_parser_success_becomes_unavailable_at_every_phase(self):
        raw = 'trap: wfi T=7\n'
        self.assertEqual(counters.parse(raw, 16)[0], {'trap: wfi': 7})
        for side in ('preflight', 'before', 'after'):
            with self.subTest(side=side):
                result = self.capture_output(raw, side)
                self.assertEqual(result['status'], 'unavailable')
                self.assertIn('#IPIs', result['missing_required_counters'])
                self.assertEqual(result['totals'], {'trap: wfi': 7})
                self.assertEqual(result['raw_sha256'], hashlib.sha256(raw.encode()).hexdigest())
                self.assertEqual((result['query_begin'], result['query_end']), (10, 11))

    def test_each_required_name_is_enforced(self):
        for name in REQUIRED_COUNTERS:
            with self.subTest(name=name):
                raw = ''.join(f'{other} T=0\n' for other in REQUIRED_COUNTERS if other != name)
                result = self.capture_output(raw)
                self.assertEqual(result['missing_required_counters'], [name])

    def test_successful_zero_counters_and_optional_diagnostics_preserve_raw(self):
        for extra in ('', 'GB: doorbell target observed blocked T=0\n'):
            with self.subTest(optional_diagnostics=bool(extra)):
                raw = full_output() + extra
                before = self.capture_output(raw, 'before')
                after = self.capture_output(raw, 'after')
                self.assertEqual(before['status'], 'ok')
                result = self.backend.delta(before, after, 1024)
                self.assertEqual(result['status'], 'ok')
                self.assertTrue(all(result['counts'][name] == 0 for name in REQUIRED_COUNTERS))

    def test_existing_capture_error_and_raw_are_preserved(self):
        result = self.capture_output('', rc=1, stderr='Tool ABI mismatch\n')
        self.assertEqual(result['status'], 'unavailable')
        self.assertIn('Tool ABI mismatch', result['error'])
        self.assertNotIn('missing_required_counters', result)

    def test_disjoint_real_snapshots_cannot_produce_successful_empty_delta(self):
        before = snapshot('trap: wfi T=1\n')
        after = snapshot('#IPIs T=2\n', 2)
        self.assertEqual(counters.delta(before, after, 1)['counts'], {})
        result = self.backend.delta(before, after, 1)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(set(result['snapshot_errors']), {'before', 'after'})

    def test_pair_with_unavailable_or_skipped_snapshot_is_rejected(self):
        good = snapshot(full_output())
        for status in ('unavailable', 'skipped'):
            for side in ('before', 'after'):
                with self.subTest(status=status, side=side):
                    pair = {'before': good, 'after': good}
                    pair[side] = dict(good, status=status)
                    result = self.backend.delta(pair['before'], pair['after'], 1)
                    self.assertEqual(result['status'], 'unavailable')
                    self.assertEqual(set(result['snapshot_errors']), {side})

    def test_incomplete_backend_delta_is_rejected(self):
        backend = types.SimpleNamespace(capture=counters.capture,
            delta=Mock(return_value=dict(status='ok', counts={})))
        install_checks(backend)
        good = snapshot(full_output())
        result = backend.delta(good, good, 1)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['missing_required_counters'], list(REQUIRED_COUNTERS))

    def test_boot_id_and_reset_guards_are_preserved(self):
        before = snapshot(full_output(2))
        for after, message in ((dict(before, boot_id='different'), 'boot IDs'),
                               (snapshot(full_output(1), 2), 'reset or wrap')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.backend.delta(before, after, 1)

    def controller(self):
        ctl = object.__new__(netbench.Controller)
        ctl.session = self.root
        (self.root / 'udp64-rx-4').mkdir()
        ctl.c = dict(DURATION=1, REPEATS=1, PERFC='required', XENPERF=__file__, COUNTER_SETTLE=0)
        ctl.iface = 'fixture0'
        ctl.hv = 'xen'
        ctl.mode = '1'
        ctl.physical_cpu_count = 16
        ctl.dut_ip = '192.0.2.1'
        ctl.gen_ip = '192.0.2.2'
        ctl.log = Mock()
        ctl.traffic = Mock()
        ctl.set_irq = Mock()
        return ctl

    def test_required_before_failure_prevents_controller_traffic(self):
        ctl = self.controller()
        response = dict(rc=0, stdout='trap: wfi T=7\n', stderr='', begin=1, end=2)
        with patch.object(netbench, 'counters', self.backend), \
             patch.object(counters, 'execute', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'Missing required standard Xen counters'):
                ctl.run_one('udp64-rx-4', [], 1)
        ctl.traffic.assert_not_called()
        run = self.root / 'udp64-rx-4' / 'run-01'
        self.assertTrue((run / 'FAILED.txt').exists())
        self.assertFalse((run / 'COMPLETE').exists())

    def test_required_preflight_failure_stops_before_generator_setup(self):
        ctl = self.controller()
        ctl.c.update(MIN_VCPUS=16, OUTROOT=str(self.root), DUT_IF=ctl.iface, DUT_IP=ctl.dut_ip)
        ctl.local_cpus = list(range(16))
        ctl.init_xen = Mock()
        ctl.init_ssh = Mock()
        address = json.dumps([{'addr_info': [{'scope': 'global', 'local': ctl.dut_ip}]}])
        response = dict(rc=0, stdout='trap: wfi T=7\n', stderr='', begin=1, end=2)
        with patch.object(netbench, 'counters', self.backend), \
             patch.object(netbench.os, 'geteuid', return_value=0), \
             patch.object(netbench, 'kernel_bench_running', return_value=False), \
             patch.object(netbench.agent, 'other_iperf', return_value=False), \
             patch.object(netbench.shutil, 'which', return_value='/fixture/tool'), \
             patch.object(netbench, 'open', mock_open(), create=True), \
             patch.object(netbench.fcntl, 'flock'), \
             patch.object(netbench, 'snapshot_harness'), \
             patch.object(netbench.agent, 'validate_iface', return_value=ctl.iface), \
             patch.object(netbench.agent, 'must', return_value=address), \
             patch.object(counters, 'execute', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'Missing required standard Xen counters'):
                ctl.setup('fixture-preflight', ['udp64-rx-4'], 'on')
        ctl.init_ssh.assert_not_called()
        ctl.traffic.assert_not_called()
        result = json.loads((ctl.session / 'xen-perfc.preflight.json').read_text())
        self.assertEqual(result['status'], 'unavailable')

    def test_required_after_failure_retains_results_without_complete_marker(self):
        ctl = self.controller()
        outputs = [dict(rc=0, stdout=full_output(), stderr='', begin=1, end=2),
                   dict(rc=0, stdout='trap: wfi T=7\n', stderr='', begin=3, end=4)]
        detail = {'metrics': {'receiver_bytes': 1024}}
        def analyze(run):
            (run / 'analysis.json').write_text(json.dumps(detail))
            return detail
        with patch.object(netbench, 'counters', self.backend), \
             patch.object(counters, 'execute', side_effect=outputs), \
             patch.object(netbench.metrics, 'analyze', side_effect=analyze), \
             patch.object(netbench.metrics, 'print_run'):
            with self.assertRaisesRegex(RuntimeError, 'required Xen counter pair is unavailable'):
                ctl.run_one('udp64-rx-4', [], 1)
        ctl.traffic.assert_called_once()
        run = self.root / 'udp64-rx-4' / 'run-01'
        self.assertTrue((run / 'analysis.json').exists())
        self.assertEqual(json.loads((run / 'xen-perfc.delta.json').read_text())['status'], 'unavailable')
        self.assertTrue((run / 'FAILED.txt').exists())
        self.assertFalse((run / 'COMPLETE').exists())


if __name__ == '__main__':
    unittest.main()
