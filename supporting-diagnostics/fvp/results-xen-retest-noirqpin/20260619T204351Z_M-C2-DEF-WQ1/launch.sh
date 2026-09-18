#!/usr/bin/env bash
set -Eeuo pipefail
cd /media/mykola_kvach/data/gicv4/arm_fvp_vlpi
set -a; . /media/mykola_kvach/data/gicv4/arm_fvp_vlpi/wakeup-report/results-xen-retest-noirqpin/20260619T204351Z_M-C2-DEF-WQ1/launch.env; set +a
./run.sh build-xen
./run.sh package
./run.sh run
