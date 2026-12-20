import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, os
sys.path.insert(0, os.path.dirname(__file__))
from rsp import *; from run import *
S = str(_paths.SCRATCH)
load_qdb(S + '/work/qdb-cn.txt')
STUBS = {0xc44b8e1c: ('precheck', 1), 0xc458bb98: ('hwid', 513), 0xc44beeb8: ('new', lambda r, regs: r.alloc(regs[0])),
         0xc4816af4: ('alloc', lambda r, regs: r.alloc(regs[0])), 0xc4816afc: ('free', 0), 0xc454a980: ('new[]', lambda r, regs: r.alloc(regs[0])),
         0xa9c1bf98: ('new', lambda r, regs: r.alloc(regs[0])), 0xa9005ee0: ('alloc', lambda r, regs: r.alloc(regs[0])), 0xa9006d44: ('free', 0), 0xa9c1bfa0: ('delete', 0),
         0xc4490200: ('msg', 0), 0xc4490640: ('msg', 0), 0xc4491780: ('msg', 0), 0xc44920b4: ('msg', 0)}
def run(data, verbose=True):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        BUF = 0x10000000; e.write(BUF, data + b'\0' * 64)
        r = Runner(e, dict(STUBS), verbose=verbose)
        ret, steps = r.call(0xc481629c, [BUF, len(data)])
        ptrs = {name: struct.unpack('<I', e.mem(addr, 4))[0] for name, addr in (('t_d80', 0xc4466d80), ('t_d84', 0xc4466d84), ('t_d88', 0xc4466d88), ('t_d8c', 0xc4466d8c), ('t_d90', 0xc4466d90))}
        dumps = {name: e.mem(p, 0x34c) for name, p in ptrs.items() if p}
        heap = e.mem(0x40100000, r.heap - 0x40100000)
        return ret, steps, r, ptrs, dumps, heap
    finally:
        e.close()
if __name__ == '__main__':
    ret, steps, r, ptrs, dumps, heap = run(open(sys.argv[1], 'rb').read())
    print('returned', hex(ret), 'after', steps, 'instructions; table pointers', {k: hex(v) for k, v in ptrs.items()}, 'heap used', len(heap))
    for k, d in dumps.items(): print(k, d[:0x60].hex())
