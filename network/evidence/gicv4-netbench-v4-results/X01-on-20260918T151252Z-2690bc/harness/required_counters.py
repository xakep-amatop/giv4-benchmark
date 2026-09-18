"""Require complete standard Xen snapshots for the full fixed-network runner.

These counters exist in both matched builds and remain active with
gic_bench_counters=0. GB diagnostics are optional and are never required here.
The existing backend performs the read-only queries and retains their output.
"""
from functools import wraps
import json
from pathlib import Path


REQUIRED_COUNTERS = (
    'LPI: traps',
    'LPI: doorbell',
    'vgic: vSGI inject via ITS',
    'vgic: SGI send to list',
    'trap: wfi',
    'trap: wfe',
    '#IPIs',
    'vcpu: notify other vcpu',
    'sched: context switches',
    'sched: runs through scheduler',
)


def _missing(values):
    return [name for name in REQUIRED_COUNTERS if name not in (values or {})]


def install_checks(backend):
    """Install idempotent capture/delta checks on netbench's counters module."""
    if getattr(backend, '_required_standard_counters_installed', False):
        return
    original_capture = backend.capture
    original_delta = backend.delta

    @wraps(original_capture)
    def capture(outdir, side, enabled, *args, **kwargs):
        result = original_capture(outdir, side, enabled, *args, **kwargs)
        if result.get('status') == 'ok':
            missing = _missing(result.get('totals'))
            if missing:
                result = dict(result, status='unavailable',
                    error='Missing required standard Xen counters: ' + ', '.join(missing),
                    missing_required_counters=missing)
                # Keep the raw output, attempts, parsed values and query times.
                # Persist the same rejection returned to the controller.
                (Path(outdir) / f'xen-perfc.{side}.json').write_text(
                    json.dumps(result, indent=2) + '\n')
        return result

    @wraps(original_delta)
    def delta(before, after, receiver_bytes):
        problems = {}
        for side, snapshot in (('before', before), ('after', after)):
            if snapshot.get('status') != 'ok':
                problems[side] = snapshot.get('error') or 'Snapshot is not available'
            else:
                missing = _missing(snapshot.get('totals'))
                if missing:
                    problems[side] = 'Missing required standard Xen counters: ' + ', '.join(missing)
        if problems:
            return dict(status='unavailable',
                reason='Incomplete required Xen counter pair', snapshot_errors=problems)
        # Preserve the backend's boot-ID, reset/wrap and per-CPU checks.
        result = original_delta(before, after, receiver_bytes)
        if result.get('status') == 'ok':
            missing = _missing(result.get('counts'))
            if missing:
                result = dict(result, status='unavailable',
                    reason='Missing required standard Xen counter deltas: ' + ', '.join(missing),
                    missing_required_counters=missing)
        return result

    backend.capture = capture
    backend.delta = delta
    backend._required_standard_counters_installed = True
