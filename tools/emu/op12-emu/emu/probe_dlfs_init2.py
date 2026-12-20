import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *
from run import *
S = str(_paths.SCRATCH)
GLOBAL = 0xc1ec81a8
def run_case(content):
    e = Emu(S + '/emu/seg', IMAGE); events=[]
    def memset(r, regs):
        dst,val,n = regs[0], regs[1], regs[2]
        if dst and n < 0x10000: r.e.write(dst, bytes([val & 0xff]) * n)
        return dst
    def efs_stat(r, regs): events.append(('efs_stat', hex(regs[0]))); return 0 if content is not None else -1
    def efs_read(r, regs):
        events.append(('efs_read', hex(regs[0]), hex(regs[1])))
        if content is None: return -1
        r.e.write(regs[1], content); return 0
    stubs = {0xbd328798-K: ('memset', memset), 0xbd6cf7e0-K: ('efs_stat', efs_stat), 0xbd2b8ea4-K: ('efs_read', efs_read),
             0xbd32b978-K: ('msg', 0), 0xbd32cbec-K: ('msg', 0), 0xbd32bab8-K: ('msg',0), 0xbd36ed94-K: ('msg',0), 0x38ed94-K if False else 0xbd38ed94-K: ('msg',0)}
    r = Runner(e, stubs, verbose=False); e.write(GLOBAL, b'\0'*0x200)
    try: ret, steps = r.call(0xbd874754-K, [], sp=0x20000000, max_steps=200000); err=None
    except Exception as ex: ret=steps=None; err=str(ex)[:200]
    path = e.mem(GLOBAL, 180).split(b'\0')[0]
    msgs=[m[0][1] for m in r.msgs]
    e.close(); return ret, steps, err, path, events, msgs
for c in (b'/readwrite', None):
    print('CONTENT', c)
    print(run_case(c))
