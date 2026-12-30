"""Experimental LTE A+A routing on the unmodified base card's 5.31 resources.

A candidate is a pair of existing indices. Enumerating the Cartesian product is
exhaustive for this model. A ranking is a guess about allocation, never evidence
that an untested switch state works. Only Planner.pick is used by the generator.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations, product
from typing import NamedTuple

import res_endc as rf
import rf_descriptor as rd
from res_subband import Cmn, LTE


class Role(NamedTuple):
    band: int
    rx: int
    ul: bool


def role(d):
    return Role(rd.band(d), rd.rx_layers(d), rd.has_ul(d))


def eligible(ds):
    if len(ds) != 2 or rd.band(ds[0]) == rd.band(ds[1]):
        return False
    for d, ul in zip(ds, (True, False)):
        if (rd.tech(d) != rd.LTE_TECH or rd.rx_layers(d) not in (2, 4)
                or rd.dl_class(d) != 1 or rd.has_ul(d) != ul or rd.ul_class(d) != int(ul)):
            return False
    return True


def pair(a, b):
    return (a, b) if a <= b else (b, a)


def mixed(left, right, *, directional=False):
    # A port may occur on several paths of one resource. Keep every setting, including zero.
    out = set()
    for (port, a), (key, b) in product(left, right):
        if port == key and a != b:
            x, y = (a, b) if directional else pair(a, b)
            out.add((port, x, y))
    return out


@dataclass(frozen=True)
class Resource:
    index: int
    values: tuple
    rx: tuple
    tx: tuple
    chains: tuple
    inputs: tuple
    receivers: frozenset
    switches: frozenset
    tx_switches: frozenset
    codes: frozenset
    valid: bool

    @property
    def paths(self):
        return self.rx + self.tx

    @property
    def pattern(self):
        return self.values[1] & 15, self.chains[:2]

    @property
    def tail(self):
        # Opaque bytes, used only for equality in ranking.
        return self.values[16:]


def resource(index, values, paths, codes):
    rx, tx = tuple(rf.rx_paths(values)), tuple(rf.tx_paths(values))
    chains = tuple(paths[p][0] for p in rx)
    inputs = tuple(paths[p][1] for p in rx)
    ports = [port for group in inputs for port in group]
    receivers = frozenset(rf.resource_receivers(values))
    valid = (len(rx) in (2, 4) and len(set(rx + tx)) == len(rx + tx)
             and None not in chains and len(set(chains)) == len(rx)
             and all(inputs) and len(set(ports)) == len(ports)
             and all(paths[p][3] for p in tx)
             and sum(x < 256 for x in receivers) == len(rx) // 2
             and any(x >= 256 for x in receivers))

    def settings(seq):
        return frozenset(item for p in seq for item in paths[p][2].items())

    common = frozenset.intersection(*(codes[p] for p in rx + tx)) if rx else frozenset()
    return Resource(index, values, rx, tx, chains, inputs, receivers, settings(rx), settings(tx), common, valid)


def overlap(a, b):
    """Return independent claims. A CMN receive chain isn't a RES receiver or PLL."""
    issues = set()
    if a.receivers & b.receivers:
        issues.add("receiver/pll")
    if set(a.paths) & set(b.paths):
        issues.add("path")
    if set(a.chains) & set(b.chains):
        issues.add("chain")
    if any(p & q for p in a.inputs for q in b.inputs):
        issues.add("lna")
    return issues


def shared_secondary(a, b):
    """Only RX1 of two 2RX resources can coincide. A separate joint witness is still required."""
    if len(a.rx) != 2 or len(b.rx) != 2:
        return False
    common = {a.rx[1]} if a.rx[1] == b.rx[1] else set()
    return (not a.receivers & b.receivers
            and a.chains[1] == b.chains[1] and a.inputs[1] == b.inputs[1]
            and a.chains[0] != b.chains[0] and not a.inputs[0] & b.inputs[0]
            and set(a.paths) & set(b.paths) == common
            and not mixed(a.switches, b.switches)
            and not mixed(a.tx_switches, b.switches))


@dataclass(frozen=True)
class Candidate:
    ids: tuple
    rank: tuple
    issues: frozenset
    unknown: frozenset
    shared: bool

    @property
    def accepted(self):
        return not self.issues and not self.unknown


def refusal(options):
    """Explain a blocked request without treating absence of a precedent as a hardware limit."""
    if not options:
        return "no matching stock resource pair"
    clean = [c for c in options if not c.issues]
    if not clean:
        return "no pair clears " + ", ".join(sorted(set().union(*(c.issues for c in options))))
    best = min(clean, key=lambda c: len(c.unknown))
    ports = [f"{kind} {d}/{p} ({a.hex()}, {b.hex()})" for kind, (d, p), a, b in sorted(best.unknown)]
    return f"pair {best.ids} lacks joint switch evidence for " + ", ".join(ports)


class Planner:
    def __init__(self, raw, cmn, *, holdout=False):
        self.card = card = rf.Card(raw)
        self.paths = rf.cmn_paths(cmn, include_device49=True, full_settings=True)
        cm = Cmn(cmn)
        codes = {p: frozenset(n for tech, n, _ in cm.bands(p) if tech == LTE) for p in cm.paths}
        self.resources = [resource(i, v, self.paths, codes) for i, v in enumerate(card.r31)]
        self.single = {}
        self.by_band = defaultdict(set)
        self.examples = []
        self.counts = Counter()
        self.masked = defaultdict(Counter) if holdout else None
        self.witnesses = set()
        rows = []
        for field, table in card.rows.items():
            for ix, row in enumerate(table):
                nodes = [card.mappings[n] for n in row[:-1]]
                ds = tuple(card.descriptors[d] for d, _ in nodes)
                if field in rf.ENDC_FIELDS:
                    self._witnesses(ds, nodes)
                    continue
                if field not in rf.LTE_FIELDS:
                    continue
                parts = tuple((role(d), self.resources[i]) for d, (_, i) in zip(ds, nodes))
                valid_pair = field == 38 and eligible(ds) and all(
                    k.rx == len(v.rx) and k.ul == bool(v.tx) for k, v in parts)
                if valid_pair:
                    self.examples.append((ix, tuple(k for k, _ in parts), tuple(v.index for _, v in parts)))
                if field == 36:
                    k, v = parts[0]
                    self.single.setdefault(k.band, set()).add(v)
                rows.append((parts, valid_pair))

        self.profile = {band: frozenset((v.pattern, v.tail) for v in vs) for band, vs in self.single.items()}
        for parts, valid_pair in rows:
            features = self._features(parts, valid_pair)
            self.counts.update(features)
            if holdout:
                # Subtract the entire row, even the other components of a 3–5 CC row.
                for bands in combinations(sorted({k.band for k, _ in parts}), 2):
                    self.masked[bands].update(features)

    def _witnesses(self, ds, nodes):
        # An EN-DC row has to name both LTE indices simultaneously in the same UL direction.
        # NR paths that merely look alike, or separate occurrences, cannot authorize sharing.
        lte = [i for i, d in enumerate(ds) if rd.tech(d) == rd.LTE_TECH]
        for i, j in combinations(lte, 2):
            if not rd.has_ul(ds[i]):
                i, j = j, i
            if eligible((ds[i], ds[j])):
                self.witnesses.add(((role(ds[i]), role(ds[j])), (nodes[i][1], nodes[j][1])))

    def _features(self, parts, valid_pair):
        f = Counter()
        for k, v in parts:
            if k.rx == len(v.rx) and k.ul == bool(v.tx):
                self.by_band[k.band].add(v)
                f["observed", k.band, v.index] += 1
                f["use", k, v.index] += 1
                if k.ul:
                    f["tx", k.band, v.tx] += 1
        for (ka, a), (kb, b) in combinations(parts, 2):
            if ka.band == kb.band:
                continue
            for p, q in product(a.paths, b.paths):
                f["path", pair(p, q)] += 1
            for diff in mixed(a.switches, b.switches):
                f["rx", diff] += 1
                if self.masked is not None and diff[1][0] != diff[2][0]:
                    f["port", diff[0]] += 1
            for left, right in ((a, b), (b, a)):
                for diff in mixed(left.tx_switches, right.switches, directional=True):
                    f["tx/rx", diff] += 1
        if valid_pair:
            keys, values = zip(*parts)
            context, pattern, tails = self._patterns(keys, values)
            f["context", context, pattern, tails] += 1
            f["pattern", pattern] += 1
            f["layers", pattern, tuple(k.rx for k in keys)] += 1
            for k, v in parts:
                f["role", k, v.pattern] += 1
                f["freq", k, v.index] += 1
        return f

    def _patterns(self, keys, values):
        return (tuple(self.profile.get(k.band) for k in keys),
                tuple(v.pattern for v in values), tuple(v.tail for v in values))

    def _pool(self, key, count):
        vs = self.single.get(key.band)
        if not vs:
            # A downlink-only band (e.g. B32) can lack a single-carrier row. Do not guess band - 1.
            vs = [v for v in self.by_band.get(key.band, ()) if count("observed", key.band, v.index)]
        if not vs:
            return []
        codes = frozenset.intersection(*(v.codes for v in vs))
        if not codes or (key.band not in self.single and len(codes) != 1):
            return []
        return [v for v in self.resources if v.valid and len(v.rx) == key.rx and bool(v.tx) == key.ul
                and codes <= v.codes]

    def _rank(self, keys, values, count):
        a, b = values
        context, pattern, tails = self._patterns(keys, values)
        unseen = sum(not count("path", pair(p, q)) for p, q in product(a.paths, b.paths))
        # A match in a comparable single-carrier context is one vote, regardless of duplicate rows.
        return (not count("context", context, pattern, tails),
                -count("pattern", pattern), -count("layers", pattern, tuple(k.rx for k in keys)),
                -sum(count("role", k, v.pattern) for k, v in zip(keys, values)),
                -sum(count("freq", k, v.index) for k, v in zip(keys, values)),
                unseen, -sum(count("use", k, v.index) for k, v in zip(keys, values)),
                (a.index, b.index))

    def candidates(self, keys):
        """All structurally mapped pairs, including blocked ones for offline diagnosis."""
        left, right = keys
        if not left.ul or right.ul or left.band == right.band:
            return []
        hidden = self.masked[pair(left.band, right.band)] if self.masked is not None else Counter()

        def count(*key):
            return self.counts[key] - hidden[key]

        out = []
        for a, b in product(*(self._pool(k, count) for k in keys)):
            ids = a.index, b.index
            issues = overlap(a, b)
            shared = bool(issues and (keys, ids) in self.witnesses and shared_secondary(a, b))
            if shared:
                issues -= {"chain", "lna", "path"}
            if not shared and not count("tx", left.band, a.tx):
                issues.add("tx")
            unknown = set()
            for kind, settings in (("rx", a.switches), ("tx/rx", a.tx_switches)):
                for diff in mixed(settings, b.switches, directional=kind == "tx/rx"):
                    if not count(kind, diff):
                        unknown.add((kind, *diff))
            out.append(Candidate(ids, self._rank(keys, (a, b), count),
                                 frozenset(issues), frozenset(unknown), shared))
        return sorted(out, key=lambda x: x.rank)

    def pick(self, descriptors):
        if not eligible(descriptors):
            return None, None
        options = self.candidates(tuple(map(role, descriptors)))
        for option in options:
            if option.accepted:
                return option, None
        return None, refusal(options)
