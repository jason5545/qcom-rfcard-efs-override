import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v, mid_run as m
card, tabs = card513(); e, r, steps = start(card, tabs); r.stubs[0xc63c1780] = ('probe', m.probe); r.stubs[0xc59ba3c8] = ('fs', m.lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
try:
    v.build_index0(e, r, 'mrdc'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
    st, mm, lists = v.parse(e, r, b'b3A[2]A[1]-n78A[4:100]A[1:100];'); print('reference key from the string parser:', lists['mrdc'][0][:36].hex())
    for tag, rec in eval(sys.argv[1]):
        n0 = len(r.msgs); ret, steps, idx, ts, ms = m.validate(e, r, [(3, 1, 1)], [rec])
        print(tag, '-> ret', ret, 'key', [k[:36].hex() for k in m.keys], 'idx', idx[:16].hex())
        for (f, t), a in r.msgs[n0:][-3:]:
            if t.strip(': =') and not t.strip(': ').startswith(('CAP_BC_VLD:dl', 'CAP_BC_VLD:ul', 'LTE band', 'Number')): print('     ', t.strip(': ')[:230], [hex(x) for x in a[:5]], 'stack', [hex(x) for x in a[5:]] if len(a) > 5 else '')
finally: e.close()
