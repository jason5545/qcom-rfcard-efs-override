#!/usr/bin/env python3
"""Turn an RF card DAT as stored in the MBN (07 <meta:1> <raw_size:u32> <zlib>) into the
layout the modem reads from EFS /rfc/<card>_0_{res,cmn}.dat (07 <raw_size:u32> <zlib>).

  dat_to_efs.py <in.dat> <out.dat>

2026-12-15: F3/QSH trace showed the EFS loader reads byte 0 as "dat file hash id" and the
next four bytes as the config size; with the MBN layout it read 0x00FD9C0C and failed
("Error parsing protobuf data"). Dropping byte 1 fixed it (proto_res/proto_cmn success).
"""
import hashlib
import struct
import sys
import zlib

src, dst = sys.argv[1], sys.argv[2]
d = open(src, 'rb').read()
if d[0] != 0x07:
    raise SystemExit('unexpected first byte 0x%02x' % d[0])
out = d[:1] + d[2:]
size = struct.unpack_from('<I', out, 1)[0]
raw = zlib.decompress(out[5:])
if size != len(raw):
    raise SystemExit('size field %d != decompressed %d' % (size, len(raw)))
open(dst, 'wb').write(out)
print('%s -> %s: %d -> %d bytes, dropped meta 0x%02x, raw %d, sha256 %s'
      % (src, dst, len(d), len(out), d[1], size, hashlib.sha256(out).hexdigest()))
