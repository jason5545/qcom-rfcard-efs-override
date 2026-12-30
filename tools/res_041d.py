#!/usr/bin/env python3
"""Characterize Qualcomm MID 0217 / PID 041d from stock CMN and RES data. No register writes."""
import argparse
import json
import struct
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
from res_dual4rx import MODEL, FOUR_THIRTEEN


def payloads(values):
    """Use full payloads for comparison. Abbreviate only an eight-byte value with seven zero bytes."""
    return "+".join(str(x[0]) if len(x) == 8 and not any(x[1:]) else "0x" + x.hex() for x in sorted(values))


def family(field):
    return "LTE" if field in rf.LTE_FIELDS else "EN-DC" if field in rf.ENDC_FIELDS else "NR-CA"


def controls(cmn):
    """Group by the local CMN 1.1 row referenced by 1.2, before interpreting any setting."""
    groups = defaultdict(list)
    for kind, function, index, device, _ in struct.iter_unpack("<HHIII", sb.only(cmn.inner, 2)[2]):
        if kind == 1:
            groups[device].append((function, index))
    found = {}
    for i, row in enumerate(struct.iter_unpack("<15I", sb.only(cmn.inner, 1)[2])):
        if row[6:8] != MODEL:
            continue
        keys = sorted(groups[i])
        if len(keys) != 2 or keys[0][0] + 1 != keys[1][0]:
            raise ValueError(f"unrecognized 041d function layout at CMN 1.1 row {i}")
        for side, key in enumerate(keys):
            if key in found:
                raise ValueError(f"ambiguous CMN switch {key}")
            found[key] = dict(device=i, type=row[0] & 0xffff, address=(row[4], row[11]),
                              revision=row[8], side=side, port=key)
    return found


def path_settings(paths, local):
    return {q: {k: v for k, v in entry[2].items() if k in local} for q, entry in paths.items()}


def requests(resources, settings):
    """All simultaneous values per logical control, retaining each path that requested the value."""
    grouped = defaultdict(lambda: defaultdict(set))
    for v in resources:
        for q in rf.resource_paths(v):
            for key, state in settings[q].items():
                grouped[key][state].add(q)
    return grouped


def profiles(grouped, local):
    """Key by the physical address on this card. An idle function is distinct from a request for zero."""
    by_address = {}
    for key, group in grouped.items():
        unit = local[key]
        active = by_address.setdefault(unit["address"], [frozenset(), frozenset()])
        active[unit["side"]] = frozenset(group)
    return {addr: tuple(active) for addr, active in by_address.items()}


def stock_sets(card, settings, local):
    seen, whole = defaultdict(set), defaultdict(set)
    for field, table in card.rows.items():
        for row in table:
            values = [v for c in card.components(row) for v in c["resources"]]
            grouped = requests(values, settings)
            for key, group in grouped.items():
                seen[key].add(frozenset(group))
            for addr, state in profiles(grouped, local).items():
                whole[addr, state].add(family(field))
    return seen, whole


def stock_profiles(card, settings, local):
    """Compare exact function requests by 1.1 type, revision, bus and assigned USID in the same firmware."""
    _, whole = stock_sets(card, settings, local)
    for unit in local.values():
        if unit["side"]:
            continue
        for (addr, profile), families in whole.items():
            if addr == unit["address"] and "EN-DC" in families:
                yield (unit["type"], unit["revision"], addr, profile)


def triple_test(sets):
    """Would all pairs predict a triple without any simultaneous three-state precedent?"""
    pairs = {p for states in sets for p in combinations(sorted(states), 2)}
    possible = [t for t in combinations(sorted(set().union(*sets)), 3)
                if all(p in pairs for p in combinations(t, 2))]
    return len(possible), [payloads(t) for t in possible if not any(set(t) <= states for states in sets)]


def describe(base):
    raw = routes.card_cmn(base)
    cmn = sb.Cmn(raw)
    paths = rf.cmn_paths(raw, include_device49=True, full_settings=True)
    local = controls(cmn)
    settings = path_settings(paths, local)
    for key, entry in local.items():
        used = [q for q in settings if key in settings[q]]
        entry.update(paths=len(used), slots=sorted({cmn.record42(q)[6] for q in used}),
                     path_states=dict(Counter(payloads([settings[q][key]]) for q in used)),
                     tags={state: sorted({cmn.record42(q)[4] for q in used if payloads([settings[q][key]]) == state})
                           for state in sorted({payloads([settings[q][key]]) for q in used})},
                     rx_only=all(paths[q][1] and not paths[q][3] for q in used),
                     standard_payloads=all(len(settings[q][key]) == 8 and not any(settings[q][key][1:]) for q in used),
                     row_states=defaultdict(Counter), band_states=defaultdict(set))
    card = rf.Card(base["raw"])
    joint = Counter()
    pairs = Counter()
    examples = {}
    sets = defaultdict(set)
    for field, table in card.rows.items():
        tech = family(field)
        for ix, row in enumerate(table):
            components = card.components(row)
            demands = requests((v for c in components for v in c["resources"]), settings)
            channels = Counter()
            for comp in components:
                for key, group in requests(comp["resources"], settings).items():
                    for state in group:
                        local[key]["band_states"][payloads([state])].add(rf.tag(comp))
            for key, group in demands.items():
                entry = local[key]
                channels[entry["device"]] += 1
                sets[key].add(frozenset(group))
                entry["row_states"][tech][payloads(group)] += 1
                if not set(FOUR_THIRTEEN) <= group.keys():
                    continue
                pairs["contains"] += 1
                pairs["exact"] += len(group) == 2
                left, right = [group[state] for state in FOUR_THIRTEEN]
                inputs = [set().union(*(paths[q][1] for q in side)) for side in (left, right)]
                pairs["shared_lna"] += bool(inputs[0] & inputs[1])
                pairs["shared_chain"] += bool({paths[q][0] for q in left} & {paths[q][0] for q in right})
                if tech not in examples:
                    examples[tech] = dict(field=field, row=ix, port=key, bands=[rf.tag(c) for c in components],
                                          state4=sorted(left), state13=sorted(right))
            joint[tech] += sum(n == 2 for n in channels.values())
    for key, entry in local.items():
        entry["pairwise_triples"], entry["unseen_triples"] = triple_test(sets[key])
        entry["band_states"] = {s: sorted(v) for s, v in entry["band_states"].items()}
    return dict(card=routes.base_card_id(base["path"]), controls=list(local.values()),
                both_functions=joint, four_thirteen=pairs, examples=examples)


def survey(folders):
    rows, layouts = [], Counter()
    simultaneous = [Counter(), Counter()]
    states = [Counter(), Counter()]
    joint, pairs = Counter(), Counter()
    for source, folder in enumerate(folders, 1):
        files = sorted(folder.glob("rf_config_*_0_0.mbn"))
        if not files:
            raise ValueError(f"no stock RF cards in {folder}")
        for f in files:
            item = describe(routes.read_card(f))
            rows.append(dict(source=source, **item))
            joint.update(item["both_functions"])
            pairs.update(item["four_thirteen"])
            for entry in item["controls"]:
                side = entry["side"]
                if not side:
                    layouts[f"{entry['type']}/{entry['port'][0]}-{entry['port'][0]+1}"] += 1
                states[side].update(entry["path_states"])
                for usage in entry["row_states"].values():
                    for values, count in usage.items():
                        simultaneous[side][values.count("+") + 1] += count
    all_controls = [c for row in rows for c in row["controls"]]
    return dict(cards=len(rows), instances=sum(layouts.values()), layouts=layouts, payloads=states,
                pairwise_triples=sum(c["pairwise_triples"] for c in all_controls),
                unseen_triples=sum(len(c["unseen_triples"]) for c in all_controls),
                simultaneous=simultaneous, both_functions=joint, four_thirteen=pairs, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps(survey(parser.parse_args().folders), indent=2))
