# ON smoke: CPU1 workload, IRQ на CPU2

Джерело — вивід користувача з AWS, наданий у розмові; повний archive ще
не отримано локально. Це аналіз фактичного звіту, не локальний hardware run.

Boot ID: `3d949bda-70ae-4f0a-b698-acdfef74d6ab`.
Run: `B01-on-smoke-tlbpbbhq`, case `001-r1-4k-1-1`.
Xen cmdline: Credit2, maxcpus=16, dom0_max_vcpus=8, vwfi=trap,
gicv4_direct_lpi=1, sched_ratelimit_us=1000, iommu=no.
vCPU0–7 закріплені за pCPU0–7 відповідно.

## Отримані дані

- Target: EBS `vol-0ecf37c8b59a83bcf`, `nvme1n1`, PCI `0001:16:00.0`.
- Controller queue_count=3, два показані I/O hardware contexts:
  hctx0 CPU0–3; hctx1 CPU4–7; nr_tags=127, sqsize=127.
- Fio cpus=1; declared IRQ CPUs=1; observer=0.
- Linux IRQ32, `nvme1q1`: smp_affinity_list=0–3, effective_affinity_list=2
  до та після workload.
- IRQ deltas: 52 409 на CPU2, нуль на інших CPU.
- Fio: 52 409 read I/O, 30 001 ms, 1746.908436 IOPS.

Це підтверджує помилкову декларацію `--irq-cpus 1` для цього run.
Фактична доставка відповідає recorded effective affinity=2. Сама по собі
ця подія не доводить GICv4 delivery bug, неможливість міграції IRQ або
повну правильність direct path. Збіг I/O та IRQ counts належить цьому
QD1 вікну; не переносити співвідношення 1:1 на інші cases.

Слово `missing` у загальному повідомленні runner не означає, що поле
відсутнє: воно є, але лежить поза задекларованою маскою.

## Діагностичний запуск без пересування IRQ

У цьому ж boot можна перевести fio на CPU2, observer залишити на CPU0,
майбутнього stress helper перенести з CPU2 на CPU3:

```bash
NVME_CPU=2
OBSERVER_CPU=0
HOG_CPU=3
nvme_run --scenario normal --label smoke-cpu2 \
  --case 4k:1:1 --repeats 1 --warmup 5 --runtime 30
```

Це змінює CPU workload, не IRQ affinity і не Xen pinning. Функція nvme_run
із README бере поточні shell variables при кожному виклику. Після source
старого nvme-settings.sh значення повернуться до попередніх.

Цей запуск — diagnostic, не matched пара до старого OFF на CPU1.
Основну серію продовжувати лише після узгодження workload/IRQ/observer/hog
placement в обох modes. Якщо IRQ target змінюється між boots, не розширювати
дозволену маску заднім числом. IRQ32 — номер у поточному Linux boot;
на наступному boot визначати target IRQ за volume/BDF/queue заново.

## Окрема заява: «при ON IRQ не мігрує»

Користувач повідомив про неможливість міграції саме при vLPI ON. Поки
немає команди, errno, OFF counterpart і Xen log саме цієї спроби, причина
не встановлена. Наведений вище smoke не виконує зміни IRQ affinity.

У actual source зібраної гілки передбачено перенесення IRQ між guest vCPU:

- [its_handle_movi](../source/xen/arch/arm/vgic-v3-its.c) викликає
  gicv4_its_vlpi_move для direct IRQ, із rollback при помилках.
- [gic-v4-its.c](../source/xen/arch/arm/gic-v4-its.c) встановлює новий
  vpe_idx та надсилає VMOVI + VSYNC старого vPE.
- Перенесення самого vPE між фізичними CPU — інший шлях, через VMOVP.

Наявність цього коду не є runtime доказом роботи міграції на AWS.
Virtual ITS при handler error пише `vGITS: ITS command error` і просуває
CREADR; тому потрібен Xen log, навіть якщо guest ITS wait завершився.
Можлива асинхронність backend command completion також потребує окремої
перевірки; вона не встановлена як причина поточної події.

Окремо Linux забороняє userspace affinity write для managed IRQ у
[irq_can_set_affinity_usr](https://github.com/torvalds/linux/blob/v6.12/kernel/irq/manage.c#L162),
а [write_irq_affinity](https://github.com/torvalds/linux/blob/v6.12/kernel/irq/proc.c#L126)
може повернути EPERM ще до IRQ-chip callback. Це правило саме по собі
не залежить від Xen direct flag. Чи застосовується воно до поточної
спроби користувача, треба перевірити за runtime flags/errno та фактичним
Linux release. Позначка forwarded_to_vcpu у Linux/KVM host також не є
автоматичним описом стану Linux IRQ у Xen Dom0.

До з'ясування причини не змінено runner, Xen binary, IRQ affinity чи
конфіг сервера. Невдалий run зберегти як evidence.
