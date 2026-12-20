"""The part of DLFS_OPEN (dlfs.c, stored 0xa9b584bc to 0xa9b58718) that decides whether a card file is authenticated,
run as it is with its three inputs answered by the script (seventh round).

Inputs: the word at 0xc07937a8 (1 in the image; no instruction that writes it was found), the hardware query
0xa98cd258(3, &auth_en) (secboot_qdi.c: a call into the secure-boot driver, «Return value from
secboot_qdi_is_auth_enabled»), and the verdict of 0xa98ccf20 (the authentication of the hash segment; 0x2ecb770 = good).
On a bad verdict the code looks for the EFS file /nv/item_files/msf/dlfs_img_verify_err_fatal (0xa992cf3c).
None of the three is computed here: this run shows what the vendor code does with each answer, not what a phone answers.
usage: dlfs_dec.py    -> out2/dlfs_dec.txt"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
S = str(_paths.SCRATCH)
SPV, SCR = 0x20000000, 0x52000000
out = []
def P(s=''): print(s, flush=True); out.append(s)
def case(name, flag, auth_en, verdict, efs_file, query_ret=0):
    e = Emu(S + '/emu/seg', IMAGE); ev = []
    try:
        def q(r, regs): ev.append('hardware Auth_EN query(%d) -> %d, value %s' % (regs[0], query_ret, auth_en)); r.e.write(regs[1], struct.pack('<I', auth_en or 0)); return query_ret
        def v(r, regs): ev.append('authentication called (hash segment %#x, %d bytes) -> %#x' % (regs[1], regs[2], verdict)); return verdict
        def st(r, regs): ev.append('looks for %s -> %s' % (r.e.mem(regs[0], 48).split(b'\0')[0].decode(), 'present' if efs_file else 'absent')); return 0 if efs_file else 0xffffffff
        def cl(r, regs): ev.append('handle %d closed' % regs[0]); return 0
        stubs = {0xa981d938: ('digest size', 0x30), 0xa98176bc: ('malloc', lambda r, regs: r.alloc(regs[0])), 0xa97b8798: ('memset', 0), 0xa98cd258: ('auth_en', q), 0xa98ccf20: ('auth', v),
                 0xa992cf3c: ('efs stat', st), 0xa981ed94: ('free', 0), 0xa97bb978: ('msg', 0), 0xa97bb980: ('msg', 0), 0xa97bbb28: ('msg', 0), 0xa9b58728: ('close', cl), 0xa9d045c0: ('seek to start', 0),
                 0xa9849424: ('fatal', 0), 0xa9b58718: ('stop', 0)}
        r = Runner(e, stubs, verbose=False)
        e.write(0xc07937a8, struct.pack('<I', flag)); e.write(SCR, b'\0' * 0x400)
        for reg, val in ((18, 0), (23, SCR), (24, SCR + 0x10), (26, 0), (27, 0), (16, 0), (17, 0), (19, 0x1a80), (20, 0), (21, SCR + 0x200), (22, 0)): e.setreg(reg, val)
        try:
            r.call(0xa9b584bc, [], sp=SPV, max_steps=20000); res = e.reg(18); res = 'returns %d (%s)' % (res - (1 << 32) if res >> 31 else res, 'card not opened' if res >> 31 else 'card opened, handle %d' % res)
        except RuntimeError as ex: res = 'STOPPED: ' + str(ex)[:160]
        msgs = [m[0][1].strip() for m in r.msgs]
        P('%-58s %s' % (name, res)); [P('      ' + x) for x in ev]; P('      messages: %s' % msgs)
    finally: e.close()
load_qdb(S + '/work/qdb-cn.txt')
case('1. word 0xc07937a8 = 0', 0, 1, 0, False)
case('2. word = 1, hardware says Auth_EN = 0', 1, 0, 0, False)
case('3. word = 1, Auth_EN = 1, verdict good', 1, 1, 0x2ecb770, False)
case('4. word = 1, Auth_EN = 1, verdict bad, EFS file absent', 1, 1, 0x1234, False)
case('5. word = 1, Auth_EN = 1, verdict bad, EFS file present', 1, 1, 0x1234, True)
case('6. word = 1, the hardware query itself fails', 1, None, 0, False, query_ret=1)
open(S + '/out2/dlfs_dec.txt', 'w').write('\n'.join(out) + '\n')
