#!/usr/bin/env python3
"""Trace B3+B38 fourth branches using stock CMN tables. Never serialize a proposed card."""
import argparse
import json
import struct
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path

import res_cmn_synthesis as cmn
import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
from res_041d import payloads
from res_dual4rx import REQUEST
from res_lte_pairs import Role, mixed, overlap, pair, resource, role

MAXSCEND = (0x381, 0x55)
# Focus on the fourth branch of each board. Local indices are never compared across cards.
FOCUS = {"0542": (62, 19), "0305": (52, 19)}
B41 = REQUEST[0], Role(41, 4, False)
DIRECT, DUAL_TX, QORVO, REVISION_2 = range(1, 5)


def auxiliary(inner):
    """1.32.2 has an explicit index (zero can be omitted) and a nested chain."""
    table = sb.entries(sb.only(inner, 32)[2])
    out = {}
    for tag, wire, data, _ in table:
        if (tag, wire) != (2, 2):
            continue
        row = sb.entries(data)
        idx = next((e[2] for e in row if e[0] == 1), 0)
        if idx in out:
            raise ValueError(f"duplicate CMN 1.32 index {idx}")
        chain = sb.only(sb.entries(sb.only(row, 2)[2]), 1)[2]
        out[idx] = [(key[1:], state) for key, state, _ in sb.chain_elements(chain)[1] if key[0] == 1]
    if len(out) != sb.only(table, 1)[2]:
        raise ValueError("CMN 1.32 chain count mismatch")
    return out


def links(words, table):
    """Keep all four positions. Zero is a reference, FF is absent."""
    ids = tuple(i for w in words[7:9] for i in (w & 255, w >> 8) if i != 255)
    if not set(ids) <= table.keys():
        raise ValueError(f"CMN 1.42 references missing 1.32 entries: {ids}")
    return ids


def link_audit(cm, paths, elements):
    aux = auxiliary(cm.inner)
    refs = {q: links(cm.record42(q), aux) for q in cm.paths}
    selected = {q for q, ids in refs.items() if ids}
    tracked = {q for q, v in paths.items() if v[3]}
    rx = {q for q, v in paths.items() if v[1]}
    units = []
    for (kind, fn, index), dev in sorted(elements.items()):
        if kind != 1 or not dev or dev[1:3] != MAXSCEND:
            continue
        port = fn, index
        rows = [(i, state.hex()) for i, requests in aux.items() for key, state in requests if key == port]
        indices = {i for i, _ in rows}
        used = [q for q, ids in refs.items() if indices.intersection(ids)]
        direct = {q for q, v in paths.items() if port in v[2]}
        units.append(dict(port=port, bus=dev[0], usid=dev[-1], revision=dev[3],
                          direct_rx=len(direct & rx), direct_other=len(direct - rx),
                          auxiliary=rows, linked_tx=len(tracked.intersection(used)),
                          states=Counter(payloads([paths[q][2][port]]) for q in direct)))
    return dict(paths=len(paths), tracker=len(tracked), referenced=len(selected),
                tracker_mismatch=sorted(selected ^ tracked), linked_rx=sorted(selected & rx),
                multiple_indices=sum(len(set(ids)) > 1 for ids in refs.values()), units=units)


def path_pairs(inner, paths):
    """Use actual 16-bit path IDs, not their 1.42 reference IDs."""
    if not any(e[0] == 22 for e in inner):
        return None
    data = sb.only(inner, 22)[2]
    if len(data) % 4:
        raise ValueError("partial CMN 1.22 path pair")
    pairs = set()
    for q, r in struct.iter_unpack("<HH", data):
        if q >= r or q not in paths or r not in paths or (q, r) in pairs:
            raise ValueError(f"unexpected CMN 1.22 pair {(q, r)}")
        pairs.add((q, r))
    return pairs


def differences(paths, q, r):
    return mixed(paths[q][2].items(), paths[r][2].items())


def stock_audit(p, listed):
    """A positive example is a simultaneous request, not a board-wide part inventory."""
    cross = set()
    for rows in p.card.rows.values():
        for row in rows:
            parts = p.card.components(row)
            for a, b in combinations(parts, 2):
                if a["band"] == b["band"]:
                    continue
                left, right = ({q for v in c["resources"] for q in rf.resource_paths(v)} for c in (a, b))
                cross.update(pair(q, r) for q, r in product(left, right) if q != r)
    demands = {t for t in cross if differences(p.paths, *t)}
    stock = []
    for ix, keys, ids in p.examples:
        if keys != REQUEST:
            continue
        x, y = (p.resources[i] for i in ids)
        requests = {pair(q, r) for q, r in product(x.paths, y.paths) if differences(p.paths, q, r)}
        stock.append(dict(row=ix, mixed=sorted(requests),
                          absent=sorted(requests - listed) if listed is not None else None))
    counts = dict(stock_mixed=len(demands), target_rows=len(stock))
    if listed is not None:
        counts.update(listed=len(listed), listed_mixed=sum(bool(differences(p.paths, *t)) for t in listed),
                      stock_listed=len(demands & listed),
                      target_covered=sum(bool(r["mixed"]) and not r["absent"] for r in stock))
    return dict(counts=counts, target=stock)


def allocation(v):
    # The order of the two pairs has already been checked for TX. Ignore that order for overlap tests.
    return v.receivers, tuple(sorted(v.rx)), v.tx


def alternate(cm, devices, ref, actual):
    """One observed Qorvo setting change. No other element, pin or receive chain can change."""
    if cm.record42(ref)[6] != cm.record42(actual)[6]:
        return None
    left, right = (cm.chain(q)[1] for q in (ref, actual))
    if [k for k, _, _ in left] != [k for k, _, _ in right]:
        return None
    changes = [(k, a, b) for (k, a, _), (_, b, _) in zip(left, right) if a != b]
    if len(changes) != 1:
        return None
    key, a, b = changes[0]
    dev = devices.get(key)
    if (dev and dev[1:3] == (0x3c6, 0x82) and key[:2] in ((1, 61), (1, 62))
            and key[1] == min(fn for (kind, fn, _), unit in devices.items() if kind == 1 and unit == dev)
            and a == bytes(8) and b == bytes([3]) + bytes(7)):
        return {0: QORVO, 2: REVISION_2}.get(dev[3])
    return None


def tx_grades(catalog, cm):
    """Grade each ordered TX/RX link. The second TX, if present, has its own RX pair."""
    fe, p = catalog.front, catalog.planner
    codes = catalog.codes(3)
    if not codes:
        return {}
    devices = cm.elements()
    links = set.intersection(*(fe.transmit[k] for k in codes))
    pairs = set.intersection(*(fe.pairs[k] for k in codes))
    result = {}
    for tx, u, v in sorted(links):
        for _, x, y in pairs:
            if fe.ref[y] != v:
                continue
            if fe.ref[x] == u:
                result[tx, x, y] = DIRECT
            elif u in p.paths and (level := alternate(cm, devices, u, x)) is not None:
                result[tx, x, y] = min(level, result.get((tx, x, y), level))
    return result


def learn_outside_target(p, secondary=38):
    """Do not learn TX tuples or cross-band requests from LTE rows containing both test bands."""
    txs, observed = set(), set()
    for field in rf.LTE_FIELDS:
        for row in p.card.rows.get(field, ()):
            parts = [(role(p.card.descriptors[d]), p.resources[i]) for d, i in
                     (p.card.mappings[node] for node in row[:-1])]
            if {3, secondary} <= {k.band for k, _ in parts}:
                continue
            for k, x in parts:
                if k.band == 3 and k.ul and x.valid and x.tx and k.rx == len(x.rx):
                    txs.add(x.tx)
            for (d, x), (e, y) in combinations(parts, 2):
                if d.band == e.band:
                    continue
                observed.update(("rx", m) for m in mixed(x.switches, y.switches))
                for a, b in ((x, y), (y, x)):
                    observed.update(("tx/rx", m) for m in mixed(a.tx_switches, b.switches, directional=True))
    return sorted(txs), observed


def pool(catalog, key, grades=None, txs=None, maximum=DIRECT, *, ordered=False):
    """Enumerate linked device pairs on one PLL without requiring a four-path 5.31 seed.

    These objects exist only for collision accounting. The two opaque tail bytes have no inferred value.
    """
    p, fe = catalog.planner, catalog.front
    codes = catalog.codes(key.band)
    if not codes:
        return []
    pairs = defaultdict(list)
    for d, x, y in sorted(set.intersection(*(fe.pairs[n] for n in codes))):
        pairs[d].append((d, x, y))
    intra, transmit = set(), set()
    for v in p.resources:
        if v.valid:
            intra.update(mixed(v.switches, v.switches))
            transmit.update(mixed(v.tx_switches, v.switches, directional=True))
    if not key.ul:
        txs = [()]
    elif grades is None or txs is None:
        raise ValueError("B3 uplink requires explicit TX evidence")
    found = {}
    for d in range(3, 9):
        for a, b in product(pairs[d], pairs[d + 1 if d % 2 else d - 1]):
            rx = (*a[1:], *b[1:])
            if len({fe.slot[q] for q in rx}) != 4:
                continue
            for tx in txs:
                if len(tx) > min(maximum, 2) or any(
                        grades.get((t, rx[2*i], rx[2*i+1]), maximum + 1) > maximum for i, t in enumerate(tx)):
                    continue
                values = list(cmn.assemble([a, b], tx[:1], (0, 0)))
                if len(tx) == 2:
                    rf.set_slot_path(values, rf.TX_SLOTS[1], tx[1])
                v = resource(-1, tuple(values), fe.paths, fe.codes)
                if (v.valid and codes <= v.codes and not mixed(v.switches, v.switches) - intra
                        and not mixed(v.tx_switches, v.switches, directional=True) - transmit):
                    found.setdefault(v.values[:14] if ordered else allocation(v), v)
    return list(found.values())


def check_reference(catalog, cm, request, listed):
    """Compare the header and ordered RX/TX paths, leaving the last four bytes unscored."""
    p = catalog.planner
    txs, observed = learn_outside_target(p, request[1].band)
    grades = tx_grades(catalog, cm)
    right = {v.values[:14] for v in pool(catalog, request[1], ordered=True)}
    stages = {name: {v.values[:14] for v in pool(catalog, request[0], grades, txs, i, ordered=True)}
              for i, name in ((DIRECT, "direct"), (DUAL_TX, "dual_tx"), (QORVO, "alternate"),
                              (REVISION_2, "revision_2"))}
    counts = Counter()
    for _, keys, ids in p.examples:
        if keys != request:
            continue
        counts["rows"] += 1
        x, y = (p.resources[i] for i in ids)
        if y.values[:14] not in right or overlap(x, y):
            continue
        gaps, _, _ = evaluate(p, x, y, listed, observed=observed)
        for name, stage in stages.items():
            if x.values[:14] in stage:
                counts[name] += 1
                if not gaps:
                    counts[name + "_supported"] += 1
                elif listed is not None and all(pair(g[0], g[1]) in listed for g in gaps):
                    counts[name + "_listed_only"] += 1
    return counts


def with_stock(p, key, pool):
    """Keep complete allocations actually used for this role, including multi-TX and unlinked cases."""
    choices = {allocation(v): v for v in pool}
    for v in sorted(p.by_band[key.band], key=lambda v: v.index):
        if v.valid and len(v.rx) == key.rx and p.counts["use", key, v.index]:
            choices.setdefault(allocation(v), v)
    return list(choices.values())


def evaluate(p, x, y, listed, *, observed=None):
    """Keep TX/RX evidence directional. Count each pair of paths once for the CMN comparison."""
    requests, gaps = set(), []
    for q, r in product(x.paths, y.paths):
        tx = q in x.tx
        mode = "tx/rx" if tx else "rx"
        for port, u, v in mixed(p.paths[q][2].items(), p.paths[r][2].items(), directional=tx):
            requests.add(pair(q, r))
            key = mode, (port, u, v)
            if key not in (p.counts if observed is None else observed):
                gaps.append((q, r, mode, port, p.paths[q][2][port].hex(), p.paths[r][2][port].hex()))
    return sorted(gaps), sorted(requests), sorted(requests - listed) if listed is not None else None


def enumerate_pairs(p, pools, listed):
    counts, ports, unresolved = Counter(), Counter(), set()
    unlisted = 0
    best = None
    for x, y in product(*pools):
        if overlap(x, y):
            continue
        gaps, requests, absent = evaluate(p, x, y, listed)
        counts[len(gaps)] += 1
        if absent and any(pair(g[0], g[1]) in absent for g in gaps):
            unlisted += 1
        ports.update({g[3] for g in gaps})
        rank = len(gaps), len(absent or ()), x.values, y.values
        if best is None or best[0][0] > len(gaps):
            unresolved.clear()
        if best is None or best[0][0] >= len(gaps):
            unresolved.add(tuple((g[0], g[1]) for g in gaps))
        if best is None or rank < best[0]:
            best = rank, dict(rx=[x.rx, y.rx], tx=x.tx, gaps=gaps, mixed=requests, absent=absent)
    return dict(pool_sizes=list(map(len, pools)), tested=sum(counts.values()), missing=counts,
                unlisted_gap=unlisted if listed is not None else None,
                ports=sorted(ports.items()), nearest_paths=sorted(unresolved), best=best[1] if best else None)


def controller_rows(p, ports):
    """Record same-state and mixed-state co-use separately, including other LTE and NR bands."""
    rows = defaultdict(Counter)
    for field, table in p.card.rows.items():
        for row in table:
            parts = p.card.components(row)
            for a, b in combinations(parts, 2):
                if a["band"] == b["band"]:
                    continue
                for x, y in product(a["resources"], b["resources"]):
                    if len(rf.rx_paths(x)) != 4 or len(rf.rx_paths(y)) != 4:
                        continue
                    for port in ports:
                        left, right = ({p.paths[q][2][port] for q in rf.rx_paths(v) if port in p.paths[q][2]}
                                       for v in (x, y))
                        if left and right:
                            bands = tuple(sorted((rf.tag(a), rf.tag(b))))
                            rows[port][bands, payloads(left | right)] += 1
    return [dict(port=port, observations=sorted(rows[port].items())) for port in sorted(ports)]


def endpoints(cm, p, elements):
    """Match the receive chain and LNA function on the same part and address within a firmware set."""
    for key in REQUEST:
        single = p.single.get(key.band)
        if not single:
            continue
        codes = frozenset.intersection(*(v.codes for v in single))
        if len(codes) != 1:
            continue
        for q in cm.paths:
            chain, inputs, settings, _ = p.paths[q]
            if chain is None or len(inputs) != 1 or not any(
                    tech == sb.LTE and code in codes for tech, code, _ in cm.bands(q)):
                continue
            pin = next(iter(inputs))
            dev = elements[13, *pin]
            if not dev:
                continue
            lna = tuple(v for k, v, _ in cm.chain(q)[1] if k == (13, *pin))
            endpoint = key.band, chain, pin[0], dev
            # Unmapped ports never count as a physical match, even when their local numbers coincide.
            controls = {(fn, elements[1, fn, i]): v for (fn, i), v in settings.items() if elements[1, fn, i]}
            yield endpoint, q, lna, controls


def compare_endpoints(target, branch, peers):
    reference = peers[target]
    port, device = branch
    controller = port[0], device
    result = []
    for endpoint, q, lna, controls in reference:
        if controller not in controls:
            continue
        matches = defaultdict(list)
        for name, options in peers.items():
            for alt, r, raw, settings in options:
                if alt != endpoint:
                    continue
                state = settings.get(controller)
                matches[(raw == lna, state.hex() if state is not None else None)].append((name, r))
        result.append(dict(path=q, band=endpoint[0], chain=endpoint[1], lna=endpoint[2:],
                           needed=controls[controller].hex(),
                           matches=[dict(same_lna=same, state=state, paths=paths)
                                    for (same, state), paths in matches.items()]))
    return result


def survey(folders):
    reports = []
    for folder in folders:
        totals, b41, peers, focus, rows = Counter(), Counter(), {}, {}, []
        for path in sorted(folder.glob("rf_config_*_0_0.mbn")):
            name = routes.base_card_id(path)
            base = routes.read_card(path)
            catalog = cmn.Catalog(base)
            p = catalog.planner
            cm = sb.Cmn(routes.card_cmn(base))
            elements = cm.elements()
            listed = path_pairs(cm.inner, p.paths)
            aux = link_audit(cm, p.paths, elements)
            audit = stock_audit(p, listed)
            row = dict(card=name, links=aux, paired=listed is not None, **audit)
            if audit["target"]:
                row["fit"] = check_reference(catalog, cm, REQUEST, listed)
                totals.update(row["fit"])
            if any(keys == B41 for _, keys, _ in p.examples):
                row["b41"] = check_reference(catalog, cm, B41, listed)
                b41.update(row["b41"])
            rows.append(row)
            totals.update(audit["counts"])
            totals.update({k: aux[k] for k in ("paths", "tracker", "referenced", "multiple_indices")})
            totals["linked_rx"] += len(aux["linked_rx"])
            totals["tracker_mismatch"] += len(aux["tracker_mismatch"])
            totals["with_22"] += int(listed is not None)
            peers[name] = list(endpoints(cm, p, elements))
            if name in FOCUS:
                port = FOCUS[name]
                focus[name] = port, elements[1, *port]
                grades = tx_grades(catalog, cm)
                txs, _ = learn_outside_target(p)
                pools = [pool(catalog, REQUEST[0], grades, txs), pool(catalog, REQUEST[1])]
                row["search"] = enumerate_pairs(p, pools, listed)
                pools[0] = pool(catalog, REQUEST[0], grades, txs, REVISION_2)
                row["dual_tx"] = enumerate_pairs(p, pools, listed)
                extended = [with_stock(p, key, choices) for key, choices in zip(REQUEST, pools)]
                row["including_stock"] = enumerate_pairs(p, extended, listed)
                row["co_use"] = controller_rows(p, {k for k, _ in row["search"]["ports"]})
                table = auxiliary(cm.inner)
                row["tx_aux"] = [
                    dict(path=q, indices=links(cm.record42(q), table),
                         requests=[(i, [(key, v.hex()) for key, v in table[i]])
                                   for i in sorted(set(links(cm.record42(q), table)))])
                    for q in sorted({q for v in catalog.choices(REQUEST[0]) for q in v.radio.tx})]
        if not rows:
            raise ValueError(f"no reference cards in {folder}")
        for row in rows:
            if row["card"] in focus:
                row["peers"] = compare_endpoints(row["card"], focus[row["card"]], peers)
        reports.append(dict(cards=len(rows), totals=totals, b41=b41, rows=rows))
    return reports


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps(survey(parser.parse_args().folders), indent=2))
