import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import bld2_run as b
from vld_ctx import *
import vld_run as v
card, tabs = card513(); e, r, steps = start(card, tabs)
try:
    for a, t in ((0xc63a0980, 'nr mask test'), (0xc5e86b24, 'lte mask test'), (0xc63cfe54, 'add band'), (0xc63fb150, 'append')): r.stubs[a] = ('probe', b.probe(t))
    v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca')
    BL = 0x59000000; bands = [(0, 3), (0, 7), (1, 78), (1, 41)]
    e.write(BL, b''.join(struct.pack('<BBHI', t, 0, x, 0) for t, x in bands)); e.write(C + 0x1ba0, struct.pack('<H', len(bands))); e.write(C + 0x1ba4, struct.pack('<I', BL))
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4)); e.write(PB, b'\xff' * 0x100)
    r._probed = None; ret, steps = r.call(0xc63cff24, [0, C], sp=SP, max_steps=5000000); print('0xc63cff24 returns', ret, steps)
    for t, regs, lr in b.log: print(t, ['%x' % x for x in regs[:3]], '%08x' % lr)
    print(b.worklists(e))
    for kind in ('nrca', 'mrdc'):
        c = CONT[kind]; print(kind, 'mode byte', e.mem(c + MODE[kind], 1)[0], 'flags', e.mem(c + INDEX0[kind], 2).hex())
    # per-band slot of n78 and the list object there
    slot, = struct.unpack('<H', e.mem(0xbfbb6bd8 + 2 * 77, 2)); print('slot of n78', slot)
    for kind, base in (('nrca', 0x7f0), ('mrdc', 0x18684)):
        o = CONT[kind] + base + slot * 0x88; print(kind, 'list object at slot', struct.unpack('<5I', e.mem(o, 20)))
    o = CONT['mrdc'] + 0x7f4 + 2 * 0xc0; print('mrdc LTE band 3 list object', struct.unpack('<5I', e.mem(o, 20)))
    for kind, base in (('nrca', 0x7f0), ('mrdc', 0x18684)):
        o = CONT[kind] + base + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
        print(kind, 'elements of the n78 slot:', [e.mem(data + i * size, size).hex() for i in range(count)])
finally: e.close()
