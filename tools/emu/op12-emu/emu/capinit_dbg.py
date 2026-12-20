import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct
from capinit import *
e, r, tabs, info = setup(sys.argv[1])
try:
    def p_entry(r_, regs): print('  0xc63adc7c: r1=%x list base r2=%x band-1 r3=%d type r4=%d table r5=%x -> count %d ptr %x' % (regs[1], regs[2], regs[3], regs[4], regs[5], *struct.unpack('<II', e.mem(regs[5], 8))))
    def p_chk(r_, regs): print('     check: element value r26=%d, table count r4=%d' % (e.reg(26), regs[4]))
    def p_ae(r_, regs): print('  0xc63ae0b4: index struct r2=%x (first byte %d) table r3=%x type r4=%d r5=%x' % (regs[2], e.mem(regs[2], 1)[0], regs[3], regs[4], regs[5]))
    def p_af(r_, regs): print('  0xc63aef80: r2=%x r3=%x; RF table copy +0x5c..+0x64: %s' % (regs[2], regs[3], e.mem(0xc37004b0 + 0x5c, 8).hex()))
    r.stubs[0xc63adc7c] = ('probe', p_entry); r.stubs[0xc63add9c] = ('probe', p_chk); r.stubs[0xc63ae0b4] = ('probe', p_ae); r.stubs[0xc63aef80] = ('probe', p_af)
    try: print('refresh', refresh(e, r)[:2])
    except RuntimeError as ex: print('STOPPED', str(ex)[:160])
finally: e.close()
