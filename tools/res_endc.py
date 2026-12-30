#!/usr/bin/env python3
"""Add EN-DC combos to an RF card's RES, with each route translated from a donor card.

RES field 5 holds the EN-DC route tables next to the LTE ones, in the same format (uint16 route IDs ending in
0x1fff / 0x3fff, a route ID being a field 6.3 mapping): field 100 / 102 / 104 / 106 for 2 / 3 / 4 / 5 band
components, LTE components first. NR-CA has 68 / 70 / 72 / 74 / 76. A descriptor's byte 2 has the RX layers in
bits 3-7 and the technology in bits 0-2 (2 = LTE, 7 = NR). The second index of a mapping
picks the single-radio resource from field 5.31 for an LTE component and from field 5.61 for an NR one. An NR
component spanning contiguous carriers (descriptor byte 4 bit 0x10, DL class C or D) indexes 5.65 / 5.66 instead,
lists of two / three 5.61 indexes, one per carrier; each carrier there holds receivers and an RX PLL of its own (on
0542 n78C is [0x87 / 0x55, 0x65 / 0x44]: devices 8-11 on PLL 2 and 4-7 on PLL 1, both on paths 136-139).

The RRC side is field 7: 7.1 NR band groups (12-byte bit fields, shared with NR-CA), 7.5 EN-DC references (band
group index tuple row, property index), 7.9 their count, 7.14 the band group index tuples (one segment per
component count, 7.15 giving each segment's first entry) and 7.16 the 12-byte combo properties. Every one of stock
card 0542's 64 EN-DC records matches exactly one route row on (technology, band, UL bandwidth, RX layers, DL
bandwidth) per component, the same signature the LTE tables use.

On the 48 EN-DC rows stock 0542 and the international card 0552 share, the first two and the last two of the 18
resource values are the same on both cards; only the sig_path numbers differ. So a donor resource is translated by
replacing its paths (votes learned from rows both cards carry, EN-DC rows first) and keeping the rest. The rows are
checked against the base card's own cmn: bands of one row must not share a receive chain or an LNA input, nor set
an antenna switch port to different states where the stock rows never do, nor hold one RX PLL
(resource_receivers; no stock row of any card does); no component may hold a receiver the base card's own resources
never name; two bands with UL must not transmit on one device (EndcTranslator.trackers); path pairs between two mid/high bands (LTE or NR on the same
front end: n1, n3, n7 ride B1, B3, B7's paths) must be ones the stock rows show together. n77 / n78 / n79 run on
their own receive chains (0542: 136-139), so their pairs with other bands are not held to that. Two carriers of
one band (intra-band, two components or the carriers of one contiguous component) use the same paths: the
carriers of a contiguous component must hold receivers of their own (all 4,312 contiguous components of the 137
stock cards do), and two components of one band must either hold the same receivers and PLL or none in common, as
every stock row does (findings.md, «What the receivers are»: stock 0542 splits n78A + n78A over PLL 2 and PLL 1;
the OnePlus 13 ran 8A-7A-7A-3A-3A with both B7 carriers on one resource and both B3 carriers on another). With lowering on, an LTE component the base cannot express (B7 at 4RX on 0542) takes one of the
base's own 2RX resources of that band, as the LTE generator's --lower-mimo does.

A translated resource keeps the donor's RX PLLs (v[0] / v[1]), which can put two bands of the base row on one PLL
(the donor's paths for one band are another PLL's on the base). When neither the translated resources nor lowering
pass, each component may take any of the base card's own resources of its band, RX count and TX count instead (a
4RX LTE mid/high-band component, with lowering, also a 2RX one), the first combination in order that passes the same
checks. 7A-7A-8A+n78A with UL on B8 comes out as B8 [63, 64] + TX 66 on PLL 0, n78 on PLL 1 and B7 [55, 58] on PLL 2.

New route rows are inserted where they sort: on every stock card an EN-DC table is ordered by the number of NR
components first, then the band of each component in row order (10,909 rows on 36 cards, no inversion).
"""

import collections
import itertools
import struct

import rf_descriptor as rd
from res_cht5cc import encode_varint, protobuf_fields, read_varint, replace_fields

ENDC_TABLE_FOR_COMPONENTS = {2: 100, 3: 102, 4: 104, 5: 106}
ENDC_FIELDS = (100, 102, 104, 106)
LTE_FIELDS = (36, 38, 40, 42, 44)
NRCA_FIELDS = (68, 70, 72, 74, 76)
COMPONENTS = {36: 1, 38: 2, 40: 3, 42: 4, 44: 5, 68: 1, 70: 2, 72: 3, 74: 4, 76: 5,
              100: 2, 102: 3, 104: 4, 106: 5}
DEFAULT_LTE_BANDS = (1, 3, 7, 8, 28, 38, 41)
DEFAULT_NR_BANDS = (1, 3, 28, 78)
LOW_BANDS = frozenset({5, 8, 12, 13, 14, 17, 18, 19, 20, 26, 28, 29, 71})
SEPARATE_NR_BANDS = frozenset({77, 78, 79})
LOWER_ANTENNAS = {3: 2, 8: 6}
ENDC_VOTE_WEIGHT = 1000
LTE_TECH, NR_TECH = 2, 7

# Bandwidth (MHz per carrier) and antenna enums of the RFCard schema (MPSS.DE.9.0 NR5G_8RX).
BW_NAMES = (
    "DEFAULT 5 10 15 20 20_20 20_20_20 20_20_20_20 20_20_20_20_20 25 30 40 50 50_50 50_50_50 50_50_50_50 "
    "50_50_50_50_50 60 70 80 90 100 100_60 100_100 100_100_100 100_100_100_100 100_100_100_100_100 "
    "100_100_100_100_100_100 100_100_100_100_100_100_100 100_100_100_100_100_100_100_100 40_40 60_40 100_40 "
    "200 200_200 200_200_200 200_200_200_200 10_10 25_25 40_10 40_20 35 30_20 60_60 30_30 45 50_5 50_10 50_15 "
    "50_20 40_15 15_15 30_25 20_10 20_15 5_5 80_80 80_20 40_30 100_90 30_10 100_20 80_40 50_40 100_50 100_80"
).split()


def antenna_names():
    names = ["INVALID", "1", "2", "4"]
    for count in range(2, 9):
        names.append("_".join(["1"] * count))
        names.extend("_".join(["2"] * k + ["1"] * (count - k)) for k in range(1, count + 1))
        names.extend("_".join(["4"] * k + ["2"] * (count - k)) for k in range(1, count + 1))
    names.extend(["8", "8_4", "8_4_4", "8_8", "6", "4_8", "6_4", "4_6", "6_6"])
    return names


ANTENNA_NAMES = antenna_names()


def bandwidth_total(index):
    """A bandwidth enum -> total bandwidth in 100 kHz (a descriptor's unit); 0 for DEFAULT or unknown."""
    if not 0 < index < len(BW_NAMES):
        return 0
    return sum(int(part) * 10 for part in BW_NAMES[index].split("_"))


def max_layers(index):
    if not 0 < index < len(ANTENNA_NAMES):
        return 0
    return max(int(part) for part in ANTENNA_NAMES[index].split("_"))


# NR band group bit fields: name -> (32-bit word, shift, width), in the order of the RFCard struct.
BG_FIELDS = {
    "tech": (0, 0, 2), "band": (0, 2, 9), "dl_bw_class": (0, 11, 5), "dl_bw_per_cc": (0, 16, 7),
    "ul_bw_class": (0, 23, 5), "ul_bw_per_cc": (1, 0, 7), "dl_ant": (1, 7, 7), "ul_ant": (1, 14, 7),
    "max_scs": (1, 21, 3), "ul_qam_cap_index": (1, 24, 2), "srs_tx_switch_type": (1, 26, 4),
    "tx_switch_impact_to_rx": (1, 30, 2), "tx_switch_with_another_band": (2, 0, 2), "srs_carrier_hop": (2, 2, 1),
    "srs_carrier_hop_src": (2, 3, 2), "rx_limit": (2, 5, 1), "num_tx_meeting_combo_pc": (2, 6, 2),
    "link_id": (2, 8, 2),
}


def bg_get(bg, name):
    word, shift, width = BG_FIELDS[name]
    return (struct.unpack_from("<I", bg, 4 * word)[0] >> shift) & ((1 << width) - 1)


def bg_set(bg, name, value):
    word, shift, width = BG_FIELDS[name]
    words = list(struct.unpack("<III", bg))
    mask = ((1 << width) - 1) << shift
    words[word] = (words[word] & ~mask) | ((value << shift) & mask)
    return struct.pack("<III", *words)


def field(entries, number):
    matches = [entry for entry in entries if entry[0] == number]
    if len(matches) != 1:
        raise ValueError(f"expected one field {number}, found {len(matches)}")
    return matches[0]


def packed_varints(data):
    values = []
    pos = 0
    while pos < len(data):
        value, pos = read_varint(data, pos)
        values.append(value)
    return values


def resource_values(entry):
    """The 18 values of a field 5.31 / 5.61 entry: the pairs at v[2,4,6,8] are the RX and those at v[10,12] the TX
    sig_paths, low byte then high byte (slot_path); 255, 255 is an unused slot."""
    values = packed_varints(field(protobuf_fields(field(protobuf_fields(entry), 1)[6]), 1)[6])
    if len(values) != 18:
        raise ValueError(f"resource entry has {len(values)} values instead of 18")
    return tuple(values)


def encode_resource(values):
    packed = b"".join(encode_varint(value) for value in values)
    inner = b"\x0a" + encode_varint(len(packed)) + packed
    return b"\x0a" + encode_varint(len(inner)) + inner


RX_SLOTS = range(2, 10, 2)
TX_SLOTS = range(10, 14, 2)
PATH_SLOTS = range(2, 14, 2)


def slot_used(values, k):
    """Whether the slot at k names a path: 255, 255 names none."""
    return values[k] != 255 or values[k + 1] != 255


def slot_path(values, k):
    """The sig_path of the slot at k: two bytes, low first. Until 2026-12-18 only the low byte was taken for the
    path, and the high one for a value that goes with it. That reads the OnePlus 13's 0542 right, whose 201 paths end
    at 220, and no card with more: the OnePlus 15's 0305 has 418 paths up to 970, n41 transmits on 316 (60, 1) and B8
    receives on 60 (60, 0), and a translated n41 resource came out with B8's receive path for its TX. The checks
    against the cmn looked up the low byte too, another path or none."""
    return values[k] | (values[k + 1] << 8)


def set_slot_path(values, k, path):
    values[k] = path & 0xFF
    values[k + 1] = path >> 8


def resource_paths(values):
    return [slot_path(values, k) for k in PATH_SLOTS if slot_used(values, k)]


def rx_paths(values):
    return [slot_path(values, k) for k in RX_SLOTS if slot_used(values, k)]


def resource_receivers(values):
    """The receive devices and RX PLLs a 5.31 / 5.61 resource holds, 0xF digits being none.

    Each digit d of v[0] is a pair of rfm devices, 2(d - 3) and 2(d - 3) + 1 (low digit RX0/RX1, high digit RX2/RX3);
    each digit p of v[1] is the RX PLL that tunes the pair, p - 3, always 3 + (d - 3) // 2 (devices 0-3 on PLL 0, 4-7
    on PLL 1, 8-11 on PLL 2). B3 4RX [67, 51, ...] (0x43, 0x33) holds devices 0-3 on PLL 0; a 2RX [243, 243, ...]
    (0xF3, 0xF3) devices 0/1 on PLL 0. TRM and RF QSH traces on the OnePlus 13 (stock 0542 2026-12-15, RFCard Studio
    1.2.4 2026-12-16) show those devices and PLLs (findings.md, «What the receivers are»). One PLL tunes one band: in
    the stock rows of 137 cards (43 SM8750, 84 SM8850, 10 SM8975), with contiguous NR read through 5.65 / 5.66, no LTE
    CA (96,125), EN-DC (63,189) or NR-CA (58,530) row puts two bands on one, so the stock rows never pair two such
    resources and a new row may not either. The PLL is not in the sig_paths: on 0542 B1 2RX [148, 19] and B41 2RX
    [153, 93] are both on PLL 0, on paths that never meet. With rows that broke this, RFCard Studio 1.2.2's build
    crash-looped the OnePlus 13's modem (2026-12-16): trm_rf_alloc.cpp:1696 "RF alloc returned FALSE for bands: 0x0
    0x100 0x5" (B1 + B3 + B41; the build had B1 4RX 67/51 with B41 2RX 243/243, both PLL 0).
    """
    held = set()
    for slot in (0, 1):
        value = values[slot]
        for digit in (value >> 4, value & 0x0F):
            if digit != 0x0F:
                held.add(slot << 8 | digit)
    return held


def tx_paths(values):
    return [slot_path(values, k) for k in TX_SLOTS if slot_used(values, k)]


def tx_count(values):
    return len(tx_paths(values))


REASSIGN_LIMIT = 200_000


def resource_shape(values):
    return sum(slot_used(values, k) for k in RX_SLOTS), sum(slot_used(values, k) for k in TX_SLOTS)


def insert_after(data, existing_number, new_number, payload):
    entries = protobuf_fields(data)
    matches = [entry for entry in entries if entry[0] == existing_number]
    if not matches:
        raise ValueError(f"field {existing_number} not found")
    if any(entry[0] == new_number for entry in entries):
        raise ValueError(f"field {new_number} already exists")
    position = matches[-1][5]
    encoded = encode_varint(new_number << 3 | 2) + encode_varint(len(payload)) + payload
    return data[:position] + encoded + data[position:]


def insert_repeated_after(data, number, payloads):
    entries = [entry for entry in protobuf_fields(data) if entry[0] == number]
    if not entries:
        raise ValueError(f"field {number} not found")
    position = entries[-1][5]
    encoded = b"".join(encode_varint(number << 3 | 2) + encode_varint(len(p)) + p for p in payloads)
    return data[:position] + encoded + data[position:]


def top_path(counter):
    """The most voted path; the lower path number on a tie."""
    return min(counter.items(), key=lambda item: (-item[1], item[0]))[0]


class Card:
    """The route side of a RES: descriptors, mappings, resources (5.31, 5.61, 5.65, 5.66) and route tables."""

    def __init__(self, raw):
        top = protobuf_fields(raw)
        self.field5 = field(top, 5)[6]
        self.top6 = field(top, 6)[6]
        f5 = protobuf_fields(self.field5)
        t6 = protobuf_fields(self.top6)
        d = field(t6, 1)[6]
        m = field(t6, 3)[6]
        self.descriptors = rd.split(d, rd.descriptor_size(len(d), field(t6, 2)[6]))
        self.mappings = [struct.unpack_from("<HH", m, i) for i in range(0, len(m), 4)]
        self.r31 = [resource_values(e[6]) for e in f5 if e[0] == 31]
        self.r61 = [resource_values(e[6]) for e in f5 if e[0] == 61]
        if field(f5, 32)[6] != len(self.r31) or (self.r61 and field(f5, 62)[6] != len(self.r61)):
            raise ValueError("field 5.32 / 5.62 does not count 5.31 / 5.61")
        self.r65 = [packed_varints(field(protobuf_fields(e[6]), 1)[6]) for e in f5 if e[0] == 65]
        self.r66 = [packed_varints(field(protobuf_fields(e[6]), 1)[6]) for e in f5 if e[0] == 66]
        self.rows = {}
        for number, count in COMPONENTS.items():
            entries = [e for e in f5 if e[0] == number]
            if not entries:
                continue
            payload = entries[0][6]
            width = 2 * (count + 1)
            if len(payload) % width:
                raise ValueError(f"route field {number} is not a multiple of {width}")
            self.rows[number] = [list(struct.unpack_from(f"<{count + 1}H", payload, p))
                                 for p in range(0, len(payload), width)]

    def component(self, route_id):
        a, b = self.mappings[route_id]
        d = self.descriptors[a]
        tech = rd.tech(d)
        if rd.contiguous_nr(d):
            # SM8975 cards keep no 5.66; which list a class D descriptor indexes there is not known, and these rows
            # are never built, so its resources are left out of the votes.
            lists = {3: self.r65, 4: None if rd.is_ki(d) else self.r66}.get(rd.dl_class(d))
            resources = [self.r61[i] for i in lists[b]] if lists is not None and b < len(lists) else []
            contiguous = True
        else:
            resources = [(self.r61 if tech == NR_TECH else self.r31)[b]]
            contiguous = False
        return {"tech": tech, "band": rd.band(d), "ul": rd.has_ul(d), "descriptor": d, "resources": resources,
                "contiguous": contiguous}

    def components(self, row):
        return [self.component(route_id) for route_id in row[:-1]]


def descriptor_signature(d):
    """(tech, band, UL bandwidth or 0, RX layers, DL bandwidth) of a route row component."""
    return (rd.tech(d), rd.band(d), rd.ul_bandwidth(d) if rd.has_ul(d) else 0, rd.rx_layers(d), rd.dl_bandwidth(d))


def bg_signature(bg):
    tech = {1: LTE_TECH, 2: NR_TECH}.get(bg_get(bg, "tech"), -1)
    ul = bandwidth_total(bg_get(bg, "ul_bw_per_cc")) if bg_get(bg, "ul_bw_class") else 0
    return (tech, bg_get(bg, "band"), ul, max_layers(bg_get(bg, "dl_ant")), bandwidth_total(bg_get(bg, "dl_bw_per_cc")))


def row_key(row, descriptors, mappings):
    """The sort key of an EN-DC route row: the number of NR components, then the band of each in row order."""
    ds = [descriptors[mappings[route_id][0]] for route_id in row[:-1]]
    return (sum(rd.tech(d) == NR_TECH for d in ds),) + tuple(rd.band(d) for d in ds)


def lower_bound(keys, key):
    lo, hi = 0, len(keys)
    while lo < hi:
        mid = (lo + hi) // 2
        if keys[mid] < key:
            lo = mid + 1
        else:
            hi = mid
    return lo


def upper_bound(keys, key):
    lo, hi = 0, len(keys)
    while lo < hi:
        mid = (lo + hi) // 2
        if keys[mid] <= key:
            lo = mid + 1
        else:
            hi = mid
    return lo


NO_ENDC = "the base card has no EN-DC combos"
NO_DONOR_ENDC = "the donor card has no EN-DC combos"


def has_endc(raw):
    """Whether a RES has an EN-DC table (RRC field 7.9): some cards have LTE CA but no EN-DC at all."""
    return any(e[0] == 9 for e in protobuf_fields(field(protobuf_fields(raw), 7)[6]))


def endc_count(raw):
    """EN-DC records of a RES, 0 for a card without an EN-DC table."""
    return next((e[6] for e in protobuf_fields(field(protobuf_fields(raw), 7)[6]) if e[0] == 9), 0)


# The RRC fields of one combo kind: (references, their count, band group index tuples, segment offsets, properties).
# EN-DC is 7.5 / 7.9 / 7.14 / 7.15 / 7.16, NR-CA 7.4 / 7.8 / 7.11 / 7.12 / 7.13; both index the 7.1 band groups.
ENDC_RRC = (5, 9, 14, 15, 16)
NRCA_RRC = (4, 8, 11, 12, 13)


class Rrc:
    """The EN-DC (or, with NRCA_RRC, the NR-CA) part of RES field 7."""

    def __init__(self, rrc_raw, numbers=ENDC_RRC):
        self.raw = rrc_raw
        self.numbers = numbers
        f_refs, f_count, f_index, f_offsets, f_props = numbers
        f = protobuf_fields(rrc_raw)
        self.bgs = field(f, 1)[6]
        refs = field(f, f_refs)[6]
        count = field(f, f_count)[6]
        self.refs = [struct.unpack_from("<HH", refs, i) for i in range(0, len(refs), 4)][:count]
        if len(self.refs) != count or len(refs) != 4 * count:
            raise ValueError(f"RRC field 7.{f_refs} does not hold 7.{f_count} references")
        index = field(f, f_index)[6]
        self.index = list(struct.unpack(f"<{len(index) // 2}H", index))
        self.offsets = packed_varints(field(f, f_offsets)[6])
        props = field(f, f_props)[6]
        self.props = [props[i:i + 12] for i in range(0, len(props), 12)]
        self.segments = self.read_segments()

    def bg(self, i):
        return self.bgs[12 * i:12 * i + 12]

    @staticmethod
    def num_bands(prop):
        return (int.from_bytes(prop[:3], "little") >> 16) & 0x3F

    def read_segments(self):
        """Component count -> its band group index tuples; checked to rebuild 7.14 / 7.15 exactly."""
        sizes = collections.Counter()
        for bi, pi in self.refs:
            n = self.num_bands(self.props[pi])
            sizes[n] = max(sizes[n], bi + 1)
        segments = {}
        for n in sorted(sizes):
            start = self.offsets[n - 1]
            segments[n] = [tuple(self.index[start + n * k:start + n * k + n]) for k in range(sizes[n])]
        index, offsets = self.encode_segments(segments)
        if index != self.index or offsets != self.offsets:
            raise ValueError(f"RRC field 7.{self.numbers[2]} / 7.{self.numbers[3]} layout not understood")
        return segments

    def encode_segments(self, segments):
        index = []
        offsets = [0] * len(self.offsets)
        for n in range(1, len(offsets) + 1):
            if segments.get(n):
                offsets[n - 1] = len(index)
                for t in segments[n]:
                    index.extend(t)
        return index, offsets

    def record(self, k):
        bi, pi = self.refs[k]
        prop = self.props[pi]
        return [self.bg(i) for i in self.segments[self.num_bands(prop)][bi]], prop


def record_name(bgs):
    def part(bg):
        cls = chr(64 + bg_get(bg, "dl_bw_class")) if bg_get(bg, "dl_bw_class") else "_"
        return f"{'n' if bg_get(bg, 'tech') == 2 else ''}{bg_get(bg, 'band')}{cls}"
    lte = sorted((bg for bg in bgs if bg_get(bg, "tech") == 1), key=lambda bg: -bg_get(bg, "band"))
    nr = sorted((bg for bg in bgs if bg_get(bg, "tech") == 2), key=lambda bg: -bg_get(bg, "band"))
    return "-".join(map(part, lte)) + "+" + "-".join(map(part, nr))


def record_expression(bgs):
    out = []
    for bg in bgs:
        tech = "B" if bg_get(bg, "tech") == 1 else "N"
        cls = chr(64 + bg_get(bg, "dl_bw_class")) if bg_get(bg, "dl_bw_class") else "_"
        text = f"{tech}{bg_get(bg, 'band')}{cls}x{max_layers(bg_get(bg, 'dl_ant'))}"
        if bg_get(bg, "ul_bw_class"):
            text += "u"
        out.append(text)
    return "+".join(out)


def cmn_paths(cmn_raw, *, include_device49=False, full_settings=False):
    """sig_path -> (receive chain byte, LNA inputs, {(switch device, port): state}, envelope tracker outputs) from
    the card's cmn. The LTE pair experiment also reads SM8850 device 49 and compares the whole switch
    setting payload. Keep the original defaults for EN-DC and NR-CA translation."""
    inner = protobuf_fields(field(protobuf_fields(cmn_raw), 1)[6])
    paths = []
    for entry in protobuf_fields(field(inner, 31)[6]):
        if entry[0] == 2:
            numbers = protobuf_fields(entry[6])
            paths.append(numbers[0][6] if numbers else 0)
    chains = rd.cmn_path_chains(inner, paths)
    out = {}
    for path, chain in zip(paths, chains):
        receive = None
        lna = set()
        switches = {}
        trackers = set()
        for element in protobuf_fields(chain):
            if element[0] != 2:
                continue
            values = {}
            setting = b""
            for item in protobuf_fields(element[6]):
                if item[1] == 0:
                    values[item[0]] = item[6]
                elif item[0] == 4:
                    setting = item[6]
            kind, device, port = values.get(1, 0), values.get(2, 0), values.get(3, 0)
            if kind == 0 and (device == 48 or (include_device49 and device == 49)) and setting and receive is None:
                receive = setting[0]
            elif kind == 13:
                lna.add((device, port))
            elif kind == 1 and setting:
                switches[(device, port)] = setting if full_settings else setting[0]
            elif kind == 2:
                trackers.add((device, port))
        out[path] = (receive, frozenset(lna), switches, frozenset(trackers))
    return out


def tag(comp):
    return f"{'B' if comp['tech'] == LTE_TECH else 'n'}{comp['band']}"


def receiver_relation(va, vc):
    """How two carriers of one band sit on the receivers: 'same' (the same devices and PLL), 'apart' (none in
    common) or None (some in common)."""
    ra, rc = resource_receivers(va), resource_receivers(vc)
    if ra == rc:
        return "same"
    if not ra & rc:
        return "apart"
    return None


class EndcTranslator:
    """Translates donor rows (EN-DC or NR-CA) to the base card's resources and checks them against its cmn and stock
    rows. A component's resources are a tuple of 5.31 / 5.61 values: one, or one per carrier of a contiguous NR
    component."""

    def __init__(self, stock, donor, cmn_raw):
        self.stock = stock
        self.cmn = cmn_paths(cmn_raw)
        self.votes = collections.defaultdict(collections.Counter)
        for fields, weight in ((ENDC_FIELDS, ENDC_VOTE_WEIGHT), (LTE_FIELDS, 1), (NRCA_FIELDS, 1)):
            donor_rows = {}
            for number in fields:
                for row in donor.rows.get(number, []):
                    comps = donor.components(row)
                    donor_rows.setdefault(tuple(sorted(c["descriptor"] for c in comps)), comps)
            seen = set()
            for number in fields:
                for row in stock.rows.get(number, []):
                    comps = stock.components(row)
                    key = tuple(sorted(c["descriptor"] for c in comps))
                    if key in seen or key not in donor_rows:
                        continue
                    seen.add(key)
                    base_sorted = sorted(comps, key=lambda c: c["descriptor"])
                    donor_sorted = sorted(donor_rows[key], key=lambda c: c["descriptor"])
                    for b, d in zip(base_sorted, donor_sorted):
                        for bv, dv in zip(b["resources"], d["resources"]):
                            if bv[:2] != dv[:2] or bv[16:] != dv[16:]:
                                continue
                            for k in PATH_SLOTS:
                                if slot_used(bv, k) and slot_used(dv, k):
                                    self.votes[(b["band"], slot_path(dv, k))][slot_path(bv, k)] += weight
        self.pairs = set()
        self.mixed_switches = set()
        # Resource pairs that hold a PLL together on two bands of one base row (resource_receivers); empty on every
        # stock card.
        self.shared_receivers = set()
        # The receivers the base card's own resources name. A donor of another chip can name more: myron's n78 on the
        # fourth PLL (0xA9 / 0x66) made the OnePlus 13's modem crash when the network set it up (2026-12-17,
        # rfdevice_trx_path_alloc.cpp:3945 get_channel_based_rx_alloc).
        self.receivers = set().union(*(resource_receivers(v) for v in stock.r31 + stock.r61))
        # Transmit path sets of two UL components on one device that a stock row has all the same.
        self.shared_tx = set()
        # The base's own resources per (technology, band, RX count, TX count), and its own contiguous resource lists
        # per (technology, band, DL class, TX count of the first carrier), for components whose translated resources
        # do not pass (reassign).
        own = collections.defaultdict(set)
        own_contiguous = collections.defaultdict(set)
        # The receive path sets and transmit path sets the stock rows use per (technology, band): a translated
        # resource must use one of each, so a donor's 4RX can never become two receive chains of the same two
        # antennas stacked (B7 on 0542 has only [56, 59] and [55, 58]).
        self.rx_sets = collections.defaultdict(set)
        self.tx_sets = collections.defaultdict(set)
        candidates = collections.defaultdict(lambda: [set(), set()])
        for number, table in stock.rows.items():
            for row in table:
                comps = stock.components(row)
                for c in comps:
                    if c["contiguous"]:
                        if c["resources"]:
                            own_contiguous[(c["tech"], c["band"], rd.dl_class(c["descriptor"]),
                                            tx_count(c["resources"][0]))].add(tuple(map(tuple, c["resources"])))
                    else:
                        values = tuple(c["resources"][0])
                        own[(c["tech"], c["band"], len(rx_paths(values)), tx_count(values))].add(values)
                    for values in c["resources"]:
                        self.rx_sets[(c["tech"], c["band"])].add(frozenset(rx_paths(values)))
                        self.tx_sets[(c["tech"], c["band"])].add(frozenset(tx_paths(values)))
                    if c["tech"] == LTE_TECH:
                        for values in c["resources"]:
                            index = stock.r31.index(values)
                            candidates[(c["band"],) + resource_shape(values)][number not in ENDC_FIELDS].add(index)
                for a, c in itertools.combinations(comps, 2):
                    if (a["tech"], a["band"]) == (c["tech"], c["band"]):
                        continue
                    for va in a["resources"]:
                        for vc in c["resources"]:
                            self.pairs.update(frozenset((p, q)) for p in resource_paths(va) for q in resource_paths(vc))
                            if resource_receivers(va) & resource_receivers(vc):
                                self.shared_receivers.update({(tuple(va), tuple(vc)), (tuple(vc), tuple(va))})
                            if self.trackers(va) & self.trackers(vc):
                                ta, tc = frozenset(tx_paths(va)), frozenset(tx_paths(vc))
                                self.shared_tx.update({(ta, tc), (tc, ta)})
                            sa = self.switches(rx_paths(va))
                            sc = self.switches(rx_paths(vc))
                            self.mixed_switches.update(k for k in sa.keys() & sc.keys() if sa[k] != sc[k])
        # Lowering candidates: the base's own resources of a band and shape, those its EN-DC rows use first.
        self.candidates = {key: sorted(endc) + sorted(other - endc) for key, (endc, other) in candidates.items()}
        self.own = {key: sorted(values) for key, values in own.items()}
        self.own_contiguous = {key: sorted(values) for key, values in own_contiguous.items()}
        self.plans = {}
        self.checked = {}

    def trackers(self, values):
        """The envelope tracker outputs behind a resource's transmit paths: one per transmit device. On 0542 output 0 is
        rfm device 12 (B3's path 46, n78's 141) and output 1 device 13 (B3's 45, B7's 61, B8's 66), as traced on
        2026-12-17. B3 on 46 with n78 on 141 crashed the modem: rf_nr5g_scout_cfg.c:1287 slot already taken, rfm_dev 12.
        Stock rows have two UL bands on one output only for a few pairs (shared_tx), and never on 0542."""
        return set().union(*(self.cmn[p][3] for p in tx_paths(values) if p in self.cmn))

    def switches(self, paths):
        out = {}
        for p in paths:
            out.update(self.cmn.get(p, (None, frozenset(), {}, frozenset()))[2])
        return out

    def translate_values(self, comp, values):
        """One donor resource with the base card's sig_paths, or (None, reason)."""
        values = list(values)
        for k in PATH_SLOTS:
            if not slot_used(values, k):
                continue
            votes = self.votes.get((comp["band"], slot_path(values, k)))
            if not votes:
                return None, f"{tag(comp)} sig_path {slot_path(values, k)} has no base counterpart"
            set_slot_path(values, k, top_path(votes))
        layers = rd.rx_layers(comp["descriptor"])
        if len(rx_paths(values)) != layers:
            return None, f"{tag(comp)} resource has {len(rx_paths(values))} receive paths for {layers} layers"
        if frozenset(rx_paths(values)) not in self.rx_sets[(comp["tech"], comp["band"])]:
            return None, f"{tag(comp)} receive paths {rx_paths(values)} are not a set the base card uses"
        tx = frozenset(tx_paths(values))
        if tx and tx not in self.tx_sets[(comp["tech"], comp["band"])]:
            return None, f"{tag(comp)} transmit paths {sorted(tx)} are not a set the base card uses"
        return tuple(values), None

    def translate(self, comp):
        """The donor component's resources (one per carrier) with the base card's sig_paths, or (None, reason)."""
        if not comp["resources"]:
            return None, f"{tag(comp)} contiguous carriers have no resource list"
        out = []
        for values in comp["resources"]:
            translated, reason = self.translate_values(comp, values)
            if reason:
                return None, reason
            out.append(translated)
        return tuple(out), None

    def check_pair(self, a, va, c, vc):
        """None when a carrier of one band and a carrier of another may share a row, else why not."""
        label = f"{tag(a)}/{tag(c)}"
        if set(resource_paths(va)) & set(resource_paths(vc)):
            return f"{label} repeat a sig_path"
        if resource_receivers(va) & resource_receivers(vc) and (tuple(va), tuple(vc)) not in self.shared_receivers:
            return f"{label} hold one receiver"
        if self.trackers(va) & self.trackers(vc) and (
                frozenset(tx_paths(va)), frozenset(tx_paths(vc))) not in self.shared_tx:
            return f"{label} transmit on one device"
        ra, rc = rx_paths(va), rx_paths(vc)
        chains_a = {self.cmn[p][0] for p in ra if p in self.cmn} - {None}
        chains_c = {self.cmn[p][0] for p in rc if p in self.cmn} - {None}
        if chains_a & chains_c:
            return f"{label} share a receive chain"
        lna_a = set().union(*(self.cmn[p][1] for p in ra if p in self.cmn))
        lna_c = set().union(*(self.cmn[p][1] for p in rc if p in self.cmn))
        if lna_a & lna_c:
            return f"{label} share an LNA input"
        sa, sc = self.switches(ra), self.switches(rc)
        if any(sa[k] != sc[k] and k not in self.mixed_switches for k in sa.keys() & sc.keys()):
            return f"{label} set an antenna switch two ways"
        if a["band"] in LOW_BANDS or c["band"] in LOW_BANDS:
            return None
        if (a["tech"] == NR_TECH and a["band"] in SEPARATE_NR_BANDS) or (
                c["tech"] == NR_TECH and c["band"] in SEPARATE_NR_BANDS):
            return None
        unseen = sum(frozenset((p, q)) not in self.pairs for p in resource_paths(va) for q in resource_paths(vc))
        if unseen:
            return f"{label}: {unseen} sig_path pairs the base card never routes together"
        return None

    @staticmethod
    def check_same_band(comp, va, vc):
        """None when two carriers of one band, in two components of a row, hold the same receivers and PLL or none in
        common (every stock row of 137 cards), else why not."""
        if receiver_relation(va, vc) is None:
            return f"{tag(comp)} carriers share a PLL but not its receivers"
        return None

    def check_one(self, comp, elements):
        """None when a component's resources are right by themselves, else why not."""
        if any(resource_receivers(v) - self.receivers for v in elements):
            return f"{tag(comp)} holds a receiver the base card does not have"
        for va, vc in itertools.combinations(elements, 2):
            if resource_receivers(va) & resource_receivers(vc):
                return f"{tag(comp)} contiguous carriers share receivers"
        return None

    def check_two(self, a, ea, c, ec):
        """None when two components' resources may share a row, else why not; kept, for first_passing asks often."""
        key = (a["tech"], a["band"], a["ul"], ea, c["tech"], c["band"], c["ul"], ec)
        if key not in self.checked:
            same = (a["tech"], a["band"]) == (c["tech"], c["band"])
            self.checked[key] = next(filter(None, (
                self.check_same_band(a, va, vc) if same else self.check_pair(a, va, c, vc) for va in ea for vc in ec)), None)
        return self.checked[key]

    def check(self, parts):
        """None when a row of (component, resources) passes, else why not."""
        parts = [(comp, tuple(map(tuple, elements))) for comp, elements in parts]
        return next(filter(None, itertools.chain(
            (self.check_one(comp, elements) for comp, elements in parts),
            (self.check_two(a, ea, c, ec) for (a, ea), (c, ec) in itertools.combinations(parts, 2)))), None)

    def first_passing(self, comps, options):
        """The first combination in itertools.product order that passes [check], or None. Every check is of one
        component or of two, so a choice that fails with an earlier one is left with all that would follow it."""
        options = [[o for o in (tuple(map(tuple, choice)) for choice in choices) if self.check_one(comp, o) is None]
                   for comp, choices in zip(comps, options)]
        picked = []

        def search(i):
            if i == len(comps):
                return True
            for o in options[i]:
                if all(self.check_two(comps[j], picked[j], comps[i], o) is None for j in range(i)):
                    picked.append(o)
                    if search(i + 1):
                        return True
                    picked.pop()
            return False

        return picked if search(0) else None

    def plan_row(self, row, comps, lower):
        """plan() of a donor route row, once per row."""
        key = (tuple(row), lower)
        if key not in self.plans:
            self.plans[key] = self.plan(comps, lower)
        return self.plans[key]

    def plan(self, comps, lower):
        """(resources per component, lowered component indexes) or (None, reason).

        Every component takes its translated resources; with [lower], an LTE mid/high-band component may instead take
        one of the base's own 2RX resources of its band with the same TX count (the fewest such components first,
        then the first combination in order that passes [check])."""
        exact = []
        reasons = []
        for comp in comps:
            values, reason = self.translate(comp)
            exact.append(values)
            if reason:
                reasons.append(reason)
        if not reasons:
            reason = self.check(list(zip(comps, exact)))
            if reason is None:
                return exact, []
            reasons.append(reason)
        if not lower:
            return self.reassign(comps, exact, lower, reasons[0])
        flexible = [i for i, c in enumerate(comps) if c["tech"] == LTE_TECH and c["band"] not in LOW_BANDS]
        for count in range(1, len(flexible) + 1):
            for chosen in itertools.combinations(flexible, count):
                options = []
                for i, comp in enumerate(comps):
                    if i in chosen:
                        shape = (2, resource_shape(comp["resources"][0])[1])
                        options.append([(self.stock.r31[b],) for b in self.candidates.get((comp["band"],) + shape, [])])
                    elif exact[i] is not None:
                        options.append([exact[i]])
                    else:
                        options.append([])
                combo = self.first_passing(comps, options)
                if combo is not None:
                    return combo, [i for i in chosen if rd.rx_layers(comps[i]["descriptor"]) == 4]
        return self.reassign(comps, exact, lower, reasons[0])

    def reassign(self, comps, exact, lower, reason):
        """The row with the base's own resources, on PLLs the bands do not share: (resources, lowered) or (None, reason).

        Each component may keep its translated resources or take the base's own of its band, RX count (the
        descriptor's layers) and TX count (a contiguous component: one of the base's own resource lists of its band,
        DL class and TX count); with [lower], a 4RX LTE mid/high-band component may also take a 2RX one. The first
        combination in itertools.product order that passes [check] wins; rows of more than REASSIGN_LIMIT combinations
        are left out."""
        options = []
        for i, comp in enumerate(comps):
            if not comp["resources"]:
                return None, reason
            if comp["contiguous"]:
                key = (comp["tech"], comp["band"], rd.dl_class(comp["descriptor"]), tx_count(comp["resources"][0]))
                choices = ([exact[i]] if exact[i] is not None else []) + self.own_contiguous.get(key, [])
            else:
                key = (comp["tech"], comp["band"], rd.rx_layers(comp["descriptor"]), tx_count(comp["resources"][0]))
                choices = ([exact[i]] if exact[i] is not None else []) + [(v,) for v in self.own.get(key, [])]
                if lower and comp["tech"] == LTE_TECH and comp["band"] not in LOW_BANDS and key[2] == 4:
                    choices += [(v,) for v in self.own.get(key[:2] + (2,) + key[3:], [])]
            if not choices:
                return None, reason
            options.append(choices)
        count = 1
        for choices in options:
            count *= len(choices)
        if count > REASSIGN_LIMIT:
            return None, reason
        combo = self.first_passing(comps, options)
        if combo is None:
            return None, reason
        return combo, [i for i, (comp, values) in enumerate(zip(comps, combo))
                       if rd.rx_layers(comp["descriptor"]) == 4 and len(rx_paths(values[0])) == 2]


def encode_list(indexes):
    """A field 5.65 / 5.66 entry: the 5.61 indexes of a contiguous component's carriers."""
    packed = b"".join(encode_varint(i) for i in indexes)
    return b"\x0a" + encode_varint(len(packed)) + packed


def insert_repeated_at(data, number, payloads, after):
    """Appends entries of field [number] after its last one, or, when the message has none, after the last entry of
    the first field of [after] it holds."""
    entries = protobuf_fields(data)
    own = [e for e in entries if e[0] == number]
    if own:
        position = own[-1][5]
    else:
        anchor = next((n for n in after if any(e[0] == n for e in entries)), None)
        if anchor is None:
            raise ValueError(f"cannot place field {number}")
        position = [e for e in entries if e[0] == anchor][-1][5]
    encoded = b"".join(encode_varint(number << 3 | 2) + encode_varint(len(p)) + p for p in payloads)
    return data[:position] + encoded + data[position:]


class RouteBuilder:
    """Appends descriptors (6.1), mappings (6.3), resources (5.31, 5.61), contiguous resource lists (5.65, 5.66) and
    route rows to a card, leaving every original entry where it is."""

    def __init__(self, card):
        self.card = card
        self.descriptors = list(card.descriptors)
        self.mappings = list(card.mappings)
        self.tables = {31: list(card.r31), 61: list(card.r61),
                       65: [tuple(x) for x in card.r65], 66: [tuple(x) for x in card.r66]}
        self.lookup = {"d": {}, "m": {}, 31: {}, 61: {}, 65: {}, 66: {}}
        for i, d in enumerate(self.descriptors):
            self.lookup["d"].setdefault(d, i)
        for number, table in self.tables.items():
            for i, v in enumerate(table):
                self.lookup[number].setdefault(v, i)
        for i, (a, b) in enumerate(self.mappings):
            self.lookup["m"].setdefault((self.descriptors[a], b), i)
        self.rows = {number: list(table) for number, table in card.rows.items()}
        self.appended = collections.defaultdict(list)

    def index_of(self, number, item):
        lookup = self.lookup[number]
        if item not in lookup:
            self.tables[number].append(item)
            lookup[item] = len(self.tables[number]) - 1
        return lookup[item]

    def route_id(self, d, elements):
        """The route ID (mapping) of descriptor [d] on the resources [elements] (one per carrier)."""
        if rd.contiguous_nr(d):
            b = self.index_of(contiguous_list(d), tuple(self.index_of(61, v) for v in elements))
        else:
            b = self.index_of(61 if rd.tech(d) == NR_TECH else 31, elements[0])
        key = (d, b)
        if key not in self.lookup["m"]:
            if d not in self.lookup["d"]:
                self.descriptors.append(d)
                self.lookup["d"][d] = len(self.descriptors) - 1
            self.mappings.append((self.lookup["d"][d], b))
            self.lookup["m"][key] = len(self.mappings) - 1
        return self.lookup["m"][key]

    def add_row(self, number, descriptors, resources, terminator, key):
        """Inserts a row where it sorts by [key] (after the rows of an equal key) and returns it."""
        row = [self.route_id(d, elements) for d, elements in zip(descriptors, resources)] + [terminator]
        table = self.rows.setdefault(number, [])
        keys = [key(r, self.descriptors, self.mappings) for r in table]
        table.insert(upper_bound(keys, key(row, self.descriptors, self.mappings)), row)
        self.appended[number].append(row)
        return row

    def field6(self):
        return replace_fields(self.card.top6, {
            1: b"".join(self.descriptors), 2: len(self.descriptors),
            3: b"".join(struct.pack("<HH", a, b) for a, b in self.mappings), 4: len(self.mappings),
        })

    def field5(self, families):
        """Field 5 with the appended rows, resources and lists. A route table the card lacks goes after the highest
        table below it of its family ([families]: the field numbers of each kind of table, e.g. ENDC_FIELDS)."""
        card = self.card
        entries = protobuf_fields(card.field5)
        present = {e[0] for e in entries}
        replacements = {}
        inserts = []
        for number in sorted(self.appended):
            payload = b"".join(struct.pack(f"<{len(r)}H", *r) for r in self.rows[number])
            if number in present:
                replacements[number] = payload
                continue
            family = next(f for f in families if number in f)
            lower_fields = [n for n in family if n < number and (n in present or n in [i[1] for i in inserts])]
            if not lower_fields:
                raise ValueError(f"cannot place new route field {number}")
            inserts.append((max(lower_fields), number, payload))
        if len(self.tables[31]) > len(card.r31):
            replacements[32] = len(self.tables[31])
        if len(self.tables[61]) > len(card.r61):
            replacements[62] = len(self.tables[61])
        field5 = replace_fields(card.field5, replacements) if replacements else card.field5
        for existing, number, payload in inserts:
            field5 = insert_after(field5, existing, number, payload)
        if len(self.tables[31]) > len(card.r31):
            field5 = insert_repeated_after(field5, 31, [encode_resource(v) for v in self.tables[31][len(card.r31):]])
        if len(self.tables[61]) > len(card.r61):
            field5 = insert_repeated_after(field5, 61, [encode_resource(v) for v in self.tables[61][len(card.r61):]])
        if len(self.tables[65]) > len(card.r65):
            field5 = insert_repeated_at(field5, 65, [encode_list(v) for v in self.tables[65][len(card.r65):]], (62, 61))
        if len(self.tables[66]) > len(card.r66):
            field5 = insert_repeated_at(field5, 66, [encode_list(v) for v in self.tables[66][len(card.r66):]],
                                        (65, 62, 61))
        return field5

    def check_original(self, check):
        """Raises when [check] (the rebuilt card) changed an original descriptor, mapping, resource or list."""
        card = self.card
        if check.descriptors[:len(card.descriptors)] != card.descriptors or check.mappings[:len(card.mappings)] != card.mappings:
            raise ValueError("original descriptors or mappings changed")
        if check.r31[:len(card.r31)] != card.r31 or check.r61[:len(card.r61)] != card.r61:
            raise ValueError("original 5.31 / 5.61 resources changed")
        if check.r65[:len(card.r65)] != card.r65 or check.r66[:len(card.r66)] != card.r66:
            raise ValueError("original 5.65 / 5.66 resource lists changed")
        for number, table in card.rows.items():
            kept = [r for r in check.rows.get(number, []) if r not in self.appended.get(number, [])]
            if kept != table:
                raise ValueError(f"original route field {number} changed")
        for number in self.appended:
            if check.rows.get(number) != self.rows[number]:
                raise ValueError(f"route field {number} did not come out as built")


def component_resources(comps):
    """The resources of a row's components as tuples of carrier values, None when a contiguous list is missing."""
    if any(not c["resources"] for c in comps):
        return None
    return [tuple(tuple(v) for v in c["resources"]) for c in comps]


def reference_property(new_bgs, records):
    """The base EN-DC record whose properties a new record takes its card-specific indexes from (env mode masks in
    field 7.77 and the simultaneous RX/TX bitmap): the one most like it, by NR bands, component count, which
    technology carries UL, power class and shared LTE bands; the first on a tie."""
    def features(bgs):
        nr = tuple(sorted(bg_get(bg, "band") for bg in bgs if bg_get(bg, "tech") == 2))
        lte = {bg_get(bg, "band") for bg in bgs if bg_get(bg, "tech") == 1}
        ul = tuple(sorted(bg_get(bg, "tech") for bg in bgs if bg_get(bg, "ul_bw_class")))
        return nr, len(bgs), ul, lte
    nr, n, ul, lte = features(new_bgs)
    best = None
    for k, (bgs, prop) in enumerate(records):
        rnr, rn, rul, rlte = features(bgs)
        score = (8 * (rnr == nr) + 4 * (rn == n) + 2 * (rul == ul), len(lte & rlte))
        if best is None or score > best[0]:
            best = (score, prop)
    return best[1]


ALREADY_THERE = "lowered to a sub-variant that is already there"
NOT_OWN_GROUP = "a band group none of the phone's own cards gives"


def band_set(bgs):
    """The bands of a record, LTE and NR apart, whatever their class, bandwidth and layers."""
    return frozenset((bg_get(bg, "tech"), bg_get(bg, "band")) for bg in bgs)


def band_set_name(bands):
    """b3+n41: a band set as one word, LTE before NR, each by band (parse_band_set reads it back)."""
    return "+".join(f"{'b' if tech == 1 else 'n'}{band}" for tech, band in sorted(bands))


def parse_band_set(name):
    """band_set_name's word as a band set."""
    return frozenset(({"b": 1, "n": 2}[part[0]], int(part[1:])) for part in name.split("+"))


def own_combos(raw, numbers=ENDC_RRC, whole=(), held=None):
    """What a build holds of its own, for add_endc's and add_nrca's [own]: the band sets (band_set) of its EN-DC
    records (with NRCA_RRC, its NR-CA records), its band groups (7.1), and which band sets [own] is about: all but
    [whole], or, when [held] is given, those alone. Of any other band set a donor gives its records as it would
    without [own]."""
    rrc = Rrc(field(protobuf_fields(raw), 7)[6], numbers)
    return (frozenset(band_set(rrc.record(k)[0]) for k in range(len(rrc.refs))),
            frozenset(rrc.bg(i) for i in range(len(rrc.bgs) // 12)), frozenset(whole),
            None if held is None else frozenset(held))


def own_limits(own, bgs):
    """Whether [own] is about a donor record of these band groups at all (own_combos' whole and held)."""
    if own is None:
        return False
    return band_set(bgs) in own[3] if own[3] is not None else band_set(bgs) not in own[2]


def own_refuses(own, bgs):
    """Whether [own] keeps a donor record of these band groups out for its bands alone: the build has a record of
    them."""
    return own_limits(own, bgs) and band_set(bgs) in own[0]


def own_refuses_groups(own, bgs, base_bgs):
    """Whether [own] keeps a donor record out for a band group the build does not have (fitted_group)."""
    return own_limits(own, bgs) and any(fitted_group(bg, base_bgs) not in own[1] for bg in bgs)


def fitted_group(bg, base_bgs):
    """A donor's band group as it goes into the base card: UL QAM index and TX count are the base's own for the band
    (of its first band group of that band with UL as this one has it, else its first of that band)."""
    same = [b for b in base_bgs if bg_get(b, "tech") == bg_get(bg, "tech") and bg_get(b, "band") == bg_get(bg, "band")]
    pick = [b for b in same if (bg_get(b, "ul_bw_class") > 0) == (bg_get(bg, "ul_bw_class") > 0)] or same
    if pick:
        bg = bg_set(bg, "ul_qam_cap_index", bg_get(pick[0], "ul_qam_cap_index"))
        bg = bg_set(bg, "num_tx_meeting_combo_pc", bg_get(pick[0], "num_tx_meeting_combo_pc"))
    return bg


def nr_class_reason(bg, ki):
    """None when an NR band group's DL class is built (A; C through 5.65; D through 5.66, which SM8975 cards do not
    keep), else why not."""
    cls = bg_get(bg, "dl_bw_class")
    if cls in (1, 3) or (cls == 4 and not ki):
        return None
    return f"NR DL class {chr(64 + cls) if cls else '_'} is not built"


def contiguous_list(d):
    """5.65 or 5.66: the resource list a contiguous NR descriptor indexes (DL class C / D)."""
    return {3: 65, 4: 66}[rd.dl_class(d)]


def add_endc(raw, stock_raw, donor_raw, cmn_raw, lte_bands=DEFAULT_LTE_BANDS, nr_bands=DEFAULT_NR_BANDS, lower=False,
             own=None, *, translator_factory=EndcTranslator):
    """The RES [raw] (the base card, possibly with LTE combos added) with the donor's EN-DC combos of the given
    bands that the base lacks. [stock_raw] is the base card as shipped: votes, stock pairs and switch states are
    learned from it. With [own] (own_combos of the build before a card of another phone, res_twca_routes.py
    --donor-new-bands-only), a donor record goes in only when the build has no EN-DC record of its bands (band_set)
    and every band group of it is one the build has: no record of bands the phone's own cards combine is added to,
    and no band comes to be used in a way they do not use it. Of the band sets [own] is not about
    (--donor-whole-bands, --donor-held-bands) every record goes in as without it. Returns (new raw, report). Raises ValueError
    (NO_ENDC / NO_DONOR_ENDC) when either card has no EN-DC table: nothing is added to a card that has none."""
    if not has_endc(raw):
        raise ValueError(NO_ENDC)
    if not has_endc(donor_raw):
        raise ValueError(NO_DONOR_ENDC)
    card = Card(raw)
    stock = Card(stock_raw)
    donor = Card(donor_raw)
    rrc_raw = field(protobuf_fields(raw), 7)[6]
    rrc = Rrc(rrc_raw)
    donor_rrc = Rrc(field(protobuf_fields(donor_raw), 7)[6])
    # Offline replays can vary the candidate pool while keeping the stock evidence and the writer identical.
    translator = translator_factory(stock, donor, cmn_raw)
    ki = rd.is_ki(card.descriptors[0])

    base_records = [rrc.record(k) for k in range(len(rrc.refs))]
    base_bgs = [rrc.bg(i) for i in range(len(rrc.bgs) // 12)]
    # With several donors, [raw] already has what the earlier ones added: those records are skipped one by one, while
    # a combo the base card shipped with is left as it is.
    stock_rrc = Rrc(field(protobuf_fields(stock_raw), 7)[6])
    stock_records = [stock_rrc.record(k) for k in range(len(stock_rrc.refs))]
    base_names = {record_name(bgs) for bgs, _ in stock_records}
    earlier_sigs = {tuple(sorted(bg_signature(bg) for bg in bgs)) for bgs, _ in base_records[len(stock_records):]}
    base_sigs = {tuple(sorted(bg_signature(bg) for bg in bgs)) for bgs, _ in base_records}
    donor_index = collections.defaultdict(list)
    for number in ENDC_FIELDS:
        for i, row in enumerate(donor.rows.get(number, [])):
            donor_index[(number, tuple(sorted(descriptor_signature(c["descriptor"]) for c in donor.components(row))))].append(i)

    planned = []
    dropped = []
    added_sigs = set()
    for k in range(len(donor_rrc.refs)):
        bgs, prop = donor_rrc.record(k)
        name = record_name(bgs)
        if name in base_names:
            continue
        if own_refuses(own, bgs):
            continue
        # A band list of None takes every band.
        if not all((bands is None or bg_get(bg, "band") in bands)
                   for bg in bgs for bands in [lte_bands if bg_get(bg, "tech") == 1 else nr_bands]):
            continue
        expression = record_expression(bgs)

        def drop(reason):
            dropped.append({"target": name, "donor_record_index": k, "expression": expression, "reason": reason})

        if any(bg_get(bg, "tech") not in (1, 2) or bg_get(bg, "dl_bw_class") == 0 for bg in bgs):
            drop("a component is not a DL LTE or NR band group")
            continue
        reason = next((r for r in (nr_class_reason(bg, ki) for bg in bgs if bg_get(bg, "tech") == 2) if r), None)
        if reason:
            drop(reason)
            continue
        number = ENDC_TABLE_FOR_COMPONENTS.get(len(bgs))
        signature = tuple(sorted(bg_signature(bg) for bg in bgs))
        if signature in earlier_sigs:
            continue
        hits = donor_index.get((number, signature), [])
        if len(hits) != 1:
            drop(f"{'no' if not hits else len(hits)} donor rows match")
            continue
        donor_row = donor.rows[number][hits[0]]
        comps = donor.components(donor_row)
        resources, lowered = translator.plan(comps, lower)
        if resources is None:
            drop(lowered)
            continue
        descriptors = [c["descriptor"] for c in comps]
        new_bgs = list(bgs)
        lowered_bands = []
        if lowered:
            used = set()
            for i in lowered:
                sig = descriptor_signature(descriptors[i])
                j = next((j for j, bg in enumerate(new_bgs) if j not in used and bg_signature(bg) == sig
                          and bg_get(bg, "dl_ant") in LOWER_ANTENNAS), None)
                if j is None:
                    break
                used.add(j)
                new_bgs[j] = bg_set(new_bgs[j], "dl_ant", LOWER_ANTENNAS[bg_get(new_bgs[j], "dl_ant")])
                descriptors[i] = rd.at_two_layers(descriptors[i])
                lowered_bands.append(comps[i]["band"])
            if len(lowered_bands) != len(lowered):
                drop("a lowered component has no 2-layer form")
                continue
            signature = tuple(sorted(bg_signature(bg) for bg in new_bgs))
        if own_refuses_groups(own, new_bgs, base_bgs):
            drop(NOT_OWN_GROUP)
            continue
        if signature in base_sigs or signature in added_sigs:
            drop(ALREADY_THERE)
            continue
        added_sigs.add(signature)
        planned.append({"target": name, "donor_record_index": k, "expression": record_expression(new_bgs),
                        "field": number, "donor_row": hits[0], "descriptors": descriptors,
                        "techs": [c["tech"] for c in comps], "resources": resources, "terminator": donor_row[-1],
                        "bgs": new_bgs, "prop": prop, "lowered_bands": lowered_bands})

    report = {"endc_before": len(rrc.refs), "endc_added": 0, "endc_after": len(rrc.refs), "targets": {},
              "dropped_records": dropped, "lowered_records": 0}
    if not planned:
        return raw, report

    # Route side.
    # The modem matches an EN-DC record to its route row by the descriptors, so a second row with the same ones would
    # make that match ambiguous. When the base card already has a row for them, or an earlier record here added one,
    # the record takes that row, as an LTE donor's does (res_twca_routes.py: the first one's row stays).
    # Some cards hold two rows with the same descriptors but for byte 11; no stock record uses such a pair (one in
    # some 37,000 on the OnePlus 15 and 15R), so a record for those descriptors is left out rather than made ambiguous.
    sig_rows = {}
    sig_count = collections.Counter()
    row_resources = {}
    for number in ENDC_FIELDS:
        for row in card.rows.get(number, []):
            comps = card.components(row)
            key = (number, tuple(sorted(descriptor_signature(c["descriptor"]) for c in comps)))
            sig_rows.setdefault(key, row)
            sig_count[key] += 1
            row_resources.setdefault(tuple(row), component_resources(comps))
    kept = []
    for plan in planned:
        key = (plan["field"], tuple(sorted(descriptor_signature(d) for d in plan["descriptors"])))
        if sig_count[key] > 1:
            dropped.append({"target": plan["target"], "donor_record_index": plan["donor_record_index"],
                            "expression": plan["expression"],
                            "reason": f"the base card has {sig_count[key]} route rows for these descriptors"})
            continue
        if key in sig_rows:
            resources = row_resources[tuple(sig_rows[key])]
            if resources is None:
                dropped.append({"target": plan["target"], "donor_record_index": plan["donor_record_index"],
                                "expression": plan["expression"],
                                "reason": "the base card's row for these descriptors has no contiguous resource list"})
                continue
            plan["row"] = sig_rows[key]
            plan["resources"] = resources
        kept.append(plan)
    planned = kept
    if not planned:
        return raw, report

    for number in ENDC_FIELDS:
        table = card.rows.get(number, [])
        keys = [row_key(r, card.descriptors, card.mappings) for r in table]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            raise ValueError(f"base EN-DC field {number} is not in order; cannot insert rows into it")
    builder = RouteBuilder(card)
    for plan in planned:
        if "row" in plan:
            continue
        row = builder.add_row(plan["field"], plan["descriptors"], plan["resources"], plan["terminator"], row_key)
        plan["row"] = row
        sig_rows[(plan["field"], tuple(sorted(descriptor_signature(d) for d in plan["descriptors"])))] = row
        row_resources[tuple(row)] = [tuple(e) for e in plan["resources"]]
    appended = builder.appended
    new_field6 = builder.field6()
    field5 = builder.field5((ENDC_FIELDS,))

    # RRC side.
    bg_list = list(base_bgs)
    bg_lookup = {}
    for i, bg in enumerate(bg_list):
        bg_lookup.setdefault(bg, i)
    props = list(rrc.props)
    prop_lookup = {}
    for i, p in enumerate(props):
        prop_lookup.setdefault(p, i)
    segments = {n: list(t) for n, t in rrc.segments.items()}
    refs = list(rrc.refs)
    for plan in planned:
        ids = []
        for bg in plan["bgs"]:
            bg = fitted_group(bg, base_bgs)
            if bg not in bg_lookup:
                bg_list.append(bg)
                bg_lookup[bg] = len(bg_list) - 1
            ids.append(bg_lookup[bg])
        ref_prop = reference_property(plan["bgs"], stock_records)
        prop = plan["prop"][:4] + ref_prop[4:10] + plan["prop"][10:]
        if prop not in prop_lookup:
            props.append(prop)
            prop_lookup[prop] = len(props) - 1
        n = len(ids)
        segment = segments.setdefault(n, [])
        segment.append(tuple(ids))
        refs.append((len(segment) - 1, prop_lookup[prop]))
    index, offsets = rrc.encode_segments(segments)
    new_rrc = replace_fields(rrc_raw, {
        1: b"".join(bg_list),
        5: b"".join(struct.pack("<HH", *r) for r in refs),
        9: len(refs),
        14: struct.pack(f"<{len(index)}H", *index),
        15: b"".join(encode_varint(v) for v in offsets),
        16: b"".join(props),
    })
    new_raw = replace_fields(raw, {5: field5, 6: new_field6, 7: new_rrc})

    # Validation.
    check = Card(new_raw)
    check_rrc = Rrc(new_rrc)
    builder.check_original(check)
    for number in list(LTE_FIELDS) + list(NRCA_FIELDS):
        if check.rows.get(number) != card.rows.get(number):
            raise ValueError(f"route field {number} changed")
    for number in ENDC_FIELDS:
        keys = [row_key(r, check.descriptors, check.mappings) for r in check.rows.get(number, [])]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            raise ValueError(f"EN-DC field {number} is out of order")
    if [check_rrc.record(k) for k in range(len(rrc.refs))] != base_records:
        raise ValueError("original EN-DC records changed")
    old_rrc = protobuf_fields(rrc_raw)
    for old, new in zip(old_rrc, protobuf_fields(new_rrc)):
        if old[0] not in (1, 5, 9, 14, 15, 16) and old[6] != new[6]:
            raise ValueError(f"RRC field {old[0]} changed")
    if check_rrc.bgs[:len(rrc.bgs)] != rrc.bgs:
        raise ValueError("original NR band groups changed")
    sig_rows = collections.defaultdict(list)
    for number in ENDC_FIELDS:
        for i, row in enumerate(check.rows.get(number, [])):
            sig = tuple(sorted(descriptor_signature(check.descriptors[check.mappings[r][0]]) for r in row[:-1]))
            sig_rows[(number, sig)].append(i)
    for k in range(len(check_rrc.refs)):
        bgs, _ = check_rrc.record(k)
        # Stock records of six components (myron) have a table of their own, 5.108, which is not read here.
        number = ENDC_TABLE_FOR_COMPONENTS.get(len(bgs))
        hits = sig_rows.get((number, tuple(sorted(bg_signature(bg) for bg in bgs))), [])
        if k >= len(rrc.refs) and len(hits) != 1:
            raise ValueError(f"EN-DC record {k} ({record_expression(bgs)}) matches {len(hits)} route rows")
    for plan in planned:
        table = check.rows[plan["field"]]
        at = table.index(plan["row"])
        keys = [row_key(r, check.descriptors, check.mappings) for r in table]
        position = lower_bound(keys, keys[at])
        while position < len(keys) and keys[position] == keys[at] and position != at:
            position += 1
        if position != at:
            raise ValueError(f"EN-DC row of {plan['target']} would not be found by the modem's search")
        comps = check.components(plan["row"])
        if component_resources(comps) != [tuple(e) for e in plan["resources"]]:
            raise ValueError(f"EN-DC route mismatch for {plan['target']}")
        plan["final_row"] = at

    targets = collections.OrderedDict()
    for plan in planned:
        targets.setdefault(plan["target"], []).append({
            "donor_record_index": plan["donor_record_index"], "rrc_expression": plan["expression"],
            "field": plan["field"], "donor_row": plan["donor_row"], "final_row": plan["final_row"],
            "lowered_bands": plan["lowered_bands"],
        })
    report.update({
        "endc_added": len(planned), "endc_after": len(refs), "targets": targets,
        "lowered_records": sum(1 for p in planned if p["lowered_bands"]),
        "endc_route_rows_appended": {str(n): len(rows) for n, rows in sorted(appended.items())},
        "nr_band_groups_before": len(rrc.bgs) // 12, "nr_band_groups_after": len(bg_list),
        "endc_properties_before": len(rrc.props), "endc_properties_after": len(props),
        "lte_resources_after_endc": len(builder.tables[31]), "nr_resources_before": len(card.r61),
        "nr_resources_after": len(builder.tables[61]),
        "nr_contiguous_lists_after": len(builder.tables[65]) + len(builder.tables[66]),
        "descriptors_after_endc": len(builder.descriptors), "mappings_after_endc": len(builder.mappings),
    })
    return new_raw, report


def merge_endc_reports(reports, endc_before=0):
    """add_endc's reports of several donors, in the order they ran, as one; a single report is returned as it is.
    A donor whose EN-DC step failed carries {"skipped": why}; when none ran, [endc_before] is the base card's count."""
    if len(reports) == 1 and "skipped" not in reports[0][1]:
        return reports[0][1]
    ran = [(card_id, report) for card_id, report in reports if "skipped" not in report]
    if not ran:
        return {"endc_before": endc_before, "endc_added": 0, "endc_after": endc_before, "targets": {},
                "dropped_records": [], "lowered_records": 0, "added_by_donor": {},
                "skipped_donors": {card_id: report["skipped"] for card_id, report in reports}}
    first = ran[0][1]
    last = next((report for _, report in reversed(ran) if report["endc_added"]), first)
    targets = collections.OrderedDict()
    rows = collections.Counter()
    for card_id, report in ran:
        for target, variants in report["targets"].items():
            targets.setdefault(target, []).extend({"donor_card": card_id, **variant} for variant in variants)
        rows.update(report.get("endc_route_rows_appended", {}))
    # A record left out with one donor counts once, and not at all when another donor gave it.
    built = {variant["rrc_expression"] for variants in targets.values() for variant in variants}
    dropped = {}
    for card_id, report in ran:
        for drop in report["dropped_records"]:
            if drop["expression"] not in built and drop["reason"] != ALREADY_THERE:
                dropped.setdefault(drop["expression"], {"donor_card": card_id, **drop})
    merged = {key: value for key, value in last.items()}
    merged.update({key: value for key, value in first.items() if key.endswith("_before")})
    merged.update({
        "endc_added": sum(report["endc_added"] for _, report in ran),
        "lowered_records": sum(report["lowered_records"] for _, report in ran),
        "targets": targets,
        "dropped_records": list(dropped.values()),
        "endc_route_rows_appended": {number: rows[number] for number in sorted(rows, key=int)},
        "added_by_donor": {card_id: report["endc_added"] for card_id, report in ran},
        "skipped_donors": {card_id: report["skipped"] for card_id, report in reports if "skipped" in report},
    })
    return merged
