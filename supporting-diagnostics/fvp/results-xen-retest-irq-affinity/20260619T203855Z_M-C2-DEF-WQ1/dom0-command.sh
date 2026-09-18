#!/usr/bin/env bash
set -Eeuo pipefail
set -a; . /media/mykola_kvach/data/gicv4/arm_fvp_vlpi/wakeup-report/results-xen-retest-irq-affinity/20260619T203855Z_M-C2-DEF-WQ1/collect.env; set +a
collector=/usr/local/sbin/wakeup-collect-dom0.sh
if [[ ! -x "${collector}" ]]; then
    echo "collector not executable: ${collector}" >&2
    exit 127
fi
"${collector}"
