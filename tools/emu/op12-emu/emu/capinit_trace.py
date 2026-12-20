import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from capinit import *
PROBES = [0xc63da10c, 0xc63dcc74, 0xc63b51a8, 0xc63b6d90, 0xc63badbc, 0xc63dbf7c, 0xc63b5b78, 0xc63b69ac, 0xc642dc7c, 0xc63b465c, 0xc63bcb18, 0xc63bcadc, 0xc63bca80, 0xc63b8510, 0xc63b8614, 0xc63c6cb4, 0xc63aef78, 0xc63bc27c, 0xc63bc3c8, 0xc63bcb54, 0xc63b82f8, 0xc63f47dc, 0xc63adae8, 0xc63b346c] + [int(x, 16) for x in sys.argv[2:]]
e, r, tabs, info = setup(sys.argv[1])
try:
    for a in PROBES: r.stubs[a] = ('probe', note('%08x' % a))
    try: print('refresh', refresh(e, r)[:2])
    except RuntimeError as ex: print('STOPPED', str(ex)[:300])
    for tag, regs, lr in calls[-40:]: print('  entered %s from %08x r0-3=%s' % (tag, lr, ' '.join('%x' % x for x in regs)))
finally: e.close()
