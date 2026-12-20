import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from paths import path_map, rr, rd
TABLES = ['lte_1cc','lte_2cc','lte_3cc','lte_4cc','lte_5cc','nr5g_1cc','nr5g_2cc','nr5g_3cc','lte_nr5g_2cc','lte_nr5g_3cc','lte_nr5g_4cc','lte_nr5g_5cc']
tot = collections.Counter()
masks = collections.Counter()
for path in sorted(Path(sys.argv[1]).glob('*.mbn')):
    card = rr.LegacyCardRoutes(path); pm = path_map(card); pm.pop('_bss', None)
    bg = card.band_groups(); res = {2: card.resources('lte'), 7: card.resources('nr5g')}
    c = collections.Counter()
    txmulti = sum(1 for (t, k, s), e in pm.items() if k == 'tx' and len(e['devices']) > 1)
    seen = set()
    for t in TABLES:
        try: routes = card.routes(t)
        except KeyError: continue
        for pairs, flags in routes:
            c['routes'] += 1
            plls, devs, txdevs = [], [], []
            for b, r in pairs:
                d = bg[b]; tech = rd.tech(d); band = rd.band(d); row = res[tech][r]
                v = struct.unpack('<8H', row['raw']); h0 = v[0]
                mydev, mypll = set(), set()
                for j in range(4):
                    p = v[1 + j]
                    digit = h0 >> (4 if j > 1 else 0) & 0xF
                    pll = h0 >> (12 if j > 1 else 8) & 0xF
                    if p == 0xFFFF:
                        continue
                    key = (b, r, j)
                    e = pm.get((tech, 'rx', p))
                    if key not in seen:
                        seen.add(key); c['rx slots'] += 1
                        if digit == 0xF: c['rx slot with path but digit F'] += 1
                        elif e is None: c['rx path not in any path_info'] += 1
                        else:
                            if band not in e['bands']: c['rx path not of this band'] += 1
                            want = 2 * (digit - 3) + (j % 2)
                            if want in e['devices']: c['rx device matches digit'] += 1
                            else: c['rx device MISMATCH'] += 1
                            if pll != 3 + (digit - 3) // 2: c['pll != 3+(d-3)//2'] += 1
                    if digit != 0xF: mydev.add(digit); mypll.add(pll)
                mytx = set()
                for j in range(2):
                    p = v[5 + j]
                    if p == 0xFFFF: continue
                    e = pm.get((tech, 'tx', p))
                    key = (b, r, 'tx', j)
                    if key not in seen:
                        seen.add(key); c['tx slots'] += 1
                        if e is None: c['tx path not in any path_info'] += 1
                        else:
                            if band not in e['bands']: c['tx path not of this band'] += 1
                            c['tx path devices=%d' % len(e['devices'])] += 1
                            masks[(tuple(sorted(e['devices'])), v[7] >> 5)] += 1
                    if e: mytx.add(tuple(sorted(e['devices'])))
                plls.append(mypll); devs.append(mydev); txdevs.append(mytx)
            n = len(pairs)
            if any(devs[i] & devs[j] for i in range(n) for j in range(i)): c['routes sharing a receiver digit'] += 1
            if any(plls[i] & plls[j] for i in range(n) for j in range(i)): c['routes sharing a PLL'] += 1
            ul = [x for x in txdevs if x]
            if len(ul) > 1:
                c['routes with 2+ uplinks'] += 1
                single = [next(iter(x)) for x in ul if len(x) == 1 and len(next(iter(x))) == 1]
                if len(single) == len(ul) and len(set(single)) < len(single): c['routes with 2 uplinks on one TX device'] += 1
    print(path.name, 'tx paths with >1 device:', txmulti, dict(c)); tot.update(c)
print('TOTAL', json.dumps(dict(tot), indent=1))
print('tx devices vs last word >> 5:', sorted(masks.items(), key=lambda x: -x[1])[:20])
