"""Run rfc_get_pysical_device_status_from_efs (c458c5e0) with a mocked EFS item.

What it shows (docs/findings.md, thirteenth round):
  * the item path is the string at 0xbfcb1e54, "rfc/rffe_skip_check.dat" (EFS /rfc/rffe_skip_check.dat);
  * the file body is a plain byte array, each byte a 1-based physical device index;
  * the size limit is 100 bytes; larger files are rejected with the vendor error message;
  * a byte larger than the card's physical device count (argument r2) is rejected with the vendor
    message and not appended; valid bytes are passed one by one to c45aa9e4 / c45aaa30.

Run from any directory: python3 rffe_skip_file_probe.py
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()
import struct
from rsp import Emu, IMAGE
from run import Runner, load_qdb

S = str(_paths.SCRATCH)
load_qdb(S + '/work/qdb-cn.txt')
SP = 0x20000000
LOG_STUBS = {a: ('msg', 0) for a in (
    0xc4490200, 0xc4490208, 0xc4490640, 0xc449296c, 0xc4491780, 0xc44920b4, 0xc449009c,
    0xc4491ad0, 0xc449ec74, 0xc44902fc, 0xc4497320, 0xc44901c8, 0xc44901dc, 0xc4490094,
)}


def run(body, label):
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        stubs = dict(LOG_STUBS)

        def efsget(r, regs):
            # mocked EFS get fills the size word of the descriptor at r1
            r.e.write(regs[1] + 0xc, struct.pack('<H', len(body)))
            return 0

        stubs[0xc4506420] = ('efsget', efsget)
        stubs[0xc4586354] = ('alloc', lambda r, regs: r.alloc(max(1, regs[0])))
        stubs[0xc4490e4c] = ('memset', lambda r, regs: (r.e.write(
            regs[0], bytes([regs[1] & 0xff]) * regs[2]) if regs[2] else 0, regs[0])[1])
        stubs[0xc452006c] = ('efsread', lambda r, regs: (r.e.write(regs[1], body[:regs[2]]), 0)[1])
        values = []

        def vec(r, regs):
            values.append(r.e.mem(regs[2], 1)[0])
            return 0

        stubs[0xc45aa9e4] = ('vec1', vec)
        stubs[0xc45aaa30] = ('vec2', vec)
        r = Runner(e, stubs, verbose=False)
        ret, steps = r.call(0xc458c5e0, [0, 0x1fffff00, 31, 0x1fffff40], sp=SP, max_steps=60000)
        msgs = [m[0][1].split('|')[-1].strip()[:70] for m in r.msgs]
        print(f'{label}: bytes={body[:8].hex()}{"..." if len(body) > 8 else ""} size={len(body)} '
              f'ret={ret} steps={steps} appended={values[:12]}'
              f'{"..." if len(values) > 12 else ""} messages={msgs[:2]}')
    finally:
        e.close()


if __name__ == '__main__':
    run(b'', 'empty')
    run(bytes([1, 2, 3]), 'indices 1,2,3')
    run(bytes([40]), 'index 40 > count 31')
    run(bytes(range(1, 101)), '100 bytes')
    run(bytes(range(1, 102)), '101 bytes over the limit')
