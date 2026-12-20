"""Run the vendor cap_band_combo string parser (source 1, mode 0) on a file and report what it says."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(__file__))
from rsp import *; from run import *
S = str(_paths.SCRATCH)
def run(text, verbose=True, extra=None, max_steps=30000000):
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        CTX, HOLD, STR, SCR, SP = 0x50000000, 0x4ff00000, 0x51000000, 0x52000000, 0x20000000
        e.write(STR, text + b'\0' * 16); e.write(HOLD, struct.pack('<I', CTX))
        e.write(CTX + 0x1a430, struct.pack('<II', len(text), STR))
        A = lambda r, regs: r.alloc(regs[0])
        stubs = {0xc62ecc80: ('ctx', HOLD), 0xc63e25b4: ('pre', 0), 0xc5e7cf10: ('subid', 0),
                 0xc6237830: ('msg', 0), 0xc6237828: ('msg', 0), 0xc6237058: ('msg', 0), 0xc623727c: ('msg', 0),
                 0xc64b6878: ('malloc', A), 0xc64b6bfc: ('malloc', A), 0xc64b67c4: ('malloc', A), 0xc64b6d30: ('free', 0), 0xc64b6c9c: ('free', 0), 0xc64b6ad0: ('realloc', lambda r, regs: r.realloc(regs[0], regs[1])), 0xc6237060: ('fatal', 0), 0xa9c1bf98: ('new', A), 0xa9005ee0: ('alloc', A), 0xa9006d44: ('free', 0), 0xa9c1bfa0: ('delete', 0)}
        stubs.update(extra or {})
        r = Runner(e, stubs, verbose=verbose)
        e.write(SP, struct.pack('<4I', SCR + 0x300, 1, 0, 0))
        try:
            ret, steps = r.call(0xc63e19e8, [0, SCR, SCR + 0x100, SCR + 0x200, SCR + 0x400, SCR + 0x500], sp=SP, max_steps=max_steps)
            status = 'returned %x after %d instructions' % (ret, steps)
        except RuntimeError as ex:
            status = 'STOPPED: ' + str(ex)[:1500]
        return status, r, e.mem(SCR, 0x600), e.mem(0x40100000, min(r.heap - 0x40100000, 0x40000))
    finally:
        e.close()
if __name__ == '__main__':
    text = open(sys.argv[1], 'rb').read()
    status, r, scr, heap = run(text, verbose='-v' in sys.argv)
    print(status)
    for (f, t), args in r.msgs: print('   [%s] %s %s' % (f, t.strip()[:150], [hex(a) for a in args[:3]]))
    import collections
    print('stub calls:', collections.Counter(name for _, name, _, _ in r.log))
