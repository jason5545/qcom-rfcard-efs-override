#!/usr/bin/env python3
"""Offline EN-DC ablation. Vary which completed LTE resource assignments can be reused, never the stock evidence."""
import argparse
import json
import zlib
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path

import five_g_pack
import res_041d as switch
import res_audit
import res_cmn_synthesis as synthesis
import res_endc as rf
import res_subband as sb
import res_twca_routes as routes
import rf_descriptor as rd
from res_lte_pairs import Role, eligible, mixed

MODES = ("stock", "new", "reused", "lab2", "pairs-before", "pairs-after", "all-before", "all-after",
         "synth-only", "catalog", "combined")


def assignments(card, fields, picks=None, pairs_only=False):
    """(technology, band, RX count, TX count) -> complete existing resource values, as in reassign()."""
    pool = defaultdict(set)
    for field in fields:
        for ix, row in enumerate(card.rows.get(field, ())):
            if picks is not None and (field, ix) not in picks:
                continue
            parts = card.components(row)
            if pairs_only and not eligible([c["descriptor"] for c in parts]):
                continue
            for n, c in enumerate(parts):
                if picks is not None and n not in picks[field, ix]:
                    continue
                v, = c["resources"]
                layers = rd.rx_layers(c["descriptor"])
                if c["tech"] != rf.LTE_TECH or len(rf.rx_paths(v)) != layers or bool(rf.tx_paths(v)) != c["ul"]:
                    continue
                pool[rf.LTE_TECH, c["band"], layers, rf.tx_count(v)].add(v)
    return pool


def pool_for(mode, before, after, extras, report, catalog):
    if mode == "stock":
        return {}
    if mode in ("new", "reused"):
        picks = {(38, r["row"]): {i for i, p in enumerate(r["parts"]) if (p["origin"] == "new") == (mode == "new")}
                 for r in report["proposals"]}
        return assignments(after, [38], picks, True)
    if mode == "lab2":
        picks = {(38, r["row"]): {0, 1} for r in extras}
        return assignments(before, [38], picks, True)
    if mode in ("synth-only", "catalog", "combined"):
        known = set(after.r31)
        pool = assignments(after, rf.LTE_FIELDS) if mode == "combined" else defaultdict(set)
        for band, layers, ul in product(catalog.planner.single, (2, 4), (True, False)):
            for choice in catalog.choices(Role(band, layers, ul)):
                v = choice.radio
                if mode != "synth-only" or v.values not in known:
                    pool[rf.LTE_TECH, band, layers, len(v.tx)].add(v.values)
        return pool
    if mode not in MODES:
        raise ValueError(mode)
    pairs = mode.startswith("pairs-")
    return assignments(after if mode.endswith("-after") else before, [38] if pairs else rf.LTE_FIELDS, pairs_only=pairs)


def records(raw, fields=rf.ENDC_RRC):
    rrc = rf.Rrc(rf.field(rf.protobuf_fields(raw), 7)[6], fields)
    return [rrc.record(i) for i in range(len(rrc.refs))]


def add_candidates(translator, pool):
    # Only extend reassign's last-resort options. Do not alter its votes, TX sharing or stock path pairs.
    for key, values in pool.items():
        choices = translator.own.setdefault(key, [])
        choices.extend(v for v in sorted(values) if v not in choices)


def settings(v, paths, direction):
    return {item for q in direction(v) for item in paths[q][2].items()}


class Evidence:
    def __init__(self, base, peers=()):
        self.raw = base["raw"]
        self.cmn = routes.card_cmn(base)
        self.paths = rf.cmn_paths(self.cmn, include_device49=True, full_settings=True)
        self.stock = stock = rf.Card(self.raw)
        self.checker = rf.EndcTranslator(stock, stock, self.cmn)
        self.local = switch.controls(sb.Cmn(self.cmn))
        self.controls = switch.path_settings(self.paths, self.local)
        self.seen, self.whole = switch.stock_sets(stock, self.controls, self.local)
        self.models = {v["address"]: (v["type"], v["revision"]) for v in self.local.values()}
        self.peers = defaultdict(set)
        for path in peers:
            if path == base["path"]:
                continue
            card = routes.read_card(path)
            raw = routes.card_cmn(card)
            local = switch.controls(sb.Cmn(raw))
            paths = rf.cmn_paths(raw, include_device49=True, full_settings=True)
            for k in switch.stock_profiles(rf.Card(card["raw"]), switch.path_settings(paths, local), local):
                self.peers[k].add(routes.base_card_id(path))
        self.rx, self.tx = set(), set()
        for rows in stock.rows.values():
            for row in rows:
                for a, b in combinations(stock.components(row), 2):
                    if (a["tech"], a["band"]) == (b["tech"], b["band"]):
                        continue
                    for x in a["resources"]:
                        for y in b["resources"]:
                            self.rx.update(mixed(settings(x, self.paths, rf.rx_paths),
                                                 settings(y, self.paths, rf.rx_paths)))
                            for left, right in ((x, y), (y, x)):
                                self.tx.update(mixed(settings(left, self.paths, rf.tx_paths),
                                                     settings(right, self.paths, rf.rx_paths), directional=True))

    def inspect(self, parts):
        reasons = set()
        uses = switch.requests((v for c in parts for v in c["resources"]), self.controls)
        if any(frozenset(group) not in self.seen.get(k, ()) for k, group in uses.items()):
            reasons.add("041d-state-set")
        profiles = switch.profiles(uses, self.local)
        matching = [self.whole.get((addr, profile), set()) for addr, profile in profiles.items()]
        peers = [self.peers.get((*self.models[addr], addr, profile), set()) for addr, profile in profiles.items()]
        if not all(matching):
            reasons.add("041d-device-profile")
        if self.checker.check(list(zip(parts, rf.component_resources(parts)))):
            reasons.add("stock-row-check")
        for c in parts:
            for v in c["resources"]:
                rx = rf.rx_paths(v)
                inputs = [k for q in rx for k in self.paths[q][1]]
                if (len(set(inputs)) != len(inputs) or any(not self.paths[q][1] for q in rx)
                        or len(set(self.paths[q][0] for q in rx)) != len(rx)):
                    reasons.add("within-resource")
                if any(not self.paths[q][3] for q in rf.tx_paths(v)):
                    reasons.add("missing-tracker")
        for a, b in combinations(parts, 2):
            if (a["tech"], a["band"]) == (b["tech"], b["band"]):
                continue
            for x in a["resources"]:
                for y in b["resources"]:
                    cx, cy = ({self.paths[q][0] for q in rf.rx_paths(v)} for v in (x, y))
                    if None in cx | cy or cx & cy:
                        reasons.add("receive-chain")
                    if mixed(settings(x, self.paths, rf.rx_paths), settings(y, self.paths, rf.rx_paths)) - self.rx:
                        reasons.add("rx-state-pair")
                    for left, right in ((x, y), (y, x)):
                        if mixed(settings(left, self.paths, rf.tx_paths), settings(right, self.paths, rf.rx_paths),
                                 directional=True) - self.tx:
                            reasons.add("tx-rx-state-pair")
        return (sorted(reasons), {f"{d}/{i}": switch.payloads(group) for (d, i), group in uses.items()},
                bool(matching) and all("EN-DC" in group for group in matching),
                sorted(set.intersection(*peers)) if peers else [])


def replay(raw, donors, evidence, pool):
    initial = rf.Card(raw)
    additions = []
    result = raw
    additional = {k: values - set(evidence.checker.own.get(k, ())) for k, values in pool.items()}

    def factory(stock, donor, cmn):
        t = rf.EndcTranslator(stock, donor, cmn)
        add_candidates(t, additional)
        return t

    for src, name, donor in donors:
        if not rf.has_endc(donor):
            continue
        result, report = rf.add_endc(result, evidence.raw, donor, evidence.cmn, None, None, True,
                                     translator_factory=factory)
        if not report["endc_added"]:
            continue
        current = rf.Card(result)
        for variants in report["targets"].values():
            for v in variants:
                row = current.rows[v["field"]][v["final_row"]]
                parts = current.components(row)
                reasons, controls, in_endc, peers = evidence.inspect(parts)
                reused = []
                for c in parts:
                    if c["tech"] == rf.LTE_TECH:
                        for item in c["resources"]:
                            key = rf.LTE_TECH, c["band"], len(rf.rx_paths(item)), rf.tx_count(item)
                            if item in additional.get(key, ()):
                                reused.append([rf.tag(c), current.r31.index(item)])
                if not reused:
                    reasons.append("no-added-assignment")
                additions.append(dict(source=src, donor=name, expression=v["rrc_expression"], roles=reused,
                                      controls=controls, endc_precedent=in_endc, peer_examples=peers,
                                      flags=reasons, field=v["field"], route=row))
    decoded = zlib.decompress(routes.build_dat(result, 0)[6:])
    if decoded != result or routes.rrc_records(result) != routes.rrc_records(raw):
        raise ValueError("round trip or LTE records changed")
    if records(result, rf.NRCA_RRC) != records(raw, rf.NRCA_RRC):
        raise ValueError("NR-CA records changed")
    old = records(raw)
    now = records(result)
    if now[:len(old)] != old or len(now) != len(old) + len(additions):
        raise ValueError("EN-DC prefix or length mismatch")
    after = rf.Card(result)
    for field in rf.LTE_FIELDS + rf.NRCA_FIELDS:
        if after.rows.get(field) != initial.rows.get(field):
            raise ValueError(f"route table {field} changed")
    for r in additions:
        table = after.rows[r["field"]]
        pos = table.index(r.pop("route"))
        keys = [rf.row_key(row, after.descriptors, after.mappings) for row in table]
        if not rf.lower_bound(keys, keys[pos]) <= pos < rf.upper_bound(keys, keys[pos]):
            raise ValueError("final EN-DC row not reachable")
        r["row"] = pos
    baseline = res_audit.audit(raw)
    for rule, findings in res_audit.audit(result, res_audit.receivers_of(evidence.raw)).items():
        if findings - baseline.get(rule, set()):
            raise ValueError(f"additional {rule} failures: {findings - baseline.get(rule, set())}")
    return dict(before=len(old), after=len(now), added=len(additions), unflagged=sum(not r["flags"] for r in additions),
                endc_precedent=sum(not r["flags"] and r["endc_precedent"] for r in additions),
                new_resources=len(after.r31) - len(initial.r31),
                flags=Counter(x for r in additions for x in r["flags"]),
                names=len({rf.record_name(b) for b, _ in now} - {rf.record_name(b) for b, _ in old}),
                digest=routes.sha(result), details=additions)


def experiment(folder, build, pack=None, modes=MODES):
    files = sorted(folder.glob("rf_config_*_0_0.mbn"))
    base, raw, _, paths = synthesis.build_inputs(files, build)
    extra = json.loads((build / "summary.json").read_text())["experimental_lte_pairs"]
    merged, report = synthesis.experiment(files, build)
    if records(raw) != records(merged):
        raise ValueError("the LTE pass changed EN-DC")
    donors = [("phone", routes.base_card_id(f), routes.read_card(f)["raw"]) for f in paths]
    if pack:
        used = {routes.base_card_id(base["path"])} | {n for _, n, _ in donors}
        donors += [("pack", n, r) for n, r in five_g_pack.read_pack(pack) if n not in used]
    evidence = Evidence(base, files)
    catalog = synthesis.Catalog(base)
    a, b = rf.Card(raw), rf.Card(merged)
    runs = {}
    for mode in modes:
        pool = pool_for(mode, a, b, extra, report, catalog)
        runs[mode] = replay(merged, donors, evidence, pool)
    return dict(card=report["card"], lte=report["lte"], nr_ca=report["nrca"],
                donors=Counter(s for s, _, _ in donors), runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("build", type=Path, help="all-target trial merge, UL CA and MIMO lowering enabled")
    parser.add_argument("--pack", type=Path, help="same unrestricted 5G pack as the original run")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    args = parser.parse_args()
    print(json.dumps(experiment(args.folder, args.build, args.pack, args.modes), indent=2))
