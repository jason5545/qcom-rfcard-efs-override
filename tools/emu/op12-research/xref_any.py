import array
import os
import re
import struct
import sys

image = sys.argv[1]
d = open(os.path.join(image, 'modem.mdt'), 'rb').read()
phoff = struct.unpack_from('<I', d, 28)[0]
phentsize, phnum = struct.unpack_from('<HH', d, 42)
segs = []
for i in range(phnum):
    t, off, va, pa, fsz, msz, fl, al = struct.unpack_from('<8I', d, phoff + i * phentsize)
    f = os.path.join(image, f'modem.b{i:02d}')
    if t == 1 and fsz and os.path.exists(f):
        segs.append((i, va, fsz, fl & 7, f))
ro = next(s for s in segs if s[0] == 27)
rod = open(ro[4], 'rb').read()
keys = [k.encode() for k in sys.argv[2:]]
targets = {}
for key in keys:
    for match in re.finditer(re.escape(key), rod):
        targets[ro[1] + match.start()] = key.decode()
print({hex(a): s for a, s in targets.items()})
want = {}
for address, text in targets.items():
    want.setdefault(address >> 6, []).append((address, text))
for i, va, fsz, fl, path in segs:
    data = open(path, 'rb').read()
    words = array.array('I')
    words.frombytes(data[:len(data) // 4 * 4])
    for j, word in enumerate(words):
        if word >> 28 == 0 and word:
            value = ((word >> 16) & 0xFFF) << 14 | (word & 0x3FFF)
            if value in want:
                next_word = words[j + 1] if j + 1 < len(words) else 0
                print(f'seg {i} flags {fl} va {va + j * 4:#010x} next {next_word:#010x} cands {[(hex(a), s) for a, s in want[value]]}')
    for address, text in targets.items():
        pattern = struct.pack('<I', address)
        pos = data.find(pattern)
        while pos != -1:
            if pos % 4 == 0:
                print(f'seg {i} flags {fl} DATA PTR at va {va + pos:#010x} -> {address:#x} {text}')
            pos = data.find(pattern, pos + 1)
