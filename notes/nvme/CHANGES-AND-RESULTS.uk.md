# Що було змінено в Xen і що означають старі тести

Основна мета — перевірити, чи пряме доставлення vLPI зменшує витрати Xen і покращує I/O порівняно з фізичними LPI, які заходили в Xen. Це гіпотеза для перевірки. **Нових AWS performance results поки немає**, тому перенесені виправлення не є доказом прискорення. Зараз першим виконується NVMe retest; [мережева серія](NETWORK-VLPI.uk.md) підготовлена для наступного етапу.

## Яку гілку насправді тестували і яку зібрано

| Джерело | Ідентичність | Що це означає |
|---|---|---|
| Вісім травневих ON/OFF архівів | `f1c1d19c62c229f2359de287782cb0c112649a69` | Підтверджений виміряний Xen із metadata; remote ref `xen_mk/gicv4-v41-db-handler-simplify` |
| П'ять травневих master controls | `bf1561f5fd` | Hash є у звітах, але відповідного Git object немає у локальній базі |
| Березневі архіви | Changeset не записано | Назви ON/OFF позначають намір; точний source revision із них не відновлено |
| `gicv4-safety-4.22` | Рання довідкова гілка | Не обрана за базу нової AWS збірки |
| Нова база | `xen/master@70cbd9a08d6542185fabb14f91c61b63ec4cb2ec` | Локальний upstream 4.23-unstable |
| Нова гілка | `aws-gicv4-master-20260910` | Окремий checkout `source/`, HEAD `aec76182a69a2d6661f41d884b22eb5ed1027bfc` |

Перенесено **35 GIC/vGIC commits із актуальної rel-серії та один окремий Credit2 fix**. Це не 35 нових дефектів, знайдених зараз: серія містить початкову реалізацію, адаптацію GICv4.1, instrumentation і пізні correctness fixes. Перенесено актуальний GIC код цілком, бо частина виправлень була складена всередину ранніх commits. Копіювання тільки останніх двох-трьох patches втратило б ці зміни.

`rel_arm64_defconfig`, R-Car, suspend/resume, board defaults і сторонню vIOMMU серію не переносили. Складання використовує upstream ARM64 конфігурацію з потрібними EFI/ACPI/ITS/GICv4/perfc і `NR_CPUS=64`. Linux, його модулі й AMI root на AWS користувач залишає наявними.

## Підтримка GICv4.1 і пізні виправлення — різні речі

Початковий RFC `30880df978` не мав повного шляху GICv4.1: формати `VMAPP/VMOVP`, shared VPE tables, residency та default doorbells відрізняються від GICv4.0. Це пояснює, чому початковий low-level/native V-command тест не можна просто перенести з GICv4.0 платформи на AWS GICv4.1. Вихідний low-level test тут не знайдено, і він не був виправлений або запущений у цій роботі.

Травнева AWS гілка **вже мала GICv4.1 адаптацію**. Тому некоректно пояснювати її невеликий throughput спад лише відсутністю GICv4.1 підтримки. Нова серія зберігає потрібну адаптацію і додає пізні виправлення стану/помилок.

## Що виправлено і як це перевіряти

Нижче наведені source-level дефекти та потенційний ефект. Там, де причина конкретного старого benchmark результату не встановлена, це сказано прямо.

| Група змін | Що могло йти неправильно | Що є в новому коді | Перевірка |
|---|---|---|---|
| Межі LPI й відсутні mappings | Звернення до неправильного INTID/property entry або відсутньої VLPI map | Bounds/NULL checks, повернення помилок, перевірки property update | Mapping/unmapping та guest ITS errors; самі IOPS цього не доводять |
| GICv4.1 VMAPP/VMOVP, BASER, residency | Невірний формат команди або припущення про номер VPE BASER | Окремі v4.0/v4.1 шляхи, lookup BASER за типом, shared tables/default doorbell semantics | Boot/mapping на AWS; GICv4.0 QEMU не покриває v4.1 |
| VPE masks на secondary CPU | Старий boot log має ASSERT при allocation з IRQ disabled на CPU32 | Sharing masks виділяються перед secondary bringup | Пізній 64-CPU boot OFF/ON; main 16-CPU benchmark цього не перевіряє |
| VPENDBASER Dirty/Valid і помилки переходів | Software міг вважати vPE mapped/resident після невдалого hardware переходу | Упорядкування Dirty/Valid, propagation errors, збереження узгодженого стану | Немає ITS/VPENDBASER timeouts; residency і переходи під навантаженням |
| VMAPP allocation/refcount | First-map/last-unmap могли невірно використовувати Alloc; concurrent updates | Серіалізований лічильник і зміни після успішної команди | Lifecycle кількох domains/vPE, rollback/error paths |
| Rollback і hardware references | Після невдалої команди можна було втратити rollback error або звільнити ще потрібну ITS пам'ять | Errors не губляться; невизначені hardware references утримують пам'ять | Діагностика failures, create/destroy; це не повний hardware-fault recovery |
| IRQ-safe locks і SGI query serialization | Спільні hardware query slots/стан могли мати race | IRQ-safe locking, серіалізація VSGIR/VSGIPENDR, commit vSGI state після success | Concurrent SMP/SGI сценарій, guest lifecycle |
| Redistributor lifetime | Після CPU offline міграція могла використати вже недійсні per-CPU дані | Зберігаються mapping/identity дані старого redistributor | Окремий hotplug/migration test; звичайний fio його не покриває |
| `PendingLast` / WFI | Stale cached hint міг заважати блокуванню або pending interrupt міг не спричинити очікуваний doorbell | Hint використовується лише коли vPE non-resident; pending state при arm doorbell спричиняє kick | Звичайний trapped WFI, окремий native-WFI control і 2:1 scheduler stress |
| Credit2 migration resistance | Runnable vCPU з floor credits міг залишитися без запуску при виборі idle candidate | Guard `!is_idle_unit(snext->unit)` | Окремі wakeup/overcommit тести; це не доведена причина старих AWS 10 ms stalls |

Обидві частини `PendingLast` виправлення перенесено разом. Важливі original→new references:

| Original commit | Новий commit | Зміст |
|---|---|---|
| `3b3d0412d7` | `1d26303d4118` | VPENDBASER failures |
| `98b8989d39` | `ba9f34c3a620` | Doorbell update failures |
| `8fddbc69e0` | `ed21aef2e243` | Critical state handling, ordering, rollback, refcounts |
| `1539baa2b7` | `223f48f1e91a` | Redistributor data lifetime |
| `d9bd129f80` | `d98bf8616c18` | Stale PendingLast/WFI companion fix |
| `994c9fab11d5` | `aec76182a69a` | Окремий Credit2 correction, не з rel-safety-staging |

У commit message `d9bd129f80` є покращення WFI/doorbell counters на іншій платформі X5H. Це historical evidence того commit, а не вимірювання AWS і не прогноз коефіцієнта прискорення тут.

Повний [список 36 commits](series-commits.txt), [patches](../patches/), [source diff](source.diff), [історія](history.md), [source review](port-review.md). В основному checkout гілки й tracked files не змінювалися.

## Що було неправильно в попередній методології

Перевірено 20 архівів і 340 fio groups. Вони завершили реальні NVMe reads, а не лише memory/cache loop. Проблема полягає у controls та межах допустимого висновку.

1. **End-to-end clat видавався за ціну interrupt path.** `fio` чекає EBS/Nitro, Linux block layer, interrupt delivery, scheduling і completion reaping. `slat` при blocking submission додає ще одну суттєву частину; оцінювати лише clat недостатньо.
2. **Normal ON/OFF мали різне IRQ placement.** Немає зафіксованого `cpus_allowed` у 200 non-stress groups, а actual IRQ CPUs відрізнялися. Різниця приблизно −1.34% не встановлює причинної регресії GICv4.
3. **Userspace QD змішувався з hardware concurrency.** March16 `nvme.io_queue_depth=2`, fio QD4 та великий slat узгоджуються із серіалізацією submission. QD4 histogram сам по собі не доводить чотири одночасні hardware commands.
4. **QD1 і util≈100% трактувалися як EBS capacity.** У normal QD4 IOPS зростали приблизно з 1750 до 7000. Це прямо показує, що QD1 не визначав максимальний IOPS limit.
5. **Pinning називався residency.** Навіть 1:1 pinned vCPU може заблокуватися через guest WFI. Тому main test називається normal/no-oversubscription; фактичний WFI/doorbell path перевіряється counters.
6. **Два vCPU на одному pCPU змішувалися зі звичайним I/O.** Це окремий wakeup/scheduler stress. У старих stress runs fio+IRQ були на Linux vCPU1, hog на vCPU0; чотири fio jobs теж ділили один vCPU1.
7. **Counters і fio мали різні часові вікна.** Старі snapshots охоплювали 105–125 s, тоді як measured fio — близько 90 s; були ramp, debug output і postprocessing. Global Xen LPI counters також містять інші пристрої.
8. **Збір даних втручався в workload.** Background collectors, debug console та per-completion BW/IOPS logging додавали роботу. Hist/BW/IOPS filenames повторно використовувалися між repeats. Внесок у конкретні tail outliers не встановлений.
9. **П'ять repeats одного boot вважалися достатнім A/B.** Вони не є п'ятьма незалежними boots; modes запускалися блоками. Рідкі p99.99 могли спиратися менш ніж на один nominal upper-tail observation за run.
10. **Місяці порівнювалися як один експеримент.** Змінювалися volume serial і частина kernel/configuration; March→May різниця не ізолює code changes. Baremetal kernel також відрізнявся від Xen Dom0.

## Які старі числа залишаються корисними

| QD1 сценарій | OFF median IOPS | ON median IOPS | Межа висновку |
|---|---:|---:|---|
| March13 normal | 1755.1 | 1770.6 | Невелика спостережена різниця; exact Xen hash відсутній |
| May normal | 1749.9 | 1726.5 | −1.34% у цих runs, не доведена causal regression |
| May Credit2 2:1 | 99.7 | 950.6 | Великий виграш цього wakeup/contention сценарію |
| May Credit2 ratelimit=0, 2:1 | 749.3 | 901.6 | +20.3% у своїй окремій конфігурації |
| May RTDS 2:1 | 1068.4 | 852.0 | −20.3% при іншому scheduler; не можна приховувати або усереднювати з Credit2 |

У ON ratelimit=0 є 100+ ms tail outliers. Це реальні сигнали для повторної перевірки; їхню причину і частоту не встановлено, і нові patches не оголошуються їхнім доведеним лікуванням. Точні raw/member references — у [NVMe verdict](../nvme-retest/historical-nvme-verdict.md) та [доповненні за справжніми scripts](../aws-scripts-review-20260910/README.uk.md).

## Що додано до інструментів зараз

- `run-nvme.py` / preflight: target за EBS serial і PCI BDF, actual data IRQ CPUs/effective affinity, queue metadata, окремий warmup, slat/clat/lat, unique per-repeat logs, readonly fio, failure evidence, cleanup helpers. File test приймає реально записаний dataset із marker.
- `summarize-runs.py`: per-repeat CSV та medians усередині кожного boot; failed/незавершені runs не потрапляють до medians, percentile medians не видаються за pooled percentiles.
- `single-efi/configure-next.py`: один staging config на rootfs; змінює тільки активні Xen options, зберігає Linux kernel/ramdisk lines. На ESP залишається один `xen.efi` та один `xen.cfg`.
- `single-efi/benchmarks/run-network.py`: вибір конкретних traffic cases, явний UDP pacing/rate, mode/route/ENA data IRQ controls; детальна [методика ENA](NETWORK-VLPI.uk.md). Другий сервер створює і налаштовує користувач; агент нічого не розгортає.

## Якого доказу шукаємо

**Функціональність:** реальний device I/O та Linux IRQ progress при ON, правильний vLPI mapping, зменшення non-doorbell Xen LPI handler entries, відсутність hardware errors/fallback. Зникнення traps без роботи пристрою доказом не є.

**Практичний виграш:** менше CPU time для однакового завершеного навантаження, більше IOPS/PPS при тому самому CPU budget і допустимих втрат/latency або відтворюване зменшення latency. Усі валідні independent boot blocks залишаються у звіті, включно з нульовими й негативними результатами. Вимірювана вигода може бути CPU efficiency при незмінному throughput cap.

**Ізоляція саме vLPI:** current `gicv4_direct_lpi` gate-ить також vSGI. Основна SMP ON/OFF серія вимірює повний direct path. Окрема single-vCPU ENA серія з перевіркою всіх SGI counters зменшує цей confound; сама наявність одного vCPU не доводить відсутності self-SGI. Для суворого поділу за активних SGI потрібен окремий validated switch/build; його тут не додавали.

**Чого fio/iperf самі не вимірюють:** чистих hardware interrupt μs/cycles, повного Xen CPU cost лише з process CPU%, ізольованого driver time або односпрямованої latency з application RTT. Для цих питань потрібна окрема інструментація й відповідні timestamps.

## Що перевірено локально

Зібрані чотири Xen variants; primary benchmark binary має perfc і DEBUG=n. QEMU boot checks пройшли для direct ON/OFF, GICv3 fallback і diagnostic binary; guest Linux виконав перевірочні команди. QEMU модель тут покриває GICv4.0, а не реальний AWS GICv4.1/ENA/NVMe performance. ARM64 loader checks tools та попередні 50 metadata/mock NVMe tests пройшли. Нові single-EFI/network checks описано у `single-efi/VALIDATION.md`.

Не виконувалися AWS upload/boot/workloads, Linux replacement, all-64-core hardware test, live domain lifecycle/hotplug або вимірювання gain на новому Xen. [Почати NVMe повтор](../single-efi/README.uk.md), [легенда файлів](../FILES.uk.md).

## Уточнення tools та офлайн-порядку, revision r2

У травневих metadata є успішний `xl info` та `xl debug-keys p` snapshots,
але походження userspace binaries і їхня наявність у поточній native rootfs
не встановлені. Окреме ручне збирання/читання counters не виключається.
Новий `xenperf` читає perfc через libxc/privcmd без XenStore. Для suite з
`xl vcpu-list/pin` потрібний відповідаючий XenStore: сам `xl info` не є
надійним readiness check через xs_open xenbus fallback.

У r2 додано `boot/start-dom0-tools.sh` з bounded store probes, Dom0 init та
перевіркою tools; backend-модулі і DomU для NVMe не потрібні. Мінімальний
xenstored все ж потребує xenfs/privcmd/evtchn/gntdev. Додано native-only
userspace dependency check та перевірку config/modules саме Image-dom0.
Усі apt/scp/розпакування, підготовка нового EBS і EFI виконуються в native
Debian до Xen; під Xen тільки локальні startup/tests/save, scp після
повернення в native. Xen binary, Image-dom0 і workload code не змінено.

Новий вибраний EBS profile — gp3 160 GiB / 80 000 IOPS / 500 MiB/s;
попередній 32k варіант лишається економнішою альтернативою, а не поточним
default. Повного AWS boot/tools/hotplug validation досі немає.
