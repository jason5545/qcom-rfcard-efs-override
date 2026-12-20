"""NR-CA: the lookup of a configured combination (0xc63c1780, type 3, the card's NR-CA table) on the vendor's own
initialiser, for a stock or grafted card. The combinations are given as strings and parsed by the vendor parser.
usage: g.py g_nrca.py <hwid> '<string>' ...      -> out2/gnrca-<hwid>.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
import gcard; gcard.install()
from boot2 import *
import vld_run as v, vld_ctx
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
hwid = sys.argv[1]; text = b''.join(x.encode() + b';' for x in sys.argv[2:]); out = []
def P(s=''): print(s, flush=True); out.append(s)
e, r, tabs, info = boot2(hwid); P('boot: %s' % info)
try:
    stock = [c['combination_source_order_with_classes'] for c in tabs['nrca']['combinations']]
    stp, mm, lists = v.parse(e, r, text); P('strings parsed by the vendor parser: %d instructions, lists %s' % (stp, {k: len(x) for k, x in lists.items()}))
    for c in lists['nrca']:
        try: found, st = v.lookup(e, r, 'nrca', c); P('   %-14s -> %s (%d instructions)' % (v.combo_name(c), [(x, stock[x]) for x in found] or 'none', st))
        except RuntimeError as ex: P('   %-14s STOPPED %s' % (v.combo_name(c), str(ex)[:500]))
finally:
    e.close(); open(S + '/out2/gnrca-%s.txt' % hwid, 'w').write('\n'.join(out) + '\n')
