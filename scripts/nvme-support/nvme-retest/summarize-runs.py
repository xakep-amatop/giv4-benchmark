#!/usr/bin/env python3
"""Summarize explicit run-nvme.py output directories without reading raw fio logs.

Reads only run.json, planned case summary.json/target-irq-evidence.json and
complete.json/failed.json. Emits descriptive per-repeat CSV and per-boot medians;
does not perform significance tests, pool percentiles or infer regressions.
"""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import statistics


METRICS = ['iops', 'bw_bytes', 'total_ios', 'runtime_ms', 'usr_cpu_pct', 'sys_cpu_pct',
           'target_irq_count', 'p99_99_expected_upper_tail_samples'] + [
    f'{latency}_{metric}_ns' for latency in ('slat', 'clat', 'lat')
    for metric in ('mean', 'p50', 'p99', 'p99_99')]
FIELDS = ['run_directory', 'host', 'boot_id', 'block_id', 'mode', 'scenario', 'label',
          'target_serial', 'target_serial_source', 'target_namespace', 'target_bdf', 'target', 'case_directory', 'case',
          'repeat', 'group_index', 'run_status', 'case_status', 'eligible_for_boot_median',
          'exclusion_reasons', 'run_error', 'control_signature', 'iodepth_level',
          'iodepth_submit', 'iodepth_complete', 'target_irq_by_cpu', 'irq_scope'] + METRICS
CONTROL_KEYS = ('cpus', 'irq_cpus', 'hog_cpus', 'observer_cpus', 'size', 'runtime',
                'warmup', 'seed', 'vendor_stats')


def read_json(path):
    try:
        return json.loads(path.read_text()), None
    except FileNotFoundError:
        return None, 'missing: ' + path.name
    except (OSError, ValueError) as exc:
        return None, 'unreadable ' + path.name + ': ' + str(exc)


def number(value):
    return value if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) else None


def percentile(metric, percent):
    values = metric.get('percentile', {}) if isinstance(metric, dict) else {}
    if not isinstance(values, dict):
        return None
    for key, value in values.items():
        try:
            if float(key) == percent:
                return number(value)
        except (TypeError, ValueError):
            continue
    return None


def collect_run(directory):
    directory = directory.resolve()
    run, run_error = read_json(directory / 'run.json')
    complete, complete_error = read_json(directory / 'complete.json')
    failed, failed_error = read_json(directory / 'failed.json')
    complete_exists = (directory / 'complete.json').exists()
    failed_exists = (directory / 'failed.json').exists()
    if complete_exists and failed_exists:
        status = 'conflicting_terminal_markers'
    elif failed_exists:
        status = 'failed'
    elif complete_exists:
        status = ('completed' if isinstance(complete, dict) and
                  complete.get('status') == 'workloads_and_automatic_checks_passed'
                  else 'invalid_completion_marker')
    else:
        status = 'incomplete'
    if not isinstance(run, dict) or not isinstance(run.get('args'), dict) or not isinstance(run.get('plan'), list):
        return [{'run_directory': str(directory), 'run_status': status,
                 'case_status': 'invalid_run_metadata', 'eligible_for_boot_median': False,
                 'exclusion_reasons': run_error or 'run.json requires args object and plan array'}]
    args = run['args']
    identity = run.get('target_identity') if isinstance(run.get('target_identity'), dict) else {}
    verified_serial = identity.get('serial_normalized')
    shared = {'run_directory': str(directory), 'host': run.get('host'), 'boot_id': run.get('boot_id'),
              'block_id': args.get('block_id'), 'mode': args.get('mode'), 'scenario': args.get('scenario'),
              'label': args.get('label'), 'target': identity.get('target_path') or args.get('target'),
              'target_serial': verified_serial or args.get('expected_serial'),
              'target_namespace': identity.get('namespace'), 'target_bdf': identity.get('bdf'),
              'target_serial_source': ('run.target_identity.serial_normalized: verified preflight identity'
                  if verified_serial else 'expected_serial only: legacy/fixture metadata, verified identity unavailable'),
              'run_status': status, 'run_error': failed.get('error') if isinstance(failed, dict) else failed_error if failed_exists else complete_error if complete_exists else None,
              'control_signature': {key: args.get(key) for key in CONTROL_KEYS} | {'ebs_metadata': run.get('ebs_metadata')},
              'irq_scope': 'Case-wide target data IRQs; shared by fio groups, not per-group counts'}
    required = ('host', 'boot_id', 'block_id', 'mode', 'scenario', 'target_serial')
    metadata_errors = ['missing/invalid ' + key for key in required
                       if not isinstance(shared.get(key), str) or not shared[key] or shared[key].startswith('UNAVAILABLE:')]
    if not verified_serial:
        metadata_errors.append('Missing verified target_identity; expected serial is only a label')
    rows = []
    if not run['plan']:
        return [shared | {'case_status': 'empty_plan', 'eligible_for_boot_median': False,
                          'exclusion_reasons': 'No planned case results'}]
    for index, item in enumerate(run['plan'], 1):
        if (not isinstance(item, dict) or not isinstance(item.get('case'), list) or len(item['case']) != 3 or
                not isinstance(item.get('repeat'), int) or item['repeat'] < 1):
            rows.append(shared | {'case_status': 'invalid_plan_entry', 'eligible_for_boot_median': False,
                                  'exclusion_reasons': 'Invalid plan entry ' + str(index)})
            continue
        case = '-'.join(map(str, item['case']))
        # Derive only the producer's simple case-directory format, never a path
        # supplied verbatim by run metadata.
        if not all(str(v).replace('-', '').isalnum() for v in item['case']):
            rows.append(shared | {'case_status': 'invalid_plan_entry', 'eligible_for_boot_median': False,
                                  'exclusion_reasons': 'Unsafe case name in plan'})
            continue
        case_directory = directory / f'{index:03d}-r{item["repeat"]}-{case}'
        summary, summary_error = read_json(case_directory / 'summary.json')
        irq, irq_error = read_json(case_directory / 'target-irq-evidence.json')
        groups = summary.get('groups') if isinstance(summary, dict) else None
        problems = []
        if not isinstance(groups, list) or not groups or not all(isinstance(g, dict) for g in groups):
            problems.append(summary_error or 'summary has no valid groups')
            groups = [{}]
        if not isinstance(irq, dict):
            problems.append(irq_error or 'invalid IRQ evidence')
            irq = {}
        elif not isinstance(irq.get('errors'), list):
            problems.append('IRQ evidence lacks errors array')
        elif irq['errors']:
            problems.extend('IRQ: ' + str(error) for error in irq['errors'])
        total_irqs = number(irq.get('total_irqs'))
        if total_irqs is None or total_irqs <= 0:
            problems.append('No verified target IRQ progress')
        by_cpu = {}
        for irq_item in irq.get('data_irqs', {}).values() if isinstance(irq.get('data_irqs'), dict) else []:
            for cpu, count in irq_item.get('by_cpu', {}).items() if isinstance(irq_item, dict) else []:
                if number(count) is not None:
                    by_cpu[str(cpu)] = by_cpu.get(str(cpu), 0) + count
        for group_index, group in enumerate(groups):
            row = shared | {'case_directory': case_directory.name, 'case': case,
                'repeat': item['repeat'], 'group_index': group_index,
                'target_irq_count': total_irqs, 'target_irq_by_cpu': by_cpu,
                'iops': number(group.get('iops')), 'bw_bytes': number(group.get('bw_bytes')),
                'total_ios': number(group.get('total_ios')), 'runtime_ms': number(group.get('runtime')),
                'usr_cpu_pct': number(group.get('usr_cpu')), 'sys_cpu_pct': number(group.get('sys_cpu')),
                'iodepth_level': group.get('iodepth_level'), 'iodepth_submit': group.get('iodepth_submit'),
                'iodepth_complete': group.get('iodepth_complete')}
            group_problems = problems.copy()
            if row['total_ios'] is None or row['total_ios'] <= 0:
                group_problems.append('No valid completed read count')
            if row['iops'] is None or row['runtime_ms'] is None or row['runtime_ms'] <= 0:
                group_problems.append('Missing/invalid IOPS or runtime')
            row['p99_99_expected_upper_tail_samples'] = row['total_ios'] * .0001 if row['total_ios'] is not None else None
            for latency in ('slat', 'clat', 'lat'):
                metric = group.get(latency + '_ns') or {}
                row[latency + '_mean_ns'] = number(metric.get('mean')) if isinstance(metric, dict) else None
                for label, value in [('p50', 50), ('p99', 99), ('p99_99', 99.99)]:
                    row[latency + '_' + label + '_ns'] = percentile(metric, value)
            row['case_status'] = ('not_run' if not case_directory.exists() else 'invalid_or_incomplete') if group_problems else 'automatic_case_checks_passed'
            exclusions = group_problems + metadata_errors
            if status != 'completed':
                exclusions.append('Run status: ' + status)
            row['exclusion_reasons'] = '; '.join(exclusions)
            row['eligible_for_boot_median'] = not exclusions
            rows.append(row)
    return rows


def boot_medians(rows):
    grouped = {}
    for row in rows:
        if not row.get('eligible_for_boot_median'):
            continue
        identity = {key: row[key] for key in ('host', 'boot_id', 'block_id', 'mode', 'scenario',
                    'target_serial', 'target_namespace', 'target_bdf', 'target', 'case', 'group_index', 'control_signature')}
        key = json.dumps(identity, sort_keys=True)
        grouped.setdefault(key, {'identity': identity, 'rows': []})['rows'].append(row)
    output = []
    for key, group in sorted(grouped.items()):
        values = group['rows']
        metrics = {}
        for metric in METRICS:
            samples = [row[metric] for row in values if number(row.get(metric)) is not None]
            metrics[metric] = {'median': statistics.median(samples) if samples else None,
                               'minimum': min(samples) if samples else None,
                               'maximum': max(samples) if samples else None,
                               'available_repeats': len(samples)}
        output.append(group['identity'] | {'independent_boot_count': 1,
            'included_case_groups': len(values), 'run_directories': sorted({r['run_directory'] for r in values}),
            'repeat_sources': [{'run_directory': r['run_directory'], 'case_directory': r['case_directory'], 'repeat': r['repeat']}
                              for r in values], 'median_of_repeat_values': metrics,
            'depth_distributions_by_repeat': [{'case_directory': r['case_directory'], 'run_directory': r['run_directory'],
                                              'iodepth_level': r['iodepth_level']} for r in values],
            'note': 'Percentile medians summarize per-repeat reported percentiles; they are NOT pooled percentiles. Repeats and multiple runs on this boot are not independent boot replicates.'})
    return {'schema_version': 1, 'boots': output, 'per_repeat_rows': len(rows),
            'excluded_rows': sum(not r.get('eligible_for_boot_median') for r in rows),
            'interpretation': 'Descriptive within-boot summaries only. Automatic completion is not manual comparability approval. No cross-boot pooling, confidence intervals, causal attribution or regression verdict.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs='+', help='Explicit run directories, each containing run.json')
    parser.add_argument('--output', type=Path, required=True, help='Directory for new per-repeat.csv and per-boot-medians.json')
    args = parser.parse_args()
    directories = list(dict.fromkeys(path.resolve() for path in args.runs))
    rows = [row for path in directories for row in collect_run(path)]
    csv_text = io.StringIO()
    writer = csv.DictWriter(csv_text, fieldnames=FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else value
                         for key, value in row.items()})
    result = boot_medians(rows)
    args.output.mkdir(parents=True, exist_ok=True)
    paths = [args.output / 'per-repeat.csv', args.output / 'per-boot-medians.json']
    if any(path.exists() for path in paths):
        parser.error('Refusing to overwrite summary outputs; choose a new --output directory')
    with paths[0].open('x') as stream:
        stream.write(csv_text.getvalue())
    with paths[1].open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(f'{len(rows)} rows; {len(result["boots"])} boot/case/control groups; {result["excluded_rows"]} excluded rows')


if __name__ == '__main__':
    main()
