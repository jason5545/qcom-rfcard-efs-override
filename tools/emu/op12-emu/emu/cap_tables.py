"""cap_band_combo_v2 through the vendor code: band-type init, string parser (as nr5g_rrc_cap_efs_get_add_band_combo calls it), then the lists it leaves."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
import bandinit
S = str(_paths.SCRATCH)
CTX, HOLD, STR, SCR, SP = 0x50000000, 0x4ff00000, 0x51000000, 0x52000000, 0x20000000
LISTS = {'mrdc': SCR + 0x400, 'nrca': SCR + 0x408, 'nrdc': SCR + 0x410}        # C+0x19a40, +0x19a48, +0x19a50
A = lambda r, regs: r.alloc(regs[0])
STUBS = {0xc62ecc80: ('ctx', HOLD), 0xc63e25b4: ('lock', 0), 0xc5e7cf10: ('subid', 0), 0xc5e88a84: ('rf init done', 1),
         0xc6237830: ('msg', 0), 0xc6237828: ('msg', 0), 0xc6237058: ('msg', 0), 0xc623727c: ('msg', 0), 0xc626e7e0: ('msg', 0),
         0xc64b6878: ('malloc', A), 0xc64b6bfc: ('malloc', A), 0xc64b67c4: ('malloc', A), 0xc64b6d30: ('free', 0), 0xc64b6c9c: ('free', 0),
         0xc64b6ad0: ('realloc', lambda r, regs: r.realloc(regs[0], regs[1])), 0xc6237060: ('fatal', 0),
         0xa9c1bf98: ('new', A), 0xa9005ee0: ('alloc', A), 0xa9006d44: ('free', 0), 0xa9c1bfa0: ('delete', 0)}
def start(verbose=False):
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE); r = Runner(e, dict(STUBS), verbose=verbose)
    e.write(HOLD, struct.pack('<I', CTX))
    flag, steps = bandinit.band_init(r)
    return e, r
def parse(e, r, text):
    e.write(STR, text + b'\0' * 16); e.write(CTX + 0x1a430, struct.pack('<II', len(text), STR))
    e.write(SP, struct.pack('<4I', LISTS['nrdc'], 0, 0, 0)); n0 = len(r.msgs)
    ret, steps = r.call(0xc63e35a8, [0, SCR, LISTS['nrdc'], SCR + 0x200, LISTS['mrdc'], LISTS['nrca']], sp=SP, max_steps=30000000)
    return ret, steps, r.msgs[n0:]
def lists(e):
    out = {}
    for name, p in LISTS.items():
        n, ptr = struct.unpack('<H2xI', e.mem(p, 8)); out[name] = [e.mem(ptr + i * 0xb8, 0xb8) for i in range(n)] if ptr else []
    return out
if __name__ == '__main__':
    text = open(sys.argv[1], 'rb').read()
    e, r = start(verbose='-v' in sys.argv)
    try:
        ret, steps, msgs = parse(e, r, text)
        print('parser returned %d after %d instructions' % (ret, steps))
        for (f, t), args in msgs:
            if 'processing' not in t: print('   [%s] %s %s' % (f, t.strip()[:150], [hex(a) for a in args[:3]]))
        L = lists(e)
        print({k: len(v) for k, v in L.items()})
        json.dump({k: [c.hex() for c in v] for k, v in L.items()}, open(sys.argv[2], 'w'))
    finally: e.close()
