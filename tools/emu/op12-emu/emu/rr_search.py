"""Parse a table with the vendor parser, then ask the vendor search for a combination."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json
sys.path.insert(0, os.path.dirname(__file__))
from rsp import *; from run import *
import rr_run
S = str(_paths.SCRATCH)
def request(groups):
    """groups: list of dict(pcell, band, tech, txbw, dl, ul). 0x18 bytes each."""
    out = b''
    for g in groups:
        e = bytearray(0x18)
        e[5] = g['pcell']; struct.pack_into('<H', e, 8, g['band']); e[0xa] = g['tech']
        struct.pack_into('<H', e, 0xe, g['txbw']); struct.pack_into('<H', e, 0x10, g['dl']); struct.pack_into('<H', e, 0x12, g['ul'])
        e[0x14] = g.get('c0', 0); e[0x15] = g.get('c1', 0)
        out += bytes(e)
    return out
def session(data, queries, verbose=False):
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE); results = []
    try:
        BUF = 0x10000000; e.write(BUF, data + b'\0' * 64)
        r = Runner(e, dict(rr_run.STUBS), verbose=False)
        r.stubs.update({0xc4491994: ('msg', 0), 0xc449296c: ('msg', 0)})
        ret, steps = r.call(0xc481629c, [BUF, len(data)])
        assert ret == 1, 'parse failed'
        for name, tech, groups in queries:
            REQ, OUT = 0x11000000, 0x12000000
            e.write(REQ, request(groups) + b'\0' * 64); e.write(OUT, b'\0' * 0x200)
            r.msgs.clear(); r.log.clear(); r.verbose = verbose
            try:
                ret, steps = r.call(0xc4816b0c, [0, tech, REQ, OUT, len(groups), 0])
                out = e.mem(OUT, 0x100)
                results.append((name, ret, steps, out, list(r.msgs)))
            except RuntimeError as ex:
                results.append((name, 'ERR ' + str(ex)[:1200], 0, b'', list(r.msgs)))
        return results
    finally:
        e.close()
if __name__ == '__main__':
    data = open(sys.argv[1], 'rb').read()
    B7 = dict(pcell=1, band=7, tech=2, txbw=200, dl=2, ul=1); B3 = dict(pcell=0, band=3, tech=2, txbw=0, dl=2, ul=0); N78 = dict(pcell=1, band=78, tech=7, txbw=1000, dl=4, ul=1)
    q = [('B7+B3+n78 as declared', 8, [B7, B3, N78]), ('B7+n78 (control)', 8, [B7, N78]),
         ('B7+B3(4 layers)+n78', 8, [B7, dict(B3, dl=4), N78]), ('B7+B1+n78 (not in the table)', 8, [B7, dict(B3, band=1), N78])]
    for name, ret, steps, out, msgs in session(data, q, verbose='-v' in sys.argv):
        print('==', name, '-> returned', ret, 'after', steps, 'instructions')
        for (f, text), args in msgs:
            if 'rfc' in f.lower() or 'RF_CARD' in text: print('     ', text.split('| ')[-1][:150], [hex(a) for a in args[:2]])
        if out: print('   out:', out[:0x60].hex())
