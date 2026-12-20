"""The stage that marks every combination of the per-band indexes before the capability builders take them:
0xc63dec48(sub, C), called from the capability set-up at 0xc5e86678. It picks the table by the mode byte of each
container (0 = the RF table of the card, 1 = the table converted from cap_band_combo_v2) and has 0xc63df0ec evaluate
every element of every band's index list; the result goes to byte +9 of the 16-byte element (1 = the work-list stage
0xc63cff24 / 0xc63cfe54 takes it).
Set by hand: the band list of the block at D+0x1344 (count +0x104, pointer +0x108, indexes into the 0x2a0-byte band
records at D+0x1340 whose band - 1 is at +0xa0), for every NR band of the card's tables.
A second call in the same session finds every band already done (the function keeps a mask of processed bands in the
block), so mode 1 is run in a session of its own: --mode1-only.
usage: eval_run.py [cap_band_combo_v2 file] [--mode1-only]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, re, json
from vld_ctx import *
import vld_run as v
log = []
def probe(tag):
    def f(r, regs): log.append((tag, list(regs), (r.e.reg(LR) - K) & 0xFFFFFFFF))
    return f
def status(e, kind, tabs_names):
    """byte +9 of every element of every per-band list of the index in use, by combination name"""
    c = CONT[kind]; mode = e.mem(c + MODE[kind], 1)[0]; base = {'nrca': 0x7f0, 'mrdc': 0x18684}[kind]; out = {}
    for slot in range(0x35):
        o = c + base + mode * 0x1cc4 + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
        if not data or size != 16 or count > 500: continue
        for i in range(count):
            el = e.mem(data + i * 16, 16); idx = struct.unpack('<I', el[:4])[0] & 0xffffff; out.setdefault(idx, set()).add(el[9])
    return mode, {tabs_names[k] if k < len(tabs_names) else k: sorted(s) for k, s in sorted(out.items())}
def names_of(e, tab):
    n, combos, bgs = struct.unpack('<3I', e.mem(tab, 12)); out = []
    for i in range(n):
        c = e.mem(combos + i * 40, 40); ind = struct.unpack_from('<12H', c); g = []
        for j in range(12):
            if ind[j] == 0xffff or (c[0x1a] and j >= c[0x1a]): break
            g.append(e.mem(bgs + ind[j] * 12, 12))
        out.append('+'.join(v.name(x) for x in g))
    return out
def run(e, r, tag):
    del log[:]; n0 = len(r.msgs); r._probed = None
    try: ret, steps = r.call(0xc63dec48, [0, C], sp=SP, max_steps=300000000); print('%s: 0xc63dec48 returns %d, %d instructions' % (tag, ret, steps))
    except RuntimeError as ex: print('%s: STOPPED %s' % (tag, str(ex)[:1500]))
    cnt = {}
    for t, regs, lr in log: cnt[t] = cnt.get(t, 0) + 1
    print('   calls:', cnt); print('   tables handed to the evaluation (r1 of 0xc63df0ec):', sorted(set(hex(regs[1]) for t, regs, lr in log if t == 'evaluate')))
    for kind in ('nrca', 'mrdc'):
        mode = e.mem(CONT[kind] + MODE[kind], 1)[0]; tab = struct.unpack('<I', e.mem(D + (EFSTAB[kind] if mode else RFPTR[kind]), 4))[0]
        m_, stt = status(e, kind, names_of(e, tab)); cnts = {}
        for nm, s in stt.items(): cnts[tuple(s)] = cnts.get(tuple(s), 0) + 1
        print('   %s (mode byte %d, table %#x): status byte by combination, counted: %s' % (kind, mode, tab, cnts))
        if kind == 'mrdc': print('      B3A+B7A+n78A: %s; B7A+n78A: %s; B3A+n78C: %s' % tuple(stt.get(k) for k in ('B3A+B7A+n78A', 'B7A+n78A', 'B3A+n78C')))
        print('      not 1:', {k: s for k, s in stt.items() if s != [1]})
    print('   messages:', sorted(set(m[0][1].strip(': ')[:110] for m in r.msgs[n0:] if m[0][1].strip(': =')))[:16])
if __name__ == '__main__':
    card, tabs = card513(); e, r, steps = start(card, tabs)
    try:
        for a, t in ((0xc63df0ec, 'evaluate'), (0xc63fba24, 'fetch 0xc63fba24'), (0xc63fba44, 'fetch 0xc63fba44')): r.stubs[a] = ('probe', probe(t))
        v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca')
        names = [c['combination_source_order_with_classes'] for k in ('mrdc', 'nrca') for c in tabs[k]['combinations']]
        nr = sorted(set(int(x) for nm in names for x in re.findall(r'n(\d+)', nm)))
        PB, REC = struct.unpack('<II', e.mem(D + 0x1340, 8))[::-1]; PB, = struct.unpack('<I', e.mem(D + 0x1344, 4)); REC, = struct.unpack('<I', e.mem(D + 0x1340, 4))
        ARR = 0x59100000; e.write(ARR, b''.join(struct.pack('<H', i) for i in range(len(nr)))); e.write(PB + 0x104, struct.pack('<H', len(nr))); e.write(PB + 0x108, struct.pack('<I', ARR))
        for i, b in enumerate(nr): e.write(REC + 4 + i * 0x2a0 + 0xa0, struct.pack('<H', b - 1))
        print('NR bands set by hand:', nr, 'block %#x, band records %#x' % (PB, REC))
        if '--mode1-only' not in sys.argv: run(e, r, 'mode 0')
        if len(sys.argv) > 1:
            st, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); print('conversion mrdc', v.convert(e, r, 'mrdc'), 'nrca', v.convert(e, r, 'nrca')); run(e, r, 'mode 1')
    finally: e.close()
