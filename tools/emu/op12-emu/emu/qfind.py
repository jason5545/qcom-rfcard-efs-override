"""Find QDB messages by substring and print the address the disassembly uses: python3 qfind.py 'text' ['text' ...]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys
K = 0x13b70000
S = str(_paths.SCRATCH)
keys = [k.lower() for k in sys.argv[1:]]
for l in open(S + '/work/qdb-cn.txt', encoding='utf-8', errors='replace'):
    p = l.rstrip('\n').split(':', 5)
    if p[0].isdigit() and len(p) > 5 and any(k in p[5].lower() for k in keys):
        v = int(p[0]); a = (v - K) & 0xFFFFFFFF
        if 0xc4000000 <= a < 0xca000000: print('%08x %s | %s' % (a, p[4], p[5][:150]))
