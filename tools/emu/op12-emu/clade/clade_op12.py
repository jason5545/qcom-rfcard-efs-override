"""CLADE v1 for the OnePlus 12 modem (PJD110 02708): high lines and low-priority lines.
Low-line container after CUB3D/CLADE_rs (Unlicense); dictionary stream as in AlecDusheck/qualcomm-clade2."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys
ELF = str(_paths.RESEARCH) + '/modem-full.elf'
SEG_V, SEG_OFF = 0xc4490000, 0x4077000          # segment 31
COMP, COMP_SIZE = 0xc4490000, 0x26a28c0
EXC_LO, EXC_LO_SMALL, DICT = 0xc6b33000, 0xc6b90f80, 0xc6ec0000
EXC_HI_OFF = 0x9193000                          # file offset of segment 35 (0xbcb00000): one word per literal high line
NUM = (2, 9, 15)
POS = ((1, 15), (1, 2, 4, 5, 6, 7, 8, 9, 16), (0, 1, 2, 4, 5, 7, 8, 9, 10, 15, 16, 17, 18, 19, 20))
REV = bytes(int('{:08b}'.format(i)[::-1], 2) for i in range(256))
class Clade:
    def __init__(self):
        self.d = open(ELF, 'rb').read()
        self.dicts = [struct.unpack_from('<2048I', self.d, self.o(DICT) + i * 0x2000) for i in range(3)]
        self.lines_hi = COMP_SIZE // 64; self.lines_lo = self.lines_hi // 2
    def o(self, v): return v - SEG_V + SEG_OFF
    def words(self, acc):
        out = []
        for _ in range(16):
            op = acc & 3
            if op < 3:
                n = NUM[op]; dw = self.dicts[op][(acc >> 2) & 0x7ff]; missing = (acc >> 13) & ((1 << n) - 1)
                for i in range(n):
                    bp = POS[op][i]; m = (1 << bp) - 1
                    dw = ((dw & ~m) << 1 | dw & m | ((missing >> i) & 1) << bp) & 0xffffffff
                acc >>= 13 + n
            else:
                dw = (acc >> 2) & 0xffffffff; acc >>= 34
            out.append(dw)
        return struct.pack('<16I', *out)
    def high(self, i):
        v = int.from_bytes(self.d[self.o(COMP) + i * 64:self.o(COMP) + i * 64 + 64], 'little')
        if v & 1:
            e = (v >> 1) & 0xfff; x = v >> 13
            return x.to_bytes(64, 'little')[:60] + self.d[EXC_HI_OFF + e * 4:EXC_HI_OFF + e * 4 + 4]
        return self.words((v >> 1) & ((1 << 494) - 1))
    def low_parts(self, j):
        acc = 0; nb = 0; hdr = []
        for k in (0, 1):
            b = self.o(COMP) + (2 * j + k) * 64 + 32; raw = self.d[b:b + 32]
            a = int.from_bytes(raw[::-1].translate(REV), 'little')
            l = a & 31; p = (a >> 5) & 0xfff; n = l * 8 - 9; hdr.append((l, p))
            if n > 0: acc |= ((a >> 17) & ((1 << n) - 1)) << nb; nb += n
        (l1, p1), (l2, p2) = hdr; ptr = p2 << 12 | p1; exc = b''
        if ptr != 0xffffff:
            end = (ptr + 64) & ~63 if ptr < EXC_LO_SMALL - EXC_LO else (ptr + 32) & ~31
            exc = self.d[self.o(EXC_LO) + ptr:self.o(EXC_LO) + end]
            acc |= int.from_bytes(exc, 'little') << nb; nb += len(exc) * 8
        return l1, l2, ptr, acc, nb
    def low(self, j):
        l1, l2, ptr, acc, nb = self.low_parts(j)
        if l1 or l2: return self.words(acc)
        return (acc & ((1 << 512) - 1)).to_bytes(64, 'little')
if __name__ == '__main__':
    c = Clade(); out = sys.argv[1]
    open(out + '-high.bin', 'wb').write(b''.join(c.high(i) for i in range(c.lines_hi)))
    open(out + '-low.bin', 'wb').write(b''.join(c.low(j) for j in range(c.lines_lo)))
    print('high lines', c.lines_hi, 'low lines', c.lines_lo)
