"""Join modem.mdt + modem.bNN into one ELF (segments at their file offsets), like the OnePlus 12 step."""
import struct, sys
src = sys.argv[1]; d = bytearray(open(src + '/modem.mdt', 'rb').read())
phoff, = struct.unpack_from('<I', d, 0x1c); phentsize, phnum = struct.unpack_from('<HH', d, 0x2a)
out = bytearray(d)
for i in range(phnum):
    t, off, va, pa, fsz, msz, fl, al = struct.unpack_from('<8I', d, phoff + i * phentsize)
    if not fsz: continue
    try: seg = open('%s/modem.b%02d' % (src, i), 'rb').read()
    except FileNotFoundError: continue
    if len(out) < off + fsz: out.extend(b'\0' * (off + fsz - len(out)))
    out[off:off + len(seg)] = seg
open(sys.argv[2], 'wb').write(out); print(len(out))
