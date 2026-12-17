#!/usr/bin/env python3
"""Verify RFCard DAT, Large-EFS item, and MCFG segment round trips."""

import argparse
import csv
import struct
import zlib
from pathlib import Path

FIELDS = [
    "card", "path", "raw_size", "compressed_size", "hash_byte",
    "zlib_exact", "item_exact", "segment_exact",
]


def mcfg_segment(blob):
    header = struct.unpack_from("<16sHHIIIIIHHHHHH", blob, 0)
    if header[0][:4] != b"\x7fELF" or header[0][4] != 1:
        raise ValueError("expected ELF32")
    phoff, phentsize, phnum = header[5], header[9], header[10]
    for index in range(phnum):
        ph = struct.unpack_from("<IIIIIIII", blob, phoff + index * phentsize)
        p_type, p_offset, p_filesz = ph[0], ph[1], ph[4]
        if p_type == 1 and blob[p_offset:p_offset + 4] == b"MCFG":
            return p_offset, blob[p_offset:p_offset + p_filesz]
    raise ValueError("MCFG load segment not found")


def parse_segment(segment):
    if segment[:4] != b"MCFG":
        raise ValueError("invalid MCFG magic")
    count = struct.unpack_from("<I", segment, 8)[0]
    version_size = struct.unpack_from("<H", segment, 18)[0]
    pos = 20 + version_size
    items = []
    for _ in range(count - 1):
        length, item_type = struct.unpack_from("<IB", segment, pos)
        if length < 8 or pos + length > len(segment):
            raise ValueError("invalid MCFG item length")
        item = {"start": pos, "length": length, "type": item_type, "raw": segment[pos:pos + length]}
        if item_type == 27:
            magic, path_len = struct.unpack_from("<HH", item["raw"], 8)
            if magic != 1:
                raise ValueError("invalid Large-EFS path header")
            path_start = 12
            path = item["raw"][path_start:path_start + path_len]
            data_header = path_start + path_len
            data_type, data_len = struct.unpack_from("<HI", item["raw"], data_header)
            if data_type != 2 or data_header + 6 + data_len != length:
                raise ValueError("invalid Large-EFS data header")
            item.update({
                "path": path.rstrip(b"\0").decode(),
                "data_offset": data_header + 6,
                "data": item["raw"][data_header + 6:],
            })
        items.append(item)
        pos += length
    return segment[:20 + version_size], items, segment[pos:]


def unread_files(items):
    """What parse_segment leaves unread: the paths of the small EFS files (type 26: an SM8850 card's /rfc/device_lut/
    and /rfc/device_settings/), and the types of the items that are no file, as (paths, types)."""
    paths, types = [], []
    for item in items:
        if item["type"] == 26:
            raw = item["raw"]
            paths.append(raw[12:12 + struct.unpack_from("<H", raw, 10)[0]].rstrip(b"\0").decode())
        elif item["type"] != 27:
            types.append(item["type"])
    return paths, types


def build_dat(raw, metadata_byte):
    return b"\x07" + bytes([metadata_byte]) + struct.pack("<I", len(raw)) + zlib.compress(raw, 6)


def rebuild_item(item, data=None):
    if data is None:
        return item["raw"]
    if item["type"] != 27:
        raise ValueError("replacement is only implemented for Large-EFS items")
    offset = item["data_offset"]
    raw = bytearray(item["raw"][:offset] + data)
    struct.pack_into("<I", raw, 0, len(raw))
    struct.pack_into("<I", raw, offset - 4, len(data))
    return bytes(raw)


def rebuild_segment(header, items, trailer, replacements=None):
    replacements = replacements or {}
    return header + b"".join(
        rebuild_item(item, replacements.get(item.get("path")))
        for item in items
    ) + trailer


def verify(path):
    blob = path.read_bytes()
    _, segment = mcfg_segment(blob)
    header, items, trailer = parse_segment(segment)
    rows = []
    replacements = {}
    for item in items:
        if item["type"] != 27:
            continue
        dat = item["data"]
        if len(dat) < 7 or dat[0] != 7:
            raise ValueError(f"unexpected DAT wrapper in {item['path']}")
        raw = zlib.decompress(dat[6:])
        if len(raw) != struct.unpack_from("<I", dat, 2)[0]:
            raise ValueError(f"raw size mismatch in {item['path']}")
        compressed = zlib.compress(raw, 6)
        zlib_exact = compressed == dat[6:]
        replacements[item["path"]] = build_dat(raw, dat[1])
        rebuilt_item = rebuild_item(item, replacements[item["path"]])
        rebuilt_segment = rebuild_segment(header, items, trailer, replacements)
        rows.append({
            "card": path.name[10:14] if path.name.startswith("rf_config_") else path.stem,
            "path": item["path"],
            "raw_size": len(raw),
            "compressed_size": len(dat) - 6,
            "hash_byte": f"0x{dat[1]:02X}",
            "zlib_exact": int(zlib_exact),
            "item_exact": int(rebuilt_item == item["raw"]),
            "segment_exact": int(rebuilt_segment == segment),
        })
    if not rows:
        raise ValueError(f"no Large-EFS DAT items in {path.name}")
    return segment, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--ph2-output", type=Path)
    parser.add_argument("--ph2-card", default="0542")
    args = parser.parse_args()
    files = []
    for path in args.inputs:
        files.extend(path.glob("rf_config_*.mbn") if path.is_dir() else [path])
    rows = []
    for path in sorted(files):
        segment, current = verify(path)
        rows.extend(current)
        if args.ph2_output and path.name.startswith(f"rf_config_{args.ph2_card}_") and all(row["segment_exact"] for row in current):
            args.ph2_output.write_bytes(segment)
            print(f"wrote original ph2: {args.ph2_output} ({len(segment)} bytes)")
    with args.report.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    failures = [row for row in rows if not all(row[key] for key in ("zlib_exact", "item_exact", "segment_exact"))]
    print(f"verified {len(rows)} DAT items; failures={len(failures)}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
