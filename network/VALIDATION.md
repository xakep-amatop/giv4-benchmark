# Validation of the selected measurements

The analysis independently reads the raw client/server JSON, Linux snapshots, full xenperf output, control readbacks and session plans. It does not use the previous report's rounded numbers as input.

| Check | Result |
| --- | --- |
| Selected complete sessions | 4 |
| Xen trials | 72: 54 UDP and 18 TCP |
| Native UDP reference trials | 18 |
| Raw matching client/server flow pairs | 477 |
| Numeric consistency checks | 55,086 passed |
| Endpoint control readbacks | 360 matched their saved expected values |
| Raw Xen counter snapshots | 144 parsed and checked against stored totals and deltas |
| UDP sender intervals | 12,960; none outside ±2% of target (9,720 intervals belong to Xen trials) |
| Xen UDP trials passing recorded controls | 54 / 54 |
| TCP trials with actual generator TX-placement drift | 15 / 18 |
| Generator boot identities | One across all selected trials |
| Xen network-contract identities | One across BASE/OFF/ON |

`PASS` in `validation.json` means that the recalculation and recorded-control audit completed successfully. It does not reclassify the 15 TCP placement failures as valid comparisons.

## Raw-data checks

- All planned trials have completion markers, no failure marker and matching case metadata. Each session's restoration reports contain no errors.
- Client/server cookies match, and receiver bytes agree with the client-side final receiver result. UDP payload length, requested rates, received byte counts and sequence/loss arithmetic are checked.
- Both endpoints' fixed controls match the saved network contract before and after every trial. Dom0 vCPUs retain the recorded one-to-one hard pinning. DUT boot IDs, generator boot IDs, Xen CPU count and expected Xen build IDs are checked.
- Actual target RX queue activity and IRQ CPU deltas are checked from raw NIC counters and `/proc/interrupts`. Generator TX distribution is computed from raw per-queue counters; every UDP trial passes, while 15 TCP trials fail.
- Dom0 scheduled time is recomputed from raw `xl list`, preserving its printed 0.1-second resolution. CPU/IRQ rates use the recorded snapshot midpoints.
- Full xenperf snapshots match their saved raw SHA256. Printed totals agree with array sums. Counter deltas, per-received-GiB values and the nine physical-CPU arrays are recalculated. No negative counter deltas are accepted.
- ENA allowances, errors and drops; link errors and drops; UDP socket errors; softnet drops/time-squeeze; and qdisc drops are checked on both endpoints. Receive-buffer errors are retained as measured outcomes.
- Every BASE/OFF trial has all observed Xen LPI entries on pCPU0. Every ON trial has equal LPI-entry and doorbell deltas.
- Within every UDP case, all ON scheduled-time/GiB observations are below all OFF observations. Within each UDP8 case, all ON receive-rate observations are above all OFF observations.

## Limits retained in the report

There is one boot per mode and three repetitions within each boot, in the fixed order BASE → OFF → ON. This is not independent replication across boots. Actual TCP transmission placement varies even though configured XPS remains fixed. The native reference has 64 online DUT CPUs rather than Xen's 16 pCPUs, so it is contextual. Xen counters cover all host activity and their snapshots are not atomic across the whole machine.

The 800 Mbit/s UDP8 BASE/OFF receive-buffer errors establish a buffer-overflow component, but they do not account for the entire application packet-count gap. The report does not assign an unmeasured cause to the remaining gap.
