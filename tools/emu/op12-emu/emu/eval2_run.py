"""eval_run.py redone after review: the status byte is counted per index element (eval_run.py keyed the result by
combination name, and several indexes share a name), and the work-list / builder wrapper 0xc63d6f60 is run in the same
session right after the evaluation, with the supported-band list and the four band masks set as in bld2_run.py.
One mode per session.   usage: eval2_run.py [cap_band_combo_v2 file]   (with a file: mode 1, without: mode 0)"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, re
from vld_ctx import *
import vld_run as v, eval_run as ev, bld2_run as b
def elements(e, kind):
    c = CONT[kind]; mode = e.mem(c + MODE[kind], 1)[0]; base = {'nrca': 0x7f0, 'mrdc': 0x18684}[kind]; out = []
    for slot in range(0x35):
        o = c + base + mode * 0x1cc4 + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
        if not data or size != 16 or count > 500: continue
        for i in range(count):
            el = e.mem(data + i * 16, 16); out.append((slot, struct.unpack('<I', el[:4])[0] & 0xffffff, el[9]))
    return mode, out
card, tabs = card513(); e, r, steps = start(card, tabs)
try:
    for a, t in ((0xc63df0ec, 'evaluate'), (0xc63fba24, 'fetch 0xc63fba24'), (0xc63fba44, 'fetch 0xc63fba44')): r.stubs[a] = ('probe', ev.probe(t))
    v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca')
    names = [c['combination_source_order_with_classes'] for k in ('mrdc', 'nrca') for c in tabs[k]['combinations']]
    lte = sorted(set(int(x) for nm in names for x in re.findall(r'B(\d+)', nm))); nr = sorted(set(int(x) for nm in names for x in re.findall(r'n(\d+)', nm)))
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4)); REC, = struct.unpack('<I', e.mem(D + 0x1340, 4))
    ARR = 0x59100000; e.write(ARR, b''.join(struct.pack('<H', i) for i in range(len(nr)))); e.write(PB + 0x104, struct.pack('<H', len(nr))); e.write(PB + 0x108, struct.pack('<I', ARR))
    for i, x in enumerate(nr): e.write(REC + 4 + i * 0x2a0 + 0xa0, struct.pack('<H', x - 1))
    tag = 'mode 0'
    if len(sys.argv) > 1:
        v.parse(e, r, open(sys.argv[1], 'rb').read()); print('conversion mrdc', v.convert(e, r, 'mrdc'), 'nrca', v.convert(e, r, 'nrca')); tag = 'mode 1'
    r._probed = None; ret, steps = r.call(0xc63dec48, [0, C], sp=SP, max_steps=300000000); cnt = {}
    for t, regs, lr in ev.log: cnt[t] = cnt.get(t, 0) + 1
    print('%s: evaluation 0xc63dec48, %d instructions, calls %s, tables handed over %s' % (tag, steps, cnt, sorted(set(hex(regs[1]) for t, regs, lr in ev.log if t == 'evaluate'))))
    print('   evaluate calls by type (r3): %s' % {k: sum(1 for t, regs, lr in ev.log if t == 'evaluate' and regs[3] == k) for k in (2, 3, 4)})
    for kind in ('nrca', 'mrdc'):
        mode, els = elements(e, kind); st = {}
        for slot, idx, s in els: st[s] = st.get(s, 0) + 1
        print('   %s index[%d]: %d elements in %d band lists, %d distinct combination indexes; status byte counted per element: %s' % (kind, mode, len(els), len(set(s for s, i, x in els)), len(set(i for s, i, x in els)), st))
    # the wrapper, in the same session
    BL = 0x59000000; e.write(BL, b''.join(struct.pack('<BBHI', 0, 0, x, 0) for x in lte) + b''.join(struct.pack('<BBHI', 1, 0, x, 0) for x in nr))
    e.write(C + 0x1ba0, struct.pack('<H', len(lte) + len(nr))); e.write(C + 0x1ba4, struct.pack('<I', BL)); keep = e.mem(PB, 0x100); e.write(PB, b'\xff' * 0x100)
    ret, steps = r.call(0xc63d6f60, [0, C], sp=SP, max_steps=200000000)
    print('   wrapper 0xc63d6f60 after it: %d instructions, work lists (count, element size) %s, per-band output %s' % (steps, b.worklists(e)[1], b.perband(e)))
finally: e.close()
