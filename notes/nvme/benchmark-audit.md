# AWS Xen benchmark audit — 2026-09-10

Поточні дані підтверджують діючий direct-interrupt path і змішані performance результати; вони не доводять, що пізніший Xen загалом повільніший через одну конкретну помилку. Для повторного тесту підготовлено окремий пакет `benchmarks/`, оригінальні scripts/archives не змінені. AWS commands/traffic не запускалися.

## Що є в локальних матеріалах

| Матеріал від `/media/mykola_kvach/data/gicv4` | Значення |
|---|---|
| `bench.sh` | Основний March/May fio runner; `REPEATS=5 RUNTIME=90 RAMP_TIME=15` |
| `bench-dbstorm.sh` | Той самий fio + IRQ affinity, CPU pinning, CPU hogs |
| `run-bench-dom0.sh`, `run-bench-dom0.updated.sh` | Інший ранній runner, raw/file write/read matrix, perf/sysstat |
| `XEN_DEBUG_KEYS=p \\.sh`, `sudo FIO_CPUS=1 \\.sh`, `REPEATS=5 RUNTIME=90 RAMP_TIME=15 WORKLO.sh` | Збережені команди; зокрема `IRQ_GREP=nvme2q2`, fio vCPU1, hog vCPU0 |
| `test_gicv4_on`, `test_gicv4_off`, `aws_c7_metal_boot_log`, `aws_boot_log_new_0001`, `xen_boot.log` | Boot/debug контекст |
| `xen.aws.cfg`, `grub.cfg`, `rebuild-image*.sh` | Boot-image/config контекст; окремий build audit |
| `c7g_bench/*.tar.gz` | 7 March runs (140 fio groups) |
| `new_bench/*.tar.gz` | 13 May runs (200 fio groups) |
| `new_bench/gicv4_review_report_clean_bundle/README.md`, `data/*.csv` | Найбільш обережний попередній звіт, виправлена платформа c7g і змішані результати |
| `gic_lpi_scheduler_findings.md`, `gic_vlpi_doorbell_deep_dive_v2.md`, `gicv4_vlpi_doorbell_deep_dive_updated.md` | Діагностичні гіпотези/висновки; частина отримана на FVP, не переносити автоматично на AWS |
| `arm_fvp_vlpi/wakeup-report/.../host-artifacts/scripts/run-bench-dom0.sh` | Збережені FVP harness snapshots; не змішувати з hardware-performance даними |

`benchmarks/historical-raw-audit.csv` перераховано безпосередньо з 20 архівів: 340 fio group results, кожний `job_error=0`. `audit-old-archives.py` відтворює цей CSV, читає останній `LPI: traps TOTAL[...]` у відповідному rolling Xen snapshot, зберігає missing counter як порожнє значення, а не нуль. Окремі post-only лічильники не вважаються delta.

## Code, hardware і EBS provenance

У May raw `env/xl_info.txt`:

- branch OFF/ON: `git:f1c1d19c62`, Xen 4.22-unstable;
- master controls: `git:bf1561f5fd`, Xen 4.22-unstable;
- README називає branch `gicv4-v41-db-handler-simplify`.

March archives не містять `xl_info` або `xl_dmesg`, тому самі ці набори не встановлюють precise Xen changeset і runtime ON/OFF; labels/окремі boot logs — додаткові свідчення. Branch треба відновлювати за git history/старими build artifacts, а не назвою каталогу.

EBS serial у `env/nvme_id_ctrl.txt`:

- March 13: `vol0fab63d76c17b96eb`;
- March 16 qdepth2: `vol048de27d499ad58ff`;
- усі May: `vol0e4dfed0e42ebcf30`.

Отже між старим і новим прогоном змінилися **і code, і EBS volume**. Зміна `/dev/nvmeNn1` сама собою не помилка: у matched March on/off pairs serial однаковий попри інший enumeration. May on/off теж мають той самий volume. Але немає надійних historical AWS volume type/provisioned IOPS/throughput/initialization/burst budgets для порівняння місяців.

March baremetal kernel `6.12.48+deb13-cloud-arm64`; March/May Xen Dom0 kernel `7.0.0-rc1+ #5 PREEMPT`. Це не ідентичний kernel для baremetal-vs-Xen control. March→May Dom0 `uname` однаковий, але hash Image/config/rootfs не записаний, тож binary equivalence теж не гарантована одним uname.

## Що кажуть числа

Median 4K QD1 з raw (5 repeats, 90 s виміряного fio часу):

| Case | OFF IOPS | ON IOPS | ON/OFF |
|---|---:|---:|---:|
| March13 default | 1755.1 | 1770.6 | +0.88% |
| May normal Credit2 | 1749.9 | 1726.5 | −1.34% |
| May default Credit2 doorbell stress | 99.7 | 950.6 | 9.53× |
| May Credit2 ratelimit=0 stress | 749.3 | 901.6 | +20.3% |
| May RTDS stress | 1068.4 | 852.0 | −20.3% |

May normal ON p50 приблизно 0.578 ms, OFF теж приблизно 0.578 ms; device/EBS latency ~0.57 ms значно більша за невеликий interrupt-path overhead. Невелика normal-mode IOPS різниця без кількох незалежних boot-блоків не встановлює регресію причинно. Зникнення host LPI traps у ON (разом із device IRQ/work виконанням) — сильніший функціональний сигнал direct path.

May default Credit2 stress — навмисний `maxcpus=1 dom0_max_vcpus=2`, fio/IRQ vCPU1 та CPU hog vCPU0: bulk ~10 ms у OFF, ~0.57 ms у ON, але це scheduler/non-resident stress, а не production-throughput конфігурація.

У ratelimit=0 ON є реальна rare-tail аномалія у raw: QD1 p99.99 median ~109.6 ms проти ~20.8 ms OFF, а інші workloads доходять приблизно 142–148 ms. Це не можна замовчувати, але один p99.99 у 90 s містить лише кілька IO; треба довші matched повтори й діагностика. RTDS має інший компроміс IOPS/p95/high tail. Safety/residency fixes є правдоподібним напрямком перевірки, **не підтвердженою причиною/гарантією прискорення**.

## Конкретні проблеми harness

1. `run-bench-dom0.updated.sh:fio_one()` перевіряє raw-write permission через `[[ "$rw" =~ write ]]`. `randrw` і `rw` містять записи, але не збігаються з `write`. Захист пропускає write workloads. Новий runner не надає write mode взагалі; `--readonly` є незалежним запобіжником у fio.
2. File mode у `run-bench-dom0*.sh` викликає `fallocate` або `truncate`, але не записує дані. Читання unwritten/hole extents може не створити очікуваний storage/MSI workload. Новий preparer створює тільки новий файл, повністю записує його та ставить marker після fsync. Цей bug знайдений у runner-коді; **не стверджуємо**, що March/May raw-device runs використовували file mode.
3. `bench.sh` і `bench-dbstorm.sh` використовують однаковий `write_{bw,iops,hist}_log=${RES_DIR}/${workload}` для repeats. `.runN.json` збережені, але часові/гістограмні логи перевикористовують prefix; аналіз усіх repeats по одному histogram-prefix некоректний. Нові dirs унікальні на кожний case/repeat.
4. Старі counter snapshots охоплюють 15 s ramp, setup, debug-key wait та 90 s вимірювання. Fio JSON `total_ios/runtime` ramp не включає. Це видно, наприклад, OFF normal trap delta близько 184k проти ~157k measured IO. Trap/IO без узгоджених вікон завищений. Новий warmup окремий, snapshot overhead явно позначений, точні boundaries збережені.
5. `xl debug-keys p` друкує великий дамп до console ring і script чекає секунду; це впливає на маленький/overcommitted Dom0, rolling ring може обрізати records. Новий `xenperf -f` не друкує у Xen console і не скидає host-wide counters.
6. IRQ affinity у `bench-dbstorm.sh` логував `irq N -> CPU1` навіть після write failure; `effective_affinity_list` не перевіряв і старий стан не відновлював. **У May OFF DB це реально**: warning `failed to set IRQ 38 affinity to CPU1`. Але `/proc/interrupts` для `nvme2q2` показує +10468 IRQ на CPU1, 0 на CPU0 в first QD1 window. У цьому case default managed-queue mapping уже відповідав наміру, тому сам warning не доводить неправильний run.
7. Regex `IRQ_GREP=nvme` зачіпає root/admin/інші controllers; `IRQ_GREP=nvme2q2` прив'язаний до enumeration. Новий affinity wrapper вимагає actual BDF + data queue IRQ, перевіряє MSI ownership і effective affinity, відновлює state; managed IRQ може відхилити зміну — тоді вибрати workload CPU відповідної queue, а не форсувати.
8. `NVME_DISABLE_COALESCING=1` в старому script змінює controller і не відновлює параметр. У перевірених March/May metadata значення 0, тож це latent runner defect, а не доведена причина їхнього розходження.
9. Auto `perf stat -a` у `run-bench-dom0*.sh`, background `iostat/mpstat/xentop`, debug tracing, cache dropping мають різний overhead на normal 16-pCPU і 1-pCPU stress. Perf failure міг завершити workload. Новий основний runner має короткі snapshots, не drop-caches і не auto perf. Додатковий profiling запускати окремим matched діагностичним блоком.
10. May master rl100 boot cmdline містить `ommu=no` (без `i`) замість `iommu=no`. Це не matched конфігурація для висновку про 100 us control без перевірки фактичного boot IOMMU стану. ON/OFF основні пари цього typo не мають.
11. `gic_lpi_scheduler_findings.md` каже, що null scheduler все одно time-shares oversubscribed vCPU. Це оманливий опис: null scheduler призначений для 1:1 pinned model, не Credit2-подібний oversubscription control. Для doorbell stress — Credit2, RTDS з явно зафіксованими budgets або інший підтриманий scheduler; null лише 1:1.
12. Збережені malformed command filenames/склеєний кінець `/dev/nvme2n1/etc/init.d/...` — нотатки, не готовий відтворюваний script. Новий пакет має окремі CLI з `--help`.

13. У standalone `aws_boot_log_new_0001:204` та `aws_boot_on_32cpu:21` був Linux boot parameter `nvme.io_queue_depth=2`. Це може обмежити hardware concurrency незалежно від запитаного fio iodepth. Однак вибірково прочитані з архівів normal May master/OFF/ON snapshots `env/cmdline.pre_rr4k_qd1_nj4_r3.txt` **не містять** цього parameter і мають однаковий SHA256 `2afefc2170bf55825c7c5c3104a649a88e291cd8fdad87b89ec26e921b410034`. Тому для цих normal runs це **не доведений confound**. Ефективні driver limits та інші May stress cmdlines цією перевіркою не встановлені. Raw evidence і member paths — `benchmarks/historical-kernel-cmdline/`; новий runner зберігає NVMe module parameters, controller `queue_count`/`sqsize`, blk-mq `nr_tags`/`cpu_list` і block queue limits.

## Перевірка current refresh source

Переглянуто read-only `xen/aws-refresh-20260910/source` після порту rel-safety fixes.

- `xen/arch/arm/gic-v3.c`: `opt_direct_lpi=true` by default. `gicv4_direct_lpi=0` gate-ить `gic_support_directLPI`, `gic_support_vlpis`, `gic_support_vptValidDirty`, `gic_has_v4_1_extension`. Тому explicit 0/1 в кожній boot entry обов'язкові для відтворюваності.
- `gic-v4-its.c:vgic_has_directVSGI()` залежить від vlpis + v4.1 flags. OFF вимикає **також direct vSGI**. Порівняння не можна описувати як суто isolated vLPI benefit: в SMP/networking IPIs теж можуть змінитися. Counter `vgic: vSGI inject via ITS` допомагає це бачити.
- `gic-v3-lpi.c:gicv3_do_LPI()` інкрементить `LPI: traps` перед перевіркою mapping. `LPI: doorbell` — subset traps, інкрементиться перед перевіркою valid vCPU/VPE. Це counts host entries/classification, не successful completions/scheduler wakeups.
- Resident hardware vLPI не збільшує Xen LPI traps. Нульовий delta не доказ доставки без Linux device IRQs, workload progress і відсутності fallback/error logs.
- Старі May `trap_wfi_pending_lpi`, inject/wake latency diagnostic counters видалені в новій rel-safety основі. **Вони NA, а не 0**. Однакові назви із різних гілок теж перевіряти в source before cross-build analysis.
- Поточний `xen/drivers/passthrough/Kconfig` ставить `ARM_SMMU_V3` у залежність від `ARM_64 && (!ACPI || BROKEN)`. AWS ACPI image без `BROKEN` не дає готовий SMMUv3 assignment path. Proven boot `iommu=no` зберігається для Dom0 тестів. Новий ENI сам по собі не робить guest PCI passthrough доступним: потрібна окрема розробка/перевірка ACPI IORT/SMMUv3 + ARM guest PCI/vITS.

Перед workload усі нові ON/OFF runners перевіряють Xen hypervisor identity. Dom0 вимагає успішного `xl info` і єдиного явного matching `gicv4_direct_lpi=0/1`; відсутні або неоднозначні значення відхиляються. DomU не має host-mode proof, тому output позначений unverified і потребує paired Dom0 observer evidence.

## Оцінка наданого робочого xen.cfg

Конфіг збережено у `xen/aws-refresh-20260910/docs/user-working-xen.cfg`. `default=qemu` активує секцію `[qemu]`; назва boot entry сама собою не означає емуляцію. Вона задає **RTDS, maxcpus=1, dom0_max_vcpus=2, dom0_mem=64G, direct OFF**. Отже це навмисний 2:1 scheduler/doorbell stress, а не normal-throughput baseline для c7g.metal. Такий workload може проявити non-resident vPE/wakeup поведінку; зміни throughput одночасно залежать від scheduler budgets та contention.

Активний kernel — `Image-dom0`, root — існуючий AMI volume за PARTUUID; активна секція не містить initrd. `[debian]` неактивна та має інший kernel/initrd і logging. Це не interchangeable boot artifacts: відсутність initrd працює лише з потрібними built-in drivers або іншим належним root bootstrap. Для matched A/B зберігати той самий kernel/rootfs і явний 0/1 direct flag.

Поточний refresh `xen/common/sched/rt.c` встановлює defaults period 10000 us, budget 4000 us, extratime=yes. Це **не доказ actual settings старого запуску**: потрібен `xl sched-rtds -d 0 -v all` і загальний `xl sched-rtds -v all`. Команда без `-v` повертає domain defaults, а не всі per-vCPU overrides; runner доповнено потрібними listings. Не вважати кожний із двох vCPU власником повного pCPU і не трактувати budget/period як незмінний hard cap при enabled extratime.

Рекомендований normal block — Credit2, 16 online pCPU, Dom0 8 vCPU з явним pinning vCPU 0–7 → pCPU 0–7, management 0, workload 1 або 1–4. Dom0 RAM 64 GiB лишити фіксованою для порівняння з існуючим layout. Гості 1/2/4/8 можуть отримати по одному окремому pCPU 8–15 та 2 GiB RAM (максимум 16 GiB guest RAM); перевіряти реальний free memory і наявні domains до запуску. Вісім гостей по два vCPU на цих восьми cores — окремий 2:1 contention test, а resident варіант потребує щонайменше 24 online pCPU при незмінному Dom0 allocation.

ENA 16 active queues у bare-metal dump не слід вважати незмінним фізичним/гостьовим layout: при Dom0 2 або 8 vCPU driver може налаштувати інший queue count. Повторно зняти `ethtool -l/-x`, MSI IRQs, Linux effective affinity та Xen vCPU pinning. Linux IRQ affinity адресує Dom0 vCPU; mapping до pCPU встановлює Xen. Queue count/RSS/coalescing/affinity мають збігатися всередині OFF/ON пари. Робочі vif/network config і peer route перевірити до guest throughput тестів; event-channel guest path не перетворюється на прямий ENA MSI у кожному DomU.

## Network і багато доменів

Для прямого fast-path signal достатньо Dom0 ENA з зовнішнім peer: RX/TX, один/декілька streams, фіксований CPU budget, resident 1:1 pinning. Через ~0.57 ms EBS latency storage приховує невелику економію; networking може створювати більший interrupt/PPS rate, хоча NAPI/coalescing знижує interrupts/packet і AWS rate limits можуть стати bottleneck. Підтверджувати фактичним IRQ/CPU/counter delta.

У пакеті є TCP/UDP throughput/PPS runner і application TCP-RR RTT script з raw samples. Peer користувач запускає сам. Multi-domain 1/2/4/8 DomU через netfront → Dom0 backend → ENA перевіряє shared Dom0 I/O і guest contention. Guest event-channel не слід видавати за прямий ENA vLPI у guest; physical vLPI target — Dom0. Для кожного concurrent client окремий iperf server port. Dom0 observer знімає host-wide counters на спільне вікно.

Guest native ENA/PCI passthrough у цій збірці **не готовий test path** (див. Kconfig limitation вище). Жодного unbind management ENA, автоматичного PCI assignment або bridge/network setup пакет не робить.

Практична наступна матриця: matched OFF/ON того самого refresh binary, normal resident → Dom0 ENA → окремий 2:1 doorbell stress → multi-domain PV network. Чергування ABBA/BAAB через boot, фіксований EBS/ENA/peer/kernel/queues/affinity, 3+ незалежні boot-блоки. Rare tails із достатньою кількістю samples, fairness/CPU budget також. Повна CLI інструкція в `benchmarks/README.md`.

Інструкції benchmark package узгоджені з `/opt/xen-aws-refresh-20260910` tools overlay: один `sudo -i`, потім `. /opt/xen-aws-refresh-20260910/environment.sh` у цьому root shell, далі `xl`/`xenperf`/Python без повторного sudo. Інакше sudo може прибрати `LD_LIBRARY_PATH` або вибрати системні старі tools. Standalone bare-metal/звичайний DomU не потребує management overlay. Восьмигостьова resident матриця використовує по одному vCPU; двовіртуальний smoke guest із boot package є окремим прикладом.

## Валідація пакета

Python compile і 19 локальних unit tests пройшли: read-only fio argv, відсутність створення target, окремі warmup/logs, CPU parser, missing/reset counters, fatal fio job errors, process-group timeout cleanup, strict Dom0 mode verification, unverified DomU labeling, NVMe queue metadata, no-query dry-run, fragmented TCP response і disconnect. Ніякі fio/ENA workloads, IRQ writes або SSH на AWS під час цієї роботи не виконувалися. Boot/real-MSI/performance підтвердження залишається за апаратним запуском користувача.

Першоджерела: [fio](https://fio.readthedocs.io/en/latest/fio_doc.html), [iperf3](https://software.es.net/iperf/invoking.html), [AWS ENA counters](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/monitoring-network-performance-ena.html). Hardware і historical claims вище базуються на локальних raw archives, не на загальних AWS рекламних figures.
