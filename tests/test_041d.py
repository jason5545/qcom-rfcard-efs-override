"""Full switch-state comparisons and the experimental EN-DC candidate pool."""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

import res_041d as device
import res_endc_replay as replay
import res_endc as rf


def state(n):
    return bytes([n]) + bytes(7)


class Controls(unittest.TestCase):
    def test_idles_and_zero_are_distinct(self):
        first, second = (61, 2), (62, 3)
        local = {first: dict(address=(34, 12), side=0), second: dict(address=(34, 12), side=1)}
        zero = device.profiles({first: {state(0)}, second: {state(4), state(13)}}, local)
        idle = device.profiles({second: {state(4), state(13)}}, local)
        self.assertNotEqual(zero, idle)
        self.assertEqual(device.payloads(zero[34, 12][0]), "0")
        self.assertEqual(device.payloads(idle[34, 12][1]), "4+13")
        local[second]["address"] = (35, 12)
        self.assertEqual(len(device.profiles({first: {state(0)}, second: {state(4)}}, local)), 2)

    def test_sixteen_bit_paths_and_multiple_requests(self):
        v = [255] * 18
        for slot, q in zip(rf.RX_SLOTS, [221, 299, 764]):
            rf.set_slot_path(v, slot, q)
        k = (63, 13)
        grouped = device.requests([v], {221: {k: state(4)}, 299: {k: state(13)}, 764: {k: state(13)}})
        self.assertEqual(grouped[k], {state(4): {221}, state(13): {299, 764}})
        self.assertNotEqual(device.payloads([state(4)]), device.payloads([bytes([4, 1]) + bytes(6)]))

    def test_pair_evidence_does_not_establish_a_triple(self):
        a, b, c = map(state, (0, 4, 9))
        pairs = [{a, b}, {a, c}, {b, c}]
        self.assertEqual(device.triple_test(pairs), (1, ["0+4+9"]))
        self.assertEqual(device.triple_test(pairs + [{a, b, c}]), (1, []))

    def test_no_new_switch_or_path_evidence(self):
        key = (2, 38, 2, 0)
        t = SimpleNamespace(own={key: [(1,)]}, pairs=set(), mixed_switches=set(), shared_tx=set())
        replay.add_candidates(t, {key: {(1,), (2,)}})
        self.assertEqual(t.own, {key: [(1,), (2,)]})
        self.assertFalse(t.pairs or t.mixed_switches or t.shared_tx)

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_reference_survey(self):
        r = device.survey([Path(os.environ["RF13"]), Path(os.environ["RF15"])])
        self.assertEqual((r["cards"], r["instances"]), (104, 141))
        self.assertEqual(r["layouts"], {"94/61-62": 51, "95/62-63": 90})
        self.assertEqual(r["simultaneous"][0], {1: 93209})
        self.assertEqual(r["simultaneous"][1], {1: 141315, 2: 98220, 3: 1833})
        self.assertEqual((r["pairwise_triples"], r["unseen_triples"]), (139, 36))
        self.assertEqual(r["four_thirteen"]["contains"], 22863)
        self.assertEqual(r["four_thirteen"]["shared_lna"], 0)
        self.assertEqual(r["four_thirteen"]["shared_chain"], 0)
        controls = [c for row in r["rows"] for c in row["controls"]]
        self.assertTrue(all(c["standard_payloads"] and c["rx_only"] for c in controls))
        high = [c for c in controls if c["side"]]
        self.assertTrue(all(len(c["slots"]) == 1 and {"4", "13"} <= c["band_states"].keys() for c in high))
        for c in controls:
            for value in {"24", "25", "26", "27"} & c["tags"].keys():
                self.assertEqual(c["tags"][value], [16])
                self.assertNotIn(value, c["band_states"])
