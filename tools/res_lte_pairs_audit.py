#!/usr/bin/env python3
"""Hold out LTE band pairs, or explain a specific ordered request without writing a card."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

import res_twca_routes as routes
from res_lte_pairs import Planner, Role, eligible, mixed, overlap, pair, role
from res_lte_pair_study import Study
from res_twca_routes import base_card_id, card_cmn, read_card


def explain(planner, keys):
    rows = []
    problems = Counter()
    examples = {}
    options = planner.candidates(keys)
    for c in options:
        a, b = (planner.resources[i] for i in c.ids)
        detail = dict(ids=c.ids, rx=[a.rx, b.rx], tx=a.tx, chains=[a.chains, b.chains],
                      inputs=[[sorted(group) for group in v.inputs] for v in (a, b)],
                      pll=[v.pattern[0] - 3 for v in (a, b)], tails=[a.tail, b.tail],
                      shared_secondary=c.shared, accepted=c.accepted,
                      unknown=[(kind, port, x.hex(), y.hex()) for kind, port, x, y in sorted(c.unknown)])
        if c.issues:
            problems.update(c.issues)
            examples.setdefault(",".join(sorted(c.issues)), detail)
        else:
            rows.append(detail)
    revised, combined, evidence, analogues = Study(planner).compare(keys, options)
    return dict(pairs=len(options), blockers=dict(sorted(problems.items())), examples=examples, candidates=rows,
                study_only=dict(revised=revised[:1], with_endc=combined[:1],
                                witnesses=[(ids, *source) for ids, source in evidence.items()],
                                tx_analogues=[(ids, *source) for ids, source in analogues.items()]))


def position(ids, gold):
    return ids.index(gold) + 1 if gold in ids else 0


def build_inputs(files, build):
    """Read a merge and resolve its inputs only within the supplied card directory."""
    report = json.loads((build / "summary.json").read_text())
    if "experimental_lte_pairs" not in report:
        raise ValueError("expected a --targets all --experimental-lte-pairs build")
    by_name = {p.name: p for p in files}
    base = read_card(by_name[Path(report["base"]).name])
    raw = (build / f"{base_card_id(base['path'])}-twca-routed-res.protobuf").read_bytes()
    if routes.sha(routes.build_dat(raw, base["dat"][1])) != report["dat_sha256"]:
        raise ValueError("summary does not match RES")
    extras = {m["expression"]: m["resources"] for m in report["experimental_lte_pairs"]}
    donors = report["donor"] if isinstance(report["donor"], list) else [report["donor"]]
    return base, raw, extras, [by_name[Path(path).name] for path in donors]


def requests(base, raw, extras, donors):
    """Yield one original donor record and its route descriptors per requested LTE role pair."""
    occupied = routes.route_index(raw)[-1]
    qam = routes.ul_qam_indexes(base["records"])
    seen = set()
    for path in donors:
        donor = read_card(path)["raw"]
        for m in routes.match_targets(donor, routes.combo_keys(donor)):
            if m["field"] != 38 or m["status"] != "unique":
                continue
            record = routes.with_base_qam(m["record"], qam)
            if record is None:
                continue
            label = routes.lte_expression(record)
            if label not in extras and (38, m["signature"]) in occupied:
                continue
            row = m["donor_rows"][38][m["donor_row"]]
            ds = [m["donor_descriptors"][m["donor_mappings"][n][0]] for n in row[:-1]]
            keys = tuple(map(role, ds))
            if not eligible(ds) or keys in seen:
                continue
            seen.add(keys)
            yield label, keys, record, ds, row[-1]


def remaining(files, build):
    """Check the unmasked experiment against the contributing donors."""
    base, raw, extras, donors = build_inputs(files, build)
    p = Planner(base["raw"], card_cmn(base))
    study = Study(p)
    checked, changed, missing = set(), {}, {}
    for label, keys, *_ in requests(base, raw, extras, donors):
        opts = p.candidates(keys)
        revised, combined, _, analogues = study.compare(keys, opts)
        if label in extras:
            checked.add(label)
            if not revised or list(revised[0]) != extras[label]:
                changed[label] = revised[:1]
            continue
        if combined or analogues:
            missing[label] = "study-only"
        elif not opts:
            missing[label] = "catalog"
        elif all(c.issues - {"tx"} for c in opts):
            missing[label] = "overlap"
        elif all(c.issues for c in opts):
            missing[label] = "tx"
        else:
            missing[label] = "switch"
    return dict(checked=len(checked), unchecked=sorted(extras.keys() - checked), changed=changed,
                missing=len(missing), reasons=Counter(missing.values()), targets=missing)


def prototype_key(rank):
    # Omit the context and layer-count votes. Keep the complete tie breaker.
    return rank[1], *rank[3:]


def historical(p, keys, count):
    """Reproduce the two prototype orders on their original pool. Never used for generation."""
    pools = []
    for k in keys:
        single = p.single.get(k.band)
        if not single:
            return [], [], []
        codes = frozenset.intersection(*(v.codes for v in single))
        pools.append([v for v in p.resources if v.valid and len(v.rx) == k.rx and bool(v.tx) == k.ul
                      and codes & v.codes])
    ranks = {}
    for a, b in product(*pools):
        if overlap(a, b):
            continue
        if any(x[0] != y[0] and not count("port", port) for port, x, y in mixed(a.switches, b.switches)):
            continue
        ranks[a.index, b.index] = p._rank(keys, (a, b), count)
    # Old: unseen path pairs, usage, indices. Prototype: pattern, role, frequency, then old.
    old = sorted(ranks, key=lambda ids: ranks[ids][-3:])
    proto = sorted(ranks, key=lambda ids: prototype_key(ranks[ids]))
    return old, proto, sorted(ranks, key=ranks.get)


def holdout(p, card, source):
    study = Study(p)
    for ix, keys, gold in p.examples:
        bands = tuple(k.band for k in keys)
        rx = tuple(k.rx for k in keys)
        hidden = p.masked[pair(*bands)]

        def count(*key):
            return p.counts[key] - hidden[key]

        old, proto, reranked = historical(p, keys, count)
        options = p.candidates(keys)
        revised, combined, evidence, analogues = study.compare(keys, options)
        accepted = [c.ids for c in options if c.accepted]
        guarded_proto = [c.ids for c in sorted(options, key=lambda c: prototype_key(c.rank)) if c.accepted]
        target = next((c for c in options if c.ids == gold), None)
        if target is None:
            why = ["catalog"]
        else:
            why = sorted(target.issues | {kind + "-switch" for kind, *_ in target.unknown})
        if card in ("0305", "0542"):
            group = card
        elif bands == (3, 38) and rx == (4, 4):
            group = "controls"
        elif set(bands) == {3, 38}:
            group = "other-3-38"
        else:
            group = "additional"
        a, b = (p.resources[i] for i in gold)
        yield dict(group=group, source=source, card=card, row=ix, bands=bands, rx=rx, gold=gold, n=len(proto),
                   old_rank=position(old, gold), new_rank=position(proto, gold), best=proto[:1],
                   context_rank=position(reranked, gold), context_best=reranked[:1],
                   guarded_proto=position(guarded_proto, gold), guarded_rank=position(accepted, gold),
                   guarded_best=accepted[:1],
                   reasons=",".join(why), overlap=",".join(sorted(overlap(a, b))),
                   shared=bool(target and target.shared),
                   revised_rank=position(revised, gold), revised_best=revised[:1],
                   study_rank=position(combined, gold), study_best=combined[:1],
                   study_witness=evidence.get(gold), study_first_witness=evidence.get(combined[0]) if combined else None,
                   tx_analogue=analogues.get(gold), tx_choices=list(analogues))


def stats(rows):
    return dict(rows=len(rows), cards=len({(r["source"], r["card"]) for r in rows}),
                covered=sum(r["new_rank"] > 0 for r in rows),
                old=sum(r["old_rank"] == 1 for r in rows), prototype=sum(r["new_rank"] == 1 for r in rows),
                context=sum(r["context_rank"] == 1 for r in rows),
                gained=sum(r["context_rank"] == 1 and r["new_rank"] != 1 for r in rows),
                lost=sum(r["new_rank"] == 1 and r["context_rank"] != 1 for r in rows),
                recovered=sum(r["old_rank"] == r["context_rank"] == 1 and r["new_rank"] != 1 for r in rows),
                guarded_covered=sum(r["guarded_rank"] > 0 for r in rows),
                guarded_proto=sum(r["guarded_proto"] == 1 for r in rows),
                guarded_top=sum(r["guarded_rank"] == 1 for r in rows),
                guarded_gained=sum(r["guarded_rank"] == 1 and r["guarded_proto"] != 1 for r in rows),
                guarded_lost=sum(r["guarded_proto"] == 1 and r["guarded_rank"] != 1 for r in rows),
                shared=sum(r["shared"] for r in rows))


def study_stats(rows):
    recovered = [r for r in rows if r["study_witness"]]
    return dict(revised_top=sum(r["revised_rank"] == 1 for r in rows),
                revised_gains=sum(r["guarded_rank"] != 1 and r["revised_rank"] == 1 for r in rows),
                revised_losses=sum(r["guarded_rank"] == 1 and r["revised_rank"] != 1 for r in rows),
                endc_exact=sum(r["study_witness"][1] == r["gold"] for r in recovered),
                endc_paths=sum(r["study_witness"][1] != r["gold"] for r in recovered),
                study_covered=sum(r["study_rank"] > 0 for r in rows),
                study_top=sum(r["study_rank"] == 1 for r in rows),
                newly_answered=sum(not r["guarded_best"] and bool(r["study_best"]) for r in rows),
                newly_correct=sum(not r["guarded_best"] and r["study_rank"] == 1 for r in rows),
                tx_analogue_rows=sum(bool(r["tx_choices"]) for r in rows),
                tx_analogue_hits=sum(bool(r["tx_analogue"]) for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cards", type=Path, nargs="+", help="stock MBN files or RF directories")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tsv", type=Path, help="write leave-one-band-pair-out ranks")
    mode.add_argument("--remaining", type=Path, metavar="BUILD_DIR",
                      help="compare the unmasked study with an experimental all-target build from one RF directory")
    mode.add_argument("--explain", type=int, nargs=4, metavar=("PRIMARY", "RX1", "SECONDARY", "RX2"))
    args = parser.parse_args()
    if args.remaining:
        if len(args.cards) != 1 or not args.cards[0].is_dir():
            parser.error("--remaining needs one stock RF directory")
        print(json.dumps(remaining(args.cards[0].glob("rf_config_*_0_0.mbn"), args.remaining), indent=2))
        return
    groups = defaultdict(list)
    for number, source in enumerate(args.cards, 1):
        files = sorted(source.glob("rf_config_*_0_0.mbn")) if source.is_dir() else [source]
        if not files:
            parser.error(f"no RF cards in {source}")
        for path in files:
            card = read_card(path)
            p = Planner(card["raw"], card_cmn(card), holdout=bool(args.tsv))
            name = base_card_id(path)
            if args.explain:
                a, x, b, y = args.explain
                print(json.dumps(dict(source=number, card=name, **explain(p, (Role(a, x, True), Role(b, y, False))))))
            else:
                for r in holdout(p, name, number):
                    groups[r["group"]].append(r)
    if args.tsv:
        if not groups:
            parser.error("no eligible LTE pairs")
        with args.tsv.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=next(iter(groups.values()))[0], delimiter="\t")
            writer.writeheader()
            for group, rows in sorted(groups.items()):
                writer.writerows(rows)
                print(group, json.dumps(dict(**stats(rows), study_only=study_stats(rows))))


if __name__ == "__main__":
    main()
