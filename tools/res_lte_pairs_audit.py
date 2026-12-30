#!/usr/bin/env python3
"""Hold out LTE band pairs, or explain a specific ordered request without writing a card."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

from res_lte_pairs import Planner, Role, mixed, overlap, pair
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
    return dict(pairs=len(options), blockers=dict(sorted(problems.items())), examples=examples, candidates=rows)


def position(ids, gold):
    return ids.index(gold) + 1 if gold in ids else 0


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
    for ix, keys, gold in p.examples:
        bands = tuple(k.band for k in keys)
        rx = tuple(k.rx for k in keys)
        hidden = p.masked[pair(*bands)]

        def count(*key):
            return p.counts[key] - hidden[key]

        old, proto, reranked = historical(p, keys, count)
        options = p.candidates(keys)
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
                   shared=bool(target and target.shared))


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cards", type=Path, nargs="+", help="stock MBN files or RF directories")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tsv", type=Path, help="write leave-one-band-pair-out ranks")
    mode.add_argument("--explain", type=int, nargs=4, metavar=("PRIMARY", "RX1", "SECONDARY", "RX2"))
    args = parser.parse_args()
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
                print(group, json.dumps(stats(rows)))


if __name__ == "__main__":
    main()
