import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json, itertools
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes
from method import Knowledge, build, front
card = Card(sys.argv[1])
allroutes = [pairs for t, routes in card.tables.items() for pairs, _ in routes]
know = Knowledge(card, allroutes)
target = [((2, 7), True), ((2, 3), False), ((7, 78), True)]
ranked, why = build(card, know, target)
print('fully backed builds:', why or len(ranked))
for key, fs, h0s in (ranked or [])[:12]:
    print('  ', ['%04x' % h for h in h0s], [(f[1][0], f[2][0]) for f in fs], 'existing rows', -key[1])
# audit of specific routes: every check, including old ones
def audit(label, parts):
    uses = [card.use(p) for p in parts]
    fs = [front(card, p) for p in parts]
    backing = {(i, j): know.backed(fs[i], fs[j]) for i in range(3) for j in range(i)}
    print(label, parts)
    print('   rows', [['%d:%04x rx%s tx%s' % (i, card.res[card.tech(p[0])][i]['h0'], card.res[card.tech(p[0])][i]['rx'], card.res[card.tech(p[0])][i]['tx']) for i in card.row_indices(p)] for p in parts])
    print('   receivers', [sorted(u['receivers']) for u in uses], 'plls', [sorted(u['plls']) for u in uses], 'rx devices', [sorted(u['rxdev']) for u in uses], 'tx devices', [sorted(u['txdev']) for u in uses])
    print('   path/device problems', [u['problems'] for u in uses])
    print('   clashes (receiver, PLL, device, TX device; path numbers ignored)', [c for c in clashes(uses) if c[0] != 'paths'])
    print('   shared path numbers', [c for c in clashes(uses) if c[0] == 'paths'])
    print('   pair backed by a stock route', {'%s-%s' % (card.name(parts[j][0]), card.name(parts[i][0])): v for (i, j), v in backing.items()})
audit('v1 (first try, 12-19): B7 row 4 + B3 row 39 + n78 row 12', [(4, 4), (45, 39), (104, 12)])
audit('v2 (abc4eb0): B7 row 4 + B3 row 75 + n78 row 12', [(4, 4), (31, 75), (104, 12)])
audit('v3: B7 row 4 + B3 row 39 + n78 row 32', [(4, 4), (45, 39), (104, 32)])
