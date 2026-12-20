import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, json, random, struct
sys.path.insert(0, os.path.dirname(__file__))
import rr_run
data = open(sys.argv[1], 'rb').read(); model = json.load(open(sys.argv[2]))
ret, steps, r, ptrs, dumps, heap = rr_run.run(data, verbose=False)
print('vendor parser: returned', ret, 'instructions', steps)
for (f, text), args in r.msgs:
    if 'rfc_' in text: print('   ', text.split('| ')[-1], [hex(a) if a > 9 else a for a in args[:2]])
for kind in ('band_groups', 'radios'):
    for i, h in enumerate(model[kind]):
        b = bytes.fromhex(h)
        n = 10 if kind == 'band_groups' else 15
        pos = heap.find(b[:n])
        print('   model %s %d: %s -> %s' % (kind, i, h, ('found at heap+0x%x, vendor bytes %s' % (pos, heap[pos:pos + len(b)].hex())) if pos >= 0 else 'NOT FOUND'))
if len(sys.argv) > 3:
    # the bytes the parser skips: fill them with other values and compare everything the parser built
    import importlib.util
    sys.path.insert(0, str(_paths.REPO) + '/tools')
    skipped = [int(x) for x in open(sys.argv[3]).read().split()]
    for trial, fill in enumerate((0xFF, 0xA5, None)):
        d2 = bytearray(data); rnd = random.Random(7)
        for o in skipped: d2[o] = rnd.randrange(256) if fill is None else fill
        ret2, steps2, r2, ptrs2, dumps2, heap2 = rr_run.run(bytes(d2), verbose=False)
        print('   skipped bytes = %s: returned %d, heap identical: %s, table identical: %s' % ('random' if fill is None else hex(fill), ret2, heap2 == heap, dumps2 == dumps))
