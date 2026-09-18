#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
python3 -B -m unittest -q test_xen test_native test_required_counters test_full_summary
python3 -B -m unittest discover -q -s tests
