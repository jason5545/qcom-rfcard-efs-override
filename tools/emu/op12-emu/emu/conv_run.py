"""After the parse: the conversion 0xc63dcc74 for MRDC and NR-CA, called as the capability builder calls it (0xc5e85bb8, 0xc5e85be0),
on a context whose containers are empty (zero-filled). Prints the tables it builds."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cap_tables as ct
C, D = 0x60000000, 0x61000000
CONT = {'mrdc': 0x62000000, 'nrca': 0x63000000, 'nrdc': 0x64000000, 'x': 0x65000000}
CALLS = {'mrdc': (2, 0x198e8, 0x1a33c, 0x7e5), 'nrca': (3, 0x198ec, 0x24a8, 0x7e0)}
def convert(e, r, kind, list_addr):
    typ, slot, off5, mode = CALLS[kind]
    e.write(C, struct.pack('<I', D)); e.write(C + 0x1338, struct.pack('<3I', CONT['nrca'], CONT['nrdc'], CONT['mrdc']))
    e.write(D + 0x1338, struct.pack('<I', CONT['x']))
    e.write(C + 0x1348, struct.pack('<I', CONT['x'] + 0x800000)); e.write(CONT['x'] + 0x800000, struct.pack('<H', 0x200))      # per-band slot table: every band in slot 0
    r.stubs.update({0xc63d9130: ('per-band bookkeeping (LTE)', 0), 0xc63d9370: ('per-band bookkeeping (NR)', 0), 0xc623b9f4: ('fatal', 0)})
    e.write(ct.SP, struct.pack('<4I', CONT[kind] + mode, 0, 0, 0)); n0 = len(r.msgs)
    ret, steps = r.call(0xc63dcc74, [0, C, list_addr, C + slot, typ, CONT[kind] + off5], sp=ct.SP, max_steps=30000000)
    tab, = struct.unpack('<I', e.mem(C + slot, 4)); n, combos, bgs = struct.unpack('<3I', e.mem(tab, 12))
    nbg, = struct.unpack('<I', e.mem(CONT[kind] + off5 + 0x1338 + 0x984, 4))
    return dict(steps=steps, mode_byte=e.mem(CONT[kind] + mode, 1)[0], combos=[e.mem(combos + i * 40, 40).hex() for i in range(n)],
                band_groups=[e.mem(bgs + i * 12, 12).hex() for i in range(nbg)], msgs=[(t, a[:3]) for (f, t), a in r.msgs[n0:]])
if __name__ == '__main__':
    text = open(sys.argv[1], 'rb').read()
    e, r = ct.start(verbose='-v' in sys.argv)
    try:
        ct.parse(e, r, text); out = {}
        for kind in ('mrdc', 'nrca'):
            try: out[kind] = convert(e, r, kind, ct.LISTS[kind]); print(kind, 'steps', out[kind]['steps'], 'mode byte', out[kind]['mode_byte'], 'combos', len(out[kind]['combos']), 'band groups', len(out[kind]['band_groups']))
            except RuntimeError as ex: print(kind, 'STOPPED', str(ex)[:900])
        json.dump(out, open(sys.argv[2], 'w'))
    finally: e.close()
