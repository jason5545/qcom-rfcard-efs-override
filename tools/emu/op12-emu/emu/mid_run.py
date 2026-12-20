"""The outer functions of the combination check, run as they are, so that the vendor code picks the table itself.

1. 0xc63c34ec, reached from the LTE side through 0xc63b7634 («RRC_CA: Check if combo is valid in MRDC»): takes the list
   of configured LTE bands (count byte, then band u16, DL class, UL class per band; A = 1) and answers with the MRDC
   combinations that fit.
2. 0xc63b30b8 -> 0xc63bfff4 («RRCCAP_BC_VLD»), the check nr5g_rrc_llcdb.c calls for an SCG_CFG_REQ: the LTE list plus an
   NR record (count at +3, 0x32c bytes per band from +4, band - 1 in the first halfword).
A probe at the entry of the lookup 0xc63c1780 records which RF table the vendor code hands over.
usage: mid_run.py [cap_band_combo_v2 file]   (with a file, everything is repeated after the file's tables are built)"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v
LTE, NR, OUT, IDX, BUF = 0x56000000, 0x56010000, 0x56020000, 0x56030000, 0x56040000
seen = []
keys = []
def probe(r, regs): seen.append(regs[2]); keys.append(r.e.mem(regs[1], 0xb8))
FS = {'ret': 1, 'calls': []}
def lte_fs(r, regs): FS['calls'].append(regs[:4]); return FS['ret']
def lte_list(bands):
    b = bytes([len(bands), 0])
    for band, dl, ul in bands: b += struct.pack('<HBB', band, dl, ul)
    return b + b'\0' * 64
def tabname(e, t): return {rf_table(e, k): 'card ' + k for k in ('mrdc', 'nrca')}.get(t, hex(t))
def msgs(r, n0): return [m[0][1].strip(': ') for m in r.msgs[n0:] if m[0][1].strip(': =')]
def query(e, r, bands):
    e.write(LTE, lte_list(bands)); e.write(OUT, b'\0' * 0x400); del seen[:]; n0 = len(r.msgs); r._probed = None; FS['calls'] = []
    ret, steps = r.call(0xc63c34ec, [0, C, LTE, OUT], sp=SP, max_steps=20000000)
    return ret, steps, e.mem(OUT, 0x188), [tabname(e, t) for t in seen], msgs(r, n0)
def validate(e, r, bands, nr):
    e.write(LTE, lte_list(bands)); e.write(NR, b'\0' * 0x4000); e.write(OUT, b'\0' * 0x400); e.write(IDX, b'\0' * 0x400); e.write(BUF, b'\0' * 0x100)
    e.write(NR + 3, bytes([len(nr)]))
    for i, rec in enumerate(nr): e.write(NR + 4 + i * 0x32c, rec)
    e.write(SP, struct.pack('<4I', BUF, 0, 0, 0)); del seen[:]; del keys[:]; n0 = len(r.msgs); r._probed = None; FS['calls'] = []
    ret, steps = r.call(0xc63b30b8, [0, NR, LTE, OUT, IDX, 0], sp=SP, max_steps=20000000)
    return ret, steps, e.mem(IDX, 0x40), [tabname(e, t) for t in seen], msgs(r, n0)
def nr_band(band, dl_mimo=4, num_rx=4, bw=100, scs=1, ul_mimo=1, num_tx=1, ul=True):
    """One band of the NR record as the validation's own log lines name the fields (0xc63c1370): band - 1 at +0,
    num_ul_cc +0x28, num_dl_cc +0x29, DL carriers of 0x20 bytes from +0x2c (index, -, max MIMO, num_rx, bandwidth in MHz
    at +8, SCS at +0xc), UL carriers of 0x20 bytes from +0x1ac (index, max MIMO, num_tx, -, bandwidth at +8, SCS +0xc)."""
    b = bytearray(0x32c); struct.pack_into('<H', b, 0, band - 1); b[2] = 1; b[0x18] = 1 if ul else 0; b[0x29] = 1; b[0x28] = 1 if ul else 0      # +2: DL bandwidth classes (six slots, A = 1), +0x18: UL classes (0xc63bf9c0)
    b[0x2c + 2] = dl_mimo; b[0x2c + 3] = num_rx; struct.pack_into('<I', b, 0x2c + 8, bw); b[0x2c + 0xc] = scs
    if ul: b[0x1ac + 1] = ul_mimo; b[0x1ac + 2] = num_tx; struct.pack_into('<I', b, 0x1ac + 8, bw); b[0x1ac + 0xc] = 3      # +0xc: UL full-power mode, 3 = not configured
    return bytes(b)
if __name__ == '__main__':
    card, tabs = card513(); e, r, steps = start(card, tabs); r.stubs[0xc63c1780] = ('probe', probe); r.stubs[0xc59ba3c8] = ('lte feature-set check', lte_fs); r.stubs[0xc63aafbc] = ('failure report', 0)
    stock = [c['combination_source_order_with_classes'] for c in tabs['mrdc']['combinations']]
    try:
        v.build_index0(e, r, 'mrdc')
        e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))      # second context word: 0xc63b30b8 only requires it to be set
        def part1(tag):
            print(tag)
            for nm, bands in (('B3A', [(3, 1, 1)]), ('B7A', [(7, 1, 1)]), ('B1A+B3A', [(1, 1, 1), (3, 1, 0)]), ('B3A+B7A', [(3, 1, 1), (7, 1, 0)]), ('B7A+B3A', [(7, 1, 1), (3, 1, 0)]), ('B1A+B7A', [(1, 1, 1), (7, 1, 0)])):
                try:
                    ret, steps, out, tabs_seen, m = query(e, r, bands)
                    print('   %-8s -> returns %d, %d instructions, table handed to the lookup: %s' % (nm, ret, steps, tabs_seen)); print('      last messages %s, LTE feature-set check called %d time(s)' % ([x[:90] for x in m][-2:], len(FS['calls'])))
                except RuntimeError as ex: print('   %-8s STOPPED %s' % (nm, str(ex)[:700]))
        nrrec = lambda band: nr_band(band, 0, 0)          # DL MIMO and num_rx left unset: with a value the MIMO check needs more of the record than was worked out
        def part2(tag):
            print(tag)
            for nm, bands, nr in (('B3A + n78A', [(3, 1, 1)], [nrrec(78)]), ('B7A + n78A', [(7, 1, 1)], [nrrec(78)]), ('B1A+B3A + n78A', [(1, 1, 1), (3, 1, 0)], [nrrec(78)]),
                                  ('B3A+B7A + n78A', [(3, 1, 1), (7, 1, 0)], [nrrec(78)]), ('B7A+B3A + n78A', [(7, 1, 1), (3, 1, 0)], [nrrec(78)]), ('B7A + n41A', [(7, 1, 1)], [nrrec(41)])):
                try:
                    ret, steps, idx, tabs_seen, m = validate(e, r, bands, nr)
                    n = struct.unpack_from('<H', idx, 0)[0]
                    print('   %-15s -> returns %d, %d instructions, table handed to the lookup: %s' % (nm, ret, steps, tabs_seen)); print('      key built by the vendor code: %s | last messages %s' % ([v.combo_name(k) for k in keys], [x[:90] for x in m if not x.startswith(('CAP_BC_VLD', 'Number', 'LTE band'))][-3:]))
                except RuntimeError as ex: print('   %-15s STOPPED %s' % (nm, str(ex)[:900]))
        part1('LTE-side query 0xc63c34ec, mode 0'); part2('SCG_CFG_REQ check 0xc63b30b8, mode 0')
        if len(sys.argv) > 1:
            st, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); print('file parsed:', mm, {k: len(x) for k, x in lists.items()})
            print('conversion', v.convert(e, r, 'mrdc')); part1('LTE-side query 0xc63c34ec, mode 1'); part2('SCG_CFG_REQ check 0xc63b30b8, mode 1')
    finally: e.close()
