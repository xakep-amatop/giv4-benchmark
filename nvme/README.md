# NVMe measurements

The NVMe results and methods are in sections 1–5 of the [combined report](../report.pdf).

`evidence/` holds the 12 complete selected runs and the shared boot files. No files from a selected run have been removed. Use the [run index](../provenance/SCENARIOS.md) to find each scenario.

`data/nvme.json` contains trial values, comparisons and CPU accounting. The CSV files provide the same types of measurements in table form. `data/doorbells.json` also contains the per-CPU Xen counter arrays. `data/evidence-manifest.json` records the hashes of all 5,182 run and boot files.

`analyze_doorbells.py` reads the original fio and Xen counter snapshots, checks the stored numbers and recalculates the counter tables. It uses Python 3 and the standard library.

Preparation and test scripts are in [scripts/nvme-support](../scripts/nvme-support/). Run-specific copies of the runners and the exact workload commands remain in each run directory.

`python3 nvme/analyze_latency.py` (from the package root) reads all selected raw fio histograms and maxima. It writes `data/latency-trials.csv` and `data/latency-tails.csv`, including threshold bounds and source paths. Contention is grouped separately. It uses the existing `nvme.json` only as a selection index and does not regenerate that file or the document figures.

`python3 nvme/analyze_performance.py` recalculates the 96 trial IOPS/latency records, 16 OFF/ON median comparisons and 12 full-run CPU intervals. Percentiles are recalculated from raw histograms; CPU denominators include measured and warmup I/O. It checks the existing values and writes `data/recalculated-*.csv`. It does not require a positive ON effect. Both analysis scripts use Python 3 and the standard library.
