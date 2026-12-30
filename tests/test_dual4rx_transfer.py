"""Counterexamples from stock B3+B41 rows and single-041d B3+B38 reconstructions."""
import os
import unittest
from pathlib import Path

from res_dual4rx_transfer import joint_support, mixed_sets, survey


class TransferTests(unittest.TestCase):
    def test_separate_rows_cannot_stand_in_for_one_joint_observation(self):
        first = ((62, 3), frozenset({bytes([4]), bytes([13])}))
        second = ((52, 2), frozenset({bytes([3]), bytes([15]), bytes([22])}))
        existing = {first: {(38, 2), (102, 1)}, second: {(102, 2)}}
        self.assertEqual(joint_support({first, second}, existing), [])
        existing[second].add((38, 2))
        self.assertEqual(joint_support({first, second}, existing), [(38, 2)])
        self.assertEqual(joint_support(set(), existing), [])
        self.assertEqual(joint_support({((62, 3), frozenset({bytes([4]), bytes([9])}))}, existing), [])

    def test_full_payload_and_tx_are_retained(self):
        v = (243, 243, 44, 1, 45, 1, 255, 255, 255, 255, 46, 1, 255, 255, 255, 255, 74, 30)
        port = (52, 25)
        settings = {300: {port: b"\x8f\x81\xc4"}, 301: {}, 302: {port: b"\x8f\x81\xc0"}}
        self.assertEqual(mixed_sets([v], settings), {(port, frozenset(settings[p][port] for p in (300, 302)))})

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_stock_and_replay_are_separate(self):
        result = survey([Path(os.environ["RF13"]), Path(os.environ["RF15"])])
        self.assertEqual([result[k] for k in ("cards", "stock", "replayed", "joint")], [104, 33, 14, 6])
        rows = {(r["source"], r["card"]): r for r in result["rows"]}
        self.assertEqual(len(rows), 104)
        successes = {k: r for k, r in rows.items() if "replay" in r}
        joint = {k for k, r in successes.items() if r["joint_candidates"]}
        self.assertEqual(joint, {(1, "0560"), (1, "0562"), (1, "0564"), (1, "0566"), (2, "0320"), (2, "0321")})
        for k, row in successes.items():
            replay = row["replay"]
            self.assertFalse(row["stock"])
            self.assertEqual(row["instances"], 1)
            self.assertEqual(replay["field4_links"], [True, True])
            self.assertEqual(replay["after"], replay["before"] + 1)
            self.assertEqual(replay["synthetic"], int(k in joint))
            self.assertEqual(replay["profile_041d_matches"], replay["simultaneous"])
            if k in joint:
                self.assertTrue(row["b41"])
                self.assertTrue(replay["witness_bands"])
                self.assertTrue(all(pair == ["B3", "B41"] for pair in replay["witness_bands"]))
            else:
                self.assertFalse(replay["simultaneous"])
        for k, missing in [((1, "0542"), {(62, 19), (63, 24)}), ((2, "0305"), {(52, 19)})]:
            self.assertNotIn(k, successes)
            self.assertEqual({x[1] for x in rows[k]["closest"]["gaps"]}, missing)
            research = rows[k]["cross_rat"]
            for item in research["inventory"].values():
                self.assertFalse(item["cmn_only"] or item["table_only"])
            relaxed = research["relaxed"]
            self.assertEqual(len(relaxed["pll_pairs"]), 6)
            self.assertEqual({x["port"] for x in relaxed["controls"]}, missing)
            for control in relaxed["controls"]:
                self.assertEqual(control["unobserved_on"], relaxed["pll_pairs"])
        self.assertEqual(rows[1, "0542"]["counts"]["2"], 6)
        self.assertEqual(rows[2, "0305"]["counts"]["1"], 5)
        self.assertEqual(rows[1, "0542"]["cross_rat"]["inventory"]["n38"]["extra"], [])
        data = rows[2, "0305"]["cross_rat"]
        extra = data["inventory"]["n38"]["extra"]
        self.assertEqual(len(extra), 12)
        self.assertEqual({x["path"] for x in extra}, {872, 873, 874, 875, 880, 881})
        self.assertTrue(all(x["matches"] for x in extra))
        for group, expected, port in zip(data["relaxed"]["controls"][0]["proof"], [54, 72], [(255, 16), (257, 18)]):
            trials = [v["without_lna_rule"] for v in group.values()]
            self.assertEqual(sum(v["tested"] for v in trials), expected)
            self.assertTrue(all(v["unobserved"] == v["tested"] and v["common_ports"] == [port] for v in trials))
        peers = {x["target"]: x for x in result["comparisons"]}
        self.assertEqual(len(peers["0542"]["best"]["gaps"]), 4)
        self.assertEqual(peers["0305"]["best"]["rx"], [(219, 221, 223, 227), (293, 299, 303, 307)])
        extra_switch = {r["target_path"] for r in peers["0305"]["differences"]
                        for kind, device, ident, _ in r["target_only"]
                        if (kind, device, ident) == (1, 52, (0x381, 0x55, 0))}
        self.assertEqual(extra_switch, {227, 307})
