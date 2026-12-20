import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, collections, struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Card, clashes, rd
card = Card(sys.argv[1]); want = sys.argv[2]
flagc = collections.Counter(); per_table = collections.Counter(); shown = 0
for t, routes in card.tables.items():
    for pairs, flags in routes:
        uses = [card.use(p) for p in pairs]
        cl = [x for x in clashes(uses) if x[0] == want]
        flagc[(bool(cl), hex(flags))] += 1
        if cl:
            per_table[t] += 1
            if shown < int(sys.argv[3]):
                shown += 1
                print(t, hex(flags), cl)
                for p in pairs:
                    d = card.bg[p[0]]; row = card.row(p)
                    print('    ', card.name(p[0]), p, 'desc', d.hex(), 'dl', d[2] >> 3 & 0xF, 'ul', d[3] & 3, 'nrad', d[3] >> 3 & 3, 'txbw', struct.unpack_from('<H', d, 6)[0], 'rxbw', struct.unpack_from('<H', d, 8)[0], '| row', row['raw'].hex(), 'rx', row['rx'], 'tx', row['tx'])
print(per_table); print(sorted(flagc.items()))
