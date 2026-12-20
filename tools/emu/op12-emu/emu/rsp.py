"""Minimal gdb remote client and qemu-system-hexagon launcher for running isolated modem functions."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json, os, socket, struct, subprocess, time
K = 0x13b70000            # stored-view address + K = run address of the decompressed image
CLADE = str(_paths.SCRATCH / 'clade')
IMAGE = os.environ.get('OP12_HIGH', str(_paths.REPO) + '/out/op12-emu/clade/op12-high.bin')   # CLADE high lines, run address 0xd8000000
LOW = os.environ.get('OP12_LOW', str(_paths.REPO) + '/out/op12-emu/clade/op12-low.bin')       # CLADE low-priority lines, run address 0xdc000000
class Emu:
    _next = [27432]
    def __init__(self, segdir, image, port=None, cpu='v73'):
        import socket as _s
        if port is None:
            t = _s.socket(); t.bind(('127.0.0.1', 0)); port = t.getsockname()[1]; t.close()
        segs = json.load(open(segdir + '/segs.json'))
        cmd = ['qemu-system-hexagon', '-machine', 'V66G_1024', '-cpu', cpu, '-display', 'none', '-S', '-gdb', 'tcp:127.0.0.1:%d' % port]
        for name, va, _ in segs: cmd += ['-device', 'loader,file=%s,addr=0x%x,force-raw=on' % (name, va)]
        cmd += ['-device', 'loader,file=%s,addr=0xd8000000,force-raw=on' % image]
        if LOW and os.path.exists(LOW): cmd += ['-device', 'loader,file=%s,addr=0xdc000000,force-raw=on' % LOW]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try: self.s = socket.create_connection(('127.0.0.1', port)); break
            except OSError:
                time.sleep(0.2)
                if self.proc.poll() is not None: raise RuntimeError(self.proc.stdout.read().decode())
        self.s.settimeout(120); self.buf = b''
        self.cmd('qSupported')
    def close(self):
        try: self.s.close()
        finally:
            self.proc.kill(); self.proc.wait()
    def _recv(self):
        while True:
            while b'$' not in self.buf or b'#' not in self.buf[self.buf.index(b'$'):] or len(self.buf) < self.buf.index(b'#', self.buf.index(b'$')) + 3:
                chunk = self.s.recv(65536)
                if not chunk: raise RuntimeError('qemu closed the connection')
                self.buf += chunk
            a = self.buf.index(b'$'); b = self.buf.index(b'#', a); pkt = self.buf[a + 1:b]; self.buf = self.buf[b + 3:]
            self.s.sendall(b'+'); return pkt.decode('latin1')
    def cmd(self, text):
        data = text.encode('latin1'); self.s.sendall(b'$' + data + b'#' + b'%02x' % (sum(data) & 0xFF)); return self._recv()
    def reg(self, n): return struct.unpack('<I', bytes.fromhex(self.cmd('p%x' % n)))[0]
    def setreg(self, n, v): assert self.cmd('P%x=%s' % (n, struct.pack('<I', v & 0xFFFFFFFF).hex())) == 'OK'
    def mem(self, addr, size):
        out = b''
        while size:
            n = min(size, 0x800); out += bytes.fromhex(self.cmd('m%x,%x' % (addr, n))); addr += n; size -= n
        return out
    def write(self, addr, data):
        for i in range(0, len(data), 0x400):
            chunk = data[i:i + 0x400]; assert self.cmd('M%x,%x:%s' % (addr + i, len(chunk), chunk.hex())) == 'OK'
    def bp(self, addr): assert self.cmd('Z0,%x,4' % addr) == 'OK'
    def step(self): return self.cmd('s')
    def cont(self): return self.cmd('c')
PC, GP, SP, LR = 41, 43, 29, 31
