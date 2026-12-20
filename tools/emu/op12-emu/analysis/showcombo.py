import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes
card = Card(sys.argv[1]); want = [set(x.split('+')) for x in sys.argv[2:]]
def desc(b):
    d = card.bg[b]
    return '%s[bg%d dl%d ul%d nrad%d tx%d rx%d]' % (card.name(b), b, d[2] >> 3 & 0xF, d[3] & 3, d[3] >> 3 & 3, struct.unpack_from('<H', d, 6)[0], struct.unpack_from('<H', d, 8)[0])
def rowtxt(b, i):
    r = card.res[card.tech(b)][i]
    devs = lambda kind, p: sorted(card.pm.get((card.tech(b), kind, p), {'devices': []})['devices'])
    return '%d:%04x rx%s tx%s bw%d hi%x' % (i, r['h0'], r['rx'], ['%d@%s' % (p, devs('tx', p)) for p in r['tx']], r['mask'] & 31, r['mask'] >> 5)
print('hwid', card.hwid)
for t, routes in card.tables.items():
    for pairs, flags in routes:
        if {card.name(b).rstrip('U') for b, _ in pairs} in want:
            print(' ', t, ' + '.join('%s %s' % (desc(b), [rowtxt(b, i) for i in card.row_indices((b, r))]) for b, r in pairs))
