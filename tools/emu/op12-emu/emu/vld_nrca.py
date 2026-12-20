"""The same lookup for NR-CA (type 3, the card's NR-CA table): the 37 NR-only combinations of the file, then three the card does not have."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v
card, tabs = card513(); text = open(sys.argv[1], 'rb').read()
extra = [x.encode() for x in sys.argv[2:]]
e, r, steps = start(card, tabs)
try:
    n, st = v.build_index0(e, r, 'nrca'); print('index[0] of NR-CA from the card: %d combinations, %d instructions' % (n, st))
    stock = [c['combination_source_order_with_classes'] for c in tabs['nrca']['combinations']]
    steps, msgs, lists = v.parse(e, r, text + b''.join(x + b';' for x in extra)); print('lists', {k: len(x) for k, x in lists.items()})
    def run(tag):
        res = [(v.combo_name(c), v.lookup(e, r, 'nrca', c)[0]) for c in lists['nrca']]
        print('%s: %d of %d have an RF combination' % (tag, sum(1 for nm, f in res if f), len(res)))
        for nm, f in res[-len(extra) - 1:]: print('   %-16s -> %s' % (nm, [stock[x] for x in f] or 'none'))
        for nm, f in res[:-len(extra)]:
            if not f: print('   stock %s -> none' % nm)
    run('mode 0'); print('conversion', v.convert(e, r, 'nrca')); run('mode 1')
finally: e.close()
