"""What the three builders leave after the wrapper 0xc63d6f60 (with the hand-set request): the 200 entries of 0x28
bytes at D+0x19a00, and the objects at D+0x1b74 and D+0x1b6c, raw, plus every allocation made during the wrapper.
usage: out_probe.py <hwid> [string file]   -> out2/outprobe-<tag>.txt/.json"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json, os
import seq5
from seq5 import *
hwid = sys.argv[1]; text = open(sys.argv[2], 'rb').read() if len(sys.argv) > 2 else None
tag = hwid + ('-' + os.path.basename(sys.argv[2]) if text else ''); out = []
def P(s=''): print(s, flush=True); out.append(s)
e, r, tabs, info, modes = seq5.run(hwid, text, wrapper=False, log=P)
try:
    heap0 = r.heap; r._probed = None; ret, n = r.call(0xc63d6f60, [0, C], sp=SP, max_steps=900000000); P('wrapper: %d instructions; heap used during it: 0x%x bytes in %d allocations' % (n, r.heap - heap0, sum(1 for p in r.sizes if p >= heap0)))
    res = {'entries': {}, 'objects': {}}
    def obj(p):
        raw = e.mem(p, 0x28); cnt, = struct.unpack_from('<H', raw, 0); data, a, size, b, count = struct.unpack_from('<5I', raw, 4)
        d = {'raw': raw.hex(), 'count16': cnt, 'data': data, 'elem_size': size, 'count': count}
        if data and 0 < size <= 0x400 and 0 < count <= 4000: d['elements'] = [e.mem(data + i * size, size).hex() for i in range(count)]
        return d
    b, = struct.unpack('<I', e.mem(D + 0x19a00, 4)); used = 0
    for i in range(200):
        d = obj(b + i * 0x28)
        if any(bytes.fromhex(d['raw'])): res['entries'][i] = d; used += 1
    P('D+0x19a00 -> %08x: %d of 200 entries not empty' % (b, used))
    for i, d in list(res['entries'].items())[:400]:
        P('  entry %d: count16 %d, list (elem size %d, count %d)%s' % (i, d['count16'], d['elem_size'], d['count'], ''.join('\n      ' + x for x in d.get('elements', [])[:6])))
    for off in (0x1b74, 0x1b6c, 0x1b70, 0x1b60, 0x1b68):
        p, = struct.unpack('<I', e.mem(D + off, 4)); d = obj(p); res['objects'][hex(off)] = d
        P('D+0x%x -> %08x: count16 %d, list (elem size %d, count %d); raw %s%s' % (off, p, d['count16'], d['elem_size'], d['count'], d['raw'], ''.join('\n      ' + x for x in d.get('elements', [])[:8])))
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    for off in (0x110, 0x11c, 0x128, 0x428, 0x44c, 0x470): P('P+0x%x: %s' % (off, e.mem(PB + off, 0x24).hex()))
    json.dump(res, open(S + '/out2/outprobe-%s.json' % tag, 'w'))
finally:
    e.close(); open(S + '/out2/outprobe-%s.txt' % tag, 'w').write('\n'.join(out) + '\n')
