#!/usr/bin/env python3
"""GICv4 network harness v4: bounded processes, exact flow mapping, separate clocks.
Python >= 3.9, Linux. Main controller runs on the DUT as root.
"""
from __future__ import annotations
import argparse, csv, fcntl, hashlib, io, ipaddress, json, math, os, queue, re
import shlex, shutil, signal, socket, subprocess, sys, threading, time, traceback, uuid
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
import agent, counters, metrics

ROOT = Path(__file__).resolve().parent
DEFAULTS = dict(GEN_HOST='', GEN_USER='admin', GEN_IF='ens5', SSH_IDENTITY='', DUT_IF='',
    DUT_IP='', OUTROOT='/root/gicv4-netbench-v4-results', DURATION='30', REPEATS='5', COOLDOWN='10',
    PLACEMENT='colocated', PROFILES='tcp-rx-1,tcp-rx-4', MIN_VCPUS='16',
    TCP_WINDOW='auto', UDP_WINDOW='4M', UDP_RATE='200M', UDP_LENGTH='64',
    UDP_RATE_TOLERANCE_PCT='2',
    SOURCE_PORT='40000', DEST_PORT='9000', DISCOVERY_SECONDS='2', DISCOVERY_ATTEMPTS='32',
    IRQ_CPUS='auto', GEN_CPUS='auto', COALESCE='adaptive', RX_USECS='20', TX_USECS='64',
    PERFC='required', XENPERF='xenperf', RESTORE='1', BUILD_TAG='', COUNTER_SETTLE='0', SOCKET_MAX='16777216')
PROFILES = {
    'tcp-rx-1': ('tcp', 1),
    'tcp-rx-4': ('tcp', 4),
    'tcp-rx-8': ('tcp', 8),
    'udp64-rx-4': ('udp', 4),
    'udp64-rx-8': ('udp', 8),
}


def now_id():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:6]


def save(path, obj):
    Path(path).write_text(json.dumps(obj,indent=2)+'\n')


def snapshot_harness(destination):
    """Manifest the files actually captured, including local edits to the kit."""
    destination=Path(destination);destination.mkdir(exist_ok=True)
    for p in ROOT.iterdir():
        if p.is_symlink() or not p.is_file() or p.name=='MANIFEST.sha256':
            continue
        if p.suffix in ('.py','.sh','.md') or p.name in ('netbench.conf','netbench.conf.example','VERSION','native-reference.json'):
            shutil.copy2(p,destination/p.name)
    (destination/'MANIFEST.sha256').write_text(''.join(
        hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n'
        for p in sorted(destination.iterdir()) if p.is_file() and p.name!='MANIFEST.sha256'))


def mark_generator_load(run, detail):
    """Separate successful execution from a qualified fixed-rate UDP source."""
    status=detail.get('metrics',{}).get('generator_load_status','UNCHECKED')
    marker={'PASS':'LOAD_VALID','FAIL':'LOAD_INVALID'}.get(status,'LOAD_UNRATED')
    text={
        'PASS':'Requested UDP sender load met the recorded qualification checks. '
               'This does not validate all benchmark controls or delivery.\n',
        'FAIL':'Generator load failed qualification; exclude from fixed-rate comparisons. '
               'Raw traffic and diagnostics are retained.\n',
    }.get(status,'Generator fixed-rate UDP load was not rated; see analysis.json.\n')
    errors=detail.get('generator_check',{}).get('errors',[])
    if errors:
        text+='\n'.join(str(e) for e in errors)+'\n'
    (Path(run)/marker).write_text(text)
    return status


def generator_load_counts(session):
    counts={}
    for complete in sorted(Path(session).glob('*/run-*/COMPLETE')):
        try:
            detail=json.loads((complete.parent/'analysis.json').read_text())
            status=detail.get('metrics',{}).get('generator_load_status','UNCHECKED')
        except (OSError,ValueError):
            status='UNCHECKED'
        counts[status]=counts.get(status,0)+1
    return counts


def config_file(path):
    result={}
    if not Path(path).exists():
        return result
    for no, line in enumerate(Path(path).read_text().splitlines(),1):
        line=line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line=line[7:].lstrip()
        m=re.fullmatch(r'([A-Z_][A-Z_0-9]*)\s*=\s*(.*)',line)
        if not m:
            raise ValueError(f'{path}:{no}: expected NAME=value, not executable shell')
        vals=shlex.split(m[2],comments=True)
        if len(vals)>1 or any(x in m[2] for x in ('`','$(')):
            raise ValueError(f'{path}:{no}: use a literal quoted value')
        result[m[1]]=vals[0] if vals else ''
    return result


def load_config(path):
    c=DEFAULTS.copy()
    supplied=config_file(path)
    unknown=set(supplied)-set(DEFAULTS)
    if unknown:
        raise ValueError('Unknown v4 config keys: '+', '.join(sorted(unknown))+'. Import old config, do not copy it wholesale.')
    c.update(supplied)
    # Every recognized environment value wins over the config, including an explicit empty string.
    c.update({k:os.environ[k] for k in DEFAULTS if k in os.environ})
    if 'BENCH_PLACEMENT' in os.environ:
        c['PLACEMENT']=os.environ['BENCH_PLACEMENT']
    if 'BENCH_XEN_COUNTERS' in os.environ:
        c['PERFC']='off' if os.environ['BENCH_XEN_COUNTERS']=='0' else 'required'
    for key,lo,hi in (('DURATION',1,3600),('REPEATS',1,100),('COOLDOWN',0,300),
        ('MIN_VCPUS',1,512),('SOURCE_PORT',1024,64000),('DEST_PORT',1024,65530),
        ('DISCOVERY_SECONDS',1,10),('DISCOVERY_ATTEMPTS',1,64),('UDP_LENGTH',16,65507),
        ('RX_USECS',0,10000),('TX_USECS',0,10000),('SOCKET_MAX',212992,268435456)):
        c[key]=int(c[key])
        if not lo<=c[key]<=hi:
            raise ValueError(f'{key} outside {lo}..{hi}')
    c['COUNTER_SETTLE']=float(c['COUNTER_SETTLE'])
    if not 0<=c['COUNTER_SETTLE']<=10:
        raise ValueError('Invalid COUNTER_SETTLE')
    for key,allowed in (('PLACEMENT',('colocated','split')),('PERFC',('auto','required','off')),
                        ('RESTORE',('0','1')),('COALESCE',('adaptive','fixed','preserve'))):
        if str(c[key]) not in allowed:
            raise ValueError(f'Invalid {key}: {c[key]}')
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?[KMG]?',c['UDP_RATE']):
        raise ValueError('Invalid UDP_RATE')
    c['UDP_RATE_TOLERANCE_PCT']=float(c['UDP_RATE_TOLERANCE_PCT'])
    if not math.isfinite(c['UDP_RATE_TOLERANCE_PCT']) or not 0<=c['UDP_RATE_TOLERANCE_PCT']<=25:
        raise ValueError('UDP_RATE_TOLERANCE_PCT outside 0..25')
    for key in ('TCP_WINDOW','UDP_WINDOW'):
        if not (key == 'TCP_WINDOW' and c[key] == 'auto') and not re.fullmatch(r'[1-9][0-9]*[KMG]?', c[key]):
            raise ValueError('Invalid '+key)
    return c


def hypervisor():
    p=Path('/sys/hypervisor/type')
    return p.read_text().strip() if p.exists() else 'baremetal'


def parse_cpus(value, available):
    if value=='auto':
        return sorted(available)
    out=[]
    for part in value.split(','):
        if '-' in part:
            lo,hi=map(int,part.split('-'));out.extend(range(lo,hi+1))
        else:
            out.append(int(part))
    if not out or len(set(out))!=len(out) or not set(out)<=set(available):
        raise ValueError(f'Invalid CPU list {value}; available={sorted(available)}')
    return out


def kernel_bench_running():
    """Do not touch the old harness while it is running. Exclude our own ancestors."""
    ancestors={os.getpid()};pid=os.getppid()
    while pid>1:
        ancestors.add(pid)
        try:
            pid=int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[1])
        except (OSError,ValueError):
            break
    found=[]
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        pid=int(p.parent.name)
        if pid in ancestors:
            continue
        try:
            args=p.read_bytes().decode(errors='replace').split('\0')
            # Tokens only, not a pasted shell command string.
            names={Path(x).name for x in args if x and '\n' not in x and len(x)<256}
            if names & {'netbench.sh','netbench.py'}:
                found.append(pid)
        except OSError:
            pass
    return found


class Controller:
    def __init__(self,c):
        self.c=c; self.hv=hypervisor(); self.local_cpus=sorted(os.sched_getaffinity(0))
        self.session=None;self.restore_state={'files':{},'sysctl':{},'pins':{}}
        self.remote_dir=None;self.remote_previous=None;self.remote_uploaded=False
        self.ssh=[]; self.server_ps=[];self.server_handles=[];self.lock=None
        self.orig_affinity=set(self.local_cpus)

    def log(self,msg):
        print(msg,flush=True)
        if self.session:
            with (self.session/'console.log').open('a') as f:
                f.write(msg+'\n')

    def remote_command(self,*args):
        return [*self.ssh, shlex.join(['python3',self.remote_dir+'/agent.py',*map(str,args)])]

    def remote(self,*args,timeout=15):
        return agent.must(self.remote_command(*args),timeout=timeout)

    def init_ssh(self):
        host=self.c['GEN_HOST'];user=self.c['GEN_USER']
        if not host or host.startswith('-') or any(x in host for x in ('\n',' ','@')):
            raise ValueError('Set GEN_HOST to generator IP/hostname/SSH alias')
        if not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_.-]*',user):
            raise ValueError('Invalid GEN_USER')
        self.ssh=['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',
                  '-o','ServerAliveInterval=5','-o','ServerAliveCountMax=3',
                  '-o','StrictHostKeyChecking=yes']
        if self.c['SSH_IDENTITY']:
            key=Path(self.c['SSH_IDENTITY']).expanduser()
            if not key.is_file():
                raise ValueError('SSH identity not found: '+str(key))
            self.ssh+=['-o','IdentitiesOnly=yes','-i',str(key)]
        self.ssh+=[user+'@'+host]
        self.remote_dir='/tmp/gicv4-netbench-v4-'+uuid.uuid4().hex
        self.log('[setup] checking SSH and installing a session-private generator worker')
        cmd=shlex.join(['mkdir','-m','700',self.remote_dir])+' && '+shlex.join(['tee',self.remote_dir+'/agent.py'])+' >/dev/null'
        p=subprocess.run([*self.ssh,cmd],input=(ROOT/'agent.py').read_text(),text=True,
                         capture_output=True,timeout=15)
        if p.returncode:
            raise RuntimeError('SSH setup failed: '+p.stderr)
        self.remote_uploaded=True

    def init_xen(self):
        if self.hv!='xen':
            self.xen_info=None; self.mode='baremetal';return
        self.log('[setup] checking Xen toolstack (no scheduler or boot-option changes)')
        Path('/proc/xen').mkdir(exist_ok=True)
        if agent.execute(['mountpoint','-q','/proc/xen'])['rc']:
            agent.must(['mount','-t','xenfs','xenfs','/proc/xen'])
        if agent.execute(['xl','list','0'],5)['rc']:
            if Path('/etc/init.d/xencommons').exists():
                r=agent.execute(['bash','/etc/init.d/xencommons','start'],20)
                save(self.session/'xencommons-start.json',r)
            agent.must(['xl','list','0'],5)
        info=agent.must(['xl','info'],10);self.xen_info=info
        (self.session/'xl-info.txt').write_text(info)
        m=re.search(r'^xen_commandline\s*:\s*(.*)$',info,re.M)
        cmd=m[1] if m else ''
        if not cmd:
            ring=agent.must(['xl','dmesg'],10)
            m=re.search(r'Command line:\s*(.*)',ring);cmd=m[1] if m else ''
        self.xen_cmdline=cmd
        m=re.search(r'(?:^|\s)gicv4_direct_lpi=([01])(?:\s|$)',cmd)
        self.mode=m[1] if m else 'unknown'
        if re.search(r'(?:^|\s)vwfi=native(?:\s|$)',cmd):
            self.log('WARNING: boot uses vwfi=native; this differs from the planned trap experiment')
        pins=agent.must(['xl','vcpu-list','0'],5)
        (self.session/'xl-vcpu.original.txt').write_text(pins)
        save(self.session/'xen-boot-command-line.json',{'command_line':cmd,'mode':self.mode})
        for line in pins.splitlines():
            f=line.split()
            if len(f)>=7 and f[1]=='0' and f[2].isdigit():
                self.restore_state['pins'][f[2]]=f[6]
        phys=re.search(r'^nr_cpus\s*:\s*(\d+)',info,re.M)
        self.physical_cpu_count=int(phys[1]) if phys else None
        if phys and max(self.local_cpus)>=int(phys[1]):
            raise RuntimeError('1:1 pinning impossible: Dom0 CPU IDs exceed available Xen pCPUs')
        for v in self.local_cpus:
            agent.must(['xl','vcpu-pin','0',str(v),str(v)],5)
        actual=agent.must(['xl','vcpu-list','0'],5)
        for line in actual.splitlines():
            f=line.split()
            if len(f)>=7 and f[1]=='0' and f[2].isdigit() and f[6]!=f[2]:
                raise RuntimeError('Dom0 hard affinity failed verification: '+line)
        (self.session/'xl-vcpu.pinned.txt').write_text(actual)

    def remember_file(self,p,value):
        p=Path(p);key=str(p)
        if key not in self.restore_state['files']:
            self.restore_state['files'][key]=p.read_text()
        p.write_text(str(value)+'\n')

    def setup(self,label,profiles,expect):
        if os.geteuid()!=0:
            raise RuntimeError('Run as root on the DUT')
        if self.hv not in ('xen','baremetal'):
            raise RuntimeError('Unsupported hypervisor '+self.hv)
        if kernel_bench_running() or agent.other_iperf():
            raise RuntimeError('Another benchmark is active. Finish the current UDP/ON suite first; nothing changed.')
        for name in ('ssh','python3','iperf3','ip','ethtool','tc','sysctl','taskset'):
            if not shutil.which(name):
                raise RuntimeError('Missing dependency '+name+'; run ./setup.sh')
        self.lock=open('/run/lock/gicv4-netbench-v4.lock','a')
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if len(self.local_cpus)<self.c['MIN_VCPUS']:
            raise RuntimeError(f"Need at least {self.c['MIN_VCPUS']} available DUT CPUs")
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}',label):
            raise ValueError('Use an explicit simple suite label; it does not select the Xen mode')
        out=Path(self.c['OUTROOT']).expanduser();out.mkdir(parents=True,exist_ok=True)
        self.session=out/(label+'-'+now_id());self.session.mkdir(mode=0o700)
        self.log('=== '+label+' | profiles='+','.join(profiles)+' ===')
        snapshot_harness(self.session/'harness')
        iface=self.c['DUT_IF']
        if not iface:
            found=[]
            for p in Path('/sys/class/net').iterdir():
                r=agent.execute(['ethtool','-i',p.name])
                if r['rc']==0 and re.search(r'^driver: ena$',r['stdout'],re.M):
                    found.append(p.name)
            if len(found)!=1:
                raise RuntimeError(f'Set DUT_IF explicitly; ENA interfaces found: {found}')
            iface=found[0]
        self.iface=agent.validate_iface(iface)
        addr=json.loads(agent.must(['ip','-j','-4','addr','show','dev',iface]))
        ips=[x['local'] for a in addr for x in a['addr_info'] if x.get('scope')=='global']
        self.dut_ip=self.c['DUT_IP'] or (ips[0] if len(ips)==1 else '')
        if self.dut_ip not in ips:
            raise RuntimeError('Cannot choose DUT IPv4; set DUT_IP to an address of DUT_IF')
        ipaddress.IPv4Address(self.dut_ip)
        self.init_xen()
        if expect=='on' and (self.hv!='xen' or self.mode!='1'):
            raise RuntimeError('--expect on failed: direct ON not present in boot command line')
        if expect=='off' and (self.hv!='xen' or self.mode!='0'):
            raise RuntimeError('--expect off failed')
        if expect=='baremetal' and self.hv!='baremetal':
            raise RuntimeError('--expect baremetal failed')
        if expect=='base' and self.hv!='xen':
            raise RuntimeError('--expect base requires Xen (absence of patches must be established with BUILD_TAG)')
        if self.hv=='xen' and self.c['PERFC']!='off':
            self.log('[xenperf] preflight read (no reset)')
            checked=counters.capture(self.session,'preflight',True,binary=self.c['XENPERF'],nr_cpus=self.physical_cpu_count)
            if checked['status']!='ok':
                if self.c['PERFC']=='required': raise RuntimeError(checked.get('error','xenperf unavailable'))
                self.log('WARNING: xenperf unavailable; performance data will still be retained')
        self.init_ssh()
        self.gen_info=json.loads(self.remote('inspect',self.c['GEN_IF'],self.dut_ip,timeout=90))
        save(self.session/'generator-info.json',self.gen_info)
        for k in ('iperf-version','driver','channels'):
            if self.gen_info['commands'][k]['rc']:
                raise RuntimeError('Generator prerequisite failed: '+k+' '+self.gen_info['commands'][k]['stderr'])
        route=self.gen_info['commands']['route-peer']
        if route['rc']:
            raise RuntimeError('Generator route lookup failed')
        route=json.loads(route['stdout'])[0]
        if route['dev']!=self.c['GEN_IF']:
            raise RuntimeError('Generator route to DUT uses another interface; correct GEN_IF')
        self.gen_ip=route.get('prefsrc') or route.get('src')
        if not self.gen_ip:
            raise RuntimeError('Cannot determine generator source IPv4')
        ipaddress.IPv4Address(self.gen_ip)
        self.irq_cpus=parse_cpus(self.c['IRQ_CPUS'],self.local_cpus)
        self.gen_cpus=parse_cpus(self.c['GEN_CPUS'],self.gen_info['available_cpus'])
        largest=max(PROFILES[x][1] for x in profiles)
        need=largest*(2 if self.c['PLACEMENT']=='split' else 1)
        if len(self.irq_cpus)<need or len(self.gen_cpus)<largest:
            raise RuntimeError('Not enough distinct IRQ/server/generator CPUs for requested profiles')
        # Tools must support the exact option set used; do not guess newer options.
        help_local=agent.must(['iperf3','--help'])
        help_gen=self.gen_info['commands']['iperf-help']['stdout']
        for opt in ('--json','--cport','--connect-timeout','--snd-timeout'):
            if opt not in help_gen:
                raise RuntimeError('Generator iperf3 lacks '+opt)
        for opt in ('--one-off','--json','--rcv-timeout'):
            if opt not in help_local:
                raise RuntimeError('DUT iperf3 lacks '+opt)
        self.local_info=agent.collect_info(iface,self.gen_ip)
        save(self.session/'dut-info.original.json',self.local_info)
        old_coal=self.local_info['commands']['coalescing']
        if old_coal['rc']:
            raise RuntimeError('Cannot read ENA coalescing settings')
        self.restore_state['coalescing']=old_coal['stdout']
        self.restore_state['interface']=iface
        self.restore_state['boot_id']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        service=agent.execute(['systemctl','is-active','irqbalance'])
        self.restore_state['irqbalance_active']=service['stdout'].strip()=='active'
        if self.restore_state['irqbalance_active']:
            agent.must(['systemctl','stop','irqbalance'],15)
        for path in Path('/sys/class/net',iface,'queues').glob('rx-*/rps_*'):
            if path.name in ('rps_cpus','rps_flow_cnt'):
                self.remember_file(path,'0')
        for k in agent.SYSCTLS:
            v=int(agent.must(['sysctl','-n',k]).strip());self.restore_state['sysctl'][k]=v
            if v<self.c['SOCKET_MAX']:
                agent.must(['sysctl','-w',f"{k}={self.c['SOCKET_MAX']}"])
        self.remote_previous=json.loads(self.remote('tune',self.c['SOCKET_MAX']))
        if self.c['COALESCE']!='preserve':
            adaptive='on' if self.c['COALESCE']=='adaptive' else 'off'
            agent.must(['ethtool','-C',iface,'adaptive-rx',adaptive,'rx-usecs',str(self.c['RX_USECS']),
                        'tx-usecs',str(self.c['TX_USECS'])])
            coal=agent.must(['ethtool','-c',iface])
            if not re.search(r'Adaptive RX:\s*'+adaptive+r'\b',coal) or not re.search(
                r'^rx-usecs:\s*'+str(self.c['RX_USECS'])+r'\s*$',coal,re.M):
                raise RuntimeError('Coalescing requested values did not stick')
            if not re.search(r'^tx-usecs:\s*'+str(self.c['TX_USECS'])+r'\s*$',coal,re.M):
                raise RuntimeError('TX coalescing requested value did not stick')
        self.irq_map=metrics.irq_queues(Path('/proc/interrupts').read_text(),iface)
        if len(self.irq_map)<largest:
            raise RuntimeError('Too few ENA data queues')
        for q, item in self.irq_map.items():
            self.set_irq(item['irq'],self.irq_cpus[q % largest])
        self.persist_restore()
        # Bookkeeping runs away from the measured CPUs when a spare is available.
        used=set(self.irq_cpus[:need]);spare=[x for x in self.local_cpus if x not in used]
        if spare:
            os.sched_setaffinity(0,{spare[-1]})
        self.log(f'[setup] {self.hv}, direct={self.mode}, DUT={iface}/{self.dut_ip}, generator={self.gen_ip}')
        save(self.session/'session.json',dict(version=agent.VERSION,label=label,profiles=profiles,
            config=self.c,hypervisor=self.hv,gicv4_direct_lpi=self.mode,available_cpus=self.local_cpus,
            dut_ip=self.dut_ip,gen_ip=self.gen_ip,interface=iface,build_tag=self.c['BUILD_TAG'],
            xen_command_line=getattr(self,'xen_cmdline',''),status='running'))
        save(self.session/'dut-info.prepared.json',agent.collect_info(iface,self.gen_ip))
        (ROOT/'.last-session').write_text(str(self.session)+'\n')

    def persist_restore(self):
        if self.session:
            state=dict(self.restore_state,remote_previous=self.remote_previous,
                       remote_dir=self.remote_dir,ssh_command=self.ssh)
            save(self.session/'restore-state.json',state)

    def set_irq(self,irq,cpu):
        self.remember_file(f'/proc/irq/{irq}/smp_affinity_list',str(cpu))
        actual=Path(f'/proc/irq/{irq}/smp_affinity_list').read_text().strip()
        effective=Path(f'/proc/irq/{irq}/effective_affinity_list')
        if actual!=str(cpu) or (effective.exists() and effective.read_text().strip()!=str(cpu)):
            raise RuntimeError(f'IRQ {irq} affinity failed: requested CPU{cpu}')

    def queue_counts(self):
        data=metrics.ethtool(agent.must(['ethtool','-S',self.iface]))
        return {int(m[1]):v for k,v in data.items() if (m:=re.fullmatch(r'queue_(\d+)_rx_cnt',k))}

    def wait_ports(self,flows):
        self.log('[ports] verifying fixed TCP source ports are free (TIME_WAIT is handled automatically)')
        p=subprocess.Popen(self.remote_command('wait-ports',self.gen_ip,','.join(str(x['src_port']) for x in flows)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
        started=time.monotonic()
        try:
            while True:
                try:
                    out,err=p.communicate(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic()-started>85:
                        raise RuntimeError('Fixed source ports are still unavailable; no port was changed silently')
                    self.log(f'[ports] waiting for fixed source ports, elapsed {time.monotonic()-started:.0f}s')
            if p.returncode:raise RuntimeError('Source port check failed: '+err+' '+out)
            value=json.loads(out)
        finally:
            if p.poll() is None:agent.kill_owned(p)
        if value['waited_s']>1:
            self.log(f"[ports] ready after {value['waited_s']:.1f}s; no tcp_tw_reuse changes")

    def start_servers(self,run,flows):
        self.server_ps=[];self.server_handles=[]
        for f in flows:
            # Never probe a one-shot iperf server with a TCP connect: that consumes its session.
            s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:
                s.bind((self.dut_ip,f['dst_port']))
            finally:
                s.close()
            out=(run/f"server-{f['id']}.json").open('w')
            err=(run/f"server-{f['id']}.stderr").open('w')
            self.server_handles.extend((out,err))
            cmd=['taskset','-c',str(f['server_cpu']),'iperf3','-4','-s','-1','-J',
                 '-B',self.dut_ip,'-p',str(f['dst_port']),'--rcv-timeout','10000']
            save(run/f"server-{f['id']}.command.json",cmd)
            p=subprocess.Popen(cmd,stdout=out,stderr=err,start_new_session=True)
            self.server_ps.append(p)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            if any(p.poll() is not None for p in self.server_ps):
                raise RuntimeError('iperf server exited before listening; inspect server stderr')
            listening=set()
            for name in ('/proc/net/tcp','/proc/net/tcp6'):
                try:
                    for l in Path(name).read_text().splitlines()[1:]:
                        vals=l.split()
                        if vals[3]=='0A':
                            listening.add(int(vals[1].split(':')[1],16))
                except OSError:
                    pass
            if all(f['dst_port'] in listening for f in flows):
                return
            time.sleep(.05)
        raise RuntimeError('iperf servers did not enter LISTEN')

    def cleanup_servers(self):
        for p in self.server_ps:
            agent.kill_owned(p)
        for h in self.server_handles:
            if not h.closed:
                h.close()
        self.server_ps=[];self.server_handles=[]

    def traffic(self,run,flows,protocol,duration,full=True,probe=False):
        self.start_servers(run,flows)
        request=dict(interface=self.c['GEN_IF'],dut_ip=self.dut_ip,gen_ip=self.gen_ip,
            protocol=protocol,duration=duration,rate=self.c['UDP_RATE'],udp_length=self.c['UDP_LENGTH'],
            tcp_window=self.c['TCP_WINDOW'],udp_window=self.c['UDP_WINDOW'],flows=flows,
            snapshots=full,probe_rate='200M' if probe and protocol=='tcp' else None)
        save(run/'traffic-request.json',request)
        errs=(run/'generator-ssh.stderr').open('w')
        p=None;th=None;gen=None;local_after=False
        samples=[]; next_sample=time.monotonic(); deadline=time.monotonic()+duration+120
        try:
            p=subprocess.Popen(self.remote_command('run'),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=errs,text=True,bufsize=1,start_new_session=True)
            events=queue.Queue()
            def read_events():
                try:
                    for line in p.stdout:
                        events.put(line)
                finally:
                    events.put(None)
            th=threading.Thread(target=read_events,daemon=True);th.start()
            p.stdin.write(json.dumps(request)+'\n');p.stdin.flush()
            started=False
            while time.monotonic()<deadline:
                try:
                    line=events.get(timeout=.2)
                except queue.Empty:
                    if started and full and time.monotonic()>=next_sample:
                        samples.append(agent.timed_read('/proc/stat'));next_sample=time.monotonic()+1
                    continue
                if line is None:
                    if gen is None:
                        raise RuntimeError('Generator SSH closed without a result; inspect generator-ssh.stderr')
                    break
                try:
                    event=json.loads(line)
                except ValueError:
                    raise RuntimeError('Unexpected SSH stdout (shell banner?): '+line[:200])
                kind=event.get('event')
                if kind=='ready':
                    if full:
                        save(run/'dut.before.json',agent.snapshot(self.iface,self.hv=='xen'))
                    save(run/'go.json',dict(local_monotonic=time.monotonic(),utc=time.time()))
                    p.stdin.write('GO\n');p.stdin.flush();started=True
                elif kind=='progress':
                    self.log(f"[traffic] {run.name}: {event['seconds']}s, {len(flows)} {protocol.upper()} flow(s)")
                elif kind=='traffic_done':
                    save(run/'traffic-done.json',dict(event,local_observed=time.monotonic()))
                    if full:
                        save(run/'dut.after.json',agent.snapshot(self.iface,self.hv=='xen'))
                        local_after=True
                    started=False
                elif kind=='result':
                    gen=event;save(run/'generator.json',gen)
                elif kind=='error':
                    raise RuntimeError('Generator: '+event['error'])
            else:
                raise RuntimeError('Traffic control deadline exceeded')
            p.wait(timeout=5)
            if p.returncode or not gen or (full and not local_after):
                raise RuntimeError('Incomplete run control sequence')
            for info in gen['flows']:
                f=info['flow']
                (run/f"client-{f['id']}.json").write_text(info['stdout'])
                (run/f"client-{f['id']}.stderr").write_text(info['stderr'])
                if info['rc']:
                    raise RuntimeError(f"Client flow {f['id']} failed: {info['stderr']} {info['stdout'][-500:]}")
            for child in self.server_ps:
                child.wait(timeout=5)
                if child.returncode:
                    raise RuntimeError('DUT server exited unsuccessfully')
            return gen
        finally:
            save(run/'dut-cpu-samples.json',samples)
            if p:
                if p.stdin and not p.stdin.closed:
                    try:p.stdin.close()
                    except BrokenPipeError:pass
                if p.poll() is None:
                    try:p.wait(timeout=3)
                    except subprocess.TimeoutExpired:agent.kill_owned(p)
                if th is not None: th.join(timeout=2)
                if p.stdout and not p.stdout.closed: p.stdout.close()
            self.cleanup_servers();errs.close()

    def discover(self,profile):
        proto,count=PROFILES[profile]
        setup=self.session/profile/'discovery';setup.mkdir(parents=True)
        used=set();flows=[]
        for i in range(count):
            success=False
            for attempt in range(self.c['DISCOVERY_ATTEMPTS']):
                sport=self.c['SOURCE_PORT']+i+16*attempt
                dport=self.c['DEST_PORT']+i
                f=dict(id=i,src_port=sport,dst_port=dport,irq_cpu=self.irq_cpus[i],
                    server_cpu=self.irq_cpus[i] if self.c['PLACEMENT']=='colocated' else self.irq_cpus[count+i],
                    gen_cpu=self.gen_cpus[i])
                run=setup/f'flow-{i}-attempt-{attempt+1}';run.mkdir()
                self.log(f'[discovery {proto}] flow {i} source {sport} -> {dport}, attempt {attempt+1}')
                if proto=='tcp':self.wait_ports([f])
                before=self.queue_counts();save(run/'queue.before.json',before)
                self.traffic(run,[f],proto,self.c['DISCOVERY_SECONDS'],full=False,probe=True)
                after=self.queue_counts();save(run/'queue.after.json',after)
                if before.keys()!=after.keys():raise RuntimeError('RX queues changed during discovery')
                delta={q:after[q]-before[q] for q in before}
                if min(delta.values())<0:raise RuntimeError('Queue counter reset during discovery')
                dominant=max(delta,key=delta.get);total=sum(delta.values())
                save(run/'queue.delta.json',delta)
                if delta[dominant]<1000 or delta[dominant]<.90*total:
                    raise RuntimeError('Ambiguous flow RSS mapping (background traffic/hash fields); see '+str(run))
                if dominant in used:
                    self.log(f'[discovery] q{dominant} collision; changing this flow source port only')
                    continue
                used.add(dominant)
                irq=self.irq_map[dominant]['irq'];self.set_irq(irq,f['irq_cpu'])
                f.update(queue=dominant,irq=irq);flows.append(f);success=True;break
            if not success:
                raise RuntimeError('Could not find distinct queues; RSS may ignore L4 source port. No result was measured.')
        self.persist_restore()
        metrics.write_csv(self.session/profile/'flow-map.csv',flows)
        save(self.session/profile/'flow-map.json',flows)
        save(self.session/profile/'rss.after-discovery.json',agent.execute(['ethtool','-x',self.iface]))
        self.log('=== EXACT FLOW MAP ===')
        for f in flows:
            self.log(f"flow {f['id']} {f['src_port']}->{f['dst_port']} q{f['queue']} irq{f['irq']} "
                     f"IRQ CPU{f['irq_cpu']} receiver CPU{f['server_cpu']} generator CPU{f['gen_cpu']}")
        return flows

    def run_one(self,profile,flows,repeat):
        proto,count=PROFILES[profile]
        run=self.session/profile/f'run-{repeat:02d}';run.mkdir()
        meta=dict(version=agent.VERSION,profile=profile,repeat=repeat,protocol=proto,streams=count,
            duration=self.c['DURATION'],flows=flows,interface=self.iface,hypervisor=self.hv,
            gicv4_direct_lpi=self.mode,config=self.c,utc=time.time(),dut_ip=self.dut_ip,gen_ip=self.gen_ip)
        save(run/'meta.json',meta)
        self.log(f"===== {profile} run {repeat}/{self.c['REPEATS']} =====")
        try:
            if proto=='tcp':self.wait_ports(flows)
            for f in flows:
                self.set_irq(f['irq'],f['irq_cpu'])
            enabled=self.hv=='xen' and self.c['PERFC']!='off'
            self.log('[xenperf] BEFORE (outside CPU/IRQ/goodput measurement)')
            before=counters.capture(run,'before',enabled,binary=self.c['XENPERF'],nr_cpus=getattr(self,'physical_cpu_count',None))
            if before['status']=='unavailable':
                self.log('WARNING: Xen counters unavailable: '+before.get('error',''))
                if self.c['PERFC']=='required':raise RuntimeError(before['error'])
            time.sleep(self.c['COUNTER_SETTLE'] if enabled else 0)
            self.traffic(run,flows,proto,self.c['DURATION'])
            # Endpoint snapshots are already done before the after xenperf query.
            self.log('[xenperf] AFTER (performance snapshots already saved)')
            after=counters.capture(run,'after',enabled,binary=self.c['XENPERF'],nr_cpus=getattr(self,'physical_cpu_count',None))
            if after['status']=='unavailable':self.log('WARNING: Xen counters unavailable: '+after.get('error',''))
            detail=metrics.analyze(run)
            buf=io.StringIO()
            with redirect_stdout(buf):metrics.print_run(detail)
            output=buf.getvalue();(run/'summary.txt').write_text(output);self.log(output.rstrip())
            try:
                cd=counters.delta(before,after,detail['metrics']['receiver_bytes'])
            except ValueError as e:
                cd=dict(status='unavailable',reason=str(e))
            save(run/'xen-perfc.delta.json',cd)
            if cd['status']=='ok':
                self.log('=== XEN DELTAS: diagnostic envelope, NOT direct delivery percentages ===')
                for k in counters.INTERESTING:
                    self.log(f"{k:38s} {cd['counts'].get(k,'unavailable')}")
                self.log(f"Counter query interval: {cd['snapshot_midpoint_interval_s']:.3f}s")
                for name in ('LPI: traps','LPI: doorbell'):
                    vals=cd['per_cpu'].get(name,{})
                    if vals:self.log(name+' per-pCPU: '+ ' '.join(f'CPU{k}={v}' for k,v in sorted(vals.items(),key=lambda kv:int(kv[0]))))
            if self.c['PERFC']=='required' and enabled and cd['status']!='ok':
                raise RuntimeError('Performance data saved, but required Xen counter pair is unavailable')
            load_status=mark_generator_load(run,detail)
            if load_status=='FAIL':
                self.log('LOAD INVALID: generator did not meet qualification checks; '
                         'exclude this run from fixed-rate comparisons. Repeats continue to retain diagnostics.')
            elif load_status not in ('PASS','FAIL'):
                self.log('LOAD UNRATED: fixed-rate generator qualification unavailable; see analysis.json.')
            (run/'COMPLETE').write_text('Execution and result collection completed. '
                'This is not performance validation: read LOAD_* and analysis.json.\n')
            self.log('Saved: '+str(run))
        except BaseException as e:
            (run/'FAILED.txt').write_text(str(e)+'\n'+traceback.format_exc())
            raise

    def finish(self):
        self.cleanup_servers()
        if self.c['RESTORE']=='1':
            self.log('[cleanup] restoring only settings changed by this session')
            errors=[]
            for p,v in self.restore_state['files'].items():
                try:Path(p).write_text(v)
                except OSError as e:errors.append(str(e))
            for k,v in self.restore_state['sysctl'].items():
                r=agent.execute(['sysctl','-w',f'{k}={v}'])
                if r['rc']:errors.append(r['stderr'])
            for vcpu,aff in self.restore_state['pins'].items():
                r=agent.execute(['xl','vcpu-pin','0',vcpu,aff],5)
                if r['rc']:errors.append(r['stderr'])
            coal=self.restore_state.get('coalescing','')
            if coal and self.c['COALESCE']!='preserve':
                a=re.search(r'Adaptive RX:\s*(on|off)',coal)
                rx=re.search(r'^rx-usecs:\s*(\d+)',coal,re.M);tx=re.search(r'^tx-usecs:\s*(\d+)',coal,re.M)
                if a and rx and tx:
                    r=agent.execute(['ethtool','-C',self.iface,'adaptive-rx',a[1],'rx-usecs',rx[1],'tx-usecs',tx[1]])
                    if r['rc']:errors.append(r['stderr'])
            if self.restore_state.get('irqbalance_active'):
                r=agent.execute(['systemctl','start','irqbalance'],15)
                if r['rc']:errors.append(r['stderr'])
            if self.remote_previous is not None:
                try:self.remote('restore',json.dumps(self.remote_previous),timeout=15)
                except Exception as e:errors.append(str(e))
            if self.session:save(self.session/'restore-report.json',dict(errors=errors))
            for e in errors:self.log('WARNING: restore: '+e)
        if self.remote_uploaded:
            # This exact randomly created directory belongs only to this session.
            agent.execute([*self.ssh,shlex.join(['rm','-rf','--',self.remote_dir])],10)
        try:os.sched_setaffinity(0,self.orig_affinity)
        except OSError:pass
        if self.lock:self.lock.close()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config',default=str(ROOT/'netbench.conf'))
    sub=ap.add_subparsers(dest='cmd',required=True)
    auto=sub.add_parser('auto',help='Prepare and run TCP throughput profiles with an explicit label')
    auto.add_argument('label');auto.add_argument('--profiles');auto.add_argument('--expect',choices=('on','off','base','baremetal','any'),default='any')
    summ=sub.add_parser('summary');summ.add_argument('session')
    sub.add_parser('config',help='Print effective configuration without running any tests')
    ns=ap.parse_args()
    if ns.cmd=='summary':print(metrics.summarize(Path(ns.session)));return
    c=load_config(ns.config)
    if ns.cmd=='config':print(json.dumps(c,indent=2));return
    profiles=(ns.profiles or c['PROFILES']).split(',')
    if not profiles or len(set(profiles))!=len(profiles) or not set(profiles)<=set(PROFILES):
        raise ValueError('Profiles: '+', '.join(PROFILES))
    def stop(signum,frame):raise KeyboardInterrupt(f'Signal {signum}')
    signal.signal(signal.SIGTERM,stop)
    ctl=Controller(c)
    try:
        ctl.setup(ns.label,profiles,ns.expect)
        for name in profiles:
            flows=ctl.discover(name)
            for i in range(1,c['REPEATS']+1):
                ctl.run_one(name,flows,i)
                if i<c['REPEATS']:time.sleep(c['COOLDOWN'])
        ctl.log(metrics.summarize(ctl.session).rstrip())
        state=json.loads((ctl.session/'session.json').read_text());state['status']='complete'
        state['generator_load_counts']=generator_load_counts(ctl.session)
        save(ctl.session/'session.json',state)
        (ctl.session/'SESSION_COMPLETE').write_text('All requested profiles and repeats executed. '
            'This is not performance validation; read generator_load_counts in session.json, '
            'LOAD_* and analysis.json in each run.\n')
        ctl.log('Generator load qualification counts: '+json.dumps(state['generator_load_counts'],sort_keys=True))
        ctl.log('Boot benchmark complete: '+str(ctl.session))
    finally:
        ctl.finish()

if __name__=='__main__':
    try:main()
    except (Exception,KeyboardInterrupt) as e:
        print('ERROR: '+str(e),file=sys.stderr,flush=True)
        sys.exit(1)
