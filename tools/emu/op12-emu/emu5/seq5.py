"""The sequence of cap3_run.py as a function, for scripts that look further (fifth round).
run(hwid, text=None, request=True, **boot2 options) -> e, r, tabs, info, modes
 boot2 -> [string parser 0xc63e35a8] -> refresh 0xc63b5ce4 -> 0xc63d2b70, 0xc63de7e4, 0xc63dea4c -> evaluation 0xc63dec48
 -> [hand-set requested-band list and the four masks at the start of block P] -> wrapper 0xc63d6f60."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, re, json
from boot2 import *
import vld_run as v, vld_ctx
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
def names(e, kind, tabs, mode):
    if mode == 0: return [c['combination_source_order_with_classes'] for c in tabs[kind]['combinations']]
    t, = struct.unpack('<I', e.mem(D + EFSTAB[kind], 4)); n, combos, groups = struct.unpack('<III', e.mem(t, 12)); out = []
    for i in range(n):
        rec = e.mem(combos + i * 40, 40); ng = struct.unpack_from('<H', rec, 0x1a)[0]; idx = struct.unpack_from('<12H', rec, 0)
        out.append('+'.join(v.name(e.mem(groups + g * 12, 12)) for g in idx[:ng]))
    return out
def run(hwid, text=None, request=True, wrapper=True, log=print, **opts):
    e, r, tabs, info = boot2(hwid, **opts); log('boot: %s' % info)
    try:
        if text is not None:
            stp, mm, lists = v.parse(e, r, text); log('string file parsed: %d instructions, lists %s' % (stp, {k: len(x) for k, x in lists.items()}))
        e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None
        ret, n = r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=600000000)
        modes = {k: e.mem(CONT[k] + MODE[k], 1)[0] for k in ('mrdc', 'nrca')}; log('refresh: %d instructions, mode bytes %s' % (n, modes))
        for fn in (0xc63d2b70, 0xc63de7e4, 0xc63dea4c):
            r._probed = None; r.call(fn, [0, C], sp=SP, max_steps=100000000)
        r._probed = None; ret, n = r.call(0xc63dec48, [0, C], sp=SP, max_steps=900000000); log('evaluation: %d instructions' % n)
        PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
        if request:
            alln = [x for k in ('mrdc', 'nrca') for x in names(e, k, tabs, modes[k])]
            fl = sorted(set(int(x) for nm in alln for x in re.findall(r'B(\d+)', nm))); fn_ = sorted(set(int(x) for nm in alln for x in re.findall(r'n(\d+)', nm)))
            if isinstance(request, dict): fl, fn_ = request['lte'], request['nr']
            BL = 0x59000000; e.write(BL, b''.join(struct.pack('<BBHI', 0, 0, x, 0) for x in fl) + b''.join(struct.pack('<BBHI', 1, 0, x, 0) for x in fn_))
            e.write(C + 0x1ba0, struct.pack('<H', len(fl) + len(fn_))); e.write(C + 0x1ba4, struct.pack('<I', BL)); e.write(PB, b'\xff' * 0xe0)
            log('requested-band list set by hand: LTE %s NR %s; the four masks at the start of block P set to ones' % (fl, fn_))
        if wrapper:
            r._probed = None; ret, n = r.call(0xc63d6f60, [0, C], sp=SP, max_steps=900000000); log('wrapper: %d instructions' % n)
        return e, r, tabs, info, modes
    except Exception:
        e.close(); raise
