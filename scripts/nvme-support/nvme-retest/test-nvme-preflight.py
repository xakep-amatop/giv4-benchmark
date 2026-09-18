#!/usr/bin/env python3
"""Metadata-only tests: temporary files and fake sysfs; no block device access."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('nvme_preflight', Path(__file__).with_name('nvme-preflight.py'))
nvme = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nvme)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.sys = self.base / 'sys'
        self.pci = self.sys / 'devices/pci0001:00/0001:00:00.0/0001:04:00.0'
        self.ctrl = self.pci / 'nvme/nvme9'
        self.ns = self.ctrl / 'nvme9n1'
        self.ns.mkdir(parents=True)
        (self.sys / 'dev/block').mkdir(parents=True)
        (self.sys / 'dev/block/259:7').symlink_to(self.ns)
        self.put(self.ns / 'dev', '259:7')
        self.put(self.ns / 'size', '10485760')
        self.put(self.ns / 'nsid', '1')
        self.put(self.ctrl / 'serial', 'vol0123456789abcdef0 ')
        self.put(self.ctrl / 'model', 'Amazon Elastic Block Store')
        self.put(self.ctrl / 'transport', 'pcie')
        self.put(self.ctrl / 'state', 'live')
        self.put(self.ctrl / 'queue_count', '17')
        self.put(self.ctrl / 'sqsize', '1')
        driver = self.sys / 'bus/pci/drivers/nvme'
        driver.mkdir(parents=True)
        (self.pci / 'driver').symlink_to(driver)
        self.put(self.pci / 'msi_irqs/62', 'msix')
        self.put(self.ns / 'queue/logical_block_size', '512')
        self.put(self.ns / 'queue/physical_block_size', '4096')
        self.put(self.ns / 'queue/nr_requests', '256')
        self.put(self.ns / 'mq/0/nr_tags', '2')
        self.put(self.ns / 'mq/0/cpu_list', '0-7')
        self.put(self.sys / 'module/nvme/parameters/io_queue_depth', '2')
        self.target = self.base / 'target'
        self.target.write_bytes(b'A' * 4096)
        self.expected = 'vol-0123456789abcdef0'

    @staticmethod
    def put(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + '\n')

    def target_stat(self, path, *, kind='block', minor=7, blocks=None):
        real = os.stat(path)
        return SimpleNamespace(st_mode=(stat.S_IFBLK if kind == 'block' else stat.S_IFREG) | 0o600,
            st_dev=os.makedev(259, minor), st_rdev=os.makedev(259, minor),
            st_size=real.st_size, st_ino=real.st_ino, st_mtime_ns=real.st_mtime_ns,
            st_blocks=real.st_blocks if blocks is None else blocks)

    def identify(self, *, expected='default', kind='block', minor=7, blocks=None, **kwargs):
        serial = self.expected if expected == 'default' else expected
        return nvme.identify_target(self.target, serial, sys_root=self.sys,
            stat_fn=lambda path: self.target_stat(path, kind=kind, minor=minor, blocks=blocks), **kwargs)

    def marker(self, **changes):
        st = self.target.stat()
        content = {'path': str(self.target.resolve()), 'size': st.st_size,
                   'inode': st.st_ino, 'mtime_ns': st.st_mtime_ns, 'method': nvme.MARKER_METHOD}
        content.update(changes)
        Path(str(self.target) + '.initialized.json').write_text(json.dumps(content))

    def test_raw_identity_uses_major_minor_and_ebs_serial_not_nvme_index(self):
        report = self.identify()
        self.assertTrue(report['ready'], report)
        self.assertEqual(report['namespace']['name'], 'nvme9n1')
        self.assertEqual(report['controller']['name'], 'nvme9')
        self.assertEqual(report['pci']['bdf'], '0001:04:00.0')
        self.assertEqual(report['pci']['msi_irqs'], {'62': 'msix'})
        self.assertEqual(report['module_parameters']['nvme.io_queue_depth'], '2')
        self.assertEqual(report['queue']['hardware_contexts']['0']['nr_tags'], '2')
        self.assertFalse(report['initialization']['required'])

    def test_partition_and_regular_file_resolve_to_namespace(self):
        part = self.ns / 'nvme9n1p1'
        self.put(part / 'partition', '1')
        self.put(part / 'dev', '259:8')
        self.put(part / 'start', '2048')
        self.put(part / 'size', '65536')
        (self.sys / 'dev/block/259:8').symlink_to(part)
        self.marker()
        report = self.identify(kind='file', minor=8)
        self.assertTrue(report['ready'], report)
        self.assertEqual(report['target']['partition']['start'], '2048')
        self.assertEqual(report['namespace']['name'], 'nvme9n1')

    def test_wrong_serial_rejected_even_when_inspect_only(self):
        report = self.identify(expected='vol-deadbeef', inspect_only=True)
        self.assertFalse(report['identity_ok'])
        self.assertFalse(report['ready'])
        self.assertIn('serial mismatch', ' '.join(report['errors']))

    def test_expected_serial_hyphen_case_and_whitespace_normalize(self):
        report = self.identify(expected='  VOL-0123456789ABCDEF0\n')
        self.assertTrue(report['ready'])

    def test_inspect_without_expected_serial_is_not_workload_ready(self):
        report = self.identify(expected=None, inspect_only=True)
        self.assertTrue(report['identity_ok'])
        self.assertFalse(report['ready'])
        self.assertIn('Expected EBS serial', ' '.join(report['readiness_errors']))

    def test_non_ebs_controller_serial_rejected(self):
        self.put(self.ctrl / 'serial', 'AWSLOCALINSTANCESTORE')
        report = self.identify(expected=None, inspect_only=True)
        self.assertFalse(report['identity_ok'])

    def test_regular_file_marker_missing_never_ready(self):
        report = self.identify(kind='file', inspect_only=True)
        self.assertTrue(report['identity_ok'])
        self.assertFalse(report['ready'])
        self.assertFalse(report['initialization']['valid'])

    def test_valid_marker_allows_fully_allocated_regular_file(self):
        self.marker()
        report = self.identify(kind='file')
        self.assertTrue(report['ready'], report)

    def test_stale_marker_is_rejected(self):
        self.marker(mtime_ns=1)
        report = self.identify(kind='file')
        self.assertFalse(report['ready'])
        self.assertIn('mtime_ns', ' '.join(report['readiness_errors']))

    def test_marker_from_truncate_fallocate_method_is_rejected(self):
        self.marker(method='fallocate')
        self.assertFalse(self.identify(kind='file')['ready'])

    def test_sparse_allocation_fails_even_with_matching_marker(self):
        self.marker()
        report = self.identify(kind='file', blocks=0)
        self.assertFalse(report['ready'])
        self.assertIn('non-sparse', ' '.join(report['readiness_errors']))

    def test_marker_fifo_is_rejected_without_opening_it(self):
        os.mkfifo(Path(str(self.target) + '.initialized.json'))
        report = self.identify(kind='file')
        self.assertFalse(report['ready'])
        self.assertIn('regular file', ' '.join(report['readiness_errors']))

    def test_sysfs_major_minor_inconsistency_rejected(self):
        self.put(self.ns / 'dev', '259:99')
        self.assertFalse(self.identify()['identity_ok'])

    def test_device_mapper_with_single_slave_still_rejected(self):
        dm = self.sys / 'devices/virtual/block/dm-0'
        self.put(dm / 'dev', '253:0')
        (dm / 'slaves').mkdir()
        (dm / 'slaves/nvme9n1').symlink_to(self.ns)
        (self.sys / 'dev/block/253:0').symlink_to(dm)
        report = nvme.identify_target(self.target, self.expected, sys_root=self.sys,
            stat_fn=lambda path: SimpleNamespace(st_mode=stat.S_IFBLK,
                st_rdev=os.makedev(253, 0), st_size=0, st_ino=1, st_mtime_ns=1))
        self.assertFalse(report['identity_ok'])
        self.assertIn('Stacked', ' '.join(report['errors']))

    def test_network_or_overlay_filesystem_not_guessed_through(self):
        report = self.identify(kind='file', minor=99)
        self.assertFalse(report['identity_ok'])
        self.assertIn('No /sys/dev/block/', ' '.join(report['errors']))

    def test_wrong_driver_rejected(self):
        (self.pci / 'driver').unlink()
        driver = self.sys / 'bus/pci/drivers/vfio-pci'
        driver.mkdir()
        (self.pci / 'driver').symlink_to(driver)
        self.assertFalse(self.identify()['identity_ok'])

    def test_nvmf_transport_rejected(self):
        self.put(self.ctrl / 'transport', 'tcp')
        self.assertFalse(self.identify()['identity_ok'])

    def test_capture_is_only_new_report_and_no_commands_when_disabled(self):
        self.put(self.base / 'proc/cmdline', 'console=hvc0 root=PARTUUID=example')
        self.put(self.base / 'proc/sys/kernel/random/boot_id', 'test-boot-id')
        before = self.target.read_bytes()
        report = self.identify()
        with patch.object(nvme.subprocess, 'run', side_effect=AssertionError('No commands allowed')):
            nvme.capture_facts(self.base / 'report', report, proc_root=self.base / 'proc',
                               sys_root=self.sys, collect_commands=False)
        self.assertTrue(report['capture']['boot_identity_unchanged'])
        self.assertTrue((self.base / 'report/preflight.json').is_file())
        self.assertEqual(self.target.read_bytes(), before)
        with self.assertRaises(FileExistsError):
            nvme.capture_facts(self.base / 'report', report, collect_commands=False)

    def test_nvme_optional_capture_only_issues_read_only_commands(self):
        called = []
        def record(directory, name, argv):
            called.append(argv)
            return {'returncode': 0}
        with patch.object(nvme, 'command_capture', side_effect=record):
            nvme.capture_facts(self.base / 'report', self.identify(), proc_root=self.base / 'proc',
                               sys_root=self.sys, collect_commands=False, nvme_cli=True)
        self.assertEqual([argv[1] for argv in called], ['id-ctrl', 'id-ns', 'get-feature'])
        self.assertEqual(called[-1][-2:], ['-f', '8'])


if __name__ == '__main__':
    unittest.main()
