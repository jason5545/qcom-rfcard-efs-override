import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v, mid_run as m, flag_run as f
seen = {}
def ctx(tag, val):
    def h(r, regs):
        lr = (r.e.reg(LR) - K) & 0xFFFFFFFF; seen.setdefault((tag, regs[0]), set()).add(lr); return val
    return h
card, tabs = card513(); e, r, steps = start(card, tabs)
try:
    r.stubs[0xc62ecc80] = ('ctx', ctx('cap', C)); r.stubs[0xc59ba3c8] = ('fs', 1); r.stubs[0xc63aafbc] = ('failure report', 0)
    v.build_index0(e, r, 'mrdc'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
    print(m.validate(e, r, [(3, 1, 1)], [m.nr_band(78, 0, 0)])[:2])
    for k, a in f.STUBS.items():
        if k not in (0xc63b30b8,): r.stubs.setdefault(k, a)
    r.stubs.update({k: f.STUBS[k] for k in (0xc644c1cc, 0xc640eb78, 0xc5ef6fe4, 0xc644ae10, 0xc656c3d4, 0xc64608dc, 0xc643da28, 0xc648ffbc, 0xc64547d8, 0xc644fdd4, 0xc62e47b4)})
    r.stubs[0xc62ecc80] = ('ctx', ctx('llc', f.CL)); r.stubs[0xc63b30b8] = ('check', 0)
    f.reset(e, True); print(r.call(0xc645a34c, [f.DL, f.DB1, f.REQ, 0], sp=SP))
    for k, s in sorted(seen.items()): print(k[0], 'r0=%x' % k[1], ['%08x' % x for x in sorted(s)][:12])
finally: e.close()
