# NVMe test scripts

`nvme-retest/` contains the read-only fio runner, NVMe preflight checks, Xen counter reader, result summaries and their checks. `prepare-read-file.py` is the separate dataset preparation step: it writes a new test file before benchmarking. `nvme-preparation/` contains the original file-preparation commands and the managed-IRQ diagnosis. `collect-current-boot.sh` records the running system and Xen setup.

The exact runner versions and commands for the reported trials are stored with each run in [nvme/evidence](../../nvme/evidence/). These copies take precedence when checking a particular measurement.

The historical [run guide](../../notes/nvme/single-efi-run-guide.uk.md) and [methodology notes](../../notes/nvme/methodology-review.md) describe the environment used during testing. Their paths and boot-image names refer to that environment. This directory contains the test scripts, not the Xen binaries or their build tree.
