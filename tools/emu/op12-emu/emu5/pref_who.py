"""Who writes the sets of the block at D+0x1cc08 (0xe0305128) during the initialiser. usage: pref_who.py <hwid>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import boot as B, boot2 as B2
from boot2 import *
import vld_ctx
orig = vld_ctx.start
W = [0x180, 0x1a0, 0x320, 0x500, 0x560, 0x1500, 0x15a0 + 0x20, 0x2040]
def start2(card, tabs, verbose=False):
    e, r, steps = orig(card, tabs, verbose=verbose); r.watch = [(BANDPREF + o, 0x20) for o in W]; return e, r, steps
B.start = start2
def bits(m): return [i for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
e, r, tabs, info = B2.boot2(sys.argv[1]); print(info)
try:
    seen = set()
    for spc, wa, old, new, lr in r.hits:
        k = (spc, wa)
        if k in seen: continue
        seen.add(k); print('  pc %08x lr %08x writes pref+0x%x: %s' % (spc, (lr - K) & 0xffffffff, wa - BANDPREF, bits(new)))
finally: e.close()
