#!/usr/bin/env python3
"""Pure parsers and summaries. Never substitutes missing counters with zero."""
from __future__ import annotations
import csv, json, math, re, statistics
from pathlib import Path
import generator_check


def ethtool(text):
    return {m[1].strip(): int(m[2]) for m in re.finditer(r'^\s*([^:\n]+):\s*(\d+)\s*$', text, re.M)}


def irq_queues(text, iface):
    lines = text.splitlines()
    header = next((x.split() for x in lines if re.match(r'^\s*CPU\d+', x)), [])
    cpus = [int(x[3:]) for x in header if re.fullmatch(r'CPU\d+', x)]
    result = {}
    for line in lines:
        m = re.search(re.escape(iface) + r'-Tx-Rx-(\d+)\s*$', line)
        if not m:
            continue
        left, rest = line.split(':', 1)
        vals = rest.split()[:len(cpus)]
        if not cpus or len(vals) != len(cpus) or not all(x.isdigit() for x in vals):
            raise ValueError('Malformed /proc/interrupts ENA row')
        result[int(m[1])] = dict(irq=int(left.strip()), total=sum(map(int, vals)),
                                  per_cpu=dict(zip(cpus, map(int, vals))))
    return result


def cpu_stat(text):
    return {x.split()[0]: list(map(int, x.split()[1:]))
            for x in text.splitlines() if re.match(r'^cpu\d*\s', x)}


def snmp(text):
    out = {}; lines = text.splitlines()
    for i in range(0, len(lines)-1, 2):
        h, v = lines[i].split(), lines[i+1].split()
        if h and v and h[0] == v[0] and len(h) == len(v):
            for k, value in zip(h[1:], v[1:]):
                try:
                    out[h[0].rstrip(':') + '.' + k] = int(value)
                except ValueError:
                    pass
    return out


def midpoint(item):
    return (item['begin'] + item['end']) / 2


def text_file(snap, name):
    f = snap['files'][name]
    if 'text' not in f:
        raise ValueError(f"Missing {name}: {f.get('error')}")
    return f['text']


def cmd_text(snap, name, required=True):
    item = snap['commands'].get(name, {})
    if item.get('rc') == 0:
        return item['stdout']
    if required:
        raise ValueError(f"Missing/failed {name}: {item.get('stderr')}")
    return None


def diff(a, b):
    result = {k: b[k] - a[k] for k in a.keys() & b.keys()}
    # Some inputs include gauges (Tcp.CurrEstab, conntrack availability).
    # Validate monotonicity only for cumulative counters used as metrics.
    return result


def xl_time(text):
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 6 and f[1] == '0':
            return float(f[-1])
    raise ValueError('Cannot parse xl list Dom0 Time(s)')


def cpu_delta(b, a):
    bs, ass = cpu_stat(text_file(b,'procstat')), cpu_stat(text_file(a,'procstat'))
    elapsed = midpoint(a['files']['procstat']) - midpoint(b['files']['procstat'])
    if elapsed <= 0 or a['hz'] != b['hz']:
        raise ValueError('Invalid CPU timebase')
    per_cpu = {}; busy_sum = soft_sum = 0
    for name in sorted(bs.keys() & ass.keys()):
        if name == 'cpu':
            continue
        values = [y-x for x,y in zip(bs[name],ass[name])]
        if any(v < 0 for v in values):
            raise ValueError('CPU counters moved backwards')
        vals = values + [0]*10
        total = sum(vals[:8]) / b['hz']   # guest/guest_nice already included in user/nice
        busy = sum(vals[i] for i in (0,1,2,5,6)) / b['hz']
        soft = vals[6]/b['hz']
        per_cpu[name] = dict(accounted_total_s=total, busy_s=busy, softirq_s=soft,
            accounted_total_to_wall_ratio=total/elapsed, busy_cores=busy/elapsed,
            user_s=vals[0]/b['hz'], system_s=vals[2]/b['hz'], irq_s=vals[5]/b['hz'],
            idle_s=vals[3]/b['hz'], steal_s=vals[7]/b['hz'])
        busy_sum += busy; soft_sum += soft
    return dict(elapsed_s=elapsed, busy_s=busy_sum, softirq_s=soft_sum,
                busy_cores=busy_sum/elapsed, softirq_cores=soft_sum/elapsed, per_cpu=per_cpu,
                suspicious_accounting=any(abs(c['accounted_total_to_wall_ratio']-1) > .10
                                          for c in per_cpu.values()))


def parse_flow(server, client, flow, protocol, duration):
    for who, value in (('server',server),('client',client)):
        if not isinstance(value, dict) or value.get('error') or 'end' not in value:
            raise ValueError(f"{who} failed for flow {flow['id']}: {value.get('error')}")
    # Use receiver's own bytes, never a sum of duplicate --get-server-output reports.
    rx = server['end'].get('sum_received')
    tx = client['end'].get('sum_sent')
    if protocol=='udp':
        rx = rx or server['end'].get('sum')
        tx = tx or client['end'].get('sum')
    if not rx or not tx or float(rx.get('seconds',0)) <= 0 or rx.get('bytes',0) <= 0:
        raise ValueError('Missing receiver/sender final result')
    if float(rx['seconds']) < duration * .85:
        raise ValueError(f"Short/incomplete flow {flow['id']}: {rx['seconds']} seconds")
    conn = server.get('start',{}).get('connected',[])
    if not any(int(c.get('remote_port',-1)) == flow['src_port'] and
               int(c.get('local_port',-1)) == flow['dst_port'] for c in conn):
        raise ValueError('Actual TCP/UDP data tuple differs from discovered flow')
    ret = dict(**flow, receiver_bytes=int(rx['bytes']), receiver_s=float(rx['seconds']),
        receiver_gbps=float(rx['bytes'])*8/float(rx['seconds'])/1e9,
        sender_bytes=int(tx['bytes']), sender_s=float(tx['seconds']),
        retransmits=tx.get('retransmits') if protocol == 'tcp' else None,
        receiver_udp_lost=rx.get('lost_packets') if protocol == 'udp' else None,
        receiver_udp_total=rx.get('packets') if protocol == 'udp' else None,
        client_cpu_util=client['end'].get('cpu_utilization_percent', {}),
        server_cpu_util=server['end'].get('cpu_utilization_percent', {}))
    echoed = client['end'].get('sum_received', {})
    ret['receiver_echo_bytes_match'] = echoed.get('bytes') == rx['bytes']
    return ret


def analyze(run: Path):
    meta = json.loads((run/'meta.json').read_text())
    gen = json.loads((run/'generator.json').read_text())
    db = json.loads((run/'dut.before.json').read_text())
    da = json.loads((run/'dut.after.json').read_text())
    gb, ga = gen['before'], gen['after']
    if db['boot_id'] != da['boot_id'] or gb['boot_id'] != ga['boot_id']:
        raise ValueError('A host rebooted during the run')
    flows = []
    if len(gen['flows']) != len(meta['flows']):
        raise ValueError('Missing generator flow results')
    for f, c in zip(meta['flows'], gen['flows']):
        if c['rc']:
            raise ValueError('Generator client exited non-zero: '+c['stderr'])
        server = json.loads((run/f"server-{f['id']}.json").read_text())
        client = json.loads(c['stdout'])
        flows.append(parse_flow(server, client, f, meta['protocol'], meta['duration']))
    if len(flows) != meta['streams']:
        raise ValueError('Missing flow')
    rx_bytes = sum(x['receiver_bytes'] for x in flows)
    slow_s = max(x['receiver_s'] for x in flows)
    gib = rx_bytes/1024**3
    ethd = diff(ethtool(cmd_text(db,'ethtool')),ethtool(cmd_text(da,'ethtool')))
    ethg = diff(ethtool(cmd_text(gb,'ethtool')),ethtool(cmd_text(ga,'ethtool')))
    rx_counts = {k:v for k,v in ethd.items() if re.fullmatch(r'queue_\d+_rx_cnt',k)}
    if not rx_counts or any(v<0 for v in rx_counts.values()):
        raise ValueError('Missing/reset ENA RX packet counters')
    rx_pkts = sum(rx_counts.values())
    irqb = irq_queues(text_file(db,'interrupts'),meta['interface'])
    irqa = irq_queues(text_file(da,'interrupts'),meta['interface'])
    if irqb.keys() != irqa.keys():
        raise ValueError('IRQ topology changed')
    qrows = []
    for q in sorted(irqb):
        value = irqa[q]['total']-irqb[q]['total']
        if value < 0:
            raise ValueError('IRQ counter reset')
        qrows.append(dict(queue=q, irq=irqb[q]['irq'], irq_delta=value,
             rx_packets=ethd.get(f'queue_{q}_rx_cnt'), tx_packets=ethd.get(f'queue_{q}_tx_cnt'),
             per_cpu={str(c): irqa[q]['per_cpu'][c]-irqb[q]['per_cpu'][c] for c in irqb[q]['per_cpu']}))
    totalirq = sum(x['irq_delta'] for x in qrows)
    irq_elapsed = midpoint(da['files']['interrupts'])-midpoint(db['files']['interrupts'])
    nic_elapsed = midpoint(da['commands']['ethtool'])-midpoint(db['commands']['ethtool'])
    ud = diff(snmp(text_file(db,'snmp')),snmp(text_file(da,'snmp')))
    ug = diff(snmp(text_file(gb,'snmp')),snmp(text_file(ga,'snmp')))
    for values in (ud,ug):
        if any(values.get(k,0)<0 for k in ('Udp.InDatagrams','Udp.InErrors','Udp.RcvbufErrors','Udp.NoPorts','Tcp.RetransSegs')):
            raise ValueError('Cumulative protocol counter moved backwards')
    cpu_d, cpu_g = cpu_delta(db,da), cpu_delta(gb,ga)
    row = dict(profile=meta['profile'], repeat=meta['repeat'], protocol=meta['protocol'],
        receiver_bytes=rx_bytes, receiver_gbps=rx_bytes*8/slow_s/1e9,
        sum_flow_receiver_gbps=sum(x['receiver_gbps'] for x in flows),
        receiver_s_min=min(x['receiver_s'] for x in flows),receiver_s_max=slow_s,
        sender_bytes=sum(x['sender_bytes'] for x in flows),
        rx_packets=rx_pkts, ena_rx_pps_envelope=rx_pkts/nic_elapsed,
        ena_data_irq=totalirq, ena_data_irq_per_s_envelope=totalirq/irq_elapsed,
        packets_per_data_irq=rx_pkts/totalirq if totalirq else None,
        data_irq_per_receiver_gib=totalirq/gib,
        nic_snapshot_elapsed_s=nic_elapsed, irq_snapshot_elapsed_s=irq_elapsed,
        linux_accounted_busy_s_per_gib=cpu_d['busy_s']/gib,
        linux_accounted_busy_cores=cpu_d['busy_cores'],
        generator_linux_busy_cores=cpu_g['busy_cores'],
        generator_cpu_accounting_warning=cpu_g['suspicious_accounting'],
        linux_cpu_accounting_warning=cpu_d['suspicious_accounting'],
        udp_rcvbuf_errors=ud.get('Udp.RcvbufErrors'),udp_in_errors=ud.get('Udp.InErrors'),
        udp_no_ports=ud.get('Udp.NoPorts'),gen_udp_sndbuf_errors=ug.get('Udp.SndbufErrors'),
        tcp_retransmits=sum(f['retransmits'] for f in flows) if all(f['retransmits'] is not None for f in flows) else None,
        dom0_cpu_seconds=None, dom0_cpu_s_per_gib=None, dom0_avg_cpus_envelope=None)
    if meta['protocol']=='udp':
        lost = sum(f['receiver_udp_lost'] for f in flows)
        total = sum(f['receiver_udp_total'] for f in flows)
        row['iperf_udp_loss_pct'] = 100*lost/total if total else None
    if meta['hypervisor']=='xen':
        bt, at = cmd_text(db,'xl-list',False),cmd_text(da,'xl-list',False)
        if bt is not None and at is not None:
            seconds=xl_time(at)-xl_time(bt)
            elapsed=midpoint(da['commands']['xl-list'])-midpoint(db['commands']['xl-list'])
            if seconds<0 or elapsed<=0:
                raise ValueError('Invalid xl CPU deltas')
            row.update(dom0_cpu_seconds=seconds,dom0_cpu_s_per_gib=seconds/gib,
                dom0_avg_cpus_envelope=seconds/elapsed,dom0_cpu_snapshot_elapsed_s=elapsed)
    launch_spread = max(x['launched'] for x in gen['flows'])-min(x['launched'] for x in gen['flows'])
    row['flow_launch_spread_s']=launch_spread
    warnings=[]
    if launch_spread>.25:
        warnings.append('Flow launch spread >250ms; aggregate goodput is an approximation')
    for role,values in (('dut',ethd),('gen',ethg)):
        for k,v in values.items():
            if re.fullmatch(r'queue_\d+_rx_(page_alloc_fail|skb_alloc_fail|dma_mapping_err|empty_rx_ring|bad_desc_num|bad_req_id)',k) and v:
                warnings.append(f'{role} {k}: delta={v}')
    if cpu_d['suspicious_accounting']:
        warnings.append('Linux CPU totals inconsistent with wall time: do not interpret as physical CPU savings')
    for role,delta in (('dut',ethd),('gen',ethg)):
        for name in ('bw_in_allowance_exceeded','bw_out_allowance_exceeded','pps_allowance_exceeded',
                     'conntrack_allowance_exceeded','linklocal_allowance_exceeded'):
            row[role+'_'+name]=delta.get(name)
            if delta.get(name,0)>0:
                warnings.append(role+': '+name+' increased')
    if any(not f['receiver_echo_bytes_match'] for f in flows):
        warnings.append('Server byte count differs from client echo; use server as primary')
    if max(f['receiver_s'] for f in flows)-min(f['receiver_s'] for f in flows)>1:
        warnings.append('Flow durations differ >1s')
    if any(f['receiver_gbps'] < .5*statistics.median(x['receiver_gbps'] for x in flows) for f in flows):
        warnings.append('Per-flow load is unbalanced; inspect flow CPU and raw JSON')
    row['warning_count']=len(warnings)
    # Keep application throughput and generator qualification separate. A completed
    # process is not proof that each sender produced its requested offered load.
    check = generator_check.assess(run)
    row.update(generator_load_status=check['load_status'],
               sender_gbps=check['sender_gbps'], target_sender_gbps=check['target_gbps'],
               sender_min_rate_ratio=check['min_rate_ratio'],
               gen_iperf_max_cpu_pct=check['max_iperf_cpu_pct'])
    if cpu_g['suspicious_accounting']:
        warnings.append('Generator CPU accounting inconsistent with wall time; '
                        'this flag alone does not mean overload')
    for message in check['errors']:
        warnings.append('Generator qualification: ' + message)
    for message in check['warnings']:
        if message not in warnings:
            warnings.append('Generator diagnostic: ' + message)
    row['warning_count']=len(warnings)
    detail=dict(metrics=row, flows=flows, queues=qrows, dut_cpu=cpu_d,gen_cpu=cpu_g,
                dut_ethtool_delta=ethd,gen_ethtool_delta=ethg,dut_snmp_delta=ud,
                gen_snmp_delta=ug,warnings=warnings,generator_check=check)
    (run/'generator-check.json').write_text(json.dumps(check,indent=2)+'\n')
    (run/'analysis.json').write_text(json.dumps(detail,indent=2)+'\n')
    write_csv(run/'metrics.csv',[row]); write_csv(run/'flows.csv',flows)
    return detail


def write_csv(path, rows):
    if not rows:
        return
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with Path(path).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)


def print_run(detail):
    m=detail['metrics']
    print('=== FLOW RESULTS ===',flush=True)
    for f in detail['flows']:
        print(f"flow {f['id']} q{f['queue']} cpu{f['irq_cpu']}/{f['server_cpu']} "
              f"{f['receiver_gbps']:.3f} Gbit/s receiver",flush=True)
    check=detail.get('generator_check',{})
    if check:
        print('=== GENERATOR: per-flow offered-load check ===',flush=True)
        print('generator_load_status:',check['load_status'])
        for f in check['flows']:
            rate=f.get('sender_gbps'); ratio=f.get('rate_ratio'); cpu=f.get('client_cpu_pct')
            fmt=lambda value, precision: 'unavailable' if value is None else f'{value:.{precision}f}'
            print(f"flow {f['id']} generator CPU{f.get('gen_cpu')} "
                  f"sender={fmt(rate,6)} Gbit/s "
                  f"target_ratio={fmt(ratio,4)} iperf_process_CPU={fmt(cpu,2)}%")
        queues=check.get('generator',{}).get('tx_queue_packets',{})
        if queues:
            print('Generator ENA TX packets by queue (includes control traffic): '+
                  ', '.join(f'q{k}={v}' for k,v in sorted(queues.items(),key=lambda p:int(p[0])) if v))
        print('Sender CPU pinning does not guarantee a separate ENA TX queue per flow.')
    print('=== SUMMARY (application goodput; CPU/IRQ explicitly use snapshot envelopes) ===')
    for k in ('generator_load_status','target_sender_gbps','sender_gbps','sender_min_rate_ratio',
              'gen_iperf_max_cpu_pct','generator_cpu_accounting_warning',
              'receiver_gbps','receiver_bytes','tcp_retransmits','iperf_udp_loss_pct',
              'ena_rx_pps_envelope','ena_data_irq_per_s_envelope','packets_per_data_irq',
              'dom0_avg_cpus_envelope','dom0_cpu_s_per_gib','linux_accounted_busy_cores',
              'linux_cpu_accounting_warning','gen_pps_allowance_exceeded','dut_pps_allowance_exceeded',
              'gen_bw_out_allowance_exceeded','dut_bw_in_allowance_exceeded','udp_no_ports'):
        if k in m:
            print(f'{k:40s} {m[k] if m[k] is not None else "unavailable"}')
    for w in detail['warnings']:
        print('WARNING: '+w)


def summarize(session):
    rows=[]
    for run in sorted(Path(session).glob('*/run-*')):
        if (run/'COMPLETE').is_file() and (run/'metrics.csv').is_file():
            with (run/'metrics.csv').open() as f:
                rows+=list(csv.DictReader(f))
    write_csv(Path(session)/'runs.csv',rows)
    accepted=[]; excluded=[]
    for row in rows:
        status=row.get('generator_load_status') or 'UNCHECKED'
        if (row.get('protocol')=='tcp' and status!='FAIL') or status=='PASS':
            accepted.append(row)
        else:
            excluded.append(dict(**row,exclusion_reason='generator_load_'+status))
    # Always write a header even if none qualify, so stale CSV data cannot survive
    # re-running summary on a directory with different completion markers.
    def write_subset(name, data, fields):
        with (Path(session)/name).open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=fields)
            writer.writeheader();writer.writerows(data)
    row_fields=list(dict.fromkeys(k for row in rows for k in row)) or ['profile','repeat','protocol']
    write_subset('load-qualified-runs.csv',accepted,row_fields)
    write_subset('excluded-runs.csv',excluded,row_fields+['exclusion_reason'])
    keys=('sender_gbps','receiver_gbps','tcp_retransmits','ena_rx_pps_envelope','ena_data_irq_per_s_envelope',
          'packets_per_data_irq','dom0_avg_cpus_envelope','dom0_cpu_s_per_gib',
          'linux_accounted_busy_cores','iperf_udp_loss_pct')
    def aggregate(selected):
        summaries=[]
        for profile in sorted({r['profile'] for r in selected}):
            group=[r for r in selected if r['profile']==profile]
            for key in keys:
                vals=[float(r[key]) for r in group if r.get(key) not in ('',None)]
                if vals:
                    summaries.append(dict(profile=profile,metric=key,n=len(vals),
                        median=statistics.median(vals),mean=statistics.mean(vals),
                        minimum=min(vals),maximum=max(vals),stdev=statistics.stdev(vals) if len(vals)>1 else None))
        return summaries
    summaries=aggregate(accepted)
    summary_fields=['profile','metric','n','median','mean','minimum','maximum','stdev']
    write_subset('summary.csv',summaries,summary_fields)
    write_subset('summary-all-runs.csv',aggregate(rows),summary_fields)
    lines=['=== SUITE SUMMARY: UDP load-qualified runs; TCP target-rate check not applicable ===',
           'PASS certifies per-flow average sender rate only, not loss-free RX, steady pacing or valid CPU accounting.',
           f'Completed={len(rows)}; included={len(accepted)}; excluded={len(excluded)}. '
           'All observations remain in runs.csv and summary-all-runs.csv.']
    for row in excluded:
        lines.append(f"EXCLUDED {row['profile']} repeat={row.get('repeat','?')}: "
                     f"{row['exclusion_reason']}")
    for r in summaries:
        lines.append(f"{r['profile']:16s} {r['metric']:36s} n={r['n']} median={r['median']:.6f} "
                     f"min={r['minimum']:.6f} max={r['maximum']:.6f}")
    text='\n'.join(lines)+'\n';(Path(session)/'summary.txt').write_text(text)
    return text
