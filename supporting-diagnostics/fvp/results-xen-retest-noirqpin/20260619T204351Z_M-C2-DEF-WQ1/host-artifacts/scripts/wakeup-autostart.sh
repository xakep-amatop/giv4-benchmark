#!/usr/bin/env bash
set -Eeuo pipefail

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/xen-4.20/bin:${PATH}"

ENV_FILE="${WAKEUP_AUTOSTART_ENV:-/etc/wakeup-autostart.env}"
COLLECTOR="${WAKEUP_COLLECTOR_CMD:-/usr/local/sbin/wakeup-collect-dom0.sh}"
RESULT_ROOT="${WAKEUP_RESULT_ROOT:-/run/wakeup-results}"
GUEST_TIMEOUT="${WAKEUP_GUEST_TIMEOUT:-0}"
watchdog_pid=""

log() {
    printf 'wakeup-autostart: %s\n' "$*"
}

start_watchdog() {
    if [[ -n "${GUEST_TIMEOUT}" && "${GUEST_TIMEOUT}" != "0" ]]; then
        (
            sleep "${GUEST_TIMEOUT}"
            if [[ -w /proc/sysrq-trigger ]]; then
                echo o > /proc/sysrq-trigger || true
            elif command -v poweroff >/dev/null 2>&1; then
                poweroff -f || true
            elif command -v halt >/dev/null 2>&1; then
                halt -f || true
            fi
        ) &
        watchdog_pid="$!"
    fi
}

stop_watchdog() {
    if [[ -n "${watchdog_pid}" ]]; then
        kill "${watchdog_pid}" 2>/dev/null || true
        wait "${watchdog_pid}" 2>/dev/null || true
    fi
}

if [[ ! -r "${ENV_FILE}" ]]; then
    log "no ${ENV_FILE}; skipping"
    exit 0
fi

set -a
. "${ENV_FILE}"
set +a

TEST_ID="${TEST_ID:-manual}"
RUN_ID="${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)_${TEST_ID}}"
RUN_DIR="${RUN_DIR:-${RESULT_ROOT}/${RUN_ID}}"
RESULTS_ROOT="${RESULTS_ROOT:-${RESULT_ROOT}}"
export TEST_ID RUN_ID RUN_DIR RESULTS_ROOT

start_watchdog
trap stop_watchdog EXIT

mkdir -p "${RUN_DIR}"

log "starting ${TEST_ID}; RUN_DIR=${RUN_DIR}"
rc=0
if [[ -x "${COLLECTOR}" ]]; then
    "${COLLECTOR}" || rc=$?
else
    echo "collector not executable: ${COLLECTOR}" > "${RUN_DIR}/fio-console.txt"
    echo "FAIL" > "${RUN_DIR}/status.txt"
    rc=127
fi

log "collector exited rc=${rc}; streaming result bundle"
stop_watchdog
echo "WAKEUP_RESULT_TAR_BEGIN ${RUN_ID}"
tar -C "${RUN_DIR}" -cz . | base64
echo "WAKEUP_RESULT_TAR_END ${RUN_ID} rc=${rc}"
sync || true

if [[ "${WAKEUP_POWEROFF:-1}" == "1" ]]; then
    log "requesting poweroff"
    if [[ -w /proc/sysrq-trigger ]]; then
        echo o > /proc/sysrq-trigger || true
    elif command -v poweroff >/dev/null 2>&1; then
        poweroff -f || true
    elif command -v halt >/dev/null 2>&1; then
        halt -f || true
    fi
fi

exit "${rc}"
