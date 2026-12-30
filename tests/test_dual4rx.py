"""Resource accounting without an assumption about distinct CMN antenna slot numbers."""
import os
import unittest
from pathlib import Path

from res_dual4rx import forced_control, survey


class ControlTests(unittest.TestCase):
    def test_one_shared_input_and_independent_switch_check(self):
        port = (52, 19)
        other = (255, 16)
        paths = {
            1: (9, {(72, 11)}, {other: b"\x35"}, set()),
            2: (2, {(72, 11)}, {other: b"\x39"}, set()),
            3: (2, {(71, 10)}, {port: bytes(8)}, set()),
        }
        devs = {1: {1}, 3: {2, 3}}
        hit = forced_control(devs, paths, port, set())
        self.assertEqual(hit["devices"], (1, 3))
        self.assertEqual(hit["required_one_of"], ["0000000000000000"])
        self.assertEqual(hit["without_lna_rule"]["common_ports"], [other])
        allowed = {(other, b"\x35", b"\x39")}
        self.assertEqual(forced_control(devs, paths, port, allowed)["without_lna_rule"]["unobserved"], 0)
        paths[2] = (2, {(72, 10)}, {}, set())
        self.assertIsNone(forced_control(devs, paths, port))
        paths[2] = (2, set(), {}, set())
        self.assertIsNone(forced_control(devs, paths, port))

    def test_necessary_port_without_input_assumption(self):
        port = (62, 19)
        paths = {q: (q, set(), {port: bytes([q])}, set()) for q in (11, 12)}
        hit = forced_control({3: {11, 12}}, paths, port)
        self.assertEqual(hit["paths_without"], 0)
        self.assertEqual(hit["required_one_of"], ["0b", "0c"])
        paths[12] = (12, {(72, 14)}, {(61, 18): bytes([11])}, set())
        self.assertIsNone(forced_control({3: {11, 12}}, paths, port))

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_both_card_sets(self):
        result = survey([Path(os.environ["RF13"]), Path(os.environ["RF15"])])
        rows = {(r["source"], r["card"]): r for r in result["rows"]}
        self.assertEqual(len(rows), 104)
        self.assertEqual(result["address_matches"], 104)
        self.assertEqual(result["four_rx"], 11468)
        self.assertEqual((result["unexpected_pll"], result["unknown_inputs"]), (0, 0))
        self.assertEqual(result["repeated_inputs"], 7)
        self.assertEqual({(f, b) for _, f, b in rows[2, "0400"]["inventory"]["uses"]},
                         {(36, b) for b in (5, 8, 18, 19, 20, 26, 28)})
        self.assertEqual([(r["instances"], r["cards"], r["stock_4_plus_4"]) for r in result["counts"]],
                         [(0, 4, 0), (1, 59, 0), (2, 41, 33)])
        self.assertEqual(result["joint_4_13"], 33)
        self.assertEqual(result["cards_with_two_but_no_row"], {"switch": 6, "overlap": 2})
        self.assertFalse(any(r["required"] for r in rows.values() if r["examples"]))
        self.assertEqual(rows[1, "0542"]["addresses"], [(34, 12)])
        self.assertEqual(rows[2, "0305"]["addresses"], [(35, 12)])
        self.assertEqual({(k, e["port"], tuple(e["values"])) for k, r in rows.items() for e in r["mixed_settings"]},
                         {((1, "0850"), (63, 15), ("0600000000000000", "0a00000000000000")),
                          ((1, "0851"), (63, 15), ("0600000000000000", "0a00000000000000")),
                          ((2, "0400"), (62, 0), ("0000000000000000", "0800000000000000"))})
        for key, ports in [((1, "0542"), [(62, 19), (63, 24)]), ((2, "0305"), [(52, 19)])]:
            r = rows[key]
            self.assertEqual((r["template_result"], r["reverse_template_result"]), ("switch", "switch"))
            self.assertEqual(r["required"], ports)
            self.assertEqual(len(r["analysis"]["pll_pairs"]), 6)
            self.assertTrue(all(len(c["unobserved_on"]) == 6 for c in r["analysis"]["controls"]))
        for side in rows[1, "0542"]["analysis"]["controls"][0]["proof"]:
            self.assertTrue(all(v["paths_without"] == 0 for v in side.values()))
        for side, key in zip(rows[2, "0305"]["analysis"]["controls"][0]["proof"], ((255, 16), (257, 18))):
            alternatives = [v["without_lna_rule"] for v in side.values()]
            self.assertEqual(sum(v["tested"] for v in alternatives), 54)
            self.assertTrue(all(v["tested"] == v["unobserved"] and v["common_ports"] == [key] for v in alternatives))
        print({k: v for k, v in result.items() if k != "rows"}, flush=True)
