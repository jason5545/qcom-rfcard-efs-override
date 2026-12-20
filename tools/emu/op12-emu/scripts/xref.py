"""Scratch: find Hexagon immext references to given rodata strings in the modem's segments."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys, re, glob, os
img = sys.argv[1]
d = open(os.path.join(img, 'modem.mdt'), 'rb').read()
phoff = struct.unpack_from('<I', d, 28)[0]; phentsize, phnum = struct.unpack_from('<HH', d, 42)
segs = []
for i in range(phnum):
    t, off, va, pa, fsz, msz, fl, al = struct.unpack_from('<8I', d, phoff + i * phentsize)
    f = os.path.join(img, f'modem.b{i:02d}')
    if t == 1 and fsz and os.path.exists(f): segs.append((i, va, fsz, fl & 7, f))
ro = next(s for s in segs if s[0] == 27); rod = open(ro[4], 'rb').read()
keys = [k.encode() for k in sys.argv[2:]]
targets = {}
for k in keys:
    for m in re.finditer(re.escape(k), rod):
        # only whole strings (preceded by NUL)
        if m.start() == 0 or rod[m.start() - 1] == 0:
            targets[ro[1] + m.start()] = k.decode()
print({hex(a): s for a, s in targets.items()})
want = {}
for a, s in targets.items(): want.setdefault(a >> 6, []).append((a, s))
import array
for i, va, fsz, fl, f in segs:
    b = open(f, 'rb').read(); n = len(b) // 4
    words = array.array('I'); words.frombytes(b[:n * 4])
    hits = 0
    for j, w in enumerate(words):
        if w >> 28 == 0 and w:
            v = ((w >> 16) & 0xFFF) << 14 | (w & 0x3FFF)
            if v in want:
                nxt = words[j + 1] if j + 1 < n else 0
                print(f'seg {i} flags {fl} va {va + j * 4:#010x} immext->block {v << 6:#x} next {nxt:#010x} cands {[(hex(a), s) for a, s in want[v]]}')
                hits += 1
    # also raw 32-bit pointers in data
    for a, s in targets.items():
        pat = struct.pack('<I', a); p = b.find(pat)
        while p != -1:
            if p % 4 == 0: print(f'seg {i} flags {fl} DATA PTR at va {va + p:#010x} -> {a:#x} {s}')
            p = b.find(pat, p + 1)
