GICv4 vLPI Doorbell Behaviour
=============================

This note explains when Xen can observe a GICv4 doorbell LPI and why a
preemptive overcommit test may not increment the ``LPI: doorbell``
performance counter.

Background
----------

GICv4 can deliver virtual LPIs directly to a guest vCPU when the vCPU's vPE is
resident on a redistributor.  If the vPE is not resident, the interrupt can be
recorded pending in the vPE's virtual pending table.  A physical doorbell LPI
is only generated when the vPE is non-resident and Xen has requested a
doorbell for that non-resident state.

The doorbell is therefore a wakeup mechanism for a vCPU that has blocked while
waiting for an interrupt.  It is not intended to be generated for every
preemptive context switch.  If a vCPU is still runnable but has merely been
descheduled, the scheduler already knows that it should run again; a doorbell
would only add an extra physical interrupt and scheduling overhead.

Previous Behaviour
------------------

The GICv3 context-save path used to make a GICv4 vPE non-resident with:

::

    vgic_v4_put(v, false);

The ``false`` argument means that Xen did not request a doorbell while making
the vPE non-resident.  As a result, a test such as:

::

    maxcpus=1 dom0_max_vcpus=16

with CPU stress running on many dom0 vCPUs could create many non-resident vPEs,
but those vPEs were normally non-resident because of preemption, not because
they had blocked waiting for an interrupt.  Since doorbells were not requested
on context save, ``LPI: doorbell`` could remain zero even while vLPIs were
being generated.

With that previous code, doorbells could only be observed in narrow cases
where the doorbell LPI was still enabled by some other path, for example before
a vPE had first been made resident.  For the normal run/save/restore path of a
vCPU that has already executed, Xen masked or did not request the doorbell and
never re-enabled it on ordinary context save.

Blocked vCPUs
-------------

Xen has several reasons why a vCPU may be non-runnable.  Only one of them is
the normal "waiting for an event or interrupt" state:

::

    _VPF_blocked

This flag is set by ``vcpu_block()``.  On Arm, this covers the paths that are
relevant to GICv4 doorbell wakeups, such as trapped WFI, ``SCHEDOP_block`` and
PSCI suspend-style blocking.

Other pause flags are not equivalent to an interrupt-wait state.  For example:

::

    _VPF_down
    _VPF_migrating
    _VPF_mem_paging
    _VPF_mem_access
    _VPF_mem_sharing
    _VPF_in_reset
    _VPF_parked

A vLPI must not automatically bring an offline, reset, parked, migrating or
externally paused vCPU back to runnable state.  Therefore, requesting a
doorbell for every non-zero pause flag would be wrong and would also create
unnecessary physical interrupts.

Current Behaviour
-----------------

The GICv3 save path now requests a doorbell only when the vCPU is blocked:

::

    vgic_v4_put(v, test_bit(_VPF_blocked, &v->pause_flags));

This preserves the intended distinction:

* Runnable but preempted vCPU: make the vPE non-resident without requesting a
  doorbell.
* Blocked vCPU: make the vPE non-resident and request a doorbell so a later
  vLPI can wake the vCPU.

Doorbell Handler
----------------

When a physical doorbell LPI is received, Xen handles it in the LPI path and
increments the ``LPI: doorbell`` performance counter.  The handler masks the
doorbell, records that the vPE has pending virtual interrupts, and calls
``vcpu_kick()``.

This is safe for the intended blocked-vCPU case because ``vcpu_kick()``
ultimately clears only ``_VPF_blocked`` via ``vcpu_unblock()``.  It does not
clear other pause flags such as ``_VPF_down`` or externally imposed pause
counts.  Thus, a doorbell can wake a vCPU that is blocked waiting for an
interrupt, but it cannot by itself online or unpause a vCPU that is stopped for
some other reason.

Testing Notes
-------------

For a normal direct-vLPI test, the useful counters are:

::

    LPI: traps
    LPI: doorbell
    trap: wfi
    #GUEST-IRQS
    vcpu: notify other vcpu

If ``trap: wfi`` grows but ``LPI: doorbell`` stays at zero, the guest is
executing WFI, but either no vLPI arrived while the target vCPU was blocked or
the target vPE was not using the doorbell-requested non-resident state.

If ``LPI: traps`` grows but ``LPI: doorbell`` does not, Xen is seeing physical
LPIs, but they are not doorbell LPIs.

If a synthetic overcommit test makes many vCPUs non-resident only through
preemption, ``LPI: doorbell`` may still remain zero.  That is expected: the
doorbell path is meant to cover blocked vCPUs, not every runnable vCPU that has
temporarily been descheduled.
