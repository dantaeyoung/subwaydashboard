#!/usr/bin/env python3
"""Patch a Go linux/arm binary so its runtime uses epoll_wait (252) instead of
epoll_pwait (346). The Kindle 4 kernel (2.6.31-lab126) stubs out epoll_pwait.
Usage: patch_epoll.py <binary>   (patches in place)"""
import struct, subprocess, sys
p = sys.argv[1]
d = bytearray(open(p, 'rb').read())
sym = [l.split() for l in subprocess.run(['nm', p], capture_output=True, text=True).stdout.splitlines()
       if l.endswith(' internal/runtime/syscall/linux.EpollWait')]
addr = int(sym[0][0], 16)
phoff, = struct.unpack_from('<I', d, 0x1c); phes, = struct.unpack_from('<H', d, 0x2a); phnum, = struct.unpack_from('<H', d, 0x2c)
for i in range(phnum):
    t, off, va, _, fs, *_ = struct.unpack_from('<8I', d, phoff + i * phes)
    if t == 1 and va <= addr < va + fs:
        base = addr - va + off
        break
hits = [o for o in range(base, base + 0x100, 4) if struct.unpack_from('<I', d, o)[0] == 346]
if not hits:
    if any(struct.unpack_from('<I', d, o)[0] == 252 for o in range(base, base + 0x100, 4)):
        sys.exit("already patched")
    sys.exit("syscall constant not found")
assert len(hits) == 1, hits
struct.pack_into('<I', d, hits[0], 252)
open(p, 'wb').write(d)
print(f"patched {p} at file offset {hex(hits[0])}")
