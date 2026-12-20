import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes
card = Card(sys.argv[1])
def desc(b):
    d = card.bg[b]
    return '%s[bg%d dl%d ul%d nrad%d r%x tx%d rx%d c%02x%02x b5=%02x]' % (card.name(b), b, d[2] >> 3 & 0xF, d[3] & 3, d[3] >> 3 & 3, d[4], struct.unpack_from('<H', d, 6)[0], struct.unpack_from('<H', d, 8)[0], d[10], d[11], d[5])
for t in sys.argv[2:]:
    print('==', t)
    for pairs, flags in card.tables[t]:
        print('  ', hex(flags), ' + '.join('%s rows%s' % (desc(b), ['%d:%04x rx%s tx%s bw%d hi%x' % (i, card.res[card.tech(b)][i]['h0'], card.res[card.tech(b)][i]['rx'], card.res[card.tech(b)][i]['tx'], card.res[card.tech(b)][i]['mask'] & 31, card.res[card.tech(b)][i]['mask'] >> 5) for i in card.row_indices((b, r))]) for b, r in pairs))
