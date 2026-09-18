#!/usr/bin/env bash
set -euo pipefail

# Dom0 NVMe IRQ-heavy benchmark harness for Xen vLPI/direct-injected LPI comparisons.
# Works on QEMU and AWS. Captures facts + runs fio matrix + samples interrupts/softirqs.
#
# Usage (inside dom0):
#   sudo ./run-bench-dom0.sh --label baseline
#   sudo NVME_DEV=/dev/nvme0n1 ./run-bench-dom0.sh --label directlpi-on --runtime 45
#
# Notes:
#   - By default it runs fio directly on the raw NVMe namespace (DANGEROUS for randwrite).
#     If you need safety: FILE_MODE=1 (uses /var/tmp/benchfiles/fio.dat).
#   - Optional perf: if `perf` exists, script wraps fio with `perf stat -a`.

# Safety:
#   - Raw device + any write workload WILL destroy data.
#   - When FILE_MODE=0 (default) and rw contains any write, the script requires:
#       ALLOW_DESTRUCTIVE=1

die(){ echo "ERROR: $*" >&2; exit 1; }
have(){ command -v "$1" >/dev/null 2>&1; }

LABEL="run"
RUNTIME=30
RAMP=3
OUTDIR=""
NVME_DEV="${NVME_DEV:-}"
FIO_ENGINE="${FIO_ENGINE:-}"   # io_uring | libaio
IODEPTHS="${IODEPTHS:-1,4,16,64}"
NUMJOBS="${NUMJOBS:-1,4}"
BS_LIST="${BS_LIST:-4k}"
RW_LIST="${RW_LIST:-randread,randwrite,randrw}"
RW_MIXREAD="${RW_MIXREAD:-70}"
SIZE="${SIZE:-2G}"
DIRECT="${DIRECT:-1}"
VERIFY="${VERIFY:-0}"

ALLOW_DESTRUCTIVE="${ALLOW_DESTRUCTIVE:-0}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --label) LABEL="$2"; shift 2;;
    --runtime) RUNTIME="$2"; shift 2;;
    --ramp) RAMP="$2"; shift 2;;
    --out) OUTDIR="$2"; shift 2;;
    --dev) NVME_DEV="$2"; shift 2;;
    --engine) FIO_ENGINE="$2"; shift 2;;
    *) die "Unknown arg: $1";;
  esac
done

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUTDIR="${OUTDIR:-bench-${LABEL}-${STAMP}}"
mkdir -p "$OUTDIR"/{facts,fio,sysstat,perf,logs}

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  die "Run as root (sudo)."
fi

if [[ -z "$NVME_DEV" ]]; then
  NVME_DEV="$(ls -1 /dev/nvme*n1 2>/dev/null | head -n1 || true)"
fi
[[ -n "$NVME_DEV" ]] || die "No NVMe namespace found. Set NVME_DEV=/dev/nvme0n1 (or use --dev)."
[[ -b "$NVME_DEV" ]] || die "Not a block device: $NVME_DEV"

have fio || die "fio not found in PATH (install fio in dom0/rootfs)."

# Normalize namespace/controller paths for nvme-cli (also handles partitions like nvme0n1p1).
NS_DEV="$NVME_DEV"
if [[ "$NVME_DEV" =~ ^(/dev/nvme[0-9]+n[0-9]+)p[0-9]+$ ]]; then
  NS_DEV="${BASH_REMATCH[1]}"
fi
CTRL_DEV="${NS_DEV%n*}"  # strip trailing n<nsid>

if [[ -z "$FIO_ENGINE" ]]; then
  if fio --enghelp 2>/dev/null | grep -q '^io_uring'; then
    FIO_ENGINE="io_uring"
  else
    FIO_ENGINE="libaio"
  fi
fi

echo "==> OUTDIR   : $OUTDIR"
echo "==> LABEL    : $LABEL"
echo "==> NVME_DEV : $NVME_DEV"
echo "==> NS_DEV   : $NS_DEV"
echo "==> CTRL_DEV : $CTRL_DEV"
echo "==> fio eng  : $FIO_ENGINE"
echo "==> runtime  : ${RUNTIME}s (ramp ${RAMP}s)"

facts(){
  local f="$OUTDIR/facts"
  {
    echo "stamp_utc=$STAMP"
    echo "label=$LABEL"
    echo "nvme_dev=$NVME_DEV"
    echo "fio_engine=$FIO_ENGINE"
    echo "runtime=$RUNTIME"
    echo "iodepths=$IODEPTHS"
    echo "numjobs=$NUMJOBS"
    echo "bs_list=$BS_LIST"
    echo "rw_list=$RW_LIST"
    echo "rw_mixread=$RW_MIXREAD"
    echo "size=$SIZE"
    echo "direct=$DIRECT"
    echo "verify=$VERIFY"
  } >"$f/meta.txt"

  uname -a >"$f/uname.txt" 2>&1 || true
  cat /proc/cmdline >"$f/proc_cmdline.txt" 2>&1 || true
  dmesg -T >"$f/dmesg.txt" 2>&1 || true
  dmesg -T | grep -E '^\(XEN\)|Xen:' >"$f/dmesg_xen.txt" 2>/dev/null || true

  have lscpu && lscpu >"$f/lscpu.txt" 2>&1 || true
  have lsmem && lsmem >"$f/lsmem.txt" 2>&1 || true
  have lsblk && lsblk -a -o NAME,KNAME,TYPE,SIZE,MODEL,ROTA,RO,MOUNTPOINTS,FSTYPE,UUID >"$f/lsblk.txt" 2>&1 || true
  have lspci && lspci -nnvv >"$f/lspci-nnvv.txt" 2>&1 || true

  if have nvme; then
    nvme list >"$f/nvme_list.txt" 2>&1 || true
    nvme id-ctrl "$CTRL_DEV" >"$f/nvme_id_ctrl.txt" 2>&1 || true
    nvme smart-log "$CTRL_DEV" >"$f/nvme_smart.txt" 2>&1 || true
  fi

  # Xen/tooling facts (optional, but useful for comparing direct-injected IRQ paths)
  have xl && xl info >"$f/xl_info.txt" 2>&1 || true
  have xl && xl dmesg >"$f/xl_dmesg.txt" 2>&1 || true
  have xenpm && xenpm get-cpu-topology >"$f/xenpm_cpu_topology.txt" 2>&1 || true

  cat /proc/interrupts >"$f/interrupts.before.txt" 2>&1 || true
  cat /proc/softirqs >"$f/softirqs.before.txt" 2>&1 || true
  cat /proc/stat >"$f/proc_stat.before.txt" 2>&1 || true

  if [[ -r /proc/config.gz ]] && have zcat; then
    zcat /proc/config.gz >"$f/kernel_config.txt" 2>/dev/null || true
  elif [[ -r "/boot/config-$(uname -r)" ]]; then
    cp -a "/boot/config-$(uname -r)" "$f/kernel_config.txt" 2>/dev/null || true
  fi
}
facts

start_sysstat(){
  local tag="$1"
  local sdir="$OUTDIR/sysstat/$tag"
  mkdir -p "$sdir"
  have iostat && { iostat -x -d -m 1 >"$sdir/iostat.txt" 2>&1 & echo $! >"$sdir/iostat.pid"; } || true
  have mpstat && { mpstat -P ALL 1 >"$sdir/mpstat.txt" 2>&1 & echo $! >"$sdir/mpstat.pid"; } || true
}

stop_sysstat(){
  local tag="$1"
  local sdir="$OUTDIR/sysstat/$tag"
  for p in iostat mpstat; do
    if [[ -f "$sdir/$p.pid" ]]; then
      kill -TERM "$(cat "$sdir/$p.pid")" 2>/dev/null || true
      sleep 0.2
      kill -KILL "$(cat "$sdir/$p.pid")" 2>/dev/null || true
    fi
  done
}

drop_caches(){
  sync || true
  echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
}

perf_wrap(){
  local out="$1"; shift
  if have perf; then
    if perf list 2>/dev/null | grep -q 'irq:irq_handler_entry'; then
      perf stat -a -o "$out"         -e cycles,instructions,branch-misses,cache-misses,cs,migrations         -e irq:irq_handler_entry,irq:irq_handler_exit,irq:softirq_entry,irq:softirq_exit         -- "$@"
    else
      perf stat -a -o "$out" -- "$@"
    fi
  else
    "$@"
  fi
}

fio_one(){
  local rw="$1" bs="$2" iodepth="$3" numjobs="$4"
  local name="${rw}_bs${bs}_qd${iodepth}_nj${numjobs}"
  local out_json="$OUTDIR/fio/${name}.json"
  local out_txt="$OUTDIR/fio/${name}.txt"
  local sys_tag="$name"

  echo "==> fio: $name"

  drop_caches
  cat /proc/interrupts >"$OUTDIR/facts/interrupts.${name}.before.txt" 2>&1 || true
  cat /proc/softirqs >"$OUTDIR/facts/softirqs.${name}.before.txt" 2>&1 || true

  start_sysstat "$sys_tag"

  local file="${NS_DEV}"
  local file_mode="${FILE_MODE:-0}"

  # Refuse destructive runs unless explicitly allowed.
  if [[ "$file_mode" != "1" ]]; then
    if [[ "$rw" =~ write ]]; then
      [[ "$ALLOW_DESTRUCTIVE" == "1" ]] || die "Refusing destructive rw=$rw on raw device ($file). Set ALLOW_DESTRUCTIVE=1 or use FILE_MODE=1."
    fi
  fi

  if [[ "$file_mode" == "1" ]]; then
    mkdir -p /var/tmp/benchfiles
    file="/var/tmp/benchfiles/fio.dat"
    if have fallocate; then
      fallocate -l "$SIZE" "$file" 2>/dev/null || true
    else
      truncate -s "$SIZE" "$file" 2>/dev/null || true
    fi
  fi

  local mix=""
  if [[ "$rw" == "randrw" ]]; then
    mix="--rwmixread=${RW_MIXREAD}"
  fi

  local fio_cmd=(fio
    --name="$name"
    --filename="$file"
    --rw="$rw"
    --bs="$bs"
    --iodepth="$iodepth"
    --numjobs="$numjobs"
    --ioengine="$FIO_ENGINE"
    --direct="$DIRECT"
    --size="$SIZE"
    --time_based=1
    --runtime="$RUNTIME"
    --ramp_time="$RAMP"
    --group_reporting=1
    --norandommap=1
    --randrepeat=0
    --clocksource=clock_gettime
    --output-format=json
    --output="$out_json"
  )
  [[ "$VERIFY" == "1" ]] && fio_cmd+=(--verify=crc32c --verify_fatal=1 --do_verify=0)
  [[ -n "$mix" ]] && fio_cmd+=($mix)

  if ! perf_wrap "$OUTDIR/perf/perfstat.${name}.txt" "${fio_cmd[@]}" >"$out_txt" 2>&1; then
    echo "fio_status=FAILED" >"$OUTDIR/fio/${name}.status"
    echo "fio_cmd=${fio_cmd[*]}" >>"$OUTDIR/fio/${name}.status"
  else
    echo "fio_status=OK" >"$OUTDIR/fio/${name}.status"
  fi

  stop_sysstat "$sys_tag"

  cat /proc/interrupts >"$OUTDIR/facts/interrupts.${name}.after.txt" 2>&1 || true
  cat /proc/softirqs >"$OUTDIR/facts/softirqs.${name}.after.txt" 2>&1 || true
  cat /proc/stat >"$OUTDIR/facts/proc_stat.${name}.after.txt" 2>&1 || true
}

IODEPTHS="${IODEPTHS//[[:space:]]/}"
NUMJOBS="${NUMJOBS//[[:space:]]/}"
BS_LIST="${BS_LIST//[[:space:]]/}"
RW_LIST="${RW_LIST//[[:space:]]/}"

IFS=',' read -r -a DEPTH_ARR <<<"$IODEPTHS"
IFS=',' read -r -a NUMJOBS_ARR <<<"$NUMJOBS"
IFS=',' read -r -a BS_ARR <<<"$BS_LIST"
IFS=',' read -r -a RW_ARR <<<"$RW_LIST"

echo "==> Running matrix: rw=(${RW_ARR[*]}) bs=(${BS_ARR[*]}) qd=(${DEPTH_ARR[*]}) nj=(${NUMJOBS_ARR[*]})"
echo "==> WARNING: default is raw $NVME_DEV; any write workload WILL overwrite it."
echo "==> For safety: FILE_MODE=1 (or set ALLOW_DESTRUCTIVE=1 for raw writes)"

for rw in "${RW_ARR[@]}"; do
  for bs in "${BS_ARR[@]}"; do
    for qd in "${DEPTH_ARR[@]}"; do
      for nj in "${NUMJOBS_ARR[@]}"; do
        fio_one "$rw" "$bs" "$qd" "$nj"
      done
    done
  done
done

cat /proc/interrupts >"$OUTDIR/facts/interrupts.after.txt" 2>&1 || true
cat /proc/softirqs >"$OUTDIR/facts/softirqs.after.txt" 2>&1 || true
dmesg -T >"$OUTDIR/facts/dmesg.after.txt" 2>&1 || true

echo "==> DONE: $OUTDIR"
