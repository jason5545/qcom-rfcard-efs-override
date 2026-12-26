"""The Auth_EN query itself, run as it is (0xa98cd258, the function DLFS_OPEN calls with (3, &auth_en)),
plus DLFS_OPEN end-to-end with the real query in place of the earlier stub (12/26 follow-up to the boot recording).

Static reading (seg19 disassembly) says the query path thunk -> 0xa98d1938 only reads bit 5 of the
word at 0xb01c8604 (twice, consistency-checked), returns a magic on success, and contains no message
calls; the QSR4 message «Return value from secboot_qdi_is_auth_enabled is %d» lives in the QDI server
wrapper at 0xbd1eca94-0xbd1ecaf0, which DLFS does not use. This run verifies that by execution.

The only outbound call on the query path is 0xa987d3e0 (r6 = fp1 shadow-refresh or fp2 read-mismatch
handler). fp1's chain polls QFPROM status registers (0xa1ec2000), hardware that does not exist here;
the shadow word is the script's input, so 0xa987d3e0 is the boundary stub (no-op, or a shadow flip to
exercise the consistency check). Everything else runs as it is, with all message routines counted.

usage: qdi_run.py    -> out2/secboot_qdi.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
S = str(_paths.SCRATCH)
SPV, SCR = 0x20000000, 0x52000000

def segdir():
    """segs.json from the 12/20 rounds still points at a scratchpad that no longer exists;
    rewrite it with absolute paths into emu/seg-fixed/ (under out/, ignored) and use that."""
    import json
    src = S + '/emu/seg'
    segs = json.load(open(src + '/segs.json'))
    if os.path.exists(segs[0][0]):
        return src
    fixed = src + '-fixed'
    os.makedirs(fixed, exist_ok=True)
    json.dump([[os.path.join(src, os.path.basename(n)), va, sz] for n, va, sz in segs],
              open(fixed + '/segs.json', 'w'))
    return fixed

SEG = segdir()
SHADOW = 0xb01c8604          # the word fn_inner reads; bit 5 = auth_en
out = []
def P(s=''): print(s, flush=True); out.append(s)

def make_stubs(e, ev, flip_to=None):
    def emit(r, regs):
        ev.append('EMIT (QSR4 message) from %08x, r0-3=%s' % ((r.e.reg(LR) - K) & 0xFFFFFFFF, ' '.join('%x' % x for x in regs[:4])))
        return 0
    def veneer(r, regs):
        target = r.e.reg(6)
        ev.append('veneer 0xa987d3e0, r6=%08x (%s)' % (target, {0xbd1ec7f0: 'fp1 shadow refresh', 0xbd1ec850: 'fp2 read-mismatch'}.get(target, '?')))
        if flip_to is not None:
            e.write(SHADOW, struct.pack('<I', flip_to))
            ev.append('   shadow overwritten to %#08x (simulating a fuse re-sense)' % flip_to)
        return 0
    def direct(r, regs):
        ev.append('UNEXPECTED direct call to fp1/fp2 body')
        return 0
    return {0xa97bb978: ('msg', 0), 0xa97bb980: ('msg', 0), 0xa97bbb28: ('msg', 0),
            0xa8faaa1c: ('emit', emit), 0xa9849424: ('fatal', 0),
            0xa987d3e0: ('veneer', veneer), 0xa967d7f0: ('fp1', direct), 0xa967d850: ('fp2', direct)}

def run_case(name, bit, flip_to=None, out_ptr=SCR):
    e = Emu(SEG, IMAGE); ev = []
    try:
        r = Runner(e, make_stubs(e, ev, flip_to), verbose=False)
        e.write(SHADOW, struct.pack('<I', 0x20 if bit else 0x0))
        e.write(SCR, b'\0' * 0x10)
        try:
            res, used = r.call(0xa98cd258, [3, out_ptr], sp=SPV, max_steps=20000)
            val = struct.unpack('<I', e.mem(SCR, 4))[0]
            P('%-44s ret=%d (%s), auth_en=%d, %d steps' % (name, res, {0: 'success', 1: 'failure (param error or read mismatch)'}.get(res, '?'), val, used))
        except RuntimeError as ex:
            P('%-44s STOPPED: %s' % (name, str(ex)[:150]))
        P('      events: %s' % (ev if ev else 'none'))
        P('      msgs: %s' % [m[0][1].strip() for m in r.msgs])
    finally:
        e.close()

def run_dlfs_open(name, bit, verdict):
    e = Emu(SEG, IMAGE); ev = []
    try:
        stubs = make_stubs(e, ev)
        def v(r, regs): ev.append('authentication called (hash segment %#x, %d bytes) -> %#x' % (regs[1], regs[2], verdict)); return verdict
        def st(r, regs): ev.append('looks for %s -> absent' % r.e.mem(regs[0], 48).split(b'\0')[0].decode()); return 0xffffffff
        def cl(r, regs): ev.append('handle %d closed' % regs[0]); return 0
        stubs.update({0xa981d938: ('digest size', 0x30), 0xa98176bc: ('malloc', lambda r, regs: r.alloc(regs[0])), 0xa97b8798: ('memset', 0),
                      0xa98ccf20: ('auth', v), 0xa992cf3c: ('efs stat', st), 0xa981ed94: ('free', 0),
                      0xa9b58728: ('close', cl), 0xa9d045c0: ('seek to start', 0), 0xa9b58718: ('stop', 0)})
        r = Runner(e, stubs, verbose=False)
        e.write(0xc07937a8, struct.pack('<I', 1)); e.write(SCR, b'\0' * 0x400)
        e.write(SHADOW, struct.pack('<I', 0x20 if bit else 0x0))
        for reg, val in ((18, 0), (23, SCR), (24, SCR + 0x10), (26, 0), (27, 0), (16, 0), (17, 0), (19, 0x1a80), (20, 0), (21, SCR + 0x200), (22, 0)): e.setreg(reg, val)
        try:
            r.call(0xa9b584bc, [], sp=SPV, max_steps=20000); res = e.reg(18)
            res = 'returns %d (%s)' % (res - (1 << 32) if res >> 31 else res, 'card not opened' if res >> 31 else 'card opened, handle %d' % res)
        except RuntimeError as ex: res = 'STOPPED: ' + str(ex)[:150]
        P('%s %s' % (name, res)); [P('      ' + x) for x in ev]
        P('      msgs: %s' % [m[0][1].strip() for m in r.msgs])
    finally:
        e.close()

load_qdb(S + '/work/qdb-cn.txt')
P('query 0xa98cd258(3, &auth_en) run directly, shadow word at %#x:' % SHADOW)
run_case('1. shadow bit5 = 1 (retail state)', 1)
run_case('2. shadow bit5 = 0', 0)
run_case('3. shadow flips 1 -> 0 between reads', 1, flip_to=0x0)
run_case('4. out pointer NULL', 1, out_ptr=0)
P()
P('DLFS_OPEN with the real query (word at 0xc07937a8 = 1):')
run_dlfs_open('5. bit5 = 1, authentication verdict good:', 1, 0x2ecb770)
run_dlfs_open('6. bit5 = 0, authentication would fail:', 0, 0x1234)
open(S + '/out2/secboot_qdi.txt', 'w').write('\n'.join(out) + '\n')
