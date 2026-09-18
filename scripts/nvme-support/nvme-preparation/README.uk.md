# Пропущений явний крок: створення файла та вибір запусків

У покроковій інструкції r3 створення dataset було винесено до окремого
EBS документа. Сам `run-nvme.py` файл не створює: він лише читає готовий
dataset. Помилка No such file or directory виникла до запуску fio.

Для поточного диска volume `vol-0ecf37c8b59a83bcf`, filesystem UUID
`1acc0ab1-b676-4e3c-a4e9-9a0d6d6b42d1`, відкрити
[paste-prepare-file.sh](paste-prepare-file.sh) і вставити весь вміст у
root shell на сервері. Це конкретний блок під уже відомий тестовий volume.
BENCH_DIR можна перевизначити; типовий `/home/admin/single-efi`.

Блок перевіряє UUID саме mountpoint і serial backing NVMe, відсутність
файла та marker, лише потім перемонтовує цей volume rw. Наявний скрипт
повністю записує новий 4 GiB файл, виконує fsync і створює marker.
Volume повертається в ro; перевірка файла має завершитися `ready: true`
та `DATASET READY`. При failure зберегти помилку і partial file; не
видаляти їх і не створювати marker вручну. Повторне форматування не потрібне.

Це можна виконати зараз під Xen із уже підготовлених scripts: пакетів,
мережі чи іншого Linux не потрібно. Це одноразовий запис перед серією,
не performance run. Після підготовки почати основну ABBA серію з нового
boot `nvme-off`, щоб initialization не потрапила у перший вимірюваний boot.
Для наступних boots цей самий файл і marker зберігаються; повторюється
лише монтування filesystem за UUID та звичайна перевірка готовності.

## A, B та C

На кожному з чотирьох основних boots виконати послідовно:

| Крок | scenario | label | Призначення |
|---|---|---|---|
| A | normal | smoke | Короткий 4K QD1, 5 s warmup + 30 s test; перевірка готовності, не main aggregate |
| B | normal | normal | Основні 4K QD1/QD4/QD16, 3 repeats, 15 s warmup + 180 s test |
| C | stress | stress | Окремий QD1 stress, із helper vCPU та контрольованим pinning |

Якщо A не пройшов, B і C не запускати. C виконується повним блоком
зі зміною pinning HOG_CPU та його відновленням із головної інструкції,
а не лише `--scenario stress --label stress`: ці два аргументи самі
не створюють потрібну конкуренцію за pCPU.

На окремому початковому boot profile `smoke` перевіряються лише boot/tools;
він не є boot 1 і не використовує main 16-pCPU/8-vCPU layout.

## Назви й унікальні каталоги

`--label` описує тип запуску. Використовувати ті самі `smoke`, `normal`,
`stress` в OFF та ON; не додавати mode або boot номер у label.
Runner автоматично створює новий каталог через tempfile.mkdtemp:
`BLOCK-MODE-LABEL-RANDOM_SUFFIX`, та окремо зберігає boot ID у run.json.

| Основний boot | xen.cfg default | MODE | BLOCK |
|---|---|---|---|
| 1 | nvme-off | off | B01 |
| 2 | nvme-on | on | B01 |
| 3 | nvme-on | on | B02 |
| 4 | nvme-off | off | B02 |

B01/B02 — номери OFF/ON пар, не номери boots. На кожному новому boot
в root shell задати MODE/BLOCK із таблиці й заново обчислити:

```bash
MODE=off
BLOCK=B01
BOOT_ID=$(cat /proc/sys/kernel/random/boot_id)
OUT="/dev/shm/aws-tests/$BLOCK-$MODE-$BOOT_ID"
mkdir -p "$OUT/boot"
```

Перші два рядки наведені для boot 1. Функція `nvme_run` використовує
поточні MODE, BLOCK і OUT. Зміна `default` у cfg не встановлює ці shell
змінні. Приклад структури (RANDOM — автоматичний суфікс):

```text
/dev/shm/aws-tests/B01-off-BOOT_UUID/B01-off-stress-RANDOM/
/dev/shm/aws-tests/B01-on-OTHER_BOOT_UUID/B01-on-stress-RANDOM/
```

Results із tmpfs перенести на постійний rootfs до кожного reboot за
основною інструкцією. Унікальні імена не роблять tmpfs постійним сховищем.

## Межі локальної перевірки

Перевірено синтаксис Bash блока та його guards за кодом наявних preflight
і prepare-read-file. Пристрої, remount, записи 4 GiB і fio локально не
виконувалися. AWS команди виконує користувач вручну. Це доповнення не
змінює вже переданий архів r3.
