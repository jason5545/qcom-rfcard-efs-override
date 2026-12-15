#!/usr/bin/env python3
"""Relay: phone's diag_socket_log connects to PHONE_PORT (via adb reverse),
each QCSuper client connects to CLIENT_PORT; bytes are piped both ways.
The phone connection stays up across client sessions."""
import socket, threading, sys, time

PHONE_PORT, CLIENT_PORT = 2500, 2501
log = open(sys.argv[1] if len(sys.argv) > 1 else '/dev/null', 'a')

def listen(port):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('127.0.0.1', port)); s.listen(1); return s

ps, cs = listen(PHONE_PORT), listen(CLIENT_PORT)
print('waiting phone', flush=True)
phone, _ = ps.accept(); print('phone connected', flush=True)
client = None
lock = threading.Lock()

def phone_reader():
    global client
    while True:
        d = phone.recv(65536)
        if not d:
            print('phone closed', flush=True); sys.exit(0)
        log.write(f'{time.time():.3f} P>C {len(d)}\n'); log.flush()
        with lock:
            c = client
        if c:
            try: c.sendall(d)
            except OSError: pass

threading.Thread(target=phone_reader, daemon=True).start()
while True:
    c, _ = cs.accept(); print('client connected', flush=True)
    with lock: client = c
    while True:
        try:
            d = c.recv(65536)
        except OSError:
            break
        if not d: break
        log.write(f'{time.time():.3f} C>P {len(d)}\n'); log.flush()
        phone.sendall(d)
    with lock: client = None
    print('client closed', flush=True)
