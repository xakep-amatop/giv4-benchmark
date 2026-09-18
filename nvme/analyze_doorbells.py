#!/usr/bin/env python3
"""Independent counter audit using only the selected raw records in this package."""
import csv, hashlib, json, re, statistics
from collections import defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parent
NV=json.loads((ROOT/'data/nvme.json').read_text())
NAMES=('LPI: traps','LPI: doorbell','#IPIs','trap: wfi','vcpu: notify other vcpu',
       'sched: context switches','sched: runs through scheduler','vgic: SGI send to list','vgic: vSGI inject via ITS')

def parse(path):
    result={}
    for m in re.finditer(r'^(.+?)\s+T=\s*(\d+)([^\n]*)$',path.read_text(),re.M):
        name=m[1].strip()
        if name not in NAMES:continue
        total=int(m[2]);v=list(map(int,m[3].split()))
        if v:assert len(v)==16 and sum(v)==total,(path,name)
        result[name]={'total':total,'cpu':v or ([0]*16 if total==0 else None)}
    return result

def main():
    runs={r['run']:r for r in NV['runs']};rows=[];group=defaultdict(list)
    for case in NV['cases']:
        p=ROOT/case['source'];raw=json.loads(p.read_text());assert hashlib.sha256(p.read_bytes()).hexdigest()==case['source_sha256']
        reads=[j['read'] for j in raw['jobs']];ios=sum(r['total_ios'] for r in reads)
        assert ios==case['ios'] and abs(sum(r['iops'] for r in reads)-case['iops'])<1e-6
        b=parse(p.parent/'before/xenperf.stdout');a=parse(p.parent/'after/xenperf.stdout')
        delta={};percpu={}
        for name in NAMES:
            if name not in a or name not in b:continue
            delta[name]=a[name]['total']-b[name]['total'];assert delta[name]>=0,(p,name)
            if a[name]['cpu'] is not None and b[name]['cpu'] is not None:
                percpu[name]=[v-u for u,v in zip(b[name]['cpu'],a[name]['cpu'])]
                assert min(percpu[name])>=0 and sum(percpu[name])==delta[name]
        assert delta['LPI: traps']==case['lpi_traps'] and delta['LPI: doorbell']==case['lpi_doorbell'] and delta['#IPIs']==case['ipi']
        if case['mode']=='on':assert percpu['LPI: traps']==percpu['LPI: doorbell']
        rb=runs[case['run']];vcpu=int(rb['worker_vcpu']);vcpu_rows=(ROOT/rb['source']).parent/'facts/xl-vcpu-list.stdout'
        pins={int(s[2]):int(s[6]) for line in vcpu_rows.read_text().splitlines() if (s:=line.split()) and s[0]=='Domain-0'}
        pcpu=pins[vcpu]
        ends=[json.loads((p.parent/side/'end.json').read_text())['monotonic_ns'] for side in ('before','after')]
        seconds=(ends[1]-ends[0])/1e9;assert abs(seconds-case['snapshot_window_s'])<1e-6
        db=delta['LPI: doorbell'];wdb=percpu['LPI: doorbell'][pcpu]
        row={k:case[k] for k in ('run','family','mode','block','case','qd_per_job','total_qd','iops','ios')}
        row.update(worker_vcpu=vcpu,worker_pcpu=pcpu,window_s=seconds,counts=delta,per_cpu=percpu,
          doorbell_per_io=db/ios,doorbell_per_snapshot_s=db/seconds,
          worker_doorbells=wdb,worker_doorbell_pct=100*wdb/db if db else None,
          worker_wfi=percpu['trap: wfi'][pcpu],worker_context_switches=percpu['sched: context switches'][pcpu],
          residual_lpi_traps=delta['LPI: traps']-db,
          before_source=str((p.parent/'before/xenperf.stdout').relative_to(ROOT)),
          after_source=str((p.parent/'after/xenperf.stdout').relative_to(ROOT)))
        rows.append(row);group[(case['family'],case['block'],case['qd_per_job'],case['mode'])].append(row)
    med=[]
    for (family,block,qd,mode),rs in sorted(group.items()):
        m=dict(family=family,block=block,qd=qd,mode=mode,n=len(rs))
        for k in ['window_s','doorbell_per_io','doorbell_per_snapshot_s','worker_doorbells','worker_doorbell_pct','worker_wfi','worker_context_switches']:
            vals=[r[k] for r in rs if r[k] is not None]
            m[k]=dict(median=statistics.median(vals),min=min(vals),max=max(vals)) if vals else None
        for k in NAMES:
            vals=[r['counts'][k] for r in rs if k in r['counts']]
            if vals:m[k]=dict(median=statistics.median(vals),min=min(vals),max=max(vals))
        med.append(m)
    validation={'cases':len(rows),'counter_pairs':len(rows),'negative_deltas':0,
      'on_cases':sum(r['mode']=='on' for r in rows),
      'on_traps_equal_doorbell':sum(r['mode']=='on' and r['residual_lpi_traps']==0 for r in rows),
      'off_cases_with_zero_doorbell':sum(r['mode']=='off' and r['counts']['LPI: doorbell']==0 for r in rows)}
    (ROOT/'data/doorbells.json').write_text(json.dumps(dict(cases=rows,groups=med,validation=validation),indent=2)+'\n')
    flat=[]
    for r in rows:
        flat.append({**{k:v for k,v in r.items() if k not in ('counts','per_cpu')},**r['counts']})
    with (ROOT/'data/doorbells.csv').open('w') as f:
        w=csv.DictWriter(f,list(dict.fromkeys(k for r in flat for k in r)));w.writeheader();w.writerows(flat)
    print(json.dumps(validation))
    for m in med:
        if m['mode']=='on':print(m['family'],m['block'],m['qd'],'DB',m['LPI: doorbell']['median'],'/io',round(m['doorbell_per_io']['median'],4),'worker%',round(m['worker_doorbell_pct']['median'],3),'WFI',m['worker_wfi']['median'],'CS',m['worker_context_switches']['median'])

if __name__=='__main__':main()
