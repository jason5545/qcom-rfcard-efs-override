"""Leave-one-combination-out test of the route-building method on stock cards.

For a stock 3-component target: hide every stock route with the same set of bands, rebuild the target
from what is left (a stock 2-component anchor plus one added band), then compare with the hidden answer.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections, json, itertools
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes
TWO = {(2, 2): 'lte_2cc', (7, 7): 'nr5g_2cc', (2, 7): 'lte_nr5g_2cc'}
FIELDS = ['receivers', 'pll', 'rx_paths', 'tx_paths', 'max_rx_bw', 'last_word_high', 'dl_layers', 'ul_layers', 'tx_bw', 'rx_bw', 'bw_class']
def row_fields(card, pair):
    out = {'receivers': [], 'pll': [], 'rx_paths': [], 'tx_paths': [], 'max_rx_bw': [], 'last_word_high': []}
    for row in card.rows(pair):
        out['receivers'].append(row['h0'] & 0xFF); out['pll'].append(row['h0'] >> 8); out['rx_paths'].append(tuple(row['rx']))
        out['tx_paths'].append(tuple(row['tx'])); out['max_rx_bw'].append(row['mask'] & 31); out['last_word_high'].append(row['mask'] >> 5)
    d = card.bg[pair[0]]
    out.update(dl_layers=d[2] >> 3 & 0xF, ul_layers=d[3] & 3, tx_bw=struct.unpack_from('<H', d, 6)[0], rx_bw=struct.unpack_from('<H', d, 8)[0], bw_class=(d[10], d[11]))
    return out
def run(card, tables=('lte_nr5g_3cc',), added_positions=(1,), verbose=None):
    names = lambda pairs: tuple(card.name(b) for b, _ in pairs)
    bandset = lambda pairs: tuple(sorted((card.tech(b), card.band(b)) for b, _ in pairs))
    rows_of = lambda pairs: tuple(tuple(card.row_indices(p)) for p in pairs)
    allroutes = [(t, pairs) for t, routes in card.tables.items() for pairs, _ in routes]
    results = []
    targets = collections.OrderedDict()
    for t in tables:
        for pairs, _ in card.tables.get(t, []):
            if len(pairs) == 3: targets.setdefault((t, names(pairs)), []).append(pairs)
    for (t, tn), stock in targets.items():
        hidden = bandset(stock[0])
        rest = [(tt, pairs) for tt, pairs in allroutes if bandset(pairs) != hidden]
        # co-occurrence of (tech, row index) pairs in what is left
        together = set(); freq = collections.Counter()
        for tt, pairs in rest:
            ids = [(card.tech(b), i) for b, r in pairs for i in card.row_indices((b, r))]
            for x in ids:
                for y in ids: together.add((x, y))
            for p in pairs[1:]: freq[p] += 1
        for pos in added_positions:
            res = {'card': card.hwid, 'table': t, 'target': tn, 'added': tn[pos], 'stock_routes': len(stock)}
            anchor_names = tuple(n for i, n in enumerate(tn) if i != pos)
            techs = tuple(sorted(card.tech(stock[0][i][0]) for i in range(3) if i != pos))
            anchors = [pairs for tt, pairs in rest if tt == TWO.get(techs) and names(pairs) == anchor_names]
            cands = sorted({p for tt, pairs in rest for p in pairs[1:] if card.name(p[0]) == tn[pos]})
            if not anchors or not cands:
                res['status'] = 'cannot rebuild: ' + ('no anchor' if not anchors else 'added band never a secondary elsewhere'); results.append(res); continue
            valid = []
            for a in anchors:
                for c in cands:
                    parts = list(a); parts.insert(pos, c)
                    uses = [card.use(p) for p in parts]
                    if clashes([dict(u, rx=[], tx=[]) for u in uses]) or any(u['problems'] for u in uses): continue
                    cid = [(card.tech(c[0]), i) for i in card.row_indices(c)]
                    paired = sum(1 for p in a if any(((card.tech(p[0]), i), x) in together for i in card.row_indices(p) for x in cid))
                    nrx = sum(len(r['rx']) for r in card.rows(c))
                    valid.append(((-paired, -nrx, -freq[c], c), parts))
            if not valid:
                res['status'] = 'cannot rebuild: every candidate clashes'; results.append(res); continue
            valid.sort(key=lambda x: x[0])
            stock_rows = {rows_of(p) for p in stock}
            valid_rows = [rows_of(p) for _, p in valid]
            top = valid[0][1]
            res.update(status='rebuilt', candidates=len(cands), anchors=len(anchors), valid=len(set(valid_rows)),
                       top_matches=rows_of(top) in stock_rows, stock_in_valid=bool(stock_rows & set(valid_rows)),
                       stock_rank=min((i for i, r in enumerate(dict.fromkeys(valid_rows)) if r in stock_rows), default=None))
            # field-by-field against the closest stock route
            best = None
            for s in stock:
                diff = [(i, f) for i in range(3) for f in FIELDS if row_fields(card, top[i])[f] != row_fields(card, s[i])[f]]
                if best is None or len(diff) < len(best[0]): best = (diff, s)
            res['diff'] = best[0]; res['top'] = top; res['closest_stock'] = best[1]
            results.append(res)
            if verbose and verbose(res):
                print(json.dumps({k: (v if not isinstance(v, tuple) else list(v)) for k, v in res.items()}, default=str))
                for label, parts in (('rebuilt', top), ('stock  ', best[1])):
                    print('   ', label, ' + '.join('%s bg%d rows%s' % (card.name(p[0]), p[0], ['%d:%04x rx%s tx%s' % (i, card.res[card.tech(p[0])][i]['h0'], card.res[card.tech(p[0])][i]['rx'], card.res[card.tech(p[0])][i]['tx']) for i in card.row_indices(p)]) for p in parts))
    return results
def summarize(results):
    c = collections.Counter(); fields = collections.Counter()
    for r in results:
        c['targets'] += 1
        if r['status'] != 'rebuilt': c[r['status']] += 1; continue
        c['testable'] += 1
        c['top pick equals a stock route'] += r['top_matches']
        c['a stock route is among the clash-free rebuilds'] += r['stock_in_valid']
        if not r['diff']: c['every compared field equal'] += 1
        for f in {f for _, f in r['diff']}: fields[f] += 1
        for f in {(('anchor' if i != (1 if 'pos' not in r else r['pos']) else 'added'), f) for i, f in r['diff']}: pass
    return dict(c), dict(fields)
if __name__ == '__main__':
    card = Card(sys.argv[1])
    res = run(card, verbose=lambda r: True)
    print(summarize(res))
