#!/usr/bin/env python3
"""Create a NEW fully written regular file for read-only fio. Never opens a block device."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('file', type=Path)
p.add_argument('--size-gib', type=int, default=4)
a = p.parse_args()
if a.size_gib < 1:
    p.error('--size-gib must be positive')
# O_EXCL refuses existing files, symlinks, devices and mountpoints. Parent must exist.
fd = os.open(a.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
try:
    remaining = a.size_gib * 1024**3
    with os.fdopen(fd, 'wb', buffering=0) as stream:
        while remaining:
            data = os.urandom(min(1024**2, remaining))
            view = memoryview(data)
            while view:
                count = stream.write(view)
                if not count:
                    raise OSError('Short write while initializing')
                view = view[count:]
            remaining -= len(data)
        os.fsync(stream.fileno())
    s = a.file.stat()
    marker = Path(str(a.file) + '.initialized.json')
    with marker.open('x') as f:
        json.dump({'path': str(a.file.resolve()), 'size': s.st_size, 'inode': s.st_ino,
                   'mtime_ns': s.st_mtime_ns, 'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                   'method': 'Full sequential write of random data followed by fsync'}, f, indent=2)
        f.write('\n')
    print('Initialized:', a.file)
except BaseException:
    print('Initialization did not complete. No valid marker was produced; inspect the new file.', file=sys.stderr)
    raise
