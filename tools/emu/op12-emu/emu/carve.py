import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys, json
src, out = sys.argv[1], sys.argv[2]
d = open(src, 'rb').read()
phoff, = struct.unpack_from('<I', d, 0x1c); phentsize, phnum = struct.unpack_from('<HH', d, 0x2a)
segs = []
for i in range(phnum):
    t, off, va, pa, fsz, msz, fl, al = struct.unpack_from('<8I', d, phoff + i * phentsize)
    if t != 1 or not fsz or i == 31: continue          # 31 is the compressed image; its decompressed form goes to 0xd8000000
    name = '%s/seg%02d_%08x.bin' % (out, i, va); open(name, 'wb').write(d[off:off + fsz]); segs.append((name, va, fsz))
json.dump(segs, open(out + '/segs.json', 'w'))
print(len(segs), 'segments', sum(s[2] for s in segs) >> 20, 'MiB')
