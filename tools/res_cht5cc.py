#!/usr/bin/env python3
"""Merge Chunghwa 5CC and dominated whitelist fallbacks into an RFCard."""

import argparse
import collections
import csv
import hashlib
import re
import struct
import zlib
from pathlib import Path

from res_roundtrip import build_dat, mcfg_segment, parse_segment, rebuild_segment
from res_target_summary import CC, load_whitelist

TARGETS = {
    "7A-7A-3A-3A-1A": 1,
    "8A-7A-7A-3A-3A": 2,
}
FIELDS = [
    "donor_index", "key", "expression", "cc", "target_mask", "kind",
    "raw_sha256", "missing_components",
]


def read_varint(data, pos):
    value = 0
    shift = 0
    while pos < len(data) and shift < 35:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("invalid varint")


def encode_varint(value):
    result = bytearray()
    while value >= 0x80:
        result.append((value & 0x7F) | 0x80)
        value >>= 7
    result.append(value)
    return bytes(result)


def protobuf_fields(data):
    result = []
    pos = 0
    while pos < len(data):
        start = pos
        key, pos = read_varint(data, pos)
        key_end = pos
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = read_varint(data, pos)
        elif wire == 1:
            value = data[pos:pos + 8]
            pos += 8
        elif wire == 2:
            size, pos = read_varint(data, pos)
            value_start = pos
            value = data[pos:pos + size]
            if len(value) != size:
                raise ValueError("truncated length-delimited field")
            pos += size
            result.append((number, wire, start, key_end, value_start, pos, value))
            continue
        elif wire == 5:
            value = data[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        if pos > len(data):
            raise ValueError("truncated protobuf field")
        result.append((number, wire, start, key_end, pos, pos, value))
    return result


def replace_fields(data, replacements):
    output = bytearray()
    pos = 0
    replaced = set()
    for number, wire, start, key_end, value_start, end, value in protobuf_fields(data):
        output += data[pos:start]
        if number not in replacements:
            output += data[start:end]
        else:
            output += data[start:key_end]
            replacement = replacements[number]
            if wire == 2:
                output += encode_varint(len(replacement)) + replacement
            elif wire == 0:
                output += encode_varint(replacement)
            else:
                raise ValueError("replacement is only supported for varint and bytes")
            replaced.add(number)
        pos = end
    output += data[pos:]
    if replaced != replacements.keys():
        raise ValueError(f"missing fields: {sorted(replacements.keys() - replaced)}")
    return bytes(output)


def lte_expression(record):
    groups = []
    for index in range(6):
        band, dl_cls, dl_ant, ul_cls, ul_ant, _ = struct.unpack_from("<HBBBBB", record, 2 + index * 8)
        if not band:
            continue
        text = f"B{band}{chr(64 + dl_cls)}[{dl_ant}]"
        if ul_cls:
            text += f";{chr(64 + ul_cls)}[{ul_ant}]"
        groups.append(text)
    return "+".join(groups)


def simple_lte(expression):
    return "-".join(
        band + bw_class
        for band, bw_class in re.findall(r"B(\d+)([A-Z])", expression)
    )


def capacity(key):
    result = collections.Counter()
    for item in key.split("-"):
        result[int(item[:-1])] += CC[item[-1]]
    return result


def components(record):
    for index in range(6):
        value = struct.unpack_from("<HBBBBB", record, 2 + index * 8)
        if value[0]:
            yield value


def read_card(path):
    blob = path.read_bytes()
    _, segment = mcfg_segment(blob)
    header, items, trailer = parse_segment(segment)
    item = next(item for item in items if item.get("path", "").endswith("_res.dat"))
    dat = item["data"]
    raw = zlib.decompress(dat[6:])
    rrc = protobuf_fields(raw)[6]
    if rrc[0] != 7 or rrc[1] != 2:
        raise ValueError("RES field 7 is not the RRC message")
    rrc_raw = rrc[6]
    fields = protobuf_fields(rrc_raw)
    lte = next(field for field in fields if field[0] == 3)
    count = next(field for field in fields if field[0] == 7)
    if count[1] != 0:
        raise ValueError("LTE count is not a varint")
    records = [lte[6][pos:pos + 50] for pos in range(0, len(lte[6]), 50)]
    if len(records) < count[6] or any(len(record) != 50 for record in records[:count[6]]):
        raise ValueError("invalid LTE table")
    return {
        "path": path,
        "segment": segment,
        "header": header,
        "items": items,
        "trailer": trailer,
        "item": item,
        "dat": dat,
        "raw": raw,
        "rrc_raw": rrc_raw,
        "records": records[:count[6]],
    }


def select_records(base, donor, whitelist):
    base_keys = {simple_lte(lte_expression(record)) for record in base["records"]}
    base_components = {component for record in base["records"] for component in components(record)}
    target_capacities = {key: capacity(key) for key in TARGETS}
    selected = []
    seen = set(base["records"])
    for index, record in enumerate(donor["records"]):
        expression = lte_expression(record)
        key = simple_lte(expression)
        cap = capacity(key)
        target_mask = sum(
            mask for target, mask in TARGETS.items()
            if all(target_capacities[target][band] >= count for band, count in cap.items())
        )
        is_target = key in TARGETS
        if not target_mask or (not is_target and (key not in whitelist or key in base_keys)):
            continue
        if record in seen:
            continue
        seen.add(record)
        missing = [component for component in components(record) if component not in base_components]
        selected.append({
            "donor_index": index,
            "key": key,
            "expression": expression,
            "cc": sum(cap.values()),
            "target_mask": target_mask,
            "kind": "target" if is_target else "fallback",
            "record": record,
            "raw_sha256": hashlib.sha256(record).hexdigest(),
            "missing_components": ";".join(
                f"{band}/{dl}/{dl_ant}/{ul}/{ul_ant}/{qam}"
                for band, dl, dl_ant, ul, ul_ant, qam in missing
            ),
        })
    return selected


def build_modified(base, selected):
    records = base["records"] + [row["record"] for row in selected]
    rrc_raw = replace_fields(base["rrc_raw"], {
        3: b"".join(records),
        7: len(records),
    })
    raw = replace_fields(base["raw"], {7: rrc_raw})
    dat = build_dat(raw, base["dat"][1])
    segment = rebuild_segment(
        base["header"], base["items"], base["trailer"],
        {base["item"]["path"]: dat},
    )
    return raw, dat, segment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("donor", type=Path)
    parser.add_argument("--plmn-full", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--selection-only", action="store_true")
    args = parser.parse_args()

    base = read_card(args.base)
    donor = read_card(args.donor)
    if replace_fields(base["raw"], {7: base["rrc_raw"]}) != base["raw"]:
        raise ValueError("base protobuf round trip failed")
    if replace_fields(base["rrc_raw"], {3: b"".join(base["records"]), 7: len(base["records"])}) != base["rrc_raw"]:
        raise ValueError("base RRC round trip failed")
    _, _, segment = build_modified(base, [])
    if segment != base["segment"]:
        raise ValueError("unmodified segment round trip failed")

    whitelist = load_whitelist(args.plmn_full)["cht_plmn_lte_max_cc"]
    selected = select_records(base, donor, whitelist)
    with args.report.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in selected:
            writer.writerow({key: row[key] for key in FIELDS})

    counts = collections.Counter((row["cc"], row["kind"]) for row in selected)
    print(f"base={len(base['records'])} selected={len(selected)} total={len(base['records']) + len(selected)}")
    for key, count in sorted(counts.items()):
        print(f"  CC{key[0]} {key[1]}: {count}")
    if args.selection_only:
        return
    if not args.output_dir:
        raise ValueError("--output-dir is required without --selection-only")

    raw, dat, segment = build_modified(base, selected)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / f"{args.base.name[10:14]}-cht5cc-res.dat").write_bytes(dat)
    (args.output_dir / "ph2-cht5cc.bin").write_bytes(segment)
    (args.output_dir / f"{args.base.name[10:14]}-cht5cc-res.protobuf").write_bytes(raw)
    print(f"wrote {args.output_dir / 'ph2-cht5cc.bin'} ({len(segment)} bytes)")
    print(f"RES metadata byte=0x{dat[1]:02X}, raw={len(raw)}, dat={len(dat)}")


if __name__ == "__main__":
    main()
