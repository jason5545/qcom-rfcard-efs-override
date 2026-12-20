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
def efs_stat(r, regs):
    events.append(('efs_stat', hex(regs[0]), hex(regs[1]), regs[2], regs[3]))
    # write size to stat struct at +4? guess: return 0 and write something
    return 0
def efs_read(r, regs):
    events.append(('efs_read', hex(regs[0]), hex(regs[1]), regs[2], regs[3], hex(regs[4]), regs[5]))
    r.e.write(regs[1], PATH)
    return 0
stubs = {0xbd328798-K: ('memset', memset), 0xbd6cf7e0-K: ('efs_stat?', efs_stat), 0xbd2b8ea4-K: ('efs_read?', efs_read),
         0xbd32b978-K: ('msg', 0), 0xbd32cbec-K: ('msg', 0), 0xbd32bab8-K: ('msg',0), 0xbd36ed94-K: ('msg',0), 0xbd38ed94-K: ('msg',0),
         0xbd874340-K: ('cleanup', 0), 0xbd874338-K: ('f?', 0)}
r = Runner(e, stubs, verbose=False)
buf = 0x52000000; e.write(buf, b'\0'*0x200)
try:
    ret, steps = r.call(0xbd874278-K, [buf], sp=0x20000000, max_steps=200000)
    print('ret', ret, 'steps', steps)
except Exception as ex:
    print('ERR', str(ex)[:500])
print('events:')
for x in events: print(' ', x)
print('buf:', e.mem(buf, 32))
for m in r.msgs[:10]:
    print('msg', hex(m[0][0]) if isinstance(m[0][0],int) else m[0][0], m[0][1][:120], [hex(x) for x in m[1][:4]])
e.close()
