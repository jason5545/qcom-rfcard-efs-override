import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import bld2_run as b
from vld_ctx import *
import vld_run as v
card, tabs = card513(); e, r, steps = start(card, tabs)
def elems(kind, base, slot, mode):
    stride = 0x1cc4
    o = CONT[kind] + base + mode * stride + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
    return [e.mem(data + i * size, size).hex() for i in range(count)] if data and size == 16 else (data, size, count)
try:
    v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca')
    st, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); print('conversion mrdc', v.convert(e, r, 'mrdc'), 'nrca', v.convert(e, r, 'nrca'))
    slot, = struct.unpack('<H', e.mem(0xbfbb6bd8 + 2 * 77, 2))
    for kind, base in (('nrca', 0x7f0), ('mrdc', 0x18684)):
        for mode in (0, 1): print(kind, 'index[%d], n78 slot:' % mode, elems(kind, base, slot, mode))
    for mode in (0, 1):
        o = CONT['mrdc'] + 0x7f4 + mode * 0xbf48 + 6 * 0xc0; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
        print('mrdc index[%d], LTE band 7:' % mode, [e.mem(data + i * size, size).hex() for i in range(count)] if data else (data, size, count))
finally: e.close()
