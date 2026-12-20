"""The vendor's own capability refresh, run as it is, instead of filling the evaluation inputs by hand.

Order (as the handlers 0xc5e80c88 / 0xc5e847c8 and 0xc5e865e8 do it):
  index builders over the card's RF tables (vld_run.build_index0, per combination; they also create the per-band NR
  records at D+0x1340)  ->  optional: cap_band_combo_v2 parsed (0xc63e35a8)  ->  refresh 0xc63b5ce4(sub, C, 3 flag bytes)
  (it converts the three parsed lists itself with 0xc63dcc74, then copies the RF band masks)  ->  0xc63d2b70 (settings
  compared with the saved ones)  ->  0xc63de7e4 (LTE band list, NR band list of the request)  ->  0xc63dea4c (NR band
  index list from the per-band records)  ->  0xc63dec48 (evaluation).
Set by hand (not vendor output): the RF band masks the refresh copies from the second context block (C+4): LTE at
+0x22c8, NR at +0x22f8 / +0x2338 / +0x2378, here every band; the band preference (every band, vld_ctx.start); the three
flag bytes (all 1); the LTE band list that the LTE side sends with its request (D+0x1cc52: count, then 0x18 bytes per
band with band - 1 in the first byte), when given.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v, cardsel
Q, FLAGS = 0x57000000, 0x5a000000
calls = []
# stand-ins added for the refresh; each one is listed in the report
EXTRA = {0xc662421c: ('RF feature query 0xc (answers: not available)', 1)}
def note(tag):
    def f(r, regs): calls.append((tag, [x for x in regs[:4]], (r.e.reg(LR) - K) & 0xFFFFFFFF))
    return f
def setup(hwid, text=None, verbose=False):
    card, tabs = cardsel.card(hwid); e, r, steps = start(card, tabs, verbose=verbose)
    e.write(Q, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', Q))
    e.write(Q + 0x22c8, b'\xff' * 0x30); e.write(Q + 0x22f8, b'\xff' * 0xc0)
    r.stubs.update(EXTRA)
    info = {'card': cardsel.describe(hwid)}
    info['index mrdc'] = v.build_index0(e, r, 'mrdc'); info['index nrca'] = v.build_index0(e, r, 'nrca')
    if text is not None:
        stp, mm, lists = v.parse(e, r, text); info['parsed'] = (stp, mm, {k: len(x) for k, x in lists.items()})
    return e, r, tabs, info
def refresh(e, r, flags=b'\x01\x01\x01', max_steps=400000000):
    e.write(FLAGS, flags + b'\0' * 13); n0 = len(r.msgs)
    ret, steps = r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=max_steps)
    return ret, steps, [m[0][1].strip()[:110] for m in r.msgs[n0:]]
if __name__ == '__main__':
    hwid = sys.argv[1]; text = open(sys.argv[2], 'rb').read() if len(sys.argv) > 2 else None
    e, r, tabs, info = setup(hwid, text, verbose='-v' in sys.argv)
    try:
        print(info)
        try:
            ret, steps, msgs = refresh(e, r); print('refresh 0xc63b5ce4 returned %x after %d instructions' % (ret, steps))
        except RuntimeError as ex:
            print('refresh STOPPED:', str(ex)[:1500]); msgs = [m[0][1].strip()[:110] for m in r.msgs[-25:]]
        for m in msgs[-40:]: print('   msg', m)
        print('stub calls (last 60):')
        for spc, name, regs, ret in r.log[-60:]:
            if name != 'msg': print('   %08x %s r0-3=%s -> %s' % (spc, name, ' '.join('%x' % x for x in regs[:4]), ret if not isinstance(ret, int) else hex(ret)))
    finally: e.close()
