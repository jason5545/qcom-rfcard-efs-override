"""Who writes the sets of the block at D+0x1cc08 (0xe0305128) during the initialiser. usage: pref_who.py <hwid>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import boot as B, boot2 as B2
from boot2 import *
import vld_ctx
orig = vld_ctx.start
W = []
def start2(card, tabs, verbose=False):
    e, r, steps = orig(card, tabs, verbose=verbose); r.watch = [(0xc3746e6a, 0x14), (0xc374706a, 0xa), (0xc3742240, 0x24), (0xc3742262, 0x10)]; return e, r, steps
B.start = start2
def bits(m): return [i for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
e, r, tabs, info = B2.boot2(sys.argv[1]); print(info)
try:
    seen = set()
    for spc, wa, old, new, lr in r.hits:
        k = (spc, wa)
        if k in seen: continue
        seen.add(k); print('  pc %08x lr %08x writes %08x: %s' % (spc, (lr - K) & 0xffffffff, wa, new.hex()))
finally: e.close()
