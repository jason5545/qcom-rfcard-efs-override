import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib, importlib.util, json, re, sys
from pathlib import Path
REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
import legacy_radio_resource as rr
from efs_rw import stat, sync, unlink, write_file
spec = importlib.util.spec_from_file_location('nv_sim', str(_paths.EMU / 'op12-research/simulate_nv28874.py'))
nv = importlib.util.module_from_spec(spec); spec.loader.exec_module(nv)
CARD = Path(sys.argv[1]); OUT = REPO / 'out' / 'op12-rr-sim'
card = rr.LegacyCardRoutes(CARD); bg = card.band_groups()
def combo(parts):
    for p in parts: assert len(card.row_indices(p)) == 1
    return {'band_groups': [rr.group_from_descriptor(bg[b], n) for n, (b, r) in enumerate(parts)],
            'radios': [rr.radio_from_row(card.resources('lte' if bg[b][2] & 7 == 2 else 'nr5g')[r]) for b, r in parts]}
control, candidate = [(4, 4), (104, 12)], [(4, 4), (45, 39), (104, 32)]
old = {'first try': [(4, 4), (45, 39), (104, 12)], 'abc4eb0': [(4, 4), (31, 75), (104, 12)]}
for parts in (control, candidate): assert not card.problems(parts) and not card.unbacked_pairs(parts), parts
assert any('receiver' in t for t in card.problems(old['first try'])) and any('PLL' in t for t in card.problems(old['first try']))
assert not card.problems(old['abc4eb0']) and card.unbacked_pairs(old['abc4eb0']) == [(0, 1)]
assert any('DL layers' in t for t in card.problems([(4, 4), (31, 39), (104, 32)]))      # a 4-layer band group on a 2RX row
stock = {tuple(pairs) for t in ('lte_nr5g_2cc', 'lte_nr5g_3cc') for pairs, _ in card.routes(t)}
assert tuple(control) in stock and tuple(candidate) not in stock
table = {'hwid': card.hwid, 'techs': [{'tech': 8, 'combos': [combo(control), combo(candidate)]}]}
table_bytes = rr.build(table); assert rr.parse(table_bytes, 513) == table
base = (OUT / 'cap_band_combo_v2.control-77').read_bytes()
lines = base.decode().split(';')[:-1]; assert len(lines) == 77 and len(set(lines)) == 77
new = 'b3A[2]-b7A[2]A[1]-n78A[4:100]A[1:100]'      # LTE bands ascending, as in every stock string; the route keeps PCell first
lte = lambda l: [int(m.group(1)) for m in re.finditer(r'(?:^|-)b(\d+)', l)]
assert all(lte(l) == sorted(lte(l)) for l in lines + [new])
STOCK = re.compile(r'(b\d+[A-E]\[\d(,\d)*\](A\[\d\])?|n\d+[A-Q]\[\d+:\d+(,\d+:\d+)*\]([A-Q]\[\d+:\d+(,\d+:\d+)*\])?)')
assert all(STOCK.fullmatch(tok) for tok in new.split('-')) and new not in lines
assert 'b7A[2]A[1]-n78A[4:100]A[1:100]' in lines            # the stock string the control route answers to
cap = base + (new + ';').encode()
assert cap[:len(base)] == base and cap.decode().split(';')[:77] == lines and cap.count(b';') == 78
# declared layers against the route: what is declared must not exceed what the route's band groups have
g = table['techs'][0]['combos'][1]['band_groups']
assert (g[0]['dl_layers'], g[0]['ul_layers'], g[1]['dl_layers'], g[1]['ul_layers'], g[2]['dl_layers'], g[2]['ul_layers']) == (2, 1, 2, 0, 4, 1)
assert g[2]['rx_bw_khz'] == 100000 and g[2]['tx_bw_khz'] == 100000
files = {'/rfc/radio_resources_selection_table_hw0513_fs0000': table_bytes, '/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2': cap}
original = nv.load_real_efs(); report = {'card': CARD.name, 'card_sha256': hashlib.sha256(CARD.read_bytes()).hexdigest(), 'real_efs_files_loaded': len(original), 'files': {}}
modem = nv.MockWithUnlink(original)
for remote, data in files.items():
    assert remote not in original
    write_file(modem, remote, data); assert modem.read_file(remote) == data
assert sync(modem, use_adb=False)
rebooted = nv.MockWithUnlink(modem.persisted)
for remote, data in files.items(): assert rebooted.read_file(remote) == data
assert all(modem.files[p] == d for p, d in original.items())
for remote, data in files.items():
    unlink(modem, remote); err, _, _ = stat(modem, remote); assert err == 2
    (OUT / remote.rsplit('/', 1)[-1]).write_bytes(data)
    report['files'][remote] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
assert sync(modem, use_adb=False)
report.update(control={'name': 'DC_7A_n78A', 'route': control}, candidate={'name': 'DC_7A-3A_n78A', 'route': candidate, 'string': new + ';', 'rejected_routes': old},
              strings={'baseline': 77, 'total': 78, 'baseline_sha256': hashlib.sha256(base).hexdigest(), 'first_77_unchanged': True})
(OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report['files'], indent=1)); print('baseline', len(base), report['strings']['baseline_sha256'])
