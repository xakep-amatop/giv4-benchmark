# GICv4/GICv4.1 Doorbell Architecture in Xen

This document describes how GICv4 doorbells are expected to work, how the
GICv4.0 and GICv4.1 architectural models differ, and how the Xen scheduler and
vGIC code use those mechanisms.

The document is written as an architecture note, not as a debug log. It uses
the Arm GIC Architecture Specification IHI0069H.b as the architectural source
for register and command semantics. Section numbers are intentionally not
quoted here, because the important contract is the named architectural state:
ITS virtual commands, redistributor registers, doorbell pINTID fields, and
their ordering rules.

## Terminology

- `vCPU`: Xen's virtual CPU object.
- `VPE` or `vPE`: the GIC virtual processing element representing a vCPU in
  the GICv4/vLPI architecture.
- `LPI`: physical Locality-specific Peripheral Interrupt.
- `vLPI`: virtual LPI delivered to a guest.
- `pINTID`: physical interrupt ID.
- `vINTID`: virtual interrupt ID.
- `VPT`: virtual pending table.
- `VPROP`: virtual property table.
- `resident vPE`: a vPE is currently scheduled on a physical redistributor and
  can receive vLPIs directly.
- `non-resident vPE`: a vPE is not scheduled. vLPIs can become pending, but Xen
  needs a physical wakeup signal if the target vCPU is blocked.
- `doorbell`: a physical LPI used by the GIC/ITS to notify Xen that a
  non-resident vPE has pending virtual interrupt work.

## Architectural Constraints from IHI0069H.b

The following architectural points are relevant to Xen's implementation:

- GICv4 virtual ITS commands include `VMAPP`, `VMOVP`, `VMAPTI`, `VMAPI`,
  `VMOVI`, `VINVALL`, and `VSYNC`.
- GICv4.1 adds redistributor-managed vPE residency through the GICv4.1
  `GICR_VPENDBASER` format.
- GICv4.1 uses `GICR_VPENDBASER.Valid` to mark a vPE resident or
  non-resident.
- GICv4.1 uses `GICR_VPENDBASER.Doorbell` to request a default doorbell when a
  vPE is made non-resident.
- `GICR_VPENDBASER.PendingLast` is architecturally significant during vPE
  residency transitions. In particular, when making a vPE non-resident
  (`Valid` 1 -> 0), writing `PendingLast == 1` causes the doorbell request to
  behave as if `Doorbell == 0`.
- The no-doorbell pINTID value for doorbell fields is `1023`.
- GICv4.1 has a per-vPE default doorbell pINTID in `VMAPP`/`VMOVP`.
- GICv4.1 can optionally support GICv4.0-style individual doorbells through
  per-event `Dbell_pINTID` in `VMAPTI`/`VMAPI`/`VMOVI`.
- `GITS_TYPER.nID` describes support for GICv4.1 individual doorbells:
  `nID == 0` means individual doorbells are supported; `nID == 1` means they
  are not supported and per-event `Dbell_pINTID` is treated as no doorbell.
- Virtual SGIs do not generate individual doorbells.
- Virtual ITS command effects need architectural synchronization. `VSYNC` is
  the relevant command for making prior virtual command effects visible to
  later translation activity.
- Redistributor invalidation operations such as `GICR_INVALLR` and
  `GICR_INVLPIR` are synchronized by waiting for `GICR_SYNCR.Busy` to clear.
- Doorbell LPI enable state can be cached by GICv4.1 hardware. When software
  changes the doorbell LPI state, Xen must invalidate the doorbell state before
  relying on a later doorbell request.

These constraints drive the split between GICv4.0 and GICv4.1 paths in Xen.

## Why Doorbells Exist

Doorbells are not part of normal direct delivery to a running vCPU.

If the vPE is resident, the GIC can deliver a vLPI to the guest without a
doorbell:

```text
device MSI/event
 -> ITS resolves DeviceID/EventID
 -> vLPI becomes pending or is delivered
 -> target vPE is resident
 -> guest observes the vLPI
```

The doorbell exists for the non-resident case:

```text
device MSI/event
 -> ITS resolves DeviceID/EventID
 -> vLPI becomes pending for a non-resident vPE
 -> Xen needs a physical signal to schedule the target vCPU
 -> GIC/ITS raises a physical doorbell LPI
 -> Xen handles the doorbell and kicks the vCPU
```

This means a system can appear to work without doorbells when most interrupts
arrive while the vCPU is resident, or when unrelated scheduler activity
eventually runs the vCPU again. That is not sufficient for correct blocked vCPU
wakeup. A vCPU that has executed WFI and is genuinely waiting for an interrupt
needs the doorbell path when its vPE is non-resident.

## Xen Scheduler Interaction

The key Xen state is `_VPF_blocked`.

The WFI trap path does not directly program a GIC doorbell. It decides whether
the vCPU should block:

```text
guest WFI trap
 -> Xen checks whether an event is already pending
 -> if an event is pending, the vCPU is unblocked immediately
 -> otherwise the vCPU remains blocked
```

The vCPU block decision is represented in Xen by `_VPF_blocked`. Later, during
GIC state save, Xen makes the vPE non-resident. That is the point where Xen has
to tell the GIC whether a doorbell is needed:

```c
vgic_v4_put(v, test_bit(_VPF_blocked, &v->pause_flags));
```

This is deliberately narrower than "always request a doorbell":

- runnable vCPU preempted by the scheduler: no doorbell is needed;
- blocked vCPU waiting for an interrupt: a doorbell is needed;
- offline, reset, parked, migrating, or externally paused vCPU: not treated as
  an interrupt-wait state by this path.

This is why the scheduler decision and GICv4 residency decision must be linked.
`vcpu_block_unless_event_pending()` determines whether the vCPU is actually
blocked; `vgic_v4_put(..., need_db)` programs the GIC state for future vLPI
wakeup.

## GICv4.0 Doorbell Model

GICv4.0 uses individual doorbells.

The doorbell pINTID is encoded per event in the virtual ITS mapping:

- `VMAPTI`
- `VMAPI`
- `VMOVI`

The relevant field is:

```text
Dbell_pINTID
```

If `Dbell_pINTID == 1023`, no physical doorbell is generated for that event.
If `Dbell_pINTID` names a valid physical LPI, that LPI is the doorbell for the
event when the target vPE is non-resident.

For a GICv4.0 doorbell to be generated, the following conditions must align:

1. The DeviceID/EventID is mapped to a vPE through virtual ITS state.
2. The mapping has a valid per-event `Dbell_pINTID`.
3. The target vPE is non-resident when the event arrives.
4. The physical doorbell LPI is enabled/unmasked in the host LPI property
   table.
5. The relevant virtual ITS state is not stale; invalidation and synchronization
   have completed where required.

There is no GICv4.1 default doorbell request bit in the GICv4.0 model. The
doorbell decision is carried by the per-event mapping.

## GICv4.1 Doorbell Model

GICv4.1 has two possible doorbell mechanisms.

The primary GICv4.1 mechanism is the default doorbell.

GICv4.1 can also support the older GICv4.0-style individual doorbell model, but
this support is optional and controlled by `GITS_TYPER.nID`.

### GICv4.1 Default Doorbell

The default doorbell is per-vPE, not per event.

The default doorbell pINTID is supplied in the GICv4.1 form of:

- `VMAPP`
- `VMOVP`

The relevant value is:

```text
Default_Doorbell_pINTID
```

The default doorbell is requested when Xen makes the vPE non-resident using
`GICR_VPENDBASER`:

```text
GICR_VPENDBASER.Valid:    1 -> 0
GICR_VPENDBASER.Doorbell: 1
```

The expected Xen sequence for a blocked vCPU is:

```text
enable/unmask host doorbell LPI
invalidate doorbell state if required
write VPENDBASER with Valid cleared and Doorbell set
read back/synchronize PendingLast state
mark the vPE non-resident
```

The important `PendingLast` rule is subtle. When Xen makes the vPE
non-resident and wants a default doorbell, Xen must not write
`PendingLast == 1`. Per the architecture, doing so causes the doorbell request
to behave as if `Doorbell == 0`.

Correct behavior is:

```text
need doorbell:
    clear PendingLast in the write
    set Doorbell
    clear Valid
    use the hardware-reported PendingLast result after Valid clears

do not need doorbell:
    clear Doorbell
    clear Valid
    do not fabricate PendingLast == 1
    use the hardware-reported PendingLast result
```

Fabricating `PendingLast == 1` is wrong for Xen because `pending_last` feeds
back into `vgic_vcpu_pending_irq()`. If Xen records a software pending hint when
the hardware did not report one, WFI can be unblocked immediately and the vCPU
may never reach the stable blocked state that would arm a later doorbell.

### GICv4.1 Individual Doorbell

The individual path is the GICv4.0-style path retained as an optional GICv4.1
feature.

It uses per-event `Dbell_pINTID` in:

- `VMAPTI`
- `VMAPI`
- `VMOVI`

The architectural capability is:

```text
GITS_TYPER.nID
```

The interpretation used by Xen is:

```text
nID == 0: individual doorbells are supported
nID == 1: individual doorbells are not supported
```

When `nID == 1`, software cannot force individual doorbells by programming a
non-1023 `Dbell_pINTID`; the architecture treats the field as no doorbell.
This is a hardware capability, not a Xen policy bit.

## Avoiding Default/Individual Overlap

GICv4.1 default and individual doorbells should not be mixed for the same
delivery path.

For the default-doorbell mode, Xen programs:

```text
VMAPP/VMOVP:  Default_Doorbell_pINTID = real doorbell LPI
VMAPTI/VMOVI: Dbell_pINTID            = 1023
```

For a forced individual-doorbell test mode, Xen programs:

```text
VMAPP/VMOVP:  Default_Doorbell_pINTID = 1023
VMAPTI/VMOVI: Dbell_pINTID            = real doorbell LPI
```

This avoids having one physical LPI act as both a default and an individual
doorbell. Keeping a single active mechanism also makes the logs and performance
counters meaningful: a physical doorbell trap can be attributed to one
architectural source.

## Xen Runtime Policy

Xen uses GICv4.1 default doorbells by default.

The default policy is:

```text
gicv4_1_doorbell=auto
```

This behaves as default-doorbell mode:

```text
gicv4_1_doorbell=default
```

The test mode:

```text
gicv4_1_doorbell=individual
```

requests the GICv4.0-style path on GICv4.1 hardware. It is only effective on
hardware where `GITS_TYPER.nID == 0`. If the hardware reports `nID == 1`, Xen
falls back to the default doorbell path for the ITS instances that cannot
support individual doorbells.

This boot option is diagnostic. The architecturally preferred GICv4.1 path is
the default doorbell path.

## Doorbell LPI Masking and Re-arm

The host doorbell LPI is a physical LPI. Xen may mask it after receiving a
doorbell to avoid repeated physical interrupts for the same wakeup epoch:

```text
doorbell LPI trap
 -> mark vPE pending_last
 -> kick target vCPU
 -> mask doorbell LPI
```

If Xen uses this one-shot behavior, it must re-arm the LPI before asking the
GICv4.1 hardware to generate another default doorbell:

```text
blocked vCPU schedule-out
 -> unmask host doorbell LPI
 -> invalidate doorbell cache/state
 -> clear VPENDBASER.Valid with Doorbell set
```

Setting `GICR_VPENDBASER.Doorbell` while the physical doorbell LPI remains
disabled is insufficient. The GIC has a valid default doorbell pINTID, but the
target physical interrupt is not enabled for delivery.

An alternative valid invariant is to keep the doorbell LPI enabled for GICv4.1
and rely only on the GICv4.1 `Doorbell` request bit to control generation. If
the one-shot model is used, the re-arm step is mandatory.

## Invalidation and Synchronization

There are three different invalidation scopes involved:

1. Per-event vLPI property/state invalidation.
2. Per-vPE invalidation.
3. Doorbell state invalidation.

For GICv4.0, virtual ITS invalidation uses ITS commands such as `VINVALL`, and
the command stream must be synchronized with `VSYNC` before later translations
can be assumed to observe the effects.

For GICv4.1, vPE invalidation is redistributor based. Xen uses
`GICR_INVALLR` for vPE-wide invalidation and waits for `GICR_SYNCR.Busy` to
clear. Per-vLPI invalidation uses the redistributor invalidation path with the
VPE/vINTID encoded as required by the GICv4.1 model.

Doorbell LPI enable/disable changes also need invalidation. When the host LPI
property table is updated for a doorbell LPI, Xen must invalidate the cached
doorbell state before relying on a subsequent doorbell request.

The vPE lock is used to serialize these operations with vPE retargeting and
residency changes. The lock protects the software notion of which redistributor
currently owns the vPE state and prevents invalidation from racing with a
move.

## Code-Level Flow in Xen

The relevant high-level flow is:

```text
guest programs ITS tables
 -> Xen maps DeviceID/EventID to vPE/vINTID
 -> GICv4 code emits VMAPTI/VMOVI

vCPU scheduled in
 -> vgic_v4_load()
 -> make vPE resident

vCPU scheduled out
 -> gicv3_save_state()
 -> vgic_v4_put(v, need_db)
 -> make vPE non-resident

device interrupt arrives while vPE non-resident
 -> GIC/ITS records vLPI pending
 -> GIC/ITS raises physical doorbell LPI if armed
 -> gicv3_do_LPI()
 -> Xen updates pending_last and kicks vCPU
```

The `need_db` value comes from the scheduler state:

```text
need_db = _VPF_blocked
```

This is the connection between the Xen scheduler and the GICv4 doorbell
architecture.

## Why the Current Design Choices Were Made

### Use `_VPF_blocked` as the doorbell criterion

Doorbells are wakeups for vCPUs that Xen has stopped running because they are
waiting for an event. `_VPF_blocked` is the scheduler-visible state that
represents that condition.

Requesting doorbells for every deschedule would add physical LPI traffic for
ordinary preemption. Not requesting doorbells for blocked vCPUs can lose the
only hardware wakeup for a non-resident vPE.

### Default to GICv4.1 default doorbells

Default doorbells are the native GICv4.1 mechanism. They also work when
`GITS_TYPER.nID == 1`, where individual doorbells are architecturally not
supported.

### Keep individual doorbells as a test mode

Individual doorbells are useful for comparing GICv4.0-style behavior on
GICv4.1 implementations that support it. They are not a universal fallback,
because `nID == 1` makes them unavailable.

### Do not fabricate `PendingLast`

`PendingLast` is an architectural state signal. Xen uses it as a hint for
whether a vPE has pending virtual interrupt work. Fabricating it in software
can feed false pending state into the WFI/block path and prevent the vCPU from
reaching the blocked state that would arm a doorbell.

### Re-arm the host doorbell LPI before requesting a GICv4.1 default doorbell

The GICv4.1 `Doorbell` bit asks the GIC to generate the default doorbell. It
does not override the host physical LPI enabled state. If Xen masks the LPI
after handling a previous doorbell, Xen must unmask and invalidate it before
requesting another one.

### Synchronize INVALL paths

Guest `INVALL` updates virtual interrupt state. When vLPIs are forwarded to
GICv4 hardware, Xen-side cache updates are not enough. The hardware vPE/vLPI
state also has to be invalidated and synchronized using the GICv4.0 or
GICv4.1 architectural mechanism.

## Expected Debug Signals

For a correct GICv4.1 default-doorbell run, useful evidence is:

```text
ITS reports GICv4.1 mode
VMAPP/VMOVP use a real Default_Doorbell_pINTID
VMAPTI/VMOVI use Dbell_pINTID == 1023
vgic_v4_put() sees need_db=1 for a blocked vCPU
host doorbell LPI is unmasked before VPENDBASER.Doorbell is requested
VPENDBASER.Valid is cleared with Doorbell set and PendingLast clear
physical LPI trap is identified as a doorbell
LPI: doorbell performance counter increases
```

For a forced individual-doorbell run:

```text
GITS_TYPER.nID == 0
VMAPP/VMOVP use Default_Doorbell_pINTID == 1023
VMAPTI/VMOVI use a real Dbell_pINTID
target vPE is non-resident when the event arrives
physical LPI trap is identified as a doorbell
```

If `nID == 1`, the individual-doorbell test is expected to fall back or fail to
generate individual doorbells, depending on how strictly the test is forced.

## Practical Test Shape

A useful test creates a blocked non-resident vPE and then sends a device MSI to
that vPE:

```text
maxcpus=1
dom0_max_vcpus=2
pin or affinity-route a device MSI to dom0 vCPU1
let vCPU1 block
trigger device I/O
check Xen LPI doorbell counter and GICv4 doorbell logs
```

With one physical CPU and two dom0 vCPUs, the target vCPU can become
non-resident while blocked. That creates the condition in which a doorbell is
architecturally required.

## Failure Modes

Typical failure modes are:

- `need_db == false` for a blocked vCPU: the vPE becomes non-resident without a
  doorbell request.
- `PendingLast` is forced to true: Xen believes a pending interrupt already
  exists and the vCPU may not remain blocked.
- host doorbell LPI remains masked: `VPENDBASER.Doorbell` is requested but the
  physical LPI cannot be delivered.
- individual doorbells are requested on `nID == 1` hardware: per-event
  `Dbell_pINTID` behaves as no doorbell.
- guest `INVALL` does not reach hardware: stale vPE/vLPI state can persist in
  GIC/ITS caches.
- invalidation is not synchronized: later translations can observe old virtual
  interrupt state.

## Summary

The doorbell path is a contract between three pieces of state:

1. Xen scheduler state: whether the vCPU is genuinely blocked.
2. Xen/GICv4 residency state: whether the vPE is resident or non-resident.
3. GIC architectural doorbell state: whether default or individual doorbell
   generation is armed and synchronized.

The correct policy is to request doorbells only when a vCPU is blocked, use the
native GICv4.1 default doorbell path by default, keep the GICv4.0-style
individual path only for capable hardware and diagnostics, and treat
`PendingLast` and invalidation completion as hardware state rather than
software guesses.
