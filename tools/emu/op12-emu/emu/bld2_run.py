"""The capability builder with the stage before it: 0xc63d6f60(sub, C) = 0xc63cff24 (fills the work lists of the block at
D+0x1344 from the RF tables) -> 0xc63d2ac0 -> 0xc63d6e9c (clears the per-band lists, then the three builders 0xc63d35d4,
0xc63d6144, 0xc63d67f8). bld_run.py called 0xc63d6144 alone, with empty work lists.
Run in mode 0 (card only) and in mode 1 (after cap_band_combo_v2 is parsed and converted). Probes only record registers.
usage: bld2_run.py [cap_band_combo_v2 file]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
from vld_ctx import *
import vld_run as v
log = []
def probe(tag):
    def f(r, regs): log.append((tag, list(regs), (r.e.reg(LR) - K) & 0xFFFFFFFF))
    return f
def worklists(e):
    p, = struct.unpack('<I', e.mem(D + 0x1344, 4)); out = {}
    for off in (0x428, 0x44c, 0x470):
        data, _, size, _, count = struct.unpack('<5I', e.mem(p + off, 20)); out[hex(off)] = (count, size)
    return p, out
def perband(e):
    b, = struct.unpack('<I', e.mem(D + 0x19a00, 4)); res = {}
    if b:
        for i in range(200):
            n, = struct.unpack('<H', e.mem(b + i * 0x28, 2))
            if n: res[i] = n
    extra = {}
    for off in (0x1b74, 0x1b6c):
        p, = struct.unpack('<I', e.mem(D + off, 4)); extra[hex(off)] = struct.unpack('<H', e.mem(p, 2))[0] if p else None
    return res, extra
def build(e, r, tag):
    del log[:]; n0 = len(r.msgs); r._probed = None
    try: ret, steps = r.call(0xc63d6f60, [0, C], sp=SP, max_steps=200000000); print('%s: returns %d, %d instructions' % (tag, ret, steps))
    except RuntimeError as ex: print('%s: STOPPED %s' % (tag, str(ex)[:1200]))
    cnt = {}
    for t, regs, lr in log: cnt[t] = cnt.get(t, 0) + 1
    print('   calls:', cnt); print('   work lists (count, element size):', worklists(e)[1]); pb, extra = perband(e)
    print('   per-band lists with entries: %d, total entries %d, by slot %s; lists at D+0x1b74/0x1b6c: %s' % (len(pb), sum(pb.values()), pb, extra))
    print('   messages:', sorted(set(m[0][1].strip(': ')[:110] for m in r.msgs[n0:] if m[0][1].strip(': =')))[:20])
    return dict(calls=cnt, perband=pb, extra=extra, log=[(t, regs, lr) for t, regs, lr in log][:4000])
if __name__ == '__main__':
    card, tabs = card513(); e, r, steps = start(card, tabs); res = {}
    try:
        for a, t in ((0xc63fba38, 'fetch from the card table'), (0xc63fba44, 'fetch from the configured table'), (0xc63fbd4c, 'fetch (configured, second getter)'), (0xc63d3d14, 'hand over'),
                     (0xc63cff24, 'fill work lists'), (0xc63d2ac0, '0xc63d2ac0'), (0xc63d35d4, 'builder 0xc63d35d4'), (0xc63d6144, 'builder 0xc63d6144'), (0xc63d67f8, 'builder 0xc63d67f8')): r.stubs[a] = ('probe', probe(t))
        v.build_index0(e, r, 'mrdc'); v.build_index0(e, r, 'nrca'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
        # the context's list of supported bands (count at C+0x1ba0, pointer at C+0x1ba4, 8 bytes per entry: type 0 = LTE, band at +2),
        # which 0xc63cff24 walks; an earlier start-up stage fills it on the phone. Here: every band of the card's two tables.
        import re
        names = [c['combination_source_order_with_classes'] for k in ('mrdc', 'nrca') for c in tabs[k]['combinations']]
        lte = sorted(set(int(x) for nm in names for x in re.findall(r'B(\d+)', nm))); nr = sorted(set(int(x) for nm in names for x in re.findall(r'n(\d+)', nm)))
        BL = 0x59000000; b = b''.join(struct.pack('<BBHI', 0, 0, x, 0) for x in lte) + b''.join(struct.pack('<BBHI', 1, 0, x, 0) for x in nr)
        e.write(BL, b); e.write(C + 0x1ba0, struct.pack('<H', len(lte) + len(nr))); e.write(C + 0x1ba4, struct.pack('<I', BL)); print('supported bands set by hand: LTE %s, NR %s' % (lte, nr))
        # the four band masks of the block at D+0x1344 (+0 NR for NR-CA, +0x40 NR for NR-DC, +0x80 NR for MRDC, +0xc0 LTE; tested by
        # 0xc63a0980 / 0xc5e86b24 before a band's combinations go to a work list): all bands allowed, set by hand
        PB, = struct.unpack('<I', e.mem(D + 0x1344, 4)); e.write(PB, b'\xff' * 0x100)
        res['mode 0'] = build(e, r, 'mode 0')
        if len(sys.argv) > 1:
            st, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); print('conversion mrdc', v.convert(e, r, 'mrdc'), 'nrca', v.convert(e, r, 'nrca')); res['mode 1'] = build(e, r, 'mode 1')
        json.dump(res, open(S + '/out2/bld2.json', 'w'))
    finally: e.close()
