#!/usr/bin/env python3
"""Summarize Taiwan CA targets from new_rfcard_parser.py XML outputs."""

import argparse
import csv
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

LTE_BANDS = {1, 3, 7, 8, 28, 38, 41}
NR_BANDS = {1, 28, 38, 77, 78}
CC = {
    "A": 1, "B": 2, "C": 2, "D": 3, "E": 4, "F": 5,
    "G": 2, "H": 3, "I": 4, "J": 5, "K": 6,
    "L": 2, "M": 3, "N": 4, "O": 5,
}
TARGETS = {
    "cht_7a7a3a3a1a": "7A-7A-3A-3A-1A",
    "cht_8a7a7a3a3a": "8A-7A-7A-3A-3A",
    "fet_38a28a7a3a1a": "38A-28A-7A-3A-1A",
    "fet_41c28a7a3a1a": "41C-28A-7A-3A-1A",
}
CARRIERS = {
    "cht_plmn_lte_max_cc": ({"466-11", "466-92"}, {1, 3, 7, 8, 28}),
    "fet_plmn_lte_max_cc": ({"466-01", "466-06", "466-88"}, {1, 3, 7, 28, 38, 41}),
    "twm_plmn_lte_max_cc": ({"466-97", "466-99", "466-89"}, None),
}
FIELDS = [
    "card", "lte_ca", "nr_ca", "endc", "nrdc",
    "tw_lte_records", "tw_lte_max_cc", "tw_nr_records", "tw_nr_max_cc",
    "tw_endc_records", "tw_endc_max_cc", *TARGETS, *CARRIERS,
]


def parts(expression, tech=None):
    return [
        (int(band), CC.get(bw_class, 0))
        for prefix, band, bw_class in re.findall(r"([BN])(\d+)([A-Z_])", expression)
        if tech is None or prefix == tech
    ]


def cc(expression, tech=None):
    return sum(value for _, value in parts(expression, tech))


def simple_lte(expression):
    return "-".join(band + bw_class for band, bw_class in re.findall(r"B(\d+)([A-Z])", expression))


def simple_whitelist(expression):
    result = []
    for item in expression.split("-"):
        match = re.fullmatch(r"(\d+)([A-Z])[A-Z]?", item)
        if match:
            result.append(match.group(1) + match.group(2))
    return "-".join(result)


def load_whitelist(path):
    result = {name: set() for name in CARRIERS}
    plmn_to_carrier = {
        plmn: name for name, (plmns, _) in CARRIERS.items() for plmn in plmns
    }
    current = None
    for line in path.read_text().splitlines():
        if line.startswith("# "):
            current = line[2:]
            continue
        carrier = plmn_to_carrier.get(current)
        if not carrier:
            continue
        for combo in line.split(";"):
            simple = simple_whitelist(combo)
            if simple:
                result[carrier].add(simple)
    return result


def read_sections(path):
    root = ET.parse(path).getroot()
    return {
        section.tag: [item.text or "" for item in section]
        for section in root.findall(".//combo_group/*")
        if section.tag.startswith("ca_")
    }


def summarize(path, whitelist):
    sections = read_sections(path)
    lte = sections.get("ca_4g_combos", [])
    nr = sections.get("ca_5g_combos", [])
    endc = sections.get("ca_4g_5g_combos", [])
    simple_ltes = {simple_lte(item) for item in lte}

    def in_bands(items, bands, tech):
        return [
            item for item in items
            if (values := parts(item, tech)) and all(band in bands for band, _ in values)
        ]

    tw_lte = in_bands(lte, LTE_BANDS, "B")
    tw_nr = in_bands(nr, NR_BANDS, "N")
    tw_endc = [
        item for item in endc
        if all(band in LTE_BANDS for band, _ in parts(item, "B"))
        and all(band in NR_BANDS for band, _ in parts(item, "N"))
    ]
    row = {
        "card": path.stem,
        "lte_ca": len(lte),
        "nr_ca": len(nr),
        "endc": len(endc),
        "nrdc": len(sections.get("ca_5g_5g_combos", [])),
        "tw_lte_records": len(tw_lte),
        "tw_lte_max_cc": max((cc(item, "B") for item in tw_lte), default=0),
        "tw_nr_records": len(tw_nr),
        "tw_nr_max_cc": max((cc(item, "N") for item in tw_nr), default=0),
        "tw_endc_records": len(tw_endc),
        "tw_endc_max_cc": max((cc(item) for item in tw_endc), default=0),
    }
    for name, target in TARGETS.items():
        row[name] = int(target in simple_ltes)
    for name, (_, network) in CARRIERS.items():
        candidates = simple_ltes & whitelist[name]
        if network is not None:
            candidates = {
                combo for combo in candidates
                if all(int(band) in network for band in re.findall(r"\d+", combo))
            }
        row[name] = max(
            (sum(CC[bw_class] for bw_class in re.findall(r"(?:^|-)\d+([A-Z])(?:[A-Z]?)(?=-|$)", combo))
             for combo in candidates),
            default=0,
        )
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cards", type=Path, help="directory containing XXXX.xml files")
    parser.add_argument("--plmn-full", type=Path, required=True)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    files = sorted(args.cards.glob("*.xml"))
    if not files:
        raise SystemExit(f"no XML files in {args.cards}")
    whitelist = load_whitelist(args.plmn_full)
    rows = [summarize(path, whitelist) for path in files]
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} cards to {args.output}")


if __name__ == "__main__":
    main()
