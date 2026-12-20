"""Skeleton of a code range: calls (without logging helpers), function starts and the vendor messages, in address order.
python3 skel.py <file.s> <from> <to>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, re
K = 0x13b70000
S = str(_paths.SCRATCH)
lo, hi = int(sys.argv[2], 16), int(sys.argv[3], 16)
msg = {}
for l in open(S + '/work/qdb-cn.txt', encoding='utf-8', errors='replace'):
    p = l.rstrip('\n').split(':', 5)
    if p[0].isdigit() and len(p) > 5:
        a = (int(p[0]) - K) & 0xFFFFFFFF
        if lo <= a < hi + 0x40 and p[5].strip(': ='): msg[a] = p[5][:130]
SKIP = {0xc5220df0, 0xc5220fa0, 0xc5220de8, 0xc5220e78, 0xc529a1c0, 0xc5222e2c, 0xc59b2b0c, 0xc59873e4, 0xc526d9f0, 0xc5266d04, 0xc5e7cf10, 0xc6237058, 0xc6237830, 0xc6237828, 0xc623727c, 0xc623afc8, 0xc62a3718, 0xc62a3720, 0xc62ecc80, 0xc644c1cc, 0xc5ef6fe4, 0xc6237060, 0xc623b930, 0xc623c1e0}
out = []
for l in open(sys.argv[1], errors='replace'):
    m = re.match(r'^([0-9a-f]{8}):', l)
    if not m: continue
    a = int(m.group(1), 16)
    if a < lo: continue
    if a >= hi: break
    if a in msg: out.append('%08x   «%s»' % (a, msg[a]))
    if 'allocframe' in l: out.append('%08x == function' % a)
    for c in re.finditer(r'(call|jump) 0x([0-9a-f]{8})', l):
        t = int(c.group(2), 16)
        if t in SKIP or (c.group(1) == 'jump' and lo <= t < hi): continue
        out.append('%08x %s %08x' % (a, c.group(1), t))
print('\n'.join(out))
