"""Stock switch observations and counterexamples. No RF writes."""
import os
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace

import res_switch_requests as study


def value(i):
    return study.sb.pack([i] + [0] * 7)


class SwitchTests(unittest.TestCase):
    def test_full_setting_and_zero(self):
        self.assertEqual(study.scalar(bytes(8)), 0)
        self.assertEqual(study.scalar(bytes.fromhex("835400000000000000")), 0x2a03)
        a, b = (bytes.fromhex(s) for s in ("8f81c0ff0100000000000000", "8f81c4ff0100000000000000"))
        self.assertEqual(a[0], b[0])
        self.assertEqual((study.scalar(a), study.scalar(b)), (0x1ff0008f, 0x1ff1008f))
        for bad in (bytes(7), bytes(9), bytes(7) + b"\x01", b"\x80" + bytes(8)):
            with self.assertRaises(ValueError):
                study.scalar(bad)

    def test_or_is_lossy_only_when_different_profiles_are_present(self):
        self.assertEqual(study.collisions([{value(4), value(13)}, {value(13), value(4)}]), {})
        observed = [{value(4), value(13)}, {value(13)}, {value(1), value(13)}]
        self.assertEqual(study.collisions(observed), {"13": ["1+13", "13", "4+13"]})

    def test_same_chain_is_not_the_same_as_same_lna(self):
        cm = SimpleNamespace(
            inner=[(47, 2, struct.pack("<HHH", 157, 299, 802), None),
                   (51, 2, struct.pack("<6H", 221, 802, 2, 223, 802, 1), None)],
            paths=[221, 223, 299, 802],
            record42=lambda q: [0] * 4 + [16 if q == 802 else 1])
        port = (63, 13)
        paths = {q: (9, {(74, 13)}, {port: value(24)}) for q in cm.paths}
        paths[221] = (9, {(72, 11)}, {port: value(4)})
        paths[223] = (8, {(74, 13)}, {port: value(13)})
        p = SimpleNamespace(paths=paths, card=SimpleNamespace(r31=[], r61=[]))
        counts, rows, _ = study.paired_tables(cm, p)
        self.assertEqual(counts["overlap_agrees"], 2)
        self.assertFalse(rows[221, 802]["shared_lna"])
        self.assertTrue(rows[223, 802]["shared_lna"])
        self.assertEqual(counts["same_chain_2"], 1)

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_two_generations(self):
        r = study.survey([Path(os.environ["RF13"]), Path(os.environ["RF15"])])
        self.assertEqual(r["cards"], 104)
        e, pairs, counts = r["elements"], r["pairs"], r["counts"]
        self.assertEqual((e["elements"], e["bytes_8"], e["bytes_9"], e["bytes_12"]),
                         (61921, 50196, 7432, 4293))
        self.assertEqual((e["002b_elements"], e["comparable"], e["low_bits_match"]), (2457, 2452, 2452))
        self.assertEqual((e["single_slot_groups"], e["upper_groups"]), (468, 469))
        self.assertEqual(sum(len(row["exceptions"]) for row in r["rows"]), 5)
        self.assertEqual((pairs["links"], pairs["same_chain_to_16"], pairs["in_stock_resources"]), (2223, 2223, 0))
        self.assertEqual((pairs["pairs"], pairs["mode_1"], pairs["mode_2"]), (9427, 4789, 4638))
        self.assertEqual(pairs["overlap_agrees"], pairs["pairs"])
        self.assertEqual(pairs["mapped_47"], pairs["pairs"])
        self.assertEqual(pairs["same_chain_2"], 291)
        self.assertEqual((counts["first_4"], counts["first_13"]), (16207, 5814))
        self.assertEqual(counts["041d_upper_mixed_rx"], 100053)
        self.assertEqual(counts["041d_upper_shared_lna"], 0)
        self.assertEqual(counts["0082_second_shared_rx"], 38657)
        self.assertEqual(counts["0082_second_mixed"], 16)
        self.assertEqual(counts["0082_second_mixed_rx"], 0)
        self.assertEqual((counts["0055_only_shared_rx"], counts["0055_only_mixed_rx"]), (211, 0))
        self.assertEqual(counts["002b_third_mixed_rx"], 2)
        self.assertEqual(counts["002b_third_shared_lna"], 2)
        self.assertEqual(r["shapes"]["(3, 4, 4)"], 9)
        cards = {(row["source"], row["card"]): row for row in r["rows"]}
        for key, total, expected in [((1, "0542"), 495, "11+12"), ((2, "0305"), 390, "0+2")]:
            row = cards[key]
            target = row["target"]
            self.assertEqual(target["counts"]["tested"], total)
            self.assertEqual(target["controls"][0]["states"], {expected: total})
            self.assertEqual(target["counts"]["linked_to_16"], 0)
            ctrl = next(c for c in row["controls"] if c["label"] == "041d_upper")
            self.assertTrue({"13", "4+13", "1+13"} <= set(ctrl["or_collisions"]["13"]))
            self.assertEqual(len(row["reversed_pairs"]), 2)
            for witness in row["reversed_pairs"]:
                self.assertEqual(witness["forward"]["order"], (4, 13))
                self.assertEqual(witness["reverse"]["order"], (13, 4))
        self.assertIn((221, 299), [w["paths"] for w in cards[2, "0305"]["reversed_pairs"]])
        self.assertEqual(cards[1, "0542"]["target"]["shapes"], {"(3, 4, 4)": 495})
        self.assertEqual([x["mode"] for x in cards[2, "0305"]["target"]["mode_examples"]], [2, 1])
