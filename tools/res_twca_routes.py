#!/usr/bin/env python3
"""Add Taiwan LTE CA combos with uniquely matched RF route rows.

Route matching uses each component's band, UL presence, DL MIMO, and UL/DL
bandwidth. It does not use RRC or route-row ordering.

A route ID is a field 6.3 mapping (bg_info_idx, sr_rsrc_idx): the first index is
a field 6.1 descriptor, copied from the donor; the second indexes the LTE
single-radio resources of field 5.31, which name the card's own sig_paths and so
are never copied. ResourceTranslator picks the base card's resource for each
component the way the donor row pairs its bands, with the donor's sig_paths
translated to the base's, and keeps bands of one row off each other's LNA inputs
(the base cmn); a resource the base lacks but can express is appended to 5.31
(5.32 counts it). A sub-variant whose paths the base card cannot express, or
whose mid/high-band path pairs the base never routes together, is left out and
listed in summary.json.

New route rows are inserted where they sort, not appended: the modem finds a
row with a binary search (lower bound) over the table ordered by the band of
each component in row order, so a row out of that order is never found and the
RF allocation for that combo fails (TRM then takes the modem down). Every
stock card is in this order; the build checks that it stays so and that a
simulated lower-bound search finds every added row.

  res_twca_routes.py BASE.mbn DONOR.mbn --output-dir DIR [--ul-ca] \
      [--targets ... | --targets all] [--marker-index 51 --marker-sha SHA256] [--audit-cards CARD_DIR]

--targets all takes every combo the donors have (one to five components), and with --endc every band too.
--experimental-lte-pairs takes a second pass over missing single-uplink LTE A+A records (docs/lte-pairs.md).
"""

import argparse
import collections
import csv
import hashlib
import itertools
import json
import struct
import zlib
from pathlib import Path

import rf_descriptor as rd
from five_g_pack import is_pack, read_pack
from res_endc import (
    merge_endc_reports, DEFAULT_LTE_BANDS, DEFAULT_NR_BANDS, NRCA_RRC, add_endc, endc_count, has_endc, own_combos,
    parse_band_set, resource_receivers,
)
from res_nrca import add_nrca, has_nrca, merge_nrca_reports, nrca_count, power_classes
from res_cht5cc import (
    components, encode_varint, lte_expression, protobuf_fields, read_card,
    read_varint, replace_fields, simple_lte,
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
# (DL class, DL antennas) -> MIMO byte. Class A, C, D and E (one to four contiguous carriers) at 2 or 4 layers; the
# donors route class D and E on 60 / 80 MHz descriptors. Class B (two carriers apart in one band) is left out: the
# donors route it sometimes as class C, sometimes as two class A carriers, and often neither.
MIMO = {(1, 2): 0x12, (1, 3): 0x22, (3, 6): 0x12, (3, 8): 0x22,
        (4, 12): 0x12, (4, 15): 0x22, (5, 20): 0x12, (5, 24): 0x22}
ROUTE_FIELDS = [
    "target", "donor_record_index", "expression", "donor_field", "donor_row",
    "final_row", "route_status", "component", "donor_route_id", "donor_pair",
    "final_pair", "final_route_id", "descriptor_a", "donor_paths", "paths",
    "a_status", "resource_status",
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
    size = rd.descriptor_size(len(descriptors), count_descriptors)
    if len(mappings) != count_mappings * 4:
        raise ValueError("field 6 table sizes do not match their counts")
    records = rd.split(descriptors, size)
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
    """(band, UL, MIMO byte, UL bandwidth, DL bandwidth); a 10-byte descriptor gives them from its own places."""
    code = rd.code(descriptor)
    if code % 4 not in (0, 2) or (rd.is_ki(descriptor) and code >> 11):
        raise ValueError(f"unsupported descriptor direction code: 0x{code:04x}")
    return (
        rd.band(descriptor),
        rd.has_ul(descriptor),
        rd.mimo(descriptor),
        rd.ul_bandwidth(descriptor),
        rd.dl_bandwidth(descriptor),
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
    ul = rd.ul_bandwidth(descriptor)
    return (rd.band(descriptor), ul > 0, rd.mimo(descriptor), ul, rd.dl_bandwidth(descriptor))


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
        code2 = [rd.band(d) for d in firsts if rd.has_ul(d)]
        if len(code2) != 1 or code2[0] not in ul_bands:
            return None
        hits.append((code2[0], row_index))
    if sorted(band for band, _ in hits) != ul_bands:
        return None
    return [row_index for _, row_index in sorted(hits)]


def row_band_key(row, descriptors, mappings):
    """The modem's sort key of a route row: the band of each component, in row order."""
    return tuple(rd.band(descriptors[mappings[route_id][0]]) for route_id in row[:-1])


def lower_bound(keys, key):
    """The modem's search (rfc_ca_bg_entries_binary_search): lower bound, mid = (lo + hi) // 2."""
    lo, hi = 0, len(keys)
    while lo < hi:
        mid = (lo + hi) // 2
        if keys[mid] < key:
            lo = mid + 1
        else:
            hi = mid
    return lo


def upper_bound(keys, key):
    lo, hi = 0, len(keys)
    while lo < hi:
        mid = (lo + hi) // 2
        if keys[mid] <= key:
            lo = mid + 1
        else:
            hi = mid
    return lo


def band_order_inversions(table, descriptors, mappings):
    keys = [row_band_key(row, descriptors, mappings) for row in table]
    return [i for i in range(1, len(keys)) if keys[i] < keys[i - 1]]


def reachable(table, row_index, descriptors, mappings):
    """Whether the modem's lower-bound search lands in the run of equal keys that holds this row."""
    keys = [row_band_key(row, descriptors, mappings) for row in table]
    position = lower_bound(keys, keys[row_index])
    while position < len(keys) and keys[position] == keys[row_index]:
        if position == row_index:
            return True
        position += 1
    return False


def canonical_row(row, descriptors, mappings):
    return (
        tuple((descriptors[a], descriptors[b]) for a, b in (mappings[rid] for rid in row[:-1])),
        row[-1],
    )


def combo_keys(raw):
    """Every combo key of the card's LTE CA records that has a route table (one to five components), in record
    order: what --targets all looks for in each donor."""
    keys = []
    for record in rrc_records(raw):
        if len(list(components(record))) in TABLE_FOR_COMPONENTS:
            key = simple_lte(lte_expression(record))
            if key not in keys:
                keys.append(key)
    return keys


def tx_variant_rows(number, hits, descriptors, mappings, rows):
    """The hits of one record when they differ only in byte 11 of their 12-byte descriptors, component by component;
    else None. The donor keeps such rows side by side (01 and 02) and the record names none of them, so all go in."""
    if len(hits) < 2:
        return None
    def key(row_index):
        out = []
        for route_id in rows[number][row_index][:-1]:
            descriptor = descriptors[mappings[route_id][0]]
            if len(descriptor) != 12:
                return None
            out.append(descriptor[:11] + b"\0")
        return out
    first = key(hits[0])
    if first is None or any(key(hit) != first for hit in hits):
        return None
    return list(hits)


def match_targets(raw, targets, ul_ca=False, tx_variants=False):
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
        # --targets all: rows that differ only in byte 11 go in together.
        if tx_variants and status == "multiple":
            tx_hits = tx_variant_rows(number, hits, descriptors, mappings, rows)
            if tx_hits is not None:
                for hit in tx_hits:
                    matches.append({
                        "target": target, "record": record, "record_index": record_index,
                        "expression": expression, "field": number, "signature": signature,
                        "status": "tx_variants", "hits": tx_hits, "donor_row": hit,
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
    for path in sorted(cards_dir.glob("rf_config_*_0_0*.mbn")):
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


LOW_BANDS = frozenset({5, 8, 12, 13, 14, 17, 18, 19, 20, 26, 28, 29, 71})
"""LTE bands below 1 GHz. Their receive paths are shared with mid/high bands on the stock cards (B8 63/64 sit on the
same devices 0/1 as B3 36/39 in the RF trace, in the same rows), so a low-band path pair the base card never shows
does not count against a translated row."""


def resource_values(entry):
    """The 18 packed varints of a field 5.31 (LTE single-radio resource) entry: v[2,4,6,8] RX0-3 and v[10,12]
    TX0-1 sig_path (255 = unused), the rest kept as they are."""
    outer = field(protobuf_fields(entry), 1)[6]
    packed = field(protobuf_fields(outer), 1)[6]
    values = []
    pos = 0
    while pos < len(packed):
        value, pos = read_varint(packed, pos)
        values.append(value)
    if len(values) != 18:
        raise ValueError(f"resource entry has {len(values)} values instead of 18")
    return tuple(values)


def encode_resource(values):
    packed = b"".join(encode_varint(value) for value in values)
    inner = b"\x0a" + encode_varint(len(packed)) + packed
    return b"\x0a" + encode_varint(len(inner)) + inner


def lte_resources(raw):
    """Field 5.31 entries and their values; 5.32 must count them."""
    entries = protobuf_fields(field(protobuf_fields(raw), 5)[6])
    payloads = [entry[6] for entry in entries if entry[0] == 31]
    if field(entries, 32)[6] != len(payloads):
        raise ValueError("field 5.32 does not count field 5.31")
    values = [resource_values(payload) for payload in payloads]
    if any(encode_resource(v) != payload for v, payload in zip(values, payloads)):
        raise ValueError("field 5.31 entry does not re-encode to the same bytes")
    return values


RX_SLOTS = range(2, 10, 2)
TX_SLOTS = range(10, 14, 2)
PATH_SLOTS = range(2, 14, 2)


def slot_used(values, k):
    """Whether the slot at k names a path: 255, 255 names none."""
    return values[k] != 255 or values[k + 1] != 255


def slot_path(values, k):
    """The sig_path of the slot at k: two bytes, low first. As res_endc.py's."""
    return values[k] | (values[k + 1] << 8)


def set_slot_path(values, k, path):
    values[k] = path & 0xFF
    values[k + 1] = path >> 8


def resource_paths(values):
    return [slot_path(values, k) for k in PATH_SLOTS if slot_used(values, k)]



def resource_shape(values):
    """(RX paths, TX paths)."""
    return sum(slot_used(values, k) for k in RX_SLOTS), sum(slot_used(values, k) for k in TX_SLOTS)


def descriptor_band(descriptor):
    return rd.band(descriptor)


def lna_ports(cmn_raw, kind=13):
    """sig_path -> the receiver LNA inputs it uses, from the card's cmn.

    cmn field 1 holds the sig_path list (field 31: count, then one entry per path with the path number in field 1)
    and, in the same order, one field 44 per path: the chain of devices along it, each a message with type (1),
    device (2) and port (3). Type 13 is the transceiver: (device, port) is the LNA input. On 0542, B3 36 and B7 56 are
    both transceiver 70 port 8 (RF trace: device 0), and no stock row puts two bands on one LNA input; cards with
    wideband LNAs (0550, 0680) do share some, so this is the base card's own rule, read from its own cmn.
    """
    inner = protobuf_fields(field(protobuf_fields(cmn_raw), 1)[6])
    paths = []
    for entry in protobuf_fields(field(inner, 31)[6]):
        if entry[0] == 2:
            numbers = protobuf_fields(entry[6])
            paths.append(numbers[0][6] if numbers else 0)
    chains = rd.cmn_path_chains(inner, paths)
    ports = {}
    for path, chain in zip(paths, chains):
        found = set()
        for element in protobuf_fields(chain):
            if element[0] != 2:
                continue
            values = {item[0]: item[6] for item in protobuf_fields(element[6]) if item[1] == 0}
            if values.get(1, 0) == kind:
                found.add((values.get(2, 0), values.get(3, 0)))
        ports[path] = frozenset(found)
    return ports


def tracker_ports(cmn_raw):
    """sig_path -> the envelope tracker outputs (device, port) on a transmit path's chain, type 2: one per transmit
    device (res_endc.py EndcTranslator.trackers). Two bands that transmit in one row go through two of them, unless
    the base card's own rows pair those paths."""
    return lna_ports(cmn_raw, kind=2)


def card_cmn(card):
    """The decompressed cmn of a card read by read_card."""
    item = next(item for item in card["items"] if item.get("path", "").endswith("_cmn.dat"))
    return zlib.decompress(item["data"][6:])


def route_usage(descriptors, mappings, rows):
    """Descriptor bytes -> resources it maps to in the route rows; resource -> bands that use it."""
    by_descriptor = collections.defaultdict(set)
    bands = collections.defaultdict(set)
    for table in rows.values():
        for row in table:
            for route_id in row[:-1]:
                a, b = mappings[route_id]
                by_descriptor[descriptors[a]].add(b)
                bands[b].add(descriptor_band(descriptors[a]))
    return by_descriptor, bands


def top_path(counter):
    """The most voted path; the lower path number on a tie."""
    return min(counter.items(), key=lambda item: (-item[1], item[0]))[0]


class ResourceTranslator:
    """Picks the base card's single-radio resources (field 5.31) for a donor route row.

    The second index of a field 6.3 mapping is sr_rsrc_idx into 5.31, the card's own sig_path numbering, so a donor
    resource is never copied. The donor is the same phone family with more receive paths configured; its rows say how
    the phone pairs bands. Its sig_paths are translated by votes learned from what both cards carry: for every
    descriptor both cards route, base and donor resources with the same first/tail values and the same used slots
    are aligned slot by slot. A donor path with no vote has no base counterpart (for example B7's third and fourth
    antenna on 0542), and a row using it is dropped.

    For each component every base resource of that band and shape (RX, TX count) is a candidate; when none is fully
    consistent with the votes, a new resource is offered: the top voted paths, each followed by the value the base's
    own resources put after that path, and the donor's first/tail values.
    The row takes the combination that, in order: has the fewest mid/high-band path pairs the base never shows in one
    row; has the fewest such pairs overall plus vote mismatches; matches the most top votes and first/tail values.
    Paths of different bands in one row must not repeat, nor share an LNA input of the base card's cmn
    ([lna_ports]), nor hold one receiver ([resource_receivers]) unless the base's own rows pair those two resources;
    two carriers of one band hold the same receivers and PLL or none in common, as in every stock row (a build from
    OnePlus 15 donors put B3 + B3 on one PLL with two receiver pairs). A row is accepted only when every path pair
    between two bands that are not low bands is one the
    base card's own rows show together. Separate LNA inputs alone are not enough: on 0542, sig_paths 35 and 150 run
    through the same devices, yet the stock rows use 150 (and 147 for B1) only next to a high band (B41), and the
    donor does the same next to B7. A build that took a B7 + B3 pairing on LNA inputs alone picked 35, and FET's
    28A-7A-3A with B28 as PCell crash-looped the modem (trm_rf_alloc.cpp:1696, bands 0x8000044; 2026-12-15 21:44).

    [same_paths] are the donor's paths the base card has as they are (res_subband.same_paths: the same number,
    direction, bands and device chain). The base card's own rows say nothing of such a path when it uses it in none
    of them, so the donor's rows speak for it: a path with no vote translates to itself, two of them that a donor row
    puts on two bands count as a pair the base routes together, and a donor resource made of them alone is one more
    candidate, as the donor has it. Where both cards route a path, the votes chose the same number on 91 of 91 of
    0355's and 0351's (2026-12-21). The Ace 6T's 0355 has no LTE CA row for B1 on path 32, B3 on 68 or B41 on 133 and
    134, which its sister card 0351 routes through the same devices: 367 -> 430 LTE CA with every donor. Not tried on
    a phone.
    """

    def __init__(self, base_descriptors, base_mappings, base_rows, base_resources,
                 donor_descriptors, donor_mappings, donor_rows, donor_resources, base_lna_ports, base_trackers=None,
                 same_paths=frozenset()):
        self.base_resources = base_resources
        self.same_paths = same_paths
        self.lna = base_lna_ports
        self.trackers = base_trackers or {}
        # TX path sets of two bands on one tracker output (tracker_ports) in a base row.
        self.shared_tx = set()
        self.donor_descriptors = donor_descriptors
        self.donor_mappings = donor_mappings
        self.donor_resources = donor_resources
        base_use, base_bands = route_usage(base_descriptors, base_mappings, base_rows)
        donor_use, _ = route_usage(donor_descriptors, donor_mappings, donor_rows)
        self.votes = collections.defaultdict(collections.Counter)
        for descriptor, base_indexes in base_use.items():
            band = descriptor_band(descriptor)
            for x in donor_use.get(descriptor, ()):
                dv = donor_resources[x]
                for b in base_indexes:
                    bv = base_resources[b]
                    if dv[:2] != bv[:2] or dv[16:] != bv[16:]:
                        continue
                    if any(slot_used(bv, k) != slot_used(dv, k) for k in PATH_SLOTS):
                        continue
                    for k in PATH_SLOTS:
                        if slot_used(bv, k):
                            self.votes[(band, slot_path(dv, k))][slot_path(bv, k)] += 1
        same_pairs = set()
        for table in donor_rows.values():
            for row in table:
                parts = [(descriptor_band(donor_descriptors[donor_mappings[r][0]]),
                          [p for p in resource_paths(donor_resources[donor_mappings[r][1]]) if p in same_paths])
                         for r in row[:-1]]
                for band, paths in parts:
                    for p in paths:
                        if (band, p) not in self.votes:
                            self.votes[(band, p)][p] = 1
                for (band1, paths1), (band2, paths2) in itertools.combinations(parts, 2):
                    if band1 != band2:
                        same_pairs.update(frozenset((p, q)) for p in paths1 for q in paths2)
        self.candidates = collections.defaultdict(list)
        for b in sorted(base_bands):
            for band in sorted(base_bands[b]):
                self.candidates[(band,) + resource_shape(base_resources[b])].append(b)
        self.stock_pairs = same_pairs
        # Resource pairs that hold a PLL together on two bands of one base row (resource_receivers); empty on every
        # stock card.
        self.shared_receivers = set()
        for table in base_rows.values():
            for row in table:
                parts = [(descriptor_band(base_descriptors[base_mappings[r][0]]),
                          resource_paths(base_resources[base_mappings[r][1]])) for r in row[:-1]]
                for (band1, paths1), (band2, paths2) in itertools.combinations(parts, 2):
                    if band1 != band2:
                        self.stock_pairs.update(frozenset((p, q)) for p in paths1 for q in paths2)
                for r1, r2 in itertools.combinations(row[:-1], 2):
                    a, b = base_mappings[r1], base_mappings[r2]
                    if descriptor_band(base_descriptors[a[0]]) == descriptor_band(base_descriptors[b[0]]):
                        continue
                    v1, v2 = tuple(base_resources[a[1]]), tuple(base_resources[b[1]])
                    if resource_receivers(v1) & resource_receivers(v2):
                        self.shared_receivers.update({(v1, v2), (v2, v1)})
                    t1, t2 = self.tx_set(v1), self.tx_set(v2)
                    if self.outputs(t1) & self.outputs(t2):
                        self.shared_tx.update({(t1, t2), (t2, t1)})
        self.cache = {}

    def tx_set(self, values):
        return frozenset(slot_path(values, k) for k in TX_SLOTS if slot_used(values, k))

    def outputs(self, tx):
        return set().union(*(self.trackers.get(p, ()) for p in tx))

    def options(self, band, dv):
        """(score, vote mismatches, resource) per candidate: an int index into the base 5.31, or a values tuple."""
        slots = [k for k in PATH_SLOTS if slot_used(dv, k)]
        for k in slots:
            if (band, slot_path(dv, k)) not in self.votes:
                return None, f"B{band} sig_path {slot_path(dv, k)} has no base counterpart"
        tops = {k: top_path(self.votes[(band, slot_path(dv, k))]) for k in slots}
        result = []
        for b in self.candidates.get((band,) + resource_shape(dv), []):
            bv = self.base_resources[b]
            mismatches = sum(slot_path(bv, k) not in self.votes[(band, slot_path(dv, k))] for k in slots)
            score = sum(slot_path(bv, k) == tops[k] for k in slots) + 2 * (bv[:2] == dv[:2]) + (bv[16:] == dv[16:])
            result.append((score, mismatches, b))
        if not any(mismatches == 0 for _, mismatches, _ in result):
            values = list(dv)
            for k in slots:
                set_slot_path(values, k, tops[k])
            # The votes can put two of the base's 2RX sets into one 4RX resource. On 0305 B7's 291, 301 and 661, 663
            # are the same two LNA inputs, so that is two antennas named twice: 151 rows of a build had it, none of
            # the card's own, and the modem had crashed on B1 + B7 (2026-12-20, trm_rf_alloc.cpp:2441); whether these
            # rows alone were why has not been tried on a phone.
            inputs = [i for k in RX_SLOTS if slot_used(values, k) for i in self.lna.get(slot_path(values, k), ())]
            if len(inputs) == len(set(inputs)):
                result.append((-1, 0, tuple(values)))
        # A donor resource made of paths the base has as they are, as the donor has it ([same_paths]).
        if slots and all(slot_path(dv, k) in self.same_paths for k in slots) and not any(self.values(c[2]) == tuple(dv) for c in result):
            inputs = [i for k in RX_SLOTS if slot_used(dv, k) for i in self.lna.get(slot_path(dv, k), ())]
            if len(inputs) == len(set(inputs)):
                result.append((-1, 0, tuple(dv)))
        return result, None

    def values(self, resource):
        return tuple(self.base_resources[resource] if isinstance(resource, int) else resource)

    def paths(self, resource):
        return resource_paths(self.values(resource))

    def components(self, donor_row):
        """(band, donor resource values) per component of a donor row."""
        return [(descriptor_band(self.donor_descriptors[a]), self.donor_resources[b])
                for a, b in (self.donor_mappings[route_id] for route_id in donor_row[:-1])]

    def search(self, bands, options):
        """The best combination of one option per component: (rank, resources), or None when every one clashes.

        Depth first in itertools.product order. A pick that clashes with an earlier one is not followed, and a branch
        whose best reachable rank is not strictly better than the best so far is cut: unseen pairs and mismatches
        only grow with depth, and a later combination wins only when strictly better. Same result as trying every
        combination, without the millions of them the big cards (2,000 LTE combos) would take.
        """
        n = len(options)
        paths = [[set(self.paths(c[2])) for c in opts] for opts in options]
        inputs = [[set().union(*(self.lna.get(p, ()) for p in ps)) for ps in level] for level in paths]
        values = [[self.values(c[2]) for c in opts] for opts in options]
        receivers = [[resource_receivers(v) for v in level] for level in values]
        tx = [[self.tx_set(v) for v in level] for level in values]
        outputs = [[self.outputs(t) for t in level] for level in tx]
        max_score = [0] * (n + 1)
        for d in range(n - 1, -1, -1):
            max_score[d] = max_score[d + 1] + max((c[0] for c in options[d]), default=0)
        ordered = [[self.paths(c[2]) for c in opts] for opts in options]
        best = [None]
        chosen = [0] * n

        def visit(depth, unseen_mid, unseen, mismatches, score):
            if depth == n:
                rank = (-unseen_mid, -(unseen + mismatches), score)
                if best[0] is None or rank > best[0][0]:
                    best[0] = (rank, [options[d][chosen[d]][2] for d in range(n)])
                return
            for k, choice in enumerate(options[depth]):
                add = add_mid = 0
                clash = False
                for i in range(depth):
                    left = chosen[i]
                    if bands[i] == bands[depth]:
                        # Two carriers of one band: the same receivers and PLL, or none in common (every stock row).
                        a, b = receivers[i][left], receivers[depth][k]
                        if a != b and a & b:
                            clash = True
                            break
                        continue
                    if paths[i][left] & paths[depth][k] or inputs[i][left] & inputs[depth][k] or (
                            receivers[i][left] & receivers[depth][k]
                            and (values[i][left], values[depth][k]) not in self.shared_receivers) or (
                            outputs[i][left] & outputs[depth][k]
                            and (tx[i][left], tx[depth][k]) not in self.shared_tx):
                        clash = True
                        break
                    count = sum(frozenset((p, q)) not in self.stock_pairs for p in ordered[i][left] for q in ordered[depth][k])
                    add += count
                    if bands[i] not in LOW_BANDS and bands[depth] not in LOW_BANDS:
                        add_mid += count
                if clash:
                    continue
                mid, total, mis, sc = unseen_mid + add_mid, unseen + add, mismatches + choice[1], score + choice[0]
                if best[0] is not None and (-mid, -(total + mis), sc + max_score[depth + 1]) <= best[0][0]:
                    continue
                chosen[depth] = k
                visit(depth + 1, mid, total, mis, sc)

        visit(0, 0, 0, 0, 0)
        return best[0]

    def translate(self, donor_row):
        """(resources per component, None) or (None, reason)."""
        key = tuple(donor_row)
        if key in self.cache:
            return self.cache[key]
        bands = []
        options = []
        for band, dv in self.components(donor_row):
            choices, reason = self.options(band, dv)
            if choices is None:
                self.cache[key] = (None, reason)
                return self.cache[key]
            bands.append(band)
            options.append(choices)
        best = self.search(bands, options)
        if best is None:
            result = (None, "every choice repeats a sig_path, an LNA input or a receiver between two bands")
        elif best[0][0] < 0:
            result = (None, f"{-best[0][0]} mid/high-band sig_path pairs the base card never routes together")
        else:
            result = (best[1], None)
        self.cache[key] = result
        return result

    def lower(self, donor_row):
        """A donor row the base cannot route, with some 4RX components taken at 2RX: (resources, lowered component
        indexes), or None.

        On 0542 a band on the first antenna pins its switch (cmn device 61 port 10: B1/B3 state 00, or 03 next to
        B41; B7 0b), so B7 leaves B1/B3 their third and fourth antenna only, and B7 itself has two. The donor
        cards have no sub-variant that small, so one is made: the fewest mid/high-band components are lowered to
        2RX (the first such set in order) so that the row passes the same checks as any other. A lowered component
        takes any of the base's own 2RX resources of its band with the same number of TX paths.
        """
        components = self.components(donor_row)
        bands = [band for band, _ in components]
        four = [i for i, (band, dv) in enumerate(components)
                if band not in LOW_BANDS and resource_shape(dv)[0] == 4]
        for count in range(1, len(four) + 1):
            for lowered in itertools.combinations(four, count):
                options = []
                for i, (band, dv) in enumerate(components):
                    if i in lowered:
                        choices = [(0, 0, b) for b in self.candidates.get((band, 2, resource_shape(dv)[1]), [])]
                    else:
                        choices, _ = self.options(band, dv)
                    if not choices:
                        break
                    options.append(choices)
                else:
                    best = self.search(bands, options)
                    if best is not None and best[0][0] == 0:
                        return best[1], lowered
        return None


LOWER_ANTENNAS = {3: 2, 8: 6}
"""RRC dl_ant of a component at 4 layers -> the same class at 2 (class A 3 -> 2, class C 8 -> 6). Records of one
combo that differ in MIMO differ in these bytes only (checked on 0542, 0550, 0850)."""


def lower_record(record, donor_descriptors_of_row, lowered):
    """The RRC record with the lowered row components at 2 layers, and their descriptors at 2RX.

    A row component is matched to its record component by signature. Returns (record, descriptors) or None when
    a lowered component has no 2-layer form.
    """
    parts = list(components(record))
    used = set()
    record = bytearray(record)
    descriptors = list(donor_descriptors_of_row)
    for i in lowered:
        signature = descriptor_signature(descriptors[i])
        for j, part in enumerate(parts):
            if j not in used and component_signature(part) == signature and part[2] in LOWER_ANTENNAS:
                break
        else:
            return None
        used.add(j)
        record[2 + 8 * j + 3] = LOWER_ANTENNAS[parts[j][2]]
        descriptors[i] = rd.at_two_layers(descriptors[i])
    return bytes(record), descriptors


def ul_qam_indexes(records):
    """(UL class, UL antennas) -> the UL QAM index the card's own records use, for those with only one.

    A record component's byte 6 is an index of the card's own: 0542 and 0850 write 1 on every class A UL and 3 on
    class C, the 055x and 068x cards 2 and 5. A donor record therefore takes the base card's index; left as they are,
    one sub-variant from two donors would also look like two."""
    seen = collections.defaultdict(set)
    for record in records:
        for _, _, _, ul_class, ul_ant, qam in components(record):
            if ul_class:
                seen[(ul_class, ul_ant)].add(qam)
    return {key: next(iter(values)) for key, values in seen.items() if len(values) == 1}


def with_base_qam(record, indexes):
    """The record with the base card's UL QAM indexes, or None when the base has none for one of its ULs."""
    out = bytearray(record)
    for i in range(6):
        band, _, _, ul_class, ul_ant, _ = struct.unpack_from("<HBBBBB", record, 2 + 8 * i)
        if band and ul_class:
            if (ul_class, ul_ant) not in indexes:
                return None
            out[2 + 8 * i + 6] = indexes[(ul_class, ul_ant)]
    return bytes(out)


def plan_donor(card_id, donor_raw, targets, ul_ca, lower_mimo, base_records, taken, qam, make_translator,
               tx_variants=False):
    """One donor's sub-variants the base card can route and [taken] (base and earlier donors' records) lacks.

    Returns (planned matches, every match, record -> (match, reason) for those left out).
    """
    _, donor_descriptors, donor_mappings = route_node_tables(donor_raw)
    _, donor_rows = route_fields(donor_raw)
    donor_resources = lte_resources(donor_raw)
    translator = make_translator(donor_descriptors, donor_mappings, donor_rows, donor_resources)
    donor_record_set = {with_base_qam(record, qam) for record in rrc_records(donor_raw)}
    all_matches = match_targets(donor_raw, targets, ul_ca=ul_ca, tx_variants=tx_variants)
    dropped = collections.OrderedDict()
    lowered_records = set()
    for match in all_matches:
        match["donor_card"] = card_id
        match["donor_resources"] = donor_resources
        record = with_base_qam(match["record"], qam)
        match["donor_record"] = record or match["record"]
        if record is None:
            dropped.setdefault(match["donor_record"], (match, "the base card has no UL QAM index for its UL class"))
            continue
        match["record"] = record
        if match["status"] not in ("unique", "ul_ca", "tx_variants"):
            dropped.setdefault(record, (match, f"{match['status']} {match['hits']}"))
            continue
        if record in base_records:
            dropped.setdefault(record, (match, "the base card already has it"))
            continue
        if record in taken:
            continue
        donor_row = donor_rows[match["field"]][match["donor_row"]]
        match["descriptors"] = [donor_descriptors[donor_mappings[route_id][0]] for route_id in donor_row[:-1]]
        resources, reason = translator.translate(donor_row)
        if resources is None and lower_mimo and match["status"] == "unique":
            # A UL CA sub-variant is never lowered: its two TX paths would have to be checked against each other.
            found = translator.lower(donor_row)
            made = lower_record(record, match["descriptors"], found[1]) if found else None
            if made is not None:
                match["record"], match["descriptors"] = made
                match["lowered"] = [descriptor_band(match["descriptors"][i]) for i in found[1]]
                match["expression"] = lte_expression(match["record"])
                resources = found[0]
                if (match["record"] in lowered_records or match["record"] in donor_record_set
                        or match["record"] in base_records or match["record"] in taken):
                    resources = None
                    reason = "lowered to a sub-variant that is already there"
                else:
                    lowered_records.add(match["record"])
        if resources is None:
            dropped.setdefault(record, (match, reason))
        match["resources"] = resources
    planned = [m for m in all_matches if m.get("resources") is not None and m["donor_record"] not in dropped]
    return planned, all_matches, dropped


def supplement_pairs(planner, all_matches, matches, taken, qam, dropped):
    """Run after every conventional translation, including MIMO lowering. Never replace an existing route."""
    card = planner.card

    def signature(ds):
        return tuple(sorted(map(descriptor_signature, ds)))

    occupied = {signature(card.descriptors[card.mappings[n][0]] for n in row[:-1])
                for row in card.rows.get(38, ())}
    occupied.update(signature(m["descriptors"]) for m in matches if m["field"] == 38)
    extras = []
    decisions = {}
    for m in all_matches:
        if m["field"] != 38 or m["status"] != "unique" or m["signature"] in occupied:
            continue
        # plan_donor can have lowered m in place. Recover both the original record and its original row.
        record = with_base_qam(m["donor_record"], qam)
        if record is None or record in taken:
            continue
        row = m["donor_rows"][38][m["donor_row"]]
        ds = tuple(m["donor_descriptors"][m["donor_mappings"][n][0]] for n in row[:-1])
        if ds not in decisions:
            decisions[ds] = planner.pick(ds)
        choice, why = decisions[ds]
        if choice is None:
            if why and record in dropped and dropped[record][0] is m:
                dropped[record] = (m, f"{dropped[record][1]}; LTE pair: {why}")
            continue
        extra = dict(m, record=record, expression=lte_expression(record), descriptors=list(ds),
                     resources=choice.ids, lowered=[], shared_secondary=choice.shared)
        extras.append(extra)
        occupied.add(m["signature"])
        taken.add(record)
    matches.extend(extras)
    return extras


def check_pairs(raw, extras):
    """Re-read the final RES, after any 5G steps, and replay each new record through the route index."""
    descriptors, mappings, rows, index = route_index(raw)
    for m in extras:
        sig = tuple(sorted(map(component_signature, components(m["record"]))))
        pos = m["final_row"]
        if (index.get((38, sig)) != [pos] or not reachable(rows[38], pos, descriptors, mappings)
                or tuple(mappings[n][1] for n in rows[38][pos][:-1]) != m["resources"]):
            raise ValueError(f"experimental LTE route did not replay: {m['expression']}")


def insert_repeated_after(data, number, payloads):
    """Appends length-delimited fields `number` right after its last occurrence."""
    entries = [entry for entry in protobuf_fields(data) if entry[0] == number]
    if not entries:
        raise ValueError(f"field {number} not found")
    position = entries[-1][5]
    encoded = b"".join(encode_varint(number << 3 | 2) + encode_varint(len(p)) + p for p in payloads)
    return data[:position] + encoded + data[position:]


def resource_row(row, descriptors, mappings, resources):
    """A route row by what it routes: (descriptor, resource values) per component, then the terminator."""
    return (
        tuple((descriptors[a], resources[b]) for a, b in (mappings[rid] for rid in row[:-1])),
        row[-1],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument(
        "donor", type=Path, nargs="+",
        help="donor card; with several, each adds the sub-variants the ones before it did not give",
    )
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument(
        "--targets", nargs="+", default=TARGETS,
        help="combo keys, or 'all' for every combo the donors have; with 'all' the EN-DC step takes every band too "
             "unless --endc-lte-bands / --endc-nr-bands say otherwise",
    )
    parser.add_argument("--marker-index", type=int)
    parser.add_argument("--marker-sha")
    parser.add_argument("--audit-cards", type=Path)
    parser.add_argument(
        "--ul-ca", action="store_true",
        help="also take UL CA sub-variants: copy the donor's row for each UL band that takes the UL path",
    )
    parser.add_argument(
        "--experimental-lte-pairs", action="store_true",
        help="after normal translation, try missing LTE A+A records with one uplink on stock 5.31 pairs",
    )
    parser.add_argument(
        "--lower-mimo", action="store_true",
        help="when the base card cannot route a sub-variant, try it with 4RX components at 2RX (a new RRC record)",
    )
    parser.add_argument(
        "--endc", action="store_true",
        help="also add the donor's EN-DC combos of --endc-lte-bands / --endc-nr-bands the base lacks (res_endc.py)",
    )
    parser.add_argument("--endc-lte-bands", nargs="+", type=int)
    parser.add_argument("--endc-nr-bands", nargs="+", type=int)
    parser.add_argument(
        "--nrca", action="store_true",
        help="also add the donor's NR-CA (SA) combos the base lacks (res_nrca.py): every band with --targets all, "
             "else --nrca-bands (default the EN-DC NR bands); UL CA records only with --ul-ca",
    )
    parser.add_argument("--nrca-bands", nargs="+", type=int)
    parser.add_argument(
        "--endc-nrca-donor", nargs="+", type=Path, default=[], dest="endc_nrca_donors",
        help="cards that give EN-DC and NR-CA combos only, after every donor: no LTE CA comes from them and the LTE "
             "build does not change, as RFCard Studio's 'More cards, EN-DC and NR-CA only'; a file of five_g_pack.py "
             "(data/myron-5g.txt) stands for all its cards, less those given as base or donor",
    )
    parser.add_argument(
        "--donor-new-bands-only", action="store_true",
        help="of the --endc-nrca-donor cards, take only combos of bands the build has no combo of, made of band "
             "groups it has (res_endc.add_endc's own): nothing the phone's own cards give is added to or changed; the "
             "baseline of RFCard Studio's test of the built-in combos",
    )
    parser.add_argument(
        "--donor-whole-bands", nargs="+", default=[], metavar="BANDS",
        help="with --donor-new-bands-only, band sets (b3+n41, n28+n41) whose combos the --endc-nrca-donor cards give "
             "as without it: RFCard Studio's test that adds the built-in combos back by their bands",
    )
    parser.add_argument(
        "--donor-held-bands", nargs="+", metavar="BANDS",
        help="with --donor-new-bands-only, the only band sets it holds the --endc-nrca-donor cards to; of any other "
             "they give their combos as without it: what RFCard Studio's test found the modem could not run",
    )
    args = parser.parse_args()
    if (args.donor_whole_bands or args.donor_held_bands) and not args.donor_new_bands_only:
        parser.error("--donor-whole-bands and --donor-held-bands go with --donor-new-bands-only")
    if args.donor_whole_bands and args.donor_held_bands:
        parser.error("--donor-whole-bands or --donor-held-bands, not both")
    whole_bands = [parse_band_set(name) for name in args.donor_whole_bands]
    held_bands = None if args.donor_held_bands is None else [parse_band_set(name) for name in args.donor_held_bands]
    if (args.marker_index is None) != (args.marker_sha is None):
        parser.error("--marker-index and --marker-sha must be used together")

    base = read_card(args.base)
    base_raw = base["raw"]
    donor_cards = [(base_card_id(path), read_card(path)) for path in args.donor]
    donors = [(card_id, card["raw"]) for card_id, card in donor_cards]
    own = {base_card_id(args.base)} | {card_id for card_id, _ in donors}
    five_g_only = []
    for path in args.endc_nrca_donors:
        if is_pack(path):
            five_g_only += [(card_id, raw) for card_id, raw in read_pack(path) if card_id not in own]
        else:
            five_g_only.append((base_card_id(path), read_card(path)["raw"]))
    five_g_donors = donors + five_g_only
    if build_dat(base_raw, base["dat"][1]) != base["dat"]:
        raise SystemExit("base DAT round trip failed")
    if rebuild_segment(base["header"], base["items"], base["trailer"],
                       {base["item"]["path"]: base["dat"]}) != base["segment"]:
        raise SystemExit("base MCFG segment round trip failed")

    top6, base_descriptors, base_mappings = route_node_tables(base_raw)
    _, base_rows = route_fields(base_raw)
    base_resources = lte_resources(base_raw)
    base_lna = lna_ports(card_cmn(base))
    base_trackers = tracker_ports(card_cmn(base))
    qam = ul_qam_indexes(base["records"])
    # Descriptors are copied from the donor as they are, so they must be in the base card's layout (rf_descriptor).
    for card_id, donor_raw in five_g_donors:
        if len(route_node_tables(donor_raw)[1][0]) != len(base_descriptors[0]):
            raise SystemExit(f"donor {card_id}: its route descriptors are not in the base card's layout")

    # A sub-variant (RRC record) goes in only when every one of its donor rows matched and translated. Every donor is
    # translated against the base card as shipped, never against what an earlier donor added.
    every = args.targets == ["all"]
    if every:
        targets = tuple(dict.fromkeys(key for _, donor_raw in donors for key in combo_keys(donor_raw)))
    else:
        targets = tuple(args.targets)
    all_matches = []
    matches = []
    dropped = collections.OrderedDict()
    base_set = set(base["records"])
    taken = set(base_set)
    from res_subband import same_paths  # res_subband imports this module
    base_cmn = card_cmn(base)
    for (card_id, donor_raw), (_, donor_card) in zip(donors, donor_cards):
        # A donor MBN without a cmn that reads is translated by the votes alone (RfCardGenerator.donorCmn).
        try:
            same = same_paths(base_cmn, card_cmn(donor_card))
        except (StopIteration, zlib.error):
            same = frozenset()
        planned, donor_matches, donor_dropped = plan_donor(
            card_id, donor_raw, targets, args.ul_ca, args.lower_mimo, base_set, taken, qam,
            lambda *tables: ResourceTranslator(base_descriptors, base_mappings, base_rows, base_resources, *tables, base_lna, base_trackers,
                                               same),
            tx_variants=every)
        all_matches += donor_matches
        matches += planned
        taken |= {m["record"] for m in planned}
        for record, why in donor_dropped.items():
            dropped.setdefault(record, why)
    if args.experimental_lte_pairs:
        from res_lte_pairs import Planner
        extras = supplement_pairs(Planner(base_raw, base_cmn), all_matches, matches, taken, qam, dropped)
    # What one donor could not give but another did is not left out.
    dropped = collections.OrderedDict((record, why) for record, why in dropped.items()
                                      if record not in taken or record in base_set)
    found = {m["target"] for m in all_matches}
    kept_targets = {m["target"] for m in matches}
    missing = [target for target in targets if target not in found]
    unbuilt = [target for target in targets if target in found and target not in kept_targets]
    if not matches:
        raise SystemExit("nothing to build: " + "; ".join(
            [f"missing={missing}"] + [f"{m['target']} record {m['record_index']}: {why}" for m, why in dropped.values()]))

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    audit_summary = None
    if args.audit_cards:
        audit_summary = audit_cards(args.audit_cards, targets, out / "target-audit.tsv")

    descriptors = list(base_descriptors)
    mappings = list(base_mappings)
    resources = list(base_resources)
    final_rows = {number: list(table) for number, table in base_rows.items()}
    appended_rows = collections.defaultdict(list)
    descriptor_lookup = {}
    for index, descriptor in enumerate(descriptors):
        descriptor_lookup.setdefault(descriptor, index)
    resource_lookup = {}
    for index, values in enumerate(resources):
        resource_lookup.setdefault(values, index)
    mapping_lookup = {}
    for index, (a, b) in enumerate(mappings):
        mapping_lookup.setdefault((descriptors[a], b), index)
    canonical_lookup = {}
    route_origin = {}
    for number, table in final_rows.items():
        for row_index, row in enumerate(table):
            key = (number, resource_row(row, descriptors, mappings, resources))
            canonical_lookup.setdefault(key, row_index)
            route_origin.setdefault(key, "base")

    def index_of(lookup, table, item):
        if item in lookup:
            return lookup[item]
        table.append(item)
        lookup[item] = len(table) - 1
        return lookup[item]

    # (field, descriptors) -> row. The modem matches a configuration on the descriptors, so of two rows with the same
    # ones only the first is ever used: another donor's row for them is not added.
    descriptor_rows = {}
    for number, table in final_rows.items():
        for row_index, row in enumerate(table):
            descriptor_rows.setdefault((number, tuple(descriptors[mappings[r][0]] for r in row[:-1])), row_index)

    for match in matches:
        number = match["field"]
        donor_row = match["donor_rows"][number][match["donor_row"]]
        picked = [r if isinstance(r, int) else index_of(resource_lookup, resources, r) for r in match["resources"]]
        parts = list(zip(match["descriptors"], picked))
        match["expected"] = (tuple((d, resources[b]) for d, b in parts), donor_row[-1])
        key = (number, match["expected"])
        if key in canonical_lookup:
            match["final_row"] = canonical_lookup[key]
            match["route_status"] = "existing_base" if route_origin[key] == "base" else "reused_added"
            continue
        same = descriptor_rows.get((number, tuple(match["descriptors"])))
        if same is not None and match["donor_card"] != donors[0][0]:
            match["final_row"] = same
            match["expected"] = resource_row(final_rows[number][same], descriptors, mappings, resources)
            match["route_status"] = "existing_base" if same < len(base_rows.get(number, [])) else "reused_added"
            continue
        route_ids = []
        for descriptor, b in parts:
            if (descriptor, b) in mapping_lookup:
                route_ids.append(mapping_lookup[(descriptor, b)])
                continue
            mappings.append((index_of(descriptor_lookup, descriptors, descriptor), b))
            mapping_lookup[(descriptor, b)] = len(mappings) - 1
            route_ids.append(len(mappings) - 1)
        new_row = tuple(route_ids) + (donor_row[-1],)
        final_rows.setdefault(number, []).append(new_row)
        appended_rows[number].append(new_row)
        match["final_row"] = len(final_rows[number]) - 1
        match["route_status"] = "added"
        canonical_lookup[key] = match["final_row"]
        route_origin[key] = "added"
        descriptor_rows.setdefault((number, tuple(match["descriptors"])), match["final_row"])

    # Put every added row where it sorts (after the rows with an equal key), then renumber the matches.
    for number, table in base_rows.items():
        if band_order_inversions(table, descriptors, mappings):
            raise SystemExit(f"base route field {number} is not in band order; cannot insert rows into it")
    position_of = {}
    for number, added in appended_rows.items():
        base_count = len(base_rows.get(number, []))
        tags = [("base", i) for i in range(base_count)]
        merged = list(base_rows.get(number, []))
        for k, row in enumerate(added):
            keys = [row_band_key(existing, descriptors, mappings) for existing in merged]
            at = upper_bound(keys, row_band_key(row, descriptors, mappings))
            merged.insert(at, row)
            tags.insert(at, ("added", k))
        final_rows[number] = merged
        position_of[number] = ({tag: index for index, tag in enumerate(tags)}, base_count)
    for match in matches:
        if match["field"] in position_of:
            positions, base_count = position_of[match["field"]]
            old = match["final_row"]
            tag = ("base", old) if old < base_count else ("added", old - base_count)
            match["final_row"] = positions[tag]

    new_field6 = replace_fields(top6, {
        1: b"".join(descriptors),
        2: len(descriptors),
        3: b"".join(struct.pack("<HH", *pair) for pair in mappings),
        4: len(mappings),
    })
    base_field5 = field(protobuf_fields(base_raw), 5)[6]
    replacements = {}
    pending_inserts = []
    entries = protobuf_fields(base_field5)
    for number in appended_rows:
        payload = b"".join(struct.pack(f"<{len(row)}H", *row) for row in final_rows[number])
        existing = [entry for entry in entries if entry[0] == number]
        if existing:
            replacements[number] = payload
        else:
            lower = [candidate for candidate in TABLE_FOR_COMPONENTS.values()
                     if candidate < number and any(entry[0] == candidate for entry in entries)]
            if not lower:
                raise SystemExit(f"cannot place new route field {number}")
            pending_inserts.append((max(lower), number, payload))
    if len(resources) > len(base_resources):
        replacements[32] = len(resources)
    new_field5 = replace_fields(base_field5, replacements) if replacements else base_field5
    for existing_number, new_number, payload in pending_inserts:
        new_field5 = insert_after_protobuf(new_field5, existing_number, new_number, payload)
    if len(resources) > len(base_resources):
        new_field5 = insert_repeated_after(new_field5, 31, [encode_resource(v) for v in resources[len(base_resources):]])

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
    check_resources = lte_resources(new_raw)
    if check_descriptors[:len(base_descriptors)] != base_descriptors:
        raise SystemExit("original descriptors changed")
    if check_mappings[:len(base_mappings)] != base_mappings:
        raise SystemExit("original mappings changed")
    if check_resources[:len(base_resources)] != base_resources:
        raise SystemExit("original 5.31 resources changed")
    if check_descriptors != descriptors or check_mappings != mappings or check_resources != resources:
        raise SystemExit("route table round trip failed")
    for a, b in check_mappings[len(base_mappings):]:
        if a >= len(check_descriptors) or b >= len(check_resources):
            raise SystemExit("a new mapping points outside field 6.1 or 5.31")
    _, check_route_rows = route_fields(new_raw)
    if check_route_rows != final_rows:
        raise SystemExit("route rows changed during protobuf rebuild")
    for number, table in base_rows.items():
        kept = check_route_rows[number]
        if number in position_of:
            added_positions = {index for tag, index in position_of[number][0].items() if tag[0] == "added"}
            kept = [row for index, row in enumerate(kept) if index not in added_positions]
        if kept != table:
            raise SystemExit(f"original route field {number} changed")
    for number, table in check_route_rows.items():
        if band_order_inversions(table, check_descriptors, check_mappings):
            raise SystemExit(f"route field {number} is out of band order")
    for match in matches:
        if not reachable(check_route_rows[match["field"]], match["final_row"], check_descriptors, check_mappings):
            raise SystemExit(f"route row for {match['target']} would not be found by the modem's search")
        row = check_route_rows[match["field"]][match["final_row"]]
        if resource_row(row, check_descriptors, check_mappings, check_resources) != match["expected"]:
            raise SystemExit(f"route mismatch for {match['target']}")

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

    endc_report = None
    def endc_bands(given, default):
        return tuple(given) if given else None if every else tuple(default)
    endc_lte_bands = endc_bands(args.endc_lte_bands, DEFAULT_LTE_BANDS)
    endc_nr_bands = endc_bands(args.endc_nr_bands, DEFAULT_NR_BANDS)
    if args.endc:
        reports = []
        own_endc = None
        for index, (card_id, donor_raw) in enumerate(five_g_donors):
            # With --donor-new-bands-only an --endc-nrca-donor card adds to what the build holds when the first of
            # them is reached, and to nothing an earlier one of them gave.
            if args.donor_new_bands_only and index >= len(donors) and own_endc is None:
                own_endc = own_combos(new_raw, whole=whole_bands, held=held_bands) if has_endc(new_raw) else None
            try:
                new_raw, report = add_endc(new_raw, base_raw, donor_raw, card_cmn(base),
                                           endc_lte_bands, endc_nr_bands, args.lower_mimo, own_endc)
            except ValueError as error:
                # Only that donor's EN-DC combos are left out: new_raw is kept as it was before it.
                report = {"endc_added": 0, "skipped": str(error)}
            reports.append((card_id, report))
        endc_report = merge_endc_reports(reports, endc_count(base_raw))
        if rrc_records(new_raw) != records:
            raise SystemExit("EN-DC step changed the LTE records")
        dat = build_dat(new_raw, base["dat"][1])
        segment = rebuild_segment(base["header"], base["items"], base["trailer"],
                                  {base["item"]["path"]: dat})
        _, segment_items, _ = parse_segment(segment)
        if next(item for item in segment_items if item.get("path") == base["item"]["path"])["data"] != dat:
            raise SystemExit("MCFG segment validation failed after EN-DC")

    nrca_report = None
    if args.nrca:
        nrca_bands = tuple(args.nrca_bands) if args.nrca_bands else None if every else tuple(DEFAULT_NR_BANDS)
        reports = []
        own_power_classes = None
        own_nrca = None
        for index, (card_id, donor_raw) in enumerate(five_g_donors):
            # An --endc-nrca-donor card gives no record of a power class the phone's own cards never give: the ones
            # the build holds when the first of them is reached. --donor-new-bands-only goes by the same build.
            held = None
            if index >= len(donors):
                if own_power_classes is None:
                    own_power_classes = power_classes(new_raw)
                    if args.donor_new_bands_only and has_nrca(new_raw):
                        own_nrca = own_combos(new_raw, NRCA_RRC, whole_bands, held_bands)
                held = own_power_classes
            try:
                new_raw, report = add_nrca(new_raw, base_raw, donor_raw, card_cmn(base), nrca_bands, args.ul_ca, held,
                                           own_nrca)
            except ValueError as error:
                report = {"nrca_added": 0, "skipped": str(error)}
            reports.append((card_id, report))
        nrca_report = merge_nrca_reports(reports, nrca_count(base_raw))
        if rrc_records(new_raw) != records:
            raise SystemExit("NR-CA step changed the LTE records")
        if args.endc and endc_count(new_raw) != endc_report["endc_after"]:
            raise SystemExit("NR-CA step changed the EN-DC records")
        dat = build_dat(new_raw, base["dat"][1])
        segment = rebuild_segment(base["header"], base["items"], base["trailer"],
                                  {base["item"]["path"]: dat})
        _, segment_items, _ = parse_segment(segment)
        if next(item for item in segment_items if item.get("path") == base["item"]["path"])["data"] != dat:
            raise SystemExit("MCFG segment validation failed after NR-CA")

    if args.experimental_lte_pairs:
        check_pairs(new_raw, extras)
    card = base_card_id(args.base)
    prefix = f"{card}-twca-routed-marker" if marker_key else f"{card}-twca-routed"
    (out / f"{prefix}-res.dat").write_bytes(dat)
    (out / f"{prefix}-res.protobuf").write_bytes(new_raw)
    (out / f"{prefix}-ph2.bin").write_bytes(segment)
    cmn_item = next(item for item in base["items"] if item.get("path", "").endswith("_cmn.dat"))
    (out / f"{card}-original-cmn.dat").write_bytes(cmn_item["data"])
    efs = dat[:1] + dat[2:]

    report_rows = []
    for match in matches:
        donor_row = match["donor_rows"][match["field"]][match["donor_row"]]
        final_row = final_rows[match["field"]][match["final_row"]]
        donor_descriptors, donor_mappings = match["donor_descriptors"], match["donor_mappings"]
        donor_resources = match["donor_resources"]
        for component, (donor_route_id, final_route_id) in enumerate(zip(donor_row[:-1], final_row[:-1])):
            donor_a, donor_b = donor_mappings[donor_route_id]
            a, b = mappings[final_route_id]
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
                "final_pair": f"{a}/{b}",
                "final_route_id": f"0x{final_route_id:04X}",
                "descriptor_a": donor_descriptors[donor_a].hex(),
                "donor_paths": ",".join(map(str, resource_paths(donor_resources[donor_b]))),
                "paths": ",".join(map(str, resource_paths(resources[b]))),
                "a_status": "existing" if a < len(base_descriptors) else "appended",
                "resource_status": "existing" if b < len(base_resources) else "appended",
            })
    with (out / "routes.tsv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=ROUTE_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(report_rows)

    target_summary = collections.defaultdict(list)
    for match in matches:
        final_row = final_rows[match["field"]][match["final_row"]]
        target_summary[match["target"]].append({
            "donor_card": match["donor_card"],
            "donor_record_index": match["record_index"],
            "rrc_expression": match["expression"],
            "lowered_bands": match.get("lowered", []),
            "rrc_record_sha256": sha(match["record"]),
            "donor_field": match["field"],
            "donor_row": match["donor_row"],
            "final_row": match["final_row"],
            "route_status": match["route_status"],
            "final_route_ids": [f"0x{route_id:04X}" for route_id in final_row[:-1]],
        })
    summary = {
        "base": str(args.base),
        "donor": str(args.donor[0]) if len(args.donor) == 1 else [str(path) for path in args.donor],
        "added_by_donor": {
            card_id: len({m["record"] for m in matches if m["donor_card"] == card_id}) for card_id, _ in donors
        },
        "targets": target_summary,
        "targets_missing_in_donor": missing,
        "targets_not_built": unbuilt,
        "dropped_records": [
            {"target": m["target"], "donor_record_index": m["record_index"], "expression": m["expression"], "reason": why}
            for m, why in dropped.values()
        ],
        "target_records": len(added_records),
        "target_records_with_unique_donor_route": sum(match["status"] == "unique" for match in matches),
        "lowered_records": len({match["record"] for match in matches if match.get("lowered")}),
        "ul_ca_records": len({match["record"] for match in matches if match["status"] == "ul_ca"}),
        "ul_ca_route_rows": sum(match["status"] == "ul_ca" for match in matches),
        "route_match": "unique band + UL presence + DL MIMO + UL/DL bandwidth descriptor signature",
        "resource_choice": "donor row translated to base 5.31 resources (sig_path votes, stock path pairs)",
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
        "lte_resources_before": len(base_resources),
        "lte_resources_after": len(resources),
        "lte_resources_appended": len(resources) - len(base_resources),
        "route_rows_appended": {str(number): len(table) for number, table in appended_rows.items()},
        "route_rows_order": "inserted in band order; every target row found by a simulated lower-bound search",
        "route_rows_reused_from_base": sum(match["route_status"] == "existing_base" for match in matches),
        "route_rows_reused_from_added": sum(match["route_status"] == "reused_added" for match in matches),
        "metadata_byte": f"0x{dat[1]:02X}",
        "raw_size": len(new_raw),
        "dat_size": len(dat),
        "dat_sha256": sha(dat),
        "efs_sha256": sha(efs),
        "cmn_sha256": sha(cmn_item["data"]),
        "all_route_ids_resolve": True,
        "base_records_preserved_in_order": True,
        "rffe_hardware_verified": False,
        "efs_loader_verified": False,
        "audit": audit_summary,
    }
    if args.experimental_lte_pairs:
        summary["experimental_lte_pairs"] = [
            {"expression": m["expression"], "resources": m["resources"], "row": m["final_row"],
             "shared_secondary": m["shared_secondary"]} for m in extras
        ]
        if extras:
            summary["resource_choice"] += "; supplemental LTE pairs selected from stock 5.31 by res_lte_pairs"
    if endc_report is not None:
        summary["endc"] = endc_report
    if nrca_report is not None:
        summary["nrca"] = nrca_report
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
