# Xen UDP4/UDP8 and optional TCP

Label: X01-off; direct mode: 0; build ID: b5ef836ffc2ec08250ade01177b941be157a0eef.
DUT boot IDs: 84c75dfd-39c3-43a8-a51b-0bdb7a0da469.
Actual Xen command line: `acpi=force iommu=no dom0_mem=64G sched=credit2 maxcpus=16 dom0_max_vcpus=16 vwfi=trap sched_ratelimit_us=1000 gic_bench_counters=0 gicv4_direct_lpi=0`.

UDP pairs use equal aggregate offered payload and replay the native flow-to-queue map.
Standard Xen counters are mandatory. Counter envelopes include setup/drain and are not direct-delivery percentages.
Dom0 time is Xen-accounted scheduled time. Native and Xen expose different total CPU counts.
All trials are retained; only qualified trials enter medians. TCP is unpaced and may be LOAD_UNRATED.


| Profile | Total input | Qualified repeats | Median RX Gbps | Median RX Mpps | Median UDP loss % | Median Dom0 s/GiB |
| --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 | 800M | 3 | 0.799983 | 1.56247 | 0 | 28.7047 |
| udp64-rx-8 | 800M | 3 | 0.708672 | 1.38413 | 10.2938 | 59.9769 |
| udp64-rx-4 | 896M | 3 | 0.895988 | 1.74998 | 0 | 26.8114 |
| udp64-rx-8 | 896M | 3 | 0.862325 | 1.68423 | 3.74251 | 44.0603 |
| udp64-rx-4 | 1000M | 3 | 0.902894 | 1.76347 | 9.70898 | 26.5269 |
| udp64-rx-8 | 1000M | 3 | 0.837274 | 1.6353 | 16.2143 | 47.1916 |
| tcp-rx-1 | unpaced | 2 | 4.96473 | unavailable | unavailable | 1.10151 |
| tcp-rx-4 | unpaced | 0 | unavailable | unavailable | unavailable | unavailable |

| Profile / input / repeat | State / load | Qualified | RX Gbps | RX Mpps | UDP loss % | TCP retransmits | Dom0 s/GiB | TX / RX placement |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | complete / PASS | True | 0.799977 | 1.56245 | 0 | unavailable | 28.7405 | consistent / consistent |
| udp64-rx-8 / 800M / 1 | complete / PASS | True | 0.708431 | 1.38366 | 11.433 | unavailable | 59.9769 | consistent / consistent |
| udp64-rx-8 / 800M / 2 | complete / PASS | True | 0.708672 | 1.38413 | 10.2938 | unavailable | 59.9974 | consistent / consistent |
| udp64-rx-4 / 800M / 2 | complete / PASS | True | 0.799983 | 1.56247 | 0 | unavailable | 28.7041 | consistent / consistent |
| udp64-rx-4 / 800M / 3 | complete / PASS | True | 0.799985 | 1.56247 | 0 | unavailable | 28.7047 | consistent / consistent |
| udp64-rx-8 / 800M / 3 | complete / PASS | True | 0.709676 | 1.38609 | 10.1577 | unavailable | 59.9047 | consistent / consistent |
| udp64-rx-4 / 896M / 1 | complete / PASS | True | 0.895981 | 1.74996 | 0 | unavailable | 27.0672 | consistent / consistent |
| udp64-rx-8 / 896M / 1 | complete / PASS | True | 0.86549 | 1.69041 | 3.38867 | unavailable | 43.2705 | consistent / consistent |
| udp64-rx-8 / 896M / 2 | complete / PASS | True | 0.862325 | 1.68423 | 3.74251 | unavailable | 44.0603 | consistent / consistent |
| udp64-rx-4 / 896M / 2 | complete / PASS | True | 0.895988 | 1.74998 | 0 | unavailable | 26.8114 | consistent / consistent |
| udp64-rx-4 / 896M / 3 | complete / PASS | True | 0.895996 | 1.74999 | 4e-05 | unavailable | 26.6518 | consistent / consistent |
| udp64-rx-8 / 896M / 3 | complete / PASS | True | 0.86049 | 1.68064 | 3.94855 | unavailable | 44.1534 | consistent / consistent |
| udp64-rx-4 / 1000M / 1 | complete / PASS | True | 0.903449 | 1.76455 | 9.654 | unavailable | 26.5269 | consistent / consistent |
| udp64-rx-8 / 1000M / 1 | complete / PASS | True | 0.837274 | 1.6353 | 16.2143 | unavailable | 47.1916 | consistent / consistent |
| udp64-rx-8 / 1000M / 2 | complete / PASS | True | 0.829009 | 1.61916 | 16.495 | unavailable | 47.8164 | consistent / consistent |
| udp64-rx-4 / 1000M / 2 | complete / PASS | True | 0.902894 | 1.76347 | 9.70898 | unavailable | 26.4796 | consistent / consistent |
| udp64-rx-4 / 1000M / 3 | complete / PASS | True | 0.901924 | 1.76157 | 9.80544 | unavailable | 26.5708 | consistent / consistent |
| udp64-rx-8 / 1000M / 3 | complete / PASS | True | 0.83903 | 1.63873 | 16.0472 | unavailable | 47.1272 | consistent / consistent |
| tcp-rx-1 / unpaced / 1 | complete / UNRATED | True | 4.96473 | unavailable | unavailable | 0 | 1.1015 | consistent / consistent |
| tcp-rx-1 / unpaced / 2 | complete / UNRATED | True | 4.96474 | unavailable | unavailable | 0 | 1.10151 | consistent / consistent |
| tcp-rx-1 / unpaced / 3 | complete / UNRATED | False | 4.96464 | unavailable | unavailable | 0 | 1.10729 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 1 | complete / UNRATED | False | 19.8584 | unavailable | unavailable | 7 | 1.18515 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 2 | complete / UNRATED | False | 19.8584 | unavailable | unavailable | 0 | 1.11307 | DRIFT / consistent |
| tcp-rx-4 / unpaced / 3 | complete / UNRATED | False | 19.8584 | unavailable | unavailable | 0 | 1.00061 | DRIFT / consistent |

Each counter cell is raw delta / delta per delivered GiB. Missing counters stay unavailable.

| Profile / input / repeat | Counter status | Counter envelope, s | LPI: traps | LPI: doorbell | vgic: vSGI inject via ITS | vgic: SGI send to list | trap: wfi | trap: wfe | #IPIs | vcpu: notify other vcpu | sched: context switches | sched: runs through scheduler |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| udp64-rx-4 / 800M / 1 | ok | 30.2745 | 6495629 / 2.32488e+06 | 0 / 0 | 0 / 0 | 2154 / 770.946 | 2823446 / 1.01055e+06 | 180 / 64.4245 | 4513445 / 1.61542e+06 | 2867739 / 1.0264e+06 | 4700832 / 1.68249e+06 | 5174047 / 1.85186e+06 |
| udp64-rx-8 / 800M / 1 | ok | 30.2732 | 11589853 / 4.68412e+06 | 0 / 0 | 0 / 0 | 4057 / 1639.67 | 9732678 / 3.93353e+06 | 1446 / 584.411 | 11539078 / 4.6636e+06 | 4675806 / 1.88976e+06 | 15546606 / 6.28327e+06 | 17511010 / 7.0772e+06 |
| udp64-rx-8 / 800M / 2 | ok | 30.2719 | 11588523 / 4.68203e+06 | 0 / 0 | 0 / 0 | 4147 / 1675.48 | 9719367 / 3.92685e+06 | 1768 / 714.313 | 11532868 / 4.65954e+06 | 4685779 / 1.89316e+06 | 15518932 / 6.27001e+06 | 17484217 / 7.06403e+06 |
| udp64-rx-4 / 800M / 2 | ok | 30.2821 | 6429927 / 2.30131e+06 | 0 / 0 | 0 / 0 | 2164 / 774.51 | 2796728 / 1.00097e+06 | 218 / 78.0236 | 4522145 / 1.6185e+06 | 2873338 / 1.02839e+06 | 4661882 / 1.66852e+06 | 5127891 / 1.83531e+06 |
| udp64-rx-4 / 800M / 3 | ok | 30.2706 | 6467383 / 2.31476e+06 | 0 / 0 | 0 / 0 | 2040 / 730.144 | 2807853 / 1.00497e+06 | 173 / 61.9191 | 4488255 / 1.60641e+06 | 2842103 / 1.01723e+06 | 4686230 / 1.67727e+06 | 5151145 / 1.84367e+06 |
| udp64-rx-8 / 800M / 3 | ok | 30.2804 | 11606592 / 4.68209e+06 | 0 / 0 | 0 / 0 | 4070 / 1641.83 | 9678099 / 3.90413e+06 | 1768 / 713.209 | 11531154 / 4.65165e+06 | 4717766 / 1.90314e+06 | 15437858 / 6.22761e+06 | 17402401 / 7.02011e+06 |
| udp64-rx-4 / 896M / 1 | ok | 30.2899 | 6218375 / 1.98718e+06 | 0 / 0 | 0 / 0 | 2302 / 735.641 | 2459633 / 786015 | 266 / 85.0045 | 4254785 / 1.35968e+06 | 2761135 / 882365 | 4171678 / 1.33313e+06 | 4545749 / 1.45267e+06 |
| udp64-rx-8 / 896M / 1 | ok | 30.2842 | 11134830 / 3.68356e+06 | 0 / 0 | 0 / 0 | 3444 / 1139.32 | 7470286 / 2.47128e+06 | 438 / 144.897 | 10194986 / 3.37265e+06 | 4952993 / 1.63852e+06 | 11973308 / 3.96094e+06 | 13460797 / 4.45302e+06 |
| udp64-rx-8 / 896M / 2 | ok | 30.2956 | 11273910 / 3.74327e+06 | 0 / 0 | 0 / 0 | 3637 / 1207.59 | 7625687 / 2.53195e+06 | 443 / 147.089 | 10331730 / 3.43044e+06 | 5032003 / 1.67077e+06 | 12105338 / 4.01933e+06 | 13682650 / 4.54304e+06 |
| udp64-rx-4 / 896M / 2 | ok | 30.2618 | 6065138 / 1.9382e+06 | 0 / 0 | 0 / 0 | 2317 / 740.431 | 2334816 / 746124 | 203 / 64.8716 | 4154389 / 1.32759e+06 | 2729104 / 872124 | 4025688 / 1.28647e+06 | 4347869 / 1.38942e+06 |
| udp64-rx-4 / 896M / 3 | ok | 30.2811 | 5946113 / 1.90018e+06 | 0 / 0 | 0 / 0 | 2316 / 740.116 | 2319461 / 741222 | 210 / 67.1089 | 4125158 / 1.31826e+06 | 2707904 / 865355 | 4008344 / 1.28093e+06 | 4323851 / 1.38176e+06 |
| udp64-rx-8 / 896M / 3 | ok | 30.267 | 11321012 / 3.76685e+06 | 0 / 0 | 0 / 0 | 3517 / 1170.22 | 7655894 / 2.54735e+06 | 627 / 208.622 | 10383232 / 3.45482e+06 | 5045705 / 1.67886e+06 | 12173870 / 4.05062e+06 | 13747146 / 4.5741e+06 |
| udp64-rx-4 / 1000M / 1 | ok | 30.2616 | 6145806 / 1.94778e+06 | 0 / 0 | 0 / 0 | 2483 / 786.932 | 2151654 / 681919 | 223 / 70.6749 | 4211461 / 1.33473e+06 | 2901092 / 919437 | 3641820 / 1.15419e+06 | 3972792 / 1.25909e+06 |
| udp64-rx-8 / 1000M / 1 | ok | 30.3033 | 11555065 / 3.95146e+06 | 0 / 0 | 0 / 0 | 3838 / 1312.47 | 8151317 / 2.78749e+06 | 672 / 229.802 | 10833194 / 3.7046e+06 | 5223860 / 1.78639e+06 | 12775612 / 4.36885e+06 | 14543496 / 4.97341e+06 |
| udp64-rx-8 / 1000M / 2 | ok | 30.4917 | 11577098 / 3.97113e+06 | 0 / 0 | 0 / 0 | 3885 / 1332.62 | 8237291 / 2.82552e+06 | 622 / 213.356 | 10929023 / 3.74883e+06 | 5252977 / 1.80185e+06 | 12901122 / 4.42529e+06 | 14691924 / 5.03956e+06 |
| udp64-rx-4 / 1000M / 2 | ok | 30.2774 | 6138536 / 1.94666e+06 | 0 / 0 | 0 / 0 | 2544 / 806.757 | 2137708 / 677913 | 269 / 85.3057 | 4170692 / 1.32262e+06 | 2869429 / 909958 | 3624790 / 1.1495e+06 | 3950379 / 1.25275e+06 |
| udp64-rx-4 / 1000M / 3 | ok | 30.2669 | 6157729 / 1.95479e+06 | 0 / 0 | 0 / 0 | 2598 / 824.743 | 2157220 / 684816 | 218 / 69.2048 | 4182265 / 1.32767e+06 | 2875033 / 912688 | 3651718 / 1.15925e+06 | 3983304 / 1.26451e+06 |
| udp64-rx-8 / 1000M / 3 | ok | 30.2695 | 11611094 / 3.96233e+06 | 0 / 0 | 0 / 0 | 3790 / 1293.35 | 8167926 / 2.78734e+06 | 835 / 284.947 | 10852983 / 3.70362e+06 | 5230901 / 1.78507e+06 | 12798280 / 4.36746e+06 | 14571501 / 4.97258e+06 |
| tcp-rx-1 / unpaced / 1 | ok | 30.281 | 3165940 / 182581 | 0 / 0 | 0 / 0 | 953 / 54.9597 | 2877675 / 165956 | 8 / 0.461362 | 135481 / 7813.22 | 134409 / 7751.4 | 5395548 / 311163 | 5575460 / 321538 |
| tcp-rx-1 / unpaced / 2 | ok | 30.2621 | 3203328 / 184738 | 0 / 0 | 0 / 0 | 937 / 54.0374 | 2932874 / 169141 | 19 / 1.09574 | 123041 / 7095.85 | 122014 / 7036.63 | 5709168 / 329251 | 5787481 / 333768 |
| tcp-rx-1 / unpaced / 3 | ok | 30.2769 | 3211404 / 185206 | 0 / 0 | 0 / 0 | 898 / 51.789 | 2951455 / 170215 | 52 / 2.99892 | 121944 / 7032.69 | 120930 / 6974.21 | 5759520 / 332160 | 5831272 / 336298 |
| tcp-rx-4 / unpaced / 1 | ok | 30.2868 | 9822455 / 141619 | 0 / 0 | 0 / 0 | 2520 / 36.3331 | 6621568 / 95469.2 | 406 / 5.85367 | 7248068 / 104502 | 3052069 / 44004.5 | 10631538 / 153285 | 11937748 / 172117 |
| tcp-rx-4 / unpaced / 2 | ok | 30.2798 | 9292242 / 133975 | 0 / 0 | 0 / 0 | 2524 / 36.3909 | 6455370 / 93073.3 | 264 / 3.80634 | 7069228 / 101924 | 3040833 / 43842.6 | 10467788 / 150924 | 11689532 / 168539 |
| tcp-rx-4 / unpaced / 3 | ok | 30.2817 | 8415153 / 121329 | 0 / 0 | 0 / 0 | 2704 / 38.9862 | 5513428 / 79492.4 | 243 / 3.50357 | 5740629 / 82768.2 | 2401318 / 34622.1 | 9448866 / 136233 | 10238109 / 147613 |
