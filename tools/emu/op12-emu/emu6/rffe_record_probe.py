"""Run rf_device_factory's per-record check (c458554c) on the stock 513/540 RFFE records.

c458554c takes one 64-byte card physical-device record and returns 1 when the record is accepted.
For the PA types 0x6e/0x6f it dispatches to c455fe20, which tail-calls the USID-program routine
c45600c8 when the record's w4 low byte is 2 (normal 0x202 records).  c45600c8 builds a descriptor
and calls the RFFE bus layer (c455fe0c -> c44cbf38 -> c4537314) unless the global byte gp+0x297d
is non-zero, in which case it skips the bus transaction and returns success.

Modes (MODE=...):
  skip      gp+0x297d = 1 (no bus transaction), run every non-sentinel record.
  bus2      gp+0x297d = 0, table word at 0xc3f8c0f4 = 2 so c44cbf38 proceeds to c4537314.
  fakewrite like bus2, but c4537314 returns 0 (simulated bus write success) to see what c458554c
            does after a successful USID program.
  w1        gp+0x297d = 0, table word = 1 (bounds path in c44cbf38).
  model     MODEL ONLY: table[1] = 0x20 (allows every bus 0x20..0x3f) and c44b57fc (the RFFE
            transaction submitter) is replaced with a phone-scan model: the transaction succeeds
            when the phone's rffe_scan.dat has a device with the same (bus, maker, product) as the
            descriptor; revision and USID are ignored.  This is not vendor code running the
            hardware path; the real controller queue lives in c44b57fc/c44b5a50 and needs the
            RTOS/interrupt side that the cold emulator does not have.

Only the common-code alloc/log/memset hooks are stubbed (same boundary set as auth_run.py).
Records that take a device-type branch whose tables are not loaded end in the emulator's
trap0(#7) log path and are counted as errors, not as verdicts.

usage: python3 tools/emu/op12-emu/emu6/rffe_record_probe.py
"""
import os
import struct
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file())))
import _paths
_paths.setup()
_sys.path.insert(0, str(_P(__file__).resolve().parents[3]))
import json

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


def stubs_for():
    def mymalloc(r, regs):
        n = regs[0] or 1
        p = r.alloc(n)
        r.e.write(p, b'\0' * n)
        return p

    def memset(r, regs):
        if regs[2]:
            r.e.write(regs[0], bytes([regs[1] & 0xFF]) * regs[2])
        return 0

    return {
        0xa981e700: ('lock', 0), 0xa981e708: ('unlock', 0),
        0xa98176bc: ('malloc', mymalloc), 0xa97fcdc8: ('pool_malloc', mymalloc),
        0xa981ed94: ('free', 0), 0xa97fd110: ('pool_free', 0),
        0xa97b8798: ('memset', memset),
        0xa98f2040: ('log', 0), 0xa8faaa24: ('emit', 0), 0xa8faaa1c: ('emit', 0),
        0xa98d6aa8: ('log', 0),
        0xa97bb978: ('msg', 0), 0xa97bb980: ('msg', 0),
        0xa97bbb28: ('msg', 0), 0xa97c271c: ('msg', 0),
    }


def run_mode(mode, verbose=True):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        stubs = stubs_for()
        if mode == 'skip':
            e.write(0xc445f000 + 0x297d, b'\x01')
        elif mode in ('bus2', 'fakewrite'):
            e.write(0xc3f8c0f0 + 4, struct.pack('<I', 2))
            if mode == 'fakewrite':
                stubs[0xc4537314] = ('rffe_write_sim', 0)
        elif mode == 'w1':
            e.write(0xc3f8c0f0 + 4, struct.pack('<I', 1))
        model_calls = []
        if mode == 'model':
            e.write(0xc3f8c0f0 + 4, struct.pack('<I', 0x20))
            scan_set = {(d['bus'], d['maker'], d['product']) for d in L.read_scan()}

            def rffe_model(r, regs):
                desc, bus = regs[0], regs[1] & 0xFF
                b = bytes(r.e.mem(desc, 0x24))
                maker = b[0x19] | ((b[0x1A] >> 4) << 8)
                product = b[0x18] | (b[0x1B] << 8)
                usid = b[0x1A] & 0xF
                ok = (bus, maker, product) in scan_set
                model_calls.append((bus, maker, product, usid, ok))
                return 0 if ok else 2

            stubs[0xc44b57fc] = ('rffe_model', rffe_model)
        r = Runner(e, stubs, verbose=False)
        rec = 0x5c000000
        out = {}
        for hwid in ('513', '540'):
            card = L.Card(hwid)
            res = {}
            details = []
            for i, w in enumerate(card.phy):
                if w[0] == 0xffffffff:
                    continue
                e.write(rec, struct.pack('<16I', *w))
                model_calls.clear()
                try:
                    ret, steps = r.call(0xc458554c, [rec, 0], sp=0x20000000, max_steps=800000)
                    res[ret] = res.get(ret, 0) + 1
                    if ret != 1:
                        details.append((i + 1, L.phys_dict(w)['type'], ret, list(model_calls)))
                except Exception as ex:
                    res['err'] = res.get('err', 0) + 1
                    details.append((i + 1, L.phys_dict(w)['type'], 'err', str(ex)[:60]))
            out[hwid] = (len(card.phy) - 1, res, details)
            if verbose:
                shown = details if mode == 'model' else details[:8]
                print('%s mode=%-9s records=%d result=%s details=%s' % (
                    hwid, mode, out[hwid][0], res, shown[:12]))
        return out
    finally:
        e.close()


if __name__ == '__main__':
    for m in (os.environ.get('MODES') or 'skip,bus2,fakewrite,w1,model').split(','):
        run_mode(m.strip())
