# Included scenarios and evidence completeness

The package includes complete collected files for the selected scenarios. The table identifies the measurement roots; all files under each root are retained. Shared NVMe boot and preflight context is preserved separately.

| Group | Mode | Scenario | Trials | Directory |
| --- | --- | --- | ---: | --- |
| nvme | off | multi4 | 12 | [B01-off-multi4-qd-sweep-2_r2l_h_](../nvme/evidence/B01-off-multi4-qd-sweep-2_r2l_h_/) |
| nvme | off | initial_normal | 9 | [B01-off-normal-d5018k02](../nvme/evidence/B01-off-normal-d5018k02/) |
| nvme | off | initial_stress | 3 | [B01-off-stress-farq5ohc](../nvme/evidence/B01-off-stress-farq5ohc/) |
| nvme | on | initial_normal | 9 | [B01-on-normal-8w8xp2g9](../nvme/evidence/B01-on-normal-8w8xp2g9/) |
| nvme | on | initial_stress | 3 | [B01-on-stress-nbs_39o5](../nvme/evidence/B01-on-stress-nbs_39o5/) |
| nvme | off | initial_normal | 9 | [B02-off-normal-6zjil63u](../nvme/evidence/B02-off-normal-6zjil63u/) |
| nvme | off | initial_stress | 3 | [B02-off-stress-51wdu0li](../nvme/evidence/B02-off-stress-51wdu0li/) |
| nvme | on | multi4 | 12 | [B02-on-multi4-qd-sweep-p32cy4pj](../nvme/evidence/B02-on-multi4-qd-sweep-p32cy4pj/) |
| nvme | on | initial_normal | 9 | [B02-on-normal-qdmbe19t](../nvme/evidence/B02-on-normal-qdmbe19t/) |
| nvme | on | initial_stress | 3 | [B02-on-stress-hfujla2b](../nvme/evidence/B02-on-stress-hfujla2b/) |
| nvme | off | single_qd | 12 | [B03-off-qd-sweep-05pntall](../nvme/evidence/B03-off-qd-sweep-05pntall/) |
| nvme | on | single_qd | 12 | [B03-on-qd-sweep-iqmu88ip](../nvme/evidence/B03-on-qd-sweep-iqmu88ip/) |
| network | native | UDP reference | 18 | [N01-native-udp48-20260918T133800Z-095819](../network/evidence/gicv4-netbench-v4-results/N01-native-udp48-20260918T133800Z-095819/) |
| network | base | UDP4/UDP8 and TCP1/TCP4 | 24 | [X01-base-20260918T142323Z-e73c38](../network/evidence/gicv4-netbench-v4-results/X01-base-20260918T142323Z-e73c38/) |
| network | off | UDP4/UDP8 and TCP1/TCP4 | 24 | [X01-off-20260918T144938Z-03e47b](../network/evidence/gicv4-netbench-v4-results/X01-off-20260918T144938Z-03e47b/) |
| network | on | UDP4/UDP8 and TCP1/TCP4 | 24 | [X01-on-20260918T151252Z-2690bc](../network/evidence/gicv4-netbench-v4-results/X01-on-20260918T151252Z-2690bc/) |
| fvp | mainline/GICv3 | results-master-stable-fast | 1 | [20260619T173013Z_M-C2-DEF-WQ1](../supporting-diagnostics/fvp/results-master-stable-fast/20260619T173013Z_M-C2-DEF-WQ1/) |
| fvp | mainline/GICv3 | results-xen-retest-noirqpin | 1 | [20260619T204351Z_M-C2-DEF-WQ1](../supporting-diagnostics/fvp/results-xen-retest-noirqpin/20260619T204351Z_M-C2-DEF-WQ1/) |
| fvp | mainline/GICv3 | results-xen-retest-irq-affinity | 1 | [20260619T203855Z_M-C2-DEF-WQ1](../supporting-diagnostics/fvp/results-xen-retest-irq-affinity/20260619T203855Z_M-C2-DEF-WQ1/) |

FVP controls support only the short scheduler/topology discussion. They are not pooled with AWS trials. Historical diagnostic notes and logs remain under `notes/` and `supporting-diagnostics/doorbell-history/`.

Validation checks byte hashes for original evidence, all 29 DOCX tables against the structured report values, the seven original vector figures, 13 contents entries and the 14-page PDF section boundaries.
