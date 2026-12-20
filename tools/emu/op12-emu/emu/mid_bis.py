import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v, mid_run as m
card, tabs = card513(); e, r, steps = start(card, tabs); r.stubs[0xc63c1780] = ('probe', m.probe); r.stubs[0xc59ba3c8] = ('fs', m.lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
def var(ks):
    b = bytearray(m.nr_band(78))
    for k in ks: b[k] = 1
    return bytes(b)
try:
    v.build_index0(e, r, 'mrdc'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
    for ks in eval(sys.argv[1]):
        ret, steps, idx, ts, ms = m.validate(e, r, [(3, 1, 1)], [var(ks)])
        print(list(ks)[:1], list(ks)[-1:], '-> ret', ret, 'NR word', m.keys[0][12:24].hex() if m.keys else None, 'idx', idx[:12].hex(), [x[:70] for x in ms if not x.startswith(('CAP_BC_VLD', 'Number', 'LTE band', 'RRCCAP_BC_VLD'))][-5:])
finally: e.close()
