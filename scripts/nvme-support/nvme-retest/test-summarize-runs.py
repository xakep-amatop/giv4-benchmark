#!/usr/bin/env python3
"""Small temporary fixtures only; no archives, host queries or workloads."""
import importlib.util
import csv
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

spec = importlib.util.spec_from_file_location('summarize', Path(__file__).with_name('summarize-runs.py'))
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def fixture(path, boot='boot1', mode='on', failed=False, repeats=2):
    plan = [{'repeat': r, 'case': ['4k', 1, 1]} for r in range(1, repeats+1)]
    write(path/'run.json', {'host': 'host', 'boot_id': boot,
          'target_identity': {'serial_normalized': 'vol0123', 'namespace': 'nvme1n1',
                              'bdf': '0001:24:00.0', 'target_path': '/dev/nvme1n1'},
          'args': {'block_id': 'B1', 'mode': mode,
          'scenario': 'normal', 'expected_serial': 'vol0123', 'target': '/dev/disk/by-id/volume',
          'cpus': '1', 'irq_cpus': '1', 'size': '4294967296', 'runtime': 180}, 'plan': plan})
    write(path/('failed.json' if failed else 'complete.json'), {'error': 'bad final identity'} if failed else
          {'status': 'workloads_and_automatic_checks_passed'})
    for i in range(1, repeats+1):
        case = path/f'{i:03d}-r{i}-4k-1-1'
        latency = {'mean': i*1000, 'percentile': {'50.000000': i*500, '99.000000': i*990, '99.990000': i*999}}
        write(case/'summary.json', {'groups': [{'total_ios': 10000*i, 'runtime': 180000, 'iops': i*100,
              'slat_ns': latency, 'clat_ns': latency, 'lat_ns': latency, 'iodepth_level': {'1': 100.0}}]})
        write(case/'target-irq-evidence.json', {'total_irqs': i*11000, 'errors': [],
              'data_irqs': {'33': {'by_cpu': {'0': 0, '1': i*11000}}}})


class SummarizerTests(unittest.TestCase):
    def test_cli_outputs_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root/'run')
            command = [sys.executable, str(Path(s.__file__)), str(root/'run'), '--output', str(root/'output')]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with (root/'output/per-repeat.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]['target_serial'], 'vol0123')
            self.assertEqual(rows[0]['slat_p99_ns'], '990')
            self.assertEqual(json.loads((root/'output/per-boot-medians.json').read_text())['per_repeat_rows'], 2)
            second = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn('Refusing to overwrite', second.stderr)

    def test_per_repeat_metrics_and_within_boot_median(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(Path(tmp))
            rows = s.collect_run(Path(tmp))
            self.assertEqual(rows[0]['slat_p99_ns'], 990)
            self.assertEqual(rows[0]['p99_99_expected_upper_tail_samples'], 1)
            self.assertEqual(rows[0]['target_irq_by_cpu']['1'], 11000)
            result = s.boot_medians(rows)['boots'][0]
            self.assertEqual(result['independent_boot_count'], 1)
            self.assertEqual(result['median_of_repeat_values']['iops']['median'], 150)
            self.assertIn('NOT pooled', result['note'])

    def test_distinct_boots_modes_and_controls_are_not_pooled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root/'a'); fixture(root/'b', boot='boot2'); fixture(root/'c', mode='off')
            fixture(root/'d')
            run = json.loads((root/'d/run.json').read_text()); run['args']['cpus'] = '2'
            write(root/'d/run.json', run)
            rows = [r for p in root.iterdir() for r in s.collect_run(p)]
            self.assertEqual(len(s.boot_medians(rows)['boots']), 4)

    def test_same_boot_multiple_runs_still_one_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root/'a'); fixture(root/'b')
            result = s.boot_medians(s.collect_run(root/'a') + s.collect_run(root/'b'))['boots']
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]['included_case_groups'], 4)
            self.assertEqual(result[0]['independent_boot_count'], 1)

    def test_same_boot_changed_ebs_provisioning_is_not_pooled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, iops in [('a', 3000), ('b', 6000)]:
                fixture(root/name)
                run = json.loads((root/name/'run.json').read_text())
                run['ebs_metadata'] = {'volume_id': 'vol0123', 'iops': iops, 'type': 'gp3'}
                write(root/name/'run.json', run)
            result = s.boot_medians(s.collect_run(root/'a') + s.collect_run(root/'b'))['boots']
            self.assertEqual(len(result), 2)
            self.assertEqual({b['control_signature']['ebs_metadata']['iops'] for b in result}, {3000, 6000})

    def test_failed_suite_retains_metrics_excludes_all_medians(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(Path(tmp), failed=True)
            rows = s.collect_run(Path(tmp))
            self.assertEqual(rows[0]['iops'], 100)
            self.assertEqual(rows[0]['run_status'], 'failed')
            self.assertEqual(s.boot_medians(rows)['boots'], [])

    def test_irq_failure_retained_and_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root)
            write(root/'001-r1-4k-1-1/target-irq-evidence.json', {'total_irqs': 100, 'errors': ['wrong CPU']})
            rows = s.collect_run(root)
            self.assertFalse(rows[0]['eligible_for_boot_median'])
            self.assertIn('wrong CPU', rows[0]['exclusion_reasons'])
            self.assertEqual(s.boot_medians(rows)['boots'][0]['included_case_groups'], 1)

    def test_missing_case_and_missing_latency_remain_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root, repeats=1)
            run = json.loads((root/'run.json').read_text()); run['plan'].append({'repeat': 2, 'case': ['4k', 1, 1]})
            write(root/'run.json', run)
            data = json.loads((root/'001-r1-4k-1-1/summary.json').read_text()); del data['groups'][0]['slat_ns']
            write(root/'001-r1-4k-1-1/summary.json', data)
            rows = s.collect_run(root)
            self.assertIsNone(rows[0]['slat_p99_ns'])
            self.assertEqual(rows[1]['case_status'], 'not_run')
            self.assertFalse(rows[1]['eligible_for_boot_median'])

    def test_conflicting_terminal_markers_and_missing_boot_exclude(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root)
            write(root/'failed.json', {'error': 'conflict'})
            self.assertEqual(s.boot_medians(s.collect_run(root))['boots'], [])
            (root/'failed.json').unlink()
            run = json.loads((root/'run.json').read_text()); del run['boot_id']; write(root/'run.json', run)
            self.assertEqual(s.boot_medians(s.collect_run(root))['boots'], [])

    def test_invalid_run_json_keeps_diagnostic_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'run.json').write_text('{invalid')
            rows = s.collect_run(root)
            self.assertEqual(rows[0]['case_status'], 'invalid_run_metadata')
            self.assertEqual(s.boot_medians(rows)['excluded_rows'], 1)

    def test_actual_serial_preferred_and_expected_fallback_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); fixture(root)
            run = json.loads((root/'run.json').read_text()); run['args']['expected_serial'] = 'vol-other'
            write(root/'run.json', run)
            self.assertEqual(s.collect_run(root)[0]['target_serial'], 'vol0123')
            del run['target_identity']; write(root/'run.json', run)
            rows = s.collect_run(root)
            self.assertEqual(rows[0]['target_serial'], 'vol-other')
            self.assertIn('expected_serial only', rows[0]['target_serial_source'])
            self.assertFalse(rows[0]['eligible_for_boot_median'])


if __name__ == '__main__':
    unittest.main()
