"""Card 516, EN-DC table: what separates the rows with status 2 from the rows with two different NR bands that get
status 1, from the card file alone (masks.py) and the enabled mask of the run. usage: st516.py <hwid> <E bits>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, re
_paths.setup()
import masks
hw = sys.argv[1]; E = set(int(x) for x in sys.argv[2].split(','))
M, rows, d = masks.load(hw, 'mrdc')
def st(r): A, B = set(r['A']), set(r['B']); return 2 if not (A & E) else (3 if (A & B & E) else 1)
def nrb(r): return sorted(set(re.findall(r'n\d+', r['name'])))
by = {1: [], 2: [], 3: []}
for r in rows: by[st(r)].append(r)
print('%s EN-DC: %s by the rule; enabled mask %s' % (hw, {k: len(v) for k, v in by.items()}, sorted(E)))
for s in (1, 2, 3):
    two = [r for r in by[s] if len(nrb(r)) >= 2]; print('status %d: %d rows, %d with two different NR bands' % (s, len(by[s]), len(two)))
    am = {}
    for r in two: am.setdefault((r['a'], tuple(r['A'])), []).append(r['name'])
    for (a, A), nm in sorted(am.items(), key=lambda x: -len(x[1]))[:8]: print('    first mask #%d %s: %d rows, e.g. %s; NR pairs %s' % (a, list(A), len(nm), nm[:3], sorted(set('+'.join(sorted(set(re.findall(r'n\d+', x)))) for x in nm))[:12]))
a2 = sorted(set(r['a'] for r in by[2])); a1 = sorted(set(r['a'] for r in by[1] + by[3]))
print('first-mask numbers used by status-2 rows: %s' % a2); print('   their bits (union): %s' % sorted(set(b for r in by[2] for b in r['A'])))
print('first-mask numbers used by the other rows: %d masks; shared with status 2: %s' % (len(a1), sorted(set(a1) & set(a2))))
flags = {}
for s in (1, 2, 3):
    for r in by[s]: flags.setdefault(s, {}).setdefault('%04x' % r['flags'], 0); flags[s]['%04x' % r['flags']] += 1
print('flags word (+0x18) by status: %s' % flags)
pairs = {}
for s in (1, 2):
    for r in by[s]:
        if len(nrb(r)) >= 2: pairs.setdefault('+'.join(nrb(r)), set()).add(s)
print('NR pairs that occur with both statuses: %s' % sorted(k for k, v in pairs.items() if v == {1, 2}))
print('NR pairs only with status 1: %s' % sorted(k for k, v in pairs.items() if v == {1})); print('NR pairs only with status 2: %s' % sorted(k for k, v in pairs.items() if v == {2}))
