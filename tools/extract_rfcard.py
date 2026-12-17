#!/usr/bin/env python3
"""Pull the res/cmn DATs out of an RF card MBN and write them in the EFS layout.

  extract_rfcard.py rf_config_XXXX_0_0.mbn <out_dir> [--keep-mbn-layout]

The MBN (ELF32 + MCFG segment) carries two Large-EFS items, /rfc/XXXX_0_res.dat and
/rfc/XXXX_0_cmn.dat. Inside the MBN each is `07 <meta:1> <raw_size:u32> <zlib>`; the
modem's EFS loader reads `07 <raw_size:u32> <zlib>` (see docs/findings.md). By default
the extra byte is dropped so the output can be written to EFS as is.
"""
import argparse
import collections
import hashlib
import struct
import zlib
from pathlib import Path

from res_roundtrip import mcfg_segment, parse_segment, unread_files


def to_efs(dat):
    if dat[0] != 0x07:
        raise ValueError('unexpected first byte 0x%02x' % dat[0])
    out = dat[:1] + dat[2:]
    size = struct.unpack_from('<I', out, 1)[0]
    if size != len(zlib.decompress(out[5:])):
        raise ValueError('size field does not match the decompressed data')
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mbn', type=Path)
    ap.add_argument('out_dir', type=Path)
    ap.add_argument('--keep-mbn-layout', action='store_true',
                    help='write the DATs exactly as stored in the MBN (with the extra byte)')
    args = ap.parse_args()
    _, segment = mcfg_segment(args.mbn.read_bytes())
    _, items, _ = parse_segment(segment)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    found = 0
    for item in items:
        path = item.get('path', '')
        if item['type'] != 27 or not path.startswith('/rfc/'):
            continue
        data = item['data'] if args.keep_mbn_layout else to_efs(item['data'])
        dst = args.out_dir / Path(path).name
        dst.write_bytes(data)
        found += 1
        print('%s -> %s  %d bytes  sha256 %s' % (path, dst, len(data), hashlib.sha256(data).hexdigest()))
    folders = collections.Counter(str(Path(path).parent) for path in unread_files(items)[0])
    for folder, count in sorted(folders.items()):
        print('not written: %d files of %s, which the modem reads from the MBN (docs/findings.md)' % (count, folder))
    if not found:
        raise SystemExit('no /rfc/ Large-EFS items in %s' % args.mbn)


if __name__ == '__main__':
    main()
