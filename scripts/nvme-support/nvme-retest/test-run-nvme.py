#!/usr/bin/env python3
"""NVMe suite tests with fake interrupts, fio JSON and mocked execution only."""
from contextlib import ExitStack, redirect_stdout
import copy
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('run_nvme', Path(__file__).with_name('run-nvme.py'))
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)


IDENTITY = {'ready': True, 'identity_ok': True, 'errors': [], 'readiness_errors': [],
            'target': {'kind': 'block', 'path': '/dev/nvme9n1', 'requested_path': '/dev/nvme9n1',
                       'major_minor': '259:7', 'block_name': 'nvme9n1', 'stat_size': 0,
                       'inode': 77, 'mtime_ns': 123},
            'namespace': {'name': 'nvme9n1', 'size': '8192', 'nsid': '1'},
            'controller': {'name': 'nvme9', 'serial_normalized': 'vol0123456789abcdef0'},
            'pci': {'bdf': '0001:04:00.0', 'driver': 'nvme',
                    'msi_irqs': {'60': 'msix', '61': 'msix', '62': 'msix'}},
            'queue': {'limits': {'nr_requests': '256'}, 'hardware_contexts': {'0': {'nr_tags': '2'}}},
            'module_parameters': {'nvme.io_queue_depth': '2'}}


def interrupts(rows):
    # Non-contiguous CPU IDs ensure parsing does not confuse columns with IDs.
    return '             CPU0       CPU2\n' + '\n'.join(
        f' {irq}: {counts[0]} {counts[1]} ITS-MSI 000 Edge {label}'
        for irq, counts, label in rows) + '\n'


def fio_result():
    return {'jobs': [{'error': 0, 'read': {'iops': 1000.5, 'bw_bytes': 4098048,
                'total_ios': 12345, 'runtime': 10000,
                'slat_ns': {'mean': 200, 'percentile': {'99.000000': 500}},
                'clat_ns': {'mean': 2000, 'percentile': {'99.990000': 9000}},
                'lat_ns': {'mean': 2200, 'percentile': {'99.990000': 9500}}},
            'write': {'total_ios': 0, 'io_bytes': 0}, 'trim': {'total_ios': 0},
            'iodepth_level': {'1': 91.5, '2': 8.5}, 'iodepth_submit': {'4': 100.0},
            'iodepth_complete': {'4': 100.0}, 'usr_cpu': 1.5, 'sys_cpu': 3.5, 'ctx': 999}],
            'disk_util': [{'name': 'nvme9n1', 'read_ios': 12345, 'util': 70.0}]}


class IRQTests(unittest.TestCase):
    def setUp(self):
        self.affinity = {str(n): {'effective_affinity_list': '0'} for n in (60, 61, 62, 99)}

    def evidence(self, first, last, expected=None, before=None, after=None):
        return suite.irq_evidence(interrupts(first), interrupts(last), IDENTITY,
            {0} if expected is None else expected,
            self.affinity if before is None else before, self.affinity if after is None else after)

    def test_only_bdf_owned_target_data_irqs_count(self):
        first = [('60', (10, 0), 'nvme9q0'), ('61', (20, 0), 'nvme9q1'),
                 ('62', (30, 0), 'nvme10q1'), ('99', (40, 0), 'nvme9q2')]
        last = [('60', (1010, 0), 'nvme9q0'), ('61', (27, 0), 'nvme9q1'),
                ('62', (1030, 0), 'nvme10q1'), ('99', (1040, 0), 'nvme9q2')]
        value = self.evidence(first, last)
        self.assertEqual(value['total_irqs'], 7)
        self.assertEqual(set(value['data_irqs']), {'61'})
        self.assertEqual(value['errors'], [])

    def test_actual_wrong_cpu_delivery_rejected_despite_declared_affinity(self):
        value = self.evidence([('61', (10, 0), 'nvme9q1')], [('61', (10, 2), 'nvme9q1')])
        self.assertEqual(value['data_irqs']['61']['by_cpu'], {0: 0, 2: 2})
        self.assertIn('outside declared', ' '.join(value['errors']))

    def test_counter_reset_rejected(self):
        value = self.evidence([('61', (10, 0), 'nvme9q1')], [('61', (1, 0), 'nvme9q1')])
        self.assertIn('counter reset', ' '.join(value['errors']))

    def test_no_target_progress_rejected_even_when_admin_advances(self):
        value = self.evidence([('60', (10, 0), 'nvme9q0'), ('61', (10, 0), 'nvme9q1')],
                              [('60', (20, 0), 'nvme9q0'), ('61', (10, 0), 'nvme9q1')])
        self.assertIn('No target', ' '.join(value['errors']))

    def test_missing_or_broad_effective_mask_rejected_for_active_queue(self):
        for after in ({}, {'61': {'effective_affinity_list': '0,2'}}):
            with self.subTest(after=after):
                value = self.evidence([('61', (1, 0), 'nvme9q1')], [('61', (2, 0), 'nvme9q1')], after=after)
                self.assertIn('effective affinity', ' '.join(value['errors']))

    def test_inactive_queue_wide_mask_does_not_invalidate_active_queue(self):
        before = copy.deepcopy(self.affinity)
        before['62']['effective_affinity_list'] = '0,2'
        value = self.evidence([('61', (1, 0), 'nvme9q1'), ('62', (10, 0), 'nvme9q2')],
                              [('61', (2, 0), 'nvme9q1'), ('62', (10, 0), 'nvme9q2')], before=before, after=before)
        self.assertEqual(value['errors'], [])

    def test_disappearing_data_irq_rejected_even_when_other_queue_advances(self):
        value = self.evidence([('61', (1, 0), 'nvme9q1'), ('62', (10, 0), 'nvme9q2')],
                              [('61', (2, 0), 'nvme9q1')])
        self.assertTrue(value['errors'], 'A target data IRQ disappeared during the counter window')

    def test_relabelled_data_irq_rejected_even_when_other_queue_advances(self):
        value = self.evidence([('61', (1, 0), 'nvme9q1'), ('62', (10, 0), 'nvme9q2')],
                              [('61', (2, 0), 'nvme9q1'), ('62', (11, 0), 'nvme10q2')])
        self.assertTrue(value['errors'], 'An owned data IRQ changed controller identity')


class SummaryTests(unittest.TestCase):
    def test_preserves_all_latency_components_and_depth_distributions(self):
        source = fio_result()
        summary = suite.fio_summary(source)
        group = summary['groups'][0]
        for field in ('slat_ns', 'clat_ns', 'lat_ns'):
            self.assertEqual(group[field], source['jobs'][0]['read'][field])
        for field in ('iodepth_level', 'iodepth_submit', 'iodepth_complete'):
            self.assertEqual(group[field], source['jobs'][0][field])
        self.assertEqual(summary['disk_util'], source['disk_util'])
        self.assertAlmostEqual(group['p99_99_expected_upper_tail_samples'], 1.2345)

    def test_rejects_fio_error_empty_job_or_no_reads(self):
        cases = [{}, {'jobs': []}, fio_result(), fio_result()]
        cases[2]['jobs'][0]['error'] = 5
        cases[3]['jobs'][0]['read']['total_ios'] = 0
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    suite.fio_summary(data)

    def test_rejects_write_or_trim_by_count_or_bytes(self):
        for direction in ('write', 'trim'):
            for field in ('total_ios', 'io_bytes'):
                with self.subTest(direction=direction, field=field):
                    data = fio_result()
                    data['jobs'][0][direction][field] = 1
                    with self.assertRaises(ValueError):
                        suite.fio_summary(data)


class IdleModeTests(unittest.TestCase):
    def test_missing_vwfi_means_default_trap(self):
        self.assertEqual(suite.check_idle_mode('xen_commandline : iommu=no gicv4_direct_lpi=1\n', 'trap'), 'trap')

    def test_explicit_native_and_trap(self):
        for value in ('native', 'trap'):
            self.assertEqual(suite.check_idle_mode(f'xen_commandline : vwfi={value}\n', value), value)

    def test_duplicate_bare_invalid_and_mismatched_vwfi_rejected(self):
        for command in ('vwfi', 'vwfi=invalid', 'vwfi=trap vwfi=trap', 'vwfi=trap vwfi=native', 'vwfi=native'):
            with self.subTest(command=command):
                with self.assertRaises(ValueError):
                    suite.check_idle_mode('xen_commandline : ' + command + '\n', 'trap')

    def test_missing_or_duplicate_xen_commandline_rejected(self):
        for data in ('', 'xen_commandline : vwfi=trap\nxen_commandline : vwfi=trap\n'):
            with self.assertRaises(ValueError):
                suite.check_idle_mode(data, 'trap')


class MainTests(unittest.TestCase):
    def argv(self, target, output, *extra):
        return ['run-nvme.py', '--target', str(target), '--expected-serial', 'vol-0123456789abcdef0',
                '--mode', 'off', '--label', 'test', '--block-id', 'B01', '--scenario', 'normal',
                '--cpus', '0', '--irq-cpus', '0', '--case', '4k:1:1', '--size', '4K',
                '--runtime', '1', '--warmup', '0', '--repeats', '1', '--output-parent', str(output), *extra]

    def test_dry_run_has_no_host_queries_processes_or_output_writes(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            out = Path(temp) / 'not-created'
            output = io.StringIO()
            for module, attribute in ((suite.base, 'validate'), (suite.base, 'read'),
                    (suite.base, 'facts'), (suite.base, 'run'), (suite.preflight, 'identify_target'),
                    (suite.preflight, 'capture_facts'), (suite.subprocess, 'Popen'),
                    (suite.subprocess, 'run'), (suite.os, 'sched_getaffinity')):
                stack.enter_context(patch.object(module, attribute, side_effect=AssertionError('Host query in dry-run')))
            stack.enter_context(patch.object(suite.sys, 'argv', self.argv('/nonexistent/device', out, '--dry-run')))
            with redirect_stdout(output):
                suite.main()
            data = json.loads(output.getvalue())
            self.assertEqual(data['args']['target'], '/nonexistent/device')
            self.assertFalse(data['opens_target_for_writes'])
            self.assertFalse(data['changes_irq_or_xen_affinity'])
            self.assertFalse(out.exists())

    def test_stable_identity_ignores_alias_but_detects_queue_or_parameter_changes(self):
        first = copy.deepcopy(IDENTITY)
        second = copy.deepcopy(IDENTITY)
        second['target']['requested_path'] = '/dev/disk/by-id/nvme-volume'
        self.assertEqual(suite.identity_key(first), suite.identity_key(second))
        second['queue']['hardware_contexts']['0']['nr_tags'] = '64'
        self.assertNotEqual(suite.identity_key(first), suite.identity_key(second))
        second = copy.deepcopy(first)
        second['module_parameters']['nvme.io_queue_depth'] = '64'
        self.assertNotEqual(suite.identity_key(first), suite.identity_key(second))

    def test_stop_signal_raises_to_trigger_worker_cleanup(self):
        with patch.object(suite.signal, 'signal') as signals:
            with self.assertRaises(InterruptedError):
                suite.stop_signal(suite.signal.SIGTERM, None)
        self.assertEqual({args.args[0] for args in signals.call_args_list},
                         {suite.signal.SIGTERM, suite.signal.SIGHUP})
        self.assertTrue(all(call.args[1] == suite.signal.SIG_IGN for call in signals.call_args_list))

    def test_invalid_observer_affinity_fails_before_any_affinity_change(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            target = root / 'target'
            target.write_text('fixture')
            stack.enter_context(patch.object(suite.sys, 'argv', self.argv(target, root / 'out', '--observer-cpus', '3')))
            stack.enter_context(patch.object(suite.base, 'validate'))
            stack.enter_context(patch.object(suite.os, 'sched_getaffinity', return_value={0, 2}))
            change = stack.enter_context(patch.object(suite.os, 'sched_setaffinity'))
            stack.enter_context(patch.object(suite.preflight, 'identify_target', side_effect=AssertionError('Preflight should not run')))
            with self.assertRaisesRegex(ValueError, 'Observer CPUs are unavailable'):
                suite.main()
            change.assert_not_called()
            self.assertFalse((root / 'out').exists())

    def test_full_mocked_main_handles_symlink_target_paths_metadata_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            target = root / 'actual-target'
            target.write_bytes(b'fixture only')
            alias = root / 'by-id-ebs'
            alias.symlink_to(target)
            metadata = root / 'ebs.json'
            metadata.write_text(json.dumps({'volume_id': 'vol-0123456789abcdef0', 'type': 'gp3'}))
            out = root / 'runs'
            real_read = suite.base.read
            calls = []

            def read(path):
                if str(path) == '/sys/devices/system/cpu/online':
                    return '0,2'
                if str(path) == '/proc/sys/kernel/random/boot_id':
                    return 'fake-boot'
                return real_read(path)

            def identity(path, expected):
                value = copy.deepcopy(IDENTITY)
                value['target']['requested_path'] = str(path)
                value['target']['path'] = str(Path(path).resolve())
                return value

            def facts(directory, args):
                directory.mkdir()
                (directory / 'xl-info.stdout').write_text('xen_commandline : iommu=no gicv4_direct_lpi=0\n')

            def capture(directory, value, **kwargs):
                directory.mkdir()
                (directory / 'preflight.json').write_text(json.dumps(value))

            def counter_snapshot(directory, iface=None):
                directory.mkdir()
                count = 10 if directory.name == 'before' else 15
                (directory / 'interrupts').write_text(interrupts([('61', (count, 0), 'nvme9q1')]))
                (directory / 'irq-affinity.json').write_text(json.dumps({'61': {'effective_affinity_list': '0'}}))

            def fake_run(argv, directory, name, *args):
                calls.append(argv)
                if name in ('workload', 'warmup'):
                    self.assertEqual(argv[0], 'fio')
                    self.assertIn('--readonly', argv)
                    self.assertIn('--allow_file_create=0', argv)
                    self.assertIn('--rw=randread', argv)
                    self.assertIn('--filename=' + str(target), argv)
                    output = next(value.split('=', 1)[1] for value in argv if value.startswith('--output='))
                    Path(output).write_text(json.dumps(fio_result()))
                return ''

            stack.enter_context(patch.object(suite.sys, 'argv', self.argv(alias, out, '--ebs-metadata', str(metadata), '--observer-cpus', '2')))
            stack.enter_context(patch.object(suite.base, 'validate'))
            stack.enter_context(patch.object(suite.base, 'read', side_effect=read))
            stack.enter_context(patch.object(suite.base, 'facts', side_effect=facts))
            stack.enter_context(patch.object(suite.base, 'record_mode_evidence', return_value={'role': 'dom0'}))
            stack.enter_context(patch.object(suite.preflight, 'identify_target', side_effect=identity))
            stack.enter_context(patch.object(suite.preflight, 'capture_facts', side_effect=capture))
            stack.enter_context(patch.object(suite.base, 'counter_snapshot', side_effect=counter_snapshot))
            stack.enter_context(patch.object(suite.base, 'run', side_effect=fake_run))
            stack.enter_context(patch.object(suite.subprocess, 'Popen', side_effect=AssertionError('Real process forbidden')))
            stack.enter_context(patch.object(suite.os, 'sched_getaffinity', return_value={0, 2}))
            affinities = stack.enter_context(patch.object(suite.os, 'sched_setaffinity'))
            stack.enter_context(patch.object(suite.signal, 'getsignal', return_value='original-handler'))
            signals = stack.enter_context(patch.object(suite.signal, 'signal'))
            with redirect_stdout(io.StringIO()):
                suite.main()
            directories = list(out.iterdir())
            self.assertEqual(len(directories), 1)
            run = directories[0]
            self.assertTrue((run / 'complete.json').is_file())
            self.assertFalse((run / 'failed.json').exists())
            saved = json.loads((run / 'run.json').read_text())
            self.assertEqual(saved['args']['target'], str(target))
            self.assertEqual(saved['args']['ebs_metadata'], str(metadata))
            self.assertEqual(saved['ebs_metadata']['volume_id'], 'vol-0123456789abcdef0')
            self.assertIn('complete.json', (run / 'SHA256SUMS').read_text())
            self.assertEqual(len([argv for argv in calls if argv[0] == 'fio']), 1)
            self.assertEqual(target.read_bytes(), b'fixture only')
            self.assertEqual([call.args for call in affinities.call_args_list], [(0, {2}), (0, {0, 2})])
            self.assertEqual([call.args[1] for call in signals.call_args_list][-2:], ['original-handler'] * 2)
            # Simulate TERM propagating from the workload runner. The suite must
            # preserve failure evidence and restore observer/signal state too.
            with patch.object(suite.base, 'run', side_effect=InterruptedError('fake TERM during workload')):
                with redirect_stdout(io.StringIO()), self.assertRaises(InterruptedError):
                    suite.main()
            failed = next(path for path in out.iterdir() if path != run)
            self.assertTrue((failed / 'failed.json').is_file())
            self.assertFalse((failed / 'complete.json').exists())
            self.assertIn('fake TERM', (failed / 'failed.json').read_text())
            self.assertIn('failed.json', (failed / 'SHA256SUMS').read_text())
            self.assertEqual([call.args for call in affinities.call_args_list][-2:], [(0, {2}), (0, {0, 2})])
            self.assertEqual([call.args[1] for call in signals.call_args_list][-2:], ['original-handler'] * 2)


if __name__ == '__main__':
    unittest.main()
