"""The check of a configured combination (the «third gate»), on the vendor's own initialiser, for a stock or a grafted card.

boot2 (the whole initialiser 0xc5e80030: it builds index [0] from the card's table itself) and then the two entry points
mid_run.py runs: the LTE-side query 0xc63c34ec and the SCG_CFG_REQ check 0xc63b30b8 -> 0xc63bfff4.
usage: g.py g_gate.py <hwid> [cap_band_combo_v2 file]      -> out2/gate-<hwid>[-file].txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
import gcard; gcard.install()
from boot2 import *
import mid_run as m, vld_run as v, vld_ctx
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
EVAL = '--eval' in sys.argv
if EVAL: sys.argv.remove('--eval')
hwid = sys.argv[1]; text = open(sys.argv[2], 'rb').read() if len(sys.argv) > 2 else None
tag = hwid + ('-' + os.path.basename(sys.argv[2]) if text else '') + ('-eval' if EVAL else ''); out = []
def bits(b): return [i for i in range(len(b) * 8) if b[i // 8] >> (i % 8) & 1]
def short(x): return x if not isinstance(x, list) or len(x) <= 40 else 'all %d bits' % len(x) if len(x) == 256 else '%d bits' % len(x)
def P(s=''): print(s, flush=True); out.append(s)
e, r, tabs, info = boot2(hwid); P('boot: %s' % info)
try:
    r.stubs[0xc63c1780] = ('probe', m.probe); r.stubs[0xc59ba3c8] = ('lte feature-set check', m.lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
    names = [c['combination_source_order_with_classes'] for c in tabs['mrdc']['combinations']]
    if text is not None:
        stp, mm, lists = v.parse(e, r, text); P('string file parsed: %d instructions, lists %s' % (stp, {k: len(x) for k, x in lists.items()}))
        e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None; ret, n = r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=600000000)
        P('refresh 0xc63b5ce4: %d instructions, mode bytes %s' % (n, {k: e.mem(CONT[k] + MODE[k], 1)[0] for k in ('mrdc', 'nrca')}))
    if EVAL:
        # the capability sequence first (seq5.py): refresh, 0xc63d2b70 (which computes the enabled masks of block P), the two
        # list functions and the evaluation, so that the check runs in the state a phone is in after its capability is set up
        if text is None:
            e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None; r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=600000000)
        for fn in (0xc63d2b70, 0xc63de7e4, 0xc63dea4c): r._probed = None; r.call(fn, [0, C], sp=SP, max_steps=100000000)
        r._probed = None; ret, n = r.call(0xc63dec48, [0, C], sp=SP, max_steps=900000000); P('capability sequence run first (evaluation %d instructions)' % n)
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    P('enabled masks of block P at the time of the check: type 2 (+0x178) %s, type 3 (+0x198) %s' % (short(bits(e.mem(PB + 0x178, 0x20))), short(bits(e.mem(PB + 0x198, 0x20)))))
    cmp = []
    def pc(r_, regs):
        lr = (e.reg(LR) - K) & 0xffffffff
        if 0xc63c1780 <= lr < 0xc63c1b8c: cmp.append((lr, bits(e.mem(regs[0], 0x20)), bits(e.mem(regs[1], 0x20))))
    r.stubs[0xc63c1b94] = ('probe', pc)
    nrrec = lambda band: m.nr_band(band, 0, 0)
    P('LTE-side query 0xc63c34ec (count of answers, table handed to the lookup, last message)')
    for nm, bands in (('B3A', [(3, 1, 1)]), ('B7A', [(7, 1, 1)]), ('B1A+B3A', [(1, 1, 1), (3, 1, 0)]), ('B3A+B7A', [(3, 1, 1), (7, 1, 0)]), ('B7A+B3A', [(7, 1, 1), (3, 1, 0)]), ('B1A+B7A', [(1, 1, 1), (7, 1, 0)])):
        try:
            ret, steps, o, seen, msgs = m.query(e, r, bands); P('   %-8s -> returns %d, %d instructions, %s | %s' % (nm, ret, steps, sorted(set(seen)), [x[:80] for x in msgs][-1:]))
        except RuntimeError as ex: P('   %-8s STOPPED %s' % (nm, str(ex)[:500]))
    P('SCG_CFG_REQ check 0xc63b30b8 -> 0xc63bfff4')
    for nm, bands, nr in (('B3A + n78A', [(3, 1, 1)], [nrrec(78)]), ('B7A + n78A', [(7, 1, 1)], [nrrec(78)]), ('B1A+B3A + n78A', [(1, 1, 1), (3, 1, 0)], [nrrec(78)]),
                          ('B3A+B7A + n78A (UL on B3)', [(3, 1, 1), (7, 1, 0)], [nrrec(78)]), ('B7A+B3A + n78A (UL on B7)', [(7, 1, 1), (3, 1, 0)], [nrrec(78)]),
                          ('B1A+B7A + n78A', [(1, 1, 1), (7, 1, 0)], [nrrec(78)]), ('B7A + n41A', [(7, 1, 1)], [nrrec(41)])):
        try:
            del cmp[:]; ret, steps, idx, seen, msgs = m.validate(e, r, bands, nr); n = struct.unpack_from('<H', idx, 0)[0]
            P('   %-26s -> returns %d, %d instructions, %s' % (nm, ret, steps, sorted(set(seen))))
            P('      output words %s | %s' % (idx[:16].hex(' '), [x[:90] for x in msgs if not x.startswith(('CAP_BC_VLD', 'Number', 'LTE band'))][-2:]))
            P('      mask comparisons in the lookup (row mask vs enabled): %s' % sorted(set('%s vs %s' % (short(a), short(b)) for lr, a, b in cmp)))
        except RuntimeError as ex: P('   %-26s STOPPED %s' % (nm, str(ex)[:700]))
finally:
    e.close(); open(S + '/out2/gate-%s.txt' % tag, 'w').write('\n'.join(out) + '\n')
