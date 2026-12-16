#!/usr/bin/env python3
"""Propose sr_rsrc_idx repairs for res_twca_routes.py's current B28+UL build.

  res_sr_resource_solver.py BASE.mbn DONOR.mbn BUILD_DIR --output-dir DIR

BUILD_DIR must contain the sorted generator's res.protobuf, routes.tsv and
summary.json. The solver reuses stock 0542 resources where possible and translates
B7 4RX donor entries from the two stock B7 2RX path pairs. The B7 translation and
retention of the donor's first/tail values are inferences for review, not facts
established by the RF trace.
"""

import argparse
import collections
import csv
import hashlib
import json
import struct
from pathlib import Path

from res_cht5cc import encode_varint, protobuf_fields, read_card, read_varint
from res_route_tables import route_fields
from res_twca_routes import route_node_tables


def one(entries, number):
    return next(entry for entry in entries if entry[0] == number)


def resource_entries(raw, number=31):
    top5 = one(protobuf_fields(raw), 5)[6]
    return [entry[6] for entry in protobuf_fields(top5) if entry[0] == number]


def resource_values(entry):
    outer = one(protobuf_fields(entry), 1)[6]
    packed = one(protobuf_fields(outer), 1)[6]
    values = []
    pos = 0
    while pos < len(packed):
        value, pos = read_varint(packed, pos)
        values.append(value)
    if len(values) != 18:
        raise ValueError(f"resource entry has {len(values)} values instead of 18")
    return values


def encode_resource(values):
    packed = b"".join(encode_varint(value) for value in values)
    inner = b"\x0a" + encode_varint(len(packed)) + packed
    return b"\x0a" + encode_varint(len(inner)) + inner


def signature(descriptor):
    code = struct.unpack_from("<H", descriptor)[0]
    return code // 4, code % 4, descriptor[2]


def paths(values):
    return tuple(value for value in values[2:14:2] if value != 255)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("donor", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()

    base = read_card(args.base)
    donor = read_card(args.donor)
    _, base_desc, base_maps = route_node_tables(base["raw"])
    _, donor_desc, donor_maps = route_node_tables(donor["raw"])
    _, base_rows = route_fields(base["raw"])
    base_resources = [resource_values(entry) for entry in resource_entries(base["raw"])]
    donor_resources = [resource_values(entry) for entry in resource_entries(donor["raw"])]
    protobufs = list(args.build.glob("*-res.protobuf"))
    if len(protobufs) != 1:
        raise SystemExit(f"expected one *-res.protobuf in {args.build}, found {len(protobufs)}")
    _, new_desc, new_maps = route_node_tables(protobufs[0].read_bytes())
    routes = list(csv.DictReader((args.build / "routes.tsv").open(), delimiter="\t"))
    summary = json.loads((args.build / "summary.json").read_text())
    first_new_id = summary["route_mappings_before"]
    new_ids = sorted({int(row["final_route_id"], 16) for row in routes
                      if int(row["final_route_id"], 16) >= first_new_id})

    by_exact = collections.defaultdict(set)
    by_signature = collections.defaultdict(set)
    by_band_mimo = collections.defaultdict(set)
    resource_usage = collections.Counter()
    for route_id, (a, b) in enumerate(base_maps):
        by_exact[base_desc[a]].add(b)
        by_signature[signature(base_desc[a])].add(b)
        by_band_mimo[(signature(base_desc[a])[0], signature(base_desc[a])[2])].add(b)
    for table in base_rows.values():
        for row in table:
            for route_id in row[:-1]:
                resource_usage[base_maps[route_id][1]] += 1

    # B7 4RX: translate donor 2RX pairs to the two stock 0542 pairs.
    r1 = (55, 58, 56, 59)
    r2 = (56, 59, 55, 58)
    translated = {}
    translation_notes = {}
    target_donor_indices = sorted({int(row["donor_pair"].split("/")[1]) for row in routes})
    for donor_index in target_donor_indices:
        values = donor_resources[donor_index]
        a_indices = {int(row["donor_pair"].split("/")[0]) for row in routes
                     if int(row["donor_pair"].split("/")[1]) == donor_index}
        if not any(signature(donor_desc[a])[0] == 7 and signature(donor_desc[a])[2] == 0x22
                   for a in a_indices):
            continue
        rx = values[2:10:2]
        if len([value for value in rx if value != 255]) != 4:
            raise ValueError((donor_index, rx))
        first_pair = tuple(rx[:2])
        donor_tx = values[10:14:2]
        if any(value != 255 for value in donor_tx):
            base_rx, order = r2, "R2 stock PCell pair [56,59]/TX61 first"
        elif first_pair == (95, 98):
            base_rx, order = r2, "R2 PCell pair [56,59] first"
        elif first_pair in {(220, 97), (221, 98), (101, 104), (94, 97)}:
            base_rx, order = r1, "R1 SCell pair [55,58] first"
        else:
            raise ValueError(f"unmapped B7 donor pair {donor_index}: {first_pair}")
        mapped = list(values)
        mapped[2:10:2] = base_rx
        mapped[3:10:2] = [0, 0, 0, 0]
        if any(value != 255 for value in donor_tx):
            if not all(value in {106, 107, 255} for value in donor_tx):
                raise ValueError(f"unmapped B7 TX {donor_index}: {donor_tx}")
            mapped[10] = 61
            mapped[11] = 0
            mapped[12] = 255
            mapped[13] = 255
        else:
            mapped[10:14] = [255, 255, 255, 255]
        translated[donor_index] = mapped
        translation_notes[donor_index] = (
            order + f"; donor RX{rx} -> {list(base_rx)}; "
            f"TX{donor_tx} -> {[mapped[10], mapped[12]]}"
        )

    appended_values = []
    appended_index = {}
    for donor_index in sorted(translated):
        values = translated[donor_index]
        if values not in appended_values:
            appended_values.append(values)
        appended_index[donor_index] = len(base_resources) + appended_values.index(values)
    all_resources = base_resources + appended_values

    choices = {}
    methods = {}
    reasons = {}
    for route_id in new_ids:
        a, _ = new_maps[route_id]
        donor_pair = next(row["donor_pair"] for row in routes
                          if int(row["final_route_id"], 16) == route_id)
        donor_a, donor_b = map(int, donor_pair.split("/"))
        if new_desc[a] != donor_desc[donor_a]:
            raise ValueError(f"route {route_id} descriptor does not match its donor")
        donor_value = donor_resources[donor_b]
        exact = by_exact[new_desc[a]]
        same = by_signature[signature(new_desc[a])]
        if donor_b in translated:
            chosen = appended_index[donor_b]
            methods[route_id] = "B"
            reasons[route_id] = translation_notes[donor_b] + "; first/tail retained from donor"
        else:
            if exact:
                domain, level = exact, "exact descriptor"
            elif same:
                domain, level = same, "same band/direction/RX layers; bandwidth ignored"
            else:
                domain = by_band_mimo[(signature(new_desc[a])[0], signature(new_desc[a])[2])]
                level = "same band/RX layers; direction is a superset"
            if not domain:
                raise ValueError(f"no candidate for route {route_id}")

            def score(b):
                value = base_resources[b]
                return (
                    level == "exact descriptor",
                    value[:2] == donor_value[:2],
                    value[16:18] == donor_value[16:18],
                    resource_usage[b],
                    -b,
                )

            chosen = max(domain, key=score)
            methods[route_id] = "A"
            selected = base_resources[chosen]
            reasons[route_id] = (
                f"{level}; donor first/tail={donor_value[:2]}/{donor_value[16:18]}, "
                f"selected={selected[:2]}/{selected[16:18]}, paths={list(paths(selected))}"
            )
        choices[route_id] = chosen

    unique_rows = {}
    for target, matches in summary["targets"].items():
        for match in matches:
            unique_rows.setdefault((match["donor_field"], match["final_row"]), {
                "field": match["donor_field"],
                "final_row": match["final_row"],
                "route_ids": match["final_route_ids"],
                "targets": set(),
            })["targets"].add(target)
    checked_rows = []
    conflict_rows = []
    for key, row in sorted(unique_rows.items()):
        ids = [int(value, 16) for value in row["route_ids"]]
        components = []
        for position, route_id in enumerate(ids):
            a, b = new_maps[route_id]
            selected_b = choices.get(route_id, b)
            band = signature(new_desc[a])[0]
            components.append((position, band, route_id, selected_b, paths(all_resources[selected_b])))
        conflicts = []
        for i, left in enumerate(components):
            for right in components[i + 1:]:
                if left[1] == right[1]:
                    continue
                shared = sorted(set(left[4]) & set(right[4]))
                if shared:
                    conflicts.append({"left": left[:4], "right": right[:4], "shared_paths": shared})
        record = {
            "field": row["field"], "final_row": row["final_row"],
            "targets": sorted(row["targets"]), "components": components, "conflicts": conflicts,
        }
        checked_rows.append(record)
        if conflicts:
            conflict_rows.append(record)

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    decision_fields = [
        "route_id", "a", "wrong_b", "donor_pair", "method", "selected_b",
        "band", "direction", "mimo", "selected_paths", "targets", "reason",
    ]
    with (out / "mapping_decisions.tsv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=decision_fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for route_id in new_ids:
            a, wrong_b = new_maps[route_id]
            donor_pair = next(row["donor_pair"] for row in routes
                              if int(row["final_route_id"], 16) == route_id)
            sig = signature(new_desc[a])
            targets = sorted({row["target"] for row in routes
                              if int(row["final_route_id"], 16) == route_id})
            writer.writerow({
                "route_id": route_id, "a": a, "wrong_b": wrong_b, "donor_pair": donor_pair,
                "method": methods[route_id], "selected_b": choices[route_id],
                "band": sig[0], "direction": sig[1], "mimo": f"0x{sig[2]:02x}",
                "selected_paths": ",".join(map(str, paths(all_resources[choices[route_id]]))),
                "targets": ",".join(targets), "reason": reasons[route_id],
            })
    with (out / "resource_appends.tsv").open("w", newline="") as stream:
        fields = ["new_b", "donor_b", "values", "encoded_hex", "translation"]
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for donor_index in sorted(translated):
            values = translated[donor_index]
            writer.writerow({
                "new_b": appended_index[donor_index], "donor_b": donor_index,
                "values": " ".join(map(str, values)),
                "encoded_hex": encode_resource(values).hex(" "),
                "translation": translation_notes[donor_index],
            })
    with (out / "row_conflicts.tsv").open("w", newline="") as stream:
        fields = ["field", "final_row", "targets", "components", "conflicts"]
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in checked_rows:
            writer.writerow({
                "field": row["field"], "final_row": row["final_row"],
                "targets": ",".join(row["targets"]),
                "components": ";".join(
                    f"B{band}:rid{rid}:b{b}:paths{list(ps)}"
                    for _, band, rid, b, ps in row["components"]
                ),
                "conflicts": json.dumps(row["conflicts"], ensure_ascii=False),
            })
    target_counts = collections.defaultdict(lambda: {"rows": 0, "conflicted_rows": 0})
    for row in checked_rows:
        for target in row["targets"]:
            target_counts[target]["rows"] += 1
            target_counts[target]["conflicted_rows"] += bool(row["conflicts"])
    with (out / "target_summary.tsv").open("w", newline="") as stream:
        fields = ["target", "unique_route_rows", "conflicted_rows", "all_mappings_resolved"]
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for target in summary["targets"]:
            writer.writerow({
                "target": target,
                "unique_route_rows": target_counts[target]["rows"],
                "conflicted_rows": target_counts[target]["conflicted_rows"],
                "all_mappings_resolved": not target_counts[target]["conflicted_rows"],
            })

    a_only = sorted({new_desc[new_maps[route_id][0]] for route_id in new_ids} - set(base_desc))
    result = {
        "base": str(args.base),
        "donor": str(args.donor),
        "build": str(args.build),
        "new_mappings": len(new_ids),
        "methods": dict(sorted(collections.Counter(methods.values()).items())),
        "field6_descriptors_before": len(base_desc),
        "field6_descriptors_a_only_appended": len(a_only),
        "field6_descriptors_after": len(base_desc) + len(a_only),
        "route_mappings_before": len(base_maps),
        "route_mappings_after": len(base_maps) + len(new_ids),
        "field5_31_before": len(base_resources),
        "field5_31_appended": len(appended_values),
        "field5_31_after": len(all_resources),
        "selected_b_max": max(choices.values()),
        "all_selected_b_in_range": all(b < len(all_resources) for b in choices.values()),
        "unique_target_route_rows": len(checked_rows),
        "conflicted_rows": len(conflict_rows),
        "b7_first_tail_semantics": "inference: donor first/tail values retained; not established by the RF trace",
        "b7_path_translation": "inference: stock B7 2RX pairs [55,58] and [56,59]/TX61 form the 4RX entries",
    }
    (out / "solver_summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    hash_files = [out / name for name in (
        "mapping_decisions.tsv", "resource_appends.tsv", "row_conflicts.tsv",
        "target_summary.tsv", "solver_summary.json",
    )]
    (out / "SHA256SUMS").write_text("".join(f"{sha(path)}  {path.name}\n" for path in hash_files))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
