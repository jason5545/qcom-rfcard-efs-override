"""Compare what the vendor string parser made of each string with the card's own record of the same combination."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json, sys, struct, collections
sys.path.insert(0, str(_paths.REPO) + '/tools')
from res_endc import BG_FIELDS
S = str(_paths.SCRATCH)
L = json.load(open(sys.argv[1])); strs = open(str(_paths.REPO) + '/out/op12-rr-sim/cap_band_combo_v2').read().strip(';').split(';')
def get(bg, name):
    w, s, n = BG_FIELDS[name]; return struct.unpack_from('<I', bg, 4 * w)[0] >> s & ((1 << n) - 1)
covered = [0, 0, 0]
for w, s, n in BG_FIELDS.values(): covered[w] |= ((1 << n) - 1) << s
print('bits of the 12 bytes not named by BG_FIELDS: %08x %08x %08x' % tuple(~c & 0xffffffff for c in covered))
diffs = collections.Counter(); vals = collections.defaultdict(collections.Counter); n_bg = 0; same_bg = 0; idx = 0; rows = []
for kind, key in (('nrca', 'nrca'), ('endc', 'mrdc')):
    card = json.load(open(str(_paths.RESEARCH) + '/card513-parsed/513_0_0_rf_%s.json' % kind))
    for ci, combo in enumerate(card['combinations']):
        mine = bytes.fromhex(L[key][ci]); n = mine[0xb0]; assert n == len(combo['entries']), (kind, ci)
        craw = bytes.fromhex(combo['raw_hex'].replace(' ', ''))
        for gi, ent in enumerate(combo['entries']):
            a = bytes.fromhex(card['band_groups'][combo['group_indices'][gi]]['raw_hex'].replace(' ', '')); b = mine[gi * 12:gi * 12 + 12]; n_bg += 1
            if a == b: same_bg += 1
            for name in BG_FIELDS:
                if get(a, name) != get(b, name): diffs[name] += 1; vals[name][(get(a, name), get(b, name))] += 1
            rest = [x & ~c & 0xffffffff for x, c in zip(struct.unpack('<3I', bytes(p ^ q for p, q in zip(a, b))), covered)]
            if any(rest): diffs['unnamed bits'] += 1
        rows.append((kind, ci, strs[idx], craw[0x18:].hex(), mine[0x90:0x98].hex())); idx += 1
print('band groups compared', n_bg, 'identical', same_bg)
for k, v in diffs.most_common(): print('  %-28s differs in %3d groups; (card, file) values: %s' % (k, v, dict(vals[k])))
cf = collections.Counter(r[3] for r in rows); print('card combination record bytes 0x18.. (flags u16, count, pad, +0x1c, +0x20, +0x24):')
for k, v in cf.most_common(): print('   ', k[:4], k[4:8], k[8:16], k[16:24], k[24:32], 'x', v)
print('parsed combination +0x90..0x97:', collections.Counter(r[4] for r in rows))
last = bytes.fromhex(L['mrdc'][-1]); print('78th:', strs[-1], [last[i * 12:i * 12 + 12].hex() for i in range(last[0xb0])], last[0x90:0x98].hex())
