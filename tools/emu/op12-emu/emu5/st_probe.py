"""What the status byte of an index element is decided on (0xc63df0ec): every mask comparison 0xc63c1b94(a, b) made
there is logged with both 0x20-byte masks, its caller and its answer, and the three masks of block P the function
picks by type (P+0x178 type 2, P+0x198 type 3, P+0x1b8 type 4) are printed, with who wrote them.
usage: st_probe.py <hwid> [--watch]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from boot2 import *
import vld_ctx
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
def bands(m): return [i + 1 for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
e, r, tabs, info = boot2(sys.argv[1]); print(info)
try:
    e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    if '--watch' in sys.argv: r.watch = [(PB + 0x178, 0x20), (PB + 0x198, 0x20), (PB + 0x1b8, 0x20)]
    for fn, args in ((0xc63b5ce4, [0, C, FLAGS]), (0xc63d2b70, [0, C]), (0xc63de7e4, [0, C]), (0xc63dea4c, [0, C])):
        n0 = len(r.hits); r._probed = None; ret, n = r.call(fn, args, sp=SP, max_steps=100000000)
        for spc, wa, old, new, lr in r.hits[n0:]: print('  in 0x%08x: pc %08x writes P+0x%x: %s' % (fn, spc, wa - PB, bands(new)))
    r.watch = None
    for off, nm in ((0x178, 'type 2 (MRDC)'), (0x198, 'type 3 (NR-CA)'), (0x1b8, 'type 4 (NR-DC)')): print('P+0x%x %s: %s' % (off, nm, bands(e.mem(PB + off, 0x20))))
    for off in (0, 0x40, 0x80, 0xc0): print('P+0x%x: %s' % (off, bands(e.mem(PB + off, 0x20))))
    print('P+0xe0..0xf8: %s' % e.mem(PB + 0xe0, 0x18).hex())
    cur = {}; log = []
    def pe(r_, regs): cur['t'] = regs[3]; cur['n'] = 0
    def pc(r_, regs):
        lr = (e.reg(LR) - K) & 0xffffffff
        if 0xc63df0ec <= lr < 0xc63df800: log.append([cur.get('t'), lr, bands(e.mem(regs[0], 0x20)), bands(e.mem(regs[1], 0x20)), None])
    def pret(r_, regs):
        if log and log[-1][4] is None: log[-1][4] = regs[0]
    r.stubs[0xc63df0ec] = ('probe', pe); r.stubs[0xc63c1b94] = ('probe', pc)
    for a in (0xc63df508, 0xc63df51c): r.stubs[a] = ('probe', pret)
    # the answer is in r0 at the instruction after each call: 0xc63df508 (first) and 0xc63df520 (second)
    r.stubs[0xc63df520] = ('probe', pret)
    r._probed = None; ret, n = r.call(0xc63dec48, [0, C], sp=SP, max_steps=900000000); print('evaluation: %d instructions, %d comparisons' % (n, len(log)))
    seen = set()
    for t, lr, a, b, ans in log:
        k = (t, lr, tuple(a), tuple(b), ans)
        if k in seen: continue
        seen.add(k); print('  type %s at %08x: %s vs %s -> %s' % (t, lr, a, b, ans))
finally: e.close()
