"""The second order of events, step by step: EN-DC is up with one LTE band and n78, then an LTE reconfiguration adds the
other LTE band as an SCell. Three vendor functions are run one after the other, each fed with the output of the one before.

1. lte_rrc_llcdb_nr5g.c 0xc59b71c4, called by the LLC for a dedicated configuration (0xc5ce4690): compares the current
   configuration (dd+0 -> +4) with the ordered one (dd+4 -> +4): number of SCells (byte +0x1ec), and per carrier the band
   (+8 of the 0x1c-byte entries at +0x1c2c) and the bandwidth classes (+0xd, +0xe). A non-zero return makes the LLC
   answer «Sending Confirmation for Current CFG REQI with WT FOR NR5G CFG UPD» (0xc59b7910).
2. 0xc59b7b1c, called by the sender of NR5G_RRC_SCG_CFG_REQ (0xc593fdf0) with request + 0xae0: writes the LTE band list
   of the request from the ordered configuration («SCG CFG Req: Populated with %d LTE Bands»).
3. nr5g_rrc_llcdb.c function A 0xc645a34c with the capability check 0xc63b30b8 running (not given): the request's LTE
   list (request + 0xaa8 on the NR side; 0x38 less than on the LTE side, as are two other fields) is the list of step 2.
State set by hand: the two LTE configurations (PCell and SCell entries), «in EN-DC» (0xc59f8674), the PSCell (band 78),
the NR record (one n78 carrier, as in mid_run.py). Stubbed: logging, the module-data getters, the NS-value getters of
step 1, ML1's pre-validation (0xc59b76a0, only reached when nothing changed), the LLC helpers of flag_run.py."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v, mid_run as m, flag_run as f
PRIV, DD, CCH, OCH, X, Y, OC14, CCDB, OCDB, REQI, OUTW, LIST = 0x58000000, 0x58010000, 0x58100000, 0x58101000, 0x58102000, 0x58103000, 0x58104000, 0x58110000, 0x58120000, 0x58130000, 0x58131000, 0x58132000
st = {'endc': 1, 'prevalid': 0}
LTE_MSG = (0xc5220de0, 0xc5220de8, 0xc5220e78, 0xc5220fa0, 0xc522120c, 0xc52214a4, 0xc522fcb0, 0xc5250908, 0xc52412b0)
EARFCN = {3: (1300, 19300), 7: (3100, 21100), 1: (300, 18300)}
def carriers(db, cells):
    """cells: [(band, dl class, ul class)], the first is the PCell. Entry: DL EARFCN +0, UL EARFCN +4, band +8, classes +0xd/+0xe, N_RB +0x18."""
    b = bytearray(0x8000); b[0x1ec] = len(cells) - 1
    if len(cells) > 1:                                   # with no SCell the vendor code does not use the array (it asks for the serving cell)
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
    return ret, steps, struct.unpack('<I', e.mem(OUTW, 4))[0], m.msgs(r, n0)
def band_list(e, r):
    n0 = len(r.msgs); ret, steps = r.call(0xc59b7b1c, [0, LIST], sp=SP, max_steps=2000000)
    raw = e.mem(LIST, 0x100); n = raw[0]
    return steps, raw, [struct.unpack_from('<HBB', raw, 2 + 4 * i) for i in range(n)], ['B%d DL EARFCN %d, %d kHz' % ((raw[0x34 + 0x1c * i] + 1,) + struct.unpack_from('<II', raw, 0x34 + 0x1c * i + 4)) for i in range(raw[0x32])], m.msgs(r, n0)
def function_a(e, r, lte_raw, nr):
    f.reset(e, True); e.write(f.REQ + 0xaa8, lte_raw)
    def nr_record(r_, regs):
        e.write(regs[0], b'\0' * 0x276c); e.write(regs[0] + 3, bytes([len(nr)]))
        for i, rec in enumerate(nr): e.write(regs[0] + 4 + i * 0x32c, rec)
        return 0
    r.stubs[0xc644ae10] = ('NR record (hand-written, in place of the vendor builder)', nr_record)
    del m.seen[:]; del m.keys[:]; r._probed = None; n0 = len(r.msgs); r.stubs[0xc645a42c] = ('stop', 0)
    try: ret, steps = r.call(0xc645a34c, [f.DL, f.DB1, f.REQ, 0], sp=SP, max_steps=20000000)
    finally: del r.stubs[0xc645a42c]
    at = (e.reg(PC) - K) & 0xFFFFFFFF
    out = 'check passed, goes on to the power-class stage (0xc645a42c)' if at == 0xc645a42c else 'returns 0x%x' % ret
    return out, steps, [m.tabname(e, t) for t in m.seen], [v.combo_name(k) for k in m.keys], [x for x in m.msgs(r, n0) if 'LLCDB' in x or 'RF supported' in x or 'Match' in x]
def main():
    card, tabs = card513(); e, r, steps = start(card, tabs); out = []
    def P(s=''): print(s); out.append(s)
    try:
        def ctx(r_, regs): return f.CL if 0xc6440000 <= ((e.reg(LR) - K) & 0xFFFFFFFF) < 0xc64a0000 else C
        for k in (0xc644c1cc, 0xc640eb78, 0xc5ef6fe4, 0xc656c3d4, 0xc64608dc, 0xc643da28, 0xc648ffbc, 0xc64547d8, 0xc644fdd4, 0xc62e47b4): r.stubs[k] = f.STUBS[k]
        f.state['mode'] = 1
        r.stubs.update({0xc62ecc80: ('ctx', ctx), 0xc63c1780: ('probe', m.probe), 0xc59ba3c8: ('lte feature-set check', 1), 0xc63aafbc: ('failure report', 0)})
        for a in LTE_MSG: r.stubs[a] = ('msg', 0)
        r.stubs.update({0xc5220df0: ('fatal', 0), 0xc59b2b0c: ('lte instance', 0), 0xc529a1c0: ('lte module data', PRIV), 0xc52d855c: ('getter 0xc52d855c', 4),
                        0xc59f8674: ('in EN-DC', lambda r_, regs: st['endc']), 0xc596ac68: ('ns value', 0), 0xc5a24b08: ('ns value', 0), 0xc52ef8e0: ('plmn', 0), 0xc59b6914: ('ns value', 0),
                        0xc59b76a0: ('ML1 pre-validation', lambda r_, regs: st['prevalid'])})
        v.build_index0(e, r, 'mrdc'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
        def sequence(tag):
            P(tag)
            for first, second in ((3, 7), (7, 3)):
                cur, new = [(first, 1, 1)], [(first, 1, 1), (second, 1, 0)]
                P('  EN-DC is up with B%d + n78; the reconfiguration adds B%d as an SCell' % (first, second))
                for label, a, b, endc in (('nothing changed (control)', new, new, 1), ('SCell added, not in EN-DC (control)', cur, new, 0), ('SCell added, in EN-DC', cur, new, 1)):
                    lte_state(e, a, b); st['endc'] = endc; ret, steps, pre, msgs = decide(e, r)
                    P('    1. 0xc59b71c4, %-36s -> returns %d (%d instructions), messages %s' % (label, ret, steps, msgs))
                lte_state(e, cur, new); steps, raw, lst, freq, msgs = band_list(e, r)
                P('    2. 0xc59b7b1c on the ordered configuration -> %d band(s): %s (%d instructions)' % (raw[0], ['B%d DL class %d UL class %d' % x for x in lst], steps))
                P('       frequency records %s, messages %s' % (freq, msgs)); P('       raw list: ' + raw[:2 + 4 * raw[0]].hex())
                for label, lraw in (('list before the SCell (PCell only, written by hand)', m.lte_list([(first, 1, 1)])), ('list of step 2', raw)):
                    try: res, steps, tabs_seen, keys, msgs = function_a(e, r, lraw, [m.nr_band(78, 0, 0)])
                    except RuntimeError as ex: res, steps, tabs_seen, keys, msgs = 'STOPPED ' + str(ex)[:500], 0, [], [], []
                    P('    3. function A with the %s:' % label); P('       %s (%d instructions); table handed to the lookup %s, key %s' % (res, steps, tabs_seen, keys)); P('       messages %s' % msgs)
        sequence('Mode 0: card tables only')
        if len(sys.argv) > 1:
            stp, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); P('file parsed: %s %s' % (mm, {k: len(x) for k, x in lists.items()})); P('conversion (instructions, mode byte, table size): %s' % (v.convert(e, r, 'mrdc'),))
            sequence('Mode 1: after cap_band_combo_v2 (78 combinations) is parsed and converted')
    finally:
        e.close(); open(S + '/out2/seq.txt', 'w').write('\n'.join(out) + '\n')
main()
