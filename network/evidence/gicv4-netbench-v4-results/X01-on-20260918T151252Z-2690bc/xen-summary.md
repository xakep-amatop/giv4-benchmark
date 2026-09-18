# Xen UDP4/UDP8 and optional TCP

Label: X01-on; direct mode: 1; build ID: b5ef836ffc2ec08250ade01177b941be157a0eef.
DUT boot IDs: 1954cbf2-c31b-49e8-b115-f0ea30068271.
Actual Xen command line: `acpi=force iommu=no dom0_mem=64G sched=credit2 maxcpus=16 dom0_max_vcpus=16 vwfi=trap sched_ratelimit_us=1000 gic_bench_counters=0 gicv4_direct_lpi=1`.

UDP pairs use equal aggregate offered payload and replay the native flow-to-queue map.
Standard Xen counters are mandatory. Counter envelopes include setup/drain and are not direct-delivery percentages.
Dom0 time is Xen-accounted scheduled time. Native and Xen expose different total CPU counts.
All trials are retained; only qualified trials enter medians. TCP is unpaced and may be LOAD_UNRATED.


| Profile | Total input | Qualified repeats | Median RX Gbps | Median RX Mpps | Median UDP loss % | Median Dom0 s/GiB |
| --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 | 800M | 3 | 0.799969 | 1.56244 | 0 | 25.8414 |
| udp64-rx-8 | 800M | 3 | 0.799962 | 1.56243 | 0 | 45.5617 |
| udp64-rx-4 | 896M | 3 | 0.895983 | 1.74997 | 0 | 24.7663 |
| udp64-rx-8 | 896M | 3 | 0.876921 | 1.71274 | 2.12441 | 36.6511 |
| udp64-rx-4 | 1000M | 3 | 0.902507 | 1.76271 | 9.74641 | 24.1504 |
| udp64-rx-8 | 1000M | 3 | 0.86736 | 1.69406 | 13.2605 | 38.9088 |
| tcp-rx-1 | unpaced | 0 | unavailable | unavailable | unavailable | unavailable |
| tcp-rx-4 | unpaced | 0 | unavailable | unavailable | unavailable | unavailable |

| Profile / input / repeat | State / load | Qualified | RX Gbps | RX Mpps | UDP loss % | TCP retransmits | Dom0 s/GiB | TX / RX placement |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | complete / PASS | True | 0.799965 | 1.56243 | 0 | unavailable | 25.8414 | consistent / consistent |
| udp64-rx-8 / 800M / 1 | complete / PASS | True | 0.799953 | 1.56241 | 0 | unavailable | 45.7049 | consistent / consistent |
| udp64-rx-8 / 800M / 2 | complete / PASS | True | 0.799974 | 1.56245 | 0 | unavailable | 45.4905 | consistent / consistent |
| udp64-rx-4 / 800M / 2 | complete / PASS | True | 0.799969 | 1.56244 | 0.000881055 | unavailable | 25.8055 | consistent / consistent |
| udp64-rx-4 / 800M / 3 | complete / PASS | True | 0.799974 | 1.56245 | 0 | unavailable | 25.8414 | consistent / consistent |
| udp64-rx-8 / 800M / 3 | complete / PASS | True | 0.799962 | 1.56243 | 0 | unavailable | 45.5617 | consistent / consistent |
| udp64-rx-4 / 896M / 1 | complete / PASS | True | 0.895968 | 1.74994 | 0 | unavailable | 24.7663 | consistent / consistent |
| udp64-rx-8 / 896M / 1 | complete / PASS | True | 0.876921 | 1.71274 | 2.12441 | unavailable | 36.6006 | consistent / consistent |
| udp64-rx-8 / 896M / 2 | complete / PASS | True | 0.876732 | 1.71237 | 2.14639 | unavailable | 37.0663 | consistent / consistent |
| udp64-rx-4 / 896M / 2 | complete / PASS | True | 0.895986 | 1.74997 | 0 | unavailable | 24.7024 | consistent / consistent |
| udp64-rx-4 / 896M / 3 | complete / PASS | True | 0.895983 | 1.74997 | 0.000415238 | unavailable | 24.7665 | consistent / consistent |
| udp64-rx-8 / 896M / 3 | complete / PASS | True | 0.877287 | 1.71345 | 2.08404 | unavailable | 36.6511 | consistent / consistent |
| udp64-rx-4 / 1000M / 1 | complete / PASS | True | 0.90342 | 1.76449 | 9.65592 | unavailable | 24.1504 | consistent / consistent |
| udp64-rx-8 / 1000M / 1 | complete / PASS | True | 0.86736 | 1.69406 | 13.2605 | unavailable | 38.8529 | consistent / consistent |
| udp64-rx-8 / 1000M / 2 | complete / PASS | True | 0.868334 | 1.69596 | 13.1637 | unavailable | 38.9088 | consistent / consistent |
| udp64-rx-4 / 1000M / 2 | complete / PASS | True | 0.902507 | 1.76271 | 9.74641 | unavailable | 24.079 | consistent / consistent |
| udp64-rx-4 / 1000M / 3 | complete / PASS | True | 0.901887 | 1.7615 | 9.80869 | unavailable | 24.1597 | consistent / consistent |
| udp64-rx-8 / 1000M / 3 | complete / PASS | True | 0.863684 | 1.68688 | 13.6274 | unavailable | 39.7475 | consistent / consistent |
| tcp-rx-1 / unpaced / 1 | complete / UNRATED | False | 4.96467 | unavailable | unavailable | 0 | 1.10151 | DRIFT / consistent |
| tcp-rx-1 / unpaced / 2 | complete / UNRATED | False | 4.96463 | unavailable | unavailable | 0 | 1.10152 | DRIFT / consistent |
| tcp-rx-1 / unpaced / 3 | complete / UNRATED | False | 4.96463 | unavailable | unavailable | 0 | 1.10152 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 1 | complete / UNRATED | False | 19.8582 | unavailable | unavailable | 0 | 0.899683 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 2 | complete / UNRATED | False | 19.8584 | unavailable | unavailable | 0 | 1.01933 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 3 | complete / UNRATED | False | 19.8579 | unavailable | unavailable | 0 | 0.977535 | DRIFT / consistent |

Each counter cell is raw delta / delta per delivered GiB. Missing counters stay unavailable.

| Profile / input / repeat | Counter status | Counter envelope, s | LPI: traps | LPI: doorbell | vgic: vSGI inject via ITS | vgic: SGI send to list | trap: wfi | trap: wfe | #IPIs | vcpu: notify other vcpu | sched: context switches | sched: runs through scheduler |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | ok | 30.2714 | 2366481 / 846996 | 2366481 / 846996 | 2318 / 829.644 | 2318 / 829.644 | 3162597 / 1.13194e+06 | 123 / 44.0234 | 1132185 / 405225 | 1130254 / 404534 | 6324656 / 2.26368e+06 | 6325053 / 2.26382e+06 |
| udp64-rx-8 / 800M / 1 | ok | 30.2947 | 4041536 / 1.4465e+06 | 4041536 / 1.4465e+06 | 2455 / 878.664 | 2455 / 878.664 | 6988401 / 2.50121e+06 | 819 / 293.127 | 3540212 / 1.26707e+06 | 3538878 / 1.26659e+06 | 13975250 / 5.00185e+06 | 13976851 / 5.00243e+06 |
| udp64-rx-8 / 800M / 2 | ok | 30.2797 | 4060157 / 1.45317e+06 | 4060157 / 1.45317e+06 | 2451 / 877.24 | 2451 / 877.24 | 6986072 / 2.50039e+06 | 842 / 301.361 | 3509270 / 1.25601e+06 | 3507938 / 1.25553e+06 | 13970576 / 5.00022e+06 | 13972208 / 5.00081e+06 |
| udp64-rx-4 / 800M / 2 | ok | 30.2792 | 2342442 / 838388 | 2342442 / 838388 | 2334 / 835.367 | 2334 / 835.367 | 3119879 / 1.11664e+06 | 249 / 89.1201 | 1100754 / 393973 | 1098873 / 393300 | 6239160 / 2.23307e+06 | 6239713 / 2.23327e+06 |
| udp64-rx-4 / 800M / 3 | ok | 30.2898 | 2357995 / 843960 | 2357995 / 843960 | 2284 / 817.476 | 2284 / 817.476 | 3147862 / 1.12667e+06 | 177 / 63.3508 | 1121159 / 401279 | 1119258 / 400599 | 6295190 / 2.25314e+06 | 6295638 / 2.2533e+06 |
| udp64-rx-8 / 800M / 3 | ok | 30.3145 | 4084956 / 1.46204e+06 | 4084956 / 1.46204e+06 | 2621 / 938.078 | 2621 / 938.078 | 7004673 / 2.50703e+06 | 903 / 323.191 | 3502545 / 1.25359e+06 | 3501132 / 1.25308e+06 | 14007674 / 5.01346e+06 | 14009417 / 5.01409e+06 |
| udp64-rx-4 / 896M / 1 | ok | 30.2732 | 2209801 / 706176 | 2209801 / 706176 | 2236 / 714.549 | 2236 / 714.549 | 2889417 / 923358 | 113 / 36.1109 | 984067 / 314474 | 982199 / 313877 | 5778198 / 1.84651e+06 | 5778633 / 1.84665e+06 |
| udp64-rx-8 / 896M / 1 | ok | 30.2868 | 4533698 / 1.48025e+06 | 4533698 / 1.48025e+06 | 3015 / 984.396 | 3015 / 984.396 | 6354659 / 2.07479e+06 | 406 / 132.559 | 2288551 / 747211 | 2286760 / 746626 | 12707964 / 4.14914e+06 | 12709052 / 4.1495e+06 |
| udp64-rx-8 / 896M / 2 | ok | 30.3066 | 4461413 / 1.45699e+06 | 4461413 / 1.45699e+06 | 3178 / 1037.86 | 3178 / 1037.86 | 6411536 / 2.09385e+06 | 221 / 72.1732 | 2445550 / 798657 | 2443574 / 798012 | 12821764 / 4.18728e+06 | 12822645 / 4.18756e+06 |
| udp64-rx-4 / 896M / 2 | ok | 30.29 | 2202126 / 703725 | 2202126 / 703725 | 2403 / 767.917 | 2403 / 767.917 | 2861567 / 914459 | 157 / 50.1719 | 957400 / 305952 | 955337 / 305293 | 5722646 / 1.82876e+06 | 5723052 / 1.82889e+06 |
| udp64-rx-4 / 896M / 3 | ok | 30.2775 | 2219920 / 709414 | 2219920 / 709414 | 2277 / 727.655 | 2277 / 727.655 | 2901463 / 927213 | 109 / 34.8328 | 986823 / 315356 | 984953 / 314759 | 5802336 / 1.85424e+06 | 5802745 / 1.85437e+06 |
| udp64-rx-8 / 896M / 3 | ok | 30.2827 | 4479568 / 1.46199e+06 | 4479568 / 1.46199e+06 | 3224 / 1052.21 | 3224 / 1052.21 | 6347102 / 2.07149e+06 | 269 / 87.7929 | 2355021 / 768602 | 2353168 / 767998 | 12692736 / 4.1425e+06 | 12693744 / 4.14283e+06 |
| udp64-rx-4 / 1000M / 1 | ok | 30.2853 | 1957169 / 620295 | 1957169 / 620295 | 2673 / 847.167 | 2673 / 847.167 | 2544556 / 806459 | 109 / 34.5459 | 849427 / 269213 | 847279 / 268532 | 5088528 / 1.61273e+06 | 5088934 / 1.61286e+06 |
| udp64-rx-8 / 1000M / 1 | ok | 30.2841 | 4354871 / 1.43755e+06 | 4354871 / 1.43755e+06 | 2887 / 953.001 | 2887 / 953.001 | 6614641 / 2.1835e+06 | 787 / 259.789 | 2823028 / 931884 | 2821508 / 931382 | 13227724 / 4.36648e+06 | 13229295 / 4.367e+06 |
| udp64-rx-8 / 1000M / 2 | ok | 30.2921 | 4366062 / 1.43965e+06 | 4366062 / 1.43965e+06 | 2834 / 934.471 | 2834 / 934.471 | 6580036 / 2.16967e+06 | 341 / 112.44 | 2763516 / 911230 | 2761984 / 910725 | 13158470 / 4.33882e+06 | 13159618 / 4.3392e+06 |
| udp64-rx-4 / 1000M / 2 | ok | 30.3145 | 1952195 / 619326 | 1952195 / 619326 | 2482 / 787.405 | 2482 / 787.405 | 2504313 / 794483 | 92 / 29.1866 | 804904 / 255353 | 802837 / 254697 | 5008108 / 1.5888e+06 | 5008464 / 1.58892e+06 |
| udp64-rx-4 / 1000M / 3 | ok | 30.2861 | 1959434 / 622066 | 1959434 / 622066 | 2257 / 716.535 | 2257 / 716.535 | 2550355 / 809668 | 134 / 42.5413 | 856013 / 271761 | 854178 / 271178 | 5100072 / 1.61913e+06 | 5100530 / 1.61928e+06 |
| udp64-rx-8 / 1000M / 3 | ok | 30.2635 | 4396613 / 1.4575e+06 | 4396613 / 1.4575e+06 | 2980 / 987.887 | 2980 / 987.887 | 6699103 / 2.22079e+06 | 364 / 120.668 | 2863617 / 949306 | 2861950 / 948753 | 13396700 / 4.44108e+06 | 13397822 / 4.44146e+06 |
| tcp-rx-1 / unpaced / 1 | ok | 30.2817 | 2487756 / 143470 | 2487756 / 143470 | 884 / 50.9809 | 884 / 50.9809 | 2874930 / 165799 | 19 / 1.09574 | 1029082 / 59347.8 | 1028245 / 59299.6 | 5749334 / 331568 | 5749620 / 331584 |
| tcp-rx-1 / unpaced / 2 | ok | 30.2655 | 2432869 / 140306 | 2432869 / 140306 | 839 / 48.386 | 839 / 48.386 | 2860437 / 164964 | 13 / 0.749724 | 1037783 / 59850 | 1036983 / 59803.9 | 5720416 / 329902 | 5720663 / 329917 |
| tcp-rx-1 / unpaced / 3 | ok | 30.2697 | 2500180 / 144188 | 2500180 / 144188 | 878 / 50.6352 | 878 / 50.6352 | 2877826 / 165967 | 26 / 1.49945 | 1020822 / 58871.9 | 1019987 / 58823.7 | 5755162 / 331906 | 5755438 / 331922 |
| tcp-rx-4 / unpaced / 1 | ok | 30.2762 | 4941392 / 71244.9 | 4941392 / 71244.9 | 2782 / 40.1109 | 2782 / 40.1109 | 6118941 / 88222.8 | 246 / 3.54683 | 1983082 / 28592.1 | 1981700 / 28572.1 | 12236700 / 176429 | 12237543 / 176441 |
| tcp-rx-4 / unpaced / 2 | ok | 30.2755 | 5255192 / 75767.7 | 5255192 / 75767.7 | 2267 / 32.6849 | 2267 / 32.6849 | 6816945 / 98284.6 | 325 / 4.68575 | 2562956 / 36951.9 | 2561680 / 36933.5 | 13632580 / 196550 | 13633565 / 196564 |
| tcp-rx-4 / unpaced / 3 | ok | 30.287 | 5011782 / 72259.4 | 5011782 / 72259.4 | 2346 / 33.8244 | 2346 / 33.8244 | 6457791 / 93107.9 | 310 / 4.46955 | 2358913 / 34010.6 | 2357717 / 33993.4 | 12914212 / 186196 | 12915212 / 186210 |
