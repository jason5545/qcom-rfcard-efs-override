"""Offline counterfactuals. These never change Planner.pick or authorize an RF route."""
from collections import Counter, defaultdict
from itertools import permutations

import res_endc as rf
import rf_descriptor as rd
from res_lte_pairs import pair, role


class Study:
    def __init__(self, planner):
        self.p = planner
        self.support = Counter()
        self.mask = defaultdict(Counter)
        self.endc = defaultdict(dict)
        self.branch_rows = defaultdict(dict)
        for ix, keys, (i, j) in planner.examples:
            feature = self._tail(keys[0], i, planner.resources[j])
            self.support[feature] += 1
            self.mask[pair(keys[0].band, keys[1].band)][feature] += 1
            for shape in self._branches(keys[0], i):
                self.branch_rows[keys[1], j, shape].setdefault(keys[0].band, (ix, i))
        card = planner.card
        for field in rf.ENDC_FIELDS:
            for ix, row in enumerate(card.rows.get(field, ())):
                parts = []
                for node in row[:-1]:
                    di, i = card.mappings[node]
                    d = card.descriptors[di]
                    if rd.tech(d) != rd.LTE_TECH or rd.dl_class(d) != 1:
                        continue
                    k, v = role(d), planner.resources[i]
                    if v.valid and k.rx == len(v.rx) and k.ul == bool(v.tx) and rd.ul_class(d) == int(k.ul):
                        parts.append((k, i))
                for (a, i), (b, j) in permutations(parts, 2):
                    if a.band != b.band and a.ul and not b.ul:
                        self.endc[a.band, b.band].setdefault((i, j), (field, ix))

    @staticmethod
    def _tail(primary, index, secondary):
        return primary, index, secondary.pattern[0], secondary.tail

    def _branches(self, primary, i):
        """One TX and its two RX paths taken from the same side of a stock dual-TX single-band resource."""
        v = self.p.resources[i]
        if not v.valid or len(v.tx) != 1 or len(v.rx) != 2:
            return
        for single in sorted(self.p.single.get(primary.band, ()), key=lambda r: r.index):
            if not single.valid or len(single.rx) != 4 or len(single.tx) != 2 or v.tx[0] not in single.tx:
                continue
            branch = single.tx.index(v.tx[0])
            if single.rx[2 * branch:2 * branch + 2] != v.rx:
                continue
            trackers = tuple(self.p.paths[p][3] for p in single.tx)
            yield branch, trackers, v.chains, v.inputs, v.values[:2], v.tail

    def analogy(self, keys, candidate):
        """An analogue is weaker than observing the TX tuple itself. Never mix it with EN-DC evidence."""
        if candidate.issues != {"tx"} or candidate.unknown:
            return None
        a, b = keys
        i, j = candidate.ids
        for shape in self._branches(a, i):
            for band, (ix, other) in self.branch_rows.get((b, j, shape), {}).items():
                # A different primary with the same secondary cannot contain the held-out band pair.
                if band != a.band:
                    return band, ix, (other, j)
        return None

    def rerank(self, keys, options):
        """Promote one existing candidate. No change to the set of eligible pairs."""
        if not options:
            return []
        resources = self.p.resources
        best = options[0]
        general = min(options, key=lambda c: c.rank[1:])
        # A lone pattern in a similar context should not switch the primary radio away
        # from a repeatedly observed pattern. Keep the context vote for the secondary.
        def radio(c):
            return resources[c.ids[0]].values[:-2]

        if best.rank[1] == -1 and general.rank[1] < -1 and radio(best) != radio(general):
            best = general

        # Only distinguish variants that differ in the primary's two opaque tail values.
        # Ask which exact resource this primary used with the same secondary PLL and tail.
        a, b = keys
        hidden = self.mask[pair(a.band, b.band)] if self.p.masked is not None else Counter()
        secondary = resources[best.ids[1]]

        def supported(c):
            feature = self._tail(a, c.ids[0], secondary)
            return self.support[feature] > hidden[feature]

        if not supported(best):
            best = next((c for c in options if c.ids[1] == best.ids[1] and radio(c) == radio(best)
                         and supported(c)), best)
        return [best] + [c for c in options if c is not best]

    def witness(self, keys, candidate):
        """Require the actual paths for all unresolved switches in ONE pair of LTE components in EN-DC."""
        if candidate.accepted or candidate.issues - {"tx"}:
            return None
        a, b = keys
        rows = self.endc.get((a.band, b.band))
        if not rows:
            return None
        left, right = (self.p.resources[i] for i in candidate.ids)
        need_left, need_right = set(), set()
        for kind, port, x, y in candidate.unknown:
            def touches(p):
                return self.p.paths[p][2].get(port) in (x, y)

            if kind == "rx":
                need_left.update(p for p in left.rx if touches(p))
            need_right.update(p for p in right.rx if touches(p))
        # Keep the entire ordered TX tuple, even for a conflict confined to RX.
        if candidate.ids in rows:
            return rows[candidate.ids], candidate.ids
        for (i, j), source in rows.items():
            u, v = self.p.resources[i], self.p.resources[j]
            if u.tx == left.tx and need_left.issubset(u.rx) and need_right.issubset(v.rx):
                return source, (i, j)
        return None

    def compare(self, keys, options):
        current = [c for c in options if c.accepted]
        revised = self.rerank(keys, current)
        # Keep existing choices ahead of hypotheses supported only by cross-table evidence.
        other = {c.ids: w for c in options if (w := self.witness(keys, c)) is not None}
        combined = revised + self.rerank(keys, [c for c in options if c.ids in other])
        analogues = {c.ids: w for c in options if c.ids not in other and (w := self.analogy(keys, c)) is not None}
        return [c.ids for c in revised], [c.ids for c in combined], other, analogues
