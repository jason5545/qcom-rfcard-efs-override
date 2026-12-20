"""The rest of the vendor's capability-context initialiser, run as it is after the part vld_ctx.start() already runs.

vld_ctx.start() runs the initialiser 0xc5e80030 from 0xc5e803f8 to 0xc5e80608 (the loops that attach the list objects).
Here it goes on from 0xc5e80608 to the end of the routine (0xc5e80794): 0xc63af200, six timer definitions, 0xc63a9df4,
0xc63f1f94 (fetches the RF tables from the RF driver; replaced, see below), 0xc63b1098 (walks the RF tables and builds
the per-band indexes and the per-band NR records), 0xc63aef80(sub, C, 1, 0) (allocates and fills the per-band-group
tables), 0xc63b1d48, 0xc63ec850, 0xc656c49c, 0xc63dc20c.
Replaced: 0xc63f1f94 -> 1 (the three RF tables are the descriptors copied from the card file by vld_ctx.start(), not
fetched through the RF driver), the timer calls, the RF feature query 0xc662421c, plus the stand-ins of vld_ctx.
Set by hand: the RF band masks in the second context block (every band), the band preference (every band).
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json, time
from vld_ctx import *
import vld_run as v, cardsel
Q, FLAGS = 0x57000000, 0x5a000000
EXTRA = {0xc5b0e4a4: ('subscription of the message', 0), 0xc5e7cf08: ('0xc5e7cf08 (not read)', 0), 0xc64ffadc: ('0xc64ffadc (not read)', 0), 0xc64b66f4: ('0xc64b66f4 (not read)', 0), 0xc5ef6e60: ('0xc5ef6e60 (not read)', 0),
         0xc662421c: ('RF feature query 0xc (answers: not available)', 1), 0xc63f1f94: ('RF table fetch (tables are the card descriptors already in place)', 1),
         0xc63af200: ('device settings reader 0xc63af200 (answers 0; its result is one flag byte at D+0x1cd6e)', 0),
         0xc63a9df4: ('0xc63a9df4 (enters operating-system code; purpose not read)', 0),
         0xc6501b04: ('state/lock helper behind 0xc63b1ef4..0xc63b1f24', 0), 0xc6503228: ('helper behind 0xc63b5c38/0xc63b5c40', 0),
         0xc4998a40: ('RF getter 0xc4998a40 (answers: nothing)', 0),
         0xc61585fc: ('modem feature query (0xc4cc6450, reads hardware data that is not in the image); answered 1 = available, an assumption', 1),
         0xc63adad8: ('LTE band mask from LTE RRC (0xc5932984); a 0x28-byte mask set by hand, every band', 0x5c000000),
         0xc656c49c: ('policy-manager query at the end of the initialiser (0xc656c49c)', 0), 0xc5e7ec9c: ('message header', 0), 0xc63a9ce8: ('message send', 0),
         0xc64f00c0: ('timer definition', 0), 0xc64f035c: ('timer query', 0), 0xc64f02a0: ('timer clear', 0), 0xc64f0190: ('timer set', 0), 0xc5a40010: ('time stamp', 0)}
ARG = 0x5b000000
def boot(hwid, verbose=False, extra=None, max_steps=600000000):
    """vld_ctx.start() first (card image, RF table copies, band-type tables), then the whole initialiser 0xc5e80030 from
    its entry: it clears the context and sets every pointer itself. The two inputs that live inside the context and are
    set by hand are put back when the routine reaches 0xc5e803f8 (after its memset)."""
    card, tabs = cardsel.card(hwid); e, r, steps = start(card, tabs, verbose=verbose)
    r.stubs.update(EXTRA)
    if extra: r.stubs.update(extra)
    e.write(Q, b'\0' * 0x4000); e.write(Q + 0x22c8, b'\xff' * 0x30); e.write(Q + 0x22f8, b'\xff' * 0xc0); e.write(ARG, b'\0' * 0x100); e.write(0x5c000000, b'\xff' * 0x40)
    def inputs(r_, regs): e.write(C + 4, struct.pack('<I', Q)); e.write(D + 0x1cc08, struct.pack('<I', BANDPREF))
    r.stubs[0xc5e803f8] = ('probe', inputs)
    r.stubs[0xc5e80794] = ('stop', 0); t0 = time.time(); r._probed = None
    try: ret, n = r.call(0xc5e80030, [ARG], sp=SP, max_steps=max_steps)
    finally: del r.stubs[0xc5e80794]; del r.stubs[0xc5e803f8]
    at = (e.reg(PC) - K) & 0xFFFFFFFF
    return e, r, tabs, {'card': cardsel.describe(hwid), 'boot instructions': n, 'stopped at': hex(at), 'seconds': round(time.time() - t0)}
if __name__ == '__main__':
    e = None
    try:
        e, r, tabs, info = boot(sys.argv[1], verbose='-v' in sys.argv); print(info)
    except RuntimeError as ex: print('STOPPED', str(ex)[:1200])
    finally:
        if e: e.close()
