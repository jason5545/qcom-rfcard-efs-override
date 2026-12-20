"""Configured-combination validation with a stock card chosen by hardware id, same inputs for every card.

usage: pos_run.py <hwid> [cap_band_combo_v2 file]
The same vendor functions as seq_run.py and mid_run.py, with the card's own tables loaded by vld_ctx.start():
 a. 0xc63c34ec, the LTE-side query («RRC_CA: Check if combo is valid in MRDC») for a list of LTE bands;
 b. 0xc63b30b8 -> 0xc63bfff4 («RRCCAP_BC_VLD»), the check of an SCG_CFG_REQ: LTE list + NR record (hand-written, one
    n78 or n41 carrier, as in mid_run.py);
 c. the three steps of seq_run.py: 0xc59b71c4 (LTE comparison), 0xc59b7b1c (LTE list of the request), function A
    0xc645a34c with 0xc63b30b8 running.
Nothing here is specific to a card: the tables are the descriptors inside the card image named on the command line.
Output: out2/pos-<hwid>.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json, time
from vld_ctx import *
import vld_run as v, mid_run as m, flag_run as f
import cardsel
PRIV, DD, CCH, OCH, X, Y, OC14, CCDB, OCDB, REQI, OUTW, LIST = 0x58000000, 0x58010000, 0x58100000, 0x58101000, 0x58102000, 0x58103000, 0x58104000, 0x58110000, 0x58120000, 0x58130000, 0x58131000, 0x58132000
st = {'endc': 1, 'prevalid': 0}
LTE_MSG = (0xc5220de0, 0xc5220de8, 0xc5220e78, 0xc5220fa0, 0xc522120c, 0xc52214a4, 0xc522fcb0, 0xc5250908, 0xc52412b0)
EARFCN = {3: (1300, 19300), 7: (3100, 21100), 1: (300, 18300)}
def carriers(db, cells):
    b = bytearray(0x8000); b[0x1ec] = len(cells) - 1
    if len(cells) > 1:
        for i, (band, dl, ul) in enumerate(cells):
            o = 0x1c2c + i * 0x1c; struct.pack_into('<IIH', b, o, EARFCN[band][0], EARFCN[band][1] if ul else 0, band); b[o + 0xd] = dl; b[o + 0xe] = ul; b[o + 0x18] = 100
    return bytes(b)
def lte_state(e, cur, new, cfg_type=1):
    for a, n in ((PRIV, 0x100), (DD, 0x14000), (CCH, 0x1000), (OCH, 0x1000), (X, 0x1000), (Y, 0x1000), (OC14, 0x1000), (REQI, 0x1000), (OUTW, 0x100), (LIST, 0x400)): e.write(a, b'\0' * n)
    e.write(PRIV, struct.pack('<I', DD)); e.write(DD, struct.pack('<II', CCH, OCH)); e.write(DD + 8, b'\x02')
    e.write(CCH, struct.pack('<II', X, CCDB)); e.write(OCH, struct.pack('<II', Y, OCDB)); e.write(CCH + 0x14, struct.pack('<I', OC14)); e.write(OCH + 0x14, struct.pack('<I', OC14))
    e.write(CCDB, carriers(CCDB, cur)); e.write(OCDB, carriers(OCDB, new)); e.write(REQI + 0x20, bytes([cfg_type]))
def decide(e, r):
    n0 = len(r.msgs); ret, steps = r.call(0xc59b71c4, [0, 0, REQI, OUTW], sp=SP, max_steps=2000000)
    return ret, steps, m.msgs(r, n0)
def band_list(e, r):
    n0 = len(r.msgs); ret, steps = r.call(0xc59b7b1c, [0, LIST], sp=SP, max_steps=2000000)
    raw = e.mem(LIST, 0x100); n = raw[0]
    return steps, raw, [struct.unpack_from('<HBB', raw, 2 + 4 * i) for i in range(n)], m.msgs(r, n0)
def function_a(e, r, lte_raw, nr):
    f.reset(e, True); e.write(f.REQ + 0xaa8, lte_raw)
    def nr_record(r_, regs):
        e.write(regs[0], b'\0' * 0x276c); e.write(regs[0] + 3, bytes([len(nr)]))
        for i, rec in enumerate(nr): e.write(regs[0] + 4 + i * 0x32c, rec)
        return 0
    r.stubs[0xc644ae10] = ('NR record (hand-written, in place of the vendor builder)', nr_record)
    del m.seen[:]; del m.keys[:]; r._probed = None; n0 = len(r.msgs); r.stubs[0xc645a42c] = ('stop', 0)
    try: ret, steps = r.call(0xc645a34c, [f.DL, f.DB1, f.REQ, 0], sp=SP, max_steps=40000000)
    finally: del r.stubs[0xc645a42c]
    at = (e.reg(PC) - K) & 0xFFFFFFFF
    out = 'check passed, goes on to the power-class stage (0xc645a42c)' if at == 0xc645a42c else 'returns 0x%x' % ret
    return out, steps, [m.tabname(e, t) for t in m.seen], [v.combo_name(k) for k in m.keys], [x for x in m.msgs(r, n0) if 'LLCDB' in x or 'RF supported' in x or 'Match' in x]
def main():
    hwid = sys.argv[1]; card, tabs = cardsel.card(hwid); out = []
    def P(s=''): print(s, flush=True); out.append(s)
    P('card: ' + cardsel.describe(hwid))
    names = [c['combination_with_classes'] for c in tabs['mrdc']['combinations']]
    for want in ('DC_B3A_n78A', 'DC_B7A_n78A', 'DC_B3A+B7A_n78A', 'DC_B1A+B3A_n78A', 'DC_B7A_n41A', 'DC_B3A_n41A', 'DC_B1A+B7A_n78A', 'DC_B1A_n78A', 'DC_B41A_n78A'):
        P('   table rows named %-18s: %s' % (want, [i for i, n in enumerate(names) if n == want]))
    t0 = time.time(); e, r, steps = start(card, tabs)
    try:
        def ctx(r_, regs): return f.CL if 0xc6440000 <= ((e.reg(LR) - K) & 0xFFFFFFFF) < 0xc64a0000 else C
        for k in (0xc644c1cc, 0xc640eb78, 0xc5ef6fe4, 0xc656c3d4, 0xc64608dc, 0xc643da28, 0xc648ffbc, 0xc64547d8, 0xc644fdd4, 0xc62e47b4): r.stubs[k] = f.STUBS[k]
        f.state['mode'] = 1
        r.stubs.update({0xc62ecc80: ('ctx', ctx), 0xc63c1780: ('probe', m.probe), 0xc59ba3c8: ('lte feature-set check', m.lte_fs), 0xc63aafbc: ('failure report', 0)})
        for a in LTE_MSG: r.stubs[a] = ('msg', 0)
        r.stubs.update({0xc5220df0: ('fatal', 0), 0xc59b2b0c: ('lte instance', 0), 0xc529a1c0: ('lte module data', PRIV), 0xc52d855c: ('getter 0xc52d855c', 4),
                        0xc59f8674: ('in EN-DC', lambda r_, regs: st['endc']), 0xc596ac68: ('ns value', 0), 0xc5a24b08: ('ns value', 0), 0xc52ef8e0: ('plmn', 0), 0xc59b6914: ('ns value', 0),
                        0xc59b76a0: ('ML1 pre-validation', lambda r_, regs: st['prevalid'])})
        n, isteps = v.build_index0(e, r, 'mrdc'); P('index[0] of MRDC built by the vendor code from the card: %d combinations, %d instructions, %.0f s' % (n, isteps, time.time() - t0))
        e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
        nrrec = lambda band: m.nr_band(band, 0, 0)
        CASES = (('B3A + n78A', [(3, 1, 1)], 78), ('B7A + n78A', [(7, 1, 1)], 78), ('B1A+B3A + n78A', [(1, 1, 1), (3, 1, 0)], 78), ('B3A+B7A + n78A', [(3, 1, 1), (7, 1, 0)], 78),
                 ('B7A+B3A + n78A', [(7, 1, 1), (3, 1, 0)], 78), ('B1A+B7A + n78A', [(1, 1, 1), (7, 1, 0)], 78), ('B7A + n41A', [(7, 1, 1)], 41), ('B3A + n41A', [(3, 1, 1)], 41), ('B41A + n78A', [(41, 1, 1)], 78))
        def round_(tag):
            P(tag); P(' a. LTE-side query 0xc63c34ec')
            for nm, bands in (('B3A', [(3, 1, 1)]), ('B7A', [(7, 1, 1)]), ('B3A+B7A', [(3, 1, 1), (7, 1, 0)]), ('B7A+B3A', [(7, 1, 1), (3, 1, 0)]), ('B1A+B7A', [(1, 1, 1), (7, 1, 0)]), ('B41A', [(41, 1, 1)])):
                try:
                    ret, steps, o, seen, ms = m.query(e, r, bands)
                    P('   %-8s -> returns %d, %d instructions, table handed to the lookup %s, last messages %s' % (nm, ret, steps, sorted(set(seen)), [x[:80] for x in ms][-2:]))
                except RuntimeError as ex: P('   %-8s STOPPED %s' % (nm, str(ex)[:400]))
            P(' b. SCG_CFG_REQ check 0xc63b30b8 (LTE list + hand-written NR record)')
            for nm, bands, nb in CASES:
                try:
                    ret, steps, idx, seen, ms = m.validate(e, r, bands, [nrrec(nb)])
                    cnt = struct.unpack_from('<H', idx, 0)[0]
                    P('   %-15s -> returns %d, %d instructions, table %s, key %s, first words of the index list %s' % (nm, ret, steps, sorted(set(seen)), sorted(set(v.combo_name(k) for k in m.keys)), struct.unpack_from('<8H', idx, 0)))
                    P('      messages %s' % [x[:90] for x in ms if 'RRCCAP' in x or 'supported' in x or 'Match' in x or 'valid' in x][-4:])
                except RuntimeError as ex: P('   %-15s STOPPED %s' % (nm, str(ex)[:500]))
            P(' c. the three steps of seq_run.py')
            for first, second in ((3, 7), (7, 3)):
                cur, new = [(first, 1, 1)], [(first, 1, 1), (second, 1, 0)]
                P('  EN-DC is up with B%d + n78; the reconfiguration adds B%d as an SCell' % (first, second))
                lte_state(e, cur, new); st['endc'] = 1; ret, steps, ms = decide(e, r); P('    1. 0xc59b71c4, SCell added, in EN-DC -> returns %d (%d instructions)' % (ret, steps))
                lte_state(e, cur, new); steps, raw, lst, ms = band_list(e, r)
                P('    2. 0xc59b7b1c -> %d band(s): %s (%d instructions), raw list %s' % (raw[0], ['B%d DL class %d UL class %d' % x for x in lst], steps, raw[:2 + 4 * raw[0]].hex()))
                for label, lraw in (('list before the SCell (PCell only, written by hand)', m.lte_list([(first, 1, 1)])), ('list of step 2', raw)):
                    try: res, steps, seen, keys, ms = function_a(e, r, lraw, [m.nr_band(78, 0, 0)])
                    except RuntimeError as ex: res, steps, seen, keys, ms = 'STOPPED ' + str(ex)[:500], 0, [], [], []
                    P('    3. function A with the %s:' % label); P('       %s (%d instructions); table handed to the lookup %s, key %s' % (res, steps, sorted(set(seen)), sorted(set(keys)))); P('       messages %s' % ms)
        round_('Mode 0: card tables only')
        if len(sys.argv) > 2:
            stp, mm, lists = v.parse(e, r, open(sys.argv[2], 'rb').read()); P('file parsed: %s %s' % (mm, {k: len(x) for k, x in lists.items()})); P('conversion (instructions, mode byte, table size): %s' % (v.convert(e, r, 'mrdc'),))
            round_('Mode 1: after cap_band_combo_v2 is parsed and converted')
        P('%.0f s' % (time.time() - t0))
    finally:
        e.close(); open(S + '/out2/pos-%s.txt' % hwid, 'w').write('\n'.join(out) + '\n')
main()
