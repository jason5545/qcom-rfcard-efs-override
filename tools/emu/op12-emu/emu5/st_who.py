"""Who writes the three masks P+0x178/0x198/0x1b8 in 0xc63d2b70: the last 40 jumps before each write."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections
from boot2 import *
e, r, tabs, info = boot2(sys.argv[1])
try:
    e.write(FLAGS, b'\x01\x01\x01' + b'\0' * 13); r._probed = None
    PB, = struct.unpack('<I', e.mem(D + 0x1344, 4))
    r.call(0xc63b5ce4, [0, C, FLAGS], sp=SP, max_steps=100000000)
    for i, a in enumerate([0, C]): e.setreg(i, a)
    e.setreg(SP, 0x20000000); e.setreg(30, 0x20000000); e.setreg(LR, 0x1000); e.setreg(GP, r.gp); e.setreg(PC, 0xc63d2b70 + K)
    prev = 0; steps = 0; hist = collections.deque(maxlen=60); seen = {o: e.mem(PB + o, 0x20) for o in (0x178, 0x198, 0x1b8)}
    while steps < 400000:
        pc = e.reg(PC)
        if pc == 0x1000: break
        spc = (pc - K) & 0xffffffff
        if not (0 <= pc - prev <= 0x20): hist.append(spc)
        prev = pc
        if spc in r.stubs and r.stubs[spc][0] != 'probe':
            h = r.stubs[spc]; lr = e.reg(LR); regs = [e.reg(i) for i in range(6)]
            ret = h[1](r, regs) if callable(h[1]) else h[1]; hist.append('%s(%08x)=%x' % (h[0], spc, ret)); e.setreg(0, ret); e.setreg(PC, lr); prev = lr; continue
        if (spc & 0xfff00000) == 0xa8f00000 or 0xc63c0000 <= spc < 0xc6400000:
            pass
        e.step(); steps += 1
        if steps % 1 == 0 and (0xa8fa3800 <= spc < 0xa8fa3a00):
            for o in seen:
                now = e.mem(PB + o, 0x20)
                if now != seen[o]:
                    seen[o] = now; print('P+0x%x written at step %d pc %08x; r0-5 %s; jumps: %s' % (o, steps, spc, ' '.join('%x' % e.reg(i) for i in range(6)), ' '.join(x if isinstance(x, str) else '%08x' % x for x in list(hist)[-45:])))
    print('steps', steps)
finally: e.close()
