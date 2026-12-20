"""The bandwidth query 0xc63a7634(band-1, scs kHz) with the RF-initialised byte (gp+0x8ab = 0xc445f8ab; image value 2,
set to 1 by the RF initialiser 0xc4d73030.. when it succeeds) written to memory instead of answered by a stand-in, so
that NR RRC (0xc5e88a84) and the RF driver (0xc45b2fac) read the same thing. Prints the functions entered.
usage: bw4.py <hwid> <byte value> [band] [scs]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections
import boot as B
from boot import *
val = int(sys.argv[2], 0); band = int(sys.argv[3]) if len(sys.argv) > 3 else 78; scs = int(sys.argv[4]) if len(sys.argv) > 4 else 15
e, r, tabs, info = boot(sys.argv[1]); print(info)
try:
    del r.stubs[0xc5e88a84]; e.write(0xc445f8ab, bytes([val])); print('gp+0x8ab = %d; RF LUT block 0xc3c6a918 +0x20: %s' % (val, e.mem(0xc3c6a918 + 0x20, 0x10).hex()))
    # trace: every non-sequential control transfer target
    tr = []
    for i, a in enumerate([band - 1, scs]): e.setreg(i, a)
    e.setreg(SP, 0x20000000); e.setreg(30, 0x20000000); e.setreg(LR, 0x1000); e.setreg(GP, r.gp); e.setreg(PC, 0xc63a7634 + K)
    prev = 0; steps = 0
    while steps < 400000:
        pc = e.reg(PC)
        if pc == 0x1000: print('returned %x after %d instructions' % (e.reg(0), steps)); break
        spc = (pc - K) & 0xffffffff
        if not (0 <= pc - prev <= 0x20): tr.append((spc, steps))
        prev = pc
        if spc in r.stubs and r.stubs[spc][0] != 'probe':
            h = r.stubs[spc]; lr = e.reg(LR); regs = [e.reg(i) for i in range(6)]
            if h[0] == 'fatal': print('FATAL from %08x' % ((lr - K) & 0xffffffff)); break
            ret = h[1](r, regs) if callable(h[1]) else h[1]; tr.append(('stub %s %08x -> %x' % (h[0], spc, ret), steps)); e.setreg(0, ret); e.setreg(PC, lr); prev = lr; continue
        if not any(a <= spc < b for a, b in NATIVE): print('left the image at %08x' % spc); break
        e.step(); steps += 1
    for t, s in tr[-int(sys.argv[5]) if len(sys.argv) > 5 else -120:]: print('  %6d  %s' % (s, t if isinstance(t, str) else '%08x' % t))
finally: e.close()
