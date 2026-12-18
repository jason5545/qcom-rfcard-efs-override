#!/usr/bin/env python3
"""Read-only EFS access over QCSuper's TCP or direct USB input.

  efs_tool.py [--tcp HOST:PORT | --usb DEVICE] dump <local_dir> [root ...]
  efs_tool.py [--tcp HOST:PORT | --usb DEVICE] get  <remote> <local>
  efs_tool.py [--tcp HOST:PORT | --usb DEVICE] ls   <remote>

Read-only: only HELLO/OPENDIR/READDIR/CLOSEDIR/OPEN(O_RDONLY)/READ/CLOSE/GET/STAT.
"""
import argparse
import hashlib
import os
import traceback
from struct import pack, unpack, calcsize

import diag_connection
from qcsuper.protocol.messages import DIAG_SUBSYS_CMD_F
from qcsuper.protocol.subsystems import DIAG_SUBSYS_FS
from qcsuper.protocol.efs2 import *

SUB = DIAG_SUBSYS_FS
S_IFMT, S_IFDIR, S_IFREG, S_IFLNK, S_IFITM = 0o170000, 0o040000, 0o100000, 0o120000, 0o160000


class Efs:
    def __init__(self, d):
        self.d = d

    def req(self, cmd, body):
        op, p = self.d.send_recv(DIAG_SUBSYS_CMD_F, pack('<BH', SUB, cmd) + body, accept_error=True)
        if op != DIAG_SUBSYS_CMD_F:
            raise IOError('diag opcode %r payload %r' % (op, p[:40]))
        return p

    def hello(self):
        self.req(EFS2_DIAG_HELLO, pack('<6I3II', *([0x100000] * 6), 1, 1, 1, 0xFFFFFFFF))

    def listdir(self, path):
        p = self.req(EFS2_DIAG_OPENDIR, path.encode('latin1') + b'\0')
        _, _, fd, err = unpack('<BHIi', p)
        if err:
            raise IOError('opendir %s errno %d' % (path, err))
        out, seq = [], 1
        try:
            while True:
                p = self.req(EFS2_DIAG_READDIR, pack('<Ii', fd, seq))
                st = '<BHI8i'
                (_, _, _, seq, err, etype, mode, size, at, mt, ct) = unpack(st, p[:calcsize(st)])
                name = p[calcsize(st):].split(b'\0')[0].decode('latin1')
                if err:
                    raise IOError('readdir %s errno %d' % (path, err))
                if not name:
                    break
                out.append((name, etype, mode, size, mt))
                seq += 1
        finally:
            self.req(EFS2_DIAG_CLOSEDIR, pack('<I', fd))
        return out

    def read_file(self, path):
        p = self.req(EFS2_DIAG_OPEN, pack('<ii', 0, 0) + path.encode('latin1') + b'\0')
        _, _, fd, err = unpack('<BHIi', p)
        if err:
            raise IOError('open errno %d' % err)
        buf = b''
        try:
            while True:
                p = self.req(EFS2_DIAG_READ, pack('<iII', fd, 1024, len(buf)))
                st = '<BHiIii'
                (_, _, _, off, n, err) = unpack(st, p[:calcsize(st)])
                if err:
                    raise IOError('read errno %d' % err)
                data = p[calcsize(st):]
                buf += data
                if len(data) < 1024:
                    break
        finally:
            self.req(EFS2_DIAG_CLOSE, pack('<i', fd))
        return buf

    def get_item(self, path, size=1024):
        pb = path.encode('latin1') + b'\0'
        p = self.req(EFS2_DIAG_GET, pack('<IIH', size, len(pb), 1) + pb)
        st = '<BHiiH'
        (_, _, n, err, seq) = unpack(st, p[:calcsize(st)])
        if err:
            raise IOError('get errno %d' % err)
        return p[calcsize(st):calcsize(st) + n]

    def read_any(self, path, mode, size=1024):
        if mode & S_IFMT == S_IFITM:
            return self.get_item(path, size)
        return self.read_file(path)


def run(fn, hello=True, diag_input=None):
    d = diag_input or diag_connection.create()
    result = {}

    class M:
        def on_init(self):
            try:
                e = Efs(d)
                if hello:
                    e.hello()
                result["value"] = fn(e)
            except BaseException as error:
                result["error"] = error
                traceback.print_exc()
            finally:
                with d.shutdown_event:
                    d.shutdown_event.notify()

    d.add_module(M())
    try:
        d.run()
    finally:
        d.dispose()
    if "error" in result:
        error = result["error"]
        if isinstance(error, SystemExit):
            raise RuntimeError(f"diag operation ended before completion (exit {error.code})") from error
        raise error
    if "value" not in result:
        raise RuntimeError("diag input ended before the EFS operation ran")
    return result["value"]


def cmd_dump(local, roots, diag_input=None):
    os.makedirs(local, exist_ok=True)
    man = open(os.path.join(local, 'manifest.tsv'), 'w')
    errs = open(os.path.join(local, 'errors.txt'), 'w')
    stats = {'files': 0, 'bytes': 0, 'errors': 0}

    def walk(e, path):
        try:
            entries = e.listdir(path)
        except Exception as ex:
            errs.write('%s\tLISTDIR\t%s\n' % (path, ex)); stats['errors'] += 1
            return
        for name, etype, mode, size, mt in entries:
            if name in ('.', '..'):
                continue
            rp = (path.rstrip('/') + '/' + name)
            kind = mode & S_IFMT
            if kind == S_IFDIR:
                man.write('%s\tdir\t%o\t\t\t\n' % (rp, mode))
                walk(e, rp)
            elif kind == S_IFLNK:
                man.write('%s\tlink\t%o\t\t\t\n' % (rp, mode))
            else:
                try:
                    data = e.read_any(rp, mode, size)
                except Exception as ex:
                    errs.write('%s\tREAD\t%s\n' % (rp, ex)); stats['errors'] += 1
                    man.write('%s\t%s\t%o\t%d\t\tERROR\n' % (rp, 'item' if kind == S_IFITM else 'file', mode, size))
                    continue
                lp = os.path.join(local, 'efs' + rp)
                os.makedirs(os.path.dirname(lp), exist_ok=True)
                open(lp, 'wb').write(data)
                ok = 'OK' if len(data) == size else 'SIZE_MISMATCH(%d)' % len(data)
                man.write('%s\t%s\t%o\t%d\t%s\t%s\n' % (rp, 'item' if kind == S_IFITM else 'file', mode, size,
                                                     hashlib.sha256(data).hexdigest(), ok))
                stats['files'] += 1; stats['bytes'] += len(data)
                if stats['files'] % 200 == 0:
                    print('..', stats, flush=True)
            man.flush()

    def go(e):
        for r in roots:
            walk(e, r)
    run(go, diag_input=diag_input)
    man.close(); errs.close()
    print('DONE', stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    diag_connection.add_arguments(parser)
    commands = parser.add_subparsers(dest="command", required=True)

    dump = commands.add_parser("dump", help="recursive read-only dump + manifest.tsv")
    dump.add_argument("local")
    dump.add_argument("roots", nargs="*", default=["/"])

    get = commands.add_parser("get", help="read one remote file")
    get.add_argument("remote")
    get.add_argument("local")

    ls = commands.add_parser("ls", help="list a remote directory")
    ls.add_argument("remote")

    args = parser.parse_args()
    diag_input = diag_connection.from_args(args)
    if args.command == "dump":
        cmd_dump(args.local, args.roots or ["/"], diag_input)
    elif args.command == "get":
        def g(e):
            info, sz = None, 1024
            parent, name = os.path.split(args.remote)
            for n, et, mode, size, mt in e.listdir(parent or "/"):
                if n == name:
                    info, sz = mode, size
            data = e.read_any(args.remote, info or S_IFREG, sz)
            with open(args.local, "wb") as stream:
                stream.write(data)
            print(len(data), "bytes")

        run(g, diag_input=diag_input)
    elif args.command == "ls":
        def l(e):
            for n, et, mode, size, mt in e.listdir(args.remote):
                print("%o\t%d\t%s" % (mode, size, n))

        run(l, diag_input=diag_input)


if __name__ == "__main__":
    main()
