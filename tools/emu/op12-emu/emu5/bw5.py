"""Stored per-band NR records (+0x20: bandwidth masks, 4 bytes per spacing index) and the bandwidth accessor
0xc63aa424, under the settings of boot2. usage: bw5.py <hwid> <f1f94> <rfinit> <rflut>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, hashlib
from boot2 import *
REC = 0xe02bee88
e, r, tabs, info = boot2(sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]); print(info)
try:
    n, = struct.unpack('<H', e.mem(REC, 2)); allrec = b''
    for i in range(n):
        rec = e.mem(REC + 4 + i * 0x2a0, 0x2a0); allrec += rec
        print('  n%-3d +0x20 %s  +0x38 %s  +0x50 %s' % (struct.unpack_from('<H', rec, 0)[0], rec[0x20:0x38].hex(), rec[0x38:0x50].hex(), rec[0x50:0x58].hex()))
    print('  records sha256 %s; settings block D+0x178..0x1330 sha256 %s' % (hashlib.sha256(allrec).hexdigest()[:16], hashlib.sha256(e.mem(D + 0x178, 0x1330 - 0x178)).hexdigest()[:16]))
    for band in (78, 1, 41):
        out = []
        for idx in range(5):
            ret, st = r.call(0xc63aa424, [0, band - 1, idx, 1], sp=SP, max_steps=2000000); out.append('%04x' % ret)
        print('  0xc63aa424(n%d, spacing index 0..4) -> %s' % (band, ' '.join(out)))
    print('  stand-ins used:', {('%08x %s' % (a, nme[:60])): sum(1 for x in r.log if x[0] == a) for a, (nme, _) in r.stubs.items() if a in (0xc5e88a84, 0xc6333b00, 0xc63f1f94, 0xc61585fc, 0xc662421c) and any(x[0] == a for x in r.log)})
finally: e.close()
