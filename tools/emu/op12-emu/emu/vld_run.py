"""What the modem finds when the network configures a combination, with cap_band_combo_v2 in place.
Card 513's RF tables are indexed by the vendor's own index builder, the string file is parsed and converted by the vendor
code, and then the lookup that the validation of a configured combination starts with (0xc63c1780, called by
0xc63bfff4 «RRCCAP_BC_VLD» and 0xc63c34ec) is run for every EN-DC combination of the file.
usage: vld_run.py <cap_band_combo_v2 file> <out.json>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, time, json
from vld_ctx import *
LIST = 0x55000000
def build_index0(e, r, kind):
    t = rf_table(e, kind); n, = struct.unpack('<I', e.mem(t, 4)); total = 0
    fn = {'mrdc': 0xc63d8b6c, 'nrca': 0xc63d9634, 'nrdc': 0xc63d9aa8}[kind]
    for i in range(n):
        expand(e, r, kind, i); ret, steps = r.call(fn, [t, C, EXP, i], sp=SP, max_steps=2000000); total += steps
    c = CONT[kind]; e.write(c + INDEX0[kind], b'\x01\x01')          # as 0xc63b1a8c / 0xc63b1aa0 do after the walk
    return n, total
def parse(e, r, text):
    e.write(STR, text + b'\0' * 16); e.write(D + 0x1a430, struct.pack('<II', len(text), STR))
    e.write(SP, struct.pack('<4I', LISTS['nrdc'], 0, 0, 0)); n0 = len(r.msgs)
    ret, steps = r.call(0xc63e35a8, [0, SCR, LISTS['nrdc'], SCR + 0x200, LISTS['mrdc'], LISTS['nrca']], sp=SP, max_steps=30000000)
    out = {}
    for name, p in LISTS.items():
        n, ptr = struct.unpack('<H2xI', e.mem(p, 8)); out[name] = [e.mem(ptr + i * 0xb8, 0xb8) for i in range(n)] if ptr else []
    return steps, [t for (f, t), a in r.msgs[n0:] if 'valid combo' in t], out
def convert(e, r, kind):
    c = CONT[kind]; e.write(SP, struct.pack('<4I', c + MODE[kind], 0, 0, 0))
    ret, steps = r.call(0xc63dcc74, [0, C, LISTS[kind], D + EFSTAB[kind], TYPE[kind], c + INDEX1[kind]], sp=SP, max_steps=30000000)
    tab, = struct.unpack('<I', e.mem(D + EFSTAB[kind], 4)); n = struct.unpack('<I', e.mem(tab, 4))[0] if tab else 0
    return steps, e.mem(c + MODE[kind], 1)[0], n
def lookup(e, r, kind, combo):
    """0xc63c1780 as 0xc63c34ec calls it: the list is set up with 0xc63facdc, the RF table is the one the validation passes."""
    e.write(LIST, b'\0' * 0x40); ok, _ = r.call(0xc63facdc, [LIST, 0x64, 4, 0, 4], sp=SP); assert ok == 1
    e.write(SCR + 0x1000, combo); n0 = len(r.msgs)
    ret, steps = r.call(0xc63c1780, [C, SCR + 0x1000, rf_table(e, kind), TYPE[kind], LIST], sp=SP, max_steps=5000000)
    data, _, size, _, count = struct.unpack('<5I', e.mem(LIST, 20))
    return [struct.unpack('<I', e.mem(data + i * size, 4))[0] for i in range(count)], steps
def name(bg12):
    w0, = struct.unpack_from('<I', bg12); t = w0 & 3; return ('B' if t == 1 else 'n') + str((w0 >> 2 & 0x1ff)) + chr(64 + (w0 >> 11 & 31)) if t else ''
def combo_name(c): return '+'.join(name(c[i * 12:i * 12 + 12]) for i in range(c[0xb0]))
if __name__ == '__main__':
    card, tabs = card513(); text = open(sys.argv[1], 'rb').read()
    e, r, steps = start(card, tabs, verbose='-v' in sys.argv); res = {'file': sys.argv[1]}
    try:
        t0 = time.time(); n, steps = build_index0(e, r, 'mrdc'); print('index[0] of MRDC from the card: %d combinations, %d instructions' % (n, steps))
        steps, msgs, lists = parse(e, r, text); print('parser: %d instructions, %s, lists %s' % (steps, msgs, {k: len(v) for k, v in lists.items()}))
        stock = [c['combination_source_order_with_classes'] for c in tabs['mrdc']['combinations']]
        def run(tag):
            out = []
            for i, c in enumerate(lists['mrdc']):
                try: found, st = lookup(e, r, 'mrdc', c)
                except RuntimeError as ex: found, st = 'STOPPED ' + str(ex)[:600], 0
                out.append((i, combo_name(c), found, st))
            ok = sum(1 for i, nm, f, st in out if isinstance(f, list) and f); print('%s: %d of %d combinations of the file have an RF combination' % (tag, ok, len(out)))
            for i, nm, f, st in out:
                if not (isinstance(f, list) and f) or i >= len(out) - 2 or i < 2: print('   #%d %s -> %s (%d instructions)' % (i, nm, [(x, stock[x]) for x in f] if isinstance(f, list) else f, st))
            return out
        res['before conversion'] = run('mode 0 (card)')
        for kind in ('mrdc', 'nrca'):
            try: steps, mode, n = convert(e, r, kind); print('conversion %s: %d instructions, mode byte %d, table of %d' % (kind, steps, mode, n))
            except RuntimeError as ex: print('conversion', kind, 'STOPPED', str(ex)[:900])
        res['after conversion'] = run('mode 1 (cap_band_combo_v2)')
        print('EFS items asked for:', sorted(set(map(str, EFS_READS)))); print('%.0f s' % (time.time() - t0))
        json.dump(res, open(sys.argv[2], 'w'))
    finally: e.close()
