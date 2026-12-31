"""Inspect and re-encode the OnePlus 12 RFNV HWID item (NV 0x7127 / EFS /nv/item_files/rfnv/00028967).

The EFS item holds a zlib stream of 16 raw bytes:
    dword[0] = 0, dword[1] = HWID (513 stock), dword[2] = FSID (0), dword[3] = 0.
This script prints the stock payload and the HWID=540 replacement, and runs the vendor loader
rfc_cmw_nv_get_rfc_nv_data (c4d4234c) in the emulator with the replacement as NV 0x7127 to show the
16 bytes copied to 0xc3ad4d57 (+4 becomes 0x21c). Offline only.

Run from any directory: python3 nv28967_probe.py
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()
import struct, zlib
from rsp import Emu, IMAGE
from run import Runner, load_qdb

S = str(_paths.SCRATCH)
load_qdb(S + '/work/qdb-cn.txt')
EFS_ITEM = S + '/efs/nv/item_files/rfnv/00028967__E1FF_F'


def stock():
    blob = open(EFS_ITEM, 'rb').read()
    raw = zlib.decompress(blob)
    return blob, raw


def with_hwid(raw, hwid):
    out = bytearray(raw)
    struct.pack_into('<I', out, 4, hwid)
    return bytes(out)


def main():
    blob, raw = stock()
    new_raw = with_hwid(raw, 540)
    print(f'stock EFS zlib ({len(blob)} B): {blob.hex()}')
    print(f'stock raw       ({len(raw)} B): {raw.hex()}  HWID={struct.unpack_from("<I", raw, 4)[0]}')
    z = zlib.compress(new_raw, 9)
    print(f'HWID 540 raw    ({len(new_raw)} B): {new_raw.hex()}')
    print(f'HWID 540 zlib   ({len(z)} B): {z.hex()}  roundtrip={zlib.decompress(z) == new_raw}')

    e = Emu(S + '/emu/seg', IMAGE)
    try:
        stubs = {}
        for a in (0xc4490200, 0xc4490208, 0xc4490640, 0xc449296c, 0xc4491780, 0xc44920b4,
                  0xc449009c, 0xc4491ad0, 0xc4490e4c, 0xc449ec74, 0xc44bef64, 0xc44b5498):
            stubs[a] = ('msg', 0)
        stubs[0xc4c98008] = ('memset', lambda r, regs: (r.e.write(
            regs[0], bytes([regs[1] & 0xff]) * regs[2]) if regs[2] < 0x200000 else 0, regs[0])[1])
        stubs[0xc4585e5c] = ('alloc', lambda r, regs: r.alloc(regs[0]))
        stubs[0xc4585e64] = ('free', 0)
        stubs[0xc4cc4ed4] = ('noop', 0)

        def memcpy(r, regs):
            dst, dsz, src, ssz = regs[0], regs[1], regs[2], regs[3]
            n = min(dsz, ssz)
            if 0 < n < 0x10000:
                r.e.write(dst, r.e.mem(src, n))
            return n

        stubs[0xc4cb3638] = ('memcpy', memcpy)
        nv = 0x5c000000
        e.write(nv, new_raw)
        reads = []

        def nvread(r, regs):
            item, typ, size, p_size, p_ptr = regs[0], regs[1], regs[2], regs[3], regs[4]
            reads.append((item, typ, size))
            if item == 0x7127:
                r.e.write(p_size, struct.pack('<I', len(new_raw)))
                r.e.write(p_ptr, struct.pack('<I', nv))
            return 1

        stubs[0xc4822238] = ('nvread', nvread)
        e.write(0xc3ad4d40, b'\xaa' * 0x30)
        r = Runner(e, stubs, verbose=False)
        ret, steps = r.call(0xc4d4234c, [], sp=0x20000000, max_steps=200000)
        block = e.mem(0xc3ad4d57, 16)
        print(f'vendor NV load c4d4234c: ret={ret} steps={steps} reads={[(hex(a), hex(b), c) for a, b, c in reads]}')
        print(f'c3ad4d57 = {block.hex()}  HWID={struct.unpack_from("<I", block, 4)[0]}')
    finally:
        e.close()


if __name__ == '__main__':
    main()
