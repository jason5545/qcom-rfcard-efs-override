"""RF path and resource encoding checks with synthetic records."""
import unittest
from collections import Counter, defaultdict

import res_cmn_synthesis as cmn
import res_endc as rf
import res_subband as sb


def row(path, device, links, ref=None, tag=1):
    values = [0] * 52
    values[4:6] = path, device
    values[8:10] = links
    values[13] = tag << 8
    sb.set_record_paths(values, path if ref is None else ref, sb.NO_TX)
    return values


class ResourceTests(unittest.TestCase):
    def test_projection_keeps_high_bytes_and_derives_pll(self):
        pair = (7, 483, 484)
        values = cmn.assemble([pair], (497,), (80, 30))
        self.assertEqual(values[:2], (0xf7, 0xf5))
        self.assertEqual(cmn.receiver_pairs(values), (pair,))
        self.assertEqual(rf.tx_paths(values), [497])
        self.assertEqual(values[6:10], (255,) * 4)
        self.assertEqual(values[12:], (255, 255, 255, 255, 80, 30))
        self.assertEqual(rf.resource_values(rf.encode_resource(values)), values)
        four = cmn.assemble([(8, 485, 486), pair], (), (80, 30))
        self.assertEqual(four[:2], (0x78, 0x55))
        self.assertEqual(rf.rx_paths(four), [485, 486, 483, 484])

    def test_forbid_duplicate_and_mixed_pll(self):
        for bad in ([(3, 10, 11), (5, 12, 13)], [(3, 10, 11), (3, 12, 13)],
                    [(5, 10, 11), (6, 11, 13)], [(7, 10, 65535)], []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cmn.assemble(bad, (), (74, 30))
        with self.assertRaises(ValueError):
            cmn.assemble([(3, 10, 11)], (10,), (74, 30))

    def setUp(self):
        f = self.front = cmn.FrontEnd.__new__(cmn.FrontEnd)
        f.devices, f.pairs, f.transmit = (defaultdict(set) for _ in range(3))
        f.audit = Counter()
        f.paths = {p: (15, frozenset({(70, 12)}), {}, frozenset()) for p in (22, 170, 172, 24)}
        f.ref = {22: 22, 170: 22, 172: 22, 24: 24}
        f.slot = {22: 4, 170: 4, 172: 4, 24: 5}
        f.tag = {22: 1, 170: 1, 172: 64, 24: 1}
        self.rx = [row(24, 3, (0, 1)), row(170, 2, (0, 1), 22)]

    def test_link_keeps_actual_path_and_uses_device_order(self):
        f = self.front
        f._index(53, self.rx, [row(33, 13, (1, 0))])
        self.assertEqual(f.pairs[53], {(4, 170, 24)})
        self.assertEqual(f.identity(22), f.identity(170))
        self.assertNotEqual(f.identity(22), f.identity(172))
        self.assertTrue(f.tx_link({53}, (33,), (170, 24)))
        self.assertFalse(f.tx_link({53}, (33,), (24, 170)))
        self.assertFalse(f.tx_link({53}, (32,), (170, 24)))

    def test_unlinked_paths_are_not_fused(self):
        broken = [row(22, 2, (0, 65535)), row(24, 3, (1, 65535))]
        self.front._index(53, broken, [])
        self.assertEqual(self.front.devices[53], {(2, 22), (3, 24)})
        self.assertFalse(self.front.pairs[53])

    def test_mismatched_reference_or_tag_stops_analysis(self):
        for bad in (row(170, 2, (0, 1)), row(170, 2, (0, 1), 22, 64)):
            with self.assertRaises(ValueError):
                self.front._index(53, [bad, self.rx[0]], [])
