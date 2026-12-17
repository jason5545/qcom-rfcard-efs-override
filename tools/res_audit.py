#!/usr/bin/env python3
"""Check a RES against the rules every stock card keeps, independently of the tools that built it.

    res_audit.py CARD [--stock STOCK]

CARD and STOCK are rf_config_XXXX_0_0.mbn files, *_res.dat files (as the tools write them) or EFS copies of one. With
--stock, only what CARD breaks and STOCK (the card as shipped) does not is a failure, so a stock card's own quirks
(SUL records without a route) are not counted against a build. Exit status 1 on any failure.

The rules, each read from the stock rows of 137 cards (docs/findings.md, «What the receivers are» and «NR-CA»):

- receivers: two components of different bands never hold one receiver or RX PLL (resource_receivers); two carriers
  of one band hold the same receivers and PLL or none in common; the carriers of a contiguous NR component hold
  receivers of their own; every contiguous component resolves to a 5.65 / 5.66 list of its class's length; with
  --stock, no resource names a receiver the stock card's do not (a donor of another chip can).
- order: every LTE CA and NR-CA table is in band order (row_band_key) and every EN-DC table in res_endc.row_key
  order, so the modem's binary search finds each run.
- EN-DC: every record matches exactly one route row on its signature.
- NR-CA: every record, for every band group with UL taken as PCell, is served by the row the modem's search finds
  (res_nrca.found_row).
"""

import argparse
import collections
import itertools
import sys
import zlib
from pathlib import Path

import rf_descriptor as rd
import res_endc as E
import res_nrca as N
from res_cht5cc import protobuf_fields, read_card


def load_raw(path):
    data = Path(path).read_bytes()
    if path.suffix == ".mbn":
        return read_card(path)["raw"]
    # A tool's *_res.dat (tag, metadata byte, four bytes, zlib) or its EFS copy (the metadata byte left out).
    for start in (6, 5):
        try:
            return zlib.decompress(data[start:])
        except zlib.error:
            continue
    raise ValueError(f"{path}: not an MBN or a RES DAT")


def label(comp):
    return f"{'B' if comp['tech'] == E.LTE_TECH else 'n'}{comp['band']}{'C' if comp['contiguous'] else ''}"


def row_problems(comps):
    """Why a route row breaks the receiver rules, or []."""
    out = []
    for c in comps:
        if c["contiguous"]:
            want = {3: 2, 4: 3}.get(rd.dl_class(c["descriptor"]))
            if len(c["resources"]) != want:
                out.append(f"{label(c)} resolves to {len(c['resources'])} carriers")
            for va, vc in itertools.combinations(c["resources"], 2):
                if E.resource_receivers(va) & E.resource_receivers(vc):
                    out.append(f"{label(c)} carriers share receivers")
    for a, c in itertools.combinations(comps, 2):
        same = (a["tech"], a["band"]) == (c["tech"], c["band"])
        for va in a["resources"]:
            for vc in c["resources"]:
                if same:
                    if E.receiver_relation(va, vc) is None:
                        out.append(f"{label(a)}/{label(c)} share a PLL but not its receivers")
                elif E.resource_receivers(va) & E.resource_receivers(vc):
                    out.append(f"{label(a)}/{label(c)} hold one receiver")
    return out


def receivers_of(raw):
    card = E.Card(raw)
    return set().union(*(E.resource_receivers(v) for v in card.r31 + card.r61))


def audit(raw, have=None):
    """{rule: set of findings} for a RES; [have]: the receivers the card as shipped names."""
    card = E.Card(raw)
    found = collections.defaultdict(set)
    for number, table in card.rows.items():
        keyfn = E.row_key if number in E.ENDC_FIELDS else N.row_band_key
        keys = [keyfn(r, card.descriptors, card.mappings) for r in table]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            found["order"].add(f"field {number} out of order")
        for row in table:
            comps = card.components(row)
            if have is not None and any(E.resource_receivers(v) - have for c in comps for v in c["resources"]):
                found["receivers"].add(f"field {number} {'+'.join(label(c) for c in comps)}: a receiver the stock card lacks")
            for problem in row_problems(comps):
                found["receivers"].add(f"field {number} {'+'.join(label(c) for c in comps)}: {problem}")
    rrc_raw = E.field(protobuf_fields(raw), 7)[6]
    if E.has_endc(raw):
        rrc = E.Rrc(rrc_raw)
        sig_rows = collections.Counter()
        for number in E.ENDC_FIELDS:
            for row in card.rows.get(number, []):
                sig = tuple(sorted(E.descriptor_signature(c["descriptor"]) for c in card.components(row)))
                sig_rows[(number, sig)] += 1
        for k in range(len(rrc.refs)):
            bgs, _ = rrc.record(k)
            number = E.ENDC_TABLE_FOR_COMPONENTS.get(len(bgs))
            hits = sig_rows[(number, tuple(sorted(E.bg_signature(bg) for bg in bgs)))]
            if hits != 1:
                found["endc"].add(f"{E.record_expression(bgs)} matches {hits} route rows")
    if N.has_nrca(raw):
        rrc = E.Rrc(rrc_raw, E.NRCA_RRC)
        for k in range(len(rrc.refs)):
            bgs, _ = rrc.record(k)
            number = N.NRCA_TABLE_FOR_COMPONENTS.get(len(bgs))
            table = card.rows.get(number, [])
            for pcell, bg in enumerate(bgs):
                if not E.bg_get(bg, "ul_bw_class"):
                    continue
                if N.found_row(table, card.descriptors, card.mappings, bgs, pcell) is None:
                    found["nrca"].add(f"{E.record_expression(bgs)} with {N.nrca_name([bg])} as PCell has no row")
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("card", type=Path)
    parser.add_argument("--stock", type=Path)
    args = parser.parse_args()
    found = audit(load_raw(args.card), receivers_of(load_raw(args.stock)) if args.stock else None)
    stock = audit(load_raw(args.stock)) if args.stock else {}
    failures = 0
    for rule in ("order", "receivers", "endc", "nrca"):
        own = sorted(found.get(rule, set()) - stock.get(rule, set()))
        known = len(found.get(rule, set()) & stock.get(rule, set()))
        print(f"{rule}: {len(own)} failing" + (f" ({known} also on the stock card)" if known else ""))
        for item in own[:20]:
            print(f"  {item}")
        failures += len(own)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
