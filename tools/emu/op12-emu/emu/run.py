"""Run one modem function in isolation, single-stepping. Named addresses are replaced by stubs; the rest runs as is."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections
sys.path.insert(0, __import__('os').path.dirname(__file__))
from rsp import *
QDB = {}
def load_qdb(path):
    for l in open(path, encoding='utf-8', errors='replace'):
        p = l.rstrip('\n').split(':', 5)
        if p[0].isdigit() and len(p) > 5: QDB[int(p[0])] = (p[4], p[5][:160])
NATIVE = [(0xc4490000, 0xc6b32000), (0xc8490000, 0xc97e1400), (0xa8f90000, 0xa9023000), (0xa92c0000, 0xa9d3e000)]      # CLADE high lines, CLADE low lines (run 0xdc000000), the common-code segment at 0xbcb00000, plain code
class Done(Exception): pass
class Runner:
    def __init__(self, emu, stubs, gp=0xc445f000, heap=0x40100000, verbose=True):
        self.watch = None; self._seen = {}; self.hits = []
        self.e = emu; self.stubs = stubs; self.gp = gp; self.heap = heap; self.log = []; self.verbose = verbose; self.msgs = []
        emu.write(0x1000, bytes.fromhex('00c0007f'))
    def alloc(self, size):
        p = self.heap; self.heap += (size + 0x1F) & ~0xF
        if not hasattr(self, 'sizes'): self.sizes = {}
        self.sizes[p] = size; return p
    def realloc(self, old, size):
        p = self.alloc(size); n = min(getattr(self, 'sizes', {}).get(old, 0), size)
        if old and n: self.e.write(p, self.e.mem(old, n))
        return p
    def call(self, stored, args, sp=0x20000000, max_steps=3000000):
        e = self.e
        for i, a in enumerate(args): e.setreg(i, a)
        e.setreg(SP, sp); e.setreg(30, sp); e.setreg(LR, 0x1000); e.setreg(GP, self.gp); e.setreg(PC, stored + K)
        steps = 0; hist = collections.deque(maxlen=40); prev = 0
        while steps < max_steps:
            pc = e.reg(PC)
            if pc == 0x1000: return e.reg(0), steps
            spc = (pc - K) & 0xFFFFFFFF
            if not (0 <= pc - prev <= 0x20): hist.append(spc)
            prev = pc
            if spc in self.stubs and self.stubs[spc][0] == 'probe':          # look at the registers and let the vendor code run on
                if getattr(self, '_probed', None) != (spc, steps): self.stubs[spc][1](self, [e.reg(i) for i in range(6)]); self._probed = (spc, steps)
            elif spc in self.stubs:
                h = self.stubs[spc]
                if h[0] == 'msg' and getattr(self, 'quiet_msgs', False):
                    lr = e.reg(LR); e.setreg(0, 0); e.setreg(PC, lr); prev = lr; continue
                lr = e.reg(LR); r = [e.reg(i) for i in range(6)]
                if h[0] == 'stop': return e.reg(0), steps          # leave a function part-way (used to run a section of a larger routine)
                if h[0] == 'fatal': raise RuntimeError('vendor code called its fatal-error routine from %08x, r0=%x; last jumps: %s' % ((lr - K) & 0xFFFFFFFF, r[0], ' '.join('%08x' % x for x in hist)))
                name, ret = h[0], (h[1](self, r) if callable(h[1]) else h[1])
                note = ''
                if name == 'msg':
                    for v in [lr] + [x for x in r[:2] if x > 0x10000]:
                        if v in QDB and QDB[v][1].strip():
                            note = ' [%s] %s' % QDB[v]; self.msgs.append((QDB[v], (r[1:6] if v == lr else r[2:6]) + list(struct.unpack('<8I', e.mem(e.reg(SP), 32))))); break
                self.log.append((spc, name, r, ret))
                if self.verbose and (name != 'msg' or note): print('   %s %08x from %08x r0-3=%s -> %x%s' % (name, spc, (lr - K) & 0xFFFFFFFF, ' '.join('%x' % x for x in r[:4]), ret, note))
                e.setreg(0, ret); e.setreg(PC, lr); prev = lr; continue
            if not any(a <= spc < b for a, b in NATIVE):
                raise RuntimeError('left the image at %08x (run address %08x); last jumps: %s' % (spc, pc, ' '.join('%08x' % h for h in hist)))
            e.step(); steps += 1
            if getattr(self, 'watch', None):
                for wa, wn in self.watch:
                    now = e.mem(wa, wn)
                    if now != self._seen.get(wa, b'\0' * wn): self.hits.append((spc, wa, self._seen.get(wa, b'\0' * wn), now, e.reg(LR))); self._seen[wa] = now
        raise RuntimeError('step limit, pc=%08x; last jumps: %s' % (spc, ' '.join('%08x' % h for h in hist)))
