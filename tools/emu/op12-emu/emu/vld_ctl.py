"""Controls for vld_run: parts of the added combination, and combinations card 513 does not have, before and after the conversion."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v
card, tabs = card513()
tests = ['b3A[2]A[1]-n78A[4:100]A[1:100]', 'b7A[2]A[1]-n78A[4:100]A[1:100]', 'b3A[2]-b7A[2]A[1]-n78A[4:100]A[1:100]', 'b3A[2]A[1]-b7A[2]-n78A[4:100]A[1:100]',
         'b3A[2]-b7A[2]A[1]-n78A[2:100]A[1:100]', 'b7A[2]A[1]-n41A[4:100]A[1:100]', 'b1A[4]A[1]-b3A[4]-n78A[4:100]A[1:100]', 'b1A[4]A[1]-b7A[4]-n78A[4:100]A[1:100]', 'b3A[4]A[1]-b28A[2]-n78A[4:100]A[1:100]']
text = (';'.join(tests) + ';').encode()
e, r, steps = start(card, tabs)
try:
    v.build_index0(e, r, 'mrdc'); steps, msgs, lists = v.parse(e, r, text); stock = [c['combination_source_order_with_classes'] for c in tabs['mrdc']['combinations']]
    print('parsed', len(lists['mrdc']), 'of', len(tests))
    def run(tag):
        print(tag)
        for c in lists['mrdc']:
            f, st = v.lookup(e, r, 'mrdc', c); print('   %-18s -> %s' % (v.combo_name(c), [stock[x] for x in f] or 'none'))
    run('before the conversion (mode 0)'); print('conversion', v.convert(e, r, 'mrdc')); run('after the conversion (mode 1)')
finally: e.close()
