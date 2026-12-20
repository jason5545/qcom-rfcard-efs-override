import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib, importlib.util, json, sys
from pathlib import Path
REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
import legacy_radio_resource as rr
import rf_descriptor as rd
from efs_rw import stat, sync, unlink, write_file
spec = importlib.util.spec_from_file_location('nv_sim', str(_paths.EMU / 'op12-research/simulate_nv28874.py'))
nv = importlib.util.module_from_spec(spec); spec.loader.exec_module(nv)

CARD = Path(sys.argv[1]); OUT = REPO / 'out' / 'op12-rr-sim'; OUT.mkdir(parents=True, exist_ok=True)
card = rr.LegacyCardRoutes(CARD)
bg = card.band_groups()
res = {2: card.resources('lte'), 7: card.resources('nr5g')}
def name(i):
    d = bg[i]; return ('b' if rd.tech(d) == 2 else 'n') + str(rd.band(d)) + ('U' if rd.has_ul(d) else '')
def row_of(pair): return res[rd.tech(bg[pair[0]])][pair[1]]
TABLES = ['lte_2cc', 'lte_3cc', 'nr5g_2cc', 'lte_nr5g_2cc', 'lte_nr5g_3cc']
stock = {t: card.routes(t) for t in TABLES}

# 1. every stock route converts, and what the modem would keep equals the card's own bytes
checked = clash = multi = 0
for t, routes in stock.items():
    for pairs, flags in routes:
        rows = [row_of(p) for p in pairs]
        try:
            groups = [rr.group_from_descriptor(bg[p[0]], n) for n, p in enumerate(pairs)]
        except rr.FormatError:
            multi += 1; continue
        for n, (p, g) in enumerate(zip(pairs, groups)):
            m, d = rr.memory_band_group(g), bg[p[0]]
            assert m[:4] == d[:4] and m[6:10] == d[6:10], (t, pairs, m.hex(), d.hex())
        [rr.radio_from_row(r) for r in rows]
        checked += 1
        if rr.shared_receivers(rows): clash += 1
print(json.dumps({'stock_routes_checked': checked, 'with_multi_radio_group_skipped': multi, 'stock_routes_sharing_a_receiver': clash}))

# 2. the candidate
def find(table, wanted): return [pairs for pairs, _ in stock[table] if [name(i) for i, _ in pairs] == wanted]
control = find('lte_nr5g_2cc', ['b7U', 'n78U'])[0]
assert not find('lte_nr5g_3cc', ['b7U', 'b3', 'n78U'])
b3_rows = sorted({p for routes in stock.values() for pairs, _ in routes for p in pairs[1:] if name(p[0]) == 'b3'})
options = []
for p in b3_rows:
    parts = [control[0], p, control[1]]; rows = [row_of(x) for x in parts]
    paths = [set(r['rx']) | set(r['tx']) for r in rows]
    options.append({'b3': p, 'h0': '%04x' % rows[1]['h0'], 'rx': rows[1]['rx'], 'shared_receivers': rr.shared_receivers(rows),
                    'shared_paths': sorted((paths[0] & paths[1]) | (paths[1] & paths[2]) | (paths[0] & paths[2]))})
for o in options: print('  option', o)
first_try = [o for o in options if o['b3'] == find('lte_2cc', ['b7U', 'b3'])[0][1]][0]
good = [o for o in options if not o['shared_receivers'] and not o['shared_paths']]
assert good, 'no B3 row is free of both clashes'
def same_row(p, q): return p[1] == q[1] and rd.tech(bg[p[0]]) == rd.tech(bg[q[0]])
with_n78 = {p for routes in stock.values() for pairs, _ in routes if any(same_row(x, control[1]) for x in pairs) for p in pairs}
paired = [o for o in good if o['b3'] in with_n78]
print('free of clashes:', [o['b3'] for o in good], '| also paired with the n78 row in a stock route:', [o['b3'] for o in paired])
choice = paired[0]
parts = [control[0], choice['b3'], control[1]]
def combo(parts):
    return {'band_groups': [rr.group_from_descriptor(bg[p[0]], n) for n, p in enumerate(parts)],
            'radios': [rr.radio_from_row(row_of(p)) for p in parts]}
table = {'hwid': card.hwid, 'techs': [{'tech': 8, 'combos': [combo(control), combo(parts)]}]}
data = rr.build(table); assert rr.parse(data, 513) == table
remote = '/rfc/radio_resources_selection_table_hw%04d_fs%04d' % (card.hwid, 0)
(OUT / remote.rsplit('/', 1)[-1]).write_bytes(data)
original = nv.load_real_efs(); assert remote not in original
modem = nv.MockWithUnlink(original)
write_file(modem, remote, data); assert modem.read_file(remote) == data; assert sync(modem, use_adb=False)
rebooted = nv.MockWithUnlink(modem.persisted); assert rebooted.read_file(remote) == data
assert all(modem.files[p] == d for p, d in original.items())
unlink(modem, remote); assert sync(modem, use_adb=False); err, _, _ = stat(modem, remote); assert err == 2
b3 = bg[choice['b3'][0]]
report = {'remote': remote, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
          'card': CARD.name, 'card_sha256': hashlib.sha256(CARD.read_bytes()).hexdigest(),
          'stock_routes_checked': checked, 'stock_routes_sharing_a_receiver': clash,
          'control': {'name': 'DC_7A_n78A', 'route': control},
          'candidate': {'name': 'DC_7A-3A_n78A', 'route': parts, 'b3_rx_layers': rd.rx_layers(b3), 'b3_options': options,
                        'rejected_first_try': first_try},
          'real_efs_files_loaded': len(original), 'write_chunks': modem.operations.count(nv.mock.EFS2_DIAG_WRITE), 'rollback_stat_errno': err}
(OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2))
print(json.dumps({k: report[k] for k in ('remote', 'bytes', 'sha256', 'write_chunks', 'rollback_stat_errno')}))
print('chosen', [(name(p[0]), p[1], '%04x' % row_of(p)['h0'], row_of(p)['rx'], row_of(p)['tx'], row_of(p)['mask'] & 31) for p in parts], 'b3 rx layers', rd.rx_layers(b3))
