<a id="section-0"></a>

# Xen GICv4: NVMe and network results

**AWS c7g.metal: direct interrupt mode ON and OFF, with a BASE network build for comparison.**

NVMe throughput stays close to the instance limit of 80k IOPS. ON uses less scheduled Dom0 time and fewer IPIs. UDP also uses less scheduled Dom0 time, and eight-flow UDP receives more packets. TCP throughput is almost unchanged.

### Contents

- [1. NVMe: setup and method](#section-1)
- [2. NVMe: throughput and the 80k-IOPS ceiling](#section-2)
- [3. NVMe: ordinary reads, tails and contention](#section-3)
- [3.1. NVMe: rare long completions](#section-3-tails)
- [4. NVMe: scheduled vCPU time and IPIs](#section-4)
- [5. NVMe: doorbells and interrupt placement](#section-5)
- [6. Network: setup and method](#section-6)
- [7. Network: four-flow UDP](#section-7)
- [8. Network: eight-flow UDP](#section-8)
- [9. Network: CPU0 loss and packet accounting](#section-9)
- [10. Network: Xen IPIs and LPI entries](#section-10)
- [11. Network: doorbells and the CPU0 bottleneck](#section-11)
- [12. Network: TCP results and comparison limits](#section-12)
- [13. Native reference and combined assessment](#section-13)


The report covers 96 NVMe trials, 72 Xen network trials and 18 native UDP trials. Three FVP storage tests help explain the low rate in the CPU-contention test. Repeats within one boot measure variation within that boot, not between boots.

### Tested source

<a href="https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-nvme">NVMe OFF/ON</a> · <a href="https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3">Network OFF/ON</a> · <a href="https://github.com/xakep-amatop/xen/tree/gicv4-bench-v3-base">Network BASE</a>

The tested series extends the GICv4.0 RFC with GICv4.1 support and additional fixes. Network branches include the measurement instrumentation. Pinned revisions and their mapping to the original build records are listed in <a href="https://github.com/xakep-amatop/giv4-benchmark/blob/v3-benchmarks/provenance/SOURCE-REVISIONS.md">Source revisions</a>.


<!-- pagebreak -->

<a id="section-1"></a>

## 1. NVMe: setup and method

The 12 NVMe runs contain 96 trials: 36 ordinary reads, 12 CPU-contention tests, 24 single-volume queue-depth tests and 24 four-volume queue-depth tests. Each case has three repeats. Ordinary reads and contention tests have two OFF/ON boot pairs. Each queue-depth sweep has one boot per mode. Tables show medians unless stated otherwise. Change means 100 × (ON/OFF − 1).

| Component | Configuration |
| --- | --- |
| Host and interrupt controller | AWS c7g.metal, Arm GICv4.1; 16 physical CPUs exposed to Xen |
| Hypervisor | Xen 4.23-unstable; Credit2; iommu=no; Dom0 memory 64 GiB |
| Linux and storage driver | Linux 7.0.0-rc1+ in Dom0; NVMe over PCIe; Amazon EBS devices |
| Read workload | fio; libaio; direct I/O; read-only random reads; 4 KiB blocks; 4 GiB file per volume |
| Trial length | 15 s separate warmup, then 180 s measured read workload; 3 repeats per QD |
| Single-volume sweep | One job, one volume; QD16, 32, 48, 64; worker and IRQ on vCPU4 |
| Four-volume sweep | Four jobs, four volumes, one shared worker CPU (vCPU1); QD4, 8, 12, 16 per job |
| Initial ordinary test | One volume; QD1, 4, 16; worker and IRQ on the same vCPU |
| Contention test | One QD1 worker plus a CPU hog on another vCPU; both vCPUs pinned to one physical CPU |

The four-volume sweep has total queue depths of 16, 32, 48 and 64. All four jobs run on one CPU. The single-volume and initial tests use eight Dom0 vCPUs; the four-volume sweep uses two.

AWS lists a maximum of **80,000 EBS IOPS for c7g.metal**. The measured limit of about 80.1k IOPS is close to this value. This limit leaves little room for a peak-throughput gain. The saved record for the primary volume lists gp3, 160 GiB, 80,000 IOPS and 500 MiB/s. It does not confirm the settings of all four volumes. <a href="https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ebs-optimized.html">AWS EBS-optimized instance specifications</a>.

### CPU placement

| Series | OFF worker / IRQ vCPU | ON worker / IRQ vCPU | Observer vCPU |
| --- | --- | --- | --- |
| Initial pair B01 | 1 | 2 | 0 in both modes |
| Initial pair B02 | 1 | 0 | OFF: 0; ON: 1 |
| Single-volume sweep | 4 | 4 | 0 in both modes |
| Four-volume sweep | 1 | 1 | 0 in both modes |

Worker and IRQ CPUs differ between OFF and ON in the initial pairs. This difference may affect their small IOPS changes. The later sweeps use the same CPU roles in both modes. In each contention trial, the saved CPU affinities confirm that the worker and CPU-hog vCPUs share one physical CPU.

fio records completed I/O, IOPS and completion latency. Xen counters are read before and after each workload. Scheduled vCPU time is read before and after a full sweep. These measurements cover different time intervals.

OFF and ON use the same Xen binary, with gicv4_direct_lpi=0 or 1. This switch changes both vLPI and vSGI delivery. Xen performance counters are enabled. The network tests use separate builds and a different Linux image, described in section 6.


<!-- pagebreak -->

<a id="section-2"></a>

## 2. NVMe: throughput and the 80k-IOPS ceiling

![nvme-queue-depth](figures/nvme-queue-depth.png)

| Setup | QD per job / total | OFF IOPS | ON IOPS | Change |
| --- | --- | --- | --- | --- |
| Single | 16 / 16 | 27,826.21 | 27,928.42 | +0.367% |
| Single | 32 / 32 | 55,105.32 | 55,310.22 | +0.372% |
| Single | 48 / 48 | 80,115.05 | 80,115.07 | ≈ 0% |
| Single | 64 / 64 | 80,115.15 | 80,115.14 | ≈ 0% |
| Four volumes | 4 / 16 | 27,703.60 | 27,803.28 | +0.360% |
| Four volumes | 8 / 32 | 54,690.63 | 54,922.45 | +0.424% |
| Four volumes | 12 / 48 | 80,110.65 | 80,109.79 | -0.001% |
| Four volumes | 16 / 64 | 80,109.46 | 80,109.47 | ≈ 0% |

Below the limit, ON gains 0.367–0.372% in IOPS with one volume and 0.360–0.424% with four. At total QD48 and QD64, OFF and ON medians differ by less than 0.002%.

![nvme-iops-change](figures/nvme-iops-change.png)

The lower plot uses a zoomed scale, with OFF as zero. Error bars cover all combinations of the three ON and three OFF results. They show the observed range, not a confidence interval. Labels show total QD.

ON does not increase peak throughput. The main storage gains are lower scheduled Dom0 time and fewer IPIs.


<!-- pagebreak -->

<a id="section-3"></a>

## 3. NVMe: ordinary reads, tails and contention

| Boot pair / QD | OFF IOPS | ON IOPS | IOPS change | Mean clat, μs: OFF → ON |
| --- | --- | --- | --- | --- |
| B01 / 1 | 1,759.53 | 1,765.69 | +0.350% | 566.386 → 564.379 |
| B01 / 4 | 7,011.03 | 7,034.91 | +0.341% | 568.679 → 566.759 |
| B01 / 16 | 27,838.90 | 27,932.72 | +0.337% | 573.020 → 571.106 |
| B02 / 1 | 1,759.59 | 1,765.93 | +0.360% | 566.366 → 564.326 |
| B02 / 4 | 7,011.80 | 7,035.77 | +0.342% | 568.653 → 566.715 |
| B02 / 16 | 27,843.23 | 27,947.12 | +0.373% | 572.932 → 570.821 |

ON gains 0.337–0.373% in IOPS. Worker and IRQ CPUs differ between modes in these initial tests, which may affect this small change.

### Completion latency across the queue-depth sweeps

Each value is the median of three fio percentiles, one per trial. Latency samples from different trials are not combined. Negative changes mean lower latency.

| Setup / QD per job | Mean clat, μs: OFF → ON | Δp99 | Δp99.9 | Δp99.99 |
| --- | --- | --- | --- | --- |
| Single / 16 | 573.304 → 571.190 | +0.00% | +1.42% | +0.00% |
| Single / 32 | 579.070 → 576.929 | +0.00% | +7.63% | +10.53% |
| Single / 48 | 597.521 → 597.520 | +0.00% | +1.42% | +4.03% |
| Single / 64 | 797.226 → 797.234 | -0.84% | -4.73% | -5.99% |
| Four vol. / 4 | 575.722 → 573.615 | +0.00% | +10.78% | +7.95% |
| Four vol. / 8 | 583.362 → 580.863 | +1.13% | +1.16% | +2.61% |
| Four vol. / 12 | 597.444 → 597.438 | +0.00% | +0.00% | +3.97% |
| Four vol. / 16 | 797.149 → 797.141 | +0.00% | +3.24% | -1.18% |

Mean latency is slightly lower below the IOPS limit. Tail latency changes in both directions: single-volume QD32 p99.99 rises by 10.53%, while QD64 p99.99 falls by 5.99%. ON does not improve tail latency in every case.

### QD1 contention and the low-rate doorbell exercise

With an I/O worker and a CPU hog sharing one physical CPU, all four OFF/ON runs stay near **100 IOPS and 10 ms mean completion latency**. The ON worker receives about 100 doorbells/s. ON does not improve throughput. One ON trial has a maximum completion latency of 1.050 s; the cause is unknown.

Mainline/GICv3 FVP tests also reach only 94–95 IOPS. Changing IRQ affinity in an FVP test raises it to about 2,224 IOPS. These separate GICv3 controls show that IRQ placement can strongly affect this contention workload. Together with the AWS counters, they support a scheduling-related explanation, but do not establish the exact cause of the AWS stalls or the 1.050 s completion. FVP uses virtio storage and one 20-second run per setup.


<!-- pagebreak -->

<a id="section-3-tails"></a>

## 3.1. NVMe: rare long completions

The following table covers measured normal reads only. Warmups and CPU-contention trials are excluded. Counts are summed across trials; maxima are the largest recorded completion in each series, not medians.

| Series | Mode | Trials | Completed I/O | Bin centres >20 ms | Max clat, ms |
| --- | --- | --- | --- | --- | --- |
| Initial normal | OFF | 18 | 39,541,135 | 1 | 27.114 |
| Initial normal | ON | 18 | 39,681,102 | 136 | 43.221 |
| Single volume | OFF | 12 | 131,307,203 | 0 | 11.808 |
| Single volume | ON | 12 | 131,472,235 | 0 | 11.807 |
| Four volumes | OFF | 12 | 131,018,904 | 14 | 26.840 |
| Four volumes | ON | 12 | 131,201,104 | 26 | 62.523 |

Initial normal reads have 136 ON observations in bins centred above 20 ms, compared with one in OFF. The four-volume sweep has 26 in ON and 14 in OFF. Neither single-volume sweep has observations in these bins.

### Histogram precision

Counts refer to fio histogram bin centres, not exact per-I/O durations. The bin centred at 20.054016 ms spans 19.922944–20.185087 ms. It crosses the threshold: initial ON has 133 observations definitely above 20 ms and three in this bin. Four-volume OFF and ON each have one observation in this bin, giving bounds of 13–14 and 25–26 above 20 ms. The other normal-read counts are unambiguous.

Maxima come directly from fio clat_ns/max and are not rounded histogram values. The largest normal-read completion is 62.523336 ms in ON, four volumes, QD8 per job, repeat 1. Repeat 2 at the same QD reaches 45.256 ms.

### Interpretation

This is a negative latency observation alongside the lower scheduled CPU time. It does not establish that direct mode caused the delays. Several delayed completions can share one stall; the histogram counts are not independent stall counts. Initial OFF/ON CPU placement differs, and each later sweep has only one boot per mode. The records do not identify the source of these delays.

Sources: selected raw fio.json records; <a href="https://github.com/xakep-amatop/giv4-benchmark/blob/v3-benchmarks/nvme/data/latency-tails.csv">tail counts</a> and <a href="https://github.com/xakep-amatop/giv4-benchmark/blob/v3-benchmarks/nvme/data/latency-trials.csv">per-trial values and raw paths</a>. Histogram bounds follow <a href="https://github.com/axboe/fio/blob/fio-3.39/stat.h">fio histogram definitions</a>.


<!-- pagebreak -->

<a id="section-4"></a>

## 4. NVMe: scheduled vCPU time and IPIs

![nvme-vcpu-time](figures/nvme-vcpu-time.png)

| Sweep | Worker time (s) | Change | All Dom0 time (s) | Change |
| --- | --- | --- | --- | --- |
| Single | 527.3 → 505.1 | -4.21% | 539.2 → 517.2 | -4.08% |
| Four volumes | 663.7 → 623.7 | -6.03% | 673.7 → 633.8 | -5.92% |

| Sweep | All Dom0 μs / I/O: OFF → ON | Change |
| --- | --- | --- |
| Single | 3.789038 → 3.629889 | -4.20% |
| Four volumes | 4.745508 → 4.457416 | -6.07% |

Worker scheduled time falls by 4.21% for one volume and 6.03% for four. Total Dom0 time per I/O falls by **4.20% and 6.07%**. This covers a full sweep of about 39 minutes: 12 warmups and 12 measured trials. The denominator includes completed I/Os from both measured trials and warmups. It does not give CPU time for each QD or for the whole host.

### Handled physical IPIs

| Setup / QD per job | OFF IPI / trial | ON IPI / trial | Count change | IPI / I/O: OFF → ON |
| --- | --- | --- | --- | --- |
| Single / 16 | 1,914,062 | 30,928 | -98.38% | 0.382122 → 0.006152 |
| Single / 32 | 2,081,772 | 33,151 | -98.41% | 0.209900 → 0.003330 |
| Single / 48 | 2,119,069 | 37,449 | -98.23% | 0.146945 → 0.002597 |
| Single / 64 | 2,137,515 | 38,905 | -98.18% | 0.148224 → 0.002698 |
| Four vol. / 4 | 2,510,879 | 6,256 | -99.75% | 0.503522 → 0.001250 |
| Four vol. / 8 | 3,963,470 | 8,699 | -99.78% | 0.402656 → 0.000880 |
| Four vol. / 12 | 5,095,509 | 10,802 | -99.79% | 0.353344 → 0.000749 |
| Four vol. / 16 | 5,624,088 | 16,846 | -99.70% | 0.389998 → 0.001168 |

At total QD64, ON handles **98.18% fewer IPIs for one volume and 99.70% fewer for four**. IPIs per I/O also fall. These counters cover the whole Xen host and a slightly longer interval than fio. They count events, not the time spent handling each event.


<!-- pagebreak -->

<a id="section-5"></a>

## 5. NVMe: doorbells and interrupt placement

These counters measure entries into Xen’s LPI handler. In all 48 ON trials, every recorded LPI-handler entry is a doorbell. The per-CPU counts also match.

| Setup / QD per job | OFF LPI entries / trial | ON doorbells / trial | LPI entry change | ON doorbells / I/O |
| --- | --- | --- | --- | --- |
| Single / 16 | 1,885,251 | 1,912,687 | +1.46% | 0.3805 |
| Single / 32 | 2,052,695 | 2,074,015 | +1.04% | 0.2083 |
| Single / 48 | 2,090,676 | 2,098,988 | +0.40% | 0.1456 |
| Single / 64 | 2,103,546 | 2,092,954 | -0.50% | 0.1451 |
| Four vol. / 4 | 3,788,219 | 1,903,536 | -49.75% | 0.3803 |
| Four vol. / 8 | 5,830,007 | 2,059,603 | -64.67% | 0.2083 |
| Four vol. / 12 | 7,078,512 | 2,074,459 | -70.69% | 0.1439 |
| Four vol. / 16 | 7,602,680 | 2,089,067 | -72.52% | 0.1449 |

![nvme-lpi-entries](figures/nvme-lpi-entries.png)

ON handles about **10.5–11.6 thousand doorbells/s** in the sweeps. With one volume, LPI-handler entries change little despite the large IPI reduction. With four volumes, LPI-handler entries fall by 49.75–72.52%.

About 98.4–98.5% of ON doorbells reach the worker pCPU in the single-volume sweep. With four volumes, the share is above 99.9%. Worker WFI and context-switch counts remain close to OFF, so fewer blocking and scheduling cycles do not explain the gain.

One four-volume ON trial at QD12 per job records four data IRQ events outside the intended CPU, out of 7,064,372 events. The trial is included. Removing it does not change the throughput result.


<!-- pagebreak -->

<a id="section-6"></a>

## 6. Network: setup and method

BASE has no GICv4 series. OFF has the series with direct mode disabled. ON enables direct mode in the same binary. Both builds include the performance counters used in this report.

| Item | Recorded condition |
| --- | --- |
| Machines | DUT: c7g.metal, ENA, 16 active combined queues. Generator: c8gn.4xlarge, 16 CPUs, 8 combined queues. |
| Software | Linux 6.12.107+deb13-cloud-arm64 on both endpoints; iperf 3.18. Xen 4.23-unstable. |
| Xen configuration | Credit2; 16 pCPUs; 16 Dom0 vCPUs pinned 1:1; 64 GiB Dom0; iommu=no; vwfi=trap; sched_ratelimit_us=1000. |
| Build settings | Same GCC 13.3, -O2 and Xen configuration, except CONFIG_GICV4. Performance counters are enabled in both builds. |
| Mode switch | OFF/ON use the same binary with gicv4_direct_lpi=0/1. This changes both vLPI and vSGI delivery. |
| Network controls | MTU 9001; RX/TX rings 1024; adaptive RX off; RX 0 µs, TX 64 µs; fixed RSS keys/tables and offloads. RPS and irqbalance disabled during measurement. |
| Sampling | BASE → OFF → ON; one boot per mode. Each case: 3 × 30 seconds, with 5-second pauses. The generator remains on the same boot. |

| Total UDP payload | Four flows | Eight flows | Requested Mpps |
| --- | --- | --- | --- |
| 800 Mbit/s | 4 × 200 Mbit/s | 8 × 100 Mbit/s | 1.562500 |
| 896 Mbit/s | 4 × 224 Mbit/s | 8 × 112 Mbit/s | 1.750000 |
| 1000 Mbit/s | 4 × 250 Mbit/s | 8 × 125 Mbit/s | 1.953125 |

| Flow | Ports: source → destination | DUT RX queue | IRQ / receiver CPU | Generator CPU / target TX |
| --- | --- | --- | --- | --- |
| 0 | 40000 → 9000 | 15 | 0 | 8 / q0 |
| 1 | 40001 → 9001 | 6 | 1 | 9 / q1 |
| 2 | 40002 → 9002 | 11 | 2 | 10 / q2 |
| 3 | 40003 → 9003 | 2 | 3 | 11 / q3 |
| 4 | 40004 → 9004 | 5 | 4 | 12 / q4 |
| 5 | 40005 → 9005 | 12 | 5 | 13 / q5 |
| 6 | 40006 → 9006 | 1 | 6 | 14 / q6 |
| 7 | 40007 → 9007 | 8 | 7 | 15 / q7 |

UDP4 uses flows 0–3 from the eight-flow map. TCP4 uses the same first four port and queue mappings; TCP1 uses flow 0. UDP sends 64-byte payloads and requests a 4 MiB socket buffer. TCP has no fixed send rate and uses socket autotuning. The observer runs on Dom0 CPU15.

At each UDP load, the flow-count order is 4, 8, 8, 4, 4, 8. Loads run at 800, 896 and 1000 Mbit/s, followed by TCP. All UDP sender averages and all 9,720 one-second sender intervals are within ±2% of the requested rate. DUT RX queues, IRQ placement and checked settings stay fixed in all 72 Xen trials. TCP generator TX queues vary, as shown in section 12.

Goodput and PPS count received application payload. One GiB means 2³⁰ received payload bytes. CPU and interrupt counts use separate snapshots around the traffic. Tables show medians unless a total, range or combined share is stated.


<!-- pagebreak -->

<a id="section-7"></a>

## 7. Network: four-flow UDP

| Input, Mbit/s | BASE RX, Mpps | OFF RX, Mpps | ON RX, Mpps | ON/OFF RX |
| --- | --- | --- | --- | --- |
| 800 | 1.562496 | 1.562466 | 1.562439 | -0.002% |
| 896 | 1.749943 | 1.749977 | 1.749966 | -0.001% |
| 1000 | 1.753843 | 1.763466 | 1.762709 | -0.043% |

![udp4-throughput-and-cpu](figures/udp4-throughput-and-cpu.png)

Each dot is one trial; short marks show medians. The axes are zoomed and the PPS axis does not start at zero. In each case, every ON trial uses less scheduled time/GiB than every OFF trial.

| Input, Mbit/s | BASE Dom0 s/GiB | OFF Dom0 s/GiB | ON Dom0 s/GiB | ON/OFF cost |
| --- | --- | --- | --- | --- |
| 800 | 28.382 | 28.705 | 25.841 | -9.97% |
| 896 | 26.844 | 26.811 | 24.766 | -7.63% |
| 1000 | 26.813 | 26.527 | 24.150 | -8.96% |

| Input, Mbit/s | BASE reported loss, % | OFF reported loss, % | ON reported loss, % |
| --- | --- | --- | --- |
| 800 | 0.0000 | 0.0000 | 0.0000 |
| 896 | 0.0029 | 0.0000 | 0.0000 |
| 1000 | 10.2035 | 9.7090 | 9.7464 |

At 800 and 896 Mbit/s, ON and OFF receive rates are almost equal. At 1000 Mbit/s, ON is 0.043% below OFF and 0.506% above BASE. There is no four-flow throughput gain over OFF. Scheduled Dom0 time per received GiB falls by 7.6–10.0%.

There are no UDP receive-buffer errors in these four-flow tests. Scheduled time comes from xl list, printed to 0.1-second precision. It is time charged to Dom0 vCPUs. Linux /proc/stat gives accounting warnings in BASE/OFF, so it is not used to claim a reduction in total physical CPU use.


<!-- pagebreak -->

<a id="section-8"></a>

## 8. Network: eight-flow UDP

| Input, Mbit/s | BASE RX, Mpps | OFF RX, Mpps | ON RX, Mpps | ON/OFF RX |
| --- | --- | --- | --- | --- |
| 800 | 1.376508 | 1.384125 | 1.562426 | +12.88% |
| 896 | 1.682740 | 1.684228 | 1.712735 | +1.69% |
| 1000 | 1.671287 | 1.635301 | 1.694062 | +3.59% |

![udp8-throughput-and-cpu](figures/udp8-throughput-and-cpu.png)

Each point is one trial; short marks show medians. At every eight-flow input rate, all three ON receive rates are above all three OFF rates. All three ON time/GiB values are below all three OFF values.

| Input, Mbit/s | BASE reported loss, % | OFF reported loss, % | ON reported loss, % |
| --- | --- | --- | --- |
| 800 | 11.1572 | 10.2938 | 0.0000 |
| 896 | 3.8305 | 3.7425 | 2.1244 |
| 1000 | 14.4092 | 16.2143 | 13.2605 |

| Input, Mbit/s | BASE Dom0 s/GiB | OFF Dom0 s/GiB | ON Dom0 s/GiB | ON/OFF cost |
| --- | --- | --- | --- | --- |
| 800 | 60.365 | 59.977 | 45.562 | -24.03% |
| 896 | 43.867 | 44.060 | 36.651 | -16.82% |
| 1000 | 44.971 | 47.192 | 38.909 | -17.55% |

The largest receive-rate gain is at 800 Mbit/s. ON avoids the severe CPU0 flow loss seen in BASE/OFF. At 896 and 1000 Mbit/s, ON receives more packets but still loses some. BASE/OFF loss does not rise steadily with input rate, so these three loads do not define one fixed receive limit.

Lower time/GiB comes from both less scheduled time and more received data. At 800 Mbit/s, ON uses 14.28% less total Dom0 scheduled time than OFF and 24.03% less time per received GiB.


<!-- pagebreak -->

<a id="section-9"></a>

## 9. Network: CPU0 loss and packet accounting

![udp8-per-flow-delivery](figures/udp8-per-flow-delivery.png)

| UDP8, 800 Mbit/s | BASE | OFF | ON |
| --- | --- | --- | --- |
| Flow 0 received payload, median Mbit/s | 4.860 | 8.690 | 99.997 |
| Dom0 vCPU0 scheduled time, median s | 30.0 | 30.0 | 16.6 |
| UDP receive-buffer errors, median | 3,435,065 | 3,497,477 | 0 |
| Reported aggregate UDP loss, % | 11.1572 | 10.2938 | 0.0000 |
| Endpoint packet-count shortfall, % | 11.8924 | 11.4136 | ≈ 0 |

Flow 0 uses RX queue 15 and receiver/IRQ CPU0. It requests 100 Mbit/s but receives only 3.0–7.0 Mbit/s in BASE and 8.5–9.8 Mbit/s in OFF. The other flows receive almost all packets. In each roughly 30-second BASE/OFF trial, Dom0 vCPU0 uses 30.0 scheduled seconds, compared with 16.6–16.7 seconds in ON.

Millions of UDP receive-buffer errors show that some packets are lost when receive buffers fill. They do not explain all missing packets. ENA allowance/error/drop, softnet drop/time-squeeze and qdisc drop counters do not increase. CPU0 also handles all BASE/OFF physical LPIs. These results show a CPU0 bottleneck, but do not locate every packet loss.

**iperf loss can miss part of the sender/receiver difference.** It counts missing sequence numbers within the range seen by the receiver. In several BASE/OFF CPU0 flows, the last received sequence number is well below the sender count. In BASE repeat 3, the combined sequence range is 772,123 packets shorter than the sender count. iperf reports 10.6534% loss, while the difference between sent and received payload bytes is 12.1251%.

The separate endpoint shortfall is 100 × (sent payload bytes − received payload bytes) / sent payload bytes. Two ON trials count one more received than sent datagram out of about 46.9 million. This small difference remains in the CSV. At UDP8/800 Mbit/s, all ON trials report zero loss.


<!-- pagebreak -->

<a id="section-10"></a>

## 10. Network: Xen IPIs and LPI entries

| Case / total input | BASE IPIs, million | OFF IPIs, million | ON IPIs, million | ON/OFF raw IPIs |
| --- | --- | --- | --- | --- |
| UDP4 / 800M | 4.432 | 4.513 | 1.121 | -75.16% |
| UDP4 / 896M | 4.123 | 4.154 | 0.984 | -76.31% |
| UDP4 / 1000M | 4.235 | 4.182 | 0.849 | -79.69% |
| UDP8 / 800M | 11.184 | 11.533 | 3.509 | -69.57% |
| UDP8 / 896M | 10.317 | 10.332 | 2.355 | -77.21% |
| UDP8 / 1000M | 10.509 | 10.853 | 2.823 | -73.99% |

ON handles 75.2–79.7% fewer IPIs than OFF for UDP4 and 69.6–77.2% fewer for UDP8. Per received GiB, the reductions are 75.2–79.7% and 73.0–77.6%. An incoming LPI does not necessarily cause one outgoing IPI.

| Case / total input | BASE LPI entries, million | OFF LPI entries, million | ON LPI entries, million |
| --- | --- | --- | --- |
| UDP4 / 800M | 6.323 | 6.467 | 2.358 |
| UDP4 / 896M | 6.175 | 6.065 | 2.210 |
| UDP4 / 1000M | 6.339 | 6.146 | 1.957 |
| UDP8 / 800M | 11.134 | 11.590 | 4.060 |
| UDP8 / 896M | 11.162 | 11.274 | 4.480 |
| UDP8 / 1000M | 11.241 | 11.577 | 4.366 |

The table shows changes in **LPI: traps**, which counts entries into Xen’s LPI handler. In all 24 ON trials, **LPI: traps equals LPI: doorbell**.

| Counter property | Interpretation |
| --- | --- |
| Scope | Whole-host Xen counters, including background activity. They are not filtered by ENA device. |
| Timing | Before/after query midpoints are 30.258–30.492 seconds apart. This interval includes traffic setup and drain and differs from the application and Linux snapshot intervals. |
| Sampling | Read-only xenperf queries without resets. Per-CPU values come from the full output. CPUs are not sampled at exactly the same instant. |
| Virtual SGIs | ON also enables ITS virtual SGIs. Results cover the full direct mode, not vLPI alone. |

Context switches do not always fall. For UDP4 at 800 Mbit/s, the median rises from 4.686 million in OFF to 6.295 million in ON, while scheduled CPU time and IPIs fall.


<!-- pagebreak -->

<a id="section-11"></a>

## 11. Network: doorbells and the CPU0 bottleneck

| UDP case / total input | ON doorbells per trial, million | ON doorbells per second |
| --- | --- | --- |
| UDP4 / 800M | 2.358 | 77,848 |
| UDP4 / 896M | 2.210 | 72,995 |
| UDP4 / 1000M | 1.957 | 64,624 |
| UDP8 / 800M | 4.060 | 134,088 |
| UDP8 / 896M | 4.480 | 147,925 |
| UDP8 / 1000M | 4.366 | 144,132 |

ON handles about 64.6–77.8 thousand doorbells/s for UDP4 and 134.1–147.9 thousand/s for UDP8. These counts are lower than the LPI-handler counts in OFF.

| LPI-entry share, UDP8 at 800M | BASE | OFF | ON |
| --- | --- | --- | --- |
| pCPU0 | 100.000% | 100.000% | 11.779% |
| pCPU1 | 0.000% | 0.000% | 12.065% |
| pCPU2 | 0.000% | 0.000% | 12.642% |
| pCPU3 | 0.000% | 0.000% | 12.629% |
| pCPU4 | 0.000% | 0.000% | 12.671% |
| pCPU5 | 0.000% | 0.000% | 12.783% |
| pCPU6 | 0.000% | 0.000% | 12.637% |
| pCPU7 | 0.000% | 0.000% | 12.773% |
| pCPU8–15 | 0.000% | 0.000% | 0.020% |

Shares combine the three trials in each mode. All recorded BASE/OFF LPI-handler entries occur on pCPU0, in this case and in the other UDP and TCP cases. ON doorbells are spread mostly over CPUs0–7. These are Xen handler counts. Linux IRQ affinity shows where the guest handles the queue interrupt.

BASE/OFF map physical device LPIs to collection 0 on pCPU0. Xen then injects the virtual interrupt into the target vCPU and may send an IPI. ON places the virtual PE on the target pCPU for direct delivery. This explains why BASE/OFF Linux IRQ affinity can be correct while Xen still handles the physical LPIs on CPU0.

**ON avoids the CPU0-localized receive loss observed in BASE/OFF.** In UDP8 at 800 Mbit/s, BASE/OFF keep CPU0 fully busy and lose most packets in its receive flow. The counter and scheduling data are consistent with concentrated interrupt work on CPU0. There is no OFF control changing only physical-LPI distribution, so this mechanism is not isolated from the other direct-mode changes.


<!-- pagebreak -->

<a id="section-12"></a>

## 12. Network: TCP results and comparison limits

| Profile | Mode | TX-consistent trials | RX median, Gbit/s | RX range, Gbit/s | Dom0 s/GiB median |
| --- | --- | --- | --- | --- | --- |
| TCP1 | BASE | 1/3 | 4.964661 | 4.964657–4.964699 | 1.1016 |
| TCP1 | OFF | 2/3 | 4.964729 | 4.964642–4.964739 | 1.1015 |
| TCP1 | ON | 0/3 | 4.964629 | 4.964628–4.964666 | 1.1015 |
| TCP4 | BASE | 0/3 | 19.858543 | 19.858366–19.858557 | 1.1317 |
| TCP4 | OFF | 0/3 | 19.858401 | 19.858401–19.858434 | 1.1131 |
| TCP4 | ON | 0/3 | 19.858203 | 19.857884–19.858421 | 0.9775 |

**The table includes all completed TCP trials.** In 15 of 18 trials, the generator sends from different TX queues than requested. This limits the OFF/ON comparison. UNRATED means that TCP has no fixed requested send rate.

| TCP1 generator bulk TX queue | Repeat 1 | Repeat 2 | Repeat 3 |
| --- | --- | --- | --- |
| BASE | q0 | q2 | q7 |
| OFF | q0 | q0 | q1 |
| ON | q2 | q1 | q5 |

TCP1 requests generator TX queue q0, but the actual queue varies as shown above. None of the nine TCP4 trials uses the intended q0–q3 distribution. XPS settings stay fixed, but the actual TX queues change. All DUT RX queue and IRQ placement checks pass.

| Profile | Mode | Median IPIs, million | Median LPI entries, million | Total TCP retransmits |
| --- | --- | --- | --- | --- |
| TCP1 | BASE | 0.122 | 3.208 | 0 |
| TCP1 | OFF | 0.123 | 3.203 | 0 |
| TCP1 | ON | 1.029 | 2.488 | 0 |
| TCP4 | BASE | 7.037 | 9.495 | 1 |
| TCP4 | OFF | 7.069 | 9.292 | 7 |
| TCP4 | ON | 2.359 | 5.012 | 0 |

TCP goodput changes little between modes. These tests show no throughput gain. CPU and IPI differences cannot be assigned to GICv4 alone because generator TX queues vary. TCP1 ON has about 1.029 million IPIs, compared with 0.123 million in OFF. Fewer IPIs in UDP therefore do not mean fewer IPIs in every workload.

TCP4 ON has lower median time/GiB, but every TCP4 trial fails the generator TX-placement check. This result is not enough to show a GICv4 CPU-time saving.


<!-- pagebreak -->

<a id="section-13"></a>

## 13. Native reference and combined assessment

| UDP8 input | Native RX, Mpps | BASE RX, Mpps | OFF RX, Mpps | ON RX, Mpps |
| --- | --- | --- | --- | --- |
| 800 Mbit/s | 1.562476 | 1.376508 | 1.384125 | 1.562426 |
| 896 Mbit/s | 1.702554 | 1.682740 | 1.684228 | 1.712735 |
| 1000 Mbit/s | 1.701596 | 1.671287 | 1.635301 | 1.694062 |

| UDP8 input | Native reported loss, % | BASE reported loss, % | OFF reported loss, % | ON reported loss, % |
| --- | --- | --- | --- | --- |
| 800 Mbit/s | 0.0000 | 11.1572 | 10.2938 | 0.0000 |
| 896 Mbit/s | 2.7109 | 3.8305 | 3.7425 | 2.1244 |
| 1000 Mbit/s | 12.8745 | 14.4092 | 16.2143 | 13.2605 |

The native test uses the same generator boot, UDP ports, RX queues, receiver CPUs0–7 and network settings. It has 64 online DUT CPUs and observer CPU63. Xen uses 16 pCPUs, 16 Dom0 vCPUs and observer CPU15. The native result is a reference with a different CPU setup.

At 800 Mbit/s, native and ON report zero UDP8 loss; BASE/OFF lose many packets on CPU0. Native also loses packets at the two higher rates, so some loss occurs without Xen. ON has no UDP receive-buffer errors in this series, even where packet loss remains.

### Measured gains

ON uses less scheduled Dom0 time for both storage and UDP. NVMe time per I/O falls by 4–6%, and high-QD IPIs fall by 98–99.7%. Peak throughput stays near the instance limit. UDP time/GiB falls by 7.6–10.0% with four flows and 16.8–24.0% with eight. Eight-flow RX PPS rises by 1.7–12.9% over OFF at the same input rates.

BASE/OFF handle physical device LPIs on pCPU0. ON spreads the handling and avoids the severe CPU0 receive loss in UDP8 at 800 Mbit/s. This is a useful gain in addition to fewer IPIs.

### Limits and worse results

ON does not improve peak NVMe throughput, the NVMe contention result, or TCP throughput. Storage tail latency changes in both directions. Initial normal reads have more long completions in ON; the four-volume ON sweep reaches 62.523 ms. The cause of these rare delays and the separate 1.050 s contention completion is unknown. TCP1 ON has more IPIs, and generator TX queues vary. ON also changes vSGI delivery, so the tests do not separate the vLPI and vSGI effects. Scheduled Dom0 time is not total host CPU time.

Network tests and each NVMe queue-depth sweep have one boot per mode. The initial NVMe pairs use different CPU placement. FVP uses different storage, and some Xen tool information is missing. Its results show sensitivity to IRQ placement, but do not establish the cause of AWS stalls.

**Conclusion:** these workloads show a useful performance gain from the GICv4 series: less scheduled Dom0 time, fewer IPIs in NVMe and UDP, and avoidance of the observed CPU0 receive loss. The results support the extended series on performance grounds, while rare long NVMe completions remain a negative observation. They do not show a gain in every workload, establish the causes of all delays, or assess code correctness and maintenance cost. Those points still matter for the merge decision.


<!-- pagebreak -->
