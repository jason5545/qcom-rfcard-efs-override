"""Wrap a flat binary in a minimal Hexagon ELF with one executable section at a given address."""
import struct, sys
src, addr, dst = sys.argv[1], int(sys.argv[2], 0), sys.argv[3]
data = open(src, 'rb').read(); strtab = b'\0.text\0.shstrtab\0'
ehsize, shentsize = 52, 40; off_text = ehsize; off_str = off_text + len(data); shoff = (off_str + len(strtab) + 3) & ~3
eh = b'\x7fELF\x01\x01\x01' + b'\0' * 9 + struct.pack('<HHIIIIIHHHHHH', 2, 164, 1, addr, 0, shoff, 0x73, ehsize, 0, 0, shentsize, 3, 2)
sh = bytes(40) + struct.pack('<10I', 1, 1, 6, addr, off_text, len(data), 0, 0, 4, 0) + struct.pack('<10I', 7, 3, 0, 0, off_str, len(strtab), 0, 0, 1, 0)
open(dst, 'wb').write(eh + data + strtab + b'\0' * (shoff - off_str - len(strtab)) + sh)
