#!/usr/bin/env python3
"""Recalculate NVMe performance/CPU tables from raw fio and xl records.

nvme.json supplies the selected paths, labels and OFF/ON pairing. Stored
measurement values are checked against the recalculation, never used as
inputs to it. This is an audit of this fixed dataset, not a test runner.
No PDF, office documents or figures are generated.
"""
import hashlib
import json
import math
import statistics
from collections import Counter
from pathlib import Path
from analyze_latency import write_csv

ROOT = Path(__file__).resolve().parent


def close(a, b):
    assert math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-7), (a, b)


def times(source):
    return {int(s[2]): float(s[5])
            for line in (ROOT / source).read_text().splitlines()
            if (s := line.split()) and s[0] == 'Domain-0'}


def main():
    index = json.loads((ROOT / 'data/nvme.json').read_text())
    rows = []
    for case in index['cases']:
        raw = (ROOT / case['source']).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == case['source_sha256']
        jobs = json.loads(raw)['jobs']
        assert all(j['error'] == 0 for j in jobs)
        reads = [j['read'] for j in jobs]
        ios = sum(r['total_ios'] for r in reads)
        bins = Counter()
        for r in reads:
            bins.update({int(k): v for k, v in r['clat_ns']['bins'].items()})
        assert sum(bins.values()) == ios
        row = {k: case[k] for k in ('family', 'mode', 'run', 'case', 'qd_per_job', 'source')}
        row.update(ios=ios, iops=sum(r['iops'] for r in reads),
                   mean_clat_us=sum(r['clat_ns']['mean'] * r['total_ios'] for r in reads) / ios / 1000,
                   max_clat_us=max(r['clat_ns']['max'] for r in reads) / 1000)
        for numerator, denominator, key in [(99, 100, 'p99_clat_us'),
                                            (999, 1000, 'p999_clat_us'),
                                            (9999, 10000, 'p9999_clat_us')]:
            target = (ios * numerator + denominator - 1) // denominator
            cumulative = 0
            for centre, count in sorted(bins.items()):
                cumulative += count
                if cumulative >= target:
                    row[key] = centre / 1000
                    break
        for key in ('ios', 'iops', 'mean_clat_us', 'max_clat_us',
                    'p99_clat_us', 'p999_clat_us', 'p9999_clat_us'):
            close(row[key], case[key])
        rows.append(row)
    comparisons = []
    for pair in index['comparisons']:
        row = {k: pair[k] for k in ('family', 'block', 'qd_per_job')}
        for metric in ('iops', 'mean_clat_us', 'p99_clat_us', 'p999_clat_us', 'p9999_clat_us'):
            for mode in ('off', 'on'):
                values = [r[metric] for r in rows
                          if r['run'] == pair[mode + '_run'] and r['qd_per_job'] == pair['qd_per_job']]
                assert len(values) == pair['n_per_mode']
                key = mode + '_' + metric
                row[key] = statistics.median(values)
                close(row[key], pair[key])
            key = metric + '_delta_pct'
            row[key] = 100 * (row['on_' + metric] / row['off_' + metric] - 1)
            close(row[key], pair[key])
        comparisons.append(row)
    cpu = []
    runs = {r['run']: r for r in index['runs']}
    for saved in index['suite_cpu']:
        run = runs[saved['run']]
        before, after = times(saved['before_source']), times(saved['after_source'])
        assert before.keys() == after.keys()
        worker = int(run['worker_vcpu'])
        row = {k: saved[k] for k in ('run', 'family', 'mode', 'before_source', 'after_source')}
        row.update(worker_s=after[worker] - before[worker],
                   dom0_s=sum(after[k] - before[k] for k in before),
                   measured_ios=sum(r['ios'] for r in rows if r['run'] == saved['run']),
                   warmup_ios=sum(j['read']['total_ios']
                                  for p in (ROOT / run['source']).parent.glob('*/warmup.json')
                                  for j in json.loads(p.read_text())['jobs']))
        for kind in ('dom0', 'worker'):
            row[kind + '_us_per_io'] = row[kind + '_s'] * 1e6 / (row['measured_ios'] + row['warmup_ios'])
        for key in ('worker_s', 'dom0_s', 'measured_ios', 'warmup_ios',
                    'dom0_us_per_io', 'worker_us_per_io'):
            close(row[key], saved[key])
        cpu.append(row)
    write_csv('recalculated-performance-trials.csv', rows)
    write_csv('recalculated-performance-comparisons.csv', comparisons)
    write_csv('recalculated-sweep-cpu.csv', cpu)
    print(f'PASS: {len(rows)} raw fio trials, {len(comparisons)} comparisons, {len(cpu)} CPU intervals')


if __name__ == '__main__':
    main()
