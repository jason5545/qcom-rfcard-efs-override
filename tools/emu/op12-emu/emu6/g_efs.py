"""Does any NR RRC EFS item open the check? A crude search: every item of the NR RRC item store (0xc6355fec, 306 items)
reads as a buffer filled with one byte value instead of zeros, the vendor's initialiser runs with that, and then the
SCG_CFG_REQ check runs on the stock card. usage: g_efs.py <hwid> <fill byte hex>    -> out2/gefs-<hwid>-<fill>.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import boot as B
from boot2 import *
import mid_run as m, vld_ctx
hwid = sys.argv[1]; fill = int(sys.argv[2], 16); out = []
def P(s=''): print(s, flush=True); out.append(s)
saved = B.start
def start2(card, tabs, verbose=False):
    e, r, steps = saved(card, tabs, verbose=verbose); e.write(vld_ctx.ZERO, bytes([fill]) * 0x8000); return e, r, steps
B.start = start2
e = None
try:
    e, r, tabs, info = boot2(hwid, max_steps=6000000); P('boot with every item reading 0x%02x: %s' % (fill, info))
    asked = sorted(set(map(str, vld_ctx.EFS_READS))); P('items asked for during the initialiser: %d distinct: %s' % (len(asked), ', '.join(asked)))
    r.stubs[0xc63c1780] = ('probe', m.probe); r.stubs[0xc59ba3c8] = ('lte feature-set check', m.lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
    nrrec = lambda band: m.nr_band(band, 0, 0); n0 = len(vld_ctx.EFS_READS)
    for nm, bands, nr in (('B7A + n78A', [(7, 1, 1)], [nrrec(78)]), ('B3A+B7A + n78A (UL on B3)', [(3, 1, 1), (7, 1, 0)], [nrrec(78)]), ('B7A+B3A + n78A (UL on B7)', [(7, 1, 1), (3, 1, 0)], [nrrec(78)])):
        try:
            ret, steps, idx, seen, msgs = m.validate(e, r, bands, nr); P('   %-26s -> returns %d, %d instructions, %s | %s' % (nm, ret, steps, sorted(set(seen)), [x[:80] for x in msgs][-1:]))
        except RuntimeError as ex: P('   %-26s STOPPED %s' % (nm, str(ex)[:600]))
    P('items asked for during the checks: %s' % sorted(set(map(str, vld_ctx.EFS_READS[n0:]))))
except RuntimeError as ex: P('STOPPED: %s' % str(ex)[:900])
finally:
    if e: e.close()
    open(S + '/out2/gefs-%s-%02x.txt' % (hwid, fill), 'w').write('\n'.join(out) + '\n')
