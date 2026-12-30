#!/usr/bin/env python3
"""Offline comparison of B3+B38 and B3+B41 with four RX paths per band. No output firmware."""
import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path

import res_041d as switch
import res_cmn_synthesis as cmn
import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
from res_dual4rx import REQUEST, group_blockers
from res_lte_pairs import Role, eligible, mixed, overlap, role
import rf_descriptor as rd

B41 = (REQUEST[0], Role(41, 4, False))


def target(files):
    """Use only a unique donor record, its two descriptors and its original row flags."""
    for path in files:
        donor = routes.read_card(path)
        for match in routes.match_targets(donor["raw"], ["38A-3A"]):
            if match["status"] != "unique":
                continue
            row = match["donor_rows"][38][match["donor_row"]]
            ds = [match["donor_descriptors"][match["donor_mappings"][node][0]] for node in row[:-1]]
            if eligible(ds) and tuple(map(role, ds)) == REQUEST and row[-1] in (0x1fff, 0x3fff):
                return routes.base_card_id(path), match["record"], ds, row[-1]
    raise ValueError("no unique stock B3+B38 4+4 donor row in this directory")


def analogues(p):
    """Count actual four-path allocations even if another component of the same row uses a different RAT."""
    hits = Counter()
    for rows in p.card.rows.values():
        for row in rows:
            for a, b in combinations(p.card.components(row), 2):
                if b["band"] == 3:
                    a, b = b, a
                if a["band"] != 3 or b["band"] not in (38, 41):
                    continue
                if any(rd.rx_layers(c["descriptor"]) != 4 for c in (a, b)):
                    continue
                for x, y in product(a["resources"], b["resources"]):
                    if len(rf.rx_paths(x)) == len(rf.rx_paths(y)) == 4:
                        hits[rf.tag(a) + "+" + rf.tag(b)] += 1
    return hits


def mixed_sets(values, settings):
    """The unit of comparison is a whole set of payloads on one local control, TX included."""
    return {(k, frozenset(states)) for k, states in switch.requests(values, settings).items() if len(states) > 1}


def evidence(p, settings):
    support = defaultdict(set)
    for field, rows in p.card.rows.items():
        for ix, row in enumerate(rows):
            values = [v for c in p.card.components(row) for v in c["resources"]]
            for request in mixed_sets(values, settings):
                support[request].add((field, ix))
    return support


def joint_support(requests, support):
    if not requests:
        return []
    return sorted(set.intersection(*(support.get(item, set()) for item in requests)))


def pattern(radio):
    return radio.values[:2], radio.chains, radio.tail


def cross_rat(base, catalog, cm):
    """Diagnostic upper bound only. Never put a path from another band or RAT into a proposal."""
    p = catalog.planner
    f4 = sb.entries(sb.only(sb.entries(base["raw"]), 4)[2])
    layout = sb.res_layout(f4)
    tables = {}
    for tech in (sb.LTE, sb.NR):
        _, order, entries = sb.band_tables(f4, tech, layout)
        tables.update({key: entries[i] for key, i in order.items()})

    # On both reference boards the stock TX paths disambiguate the shared 38 and 41 RX tags.
    tags = ("B3", "n3", "B38", "n38", "B41", "n41")
    transmit = defaultdict(set)
    for rows in p.card.rows.values():
        for row in rows:
            for comp in p.card.components(row):
                if (tag := rf.tag(comp)) in tags:
                    transmit[tag].update(q for v in comp["resources"] for q in rf.tx_paths(v))
    summary, pins = {}, {}
    def chain(q):
        return cm.e44[cm.index[q]][2]

    for tag in tags:
        tech = sb.NR if tag.startswith("n") else sb.LTE
        codes = [{b for t, b, _ in cm.bands(q) if t == tech} for q in transmit[tag]]
        if not codes or len(common := set.intersection(*codes)) != 1:
            return dict(unresolved=tag)
        code = common.pop()
        rx = sb.table_records(tables[tech, code], layout["record"])[1]
        pins[tag] = {(r[5], r[4]) for r in rx}
        paths = {q for _, q in pins[tag]}
        tagged = {q for q in cm.paths if p.paths[q][1] and any((t, b) == (tech, code) for t, b, _ in cm.bands(q))}
        summary[tag] = dict(code=code, paths=len(paths), links=len(pins[tag]),
                            cmn_only=sorted(tagged - paths), table_only=sorted(paths - tagged))
        if tech == sb.NR:
            lte = pins["B" + tag[1:]]
            summary[tag]["extra"] = [
                dict(device=d, path=q, matches=sorted(r for dev, r in lte if dev == d and chain(r) == chain(q)))
                for d, q in sorted(pins[tag] - lte)]

    def pool(*names):
        devices = defaultdict(set)
        for name in names:
            for d, q in pins[name]:
                devices[d].add(q)
        return {pll: {d: devices[d] for d in range(4*pll, 4*pll+4)}
                for pll in range(3) if all(devices[d] for d in range(4*pll, 4*pll+4))}

    check = group_blockers(p, [pool("B3", "n3"), pool("B38", "n38", "B41", "n41")])
    return dict(inventory=summary, relaxed=check)


def closest(catalog, required=None):
    """Report unresolved settings even if no candidate passes. Never feed a blocked pair to the builder."""
    p = catalog.planner
    counts = Counter()
    nearest = None
    viable = []
    pools = [catalog.choices(k) for k in REQUEST]
    if required:
        pools = [[x for x in pool if pattern(x.radio) == key] for pool, key in zip(pools, required)]
    for a, b in product(*pools):
        x, y = a.radio, b.radio
        if overlap(x, y):
            counts["overlap"] += 1
            continue
        gaps = set()
        for kind, left in (("rx", x.switches), ("tx/rx", x.tx_switches)):
            for port, u, v in mixed(left, y.switches, directional=kind == "tx/rx"):
                if not p.counts[kind, (port, u, v)]:
                    gaps.add((kind, port, u.hex(), v.hex()))
        counts[str(len(gaps))] += 1
        if not gaps:
            viable.append((a, b))
        rank = (len(gaps), int(a.synthetic) + int(b.synthetic), a.aliases + b.aliases,
                p._rank(REQUEST, (x, y), lambda *k: p.counts[k]), x.values, y.values)
        if nearest is None or rank < nearest[0]:
            nearest = (rank, dict(rx=[x.rx, y.rx], tx=x.tx, seeds=[a.seed, b.seed], gaps=sorted(gaps)))
    return counts, nearest[1] if nearest else None, viable


def reconstruct(base, donor, options, settings, support, catalog):
    name, record, ds, flag = donor
    fitted = routes.with_base_qam(record, routes.ul_qam_indexes(base["records"]))
    if fitted is None or fitted in base["records"]:
        return dict(reason="missing QAM mapping or duplicate RRC")
    def rank(choices):
        x, y = choices
        requested = mixed_sets([x.radio.values, y.radio.values], settings)
        return (not bool(joint_support(requested, support)), int(x.synthetic) + int(y.synthetic),
                x.aliases + y.aliases, x.radio.values, y.radio.values)
    choice = min(options, key=rank)
    sets = mixed_sets([v.radio.values for v in choice], settings)
    witnesses = joint_support(sets, support)
    card = catalog.planner.card
    sources = [[rf.tag(c) for c in card.components(card.rows[f][i])] for f, i in witnesses]
    local = switch.controls(sb.Cmn(routes.card_cmn(base)))
    only_041d = switch.path_settings(catalog.planner.paths, local)
    def profile(values):
        return switch.profiles(switch.requests(values, only_041d), local)

    proposed = profile([v.radio.values for v in choice])
    same_profile = [(f, i) for f, i in witnesses if proposed and proposed == profile(
        [v for c in card.components(card.rows[f][i]) for v in c["resources"]])]
    linked = [all(set(cmn.receiver_pairs(v.radio.values)) <= catalog.front.pairs[k] for k in catalog.codes(role.band))
              for v, role in zip(choice, REQUEST)]
    rebuilt, positions, ids = cmn.simulate(base["raw"], [(fitted, ds, flag, choice)], base["dat"][1])
    return dict(donor=name, row=positions[0], ids=ids[0], before=len(base["records"]),
                after=len(routes.rrc_records(rebuilt)), rx=[v.radio.rx for v in choice],
                tx=choice[0].radio.tx, seeds=[v.seed for v in choice],
                synthetic=sum(v.synthetic for v in choice),
                settings=[(k, switch.payloads(values), len(support[k, values])) for k, values in sorted(sets)],
                simultaneous=witnesses, witness_bands=sources, profile_041d_matches=same_profile, field4_links=linked,
                patterns=[pattern(item.radio) for item in choice])


def card_result(path, donor, source):
    base = routes.read_card(path)
    catalog = cmn.Catalog(base)
    p = catalog.planner
    cm = sb.Cmn(routes.card_cmn(base))
    devices = cm.elements()
    instances = {v for k, v in devices.items() if v and k[0] == 1 and v[1:3] == switch.MODEL}
    result = dict(source=source, card=routes.base_card_id(path), instances=len(instances),
                  stock=any(keys == REQUEST for _, keys, _ in p.examples),
                  b41=any(keys == B41 for _, keys, _ in p.examples), analogues=analogues(p))
    if result["card"] in ("0542", "0305"):
        result["cross_rat"] = cross_rat(base, catalog, cm)
    if result["stock"]:
        return result
    counts, nearest, viable = closest(catalog)
    result.update(counts=counts, closest=nearest)
    if not viable:
        return result
    settings = {q: info[2] for q, info in p.paths.items()}
    support = evidence(p, settings)
    result["replay"] = reconstruct(base, donor, viable, settings, support, catalog)
    result["joint_candidates"] = sum(bool(joint_support(
        mixed_sets([x.radio.values, y.radio.values], settings), support)) for x, y in viable)
    return result


def compare_paths(source, target, proposal):
    """Hold both allocation headers, ordered chain numbers and tails fixed. Keep all target controls."""
    donor = sb.Cmn(routes.card_cmn(routes.read_card(source)))
    base = routes.read_card(target)
    local = sb.Cmn(routes.card_cmn(base))
    counts, best, _ = closest(cmn.Catalog(base), proposal["patterns"])
    out = dict(peer=routes.base_card_id(source), target=routes.base_card_id(target), counts=counts, best=best)
    if not best:
        return out
    def elements(card, q):
        ids = card.elements()
        return [(key[0], key[1], identity[1:4] if (identity := ids[key]) else None, value.hex())
                for key, value, _ in card.chain(q)[1] if key[0] in (1, 13)]

    # Keep full payloads in the comparison. Logical indices, bus and USID are board-local.
    differences = []
    for k, left, right in zip(REQUEST, proposal["rx"], best["rx"]):
        for a, b in zip(left, right):
            old, new = Counter(elements(donor, a)), Counter(elements(local, b))
            if old != new:
                differences.append(dict(band=k.band, peer_path=a, target_path=b, peer_only=list((old-new).elements()),
                                        target_only=list((new-old).elements())))
    out["differences"] = differences
    return out


def survey(folders):
    rows, comparisons = [], []
    for source, folder in enumerate(folders, 1):
        files = sorted(folder.glob("rf_config_*_0_0.mbn"))
        donor = target(files)
        group = [card_result(path, donor, source) for path in files]
        rows.extend(group)
        by_id = {routes.base_card_id(path): path for path in files}
        for peer, base in [("0560", "0542"), ("0320", "0305")]:
            item = next((r for r in group if r["card"] == peer and r.get("joint_candidates")), None)
            if item and "patterns" in item["replay"] and base in by_id:
                comparisons.append(compare_paths(by_id[peer], by_id[base], item["replay"]))
    reconstructed = [r for r in rows if "row" in r.get("replay", {})]
    return dict(cards=len(rows), stock=sum(r["stock"] for r in rows),
                analogues=Counter(key for r in rows for key in r["analogues"]),
                replayed=len(reconstructed), joint=sum(bool(r["joint_candidates"]) for r in reconstructed),
                comparisons=comparisons, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps(survey(parser.parse_args().folders), indent=2))
