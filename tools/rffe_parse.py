#!/usr/bin/env python3
"""Parse RFCard cmn.dat RFFE records and compare them with rffe_scan.dat."""

import argparse
import csv
import re
import struct
import sys
import zlib
from pathlib import Path

FIELDS = [
    "card", "expected_devices", "matched_ids", "missing_ids", "extra_ids",
    "exact_device_matches", "exact_list", "missing_id_list", "extra_id_list",
]


def read_varint(data, pos):
    value = 0
    shift = 0
    while pos < len(data) and shift < 70:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("truncated protobuf varint")


def protobuf_fields(data):
    result = {}
    pos = 0
    while pos < len(data):
        key, pos = read_varint(data, pos)
        number, wire = key >> 3, key & 7
        if number == 0:
            raise ValueError("invalid protobuf field zero")
        if wire == 0:
            value, pos = read_varint(data, pos)
        elif wire == 1:
            if pos + 8 > len(data):
                raise ValueError("truncated fixed64")
            value, pos = data[pos:pos + 8], pos + 8
        elif wire == 2:
            size, pos = read_varint(data, pos)
            if pos + size > len(data):
                raise ValueError("truncated length-delimited field")
            value, pos = data[pos:pos + size], pos + size
        elif wire == 5:
            if pos + 4 > len(data):
                raise ValueError("truncated fixed32")
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        result.setdefault(number, []).append((wire, value))
    return result


def extract_cmn_dat(path):
    blob = path.read_bytes()
    if path.name.lower().endswith(".dat"):
        return blob
    match = re.fullmatch(r"rf_config_(\d+)_(\d+)_\d+\.mbn", path.name, re.IGNORECASE)
    if not match:
        raise ValueError(f"not an rf_config MBN: {path.name}")
    name = f"/rfc/{match.group(1)}_{match.group(2)}_cmn.dat".encode() + b"\0"
    start = blob.find(name)
    if start < 4:
        raise ValueError(f"cmn.dat not found in {path.name}")
    tlv_type, path_len = struct.unpack_from("<HH", blob, start - 4)
    data_type, data_len = struct.unpack_from("<HI", blob, start + len(name))
    if tlv_type != 1 or path_len != len(name) or data_type != 2:
        raise ValueError(f"invalid Large-EFS header in {path.name}")
    end = start + len(name) + 6 + data_len
    if end > len(blob):
        raise ValueError(f"truncated cmn.dat in {path.name}")
    return blob[start + len(name) + 6:end]


def decompress_dat(dat):
    errors = []
    for base in range(min(32, max(0, len(dat) - 5))):
        expected = struct.unpack_from("<I", dat, base + 1)[0]
        try:
            raw = zlib.decompress(dat[base + 5:])
        except zlib.error as error:
            errors.append(str(error))
            continue
        if len(raw) == expected:
            return raw
    raise ValueError("unknown DAT wrapper: " + "; ".join(errors[:3]))


def valid_device(maker):
    return 0x100 <= maker < 0xA00


def parse_cmn(path):
    raw = decompress_dat(extract_cmn_dat(path))
    outer = protobuf_fields(raw)
    blobs = [value for wire, value in outer.get(1, []) if wire == 2]
    if len(blobs) != 1:
        raise ValueError(f"unexpected cmn outer structure in {path.name}")
    inner = protobuf_fields(blobs[0])
    tables = [value for wire, value in inner.get(1, []) if wire == 2]
    if len(tables) != 1 or len(tables[0]) % 60:
        raise ValueError(f"unexpected RFFE table structure in {path.name}")
    devices = []
    for index in range(len(tables[0]) // 60):
        w = struct.unpack_from("<15I", tables[0], index * 60)
        if not valid_device(w[6]):
            continue
        devices.append({
            "type": w[0] & 0xFFFF,
            "bus": w[4],
            "maker": w[6],
            "product": w[7],
            "revision": w[8],
            "default_usid": w[9],
            "assigned_usid": w[11],
        })
    return devices


def parse_scan(path):
    blob = path.read_bytes()
    if len(blob) < 28:
        raise ValueError("short rffe_scan.dat")
    words, card, count = struct.unpack_from("<III", blob, 8)
    if words < 11 or not 0 <= count <= 4096:
        raise ValueError("unexpected rffe_scan.dat header")
    devices = []
    for index in range(count):
        at = 28 + index * words * 4
        if at + 44 > len(blob):
            raise ValueError("truncated rffe_scan.dat record")
        w = struct.unpack_from("<11I", blob, at)
        if not valid_device(w[4]):
            continue
        devices.append({
            "type": w[0],
            "bus": w[3],
            "maker": w[4],
            "product": w[5],
            "revision": w[6],
            "default_usid": w[7],
            "assigned_usid": w[9],
        })
    return card, devices


def device_key(device):
    return tuple(device[name] for name in (
        "type", "bus", "maker", "product", "revision", "default_usid", "assigned_usid",
    ))


def format_ids(ids):
    return ",".join(f"{maker:X}:{product:X}" for maker, product in sorted(ids)) or "-"


def summarize(path, actual, actual_ids):
    devices = parse_cmn(path)
    expected = [device_key(device) for device in devices]
    expected_ids = {(device["maker"], device["product"]) for device in devices}
    matched = actual_ids & expected_ids
    missing = actual_ids - expected_ids
    extra = expected_ids - actual_ids
    actual_set = set(actual)
    card = re.search(r"(\d+)", path.name).group(1)
    return {
        "card": card,
        "expected_devices": len(devices),
        "matched_ids": len(matched),
        "missing_ids": len(missing),
        "extra_ids": len(extra),
        "exact_device_matches": sum(device in actual_set for device in expected),
        "exact_list": int(expected == actual),
        "missing_id_list": format_ids(missing),
        "extra_id_list": format_ids(extra),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+", type=Path, help="rf_config MBNs or directories")
    parser.add_argument("--scan", type=Path, required=True)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    files = []
    for path in args.inputs:
        if path.is_dir():
            files.extend(path.glob("rf_config_*.mbn"))
        else:
            files.append(path)
    files = sorted(set(files))
    if not files:
        raise SystemExit("no rf_config_*.mbn inputs")
    scan_card, scan_devices = parse_scan(args.scan)
    actual = [device_key(device) for device in scan_devices]
    actual_ids = {(device["maker"], device["product"]) for device in scan_devices}
    print(
        f"scan RF card {scan_card:04d}: {len(scan_devices)} devices, "
        f"{len(actual_ids)} unique IDs",
        file=sys.stderr,
    )
    rows = [summarize(path, actual, actual_ids) for path in files]
    if args.output:
        with args.output.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote {len(rows)} cards to {args.output}", file=sys.stderr)
    else:
        writer = csv.DictWriter(sys.stdout, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
