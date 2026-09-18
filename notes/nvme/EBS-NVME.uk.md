# EBS/NVMe: який диск створити і як підготувати повторний тест

Для DUT у прикладах `BENCH_DIR=/home/admin/single-efi`, `RESULTS_DIR=/home/admin/aws-test-results`, `AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910`; exports виконуються у root shell. Шляхи можна змінити, cwd може залишатися `/home/admin`. Для peer використовується його власний home.

**Для основної серії після уточнення обираємо окремий `gp3`: 160 GiB, 80 000 IOPS,
500 MiB/s.** Створити його один раз, підготувати один 4 GiB файл і використати
той самий volume, файл та provisioning для всіх OFF/ON boots. Це вибір
параметрів експерименту, а не обіцянка отримати 80 000 IOPS на будь-якому QD. Збільшення розміру gp3 саме собою не піднімає IOPS: потрібне окреме значення в Console.

За твоїм уточненням це **новий додатковий NVMe, який ти підключиш динамічно у native Debian до запуску Xen**.
Два вже наявні NVMe не є targets цієї серії: їх не форматуємо, не змінюємо
їхні IOPS/throughput і не підставляємо їх у fio. Вибір нового диска — лише
за його фактичним EBS volume ID/serial, а після підготовки — ще й filesystem UUID.

Цей документ доповнює [порядок завантажень і запусків](../single-efi/README.uk.md).
Ядро `Image-dom0`, root filesystem AMI й робочі Linux boot parameters
залишаються на місці. Усі наведені AWS та дискові операції виконує користувач;
під час підготовки документа нічого на сервері не змінювалося.

## Параметри volume

| Варіант | Тип | Розмір | Provisioned IOPS | Throughput | Для чого |
|---|---|---:|---:|---:|---|
| Основний із запасом IOPS | gp3 | 160 GiB | 80 000 | 500 MiB/s | Перша повна normal серія 4K QD1/QD4/QD16; потім окремі WFI/stress controls |
| Попередня економніша рекомендація | gp3 | 64 GiB | 32 000 | 500 MiB/s | QD1/QD4 та початковий QD16; контролювати IOPS cap |
| Дешевший старт | gp3 | 32 GiB або більше | 16 000 | 250 MiB/s | Smoke та початкові 4K QD1/QD4; для QD16 суттєво більший ризик упертися в IOPS cap |
| Подальша latency діагностика | io2 Block Express | Обрати окремо | Обрати окремо | Залежить від provisioning | Лише після відтворюваного gp3 контролю; окрема серія, якщо потрібне дослідження варіативності EBS latency |

Поточний gp3 має baseline 3 000 IOPS і 125 MiB/s, максимум 80 000 IOPS
при співвідношенні до 500 IOPS/GiB та максимум 2 000 MiB/s. Тому для
32 000 IOPS потрібні щонайменше 64 GiB, для 16 000 — 32 GiB. Це актуальні
ліміти звичайного AWS Region, перевірені 2026-09-10; старі матеріали про
максимум gp3 16 000 IOPS вже не описують поточний загальний ліміт.
[AWS: gp3 performance](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html).

AWS окремо рекомендує io2 Block Express для latency-sensitive workloads.
Для першої перевірки нового Xen я пропоную gp3: спочатку потрібно отримати
контрольовану пару результатів. Заміна volume type між OFF та ON зіпсує
порівняння. [AWS: вибір gp3/io2](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html).

Для `c7g.metal` офіційна таблиця вказує EBS bandwidth 20 000 Mbps,
throughput 2 500 MB/s та 80 000 IOPS. Колонки throughput та IOPS мають
умови 128 KiB і 16 KiB I/O відповідно; це ресурс інстансу для всіх EBS
volumes разом. Його не слід підміняти параметрами одного volume або
безпосередньо прирівнювати до результату нашого 4 KiB fio case.
[AWS: EBS-optimized instances](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ebs-optimized.html).

У полі AWS gp3 Throughput значення задається в **MiB/s**. У таблиці інстансів
AWS використовує **MB/s**; для обчислень нижче 1 MiB = 1 048 576 байтів.

## Навіщо 80 000 IOPS і коли достатньо 32 000

80 000 IOPS зменшують ризик упертися у volume cap на QD16 і подальших QD32/QD64 controls. Для QD1/QD4 виграш від додаткового provisioning може бути малим, якщо визначальною є latency. Для 4 KiB, 80 000 IOPS відповідають 312,5 MiB/s: 500 MiB/s достатньо з запасом. Для окремого 16 KiB тесту на 80k потрібно вже 1 250 MiB/s; при 500 MiB/s він стане throughput-limited близько 32k IOPS.

Сумарна межа самого c7g.metal — 80k IOPS на всі EBS volumes, включно з фоновим I/O двох наявних дисків. Тому 80k provisioning не прибирає instance cap і не доводить, що fio досягне цього рівня. Не змінювати provisioning усередині OFF/ON block.

Нижче арифметика попереднього економнішого варіанта 32k/500 для порівняння:

Для сталого workload без інших обмежень арифметично:

```text
MiB/s = IOPS × block_size_KiB / 1024
IOPS за throughput cap = MiB/s × 1024 / block_size_KiB
```

| Розмір read | 32 000 IOPS потребують | IOPS, що відповідають 500 MiB/s |
|---|---:|---:|
| 4 KiB | 125 MiB/s | 128 000 |
| 16 KiB | 500 MiB/s | 32 000 |
| 64 KiB | 2 000 MiB/s | 8 000 |

Для головного 4K тесту 500 MiB/s дають запас щодо throughput; раніше
спрацює ліміт 32 000 IOPS. Для додаткового 16K тесту 500 MiB/s уже
відповідають саме цій межі. Це розрахунок обсягу даних, а не виміряний
результат AWS.

QD1 у старих normal runs давав приблизно 1 750 IOPS, QD4 — приблизно
7 000 IOPS. Тому базові 3 000 IOPS gp3 могли б обрізати новий QD4 тест.
Водночас ці старі результати **не доводять**, що старий volume мав
3 000 IOPS: його тодішній provisioning невідомий.
[Аудит старого NVMe](../nvme-retest/historical-nvme-verdict.md).

32 000 IOPS також не гарантують відсутності cap на QD16: зі зменшенням
latency або з іншими queue settings навантаження може досягнути цього
ліміту. Якщо IOPS перестали зростати, а latency зростає разом із QD,
перевірити volume limits і exceeded counters. Такий case показує
поведінку системи біля обмеження EBS; з нього не випливає регресія GICv4.
Якщо потрібна серія з більшим provisioning, завершити поточну, змінити
параметри один раз, дочекатися стабільного стану й почати **нові** boot blocks.

Дешевший 16 000/250 варіант придатний для початку з QD1/QD4, але й тут
слід перевіряти фактичний cap, а не припускати його відсутність за назвою
case. На ньому QD16 залишити окремим saturation case або відкласти.

## Створення нового volume через AWS Console — поки працює native Debian

До attach зберегти inventory поточного boot на rootfs. Якщо диск уже
підключено, не видавати пізній snapshot за стан «до»; використати Console
volume ID для ідентифікації нового пристрою.

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
mkdir -p "$RESULTS_DIR/nvme-attach"
lsblk -b -o NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL \
  > "$RESULTS_DIR/nvme-attach/before.txt"
```

1. У **EC2 → Instances** відкрити потрібний `c7g.metal` і записати його
   instance ID та Availability Zone. Не визначати інстанс лише за старою IP.
2. У **EC2 → Elastic Block Store → Volumes → Create volume** вибрати
   `gp3`, **160 GiB**, **80 000 IOPS**, **500 MiB/s**.
3. Вибрати ту саму Availability Zone. Залишити створення **без snapshot**;
   задати зрозумілий Name, наприклад `c7g-gicv4-nvme-retest`. Параметри
   encryption лишити відповідно до чинних налаштувань облікового запису
   та записати їх у metadata.
4. Створити volume, записати новий `vol-...` і дочекатися стану `available`.

Це окремий тестовий volume, не збільшення кореневого диска. Створення без
snapshot також прибирає вплив завантаження старих блоків зі snapshot на
перший read. [AWS: створення volume та initialization](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-creating-volume.html).

5. Для цього volume вибрати **Actions → Attach volume**, указати перевірений
   instance ID. Запропонована назва на кшталт `/dev/sdf` — attachment mapping;
   у Linux на Nitro пристрій буде NVMe. Після attach перевірити, що volume
   `in-use` саме потрібним інстансом. [AWS: attach volume](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-attaching-volume.html).

Після динамічного attach дочекатися обробки вже отриманих Linux udev events
і перевірити новий namespace. `udevadm settle` сам по собі не гарантує,
що Xen/Linux отримали hotplug event:

```bash
udevadm settle --timeout=30
lsblk -b -o NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL \
  | tee "$RESULTS_DIR/nvme-attach/after.txt"
nvme list
dmesg | tail -n 100
```

У новому inventory має з'явитися namespace саме нового `vol-...`. Не
вгадувати, що це обов'язково `nvme2n1`: numbering після attach/reboot може
змінитися. Основний план виконує attach у native Debian, а Xen завантажується з уже підключеним диском. Hotplug під цим новим Xen на AWS ще не перевірено; наступний опис лише для окремої майбутньої діагностики. Якщо Console
показує attachment, але namespace не з'явився, зберегти `xl dmesg` і Linux
`dmesg`; не переходити до форматування й не підміняти target старим диском.
Наступний контроль — звичайний boot із уже підключеним volume; це відокремлює
проблему hotplug від доступу до диска, присутнього на boot.

Attach та підготовку завершити до вимірювань. Новий volume залишити
підключеним протягом усієї OFF → ON → ON → OFF серії: не detach/attach між
плечами. Перевстановлення Linux чи новий c7g інстанс для цього не потрібні.

## Якщо потрібно скоригувати параметри саме нового тестового volume

Це стосується лише щойно створеного додаткового volume, не двох початкових
NVMe. Спочатку звірити його `vol-...`, filesystem і вміст.
У **EC2 → Volumes → Actions → Modify volume** виставити gp3 та потрібні
IOPS/throughput. Наявний розмір від 160 GiB залишити; якщо він менший,
для 80 000 IOPS потрібне збільшення щонайменше до 160 GiB. Зміна лише
IOPS/throughput не потребує форматування. Для нашого 4 GiB test file
не треба розширювати стару filesystem, якщо в ній уже достатньо місця.
[AWS: запит зміни volume](https://docs.aws.amazon.com/ebs/latest/userguide/requesting-ebs-volume-modifications.html).

Зменшити розмір уже створеного EBS volume назад не можна. Модифікація,
яку вже почато, не скасовується. Саме тому новий окремий тестовий volume
зручніший за неявне збільшення root disk.
[AWS: обмеження Elastic Volumes](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-modify-volume.html).

Для чистої OFF/ON серії чекати **`completed`**, не починати в
`modifying`/`optimizing`: у перехідному стані performance ще може
змінюватися. Час очікування визначає AWS; фіксований `sleep 60` цього
не гарантує. Після завершення ще раз записати фактичні параметри.
[AWS: стани модифікації](https://docs.aws.amazon.com/ebs/latest/userguide/monitoring-volume-modifications.html).

Увесь наступний розділ із `mkfs` пропустити, якщо volume вже містить
filesystem або дані, які потрібно зберегти.

## Одноразова ручна підготовка тільки нового порожнього volume

Ці команди виконуються на сервері користувачем. Перший блок лише показує
пристрої; **не підставляти історичний `/dev/nvme2n1` за звичкою**.
Індекс NVMe може змінитися після reboot; serial містить EBS volume ID.
[AWS: NVMe device identity](https://docs.aws.amazon.com/ebs/latest/userguide/identify-nvme-ebs-device.html).

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
lsblk -b -o NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL
findmnt -n -o SOURCE,FSTYPE /
findmnt -n -o SOURCE,FSTYPE /boot/efi
swapon --show
nvme list
ls -l /dev/disk/by-id/
```

Знайти **новий** volume за `vol-...` із Console та розміром 160 GiB,
перевірити, що він не містить `/`, `/boot`, EFI, swap, розділів, LVM/MD
або іншого потрібного вмісту. Вибрати його наявний namespace symlink
із `/dev/disk/by-id/`, не partition link із `-partN`.

Нижче обидва значення — **шаблони, їх треба замінити**. Назва volume
`vol-...` у Console та serial `vol...` без дефіса позначають той самий
ідентифікатор; preflight нормалізує це написання.

```bash
NVME_TEST_DEVICE=/dev/disk/by-id/REPLACE_WITH_CONFIRMED_NEW_VOLUME_LINK
NVME_EXPECTED_SERIAL=vol-REPLACE_WITH_ACTUAL_VOLUME_ID
lsblk -b -o NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,SERIAL "$NVME_TEST_DEVICE"
wipefs -n "$NVME_TEST_DEVICE"
findmnt -rn -S "$NVME_TEST_DEVICE"
nvme id-ctrl "$NVME_TEST_DEVICE"
```

`wipefs -n` лише читає signatures. Порожній результат сам по собі не
доводить, що диск можна стерти: потрібні збіг serial із **щойно створеним**
volume, відсутність розділів/mountpoints/swap та підтверджене призначення
диска. Якщо будь-яка команда не знаходить device або показує невідомі
дані, до форматування не переходити.

Із будь-якого cwd зібрати metadata через шлях у `BENCH_DIR`:

```bash
python3 "$BENCH_DIR/nvme-retest/nvme-preflight.py" --target "$NVME_TEST_DEVICE" \
  --expected-serial "$NVME_EXPECTED_SERIAL" \
  --inspect-only --nvme-cli --out /dev/shm/nvme-fresh-volume-inspect
cat /dev/shm/nvme-fresh-volume-inspect/preflight.json
```

Шлях звіту має бути новим. Discovery не запускає fio і не форматує device.

**Наступна одна команда створює filesystem і записує на весь вибраний
block device. Вона призначена лише для перевіреного нового порожнього
тестового volume.** На наявному диску з даними її не виконувати.
[AWS: коли форматувати новий EBS volume](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-using-volumes.html).

```bash
mkfs.ext4 -L gicv4-nvme-test -m 0 \
  -E lazy_itable_init=0,lazy_journal_init=0 "$NVME_TEST_DEVICE"
```

Тут немає `-F`: не примушувати форматування, якщо утиліта відмовляється.
Вимкнення lazy initialization переносить цю роботу на одноразову підготовку,
щоб вона не стала фоновим I/O під час benchmark. Використано filesystem
безпосередньо на новому namespace; додаткова partition table для цього
окремого 160 GiB test volume не потрібна.

Після успішного форматування:

```bash
mkdir -p /mnt/ebs-test
mount -o noatime "$NVME_TEST_DEVICE" /mnt/ebs-test
findmnt -T /mnt/ebs-test -o TARGET,SOURCE,FSTYPE,OPTIONS
df -h /mnt/ebs-test
blkid "$NVME_TEST_DEVICE"
```

`/mnt/ebs-test` має бути саме mountpoint нового volume. Не запускати
підготовку файла, якщо `mount` завершився помилкою: інакше файл потрапить
у каталог кореневої filesystem. Записати filesystem UUID із `blkid` у свої
нотатки на root filesystem.

Через той самий `BENCH_DIR` **один раз** записати 4 GiB даних:

```bash
python3 "$BENCH_DIR/nvme-retest/prepare-read-file.py" /mnt/ebs-test/nvme-read.bin --size-gib 4
ls -l /mnt/ebs-test/nvme-read.bin /mnt/ebs-test/nvme-read.bin.initialized.json
mount -o remount,ro /mnt/ebs-test
```

Скрипт повністю заповнює новий файл випадковими даними, виконує `fsync`
і створює marker. Він відмовляється відкривати існуючий файл або raw
device. `fallocate`/`truncate` не є заміною. Якщо запис обірвався, такий
файл не готовий до benchmark; не створювати marker вручну. Це підготовка
лише 4 GiB test range, а не заява про initialization всіх 160 GiB.

Подальший fio виконує тільки direct reads із цього файла. Файли звітів
зберігаються поза тестовим volume, у `/dev/shm/nvme-runs`, і переносяться
на root filesystem після завершення suite.

## Що робити після кожного reboot

Повторно активувати matching tools у root shell і змонтувати ту саму
filesystem за **записаним UUID**. Форматування й заповнення файла більше
не повторюються. Приклад містить UUID placeholder:

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
source "$AWS_XEN_TOOLS/environment.sh"
mkdir -p /mnt/ebs-test
mount -o ro,noatime UUID=REPLACE_WITH_RECORDED_FILESYSTEM_UUID /mnt/ebs-test
findmnt -T /mnt/ebs-test -o TARGET,SOURCE,FSTYPE,OPTIONS
lsblk -b -o NAME,SIZE,TYPE,MOUNTPOINTS,SERIAL
```

Якщо filesystem уже змонтовано штатною конфігурацією, перевірити її source
і options та пропустити повторний `mount`. Ця інструкція не додає записи
до `/etc/fstab`. Із будь-якого cwd перевірити файл та
точний volume serial, створюючи окремий output directory для кожного boot:

```bash
python3 "$BENCH_DIR/nvme-retest/nvme-preflight.py" --target /mnt/ebs-test/nvme-read.bin \
  --expected-serial vol-REPLACE_WITH_ACTUAL_VOLUME_ID \
  --nvme-cli --out /dev/shm/nvme-file-preflight-B01-off
```

У звіті має бути готовий target саме потрібного volume. Подальші pinning,
IRQ checks, smoke та повні runs виконуються за
[single-efi/README.uk.md](../single-efi/README.uk.md). Параметри EBS не
змінюються між цими boots; нова нумерація `nvmeN` не є причиною вибирати
інший диск.

## Metadata, які зберігати разом із результатами

У root filesystem створити власну копію шаблону
[ebs-metadata.example.json](../nvme-retest/ebs-metadata.example.json).
Приклад **після фактичного створення та перевірки** рекомендованого volume:

```json
{
  "volume_id": "vol-REPLACE_WITH_ACTUAL_VOLUME_ID",
  "volume_type": "gp3",
  "size_gib": 160,
  "provisioned_iops": 80000,
  "provisioned_throughput_mib_s": 500,
  "snapshot_id": null,
  "initialization_status": "New empty volume; test file fully written with prepare-read-file.py and fsync before the series",
  "dataset": "/mnt/ebs-test/nvme-read.bin, same 4 GiB fully written file and range throughout the series",
  "other_volume_activity": "Record the actual state, including background root-volume activity",
  "configuration_observed_utc": "REPLACE_WITH_ACTUAL_UTC_TIME",
  "availability_zone": "REPLACE_WITH_ACTUAL_AZ",
  "filesystem_uuid": "REPLACE_WITH_RECORDED_FILESYSTEM_UUID",
  "encryption": "REPLACE_WITH_ACTUAL_CONFIGURATION",
  "modification_state_at_series_start": "No modification pending; fresh volume, or completed modification",
  "notes": "One fixed configuration for all paired boots; no volume changes during measurements"
}
```

Передавати один і той самий файл через `--ebs-metadata "$BENCH_DIR/ebs-metadata.json"`.
Runner перевіряє збіг `volume_id` із serial target. Дата у metadata фіксує
початкове спостереження provisioning: не переписувати її перед кожним boot,
бо зведення порівнює весь metadata object. Повторні спостереження з Console
та screenshots/export зберігати окремо з UTC, без зміни спільного файла.
Якщо налаштування змінилися, потрібна нова серія та нові metadata.

Записати також момент attach/створення, чи був snapshot, періоди modification,
активність інших volumes і незмінність file marker. `nvme list` та serial
самі по собі не показують provisioned IOPS/throughput у Console.

## Як побачити, що тест уперся в EBS

У **CloudWatch → AWS/EBS** вибрати саме тестовий `VolumeId` і часові
інтервали suite. Корисні `VolumeReadOps`, `VolumeReadBytes`,
`VolumeAvgReadLatency`, `VolumeQueueLength`, `VolumeIOPSExceededCheck`
та `VolumeThroughputExceededCheck`, якщо доступні для цього attachment.
Для IOPS брати `Sum(VolumeReadOps)` за період, поділений на секунди періоду.
Exceeded check `1` означає попит понад відповідний provisioned limit.
Відсутню метрику не вважати нулем.
[AWS: EBS CloudWatch metrics](https://docs.aws.amazon.com/ebs/latest/userguide/using_cloudwatch_ebs.html).

`AWS/EC2 InstanceEBS*` із документації не публікуються для bare metal;
їхня відсутність на `c7g.metal` очікувана. Встановлений нами Xen не змінює
AWS instance type на керований AWS Xen instance.
[AWS: метрики Nitro instances](https://docs.aws.amazon.com/ebs/latest/userguide/using_cloudwatch_ebs.html#ebs-metrics-nitro).

Опція runner `--vendor-stats` пробує читати `nvme amzn stats` до/після
case. Якщо поточний `nvme-cli`/пристрій підтримує команду, дельти
`ebs_volume_performance_exceeded_iops`, `ebs_volume_performance_exceeded_tp`
і відповідних `ec2_instance_ebs_performance_exceeded_*` допомагають
розрізнити volume та instance limits. Це cumulative counters, тому потрібні
дельти в межах того самого attachment, а не абсолютні значення з різних
boots. Unsupported залишити як unavailable. Безперервний додатковий
polling під час latency run для першої серії не потрібний.
[AWS: detailed NVMe performance statistics](https://docs.aws.amazon.com/ebs/latest/userguide/nvme-detailed-performance-stats.html).

CloudWatch має інше вікно агрегації, ніж конкретний fio case. Показувати
його як підтвердження навантаження/cap, а не як точну заміну `fio.json`.
Дивитися одночасно на achieved fio depth, `slat`/`clat`/`lat`, read count,
фактичні NVMe IRQ CPUs та Xen counters. NVMe на c7g дає доступ до EBS;
цей тест вимірює весь I/O шлях і не відокремлює мікросекунди доставки
одного interrupt.

## Оплата і завершення серії

У gp3 сховище, IOPS понад baseline 3 000 та throughput понад 125 MiB/s
оплачуються за provisioned величини. Для варіанта 160/80 000/500 платними
додатковими ресурсами є 77 000 IOPS і 375 MiB/s, окрім 160 GiB storage.
Ставки залежать від Region; конкретну суму перевірити для свого регіону.
Оплата додаткового provisioning триває, доки його не зменшено або volume
не видалено; сама зупинка fio не припиняє оплату.
[AWS: EBS pricing](https://aws.amazon.com/ebs/pricing/).

Після збереження всіх результатів і завершення всіх boot blocks можна
вручну повернути менші IOPS/throughput або видалити непотрібний окремий
тестовий volume. Не робити цього між OFF та ON. Зменшення provisioning
також проходить через modification; для повторного тесту після наступної
зміни знову потрібні завершений стан та нові metadata.
