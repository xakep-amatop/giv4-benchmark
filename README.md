# Xen GICv4: NVMe and network results

[Read the report](report.pdf). Editable copies are available in [DOCX](report.docx) and [ODT](report.odt), with the same text in [Markdown](report.md) and [HTML](report.html). The report starts with NVMe, followed by network results.

The tests compare direct mode OFF and ON on AWS c7g.metal. Network tests also include BASE without the GICv4 series. The traffic generator is c8gn.4xlarge.

## Tested code

- NVMe OFF/ON: [gicv4-bench-v3-nvme](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-nvme).
- Network OFF/ON: [gicv4-bench-v3](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3).
- Network BASE: [gicv4-bench-v3-base](https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-base).

The tested series includes GICv4.1 support beyond the GICv4.0 RFC. [Pinned source revisions](provenance/SOURCE-REVISIONS.md) map the published code to the original build records.

## Files

| Path | Contents |
| --- | --- |
| `report.*` | The combined report, including methods, tables, figures and conclusions. |
| `figures/` | The seven report figures in SVG, PDF and PNG. |
| `nvme/evidence/<run>/` | Complete logs from the 12 selected NVMe runs: 4,896 files, including warmups, fio output, Xen counters, CPU/IRQ snapshots, errors and recorded runner versions. |
| `nvme/evidence/boot-context/` | All 286 shared boot and preflight files from the eight NVMe boot archives. |
| `nvme/data/` | NVMe results, comparisons, scheduled CPU time and parsed counters in JSON/CSV. |
| `network/evidence/gicv4-netbench-v4-results/` | Four complete sessions: BASE, OFF, ON and the native UDP reference. Includes sender and receiver logs, queue checks, counters, errors and settings. |
| `network/evidence/harness/` | The network test scripts and their recorded configuration and instructions. |
| `network/*.csv`, `network/analysis.json` | Network results by trial and flow, mode comparisons and Xen counter values, including per-CPU arrays. |
| `scripts/nvme-support/` | NVMe preparation, test and collection scripts. The exact runner copies and commands used in each run are also in its evidence directory. |
| `scripts/doorbell-history/` | Earlier benchmark scripts used with the saved wakeup diagnostics. |
| `supporting-diagnostics/fvp/` | Complete data from three mainline/GICv3 FVP tests used in the short contention discussion. Each run includes its recorded scripts under `host-artifacts/scripts/`. |
| `supporting-diagnostics/doorbell-history/` | Earlier boot and wakeup logs used to interpret the contention results. |
| `notes/` | Setup, methodology and wakeup notes from the testing work. |
| `provenance/` | Selected-run index, archive/file hashes, source revisions and build metadata. |
| `nvme/analyze_*.py`, `network/analyze.py` | Scripts that check the raw measurements and calculate counter and performance statistics. |

## Included tests

- NVMe: 36 ordinary reads, 12 CPU-contention trials, 24 single-volume QD trials and 24 four-volume QD trials.
- Xen network: 54 UDP trials with four/eight flows and 18 TCP trials with one/four flows.
- Native network: 18 UDP reference trials.
- FVP: three QD1 worker/hog tests. These are used only to discuss scheduling and CPU/IRQ placement; they are not combined with AWS performance results.

The [run index](provenance/SCENARIOS.md) links to every selected run. All files collected under these run directories are preserved, including failed control checks. Older network sessions and smoke runs are not part of the report.

## Reading the data

For NVMe, `run.json` records the arguments and boot identity. Each trial directory contains fio JSON, its command, and before/after snapshots. For network, session and trial records include sender and receiver results, fixed flow maps and actual queue checks. The raw data are unchanged.

The report gives the settings needed to understand the comparisons. [Source revisions](provenance/SOURCE-REVISIONS.md), full configurations and binary identities are kept separately in `provenance/builds/` and the original logs.

To check file integrity, run this command from this directory:

```sh
sha256sum -c MANIFEST.sha256
```

The analysis scripts use Python 3 and its standard library. They read the saved measurements; they do not contact the test machines. The test scripts are historical records of the measurement setup, with their original environment requirements. The current conclusions are in the combined report.
