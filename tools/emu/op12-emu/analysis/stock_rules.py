import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, collections, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes
tot = collections.Counter(); examples = collections.defaultdict(list)
for path in sorted(Path(sys.argv[1]).glob('*.mbn')):
    card = Card(path); c = collections.Counter()
    for t, routes in card.tables.items():
        for pairs, flags in routes:
            c['routes'] += 1
            uses = [card.use(p) for p in pairs]
            kinds = {k for k, *_ in clashes(uses)}
            for k in kinds:
                c['different bands share ' + k] += 1
                if len(examples[k]) < 6: examples[k].append((path.name, t, [card.name(b) for b, _ in pairs], pairs, [['%04x' % r['h0'] for r in card.rows(p)] for p in pairs], [x for x in clashes(uses) if x[0] == k]))
            probs = {p.split(' ')[0] + ' ' + ' '.join(p.split(' ')[3:5]) for u in uses for p in u['problems']}
            for p in {q for u in uses for q in u['problems']}:
                kind = 'path of another band' if 'belongs' in p else 'device mismatch' if 'is on device' in p else p
                c['routes with ' + kind] += 1
                if kind != 'path of another band' and len(examples[kind]) < 6: examples[kind].append((path.name, t, [card.name(b) for b, _ in pairs], pairs, p))
                if kind == 'path of another band' and len(examples[kind]) < 6 and path.name.startswith('513'): examples[kind].append((path.name, t, [card.name(b) for b, _ in pairs], pairs, p))
    print(path.name, dict(c)); tot.update(c)
print('TOTAL', json.dumps(dict(tot), indent=1))
for k, v in examples.items():
    print('==', k)
    for e in v: print('   ', e)
