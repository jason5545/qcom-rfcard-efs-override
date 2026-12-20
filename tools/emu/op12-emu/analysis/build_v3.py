import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, hashlib, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, rr
card = Card(sys.argv[1]); out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
def combo(parts):
    return {'band_groups': [rr.group_from_descriptor(card.bg[b], n) for n, (b, r) in enumerate(parts)],
            'radios': [rr.radio_from_row(card.row(p)) for p in parts]}
control = [(4, 4), (104, 12)]; cand = [(4, 4), (45, 39), (104, 32)]
table = {'hwid': card.hwid, 'techs': [{'tech': 8, 'combos': [combo(control), combo(cand)]}]}
data = rr.build(table); assert rr.parse(data, 513) == table
(out / 'radio_resources_selection_table_hw0513_fs0000').write_bytes(data)
print(len(data), hashlib.sha256(data).hexdigest())
model = [(rr.memory_band_group(g).hex(), ) for c in table['techs'][0]['combos'] for g in c['band_groups']]
radios = [rr.memory_radio(r).hex() for c in table['techs'][0]['combos'] for r in c['radios']]
json.dump({'band_groups': [m[0] for m in model], 'radios': radios}, open(out / 'model.json', 'w'), indent=1)
print(json.dumps(table['techs'][0]['combos'][1], default=str)[:900])
