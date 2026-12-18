#!/usr/bin/env python3
"""Narrow EFS write tool for the RF card override, over TCP or direct USB diag.

  efs_rw.py [--tcp HOST:PORT | --usb DEVICE] stat <remote>
  efs_rw.py [--tcp HOST:PORT | --usb DEVICE] put  <local> <remote>
  efs_rw.py [--tcp HOST:PORT | --usb DEVICE] rm   <remote>
  efs_rw.py [--tcp HOST:PORT | --usb DEVICE] sync

put writes, reads back, compares SHA-256, then syncs. rm unlinks, syncs and confirms
that the path is gone. USB defaults to EFS sync-status polling; TCP defaults to the
root adb flash-write check. --sync-confirm status also works for rootless TCP.

Only paths in ALLOWED_RE can be written or removed; rfnv calibration items (PUT_ONLY_RE) can only be overwritten. Packet layouts follow QCSuper's
efs_shell put/rm and reyzzxx/efira diag_efs.h (SYNC_NO_WAIT / SYNC_GET_STATUS).
"""
import argparse
import hashlib
import subprocess
import time
from struct import pack, unpack, unpack_from, calcsize

import diag_connection
from efs_tool import Efs, run
from qcsuper.protocol.efs2 import (EFS2_DIAG_CLOSE, EFS2_DIAG_OPEN, EFS2_DIAG_STAT,
                                   EFS2_DIAG_SYNC_GET_STATUS, EFS2_DIAG_SYNC_NO_WAIT,
                                   EFS2_DIAG_UNLINK, EFS2_DIAG_WRITE)

import re
# Only the RF card override pair (any card number), a probe file and the LTE EARFCN blacklist (u32 EARFCNs, no
# header; one file per SIM slot, absent on a stock phone) may be written or removed.
ALLOWED_RE = re.compile(r"^(/rfc/(efs_override_probe\.tmp|\d{4}_0_(res|cmn)\.dat)"
                        r"|/nv/item_files/modem/lte/rrc/efs/blacklist_freq_list(_Subscription01)?)$")
# RF calibration items (rfnv_twin_cal.py) may be overwritten, never removed: they are factory data.
PUT_ONLY_RE = re.compile(r"^/nv/item_files/rfnv/000\d{5}$")
ENOENT = 2


def check(path, put=False):
    if ALLOWED_RE.match(path) or (put and PUT_ONLY_RE.match(path)):
        return
    raise SystemExit(f"refusing to touch {path}; allowed: {ALLOWED_RE.pattern}"
                     + (f" or {PUT_ONLY_RE.pattern}" if put else f" (put only: {PUT_ONLY_RE.pattern})"))


def stat(e, path):
    p = e.req(EFS2_DIAG_STAT, path.encode("latin1") + b"\0")
    _, _, err, mode, size, nlink, at, mt, ct = unpack("<BH7i", p[:calcsize("<BH7i")])
    return err, mode, size


def write_file(e, path, data):
    p = e.req(EFS2_DIAG_OPEN, pack("<ii", 0o1101, 0o100644) + path.encode("latin1") + b"\0")
    _, _, fd, err = unpack("<BHIi", p)
    if err:
        raise IOError(f"open {path} errno {err}")
    try:
        pos = 0
        while pos < len(data):
            chunk = data[pos:pos + 512]
            p = e.req(EFS2_DIAG_WRITE, pack("<iI", fd, pos) + chunk)
            _, _, _, off, n, err = unpack("<BHiIii", p[:calcsize("<BHiIii")])
            if err or n <= 0:
                raise IOError(f"write {path} at {pos}: n={n} errno {err}")
            pos += n
    finally:
        p = e.req(EFS2_DIAG_CLOSE, pack("<i", fd))
        _, _, err = unpack("<BHi", p[:7])
        if err:
            raise IOError(f"close {path} errno {err}")


def unlink(e, path):
    p = e.req(EFS2_DIAG_UNLINK, path.encode("latin1") + b"\0")
    _, _, err = unpack("<BHi", p[:7])
    return err


def last_flash_write():
    """Last rmt_storage 'Done Write' line in dmesg: the modem flushing EFS to modemst1/2."""
    out = subprocess.run(["adb", "shell", "su -c 'dmesg | grep \"rmt_storage.*Done Write\" | tail -1'"],
                         capture_output=True, text=True).stdout.strip()
    return out


def sync(e, timeout=15, use_adb=True):
    before = last_flash_write() if use_adb else None
    p = e.req(EFS2_DIAG_SYNC_NO_WAIT, pack("<H", 0) + b"/\0")
    if len(p) < 13:
        raise IOError(f"sync: short reply {p.hex()}")
    _, _, _, token, err = unpack("<BHHIi", p[:13])
    if err == 306:
        print("sync: nothing to sync (306)")
        return True
    if err:
        raise IOError(f"sync errno {err}")

    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        if use_adb:
            after = last_flash_write()
            if after and after != before:
                print(f"sync: token {token}, flash write seen: {after}")
                return True
        else:
            p = e.req(EFS2_DIAG_SYNC_GET_STATUS, pack("<HI", 0, token) + b"/\0")
            if len(p) < 10:
                raise IOError(f"sync status: short reply {p.hex()}")
            done = p[5]
            err = unpack_from("<i", p, 6)[0]
            if err:
                raise IOError(f"sync status errno {err}")
            if done:
                print(f"sync: token {token}, modem reports completion")
                return True

    if use_adb:
        raise IOError("sync: no rmt_storage flash write seen")
    print(f"sync: token {token}, completion was not confirmed within {timeout} seconds")
    return False


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    diag_connection.add_arguments(parser)
    parser.add_argument(
        "--sync-confirm",
        choices=("adb", "status"),
        help="override the transport's default flash-sync confirmation method",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    stat_parser = commands.add_parser("stat")
    stat_parser.add_argument("remote")
    put_parser = commands.add_parser("put")
    put_parser.add_argument("local")
    put_parser.add_argument("remote")
    rm_parser = commands.add_parser("rm")
    rm_parser.add_argument("remote")
    commands.add_parser("sync")
    args = parser.parse_args()

    if args.command == "put":
        check(args.remote, put=True)
    elif args.command == "rm":
        check(args.remote)

    use_adb = args.sync_confirm == "adb" or (
        args.sync_confirm is None and args.usb is None
    )
    diag_input = diag_connection.from_args(args)

    def go(e):
        if args.command == "stat":
            err, mode, size = stat(e, args.remote)
            print(f"{args.remote}: errno={err} mode={mode:o} size={size}")
        elif args.command == "sync":
            sync(e, use_adb=use_adb)
        elif args.command == "put":
            check(args.remote, put=True)
            with open(args.local, "rb") as stream:
                data = stream.read()
            write_file(e, args.remote, data)
            back = e.read_file(args.remote)
            print(f"wrote {len(data)} bytes, read back {len(back)}")
            print(f"local  sha256 {sha(data)}")
            print(f"remote sha256 {sha(back)}")
            if back != data:
                raise IOError("READBACK MISMATCH")
            persisted = sync(e, use_adb=use_adb)
            err, mode, size = stat(e, args.remote)
            print(f"stat after sync: errno={err} mode={mode:o} size={size}")
            print("PUT OK" if persisted else "PUT READBACK OK; FLASH SYNC UNCONFIRMED")
        elif args.command == "rm":
            check(args.remote)
            err = unlink(e, args.remote)
            print(f"unlink errno={err}")
            if err and err != ENOENT:
                raise IOError("unlink failed")
            persisted = sync(e, use_adb=use_adb)
            err, _, _ = stat(e, args.remote)
            print(f"stat after rm: errno={err}")
            if err != ENOENT:
                raise IOError("file still present")
            print("RM OK" if persisted else "RM VERIFIED; FLASH SYNC UNCONFIRMED")

    run(go, diag_input=diag_input)


if __name__ == "__main__":
    main()
