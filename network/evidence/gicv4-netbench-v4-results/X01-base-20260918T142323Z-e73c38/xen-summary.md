# Xen UDP4/UDP8 and optional TCP

Label: X01-base; direct mode: unknown; build ID: a23d807fbb76d697f1c678bb3ba9f676358e350b.
DUT boot IDs: 7a2c0c7e-3187-4ad3-b49a-8e87503709d8.
Actual Xen command line: `acpi=force iommu=no dom0_mem=64G sched=credit2 maxcpus=16 dom0_max_vcpus=16 vwfi=trap sched_ratelimit_us=1000 gic_bench_counters=0`.

UDP pairs use equal aggregate offered payload and replay the native flow-to-queue map.
Standard Xen counters are mandatory. Counter envelopes include setup/drain and are not direct-delivery percentages.
Dom0 time is Xen-accounted scheduled time. Native and Xen expose different total CPU counts.
All trials are retained; only qualified trials enter medians. TCP is unpaced and may be LOAD_UNRATED.


| Profile | Total input | Qualified repeats | Median RX Gbps | Median RX Mpps | Median UDP loss % | Median Dom0 s/GiB |
| --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 | 800M | 3 | 0.799998 | 1.5625 | 0 | 28.3818 |
| udp64-rx-8 | 800M | 3 | 0.704772 | 1.37651 | 11.1572 | 60.3646 |
| udp64-rx-4 | 896M | 3 | 0.895971 | 1.74994 | 0.00289714 | 26.8443 |
| udp64-rx-8 | 896M | 3 | 0.861563 | 1.68274 | 3.83049 | 43.8674 |
| udp64-rx-4 | 1000M | 3 | 0.897968 | 1.75384 | 10.2035 | 26.8126 |
| udp64-rx-8 | 1000M | 3 | 0.855699 | 1.67129 | 14.4092 | 44.971 |
| tcp-rx-1 | unpaced | 1 | 4.9647 | unavailable | unavailable | 1.09577 |
| tcp-rx-4 | unpaced | 0 | unavailable | unavailable | unavailable | unavailable |

| Profile / input / repeat | State / load | Qualified | RX Gbps | RX Mpps | UDP loss % | TCP retransmits | Dom0 s/GiB | TX / RX placement |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | complete / PASS | True | 0.8 | 1.5625 | 0 | unavailable | 28.3818 | consistent / consistent |
| udp64-rx-8 / 800M / 1 | complete / PASS | True | 0.706978 | 1.38082 | 11.5996 | unavailable | 59.8951 | consistent / consistent |
| udp64-rx-8 / 800M / 2 | complete / PASS | True | 0.704772 | 1.37651 | 11.1572 | unavailable | 60.3646 | consistent / consistent |
| udp64-rx-4 / 800M / 2 | complete / PASS | True | 0.799998 | 1.5625 | 0 | unavailable | 28.4542 | consistent / consistent |
| udp64-rx-4 / 800M / 3 | complete / PASS | True | 0.799997 | 1.56249 | 0 | unavailable | 28.311 | consistent / consistent |
| udp64-rx-8 / 800M / 3 | complete / PASS | True | 0.70298 | 1.37301 | 10.6534 | unavailable | 60.6875 | consistent / consistent |
| udp64-rx-4 / 896M / 1 | complete / PASS | True | 0.895996 | 1.74999 | 3.61905e-05 | unavailable | 26.8116 | consistent / consistent |
| udp64-rx-8 / 896M / 1 | complete / PASS | True | 0.861563 | 1.68274 | 3.83049 | unavailable | 43.8674 | consistent / consistent |
| udp64-rx-8 / 896M / 2 | complete / PASS | True | 0.862958 | 1.68546 | 3.67748 | unavailable | 43.4648 | consistent / consistent |
| udp64-rx-4 / 896M / 2 | complete / PASS | True | 0.895971 | 1.74994 | 0.00289714 | unavailable | 26.8443 | consistent / consistent |
| udp64-rx-4 / 896M / 3 | complete / PASS | True | 0.8957 | 1.74941 | 0.0331257 | unavailable | 26.9483 | consistent / consistent |
| udp64-rx-8 / 896M / 3 | complete / PASS | True | 0.850168 | 1.66048 | 5.10315 | unavailable | 45.5975 | consistent / consistent |
| udp64-rx-4 / 1000M / 1 | complete / PASS | True | 0.897805 | 1.75353 | 10.2192 | unavailable | 26.8532 | consistent / consistent |
| udp64-rx-8 / 1000M / 1 | complete / PASS | True | 0.856357 | 1.67257 | 14.3373 | unavailable | 44.9383 | consistent / consistent |
| udp64-rx-8 / 1000M / 2 | complete / PASS | True | 0.847917 | 1.65609 | 15.1867 | unavailable | 46.1611 | consistent / consistent |
| udp64-rx-4 / 1000M / 2 | complete / PASS | True | 0.897968 | 1.75384 | 10.2035 | unavailable | 26.6573 | consistent / consistent |
| udp64-rx-4 / 1000M / 3 | complete / PASS | True | 0.899174 | 1.7562 | 10.0826 | unavailable | 26.8126 | consistent / consistent |
| udp64-rx-8 / 1000M / 3 | complete / PASS | True | 0.855699 | 1.67129 | 14.4092 | unavailable | 44.971 | consistent / consistent |
| tcp-rx-1 / unpaced / 1 | complete / UNRATED | True | 4.9647 | unavailable | unavailable | 0 | 1.09577 | consistent / consistent |
| tcp-rx-1 / unpaced / 2 | complete / UNRATED | False | 4.96466 | unavailable | unavailable | 0 | 1.10731 | DRIFT / consistent |
| tcp-rx-1 / unpaced / 3 | complete / UNRATED | False | 4.96466 | unavailable | unavailable | 0 | 1.10156 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 1 | complete / UNRATED | False | 19.8586 | unavailable | unavailable | 0 | 0.880945 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 2 | complete / UNRATED | False | 19.8584 | unavailable | unavailable | 0 | 1.13608 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 3 | complete / UNRATED | False | 19.8585 | unavailable | unavailable | 1 | 1.13174 | DRIFT / consistent |

Each counter cell is raw delta / delta per delivered GiB. Missing counters stay unavailable.

| Profile / input / repeat | Counter status | Counter envelope, s | LPI: traps | LPI: doorbell | vgic: vSGI inject via ITS | vgic: SGI send to list | trap: wfi | trap: wfe | #IPIs | vcpu: notify other vcpu | sched: context switches | sched: runs through scheduler |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | ok | 30.2629 | 6323019 / 2.26303e+06 | 0 / 0 | 0 / 0 | 2247 / 804.209 | 2805599 / 1.00413e+06 | 282 / 100.929 | 4432293 / 1.58633e+06 | 2802336 / 1.00297e+06 | 4696816 / 1.68101e+06 | 5154295 / 1.84474e+06 |
| udp64-rx-8 / 800M / 1 | ok | 30.2978 | 11154779 / 4.51736e+06 | 0 / 0 | 0 / 0 | 3987 / 1614.62 | 9381210 / 3.79911e+06 | 1734 / 702.219 | 11184244 / 4.52929e+06 | 4547220 / 1.84149e+06 | 14944050 / 6.0519e+06 | 16858314 / 6.82712e+06 |
| udp64-rx-8 / 800M / 2 | ok | 30.2627 | 11125579 / 4.51946e+06 | 0 / 0 | 0 / 0 | 4024 / 1634.64 | 9444548 / 3.83659e+06 | 1747 / 709.67 | 11179836 / 4.5415e+06 | 4479359 / 1.81962e+06 | 15091226 / 6.13039e+06 | 16995233 / 6.90384e+06 |
| udp64-rx-4 / 800M / 2 | ok | 30.2985 | 6400558 / 2.29085e+06 | 0 / 0 | 0 / 0 | 2238 / 801.011 | 2829202 / 1.01261e+06 | 134 / 47.9605 | 4478124 / 1.60278e+06 | 2825559 / 1.01131e+06 | 4724602 / 1.691e+06 | 5191641 / 1.85816e+06 |
| udp64-rx-4 / 800M / 3 | ok | 30.2658 | 6310458 / 2.2586e+06 | 0 / 0 | 0 / 0 | 2315 / 828.571 | 2787392 / 997647 | 226 / 80.8886 | 4391466 / 1.57177e+06 | 2753846 / 985640 | 4678132 / 1.67437e+06 | 5126689 / 1.83491e+06 |
| udp64-rx-8 / 800M / 3 | ok | 30.2643 | 11133908 / 4.53482e+06 | 0 / 0 | 0 / 0 | 3919 / 1596.2 | 9472466 / 3.85812e+06 | 1589 / 647.197 | 11209534 / 4.56563e+06 | 4496151 / 1.83128e+06 | 15126010 / 6.1608e+06 | 17040375 / 6.94052e+06 |
| udp64-rx-4 / 896M / 1 | ok | 30.2576 | 6155668 / 1.96714e+06 | 0 / 0 | 0 / 0 | 2266 / 724.137 | 2478327 / 791990 | 229 / 73.1807 | 4089656 / 1.30692e+06 | 2591095 / 828026 | 4220380 / 1.34869e+06 | 4588751 / 1.46641e+06 |
| udp64-rx-8 / 896M / 1 | ok | 30.2784 | 11161891 / 3.70942e+06 | 0 / 0 | 0 / 0 | 3608 / 1199.04 | 7531772 / 2.50303e+06 | 429 / 142.569 | 10316770 / 3.42856e+06 | 5026343 / 1.6704e+06 | 11980450 / 3.98145e+06 | 13525664 / 4.49497e+06 |
| udp64-rx-8 / 896M / 2 | ok | 30.2923 | 11137975 / 3.69549e+06 | 0 / 0 | 0 / 0 | 3528 / 1170.56 | 7489644 / 2.48501e+06 | 586 / 194.43 | 10246328 / 3.39965e+06 | 4960721 / 1.64593e+06 | 11950360 / 3.96504e+06 | 13468540 / 4.46876e+06 |
| udp64-rx-4 / 896M / 2 | ok | 30.2703 | 6175330 / 1.97348e+06 | 0 / 0 | 0 / 0 | 2226 / 711.375 | 2469525 / 789200 | 320 / 102.264 | 4122507 / 1.31745e+06 | 2636417 / 842534 | 4208900 / 1.34506e+06 | 4574304 / 1.46184e+06 |
| udp64-rx-4 / 896M / 3 | ok | 30.2822 | 6240919 / 1.99505e+06 | 0 / 0 | 0 / 0 | 1907 / 609.614 | 2489476 / 795815 | 283 / 90.4671 | 4175610 / 1.33482e+06 | 2677637 / 855965 | 4225316 / 1.35071e+06 | 4602424 / 1.47127e+06 |
| udp64-rx-8 / 896M / 3 | ok | 30.2972 | 11280154 / 3.79872e+06 | 0 / 0 | 0 / 0 | 4272 / 1438.65 | 7823433 / 2.63463e+06 | 595 / 200.373 | 10539195 / 3.5492e+06 | 5040848 / 1.69756e+06 | 12380626 / 4.16932e+06 | 14017888 / 4.72069e+06 |
| udp64-rx-4 / 1000M / 1 | ok | 30.2828 | 6339343 / 2.02175e+06 | 0 / 0 | 0 / 0 | 2541 / 810.379 | 2369134 / 755567 | 252 / 80.3682 | 4282542 / 1.36579e+06 | 2861238 / 912510 | 3931474 / 1.25383e+06 | 4335129 / 1.38256e+06 |
| udp64-rx-8 / 1000M / 1 | ok | 30.2639 | 11238253 / 3.75765e+06 | 0 / 0 | 0 / 0 | 3962 / 1324.74 | 7692751 / 2.57216e+06 | 585 / 195.602 | 10500569 / 3.51099e+06 | 5146226 / 1.7207e+06 | 12103360 / 4.0469e+06 | 13748440 / 4.59696e+06 |
| udp64-rx-8 / 1000M / 2 | ok | 30.2923 | 11353975 / 3.83403e+06 | 0 / 0 | 0 / 0 | 3862 / 1304.13 | 7875196 / 2.65931e+06 | 856 / 289.056 | 10686800 / 3.60874e+06 | 5202185 / 1.75668e+06 | 12349130 / 4.17008e+06 | 14053977 / 4.74578e+06 |
| udp64-rx-4 / 1000M / 2 | ok | 30.2655 | 6227328 / 1.98569e+06 | 0 / 0 | 0 / 0 | 2545 / 811.518 | 2269917 / 723803 | 250 / 79.7169 | 4138819 / 1.31974e+06 | 2779809 / 886391 | 3801136 / 1.21206e+06 | 4170741 / 1.32991e+06 |
| udp64-rx-4 / 1000M / 3 | ok | 30.2777 | 6350007 / 2.02209e+06 | 0 / 0 | 0 / 0 | 2282 / 726.678 | 2330957 / 742267 | 342 / 108.906 | 4234676 / 1.34849e+06 | 2844539 / 905812 | 3869968 / 1.23235e+06 | 4266291 / 1.35855e+06 |
| udp64-rx-8 / 1000M / 3 | ok | 30.2848 | 11240842 / 3.76125e+06 | 0 / 0 | 0 / 0 | 4165 / 1393.63 | 7671275 / 2.56685e+06 | 551 / 184.368 | 10508851 / 3.51632e+06 | 5178040 / 1.7326e+06 | 12056778 / 4.03426e+06 | 13703626 / 4.58531e+06 |
| tcp-rx-1 / unpaced / 1 | ok | 30.2845 | 3212430 / 185267 | 0 / 0 | 0 / 0 | 918 / 52.9428 | 2961201 / 170778 | 29 / 1.67248 | 121586 / 7012.09 | 120533 / 6951.36 | 5785638 / 333669 | 5854053 / 337614 |
| tcp-rx-1 / unpaced / 2 | ok | 30.2702 | 3204593 / 184816 | 0 / 0 | 0 / 0 | 840 / 48.4447 | 2952626 / 170285 | 22 / 1.26879 | 120055 / 6923.84 | 119099 / 6868.71 | 5768902 / 332706 | 5837105 / 336639 |
| tcp-rx-1 / unpaced / 3 | ok | 30.271 | 3208158 / 185026 | 0 / 0 | 0 / 0 | 843 / 48.6188 | 2952529 / 170283 | 19 / 1.0958 | 124465 / 7178.33 | 123498 / 7122.56 | 5762872 / 332365 | 5833989 / 336466 |
| tcp-rx-4 / unpaced / 1 | ok | 30.267 | 7161577 / 103256 | 0 / 0 | 0 / 0 | 2607 / 37.588 | 5144482 / 74173.6 | 210 / 3.0278 | 5644323 / 81380.4 | 2116354 / 30513.8 | 8900438 / 128327 | 9594916 / 138340 |
| tcp-rx-4 / unpaced / 2 | ok | 30.2721 | 9494532 / 136885 | 0 / 0 | 0 / 0 | 2292 / 33.0442 | 6534310 / 94206.5 | 284 / 4.09449 | 7125893 / 102735 | 2969572 / 42812.9 | 10590626 / 152687 | 11829913 / 170554 |
| tcp-rx-4 / unpaced / 3 | ok | 30.2745 | 9536024 / 137482 | 0 / 0 | 0 / 0 | 2371 / 34.1829 | 6419562 / 92551.3 | 298 / 4.29629 | 7036540 / 101446 | 3056270 / 44062.5 | 10238942 / 147616 | 11539336 / 166364 |
