"""Read the loaded segments (stored view) without the emulator."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json, struct, os
S = str(_paths.SCRATCH)
SEG = str(_paths.SCRATCH) + '/emu/seg'
D = {}
for name, va, _ in json.load(open(SEG + '/segs.json')): D[va] = open(name, 'rb').read()
def rd(a, n):
    for va, d in D.items():
        if va <= a < va + len(d): return d[a - va:a - va + n]
    return None
def u32(a): return struct.unpack('<I', rd(a, 4))[0]
def cstr(a):
    b = rd(a, 200); return b[:b.index(b'\0')].decode('latin1') if b else None
def find(val):
    p = struct.pack('<I', val); out = []
    for va, d in D.items():
        i = d.find(p)
        while i >= 0:
            if i % 4 == 0: out.append(va + i)
            i = d.find(p, i + 1)
    return out
