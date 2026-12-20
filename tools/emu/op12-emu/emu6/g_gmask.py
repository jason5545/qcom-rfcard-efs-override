"""Which masks the check of a configured combination compares (sixth round): every call of the mask helpers
0xc63c1b94 (any common bit?), 0xc63c1b8c (and) and 0xc4998d48 made while 0xc63b30b8 runs, with the caller.
usage: g.py g_gmask.py <hwid>     -> out2/gmask-<hwid>.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import gcard; gcard.install()
from boot2 import *
import mid_run as m
hwid = sys.argv[1]; out = []
def P(s=''): print(s, flush=True); out.append(s)
def bits(b): return [i for i in range(len(b) * 8) if b[i // 8] >> (i % 8) & 1]
e, r, tabs, info = boot2(hwid); P('boot: %s' % info)
try:
    r.stubs[0xc63c1780] = ('probe', m.probe); r.stubs[0xc59ba3c8] = ('lte feature-set check', m.lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
    log = []
    def mk(tag):
        def f(r_, regs): log.append((tag, (e.reg(LR) - K) & 0xffffffff, bits(e.mem(regs[0], 0x20)) if regs[0] > 0x10000 else regs[0], bits(e.mem(regs[1], 0x20)) if regs[1] > 0x10000 else regs[1]))
        return f
    for a, t in ((0xc63c1b94, 'common?'), (0xc63c1b8c, 'and'), (0xc4998d48, 'rf common?')): r.stubs[a] = ('probe', mk(t))
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    P('block P before the check: +0x138 %s | +0x178 %s | +0x198 %s | +0x1b8 %s | +0x1d8.. %s' % tuple(bits(e.mem(PB + o, n)) for o, n in ((0x138, 0x40), (0x178, 0x20), (0x198, 0x20), (0x1b8, 0x20), (0x1d8, 0xa0))))
    nrrec = lambda band: m.nr_band(band, 0, 0)
    for nm, bands, nr in (('B7A + n78A', [(7, 1, 1)], [nrrec(78)]), ('B7A+B3A + n78A (UL on B7)', [(7, 1, 1), (3, 1, 0)], [nrrec(78)])):
        del log[:]; ret, steps, idx, seen, msgs = m.validate(e, r, bands, nr); P('%s -> returns %d, %d instructions' % (nm, ret, steps))
        for t, lr, a, b in log: P('   %s from %08x: %s vs %s' % (t, lr, a, b))
finally:
    e.close(); open(S + '/out2/gmask-%s.txt' % hwid, 'w').write('\n'.join(out) + '\n')
