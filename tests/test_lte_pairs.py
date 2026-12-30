"""Small fixtures, no firmware or solver required."""
import struct
import unittest
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import res_endc as rf
import res_lte_pairs as pairs
import res_twca_routes as routes
from res_lte_pair_study import Study
from res_lte_pairs import Role


def descriptor(band, ul, rx=2):
    return struct.pack("<HBBBBHHBB", band * 4 + 2 * ul, rx * 8 + 2, 8 + ul, 0, 0, 200 * ul, 200, ul, 1)


def var(n, v):
    return rf.encode_varint(n << 3) + rf.encode_varint(v)


def blob(n, data):
    return rf.encode_varint(n << 3 | 2) + rf.encode_varint(len(data)) + data


def make_resource(i, band, rx, tx, chains, pll):
    values = [0xf3 + 2 * pll, 0xf3 + pll] + [255] * 16
    paths = {}
    for j, (p, chain) in enumerate(zip(rx, chains)):
        rf.set_slot_path(values, 2 + j * 2, p)
        paths[p] = (chain, frozenset({(77, chain)}), {}, frozenset())
    for j, p in enumerate(tx):
        rf.set_slot_path(values, 10 + j * 2, p)
        paths[p] = (None, frozenset(), {}, frozenset({(45, 1)}))
    return pairs.resource(i, tuple(values), paths, {p: frozenset({band - 1}) for p in paths})


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.keys = (Role(20, 2, True), Role(28, 2, False))
        self.a = make_resource(0, 20, [10, 11], [12], [20, 6], 0)
        self.b = make_resource(1, 28, [300, 306], [], [19, 7], 1)
        self.p = p = pairs.Planner.__new__(pairs.Planner)
        p.resources = [self.a, self.b]
        p.single = {20: {self.a}, 28: {self.b}}
        p.profile = {}
        p.witnesses = set()
        p.counts = Counter({("tx", 20, (12,)): 1})
        p.masked = None
        p.by_band = {}

    def option(self):
        c, = self.p.candidates(self.keys)
        return c

    def test_cmn_decoding_preserves_defaults_and_zero(self):
        paths = blob(31, blob(2, var(1, 228)) + blob(2, var(1, 306)))

        def chain(device, value):
            rx = blob(2, var(2, device) + blob(4, bytes([value])))
            switch = blob(2, var(1, 1) + var(2, 52) + var(3, 19) + blob(4, bytes(8)))
            return blob(44, rx + switch)

        raw = blob(1, paths + chain(48, 2) + chain(49, 1))
        old = rf.cmn_paths(raw)
        self.assertEqual((old[228][0], old[306][0], old[306][2][52, 19]), (2, None, 0))
        new = rf.cmn_paths(raw, include_device49=True, full_settings=True)
        self.assertEqual((new[228][0], new[306][0], new[306][2][52, 19]), (2, 1, bytes(8)))
        self.assertEqual(self.b.rx, (300, 306))

    def test_only_lte_a_a_single_uplink(self):
        a, b = descriptor(20, True), descriptor(28, False, 4)
        self.assertTrue(pairs.eligible((a, b)))
        for ds in ((a,), (a, b, b), (a, descriptor(20, False)), (b, a), (a, descriptor(28, True)),
                   (a[:-2] + bytes([3, 1]), b), (a, b[:-1] + bytes([3])), (a, b[:2] + b"'" + b[3:])):
            self.assertFalse(pairs.eligible(ds))

    def test_distinct_paths_new_combination_and_pll(self):
        self.assertTrue(self.option().accepted)
        self.p.resources[1] = replace(self.b, receivers=frozenset({5, 259}))
        self.assertIn("receiver/pll", self.option().issues)
        self.p.resources[1] = replace(self.b, receivers=frozenset({3, 260}))
        self.assertIn("receiver/pll", self.option().issues)

    def test_same_port_another_setting_or_truncated_payload_is_insufficient(self):
        port = (52, 19)
        x, y, z = bytes(8), bytes([2, 1]), bytes([2, 2])
        self.p.resources[0] = replace(self.a, switches=frozenset({(port, x)}))
        self.p.resources[1] = replace(self.b, switches=frozenset({(port, y)}))
        self.p.counts["rx", (port, x, z)] = 3
        self.assertFalse(self.option().accepted)
        self.p.counts["rx", (port, x, y)] = 1
        self.assertTrue(self.option().accepted)
        self.p.resources[0] = replace(self.a, tx_switches=frozenset({(port, x)}))
        self.p.counts["tx/rx", (port, y, x)] = 1
        self.assertFalse(self.option().accepted)
        self.p.counts["tx/rx", (port, x, y)] = 1
        self.assertTrue(self.option().accepted)

    def test_only_joint_2rx_secondary_can_be_shared(self):
        for last in (11, 306):
            other = make_resource(1, 28, [300, last], [], [19, 6], 1)
            self.p.resources[1] = other
            self.p.witnesses = {(self.keys, (1, 0))}
            self.assertFalse(self.option().accepted)
            self.p.witnesses.add((self.keys, (0, 1)))
            self.assertTrue(self.option().shared)
            self.assertTrue(self.option().accepted)
            for change in (dict(chains=(20, 6)), dict(receivers=self.a.receivers),
                           dict(inputs=self.a.inputs), dict(rx=(12, last))):
                self.p.resources[1] = replace(other, **change)
                self.assertFalse(self.option().accepted)

    def test_cross_table_switches_need_one_joint_witness(self):
        x, y = bytes(8), bytes([2]) + bytes(7)
        ports = (52, 19), (62, 3)
        self.p.paths = {p: (None, None, {port: state}, None)
                        for port, left, right in zip(ports, self.a.rx, self.b.rx)
                        for p, state in ((left, x), (right, y))}
        c = replace(self.option(), unknown=frozenset(("rx", port, x, y) for port in ports))
        self.p.resources.extend([replace(self.a, rx=(10, 55)), replace(self.a, rx=(56, 11)),
                                 replace(self.a, tx=(99,)), replace(self.a, index=5)])
        study = Study.__new__(Study)
        study.p = self.p
        study.endc = {(20, 28): {(2, 1): (102, 0), (3, 1): (102, 1), (4, 1): (102, 2)}}
        self.assertIsNone(study.witness(self.keys, c))
        study.endc[20, 28][5, 1] = (102, 3)
        self.assertEqual(study.witness(self.keys, c), ((102, 3), (5, 1)))
        self.assertFalse(c.accepted)
        for issue in ("lna", "chain", "path", "receiver/pll"):
            self.assertIsNone(study.witness(self.keys, replace(c, issues={issue})))

    def test_hidden_uplink_and_ambiguous_secondary(self):
        self.p.masked = {(20, 28): self.p.counts.copy()}
        self.assertIn("tx", self.option().issues)
        del self.p.single[28]
        self.p.by_band[28] = {self.b}
        self.assertFalse(self.p.candidates(self.keys))
        self.p.counts["observed", 28, 1] = 1
        self.assertTrue(self.p.candidates(self.keys))
        self.p.by_band[28] = {replace(self.b, codes=frozenset({27, 31}))}
        self.assertFalse(self.p.candidates(self.keys))

    def test_original_donor_survives_lowering_and_is_added_once(self):
        ds = [descriptor(20, True, 4), descriptor(28, False)]
        record = bytearray(50)
        struct.pack_into("<HBBBBB", record, 2, 20, 1, 3, 1, 1, 2)
        struct.pack_into("<HBBBBB", record, 10, 28, 1, 2, 0, 0, 0)
        sig = tuple(sorted(map(routes.descriptor_signature, ds)))
        lowered, lowered_ds = routes.lower_record(record, ds, [0])
        m = dict(field=38, status="unique", donor_row=0, donor_rows={38: [(0, 1, 8191)]},
                 donor_record=bytes(record), donor_mappings=[(0, 0), (1, 1)], donor_descriptors=ds,
                 descriptors=lowered_ds, signature=sig, record=lowered, lowered=[20])
        choice = pairs.Candidate((2, 3), (), frozenset(), frozenset(), False)
        planner = SimpleNamespace(card=SimpleNamespace(rows={}), pick=lambda d: (choice, None))
        matches = [m]
        taken = {lowered}
        added = routes.supplement_pairs(planner, [m, m], matches, taken, {(1, 1): 2}, {})
        self.assertEqual(len(added), 1)
        self.assertEqual((added[0]["record"], added[0]["descriptors"]), (bytes(record), ds))
        self.assertEqual(matches[0]["record"], lowered)
        self.assertFalse(routes.supplement_pairs(planner, [m], matches, set(), {(1, 1): 2}, {}))
