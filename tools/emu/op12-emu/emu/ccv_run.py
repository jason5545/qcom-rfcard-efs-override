"""cap_ctrl_combo_validation (NR RRC item 0x43, three bytes kept at D+0x1cacc) and the table built from cap_band_combo_v2.
The item's default in the registry storage (0xbfbf9144) is 01 01 01; the earlier runs had the three bytes at 0.
The file is parsed and converted by the vendor code with the bytes given, and the resulting table is listed.
usage: ccv_run.py <cap_band_combo_v2 file> <hex of the three bytes> [...]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v
calls = {}
def probe(tag):
    def f(r, regs): calls[tag] = calls.get(tag, 0) + 1
    return f
def table(e, r, kind):
    tab, = struct.unpack('<I', e.mem(D + EFSTAB[kind], 4))
    if not tab: return None
    n, = struct.unpack('<I', e.mem(tab, 4)); out = []
    for i in range(n):
        r.call(0xc4998a9c, [EXP, tab, i], sp=SP); out.append(v.combo_name(e.mem(EXP, 0xb8)))
    return out
if __name__ == '__main__':
    text = open(sys.argv[1], 'rb').read(); card, tabs = card513()
    for hx in sys.argv[2:]:
        e, r, steps = start(card, tabs); calls.clear()
        try:
            for a, t in ((0xc63da4b8, 'string-against-RF check 0xc63da4b8'), (0xc63dd540, '0xc63dd540')): r.stubs[a] = ('probe', probe(t))
            v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca'); e.write(D + 0x1cacc, bytes.fromhex(hx))
            st, mm, lists = v.parse(e, r, text); print('bytes %s: parsed %s' % (hx, {k: len(x) for k, x in lists.items()}))
            for kind in ('mrdc', 'nrca'):
                n0 = len(r.msgs)
                try: steps, mode, n = v.convert(e, r, kind)
                except RuntimeError as ex: print('   conversion', kind, 'STOPPED', str(ex)[:900]); continue
                names = table(e, r, kind); want = [v.combo_name(c) for c in lists[kind]]
                print('   %s: %d instructions, mode byte %d, table of %d, calls %s' % (kind, steps, mode, n, calls))
                missing = [w for w in want if w not in (names or [])]
                print('      in the file but not in the table (%d): %s' % (len(missing), missing[:12])); print('      B3A+B7A+n78A in the table:', 'B3A+B7A+n78A' in (names or []))
                print('      messages:', sorted(set(m[0][1].strip(': ')[:110] for m in r.msgs[n0:] if m[0][1].strip(': =')))[:14])
        finally: e.close()
