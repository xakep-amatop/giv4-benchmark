#!/usr/bin/env python3
"""Read-only NVMe/EBS target identity and readiness check.

No workload, target data read/write, IRQ change, cache change or NVMe mutation is
performed. Only a fresh report directory is written. Optional --nvme-cli issues
read-only identify commands. A device name such as nvme1n1 is never its identity.

Import API: identify_target(target, expected_serial, *, sys_root=Path('/sys'),
inspect_only=False, require_marker=True, stat_fn=None) -> report dictionary.
Consumers starting workloads must require report['ready'] is True. Inspection
can succeed with identity_ok=True and ready=False; readiness_errors explain why.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time


PCI_BDF = re.compile(r'^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$')
NS_NAME = re.compile(r'^nvme\d+n\d+$')
CTRL_NAME = re.compile(r'^nvme\d+$')
MARKER_METHOD = 'Full sequential write of random data followed by fsync'


def read_text(path):
    try:
        return Path(path).read_text(errors='replace').strip()
    except OSError:
        return None


def normalize_serial(value):
    """AWS presents vol0123... in NVMe serials and vol-0123... in API/CLI IDs."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if not re.fullmatch(r'vol-?[0-9a-f]+', value):
        return None
    return value.replace('vol-', 'vol', 1)


def attributes(path, names):
    return {name: read_text(path / name) for name in names}


def initialized_file(target, target_stat):
    """Validate prepare-read-file's attestation without reading target contents."""
    marker_path = Path(str(target) + '.initialized.json')
    result = {'required': True, 'marker_path': str(marker_path), 'valid': False,
              'errors': [], 'proof_scope': 'Preparation marker plus unchanged file metadata; no full content rescan'}
    try:
        if marker_path.is_symlink():
            raise ValueError('Initialization marker must be a regular file, not a symlink')
        marker_stat = marker_path.stat()
        if not stat.S_ISREG(marker_stat.st_mode):
            raise ValueError('Initialization marker must be a regular file')
        if marker_stat.st_size > 65536:
            raise ValueError('Initialization marker is unexpectedly large')
        marker = json.loads(marker_path.read_text())
        if not isinstance(marker, dict):
            raise ValueError('Initialization marker must contain a JSON object')
    except (OSError, ValueError) as exc:
        result['errors'].append(f'Cannot validate preparation marker: {exc}')
        return result
    result['marker'] = marker
    expected = {'path': str(target), 'size': target_stat.st_size,
                'inode': target_stat.st_ino, 'mtime_ns': target_stat.st_mtime_ns,
                'method': MARKER_METHOD}
    for key, value in expected.items():
        if marker.get(key) != value:
            result['errors'].append(f'Marker {key} differs from the current file/preparation method')
    if target_stat.st_size <= 0:
        result['errors'].append('Target file is empty')
    allocated = getattr(target_stat, 'st_blocks', None)
    result['allocated_bytes'] = allocated * 512 if allocated is not None else None
    if allocated is None or allocated * 512 < target_stat.st_size:
        result['errors'].append('File allocation cannot establish a fully allocated non-sparse target')
    result['valid'] = not result['errors']
    return result


def identify_target(target, expected_serial, *, sys_root=Path('/sys'),
                    inspect_only=False, require_marker=True, stat_fn=None):
    """Resolve one direct PCI NVMe namespace and verify its EBS serial.

    Validation errors are returned rather than raised. sys_root/stat_fn support
    metadata-only unit tests; CLI always uses real /sys and os.stat. Device
    mapper, MD, virtual multipath and network filesystems are rejected rather
    than guessed through. stat.st_dev identifies a file's filesystem device;
    stat.st_rdev identifies a block node. No data file/device is opened.
    """
    sys_root = Path(sys_root).resolve()
    report = {'schema': 1, 'inspect_only': inspect_only, 'identity_ok': False,
              'ready': False, 'errors': [], 'readiness_errors': [], 'warnings': [],
              'target': {'requested_path': os.fspath(target)}, 'namespace': {},
              'controller': {}, 'pci': {}, 'initialization': {}, 'queue': {},
              'module_parameters': {}, 'expected_serial': expected_serial,
              'expected_serial_normalized': normalize_serial(expected_serial)}

    def fail(message):
        report['errors'].append(message)
        return report

    try:
        resolved = Path(target).resolve(strict=True)
        info = (stat_fn or os.stat)(resolved)
    except (OSError, RuntimeError) as exc:
        return fail(f'Cannot stat target: {exc}')
    report['target']['path'] = str(resolved)
    if stat.S_ISREG(info.st_mode):
        target_kind, dev = 'file', info.st_dev
    elif stat.S_ISBLK(info.st_mode):
        target_kind, dev = 'block', info.st_rdev
    else:
        return fail('Target must be an existing regular file or block device')
    major_minor = f'{os.major(dev)}:{os.minor(dev)}'
    report['target'].update(kind=target_kind, major_minor=major_minor,
                            stat_size=info.st_size, inode=info.st_ino,
                            mtime_ns=info.st_mtime_ns)
    block_link = sys_root / 'dev/block' / major_minor
    try:
        block = block_link.resolve(strict=True)
    except (OSError, RuntimeError):
        return fail(f'No /sys/dev/block/{major_minor}: unsupported virtual/network or multi-device filesystem')
    if not block.is_relative_to(sys_root) or not block.is_dir():
        return fail('Block sysfs link does not identify a directory inside sysfs')
    report['target']['block_sysfs'] = str(block)
    report['target']['block_name'] = block.name
    if read_text(block / 'dev') != major_minor:
        return fail('Resolved block sysfs dev does not match the target major:minor')
    if (block / 'slaves').is_dir() and any((block / 'slaves').iterdir()):
        return fail('Stacked block device (MD/device-mapper/multipath) is not a direct NVMe target')
    if (block / 'partition').exists():
        report['target']['partition'] = attributes(block, ('partition', 'start', 'size', 'ro', 'dev'))
        namespace = block.parent
    else:
        namespace = block
    if not NS_NAME.fullmatch(namespace.name):
        return fail(f'{namespace.name} is not one directly backed NVMe namespace')
    if (namespace / 'slaves').is_dir() and any((namespace / 'slaves').iterdir()):
        return fail('NVMe namespace has stacked backing devices; reject ambiguous identity')
    controller = next((parent for parent in namespace.parents if CTRL_NAME.fullmatch(parent.name)), None)
    if controller is None or not controller.is_relative_to(sys_root):
        return fail('No single physical NVMe controller ancestor; virtual/multipath namespace is unsupported')
    pci = next((parent for parent in controller.parents if PCI_BDF.fullmatch(parent.name)), None)
    if pci is None or not pci.is_relative_to(sys_root):
        return fail('NVMe controller has no PCI ancestor; NVMe-oF/non-PCI targets are unsupported')
    try:
        driver = (pci / 'driver').resolve(strict=True).name
    except (OSError, RuntimeError):
        driver = None
    report['namespace'] = {'name': namespace.name, 'sysfs': str(namespace),
        **attributes(namespace, ('dev', 'nsid', 'uuid', 'wwid', 'size', 'ro', 'stat', 'inflight'))}
    report['controller'] = {'name': controller.name, 'sysfs': str(controller),
        **attributes(controller, ('serial', 'model', 'firmware_rev', 'transport',
                                   'address', 'state', 'queue_count', 'sqsize'))}
    report['pci'] = {'bdf': pci.name.lower(), 'sysfs': str(pci), 'driver': driver,
        **attributes(pci, ('vendor', 'device', 'subsystem_vendor', 'subsystem_device',
                            'numa_node', 'local_cpulist', 'current_link_speed', 'current_link_width')),
        'msi_irqs': {p.name: read_text(p) for p in sorted((pci / 'msi_irqs').glob('[0-9]*'))}}
    report['queue'] = {'limits': attributes(namespace / 'queue', (
        'logical_block_size', 'physical_block_size', 'minimum_io_size', 'optimal_io_size',
        'nr_requests', 'scheduler', 'nomerges', 'max_sectors_kb', 'max_hw_sectors_kb',
        'max_segments', 'max_segment_size', 'read_ahead_kb', 'write_cache', 'rotational')),
        'hardware_contexts': {p.name: attributes(p, ('cpu_list', 'nr_tags', 'nr_reserved_tags'))
                              for p in sorted((namespace / 'mq').glob('[0-9]*'))}}
    for module in ('nvme', 'nvme_core'):
        for parameter in sorted((sys_root / 'module' / module / 'parameters').glob('*')):
            if parameter.is_file():
                report['module_parameters'][f'{module}.{parameter.name}'] = read_text(parameter)
    report['module_parameters'].setdefault('nvme.io_queue_depth', None)
    if driver != 'nvme':
        report['errors'].append(f'PCI driver is {driver!r}, expected nvme')
    if report['controller']['transport'] not in ('pcie', None):
        report['errors'].append('Controller transport is not PCIe')
    if report['controller']['transport'] is None:
        report['warnings'].append('Controller transport attribute unavailable; PCI ancestry and driver provide transport evidence')
    actual_serial = normalize_serial(report['controller']['serial'])
    report['controller']['serial_normalized'] = actual_serial
    report['controller']['ebs_volume_id'] = 'vol-' + actual_serial[3:] if actual_serial else None
    if actual_serial is None:
        report['errors'].append('NVMe controller does not report an identifiable EBS vol serial')
    if expected_serial is not None:
        if report['expected_serial_normalized'] is None:
            report['errors'].append('Expected serial must be an EBS volume ID: vol-<hex> or vol<hex>')
        elif actual_serial != report['expected_serial_normalized']:
            report['errors'].append('EBS serial mismatch: device index/name is not sufficient identity')
    else:
        report['readiness_errors'].append('Expected EBS serial is required before a workload')
    if target_kind == 'file':
        report['initialization'] = initialized_file(resolved, info)
        report['readiness_errors'].extend(report['initialization']['errors'])
        if not require_marker and not inspect_only:
            report['errors'].append('Marker checks cannot be bypassed for a workload')
    else:
        report['initialization'] = {'required': False, 'valid': None,
            'note': 'Raw block target: initialization is not assumed; workloads must remain read-only'}
    report['identity_ok'] = not report['errors']
    report['ready'] = report['identity_ok'] and not report['readiness_errors']
    report['warnings'].append('Identity is a snapshot: re-run preflight immediately before fio and retain device/boot identities with the result')
    return report


def command_capture(directory, name, argv, timeout=20):
    before = time.monotonic_ns()
    result = {'argv': argv, 'returncode': None, 'error': None}
    with (directory / f'{name}.stdout').open('w') as stdout, (directory / f'{name}.stderr').open('w') as stderr:
        try:
            result['returncode'] = subprocess.run(argv, stdin=subprocess.DEVNULL,
                stdout=stdout, stderr=stderr, timeout=timeout, check=False).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            result['error'] = str(exc)
    result['elapsed_ns'] = time.monotonic_ns() - before
    (directory / f'{name}.command.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def capture_facts(out_dir, report, *, proc_root=Path('/proc'), sys_root=Path('/sys'),
                  collect_commands=True, nvme_cli=False):
    """Write a fresh report directory. Commands are read-only and optional."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=False)
    proc_root, sys_root = Path(proc_root), Path(sys_root)
    facts = {'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
             'boot_id_before': read_text(proc_root / 'sys/kernel/random/boot_id'),
             'linux_cmdline': read_text(proc_root / 'cmdline'),
             'linux_version': read_text(proc_root / 'version'),
             'hypervisor_type': read_text(sys_root / 'hypervisor/type'),
             'xen_capabilities': read_text(proc_root / 'xen/capabilities'),
             'mountinfo': read_text(proc_root / 'self/mountinfo'),
             'pci_irq_affinity': {irq: attributes(proc_root / 'irq' / irq,
                 ('smp_affinity_list', 'effective_affinity_list'))
                 for irq in report['pci'].get('msi_irqs', {})}, 'commands': {}}
    (out / 'interrupts.txt').write_text((read_text(proc_root / 'interrupts') or '') + '\n')
    if collect_commands:
        commands = [(['uname', '-a'], 'uname'), (['xl', 'info'], 'xl-info'),
                    (['xl', 'vcpu-list'], 'xl-vcpu-list'), (['xl', 'dmesg'], 'xl-dmesg'),
                    (['lsblk', '-b', '-O', '-J'], 'lsblk'), (['findmnt', '-J'], 'findmnt')]
        for argv, name in commands:
            facts['commands'][name] = command_capture(out, name, argv)
        xl = read_text(out / 'xl-info.stdout') or ''
        facts['xen_identity'] = dict(re.findall(
            r'^(xen_changeset|xen_version|xen_major|xen_minor|xen_extra|xen_commandline|xen_scheduler|nr_cpus)\s*:\s*(.*)$', xl, re.M))
    if nvme_cli and report['identity_ok']:
        # Identify and Get Features are read-only admin commands, not workload I/O.
        for name, argv in (
                ('nvme-id-ctrl', ['nvme', 'id-ctrl', f"/dev/{report['controller']['name']}", '--output-format=json']),
                ('nvme-id-ns', ['nvme', 'id-ns', f"/dev/{report['namespace']['name']}", '--output-format=json']),
                ('nvme-get-feature8', ['nvme', 'get-feature', f"/dev/{report['controller']['name']}", '-f', '8'])):
            facts['commands'][name] = command_capture(out, name, argv)
    facts['boot_id_after'] = read_text(proc_root / 'sys/kernel/random/boot_id')
    facts['boot_identity_unchanged'] = (facts['boot_id_before'] is not None and
                                       facts['boot_id_before'] == facts['boot_id_after'])
    report['capture'] = facts
    (out / 'preflight.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--target', required=True, type=Path)
    ap.add_argument('--expected-serial')
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--inspect-only', action='store_true')
    ap.add_argument('--nvme-cli', action='store_true', help='Also run read-only NVMe Identify and Get Feature 8 (interrupt coalescing)')
    ap.add_argument('--no-commands', action='store_true', help='Only collect sysfs/procfs metadata')
    args = ap.parse_args()
    if args.out.exists():
        ap.error('--out must be a fresh directory')
    report = identify_target(args.target, args.expected_serial, inspect_only=args.inspect_only)
    capture_facts(args.out, report, collect_commands=not args.no_commands, nvme_cli=args.nvme_cli)
    print(json.dumps({'identity_ok': report['identity_ok'], 'ready': report['ready'],
                      'errors': report['errors'], 'readiness_errors': report['readiness_errors'],
                      'report': str(args.out / 'preflight.json')}, indent=2))
    return 0 if (report['identity_ok'] if args.inspect_only else report['ready']) else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except OSError as exc:
        raise SystemExit(f'ERROR: {exc}')
