"""cap_ctrl_combo_validation (NR RRC item 0x43, three bytes at D+0x1cacc) and the table built from cap_band_combo_v2,
second version: the converted table is read directly (count, 40-byte combination records of uint16 band-group indexes
with the number of groups at +0x1a, 12-byte band groups), as conv_run.py / cmp_conv.py read it. ccv_run.py listed it
through the RF accessor and read the result with the wrong record layout.
For each control value: the conversion is run by the vendor code, every combination of the converted table is named,
and compared with (a) the parsed list of the file and (b) the card's own table.
usage: ccv2_run.py <cap_band_combo_v2 file> <out.json> <hex of the three bytes> [...]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json, collections
from vld_ctx import *
import vld_run as v
calls = {}
def probe(tag):
    def f(r, regs): calls[tag] = calls.get(tag, 0) + 1
    return f
def table(e, kind):
    tab, = struct.unpack('<I', e.mem(D + EFSTAB[kind], 4))
    if not tab: return None
    n, combos, bgs = struct.unpack('<3I', e.mem(tab, 12)); out = []; raw = []
    for i in range(n):
        c = e.mem(combos + i * 40, 40); ind = struct.unpack_from('<12H', c); k = c[0x1a]
        g = [e.mem(bgs + ind[j] * 12, 12) for j in range(k)]
        out.append('+'.join(v.name(x) for x in g)); raw.append((c.hex(), [x.hex() for x in g]))
    return out, raw
def card_names(e, kind):
    t = rf_table(e, kind); n, combos, bgs = struct.unpack('<3I', e.mem(t, 12)); out = []
    for i in range(n):
        c = e.mem(combos + i * 40, 40); ind = struct.unpack_from('<12H', c); g = []
        for j in range(12):
            if ind[j] == 0xffff: break
            g.append(e.mem(bgs + ind[j] * 12, 12))
        out.append('+'.join(v.name(x) for x in g))
    return out
key = lambda nm: tuple(sorted(nm.split('+')))
if __name__ == '__main__':
    text = open(sys.argv[1], 'rb').read(); card, tabs = card513(); res = {}
    for hx in sys.argv[3:]:
        e, r, steps = start(card, tabs); calls.clear()
        try:
            for a, t in ((0xc63da4b8, '0xc63da4b8'), (0xc63dd540, '0xc63dd540')): r.stubs[a] = ('probe', probe(t))
            v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca'); e.write(D + 0x1cacc, bytes.fromhex(hx))
            st, mm, lists = v.parse(e, r, text); print('control bytes %s: parser %s, lists %s' % (hx, mm, {k: len(x) for k, x in lists.items()})); res[hx] = {}
            for kind in ('mrdc', 'nrca'):
                r._probed = None; steps, mode, n = v.convert(e, r, kind)
                names, raw = table(e, kind); want = [v.combo_name(c) for c in lists[kind]]; stock = card_names(e, kind)
                T, W, S_ = (collections.Counter(map(key, x)) for x in (names, want, stock))
                print('   %s: %d instructions, mode byte %d, table of %d; calls of the check: %s' % (kind, steps, mode, n, dict(calls) or 'none'))
                print('      same order as the parsed list, name by name: %s' % (names == want))
                print('      parsed list entries missing from the table: %s' % sorted(W - T))
                print('      table entries not in the parsed list: %s' % sorted(T - W))
                print('      card table: %d combinations; of them in the converted table: %d; card entries missing: %s' % (len(stock), sum((S_ & T).values()), ['+'.join(k) for k in (S_ - T)]))
                print('      converted-table entries that the card does not have: %s' % ['+'.join(k) for k in (T - S_)])
                if kind == 'mrdc': print('      B3A+B7A+n78A in the converted table: %s (position %s of %d)' % (key('B3A+B7A+n78A') in T, [i for i, nm in enumerate(names) if key(nm) == key('B3A+B7A+n78A')], n))
                res[hx][kind] = dict(steps=steps, mode=mode, names=names, raw=raw, parsed=want, card=stock, calls=dict(calls))
        finally: e.close()
    hs = list(res)
    if len(hs) > 1:
        for kind in ('mrdc', 'nrca'): print('byte-identical tables for %s and %s, %s: %s' % (hs[0], hs[1], kind, res[hs[0]][kind]['raw'] == res[hs[1]][kind]['raw']))
    json.dump(res, open(sys.argv[2], 'w'))
