#!/usr/bin/env python3
"""Add NR-CA (SA carrier aggregation) combos to an RF card's RES, with each route translated from a donor card.

RES field 5 holds the NR-CA route tables next to the LTE and EN-DC ones, in the same format: field 68 / 70 / 72 /
74 / 76 for 1 / 2 / 3 / 4 / 5 components, a contiguous component (n78C, n78D, n41C) being one component whose
resources are a 5.65 / 5.66 list (res_endc.py). The RRC side is 7.4 (references), 7.8 (their count), 7.11 / 7.12
(band group index tuples and segment offsets) and 7.13 (properties), on the 7.1 band groups EN-DC uses too.

NR-CA rows are not matched to records one to one as EN-DC rows are. The first component of a row is the PCell and
carries the UL flag; the next are SCells that can carry UL (UL bandwidth and class set, no flag), then receive-only
SCells. A row is the most the RF can do: its DL bandwidth, layers and UL bandwidth are upper limits. A record is
served by a row when (row_serves) the row's first component is the record's PCell band group and each band group
finds its own component of the same band and DL class with at least its DL bandwidth and layers, and, when the band
group carries UL, a component that can carry UL with at least its UL bandwidth. The rows are sorted by the band of each
component in row order (58,530 stock rows on 137 cards, no inversion), and every stock record, for every band group
with UL taken as PCell, has a row that serves it at the search key PCell, UL SCells by band, DL SCells by band
(search_key): 169,859 records, all but 38 SUL ones (n80 / n83 without DL, no route at all) and two of the OnePlus 16
(whose donor has no row either). So the modem looks a record's configuration up by that key and takes the first row
of the run that serves it, as the LTE tables are searched (res_twca_routes.reachable).

A donor record the base lacks goes in when, for every band group with UL as PCell, the donor has a serving row at the
search key (one record of OnePlus 16 card 0660, N1A + N78C with UL on both, has none with n1 as PCell, and is left
out) and the first such row of the donor's run translates to the base card's resources and passes the
base's checks (res_endc.EndcTranslator: receivers and RX PLLs, receive chains, LNA inputs, antenna switch states, stock
path pairs, two carriers of one band on the same receivers and PLL or none in common, the carriers of a contiguous
component apart). That row is inserted at the end of its run, after the base's own rows, so the base's records keep
the rows they had; a row with descriptors the base table already holds is not added again. SUL band groups (no DL)
are not built.
"""

import collections
import itertools
import struct

import rf_descriptor as rd
from res_cht5cc import encode_varint, protobuf_fields, replace_fields
from res_endc import (
    ENDC_FIELDS, LTE_FIELDS, NOT_OWN_GROUP, NRCA_FIELDS, NRCA_RRC, Card, EndcTranslator, Rrc, RouteBuilder,
    bandwidth_total, bg_get, bg_set, component_resources, field, fitted_group, lower_bound, max_layers, nr_class_reason,
    own_refuses, own_refuses_groups, record_expression, resource_receivers,
)

NRCA_TABLE_FOR_COMPONENTS = {1: 68, 2: 70, 3: 72, 4: 74, 5: 76}
NO_NRCA = "the base card has no NR-CA combos"
NO_DONOR_NRCA = "the donor card has no NR-CA combos"
NR_GROUP = 2  # band group technology of NR


def row_band_key(row, descriptors, mappings):
    """The sort key of a route row: the band of each component, in row order."""
    return tuple(rd.band(descriptors[mappings[route_id][0]]) for route_id in row[:-1])


def has_nrca(raw):
    """Whether a RES has an NR-CA table (RRC field 7.8)."""
    return any(e[0] == 8 for e in protobuf_fields(field(protobuf_fields(raw), 7)[6]))


def nrca_count(raw):
    """NR-CA records of a RES, 0 for a card without an NR-CA table."""
    return next((e[6] for e in protobuf_fields(field(protobuf_fields(raw), 7)[6]) if e[0] == 8), 0)


def ul_class(d):
    return d[8] & 0x1F if rd.is_ki(d) else d[10]


def can_carry_ul(d):
    return rd.has_ul(d) or ul_class(d) != 0


def bg_fits(bg, d):
    """Whether route component [d] can carry band group [bg]: same band and DL class, at least its DL bandwidth and
    layers, and when the group carries UL, UL with at least its UL bandwidth."""
    if rd.tech(d) != rd.NR_TECH or rd.band(d) != bg_get(bg, "band"):
        return False
    if rd.dl_class(d) != bg_get(bg, "dl_bw_class"):
        return False
    if rd.dl_bandwidth(d) < bandwidth_total(bg_get(bg, "dl_bw_per_cc")):
        return False
    if rd.rx_layers(d) < max_layers(bg_get(bg, "dl_ant")):
        return False
    if bg_get(bg, "ul_bw_class"):
        if not can_carry_ul(d) or rd.ul_bandwidth(d) < bandwidth_total(bg_get(bg, "ul_bw_per_cc")):
            return False
    return True


def row_serves(bgs, pcell, descriptors):
    """Whether a row (its component descriptors) serves the record [bgs] with band group [pcell] as PCell."""
    if len(descriptors) != len(bgs) or not rd.has_ul(descriptors[0]) or not bg_fits(bgs[pcell], descriptors[0]):
        return False
    rest = [bg for i, bg in enumerate(bgs) if i != pcell]
    return any(all(bg_fits(bg, descriptors[p]) for bg, p in zip(rest, order))
               for order in itertools.permutations(range(1, len(descriptors))))


def search_key(bgs, pcell):
    """The band order the modem looks the record up by with [pcell] as PCell: PCell, UL SCells, DL SCells, by band."""
    rest = [bg for i, bg in enumerate(bgs) if i != pcell]
    ul = sorted(bg_get(bg, "band") for bg in rest if bg_get(bg, "ul_bw_class"))
    dl = sorted(bg_get(bg, "band") for bg in rest if not bg_get(bg, "ul_bw_class"))
    return (bg_get(bgs[pcell], "band"),) + tuple(ul) + tuple(dl)


def comparable(bg):
    """A band group without the two fields a new one takes from the base card (UL QAM index, TX count)."""
    return bg_set(bg_set(bg, "ul_qam_cap_index", 0), "num_tx_meeting_combo_pc", 0)


def record_key(bgs, prop):
    """What tells two NR-CA records apart across cards: their band groups (less the card's own indexes) and the
    first four property bytes (power class, TX switching, contiguity, band count, BCS); bytes 4-11 are indexes of the
    card's own tables."""
    return tuple(sorted(comparable(bg) for bg in bgs)), prop[:4]


def nrca_name(bgs):
    """n78C-n1A: the bands of a record with their DL class, highest band first."""
    def part(bg):
        cls = bg_get(bg, "dl_bw_class")
        return f"n{bg_get(bg, 'band')}{chr(64 + cls) if cls else '_'}"
    return "-".join(part(bg) for bg in sorted(bgs, key=lambda bg: (-bg_get(bg, "band"), -bg_get(bg, "dl_bw_class"))))


def power_class(prop):
    """The power class of an NR-CA record: the low three bits of byte 0 of its properties. 2 or 3 on every record of
    the OnePlus 13's and 15's cards (2 where a TDD band carries the uplink). 6 is on the POCO F8 Ultra's alone: always
    two uplink layers on n41 / n77 / n78, and no band with a TX of its own that meets it (num_tx_meeting_combo_pc 0),
    which reads as power class 1.5, two transmitters added up."""
    return prop[0] & 7


def power_classes(raw):
    """The power classes (power_class) the NR-CA records of a RES give; none for a card without an NR-CA table."""
    if not has_nrca(raw):
        return frozenset()
    rrc = Rrc(field(protobuf_fields(raw), 7)[6], NRCA_RRC)
    return frozenset(power_class(rrc.record(k)[1]) for k in range(len(rrc.refs)))


def reference_property(new_bgs, records):
    """The base NR-CA record whose properties a new record takes its card-specific indexes from (bytes 4-9: env
    mode masks and the simultaneous RX/TX bitmap): the one most like it by bands, component count, UL bands and DL
    classes, then shared bands; the first on a tie."""
    def features(bgs):
        bands = tuple(sorted(bg_get(bg, "band") for bg in bgs))
        ul = tuple(sorted(bg_get(bg, "band") for bg in bgs if bg_get(bg, "ul_bw_class")))
        classes = tuple(sorted(bg_get(bg, "dl_bw_class") for bg in bgs))
        return bands, len(bgs), ul, classes
    bands, n, ul, classes = features(new_bgs)
    best = None
    for bgs, prop in records:
        rbands, rn, rul, rclasses = features(bgs)
        score = (8 * (rbands == bands) + 4 * (rn == n) + 2 * (rul == ul) + (rclasses == classes),
                 len(set(bands) & set(rbands)))
        if best is None or score > best[0]:
            best = (score, prop)
    return best[1]


def runs_of(card):
    """(field, band key) -> the rows of an NR-CA table with that band key, in table order, as (row, descriptors)."""
    runs = collections.defaultdict(list)
    for number in NRCA_FIELDS:
        for row in card.rows.get(number, []):
            ds = tuple(card.descriptors[card.mappings[r][0]] for r in row[:-1])
            runs[(number, tuple(rd.band(d) for d in ds))].append((row, ds))
    return runs


def found_row(table, descriptors, mappings, bgs, pcell):
    """The row the modem's search finds for record [bgs] with [pcell] as PCell (lower bound on the search key, then
    the first row of the run that serves it), or None."""
    keys = [row_band_key(r, descriptors, mappings) for r in table]
    key = search_key(bgs, pcell)
    position = lower_bound(keys, key)
    while position < len(keys) and keys[position] == key:
        ds = [descriptors[mappings[r][0]] for r in table[position][:-1]]
        if row_serves(bgs, pcell, ds):
            return position
        position += 1
    return None


def add_nrca(raw, stock_raw, donor_raw, cmn_raw, nr_bands=None, ul_ca=True, own_power_classes=None, own=None):
    """The RES [raw] (the base card, possibly with LTE and EN-DC combos added) with the donor's NR-CA combos of
    [nr_bands] (None: every band) the base lacks; with [ul_ca] False, records with more than one UL band group are
    left out. [stock_raw] is the base card as shipped. With [own_power_classes], a donor record of a power class
    (power_class) not among them is left out: res_twca_routes.py gives the ones the phone's own cards came to before a
    card of another phone (--endc-nrca-donor). The routes of such a record are translated to the phone's paths; what
    it says of transmit power is the other phone's amplifiers. 2026-12-18: a China OnePlus 15 (card 0305, one TX path
    on n41) on China Mobile SA would not connect on n41, only on n28, with myron-5g.txt; the build held two records of
    power class 6, n41A-n28A and n41C-n28A. With [own] (res_endc.own_combos of the build before a card of another
    phone, with NRCA_RRC), a donor record goes in only when the build has no NR-CA record of its bands and every band
    group of it is one the build has (res_endc.add_endc). Returns (new raw, report). Raises ValueError
    (NO_NRCA / NO_DONOR_NRCA) when either card has no NR-CA table."""
    if not has_nrca(raw):
        raise ValueError(NO_NRCA)
    if not has_nrca(donor_raw):
        raise ValueError(NO_DONOR_NRCA)
    card = Card(raw)
    stock = Card(stock_raw)
    donor = Card(donor_raw)
    if len(donor.descriptors[0]) != len(card.descriptors[0]):
        raise ValueError("the donor's route descriptors are not in the base card's layout")
    rrc_raw = field(protobuf_fields(raw), 7)[6]
    rrc = Rrc(rrc_raw, NRCA_RRC)
    donor_rrc = Rrc(field(protobuf_fields(donor_raw), 7)[6], NRCA_RRC)
    stock_rrc = Rrc(field(protobuf_fields(stock_raw), 7)[6], NRCA_RRC)
    translator = EndcTranslator(stock, donor, cmn_raw)
    ki = rd.is_ki(card.descriptors[0])

    base_records = [rrc.record(k) for k in range(len(rrc.refs))]
    base_bgs = [rrc.bg(i) for i in range(len(rrc.bgs) // 12)]
    stock_records = [stock_rrc.record(k) for k in range(len(stock_rrc.refs))]
    taken = {record_key(bgs, prop) for bgs, prop in base_records}
    donor_runs = runs_of(donor)

    planned = []
    dropped = []
    for k in range(len(donor_rrc.refs)):
        bgs, prop = donor_rrc.record(k)
        if any(bg_get(bg, "tech") != NR_GROUP for bg in bgs):
            continue
        if nr_bands is not None and not all(bg_get(bg, "band") in nr_bands for bg in bgs):
            continue
        uls = [i for i, bg in enumerate(bgs) if bg_get(bg, "ul_bw_class")]
        if not ul_ca and len(uls) > 1:
            continue
        key = record_key(bgs, prop)
        if key in taken:
            continue
        if own_refuses(own, bgs):
            continue
        name = nrca_name(bgs)
        expression = record_expression(bgs)

        def drop(reason):
            dropped.append({"target": name, "donor_record_index": k, "expression": expression, "reason": reason})

        if own_power_classes is not None and power_class(prop) not in own_power_classes:
            drop(f"power class {power_class(prop)}, which none of the phone's own cards gives")
            continue
        if own_refuses_groups(own, bgs, base_bgs):
            drop(NOT_OWN_GROUP)
            continue
        if any(bg_get(bg, "dl_bw_class") == 0 for bg in bgs):
            drop("a band group has no DL (SUL)")
            continue
        reason = next((r for r in (nr_class_reason(bg, ki) for bg in bgs) if r), None)
        if reason:
            drop(reason)
            continue
        if prop[10:12] != b"\0\0":
            drop("the record names a SUL RX/TX bitmap")
            continue
        number = NRCA_TABLE_FOR_COMPONENTS.get(len(bgs))
        if number is None:
            drop(f"{len(bgs)} components")
            continue
        needs = []
        for pcell in uls:
            run = donor_runs.get((number, search_key(bgs, pcell)), [])
            hit = next(((row, ds) for row, ds in run if row_serves(bgs, pcell, ds)), None)
            if hit is None:
                break
            needs.append((pcell, hit))
        if len(needs) != len(uls):
            drop("no donor route row serves it")
            continue
        rows = []
        for pcell, (row, ds) in needs:
            resources, why = translator.plan_row(row, donor.components(row), False)
            if resources is None:
                break
            rows.append({"pcell": pcell, "descriptors": ds, "resources": resources, "terminator": row[-1],
                         "donor_row": donor.rows[number].index(row)})
        else:
            taken.add(key)
            planned.append({"target": name, "donor_record_index": k, "expression": expression, "field": number,
                            "bgs": bgs, "prop": prop, "rows": rows})
            continue
        drop(why)

    report = {"nrca_before": len(rrc.refs), "nrca_added": 0, "nrca_after": len(rrc.refs), "targets": {},
              "dropped_records": dropped}
    if not planned:
        return raw, report

    # Route side.
    for number in NRCA_FIELDS:
        table = card.rows.get(number, [])
        keys = [row_band_key(r, card.descriptors, card.mappings) for r in table]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            raise ValueError(f"base NR-CA field {number} is not in band order; cannot insert rows into it")
    builder = RouteBuilder(card)
    held = {number: {tuple(card.descriptors[card.mappings[r][0]] for r in row[:-1]) for row in table}
            for number, table in card.rows.items() if number in NRCA_FIELDS}
    added_rows = []
    for plan in planned:
        for need in plan["rows"]:
            ds = tuple(need["descriptors"])
            if ds in held.setdefault(plan["field"], set()):
                need["status"] = "existing"
                continue
            need["row"] = builder.add_row(plan["field"], list(ds), need["resources"], need["terminator"],
                                          row_band_key)
            need["status"] = "added"
            held[plan["field"]].add(ds)
            added_rows.append((plan["field"], need))
    new_field6 = builder.field6()
    field5 = builder.field5((NRCA_FIELDS, ENDC_FIELDS, LTE_FIELDS))

    # RRC side.
    bg_list = list(base_bgs)
    bg_lookup = {}
    for i, bg in enumerate(bg_list):
        bg_lookup.setdefault(bg, i)
    props = list(rrc.props)
    prop_lookup = {}
    for i, p in enumerate(props):
        prop_lookup.setdefault(p, i)
    segments = {n: list(t) for n, t in rrc.segments.items()}
    refs = list(rrc.refs)
    for plan in planned:
        ids = []
        new_bgs = []
        for bg in plan["bgs"]:
            bg = fitted_group(bg, base_bgs)
            if bg not in bg_lookup:
                bg_list.append(bg)
                bg_lookup[bg] = len(bg_list) - 1
            ids.append(bg_lookup[bg])
            new_bgs.append(bg)
        plan["new_bgs"] = new_bgs
        ref_prop = reference_property(plan["bgs"], stock_records)
        prop = plan["prop"][:4] + ref_prop[4:10] + plan["prop"][10:]
        if prop not in prop_lookup:
            props.append(prop)
            prop_lookup[prop] = len(props) - 1
        segment = segments.setdefault(len(ids), [])
        segment.append(tuple(ids))
        refs.append((len(segment) - 1, prop_lookup[prop]))
    index, offsets = rrc.encode_segments(segments)
    f_refs, f_count, f_index, f_offsets, f_props = NRCA_RRC
    new_rrc = replace_fields(rrc_raw, {
        1: b"".join(bg_list),
        f_refs: b"".join(struct.pack("<HH", *r) for r in refs),
        f_count: len(refs),
        f_index: struct.pack(f"<{len(index)}H", *index),
        f_offsets: b"".join(encode_varint(v) for v in offsets),
        f_props: b"".join(props),
    })
    new_raw = replace_fields(raw, {5: field5, 6: new_field6, 7: new_rrc})

    # Validation.
    check = Card(new_raw)
    check_rrc = Rrc(new_rrc, NRCA_RRC)
    builder.check_original(check)
    for number in list(LTE_FIELDS) + list(ENDC_FIELDS):
        if check.rows.get(number) != card.rows.get(number):
            raise ValueError(f"route field {number} changed")
    for number in NRCA_FIELDS:
        table = check.rows.get(number, [])
        keys = [row_band_key(r, check.descriptors, check.mappings) for r in table]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            raise ValueError(f"NR-CA field {number} is out of band order")
        held_ds = collections.Counter(tuple(check.descriptors[check.mappings[r][0]] for r in row[:-1]) for row in table)
        for n, need in added_rows:
            if n == number and held_ds[tuple(need["descriptors"])] != 1:
                raise ValueError(f"NR-CA field {number} holds the descriptors of a new row twice")
    if [check_rrc.record(k) for k in range(len(rrc.refs))] != base_records:
        raise ValueError("original NR-CA records changed")
    old_rrc = protobuf_fields(rrc_raw)
    new_rrc_fields = protobuf_fields(new_rrc)
    if [e[0] for e in old_rrc] != [e[0] for e in new_rrc_fields]:
        raise ValueError("RRC field order changed")
    for old, new in zip(old_rrc, new_rrc_fields):
        if old[0] not in (1,) + NRCA_RRC and old[6] != new[6]:
            raise ValueError(f"RRC field {old[0]} changed")
    if check_rrc.bgs[:len(rrc.bgs)] != rrc.bgs:
        raise ValueError("original NR band groups changed")
    for number, need in added_rows:
        comps = check.components(need["row"])
        if component_resources(comps) != [tuple(e) for e in need["resources"]]:
            raise ValueError("NR-CA route mismatch")
        reason = translator.check(list(zip(comps, component_resources(comps))))
        if reason:
            raise ValueError(f"an added NR-CA row fails its check: {reason}")
    for offset, plan in enumerate(planned):
        bgs, _ = check_rrc.record(len(rrc.refs) + offset)
        if bgs != plan["new_bgs"]:
            raise ValueError(f"NR-CA record of {plan['target']} did not come out as built")
        table = check.rows[plan["field"]]
        for need in plan["rows"]:
            at = found_row(table, check.descriptors, check.mappings, bgs, need["pcell"])
            if at is None:
                raise ValueError(f"no row of field {plan['field']} serves {plan['expression']} "
                                 f"with {nrca_name([bgs[need['pcell']]])} as PCell")
            need["final_row"] = at

    targets = collections.OrderedDict()
    for plan in planned:
        targets.setdefault(plan["target"], []).append({
            "donor_record_index": plan["donor_record_index"], "rrc_expression": plan["expression"],
            "field": plan["field"],
            "rows": [{"pcell_band": bg_get(plan["bgs"][n["pcell"]], "band"), "donor_row": n["donor_row"],
                      "final_row": n["final_row"], "route_status": n["status"]} for n in plan["rows"]],
        })
    appended = collections.Counter(number for number, _ in added_rows)
    report.update({
        "nrca_added": len(planned), "nrca_after": len(refs), "targets": targets,
        "nrca_route_rows_appended": {str(n): appended[n] for n in sorted(appended)},
        "nr_band_groups_before": len(rrc.bgs) // 12, "nr_band_groups_after": len(bg_list),
        "nrca_properties_before": len(rrc.props), "nrca_properties_after": len(props),
        "nr_resources_before": len(card.r61), "nr_resources_after": len(builder.tables[61]),
        "nr_contiguous_lists_before": len(card.r65) + len(card.r66),
        "nr_contiguous_lists_after": len(builder.tables[65]) + len(builder.tables[66]),
        "descriptors_after_nrca": len(builder.descriptors), "mappings_after_nrca": len(builder.mappings),
    })
    return new_raw, report


def merge_nrca_reports(reports, nrca_before=0):
    """add_nrca's reports of several donors, in the order they ran, as one. A donor whose step failed carries
    {"skipped": why}."""
    ran = [(card_id, report) for card_id, report in reports if "skipped" not in report]
    skipped = {card_id: report["skipped"] for card_id, report in reports if "skipped" in report}
    if not ran:
        return {"nrca_before": nrca_before, "nrca_added": 0, "nrca_after": nrca_before, "targets": {},
                "dropped_records": [], "added_by_donor": {}, "skipped_donors": skipped}
    first = ran[0][1]
    last = next((report for _, report in reversed(ran) if report["nrca_added"]), first)
    targets = collections.OrderedDict()
    rows = collections.Counter()
    for card_id, report in ran:
        for target, variants in report["targets"].items():
            targets.setdefault(target, []).extend({"donor_card": card_id, **variant} for variant in variants)
        rows.update(report.get("nrca_route_rows_appended", {}))
    built = {variant["rrc_expression"] for variants in targets.values() for variant in variants}
    dropped = {}
    for card_id, report in ran:
        for drop in report["dropped_records"]:
            if drop["expression"] not in built:
                dropped.setdefault(drop["expression"], {"donor_card": card_id, **drop})
    merged = dict(last)
    merged.update({key: value for key, value in first.items() if key.endswith("_before")})
    merged.update({
        "nrca_added": sum(report["nrca_added"] for _, report in ran),
        "targets": targets,
        "dropped_records": list(dropped.values()),
        "nrca_route_rows_appended": {number: rows[number] for number in sorted(rows, key=int)},
        "added_by_donor": {card_id: report["nrca_added"] for card_id, report in ran},
        "skipped_donors": skipped,
    })
    return merged
