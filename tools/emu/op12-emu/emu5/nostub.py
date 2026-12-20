"""boot with some of boot.EXTRA's stand-ins removed, to see what the vendor code does there. usage: nostub.py <hwid> <addr hex>..."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys
import boot as B
from boot import *
for a in sys.argv[2:]: B.EXTRA.pop(int(a, 16))
e = None
try:
    e, r, tabs, info = boot(sys.argv[1], verbose='-v' in sys.argv); print(info)
    print('stubs hit:', {('%08x %s' % (a, n)): sum(1 for x in r.log if x[0] == a) for a, (n, _) in r.stubs.items() if n not in ('msg', 'malloc', 'free', 'lock', 'unlock', 'ctx', 'subid') and any(x[0] == a for x in r.log)})
except RuntimeError as ex: print('STOPPED', str(ex)[:700])
finally:
    if e: e.close()
