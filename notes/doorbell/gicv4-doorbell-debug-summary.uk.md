# GICv4/GICv4.1 doorbell debug notes

Цей документ зводить в одне місце що саме було зібрано, чому doorbells спочатку
не приходили, чому потім був one-shot/re-arm failure, чим GICv4.0 і GICv4.1
відрізняються, і які фікси реально змінили поведінку.

Контекст робочої гілки:

- базовий GICv4 код був зібраний з патчів, які були відправлені на review в
  Xen mailing list;
- GICv4.1 частина була взята з WIP гілки і адаптована поверх цієї бази;
- через це частина базового GICv4 flow і GICv4.1-specific flow спочатку не
  стикувались повністю;
- для звірки також дивився `gen5-gicv4-3`, бо там були релевантні WIP/debug
  зміни навколо GICv4.1/vSGI.

Опори на специфікацію
---------------------

Нижче я посилаюсь на IHI0069H.b GIC Architecture Specification без вигаданих
номерів секцій. Конкретні архітектурні точки, на які спиралась діагностика:

- ITS commands `VMAPP`, `VMOVP`, `VMAPTI`, `VMAPI`, `VMOVI`, `VINVALL` і
  `VSYNC`;
- redistributor registers `GICR_VPENDBASER`, `GICR_INVALLR`, `GICR_SYNCR`;
- `GICR_VPENDBASER.Valid`, `GICR_VPENDBASER.Doorbell`,
  `GICR_VPENDBASER.PendingLast`;
- per-event `Dbell_pINTID` і per-vPE `Default_Doorbell_pINTID`;
- reserved/no-doorbell value `1023` для doorbell pINTID;
- `GITS_TYPER.nID`, який у GICv4.1 показує, чи підтримуються individual
  doorbells;
- вимога серіалізації virtual ITS effects через `VSYNC` і redistributor
  invalidation через wait на `GICR_SYNCR.Busy`.

Важливий висновок зі спеки: у GICv4.1 default doorbell - це не той самий
механізм, що GICv4.0 individual doorbell. Default doorbell arm-иться через
`GICR_VPENDBASER.Doorbell` при переході `Valid` 1->0, а individual doorbell
задається per-event через `Dbell_pINTID` у virtual ITS mapping.

Основний висновок
-----------------

Було не одне місце, а кілька різних проблем на різних рівнях.

1. У базових GICv4 патчах Xen робив vPE non-resident з `need_db=false`, тобто
   doorbell для blocked vCPU взагалі не запитувався.

2. Після того як `need_db` почав передаватися для реально blocked vCPU, стало
   видно GICv4.1-specific проблему з `GICR_VPENDBASER.PendingLast`: Xen сам
   створював software state "ніби pending interrupt вже є", через що WFI часто
   не доходив до нормального blocked state і doorbell знову не arm-ився.

3. Після отримання першого doorbell LPI Xen маскував host doorbell LPI. Для
   one-shot моделі це нормально, але тоді перед наступним блокуванням треба
   обов'язково re-arm/unmask цей LPI. Цього для GICv4.1 path не вистачало, що
   давало поведінку "отримую тільки один doorbell".

4. Guest-issued `INVALL` раніше оновлював Xen-side cached state, але не
   інвалідив hardware vPE/vLPI state для GICv4. Це могло залишати stale state
   у GIC/ITS і ламати подальшу поведінку. Для GICv4.0 потрібен VINVALL path, для
   GICv4.1 - `GICR_INVALLR`.

5. У GICv4.1 є два doorbell mechanisms: default doorbell і individual doorbell.
   Вони не мають бездумно змішуватись. Individual doorbells у GICv4.1 optional і
   залежать від `GITS_TYPER.nID`.

Що звідки взялося
-----------------

### Mailing-list GICv4 base

Базова серія GICv4 з review дала основний механізм:

- ITS VM/VPE allocation;
- VPE scheduling;
- vPE proxy support;
- basic doorbell handling;
- direct vLPI mapping через `VMAPTI`/`VMOVI`;
- low-level helpers типу `its_send_cmd_vinvall()`.

Але в цій базі був важливий gap для blocked vCPU doorbells:

```c
vgic_v4_put(v, false);
```

Тобто під час `gicv3_save_state()` Xen завжди робив vPE non-resident без
doorbell request.

Це нормально для preemptive context switch runnable vCPU: scheduler і так знає,
що vCPU треба буде запустити знову. Але це неправильно для vCPU, який реально
blocked на WFI/SCHEDOP_block/PSCI-style wait. Для такого vCPU doorbell є wakeup
signal.

### GICv4.1 WIP changes

GICv4.1 WIP код додав інший runtime model:

- `VMAPP`/`VMOVP` з default doorbell pINTID;
- `GICR_VPENDBASER` GICv4.1 format;
- `VPENDBASER.DB` як request default doorbell при deschedule;
- DirectLPI/redistributor invalidation helpers;
- RVPEID/VPEID model.

Але при накладанні поверх GICv4 base залишились місця, де старі припущення ще
впливали на GICv4.1:

- `PendingLast` трактувався не як hardware-reported state, а місцями форсився
  самим Xen;
- doorbell LPI міг бути masked після першого trap, але не re-enabled перед
  наступним `VPENDBASER.DB`;
- per-event doorbell fields у `VMAPTI`/`VMOVI` могли залишатись активними в
  default-doorbell path;
- не було повної перевірки `GITS_TYPER.nID` для GICv4.1 individual doorbells.

### gen5-gicv4-3

`gen5-gicv4-3` був корисний для звірки, бо там були релевантні WIP/debug
фрагменти. Концептуально там GICv4.1 doorbell LPI після trap не маскувався:

```c
if ( !gic_has_v4_1_extension() )
    its_vpe_mask_db(...);
```

Тобто для GICv4.1 ця гілка ближча до моделі "doorbell LPI завжди enabled, а
generation контролюється `VPENDBASER.DB`". Це валідний інваріант, якщо він
послідовно збережений.

Поточна гілка пішла іншим шляхом: doorbell LPI після trap може маскуватися як
one-shot notification. Це теж валідно, але тоді треба re-arm:

```c
if ( need_db )
    its_vpe_unmask_db(vpe);

its_make_vpe_4_1_non_resident(vpe, cpu, need_db);
```

Тобто проблема була не в тому, що `gen5-gicv4-3` обов'язково неправильна. Там
був інший інваріант. Проблема поточної гілки була в тому, що handler поводився
як one-shot, а put/deschedule path не re-arm-ив.

Чому без doorbells щось взагалі працювало
-----------------------------------------

Doorbell не потрібен для доставки vLPI у guest, якщо vPE resident і vCPU зараз
виконується.

Resident case:

```text
device MSI/event
 -> ITS resolves vLPI
 -> vPE resident
 -> interrupt can be delivered directly to guest
```

Doorbell потрібен тільки для non-resident vPE:

```text
device MSI/event
 -> vLPI becomes pending in virtual pending table
 -> target vPE is non-resident
 -> Xen needs a physical signal to wake target vCPU
 -> physical doorbell LPI
```

Тому без doorbells система могла частково працювати, якщо:

- interrupt приходив поки vCPU resident/running;
- scheduler tick або інша активність швидко повертала vCPU на CPU;
- інший interrupt/event будив Xen і Xen потім бачив pending virtual state;
- тест не створював саме blocked non-resident vPE case.

Але це не гарантує правильний blocked-vCPU wakeup. Для vCPU, який реально
заснув на WFI і чекає interrupt, doorbell є потрібним механізмом.

WFI/block path vs need_db
------------------------

Це два різні рівні.

`vcpu_block_unless_event_pending()` відповідає тільки на питання:

```text
чи vCPU має реально заснути після WFI
```

Спрощено:

```c
vcpu_block();
if ( local_events_need_delivery_nomask() )
    vcpu_unblock(current);
```

Якщо interrupt вже pending прямо зараз, vCPU одразу unblocks і не лишається
blocked. У такому випадку doorbell не потрібен.

Але якщо pending event нема, `_VPF_blocked` лишається set. Далі, коли Xen
save-ить GIC state і робить vPE non-resident, треба передати цю інформацію в
GICv4 layer:

```c
vgic_v4_put(v, test_bit(_VPF_blocked, &v->pause_flags));
```

Тобто:

- `vcpu_block_unless_event_pending()` вирішує, чи vCPU реально blocked;
- `_VPF_blocked` зберігає результат цього рішення;
- `vgic_v4_put(... need_db=true)` програмує GIC так, щоб future vLPI розбудив
  Xen через doorbell.

Якщо залишити старе:

```c
vgic_v4_put(v, false);
```

то навіть правильний WFI/block path не допомагає: vCPU може бути реально
blocked, але GIC все одно не отримає запит на doorbell.

GICv4.0 doorbell model
----------------------

У GICv4.0 є те, що в GICv4.1 специфікація називає individual doorbells.

Doorbell задається per-event через virtual ITS command:

- `VMAPTI`;
- `VMAPI`;
- `VMOVI`.

Ключове поле:

```text
Dbell_pINTID
```

`Dbell_pINTID == 1023` означає no physical doorbell interrupt.

Умови, щоб GICv4.0 doorbell реально згенерувався:

1. DeviceID/EventID замаплений на vPE через virtual ITS command.
2. Mapping має valid `Dbell_pINTID`, не 1023 і в LPI range.
3. Host physical doorbell LPI enabled/unmasked.
4. ITS отримує event/MSI і відповідна vLPI стає pending.
5. Target vPE у цей момент non-resident/not scheduled.
6. GIC/ITS state не stale, тобто потрібні invalidation/sync paths виконані.

Важливо: у GICv4.0 немає GICv4.1 default doorbell через `VPENDBASER.DB`.
Тому GICv4.0 path залежить від per-event doorbell mapping.

GICv4.1 doorbell model
----------------------

У GICv4.1 є два механізми.

### 1. Default doorbell

Це основний GICv4.1 path.

Doorbell pINTID є per-vPE і програмується через:

- `VMAPP`;
- `VMOVP`.

Ключове поле:

```text
Default_Doorbell_pINTID
```

`Default_Doorbell_pINTID == 1023` означає no default doorbell.

Doorbell request робиться під час deschedule vPE:

```text
GICR_VPENDBASER.Valid: 1 -> 0
GICR_VPENDBASER.Doorbell = 1
```

Умови, щоб GICv4.1 default doorbell згенерувався:

1. vPE має valid default doorbell pINTID з `VMAPP`/`VMOVP`, не 1023.
2. Host physical LPI для цього pINTID enabled/unmasked.
3. Якщо Xen міняв enable state цього LPI, GICv4.1 doorbell cache invalidated
   через `INVDB`/`VSYNC`.
4. vPE descheduled через `GICR_VPENDBASER.Valid` 1->0.
5. Під час цього deschedule Xen ставить `Doorbell=1`.
6. Xen не форсить `PendingLast=1` у цьому ж записі.
7. На момент deschedule немає такого outstanding pending enabled vLPI стану,
   який змусить implementation трактувати `Doorbell` як 0.
8. Пізніше для non-resident vPE приходить enabled pending vLPI.

Критичне правило:

```text
якщо при Valid 1->0 записати PendingLast=1,
Doorbell behaves as 0
```

Тобто запис `PendingLast=1` під час non-resident transition може сам вимкнути
doorbell request.

### 2. Individual doorbell

Це GICv4.0-style mechanism, який у GICv4.1 став optional.

Capability bit:

```text
GITS_TYPER.nID
```

Правило:

- `nID == 0`: individual doorbells supported;
- `nID == 1`: individual doorbells not supported, `Dbell_pINTID` у
  `VMAPTI`/`VMAPI` трактується як 1023.

Тому лог виду:

```text
VMAPTI ... db_enabled=1 db_pintid=8193
VMOVI  ... db_enabled=1 db_pintid=8193
```

ще не гарантує individual doorbell у GICv4.1. Треба знати `GITS_TYPER.nID`.

Також virtual SGIs не генерують individual doorbells.

Чому default і individual треба не змішувати
--------------------------------------------

Для GICv4.1 default path нормальна модель така:

```text
VMAPP/VMOVP: Default_Doorbell_pINTID = real LPI
VMAPTI/VMOVI: Dbell_pINTID = 1023
```

Для forced individual path:

```text
VMAPP/VMOVP: Default_Doorbell_pINTID = 1023
VMAPTI/VMOVI: Dbell_pINTID = real LPI
```

Змішування небезпечне, бо один і той самий physical LPI може опинитись і як
default doorbell, і як individual/per-event doorbell. За специфікацією для
GICv4.1 такий overlap може бути UNPREDICTABLE. Тому для тестів додано boot-time
перемикач:

```text
gicv4_1_doorbell=auto|default|individual
```

Поточна логіка:

- `auto` / `default`: використовувати GICv4.1 default doorbell;
- `individual`: пробувати GICv4.0-style individual path тільки якщо
  `GITS_TYPER.nID == 0`;
- якщо `nID == 1`, Xen має fall back до default doorbell там, де individual
  hardware path не підтримується.

Етапи проблеми і фіксів
-----------------------

### Етап 1: doorbell не запитувався взагалі

Старий код:

```c
vgic_v4_put(v, false);
```

Наслідок:

- vCPU може бути blocked;
- vPE стає non-resident;
- vLPI може стати pending;
- але GIC не має запиту на physical doorbell LPI;
- Xen може не прокинути target vCPU до іншої scheduler/event активності.

Фікс:

```c
vgic_v4_put(v, test_bit(_VPF_blocked, &v->pause_flags));
```

Це не означає "просити doorbell завжди". Це означає:

- runnable/preempted vCPU: `need_db=false`;
- blocked/waiting-for-interrupt vCPU: `need_db=true`.

### Етап 2: GICv4.1 PendingLast заважав blocked flow

Для GICv4.1 старий `req_db=false` path робив по суті:

```text
clear Valid
clear DB
write PendingLast=1
software pending_last=true
```

Проблема:

- `PendingLast=1` при `Valid` 1->0 робить `Doorbell` effectively 0;
- значення `PendingLast` після такого запису не можна трактувати як чесний
  hardware signal "є pending vLPI";
- software `pending_last=true` впливає на `vgic_vcpu_pending_irq()`;
- WFI може одразу unblocks через `vcpu_block_unless_event_pending()`;
- vCPU не доходить до stable blocked state;
- наступний `vgic_v4_put()` знову часто йде з `need_db=0`;
- default doorbell не arm-иться.

Фікс:

- на schedule-in (`Valid` 0->1) ставити `PendingLast`, бо це RES1;
- у `req_db=false` path не писати `PendingLast=1`;
- clear DB, clear Valid, потім читати hardware-reported `PendingLast`;
- зберігати bool-normalized value;
- у `req_db=true` path clear `PendingLast`, set `DB`, clear `Valid`, потім
  читати hardware result.

### Етап 3: one-shot doorbell не re-arm-ився

Після першого doorbell handler робив:

```c
its_vpe_mask_db(vpe);
```

Це вимикає host physical doorbell LPI.

Якщо далі при наступному blocked deschedule Xen тільки ставить
`VPENDBASER.DB`, але не робить `its_vpe_unmask_db()`, то стан такий:

```text
VPENDBASER.DB = 1
Default_Doorbell_pINTID = 819x
host LPI 819x disabled
```

Так doorbell не згенерується.

Фікс:

```c
if ( need_db )
    its_vpe_unmask_db(vpe);

its_make_vpe_4_1_non_resident(vpe, cpu, need_db);
```

Порядок важливий: спочатку physical LPI enable + `INVDB`, потім
`VPENDBASER.DB`.

### Етап 4: guest INVALL не доходив до hardware

У старому коді був low-level `VINVALL` helper, який використовувався під час
initial map/init flow. Але guest-issued ITS `INVALL` у vITS path не був
підключений до GICv4 hardware invalidation.

Тобто guest `INVALL` оновлював Xen-side state, але не робив:

- для GICv4.0: physical `VINVALL`;
- для GICv4.1: redistributor `GICR_INVALLR`.

Фікс:

- vITS `INVALL` викликає GICv4 handler;
- GICv4.0 fallback: `VINVALL` + `VSYNC` + drain ITS command queue;
- GICv4.1: `GICR_INVALLR` + wait `GICR_SYNCR.Busy`;
- invalidate path синхронізований з vPE retargeting/state changes під lock.

Цей фікс не є "першопричиною нульового doorbell counter", але він потрібний
для коректності runtime state і стабільності після guest invalidations.

Що показували логи
------------------

### До фіксів

Поведінка:

- FVP/dom0 міг boot-итись;
- device IRQ працював частково;
- `LPI: doorbell` міг бути 0;
- після часткового фіксу можна було отримати один doorbell, але повторні не
  приходили;
- I/O міг бути дуже повільний.

Типова причина нульового counter:

```text
vCPU blocked або майже blocked
vPE non-resident
але need_db=false або PendingLast state не дає заармити DB
```

Типова причина one-shot:

```text
перший doorbell прийшов
handler masked host doorbell LPI
наступний blocked put не unmask-нув LPI
VPENDBASER.DB сам по собі не допоміг
```

### Після фіксів

Очікувані ознаки:

```text
put ... need_db=1 blocked=1
host doorbell unmask ...
VPENDBASER clear-valid ... set DB, clear PendingLast
doorbell trap lpi=819x
LPI: doorbell grows
```

Для GICv4.1 default path:

```text
VMAPP ... default_db_lpi=819x
VMOVP ... default_db_lpi=819x
VMAPTI/VMOVI ... db_enabled=0 db_pintid=1023
```

Для forced individual path:

```text
ITS ... individual-db=1
VMAPP/VMOVP ... default_db_lpi=1023
VMAPTI/VMOVI ... db_enabled=1 db_pintid=819x
```

Як перевіряти на FVP
--------------------

Default GICv4.1 path:

```text
gicv4_direct_lpi=1
gicv4_1_doorbell=default
```

або без explicit option, якщо default is auto.

Очікування:

- `VMAPP`/`VMOVP` програмують default doorbell;
- per-event doorbell disabled/spurious;
- `LPI: doorbell` росте при I/O на IRQ, affinity якого переведена на blocked
  dom0 vCPU.

Individual GICv4.1 test path:

```text
gicv4_1_doorbell=individual
```

FVP має мати individual doorbells enabled:

```text
gic_distributor.individual-doorbell-not-supported=0
```

Якщо FVP/плата показує `GITS_TYPER.nID == 1`, individual path не має працювати:
hardware трактує `Dbell_pINTID` як 1023. Це не software bug, це capability.

Real board notes
----------------

На реальній платі важливо відділяти три речі:

1. Чи підтримує ITS/GIC GICv4.1 default doorbells.
2. Чи підтримує GICv4.1 individual doorbells (`GITS_TYPER.nID == 0`).
3. Чи Xen правильно arm-ить doorbell only for blocked non-resident vPE.

`GITS_TYPER.nID` є hardware capability bit. Якщо він RO і дорівнює 1, software
не може "увімкнути" individual doorbells на платі. Можна лише:

- використовувати default doorbell path;
- або на FVP налаштувати модель так, щоб `nID == 0`, і протестувати individual
  path там.

Коротка відповідь менеджеру
---------------------------

Можна сказати так:

```text
Я зібрав робочу гілку з GICv4 патчів з mailing list review і поверх адаптував
GICv4.1 WIP код.

Проблема була в тому що ці два набори змін не повністю стикувались у doorbell
flow. Спочатку Xen взагалі не просив doorbell для blocked vCPU, бо при
deschedule завжди передавався need_db=false. Через це vLPI міг ставати pending
для non-resident vPE, але physical doorbell LPI не генерився.

Потім, коли я почав просити doorbell для реально blocked vCPU, вилізла
GICv4.1-specific проблема з PendingLast: Xen сам виставляв software pending
state і не давав vCPU нормально доходити до blocked state, тому default
doorbell не arm-ився стабільно.

Окремо після першого doorbell host LPI маскувався, але GICv4.1 path не
re-arm-ив його перед наступним VPENDBASER.DB, тому була поведінка типу
one-shot.

Я поправив need_db для blocked vCPU, PendingLast handling, re-arm/unmask для
GICv4.1 default doorbell, і додав hardware invalidation для guest INVALL.
Після цього Xen почав просити doorbell тільки коли vCPU реально blocked і
GICv4.1 doorbells почали генеритись нормально.
```

Daily report англійською
------------------------

```text
Fixed the GICv4/GICv4.1 doorbell flow for blocked vCPUs.

The main issue was that Xen did not consistently arm a doorbell when a vCPU was
really blocked and its vPE was made non-resident. On top of that, the GICv4.1
PendingLast handling and doorbell LPI re-arm path were not aligned with the
GICv4.1 default doorbell model.

I updated the flow so doorbells are requested only for blocked vCPUs, cleaned up
PendingLast handling, re-armed the host doorbell LPI before using the GICv4.1
default doorbell, and wired guest INVALL to the hardware invalidation path.
After this, doorbell generation works again in the expected blocked-vCPU case.
```

Стан поточної реалізації
------------------------

Поточна локальна гілка має такі зміни:

- `vgic_v4_put(v, test_bit(_VPF_blocked, &v->pause_flags))`;
- GICv4.1 `PendingLast` не форситься в `req_db=false`;
- GICv4.1 `need_db=true` робить unmask/re-arm host doorbell LPI;
- guest `INVALL` підключений до GICv4 hardware invalidation;
- доданий boot option `gicv4_1_doorbell=auto|default|individual`;
- додана перевірка `GITS_TYPER.nID` для individual doorbell support.

Що ще треба тримати в голові
----------------------------

- Doorbell counter не має рости на кожен context switch. Це wakeup mechanism
  для blocked non-resident vPE.
- Якщо vCPU resident, direct vLPI може доставитись без doorbell.
- Якщо vCPU runnable but preempted, doorbell може бути не потрібен.
- Якщо `trap: wfi` росте мільйонами, але `LPI: doorbell` стоїть на 0, треба
  дивитись чи WFI реально лишає vCPU blocked, чи `vgic_v4_put()` отримує
  `need_db=1`.
- Якщо `need_db=1` є, але doorbell не приходить, дивитись:
  - чи host doorbell LPI enabled;
  - чи був `INVDB` після зміни property table;
  - чи `VPENDBASER.DB` реально set при `Valid` 1->0;
  - чи `PendingLast` не форситься в 1;
  - чи `Default_Doorbell_pINTID` не 1023;
  - чи для individual path `GITS_TYPER.nID == 0`.
