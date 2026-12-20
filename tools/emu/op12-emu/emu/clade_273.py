"""CLADE v1 parameters of the PJD110 16.0.1.300 modem (build 02491 .273), read from its CLADE configuration block
(segment 7, 0xfe1051d8: stream at physical 0x93570000 = virtual 0xc4570000, exception areas 0x95c12000 and 0x95c6db40)
and from the size word next to the «clade.comp» name (0x26a1980). The decoder is the one of clade_op12.py."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
sys.path.insert(0, sys.argv[1])
import clade_op12 as c
c.ELF = sys.argv[2]
d = open(c.ELF, 'rb').read(); phoff, = struct.unpack_from('<I', d, 28); phentsize, phnum = struct.unpack_from('<HH', d, 42)
ph = [struct.unpack_from('<8I', d, phoff + i * phentsize) for i in range(phnum)]
c.SEG_V, c.SEG_OFF = ph[31][2], ph[31][1]; c.COMP, c.COMP_SIZE = ph[31][2], 0x26a1980
c.EXC_LO, c.EXC_LO_SMALL = 0xc6c12000, 0xc6c6db40; c.DICT = ph[31][2] + ph[31][4] - 0x6040; c.EXC_HI_OFF = ph[35][1]
print('seg31 va %x off %x, dict %x, exc hi off %x' % (c.SEG_V, c.SEG_OFF, c.DICT, c.EXC_HI_OFF))
k = c.Clade(); out = sys.argv[3]
open(out + '-high.bin', 'wb').write(b''.join(k.high(i) for i in range(k.lines_hi)))
open(out + '-low.bin', 'wb').write(b''.join(k.low(j) for j in range(k.lines_lo)))
print('high lines', k.lines_hi, 'low lines', k.lines_lo)
