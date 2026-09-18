# Чи придатний fio/NVMe для перевірки GICv4 на AWS

Дата: 2026-09-10. Незалежний огляд методики, локальних даних і коду. Нові fio/AWS тести тут не запускалися.

## Висновок

**fio на EBS/NVMe — коректний приклад реального I/O, але самі IOPS і fio latency не ізолюють виграш GICv4.** Поточна історія тестів поєднує щонайменше три різні питання: чи працює пряме доставлення MSI, скільки коштує interrupt path, і як планувальник будить заблокований vCPU. Їх слід перевіряти окремими парними сценаріями.

Немає підстав відкидати всі старі результати як неправильно виміряні. Є підстави звузити висновки: нормальний прогін не доводить загальної регресії; великий виграш у 2-vCPU/1-pCPU stress стосується пробудження і планувальника; показники March→May не встановлюють причинного ефекту нової серії.

Вихідний RFC із неповною GICv4.1 підтримкою не є працездатним контрольним варіантом для AWS. Основний A/B контроль — **той самий працездатний новий Xen binary, явні `gicv4_direct_lpi=0/1`, однакові Linux, rootfs, volume і параметри**. Це перевіряє реалізацію GICv4/v4.1 у цій серії, а не незмінений RFC GICv4.0.

## Який шлях реально перевіряється

Для Dom0 і реального EBS NVMe:

```text
fio → Linux block layer → NVMe submission queue → Nitro/EBS
                                                    ↓ completion
                         NVMe completion queue + MSI write → ITS
                                                           ↓
OFF: physical LPI → Xen → virtual LPI → Dom0 NVMe IRQ handler → fio
ON, target resident: virtual LPI → Dom0 NVMe IRQ handler → fio
ON, target non-resident: pending vLPI; потрібне пробудження/повернення vPE
                         за відповідними doorbell/residency правилами
```

Dom0 тут є доменом, куди Xen доставляє interrupt. Наявність реального MSI не вимагає додаткового DomU або PCI passthrough у DomU. У PV block/net guest фізичний NVMe/ENA MSI як і раніше отримує Dom0, а гостю надходить event-channel notification; це інша частина шляху.

NVMe у назві пристрою не означає локальний SSD у процесорному сервері. AWS надає EBS через NVMe interface на Nitro; стабільна ідентичність — EBS volume ID/serial, не номер `nvmeN`. [AWS: EBS volumes and NVMe](https://docs.aws.amazon.com/ebs/latest/userguide/nvme-ebs-volumes.html).

Локальні джерела: `source/xen/arch/arm/vgic-v3-its.c` (`its_handle_mapti`), `gic-v4-its.c` (`gicv4_assign_guest_event`, load/put), `gic-v3-lpi.c:184` (`gicv3_do_LPI`). Source відносно `xen/aws-refresh-20260910`.

## Важливе виправлення: pinned не означає resident

У source `traps.c:83` типовий режим — trap WFI/WFE; `:2055` обробник WFI викликає `vcpu_block_unless_event_pending(current)`. Під час deschedule `vgic_v4_put()` може зробити vPE non-resident і запросити doorbell для blocked vCPU.

Тому **навіть 1:1 pinning без oversubscription не гарантує residency під час очікування I/O**. QD1 fio часто блокується, Linux може перейти в idle, і vCPU перестане бути resident. Називати такий прогін «resident» лише за `xl vcpu-pin` — методологічна помилка.

Для основного реального workload назва має бути «без oversubscription, звичайний WFI». Фактичну активність WFI/doorbells/scheduler потрібно виміряти.

Для окремого досліду, що зменшує deschedule під час idle, придатний парний `vwfi=native` на виділених pCPU: Xen не перехоплює guest WFI/WFE. Це documented Xen option (`source/docs/misc/xen-command-line.pandoc:2965`). Проте scheduler ticks та інші причини context switch залишаються; native WFI теж не доводить 100% residency. Такий режим змінює поведінку idle і планування та має залишатися окремою діагностикою, однаковою в обох плечах A/B. Не вмикати його лише для ON і не переносити цей результат на звичайну overcommitted конфігурацію.

Альтернатива — однаковий низькопріоритетний CPU helper на **тому самому Dom0 vCPU, куди йде IRQ**, щоб Linux не входив у idle. Це змінює навантаження і може конкурувати з fio, тому потрібен окремий результат із перевіркою CPU/IRQ mapping. Основний прогін має обійтися без такого helper.

## Чому невеликий виграш може бути непомітним

Практична модель часу одного запиту:

```text
T_fio ≈ submission + block/device/EBS service and queues
        + interrupt delivery + guest/Xen scheduling + completion reaping
```

У May normal QD1 медіана близько 0.578 ms. Це виміряна користувацька completion latency, **не окремий вимір чистої EBS service time**. Навіть умовне скорочення на 5 μs у загальних 578 μs дало б лише близько 0.9% — приклад чутливості, не виміряна ціна Xen interrupt.

Для QD1 throughput приблизно обмежений оберненим середнім циклом запиту. Маленька економія EL2 роботи може не дати переконливих IOPS на фоні EBS варіації. При більшій queue depth результат може обмежити вже EBS IOPS/throughput cap: тоді IOPS не ростуть, хоча CPU cost може зменшитися. AWS прямо описує залежність результату від outstanding requests, розміру I/O, latency і provisioned limits. [AWS: I/O characteristics](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-io-characteristics.html).

Snapshot-derived volume може мати додаткову затримку першого доступу, поки блоки ініціалізуються. Це не те саме, що очищення Linux page cache. Зафіксувати походження і стан volume; однакове коротке warmup не доводить повної ініціалізації всього великого діапазону. [AWS: volume initialization](https://docs.aws.amazon.com/ebs/latest/userguide/initalize-volume.html).

## Interrupt-driven, batching і polling

Старі `bench.sh`/`bench-dbstorm.sh` за замовчуванням генерують `ioengine=libaio direct=1`; це не доказ обходу IRQ. У прочитаному Linux `drivers/nvme/host/pci.c:1175` звичайний `nvme_irq()` викликає `nvme_poll_cq()`, який забирає всі готові CQ entries. Назва цієї внутрішньої функції **не означає**, що fio використовував hardware polling.

Окремий NVMe polled path має `NVMEQ_POLLED` і callback `nvme_poll()`; він відрізняється від draining CQ усередині IRQ handler. Навіть без controller coalescing один IRQ може обробити кілька completion. Порівнювати «один fio I/O = один MSI = один Xen trap» не можна. Локальна перевірена версія Linux: `97cf4bd6b02a`; незалежний публічний counterpart — [Linux v6.12 NVMe PCI driver](https://github.com/torvalds/linux/blob/v6.12/drivers/nvme/host/pci.c).

Для нового прогону залишити `libaio direct=1`, без polling options і без автоматичної зміни coalescing. Якщо використовується io_uring, `hipri` може запросити polled completions; `sqthread_poll` стосується submission thread і сам по собі не доводить відсутності completion IRQ. Фактичну queue depth слід перевіряти у fio output. Fio `clat` для asynchronous engine закінчується під час отримання completion самим fio, тому включає затримку його запуску; `lat` додатково включає submission. [fio: options and measurements](https://fio.readthedocs.io/en/latest/fio_doc.html).

Перед/після кожного вимірюваного вікна потрібні:

- Number of completed reads/bytes для вибраного block device; fio completed IO.
- IRQ deltas саме його NVMe **data queues**, із BDF ownership, `effective_affinity_list` і blk-mq `cpu_list`. Admin/root-controller IRQ не є потрібним completion signal.
- Xen `LPI: traps`, `LPI: doorbell`, WFI/scheduling counters та vSGI ITS counters, якщо доступні в цій збірці.
- Queue/polling/coalescing/driver parameters і досягнута fio depth distribution. `nvme.io_queue_depth=2`, якщо присутній, не можна ігнорувати при інтерпретації QD4/QD16.
- Timestamps усіх snapshots. Окремий warmup; не ділити counters за 105 секунд на fio IO лише за 90 секунд.

У поточному Xen `lpi_traps` зростає на вході в `gicv3_do_LPI()` **до** визначення doorbell, а `lpi_doorbells` — підмножина. Глобальна різниця `traps - doorbells` приблизно відокремлює ordinary LPI traps, але все одно містить інші пристрої. Це не автоматично per-NVMe counter. Нуль host traps без підтверджених device IO/IRQ може означати відсутність потрібного workload, тому ці свідчення перевіряються разом.

Не застосовувати `nvme set-feature` для coalescing без окремого наміру: підтримка і фактично прийняте значення повинні бути перевірені, стан — збережений і відновлений. «Команда запущена» не означає «controller прийняв режим».

## GICv4.1 додає ще одну змінну

Поточний `gicv4_direct_lpi=0` gate-ить також RVPEID/direct-vSGI capability. Отже OFF/ON вимірює **повний GICv4/v4.1 path**, а не лише vLPI. SMP, queue migration та cross-CPU completions можуть змінювати IPI/vSGI роботу.

Одно-виконавчий сценарій з fio та IRQ на одному Dom0 vCPU зменшує цей confound, але не виключає сторонні IPIs. Записувати vSGI counters. Якщо потрібне суворе розділення vLPI/vSGI, потрібен окремий контрольований vSGI-only switch/build і його валідація; такого розділення одним наявним параметром немає.

## Що залишається достовірним у старих даних

Джерела: `../benchmarks/historical-raw-audit.csv`, `../docs/benchmark-audit.md`, `../docs/history.md`, original `new_bench`/ `c7g_bench` archives.

| Спостереження | Допустимий висновок | Чого не встановлено |
|---|---|---|
| 340 fio groups із 20 archives, `job_error=0` | fio завершив ці вимірювання без reported job error | Це не доводить правильність усіх controls або відсутність runtime hardware warning |
| Normal May 4K QD1: OFF 1749.9, ON 1726.5 median IOPS | Приблизно −1.34% у цих п'яти repeats | Причинна регресія GICv4; repeats одного boot не є п'ятьма незалежними boot experiments |
| Default Credit2 stress: OFF 99.7, ON 950.6 IOPS | Велика різниця у спеціальному 2:1 wakeup/contention case | Прискорення самого EBS у 9.53 раза або такий самий production benefit |
| RTDS stress: OFF 1068.4, ON 852.0 IOPS | Існує протилежний throughput результат при іншому scheduler | Результати різних schedulers не можна згорнути в один універсальний коефіцієнт |
| В ON зникають ordinary host LPI traps, workload продовжується | Сильне функціональне свідчення direct delivery у відповідному run | Саме по собі не дає μs/interrupt або CPU cycles saved |
| March та May мали різні EBS serial | Між місяцями змінився storage object | Не можна приписати всю різницю code change |

Зафіксований warning при встановленні managed IRQ affinity не дискваліфікує конкретний run автоматично: для перевіреного May OFF stress IRQ фактично вже надходив на потрібний vCPU. Потрібен фактичний IRQ delta, не лише exit status affinity write.

File-mode fallocate/truncate bug не спростовує raw-device measurements: його наявність у іншому runner не доводить використання hole/unwritten file в March/May. Перезапис часових logs між repeats псує їхню повноту, але окремі `.runN.json` зберігають bulk results. Різні Linux kernels у bare-metal і Xen control обмежують порівняння, не роблять числові записи неіснуючими.

QD1 — замкнений цикл: під час stall нові requests не генеруються. IOPS чесно показує втрату продуктивності такого клієнта; latency distribution описує лише видані requests, а не очікування незалежного зовнішнього потоку. Не називати її latency при фіксованому open-loop arrival rate. Автоматично додавати `io_submit_mode=offload` до libaio не слід: це інший workload, і fio документує обмеження цього поєднання.

Rare tail має слабку статистичну опору: 100 IOPS × 90 s = приблизно 9000 IO; p99.99 тоді спирається менш ніж на один очікуваний sample верхнього 0.01%. При 1750 IOPS × 90 s це лише приблизно 16 samples. Аномалії 100+ ms залишаються важливими; для стабільної оцінки такого хвоста потрібні довші прогони, незалежні boot blocks і аналіз окремих pauses.

## Обмежена рекомендована матриця

Кожний рядок — парне OFF/ON того самого binary. Спочатку N, потім R/D лише після перевірки функціональності. Не запускати все паралельно.

| Етап | Workload | CPU/idle control | Що перевіряє |
|---|---|---|---|
| N1 | 4K randread, QD1, 1 job | Credit2, без oversubscription; фіксовані fio/IRQ vCPU; типовий trapped WFI | Звичайне blocking I/O, latency та functional IRQ path |
| N2 | Те саме, QD4 і QD16 по одному job | Той самий pinning, idle mode і memory | Залежність від concurrency, batching, досягнення EBS cap |
| R1 | 4K randread, QD1, 1 job | Окремий парний `vwfi=native` diagnostic на виділених pCPU; перевірка WFI/doorbell deltas | Чи визначає результат deschedule під час idle |
| D1 | 4K randread, QD1, 1 job | Явний 2:1 Credit2 stress, fio+IRQ на vCPU1, CPU hog на vCPU0; обидва time-share один pCPU | Blocked/non-resident wakeup та scheduler interaction |
| D2, тільки за потреби | D1 із `sched_ratelimit_us=0` | Решта параметрів без змін | Чи пов'язаний ~10 ms режим із rate-limit/planning; не заміна D1 |

Для N можна залишити історично близькі `maxcpus=16 dom0_max_vcpus=8 dom0_mem=64G` і фіксувати vCPU→pCPU. Для D бажано тримати management/observer на окремому pCPU і oversubscribe тільки тестову пару. Точне відтворення старого `maxcpus=1` — окремий historical diagnostic, де observer також конкурує за єдиний pCPU.

Основні N1/N2: окремий warmup, 180 s measurement, три repeats в одному boot; мінімум три незалежні парні boot blocks із чергуванням AB/BA та перестановкою workload order. Це початкова матриця, не обіцянка статистичної значущості при будь-якому noise. Для rare-tail питання збільшувати час тільки після виявлення відтворюваної аномалії; зберігати всі валідні blocks, а не вибирати найкращий.

QD1×4 jobs може бути корисним додатковим SMP control; це не тотожне QD4×1 job за CPU/queue/IPI поведінкою. RTDS додавати після Credit2 і лише з зафіксованими per-vCPU period, budget, extratime; він змінює ще одну причинну змінну.

Показувати IOPS, total latency і completion latency окремо, p50/p95/p99, total IO, досягнуту QD, data IRQ/s, ordinary LPI traps/s, doorbells/s, WFI/s, vSGI/s, guest CPU time та Xen scheduling activity. CPU time самого fio не охоплює всю роботу Linux IRQ і Xen EL2. Для throughput-capped режиму потрібен matched achieved-IOPS CPU-cost diagnostic, а не висновок «виграшу немає». Per-CPU utilization і Xen accounting можуть перекриватися; не складати їх як незалежні витрати.

## EBS controls та критерії придатності

Усередині кожного A/B block незмінні volume ID, тип, розмір, provisioned IOPS/throughput, test range, kernel/image hash, filesystem/raw mode, queue count, IRQ/vCPU/pCPU mapping, coalescing, CPU governor, logging і scheduler settings. Немає snapshot/volume modification або паралельного навантаження на цей volume. Файл для file test має бути реально записаний; raw read не повинен перетворюватися на destructive preparation root disk.

Додатково знімати read-only `nvme amzn stats <device>` або AWS `ebsnvme stats <device>`, якщо інструмент і vendor command доступні: там є completed operations, latency histogram, queue length та час перевищення volume/instance IOPS/throughput limits. Snapshot до/після достатній для початкового контролю; AWS застерігає від опитування частіше одного разу на секунду. Відсутній результат означає «невідомо», не «throttling=0». [AWS: detailed NVMe statistics](https://docs.aws.amazon.com/ebs/latest/userguide/nvme-detailed-performance-stats.html).

**Для c7g.metal не вимагати AWS/EC2 `InstanceEBSIOPSExceededCheck` як обов'язковий готовий CloudWatch metric:** документація обмежує цей набір Nitro instances, які не є bare metal. Volume metrics AWS/EBS — інший набір. BurstBalance стосується лише визначених volume types, а не будь-якого NVMe volume. [AWS: CloudWatch EBS metrics](https://docs.aws.amazon.com/ebs/latest/userguide/using_cloudwatch_ebs.html).

Fio/logging files розміщувати поза test target, бажано в bounded tmpfs, і переносити після вимірювання. Навіть root EBS logging на іншому NVMe controller може додати глобальні LPI та використати спільний instance EBS budget. Важку трасу/perf/debug-console збирати окремим діагностичним повтором, однаково для OFF і ON.

Run із fio error, Xen ITS/VPENDBASER timeout, reset counters, неправильним volume/mode/affinity або непідтвердженим target I/O не входить у нормальний performance aggregate. EBS-cap-hit run можна залишити як cap-limited результат із таким підписом; він не придатний для оцінки максимальної interrupt-path пропускної здатності. Не вилучати просто повільні або незручні для гіпотези валідні повтори.

## Доповнення: чому fio QD4 можливий із `nvme.io_queue_depth=2`

Повторний розбір збережених raw даних установив: параметр `nvme.io_queue_depth=2` присутній у двох March 16 runs (A06 ON, A07 OFF). Normal March 13 і May runs не слід описувати як depth-2 тести лише через окремий boot log. Джерела: `evidence/metadata-evidence.json`, `median-summary.json`, `fio-job-evidence.json`; у прочитаних job JSON записано **fio 3.39**.

| 4K randread, fio QD4×1 | IOPS, median | fio depth bucket 4, % | mean slat, μs | mean clat, μs | mean total lat, μs |
|---|---:|---:|---:|---:|---:|
| March 16 ON, requested NVMe depth 2 | 1772.4 | 99.9868 | 563.1 | 1693.1 | 2256.2 |
| March 16 OFF, requested NVMe depth 2 | 1762.4 | 99.9868 | 566.3 | 1702.7 | 2269.1 |
| March 13 normal OFF | 7005.2 | 99.9957 | 1.34 | 569.2 | 570.6 |
| May normal OFF | 7003.0 | 99.9957 | 1.38 | 569.4 | 570.7 |
| May normal ON | 6955.7 | 99.9957 | 1.54 | 573.0 | 574.6 |

Кожний стовпець — медіана відповідної величини за repeats; сума окремих медіан не зобов'язана точно дорівнювати медіані суми.

### Три різні значення depth

1. **Fio depth** — кількість I/O, які обліковує fio у своєму pipeline.
2. **Blk-mq tags / queued block requests** — ресурси і черги Linux.
3. **NVMe SQ/CQ size та реально outstanding commands** — інша нижча межа і фактичний стан пристрою.

У локальному Linux `97cf4bd6b02a`, `drivers/nvme/host/pci.c:2709`, драйвер починає з:

```text
q_depth = min(CAP.MQES + 1, io_queue_depth)
ctrl.sqsize = q_depth - 1
```

Під час Create SQ/CQ також передається `q_depth - 1`: це zero-based encoding **кількості entries**, не сама кількість одночасних application requests. Після початкового вибору можливі controller quirks та інші обмеження; runtime значення треба записувати. Публічний counterpart: [Linux v6.12 PCI queue setup](https://github.com/torvalds/linux/blob/v6.12/drivers/nvme/host/pci.c).

Далі `drivers/nvme/host/core.c:4663`, `nvme_alloc_io_tag_set()`, використовує `min(ctrl.sqsize, BLK_MQ_MAX_DEPTH - 1)` для tag-set depth. Тому **за умови**, що звичайний PCI шлях справді залишив `q_depth=2`, цей код дає SQ/CQ на два entries і лише **один звичайний blk-mq tag на I/O hardware queue**. Це не означає «один admin tag відібрали з двох»: `reserved_tags=1` у цій функції належить Fabrics connect path, а окрема shared-tags quirk — іншим контролерам. EBS PCI frontend не стає Linux NVMe Fabrics transport лише через віддалене зберігання. [Linux v6.12 NVMe tag allocation](https://github.com/torvalds/linux/blob/v6.12/drivers/nvme/host/core.c).

Це сильне пояснення ефекту параметра, **але не виміряна історична negotiated capacity**: немає повного runtime `sqsize`/`nr_tags`/controller-capability snapshot для цих runs і тотожність старого Image локальному source не доведена. Кілька hardware queues також відрізняються від глобальної межі одного controller. У новому прогоні записати module parameter, controller `sqsize`, queue count, blk-mq `nr_tags`/`nr_reserved_tags`/`cpu_list`, scheduler і actual target queues; доступність конкретних sysfs полів залежить від kernel.

### Чому fio показує майже 100% depth 4

У fio 3.39 `td_io_commit()` обліковує depth через `io_u_mark_depth()` **перед** викликом engine commit. `io_u_mark_depth()` читає fio `cur_depth`, а не NVMe register. Для загального випадку JSON bucket `4` охоплює fio depth 4–7; тут requested depth 4 обмежує верхню межу. Це також не time-weighted histogram апаратного SQ occupancy. [fio 3.39 ioengines.c](https://github.com/axboe/fio/blob/fio-3.39/ioengines.c), [fio 3.39 io_u.c](https://github.com/axboe/fio/blob/fio-3.39/io_u.c).

Libaio engine накопичує IOCBs, викликає `io_submit()`, а issue timestamp установлює після успішного повернення. Тому довге submission очікування відбивається у `slat`. Уже завершені kernel requests можуть ще чекати, поки fio отримає їхні completion records. [fio 3.39 libaio engine](https://github.com/axboe/fio/blob/fio-3.39/engines/libaio.c).

«Async I/O» не гарантує, що `io_submit()` завжди повертається негайно. Наприклад, локальний Linux `block/blk-mq-tag.c:134` при відсутності tag і без NOWAIT може дійти до `io_schedule()`. На цей механізм можуть накладатися scheduler, allocation і filesystem delays. Raw `slat` сам по собі не встановлює, у якій функції провів час кожен submit; для цього потрібен окремий короткий trace.

**Інтерпретація, узгоджена з числами:** при service cycle приблизно 563 μs і серіалізації на одному доступному tag новий submit може чекати один цикл; ще кілька completion records уже доступні, але fio не забирає їх, поки виконує наступні submits. Тоді одночасно можливі:

```text
slat ≈ 1 × 563 μs
clat ≈ 3 × 563 μs
lat  ≈ 4 × 563 μs
IOPS ≈ 1 / 563 μs ≈ 1776
fio pipeline depth ≈ 4
```

Це пояснювальна модель, а не трасою доведена послідовність кожного запиту. Вона показує, чому досягнутий fio depth 4 **не спростовує** вплив нижчої queue/tag межі. Порівнювати March 16 `clat≈1.7 ms` із normal `clat≈0.57 ms` як чисту затримку GICv4 некоректно: тут радикально змінився submission/pipeline режим. Лише `clat` приховує додаткові приблизно 0.56 ms у `slat`; показувати їх разом із total latency.

### Normal ON/OFF також не мали однакового CPU placement

У `evidence/target-irq-evidence.json` для першого May normal QD1 repeat:

- A13 OFF: data queue IRQ deltas — 118626 на Dom0 CPU2 і 64176 на CPU6.
- A14 ON: 111427 на Dom0 CPU1 і 70374 на CPU6.

У відповідних normal fio job options немає `cpus_allowed`; старий `bench.sh` сам не задає fio pinning. Відсутність option не виключає зовнішній `taskset`, якщо його не збережено, проте **однаковий placement не доведений**, а IRQ розподіл уже фактично різниться. Linux CPU тут — Dom0 vCPU, не автоматично однойменний pCPU.

Snapshots показують участь різних queue/CPU в одному вікні; вони не дають повної часової траси migration кожного fio thread. Цього достатньо, щоб визнати CPU/queue placement confound для ефекту близько одного відсотка. Bulk JSON результати залишаються вимірами тих запусків, але їх не можна подавати як строго зафіксований single-CPU interrupt-path A/B. У повторі потрібні окремо task affinity, Linux effective IRQ affinity і Xen vCPU→pCPU pinning, підтверджені фактичними deltas.

