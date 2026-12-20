"""The MRDC capability builder 0xc63d6144(sub, C), run on the context of vld_ctx: which table it takes its combinations
from, and whether the combination added by cap_band_combo_v2 reaches the function it hands every built combination to
(0xc63d3d14). Probes only record registers.  usage: bld_run.py [cap_band_combo_v2 file]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from vld_ctx import *
import vld_run as v
log = []
def probe(tag):
    def f(r, regs): log.append((tag, list(regs)))
    return f
def names(e, regs):
    out = []
    for x in regs[:4]:
        if 0x1000000 <= x < 0xf0000000:
            try:
                nm = v.combo_name(e.mem(x, 0xb8))
                if nm and all(p[:1] in 'Bn' for p in nm.split('+')): out.append(nm)
            except Exception: pass
    return out
def build(e, r, tag):
    del log[:]; n0 = len(r.msgs)
    try: ret, steps = r.call(0xc63d6144, [0, C], sp=SP, max_steps=60000000); print('%s: returns %d, %d instructions' % (tag, ret, steps))
    except RuntimeError as ex: print('%s: STOPPED %s' % (tag, str(ex)[:1000]))
    cnt = {}
    for t, regs in log: cnt[t] = cnt.get(t, 0) + 1
    print('   calls:', cnt); built = [names(e, regs) for t, regs in log if t == 'hand over']
    print('   handed over (%d):' % len(built), built[:3], '...', built[-3:]); print('   B3A+B7A+n78A handed over:', any('B3A+B7A+n78A' in b for b in built))
    print('   messages:', sorted(set(m[0][1].strip(': ')[:100] for m in r.msgs[n0:] if m[0][1].strip(': =')))[:12])
if __name__ == '__main__':
    card, tabs = card513(); e, r, steps = start(card, tabs)
    try:
        for a, t in ((0xc63fba38, 'fetch from the card table'), (0xc63fba44, 'fetch from the configured table'), (0xc63fbd4c, 'fetch (configured, second getter)'), (0xc63d3d14, 'hand over')): r.stubs[a] = ('probe', probe(t))
        v.build_index0(e, r, 'mrdc'); e.write(0x57000000, b'\0' * 0x4000); e.write(C + 4, struct.pack('<I', 0x57000000))
        build(e, r, 'mode 0')
        if len(sys.argv) > 1:
            st, mm, lists = v.parse(e, r, open(sys.argv[1], 'rb').read()); print('conversion', v.convert(e, r, 'mrdc')); build(e, r, 'mode 1')
    finally: e.close()
