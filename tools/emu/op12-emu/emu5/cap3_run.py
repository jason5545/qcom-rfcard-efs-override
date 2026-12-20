"""cap2_run.py on boot2 (fifth round): 0xc63f1f94 runs as it is, and the RF bandwidth query has a stand-in so that the
per-band bandwidth masks are not empty. Also saved: every index element and the work lists, for later comparison.

Capability evaluation on top of the vendor's own initialiser and refresh (boot2.py), for any stock card.

usage: cap3_run.py [--f1f94 vendor|stub] [--rfinit 1] [--rflut all|vendor|<mask>] <hwid> [cap_band_combo_v2 file] [--lte 3,7] [--no-wrapper]
 1. boot.boot(): the whole initialiser 0xc5e80030 (index builders, per-band records, per-band-group tables).
 2. with a file: the string parser 0xc63e35a8 (vld_run.parse).
 3. the refresh 0xc63b5ce4(sub, C, flags): converts the parsed lists (0xc63dcc74), copies the RF band masks.
 4. the four functions of the handler 0xc5e865e8 in its order: 0xc63d2b70, 0xc63de7e4, 0xc63dea4c, 0xc63dec48.
 5. the work-list / builder wrapper 0xc63d6f60.
Reported: how often the per-list evaluation 0xc63df0ec ran per type (2 MRDC, 3 NR-CA, 4 NR-DC) and with which table,
and the status byte (+9) of every index element, with the combination name of the element's index.
Output: out2/cap2-<hwid>[-file][-lte..].txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, re, json
from boot2 import *
import bld2_run as b
import vld_ctx
# The refresh 0xc63b5ce4 hands 0xc63dcc74 the lists at C+0x19a40 (type 2, MRDC), C+0x19a48 (type 3, NR-CA) and C+0x19a50
# (type 4, NR-DC). vld_ctx.LISTS has them 8 bytes higher (D+...), which did not matter while parse and convert were
# both given the same pointer by the script; here the vendor code picks the lists itself, so the true places are used.
vld_ctx.LISTS.update({'mrdc': C + 0x19a40, 'nrca': C + 0x19a48, 'nrdc': C + 0x19a50})
REFRESH_EXTRA = {}
def elements(e, kind, mode=None):
    c = CONT[kind]; m = e.mem(c + MODE[kind], 1)[0] if mode is None else mode; out = []
    if kind == 'nrca':
        for slot in range(0x35):
            o = c + 0x7f0 + m * 0x1cc4 + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
            if not data or size != 16 or count > 3000: continue
            raw = e.mem(data, count * 16)
            for i in range(count): out.append(('slot%d' % slot, struct.unpack_from('<I', raw, i * 16)[0] & 0xffffff, raw[i * 16 + 9]))
    else:
        for slot in range(0x35):                                         # NR side of MRDC
            o = c + 0x18684 + m * 0x1cc4 + slot * 0x88; data, _, size, _, count = struct.unpack('<5I', e.mem(o, 20))
            if not data or size != 16 or count > 3000: continue
            raw = e.mem(data, count * 16)
            for i in range(count): out.append(('nr slot%d' % slot, struct.unpack_from('<I', raw, i * 16)[0] & 0xffffff, raw[i * 16 + 9]))
        blk = e.mem(c + 0x7f4 + m * 0xbf48, 0xc0 * 255)
        for band in range(255):                                          # LTE side: one list per LTE band (band - 1)
            data, _, size, _, count = struct.unpack_from('<5I', blk, band * 0xc0)
            if not data or size != 16 or count > 3000: continue
            raw = e.mem(data, count * 16)
            for i in range(count): out.append(('lte B%d' % (band + 1), struct.unpack_from('<I', raw, i * 16)[0] & 0xffffff, raw[i * 16 + 9]))
    return m, out
def table_names(e, r, kind, tabs, mode):
    """names by combination index: the card's own for mode 0; for mode 1 the converted table's band groups."""
    if mode == 0: return [c['combination_source_order_with_classes'] for c in tabs[kind]['combinations']]
    t, = struct.unpack('<I', e.mem(D + EFSTAB[kind], 4)); n, combos, groups = struct.unpack('<III', e.mem(t, 12)); out = []
    for i in range(n):
        rec = e.mem(combos + i * 40, 40); ng = struct.unpack_from('<H', rec, 0x1a)[0]; idx = struct.unpack_from('<12H', rec, 0)
        out.append('+'.join(v.name(e.mem(groups + g * 12, 12)) for g in idx[:ng]))
    return out
OPTS = {}
def opt(name, default):
    if name in sys.argv:
        i = sys.argv.index(name); v = sys.argv[i + 1]; del sys.argv[i:i + 2]; return v
    return default
def main():
    OPTS.update(f1f94=opt('--f1f94', 'vendor'), rfinit=int(opt('--rfinit', '1')), rflut=opt('--rflut', 'all'), pref=opt('--pref', 'hand'))
    suffix = ''.join('-%s%s' % (k, v) for k, v in OPTS.items() if (k, str(v)) not in (('f1f94', 'vendor'), ('rfinit', '1'), ('rflut', 'all'), ('pref', 'hand')))
    args = [a for a in sys.argv[1:] if not a.startswith('--')]; hwid = args[0]; text = open(args[1], 'rb').read() if len(args) > 1 else None
    lte = [int(x) for x in sys.argv[sys.argv.index('--lte') + 1].split(',')] if '--lte' in sys.argv else []
    if '--lte' in sys.argv: args = [a for a in args if a != sys.argv[sys.argv.index('--lte') + 1]]; text = open(args[1], 'rb').read() if len(args) > 1 else None
    import os
    tag = hwid + ('-' + os.path.basename(args[1]) if text else '') + ('-filter' if '--filter' in sys.argv else '') + ('-lte' + '_'.join(map(str, lte)) if lte else '') + suffix; out = []
    def P(s=''): print(s, flush=True); out.append(s)
    e, r, tabs, info = boot2(hwid, **OPTS); P('boot: %s' % info)
    res_en = {}
    try:
        ev = []
        def pe(r_, regs): ev.append((regs[1], regs[2], regs[3], regs[4]))
        r.stubs[0xc63df0ec] = ('probe', pe)
        if text is not None:
            stp, mm, lists = v.parse(e, r, text); P('string file parsed: %d instructions, %s, lists %s' % (stp, mm, {k: len(x) for k, x in lists.items()}))
        e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None
        ret, n = r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=600000000)
        modes = {k: e.mem(CONT[k] + MODE[k], 1)[0] for k in ('mrdc', 'nrca')}
        P('refresh 0xc63b5ce4: %d instructions; mode bytes %s; converted tables %s' % (n, modes, {k: (struct.unpack('<I', e.mem(struct.unpack('<I', e.mem(D + EFSTAB[k], 4))[0], 4))[0] if struct.unpack('<I', e.mem(D + EFSTAB[k], 4))[0] else 0) for k in ('mrdc', 'nrca')}))
        P('   NR band mask D+0x58: %s' % e.mem(D + 0x58, 0x20).hex()); P('   LTE band mask D+0x158: %s' % e.mem(D + 0x158, 0x20).hex())
        REC, = struct.unpack('<I', e.mem(D + 0x1340, 4)); PB, = struct.unpack('<I', e.mem(D + 0x1344, 4)); nrec, = struct.unpack('<H', e.mem(REC, 2))
        P('   per-band NR records: %d (%s)' % (nrec, ' '.join('n%d' % (struct.unpack('<H', e.mem(REC + 4 + i * 0x2a0 + 0xa0, 2))[0] + 1) for i in range(nrec))))
        if lte:                                                          # the LTE band list the LTE side sends with its request (set by hand)
            e.write(D + 0x1cc52, bytes([len(lte), 0]) + b''.join(bytes([x - 1]) + b'\0' * 0x17 for x in lte)); P('   LTE band list of the request set by hand: %s' % lte)
        for fn, nm in ((0xc63d2b70, 'settings compare'), (0xc63de7e4, 'band lists of the request'), (0xc63dea4c, 'NR band index list')):
            r._probed = None; ret, n = r.call(fn, [0, C], sp=SP, max_steps=100000000); P('0x%08x (%s): %d instructions' % (fn, nm, n))
        en = {nm: [i for i in range(256) if e.mem(PB + off, 0x20)[i // 8] >> (i % 8) & 1] for off, nm in ((0x178, 'type 2 MRDC'), (0x198, 'type 3 NR-CA'), (0x1b8, 'type 4 NR-DC'))}; P('   enabled masks P+0x178/0x198/0x1b8 (bit numbers): %s' % en); res_en.update(en)
        nb, = struct.unpack('<H', e.mem(PB + 0x104, 2)); ptr, = struct.unpack('<I', e.mem(PB + 0x108, 4)); lst = struct.unpack('<%dH' % nb, e.mem(ptr, 2 * nb)) if nb else ()
        P('   block P: re-evaluate-all flag (+0xe1) %d; NR band index list %s; LTE list count %d; NR list of the request (+0x278) %s' % (e.mem(PB + 0xe1, 1)[0], list(lst), e.mem(PB + 0x2d0, 1)[0], e.mem(PB + 0x278, 0x16).hex()))
        del ev[:]; r._probed = None; ret, n = r.call(0xc63dec48, [0, C], sp=SP, max_steps=900000000)
        tn = {rf_table(e, k): 'card ' + k for k in ('mrdc', 'nrca')}
        for k in ('mrdc', 'nrca'):
            t, = struct.unpack('<I', e.mem(D + EFSTAB[k], 4))
            if t: tn[t] = 'converted ' + k
        by = {}
        for t, lst_, typ, idx in ev: by[(typ, tn.get(t, hex(t)))] = by.get((typ, tn.get(t, hex(t))), 0) + 1
        P('evaluation 0xc63dec48: %d instructions; calls of 0xc63df0ec by (type, table): %s' % (n, {'%d/%s' % k: c for k, c in sorted(by.items())}))
        res = {}
        for kind in ('nrca', 'mrdc'):
            mode, els = elements(e, kind); names = table_names(e, r, kind, tabs, mode); st = {}
            for where, idx, s in els: st[s] = st.get(s, 0) + 1
            P('   %s index[%d]: %d elements, %d distinct combination indexes; status byte per element: %s' % (kind, mode, len(els), len(set(i for w, i, s in els)), dict(sorted(st.items()))))
            per = {}
            for where, idx, s in els: per.setdefault(idx, set()).add(s)
            bystat = {}
            for idx, ss in per.items(): bystat.setdefault(tuple(sorted(ss)), []).append(idx)
            for ss, idxs in sorted(bystat.items()):
                nm = [names[i] if i < len(names) else '#%d' % i for i in sorted(idxs)]
                P('      status %s: %d combinations%s' % (list(ss), len(idxs), ': ' + ', '.join(nm[:60]) if len(idxs) <= 60 else ' (first 25: ' + ', '.join(nm[:25]) + ')'))
            tg = [(i, names[i], sorted(per.get(i, []))) for i in range(len(names)) if set(re.findall(r'[Bn]\d+', names[i])) >= {'B3', 'B7', 'n78'}]
            if kind == 'mrdc': P('      rows with B3, B7 and n78: %s' % (tg if tg else 'none'))
            res[kind] = {'raw_elements': [[w, i, st_] for w, i, st_ in els], 'names': names, 'mode': mode, 'elements': len(els), 'status': {str(k): c for k, c in st.items()}, 'per_combination': {names[i] + '#%d' % i if i < len(names) else '#%d' % i: sorted(ss) for i, ss in per.items()}}
        if '--no-wrapper' not in sys.argv:
            try:
                if '--filter' in sys.argv:
                    # set by hand, as a capability enquiry would leave them: the list of requested bands (C+0x1ba0 count, C+0x1ba4
                    # pointer; 8 bytes per band: type 0 LTE / 1 NR, band at +2) with every band named in the tables in use, and
                    # the four band masks at the start of block P (NR-CA +0, NR-DC +0x40, MRDC-NR +0x80, LTE +0xc0) all set
                    allnames = [n for k in ('mrdc', 'nrca') for n in table_names(e, r, k, tabs, modes[k])]
                    fl = sorted(set(int(x) for nm in allnames for x in re.findall(r'B(\d+)', nm))); fn_ = sorted(set(int(x) for nm in allnames for x in re.findall(r'n(\d+)', nm)))
                    BL = 0x59000000; e.write(BL, b''.join(struct.pack('<BBHI', 0, 0, x, 0) for x in fl) + b''.join(struct.pack('<BBHI', 1, 0, x, 0) for x in fn_))
                    e.write(C + 0x1ba0, struct.pack('<H', len(fl) + len(fn_))); e.write(C + 0x1ba4, struct.pack('<I', BL)); e.write(PB, b'\xff' * 0xe0)
                    P('   requested-band list set by hand: LTE %s NR %s; the four masks of block P set to every band' % (fl, fn_))
                wl = []
                def pw(tag_):
                    def f(r_, regs): wl.append(tag_)
                    return f
                for a_, t_ in ((0xc63d35d4, 'builder 0xc63d35d4'), (0xc63d6144, 'builder 0xc63d6144'), (0xc63d67f8, 'builder 0xc63d67f8'), (0xc63cfe54, 'work-list add 0xc63cfe54')): r.stubs[a_] = ('probe', pw(t_))
                n0 = len(r.msgs)
                r._probed = None; ret, n = r.call(0xc63d6f60, [0, C], sp=SP, max_steps=900000000)
                P('wrapper 0xc63d6f60: %d instructions, work lists (count, element size) %s (what the builders write is not read here)' % (n, b.worklists(e)[1]))
                for off, kind in ((0x428, 'mrdc'), (0x44c, 'nrca')):
                    data, _, size, _, count = struct.unpack('<5I', e.mem(PB + off, 20))
                    if count and size == 16:
                        raw = e.mem(data, count * 16); idxs = [struct.unpack_from('<I', raw, i * 16)[0] & 0xffffff for i in range(count)]; nm = table_names(e, r, kind, tabs, modes[kind])
                        res.setdefault('worklist', {})[kind] = idxs; P('   work list +0x%x (%s): %d elements, combination indexes %s' % (off, kind, count, idxs)); P('      names: %s' % ', '.join(nm[i] if i < len(nm) else '#%d' % i for i in idxs))
                        P('      with B3, B7 and n78: %s' % [(i, nm[i]) for i in idxs if i < len(nm) and set(re.findall(r'[Bn]\d+', nm[i])) >= {'B3', 'B7', 'n78'}])
                P('   calls: %s' % {t: wl.count(t) for t in sorted(set(wl))}); P('   messages: %s' % sorted(set(m[0][1].strip(': ')[:100] for m in r.msgs[n0:] if m[0][1].strip(': =')))[:25])
            except RuntimeError as ex: P('wrapper 0xc63d6f60 STOPPED: ' + str(ex)[:400])
        res['enabled'] = res_en
        json.dump(res, open(S + '/out2/cap3-%s.json' % tag, 'w'))
    except RuntimeError as ex: P('STOPPED: ' + str(ex)[:900])
    finally:
        e.close(); open(S + '/out2/cap3-%s.txt' % tag, 'w').write('\n'.join(out) + '\n')
main()
