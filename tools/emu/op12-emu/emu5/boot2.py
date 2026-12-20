"""boot.py with the three things the fifth round settled about the per-band bandwidth masks made selectable.

 f1f94   'vendor' (default): 0xc63f1f94 runs as it is (it was replaced by a stand-in in boot.py on a wrong reading of
         what it does). 'stub': as in boot.py.
 rfinit  what the RF-initialised query 0xc5e88a84 answers. It is `r0 = memub(gp+0x8ab)`; the byte is 2 in the image and
         the RF initialiser (0xc4d73030.., writes at 0xc4d7335c and 0xc4d73478) sets it to 1 on success, 0 otherwise.
         1 (default) is the state of a phone whose radio works.
 rflut   the RF driver's bandwidth query 0xc6333b00 -> 0xc47c41e0(rf band, scs index, u16 *mask), called by
         0xc63a7634 when rfinit is 1. Its data is built by the RF initialiser from the card's signal paths through the
         RF card object (0xc44b8e1c stops with the vendor's fatal error when that object does not exist), which is not
         run here. 'all' (default): stand-in, every bandwidth (the vendor's static per-band table 0xc63a76f4 then
         limits it); 'vendor': no stand-in (the RF code runs and fails as in boot.py: the mask comes back 0);
         an int: that mask for every band and spacing.
 pref    the four sets at +0x280 (0x40 bytes), +0x2c0, +0x2e0, +0x300 (0x20 bytes each) of the block at D+0x1cc08
         (0xe0305128, the address the initialiser itself stores). vld_ctx.start() fills them with ones by hand, on the
         third round's reading that they are a band preference. They are sets of entry numbers of the table at
         0xc3742240 (see findings); the vendor code 0xc63e945c sets bits in them itself. 'hand' (default, as before):
         all ones; 'vendor': cleared before the initialiser, so only what the vendor code sets is there.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import boot as B
from boot import *
def boot2(hwid, f1f94='vendor', rfinit=1, rflut='all', pref='hand', extra=None, verbose=False, max_steps=600000000):
    ex = {}
    saved = dict(B.EXTRA); saved_start = B.start
    if pref == 'vendor':
        def start2(card, tabs, verbose=False):
            e, r, steps = saved_start(card, tabs, verbose=verbose); e.write(BANDPREF + 0x280, b'\0' * 0xa0); return e, r, steps
        B.start = start2
    try:
        if f1f94 == 'vendor': B.EXTRA.pop(0xc63f1f94, None)
        ex[0xc5e88a84] = ('RF-initialised query (gp+0x8ab), answered %d' % rfinit, rfinit)
        if rflut != 'vendor':
            m = 0xffff if rflut == 'all' else int(rflut)
            def lut(r, regs):
                if regs[2]: r.e.write(regs[2], struct.pack('<H', m))
                return 1
            ex[0xc6333b00] = ('RF bandwidth query, stand-in: mask %04x for every band and spacing' % m, lut)
        # 0xc5ad4e88 jumps to the same code as the context getter 0xc62ecc80 (0xa9000230: `r0 = memw(r0+0x14)`); the comparator
        # 0xc5e88fc4 that sorts the NR band index list uses it
        ex[0xc5ad4e88] = ('ctx', C)
        if extra: ex.update(extra)
        e, r, tabs, info = B.boot(hwid, verbose=verbose, extra=ex, max_steps=max_steps)
    finally:
        B.EXTRA.clear(); B.EXTRA.update(saved); B.start = saved_start
    info['settings'] = {'0xc63f1f94': f1f94, 'RF-initialised answer': rfinit, 'RF bandwidth query': rflut, 'sets at D+0x1cc08 +0x280..0x320': pref}
    return e, r, tabs, info
