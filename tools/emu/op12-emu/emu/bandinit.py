"""Run the NR RRC band-type table initialiser (0xc656c094) and show the masks it fills."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
S = str(_paths.SCRATCH)
BASE = 0xc390d938
MASKS = {'band <= 255': 0x550, 'band > 255': 0x590, 'type 2': 0x5d0, 'type 1': 0x610, 'type 3': 0x650, 'type 4': 0x690}
def band_init(r):
    """Returns the instruction count. Needs the message and sub-id stubs of the caller."""
    flag = r.e.mem(0xc445f000 + 0x8ab, 1)[0]
    ret, steps = r.call(0xc656c094, [0], sp=0x20000000, max_steps=3000000)
    return flag, steps
def masks(e):
    out = {}
    for name, off in MASKS.items():
        raw = e.mem(BASE + off, 0x40); out[name] = [b + 1 for b in range(512) if raw[b >> 3] >> (b & 7) & 1]
    return out
if __name__ == '__main__':
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        r = Runner(e, {0xc5e88a84: ('rf init done', 1), 0xc5e7cf10: ('subid', 0), 0xc6237830: ('msg', 0), 0xc6237828: ('msg', 0), 0xc6237058: ('msg', 0), 0xc623727c: ('msg', 0), 0xc6237060: ('fatal', 0)}, verbose=True)
        print('flag byte gp+0x8ab = %d, instructions %d' % band_init(r))
        for k, v in masks(e).items(): print(k, len(v), v)
    finally: e.close()
