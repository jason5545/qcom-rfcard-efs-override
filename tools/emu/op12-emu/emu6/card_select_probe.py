"""Run two vendor routines used by stock-card selection and the RFFE scan.

1. c4a9dfdc(hwid, fsid, bid, out): the firmware's card filename selector.
   With fsid = bid = 0 it maps a known hwid to its fixed "<hwid>_0_0.mbn" name;
   with any nonzero fsid/bid it builds "%lu_%lx_%lx.mbn" instead.
   Only the EFS/log boundaries are stubbed here.

2. c4560d80: rffe_read_device_info().  When the caller's configuration word at
   +0x24 has bit 31 set, or the global byte at gp+0x29d5 is 1, it returns the
   card's AG data without calling the RFFE scan helpers (c45373f8,
   c4560a8c, c4560a98).  gp+0x29d5 is the software skip-check word read for the
   "/rfc/rffe_skip_check.dat" path.

Run from any directory: python3 card_select_probe.py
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
)}


def card_names():
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        e.write(0x1000, bytes.fromhex('00c0007f'))
        names = {}
        for hwid in (502, 503, 510, 511, 512, 513, 516, 517, 540, 541, 542, 600, 608, 820):
            got = []
            def helper(r, regs):
                got.append(regs[0])
                return 1
            stubs = dict(LOG_STUBS)
            stubs[0xc45851a8] = ('log', helper)
            stubs[0xc4496f70] = ('stop', 0)
            r = Runner(e, stubs, verbose=False)
            r.call(0xc4a9dfdc, [hwid, 0, 0, 0x5c000000], sp=SP, max_steps=100000)
            names[hwid] = e.mem(got[0], 32).split(b'\0')[0].decode()
        print('c4a9dfdc card names:', names)
    finally:
        e.close()


def rffe_skip():
    e = Emu(S + '/emu/seg', IMAGE)
    try:
        e.write(0x1000, bytes.fromhex('00c0007f'))
        cfg, o1, o2, o3, o4 = 0x5c000000, 0x5c000100, 0x5c000110, 0x5c000120, 0x5c000130
        for cfg24, gp in ((0, 0), (1, 0), (0x80000000, 0), (0, 1)):
            calls = []
            def hw(name):
                def f(r, regs):
                    calls.append(name)
                    return 0
                return f
            stubs = dict(LOG_STUBS)
            stubs.update({
                0xc45373f8: ('scan', hw('c45373f8')), 0xc4560a8c: ('scan', hw('c4560a8c')),
                0xc4560a98: ('scan', hw('c4560a98')), 0xc4498198: ('stop', 0),
            })
            e.write(cfg, b'\0' * 0x40)
            e.write(cfg + 0x1c, struct.pack('<I', 0x1111))
            e.write(cfg + 0x20, struct.pack('<I', 0x2222))
            e.write(cfg + 0x24, struct.pack('<I', cfg24))
            e.write(0xc445f000 + 0x29d5, bytes([gp]))
            for a in (o1, o2, o3, o4):
                e.write(a, b'\0' * 8)
            r = Runner(e, stubs, verbose=False)
            r.call(0xc4560d80, [cfg, o1, o2, o3, o4], sp=SP, max_steps=100000)
            print('rffe_read_device_info cfg+0x24=%#010x gp+0x29d5=%d: hardware calls=%d, outputs=%s'
                  % (cfg24, gp, len(calls), [struct.unpack('<H', e.mem(a, 2))[0] for a in (o1, o2, o3, o4)]))
    finally:
        e.close()


if __name__ == '__main__':
    card_names()
    rffe_skip()
