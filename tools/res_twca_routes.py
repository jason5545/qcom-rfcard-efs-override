#!/usr/bin/env python3
"""Add Taiwan LTE CA combos with uniquely matched RF route rows.

Route matching uses each component's band, UL presence, DL MIMO, and UL/DL
bandwidth. It does not use RRC or route-row ordering.

  res_twca_routes.py BASE.mbn DONOR.mbn --output-dir DIR \
      [--marker-index 51 --marker-sha SHA256] [--audit-cards CARD_DIR]
"""

import argparse
import collections
import csv
import hashlib
import json
import struct
import zlib
from pathlib import Path

from res_cht5cc import (
    components, encode_varint, lte_expression, protobuf_fields, read_card,
    replace_fields, simple_lte,
)
from res_route_tables import route_fields
from res_roundtrip import build_dat, parse_segment, rebuild_segment
from res_target_summary import CC

TARGETS = (
    "8A-7A-7A-3A-3A",
    "7A-7A-3A-3A-1A",
    "41C-28A-3A",
    "41C-3A-1A",
    "7A-3C-1A",
    "8A-3C-1A",
)
TABLE_FOR_COMPONENTS = {1: 36, 2: 38, 3: 40, 4: 42, 5: 44}
MIMO = {(1, 2): 0x12, (1, 3): 0x22, (3, 6): 0x12, (3, 8): 0x22}
ROUTE_FIELDS = [
    "target", "donor_record_index", "expression", "donor_field", "donor_row",
    "final_row", "route_status", "component", "donor_route_id", "donor_pair",
    "final_pair", "final_route_id", "descriptor_a", "descriptor_b",
    "a_status", "b_status",
]
AUDIT_FIELDS = [
    "card", "target", "record_index", "expression", "field", "status",
    "matching_rows", "signature",
]


def base_card_id(path):
    """'rf_config_XXXX_0_0.mbn' -> 'XXXX'; otherwise the file stem."""
    name = Path(path).name
    return name[10:14] if name.startswith("rf_config_") else Path(path).stem


def sha(data):
    return hashlib.sha256(data).hexdigest()


def field(entries, number):
    matches = [entry for entry in entries if entry[0] == number]
    if len(matches) != 1:
        raise ValueError(f"expected one field {number}, found {len(matches)}")
    return matches[0]


def insert_after_protobuf(data, existing_number, new_number, payload):
    entries = protobuf_fields(data)
    matches = [entry for entry in entries if entry[0] == existing_number]
    if not matches:
        raise ValueError(f"field {existing_number} not found")
    if any(entry[0] == new_number for entry in entries):
        raise ValueError(f"field {new_number} already exists")
    position = matches[-1][5]
    encoded = encode_varint(new_number << 3 | 2) + encode_varint(len(payload)) + payload
    return data[:position] + encoded + data[position:]


def route_node_tables(raw):
    top6 = field(protobuf_fields(raw), 6)[6]
    nested = protobuf_fields(top6)
    descriptors = field(nested, 1)[6]
    count_descriptors = field(nested, 2)[6]
    mappings = field(nested, 3)[6]
    count_mappings = field(nested, 4)[6]
    if len(descriptors) != count_descriptors * 12 or len(mappings) != count_mappings * 4:
        raise ValueError("field 6 table sizes do not match their counts")
    records = [descriptors[pos:pos + 12] for pos in range(0, len(descriptors), 12)]
    pairs = [struct.unpack_from("<HH", mappings, pos) for pos in range(0, len(mappings), 4)]
    return top6, records, pairs


def rrc_records(raw):
    rrc = field(protobuf_fields(raw), 7)[6]
    nested = protobuf_fields(rrc)
    packed = field(nested, 3)[6]
    count = field(nested, 7)[6]
    records = [packed[pos:pos + 50] for pos in range(0, len(packed), 50)]
    if len(records) < count or any(len(record) != 50 for record in records[:count]):
        raise ValueError("invalid LTE table")
    return records[:count]


def descriptor_signature(descriptor):
    code = struct.unpack_from("<H", descriptor)[0]
    if code % 4 not in (0, 2):
        raise ValueError(f"unsupported descriptor direction code: 0x{code:04x}")
    return (
        code // 4,
        code % 4 == 2,
        descriptor[2],
        struct.unpack_from("<H", descriptor, 6)[0],
        struct.unpack_from("<H", descriptor, 8)[0],
    )


def component_signature(component):
    band, dl_class, dl_ant, ul_class, _, _ = component
    if (dl_class, dl_ant) not in MIMO:
        raise ValueError(f"unsupported DL class/MIMO: {dl_class}/{dl_ant}")
    return (
        band,
        ul_class > 0,
        MIMO[(dl_class, dl_ant)],
        CC[chr(64 + ul_class)] * 200 if ul_class else 0,
        CC[chr(64 + dl_class)] * 200,
    )


def route_index(raw):
    _, descriptors, mappings = route_node_tables(raw)
    _, rows = route_fields(raw)
    index = collections.defaultdict(list)
    for number, table in rows.items():
        for row_index, row in enumerate(table):
            signature = tuple(sorted(
                descriptor_signature(descriptors[mappings[route_id][0]])
                for route_id in row[:-1]
            ))
            index[(number, signature)].append(row_index)
    return descriptors, mappings, rows, index


def ul_components(record):
    """How many components of an RRC record carry UL."""
    return sum(1 for part in components(record) if part[3] > 0)


def loose_signature(descriptor):
    """descriptor_signature, but UL presence read from the UL bandwidth instead of the direction code.

    In a UL CA route row only one component has direction code 2; the others keep code 0 but carry a UL
    bandwidth. Code 3 never starts a mapping in an LTE row, so it is read here as code 0 or 2 would be.
    """
    code = struct.unpack_from("<H", descriptor)[0]
    ul = struct.unpack_from("<H", descriptor, 6)[0]
    return (code // 4, ul > 0, descriptor[2], ul, struct.unpack_from("<H", descriptor, 8)[0])


def ul_ca_rows(record, number, signature, descriptors, mappings, rows):
    """The donor rows of a UL CA record (UL on two or more components), or None when they are not clean.

    The donor keeps one row per component that takes the UL path (direction code 2): for UL on B28 and B7,
    one row with code 2 on B28 and one with code 2 on B7, both with UL bandwidth on both. Accepted only when
    every row matching the record's signature (UL read from the bandwidth) has exactly one code-2 component,
    on a UL band, and the rows cover each UL band exactly once.
    """
    ul_bands = sorted(part[0] for part in components(record) if part[3] > 0)
    if len(set(ul_bands)) != len(ul_bands):
        return None
    hits = []
    for row_index, row in enumerate(rows.get(number, [])):
        firsts = [descriptors[mappings[route_id][0]] for route_id in row[:-1]]
        if tuple(sorted(loose_signature(d) for d in firsts)) != signature:
            continue
        code2 = [struct.unpack_from("<H", d)[0] // 4 for d in firsts if struct.unpack_from("<H", d)[0] % 4 == 2]
        if len(code2) != 1 or code2[0] not in ul_bands:
            return None
        hits.append((code2[0], row_index))
    if sorted(band for band, _ in hits) != ul_bands:
        return None
    return [row_index for _, row_index in sorted(hits)]


def canonical_row(row, descriptors, mappings):
    return (
        tuple((descriptors[a], descriptors[b]) for a, b in (mappings[rid] for rid in row[:-1])),
        row[-1],
    )


def match_targets(raw, targets, ul_ca=False):
    descriptors, mappings, rows, index = route_index(raw)
    matches = []
    for record_index, record in enumerate(rrc_records(raw)):
        expression = lte_expression(record)
        target = simple_lte(expression)
        if target not in targets:
            continue
        parts = list(components(record))
        number = TABLE_FOR_COMPONENTS[len(parts)]
        try:
            signature = tuple(sorted(component_signature(part) for part in parts))
            status = None
        except ValueError as error:
            signature = ()
            status = "unsupported_mimo" if "MIMO" in str(error) else "unsupported_descriptor"
        if status is None:
            hits = index.get((number, signature), [])
            status = {0: "no_match", 1: "unique"}.get(len(hits), "multiple")
        else:
            hits = []
        if ul_ca and status == "no_match" and ul_components(record) >= 2:
            ul_hits = ul_ca_rows(record, number, signature, descriptors, mappings, rows)
            if ul_hits is None:
                status = "ul_ca_unclear"
            else:
                for part, hit in enumerate(ul_hits):
                    matches.append({
                        "target": target, "record": record, "record_index": record_index,
                        "expression": expression, "field": number, "signature": signature,
                        "status": "ul_ca", "hits": ul_hits, "donor_row": hit, "ul_ca_part": part,
                        "donor_descriptors": descriptors, "donor_mappings": mappings, "donor_rows": rows,
                    })
                continue
        matches.append({
            "target": target,
            "record": record,
            "record_index": record_index,
            "expression": expression,
            "field": number,
            "signature": signature,
            "status": status,
            "hits": hits,
            "donor_row": hits[0] if len(hits) == 1 else None,
            "donor_descriptors": descriptors,
            "donor_mappings": mappings,
            "donor_rows": rows,
        })
    return matches


def audit_cards(cards_dir, targets, output):
    rows = []
    summary = {}
    for path in sorted(cards_dir.glob("rf_config_*_0_0.mbn")):
        card = path.name[10:14]
        raw = zlib.decompress(read_card(path)["dat"][6:])
        matches = match_targets(raw, targets)
        counts = collections.Counter(match["status"] for match in matches)
        summary[card] = {"records": len(matches), **dict(sorted(counts.items()))}
        for match in matches:
            rows.append({
                "card": card,
                "target": match["target"],
                "record_index": match["record_index"],
                "expression": match["expression"],
                "field": match["field"],
                "status": match["status"],
                "matching_rows": ";".join(map(str, match["hits"])),
                "signature": ";".join("/".join(map(str, part)) for part in match["signature"]),
            })
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=AUDIT_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("donor", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--targets", nargs="+", default=TARGETS)
    parser.add_argument("--marker-index", type=int)
    parser.add_argument("--marker-sha")
    parser.add_argument("--audit-cards", type=Path)
    parser.add_argument(
        "--ul-ca", action="store_true",
        help="also take UL CA sub-variants: copy the donor's row for each UL band that takes the UL path",
    )
    args = parser.parse_args()
    if (args.marker_index is None) != (args.marker_sha is None):
        parser.error("--marker-index and --marker-sha must be used together")

    base = read_card(args.base)
    donor = read_card(args.donor)
    base_raw = base["raw"]
    donor_raw = donor["raw"]
    if build_dat(base_raw, base["dat"][1]) != base["dat"]:
        raise SystemExit("base DAT round trip failed")
    if rebuild_segment(base["header"], base["items"], base["trailer"],
                       {base["item"]["path"]: base["dat"]}) != base["segment"]:
        raise SystemExit("base MCFG segment round trip failed")

    targets = tuple(args.targets)
    matches = match_targets(donor_raw, targets, ul_ca=args.ul_ca)
    by_target = collections.Counter(match["target"] for match in matches)
    missing = [target for target in targets if not by_target[target]]
    invalid = [match for match in matches if match["status"] not in ("unique", "ul_ca")]
    if missing or invalid:
        details = [f"missing={missing}"] if missing else []
        details += [
            f"{m['target']} record {m['record_index']}: {m['status']} {m['hits']}"
            for m in invalid
        ]
        raise SystemExit("donor route matching failed: " + "; ".join(details))

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    audit_summary = None
    if args.audit_cards:
        audit_summary = audit_cards(args.audit_cards, targets, out / "target-audit.tsv")

    top6, base_descriptors, base_mappings = route_node_tables(base_raw)
    _, base_rows = route_fields(base_raw)
    descriptors = list(base_descriptors)
    mappings = list(base_mappings)
    final_rows = {number: list(table) for number, table in base_rows.items()}
    appended_rows = collections.defaultdict(list)
    descriptor_lookup = {}
    for index, descriptor in enumerate(descriptors):
        descriptor_lookup.setdefault(descriptor, index)
    mapping_lookup = {}
    for index, (a, b) in enumerate(mappings):
        mapping_lookup.setdefault((descriptors[a], descriptors[b]), index)
    canonical_lookup = {}
    route_origin = {}
    for number, table in final_rows.items():
        for row_index, row in enumerate(table):
            key = (number, canonical_row(row, descriptors, mappings))
            canonical_lookup.setdefault(key, row_index)
            route_origin.setdefault(key, "base")

    def descriptor_index(raw):
        if raw in descriptor_lookup:
            return descriptor_lookup[raw], "existing"
        descriptors.append(raw)
        index = len(descriptors) - 1
        descriptor_lookup[raw] = index
        return index, "appended"

    for match in matches:
        number = match["field"]
        donor_row = match["donor_rows"][number][match["donor_row"]]
        donor_descriptors = match["donor_descriptors"]
        donor_mappings = match["donor_mappings"]
        key = (number, canonical_row(donor_row, donor_descriptors, donor_mappings))
        if key in canonical_lookup:
            match["final_row"] = canonical_lookup[key]
            match["route_status"] = "existing_base" if route_origin[key] == "base" else "reused_added"
            continue
        route_ids = []
        for donor_route_id in donor_row[:-1]:
            donor_a, donor_b = donor_mappings[donor_route_id]
            raw_pair = (donor_descriptors[donor_a], donor_descriptors[donor_b])
            if raw_pair in mapping_lookup:
                route_id = mapping_lookup[raw_pair]
            else:
                base_a, _ = descriptor_index(raw_pair[0])
                base_b, _ = descriptor_index(raw_pair[1])
                mappings.append((base_a, base_b))
                route_id = len(mappings) - 1
                mapping_lookup[raw_pair] = route_id
            route_ids.append(route_id)
        new_row = tuple(route_ids) + (donor_row[-1],)
        final_rows.setdefault(number, []).append(new_row)
        appended_rows[number].append(new_row)
        match["final_row"] = len(final_rows[number]) - 1
        match["route_status"] = "added"
        canonical_lookup[key] = match["final_row"]
        route_origin[key] = "added"

    new_field6 = replace_fields(top6, {
        1: b"".join(descriptors),
        2: len(descriptors),
        3: b"".join(struct.pack("<HH", *pair) for pair in mappings),
        4: len(mappings),
    })
    base_field5 = field(protobuf_fields(base_raw), 5)[6]
    replacements = {}
    pending_inserts = []
    for number, table in appended_rows.items():
        payload = b"".join(struct.pack(f"<{len(row)}H", *row) for row in table)
        entries = protobuf_fields(base_field5)
        existing = [entry for entry in entries if entry[0] == number]
        if existing:
            replacements[number] = existing[0][6] + payload
        else:
            lower = [candidate for candidate in TABLE_FOR_COMPONENTS.values()
                     if candidate < number and any(entry[0] == candidate for entry in entries)]
            if not lower:
                raise SystemExit(f"cannot place new route field {number}")
            pending_inserts.append((max(lower), number, payload))
    new_field5 = replace_fields(base_field5, replacements) if replacements else base_field5
    for existing_number, new_number, payload in pending_inserts:
        new_field5 = insert_after_protobuf(new_field5, existing_number, new_number, payload)

    base_records = list(base["records"])
    marker_key = None
    if args.marker_index is not None:
        marker = base_records[args.marker_index]
        if sha(marker) != args.marker_sha:
            raise SystemExit("marker record SHA-256 mismatch")
        marker_key = simple_lte(lte_expression(marker))
        if [i for i, record in enumerate(base_records)
                if simple_lte(lte_expression(record)) == marker_key] != [args.marker_index]:
            raise SystemExit("marker key is not unique")
        base_records = base_records[:args.marker_index] + base_records[args.marker_index + 1:]
    # A UL CA record has one match per route row; the RRC record itself goes in once.
    added_records = list(dict.fromkeys(match["record"] for match in matches))
    if set(added_records) & set(base_records):
        raise SystemExit("a donor RRC record already exists in base")
    records = base_records + added_records
    new_rrc = replace_fields(base["rrc_raw"], {3: b"".join(records), 7: len(records)})
    new_raw = replace_fields(base_raw, {5: new_field5, 6: new_field6, 7: new_rrc})
    dat = build_dat(new_raw, base["dat"][1])
    segment = rebuild_segment(base["header"], base["items"], base["trailer"],
                              {base["item"]["path"]: dat})

    if rrc_records(new_raw) != records:
        raise SystemExit("RRC append validation failed")
    _, check_descriptors, check_mappings = route_node_tables(new_raw)
    if check_descriptors[:len(base_descriptors)] != base_descriptors:
        raise SystemExit("original descriptors changed")
    if check_mappings[:len(base_mappings)] != base_mappings:
        raise SystemExit("original mappings changed")
    if check_descriptors != descriptors or check_mappings != mappings:
        raise SystemExit("route table round trip failed")
    _, check_route_rows = route_fields(new_raw)
    if check_route_rows != final_rows:
        raise SystemExit("route rows changed during protobuf rebuild")
    for number, table in base_rows.items():
        if check_route_rows[number][:len(table)] != table:
            raise SystemExit(f"original route field {number} changed")
    for match in matches:
        row = check_route_rows[match["field"]][match["final_row"]]
        expected = canonical_row(match["donor_rows"][match["field"]][match["donor_row"]],
                                 match["donor_descriptors"], match["donor_mappings"])
        if canonical_row(row, check_descriptors, check_mappings) != expected:
            raise SystemExit(f"route descriptor mismatch for {match['target']}")
        for route_id in row[:-1]:
            a, b = check_mappings[route_id]
            if a >= len(check_descriptors) or b >= len(check_descriptors):
                raise SystemExit(f"dangling descriptor in route ID {route_id}")

    old_top = protobuf_fields(base_raw)
    new_top = protobuf_fields(new_raw)
    if [entry[0] for entry in old_top] != [entry[0] for entry in new_top]:
        raise SystemExit("top-level field order changed")
    for old, new in zip(old_top, new_top):
        if old[0] not in (5, 6, 7) and old[6] != new[6]:
            raise SystemExit(f"top-level field {old[0]} changed")
    old_rrc = protobuf_fields(base["rrc_raw"])
    new_rrc_fields = protobuf_fields(new_rrc)
    if [entry[0] for entry in old_rrc] != [entry[0] for entry in new_rrc_fields]:
        raise SystemExit("RRC field order changed")
    for old, new in zip(old_rrc, new_rrc_fields):
        if old[0] not in (3, 7) and old[6] != new[6]:
            raise SystemExit(f"RRC field {old[0]} changed")
    _, segment_items, _ = parse_segment(segment)
    if next(item for item in segment_items if item.get("path") == base["item"]["path"])["data"] != dat:
        raise SystemExit("MCFG segment validation failed")

    card = base_card_id(args.base)
    prefix = f"{card}-twca-routed-marker" if marker_key else f"{card}-twca-routed"
    (out / f"{prefix}-res.dat").write_bytes(dat)
    (out / f"{prefix}-res.protobuf").write_bytes(new_raw)
    (out / f"{prefix}-ph2.bin").write_bytes(segment)
    cmn_item = next(item for item in base["items"] if item.get("path", "").endswith("_cmn.dat"))
    (out / f"{card}-original-cmn.dat").write_bytes(cmn_item["data"])

    report_rows = []
    base_descriptor_set = set(base_descriptors)
    for match in matches:
        donor_row = match["donor_rows"][match["field"]][match["donor_row"]]
        final_row = final_rows[match["field"]][match["final_row"]]
        for component, (donor_route_id, final_route_id) in enumerate(zip(donor_row[:-1], final_row[:-1])):
            donor_a, donor_b = match["donor_mappings"][donor_route_id]
            raw_a = match["donor_descriptors"][donor_a]
            raw_b = match["donor_descriptors"][donor_b]
            report_rows.append({
                "target": match["target"],
                "donor_record_index": match["record_index"],
                "expression": match["expression"],
                "donor_field": match["field"],
                "donor_row": match["donor_row"],
                "final_row": match["final_row"],
                "route_status": match["route_status"],
                "component": component,
                "donor_route_id": f"0x{donor_route_id:04X}",
                "donor_pair": f"{donor_a}/{donor_b}",
                "final_pair": f"{mappings[final_route_id][0]}/{mappings[final_route_id][1]}",
                "final_route_id": f"0x{final_route_id:04X}",
                "descriptor_a": raw_a.hex(),
                "descriptor_b": raw_b.hex(),
                "a_status": "existing" if raw_a in base_descriptor_set else "appended",
                "b_status": "existing" if raw_b in base_descriptor_set else "appended",
            })
    with (out / "routes.tsv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=ROUTE_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(report_rows)

    target_summary = collections.defaultdict(list)
    for match in matches:
        final_row = final_rows[match["field"]][match["final_row"]]
        target_summary[match["target"]].append({
            "donor_record_index": match["record_index"],
            "rrc_expression": match["expression"],
            "rrc_record_sha256": sha(match["record"]),
            "donor_field": match["field"],
            "donor_row": match["donor_row"],
            "final_row": match["final_row"],
            "route_status": match["route_status"],
            "final_route_ids": [f"0x{route_id:04X}" for route_id in final_row[:-1]],
        })
    summary = {
        "base": str(args.base),
        "donor": str(args.donor),
        "targets": target_summary,
        "target_records": len(added_records),
        "target_records_with_unique_donor_route": sum(match["status"] == "unique" for match in matches),
        "ul_ca_records": len({match["record"] for match in matches if match["status"] == "ul_ca"}),
        "ul_ca_route_rows": sum(match["status"] == "ul_ca" for match in matches),
        "route_match": "unique band + UL presence + DL MIMO + UL/DL bandwidth descriptor signature",
        "mimo_mapping": {"2Rx": "0x12", "4Rx": "0x22"},
        "bandwidth_unit": "100 kHz",
        "lte_before": len(base["records"]),
        "lte_base_kept": len(base_records),
        "lte_added": len(added_records),
        "lte_after": len(records),
        "marker_removed": marker_key,
        "field6_descriptors_before": len(base_descriptors),
        "field6_descriptors_after": len(descriptors),
        "field6_descriptors_appended": len(descriptors) - len(base_descriptors),
        "route_mappings_before": len(base_mappings),
        "route_mappings_after": len(mappings),
        "route_mappings_appended": len(mappings) - len(base_mappings),
        "route_rows_appended": {str(number): len(table) for number, table in appended_rows.items()},
        "route_rows_reused_from_base": sum(match["route_status"] == "existing_base" for match in matches),
        "route_rows_reused_from_added": sum(match["route_status"] == "reused_added" for match in matches),
        "metadata_byte": f"0x{dat[1]:02X}",
        "raw_size": len(new_raw),
        "dat_size": len(dat),
        "dat_sha256": sha(dat),
        "cmn_sha256": sha(cmn_item["data"]),
        "all_route_ids_resolve": True,
        "base_records_preserved_in_order": True,
        "route_signature_validated_on_donor": True,
        "rffe_hardware_verified": False,
        "efs_loader_verified": False,
        "audit": audit_summary,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    hash_files = [
        out / f"{prefix}-res.dat",
        out / f"{prefix}-res.protobuf",
        out / f"{prefix}-ph2.bin",
        out / f"{card}-original-cmn.dat",
        out / "routes.tsv",
    ]
    if audit_summary is not None:
        hash_files.append(out / "target-audit.tsv")
    (out / "SHA256SUMS").write_text("".join(f"{sha(path.read_bytes())}  {path.name}\n" for path in hash_files))
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
