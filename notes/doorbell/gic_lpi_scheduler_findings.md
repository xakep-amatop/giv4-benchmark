# GIC LPI / Doorbell / Scheduler Findings

Дата: 2026-05-27

Контекст: Xen on Arm FVP/AWS, GICv3/GICv4 LPI delivery, AHCI MSI/MSI-X
workload, Credit2/RTDS/null scheduler behavior.

## Короткий висновок

Поточні результати більше не виглядають як GICv3/GICv4 або vGIC bug.
Однакова ~9-10 ms затримка для чистого GICv3 master і для GICv4 doorbell path
вказує на scheduler policy, а не на проблему доставки LPI.

Найсильніший доказ: на Credit2 з дефолтним `sched_ratelimit_us` interrupt
completion latency близько `9100 us`, а при `sched_ratelimit_us=0` падає до
приблизно `70 us`. Тобто LPI/doorbell wakeup доходить, але Credit2 не завжди
віддає physical CPU interrupt-handling vCPU одразу.

RTDS не показує цю поведінку, бо має іншу preemption/deadline policy.

## GICv4 ON vs OFF

FVP boot з `gicv4_direct_lpi=1` показав:

- GICv4.1 mode.
- `individual-db=0`.
- VLPI/direct LPI/Valid+Dirty/RVPEID support.
- FVP йде через default doorbell path, не individual doorbell path.

Для GICv4 ON counters після workload:

```text
LPI: traps                   == LPI: doorbell
LPI: inject to blocked vCPU  == 0
LPI: inject to running vCPU  == 0
LPI: inject to runnable vCPU == 0
```

Це означає, що device completions не проходять через normal
`vgic_inject_irq()` path. Коли vPE non-resident, Xen бачить default doorbell
LPI.

Для GICv4 OFF:

```text
LPI: doorbell                == 0
LPI: inject to blocked vCPU  переважна більшість
LPI: inject to runnable vCPU менша частина
kick-to-sched avg            близько 9 ms
```

Тобто OFF path: physical LPI trap -> `vgic_inject_irq()` -> `vcpu_kick()` ->
target vCPU стає runnable/woken -> Credit2 schedule-in відбувається із
затримкою близько scheduler quantum/rate-limit window.

## Doorbell timing

Початковий `kick-to-sched` counter міряв тільки `vgic_inject_irq()` path.
Тому для GICv4 ON він показував `0`, але це не означало zero latency. Це
означало, що instrumentation не покривав doorbell branch.

Після додавання doorbell-side timing стало видно:

```text
LPI: doorbell to blocked vCPU        майже всі doorbells
LPI: doorbell kick-to-sched samples  == doorbell count
LPI: doorbell kick-to-sched avg      близько 8.8-9.1 ms
```

Це підтвердило, що doorbell теж wake-ить blocked vCPU, але на Credit2 з
дефолтною політикою target vCPU може чекати schedule-in майже 10 ms.

## WFI pending-LPI hypothesis

Counters показали:

```text
trap: wfi pending LPI == 0
```

Це не підтверджує гіпотезу, що vCPU йде в WFI вже з pending LPI, який Xen
не врахував. Проблема не виглядає як missed pending check перед block.

## Чистий GICv3 master

Для перевірки master було створено branch `test_sched_master` від master і
додано diagnostic counters commit:

```text
022d4709fc xen/arm: add LPI trap latency counters
```

Додані counters:

- `trap: wfi pending LPI`
- `LPI: traps`
- `LPI: inject to blocked vCPU`
- `LPI: inject to running vCPU`
- `LPI: inject to runnable vCPU`
- `LPI: kick-to-sched samples`
- `LPI: kick-to-sched us`
- latency buckets `<100us`, `<1ms`, `<10ms`, `>=10ms`

Також `gicv3_do_LPI()` інкрементить `LPI: traps`.

На чистому GICv3 master тест показав ту саму ~9-10 ms затримку. Це відкидає
версію, що поведінка специфічна для GICv4 direct LPI або doorbell logic.

## Чому це не схоже на missing vcpu_kick

На Arm `vcpu_kick(v)`:

```c
vcpu_unblock(v);
if ( running && v != current )
    smp_send_event_check_mask(cpumask_of(v->processor));
```

Для blocked vCPU головна дія - `vcpu_unblock(v)`. Далі scheduler вирішує,
коли runnable vCPU реально отримає physical CPU.

Факт, що `sched_ratelimit_us=0` зменшує latency до ~70 us, означає:

- wakeup/injection доходить;
- target vCPU стає runnable;
- коли Credit2 дозволяє immediate preemption, vCPU schedule-in відбувається
  швидко.

Якби бракувало `vcpu_kick()` або inject був зламаний, вимкнення rate-limit
не дало б такого різкого покращення.

## Credit2 behavior

Credit2 має rate limiting context switches:

```text
SCHED_DEFAULT_RATELIMIT_US = 1000
CSCHED2_MIN_TIMER          = 500 us
CSCHED2_CREDIT_INIT        = 10 ms
CSCHED2_MAX_TIMER          = 10 ms
```

У `runq_tickle()` Credit2 може не tickle-нути busy CPU, якщо current unit ще
не preemptable через `sched_ratelimit_us` або якщо credit score недостатній.

У `runq_candidate()` Credit2 явно може повернути current unit, якщо:

```text
current runnable
not yielding
ratelimit enabled
runtime < sched_ratelimit_us
```

Окрім цього, якщо physical CPU один, а runnable vCPU два, busy-loop vCPU і
IRQ-handling vCPU конкурують як scheduler units. Interrupt vCPU не має
автоматичного абсолютного пріоритету тільки тому, що він отримав IRQ.

Тому test pattern "busy loop vs IRQ completion" на одному pCPU є дуже
чутливим до Credit2 preemption/rate-limit policy.

## Чому RTDS кращий у цьому тесті

RTDS приймає рішення за real-time budget/deadline policy, а не за Credit2
fairness/credit/rate-limit policy. Тому wakeup interrupt-handling vCPU може
витіснити busy-loop vCPU значно швидше.

Це не доводить, що Credit2 неправильний. Це показує, що workload latency
вимірює scheduler policy, а не raw interrupt delivery latency.

## sched=null, maxcpus=1, dom0_max_vcpus=2

`dom0_max_vcpus=2` створює два virtual CPUs для dom0, але `maxcpus=1` лишає
один physical CPU для Xen. One-to-one mapping неможливий, бо pCPU тільки один.

`sched=null` дає найпростіший mapping, але з двома runnable vCPU на одному
pCPU все одно буде oversubscription. Якщо goal - прибрати scheduler effects,
потрібен `maxcpus=2 dom0_max_vcpus=2` і бажано pinning/affinity так, щоб IRQ
vCPU мав окремий pCPU.

## AHCI / disk issue

У логах AHCI devices детектяться, але probe падає:

```text
WARNING: kernel/dma/mapping.c:869 at dma_set_mask
ahci ... DMA enable failed
probe with driver ahci failed with error -5
```

Це пояснює "нема диска" в dom0. Це окрема Linux/DMA/IOMMU/FVP setup проблема,
не GIC LPI latency проблема.

## Doorbell storm simulation

Якщо треба симулювати doorbell storm без реального guest-to-dom0 disk traffic:

- Найближчий практичний workload - AHCI/MSI-X або інший MSI-producing device
  у dom0 з high interrupt rate.
- Для чистого scheduler тесту можна генерувати synthetic wakeups між vCPU,
  але це вже не буде hardware LPI/doorbell path.
- Для GIC path бажано лишатись на реальному ITS/MSI source, бо doorbell/LPI
  behavior залежить від vPE residency і hardware/ITS delivery.

## Що ще варто додати для остаточного доказу

Наступні counters мають бути не в GIC, а в Credit2:

- `csched2: tickle rejected by ratelimit`
- `csched2: tickle rejected by score`
- `csched2: schedule kept current due ratelimit`
- wake-to-schedule latency для scheduler unit

Найцікавіші місця:

- `tickle_score()`: коли `!is_preemptable(...)` повертає `-1`.
- `runq_candidate()`: коли current unit повертається через `ratelimit_us`.
- `runq_tickle()`: коли немає CPU для tickle або tickle йде на busy CPU.

Це напряму покаже ланцюжок:

```text
LPI/doorbell arrived
target vCPU was unblocked
target vCPU became runnable
Credit2 did not preempt current vCPU because of ratelimit/score
target vCPU scheduled in after ~9-10 ms
```

## Поточна класифікація

Станом на ці тести:

```text
Not a GICv3/GICv4 interrupt delivery bug.
Not evidence of missing vgic_inject_irq()/vcpu_kick().
Likely Credit2 scheduling policy artifact under single-pCPU/two-vCPU workload.
```

Для production висновку треба вказувати, що workload спеціально створює
oversubscription і залежить від scheduler choice. Якщо latency-sensitive I/O
важливий, варіанти mitigation:

- RTDS або інший scheduler/policy для latency-sensitive setup.
- `sched_ratelimit_us=0` або менше значення, якщо прийнятний overhead.
- Виділити окремий pCPU для interrupt-handling vCPU.
- Pinning/affinity для IRQ vCPU і busy-loop vCPU.
- Не інтерпретувати IOPS у цьому тесті як чисту метрику GICv4 direct LPI.
