#!/usr/bin/env python3
"""Read, apply and restore a bounded set of ENA benchmark controls."""
import json, os, re, subprocess, sys
from pathlib import Path

def cmd(*args, optional=False):
    p=subprocess.run(args,text=True,capture_output=True,timeout=15)
    if p.returncode and not optional: raise RuntimeError(' '.join(args)+': '+p.stderr+p.stdout)
    return p.stdout.strip()

def flow_hash_options(iface, protocol):
    """Hash-field introspection is optional; RSS configuration is not."""
    args=('ethtool','-n',iface,'rx-flow-hash',protocol)
    p=subprocess.run(args,text=True,capture_output=True,timeout=15)
    if p.returncode==0:
        # Keep the successful representation compatible with saved contracts.
        return p.stdout.strip()
    if re.search(r'\bOperation not supported\b',p.stderr):
        return dict(status='unsupported',returncode=p.returncode,
                    stdout=p.stdout.strip(),stderr=p.stderr.strip())
    # Permission errors, missing interfaces/tools and other failures remain fatal.
    raise RuntimeError(' '.join(args)+': '+p.stderr+p.stdout)

def rss_parse(text):
    table=[]
    for line in text.splitlines():
        m=re.fullmatch(r'\s*\d+:\s*((?:\d+\s*)+)',line)
        if m: table.extend(map(int,m[1].split()))
    m=re.search(r'RSS hash key:\s*\n\s*([0-9a-fA-F:]+)',text)
    if not table or not m: raise RuntimeError('Cannot read RSS table/key')
    n=max(table)+1
    if table!=[i%n for i in range(len(table))]:
        raise RuntimeError('Only a uniform cyclic RSS table is supported; no settings changed')
    if not re.search(r'toeplitz:\s*on',text): raise RuntimeError('Toeplitz RSS required')
    return dict(key=m[1].lower(),table=table,queues=n)

def coal_parse(text):
    patterns={'adaptive-rx':r'Adaptive RX:\s*(on|off)', 'rx-usecs':r'^rx-usecs:\s*(\d+)', 'tx-usecs':r'^tx-usecs:\s*(\d+)'}
    return {k:re.search(v,text,re.M)[1] for k,v in patterns.items()}

def mask(text): return int(text.strip().replace(',',''),16)
def encode(n):
    s=f'{n:x}';s='0'*((-len(s))%8)+s
    return ','.join(s[i:i+8] for i in range(0,len(s),8))

SYS=('net.core.rmem_max','net.core.wmem_max','net.core.rmem_default','net.core.wmem_default',
     'net.ipv4.tcp_rmem','net.ipv4.tcp_wmem','net.ipv4.tcp_moderate_rcvbuf','net.ipv4.tcp_congestion_control')

def inspect(iface):
    if not re.fullmatch(r'[A-Za-z0-9_.:-]+',iface): raise ValueError('Invalid interface')
    qroot=Path('/sys/class/net',iface,'queues')
    policy={str(p.relative_to(qroot)):str(mask(p.read_text())) if p.name.endswith('cpus') or p.name=='xps_rxqs' else p.read_text().strip()
            for pattern in ('tx-*/xps_cpus','tx-*/xps_rxqs','rx-*/rps_cpus','rx-*/rps_flow_cnt') for p in qroot.glob(pattern)}
    affinities={}
    for line in Path('/proc/interrupts').read_text().splitlines():
        m=re.search(re.escape(iface)+r'-Tx-Rx-(\d+)\s*$',line)
        if m:
            irq=int(line.split(':')[0]);p=Path('/proc/irq',str(irq))
            affinities[m[1]]={'requested':(p/'smp_affinity_list').read_text().strip(),
                              'effective':(p/'effective_affinity_list').read_text().strip()}
    return dict(rss=rss_parse(cmd('ethtool','-x',iface)), coalesce=coal_parse(cmd('ethtool','-c',iface)),
        sysctl={k:' '.join(cmd('sysctl','-n',k).split()) for k in SYS},policy=policy,irq=affinities,
        irqbalance=cmd('systemctl','is-active','irqbalance',optional=True)=='active',
        kernel=cmd('uname','-r'),mtu=Path('/sys/class/net',iface,'mtu').read_text().strip(),
        static={k:'\n'.join(cmd('ethtool',*opts,iface).splitlines()[1:]) for k,opts in
                [('rings',['-g']),('channels',['-l']),('offloads',['-k'])]},
        hashes={p:flow_hash_options(iface,p) for p in ('tcp4','udp4')})

def desired(old, role):
    d=json.loads(json.dumps(old));d['irqbalance']=False
    d['coalesce']={'adaptive-rx':'off','rx-usecs':'0','tx-usecs':'64'}
    d['sysctl'].update({'net.core.rmem_max':'16777216','net.core.wmem_max':'16777216',
                       'net.core.rmem_default':'212992','net.core.wmem_default':'212992'})
    # Preserve TCP auto-tuning settings from the first session, then replay them.
    for k in d['policy']:
        if '/rps_' in k:d['policy'][k]='0'
        if k.endswith('xps_rxqs') and int(d['policy'][k]):
            raise RuntimeError('Nonzero XPS RX-queue policy: refuse to override it')
    if role=='generator':
        cpus=[8,9,10,11];bits=sum(1<<c for c in cpus)
        for i in range(4):
            if f'tx-{i}/xps_cpus' not in d['policy']:raise RuntimeError('Need four generator TX queues')
        for k,v in d['policy'].items():
            if k.endswith('xps_cpus'):
                q=int(k.split('/')[0][3:]);n=int(v)&~bits
                if q<4:n|=1<<cpus[q]
                d['policy'][k]=str(n)
        for q in d['irq']:d['irq'][q]={'requested':str(int(q)%8),'effective':str(int(q)%8)}
    return d

def apply(iface, target, *, restore=False):
    current=inspect(iface)
    for k in ('kernel','static','hashes','mtu'):
        if current[k]!=target[k]:raise RuntimeError('Unchanged prerequisite differs: '+k)
    if current['rss']['queues']!=target['rss']['queues']:raise RuntimeError('RSS queue count differs')
    if set(current['policy'])!=set(target['policy']):raise RuntimeError('Queue policy paths differ')
    if current['irqbalance']:cmd('systemctl','stop','irqbalance')
    rss=target['rss'];cmd('ethtool','-X',iface,'equal',str(rss['queues']),'hfunc','toeplitz','hkey',rss['key'])
    cmd('ethtool','-C',iface,*[s for k,v in target['coalesce'].items() for s in (k,v)])
    for k,v in target['sysctl'].items():cmd('sysctl','-w',k+'='+v)
    for k,v in target['policy'].items():
        p=Path('/sys/class/net',iface,'queues',k)
        p.write_text((encode(int(v)) if p.name.endswith('cpus') or p.name=='xps_rxqs' else v)+'\n')
    irqmap={}
    for line in Path('/proc/interrupts').read_text().splitlines():
        m=re.search(re.escape(iface)+r'-Tx-Rx-(\d+)\s*$',line)
        if m:irqmap[m[1]]=int(line.split(':')[0])
    if set(irqmap)!=set(target['irq']):raise RuntimeError('ENA IRQ queues differ')
    for q,v in target['irq'].items():Path('/proc/irq',str(irqmap[q]),'smp_affinity_list').write_text(v['requested']+'\n')
    if target['irqbalance']:cmd('systemctl','start','irqbalance')
    actual=inspect(iface)
    if restore:
        # A broad affinity mask does not require the previous effective CPU to be selected.
        for q in actual['irq']:actual['irq'][q]['effective']=target['irq'][q]['effective']
    if actual!=target:
        raise RuntimeError('Readback differs: '+','.join(k for k in target if actual.get(k)!=target[k]))
    return actual

def main():
    os.environ['LC_ALL']='C'
    action,iface=sys.argv[1:3]
    if action=='inspect':result=inspect(iface)
    else:
        if os.geteuid()!=0:raise RuntimeError('Root required')
        result=apply(iface,json.load(sys.stdin),restore=action=='restore')
    print(json.dumps(result))

if __name__=='__main__':
    try:main()
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
