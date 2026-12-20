import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *
from run import *
S = str(_paths.SCRATCH)
e = Emu(S + '/emu/seg', IMAGE); events=[]
def alloc(r, regs):
    p = r.alloc(regs[0] if regs[0] else 0x200); events.append(('alloc', hex(regs[0]), hex(p))); return p
stubs = {}
# stub external plain functions likely called; try with stubs for alloc/log/efs etc later
r = Runner(e, stubs, verbose=False)
# Run dlfs_std_io_init at run bd874754 (stored a9d04754)
try:
    ret, steps = r.call(0xbd874754 - K, [], sp=0x20000000, max_steps=200000)
    print('ret', ret, 'steps', steps)
except Exception as ex:
    print('ERR', str(ex)[:600])
print('log', [(hex(a),n,[hex(x) for x in args[:4]],hex(ret)) for a,n,args,ret in r.log[:30]])
print('msgs', [m[0][1][:80] for m in r.msgs[:20]])
e.close()
