# Bare-metal UDP: 4 та 8 потоків при однаковій сумарній подачі

DUT — c7g.metal у native Linux; генератор — наявний c8gn.4xlarge. Комплект
запускаєте ви. Він використовує вже налаштований SSH від DUT до генератора,
не встановлює пакетів і не змінює EFI. Xen для цього тесту не потрібний.

## Встановлення

На ПК:

```bash
scp -i /home/mykola_kvach/Downloads/mkvach.pem \
  /media/mykola_kvach/data/gicv4/xen/gicv4-native-udp48.tar.gz \
  admin@172.31.17.191:/home/admin/
```

На DUT, під root у bare metal:

```bash
cd /home/admin
tar -xzf gicv4-native-udp48.tar.gz
cd gicv4-native-udp48
cp ../gicv4-netbench-fixed/netbench.conf ./netbench.conf
```

Якщо ваш робочий `netbench.conf` в іншому місці, скопіюйте саме його.
Можна також передати шлях через `--config`. IP, інтерфейси та ключ SSH
беруться з конфігу. Це новий каталог; старі Xen скрипти й contract зберігаються.

## Перший короткий запуск

```bash
python3 run-native.py N01-native-smoke --record \
  --totals 800M --duration 10 --repeats 1
```

Спочатку трафіком визначаються вісім різних DUT RX-черг і фіксуються порти/CPU.
Потім виконуються 4 × 200M і 8 × 100M, кожний тест по 10 секунд.
В обох випадках сума — 800 Mbit/s, або 1,5625 млн datagrams/s при payload 64 bytes.
Discovery/probes і знімки додають час до цих 20 секунд трафіку.

`--record` потрібний лише один раз: він створює `native-udp48-contract.json`.
Файл не перезаписується. Якщо перша сесія записала contract, але згодом
перервалася, наступний запуск виконуйте без `--record`.

## Основна перевірка без ребуту

```bash
python3 run-native.py N01-native-udp48
```

За замовчуванням — три повтори по 30 секунд кожної комбінації:

| Сумарна подача | 4 потоки | 8 потоків | Задані datagrams/s |
| --- | --- | --- | --- |
| 800 Mbit/s | 4 × 200M | 8 × 100M | 1 562 500 |
| 896 Mbit/s | 4 × 224M | 8 × 112M | 1 750 000 |
| 1000 Mbit/s | 4 × 250M | 8 × 125M | 1 953 125 |

`--totals` завжди задає **сумарну подачу**, скрипт ділить її на число потоків.
Усі per-flow rates у таблиці — цілі Mbit/s. Порівнюйте 4 і 8 при однаковій
сумарній подачі. Черговість 4/8 чергується між повторами. Разом 18 trials,
9 хвилин трафіку, 85 секунд пауз; setup/probes додаються окремо.

Для початку лише при 800 Mbit/s:

```bash
python3 run-native.py N01-native-800M --totals 800M
```

Це шість trials, 3 хвилини трафіку плюс 25 секунд пауз і setup/probes.
Для наступної сесії змініть label; UTC/UUID суфікс додається автоматично.

## Прив'язки й перевірки

DUT: IRQ і receiver на CPU0..7; чотирипотоковий тест використовує ті самі
перші чотири потоки, порти, RX-черги та CPU. Решта DUT CPU доступна для ОС
та спостерігача. Генератор: sender CPU8..15 → TXq0..7; його IRQ CPU0..7.
Перевіряються вісім окремих RX-черг; збіг хешів спричиняє підбір іншого
source port під час першого discovery. При replay нові порти не підбираються.

RSS key/table, offloads, MTU, rings/channels і kernel фіксуються у native contract.
RX coalescing задається adaptive off/rx-usecs=0, TX usecs=64; UDP socket 4M;
RPS та irqbalance вимикаються на час тесту. Перед/після trials контролюються
налаштування; на нормальному виході та Ctrl-C відновлюється попередній стан.
Не змінюйте RSS/кількість черг вручну між сесіями з цим contract.

## Результат

Шлях друкується як `Saved:`; за наявного конфігу це зазвичай
`/root/gicv4-netbench-v4-results/N01-...`.

- `native-summary.md` — короткі медіани та всі окремі trials.
- `native-summary.json` — повні рядки, фактичні TX-черги, RX/IRQ audit і кваліфікація.
- `native-plan.json` — запланована черговість і точні rates.
- `udp64-rx-{4,8}/flow-map.json` — записані прив'язки.
- `udp64-rx-{4,8}/run-*/native-case.json` — total/per-flow rate та номер повтору.
- `analysis.json`, `client-*.json`, `server-*.json`, endpoint snapshots — сирі вимірювання.

Медіани використовують лише trials із валідними sender results і фактично
підтвердженими aggregate TX/RX/IRQ controls. Неуспішні trials також видимі.
Зменшення втрат на восьми потоках не гарантується; це результат, який вимірюється.
На bare metal Xen counters позначаються як незастосовні.

Архів після завершення:

```bash
python3 collect_results.py --output-dir /home/admin
```

Збирач використовує `OUTROOT` з цього конфігу й включає всі сесії в ньому,
сирі дані та код поточного комплекту. Він надрукує ім'я архіву для вашого SCP.
Якщо запускали з окремим `--config`, передайте той самий `--config` збирачу.
