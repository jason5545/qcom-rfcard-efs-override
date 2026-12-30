"""Test CMN indices, positive controls and unresolved fourth branches without writing RF data."""
import os
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace

import res_dual4rx_branches as study


class BranchTests(unittest.TestCase):
    def test_auxiliary_indices_retain_order_zero_and_repeats(self):
        words = [0] * 7 + [0x0c00, 0xff0c]
        self.assertEqual(study.links(words, {0: [], 12: []}), (0, 12, 12))
        with self.assertRaises(ValueError):
            study.links(words, {12: []})
        self.assertEqual(study.links([0] * 7 + [65535, 65535], {}), ())

    def test_path_pair_table_is_not_a_one_byte_index_or_a_permission(self):
        paths = {227, 307}
        self.assertIsNone(study.path_pairs([], paths))
        table = [(22, 2, struct.pack("<HH", 227, 307), None)]
        self.assertEqual(study.path_pairs(table, paths), {(227, 307)})
        for malformed in (b"\x01", struct.pack("<HH", 227, 51), table[0][2] * 2):
            with self.assertRaises(ValueError):
                study.path_pairs([(22, 2, malformed, None)], paths)
        port = (52, 19)
        p = SimpleNamespace(paths={227: (1, (), {port: bytes([2]) + bytes(7)}),
                                   307: (2, (), {port: bytes(8)})}, counts={})
        x, y = (SimpleNamespace(paths=(q,), tx=()) for q in (227, 307))
        gaps, requests, absent = study.evaluate(p, x, y, {(227, 307)})
        self.assertEqual((requests, absent), ([(227, 307)], []))
        self.assertEqual(gaps, [(227, 307, "rx", port, "0200000000000000", "0000000000000000")])

    def test_single_change_preserves_control_identity_and_every_other_setting(self):
        switch = (1, 61, 2)
        pin = (13, 70, 3)
        dev = (32, 0x3c6, 0x82, 0, 14, 14)
        devices = {switch: dev, (1, 62, 3): dev}
        chains = {131: [(pin, b"lna", None), (switch, bytes(8), None)],
                  149: [(pin, b"lna", None), (switch, bytes([3]) + bytes(7), None)]}
        cm = SimpleNamespace(record42=lambda q: [0] * 7, chain=lambda q: (2, chains[q]))
        self.assertEqual(study.alternate(cm, devices, 131, 149), study.QORVO)
        self.assertIsNone(study.alternate(cm, devices, 149, 131))
        devices[switch] = (32, 0x3c6, 0x82, 2, 14, 14)
        self.assertEqual(study.alternate(cm, devices, 131, 149), study.REVISION_2)
        chains[149][0] = (pin, b"other", None)
        self.assertIsNone(study.alternate(cm, devices, 131, 149))
        chains[149][0] = chains[131][0]
        chains[149][1] = (switch, bytes([3]) + bytes(6) + b"\x01", None)
        self.assertIsNone(study.alternate(cm, devices, 131, 149))

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_firmware(self):
        a, b = study.survey([Path(os.environ["RF13"]), Path(os.environ["RF15"])])
        self.assertEqual([a["cards"], b["cards"]], [43, 61])
        rows = {row["card"]: row for g in (a, b) for row in g["rows"] if "search" in row}
        totals = a["totals"] + b["totals"]
        b41 = a["b41"] + b["b41"]
        self.assertEqual((totals["paths"], totals["tracker"], totals["referenced"]), (30436, 7826, 7826))
        self.assertEqual((totals["linked_rx"], totals["tracker_mismatch"]), (0, 0))
        stages = ("rows", "direct", "dual_tx", "alternate", "revision_2", "revision_2_supported")
        self.assertEqual([totals[k] for k in stages], [33, 18, 25, 33, 33, 33])
        self.assertEqual([b41[k] for k in stages], [44, 24, 31, 40, 44, 33])
        self.assertEqual(b41["revision_2_listed_only"], 2)
        self.assertEqual([a["totals"]["with_22"], b["totals"]["with_22"]], [0, 61])
        self.assertEqual(b["totals"]["target_covered"], 27)
        self.assertGreater(b["totals"]["stock_mixed"], b["totals"]["stock_listed"])
        for card, expected, required in (("0542", 495, {(62, 19), (63, 24)}), ("0305", 390, {(52, 19)})):
            report = rows[card]["including_stock"]
            self.assertEqual(report["tested"], expected)
            self.assertEqual({k for k, hits in report["ports"] if hits == expected}, required)
            self.assertEqual(report["missing"][0], 0)
            for branch in rows[card]["peers"]:
                for group in branch["matches"]:
                    if group["same_lna"] and group["state"] is not None:
                        self.assertEqual(group["state"], branch["needed"])
        self.assertEqual(rows["0542"]["including_stock"]["missing"][2], 13)
        target = rows["0305"]
        self.assertEqual(target["including_stock"]["unlisted_gap"], 390)
        self.assertIn(((227, 307),), target["including_stock"]["nearest_paths"])
        self.assertEqual([(u["port"], u["bus"], u["direct_rx"], u["linked_tx"]) for u in target["links"]["units"]],
                         [((52, 0), 0x21, 0, 76), ((52, 19), 0x23, 70, 0)])
        self.assertEqual(target["tx_aux"][0]["indices"], (12,) * 4)
        self.assertEqual(target["links"]["units"][1]["states"], {"0": 8, "1": 6, "2": 48, "3": 8})
