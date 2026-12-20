"""Route building with stock backing for every pair of bands, and its leave-one-out test.

A component's front end is (rx signal paths, tx signal paths). A pair of front ends is "backed" when some stock
route has both bands at once, each using at least those rx paths and exactly those tx paths.
Receivers are then assigned so that every path sits on a device its path_info lists and no two bands share a PLL.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections, json, itertools
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card
PAIRS4 = [(3, 4), (4, 3), (5, 6), (6, 5), (7, 8), (8, 7)]
def front(card, pair):
    rows = card.rows(pair)
    return (card.tech(pair[0]), card.band(pair[0])), tuple(tuple(r['rx']) for r in rows), tuple(tuple(r['tx']) for r in rows)
class Knowledge:
    def __init__(self, card, routes):
        self.card = card; self.routes = []
        self.fronts = collections.defaultdict(collections.Counter)   # (key, has_tx) -> Counter of (rx, tx)
        self.rowset = set(); self.by_key = collections.defaultdict(list)
        for pairs in routes:
            fs = [front(card, p) for p in pairs]
            self.routes.append(fs)
            for k in {f[0] for f in fs}: self.by_key[k].append(fs)
            for (key, rx, tx), p in zip(fs, pairs):
                self.fronts[(key, any(tx))][(rx, tx)] += 1
                for i in card.row_indices(p):
                    r = card.res[card.tech(p[0])][i]; self.rowset.add((card.tech(p[0]), r['h0'], tuple(r['rx']), tuple(r['tx'])))
        self._cache = {}
    def backed(self, a, b):
        """a, b = (key, rx, tx). Is there a route with both, each using at least these rx paths and the same tx paths?"""
        k = (a, b)
        if k not in self._cache:
            flat = lambda x: set(itertools.chain.from_iterable(x))
            ok = False
            for fs in (self.by_key[a[0]] if len(self.by_key[a[0]]) <= len(self.by_key[b[0]]) else self.by_key[b[0]]):
                ia = [f for f in fs if f[0] == a[0] and flat(f[1]) >= flat(a[1]) and flat(f[2]) == flat(a[2])]
                ib = [f for f in fs if f[0] == b[0] and flat(f[1]) >= flat(b[1]) and flat(f[2]) == flat(b[2])]
                if ia and ib and (a[0] != b[0] or any(x is not y for x in ia for y in ib)): ok = True; break
            self._cache[k] = ok
        return self._cache[k]
def assignments(card, comps):
    """comps: list of (key, rx, tx) with one radio each. Yield tuples of h0 words, valid by path_info, PLLs distinct."""
    options = []
    for key, rx, tx in comps:
        rx = rx[0]; opts = []
        def fits(digit, j):
            e = card.pm.get((key[0], 'rx', rx[j])); return e is not None and 2 * (digit - 3) + j % 2 in e['devices']
        if len(rx) > 2:
            for lo, hi in PAIRS4:
                if all(fits(lo if j < 2 else hi, j) for j in range(len(rx))):
                    pll = 3 + (lo - 3) // 2; opts.append((pll << 12 | pll << 8 | hi << 4 | lo, {pll}))
        else:
            for d in range(3, 9):
                if all(fits(d, j) for j in range(len(rx))):
                    pll = 3 + (d - 3) // 2; opts.append((0xF000 | pll << 8 | 0xF0 | d, {pll}))
        options.append(opts)
    for combo in itertools.product(*options):
        plls = [p for _, p in combo]
        if all(not (plls[i] & plls[j]) or comps[i][0] == comps[j][0] for i in range(len(combo)) for j in range(i)):
            yield tuple(h for h, _ in combo)
def build(card, know, target):
    """target: list of (key, has_tx). Returns ranked list of (fronts, h0s, info)."""
    cands = [list(know.fronts.get(t, {})) for t in target]
    if not all(cands): return None, 'a band was never seen in this role'
    out = []
    for combo in itertools.product(*cands):
        fs = [(target[i][0], combo[i][0], combo[i][1]) for i in range(len(target))]
        if any(len(f[1]) != 1 for f in fs): continue          # one radio per band here
        if not all(know.backed(fs[i], fs[j]) for i in range(len(fs)) for j in range(i)): continue
        txdev = [set().union(*[card.pm[(f[0][0], 'tx', p)]['devices'] for p in f[2][0]]) if f[2][0] else set() for f in fs]
        if any(txdev[i] & txdev[j] and fs[i][0] != fs[j][0] for i in range(len(fs)) for j in range(i)): continue
        for h0s in assignments(card, fs):
            existing = sum((f[0][0], h, f[1][0], f[2][0]) in know.rowset for f, h in zip(fs, h0s))
            layers = sum(len(f[1][0]) for f in fs)
            used = sum(know.fronts[target[i]][combo[i]] for i in range(len(fs)))
            out.append(((-layers, -existing, -used, h0s), fs, h0s))
    if not out: return None, 'no fully backed combination'
    out.sort(key=lambda x: x[0])
    return out, None
def blind(card, tables=('lte_nr5g_3cc',), cap=None):
    allroutes = [pairs for t, routes in card.tables.items() for pairs, _ in routes]
    bandset = lambda pairs: tuple(sorted((card.tech(b), card.band(b)) for b, _ in pairs))
    targets = collections.OrderedDict()
    for t in tables:
        for pairs, _ in card.tables.get(t, []):
            if any(card.nrad(b) != 1 for b, _ in pairs): continue
            fs = [front(card, p) for p in pairs]
            sig = tuple((f[0], any(itertools.chain.from_iterable(f[2]))) for f in fs)
            targets.setdefault((t, sig), []).append(pairs)
    res = []
    items = list(targets.items())
    if cap and len(items) > cap: items = items[::max(1, len(items) // cap)][:cap]
    for (t, sig), stock in items:
        know = Knowledge(card, [p for p in allroutes if bandset(p) != bandset(stock[0])])
        ranked, why = build(card, know, list(sig))
        r = {'card': card.hwid, 'table': t, 'target': '+'.join(('b' if k[0] == 2 else 'n') + str(k[1]) + ('U' if u else '') for k, u in sig)}
        if ranked is None: r['status'] = why; res.append(r); continue
        stock_fronts = {tuple((f[1], f[2]) for f in map(lambda p: front(card, p), s)) for s in stock}
        stock_full = {tuple((f[1], f[2], card.row(p)['h0']) for f, p in zip(map(lambda p: front(card, p), s), s)) for s in stock}
        mine_fronts = [tuple((f[1], f[2]) for f in fs) for _, fs, _ in ranked]
        mine_full = [tuple((f[1], f[2], h) for f, h in zip(fs, h0s)) for _, fs, h0s in ranked]
        r.update(status='rebuilt', n=len(ranked), top_front=mine_fronts[0] in stock_fronts, top_full=mine_full[0] in stock_full,
                 any_front=bool(stock_fronts & set(mine_fronts)), any_full=bool(stock_full & set(mine_full)),
                 stock_all_in=stock_full <= set(mine_full), top=(ranked[0][1], ['%04x' % h for h in ranked[0][2]]), stock=sorted(stock_full)[0])
        res.append(r)
    return res
if __name__ == '__main__':
    tot = collections.Counter()
    tables = tuple(sys.argv[2].split(',')) if len(sys.argv) > 2 else ('lte_nr5g_3cc',)
    paths = sorted(Path(sys.argv[1]).glob('*.mbn')) if Path(sys.argv[1]).is_dir() else [Path(sys.argv[1])]
    for path in paths:
        card = Card(path); res = blind(card, tables, cap=int(sys.argv[3]) if len(sys.argv) > 3 else None); c = collections.Counter()
        for r in res:
            c['targets'] += 1
            if r['status'] != 'rebuilt': c['untestable: ' + r['status']] += 1; continue
            c['testable'] += 1
            for k in ('top_front', 'top_full', 'any_front', 'any_full', 'stock_all_in'): c[k] += r[k]
            if len(paths) == 1: print(json.dumps(r, default=str))
        print(path.name, dict(c), flush=True); tot.update(c)
    print('TOTAL', dict(tot))
