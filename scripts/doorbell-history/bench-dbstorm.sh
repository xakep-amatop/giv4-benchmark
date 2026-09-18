#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
    cat <<USAGE
Usage:
  $0 TEST_NAME DEVICE

Example doorbell-smoke/stress:
  sudo FIO_CPUS=0 \
       IRQ_TARGET_CPU=1 \
       IRQ_GREP='nvme' \
       STRESS_CPUS='' \
       REPEATS=3 RUNTIME=30 RAMP_TIME=5 \
       WORKLOADS='rr4k_qd1 rr4k_qd4 rr4k_qd1_nj4' \
       $0 xen_gicv4_on_db_stress /dev/nvme2n1

Example with stronger overcommit, e.g. maxcpus=1 dom0_max_vcpus=8:
  sudo FIO_CPUS=0 \
       IRQ_TARGET_CPU=7 \
       IRQ_GREP='nvme' \
       STRESS_CPUS='1 2 3 4 5 6' \
       REPEATS=5 RUNTIME=90 RAMP_TIME=15 \
       WORKLOADS='rr4k_qd1 rr4k_qd4 rr4k_qd1_nj4' \
       $0 xen_gicv4_on_dom0v8_db_stress /dev/nvme2n1

Environment knobs:
  OUT_BASE=bench-runs
  ARCHIVE=1
  REPEATS=5
  RUNTIME=90
  RAMP_TIME=15
  IOENGINE=libaio
  WORKLOADS="rr4k_qd1 rr16k_qd1 rr4k_qd4 rr4k_qd1_nj4"
  LOG_HIST_MSEC=1000
  LOG_HIST_COARSENESS=0
  PER_IO_LAT_LOG=0
  FIO_PERCENTILES="1:5:10:20:25:30:40:50:60:70:75:80:90:95:99:99.5:99.9:99.95:99.99:99.995"
  NVME_DISABLE_COALESCING=0|1
  NVME_CTRL=/dev/nvmeX       # optional, auto-derived from /dev/nvmeXnY
  FIO_BIN=fio
  XEN_DEBUG_KEYS=""            # optional; e.g. p to dump Xen counters via xl debug-keys
  XEN_DEBUG_SLEEP=1           # delay after debug-key before collecting xl dmesg

Doorbell / CPU-affinity knobs:
  IRQ_AFFINITY=1             # set matching IRQs to IRQ_TARGET_CPU
  IRQ_GREP=nvme              # regex over /proc/interrupts when IRQ_LIST is empty
  IRQ_LIST=""                # optional explicit IRQ numbers, e.g. "42 43"
  IRQ_TARGET_CPU=1           # vCPU receiving NVMe/MSI-X IRQs
  FIO_CPUS=0                 # CPUs allowed for fio; use single CPU for clean DB test
  FIO_CPU_POLICY=shared      # fio cpus_allowed_policy: shared|split
  STRESS_CPUS=""             # optional CPU hog CPUs, do NOT include IRQ_TARGET_CPU
  HOG_CMD='while :; do :; done'
USAGE
}

[[ $# -ge 2 ]] || { usage; exit 1; }

TEST_NAME="$1"
DEVICE="$2"

OUT_BASE="${OUT_BASE:-bench-runs}"
ARCHIVE="${ARCHIVE:-1}"
REPEATS="${REPEATS:-5}"
RUNTIME="${RUNTIME:-90}"
RAMP_TIME="${RAMP_TIME:-15}"
IOENGINE="${IOENGINE:-libaio}"
WORKLOADS="${WORKLOADS:-rr4k_qd1 rr16k_qd1 rr4k_qd4 rr4k_qd1_nj4}"
LOG_HIST_MSEC="${LOG_HIST_MSEC:-1000}"
LOG_HIST_COARSENESS="${LOG_HIST_COARSENESS:-0}"
PER_IO_LAT_LOG="${PER_IO_LAT_LOG:-0}"
FIO_PERCENTILES="${FIO_PERCENTILES:-1:5:10:20:25:30:40:50:60:70:75:80:90:95:99:99.5:99.9:99.95:99.99:99.995}"
NVME_DISABLE_COALESCING="${NVME_DISABLE_COALESCING:-0}"
FIO_BIN="${FIO_BIN:-fio}"
XEN_DEBUG_KEYS="${XEN_DEBUG_KEYS:-}"
XEN_DEBUG_SLEEP="${XEN_DEBUG_SLEEP:-1}"

IRQ_AFFINITY="${IRQ_AFFINITY:-1}"
IRQ_GREP="${IRQ_GREP:-nvme}"
IRQ_LIST="${IRQ_LIST:-}"
IRQ_TARGET_CPU="${IRQ_TARGET_CPU:-1}"
FIO_CPUS="${FIO_CPUS:-0}"
FIO_CPU_POLICY="${FIO_CPU_POLICY:-shared}"
STRESS_CPUS="${STRESS_CPUS:-}"
HOG_CMD="${HOG_CMD:-while :; do :; done}"

HOST="$(hostname -s 2>/dev/null || hostname)"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_ID="${TS}_${HOST}_${TEST_NAME}"
RUN_DIR="${OUT_BASE}/${RUN_ID}"
META_DIR="${RUN_DIR}/meta"
ENV_DIR="${RUN_DIR}/env"
RAW_DIR="${RUN_DIR}/raw"
RES_DIR="${RUN_DIR}/results"
TMP_DIR="${RUN_DIR}/tmp"
SUMMARY_CSV="${RUN_DIR}/summary.csv"
PCT_CSV="${RUN_DIR}/percentiles.csv"

mkdir -p "$META_DIR" "$ENV_DIR" "$RAW_DIR" "$RES_DIR" "$TMP_DIR"

log_action() {
    echo "[$(date -u +%H:%M:%S)] $*" | tee -a "${META_DIR}/actions.txt"
}

warn() {
    echo "WARNING: $*" | tee -a "${META_DIR}/warnings.txt" >&2
}

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "Missing required command: $1" >&2
        exit 1
    }
}

have_cmd() {
    command -v "$1" >/dev/null 2>&1
}

require_cmd "$FIO_BIN"
require_cmd python3
require_cmd tar
require_cmd awk
require_cmd taskset

capture_cmd() {
    local name="$1"
    shift
    (
        set +e
        "$@"
    ) >"${ENV_DIR}/${name}.txt" 2>&1 || true
}

xen_debug_snapshot() {
    local tag="$1"

    [[ -n "$XEN_DEBUG_KEYS" ]] || return 0
    have_cmd xl || return 0

    log_action "xl debug-keys '${XEN_DEBUG_KEYS}' tag=${tag}"

    # xl debug-keys only injects the key into Xen. The useful output is printed
    # by Xen into the hypervisor console ring, so collect xl dmesg around it.
    xl dmesg > "${ENV_DIR}/xl-dmesg.${tag}.before-debug-key.txt" 2>&1 || true

    local key
    for key in $XEN_DEBUG_KEYS; do
        (
            set +e
            echo "=== xl debug-keys ${key} tag=${tag} ==="
            xl debug-keys "$key"
            echo "$?" > "${ENV_DIR}/xl-debug-keys.${tag}.${key}.rc"
        ) > "${ENV_DIR}/xl-debug-keys.${tag}.${key}.stdout.txt" 2>&1 || true
    done

    sleep "$XEN_DEBUG_SLEEP"
    xl dmesg > "${ENV_DIR}/xl-dmesg.${tag}.after-debug-key.txt" 2>&1 || true
}

snapshot_proc() {
    local tag="$1"
    cp /proc/interrupts "${ENV_DIR}/interrupts.${tag}.txt" 2>/dev/null || true
    cp /proc/softirqs  "${ENV_DIR}/softirqs.${tag}.txt" 2>/dev/null || true
    cp /proc/stat      "${ENV_DIR}/procstat.${tag}.txt" 2>/dev/null || true
    cp /proc/meminfo   "${ENV_DIR}/meminfo.${tag}.txt" 2>/dev/null || true
    cp /proc/cmdline   "${ENV_DIR}/cmdline.${tag}.txt" 2>/dev/null || true
}

derive_nvme_ctrl() {
    if [[ -n "${NVME_CTRL:-}" ]]; then
        echo "$NVME_CTRL"
        return 0
    fi
    if [[ "$DEVICE" =~ ^/dev/(nvme[0-9]+)n[0-9]+$ ]]; then
        echo "/dev/${BASH_REMATCH[1]}"
        return 0
    fi
    echo ""
}

NVME_CTRL="$(derive_nvme_ctrl)"

collect_static() {
    cat > "${META_DIR}/run-info.txt" <<EOF2
run_id=${RUN_ID}
test_name=${TEST_NAME}
device=${DEVICE}
nvme_ctrl=${NVME_CTRL}
host=${HOST}
timestamp_utc=${TS}
repeats=${REPEATS}
runtime=${RUNTIME}
ramp_time=${RAMP_TIME}
ioengine=${IOENGINE}
workloads=${WORKLOADS}
log_hist_msec=${LOG_HIST_MSEC}
log_hist_coarseness=${LOG_HIST_COARSENESS}
per_io_lat_log=${PER_IO_LAT_LOG}
fio_percentiles=${FIO_PERCENTILES}
xen_debug_keys=${XEN_DEBUG_KEYS}
xen_debug_sleep=${XEN_DEBUG_SLEEP}
nvme_disable_coalescing=${NVME_DISABLE_COALESCING}
irq_affinity=${IRQ_AFFINITY}
irq_grep=${IRQ_GREP}
irq_list=${IRQ_LIST}
irq_target_cpu=${IRQ_TARGET_CPU}
fio_cpus=${FIO_CPUS}
fio_cpu_policy=${FIO_CPU_POLICY}
stress_cpus=${STRESS_CPUS}
hog_cmd=${HOG_CMD}
EOF2

    capture_cmd date_utc date -u --iso-8601=seconds
    capture_cmd uname uname -a
    have_cmd hostnamectl && capture_cmd hostnamectl hostnamectl
    have_cmd lscpu && capture_cmd lscpu lscpu
    have_cmd lsblk && capture_cmd lsblk lsblk -O
    have_cmd findmnt && capture_cmd findmnt findmnt -A
    capture_cmd mount mount
    have_cmd df && capture_cmd df df -hT
    have_cmd dmesg && capture_cmd dmesg dmesg -T
    capture_cmd proc_interrupts cat /proc/interrupts

    have_cmd numactl   && capture_cmd numactl_hardware numactl --hardware
    have_cmd lspci     && capture_cmd lspci lspci -vvnn
    have_cmd lsmod     && capture_cmd lsmod lsmod
    have_cmd iostat    && capture_cmd iostat_boot iostat -xz 1 2
    have_cmd mpstat    && capture_cmd mpstat_boot mpstat -P ALL 1 2
    have_cmd pidstat   && capture_cmd pidstat_boot pidstat -durw 1 2
    have_cmd nvme      && capture_cmd nvme_list nvme list

    if [[ -n "$NVME_CTRL" ]] && have_cmd nvme; then
        capture_cmd nvme_id_ctrl nvme id-ctrl "$NVME_CTRL" -H
        capture_cmd nvme_get_feat_08_before nvme get-feature "$NVME_CTRL" -f 0x08 -H
        capture_cmd nvme_get_feat_09_before nvme get-feature "$NVME_CTRL" -f 0x09 -H
    fi

    if [[ -e "$DEVICE" ]]; then
        local bdev
        bdev="$(basename "$DEVICE")"
        mkdir -p "${ENV_DIR}/sys-block-${bdev}"
        find "/sys/block/${bdev}" -maxdepth 3 -type f 2>/dev/null | sort | while read -r f; do
            local rel out
            rel="${f#/sys/block/${bdev}/}"
            out="${ENV_DIR}/sys-block-${bdev}/${rel//\//__}.txt"
            cat "$f" > "$out" 2>/dev/null || true
        done
    fi

    if have_cmd xl; then
        capture_cmd xl_info xl info
        capture_cmd xl_list xl list
        capture_cmd xl_dmesg xl dmesg
    fi

    snapshot_proc before
}

maybe_disable_nvme_coalescing() {
    if [[ "$NVME_DISABLE_COALESCING" != "1" ]]; then
        return 0
    fi
    if [[ -z "$NVME_CTRL" ]]; then
        warn "NVME_DISABLE_COALESCING=1 but controller device could not be derived"
        return 0
    fi
    if ! have_cmd nvme; then
        warn "nvme-cli not found; cannot change interrupt coalescing"
        return 0
    fi

    log_action "Disabling NVMe interrupt coalescing on ${NVME_CTRL}"
    (
        set +e
        nvme set-feature "$NVME_CTRL" -f 0x08 -V 0 > "${ENV_DIR}/nvme_set_feat_08_disable.txt" 2>&1
        echo $? > "${ENV_DIR}/nvme_set_feat_08_disable.rc"
        nvme get-feature "$NVME_CTRL" -f 0x08 -H > "${ENV_DIR}/nvme_get_feat_08_after_disable.txt" 2>&1
    ) || true
}

get_matching_irqs() {
    if [[ -n "$IRQ_LIST" ]]; then
        printf '%s\n' $IRQ_LIST
        return 0
    fi

    awk -v pat="$IRQ_GREP" '$0 ~ pat { gsub(":", "", $1); print $1 }' /proc/interrupts
}

set_irq_affinity() {
    if [[ "$IRQ_AFFINITY" != "1" ]]; then
        log_action "IRQ affinity disabled"
        return 0
    fi

    cp /proc/interrupts "${ENV_DIR}/interrupts.before_irq_affinity.txt" 2>/dev/null || true

    local found=0
    log_action "Setting IRQ affinity: pattern='${IRQ_GREP}' explicit='${IRQ_LIST}' target_cpu=${IRQ_TARGET_CPU}"

    while read -r irq; do
        [[ -n "$irq" ]] || continue
        found=1
        if [[ -e "/proc/irq/${irq}/smp_affinity_list" ]]; then
            echo "$IRQ_TARGET_CPU" > "/proc/irq/${irq}/smp_affinity_list" 2>/dev/null || \
                warn "failed to set IRQ ${irq} affinity to CPU${IRQ_TARGET_CPU}"
            echo "irq ${irq} -> CPU${IRQ_TARGET_CPU}" >> "${META_DIR}/actions.txt"
        else
            warn "IRQ ${irq} has no smp_affinity_list"
        fi
    done < <(get_matching_irqs)

    if [[ "$found" == "0" ]]; then
        warn "no IRQs matched IRQ_GREP='${IRQ_GREP}' and IRQ_LIST is empty"
    fi

    cp /proc/interrupts "${ENV_DIR}/interrupts.after_irq_affinity.txt" 2>/dev/null || true
}

start_stress_hogs() {
    : > "${TMP_DIR}/hog.pids"

    if [[ -z "$STRESS_CPUS" ]]; then
        log_action "No CPU hogs requested"
        return 0
    fi

    for c in $STRESS_CPUS; do
        if [[ "$c" == "$IRQ_TARGET_CPU" ]]; then
            warn "STRESS_CPUS includes IRQ_TARGET_CPU=${IRQ_TARGET_CPU}; skipping CPU${c} hog"
            continue
        fi
        log_action "Starting hog on CPU${c}"
        taskset -c "$c" sh -c "$HOG_CMD" &
        echo "$!" >> "${TMP_DIR}/hog.pids"
    done
}

stop_stress_hogs() {
    if [[ -f "${TMP_DIR}/hog.pids" ]]; then
        while read -r pid; do
            [[ -n "$pid" ]] || continue
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        done < "${TMP_DIR}/hog.pids"
    fi
}

start_collectors() {
    local secs="$1"
    local pids=()

    if have_cmd iostat; then
        timeout "${secs}s" iostat -xz 1 > "${RAW_DIR}/iostat.txt" 2>&1 & pids+=("$!")
    fi
    if have_cmd mpstat; then
        timeout "${secs}s" mpstat -P ALL 1 > "${RAW_DIR}/mpstat.txt" 2>&1 & pids+=("$!")
    fi
    if have_cmd vmstat; then
        timeout "${secs}s" vmstat -w 1 > "${RAW_DIR}/vmstat.txt" 2>&1 & pids+=("$!")
    fi
    if have_cmd pidstat; then
        timeout "${secs}s" pidstat -durw 1 > "${RAW_DIR}/pidstat.txt" 2>&1 & pids+=("$!")
    fi
    if have_cmd xentop; then
        timeout "${secs}s" xentop -b -d 1 > "${RAW_DIR}/xentop.txt" 2>&1 & pids+=("$!")
    fi

    printf '%s\n' "${pids[@]-}" > "${TMP_DIR}/collector.pids"
}

stop_collectors() {
    if [[ -f "${TMP_DIR}/collector.pids" ]]; then
        while read -r pid; do
            [[ -n "$pid" ]] || continue
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        done < "${TMP_DIR}/collector.pids"
    fi
}

make_jobfile() {
    local workload="$1"
    local outfile="$2"
    local rw bs iodepth numjobs

    case "$workload" in
        rr4k_qd1)
            rw=randread; bs=4k;  iodepth=1; numjobs=1 ;;
        rr16k_qd1)
            rw=randread; bs=16k; iodepth=1; numjobs=1 ;;
        rr4k_qd4)
            rw=randread; bs=4k;  iodepth=4; numjobs=1 ;;
        rr4k_qd1_nj4)
            rw=randread; bs=4k;  iodepth=1; numjobs=4 ;;
        rw4k_qd1)
            rw=randwrite; bs=4k; iodepth=1; numjobs=1 ;;
        *)
            echo "Unknown workload: $workload" >&2
            exit 1 ;;
    esac

    cat > "$outfile" <<EOF2
[global]
ioengine=${IOENGINE}
direct=1
thread=1
group_reporting=1
time_based=1
runtime=${RUNTIME}
ramp_time=${RAMP_TIME}
filename=${DEVICE}
rw=${rw}
bs=${bs}
iodepth=${iodepth}
numjobs=${numjobs}
cpus_allowed=${FIO_CPUS}
cpus_allowed_policy=${FIO_CPU_POLICY}
randrepeat=1
randseed=0x12345678
norandommap=1
invalidate=1
lat_percentiles=1
clat_percentiles=1
percentile_list=${FIO_PERCENTILES}
write_bw_log=${RES_DIR}/${workload}
write_iops_log=${RES_DIR}/${workload}
write_hist_log=${RES_DIR}/${workload}
log_hist_msec=${LOG_HIST_MSEC}
log_hist_coarseness=${LOG_HIST_COARSENESS}
EOF2

    if [[ "$PER_IO_LAT_LOG" == "1" ]]; then
        cat >> "$outfile" <<EOF2
write_lat_log=${RES_DIR}/${workload}
log_entries=1048576
EOF2
    fi

    cat >> "$outfile" <<EOF2

[${workload}]
stonewall
EOF2
}

append_csvs_from_json() {
    local json_file="$1"
    local workload="$2"
    local rep="$3"
    python3 - "$json_file" "$SUMMARY_CSV" "$PCT_CSV" "$RUN_ID" "$TEST_NAME" "$HOST" "$workload" "$rep" <<'PY'
import csv
import json
import os
import sys

json_file, summary_csv, pct_csv, run_id, test_name, host, workload, rep = sys.argv[1:9]
with open(json_file, 'r', encoding='utf-8') as f:
    data = json.load(f)

jobs = data.get('jobs', [])
if not jobs:
    sys.exit(0)

job = jobs[0]
direction = 'read' if job.get('read', {}).get('io_bytes', 0) > 0 else 'write'
st = job[direction]
clat = st.get('clat_ns') or st.get('clat_us') or {}
lat_unit = 'ns' if 'clat_ns' in st else 'us'

summary_row = {
    'run_id': run_id,
    'test_name': test_name,
    'host': host,
    'workload': workload,
    'repeat': rep,
    'direction': direction,
    'jobname': job.get('jobname', workload),
    'usr_cpu': job.get('usr_cpu'),
    'sys_cpu': job.get('sys_cpu'),
    'read_bw_bytes': job.get('read', {}).get('bw_bytes'),
    'read_iops': job.get('read', {}).get('iops'),
    'write_bw_bytes': job.get('write', {}).get('bw_bytes'),
    'write_iops': job.get('write', {}).get('iops'),
    f'clat_min_{lat_unit}': clat.get('min'),
    f'clat_max_{lat_unit}': clat.get('max'),
    f'clat_mean_{lat_unit}': clat.get('mean'),
    f'clat_stddev_{lat_unit}': clat.get('stddev'),
    'total_ios': st.get('total_ios'),
    'io_bytes': st.get('io_bytes'),
    'runtime_ms': st.get('runtime'),
    'bw_bytes': st.get('bw_bytes'),
    'iops': st.get('iops'),
}

summary_fields = list(summary_row.keys())
write_header = not os.path.exists(summary_csv)
with open(summary_csv, 'a', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, fieldnames=summary_fields)
    if write_header:
        w.writeheader()
    w.writerow(summary_row)

pct = clat.get('percentile', {}) or {}
write_header = not os.path.exists(pct_csv)
with open(pct_csv, 'a', newline='', encoding='utf-8') as f:
    fields = ['run_id','test_name','host','workload','repeat','direction','percentile','value','unit']
    w = csv.DictWriter(f, fieldnames=fields)
    if write_header:
        w.writeheader()
    for p, v in sorted(pct.items(), key=lambda kv: float(kv[0])):
        w.writerow({
            'run_id': run_id,
            'test_name': test_name,
            'host': host,
            'workload': workload,
            'repeat': rep,
            'direction': direction,
            'percentile': p,
            'value': v,
            'unit': lat_unit,
        })
PY
}

run_one() {
    local workload="$1"
    local rep="$2"
    local jobfile="${TMP_DIR}/${workload}.run${rep}.fio"
    local outfile="${RES_DIR}/${workload}.run${rep}.json"
    local stdoutfile="${RES_DIR}/${workload}.run${rep}.stdout.txt"

    make_jobfile "$workload" "$jobfile"

    echo "[$(date -u +%H:%M:%S)] workload=${workload} repeat=${rep} fio_cpus=${FIO_CPUS} irq_cpu=${IRQ_TARGET_CPU}"
    taskset -c "$FIO_CPUS" "$FIO_BIN" --output-format=json+ --output="$outfile" "$jobfile" \
        > "$stdoutfile" 2>&1

    append_csvs_from_json "$outfile" "$workload" "$rep"

    if have_cmd fio_jsonplus_clat2csv; then
        ( set +e; fio_jsonplus_clat2csv "$outfile" > "${RES_DIR}/${workload}.run${rep}.clat.csv" ) || true
    fi
}

main() {
    collect_static
    maybe_disable_nvme_coalescing
    set_irq_affinity

    local total_cases=0
    local w
    for w in $WORKLOADS; do
        total_cases=$((total_cases + REPEATS))
    done
    local collect_secs=$(( total_cases * (RUNTIME + RAMP_TIME + 5) + 30 ))

    start_collectors "$collect_secs"
    start_stress_hogs
    trap 'stop_stress_hogs; stop_collectors' EXIT

    for w in $WORKLOADS; do
        local rep
        for rep in $(seq 1 "$REPEATS"); do
            snapshot_proc "pre_${w}_r${rep}"
            xen_debug_snapshot "pre_${w}_r${rep}"
            run_one "$w" "$rep"
            xen_debug_snapshot "post_${w}_r${rep}"
            snapshot_proc "post_${w}_r${rep}"
            sleep 3
        done
    done

    stop_stress_hogs
    stop_collectors
    trap - EXIT

    if [[ -n "$NVME_CTRL" ]] && have_cmd nvme; then
        capture_cmd nvme_get_feat_08_final nvme get-feature "$NVME_CTRL" -f 0x08 -H
        capture_cmd nvme_get_feat_09_final nvme get-feature "$NVME_CTRL" -f 0x09 -H
    fi

    xen_debug_snapshot after
    snapshot_proc after

    cat > "${META_DIR}/README.txt" <<EOF2
Top-level files:
  summary.csv        one row per fio run
  percentiles.csv    one row per percentile per fio run

Important directories:
  meta/              run metadata, actions and warnings
  env/               static snapshots and pre/post proc snapshots
  raw/               time-series host telemetry if tools exist
  results/           fio json+, stdout, bw/iops logs, histogram logs
  tmp/               generated fio jobfiles and helper PID files

Doorbell validation notes:
  - This script pins matching IRQs to IRQ_TARGET_CPU.
  - It pins fio via both taskset and fio cpus_allowed/cpus_allowed_policy.
  - If XEN_DEBUG_KEYS is set, this script calls xl debug-keys before/after each
    fio run and stores xl dmesg snapshots under:
      env/xl-dmesg.<tag>.before-debug-key.txt
      env/xl-dmesg.<tag>.after-debug-key.txt
EOF2

    if [[ "$ARCHIVE" == "1" ]]; then
        tar -C "$OUT_BASE" -czf "${RUN_DIR}.tar.gz" "$(basename "$RUN_DIR")"
        echo "Archive: ${RUN_DIR}.tar.gz"
    fi
    echo "Run dir: ${RUN_DIR}"
}

main "$@"
