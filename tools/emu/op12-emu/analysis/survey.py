import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json, collections
from pathlib import Path
REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
import legacy_radio_resource as rr
import rf_descriptor as rd
TABLES = ['lte_1cc','lte_2cc', 'lte_3cc', 'lte_4cc','lte_5cc','nr5g_1cc','nr5g_2cc','nr5g_3cc', 'lte_nr5g_2cc', 'lte_nr5g_3cc','lte_nr5g_4cc','lte_nr5g_5cc']
for path in sorted(Path(sys.argv[1]).glob('*.mbn')):
    try:
        card = rr.LegacyCardRoutes(path)
    except Exception as e:
        print(path.name, 'FAIL', repr(e)[:200]); continue
    bg = card.band_groups()
    def name(i):
        d = bg[i]; return ('b' if rd.tech(d) == 2 else 'n') + str(rd.band(d)) + ('U' if rd.has_ul(d) else '')
    out = {}
    hit = []
    for t in TABLES:
        try: routes = card.routes(t)
        except Exception as e: out[t] = 'x'; continue
        out[t] = len(routes)
        for pairs, flags in routes:
            n = [name(i) for i, _ in pairs]
            bands = sorted(x.rstrip('U') for x in n)
            if bands == ['b3','b7','n78']: hit.append((t, pairs, n))
    try: nres = (len(card.resources('lte')), len(card.resources('nr5g')))
    except Exception as e: nres = repr(e)[:80]
    print(path.name, 'hwid', card.hwid, 'bg', len(bg), 'res', nres, out)
    for h in hit: print('   B3+B7+n78:', h)
