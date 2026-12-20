import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from boot2 import *
e, r, tabs, info = boot2(sys.argv[1])
try:
    n, = struct.unpack('<H', e.mem(0xc3742262, 2)); print('count at 0xc3742262:', n, 'start index pref+0x220e:', struct.unpack('<H', e.mem(BANDPREF + 0x220e, 2))[0], 'pref+0x221c:', struct.unpack('<H', e.mem(BANDPREF + 0x221c, 2))[0])
    a1 = struct.unpack('<%dH' % 256, e.mem(0xc3746e6a, 512)); ty = e.mem(0xc374706a, 256); a2 = struct.unpack('<%dH' % 256, e.mem(0xc374716a, 512))
    print('entries (index: first, type, second):', [(i, a1[i], ty[i], a2[i]) for i in range(256) if a1[i] or ty[i] or a2[i]][:140])
    n2, = struct.unpack('<H', e.mem(0xc3747370, 2)); print('second table 0xc3747370 count', n2)
    print('gp-based static around 0xc3742240:', e.mem(0xc3742240, 0x40).hex())
finally: e.close()
