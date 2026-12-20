import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from boot import *
e, r, tabs, info = boot(sys.argv[1])
try:
    REC, = struct.unpack('<I', e.mem(D + 0x1340, 4)); m = e.mem(REC + 0x8dc4, 0x108)
    print('band -> record map (non-0xff/non-zero entries):', {i + 1: m[i] for i in range(len(m)) if m[i] not in (0,)} , 'map[77] =', m[77], 'map[0] =', m[0])
    OUT = 0x5d000000
    for band in (78, 1):
        e.write(OUT, b'\0' * 0x100); n0 = len(r.msgs); ret, st = r.call(0xc63a7b94, [band - 1, OUT], sp=SP, max_steps=2000000)
        print('0xc63a7b94(n%d) -> %x, %d instructions; out: %s' % (band, ret, st, e.mem(OUT, 0x50).hex())); print('   messages', [x[0][1][:80] for x in r.msgs[n0:]])
        r.verbose = True; ret, st = r.call(0xc63aa424, [0, band - 1, 1, 1], sp=SP, max_steps=2000000); r.verbose = False; print('0xc63aa424 ->', hex(ret), st)
finally: e.close()
