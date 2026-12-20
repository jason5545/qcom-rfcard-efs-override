"""Step 1: context, slot loops, RF accessor, and the vendor's per-combination index builder for MRDC (0xc63d8b6c) on combination 0."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, time
from vld_ctx import *
card, tabs = card513()
e, r, steps = start(card, tabs, verbose='-v' in sys.argv)
try:
    print('slot loops: %d instructions' % steps)
    m = CONT['mrdc']
    for name, base, stride in (('MRDC index[0] NR slot 0', m + 0x18678 + 8, 0x88), ('MRDC index[1] NR slot 0', m + 0x1a33c + 8, 0x88), ('MRDC index[0] LTE slot 0', m + 0x7e8 + 8, 0xc0), ('MRDC index[1] LTE slot 0', m + 0x7e8 + 0xbf48 + 8, 0xc0)):
        print('  %s: pointers %s | next slot %s' % (name, e.mem(base, 0x30).hex(' ', 4), e.mem(base + stride, 4).hex()))
    t = rf_table(e, 'mrdc'); x = expand(e, r, 'mrdc', 0)
    print('combo 0', [e.mem(p, 12).hex() for p in struct.unpack('<12I', x[:48]) if p])
    t0 = time.time()
    try:
        ret, steps = r.call(0xc63d8b6c, [t, C, EXP, 0], sp=SP, max_steps=2000000)
        print('index builder returned %x after %d instructions, %.1f s' % (ret, steps, time.time() - t0))
    except RuntimeError as ex: print('STOPPED', str(ex)[:1200])
finally: e.close()
