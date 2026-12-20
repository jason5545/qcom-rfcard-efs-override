"""The enabled masks 0xc63cd778 computes (they become P+0x138 LTE, P+0x178/0x198/0x1b8): every mask operation inside
it, with operands. usage: en_probe.py <hwid>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from boot2 import *
import vld_ctx
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
def bands(m): return [i + 1 for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
def short(m): b = bands(m); return 'all' if len(b) == len(m) * 8 else b
e, r, tabs, info = boot2(sys.argv[1])
try:
    e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None
    r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=100000000)
    names = {0xc63c1b8c: 'and(a,b)->c', 0xc5e86b1c: 'or-into(src,dst)', 0xc63bc274: '0xc63bc274(a,b)', 0xc63ceb20: '0xc63ceb20(a,b)', 0xc63cd32c: '0xc63cd32c(a)', 0xc63d8914: '0xc63d8914(a)', 0xc63eccc4: '0xc63eccc4(a,b,c)', 0xc5ea3660: '0xc5ea3660', 0xc63a5dec: '0xc63a5dec(a)', 0xc63b6224: 'copy40(dst,src)', 0xc63e3e6c: '0xc63e3e6c(out)', 0xc63cd558: 'bandpref(out)'}
    def mk(a):
        def f(r_, regs):
            lr = (e.reg(LR) - K) & 0xffffffff
            def m(p, n=0x20):
                try: return short(e.mem(p, n)) if 0x10000000 <= p < 0xf0000000 else hex(p)
                except Exception: return hex(p)
            print('  %08x %s from %08x: r0=%x %s | r1=%x %s | r2=%x' % (a, names[a], lr, regs[0], m(regs[0]), regs[1], m(regs[1]), regs[2]))
        return f
    for a in names: r.stubs[a] = ('probe', mk(a))
    OUT = 0x5d000000; e.write(OUT, b'\0' * 0x100); r._probed = None; ret, n = r.call(0xc63cd778, [OUT, C], sp=SP, max_steps=1000000)
    m = e.mem(OUT, 0xa0); print('0xc63cd778 output (%d instructions): LTE %s | %s | %s | %s' % (n, short(m[:0x40]), short(m[0x40:0x60]), short(m[0x60:0x80]), short(m[0x80:0xa0])))
    print('flag bytes C+0x19a79..7b: %s; D+0x19910 block first 0x10: %s' % (e.mem(D + 0x19a79, 3).hex(), e.mem(D + 0x19910, 0x10).hex()))
finally: e.close()
