#!/usr/bin/env python3
"""Replace RFNV records in an OPLUS OEMNVBK image and regenerate its SHA-256 descriptors.

  oem_nvbk_patch.py INPUT OUTPUT --stock-dir DIR --replacement-dir DIR \
    --items 29618,29620,29622,30006,30008,30010,30016 --report report.json
  oem_nvbk_patch.py STATIC OUTPUT ... --items 29623,30007,30011 --rfid 3 [--lift-band 28]
  oem_nvbk_patch.py STATIC OUTPUT --lift-band 28 --rfid 3

Stock and replacement files are named like EFS /nv/item_files/rfnv/00029620. Two item record
layouts are accepted: 0xF3 (<u32 total><tag><u16 item><u32 size><u32 size><data>, 18-byte
header) and 0x01 (<u32 total><tag><u16 item><u16 size><data>, 12-byte header, size < 64 KiB).
--rfid limits the change to sub-files of that RF id (a static image has one per RF variant). The original descriptor hashes
and stock bytes must match. Sector starts, sector counts, record counts and every unselected
record stay unchanged; replacement records shrink or grow into the existing zero padding.

--lift-band takes a band's entry out of /nv/item_files/modem/lte/ML1/update_band_range, the EFS item that
limits an LTE band to part of its EARFCNs (28: 9210-9510, sub-band A only, in the static image of
fix-signal-oneplus13; docs/findings.md). Other bands' entries stay. With --rfid it changes that RF id's
sub-file and the one every variant shares (0xFF).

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
COMMON = 0xFF                # sub-files every RF variant shares
BAND_RANGE = "/nv/item_files/modem/lte/ML1/update_band_range"
BAND_RANGES = 3              # entries the item has room for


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


def file_data(rec):
    """(path, offset of the content in the record, content) of an EFS path record (kind 0x02), else None.

    <u32 total><tag><u16 1><u16 n><path, NUL included: n><u16 2><u16 1 + size><u8 attribute><content>
    """
    raw = rec["raw"]
    if rec["kind"] != 0x02 or len(raw) < 12:
        return None
    one, n = struct.unpack_from("<HH", raw, 8)
    if one != 1 or n < 2 or 12 + n + 5 > len(raw) or raw[12 + n - 1]:
        return None
    two, size = struct.unpack_from("<HH", raw, 12 + n)
    if two != 2 or 12 + n + 4 + size != len(raw):
        return None
    return raw[12:12 + n - 1].decode("latin1"), 12 + n + 5, raw[12 + n + 5:]


def band_ranges(data):
    """update_band_range: <u32 count> and three <u32 band><u32 first><u32 last> entries, unused ones zero."""
    if len(data) != 4 + 12 * BAND_RANGES:
        raise ValueError(f"update_band_range has {len(data)} bytes, not {4 + 12 * BAND_RANGES}")
    values = struct.unpack("<%dI" % (1 + 3 * BAND_RANGES), data)
    if values[0] > BAND_RANGES:
        raise ValueError(f"update_band_range counts {values[0]} bands")
    return [values[1 + 3 * i:4 + 3 * i] for i in range(values[0])]


def without_band(data, band):
    """update_band_range without the entries of a band; the same length, so nothing in the sub-file moves."""
    kept = [entry for entry in band_ranges(data) if entry[0] != band]
    return struct.pack("<I", len(kept)) + b"".join(struct.pack("<3I", *e) for e in kept) + bytes(12 * (BAND_RANGES - len(kept)))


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


def lift_band(image, band, rfid=None):
    """The image without a band's limit in update_band_range, and what was taken out."""
    after = bytearray(image)
    report = []
    for sf in subfiles(image, verify=True):
        if rfid is not None and sf["rfid"] not in (rfid, COMMON):
            continue
        raw = bytearray(sf["raw"])
        for rec in sf["records"]:
            found = file_data(rec)
            if not found or found[0] not in (BAND_RANGE, BAND_RANGE + "_Subscription01"):
                continue
            path, at, data = found
            new = without_band(data, band)
            if new == data:
                continue
            raw[rec["offset"] + at:rec["offset"] + at + len(new)] = new
            report.append({"path": path, "sub_file": sf["index"], "rfid": sf["rfid"], "record_offset": sf["begin"] + rec["offset"],
                           "lifted": [list(e) for e in band_ranges(data) if e[0] == band], "left": [list(e) for e in band_ranges(new)]})
        if raw == sf["raw"]:
            continue
        after[sf["begin"]:sf["end"]] = raw
        after[sf["desc"] + 8:sf["desc"] + 40] = hashlib.sha256(raw).digest()
    changed = {(c["rfid"], c["record_offset"]) for c in report}
    for old, new in zip(subfiles(image, verify=True), subfiles(bytes(after), verify=True), strict=True):
        for a, b in zip(old["records"], new["records"], strict=True):
            if (old["rfid"], old["begin"] + a["offset"]) not in changed and a["raw"] != b["raw"]:
                raise ValueError(f"sub-file {old['index']}: unselected record changed")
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
    parser.add_argument("--stock-dir", type=Path)
    parser.add_argument("--replacement-dir", type=Path)
    parser.add_argument("--items", help="comma-separated decimal or 0x-prefixed NV item ids")
    parser.add_argument("--lift-band", type=int, help="take this LTE band's limit out of update_band_range")
    parser.add_argument("--rfid", type=lambda v: int(v, 0), help="only change sub-files of this RF id")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("input and output must be different files")
    if not args.items and args.lift_band is None:
        parser.error("nothing to do: give --items or --lift-band")
    if args.items and not (args.stock_dir and args.replacement_dir):
        parser.error("--items needs --stock-dir and --replacement-dir")
    ids = [int(value, 0) for value in args.items.split(",")] if args.items else []
    if len(ids) != len(set(ids)):
        parser.error("duplicate item id")
    items = load_items(ids, args.stock_dir, args.replacement_dir)
    before = args.input.read_bytes()
    after, changes = patch(before, items, args.rfid)
    verify(before, after, items, args.rfid)
    lifted = []
    if args.lift_band is not None:
        after, lifted = lift_band(after, args.lift_band, args.rfid)
        if not lifted:
            parser.error(f"no update_band_range here limits band {args.lift_band}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(after)
    result = {"input": str(args.input), "output": str(args.output),
              "input_sha256": hashlib.sha256(before).hexdigest(),
              "output_sha256": hashlib.sha256(after).hexdigest(), "changes": changes, "lifted": lifted}
    if args.report:
        args.report.write_text(json.dumps(result, indent=1) + "\n")
    print(f"{args.output}: {len(before)} bytes, sha256 {result['output_sha256']}")
    for change in changes:
        print(f"  {change['item']}: {change['old_bytes']} -> {change['new_bytes']} bytes; "
              f"sub-file {change['sub_file']} SHA-256 {change['subfile_sha256_before']} -> "
              f"{change['subfile_sha256_after']}")
    for change in lifted:
        print(f"  {change['path']}: RF {change['rfid']:#04x}, took out {change['lifted']}, left {change['left']}")


if __name__ == "__main__":
    main()
