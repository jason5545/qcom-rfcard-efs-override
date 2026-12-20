"""The two capability encoders the handler around 0xc5e83900 calls, on top of seq5.run (boot2, [string file],
refresh, evaluation, hand-set request, wrapper):
  UE-MRDC-Capability: 0xc63f0288(sub, r1, C, &{length, pointer}, r4, 0, [stack] pointer, byte)   (PDU 0x27)
  UE-NR-Capability:   0xc63ef5a0(sub, r1, C, &{length, pointer}, r4, r5, [stack] pointer, pointer, byte)   (PDU 0x29)
usage: enc_run.py <hwid> [string file] [--r1 N] [-v]   -> out2/enc-<tag>.txt, out2/enc-<tag>-mrdc.bin / -nr.bin"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, os, json
import seq5
from seq5 import *
args = [a for a in sys.argv[1:] if not a.startswith('-')]
r1 = int(sys.argv[sys.argv.index('--r1') + 1], 0) if '--r1' in sys.argv else 0
if '--r1' in sys.argv: args = [a for a in args if a != sys.argv[sys.argv.index('--r1') + 1]]
hwid = args[0]; text = open(args[1], 'rb').read() if len(args) > 1 else None
tag = hwid + ('-' + os.path.basename(args[1]) if text else ''); out = []
def P(s=''): print(s, flush=True); out.append(s)
import boot2 as B2
EX = {}
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'enc_stubs.py')).read())
e, r, tabs, info, modes = seq5.run(hwid, text, log=P, extra=EX)
try:
    r.verbose = '-v' in sys.argv
    e.write(0xc3908266, b'\x01'); P('byte 0xc3908266 set to 1 by hand (0xc64ffb18 reads it; an assertion in the MRDC encoder at 0xc65787b8 needs 1; meaning not read)')
    OUT, OUT2, ST = 0x5e000000, 0x5e001000, SP
    # log of calls that go from NR RRC code (0xc5e70000..0xc6700000) into code below it (LTE RRC and others), stand-ins excluded
    BOUND = []; _reg = e.reg; _st = {'prev': 0}
    def reg(n):
        v = _reg(n)
        if n == PC:
            s_ = (v - K) & 0xffffffff
            if 0xc4490000 <= s_ < 0xc5e70000 and 0xc5e70000 <= _st['prev'] < 0xc6700000 and s_ not in r.stubs: BOUND.append('%08x -> %08x (r0-3 %s)' % (_st['prev'], s_, ' '.join('%x' % _reg(i) for i in range(4))))
            _st['prev'] = s_
        return v
    e.reg = reg
    for name, fn, a in (('UE-MRDC-Capability', 0xc63f0288, [0, r1, C, OUT, 0, 0]), ('UE-NR-Capability', 0xc63ef5a0, [0, r1, C, OUT, 0, 0])):
        e.write(OUT, b'\0' * 0x100); e.write(OUT2, b'\0' * 0x100); e.write(ST, struct.pack('<4I', OUT2, OUT2 + 0x40, OUT2 + 0x80, 0)); n0 = len(r.msgs); l0 = len(r.log); r._probed = None
        try:
            ret, n = r.call(fn, a, sp=ST, max_steps=400000000)
            ln, ptr = struct.unpack('<II', e.mem(OUT, 8)); P('%s 0x%08x: returned %d after %d instructions; length %d, pointer %08x' % (name, fn, ret, n, ln, ptr))
            if ptr and 0 < ln < 0x20000:
                data = e.mem(ptr, ln); open(S + '/out2/enc-%s-%s.bin' % (tag, 'mrdc' if fn == 0xc63f0288 else 'nr'), 'wb').write(data); P('   encoded bytes: %s' % data.hex())
        except RuntimeError as ex: P('%s 0x%08x STOPPED: %s' % (name, fn, str(ex)[:1500]))
        P('   messages (last 12 with text): %s' % [(m[0][1].strip(': ')[:110], ['%x' % x for x in m[1][:6]]) for m in r.msgs[n0:] if m[0][1].strip(': ')][-12:])
        st = {}
        for spc, nm, regs, ret_ in r.log[l0:]:
            if nm not in ('msg', 'malloc', 'free', 'lock', 'unlock', 'ctx', 'subid', 'new', 'alloc', 'delete', 'realloc'): st['%08x %s' % (spc, nm[:50])] = st.get('%08x %s' % (spc, nm[:50]), 0) + 1
        P('   stand-ins used: %s' % st); P('   last calls out of NR RRC code: %s' % BOUND[-8:]); del BOUND[:]
finally:
    e.close(); open(S + '/out2/enc-%s.txt' % tag, 'w').write('\n'.join(out) + '\n')
