#!/usr/bin/env python3
"""Compare concurrent switch requests in CMN and stock routes. No hardware or card writes."""
import argparse
import json
import struct
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import res_cmn_synthesis as cmn
import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
from res_041d import MODEL, payloads
from res_dual4rx_branches import MAXSCEND, REQUEST, learn_outside_target, pool, tx_grades, with_stock, REVISION_2
from res_lte_pairs import overlap

QORVO_LNA = (0x3c6, 0x2b)
QORVO_SWITCH = (0x3c6, 0x82)
# Function order belongs to one CMN 1.1 device, not to a global function number.
TRACKED = {(MODEL, 1): "041d_upper", (MAXSCEND, 0): "0055_only",
           (QORVO_SWITCH, 1): "0082_second", (QORVO_LNA, 2): "002b_third"}


def scalar(data):
    """Only interpret the sampled shape. Keep the original bytes for all matching."""
    words = sb.packed(data)
    if len(words) != 8 or any(words[1:]) or sb.pack(words) != data:
        raise ValueError(f"unrecognized switch payload {data.hex()}")
    return words[0]


def collisions(profiles):
    """Find different *observed* sets on one port that would collapse under a bitwise OR."""
    groups = defaultdict(set)
    for states in profiles:
        result = 0
        for value in states:
            result |= scalar(value)
        groups[result].add(payloads(states))
    return {str(k): sorted(g) for k, g in sorted(groups.items()) if len(g) > 1}


def index_devices(cm):
    addresses, pins = defaultdict(list), defaultdict(list)
    elements = cm.elements()
    for (kind, fn, idx), unit in elements.items():
        if not unit:
            continue
        if kind == 1:
            addresses[unit].append((fn, idx))
        elif kind == 13:
            pins[unit].append((fn, idx))
    controllers, lnas = {}, {}
    for unit, keys in addresses.items():
        product = unit[1:3]
        if product not in (MODEL, MAXSCEND, QORVO_LNA, QORVO_SWITCH):
            continue
        if len({fn for fn, _ in keys}) != len(keys):
            raise ValueError(f"ambiguous switch function on {unit}")
        if product == QORVO_LNA:
            lnas[unit] = sorted(pins[unit])
            if len(lnas[unit]) != 4:
                raise ValueError(f"unexpected 002b LNA layout on {unit}")
        for ordinal, port in enumerate(sorted(keys)):
            controllers[port] = (unit, ordinal)
    return controllers, lnas


def inventory(cm, paths, controllers, lnas):
    stats, exceptions = Counter(), []
    slots, output = defaultdict(set), defaultdict(list)
    for q in cm.paths:
        if not cm.e44[cm.index[q]][2]:
            if paths[q][2]:
                raise ValueError(f"unexpected switch in empty path {q}")
            continue
        entries = [(key[1:], v) for key, v, _ in cm.chain(q)[1] if key[0] == 1]
        if len(entries) != len(dict(entries)) or dict(entries) != paths[q][2]:
            raise ValueError(f"ambiguous or lost switch request on path {q}")
        for port, data in entries:
            value = scalar(data)
            stats["elements"] += 1
            stats[f"bytes_{len(data)}"] += 1
            if port not in controllers:
                continue
            unit, ordinal = controllers[port]
            if unit not in lnas:
                continue
            stats["002b_elements"] += 1
            matches = [i for i, key in enumerate(lnas[unit]) if key in paths[q][1]]
            if len(matches) != 1:
                exceptions.append(dict(path=q, port=port, value=value, same_device_lnas=matches))
                continue
            stats["comparable"] += 1
            stats["low_bits_match"] += int(value % 4 == matches[0])
            slots[port, value // 4].add(cm.record42(q)[6])
            output[q].append((unit, ordinal, value, matches[0]))
    stats["upper_groups"] = len(slots)
    stats["single_slot_groups"] = sum(len(s) == 1 for s in slots.values())
    ambiguous = [dict(port=port, group=group, slots=sorted(indices))
                 for (port, group), indices in slots.items() if len(indices) != 1]
    return stats, exceptions, ambiguous, output


def records(cm, field):
    if not any(e[0] == field for e in cm.inner):
        return []
    return list(struct.iter_unpack("<HHH", sb.only(cm.inner, field)[2]))


def paired_tables(cm, p):
    """Evaluate patterns, not firmware semantics. Neither class of 1.51 authorizes co-use."""
    stats = Counter()
    used = {q for v in p.card.r31 + p.card.r61 for q in rf.resource_paths(v)}
    tags = {q: cm.record42(q)[4] for q in cm.paths}
    source = defaultdict(set)
    for code, old, new in records(cm, 47):
        x, y = p.paths[old], p.paths[new]
        source[new].add(old)
        stats["links"] += 1
        stats["same_chain_to_16"] += int(tags[old] in (1, 2) and tags[new] == 16
                                          and x[0] is not None and x[0] == y[0])
        stats["changed_lna"] += int(x[1] != y[1])
        stats["in_stock_resources"] += int(new in used)
    rows = {}
    for a, b, mode in records(cm, 51):
        x, y = p.paths[a], p.paths[b]
        shared = bool(x[1] & y[1])
        different = sorted(k for k in x[2].keys() & y[2].keys() if x[2][k] != y[2][k])
        stats["pairs"] += 1
        stats[f"mode_{mode}"] += 1
        stats["overlap_agrees"] += int(bool(x[1] and y[1]) and mode == (1 if shared else 2))
        stats["second_tag_16"] += int(tags[b] == 16 and tags[a] != 16)
        stats[f"mixed_{mode}"] += bool(different)
        stats[f"same_chain_{mode}"] += int(x[0] == y[0])
        stats["mapped_47"] += int(b in source)
        if (a, b) in rows:
            raise ValueError(f"multiple CMN 1.51 entries for {(a, b)}")
        rows[a, b] = dict(paths=(a, b), mode=mode, shared_lna=shared, original=sorted(source[b]),
                          controls=[(k, payloads([x[2][k], y[2][k]])) for k in different])
    return stats, rows, source


def active_002b(paths, outputs):
    result = defaultdict(set)
    for q in paths:
        for unit, fn, value, pin in outputs.get(q, ()):
            result[unit].add((fn, value, pin))
    return result


def shape(assignments):
    return (len({x[0] for x in assignments}), len({x[2] for x in assignments}), len(assignments))


def stock(p, controllers, outputs, focus):
    counts, shapes = Counter(), Counter()
    sets, usage, examples = defaultdict(set), defaultdict(Counter), {}
    repeats, mixed_examples = [], {}
    for field, table in p.card.rows.items():
        for i, row in enumerate(table):
            parts = p.card.components(row)
            resources = [v for part in parts for v in part["resources"]]
            paths = list(dict.fromkeys(q for v in resources for q in rf.resource_paths(v)))
            rx_paths = {q for v in resources for q in rf.rx_paths(v)}
            for unit, requests in active_002b(rx_paths, outputs).items():
                key = shape(requests)
                shapes[str(key)] += 1
                if key[0] < key[2]:
                    repeats.append(dict(field=field, row=i, address=(unit[0], unit[-1]),
                                        bands=[rf.tag(c) for c in parts], requests=sorted(requests)))
            grouped = defaultdict(list)
            for q in paths:
                for port, data in p.paths[q][2].items():
                    if port in controllers:
                        grouped[port].append((q, data))
            for port, entries in grouped.items():
                unit, fn = controllers[port]
                label = TRACKED.get((unit[1:3], fn))
                if label is None:
                    continue
                states = frozenset(data for q, data in entries)
                sets[port].add(states)
                rx = [(q, data) for q, data in entries if q in rx_paths]
                if len(entries) > 1 and len(states) > 1:
                    counts[label + "_mixed"] += 1
                    if label != "041d_upper":
                        mixed_examples.setdefault((port, states), dict(
                            field=field, row=i, label=label, port=port, states=payloads(states),
                            paths=[(q, "rx" if q in rx_paths else "tx", scalar(data)) for q, data in entries],
                            bands=[rf.tag(c) for c in parts]))
                if len(rx) < 2:
                    continue
                values = frozenset(data for q, data in rx)
                counts[label + "_shared_rx"] += 1
                if len(values) > 1:
                    counts[label + "_mixed_rx"] += 1
                    different = [(p.paths[a], p.paths[b]) for (a, u), (b, v) in combinations(rx, 2) if u != v]
                    if any(a[0] == b[0] for a, b in different):
                        counts[label + "_shared_chain"] += 1
                    if any(a[1] & b[1] for a, b in different):
                        counts[label + "_shared_lna"] += 1
                if focus:
                    usage[port][payloads(values)] += 1
                if label == "041d_upper" and {scalar(s) for s in values} == {4, 13}:
                    order = tuple(dict.fromkeys(scalar(s) for _, s in rx))
                    counts[f"first_{order[0]}"] += 1
                    if focus and len(rx) == 2:
                        key = port, rx[0][0], rx[1][0]
                        examples.setdefault(key, dict(field=field, row=i, order=order,
                                                      bands=[rf.tag(c) for c in parts]))
    report = []
    for port, profiles in sorted(sets.items()):
        unit, fn = controllers[port]
        aliases = collisions(profiles)
        label = TRACKED[unit[1:3], fn]
        if aliases:
            counts[label + "_or_collisions"] += 1
        if focus:
            report.append(dict(port=port, label=label, shared_rx=usage[port], or_collisions=aliases,
                               states=sorted(payloads(s) for s in profiles)))
    reversed_pairs = [dict(port=k, paths=(a, b), forward=row, reverse=examples[k, b, a])
                      for (k, a, b), row in sorted(examples.items())
                      if row["order"] == (4, 13) and (k, b, a) in examples]
    return counts, shapes, report, reversed_pairs, repeats, list(mixed_examples.values())


def target(catalog, cm, name, controllers, outputs, modes, source):
    """Re-evaluate all nonoverlapping assignments of the branch study. Do not merge their requests."""
    p = catalog.planner
    focus = {(62, 19), (63, 24)} if name == "0542" else {(52, 19)}
    txs, _ = learn_outside_target(p)
    grades = tx_grades(catalog, cm)
    left, right = [with_stock(p, key, pool(catalog, key, grades, txs, REVISION_2)) for key in REQUEST]
    candidates = Counter()
    pairs = defaultdict(Counter)
    shapes = Counter()
    requested = set()
    for a in left:
        for b in right:
            if overlap(a, b):
                continue
            candidates["tested"] += 1
            for key in sorted(focus):
                paths = {q for q in a.rx + b.rx if key in p.paths[q][2]}
                requested.update(paths)
                values = {p.paths[q][2][key] for q in paths}
                pairs[key][payloads(values)] += 1
            if name == "0542":
                unit = controllers[63, 24][0]
                assignments = active_002b(a.rx + b.rx, outputs)[unit]
                shapes[str(shape(assignments))] += 1
    candidates["focus_paths"] = len(requested)
    candidates["linked_to_16"] = len(requested & {q for originals in source.values() for q in originals})
    candidates["tag_16_endpoints"] = len(requested & source.keys())
    candidates["mode_rows_touching_focus"] = sum(bool(requested.intersection(k)) for k in modes)
    controls = []
    for k, counts in sorted(pairs.items()):
        unit, ordinal = controllers[k]
        controls.append(dict(port=k, address=(unit[0], unit[-1]), label=TRACKED[unit[1:3], ordinal],
                             states=counts))
    return dict(counts=candidates, controls=controls, shapes=shapes,
                mode_examples=[modes[key] for key in ((221, 802), (223, 798)) if key in modes])


def survey(folders):
    rows = []
    totals, table_counts, stock_counts, shapes = Counter(), Counter(), Counter(), Counter()
    for i, folder in enumerate(folders, 1):
        files = sorted(folder.glob("rf_config_*_0_0.mbn"))
        if not files:
            raise ValueError(f"no stock cards in {folder}")
        for path in files:
            name = routes.base_card_id(path)
            base = routes.read_card(path)
            cm = sb.Cmn(routes.card_cmn(base))
            catalog = cmn.Catalog(base)
            p = catalog.planner
            controllers, pins = index_devices(cm)
            elements, exceptions, ambiguous, outputs = inventory(cm, p.paths, controllers, pins)
            totals.update(elements)
            pairs, modes, source = paired_tables(cm, p)
            table_counts.update(pairs)
            table_counts["cards_47"] += bool(source)
            table_counts["cards_51"] += bool(modes)
            focus = name in ("0542", "0305")
            counts, layouts, controls, examples, repeats, mixed_examples = stock(p, controllers, outputs, focus)
            stock_counts.update(counts)
            shapes.update(layouts)
            row = dict(source=i, card=name, elements=elements, exceptions=exceptions, pairs=pairs,
                       counts=counts, shapes=layouts, repeated_002b=repeats,
                       ambiguous_slots=ambiguous, mixed_examples=mixed_examples)
            if focus:
                row.update(controls=controls, reversed_pairs=examples,
                           target=target(catalog, cm, name, controllers, outputs, modes, source))
            rows.append(row)
    return dict(cards=len(rows), elements=totals, pairs=table_counts, counts=stock_counts,
                shapes=shapes, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps(survey(parser.parse_args().folders), indent=2))
