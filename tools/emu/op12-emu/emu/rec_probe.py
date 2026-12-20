"""What the vendor index builders leave in the per-band NR records (D+0x1340: count u16, then 0x2a0 bytes per band from +4)
and in block P (D+0x1344). usage: rec_probe.py <hwid>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v, cardsel
card, tabs = cardsel.card(sys.argv[1]); e, r, steps = start(card, tabs)
try:
    REC, = struct.unpack('<I', e.mem(D + 0x1340, 4)); PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    def show(tag):
        n, = struct.unpack('<H', e.mem(REC, 2)); print(tag, 'record count', n, 'NR band mask D+0x58', e.mem(D + 0x58, 0x20).hex(), 'LTE band mask D+0x158', e.mem(D + 0x158, 0x20).hex())
        for i in range(min(n, 60)):
            rec = e.mem(REC + 4 + i * 0x2a0, 0x2a0); nz = sum(1 for b in rec if b)
            print('   rec %2d: band n%d, %d non-zero bytes; first 0x60: %s' % (i, struct.unpack_from('<H', rec, 0xa0)[0] + 1, nz, rec[:0x60].hex()))
        print('   block P: NR list count %d ptr %x, LTE list count %d, +0xe0.. %s' % (struct.unpack('<H', e.mem(PB + 0x104, 2))[0], struct.unpack('<I', e.mem(PB + 0x108, 4))[0], e.mem(PB + 0x2d0, 1)[0], e.mem(PB + 0xe0, 0x14).hex()))
    show('after start():')
    print('mrdc index', v.build_index0(e, r, 'mrdc')); show('after the MRDC index builder:')
    print('nrca index', v.build_index0(e, r, 'nrca')); show('after the NR-CA index builder:')
finally: e.close()
