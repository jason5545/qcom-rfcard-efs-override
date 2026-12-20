"""Same broken files to the Python port and to the vendor parser: do they accept and reject the same ones?"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, json
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, str(_paths.REPO) + '/tools')
import rr_run, legacy_radio_resource as rr
data = open(sys.argv[1], 'rb').read(); skipped = {int(x) for x in open(sys.argv[2]).read().split()}
agree = collections = 0; rows = []
for o in range(len(data)):
    if o in skipped: continue
    for v in (0x01, 0x80):
        d = bytearray(data); d[o] ^= v
        try: rr.parse(bytes(d), 513); mine = 1
        except rr.FormatError as ex: mine = 0
        try:
            ret, steps, r, ptrs, dumps, heap = rr_run.run(bytes(d), verbose=False); theirs = 1 if ret == 1 else 0
        except RuntimeError as ex:
            theirs = 'crash'
        rows.append((o, v, mine, theirs))
same = sum(1 for o, v, m, t in rows if m == t)
print(json.dumps({'cases': len(rows), 'same verdict': same, 'port accepts, vendor rejects': [(o, v) for o, v, m, t in rows if m == 1 and t == 0],
                  'port rejects, vendor accepts': [(o, v) for o, v, m, t in rows if m == 0 and t == 1], 'vendor crashed': [(o, v) for o, v, m, t in rows if t == 'crash']}))
