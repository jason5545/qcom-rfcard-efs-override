"""Decode the 74-byte elements the builders leave at D+0x19a00 (six bytes per band: band-1, a type byte, four more;
the last two bytes: number of bands and a byte not read) and compare runs. usage: out_cmp.py <json>..."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json
def dec(h):
    b = bytes.fromhex(h); n = b[72]; out = []
    for i in range(n):
        x = b[i * 6:i * 6 + 6]; out.append(('n' if x[1] & 0xf == 2 else 'B') + str(x[0] + 1) + '[%02x %s]' % (x[1], x[2:].hex()))
    return '+'.join(out) + ' (%02x)' % b[73]
runs = {}
for p in sys.argv[1:]:
    j = json.load(open(p)); s = []
    for i, d in j['entries'].items():
        for el in d.get('elements', []): s.append(dec(el))
    runs[p.split('outprobe-')[1][:-5]] = s; print('%s: %d buckets not empty, %d elements; D+0x1b6c %d elements, D+0x1b74 %d' % (p.split('outprobe-')[1][:-5], len(j['entries']), len(s), j['objects']['0x1b6c']['count'], j['objects']['0x1b74']['count']))
ks = list(runs)
for k in ks[1:]:
    a, b = set(runs[ks[0]]), set(runs[k]); print('in %s only: %s' % (k, sorted(b - a))); print('in %s only: %s' % (ks[0], sorted(a - b)))
print('B3/B7/n78 elements:', {k: [x for x in v if 'B3[' in x and 'B7[' in x and 'n78[' in x] for k, v in runs.items()})
print('all of %s:' % ks[0]); [print('   ' + x) for x in sorted(runs[ks[0]])]
