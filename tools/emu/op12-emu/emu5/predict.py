"""Status of every combination predicted from the card file alone with the rule read in 0xc63df0ec, compared with what
the emulator run stored. Rule: A = mask named at +0x1c, B = mask named at +0x20 of the 40-byte combination, E = the
enabled mask of the type (given on the command line, 0-based bits):
   A & E empty          -> 2
   A & B & E not empty  -> 3   (when the function's flag p1 is set; it was in every run so far)
   otherwise            -> 1   (rows whose flags word has 0xc0 set can end otherwise; counted separately)
usage: predict.py <hwid> <mrdc|nrca> <run json> <E bits comma separated>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json, re
_paths.setup()
import masks
hw, kind, path, E = sys.argv[1], sys.argv[2], sys.argv[3], set(int(x) for x in sys.argv[4].split(','))
M, rows, d = masks.load(hw, kind); run = json.load(open(path))[kind]['per_combination']
got = {}
for k, v in run.items(): got[int(k.rsplit('#', 1)[1])] = [s for s in v if s != 0]
ok = bad = 0; conf = {}; ex = []
for r in rows:
    A, B = set(r['A']), set(r['B'])
    p = 2 if not (A & E) else (3 if (A & B & E) else 1)
    g = got.get(r['i'], [])
    conf[(p, tuple(g))] = conf.get((p, tuple(g)), 0) + 1
    if g == [p]: ok += 1
    else:
        bad += 1
        if len(ex) < 8: ex.append((r['i'], r['name'], 'predicted', p, 'run', g, 'flags %04x' % r['flags']))
print('%s %s: %d combinations, predicted = run for %d, different for %d' % (hw, kind, len(rows), ok, bad))
print('   (predicted, run) counts:', {('%d/%s' % (k[0], list(k[1]))): v for k, v in sorted(conf.items())})
for x in ex: print('   ', x)
