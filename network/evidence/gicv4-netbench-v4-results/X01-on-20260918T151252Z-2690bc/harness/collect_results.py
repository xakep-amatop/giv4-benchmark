#!/usr/bin/env python3
"""Export all v4 results + current harness. No benchmark or counter trigger.
Existing archives/results are never overwritten or removed. No private keys copied.
"""
import argparse, hashlib, io, json, os, pwd, tarfile
from datetime import datetime, timezone
from pathlib import Path
from netbench import load_config, ROOT, now_id, kernel_bench_running
ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument('--config',default=str(ROOT/'netbench.conf'))
ap.add_argument('--output-dir',default='/home/admin')
ap.add_argument('--include-legacy',action='store_true',help='Also include /root/gicv4-netbench-results')
ns=ap.parse_args();os.umask(0o077)
if kernel_bench_running():
    raise SystemExit('A benchmark is still active; export after it finishes')
c=load_config(ns.config)
results=Path(c['OUTROOT'])
if not results.is_dir():raise SystemExit('Results directory not found: '+str(results))
for lockpath in ('/run/lock/gicv4-netbench-v4.lock',):
    import fcntl
    h=open(lockpath,'a')
    try:fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit('v4 benchmark still running; export after it finishes')
dest=Path(ns.output_dir);dest.mkdir(parents=True,exist_ok=True)
archive=dest/('gicv4-netbench-v4-all-'+now_id()+'.tar.gz')
# Refuse special files and symlinks, rather than accidentally follow any secret link.
def filt(ti):
    return ti if ti.isfile() or ti.isdir() else None
with tarfile.open(archive,'x:gz') as t:
    t.add(results,arcname=results.name,filter=filt)
    manifest=[]
    for p in ROOT.iterdir():
        if p.is_file() and not p.is_symlink() and (p.suffix in ('.py','.sh','.md') or
                p.name in ('netbench.conf','netbench.conf.example','VERSION','native-reference.json')):
            content=p.read_bytes()
            info=tarfile.TarInfo('harness/'+p.name);info.size=len(content);info.mode=p.stat().st_mode & 0o777
            t.addfile(info,io.BytesIO(content))
            manifest.append(hashlib.sha256(content).hexdigest()+'  '+p.name+'\n')
    contents=''.join(sorted(manifest,key=lambda line:line.split('  ',1)[1])).encode()
    info=tarfile.TarInfo('harness/MANIFEST.sha256');info.size=len(contents);info.mode=0o644
    t.addfile(info,io.BytesIO(contents))
    if ns.include_legacy:
        legacy=Path('/root/gicv4-netbench-results')
        if legacy.is_dir() and legacy.resolve()!=results.resolve():
            t.add(legacy,arcname='legacy-results',filter=filt)
# Read the entire archive to check CRC/truncation, not just header listing.
import gzip
with gzip.open(archive,'rb') as f:
    while f.read(1024*1024):pass
hashobj=hashlib.sha256()
with archive.open('rb') as f:
    while chunk:=f.read(1024*1024):hashobj.update(chunk)
check=Path(str(archive)+'.sha256');check.write_text(hashobj.hexdigest()+'  '+archive.name+'\n')
for p in (archive,check):
    p.chmod(0o600)
    if os.geteuid()==0:
        try:
            owner=pwd.getpwnam('admin');os.chown(p,owner.pw_uid,owner.pw_gid)
        except KeyError:pass
print('Archive:',archive)
print('SHA256 :',check)
print('Filename:',archive.name)
print('Results not deleted. Transfer archive and .sha256, then run sha256sum -c on the laptop.')
