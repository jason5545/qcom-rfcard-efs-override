"""The flag that lets a failed band-combination check pass in nr5g_rrc_llcdb.c, run as the vendor wrote it.

0xc5e9fbcc(out, sub) is the serving-cell getter; in EN-DC (connectivity mode 1) it tail-calls 0xc644df08, which reads the
PSCell from the LLCDB configuration (DB1 = word 4 of the LLCDB data, cell group pointer at DB1+0xb8: band +0, PCI +2,
SSB ARFCN +4) and returns 1 when the ARFCN is 0 ("Pscell not present"). Function A (0xc645a34c, the EN-DC check, called
at the end of the SCG_CFG_REQ processing) keeps that value in r22 and lets a failed check through when it is not 0.
Function B (0xc645a7c0, the NR-CA / NR-DC check in standalone mode) uses another byte: +6 of the per-subscription LLC
settings (0xc5ecbaec), which the settings initialiser 0xc646ecbc sets to 0.

Run here: the getter in both states; function A and B with the verdict of the capability check (0xc63b30b8) given, since
the check itself was run separately on the card's tables (vld_run.py); the settings initialiser with every EFS item set.
Stubbed besides the logging and the context getter: 0xc640eb78 (connectivity mode, a byte read through the context),
0xc644ae10, 0xc656c3d4, 0xc64608dc, 0xc643da28, 0xc648ffbc, 0xc644fdd4, 0xc64547d8 (see NOTES)."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
import vld_ctx
S = vld_ctx.S
CL, DL, DB1, P, REQ, OUT, SCRATCH, EFS1 = 0x55000000, 0x55010000, 0x55100000, 0x55200000, 0x55300000, 0x55400000, 0x55500000, 0x55600000
LLC = 0xbdfb9950                       # per-subscription LLC settings, 0x34 bytes each
state = {'mode': 1, 'verdict': 0, 'called': []}
def verdict(r, regs): state['called'].append('check'); return state['verdict']
def efs_ff(r, regs):
    """every item reads as 0xff bytes, except llc_enable_profiling (0xe2) which would start the profiler"""
    r.e.write(regs[4], struct.pack('<I', vld_ctx.ZERO if regs[1] == 0xe2 else EFS1)); return 0
STUBS = dict(vld_ctx.STUBS)
STUBS.update({0xc62ecc80: ('ctx', CL), 0xc644c1cc: ('llcdb handle', 0), 0xc640eb78: ('mode', lambda r, regs: state['mode']),
              0xc5ef6fe4: ('log mask', 4), 0xc63b30b8: ('capability check', verdict), 0xc644ae10: ('combo init', 0),
              0xc656c3d4: ('band range', 0), 0xc64608dc: ('ca configured', 1), 0xc643da28: ('freq check', 0),
              0xc648ffbc: ('failure report', 0), 0xc64547d8: ('power class update', 0), 0xc644fdd4: ('failure record', SCRATCH), 0xc62e47b4: ('msg', 0),
              0xc6355fec: ('efs item', efs_ff)})
def reset(e, pscell):
    for a, n in ((CL, 0x100), (DL, 0xa000), (DB1, 0x1000), (P, 0x18000), (REQ, 0x1000), (OUT, 0x400), (SCRATCH, 0x4000)): e.write(a, b'\0' * n)
    e.write(CL, struct.pack('<I', DL)); e.write(DL + 4, struct.pack('<I', DB1)); e.write(DB1 + 0xb8, struct.pack('<I', P))
    e.write(DB1 + 0x7f8, struct.pack('<H', 230))
    if pscell: e.write(P, struct.pack('<HHI', 78, 101, 630000))            # band, PCI, SSB ARFCN, as 0xc64768e8 / 0xc64770f8 leave them
    state['called'] = []
def msgs(r, n0): return [m[0][1].strip() for m in r.msgs[n0:]]
def main():
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE); r = Runner(e, dict(STUBS), verbose=False)
    res = {}
    print('1. serving-cell getter 0xc5e9fbcc, connectivity mode 1 (EN-DC)')
    for ps in (False, True):
        reset(e, ps); n0 = len(r.msgs); ret, steps = r.call(0xc5e9fbcc, [OUT, 0], sp=vld_ctx.SP)
        o = e.mem(OUT, 0x10); pci, arfcn, band = struct.unpack_from('<H', o, 0)[0], struct.unpack_from('<I', o, 4)[0], struct.unpack_from('<H', o, 0xa)[0]
        print('   PSCell %-7s -> returns %d, %d instructions, out: band %d PCI %d ARFCN %d, messages %s' % ('set' if ps else 'not set', ret, steps, band, pci, arfcn, msgs(r, n0)))
        res['getter pscell=%d' % ps] = ret
    print('2. function A 0xc645a34c (EN-DC check), verdict of the capability check given')
    for ps in (True, False):
        for v in (0, 1):
            reset(e, ps); state['verdict'] = v; n0 = len(r.msgs)
            r.stubs[0xc645a42c] = ('stop', 0)                             # the instruction after "check passed": the power-class stage
            e.setreg(0, 0xdead)
            try:
                ret, steps = r.call(0xc645a34c, [DL, DB1, REQ, 0], sp=vld_ctx.SP)
            finally: del r.stubs[0xc645a42c]
            at = (e.reg(PC) - K) & 0xFFFFFFFF
            out = 'reaches the power-class stage (0xc645a42c)' if at == 0xc645a42c else 'returns 0x%x' % ret
            print('   PSCell %-7s, check says %-9s -> %s, %d instructions, messages %s' % ('set' if ps else 'not set', 'found' if v else 'not found', out, steps, msgs(r, n0)))
            res['A pscell=%d verdict=%d' % (ps, v)] = out
    print('3. function B 0xc645a7c0 (NR-CA / NR-DC check)')
    for mode, v, byte6 in ((1, 0, 0), (2, 0, 0), (2, 1, 0), (2, 0, 1)):
        reset(e, True); state['mode'] = mode; state['verdict'] = v; n0 = len(r.msgs); e.write(LLC + 6, bytes([byte6]))
        r.stubs[0xc645a98c] = ('stop', 0)                                 # "check passed"
        try:
            ret, steps = r.call(0xc645a7c0, [CL, 0, 0], sp=vld_ctx.SP)
        finally: del r.stubs[0xc645a98c]
        at = (e.reg(PC) - K) & 0xFFFFFFFF
        out = 'continues past the check (0xc645a98c)' if at == 0xc645a98c else 'returns 0x%x' % ret
        print('   mode %d, check %s, settings byte +6 = %d -> %s, check called %d time(s), %d instructions, messages %s' % (mode, 'found' if v else 'not found', byte6, out, len(state['called']), steps, msgs(r, n0)))
        res['B mode=%d verdict=%d byte6=%d' % (mode, v, byte6)] = out
    e.write(LLC + 6, b'\0'); state['mode'] = 1
    print('4. LLC settings initialiser 0xc646ecbc with every EFS item reading 0xff')
    e.write(EFS1, b'\xff' * 0x3000); e.write(LLC, b'\xee' * 0x34)
    ret, steps = r.call(0xc646ecbc, [0], sp=vld_ctx.SP)
    b = e.mem(LLC, 0x34)
    print('   %d instructions; settings after: %s' % (steps, b.hex()))
    print('   byte +4 (skip_ota_trans_coherence_check) %#x, +5 (skip_ul_max_rank_ota) %#x, +6 %#x, +0xc (endc_pwr_mgt) %#x' % (b[4], b[5], b[6], b[0xc]))
    res['init byte6'] = b[6]
    if len(sys.argv) > 1: json.dump(res, open(sys.argv[1], 'w'), indent=1)
NOTES = """0xc644ae10 is called on the combination record before the check (not read); 0xc656c3d4 takes the PSCell band
(the 'NR_BAND_SUB6' value of the vendor's message); 0xc64608dc decides in standalone mode whether function B checks at
all; 0xc643da28 takes the PSCell ARFCN; 0xc648ffbc and 0xc644fdd4 record the failure; 0xc64547d8 is the power-class
update function B ends with in standalone mode."""
if __name__ == '__main__': main()
