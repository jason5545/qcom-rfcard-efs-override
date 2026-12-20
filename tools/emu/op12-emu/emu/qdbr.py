"""List QDB messages whose call site (stored-view return address) lies in a range: python3 qdbr.py c63be000 c63bf000 [substring]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys
K = 0x13b70000
S = str(_paths.SCRATCH)
lo, hi = int(sys.argv[1], 16), int(sys.argv[2], 16); sub = sys.argv[3] if len(sys.argv) > 3 else ''
out = []
for l in open(S + '/work/qdb-cn.txt', encoding='utf-8', errors='replace'):
    p = l.rstrip('\n').split(':', 5)
    if p[0].isdigit() and len(p) > 5:
        a = (int(p[0]) - K) & 0xFFFFFFFF
        if lo <= a < hi and sub.lower() in p[5].lower(): out.append((a, p[4], p[5][:200]))
for a, f, t in sorted(out): print('%08x [%s] %s' % (a, f, t))
