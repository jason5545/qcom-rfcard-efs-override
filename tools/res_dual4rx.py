#!/usr/bin/env python3
"""B3 uplink plus B38 downlink, 4RX on each. Read stock data only. No generated RF files."""
import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path

import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
import rf_descriptor as rd
from rffe_parse import parse_cmn
from res_cmn_synthesis import Catalog
from res_lte_pairs import Role, mixed

REQUEST = Role(3, 4, True), Role(38, 4, False)
MODEL = (0x217, 0x41d)
FOUR_THIRTEEN = (bytes([4]) + bytes(7), bytes([13]) + bytes(7))
# Logical function, manufacturer and product. Never pool settings across distinct controls of a device.
COMPARE = {(62, 0x3c6, 0x82), (63, 0x3c6, 0x2b), (52, 0x381, 0x55)}


def forced_control(devices, paths, port, within=None):
    """Find a subset of receiver devices with too few distinct LNA inputs when avoiding one control.

    Keep every field-4 path, including unpaired and reversed entries. Do not require any CMN slot,
    antenna number, template, TX, switch compatibility or common set of four declared paths.
    """
    for size in range(1, len(devices) + 1):
        for subset in combinations(sorted(devices), size):
            qs = set().union(*(devices[d] for d in subset))
            outside = [q for q in qs if port not in paths[q][2]]
            if any(not paths[q][1] for q in outside):
                continue  # Unknown LNA metadata cannot prove an input shortage.
            inputs = set().union(*(paths[q][1] for q in outside))
            if len(inputs) >= size:
                continue
            states = {paths[q][2][port] for q in qs if port in paths[q][2]}
            if not states:
                continue
            proof = dict(devices=subset, paths_without=len(outside), inputs_without=sorted(inputs),
                         required_one_of=sorted(x.hex() for x in states))
            if within is not None and len(subset) == 2:
                # Drop the LNA constraint. Compare the actual switch requests of EVERY alternative path pair.
                pools = [sorted(q for q in devices[d] if port not in paths[q][2]) for d in subset]
                differences = [mixed(paths[x][2].items(), paths[y][2].items()) - within
                               for x, y in product(*pools)]
                ports = set.intersection(*({k for k, _, _ in diff} for diff in differences)) if differences else set()
                proof["without_lna_rule"] = dict(tested=len(differences), unobserved=sum(map(bool, differences)),
                                                common_ports=sorted(ports))
            return proof
    return None


def groups(catalog, band):
    """Use all per-device links from the band's own field-4 table, with no 5.31 RX template."""
    codes = catalog.codes(band)
    if len(codes) != 1:
        return {}
    available = defaultdict(set)
    for device, path in catalog.front.devices[next(iter(codes))]:
        available[device].add(path)
    return {pll: {d: available[d] for d in range(4*pll, 4*pll+4)}
            for pll in range(3) if all(available[d] for d in range(4*pll, 4*pll+4))}


def blockers(catalog):
    return group_blockers(catalog.planner, [groups(catalog, k.band) for k in REQUEST])


def group_blockers(p, by_band):
    """Compare two pools of receiver groups, without constructing a resource from them."""
    within = set()
    for v in p.card.r31 + p.card.r61:
        settings = {entry for q in rf.rx_paths(v) for entry in p.paths[q][2].items()}
        within.update(mixed(settings, settings))

    def ports(group):
        return {port for devices in group.values() for qs in devices.values()
                for q in qs for port in p.paths[q][2]}
    result = []
    for port in sorted(ports(by_band[0]) & ports(by_band[1])):
        proof = [{pll: forced_control(devices, p.paths, port, within) for pll, devices in group.items()}
                 for group in by_band]
        conflicts = []
        for i, j in product(*by_band):
            if i == j or not proof[0][i] or not proof[1][j]:
                continue
            left = proof[0][i]["required_one_of"]
            right = proof[1][j]["required_one_of"]
            if all(x != y and not p.counts["rx", (port, bytes.fromhex(min(x, y)), bytes.fromhex(max(x, y)))]
                   for x, y in product(left, right)):
                conflicts.append((i, j))
        if conflicts:
            result.append(dict(port=port, proof=proof, unobserved_on=conflicts))
    return dict(pll_pairs=[(a, b) for a, b in product(*by_band) if a != b], controls=result)


def check_resources(p):
    """Include even the 5.31 entries that Planner would not offer for a new route."""
    four = [v for v in p.resources if len(v.rx) == 4]
    repeated = [v.index for v in four if sum(map(len, v.inputs)) != len(set().union(*v.inputs))]
    bad_groups = []
    for v in four:
        a, b = v.values[0] & 15, v.values[0] >> 4
        pll = (a - 3) // 2
        if pll not in range(3) or {a, b} != {3 + 2*pll, 4 + 2*pll} or v.values[1] != (3 + pll)*17:
            bad_groups.append(v.index)
    uses = set()
    for field, rows in p.card.rows.items():
        for row in rows:
            for node in row[:-1]:
                di, i = p.card.mappings[node]
                d = p.card.descriptors[di]
                if rd.tech(d) == rd.LTE_TECH and i in repeated:
                    uses.add((i, field, rd.band(d)))
    return dict(four_rx=len(four), unknown_inputs=sum(not all(v.inputs) for v in four),
                unexpected_pll=bad_groups, repeated_inputs=repeated, uses=sorted(uses))


def peer_settings(p, controls):
    """Settings observed together on a single local control in stock LTE, EN-DC or NR-CA."""
    tracked = {k for k, ident in controls.items() if (k[0], *ident[1:3]) in COMPARE}
    if not tracked:
        return []
    settings = {v: {(port, value) for q in rf.rx_paths(v) for port, value in p.paths[q][2].items()
                    if port in tracked} for v in p.card.r31 + p.card.r61}
    observed = set()
    for rows in p.card.rows.values():
        for row in rows:
            for a, b in combinations(p.card.components(row), 2):
                if (a["tech"], a["band"]) == (b["tech"], b["band"]):
                    continue
                for x, y in product(a["resources"], b["resources"]):
                    if settings[x] and settings[y]:
                        observed.update(mixed(settings[x], settings[y]))
    return [dict(port=k, identity=controls[k], values=[x.hex(), y.hex()]) for k, x, y in sorted(observed)]


def survey_card(source, path):
    base = routes.read_card(path)
    cat = Catalog(base)
    p = cat.planner
    devices = sb.Cmn(routes.card_cmn(base)).elements()
    controls = {key[1:]: ident for key, ident in devices.items() if key[0] == 1 and ident}
    model = {key: ident for key, ident in controls.items() if ident[1:3] == MODEL}
    # Independently count bus/assigned-USID addresses in 1.1. Several 1.2 controls can share one address.
    addresses = {(d["bus"], d["assigned_usid"]) for d in parse_cmn(path)
                 if (d["maker"], d["product"]) == MODEL}
    mapped = {(identity[0], identity[-1]) for identity in model.values()}
    seen = set()
    for key in p.counts:
        if key[0] == "rx" and key[1][1:] == FOUR_THIRTEEN and key[1][0] in model:
            seen.add(model[key[1][0]])
    examples = []
    for ix, roles, ids in p.examples:
        if roles != REQUEST:
            continue
        a, b = (p.resources[i] for i in ids)
        ports = sorted(port for port, x, y in mixed(a.switches, b.switches)
                       if (x, y) == FOUR_THIRTEEN and port in model)
        examples.append(dict(index=ix, resources=ids, chains=[a.chains, b.chains], ports=ports,
                             instances=sorted({model[k] for k in ports})))
    result = dict(source=source, card=routes.base_card_id(path), inventory=check_resources(p),
                  addresses=sorted(addresses), address_match=addresses == mapped and len(addresses) == len(set(model.values())),
                  mixed_settings=peer_settings(p, controls),
                  model_instances=sorted(set(model.values())),
                  mixing_instances=sorted(seen), examples=examples)
    if not examples:
        result["template_result"] = cat.select(REQUEST, cat.stock)[1]
    data = blockers(cat)
    result["required"] = [x["port"] for x in data["controls"] if len(x["unobserved_on"]) == len(data["pll_pairs"])]
    if result["card"] in ("0542", "0305"):
        result["analysis"] = data
        reverse = (Role(38, 4, True), Role(3, 4, False))
        result["reverse_template_result"] = cat.select(reverse, cat.stock)[1]
        result["elements"] = [{"port": port, "identity": ident}
                              for port, ident in sorted(controls.items()) if port in result["required"]]
    return result


def survey(folders):
    rows = []
    for source, folder in enumerate(folders, 1):
        files = sorted(folder.glob("rf_config_*_0_0.mbn"))
        if not files:
            raise ValueError(f"no stock cards in {folder}")
        rows.extend(survey_card(source, path) for path in files)
    counts = [dict(instances=n, cards=sum(len(r["model_instances"]) == n for r in rows),
                   stock_4_plus_4=sum(len(r["model_instances"]) == n and bool(r["examples"]) for r in rows))
              for n in sorted({len(r["model_instances"]) for r in rows})]
    absent = Counter(r["template_result"] for r in rows if len(r["model_instances"]) == 2 and not r["examples"])
    return dict(cards=len(rows), four_rx=sum(r["inventory"]["four_rx"] for r in rows),
                address_matches=sum(r["address_match"] for r in rows),
                unexpected_pll=sum(len(r["inventory"]["unexpected_pll"]) for r in rows),
                unknown_inputs=sum(r["inventory"]["unknown_inputs"] for r in rows),
                repeated_inputs=sum(len(r["inventory"]["repeated_inputs"]) for r in rows),
                counts=counts, joint_4_13=sum(any(len(e["instances"]) == 2 for e in r["examples"]) for r in rows),
                cards_with_two_but_no_row=absent, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps(survey(parser.parse_args().folders), indent=2))
