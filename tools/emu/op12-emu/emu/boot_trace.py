import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys
from boot import *
seen = []
def note(tag):
    def f(r, regs): seen.append((tag, regs[:4], (r.e.reg(LR) - K) & 0xFFFFFFFF))
    return f
P = [0xc5e88a44, 0xc5e807cc, 0xc63af200, 0xc63a9df4, 0xc63b1098, 0xc63aef80, 0xc63b1d48, 0xc63ec850, 0xc63b1f00, 0xc656c49c, 0xc63b1ef4, 0xc5e7ec9c, 0xc63a94f4, 0xc63a9ce8, 0xc64ffadc, 0xc63dc20c, 0xc5a9a4ac] + [int(x, 16) for x in sys.argv[2:]]
e = None
try:
    e, r, tabs, info = boot(sys.argv[1], extra={a: ('probe', note('%08x' % a)) for a in P if a not in EXTRA}); print(info)
except RuntimeError as ex: print('STOPPED', str(ex)[:300])
finally:
    if e: e.close()
    for tag, regs, lr in seen[-25:]: print('  entered %s from %08x r0-3=%s' % (tag, lr, ' '.join('%x' % x for x in regs)))
