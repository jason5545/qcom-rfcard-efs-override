import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import time
from vld_ctx import *
import vld_run as v
card, tabs = card513(); t0 = time.time(); e, r, steps = start(card, tabs); t1 = time.time()
try:
    n, st = v.build_index0(e, r, 'mrdc'); t2 = time.time()
    print('start %.1f s (%d steps in the attach loops); index build %d combos, %d instructions, %.1f s -> %.0f instr/s' % (t1 - t0, steps, n, st, t2 - t1, st / (t2 - t1)))
finally: e.close()
