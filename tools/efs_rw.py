#!/usr/bin/env python3
"""Narrow EFS write tool for the RF card override, over QCSuper's TCP input (127.0.0.1:2501).

  efs_rw.py stat <remote>
  efs_rw.py put  <local> <remote>     write, read back, compare SHA-256, then sync
  efs_rw.py rm   <remote>             unlink, sync, confirm it is gone
  efs_rw.py sync

Only paths in ALLOWED can be written or removed; rfnv calibration items (PUT_ONLY) can only be overwritten. Packet layouts follow QCSuper's
efs_shell put/rm and reyzzxx/efira diag_efs.h (SYNC_NO_WAIT / SYNC_GET_STATUS).
"""
import hashlib
import subprocess
import sys
import time
from struct import pack, unpack, calcsize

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


def sync(e, timeout=15):
    """SYNC_NO_WAIT, then confirm by a new rmt_storage flash write. On this modem
    SYNC_GET_STATUS keeps answering 0 even after the flash write is done (2026-12-15)."""
    before = last_flash_write()
    p = e.req(EFS2_DIAG_SYNC_NO_WAIT, pack("<H", 0) + b"/\0")
    if len(p) < 13:
        raise IOError(f"sync: short reply {p.hex()}")
    _, _, _, token, err = unpack("<BHHIi", p[:13])
    if err == 306:
        print("sync: nothing to sync (306)")
        return
    if err:
        raise IOError(f"sync errno {err}")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        after = last_flash_write()
        if after and after != before:
            print(f"sync: token {token}, flash write seen: {after}")
            return
    raise IOError("sync: no rmt_storage flash write seen")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    cmd = sys.argv[1]
    # Checked before connecting: a SystemExit inside the diag callback is swallowed (efs_tool.run).
    if cmd == "put":
        check(sys.argv[3], put=True)
    elif cmd == "rm":
        check(sys.argv[2])

    def go(e):
        if cmd == "stat":
            err, mode, size = stat(e, sys.argv[2])
            print(f"{sys.argv[2]}: errno={err} mode={mode:o} size={size}")
        elif cmd == "sync":
            sync(e)
        elif cmd == "put":
            local, remote = sys.argv[2], sys.argv[3]
            check(remote, put=True)
            data = open(local, "rb").read()
            write_file(e, remote, data)
            back = e.read_file(remote)
            print(f"wrote {len(data)} bytes, read back {len(back)}")
            print(f"local  sha256 {sha(data)}")
            print(f"remote sha256 {sha(back)}")
            if back != data:
                raise IOError("READBACK MISMATCH")
            sync(e)
            err, mode, size = stat(e, remote)
            print(f"stat after sync: errno={err} mode={mode:o} size={size}")
            print("PUT OK")
        elif cmd == "rm":
            remote = sys.argv[2]
            check(remote)
            err = unlink(e, remote)
            print(f"unlink errno={err}")
            if err and err != ENOENT:
                raise IOError("unlink failed")
            sync(e)
            err, _, _ = stat(e, remote)
            print(f"stat after rm: errno={err}")
            if err != ENOENT:
                raise IOError("file still present")
            print("RM OK")
        else:
            raise SystemExit(__doc__)

    run(go)


if __name__ == "__main__":
    main()
