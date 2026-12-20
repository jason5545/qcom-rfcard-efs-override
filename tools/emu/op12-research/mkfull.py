import os
import struct
import sys
from pathlib import Path

image = Path(sys.argv[1])
out = Path(sys.argv[2])
blob = bytearray((image / 'modem.mdt').read_bytes())
phoff = struct.unpack_from('<I', blob, 28)[0]
phentsize, phnum = struct.unpack_from('<HH', blob, 42)
head_size = phoff + phentsize * phnum
out_blob = bytearray((head_size + 0xfff) & ~0xfff)
out_blob[:head_size] = blob[:head_size]
next_offset = len(out_blob)
for index in range(phnum):
    values = list(struct.unpack_from('<8I', blob, phoff + index * phentsize))
    path = image / f'modem.b{index:02d}'
    if values[0] != 1 or not values[4] or not path.exists():
        continue
    data = path.read_bytes()
    next_offset = (next_offset + 0xfff) & ~0xfff
    if len(out_blob) < next_offset:
        out_blob.extend(bytes(next_offset - len(out_blob)))
    values[1] = next_offset
    struct.pack_into('<8I', out_blob, phoff + index * phentsize, *values)
    out_blob.extend(data)
    next_offset = len(out_blob)
    print(index, hex(values[2]), hex(values[1]), hex(len(data)))
out.write_bytes(out_blob)
print('WROTE', out, len(out_blob))
