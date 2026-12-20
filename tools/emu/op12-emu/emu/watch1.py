import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
_paths.setup()
import cap_tables as ct
from rsp import K
text = sys.argv[1].encode(); watch = [(int(a, 0), 4) for a in sys.argv[2:]]
e, r = ct.start()
try:
    r.watch = watch or None
    ret, steps, msgs = ct.parse(e, r, text)
    L = ct.lists(e)
    for name, p in ct.LISTS.items():
        n, ptr = struct.unpack('<H2xI', e.mem(p, 8))
        print(name, n, hex(ptr), [c[:c[0xb0] * 12].hex() + ' | ' + c[0x90:0x98].hex() for c in L[name]])
    print('steps', steps)
    for pc, wa, old, new, lr in r.hits: print('  write at pc %08x (lr %08x) addr %08x: %s -> %s' % (pc, (lr - K) & 0xffffffff, wa, old.hex(), new.hex()))
finally: e.close()
