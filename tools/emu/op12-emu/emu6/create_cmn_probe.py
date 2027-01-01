"""Run the vendor's create_cmn_rf_devices (c45873bc) over stock 513/540 with and without the
phone-scan model for the per-record RFFE check, and record which records each stage touches.

The context and card tables are synthetic (same layouts as the stock cards); the vendor function
runs as written.  Only logging, allocation and the device-object factory are stubbed:
  * c4497320 returns a fake card object whose vtable methods +0x20/+0x24 return the logical/physical
    card tables (header + entries copied from the card file);
  * c4586354 / c4586374 allocate from the Runner heap, c458c5e0 returns an empty skip list;
  * c458554c is replaced by the same phone-scan model as rffe_record_probe.py: success when the
    phone's rffe_scan.dat has a device with the same (bus, maker, product), else 0;
  * c45859f8 (rf_device_factory_create_phys_device) is stubbed to record the record pointer it is
    called with and return 0; the logical-device loop is stopped at its first c4519278 call.

What it shows (2027-01-01, see docs/findings.md):
  * create_cmn_rf_devices calls c458c898 four times with (ctx, phy_table, 1,1), (0,1), (1,0), (0,0);
    only the two calls with second argument 1 iterate the normal (w4 low byte 2) records; each calls
    c458554c on all 23 real records of 540 (21 of 513), including the seven 540 parts absent from
    the phone, before any logical device or route is involved;
  * the physical-device creation loop calls c45859f8 for every non-sentinel record, all 30 of 540
    (including the 7 placeholder slots), again independent of logical references or routes;
  * with the phone-scan model rejecting the seven absent 540 records, c458c898 still returns 1 and
    create_cmn_rf_devices reaches the logical-device loop unchanged.

Run from any directory: python3 create_cmn_probe.py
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


class StopProbe(Exception):
    pass


def run_card(hwid, reject_model, verbose=False):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        card = L.Card(hwid)
        phy_va = L.GEOMETRY[hwid]['phy']
        phy_bytes = card._rd(phy_va, 0x40 + len(card.phy) * 64)
        log_va = L.GEOMETRY[hwid]['logical']
        log_bytes = card._rd(log_va, 0x28 + (len(card.e12) + 4) * 20)
        phy_base, log_base = 0x5d000000, 0x5d010000
        e.write(phy_base, phy_bytes)
        e.write(log_base, log_bytes)
        ctx, obj, vt, zero = 0x5b000000, 0x5b001000, 0x5b001020, 0x5b002000
        e.write(ctx, b'\0' * 0x5000)
        e.write(ctx + 0xbc, struct.pack('<I', len(card.phy)))
        e.write(obj, b'\0' * 0x100)
        e.write(vt, b'\0' * 0x100)
        e.write(zero, b'\0' * 0x100)
        e.write(0xc3a9bd00, b'\x01')
        e.write(obj, struct.pack('<I', vt))
        STUB_PHY, STUB_LOG = 0xc458fe04, 0xc458fe08
        e.write(vt + 0x24, struct.pack('<I', (STUB_PHY + K) & 0xFFFFFFFF))
        e.write(vt + 0x20, struct.pack('<I', (STUB_LOG + K) & 0xFFFFFFFF))

        scan_set = {(d['bus'], d['maker'], d['product']) for d in L.read_scan()}
        c898_calls = []
        calls_554 = []
        phys_calls = []
        stubs = {}
        for a in (0xc4490640, 0xc4491780, 0xc44920b4, 0xc449296c, 0xc4491994,
                  0xc44932c0, 0xc4490208, 0xc45888f4, 0xc45888fc, 0xc45861f8,
                  0xc458b8e8, 0xc458b8f0, 0xc458b8f4, 0xc4498180, 0xc4d472c0,
                  0xc4826abc, 0xc4506418, 0xc458c9e8, 0xc4585e94, 0xc4586ab0,
                  0xc4586af0, 0xc4586bb8, 0xc458638c):
            stubs[a] = ('ret0', 0)
        stubs[0xc4490200] = ('msgptr', lambda r, regs: zero)
        stubs[0xc4497320] = ('get_obj', lambda r, regs: obj)
        stubs[STUB_PHY] = ('phy', lambda r, regs: phy_base)
        stubs[STUB_LOG] = ('logical', lambda r, regs: log_base)
        stubs[0xc456094c] = ('used_sid', 1)
        stubs[0xc456295c] = ('rffe_reset', 1)

        def memset(r, regs):
            if regs[2]:
                r.e.write(regs[0], bytes([regs[1] & 0xFF]) * regs[2])
            return regs[0]
        stubs[0xc4490e4c] = ('memset', memset)
        stubs[0xc4586354] = ('alloc', lambda r, regs: r.alloc(max(1, regs[0])))
        stubs[0xc4586374] = ('alloc28', lambda r, regs: r.alloc(0x28))
        stubs[0xc45888ec] = ('retptr', lambda r, regs: 0x5b003000)

        def efs_skip(r, regs):
            for a in (regs[1], regs[3]):
                try:
                    r.e.write(a, struct.pack('<I', 0))
                except Exception:
                    pass
            return 0
        stubs[0xc458c5e0] = ('efs_skip', efs_skip)

        def rffe554c(r, regs):
            rec = regs[0]
            w = struct.unpack('<16I', r.e.mem(rec, 64))
            d = L.phys_dict(w)
            idx = (rec - phy_base - 0x40) // 64 + 1
            ok = True if not reject_model else (d['bus'], d['maker'], d['product']) in scan_set
            calls_554.append((idx, ok))
            return 1 if ok else 0
        stubs[0xc458554c] = ('c554', rffe554c)

        def probe_c898(r, regs):
            c898_calls.append({'args': [hex(x) for x in regs[:4]], 'before_554': len(calls_554)})
        stubs[0xc458c898] = ('probe', probe_c898)

        def create_phys(r, regs):
            rec = regs[0]
            idx = (rec - phy_base) // 64
            phys_calls.append(idx)
            return 0
        stubs[0xc45859f8] = ('phys_create', create_phys)

        reached = {'v': False}

        def stop_logical(r, regs):
            reached['v'] = True
            raise StopProbe()
        stubs[0xc4519278] = ('logical_loop_start', stop_logical)

        r = Runner(e, stubs, verbose=verbose)
        try:
            ret, _steps = r.call(0xc45873bc, [ctx], sp=0x20000000, max_steps=3000000)
        except StopProbe:
            ret = None
        reached_logical = reached['v']
        # Annotate c898 batches: calls_554 delta per call
        batches = []
        for i, c in enumerate(c898_calls):
            end = c898_calls[i + 1]['before_554'] if i + 1 < len(c898_calls) else len(calls_554)
            batches.append((c['args'][2:], end - c['before_554']))
        seen = []
        for idx, ok in calls_554:
            if idx not in seen:
                seen.append(idx)
        rejected = sorted({idx for idx, ok in calls_554 if not ok})
        placeholder_idx = sorted(i for i in phys_calls
                                 if (lambda d: d['maker'] == 0 and d['product'] == 0)(L.phys_dict(card.phy[i - 1])))
        return {
            'ref': ret, 'reached_logical': reached_logical,
            'c898_args': [c['args'] for c in c898_calls],
            'c898_batches': batches,
            '554_calls': len(calls_554), '554_records_once': seen,
            '554_rejected': rejected,
            'phys_calls': len(phys_calls), 'phys_indices': phys_calls,
            'phys_placeholders': placeholder_idx,
        }
    finally:
        e.close()


if __name__ == '__main__':
    for hwid in ('513', '540'):
        for reject in (False, True):
            res = run_card(hwid, reject)
            print(f'== card {hwid} reject_model={reject}')
            print('   c458c898 calls:', res['c898_args'])
            print('   c458c898 batches (args r2,r3 -> c458554c calls):', res['c898_batches'])
            print('   c458554c total calls:', res['554_calls'],
                  'distinct records:', len(res['554_records_once']),
                  'rejected records:', res['554_rejected'])
            print('   c45859f8 (phys create) calls:', res['phys_calls'],
                  'indices:', res['phys_indices'],
                  'placeholders:', res['phys_placeholders'])
            print('   reached logical-device loop:', res['reached_logical'])
