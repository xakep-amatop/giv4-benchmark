#!/usr/bin/env python3
"""Recalculate completion tails from the selected raw fio JSON records.

The existing nvme.json supplies only the run index, labels and raw hashes.
All latency measurements below come from fio.json, not saved summary values.
Outputs include contention trials, kept separate from normal reads.
Histogram bounds follow fio stat.h (FIO_IO_U_PLAT_BITS=6).
"""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
THRESHOLD_NS = 20_000_000


def bin_bounds(centre):
    if centre < 128:
        return centre, centre
    width = 1 << (centre.bit_length() - 1 - 6)
    return centre - width // 2, centre + width // 2 - 1


def write_csv(name, rows):
    with (ROOT / 'data' / name).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    index = json.loads((ROOT / 'data/nvme.json').read_text())
    rows = []
    sources = set()
    for case in index['cases']:
        source = case['source']
        assert source not in sources, source
        sources.add(source)
        raw = (ROOT / source).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == case['source_sha256'], source
        result = json.loads(raw)
        row = {k: case[k] for k in ('family', 'mode', 'run', 'case', 'qd_per_job')}
        row.update(source=source, source_sha256=case['source_sha256'],
                   total_ios=0, bin_centres_over_20ms=0,
                   definitely_over_20ms=0, possibly_over_20ms=0,
                   max_clat_ns=0)
        for job in result['jobs']:
            assert not job['error'], (source, job['error'])
            read = job['read']
            clat = read['clat_ns']
            bins = {int(k): v for k, v in clat['bins'].items()}
            assert sum(bins.values()) == clat['N'] == read['total_ios'], source
            row['total_ios'] += read['total_ios']
            row['max_clat_ns'] = max(row['max_clat_ns'], clat['max'])
            for centre, count in bins.items():
                lo, hi = bin_bounds(centre)
                row['bin_centres_over_20ms'] += count if centre > THRESHOLD_NS else 0
                row['definitely_over_20ms'] += count if lo > THRESHOLD_NS else 0
                row['possibly_over_20ms'] += count if hi > THRESHOLD_NS else 0
        rows.append(row)
    rows.sort(key=lambda r: (r['family'], r['mode'], r['source']))
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['family'], row['mode']].append(row)
    summary = []
    for (family, mode), trials in sorted(grouped.items()):
        row = dict(family=family, mode=mode, trials=len(trials))
        for key in ('total_ios', 'bin_centres_over_20ms', 'definitely_over_20ms',
                    'possibly_over_20ms'):
            row[key] = sum(t[key] for t in trials)
        row['max_clat_ns'] = max(t['max_clat_ns'] for t in trials)
        row['max_source'] = next(t['source'] for t in trials
                                 if t['max_clat_ns'] == row['max_clat_ns'])
        summary.append(row)
    write_csv('latency-trials.csv', rows)
    write_csv('latency-tails.csv', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
