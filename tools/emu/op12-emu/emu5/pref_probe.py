import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from boot2 import *
def bands(m): return [i + 1 for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
def short(m): b = bands(m); return 'all' if len(b) == len(m) * 8 else b
e, r, tabs, info = boot2(sys.argv[1])
try:
    p, = struct.unpack('<I', e.mem(D + 0x1cc08, 4)); print('D+0x1cc08 -> %08x (BANDPREF %08x)' % (p, BANDPREF))
    for off, n in ((0x140, 0x40), (0x180, 0x20), (0x1a0, 0x20), (0x1c0, 0x20), (0x280, 0x40), (0x2c0, 0x20), (0x2e0, 0x20), (0x300, 0x20), (0x320, 0x40), (0x500, 0x40), (0x540, 0x20), (0x560, 0x20), (0x580, 0x20), (0x1ea0, 0x40), (0x1ee0, 0x20), (0x1f00, 0x20), (0x1f20, 0x20)):
        print('  pref+0x%x: %s' % (off, short(e.mem(p + off, n))))
    print('single-SIM query 0xc64ffaf4 ->', r.call(0xc64ffaf4, [0], sp=SP)[0])
    OUT = 0x5d000000; e.write(OUT, b'\0' * 0x100); ret, n = r.call(0xc63cd558, [OUT, C], sp=SP, max_steps=1000000)
    m = e.mem(OUT, 0xa0); print('0xc63cd558 output: LTE %s | %s | %s | %s' % (short(m[:0x40]), short(m[0x40:0x60]), short(m[0x60:0x80]), short(m[0x80:0xa0])))
finally: e.close()
