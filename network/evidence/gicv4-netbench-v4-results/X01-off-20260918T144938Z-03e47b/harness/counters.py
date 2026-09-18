#!/usr/bin/env python3
"""Read Xen perfc with xenperf, never via debug keys and never reset counters.
Raw stdout/stderr are retained. Missing counters are unavailable, not zero.
Unlabelled vectors are kept as values; only known per-CPU counters are mapped.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, time
from pathlib import Path
from agent import execute

INTERESTING = ('LPI: traps', 'LPI: doorbell', 'vgic: vSGI inject via ITS',
    'vgic: SGI send to list', 'trap: wfi', 'trap: wfe', '#IPIs',
    'vcpu: notify other vcpu', 'sched: context switches',
    'sched: runs through scheduler')
PER_CPU_NAMES = set(INTERESTING) - {'vgic: vSGI inject via ITS'}
# Support standard xenperf and the bracket-labelled output used by some builds.
BRACKET = re.compile(r'^\s*(?:\(XEN\)\s*)?(.+?)\s+TOTAL\[\s*(\d+)\s*\](.*)$', re.I)
NAMED_TOTAL = re.compile(r'^\s*(.+?)\s+(?:(?:total|T)\s*[:=]?\s*)(\d+)(.*)$', re.I)
PLAIN = re.compile(r'^\s*(.+?\S)\s{2,}(\d+)(.*)$')
COLON = re.compile(r'^\s*(.+\S)\s*:\s*(\d+)(.*)$')
CPU = re.compile(r'CPU\s*(\d+)\s*(?:\[|:|=)\s*(\d+)\s*\]?', re.I)
ARRAY = re.compile(r'(?:ARR|ARRAY)\s*(\d+)\s*(?:\[|:|=)\s*(\d+)\s*\]?', re.I)


def parse(text, nr_cpus=None):
    totals, per_cpu, vectors = {}, {}, {}
    current = None
    for line in text.splitlines():
        if not line.strip():
            continue
        explicit = BRACKET.match(line) or NAMED_TOTAL.match(line)
        m = explicit or PLAIN.match(line) or COLON.match(line)
        if m and not explicit and m[3].strip() and re.fullmatch(r'\d+(?:[\s,]+\d+)*', m[3].strip()):
            # A bare vector may contain per-CPU values with no total. Never
            # mistake its first element for a total; query non-full output.
            raise ValueError('Ambiguous unlabelled full vector; use xenperf summary')
        # A pure vector continuation is never the start of a named counter.
        if m and not re.fullmatch(r'[\d\s\[\](),]+', m[1]) and not CPU.match(m[1]):
            name = m[1].strip().removeprefix('(XEN)').strip()
            if name.lower().startswith(('usage', 'number of', 'xen performance', 'total counters')):
                continue
            if name in totals:
                raise ValueError('Duplicate counter name in xenperf output: '+name)
            current = name
            totals[name] = int(m[2]); per_cpu[name] = {}; vectors[name] = {}
            rest = m[3]
        else:
            rest = line
        if current is None:
            continue
        for c, v in CPU.findall(rest):
            per_cpu[current][str(int(c))] = int(v)
        for i, v in ARRAY.findall(rest):
            vectors[current][str(int(i))] = int(v)
        # xenperf -f may print a numeric vector in parentheses / a continuation.
        stripped = rest.strip().strip('()[]').strip()
        if stripped and re.fullmatch(r'\d+(?:[\s,]+\d+)*', stripped):
            vals = [int(x) for x in re.split(r'[\s,]+', stripped)]
            begin = len(vectors[current])
            vectors[current].update({str(begin+i):v for i,v in enumerate(vals)})
    if not totals or not any(k in totals for k in ('trap: wfi', 'sched: context switches', '#IPIs', 'LPI: traps')):
        raise ValueError('Unrecognized xenperf format; raw output retained; no zero values fabricated')
    if nr_cpus:
        for name in PER_CPU_NAMES & totals.keys():
            vals = vectors.get(name, {})
            if not per_cpu[name] and len(vals) == nr_cpus and sum(vals.values()) == totals[name]:
                per_cpu[name] = vals.copy()
    return totals, per_cpu, vectors


def capture(outdir: Path, side: str, enabled: bool, binary='xenperf', nr_cpus=None, timeout=10):
    result = dict(status='skipped', side=side, capture_begin=time.monotonic(), backend='xenperf')
    raw = ''; stderr = ''; attempts = []
    if enabled:
        try:
            executable = shutil.which(binary) if '/' not in binary else binary
            if not executable or not Path(executable).is_file():
                raise RuntimeError('xenperf not found; set XENPERF to its installed path')
            result['query_begin'] = time.monotonic()
            r = execute([executable, '-f'], timeout)
            attempts.append(r)
            full_parse_error = None
            parsed = None
            if r['rc'] == 0:
                try:
                    parsed = parse(r['stdout'], nr_cpus)
                except ValueError as e:
                    full_parse_error = str(e)
            # Fall back to the tool's summary if -f is unsupported or its
            # vector layout is ambiguous. Keep full output; do not invent CPU IDs.
            if full_parse_error or (r['rc'] and re.search(
                    r'usage|invalid option|unknown option|unrecognized option',
                    r['stderr']+r['stdout'], re.I)):
                (outdir/f'xen-perfc.{side}.full.txt').write_text(r['stdout'])
                r = execute([executable], timeout)
                attempts.append(r)
                parsed = None
            result['query_begin'] = r.get('begin', result['query_begin'])
            result['query_end'] = r.get('end', time.monotonic())
            raw = r['stdout']; stderr = r['stderr']
            if r['rc']:
                raise RuntimeError(f'xenperf failed rc={r["rc"]}: {stderr or raw}')
            totals, cpus, values = parsed or parse(raw, nr_cpus)
            if full_parse_error:
                result['full_format_warning'] = full_parse_error
            result.update(status='ok', totals=totals, per_cpu=cpus, values=values,
                boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                raw_sha256=hashlib.sha256(raw.encode()).hexdigest())
        except Exception as e:
            result.update(status='unavailable', error=str(e))
    result['attempts']=attempts
    result['capture_end']=time.monotonic()
    (outdir/f'xen-perfc.{side}.txt').write_text(raw)
    (outdir/f'xen-perfc.{side}.stderr').write_text(stderr)
    (outdir/f'xen-perfc.{side}.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def delta(before, after, receiver_bytes):
    if before.get('status') != 'ok' or after.get('status') != 'ok':
        return dict(status='unavailable', reason='Missing valid before/after xenperf snapshot')
    if before['boot_id'] != after['boot_id']:
        raise ValueError('Perfc boot IDs differ')
    counts, cpu = {}, {}
    for name in sorted(before['totals'].keys() & after['totals'].keys()):
        value=after['totals'][name]-before['totals'][name]
        if value<0:
            raise ValueError('Counter reset or wrap: '+name)
        counts[name]=value; cpu[name]={}
        for c in before['per_cpu'].get(name,{}).keys() & after['per_cpu'].get(name,{}).keys():
            value=after['per_cpu'][name][c]-before['per_cpu'][name][c]
            if value<0: raise ValueError('Per-CPU counter reset: '+name)
            cpu[name][c]=value
    gib=receiver_bytes/1024**3
    bmid=(before['query_begin']+before['query_end'])/2
    amid=(after['query_begin']+after['query_end'])/2
    return dict(status='ok', backend='xenperf', counts=counts, per_cpu=cpu,
        per_receiver_gib={k:v/gib for k,v in counts.items()} if gib else {},
        snapshot_midpoint_interval_s=amid-bmid,
        note='Read-only xenperf query envelope includes setup/drain. Not an atomic global sample or direct/doorbell fraction.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output-dir',required=True); ap.add_argument('--binary',default='xenperf')
    ap.add_argument('--cpus',type=int)
    ns=ap.parse_args();p=Path(ns.output_dir);p.mkdir(parents=True,exist_ok=True)
    r=capture(p,'check',True,ns.binary,ns.cpus)
    print(json.dumps({k:v for k,v in r.items() if k not in ('attempts','values','per_cpu')},indent=2))
    raise SystemExit(0 if r['status']=='ok' else 1)
