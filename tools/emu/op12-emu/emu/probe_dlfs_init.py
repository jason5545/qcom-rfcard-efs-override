import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *
from run import *
S = str(_paths.SCRATCH)
e = Emu(S + '/emu/seg', IMAGE); events=[]
PATH = b'/readwrite/'
def memset(r, regs):
    dst,val,n = regs[0], regs[1], regs[2]
    events.append(('memset', hex(dst), val, n))
    if dst and n < 0x10000: r.e.write(dst, bytes([val & 0xff]) * n)
    return dst
def efs_stat(r, regs): events.append(('efs_stat', hex(regs[0]), hex(regs[1]))); return 0
def efs_read(r, regs):
    events.append(('efs_read', hex(regs[0]), hex(regs[1])))
    r.e.write(regs[1], PATH); return 0
stubs = {0xbd328798-K: ('memset', memset), 0xbd6cf7e0-K: ('efs_stat', efs_stat), 0xbd2b8ea4-K: ('efs_read', efs_read),
         0xbd32b978-K: ('msg', 0), 0xbd32cbec-K: ('msg', 0), 0xbd32bab8-K: ('msg',0), 0xbd36ed94-K: ('msg',0), 0xbd38ed94-K: ('msg',0),
         0xbd388280-K: ('copy_default', 0)}
r = Runner(e, stubs, verbose=False)
GLOBAL = 0xc1ec81a8
e.write(GLOBAL, b'\0'*0x200)
try:
    ret, steps = r.call(0xbd874754-K, [], sp=0x20000000, max_steps=200000)
    print('ret', ret, 'steps', steps)
except Exception as ex:
    print('ERR', str(ex)[:500])
print('events:')
for x in events: print(' ', x)
print('global:', e.mem(GLOBAL, 64))
for m in r.msgs[:10]:
    print('msg', m[0][0], m[0][1][:120], [hex(x) for x in m[1][:4]])
e.close()
