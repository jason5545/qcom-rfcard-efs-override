#!/usr/bin/env python3
"""Reconstruct LTE 5.31 candidates from CMN and RES field 4. Offline only, never writes a card."""
import argparse
import json
import struct
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import res_audit
import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
from res_lte_pairs import Planner, Resource, mixed, overlap, resource, role
from res_lte_pairs_audit import build_inputs, requests


def receiver_pairs(values):
    """Ordered device digits and RX paths. Both slots of each receiver pair must be present."""
    rx = rf.rx_paths(values)
    if len(rx) not in (2, 4):
        return ()
    return tuple(((values[0] >> (4 * i)) & 15, *rx[2*i:2*i+2]) for i in range(len(rx) // 2))


def assemble(pairs, tx, tail):
    """Encode one or two field-4 pairs. The opaque tail must come from a separate stock template."""
    digits = [d for d, _, _ in pairs]
    if (len(digits) not in (1, 2) or len(set(digits)) != len(digits) or any(d not in range(3, 9) for d in digits)
            or len({(d - 3) // 2 for d in digits}) != 1 or len(tx) > 1 or len(tail) != 2):
        raise ValueError("invalid RX group or TX/tail length")
    pll = 3 + (digits[0] - 3) // 2
    head = [digits[0] | (digits[1] if len(digits) == 2 else 15) << 4, pll | (pll if len(digits) == 2 else 15) << 4]
    values = head + [255] * 14 + list(tail)
    paths = [q for _, x, y in pairs for q in (x, y)] + list(tx)
    if len(set(paths)) != len(paths) or any(q < 0 or q >= 65535 for q in paths):
        raise ValueError("bad or repeated path")
    for slot, path in zip(rf.RX_SLOTS, paths[:2 * len(pairs)]):
        rf.set_slot_path(values, slot, path)
    if tx:
        rf.set_slot_path(values, 10, tx[0])
    return tuple(values)


class FrontEnd:
    """Keep actual path IDs distinct from CMN 1.42 reference paths and from RFM device numbers."""
    def __init__(self, card, planner):
        cm = sb.Cmn(routes.card_cmn(card))
        self.paths = planner.paths
        self.codes = {q: frozenset(b for tech, b, _ in cm.bands(q) if tech == sb.LTE) for q in cm.paths}
        self.ref = {q: cm.record42(q)[2] for q in cm.paths}
        self.tag = {q: cm.record42(q)[4] for q in cm.paths}
        self.slot = {q: cm.record42(q)[6] for q in cm.paths}
        self.devices = defaultdict(set)
        self.pairs = defaultdict(set)
        self.transmit = defaultdict(set)
        self.audit = Counter()
        f4 = sb.entries(sb.only(sb.entries(card["raw"]), 4)[2])
        layout = sb.res_layout(f4)
        _, order, tables = sb.band_tables(f4, sb.LTE, layout)
        for (_, code), i in order.items():
            rows = sb.table_records(tables[i], layout["record"])
            self._index(code, rows[1], rows.get(2, []))

    def _index(self, code, rx, tx):
        for i, row in enumerate(rx):
            q, device = row[4:6]
            packed = sb.record_paths(row)[0]
            self.audit["rx_rows"] += 1
            self.audit["alias_rows"] += packed != q
            if self.ref[q] != packed or self.tag[q] != row[13] >> 8:
                raise ValueError(f"path {q}: field 4 disagrees with CMN reference or tag")
            self.devices[code].add((device, q))
            a, b = row[8:10]
            if max(a, b) >= len(rx) or i not in (a, b):
                continue
            # Some rows store the two references in reverse order.
            x, y = sorted((rx[a], rx[b]), key=lambda r: r[5])
            if x[5] in range(0, 12, 2) and y[5] == x[5] + 1:
                self.pairs[code].add((3 + x[5] // 2, x[4], y[4]))
        for row in tx:
            a, b = row[8:10]
            if max(a, b) < len(rx):
                self.transmit[code].add((row[4], self.ref[rx[a][4]], self.ref[rx[b][4]]))

    def identity(self, q):
        chain, inputs, _, _ = self.paths[q]
        return self.ref[q], self.tag[q], self.slot[q], chain, inputs

    def alternatives(self, codes):
        """Only a CMN alias with the same chain, slot, LNA and a joint field-4 RX reference can substitute."""
        by_pair = defaultdict(list)
        for d, x, y in sorted(set.intersection(*(self.pairs[k] for k in codes))):
            by_pair[d, self.identity(x), self.identity(y)].append((d, x, y))
        return by_pair

    def tx_link(self, codes, tx, rx):
        if not tx:
            return True
        link = tx[0], self.ref[rx[0]], self.ref[rx[1]]
        return all(link in self.transmit[k] for k in codes)

    def inventory(self, codes):
        """Count per-device paths even where no direct two-path reference was found."""
        pins = set.intersection(*(self.devices[k] for k in codes))
        devices = {d for d, _ in pins}
        paths = {q for _, q in pins}
        return dict(codes=sorted(codes), paths=len(paths), devices=sorted(devices),
                    full_plls=[n for n in range(3) if set(range(4*n, 4*n+4)) <= devices],
                    slots=sorted({self.slot[q] for q in paths}),
                    inputs=sorted(set().union(*(self.paths[q][1] for q in paths))))


@dataclass(frozen=True)
class Choice:
    radio: Resource
    seed: int
    aliases: int

    @property
    def synthetic(self):
        return self.radio.index < 0


class Catalog:
    def __init__(self, card):
        self.planner = Planner(card["raw"], routes.card_cmn(card))
        self.front = FrontEnd(card, self.planner)
        self.cache = {}
        self.stock = {v.values for v in self.planner.resources}
        self.used_rx = {q for v in self.planner.resources for q in v.rx}

    def codes(self, band):
        single = self.planner.single.get(band)
        return frozenset.intersection(*(v.codes for v in single)) if single else frozenset()

    def generate(self, key, visible, txs):
        """Use only the visible templates, also when learning within-resource switch evidence."""
        fe = self.front
        codes = self.codes(key.band)
        if not codes:
            return {}
        available = fe.alternatives(codes)
        intra, transmit, tails = set(), set(), set()
        for v in visible:
            if v.valid:
                if codes <= v.codes:
                    tails.add(v.tail)
                intra.update(mixed(v.switches, v.switches))
                transmit.update(mixed(v.tx_switches, v.switches, directional=True))
        options, ranks = {}, {}
        for seed in visible:
            if not seed.valid or len(seed.rx) < key.rx or seed.tail not in tails:
                continue
            if any(not codes <= fe.codes[q] for q in seed.rx[:key.rx]):
                continue
            groups = receiver_pairs(seed.values)[:key.rx // 2]
            pools = [available[d, fe.identity(x), fe.identity(y)] for d, x, y in groups]
            for pairs in product(*pools):
                rx = tuple(q for _, x, y in pairs for q in (x, y))
                if len({fe.slot[q] for q in rx}) != len(rx):
                    continue
                aliases = sum(x != y for x, y in zip(rx, seed.rx))
                for tx in txs:
                    if not fe.tx_link(codes, tx, rx):
                        continue
                    values = assemble(pairs, tx, seed.tail)
                    rank = (aliases, seed.tx != tx, len(seed.rx) != key.rx, seed.index)
                    if values in options and ranks[values] <= rank:
                        continue
                    v = resource(-1, values, fe.paths, fe.codes)
                    if (not v.valid or not codes <= v.codes or mixed(v.switches, v.switches) - intra
                            or mixed(v.tx_switches, v.switches, directional=True) - transmit):
                        continue
                    options[values] = Choice(v, seed.index, aliases)
                    ranks[values] = rank
        return options

    def choices(self, key):
        if key not in self.cache:
            p = self.planner
            stock = p._pool(key, lambda *tag: p.counts[tag])
            choices = [Choice(v, v.index, 0) for v in stock if not key.ul or p.counts["tx", key.band, v.tx]]
            txs = sorted(k[2] for k in p.counts if k[:2] == ("tx", key.band) and len(k[2]) == 1) if key.ul else [()]
            new = self.generate(key, p.resources, txs)
            choices.extend(v for values, v in new.items() if values not in self.stock)
            self.cache[key] = choices
        return self.cache[key]

    def forced_switches(self, keys):
        """Relax every other constraint. If four slots exist and four are needed, all are mandatory."""
        p, fe = self.planner, self.front
        slots = []
        for k in keys:
            codes = self.codes(k.band)
            if not codes or k.rx != 4:
                return []
            by_slot = defaultdict(set)
            for _, path in set.intersection(*(fe.devices[n] for n in codes)):
                by_slot[fe.slot[path]].add(path)
            if len(by_slot) != k.rx:
                return []
            slots.append(sorted(by_slot.items()))
        result = []
        for (a, left), (b, right) in product(*slots):
            common = set.intersection(*(set(p.paths[q][2]) for q in left | right))
            for port in sorted(common):
                states = [sorted({p.paths[q][2][port] for q in group}) for group in (left, right)]
                if all(x != y and not p.counts["rx", (port, min(x, y), max(x, y))]
                       for x, y in product(*states)):
                    result.append(dict(slots=[a, b], port=port, paths=[len(left), len(right)],
                                       states=[[x.hex() for x in group] for group in states]))
        return result

    def select(self, keys, merged):
        """Keep the best candidate and a separate probe using at least one RX path absent from 5.31."""
        p = self.planner
        pools = [self.choices(k) for k in keys]
        if not all(pools):
            return None, "catalog", None
        best, rank, probe, probe_rank = None, None, None, None
        reason = "overlap"
        for a, b in product(*pools):
            x, y = a.radio, b.radio
            if overlap(x, y):
                continue
            reason = "switch"
            if (any(not p.counts["rx", d] for d in mixed(x.switches, y.switches))
                    or any(not p.counts["tx/rx", d] for d in mixed(x.tx_switches, y.switches, directional=True))):
                continue
            if not (a.synthetic or b.synthetic):
                return None, "stock-only", None
            score = (int(a.synthetic) + int(b.synthetic), a.aliases + b.aliases,
                     int(x.values not in merged) + int(y.values not in merged),
                     int(self.planner.resources[a.seed].tx != x.tx),
                     p._rank(keys, (x, y), lambda *k: p.counts[k])[:-1], x.values, y.values)
            if rank is None or score < rank:
                best, rank = (a, b), score
            if set(x.rx + y.rx) - self.used_rx and (probe_rank is None or score < probe_rank):
                probe, probe_rank = (a, b), score
        return best, "candidate" if best else reason, probe

    def validate(self):
        """Check field-4 interpretation, then reconstruct withheld A+A resource shapes without their metadata."""
        p, fe = self.planner, self.front
        stats = fe.audit.copy()
        for v in p.resources:
            if not v.valid:
                continue
            pairs = receiver_pairs(v.values)
            stats["resources"] += 1
            stats["distinct_slots"] += len({fe.slot[q] for q in v.rx}) == len(v.rx)
            stats["linked"] += any(set(pairs) <= fe.pairs[k] for k in v.codes)
            stats["devices"] += any(all((2*(d-3), x) in fe.devices[k] and (2*(d-3)+1, y) in fe.devices[k]
                                        for d, x, y in pairs) for k in v.codes)
            if len(v.tx) <= 1:
                stats["encodable"] += 1
                stats["roundtrip"] += assemble(pairs, v.tx, v.tail) == v.values

        targets = defaultdict(set)
        for _, keys, ids in p.examples:
            for k, i in zip(keys, ids):
                if self.planner.resources[i].valid:
                    targets[k].add(i)
        for key, ids in targets.items():
            codes = self.codes(key.band)
            if not codes:
                continue
            # Hide the entire matching 5.31 pool, including duplicates and resources of equivalent bands.
            hidden = {v.index for v in p.resources if len(v.rx) == key.rx and bool(v.tx) == key.ul
                      and codes <= v.codes}
            if any(v.index in hidden for v in p.single[key.band]):
                continue  # Keep the single-band anchor independent of the target.
            visible = [v for v in p.resources if v.index not in hidden]
            txs = {v.tx for v in p.single[key.band] if len(v.tx) == 1} if key.ul else {()}
            options = self.generate(key, visible, txs)
            prefix = {v[:16] for v in options}
            paths = {v[2:14] for v in options}
            for i in hidden & ids:
                v = p.resources[i].values
                stats["hidden"] += 1
                stats["paths"] += v[2:14] in paths
                stats["prefix"] += v[:16] in prefix
                stats["exact"] += v in options
                stats["alias_only"] += v in options and options[v].aliases > 0
        return stats


def simulate(raw, proposals, metadata):
    """Insert the proposals in memory, then re-read the compressed result independently."""
    top = routes.protobuf_fields(raw)
    f5 = routes.field(top, 5)[6]
    f6, ds, ms = routes.route_node_tables(raw)
    f7 = routes.field(top, 7)[6]
    radios = routes.lte_resources(raw)
    records = routes.rrc_records(raw)
    _, old = routes.route_fields(raw)
    table = old[38].copy()
    start = len(radios)
    terminators = {row[-1] for row in table} & {0x1fff, 0x3fff}
    added = []
    ids = []

    def intern(collection, value):
        if value not in collection:
            collection.append(value)
        return collection.index(value)

    for record, descriptors, term, choices in proposals:
        if record in records or term not in terminators or any(len(d) != len(ds[0]) for d in descriptors):
            raise ValueError("duplicate RRC record or incompatible donor layout")
        selected = tuple(intern(radios, choice.radio.values) for choice in choices)
        nodes = tuple(intern(ms, (intern(ds, d), i)) for d, i in zip(descriptors, selected))
        if max(nodes) >= 0x1fff:
            raise ValueError("route id exceeds the table's terminator")
        row = (*nodes, term)
        keys = [routes.row_band_key(r, ds, ms) for r in table]
        table.insert(routes.upper_bound(keys, routes.row_band_key(row, ds, ms)), row)
        records.append(record)
        ids.append(selected)
        added.append(row)

    f5 = routes.replace_fields(f5, {32: len(radios), 38: b"".join(struct.pack("<3H", *r) for r in table)})
    if len(radios) > start:
        f5 = routes.insert_repeated_after(f5, 31, [routes.encode_resource(v) for v in radios[start:]])
    f6 = routes.replace_fields(f6, {1: b"".join(ds), 2: len(ds),
                                    3: b"".join(struct.pack("<HH", *m) for m in ms), 4: len(ms)})
    f7 = routes.replace_fields(f7, {3: b"".join(records), 7: len(records)})
    result = routes.replace_fields(raw, {5: f5, 6: f6, 7: f7})
    decoded = zlib.decompress(routes.build_dat(result, metadata)[6:])
    ds2, ms2, rows, index = routes.route_index(decoded)
    if (result != decoded or ds2 != ds or ms2 != ms or routes.lte_resources(decoded) != radios
            or rows != {**old, 38: table} or routes.rrc_records(decoded) != records):
        raise ValueError("RES round trip failed")
    before, after = rf.Card(raw), rf.Card(decoded)
    if (after.rows != {**before.rows, 38: list(map(list, table))}
            or any(getattr(before, k) != getattr(after, k) for k in ("r61", "r65", "r66"))):
        raise ValueError("other routes or NR resources changed")
    if routes.band_order_inversions(table, ds2, ms2):
        raise ValueError("field 38 out of order")
    positions = []
    for (record, *_), row in zip(proposals, added):
        signature = tuple(sorted(map(routes.component_signature, routes.components(record))))
        hits = index[38, signature]
        if len(hits) != 1 or table[hits[0]] != row or not routes.reachable(table, hits[0], ds2, ms2):
            raise ValueError("RRC did not resolve to the requested resource pair")
        positions.append(hits[0])
    inserted = set(positions)
    if [r for i, r in enumerate(table) if i not in inserted] != old[38]:
        raise ValueError("an existing LTE row changed")
    baseline = res_audit.audit(raw)
    for rule, findings in res_audit.audit(decoded, res_audit.receivers_of(raw)).items():
        if findings - baseline.get(rule, set()):
            raise ValueError(f"additional {rule} audit findings")
    return decoded, positions, ids


def compare_donors(donors, proposals):
    """Compare allocation patterns after selection. Never equate path numbers across boards."""
    def allocation(v):
        return v.values[:2], v.chains, v.tail

    expected = {tuple(map(role, ds)): tuple(allocation(c.radio) for c in choices)
                for _, ds, _, choices in proposals}
    matches = {keys: dict(eligible=[], primary=[], secondary=[], both=[]) for keys in expected}
    for path in donors:
        card = routes.read_card(path)
        p = Planner(card["raw"], routes.card_cmn(card))
        for _, keys, ids in p.examples:
            if keys not in expected:
                continue
            a, b = (allocation(p.resources[i]) == target for i, target in zip(ids, expected[keys]))
            for field, ok in (("eligible", True), ("primary", a), ("secondary", b), ("both", a and b)):
                peers = matches[keys][field]
                if ok and routes.base_card_id(path) not in peers:
                    peers.append(routes.base_card_id(path))
    return list(matches.values())


def experiment(files, build):
    card, raw, extras, donors = build_inputs(files, build)
    catalog = Catalog(card)
    stock = routes.lte_resources(card["raw"])
    merged = routes.lte_resources(raw)
    if merged[:len(stock)] != stock:
        raise ValueError("the merge uses different stock resources")
    selected, proposals, missing, unresolved_flags = [], [], {}, {}
    alternatives = {}
    from_catalog = Counter()
    inventory = {}
    forced = {}
    allowed_flags = {row[-1] for row in catalog.planner.card.rows[38]} & {0x1fff, 0x3fff}
    known = set(merged)
    for label, keys, record, ds, term in requests(card, raw, extras, donors):
        if label in extras:
            continue
        result, reason, probe = catalog.select(keys, known)
        for k in keys:
            if not catalog.choices(k) and k.band not in inventory:
                codes = catalog.codes(k.band)
                inventory[k.band] = catalog.front.inventory(codes) if codes else None
        if not all(catalog.planner._pool(k, lambda *tag: catalog.planner.counts[tag]) for k in keys):
            if not all(catalog.codes(k.band) for k in keys):
                from_catalog["no_anchor"] += 1
            else:
                from_catalog["route-flags" if result and term not in allowed_flags else reason] += 1
        if result is None:
            missing[label] = reason
            if reason == "switch" and (ports := catalog.forced_switches(keys)):
                forced[label] = ports
            continue
        if term not in allowed_flags:
            missing[label] = "route-flags"
            unresolved_flags[label] = term
            continue
        if probe and probe != result:
            alternatives[len(proposals)] = (record, ds, term, probe)
        proposals.append((record, ds, term, result))
        selected.append(label)
    decoded, positions, ids = simulate(raw, proposals, card["dat"][1])
    radios = routes.lte_resources(decoded)
    def describe(label, pos, indices, choices):
        parts = []
        for i, choice in zip(indices, choices):
            v = choice.radio
            origin = "stock" if i < len(stock) else "merged" if i < len(merged) else "new"
            parts.append(dict(index=i, origin=origin, seed=choice.seed, rx=v.rx, tx=v.tx, values=v.values,
                              aliases=choice.aliases, new_rx_paths=sorted(set(v.rx) - catalog.used_rx)))
        return dict(expression=label, row=pos, parts=parts)

    detail = [describe(label, pos, indices, row[-1])
              for label, pos, indices, row in zip(selected, positions, ids, proposals)]
    for row, evidence in zip(detail, compare_donors(donors, proposals)):
        row["donor_allocations"] = evidence
    alternate = []
    if alternatives:
        trial = [alternatives.get(i, row) for i, row in enumerate(proposals)]
        _, trial_positions, trial_ids = simulate(raw, trial, card["dat"][1])
        alternate = [describe(selected[i], trial_positions[i], trial_ids[i], row[-1])
                     for i, row in alternatives.items()]
    report = dict(card=routes.base_card_id(card["path"]), experimental=True,
                  lte=[len(routes.rrc_records(r)) for r in (raw, decoded)],
                  resources=[len(stock), len(merged), len(radios)], replayed=len(detail),
                  endc=routes.endc_count(decoded), nrca=routes.nrca_count(decoded),
                  sha256=routes.sha(decoded), proposals=detail, unresolved=Counter(missing.values()),
                  from_catalog=from_catalog, alternate_probe=alternate, unresolved_flags=unresolved_flags,
                  missing_band_inventory=inventory, forced_switches=forced, targets=missing)
    return decoded, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+", help="stock RF card directories")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", type=Path, help="existing all-target experimental LTE pair build")
    mode.add_argument("--validate", action="store_true", help="test device links and withheld shapes")
    args = parser.parse_args()
    if args.build and len(args.folders) != 1:
        parser.error("--build requires one stock card directory")
    total = Counter()
    for folder in args.folders:
        files = sorted(folder.glob("rf_config_*_0_0.mbn"))
        if not files:
            parser.error(f"no cards in {folder}")
        if args.build:
            _, report = experiment(files, args.build)
            print(json.dumps(report, indent=2))
            return
        for f in files:
            total.update(Catalog(routes.read_card(f)).validate())
            total["cards"] += 1
    print(json.dumps(total, sort_keys=True))


if __name__ == "__main__":
    main()
