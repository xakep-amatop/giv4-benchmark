#!/usr/bin/env python3
"""Compute measured-window Xen/IRQ/network deltas. Missing/reset counters stay invalid."""
import argparse
import json
from pathlib import Path
import re


def xen(text):
    # xenperf -f emits a cumulative total and per-CPU values on one line.
    return {m[1].strip(): int(m[2]) for m in re.finditer(r'^(.+?)\s+T=\s*(\d+)', text, re.M)}


def interrupts(text):
    lines = text.splitlines()
    if not lines:
        return {}
    ncpu = sum(x.startswith('CPU') for x in lines[0].split())
    result = {}
    for line in lines[1:]:
        match = re.match(r'\s*(\d+):\s+(.*)', line)
        if not match:
            continue
        fields = match[2].split()
        if ncpu and len(fields) >= ncpu and all(s.isdigit() for s in fields[:ncpu]):
            result[match[1] + ':' + ' '.join(fields[ncpu:])] = sum(map(int, fields[:ncpu]))
    return result


def ethtool(text):
    return {m[1].strip(): int(m[2]) for m in re.finditer(r'^\s*([^:\n]+):\s*(\d+)\s*$', text, re.M)}


def delta(before, after):
    rows = {}
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        reason = 'missing' if a is None or b is None else 'reset_or_wrap' if b < a else None
        rows[key] = {'before': a, 'after': b, 'delta': b - a if reason is None else None, 'invalid': reason}
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    a = p.parse_args()
    result = {}
    for case in sorted(a.run.iterdir()):
        if not (case / 'before').is_dir() or not (case / 'after').is_dir():
            continue
        result[case.name] = {}
        for name, parse in [('xenperf.stdout', xen), ('interrupts', interrupts), ('ethtool-stats.stdout', ethtool)]:
            before, after = case / 'before' / name, case / 'after' / name
            if before.exists() and after.exists():
                result[case.name][name] = delta(parse(before.read_text()), parse(after.read_text()))
        command = json.loads((case / 'workload.command.json').read_text())
        result[case.name]['workload_elapsed_s'] = (command['after']['monotonic_ns'] - command['before']['monotonic_ns']) / 1e9
        result[case.name]['scope'] = 'Cumulative snapshot deltas include snapshot/invocation overhead and unrelated host activity; no automatic per-I/O normalization.'
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
