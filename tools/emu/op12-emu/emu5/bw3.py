"""Per-band NR record after the vendor initialiser: stored record vs. the record the static builder gives.
usage: bw3.py <hwid> [--watch]   (--watch: who writes the stored records' +0x20..+0x38 during the initialiser)"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import boot as B
from boot import *
REC = 0xe02bee88
def show(tag, rec): print('  %s band %d: +0x00 %s | +0x20 %s | +0x38 %s | +0x50 %s' % (tag, struct.unpack_from('<H', rec, 0)[0], rec[:0x20].hex(), rec[0x20:0x38].hex(), rec[0x38:0x50].hex(), rec[0x50:0xa0].hex()))
if '--watch' in sys.argv:
    import vld_ctx
    orig = vld_ctx.start
    def start2(card, tabs, verbose=False):
        e, r, steps = orig(card, tabs, verbose=verbose); r.watch = [(REC + 4 + i * 0x2a0 + 0x20, 0x18) for i in range(3)] + [(REC, 2)]; return e, r, steps
    B.start = start2
e, r, tabs, info = boot(sys.argv[1]); print(info)
try:
    for spc, wa, old, new, lr in r.hits: print('  write at pc %08x (lr %08x) to %08x: %s -> %s' % (spc, (lr - K) & 0xffffffff, wa, old.hex(), new.hex()))
    r.watch = None
    n, = struct.unpack('<H', e.mem(REC, 2)); print('records', n)
    for i in range(n): show('stored[%d]' % i, e.mem(REC + 4 + i * 0x2a0, 0xa0))
    OUT = 0x5d000000
    for band in (78, 1, 41, 3):
        for fn, nm in ((0xc63a60f8, 'static table 0xc63a60f8'), (0xc63a7aac, 'fresh 0xc63a7aac')):
            e.write(OUT, b'\0' * 0x100)
            try: ret, st = r.call(fn, [band - 1, OUT], sp=SP, max_steps=3000000); show('%s (%d instr)' % (nm, st), e.mem(OUT, 0xa0))
            except RuntimeError as ex: print('  %s n%d STOPPED %s' % (nm, band, str(ex)[:300]))
finally: e.close()
