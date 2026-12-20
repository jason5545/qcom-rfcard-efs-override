"""Where the per-band bandwidth masks come from: the answer to the feature query 0xc61585fc is varied, and the per-band
record of n78 and the result of the bandwidth accessor 0xc63aa424 are printed. usage: bw_probe.py <hwid> <answer>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import boot as B
from boot import *
B.EXTRA[0xc61585fc] = ('modem feature query, answer %s' % sys.argv[2], int(sys.argv[2], 0))
e, r, tabs, info = boot(sys.argv[1]); print(info)
try:
    REC, = struct.unpack('<I', e.mem(D + 0x1340, 4)); n, = struct.unpack('<H', e.mem(REC, 2))
    print('D+0x1cb90 %d, D+0x1cb92 %02x' % (e.mem(D + 0x1cb90, 1)[0], e.mem(D + 0x1cb92, 1)[0]))
    for i in range(n):
        rec = e.mem(REC + 4 + i * 0x2a0, 0xa4)
        if struct.unpack_from('<H', rec, 0)[0] in (78, 1, 41): print('  n%d record +0x00..0x60: %s' % (struct.unpack_from('<H', rec, 0)[0], rec[:0x60].hex()))
    for band in (78, 1, 41):
        for idx in (0, 1, 2, 3):
            try: ret, st = r.call(0xc63aa424, [0, band - 1, idx, 1], sp=SP, max_steps=2000000); print('  0xc63aa424(n%d, scs index %d) -> %08x (%d instructions)' % (band, idx, ret, st))
            except RuntimeError as ex: print('  0xc63aa424 STOPPED', str(ex)[:200]); break
finally: e.close()
