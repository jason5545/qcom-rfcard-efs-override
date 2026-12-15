#!/usr/bin/env python3
"""Compare CC route tables (field 36/38/40/42/44) with RRC combo depth.

Each RF card carries fixed-width route tables inside RES field 5:
    field 36 = 1CC, 38 = 2CC, 40 = 3CC, 42 = 4CC, 44 = 5CC
Rows are uint16 route IDs terminated with 0x1fff / 0x3fff.

The modem only advertises CA combos it has an RF route for, so this script
checks across all 43 shipped cards whether the highest route table always
matches the deepest RRC combo.  It prints the ladder and can dump a TSV.
"""

import argparse
import collections
import csv
import struct
import sys
import zlib
from pathlib import Path

from res_roundtrip import mcfg_segment, parse_segment
from res_cht5cc import lte_expression, simple_lte, protobuf_fields
from res_target_summary import CC

TABLES = {36: 4, 38: 6, 40: 8, 42: 10, 44: 12}  # field -> row width in bytes
TERMINATORS = {0x1FFF, 0x3FFF, 0x01FF}


def load_res(mbn):
    blob = mbn.read_bytes()
    _, segment = mcfg_segment(blob)
    _, items, _ = parse_segment(segment)
    item = next(i for i in items if i.get("path", "").endswith("_res.dat"))
    dat = item["data"]
    if dat[0] != 0x07:
        raise ValueError("unexpected DAT tag")
    return zlib.decompress(dat[6:])


def field(entries, number):
    return [entry for entry in entries if entry[0] == number][0][6]


def rrc_keys(raw):
    rrc = protobuf_fields(field(protobuf_fields(raw), 7))
    lte = field(rrc, 3)
    count = field(rrc, 7)
    records = [lte[pos:pos + 50] for pos in range(0, len(lte), 50)][:count]
    return [simple_lte(lte_expression(record)) for record in records]


def route_fields(raw):
    entries = protobuf_fields(field(protobuf_fields(raw), 5))
    counts = collections.Counter(entry[0] for entry in entries)
    rows = {}
    for number, width in TABLES.items():
        matches = [entry for entry in entries if entry[0] == number]
        if not matches:
            continue
        payload = matches[0][6]
        if len(payload) % width:
            raise ValueError(f"field {number} is not a multiple of {width}")
        rows[number] = [
            struct.unpack_from(f"<{width // 2}H", payload, pos)
            for pos in range(0, len(payload), width)
        ]
    return counts, rows


def cc_count(key):
    return sum(CC[token[-1]] for token in key.split("-"))


def describe(mbn):
    raw = load_res(mbn)
    keys = rrc_keys(raw)
    counts, rows = route_fields(raw)
    deepest = max(cc_count(key) for key in keys)
    highest_table = 0
    for number in rows:
        highest_table = max(highest_table, {36: 1, 38: 2, 40: 3, 42: 4, 44: 5}[number])
    return {
        "card": mbn.name.split("_")[2],
        "deepest_rrc_cc": deepest,
        "highest_route_table_cc": highest_table,
        "has_5cc_table": int(44 in rows),
        "lte_records": len(keys),
        "rows_1cc": len(rows.get(36, [])),
        "rows_2cc": len(rows.get(38, [])),
        "rows_3cc": len(rows.get(40, [])),
        "rows_4cc": len(rows.get(42, [])),
        "rows_5cc": len(rows.get(44, [])),
        "fields": ";".join(f"{k}x{v}" for k, v in sorted(counts.items()) if k in TABLES),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cards", type=Path, help="directory with rf_config_*_0_0.mbn")
    parser.add_argument("--tsv", type=Path)
    args = parser.parse_args()

    files = sorted(args.cards.glob("rf_config_*_0_0.mbn"))
    if not files:
        sys.exit(f"no rf_config_*.mbn under {args.cards}")

    results = [describe(path) for path in files]
    mismatches = [
        row for row in results
        if row["deepest_rrc_cc"] >= 5 and not row["has_5cc_table"]
    ]
    extra = [
        row for row in results
        if row["has_5cc_table"] and row["deepest_rrc_cc"] < 5
    ]

    print(f"{'card':6} {'maxCC':>5} {'table':>5} {'f44':>3} {'LTE':>5} "
          f"{'1cc':>4} {'2cc':>4} {'3cc':>4} {'4cc':>4} {'5cc':>4}")
    for row in results:
        print(f"{row['card']:6} {row['deepest_rrc_cc']:5} "
              f"{row['highest_route_table_cc']:5} {row['has_5cc_table']:3} "
              f"{row['lte_records']:5} {row['rows_1cc']:4} {row['rows_2cc']:4} "
              f"{row['rows_3cc']:4} {row['rows_4cc']:4} {row['rows_5cc']:4}")

    print(f"\ncards={len(results)}  >=5CC without f44: {len(mismatches)}  "
          f"f44 without >=5CC: {len(extra)}")
    if mismatches:
        print("  mismatches:", [row["card"] for row in mismatches])
    for row in results:
        if row["deepest_rrc_cc"] != row["highest_route_table_cc"]:
            print(f"  note: {row['card']} maxCC={row['deepest_rrc_cc']} "
                  f"but highest table={row['highest_route_table_cc']}")

    if args.tsv:
        with args.tsv.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(results[0]), delimiter="\t",
                                    lineterminator="\n")
            writer.writeheader()
            writer.writerows(results)
        print(f"wrote {args.tsv}")


if __name__ == "__main__":
    main()
