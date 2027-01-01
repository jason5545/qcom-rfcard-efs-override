"""Run rfc_get_efs_rfdevice_settings_path (c4586ca8) over the stock 513/540 card tables.

c4586ca8 is an init stage before create_cmn_rf_devices.  It walks the card physical table and:
  * for every normal record (w3 == 1) calls rffe_read_device_info (c4560d7c), which reads the
    RFFE registers over the bus unless the skip switch is on (record w9 bit31 or gp+0x29d5);
  * calls rf_device_factory's per-record check c458554c only for records whose
    default_usid != assigned_usid (the USID reassignment path).

The phone-scan model fills rffe_read_device_info outputs from the record and fails the read for the
seven 540 parts absent from rff_scan.dat; c458554c is stubbed to record its arguments.  The run shows
that the read pass covers all 23 real records of 540 (21 of 513), placeholders and the header are
skipped, c458554c is called for only two 540 records (9 and 29), both present on the phone, and the
function returns 1 even when the reads and the two checks fail.

Run from any directory: python3 rfdev_settings_probe.py
"""
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file())))
import _paths
_paths.setup()
_sys.path.insert(0, str(_P(__file__).resolve().parents[3]))
import json
import struct

from rsp import Emu, IMAGE
from run import Runner, load_qdb
import run as runmod
import legacy_rffe_paths as L

S = str(_paths.SCRATCH)
load_qdb(S + '/work/qdb-cn.txt')
segs = json.load(open(S + '/emu/seg/segs.json'))
K = 0x13b70000
runmod.NATIVE[:] = [
    (0xc4490000, 0xc6b32000), (0xc8490000, 0xc97e1400),
    (0xa8f90000, 0xa9023000), (0xa92c0000, 0xa9d3e000),
] + [((va - K) & 0xFFFFFFFF, (va + sz - K) & 0xFFFFFFFF) for _n, va, sz in segs]
ABSENT540 = {11, 14, 17, 18, 20, 21, 30}


def run_card(hwid, fail_absent_reads, fail_checks):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        card = L.Card(hwid)
        phy_va = L.GEOMETRY[hwid]['phy']
        phy_len = 0x40 + len(card.phy) * 64
        phy_base = 0x5d000000
        e.write(phy_base, card._rd(phy_va, phy_len))
        ctx, obj, vt, zero = 0x5b000000, 0x5b001000, 0x5b001020, 0x5b002000
        e.write(ctx, b'\0' * 0x5000)
        e.write(obj, b'\0' * 0x100)
        e.write(vt, b'\0' * 0x100)
        e.write(zero, b'\0' * 0x100)
        e.write(obj, struct.pack('<I', vt))
        STUB_PHY = 0xc458fe04
        e.write(vt + 0x24, struct.pack('<I', (STUB_PHY + K) & 0xFFFFFFFF))

        reads = []
        checks = []
        stubs = {}
        for a in (0xc4490640, 0xc4491780, 0xc44920b4, 0xc449296c, 0xc4491994,
                  0xc44932c0, 0xc4490208, 0xc45888ec, 0xc458b8f0):
            stubs[a] = ('ret0', 0)
        stubs[0xc4490200] = ('msgptr', lambda r, regs: zero)
        stubs[0xc4497320] = ('get_obj', lambda r, regs: obj)
        stubs[STUB_PHY] = ('phy', lambda r, regs: phy_base)
        stubs[0xc4586354] = ('alloc', lambda r, regs: r.alloc(max(1, regs[0])))

        def recidx(addr):
            if phy_base <= addr < phy_base + phy_len and (addr - phy_base) % 64 == 0:
                return (addr - phy_base) // 64
            return None

        def rdi(r, regs):
            idx = recidx(regs[0])
            reads.append(idx)
            w = struct.unpack('<16I', r.e.mem(regs[0], 64))
            d = L.phys_dict(w)
            for i, a in enumerate(regs[1:5]):
                r.e.write(a, struct.pack('<H', [d['maker'], d['product'], d['rev'] & 0xFFFF, 0xFF][i] & 0xFFFF))
            if fail_absent_reads and idx in ABSENT540:
                return 0
            return 1
        stubs[0xc4560d7c] = ('rffe_read_device_info', rdi)

        def c554(r, regs):
            idx = recidx(regs[0])
            checks.append((idx, regs[1]))
            if fail_checks:
                return 0
            return 1
        stubs[0xc458554c] = ('rf_device_check', c554)
        stubs[0xc4585e94] = ('ret0b', 0)
        stubs[0xc454ea9c] = ('efs_settings_absent', 0)

        r = Runner(e, stubs, verbose=False)
        ret, steps = r.call(0xc4586ca8, [ctx], sp=0x20000000, max_steps=2000000)
        return ret, steps, reads, checks, [m[0][1][-70:] for m in r.msgs[:3]]
    finally:
        e.close()


if __name__ == '__main__':
    for hwid in ('513', '540'):
        for fail_reads, fail_checks in ((False, False), (True, True)):
            ret, steps, reads, checks, msgs = run_card(hwid, fail_reads, fail_checks)
            print(f'card {hwid} fail_reads={fail_reads} fail_checks={fail_checks}: '
                  f'ret={ret} steps={steps}')
            print('  rffe_read_device_info records:', reads)
            print('  c458554c calls (record, arg1):', checks)
