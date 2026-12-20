"""Compare the tables the conversion built from the file with the card's own tables, combination by combination."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json, sys, struct, collections
sys.path.insert(0, str(_paths.REPO) + '/tools')
from res_endc import BG_FIELDS
T = json.load(open(sys.argv[1])); strs = open(str(_paths.REPO) + '/out/op12-rr-sim/cap_band_combo_v2').read().strip(';').split(';')
def get(bg, name):
    w, s, n = BG_FIELDS[name]; return struct.unpack_from('<I', bg, 4 * w)[0] >> s & ((1 << n) - 1)
SRS = {0: 'invalid', 1: 'none', 2: 't1r1', 3: 't1r2', 4: 't1r4', 5: 't2r2', 6: 't2r4', 7: 't1r4-t2r4', 8: 't4r4'}
diffs = collections.Counter(); vals = collections.defaultdict(collections.Counter); n_bg = same = 0; idx = 0; rec = collections.Counter(); per_band = collections.defaultdict(collections.Counter)
for kind, key in (('nrca', 'nrca'), ('endc', 'mrdc')):
    card = json.load(open(str(_paths.RESEARCH) + '/card513-parsed/513_0_0_rf_%s.json' % kind)); tab = T[key]
    for ci, combo in enumerate(card['combinations']):
        mine = bytes.fromhex(tab['combos'][ci]); craw = bytes.fromhex(combo['raw_hex'].replace(' ', ''))
        ind = struct.unpack_from('<12H', mine); assert mine[0x1a] == len(combo['entries'])
        for gi, ent in enumerate(combo['entries']):
            cb = card['band_groups'][combo['group_indices'][gi]]
            a = bytes.fromhex(cb['raw_hex'].replace(' ', '')); b = bytes.fromhex(tab['band_groups'][ind[gi]]); n_bg += 1; same += a == b
            for name in BG_FIELDS:
                if get(a, name) != get(b, name): diffs[name] += 1; vals[name][(cb['rat'], get(a, name), get(b, name))] += 1
            if cb['rat'] == 'NR': per_band[cb['band_label']][(SRS.get(get(a, 'srs_tx_switch_type')), SRS.get(get(b, 'srs_tx_switch_type')), get(a, 'ul_qam_cap_index'), get(b, 'ul_qam_cap_index'), bool(get(a, 'ul_bw_class')))] += 1
        rec[(craw[0x18:0x1a].hex(), mine[0x18:0x1a].hex(), 'card +0x1c/+0x20/+0x24 %s, file %s' % ('nonzero' if any(craw[0x1c:]) else 'zero', mine[0x1c:0x24].hex()))] += 1; idx += 1
print('band groups compared', n_bg, 'identical', same)
for k, v in diffs.most_common(): print('  %-26s %3d  (rat, card, file): %s' % (k, v, dict(vals[k])))
print('combination record: flags card -> file, and the words after it'); [print('   ', k, 'x', v) for k, v in rec.most_common()]
print('NR band groups: (card SRS switch, file SRS switch, card UL QAM index, file UL QAM index, has UL) x count')
for band in sorted(per_band, key=lambda s: int(s[1:])): print('   %-5s %s' % (band, dict(per_band[band])))
m = T['mrdc']; last = bytes.fromhex(m['combos'][-1]); ind = struct.unpack_from('<12H', last)
print('78th', strs[-1], [m['band_groups'][ind[i]] for i in range(last[0x1a])], last[0x18:].hex())
