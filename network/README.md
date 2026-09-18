# Network measurements

The network results and methods are in sections 6–13 of the [combined report](../report.pdf).

`evidence/` contains all 5,684 original files from the four selected sessions and their test scripts. `evidence-manifest.json` records the input archive hash and the hash of each file. Paths in its `files` list are relative to `evidence/`.

| File | Contents |
| --- | --- |
| `trials.csv` | Results and control checks for all 90 trials. |
| `flows.csv` | Sender and receiver values for all 477 flow pairs. |
| `comparisons.csv` | ON/OFF, ON/BASE and OFF/BASE comparisons. |
| `xen-counters.csv` | Counter changes, rates and counts per received GiB. |
| `xen-per-cpu.csv` | Per-CPU Xen counter changes. |
| `analysis.json` | Full statistics, counter arrays and recorded errors. |
| `validation.json`, `VALIDATION.md` | Checks of the numbers and test controls. |

`analyze.py` recalculates these statistics from the raw records with Python 3 and its standard library. It does not run network traffic. All 54 Xen UDP trials pass the recorded controls. Fifteen of the 18 TCP trials have different generator TX queues than requested; these results and failed checks are retained.

The original network test scripts, configuration and instructions are in [evidence/harness](evidence/harness/).
