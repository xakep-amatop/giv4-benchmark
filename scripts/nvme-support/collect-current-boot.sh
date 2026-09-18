#!/usr/bin/env bash
# Run manually on the instance. Read-only inspection; writes only a fresh report.
set -euo pipefail
umask 077
aws_report=${1:-"$PWD/aws-current-boot-$(date -u +%Y%m%dT%H%M%SZ)"}
[[ ! -e "$aws_report" ]] || { echo "Output exists: $aws_report" >&2; exit 1; }
mkdir -p "$aws_report/files" "$aws_report/commands"
aws_collect() {
    local name=$1
    shift
    set +e
    "$@" >"$aws_report/commands/$name.stdout" 2>"$aws_report/commands/$name.stderr"
    printf '%s\n' "$?" >"$aws_report/commands/$name.status"
    set -e
}
aws_collect uname uname -a
aws_collect mounts findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS
aws_collect block lsblk -o NAME,PATH,SIZE,FSTYPE,LABEL,UUID,PARTUUID,MOUNTPOINTS
aws_collect efi efibootmgr -v
aws_collect xen-info xl info
aws_collect xen-dmesg xl dmesg
aws_collect kernel-dmesg dmesg
aws_collect packages dpkg-query -W '-f=${binary:Package}\t${Version}\n' 'xen*' 'linux-image*'
aws_collect services systemctl status xenstored xenconsoled xencommons --no-pager
aws_collect modules modinfo ena xen_netback xen_blkback xen_privcmd xen_evtchn xen_gntdev xenfs
python3 - "$aws_report" <<'PY'
import hashlib, json, os, pathlib, shutil, sys
out = pathlib.Path(sys.argv[1])
paths = [pathlib.Path(p) for p in (
    '/proc/cmdline', '/proc/version', '/proc/xen/capabilities',
    '/sys/hypervisor/version/major', '/sys/hypervisor/version/minor',
    '/sys/hypervisor/version/extra', '/etc/default/grub', '/etc/xen/xl.conf',
    '/boot/grub/grub.cfg', '/boot/grub2/grub.cfg')]
boot = pathlib.Path('/boot')
metadata = []
for parent, dirs, files in os.walk(boot):
    rel = pathlib.Path(parent).relative_to(boot)
    if len(rel.parts) >= 5:
        dirs[:] = []
    for name in sorted(files):
        p = pathlib.Path(parent) / name
        if name.endswith('.cfg') or name.startswith('config-'):
            paths.append(p)
        if name.endswith(('.efi', '.EFI', '.cfg')) or name.startswith(('vmlinuz', 'Image', 'initrd', 'initramfs')):
            entry = {'path': str(p), 'realpath': str(p.resolve())}
            try:
                entry['size'] = p.stat().st_size
                h = hashlib.sha256()
                with p.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        h.update(chunk)
                entry['sha256'] = h.hexdigest()
            except OSError as exc:
                entry['error'] = str(exc)
            metadata.append(entry)
errors = []
for p in sorted(set(paths)):
    try:
        if p.stat().st_size > 4 * 1024 * 1024:
            raise ValueError('Refusing to copy unexpectedly large configuration')
        dest = out / 'files' / str(p).lstrip('/')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
    except (OSError, ValueError) as exc:
        errors.append({'path': str(p), 'error': str(exc)})
(out / 'boot-payloads.json').write_text(json.dumps(metadata, indent=2) + '\n')
(out / 'collection-errors.json').write_text(json.dumps(errors, indent=2) + '\n')
PY
printf 'Collected: %s\nNo boot files, firmware entries, modules, network or services were changed.\n' "$aws_report"
