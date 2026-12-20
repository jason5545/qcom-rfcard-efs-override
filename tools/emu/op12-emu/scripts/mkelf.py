"""Scratch: wrap one raw segment as an ELF32 Hexagon file with a .text section so llvm-objdump can read it."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys
raw = open(sys.argv[1], 'rb').read(); va = int(sys.argv[2], 16); out = sys.argv[3]
shstr = b'\0.text\0.shstrtab\0'
off_text = 0x1000; off_shstr = off_text + len(raw); off_sh = (off_shstr + len(shstr) + 3) & ~3
eh = struct.pack('<16sHHIIIIIHHHHHH', b'\x7fELF\x01\x01\x01' + b'\0' * 9, 2, 164, 1, va, 0, off_sh, 0x60, 52, 32, 0, 40, 3, 2)
sh = b'\0' * 40
sh += struct.pack('<10I', 1, 1, 6, va, off_text, len(raw), 0, 0, 4, 0)
sh += struct.pack('<10I', 7, 3, 0, 0, off_shstr, len(shstr), 0, 0, 1, 0)
f = bytearray(off_sh); f[:len(eh)] = eh; f[off_text:off_text + len(raw)] = raw; f[off_shstr:off_shstr + len(shstr)] = shstr
open(out, 'wb').write(bytes(f) + sh)
