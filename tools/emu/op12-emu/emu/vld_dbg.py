import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v
card, tabs = card513(); text = b'b3A[4]A[1]-n78A[4:100]A[1:100];'
e, r, steps = start(card, tabs, verbose=False)
try:
    n, steps = v.build_index0(e, r, 'mrdc')
    m = CONT['mrdc']
    print('index[0] header', e.mem(m + 0x18678, 8).hex(' '), '| LTE header', e.mem(m + 0x7e8, 8).hex(' '))
    # NR slot of n78: slot number from the static band table
    import segmem
    slot = struct.unpack('<h', segmem.rd(0xbfbb6bd6 + 78 * 2, 2))[0]; print('n78 slot', slot)
    sb = m + 0x18678 + 8 + slot * 0x88; raw = e.mem(sb, 0x88); print('n78 slot raw', raw.hex(' ', 4))
    for off in (0, 0x28):
        p, = struct.unpack_from('<I', raw, off); L = e.mem(p, 0x24); print('  list @+%x -> %x: %s' % (off, p, L.hex(' ', 4)))
        data, _, size, _, cnt = struct.unpack('<5I', L[:20])
        if data: print('    first', e.mem(data, min(cnt, 12) * size).hex(' ', 4))
    print('  embedded list', raw[4:0x28].hex(' ', 4))
    lb = m + 0x7e8 + 8 + (3 - 1) * 0xc0; raw = e.mem(lb, 0xc0); print('B3 slot raw', raw[:0x40].hex(' ', 4))
    p, = struct.unpack_from('<I', raw, 0); L = e.mem(p, 0x24); print('  L1', L.hex(' ', 4))
    steps, msgs, lists = v.parse(e, r, text); c = lists['mrdc'][0]; print('parsed', c[:24].hex(' ', 4), 'count', c[0xb0])
    r.verbose = True
    e.write(v.LIST, b'\0' * 0x40); r.call(0xc63facdc, [v.LIST, 0x64, 4, 0, 4], sp=SP)
    e.write(SCR + 0x1000, c)
    # stop after the candidate search to see what it returned
    r.stubs[0xc63c1894] = ('stop', 0)
    ret, st = r.call(0xc63c1780, [C, SCR + 0x1000, rf_table(e, 'mrdc'), 2, v.LIST], sp=SP, max_steps=5000000)
    print('candidate search returned r0=%d after %d' % (ret, st))
finally: e.close()
