import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import rr_run
data = open(sys.argv[1], 'rb').read(); skipped = [int(x) for x in open(sys.argv[2]).read().split()]
ret, steps, r, ptrs, dumps, heap = rr_run.run(data, verbose=False)
res = {}
for o in skipped:
    d = bytearray(data); d[o] = 0xFF
    try:
        ret2, steps2, r2, ptrs2, dumps2, heap2 = rr_run.run(bytes(d), verbose=False)
        res[o] = 'same' if (ret2, heap2, dumps2) == (ret, heap, dumps) else 'DIFFERENT (ret %d, %d heap bytes differ)' % (ret2, sum(a != b for a, b in zip(heap, heap2)) + abs(len(heap) - len(heap2)))
    except RuntimeError as ex:
        res[o] = 'CRASH ' + str(ex)[:60]
same = [o for o, v in res.items() if v == 'same']
print('same:', len(same), same)
for o, v in res.items():
    if v != 'same': print(o, v)
