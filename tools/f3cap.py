#!/usr/bin/env python3
"""Record modem F3 / QSH trace messages over the TCP relay (127.0.0.1:2501).

  f3cap.py <out.f3raw> <seconds> [--restart-at SEC] [--qsh]
  f3cap.py --qsh-off                 only send the empty QSH-trace maskset (disarm) and exit

- Turns every SSID's runtime message mask fully on with DIAG_EXT_MSG_CONFIG_F sub 5
  (set all), records every message-type packet, then sets them all back to 0. On this
  phone the masks read back as all 0 before capture (2026-12-15), so 0 is the original state.
- --restart-at: after SEC seconds, run /data/local/tmp/mss_restart.sh on the phone (push
  tools/mss_restart.sh there first; it is started detached
  over adb), so the RF card load at modem start-up is inside the capture.
- Output: repeated records of <double host_time><uint32 len><unframed diag packet>.
  Decode with f3decode.py and the modem's qdsp6m.qdb.
- --qsh: also arm the QSH-trace plane (0x9D), RF client only. Wire layout as in kismetwireless/kismet
  capture_cell_diag/diag_config.c: 0x4B subsys 0x44 cmd 0x9001, u32 arg_count (3+N),
  u32 1, u32 1, u32 N, then N x (u16 client id, u16 level) in ascending id order;
  reply 4B 44 01 90 <u32 status>, 0 = accepted. N = 0 disarms. kismet warns the arm
  latches across reboots, so it is always disarmed at the end (or with --qsh-off).
Changes only message masks; log masks and event reporting are left as they are.
"""
import struct
import subprocess
import sys
import threading
import time
from struct import pack, unpack_from

from qcsuper.inputs.tcp_connector import TcpConnector
from qcsuper.protocol.messages import DIAG_EXT_MSG_CONFIG_F, DIAG_SUBSYS_CMD_F

MSG_OPCODES = {0x1F, 0x79, 0x7E, 0x92, 0x99, 0x9C, 0x9D}

QSH_ONLY_OFF = sys.argv[1:2] == ['--qsh-off']
out_path, secs = (sys.argv[1], float(sys.argv[2])) if not QSH_ONLY_OFF else ('/dev/null', 0)
use_qsh = '--qsh' in sys.argv
restart_at = None
if '--restart-at' in sys.argv:
    restart_at = float(sys.argv[sys.argv.index('--restart-at') + 1])

d = TcpConnector('127.0.0.1:2501')
f = open(out_path, 'wb')
lock = threading.Lock()
counts = {}

orig_dispatch = d.dispatch_received_diag_packet


def dispatch(pkt):
    op = pkt[0]
    if op == 0x98 and len(pkt) > 8:      # DIAG_MULTI_RADIO_CMD_F wrapper
        inner = pkt[8:]
        if inner and inner[0] in MSG_OPCODES:
            pkt = inner
            op = pkt[0]
    if op in MSG_OPCODES:
        with lock:
            f.write(pack('<dI', time.time(), len(pkt)) + pkt)
            counts[op] = counts.get(op, 0) + 1
        return
    orig_dispatch(pkt)


d.dispatch_received_diag_packet = dispatch


def cfg(body):
    op, p = d.send_recv(DIAG_EXT_MSG_CONFIG_F, body, accept_error=True)
    if op != DIAG_EXT_MSG_CONFIG_F:
        raise IOError('ext msg config: opcode %r %r' % (op, p[:20]))
    return p


def set_all(mask):
    """Sub 5, SET_ALL_RT_MASKS: <cmd><sub><status><pad><uint32 rt_mask> (Linux diag_masks.c layout)."""
    p = cfg(pack('<BBBI', 0x05, 0, 0, mask))
    return p.hex()


def qsh_set(pairs):
    body = pack('<BHIIII', 0x44, 0x9001, 3 + len(pairs), 1, 1, len(pairs))
    body += b''.join(pack('<HH', i, lv) for i, lv in pairs)
    op, p = d.send_recv(DIAG_SUBSYS_CMD_F, body, accept_error=True)
    if op != DIAG_SUBSYS_CMD_F or len(p) < 7:
        return None, 'opcode %r %s' % (op, p[:16].hex())
    return unpack_from('<I', p, 3)[0], p[:16].hex()


def qsh_arm():
    # 2026-12-15, on this modem: client 0x49 is RF (found by arming one id at a time and decoding
    # the 0x9D tags). Arming ids 1-127 at 0xFFFF made the modem crash-loop right after a
    # restart, so only RF is armed.
    for name, pairs in (('RF 0x49, level 0xFFFF', [(0x49, 0xFFFF)]),):
        st, raw = qsh_set(pairs)
        print('qsh arm %s: status %r %s' % (name, st, raw), flush=True)
        if st == 0:
            return True
    return False


class Cap:
    def __init__(self, di):
        self.diag_input = di
        self.saved = False

    def on_init(self):
        if QSH_ONLY_OFF:
            print('qsh disarm', qsh_set([]), flush=True)
            with d.shutdown_event:
                d.shutdown_event.notify()
            return
        print('message masks on', set_all(0xFFFFFFFF), flush=True)
        self.saved = True
        if use_qsh:
            self.qsh = True
            qsh_arm()
        t0 = time.time()
        restarted = False
        while time.time() - t0 < secs:
            time.sleep(1)
            el = time.time() - t0
            if restart_at is not None and not restarted and el >= restart_at:
                subprocess.run(['adb', 'shell', 'su -c "nohup setsid sh /data/local/tmp/mss_restart.sh '
                                '> /data/local/tmp/mss_restart.log 2>&1 &"'])
                print('%.0f mss_restart triggered %s' % (el, time.strftime('%H:%M:%S')), flush=True)
                restarted = True
            if int(el) % 5 == 0:
                with lock:
                    print(int(el), {hex(k): v for k, v in counts.items()}, flush=True)
        self.on_deinit()
        with d.shutdown_event:
            d.shutdown_event.notify()

    def on_deinit(self):
        if getattr(self, 'qsh', False):
            print('qsh disarm', qsh_set([]), flush=True)
            self.qsh = False
        if self.saved:
            print('message masks off', set_all(0), flush=True)
        self.saved = False


d.add_module(Cap(d))
try:
    d.run()
finally:
    d.dispose()
    f.close()
    print('DONE', {hex(k): v for k, v in counts.items()}, flush=True)
