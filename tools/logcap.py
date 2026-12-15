#!/usr/bin/env python3
"""Capture selected diag log codes over the TCP relay into a DLF file.
  logcap.py <out.dlf> <seconds> [hexcode ...]   (default codes: b0cd b0c0)
Only changes the log mask (cleared again at the end)."""
import sys, time, threading, collections
from qcsuper.inputs.tcp_connector import TcpConnector
from qcsuper.modules._enable_log_mixin import EnableLogMixin

out, secs = sys.argv[1], float(sys.argv[2])
codes = {int(c, 16) for c in (sys.argv[3:] or ['b0cd', 'b0c0'])}
d = TcpConnector('127.0.0.1:2501')
f = open(out, 'wb')
cnt = collections.Counter()


class Cap(EnableLogMixin):
    def __init__(self, di):
        self.diag_input = di
        self.limit_registered_logs = codes

    def on_log(self, log_type, payload, header, ts):
        if log_type in codes:
            f.write(header + payload); f.flush()
            cnt[log_type] += 1

    def on_init(self):
        super().on_init()
        print('logging on', [hex(c) for c in codes], flush=True)
        t0 = time.time()
        while time.time() - t0 < secs:
            time.sleep(5)
            print(int(time.time() - t0), {hex(k): v for k, v in cnt.items()}, flush=True)
        self.on_deinit()
        print('mask cleared', flush=True)
        with d.shutdown_event:
            d.shutdown_event.notify()


d.add_module(Cap(d))
try:
    d.run()
finally:
    d.dispose()
    f.close()
    print('DONE', {hex(k): v for k, v in cnt.items()})
