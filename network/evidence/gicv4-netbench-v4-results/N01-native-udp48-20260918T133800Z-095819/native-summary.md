# Bare-metal UDP: four and eight flows

Each four/eight-flow pair has the same aggregate offered rate and 64-byte payload.
Eight distinct DUT RX queues are verified by traffic. Four-flow trials use the first four mappings.
Generator CPUs 8..15 target TX q0..q7; generator IRQs use CPUs 0..7. Actual queues are checked separately.
Xen counters are not applicable on bare metal. Native CPU accounting includes the snapshot envelope.

| Aggregate input | Streams | Qualified repeats | Median RX Gbps | Median RX Mpps | Median UDP loss % |
| --- | --- | --- | --- | --- | --- |
| 800M | 4 | 3 | 0.799992 | 1.56248 | 0 |
| 800M | 8 | 3 | 0.799988 | 1.56248 | 0 |
| 896M | 4 | 3 | 0.89496 | 1.74797 | 0.116307 |
| 896M | 8 | 3 | 0.871708 | 1.70255 | 2.71094 |
| 1000M | 4 | 3 | 0.899574 | 1.75698 | 10.041 |
| 1000M | 8 | 3 | 0.871217 | 1.7016 | 12.8745 |

All trials, including failed or unqualified trials:

| Input | Streams | Repeat | Complete | Qualified | Load | RX Mpps | UDP loss % | GEN TX | DUT RX/IRQ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 800M | 4 | 1 | True | True | PASS | 1.56245 | 0 | consistent | consistent |
| 800M | 8 | 1 | True | True | PASS | 1.56244 | 0 | consistent | consistent |
| 800M | 8 | 2 | True | True | PASS | 1.56248 | 0 | consistent | consistent |
| 800M | 4 | 2 | True | True | PASS | 1.56248 | 0.0001024 | consistent | consistent |
| 800M | 4 | 3 | True | True | PASS | 1.56249 | 0 | consistent | consistent |
| 800M | 8 | 3 | True | True | PASS | 1.56249 | 0 | consistent | consistent |
| 896M | 4 | 1 | True | True | PASS | 1.74169 | 0.474067 | consistent | consistent |
| 896M | 8 | 1 | True | True | PASS | 1.70255 | 2.71094 | consistent | consistent |
| 896M | 8 | 2 | True | True | PASS | 1.71155 | 2.19673 | consistent | consistent |
| 896M | 4 | 2 | True | True | PASS | 1.74926 | 0.0419768 | consistent | consistent |
| 896M | 4 | 3 | True | True | PASS | 1.74797 | 0.116307 | consistent | consistent |
| 896M | 8 | 3 | True | True | PASS | 1.7018 | 2.75368 | consistent | consistent |
| 1000M | 4 | 1 | True | True | PASS | 1.75698 | 10.041 | consistent | consistent |
| 1000M | 8 | 1 | True | True | PASS | 1.70334 | 12.7838 | consistent | consistent |
| 1000M | 8 | 2 | True | True | PASS | 1.70057 | 12.9245 | consistent | consistent |
| 1000M | 4 | 2 | True | True | PASS | 1.75706 | 10.0341 | consistent | consistent |
| 1000M | 4 | 3 | True | True | PASS | 1.75357 | 10.2132 | consistent | consistent |
| 1000M | 8 | 3 | True | True | PASS | 1.7016 | 12.8745 | consistent | consistent |

Qualification requires completed collection, valid sender results and consistent observed TX/RX/IRQ placement. Aggregate queue counters cannot prove each individual TX flow mapping.
TX consistency uses at most 1% outside target queues and at most 20% deviation from equal target shares. RX requires at least 90% in mapped queues and no target IRQ delivery on another CPU.
Keep the raw per-trial results for loss, sender CPU, allowance counters, queue deltas and errors. No lost samples are replaced with zero.
