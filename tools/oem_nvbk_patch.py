#!/usr/bin/env python3
"""Replace RFNV records in an OPLUS OEMNVBK image and regenerate its SHA-256 descriptors.

  oem_nvbk_patch.py INPUT OUTPUT --stock-dir DIR --replacement-dir DIR \
    --items 29618,29620,29622,30006,30008,30010,30016 --report report.json
  oem_nvbk_patch.py STATIC OUTPUT ... --items 29623,30007,30011 --rfid 3

Stock and replacement files are named like EFS /nv/item_files/rfnv/00029620. Two item record
layouts are accepted: 0xF3 (<u32 total><tag><u16 item><u32 size><u32 size><data>, 18-byte
header) and 0x01 (<u32 total><tag><u16 item><u16 size><data>, 12-byte header, size < 64 KiB).
--rfid limits the change to sub-files of that RF id (a static image has one per RF variant). The original descriptor hashes
and stock bytes must match. Sector starts, sector counts, record counts and every unselected
record stay unchanged; replacement records shrink or grow into the existing zero padding.

The image format is documented by https://github.com/denysvitali/nvbk_parser (docs/format.md).
No phone or diag connection is used.
"""

import argparse
import hashlib
import json
import struct
from pathlib import Path

MAGIC = b"OEMNVBK\0"
SECTOR = 512
DESC_SIZE = 0x29
HEADERS = {0xF3: 18, 0x01: 12}


def item_data(rec):
    """Header size and payload of an item record, after checking its size fields."""
    kind, raw = rec["kind"], rec["raw"]
    if kind not in HEADERS or rec["total"] < HEADERS[kind]:
        raise ValueError(f"item {rec['item']}: record kind {kind:#x} is not supported")
    head = HEADERS[kind]
    data = raw[head:]
    sizes = struct.unpack_from("<II", raw, 10) if kind == 0xF3 else struct.unpack_from("<H", raw, 10) * 2
    if sizes != (len(data), len(data)):
        raise ValueError(f"item {rec['item']}: size fields {sizes} do not match the payload ({len(data)})")
    return head, data


def records(raw):
    out = []
    pos = 0
    while pos + 8 <= len(raw) and any(raw[pos:pos + 8]):
        total = struct.unpack_from("<I", raw, pos)[0]
        if total < 8 or pos + total > len(raw):
            raise ValueError(f"invalid record at payload offset {pos:#x}")
        out.append({"offset": pos, "total": total, "kind": raw[pos + 4],
                    "item": struct.unpack_from("<H", raw, pos + 8)[0],
                    "raw": raw[pos:pos + total]})
        pos += total
    if any(raw[pos:]):
        raise ValueError(f"non-zero data after the last record at payload offset {pos:#x}")
    return out, pos


def subfiles(image, verify=False):
    if image[:8] != MAGIC:
        raise ValueError("not an OEMNVBK image")
    table = struct.unpack_from("<I", image, 0x0d)[0]
    out = []
    for index in range(image[0x0c]):
        desc = table + index * DESC_SIZE
        count, start, nsec = struct.unpack_from("<IHH", image, desc)
        begin, end = start * SECTOR, (start + nsec) * SECTOR
        raw = image[begin:end]
        digest = hashlib.sha256(raw).digest()
        if verify and digest != image[desc + 8:desc + 40]:
            raise ValueError(f"sub-file {index}: descriptor SHA-256 does not match")
        recs, live = records(raw)
        if len(recs) != count:
            raise ValueError(f"sub-file {index}: descriptor says {count} records, found {len(recs)}")
        out.append({"index": index, "desc": desc, "count": count, "start": start,
                    "nsec": nsec, "begin": begin, "end": end, "raw": raw,
                    "records": recs, "live": live, "rfid": image[desc + 0x28]})
    return out


def load_items(items, stock_dir, replacement_dir):
    out = {}
    for item in items:
        name = f"{item:08d}"
        stock = (stock_dir / name).read_bytes()
        replacement = (replacement_dir / name).read_bytes()
        if stock[:4] != b"VTNV" or replacement[:4] != b"VTNV":
            raise ValueError(f"{name}: stock and replacement must be VTNV RFNV files")
        out[item] = (stock, replacement)
    return out


def patch(image, items, rfid=None):
    before = subfiles(image, verify=True)
    matches = {item: [] for item in items}
    for sf in before:
        if rfid is not None and sf["rfid"] != rfid:
            continue
        for rec in sf["records"]:
            if rec["item"] in items:
                matches[rec["item"]].append((sf["index"], rec["offset"]))
    for item, found in matches.items():
        if len(found) != 1:
            raise ValueError(f"item {item}: expected one record, found {len(found)}: {found}")

    after = bytearray(image)
    report = []
    for sf in before:
        if rfid is not None and sf["rfid"] != rfid:
            continue
        selected = [rec for rec in sf["records"] if rec["item"] in items]
        if not selected:
            continue
        rebuilt = bytearray()
        for rec in sf["records"]:
            item = rec["item"]
            if item not in items:
                rebuilt += rec["raw"]
                continue
            stock, replacement = items[item]
            size, old = item_data(rec)
            if old != stock:
                raise ValueError(f"item {item}: record data does not match the stock file")
            head = bytearray(rec["raw"][:size])
            struct.pack_into("<I", head, 0, size + len(replacement))
            if rec["kind"] == 0xF3:
                struct.pack_into("<II", head, 10, len(replacement), len(replacement))
            else:
                if len(replacement) > 0xFFFF:
                    raise ValueError(f"item {item}: {len(replacement)} bytes do not fit a 0x01 record")
                struct.pack_into("<H", head, 10, len(replacement))
            rebuilt += head + replacement
            report.append({"item": item, "sub_file": sf["index"], "rfid": sf["rfid"], "kind": rec["kind"],
                           "record_offset": sf["begin"] + rec["offset"],
                           "old_bytes": len(old), "new_bytes": len(replacement),
                           "old_sha256": hashlib.sha256(old).hexdigest(),
                           "new_sha256": hashlib.sha256(replacement).hexdigest()})
        if len(rebuilt) > len(sf["raw"]):
            raise ValueError(f"sub-file {sf['index']}: replacements exceed its sector allocation")
        rebuilt += bytes(len(sf["raw"]) - len(rebuilt))
        after[sf["begin"]:sf["end"]] = rebuilt
        digest = hashlib.sha256(rebuilt).digest()
        after[sf["desc"] + 8:sf["desc"] + 40] = digest
        for rec in report:
            if rec["sub_file"] == sf["index"] and "subfile_sha256_before" not in rec:
                rec["subfile_sha256_before"] = hashlib.sha256(sf["raw"]).hexdigest()
                rec["subfile_sha256_after"] = digest.hex()
    return bytes(after), report


def verify(before_image, after_image, items, rfid=None):
    before = subfiles(before_image, verify=True)
    after = subfiles(after_image, verify=True)
    if len(before) != len(after):
        raise ValueError("sub-file count changed")
    for old_sf, new_sf in zip(before, after):
        for key in ("desc", "count", "start", "nsec", "begin", "end", "rfid"):
            if old_sf[key] != new_sf[key]:
                raise ValueError(f"sub-file {old_sf['index']}: {key} changed")
        if len(old_sf["records"]) != len(new_sf["records"]):
            raise ValueError(f"sub-file {old_sf['index']}: record count changed")
        for old_rec, new_rec in zip(old_sf["records"], new_sf["records"]):
            item = old_rec["item"]
            if old_rec["kind"] != new_rec["kind"] or item != new_rec["item"]:
                raise ValueError(f"sub-file {old_sf['index']}: record identity changed")
            if item in items and (rfid is None or old_sf["rfid"] == rfid):
                if item_data(new_rec)[1] != items[item][1]:
                    raise ValueError(f"item {item}: replacement did not read back")
            elif old_rec["raw"] != new_rec["raw"]:
                raise ValueError(f"item {item}: unselected record changed")
    for item in items:
        if before_image == after_image and items[item][0] != items[item][1]:
            raise ValueError(f"item {item}: image did not change")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stock-dir", required=True, type=Path)
    parser.add_argument("--replacement-dir", required=True, type=Path)
    parser.add_argument("--items", required=True, help="comma-separated decimal or 0x-prefixed NV item ids")
    parser.add_argument("--rfid", type=lambda v: int(v, 0), help="only change sub-files of this RF id")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("input and output must be different files")
    ids = [int(value, 0) for value in args.items.split(",")]
    if len(ids) != len(set(ids)):
        parser.error("duplicate item id")
    items = load_items(ids, args.stock_dir, args.replacement_dir)
    before = args.input.read_bytes()
    after, changes = patch(before, items, args.rfid)
    verify(before, after, items, args.rfid)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(after)
    result = {"input": str(args.input), "output": str(args.output),
              "input_sha256": hashlib.sha256(before).hexdigest(),
              "output_sha256": hashlib.sha256(after).hexdigest(), "changes": changes}
    if args.report:
        args.report.write_text(json.dumps(result, indent=1) + "\n")
    print(f"{args.output}: {len(before)} bytes, sha256 {result['output_sha256']}")
    for change in changes:
        print(f"  {change['item']}: {change['old_bytes']} -> {change['new_bytes']} bytes; "
              f"sub-file {change['sub_file']} SHA-256 {change['subfile_sha256_before']} -> "
              f"{change['subfile_sha256_after']}")


if __name__ == "__main__":
    main()
