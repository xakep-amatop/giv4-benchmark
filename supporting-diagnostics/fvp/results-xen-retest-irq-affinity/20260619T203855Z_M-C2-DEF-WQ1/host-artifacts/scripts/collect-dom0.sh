#!/usr/bin/env bash
set -Eeuo pipefail

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/xen-4.20/bin:${PATH}"

TEST_ID="${TEST_ID:-manual}"
RESULTS_ROOT="${RESULTS_ROOT:-wakeup-report/results}"
RUN_DIR="${RUN_DIR:-${RESULTS_ROOT}/$(date -u +%Y%m%dT%H%M%SZ)_${TEST_ID}}"

PLATFORM="${PLATFORM:-unknown}"
XEN_REF="${XEN_REF:-unknown}"
XEN_SHA="${XEN_SHA:-unknown}"
LINUX_SHA="${LINUX_SHA:-unknown}"
GIC_MODE="${GIC_MODE:-unknown}"
SCHEDULER="${SCHEDULER:-unknown}"
SCHED_RATELIMIT_US="${SCHED_RATELIMIT_US:-unknown}"
PHYSICAL_CPUS="${PHYSICAL_CPUS:-unknown}"
GUEST_VCPUS="${GUEST_VCPUS:-unknown}"
DOMAIN_SCOPE="${DOMAIN_SCOPE:-dom0}"
WFI_MODE="${WFI_MODE:-}"
WORKLOAD="${WORKLOAD:-wakeup_qd1}"

BENCH_BACKEND="${BENCH_BACKEND:-embedded}"
EMBEDDED_BENCH_CMD="${EMBEDDED_BENCH_CMD:-/usr/local/sbin/run-bench-dom0.sh}"
FIO_DEVICE="${FIO_DEVICE:-}"
FIO_DEVICE_AUTO="${FIO_DEVICE_AUTO:-1}"
FIO_DEVICE_WAIT_SECONDS="${FIO_DEVICE_WAIT_SECONDS:-30}"
FIO_ENGINE="${FIO_ENGINE:-libaio}"
RUNTIME="${RUNTIME:-90}"
RAMP_TIME="${RAMP_TIME:-15}"
REPEATS="${REPEATS:-1}"
BS="${BS:-4k}"
IODEPTH="${IODEPTH:-1}"
NUMJOBS="${NUMJOBS:-1}"
ENABLE_STRESS="${ENABLE_STRESS:-0}"
FIO_CPU="${FIO_CPU:-1}"
STRESS_CPU="${STRESS_CPU:-0}"
IRQ_TARGET_CPU="${IRQ_TARGET_CPU:-1}"
IRQ_GREP="${IRQ_GREP:-nvme}"
IRQ_LIST="${IRQ_LIST:-}"

XEN_PERFC_SHOW_CMD="${XEN_PERFC_SHOW_CMD:-}"
XEN_PERFC_RESET_CMD="${XEN_PERFC_RESET_CMD:-}"
XEN_DMESG_CMD="${XEN_DMESG_CMD:-xl dmesg}"
CAPTURE_TIMEOUT="${CAPTURE_TIMEOUT:-15}"
XEN_CAPTURE_TIMEOUT="${XEN_CAPTURE_TIMEOUT:-10}"

mkdir -p "${RUN_DIR}"

REQUIRED_FILES=(
    xen-command-line.txt
    dom0-command-line.txt
    xen-config.txt
    linux-config.txt
    xen-version.txt
    linux-version.txt
    scheduler-before.txt
    scheduler-after.txt
    perfc-before.txt
    perfc-after.txt
    perfc-delta.txt
    interrupts-before.txt
    interrupts-after.txt
    interrupts-delta.txt
    fio.json
    fio-console.txt
    dmesg.txt
    xen-dmesg.txt
    status.txt
)

log() {
    printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*" | tee -a "${RUN_DIR}/actions.txt"
}

write_unavailable() {
    local file="$1"
    local why="$2"
    printf 'UNAVAILABLE: %s\n' "${why}" > "${RUN_DIR}/${file}"
}

ensure_required_files() {
    local file

    for file in "${REQUIRED_FILES[@]}"; do
        if [[ ! -e "${RUN_DIR}/${file}" ]]; then
            write_unavailable "${file}" "not collected before run exit"
        fi
    done
}

have_cmd() {
    command -v "$1" >/dev/null 2>&1
}

run_with_timeout() {
    local seconds="$1"
    shift

    if [[ -n "${seconds}" && "${seconds}" != "0" ]] && have_cmd timeout; then
        timeout "${seconds}" "$@"
    else
        "$@"
    fi
}

find_fio_device() {
    local dev

    for dev in /dev/nvme*n1 /dev/vd? /dev/xvd? /dev/sd?; do
        if [[ -b "${dev}" ]]; then
            printf '%s\n' "${dev}"
            return 0
        fi
    done
    return 1
}

wait_for_fio_device() {
    local deadline=$((SECONDS + FIO_DEVICE_WAIT_SECONDS))

    while (( SECONDS <= deadline )); do
        find_fio_device && return 0
        sleep 1
    done
    return 1
}

capture_file() {
    local dest="$1"
    local src="$2"

    if [[ -r "${src}" ]]; then
        cp "${src}" "${RUN_DIR}/${dest}" 2>/dev/null ||
            write_unavailable "${dest}" "failed to copy ${src}"
    else
        write_unavailable "${dest}" "${src} is not readable"
    fi
}

capture_cmd() {
    local dest="$1"
    local timeout_s="${CAPTURE_TIMEOUT}"
    shift
    if [[ "${1:-}" == "--timeout" ]]; then
        timeout_s="$2"
        shift 2
    fi

    if run_with_timeout "${timeout_s}" "$@" > "${RUN_DIR}/${dest}" 2>&1; then
        return 0
    fi
    printf '\nUNAVAILABLE_OR_FAILED: command exited non-zero: %s\n' "$*" >> "${RUN_DIR}/${dest}"
    return 0
}

capture_shell_cmd() {
    local dest="$1"
    local cmd="$2"
    local timeout_s="${3:-${CAPTURE_TIMEOUT}}"

    if [[ -z "${cmd}" ]]; then
        write_unavailable "${dest}" "command not configured"
        return 0
    fi
    run_with_timeout "${timeout_s}" bash -c "${cmd}" > "${RUN_DIR}/${dest}" 2>&1 ||
        printf '\nUNAVAILABLE_OR_FAILED: command exited non-zero: %s\n' "${cmd}" >> "${RUN_DIR}/${dest}"
}

scheduler_snapshot() {
    local dest="$1"

    {
        if ! have_cmd xl; then
            echo "UNAVAILABLE: xl is not in PATH"
            return 0
        fi
        echo "### xl cpupool-list -c"
        run_with_timeout "${XEN_CAPTURE_TIMEOUT}" xl cpupool-list -c || true
        case "${SCHEDULER}" in
            credit2)
                echo
                echo "### xl sched-credit2 -s"
                run_with_timeout "${XEN_CAPTURE_TIMEOUT}" xl sched-credit2 -s || true
                ;;
            rtds)
                echo
                echo "### xl sched-rtds -s"
                run_with_timeout "${XEN_CAPTURE_TIMEOUT}" xl sched-rtds -s || true
                ;;
            null)
                echo
                echo "### null scheduler selected"
                ;;
            *)
                echo
                echo "### scheduler '${SCHEDULER}' has no collector-specific query"
                ;;
        esac
    } > "${RUN_DIR}/${dest}" 2>&1
}

set_irq_affinity() {
    local irq
    local irqs="${IRQ_LIST}"

    if [[ -z "${irqs}" && -r /proc/interrupts ]]; then
        irqs="$(awk -v pat="${IRQ_GREP}" 'index($0, pat) { gsub(":", "", $1); print $1 }' /proc/interrupts)"
    fi

    for irq in ${irqs}; do
        if [[ -w "/proc/irq/${irq}/smp_affinity_list" ]]; then
            echo "${IRQ_TARGET_CPU}" > "/proc/irq/${irq}/smp_affinity_list" || true
            log "pinned IRQ ${irq} to CPU${IRQ_TARGET_CPU}"
        fi
    done
}

write_metadata() {
    local status="$1"
    python3 - "$RUN_DIR/metadata.json" "$status" <<'PY'
import json
import os
import sys
from datetime import datetime, timezone

path = sys.argv[1]
status = sys.argv[2]
try:
    with open(path) as f:
        data = json.load(f)
except Exception:
    data = {}

env_keys = [
    "TEST_ID", "PLATFORM", "XEN_REF", "XEN_SHA", "LINUX_SHA", "GIC_MODE",
    "SCHEDULER", "SCHED_RATELIMIT_US", "PHYSICAL_CPUS", "GUEST_VCPUS",
    "DOMAIN_SCOPE", "WFI_MODE", "WORKLOAD", "BENCH_BACKEND",
    "EMBEDDED_BENCH_CMD", "FIO_DEVICE", "FIO_DEVICE_AUTO",
    "FIO_DEVICE_WAIT_SECONDS", "FIO_ENGINE",
    "RUNTIME", "RAMP_TIME", "REPEATS", "BS", "IODEPTH", "NUMJOBS",
    "ENABLE_STRESS", "FIO_CPU", "STRESS_CPU", "IRQ_TARGET_CPU", "IRQ_GREP",
    "CAPTURE_TIMEOUT", "XEN_CAPTURE_TIMEOUT",
]
for key in env_keys:
    data[key.lower()] = os.environ.get(key, "")
data["timestamp_utc"] = data.get("timestamp_utc") or datetime.now(timezone.utc).isoformat(timespec="seconds")
data["status"] = status
data["collector"] = "wakeup-report/collect-dom0.sh"
data["hostname"] = os.uname().nodename
with open(path, "w") as f:
    json.dump(data, f, indent=2, sort_keys=True)
    f.write("\n")
PY
}

interrupt_delta() {
    python3 - "$RUN_DIR/interrupts-before.txt" "$RUN_DIR/interrupts-after.txt" "$RUN_DIR/interrupts-delta.txt" <<'PY'
import re
import sys
from pathlib import Path

def totals(path):
    out = {}
    for line in Path(path).read_text(errors="ignore").splitlines():
        m = re.match(r"\s*([^:\s]+):\s+(.*)", line)
        if not m:
            continue
        name, rest = m.groups()
        nums = [int(x) for x in re.findall(r"\b\d+\b", rest)]
        out[name] = sum(nums)
    return out

before = totals(sys.argv[1])
after = totals(sys.argv[2])
lines = []
for key in sorted(set(before) | set(after)):
    delta = after.get(key, 0) - before.get(key, 0)
    if delta:
        lines.append(f"{key},{delta}")
Path(sys.argv[3]).write_text("irq,delta\n" + "\n".join(lines) + ("\n" if lines else ""))
PY
}

perfc_delta() {
    python3 - "$RUN_DIR/perfc-before.txt" "$RUN_DIR/perfc-after.txt" "$RUN_DIR/perfc-delta.txt" <<'PY'
import re
import sys
from pathlib import Path

def parse(path):
    text = Path(path).read_text(errors="ignore")
    if text.startswith("UNAVAILABLE"):
        return {}
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(("(", "XEN", "###")):
            continue
        nums = [int(x) for x in re.findall(r"CPU\d+\[\s*(\d+)\]|\b(\d+)\b", line) for x in x if x]
        if not nums:
            continue
        name = re.split(r"\s{2,}", line.strip(), maxsplit=1)[0]
        if name:
            values[name] = sum(nums)
    return values

before = parse(sys.argv[1])
after = parse(sys.argv[2])
if not after:
    Path(sys.argv[3]).write_text("UNAVAILABLE: perfc snapshots unavailable or unparsable\n")
    raise SystemExit(0)
lines = ["counter,delta"]
for key in sorted(set(before) | set(after)):
    delta = after.get(key, 0) - before.get(key, 0)
    if delta:
        lines.append(f"{key},{delta}")
Path(sys.argv[3]).write_text("\n".join(lines) + "\n")
PY
}

stress_pid=""
cleanup() {
    if [[ -n "${stress_pid}" ]]; then
        kill "${stress_pid}" 2>/dev/null || true
        wait "${stress_pid}" 2>/dev/null || true
    fi
    ensure_required_files
}
trap cleanup EXIT INT TERM

run_fio_once() {
    local repeat="$1"
    local out_json="${RUN_DIR}/fio.repeat${repeat}.json"
    local out_txt="${RUN_DIR}/fio.repeat${repeat}.console.txt"
    local -a cmd=(
        fio
        --name="${TEST_ID}_${WORKLOAD}_r${repeat}"
        --filename="${FIO_DEVICE}"
        --readonly=1
        --rw=randread
        --bs="${BS}"
        --iodepth="${IODEPTH}"
        --numjobs="${NUMJOBS}"
        --ioengine="${FIO_ENGINE}"
        --direct=1
        --time_based=1
        --runtime="${RUNTIME}"
        --ramp_time="${RAMP_TIME}"
        --group_reporting=1
        --norandommap=1
        --randrepeat=0
        --output-format=json
        --output="${out_json}"
    )

    if [[ -n "${FIO_CPU}" ]]; then
        taskset -c "${FIO_CPU}" "${cmd[@]}" > "${out_txt}" 2>&1
    else
        "${cmd[@]}" > "${out_txt}" 2>&1
    fi
}

run_embedded_bench_once() {
    local repeat="$1"
    local embedded_out="${RUN_DIR}/embedded-bench/repeat${repeat}"
    local out_txt="${RUN_DIR}/fio.repeat${repeat}.console.txt"
    local json_path
    local rc=0

    mkdir -p "${embedded_out}"
    if env \
        NVME_DEV="${FIO_DEVICE}" \
        IODEPTHS="${IODEPTH}" \
        NUMJOBS="${NUMJOBS}" \
        BS_LIST="${BS}" \
        RW_LIST="randread" \
        RUNTIME="${RUNTIME}" \
        RAMP="${RAMP_TIME}" \
        FIO_ENGINE="${FIO_ENGINE}" \
        ALLOW_DESTRUCTIVE=0 \
        FILE_MODE=0 \
        "${EMBEDDED_BENCH_CMD}" \
            --label "${TEST_ID}_${WORKLOAD}_r${repeat}" \
            --out "${embedded_out}" \
            --dev "${FIO_DEVICE}" \
            --runtime "${RUNTIME}" \
            --ramp "${RAMP_TIME}" \
            --engine "${FIO_ENGINE}" > "${out_txt}" 2>&1; then
        rc=0
    else
        rc=$?
    fi

    json_path="$(find "${embedded_out}/fio" -maxdepth 1 -type f -name '*.json' 2>/dev/null | sort | tail -n1 || true)"
    if [[ -n "${json_path}" ]]; then
        cp "${json_path}" "${RUN_DIR}/fio.repeat${repeat}.json"
    fi

    return "${rc}"
}

status="FAIL"
write_metadata "INCOMPLETE"
echo "INCOMPLETE" > "${RUN_DIR}/status.txt"

if [[ -z "${FIO_DEVICE}" ]]; then
    if [[ "${FIO_DEVICE_AUTO}" == "1" ]]; then
        FIO_DEVICE="$(wait_for_fio_device || true)"
        export FIO_DEVICE
        if [[ -n "${FIO_DEVICE}" ]]; then
            log "auto-selected FIO_DEVICE=${FIO_DEVICE}"
        fi
    fi
    if [[ -z "${FIO_DEVICE}" ]]; then
        echo "FIO_DEVICE must be supplied explicitly or autodetected" > "${RUN_DIR}/fio-console.txt"
        write_unavailable "fio.json" "FIO_DEVICE was not supplied and autodetect found no block device"
        write_metadata "FAIL"
        echo "FAIL" > "${RUN_DIR}/status.txt"
        exit 2
    fi
fi

if [[ ! -e "${FIO_DEVICE}" ]]; then
    echo "FIO_DEVICE does not exist: ${FIO_DEVICE}" > "${RUN_DIR}/fio-console.txt"
    write_unavailable "fio.json" "FIO_DEVICE does not exist"
    write_metadata "FAIL"
    echo "FAIL" > "${RUN_DIR}/status.txt"
    exit 2
fi

case "${BENCH_BACKEND}" in
    embedded)
        if [[ ! -x "${EMBEDDED_BENCH_CMD}" ]]; then
            echo "embedded benchmark is not executable: ${EMBEDDED_BENCH_CMD}" > "${RUN_DIR}/fio-console.txt"
            write_unavailable "fio.json" "embedded benchmark is not executable"
            write_metadata "FAIL"
            echo "FAIL" > "${RUN_DIR}/status.txt"
            exit 2
        fi
        ;;
    collector)
        if ! have_cmd fio; then
            echo "fio is not in PATH" > "${RUN_DIR}/fio-console.txt"
            write_unavailable "fio.json" "fio is not in PATH"
            write_metadata "FAIL"
            echo "FAIL" > "${RUN_DIR}/status.txt"
            exit 2
        fi
        ;;
    *)
        echo "unsupported BENCH_BACKEND=${BENCH_BACKEND}" > "${RUN_DIR}/fio-console.txt"
        write_unavailable "fio.json" "unsupported BENCH_BACKEND"
        write_metadata "FAIL"
        echo "FAIL" > "${RUN_DIR}/status.txt"
        exit 2
        ;;
esac

if [[ -n "${FIO_CPU}" ]] || [[ "${ENABLE_STRESS}" == "1" ]]; then
    have_cmd taskset || {
        echo "taskset is required for pinned wakeup profiles" > "${RUN_DIR}/fio-console.txt"
        write_metadata "FAIL"
        echo "FAIL" > "${RUN_DIR}/status.txt"
        exit 2
    }
fi

log "collecting ${TEST_ID} ${WORKLOAD} into ${RUN_DIR}"
set_irq_affinity

capture_shell_cmd "xen-dmesg.txt" "${XEN_DMESG_CMD}" "${XEN_CAPTURE_TIMEOUT}"
capture_file "dom0-command-line.txt" /proc/cmdline
capture_cmd "linux-version.txt" uname -a
if [[ -r /proc/config.gz ]] && have_cmd zcat; then
    zcat /proc/config.gz > "${RUN_DIR}/linux-config.txt" 2>/dev/null ||
        write_unavailable "linux-config.txt" "failed to read /proc/config.gz"
else
    write_unavailable "linux-config.txt" "no /proc/config.gz"
fi
if have_cmd xl; then
    capture_cmd "xen-version.txt" --timeout "${XEN_CAPTURE_TIMEOUT}" xl info
    grep -E "Command line:|Xen command line|Boot arguments" "${RUN_DIR}/xen-dmesg.txt" \
        > "${RUN_DIR}/xen-command-line.txt" 2>/dev/null ||
        write_unavailable "xen-command-line.txt" "could not find Xen command line in xen-dmesg"
else
    write_unavailable "xen-version.txt" "xl is not in PATH"
    write_unavailable "xen-command-line.txt" "xl is not in PATH"
fi
write_unavailable "xen-config.txt" "Xen .config is not exposed in Dom0; attach build tree config separately"

scheduler_snapshot "scheduler-before.txt"
capture_file "interrupts-before.txt" /proc/interrupts
if [[ -n "${XEN_PERFC_RESET_CMD}" ]]; then
    log "resetting configured Xen perfc counters"
    run_with_timeout "${XEN_CAPTURE_TIMEOUT}" bash -c "${XEN_PERFC_RESET_CMD}" >> "${RUN_DIR}/actions.txt" 2>&1 || true
fi
capture_shell_cmd "perfc-before.txt" "${XEN_PERFC_SHOW_CMD}" "${XEN_CAPTURE_TIMEOUT}"

if [[ "${ENABLE_STRESS}" == "1" ]]; then
    log "starting CPU stress on CPU${STRESS_CPU}"
    taskset -c "${STRESS_CPU}" sh -c 'while :; do :; done' &
    stress_pid="$!"
fi

fio_rc=0
: > "${RUN_DIR}/fio-console.txt"
for repeat in $(seq 1 "${REPEATS}"); do
    log "fio repeat ${repeat}/${REPEATS}: bs=${BS} qd=${IODEPTH} numjobs=${NUMJOBS}"
    if [[ "${BENCH_BACKEND}" == "embedded" ]]; then
        run_one=(run_embedded_bench_once)
    else
        run_one=(run_fio_once)
    fi
    if "${run_one[@]}" "${repeat}"; then
        cat "${RUN_DIR}/fio.repeat${repeat}.console.txt" >> "${RUN_DIR}/fio-console.txt"
    else
        fio_rc=$?
        cat "${RUN_DIR}/fio.repeat${repeat}.console.txt" >> "${RUN_DIR}/fio-console.txt" || true
        echo "fio repeat ${repeat} failed with rc=${fio_rc}" >> "${RUN_DIR}/fio-console.txt"
        break
    fi
done

cleanup
stress_pid=""

last_json="$(ls -1 "${RUN_DIR}"/fio.repeat*.json 2>/dev/null | sort | tail -n1 || true)"
if [[ -n "${last_json}" ]]; then
    cp "${last_json}" "${RUN_DIR}/fio.json"
else
    write_unavailable "fio.json" "fio did not produce JSON"
fi

capture_shell_cmd "perfc-after.txt" "${XEN_PERFC_SHOW_CMD}" "${XEN_CAPTURE_TIMEOUT}"
capture_file "interrupts-after.txt" /proc/interrupts
scheduler_snapshot "scheduler-after.txt"
capture_cmd "dmesg.txt" dmesg -T
capture_shell_cmd "xen-dmesg-after.txt" "${XEN_DMESG_CMD}" "${XEN_CAPTURE_TIMEOUT}"

interrupt_delta || write_unavailable "interrupts-delta.txt" "failed to compute interrupt delta"
perfc_delta || write_unavailable "perfc-delta.txt" "failed to compute perfc delta"

if [[ "${fio_rc}" == "0" && -s "${RUN_DIR}/fio.json" && ! "$(head -n1 "${RUN_DIR}/fio.json")" =~ UNAVAILABLE ]]; then
    status="PASS"
else
    status="FAIL"
fi

echo "${status}" > "${RUN_DIR}/status.txt"
write_metadata "${status}"
log "finished ${TEST_ID}: ${status}"
exit "${fio_rc}"
