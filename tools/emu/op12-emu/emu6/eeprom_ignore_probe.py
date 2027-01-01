"""Run the vendor EEPROM gate used when NV item 28967 selects a foreign card (2027-01-01).

Two vendor functions run as written:
  * c4823330 (called from rfc_common_read_eeprom, c48245e0 at c4824634) resets a 0x151-byte EEPROM
    status block at 0xc3c8afaf, queries "/rfc/ignore_eeprom.dat" through the EFS helper c4506420 and
    branches on its return: -1 -> calls c48231e4 (the real EEPROM reader); anything else -> sets
    flag +1 and returns without reading the EEPROM.
  * c4823240 (check_eeprom_matches_nv_hwid, called from rfcard_data_init at c48244f0) accepts when
    magic != 0x5246432a ("eeprom magic number mismatch. Skip eeprom hwid check. Returning TRUE"),
    otherwise compares the EEPROM HWID at +0x18 with the NV block at 0xc3ad4d5b.

Stubbed boundaries: EFS get result (c4506420), the EEPROM hardware reader (c48231e4; writes a
magic and HWID into the block), and the logging helpers.  Results:
  * ignore file present (EFS returns 0), NV HWID 540, EEPROM HWID 513 -> magic stays 0xffffffff,
    check returns 1 (skip);
  * ignore file absent (EFS returns -1), NV 540 vs EEPROM 513 -> magic valid, check returns 0;
  * ignore file absent, NV 540 vs EEPROM 540 -> returns 1;
  * ignore file absent, NV 513 vs EEPROM 513 -> returns 1.

Run from any directory: python3 eeprom_ignore_probe.py
"""
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file())))
import _paths
_paths.setup()
import json
import struct

from rsp import Emu, IMAGE
from run import Runner, load_qdb
import run as runmod

S = str(_paths.SCRATCH)
load_qdb(S + '/work/qdb-cn.txt')
segs = json.load(open(S + '/emu/seg/segs.json'))
K = 0x13b70000
runmod.NATIVE[:] = [
    (0xc4490000, 0xc6b32000), (0xc8490000, 0xc97e1400),
    (0xa8f90000, 0xa9023000), (0xa92c0000, 0xa9d3e000),
] + [((va - K) & 0xFFFFFFFF, (va + sz - K) & 0xFFFFFFFF) for _n, va, sz in segs]
LOG = {a: ('msg', 0) for a in (0xc4490200, 0xc4490208, 0xc4490640, 0xc449296c,
                               0xc4491780, 0xc44920b4, 0xc44932c0)}
EEPROM_BASE = 0xc3c8afaf
MAGIC_ADDR = 0xc3c8afb1
HWID_ADDR = 0xc3c8afc7
NV_HWID_ADDR = 0xc3ad4d5b


def case(ignore_file, nv_hwid, ee_hwid=513, ee_magic=True):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        e.write(EEPROM_BASE, b'\xaa' * 0x160)
        e.write(NV_HWID_ADDR, struct.pack('<I', nv_hwid))
        stubs = dict(LOG)

        def memset(r, regs):
            if regs[2]:
                r.e.write(regs[0], bytes([regs[1] & 0xFF]) * regs[2])
            return regs[0]
        stubs[0xc4490e4c] = ('memset', memset)
        stubs[0xc4506420] = ('efs_ignore_file', lambda r, regs: 0 if ignore_file else 0xFFFFFFFF)

        def eeprom_read(r, regs):
            e.write(MAGIC_ADDR, struct.pack('<I', 0x5246432A if ee_magic else 0))
            e.write(HWID_ADDR, struct.pack('<I', ee_hwid))
            return 1
        stubs[0xc48231e4] = ('eeprom_read', eeprom_read)

        r1 = Runner(e, stubs, verbose=False)
        ret_read, _ = r1.call(0xc4823330, [], sp=0x20000000, max_steps=100000)
        r2 = Runner(e, stubs, verbose=False)
        ret_check, _ = r2.call(0xc4823240, [], sp=0x20000000, max_steps=100000)
        magic = struct.unpack('<I', e.mem(MAGIC_ADDR, 4))[0]
        hwid = struct.unpack('<I', e.mem(HWID_ADDR, 4))[0]
        msgs = [m[0][1][-75:] for m in r2.msgs]
        return ret_read, ret_check, magic, hwid, msgs
    finally:
        e.close()


if __name__ == '__main__':
    cases = [
        (True, 540, 513, True),
        (True, 540, 540, True),
        (False, 540, 513, True),
        (False, 540, 540, True),
        (False, 513, 513, True),
        (False, 540, 513, False),
    ]
    for c in cases:
        rr, rc, magic, hwid, msgs = case(*c)
        print(f'ignore_file={c[0]} nv={c[1]} eeprom={c[2]} magic={c[3]}: '
              f'read_ret={rr} block_magic={magic:#010x} block_hwid={hwid} check_ret={rc} '
              f'msg={msgs[:1]}')
