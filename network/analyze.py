#!/usr/bin/env python3
"""Recalculate the selected Xen and native measurements from raw evidence."""
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import statistics as st
from decimal import Decimal

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT/'evidence/gicv4-netbench-v4-results'
MODES = ('base','off','on','native')
COUNTERS = ('LPI: traps','LPI: doorbell','#IPIs','vcpu: notify other vcpu',
            'trap: wfi','trap: wfe','sched: context switches','sched: runs through scheduler',
            'vgic: SGI send to list','vgic: vSGI inject via ITS')
CPU_COUNTERS = set(COUNTERS)-{'vgic: vSGI inject via ITS'}
BUILDS = {'base':'a23d807fbb76d697f1c678bb3ba9f676358e350b',
          'off':'b5ef836ffc2ec08250ade01177b941be157a0eef','on':'b5ef836ffc2ec08250ade01177b941be157a0eef'}
CHECKS = 0


def read(p): return json.loads(p.read_text())
def mid(x): return (x['begin']+x['end'])/2
def eq(a,b):
    global CHECKS
    assert math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-7),(a,b)
    CHECKS += 1


def eth(x):
    r=x['commands']['ethtool'];assert r['rc']==0
    return {k:int(v) for k,v in re.findall(r'^\s*(\S+):\s*(\d+)\s*$',r['stdout'],re.M)}


def snmp(text):
    lines=text.splitlines();out={}
    for i in range(0,len(lines),2):
        a,b=lines[i].split(),lines[i+1].split();assert a[0]==b[0] and len(a)==len(b)
        out.update({a[0].rstrip(':')+'.'+k:int(v) for k,v in zip(a[1:],b[1:])})
    return out


def irqs(x,iface):
    text=x['files']['interrupts']['text'];cpus=re.findall(r'CPU(\d+)',text.splitlines()[0]);out={}
    for line in text.splitlines()[1:]:
        m=re.search(re.escape(iface)+r'-Tx-Rx-(\d+)\s*$',line)
        if m:
            values=line.split(':',1)[1].split()
            out[int(m[1])]=dict(zip(cpus,map(int,values[:len(cpus)])))
    assert len(out)==16
    return out


def cpu_time(x):
    r=x['commands']['xl-list'];assert r['rc']==0
    rows=[s.split() for s in r['stdout'].splitlines() if s.startswith('Domain-0 ')]
    assert len(rows)==1 and rows[0][1]=='0'
    return Decimal(rows[0][-1])


def vcpus(x):
    r=x['commands']['xl-vcpu'];assert r['rc']==0
    rows={}
    for line in r['stdout'].splitlines():
        f=line.split()
        if len(f)>=7 and f[1]=='0' and f[2].isdigit():
            assert f[6]==f[2],line
            rows[int(f[2])]=Decimal(f[5])
    assert set(rows)==set(range(16))
    return rows


def perfc(path,side):
    raw=(path/f'xen-perfc.{side}.txt').read_text();saved=read(path/f'xen-perfc.{side}.json')
    assert saved['status']=='ok' and saved['raw_sha256']==hashlib.sha256(raw.encode()).hexdigest()
    parsed={}
    for line in raw.splitlines():
        m=re.fullmatch(r'\s*(.+?)\s+T=\s*(\d+)\s*(.*?)\s*',line)
        if m:
            k=m[1];assert k not in parsed
            value=int(m[2]);vector=list(map(int,m[3].split())) if m[3] else []
            if vector:assert sum(vector)==value
            eq(value,saved['totals'][k])
            parsed[k]=(value,vector)
    assert set(COUNTERS)<=set(parsed)
    return parsed,saved


def audit_errors(before,after,edelta):
    out={k:v for k,v in edelta.items() if re.search(r'allowance_exceeded|drop|error|_err$|queue_stop|missed_tx|tx_timeout|linearize_failed|bad_req_id',k)}
    b,a=snmp(before['files']['snmp']['text']),snmp(after['files']['snmp']['text'])
    for k in ('Udp.RcvbufErrors','Udp.InErrors','Udp.SndbufErrors','Udp.NoPorts'):
        out[k]=a[k]-b[k]
    for side in ('rx','tx'):
        b=json.loads(before['commands']['link']['stdout'])[0]['stats64'][side]
        a=json.loads(after['commands']['link']['stdout'])[0]['stats64'][side]
        for k in ('dropped','errors'):out['link.'+side+'.'+k]=a[k]-b[k]
    b=[[int(v,16) for v in l.split()] for l in before['files']['softnet']['text'].splitlines()]
    a=[[int(v,16) for v in l.split()] for l in after['files']['softnet']['text'].splitlines()]
    for i,key in ((1,'drop'),(2,'time_squeeze')):out['softnet.'+key]=sum(v[i] for v in a)-sum(v[i] for v in b)
    b={(x.get('kind'),x.get('handle'),x.get('parent')):x for x in json.loads(before['commands']['qdisc']['stdout'])}
    for x in json.loads(after['commands']['qdisc']['stdout']):
        old=b[x.get('kind'),x.get('handle'),x.get('parent')]
        for key in ('drops','overlimits','ecn_mark'):
            if key in x and key in old:out['qdisc.'+str(x.get('parent','root'))+'.'+key]=x[key]-old[key]
    assert all(v>=0 for v in out.values()),out
    return out


def write_csv(name,rows):
    fields=list(dict.fromkeys(k for r in rows for k,v in r.items() if not isinstance(v,(dict,list))))
    with (ROOT/name).open('w',newline='') as f:
        w=csv.DictWriter(f,fields,extrasaction='ignore');w.writeheader();w.writerows(rows)


def main():
    trials,flows,sessions,counter_rows=[],[],[],[]
    control_checks=sender_intervals=bad_intervals=counter_snapshots=0
    for session in sorted(EVIDENCE.iterdir()):
        state=read(session/'session.json');assert state['status']=='complete'
        native=state['hypervisor']=='baremetal';mode='native' if native else session.name.split('-')[1]
        plan=read(session/('native-plan.json' if native else 'xen-plan.json'))['trials']
        assert len(plan)==(18 if native else 24)
        contract=read(session/'network-contract.json')
        contract_hash=(session/'network-contract.sha256').read_text().strip()
        assert contract_hash==hashlib.sha256((session/'network-contract.json').read_bytes()).hexdigest()
        if not native:
            info=dict(re.findall(r'^(\w+)\s*:\s*(.*)$',(session/'xl-info.txt').read_text(),re.M))
            assert info['build_id']==BUILDS[mode] and info['nr_cpus']=='16'
        else:info={}
        local=[]
        archived=read(session/'xen-summary.json')['trials'] if not native else None
        for case in plan:
            path=session/case['profile']/f'run-{case["run_number"]:02d}'
            assert (path/'COMPLETE').exists() and not (path/'FAILED.txt').exists() and not (path/'CONTROLS_INVALID').exists()
            assert read(path/('native-case.json' if native else 'xen-case.json'))==case
            meta,a=read(path/'meta.json'),read(path/'analysis.json');m=a['metrics']
            udp=meta['protocol']=='udp';n=case['streams'];total=int(case['aggregate_rate'][:-1]) if udp else None
            assert meta['duration']==30 and len(meta['flows'])==n
            if udp:
                assert meta['config']['UDP_LENGTH']==64 and int(meta['config']['UDP_RATE'][:-1])*n==total
                assert (path/'LOAD_VALID').exists() and a['generator_check']['load_status']=='PASS'
            assert a['generator_check']['evidence_status']=='VALID'
            base_map=contract['flows']['udp64-rx-8' if udp else 'tcp-rx-4'][:n]
            assert [{k:v for k,v in f.items() if k!='irq'} for f in meta['flows']]==base_map
            before,after=read(path/'dut.before.json'),read(path/'dut.after.json')
            generator=read(path/'generator.json');gb,ga=generator['before'],generator['after']
            assert before['boot_id']==after['boot_id'] and gb['boot_id']==ga['boot_id']
            row=dict(mode=mode,session=session.name,path=str(path.relative_to(ROOT)),profile=case['profile'],
                aggregate_mbit=total,streams=n,repeat=case['case_repeat'],run_number=case['run_number'],
                dut_boot=before['boot_id'],generator_boot=gb['boot_id'],qualified=False)
            for role in ('dut','generator'):
                b=read(session/f'{role}-fixed-{case["profile"]}-{case["run_number"]}-before.json')
                z=read(session/f'{role}-fixed-{case["profile"]}-{case["run_number"]}-after.json')
                assert b==z
                expected=json.loads(json.dumps(contract['controls'][role]))
                if role=='dut' and not udp:
                    for key,value in expected['policy'].items():
                        if key.endswith('xps_cpus'):
                            q=int(key.split('/')[0][3:]);bits=int(value)&~255
                            for f in base_map:
                                if f['queue']==q:bits |= 1<<f['server_cpu']
                            expected['policy'][key]=str(bits)
                assert b==expected,(mode,case['profile'],role,[k for k in b if b[k]!=expected.get(k)])
                control_checks+=2
            ff=[]
            for f in meta['flows']:
                c,s=read(path/f'client-{f["id"]}.json'),read(path/f'server-{f["id"]}.json')
                assert not c.get('error') and not s.get('error') and c['start']['cookie']==s['start']['cookie']
                tx,rx=c['end']['sum_sent'],s['end']['sum_received']
                assert c['end']['sum_received']['bytes']==rx['bytes']
                assert tx['seconds']>=29.9 and rx['seconds']>=29.9
                item=dict(mode=mode,profile=case['profile'],aggregate_mbit=total,repeat=case['case_repeat'],
                    **f,sender_bytes=tx['bytes'],sender_seconds=tx['seconds'],receiver_bytes=rx['bytes'],receiver_seconds=rx['seconds'],
                    sender_gbps=tx['bytes']*8/tx['seconds']/1e9,receiver_gbps=rx['bytes']*8/rx['seconds']/1e9,
                    sender_cpu_pct=c['end']['cpu_utilization_percent']['host_total'],receiver_cpu_pct=s['end']['cpu_utilization_percent']['host_total'],
                    tcp_retransmits=tx.get('retransmits'))
                if udp:
                    eq(rx['bytes']/64+rx['lost_packets'],rx['packets'])
                    assert abs(item['sender_gbps']/(total/n/1000)-1)<=.02
                    item.update(lost_packets=rx['lost_packets'],sequence_packets=rx['packets'],
                        reported_loss_pct=100*rx['lost_packets']/rx['packets'],
                        datagram_gap=tx['bytes']//64-rx['bytes']//64,
                        count_shortfall_pct=100*(tx['bytes']-rx['bytes'])/tx['bytes'],
                        sender_minus_sequence=tx['bytes']//64-rx['packets'])
                    for interval in c['intervals']:
                        v=interval['sum'];ratio=v['bytes']*8/v['seconds']/(total*1e6/n)
                        sender_intervals+=1;bad_intervals+=abs(ratio-1)>.02
                ff.append(item)
            received=sum(f['receiver_bytes'] for f in ff);sent=sum(f['sender_bytes'] for f in ff)
            gib=received/2**30;elapsed=max(f['receiver_seconds'] for f in ff)
            row.update(receiver_gbps=received*8/elapsed/1e9,receiver_bytes=received,sender_bytes=sent,
                receiver_seconds=elapsed,sender_gbps=sum(f['sender_gbps'] for f in ff),
                tcp_retransmits=sum(f['tcp_retransmits'] or 0 for f in ff) if not udp else None)
            for key in ('receiver_gbps','receiver_bytes','sender_bytes'):
                eq(row[key],m[key])
            if udp:
                lost=sum(f['lost_packets'] for f in ff);sequence=sum(f['sequence_packets'] for f in ff)
                row.update(receiver_mpps=received/64/elapsed/1e6,reported_loss_pct=100*lost/sequence,
                    lost_packets=lost,sequence_packets=sequence,count_shortfall_pct=100*(sent-received)/sent,
                    datagram_gap=sent//64-received//64,sender_minus_sequence=sent//64-sequence)
                eq(row['reported_loss_pct'],m['iperf_udp_loss_pct'])
            else:eq(row['tcp_retransmits'],m['tcp_retransmits'])
            be,ae,bge,age=eth(before),eth(after),eth(gb),eth(ga)
            de={k:ae[k]-v for k,v in be.items()};ge={k:age[k]-v for k,v in bge.items()}
            rxq={int(re.search(r'\d+',k)[0]):v for k,v in de.items() if re.fullmatch(r'queue_\d+_rx_cnt',k)}
            txq={int(re.search(r'\d+',k)[0]):v for k,v in ge.items() if re.fullmatch(r'queue_\d+_tx_cnt',k)}
            rxpkts,txpkts=sum(rxq.values()),sum(txq.values())
            irq_b,irq_a=irqs(before,meta['interface']),irqs(after,meta['interface'])
            irq={q:{cpu:irq_a[q][cpu]-v for cpu,v in vals.items()} for q,vals in irq_b.items()}
            assert all(v>=0 for vals in irq.values() for v in vals.values())
            for f in meta['flows']:assert sum(v for cpu,v in irq[f['queue']].items() if int(cpu)!=f['irq_cpu'])==0
            target_rx=sum(rxq[f['queue']] for f in meta['flows'])/rxpkts
            assert target_rx>=.9 and all(rxq[f['queue']]>=1000 for f in meta['flows'])
            outside=sum(v for q,v in txq.items() if q>=n)/txpkts
            tx_ok=outside<=.01 and all(abs(txq[q]/txpkts-1/n)<=.2/n for q in range(n))
            irqtotal=sum(sum(x.values()) for x in irq.values());irqtime=mid(after['files']['interrupts'])-mid(before['files']['interrupts'])
            eq(rxpkts,m['rx_packets']);eq(irqtotal,m['ena_data_irq']);eq(irqtotal/irqtime,m['ena_data_irq_per_s_envelope'])
            row.update(target_rx_share=target_rx,generator_tx_ok=tx_ok,generator_tx_outside_share=outside,
                generator_tx_packets=txq,ena_rx_packets=rxpkts,generator_tx_packets_total=txpkts,
                ena_irq_total=irqtotal,ena_irq_per_s=irqtotal/irqtime,packets_per_irq=rxpkts/irqtotal,
                dut_rx_extra=rxpkts-received//64 if udp else None,generator_tx_extra=txpkts-sent//64 if udp else None)
            errors={}
            for role,b,z,e in (('dut',before,after,de),('generator',gb,ga,ge)):
                errors.update({role+'.'+k:v for k,v in audit_errors(b,z,e).items()})
            row.update(error_nonzero={k:v for k,v in errors.items() if v},audited_error_deltas=len(errors),
                udp_rcvbuf_errors=errors['dut.Udp.RcvbufErrors'],softnet_drops=errors['dut.softnet.drop'],
                softnet_time_squeeze=errors['dut.softnet.time_squeeze'],
                linux_cpu_warning=m['linux_cpu_accounting_warning'],generator_cpu_warning=m['generator_cpu_accounting_warning'])
            if not native:
                cpu=float(cpu_time(after)-cpu_time(before));cputime=mid(after['commands']['xl-list'])-mid(before['commands']['xl-list'])
                bv,av=vcpus(before),vcpus(after)
                row.update(dom0_cpu_seconds=cpu,dom0_cpu_s_per_gib=cpu/gib,dom0_avg_cpus_envelope=cpu/cputime,
                    dom0_vcpu_seconds={str(i):float(av[i]-bv[i]) for i in bv})
                for key in ('dom0_cpu_seconds','dom0_cpu_s_per_gib','dom0_avg_cpus_envelope'):eq(row[key],m[key])
                raw_b,sb=perfc(path,'before');raw_a,sa=perfc(path,'after');counter_snapshots+=2
                assert sb['boot_id']==sa['boot_id']==row['dut_boot']
                delta=read(path/'xen-perfc.delta.json');assert delta['status']=='ok'
                counts={k:raw_a[k][0]-raw_b[k][0] for k in raw_b}
                assert all(v>=0 for v in counts.values())
                for k,v in counts.items():eq(v,delta['counts'][k]);eq(v/gib,delta['per_receiver_gib'][k])
                interval=(sa['query_begin']+sa['query_end']-sb['query_begin']-sb['query_end'])/2
                eq(interval,delta['snapshot_midpoint_interval_s'])
                pcpu={}
                for k in sorted(CPU_COUNTERS):
                    bv=raw_b[k][1] or ([0]*16 if raw_b[k][0]==0 else None)
                    av=raw_a[k][1] or ([0]*16 if raw_a[k][0]==0 else None)
                    assert bv is not None and av is not None and len(bv)==len(av)==16
                    pcpu[k]={str(i):a-b for i,(a,b) in enumerate(zip(av,bv))}
                    assert min(pcpu[k].values())>=0
                    eq(sum(pcpu[k].values()),counts[k])
                    for c,v in delta['per_cpu'][k].items():eq(pcpu[k][c],v)
                row.update(counter_interval_s=interval,xen_counts={k:counts[k] for k in COUNTERS},xen_per_cpu=pcpu,
                    xen_ipis=counts['#IPIs'],xen_ipis_per_gib=counts['#IPIs']/gib,
                    lpi_traps=counts['LPI: traps'],lpi_traps_per_gib=counts['LPI: traps']/gib,
                    doorbells=counts['LPI: doorbell'],doorbells_per_s=counts['LPI: doorbell']/interval,
                    ordinary_lpi_traps=counts['LPI: traps']-counts['LPI: doorbell'])
                row['qualified']=tx_ok
                original=next(x for x in archived if x['profile']==case['profile'] and x['run_number']==case['run_number'])
                assert row['qualified']==original['qualified']
                for k in COUNTERS:
                    counter_rows.append(dict(mode=mode,profile=case['profile'],aggregate_mbit=total,repeat=row['repeat'],
                        counter=k,raw_delta=counts[k],per_receiver_gib=counts[k]/gib,envelope_s=interval,
                        per_s=counts[k]/interval))
            else:row['qualified']=tx_ok
            if udp:assert row['qualified']
            trials.append(row);local.append(row);flows.extend(ff)
        for name in ('fixed-restore-report.json','restore-report.json'):assert not read(session/name).get('errors')
        sessions.append(dict(mode=mode,session=session.name,build_id=info.get('build_id'),
            xen_commandline=info.get('xen_commandline'),dut_boots=sorted({r['dut_boot'] for r in local}),
            generator_boots=sorted({r['generator_boot'] for r in local}),contract_hash=contract_hash,
            qualified=sum(r['qualified'] for r in local),trials=len(local)))
    assert len(trials)==90 and len(flows)==477 and sender_intervals==12960 and not bad_intervals
    assert len({r['generator_boot'] for r in trials})==1
    assert len({s['contract_hash'] for s in sessions if s['mode']!='native'})==1
    assert all(len(s['dut_boots'])==1 for s in sessions)
    assert all(r['xen_per_cpu']['LPI: traps']['0']==r['lpi_traps']
               for r in trials if r['mode'] in ('base','off'))
    assert all(r['doorbells']==r['lpi_traps'] for r in trials if r['mode']=='on')
    # Compute mode differences below without requiring a favourable ON result.
    groups=[]
    keys=('receiver_gbps','receiver_mpps','reported_loss_pct','count_shortfall_pct','dom0_cpu_seconds',
        'dom0_cpu_s_per_gib','dom0_avg_cpus_envelope','xen_ipis','xen_ipis_per_gib','lpi_traps','lpi_traps_per_gib',
        'doorbells','doorbells_per_s','ordinary_lpi_traps','ena_irq_per_s','udp_rcvbuf_errors','softnet_drops',
        'softnet_time_squeeze','tcp_retransmits','sender_gbps','counter_interval_s')
    for mode in MODES:
        for profile,total in dict.fromkeys((r['profile'],r['aggregate_mbit']) for r in trials if r['mode']==mode):
            rs=[r for r in trials if (r['mode'],r['profile'],r['aggregate_mbit'])==(mode,profile,total)]
            assert len(rs)==3
            g=dict(mode=mode,profile=profile,aggregate_mbit=total,n=3,qualified=sum(r['qualified'] for r in rs),stats={})
            for k in keys:
                vals=[r[k] for r in rs if r.get(k) is not None]
                if vals:g['stats'][k]=dict(median=st.median(vals),min=min(vals),max=max(vals),values=vals)
            groups.append(g)
    comparisons=[]
    for num,den in (('on','off'),('on','base'),('off','base')):
        for profile,total in dict.fromkeys((r['profile'],r['aggregate_mbit']) for r in trials if r['mode']=='base'):
            a=next(g for g in groups if (g['mode'],g['profile'],g['aggregate_mbit'])==(num,profile,total))
            b=next(g for g in groups if (g['mode'],g['profile'],g['aggregate_mbit'])==(den,profile,total))
            for key in keys:
                if key in a['stats'] and key in b['stats']:
                    av,bv=a['stats'][key]['median'],b['stats'][key]['median']
                    comparisons.append(dict(comparison=num+'/'+den,profile=profile,aggregate_mbit=total,metric=key,
                        numerator=av,denominator=bv,relative_pct=100*(av/bv-1) if bv else None,difference=av-bv,
                        interpretation='matched UDP' if profile.startswith('udp') else 'descriptive; TX placement differs'))
    result=dict(sessions=sessions,trials=trials,flows=flows,groups=groups,comparisons=comparisons)
    (ROOT/'analysis.json').write_text(json.dumps(result,indent=2)+'\n')
    for name,rows in [('trials.csv',trials),('flows.csv',flows),('comparisons.csv',comparisons),('xen-counters.csv',counter_rows)]:write_csv(name,rows)
    write_csv('xen-per-cpu.csv',[
        dict(mode=r['mode'],profile=r['profile'],aggregate_mbit=r['aggregate_mbit'],
             repeat=r['repeat'],counter=k,pcpu=cpu,count=count)
        for r in trials if r['mode']!='native'
        for k,values in r['xen_per_cpu'].items() for cpu,count in values.items()
    ])
    validation=dict(status='PASS',sessions=4,xen_trials=72,native_trials=18,raw_flow_pairs=len(flows),
        numeric_checks=CHECKS,control_readbacks=control_checks,raw_counter_snapshots=counter_snapshots,
        udp_sender_intervals=sender_intervals,udp_sender_intervals_outside_2pct=bad_intervals,
        qualified_xen_udp=54,tcp_tx_drift=sum(not r['generator_tx_ok'] for r in trials if r['profile'].startswith('tcp')),
        generator_boots=1,matched_xen_contracts=1)
    (ROOT/'validation.json').write_text(json.dumps(validation,indent=2)+'\n')
    print(json.dumps(validation,indent=2))


if __name__=='__main__':main()
