import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib, importlib.util, json, sys
from pathlib import Path
REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from efs_rw import stat, sync, unlink, write_file
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
k = load('kimi', str(_paths.EMU / 'op12-nr-efs-sim/simulate.py')); nv = k.nv
PARSED = Path(str(_paths.RESEARCH) + '/card513-parsed'); OUT = REPO / 'out' / 'op12-rr-sim'
LETTER = ' ABCDEFGHIJKLMNOPQ'
def trim(p):
    p = list(p)
    while p and p[-1] == 0: p.pop()
    return p
def part(pattern, widths, nr):
    pattern = trim(pattern)
    if not nr: return ','.join(map(str, pattern))
    assert len(pattern) == len(widths), (pattern, widths)
    return ','.join('%d:%d' % pair for pair in zip(pattern, widths))
def text(groups):
    parts = []
    for g in groups:
        nr = g['rat'] != 'LTE'
        s = ('n' if nr else 'b') + str(g['band'])
        s += LETTER[g['dl_bw_class_code']] + '[' + part(g['dl_antenna_pattern'], g['dl_bandwidth_parts_mhz'], nr) + ']'
        if g['ul_bw_class_code']: s += LETTER[g['ul_bw_class_code']] + '[' + part(g['ul_antenna_pattern'], g['ul_bandwidth_parts_mhz'], nr) + ']'
        parts.append(s)
    return '-'.join(parts) + ';'
import re
STOCK = re.compile(r'(b\d+[A-E]\[\d(,\d)*\](A\[\d\])?|n\d+[A-Q]\[\d+:\d+(,\d+:\d+)*\]([A-Q]\[\d+:\d+(,\d+:\d+)*\])?)')
def stock_shape(t): return all(STOCK.fullmatch(tok) for tok in t.rstrip(';').split('-'))
lines, counts = [], {}
for kind in ('nrca', 'endc'):
    data = json.loads((PARSED / f'513_0_0_rf_{kind}.json').read_text())
    bg = data['band_groups']; n = 0
    for combo in data['combinations']:
        groups = combo['entries']
        t = text(groups); assert k.rf_match(re.sub(r':\d+', '', t), groups) and stock_shape(t), t
        lines.append(t); n += 1
    counts[kind] = n
candidate = 'b7A[2]A[1]-b3A[4]-n78A[4:100]A[1:100];'
assert stock_shape(candidate)
assert candidate not in lines
content = ''.join(lines + [candidate]).encode()
remote = k.REMOTE_COMBO
(OUT / 'cap_band_combo_v2').write_bytes(content)
original = nv.load_real_efs(); assert remote not in original
modem = nv.MockWithUnlink(original); write_file(modem, remote, content)
assert modem.read_file(remote) == content and sync(modem, use_adb=False)
assert all(modem.files[p] == d for p, d in original.items())
unlink(modem, remote); assert sync(modem, use_adb=False); err, _, _ = stat(modem, remote); assert err == 2
print(json.dumps({'remote': remote, 'card_strings': counts, 'distinct': len(set(lines)), 'candidate': candidate, 'bytes': len(content),
                  'limit': 30000, 'sha256': hashlib.sha256(content).hexdigest(), 'write_chunks': modem.operations.count(nv.mock.EFS2_DIAG_WRITE)}))
print(lines[0], lines[20], lines[40], lines[-1])
