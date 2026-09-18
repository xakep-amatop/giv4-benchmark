# Почати тут: один xen.efi, один xen.cfg, спочатку NVMe

Ця інструкція замінює попередню пораду копіювати на EFI всі binaries та profiles. **На ESP потрібні тільки один `xen.efi` і один `xen.cfg` для Xen.** Наявний `Image-dom0` залишається на місці. Архіви, tools, backups, scripts, наступний config і результати зберігаються у звичайній root filesystem, не на ESP.

Основний файл — копія `artifacts/benchmark/xen.efi`: **1 212 464 байти**, DEBUG=n, performance counters увімкнені, HEAD `aec76182a69a2d6661f41d884b22eb5ed1027bfc`. Його не потрібно міняти між OFF і ON. Ядро Linux не перебудовується й не замінюється. Усі наведені серверні команди виконує користувач вручну; агент їх на AWS не запускав.

**Схема запуску: native Debian з мережею → підготовлений Image-dom0 + та сама AMI rootfs під Xen офлайн → повернення в native Debian для scp.** Під Xen немає apt, завантажень, інсталяції tools чи залежності від SSH. Усі server-side підготовчі кроки 1–5 завершити в native Debian до першого Xen boot. Тести виконуються з робочої локальної/серійної консолі; Xen daemons запускаються локально з уже встановлених файлів.

У комплекті:

- [Легенда всіх старих і нових каталогів](FILES.uk.md).
- [Що перенесено в Xen, що було поламано і як читати старі результати](docs/CHANGES-AND-RESULTS.uk.md).
- [Диск EBS: рекомендовані ліміти, створення, підготовка й монтування](docs/EBS-NVME.uk.md).
- [Наступний етап: створення мережевого peer, ENA трафік і методика vLPI](docs/NETWORK-VLPI.uk.md).
- [Докладний NVMe аудит](nvme-retest/historical-nvme-verdict.md), [нові знахідки у старих scripts](aws-scripts-review-20260910/README.uk.md).

## 1. Native Debian: перенести комплект

На локальному комп'ютері архів лежить у `/media/mykola_kvach/data/gicv4/xen/aws-refresh-20260910/`. Копіювання користувачем:

```bash
scp -i /home/mykola_kvach/Downloads/mkvach.pem \
  /media/mykola_kvach/data/gicv4/xen/aws-refresh-20260910/aws-single-efi-20260910-r3.tar.gz \
  /media/mykola_kvach/data/gicv4/xen/aws-refresh-20260910/aws-single-efi-20260910-r3.tar.gz.sha256 \
  admin@172.31.17.191:/home/admin/
```

На AWS, **ще у native Debian з мережею**:

```bash
cd /home/admin
sha256sum -c aws-single-efi-20260910-r3.tar.gz.sha256
tar --no-same-owner -xzf aws-single-efi-20260910-r3.tar.gz -C /home/admin
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
( cd "$BENCH_DIR" && sha256sum -c SHA256SUMS )
```

**Працюємо з `/home/admin`, як у твоїх попередніх тестах.** `sudo -s` дає потрібні root privileges; каталог не визначає права процесу. Комплект лежить у `BENCH_DIR`, результати — у `RESULTS_DIR`, tools — у `AWS_XEN_TOOLS`. Значення вище є прикладом конфігурації: їх можна змінити. Python scripts знаходять свої модулі через `__file__`, тому змінювати їхній код або переходити в каталог комплекту не потрібно. У новому root shell повторити exports; після встановлення tools також source їхнього environment.


r3 містить переносні приклади запуску та перевизначуваний prefix tools. Якщо раніше розпакував комплект у `/root/single-efi`, тепер можна розпакувати r3 у `/home/admin`, а власні settings/metadata скопіювати вручну до нового `BENCH_DIR`. Власні `nvme-settings.sh`/`ebs-metadata.json` не входять до archive і не перезаписуються. Xen EFI та tools binaries у r2 ті самі.

## 2. Native Debian: встановити tools і перевірити залежності

Усе в цьому розділі виконується **в native Debian**, до Xen. Залежності встановлюються у спільну AMI rootfs; жоден новий kernel package не потрібний.

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
apt-get update
apt-get install --no-upgrade \
  python3 fio nvme-cli util-linux e2fsprogs procps kmod coreutils \
  iproute2 ethtool nano libc6 libfdt1 libuuid1 libyajl2 zlib1g
(
  set -e
  mkdir -p "$AWS_XEN_TOOLS"
  tar -xzf "$BENCH_DIR/matching-tools.tar.gz" --strip-components=2 -C "$AWS_XEN_TOOLS"
  ( cd "$AWS_XEN_TOOLS" && sha256sum -c SHA256SUMS )
)
source "$AWS_XEN_TOOLS/environment.sh"
mkdir -p "$RESULTS_DIR/native-preparation"
bash "$BENCH_DIR/boot/check-native-tools.sh" \
  > "$RESULTS_DIR/native-preparation/userspace.txt" 2>&1
cat "$RESULTS_DIR/native-preparation/userspace.txt"
```

Продовжувати лише після `USERSPACE CHECKS PASS` і нульового exit status checker. Він перевіряє commands та `ldd` усіх п'яти tools: xl, xenstored, xenperf, xenstore-read, xen-init-dom0. У нових binaries є вимога GLIBC ≥ 2.38. Якщо бракує library/symbol, вирішити це **тут, до reboot**; не переходити в Xen із missing dependencies. `fio` має бути Flexible I/O Tester (`fio-3.x`). Поточний AMI toolstack заздалегідь не припускається.

Для нового розташування tools вибрати окремий порожній каталог. Якщо цей overlay уже встановлено з r1/r2, наведене розпакування оновить документацію, environment, startup helper і checksums; binaries мають той самий вміст. Продовжувати лише після успішної перевірки manifest. Актуальні helpers лежать у `$BENCH_DIR/boot/`. Налаштовуваний prefix перевірено для основного Dom0 NVMe/ENA сценарію; окремі PV DomU templates мають додаткові обмеження шляхів, описані в [TOOLS-GUIDE](boot/TOOLS-GUIDE.uk.md).

**Окремо перевірити саме Image-dom0.** Native `uname -r` не доводить, що цей самий release завантажиться під Xen. Checker читає banner та embedded config існуючого образу, перевіряє потрібні Xen interfaces і для `=m` читає module dependencies **для release образу**, не завантажуючи modules:

```bash
python3 "$BENCH_DIR/boot/check-dom0-kernel.py" --image /boot/efi/EFI/xen/Image-dom0 \
  > "$RESULTS_DIR/native-preparation/dom0-kernel.json"
cat "$RESULTS_DIR/native-preparation/dom0-kernel.json"
sha256sum /boot/efi/EFI/xen/Image-dom0 \
  > "$RESULTS_DIR/native-preparation/Image-dom0.sha256"
```

Потрібний результат `CONFIG_AND_MODULE_INDEX_CHECKS_PASS`. Це preflight config/module availability, не гарантія фізичного boot чи module ABI. Якщо Image не містить embedded config, checker відмовиться вгадувати: додати `--config /path/to/verified-Image-dom0.config`; якщо немає однозначного banner — ще й `--release EXACT_IMAGE_RELEASE`. Підставляти лише перевірені дані цього Image. Конфіг native kernel придатний тільки якщо це справді той самий образ.

Потрібні `CONFIG_XEN=y`, `XEN_DOM0=y`, `XEN_COMPAT_XENFS=y`, `XEN_SYS_HYPERVISOR=y`; XENFS, PRIVCMD, DEV_EVTCHN, GNTDEV — `y` або `m`. Для `m` потрібні вже встановлені matching `/lib/modules/<Image-dom0-release>/` і залежності. Для built-in `y` `.ko` не потрібні. Якщо підтримки немає в самому Image, встановлення userspace tools її не додасть; зберегти report і розібрати його до offline boot. Linux автоматично не замінюється.

Заздалегідь перевірити робочий доступ до консолі й local login із правами sudo: SSH key сам по собі не є паролем для console login. Якщо AMI account не має придатного local password, у native Debian можна вручну задати його чинному користувачу, наприклад `passwd admin`; нові users або пароль агент не створює. Тримати цю документацію відкритою на локальному комп'ютері.

## 3. Native Debian: підключити й підготувати новий EBS

Рекомендація: **новий додатковий gp3, 160 GiB, 80 000 IOPS, 500 MiB/s**, без зміни provisioning усередині OFF/ON серії. Ти підключиш його динамічно **зараз, у native Debian**, до Xen; **два наявні NVMe не використовуються як targets**. Докладні console/attach/format/mount кроки, перевірка появи нового namespace за volume ID та дешевша альтернатива — у [EBS-NVME](docs/EBS-NVME.uk.md). Attach і підготовку завершити до основної серії, потім залишити той самий volume підключеним на всі boots. Під Xen диск уже має бути attached. Hotplug під Xen у цій основній серії не потрібний і не перевіряється.

Результат підготовки: mounted filesystem тестового volume, один повністю записаний 4 GiB файл `/mnt/ebs-test/nvme-read.bin`, marker поруч, відомий EBS `vol-...` і filesystem UUID. Після reboot монтувати існуючу filesystem за UUID; повторно не форматувати й не переписувати файл. У старих архівах читався більший raw range: нова 4 GiB file серія є новим контрольованим експериментом, а не побайтовим відтворенням старого workload.

У `$BENCH_DIR` створити власний `nvme-settings.sh` цим блоком. Потім відредагувати файл, замінивши всі placeholders фактичними serial та UUID:

```bash
cat > "$BENCH_DIR/nvme-settings.sh" <<'NVME_SETTINGS'
NVME_TARGET=/mnt/ebs-test/nvme-read.bin
NVME_SERIAL=vol-REPLACE_WITH_ACTUAL_VOLUME_ID
NVME_FS_UUID=REPLACE_WITH_FILESYSTEM_UUID
NVME_CPU=1
OBSERVER_CPU=0
HOG_CPU=2
NVME_SETTINGS
nano "$BENCH_DIR/nvme-settings.sh"
```

Поруч зберегти заповнений `ebs-metadata.json` за прикладом у EBS інструкції. Його volume ID має збігатися з фактичним serial. Metadata object залишається незмінним протягом paired series; нові observations записувати окремо. Якщо provisioning ще невідомий, runner дозволяє пропустити `--ebs-metadata`, але строгий висновок про performance тоді обмежений.


До виходу з native Debian мають бути готові сам dataset із marker, `nvme-settings.sh`, фактичний `ebs-metadata.json` та відомий UUID. Під Xen не доведеться створювати volume чи встановлювати fio/nvme-cli.

## 4. Native Debian: встановити єдиний Xen

Зберегти старі два файли **на rootfs**. Перевірити, що `findmnt` справді показує ESP для `/boot/efi`; якщо шлях інший, змінити `ESP` і `--esp-root` у командах генератора.

```bash
cd /home/admin
ESP=/boot/efi/EFI/xen
findmnt /boot/efi
df -h /boot/efi "$RESULTS_DIR"
ls -l "$ESP/xen.efi" "$ESP/xen.cfg" "$ESP/Image-dom0"
xen_backup=$(mktemp -d "$RESULTS_DIR/xen-before-refresh.XXXXXX")
cp "$ESP/xen.efi" "$ESP/xen.cfg" "$xen_backup/"
sha256sum "$ESP/Image-dom0" > "$xen_backup/Image-dom0.sha256"
echo "$xen_backup"
```

Backup на rootfs не займає ESP. Звичайний UEFI Shell зазвичай не читає ext4: для повернення файла з такої копії потрібен наявний native AMI/rescue boot. Цей комплект не змінює firmware boot entries чи recovery route.

Єдиний `xen.efi` замінюється один раз. Резервної `.bak` або другого EFI image на ESP не створювати. Перевірка після копіювання обов'язкова:

```bash
cp "$BENCH_DIR/efi/xen.efi" "$ESP/xen.efi"
sync
cmp "$BENCH_DIR/efi/xen.efi" "$ESP/xen.efi"
```

Діагностичний і release binaries для цієї серії не потрібні. Бібліотеки Xen tools також не належать на ESP.

## 5. Native Debian: підготувати єдиний xen.cfg

`configure-next.py` читає чинний конфіг, змінює лише `options=` активної секції й записує **один staging файл `next-xen.cfg` на rootfs**. Повний `kernel=` рядок, `root=PARTUUID`, `Image-dom0`, optional ramdisk і решта секцій залишаються без змін. Генератор не встановлює config і не робить reboot.

Перед першим boot вибрати `smoke`:

```bash
cd /home/admin
python3 "$BENCH_DIR/configure-next.py" smoke \
  --current /boot/efi/EFI/xen/xen.cfg --output "$BENCH_DIR/next-xen.cfg"
diff -u /boot/efi/EFI/xen/xen.cfg "$BENCH_DIR/next-xen.cfg"
cp "$BENCH_DIR/next-xen.cfg" /boot/efi/EFI/xen/xen.cfg
sync
cmp "$BENCH_DIR/next-xen.cfg" /boot/efi/EFI/xen/xen.cfg
```

`diff` із відмінностями повертає 1 — це звичайний результат перегляду. Після перевірки користувач копіює файл. Для наступного boot повторюється цей самий блок, замінивши тільки назву profile, наприклад `smoke` → `nvme-off`.

Лише після завершення native preparation вище переходити до Xen. У UEFI Shell кожного разу **та сама команда**; `fsN:` вибрати за фактичним ESP після `map -r`:

```text
fsN:
cd \EFI\xen
xen.efi -cfg=xen.cfg
```

Редагування `xen.cfg` не змінює поточний Xen. Активний режим перевіряється через `xl info`; config на диску може вже описувати наступне завантаження.

## 6. Xen офлайн, boot 0: перевірка запуску

Profile `smoke` зберігає знайому топологію: RTDS, 1 pCPU, 2 Dom0 vCPU, direct OFF; verbose Xen logging. Це не performance run. Після завантаження має працювати встановлений Linux і бути доступними NVMe/root. Видимість ENA записати в logs; для offline NVMe ні SSH, ні Internet не потрібні.

Увійти через заздалегідь перевірену консоль; rootfs і всі встановлені tools уже ті самі. **Тут нічого не встановлюємо.** Виконати локальну startup/readiness перевірку:

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
source "$AWS_XEN_TOOLS/environment.sh"
bash "$BENCH_DIR/boot/start-dom0-tools.sh"
cat /sys/hypervisor/type
cat /proc/xen/capabilities
timeout 15 xl info
timeout 15 xl vcpu-list 0
timeout 15 xl dmesg
uname -a
lsblk
ip -br link
```

`start-dom0-tools.sh` перевіряє відповідь XenStore з timeout, за відсутності daemon запускає matching xenstored та ініціалізує Dom0, потім перевіряє `xl` і `xenperf`. Чужий або непрацюючий існуючий daemon автоматично не замінюється. Для цього сценарію не потрібні netback, blkback, xenconsoled чи DomU. Script використовує встановлені Linux drivers/modules; kernel не змінює.

Очікуємо `xen`, `control_d`, потрібний changeset та Linux із робочим root. Якщо startup не пройшов, зберегти помилку на rootfs та звірити [TOOLS-GUIDE](boot/TOOLS-GUIDE.uk.md). Пакети/відсутні modules виправляти після повернення у native Debian, не намагатися завантажувати їх під Xen. Не запускати другий xenstored поверх наявного; відповідна інструкція й startup script перевіряють це. Інсталяцію tools повторювати на кожному boot не потрібно; `source .../environment.sh` потрібен у кожному новому root shell. Startup/readiness script викликати після кожного нового Xen boot; встановлені на rootfs files зберігаються, а daemon після reboot треба знову перевірити/запустити.

Зберегти boot 0 logs на rootfs, а потім підготувати `nvme-off`. Ідентичний benchmark binary використовуємо й далі, але normal profiles вимикають verbose/synchronous Xen logging:

```bash
mkdir -p "$RESULTS_DIR/boot0"
xl info > "$RESULTS_DIR/boot0/xl-info.txt"
xl dmesg > "$RESULTS_DIR/boot0/xen-boot.txt"
uname -a > "$RESULTS_DIR/boot0/uname.txt"
```

## 7. Точна черга основних завантажень

| Boot | Profile для configure-next.py | MODE | BLOCK | Що запускати |
|---|---|---|---|---|
| 0 | `smoke` | — | — | Тільки boot/пристрої/tools, без fio |
| 1 | `nvme-off` | `off` | `B01` | Короткий smoke → normal → stress |
| 2 | `nvme-on` | `on` | `B01` | Те саме, той самий dataset/settings |
| 3 | `nvme-on` | `on` | `B02` | **Нове повне завантаження**, той самий набір |
| 4 | `nvme-off` | `off` | `B02` | Той самий набір, завершення першого ABBA |

Normal profiles: Credit2, 16 pCPU, 8 Dom0 vCPU, 64 GiB Dom0, `vwfi=trap`, explicit `sched_ratelimit_us=1000`. OFF/ON відрізняються лише `gicv4_direct_lpi=0/1`. 16 pCPU стосуються AWS; обмеження локальної роботи на твоєму комп'ютері ≤12 логічних CPU зберігалося.

Кожен boot має власний Linux boot ID. Повторити ON без reboot — це ще один repeat того самого boot, а не boot 3. Перша ABBA серія — початковий контроль; для висновку про малий ефект може знадобитися додаткове BAAB: ON B03, OFF B03, OFF B04, ON B04. Результати не відбираються за тим, де виграш більший.

## 8. Xen офлайн, boots 1–4: спільна підготовка

Через робочу консоль почати новий root shell у `/home/admin`, активувати tools, монтувати підготовлений test volume за UUID. `mount -o ro` придатний після одноразового запису файла; якщо volume уже mounted, перевірити його source замість повторного mount:

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
source "$AWS_XEN_TOOLS/environment.sh"
source "$BENCH_DIR/nvme-settings.sh"
bash "$BENCH_DIR/boot/start-dom0-tools.sh"
findmnt /mnt/ebs-test
# Якщо ще не mounted:
mount -o ro UUID="$NVME_FS_UUID" /mnt/ebs-test
```

Вибрати MODE/BLOCK за таблицею. Нижче приклад **boot 1**:

```bash
MODE=off
BLOCK=B01
BOOT_ID=$(cat /proc/sys/kernel/random/boot_id)
OUT=/dev/shm/aws-tests/$BLOCK-$MODE-$BOOT_ID
mkdir -p "$OUT/boot"
xl info | tee "$OUT/boot/xl-info.txt"
xl vcpu-list | tee "$OUT/boot/vcpu-before.txt"
xl cpupool-list -c | tee "$OUT/boot/cpupools.txt"
cat /sys/devices/system/cpu/online
cat /proc/cmdline > "$OUT/boot/linux-cmdline.txt"
uname -a > "$OUT/boot/uname.txt"
xl dmesg > "$OUT/boot/xen-boot.txt"
sha256sum /boot/efi/EFI/xen/xen.efi /boot/efi/EFI/xen/Image-dom0 > "$OUT/boot/boot-images.sha256"
```

Очікуємо 16 pCPU в `xl info`, вісім online Dom0 vCPU, Linux online `0-7`, Credit2, потрібний direct flag і `vwfi=trap`. Тільки для такого layout закріпити vCPU 0–7 за pCPU 0–7; інші домени не мають ділити ці pCPU:

```bash
(
  set -e
  test "$(cat /sys/devices/system/cpu/online)" = 0-7
  for vcpu in 0 1 2 3 4 5 6 7; do
    xl vcpu-pin 0 "$vcpu" "$vcpu"
  done
)
xl vcpu-list | tee "$OUT/boot/vcpu-pinned.txt"
python3 "$BENCH_DIR/nvme-retest/nvme-preflight.py" \
  --target "$NVME_TARGET" --expected-serial "$NVME_SERIAL" \
  --nvme-cli --out "$OUT/preflight"
```

Якщо pin command/preflight неуспішний, не переходити до fio. Перевірити actual namespace/BDF, queue `cpu_list`, `nr_tags`, `sqsize`, `nvme.io_queue_depth` і effective IRQ affinity у preflight report. CPU1 у прикладі обрано тільки якщо фактична NVMe data queue доставляє interrupts на vCPU1. При іншому layout обрати узгоджений workload/IRQ CPU і зафіксувати **однаково** для всіх boots. `OBSERVER_CPU`, `NVME_CPU`, `HOG_CPU` мають бути різними.

Не додавати `nvme.io_queue_depth=2` до Linux для normal suite. Linux command line тут зберігається; якщо такий parameter вже є в поточному boot, спочатку класифікувати серію як queue-limited historical control, а не мовчки змішувати з normal.

У цьому shell визначити функцію для однакових аргументів:

```bash
nvme_run() {
  python3 "$BENCH_DIR/nvme-retest/run-nvme.py" \
    --target "$NVME_TARGET" --expected-serial "$NVME_SERIAL" \
    --mode "$MODE" --block-id "$BLOCK" \
    --cpus "$NVME_CPU" --irq-cpus "$NVME_CPU" --observer-cpus "$OBSERVER_CPU" \
    --output-parent "$OUT" --ebs-metadata "$BENCH_DIR/ebs-metadata.json" "$@"
}
```

## 9. Xen офлайн: запуски у межах цього boot

**A. Коротка перевірка.** 4K QD1, 1 repeat, 5 s warmup + 30 s measured; не включати її у main performance aggregate:

```bash
nvme_run --scenario normal --label smoke \
  --case 4k:1:1 --repeats 1 --warmup 5 --runtime 30
```

Має бути `complete.json`, реальні reads і target data IRQ progress, правильні IRQ CPUs. Переглянути Xen/kernel logs щодо ITS/VPENDBASER/NVMe errors. Після failed smoke спочатку розібрати причину; failure evidence не видаляти й не ігнорувати.

**B. Основний normal test.** Без CPU hog; 4K QD1/QD4/QD16, 3 repeats кожного, окремі 15 s warmup + 180 s вимірювання. Близько 29 хв 15 с workload плюс metadata overhead:

```bash
nvme_run --scenario normal --label normal
```

**C. Окремий scheduler stress.** Fio/IRQ і hog працюють на різних Linux vCPU, які Xen закріплює за одним pCPU; observer залишається на окремому. Спершу нормальний тест, потім stress, однаково на всіх чотирьох boots. Підоболонка відновлює нормальне pinning helper vCPU після завершення або звичайного переривання:

```bash
(
  set -e
  trap 'xl vcpu-pin 0 "$HOG_CPU" "$HOG_CPU"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM HUP
  xl vcpu-pin 0 "$HOG_CPU" "$NVME_CPU"
  xl vcpu-list > "$OUT/boot/vcpu-stress.txt"
  nvme_run --scenario stress --label stress \
    --hog-cpus "$HOG_CPU" --case 4k:1:1
)
xl vcpu-list | tee "$OUT/boot/vcpu-restored.txt"
```

Stress: близько 9 хв 45 с workload. У межах одного boot коротка перевірка + normal + stress займають приблизно 40 хв плюс overhead. Якщо вирішиш відкласти stress, пропустити його однаково на **всіх** плечах main series і зробити окремою серією пізніше. Нічого з цього не є raw disk write.

`complete.json` засвідчує успішні workloads та автоматичні controls, а не вже доведений gain. Потрібна перевірка active boot, pinning, EBS limits та відсутності стороннього I/O. Rootfs/kernel hash і volume provisioning у парі мають бути однаковими.

## 10. Зберегти RAM results; scp після повернення в Debian

`/dev/shm` зникне при перезавантаженні. Спочатку перенести завершені й невдалі results на постійний rootfs, перевірити manifests і зробити archive; це виконується **після** workload:

```bash
SAVED="$RESULTS_DIR/$BLOCK-$MODE-$BOOT_ID"
(
  set -e
  test ! -e "$SAVED"
  mkdir -p "$SAVED"
  cp -a "$OUT/." "$SAVED/"
  while IFS= read -r -d '' manifest; do
    ( cd "$(dirname "$manifest")" && sha256sum -c SHA256SUMS )
  done < <(find "$SAVED" -name SHA256SUMS -print0)
  tar -C "$RESULTS_DIR" -czf "$SAVED.tar.gz" "$BLOCK-$MODE-$BOOT_ID"
  ( cd "$RESULTS_DIR"
    sha256sum "$BLOCK-$MODE-$BOOT_ID.tar.gz" > "$BLOCK-$MODE-$BOOT_ID.tar.gz.sha256"
  )
)
```

Переглянути всі результати checksum: після failure не переходити до reboot і не вважати backup перевіреним. Каталог `$SAVED` має бути новим; якщо він уже існує, перевірити попереднє збереження. Не копіювати results на EFI.

Лише тепер підготувати next profile за таблицею через `configure-next.py`, переглянути diff, скопіювати **один** next config у **той самий** ESP `xen.cfg`, зробити `sync/cmp` і перезавантажити сервер звичним робочим способом. Для boot 3 потрібен reboot навіть без зміни cfg.

**Scp під Xen не виконується.** Після завершення серії або потрібного diagnostic boot повернутися у native Debian з мережею. Результати лишилися в тій самій AMI rootfs. Відкрити root shell, вибрати фактичний збережений archive і перенести його в home admin:

```bash
sudo -s
cd /home/admin
export BENCH_DIR=/home/admin/single-efi
export RESULTS_DIR=/home/admin/aws-test-results
export AWS_XEN_TOOLS=/opt/xen-aws-refresh-20260910
ls -lh "$RESULTS_DIR"/*.tar.gz
SAVED="$RESULTS_DIR/REPLACE_WITH_BLOCK_MODE_BOOTID"
RESULT_NAME=$(basename "$SAVED")
```

Перевірити правильний `$SAVED`, потім скопіювати archive та checksum:

```bash
cp "$SAVED.tar.gz" "$SAVED.tar.gz.sha256" /home/admin/
chown admin:admin "/home/admin/$RESULT_NAME.tar.gz" \
  "/home/admin/$RESULT_NAME.tar.gz.sha256"
```

Потім на локальному комп'ютері підставити фактичне ім'я результату в обох командах:

```bash
scp -i /home/mykola_kvach/Downloads/mkvach.pem \
  admin@172.31.17.191:/home/admin/REPLACE_WITH_RESULT_ARCHIVE.tar.gz \
  admin@172.31.17.191:/home/admin/REPLACE_WITH_RESULT_ARCHIVE.tar.gz.sha256 \
  /home/mykola_kvach/Downloads/
cd /home/mykola_kvach/Downloads
sha256sum -c REPLACE_WITH_RESULT_ARCHIVE.tar.gz.sha256
```

## 11. Як звести й оцінити результат

Після чотирьох boots передати `summarize-runs.py` конкретні каталоги **normal** runs, окремо — **stress**. Не включати smoke. Paths наведені як шаблон фактичних каталогів:

```bash
cd /home/admin
python3 "$BENCH_DIR/nvme-retest/summarize-runs.py" \
  "$RESULTS_DIR/B01-off-BOOTID/B01-off-normal-SUFFIX" \
  "$RESULTS_DIR/B01-on-BOOTID/B01-on-normal-SUFFIX" \
  "$RESULTS_DIR/B02-on-BOOTID/B02-on-normal-SUFFIX" \
  "$RESULTS_DIR/B02-off-BOOTID/B02-off-normal-SUFFIX" \
  --output "$RESULTS_DIR/normal-summary"
```

Вихід — `per-repeat.csv` і `per-boot-medians.json`. Перевіряти IOPS, slat/clat/lat, p50/p99, total IO, queue depth distribution, actual IRQ CPUs і counters. p99.99 із малою кількістю IO — сигнал для довшої діагностики. Глобальні Xen traps не є точним per-NVMe counter; різниця traps−doorbells теж містить інші пристрої.

Можливі коректні висновки: direct delivery працює; throughput/latency покращилися у певному matched case; виграш не виявлено в межах розкиду; EBS cap обмежив case; stress поводиться інакше за normal. Не оголошувати успіх тільки за зникненням traps і не приховувати negative repeats. SMP switch впливає також на vSGI, тому ізоляція лише vLPI потребує додаткових controls.

## 12. Що робити після основної NVMe серії

| Питання | Профілі | Workload/умови |
|---|---|---|
| Чи вирішальний guest idle/WFI? | `nvme-native-off/on` | Окрема paired/ABBA серія QD1, `--scenario native-wfi`, без hog; fixed dedicated pinning |
| Як поводиться початковий RTDS 2:1? | `historic-rtds-off/on` | Окремий historical run, два vCPU/один pCPU; записати actual per-vCPU RTDS budgets; observer теж конкурує |
| Чи працює corrected CPU32+ path? | `all64-off/on` | Спершу hardware boot checks/logs, потім контрольований I/O; не змішувати з 16-CPU main |
| Чи видно vLPI gain на ENA? | `ena1-off/on`, потім SMP `nvme-off/on` | Другий EC2, primary one-vCPU ENA control; окремі rate/CPU/latency вимірювання за [network guide](docs/NETWORK-VLPI.uk.md) |

Для кожного profile використовується той самий `xen.efi` і замінюється тільки `xen.cfg`. Для native profiles runner має отримати `--scenario native-wfi`; для original RTDS/Historical потрібні аргументи з [NVMe methodology](nvme-retest/README.uk.md), бо vCPU0/1 вже не є layout 0–7 і окремого observer немає.

До створення network peer не потрібно повертатися, щоб завершити NVMe. Мережеві scripts уже лежать у `benchmarks/`; вони запускають трафік тільки після явного ручного виклику користувачем.

Якщо під Xen немає взагалі IP connectivity/ENA traffic, мережевий performance етап починається лише після окремої функціональної перевірки NIC/route. Offline NVMe від цього не залежить. Якщо немає тільки Internet, але private peer доступний, завчасно встановлені мережеві tools можуть працювати без Internet.
