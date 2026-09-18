# Paste this block into the root shell. One-time preparation on the user's
# already formatted test volume. No package installation or formatting.
(
  set -e
  BENCH_DIR="${BENCH_DIR:-/home/admin/single-efi}"
  prep_uuid=1acc0ab1-b676-4e3c-a4e9-9a0d6d6b42d1
  prep_serial=vol0ecf37c8b59a83bcf
  prep_mount=/mnt/ebs-test
  prep_file="$prep_mount/nvme-read.bin"

  mkdir -p "$prep_mount"
  if ! mountpoint -q "$prep_mount"; then
    mount -o ro "UUID=$prep_uuid" "$prep_mount"
  fi
  if [ "$(findmnt -rn -M "$prep_mount" -o UUID)" != "$prep_uuid" ]; then
    echo 'STOP: the mountpoint contains a different filesystem.' >&2
    exit 1
  fi
  for existing in "$prep_file" "$prep_file.initialized.json"; do
    if [ -e "$existing" ] || [ -L "$existing" ]; then
      echo "STOP: already exists; inspect without overwriting: $existing" >&2
      exit 1
    fi
  done

  prep_report=$(mktemp -d /dev/shm/nvme-prepare.XXXXXX)
  echo "Preparation reports: $prep_report"
  python3 "$BENCH_DIR/nvme-retest/nvme-preflight.py" \
    --target "/dev/disk/by-uuid/$prep_uuid" --expected-serial "$prep_serial" \
    --inspect-only --no-commands --out "$prep_report/device"

  trap 'mount -o remount,ro "$prep_mount"' EXIT
  mount -o remount,rw,noatime "$prep_mount"
  python3 "$BENCH_DIR/nvme-retest/prepare-read-file.py" "$prep_file" --size-gib 4
  mount -o remount,ro "$prep_mount"
  trap - EXIT

  python3 "$BENCH_DIR/nvme-retest/nvme-preflight.py" \
    --target "$prep_file" --expected-serial "$prep_serial" \
    --no-commands --out "$prep_report/file"
  ls -lh "$prep_file" "$prep_file.initialized.json"
  echo 'DATASET READY. Preserve this file and marker for all OFF/ON boots.'
)
