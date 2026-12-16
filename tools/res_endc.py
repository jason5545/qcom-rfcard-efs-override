#!/usr/bin/env python3
"""Add EN-DC combos to an RF card's RES, with each route translated from a donor card.

RES field 5 holds the EN-DC route tables next to the LTE ones, in the same format (uint16 route IDs ending in
0x1fff / 0x3fff, a route ID being a field 6.3 mapping): field 100 / 102 / 104 / 106 for 2 / 3 / 4 / 5 band
components, LTE components first. NR-CA has 68 / 70 / 72 / 74 / 76. A descriptor's byte 2 has the RX layers in its
high nibble (1 = 2RX, 2 = 4RX) and the technology in its low nibble (2 = LTE, 7 = NR). The second index of a mapping
picks the single-radio resource from field 5.31 for an LTE component and from field 5.61 for an NR one (an NR
component spanning contiguous carriers, descriptor byte 4 bit 0x10, indexes 5.65 / 5.66 instead; not built here).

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
(resource_receivers; no stock row of any card does); LTE path pairs between two mid/high
bands, and pairs between an LTE band and an NR band on the same front end (n1, n3), must be ones the stock rows
show together. n77 / n78 / n79 run on their own receive chains (0542: 136-139), so their pairs with LTE are not
held to that. With lowering on, an LTE component the base cannot express (B7 at 4RX on 0542) takes one of the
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
    """The 18 values of a field 5.31 / 5.61 entry: v[2,4,6,8] RX and v[10,12] TX sig_paths (255 = unused)."""
    values = packed_varints(field(protobuf_fields(field(protobuf_fields(entry), 1)[6]), 1)[6])
    if len(values) != 18:
        raise ValueError(f"resource entry has {len(values)} values instead of 18")
    return tuple(values)


def encode_resource(values):
    packed = b"".join(encode_varint(value) for value in values)
    inner = b"\x0a" + encode_varint(len(packed)) + packed
    return b"\x0a" + encode_varint(len(inner)) + inner


def resource_paths(values):
    return [v for v in values[2:14:2] if v != 255]


def rx_paths(values):
    return [v for v in values[2:10:2] if v != 255]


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


def tx_count(values):
    return sum(v != 255 for v in values[10:14:2])


REASSIGN_LIMIT = 200_000


def resource_shape(values):
    return sum(v != 255 for v in values[2:10:2]), sum(v != 255 for v in values[10:14:2])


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


class Rrc:
    """The EN-DC part of RES field 7."""

    def __init__(self, rrc_raw):
        self.raw = rrc_raw
        f = protobuf_fields(rrc_raw)
        self.bgs = field(f, 1)[6]
        refs = field(f, 5)[6]
        count = field(f, 9)[6]
        self.refs = [struct.unpack_from("<HH", refs, i) for i in range(0, len(refs), 4)][:count]
        if len(self.refs) != count or len(refs) != 4 * count:
            raise ValueError("RRC field 7.5 does not hold 7.9 references")
        index = field(f, 14)[6]
        self.index = list(struct.unpack(f"<{len(index) // 2}H", index))
        self.offsets = packed_varints(field(f, 15)[6])
        props = field(f, 16)[6]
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
            raise ValueError("RRC field 7.14 / 7.15 layout not understood")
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


def cmn_paths(cmn_raw):
    """sig_path -> (receive chain byte, LNA inputs, {(switch device, port): state}) from the card's cmn."""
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
            if kind == 0 and device == 48 and setting and receive is None:
                receive = setting[0]
            elif kind == 13:
                lna.add((device, port))
            elif kind == 1 and setting:
                switches[(device, port)] = setting[0]
        out[path] = (receive, frozenset(lna), switches)
    return out


class EndcTranslator:
    """Translates donor EN-DC rows to the base card's resources and checks them against its cmn and stock rows."""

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
                            for k in range(2, 14, 2):
                                if bv[k] != 255 and dv[k] != 255:
                                    self.votes[(b["band"], dv[k])][bv[k]] += weight
        counts = collections.defaultdict(collections.Counter)
        for values in stock.r31 + stock.r61:
            for k in range(2, 14, 2):
                if values[k] != 255:
                    counts[values[k]][values[k + 1]] += 1
        self.associated = {path: top_path(counter) for path, counter in counts.items()}
        self.pairs = set()
        self.mixed_switches = set()
        # Resource pairs that hold a PLL together on two bands of one base row (resource_receivers); empty on every
        # stock card.
        self.shared_receivers = set()
        # The base's own resources per (technology, band, RX count, TX count), for components whose translated
        # resources put two bands on one PLL (plan).
        own = collections.defaultdict(set)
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
                    if not c["contiguous"]:
                        values = tuple(c["resources"][0])
                        own[(c["tech"], c["band"], len(rx_paths(values)), tx_count(values))].add(values)
                    for values in c["resources"]:
                        self.rx_sets[(c["tech"], c["band"])].add(frozenset(rx_paths(values)))
                        self.tx_sets[(c["tech"], c["band"])].add(frozenset(v for v in values[10:14:2] if v != 255))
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
                            sa = self.switches(rx_paths(va))
                            sc = self.switches(rx_paths(vc))
                            self.mixed_switches.update(k for k in sa.keys() & sc.keys() if sa[k] != sc[k])
        # Lowering candidates: the base's own resources of a band and shape, those its EN-DC rows use first.
        self.candidates = {key: sorted(endc) + sorted(other - endc) for key, (endc, other) in candidates.items()}
        self.own = {key: sorted(values) for key, values in own.items()}

    def switches(self, paths):
        out = {}
        for p in paths:
            out.update(self.cmn.get(p, (None, frozenset(), {}))[2])
        return out

    def translate(self, comp):
        """The donor component's resource with the base card's sig_paths, or (None, reason)."""
        values = list(comp["resources"][0])
        for k in range(2, 14, 2):
            if values[k] == 255:
                continue
            votes = self.votes.get((comp["band"], values[k]))
            if not votes:
                tech = "B" if comp["tech"] == LTE_TECH else "n"
                return None, f"{tech}{comp['band']} sig_path {values[k]} has no base counterpart"
            path = top_path(votes)
            values[k] = path
            values[k + 1] = self.associated.get(path, values[k + 1])
        tech = "B" if comp["tech"] == LTE_TECH else "n"
        layers = rd.rx_layers(comp["descriptor"])
        if len(rx_paths(values)) != layers:
            return None, f"{tech}{comp['band']} resource has {len(rx_paths(values))} receive paths for {layers} layers"
        if frozenset(rx_paths(values)) not in self.rx_sets[(comp["tech"], comp["band"])]:
            return None, f"{tech}{comp['band']} receive paths {rx_paths(values)} are not a set the base card uses"
        tx = frozenset(v for v in values[10:14:2] if v != 255)
        if tx and tx not in self.tx_sets[(comp["tech"], comp["band"])]:
            return None, f"{tech}{comp['band']} transmit paths {sorted(tx)} are not a set the base card uses"
        return tuple(values), None

    def check(self, parts):
        """None when a row of (component, resource values) passes, else why not."""
        for (a, va), (c, vc) in itertools.combinations(parts, 2):
            if (a["tech"], a["band"]) == (c["tech"], c["band"]):
                continue
            label = f"{'B' if a['tech'] == LTE_TECH else 'n'}{a['band']}/{'B' if c['tech'] == LTE_TECH else 'n'}{c['band']}"
            if set(resource_paths(va)) & set(resource_paths(vc)):
                return f"{label} repeat a sig_path"
            if resource_receivers(va) & resource_receivers(vc) and (tuple(va), tuple(vc)) not in self.shared_receivers:
                return f"{label} hold one receiver"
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
                continue
            if (a["tech"] == NR_TECH and a["band"] in SEPARATE_NR_BANDS) or (
                    c["tech"] == NR_TECH and c["band"] in SEPARATE_NR_BANDS):
                continue
            if a["tech"] == NR_TECH and c["tech"] == NR_TECH:
                continue
            unseen = sum(frozenset((p, q)) not in self.pairs for p in resource_paths(va) for q in resource_paths(vc))
            if unseen:
                return f"{label}: {unseen} sig_path pairs the base card never routes together"
        return None

    def plan(self, comps, lower):
        """(resources per component, lowered component indexes) or (None, reason).

        Every component takes its translated resource; with [lower], an LTE mid/high-band component may instead take
        one of the base's own 2RX resources of its band with the same TX count (the fewest such components first,
        then the first combination in order that passes [check])."""
        exact = []
        reasons = []
        for comp in comps:
            if comp["contiguous"]:
                return None, "NR contiguous carriers (5.65 / 5.66) are not built"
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
                        options.append([self.stock.r31[b] for b in self.candidates.get((comp["band"],) + shape, [])])
                    elif exact[i] is not None:
                        options.append([exact[i]])
                    else:
                        options.append([])
                for combo in itertools.product(*options):
                    if self.check(list(zip(comps, combo))) is None:
                        lowered = [i for i in chosen if rd.rx_layers(comps[i]["descriptor"]) == 4]
                        return list(combo), lowered
        return self.reassign(comps, exact, lower, reasons[0])

    def reassign(self, comps, exact, lower, reason):
        """The row with the base's own resources, on PLLs the bands do not share: (resources, lowered) or (None, reason).

        Each component may keep its translated resource or take one of the base's own of its band, RX count (the
        descriptor's layers) and TX count; with [lower], a 4RX LTE mid/high-band component may also take a 2RX one.
        The first combination in itertools.product order that passes [check] wins; rows of more than REASSIGN_LIMIT
        combinations are left out."""
        options = []
        for i, comp in enumerate(comps):
            key = (comp["tech"], comp["band"], rd.rx_layers(comp["descriptor"]), tx_count(comp["resources"][0]))
            choices = ([exact[i]] if exact[i] is not None else []) + self.own.get(key, [])
            if lower and comp["tech"] == LTE_TECH and comp["band"] not in LOW_BANDS and key[2] == 4:
                choices += self.own.get(key[:2] + (2,) + key[3:], [])
            if not choices:
                return None, reason
            options.append(choices)
        count = 1
        for choices in options:
            count *= len(choices)
        if count > REASSIGN_LIMIT:
            return None, reason
        for combo in itertools.product(*options):
            if self.check(list(zip(comps, combo))) is None:
                lowered = [i for i, (comp, values) in enumerate(zip(comps, combo))
                           if rd.rx_layers(comp["descriptor"]) == 4 and len(rx_paths(values)) == 2]
                return list(combo), lowered
        return None, reason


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


def add_endc(raw, stock_raw, donor_raw, cmn_raw, lte_bands=DEFAULT_LTE_BANDS, nr_bands=DEFAULT_NR_BANDS, lower=False):
    """The RES [raw] (the base card, possibly with LTE combos added) with the donor's EN-DC combos of the given
    bands that the base lacks. [stock_raw] is the base card as shipped: votes, stock pairs and switch states are
    learned from it. Returns (new raw, report). Raises ValueError (NO_ENDC / NO_DONOR_ENDC) when either card has no
    EN-DC table: nothing is added to a card that has none."""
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
    translator = EndcTranslator(stock, donor, cmn_raw)

    base_records = [rrc.record(k) for k in range(len(rrc.refs))]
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
        if any(bg_get(bg, "tech") == 2 and bg_get(bg, "dl_bw_class") > 1 for bg in bgs):
            drop("NR contiguous carriers (5.65 / 5.66) are not built")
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
    descriptors = list(card.descriptors)
    mappings = list(card.mappings)
    r31 = list(card.r31)
    r61 = list(card.r61)
    lookup = {"d": {}, 31: {}, 61: {}, "m": {}}
    for i, d in enumerate(descriptors):
        lookup["d"].setdefault(d, i)
    for i, v in enumerate(r31):
        lookup[31].setdefault(v, i)
    for i, v in enumerate(r61):
        lookup[61].setdefault(v, i)
    for i, (a, b) in enumerate(mappings):
        lookup["m"].setdefault((descriptors[a], b), i)

    def index_of(table, key, item):
        if item not in lookup[key]:
            table.append(item)
            lookup[key][item] = len(table) - 1
        return lookup[key][item]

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
            row_resources.setdefault(tuple(row), None if any(c["contiguous"] for c in comps) else [c["resources"][0] for c in comps])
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
                                "reason": "the base card routes these descriptors as contiguous NR"})
                continue
            plan["row"] = sig_rows[key]
            plan["resources"] = resources
        kept.append(plan)
    planned = kept
    if not planned:
        return raw, report

    appended = collections.defaultdict(list)
    for plan in planned:
        if "row" in plan:
            continue
        route_ids = []
        for d, tech, values in zip(plan["descriptors"], plan["techs"], plan["resources"]):
            b = index_of(r61, 61, values) if tech == NR_TECH else index_of(r31, 31, values)
            mkey = (d, b)
            if mkey not in lookup["m"]:
                mappings.append((index_of(descriptors, "d", d), b))
                lookup["m"][mkey] = len(mappings) - 1
            route_ids.append(lookup["m"][mkey])
        row = route_ids + [plan["terminator"]]
        plan["row"] = row
        appended[plan["field"]].append(row)
        sig_rows[(plan["field"], tuple(sorted(descriptor_signature(d) for d in plan["descriptors"])))] = row
        row_resources[tuple(row)] = list(plan["resources"])

    final_rows = {number: list(table) for number, table in card.rows.items()}
    for number in ENDC_FIELDS:
        table = card.rows.get(number, [])
        keys = [row_key(r, descriptors, mappings) for r in table]
        if any(keys[i] < keys[i - 1] for i in range(1, len(keys))):
            raise ValueError(f"base EN-DC field {number} is not in order; cannot insert rows into it")
    for number, added in appended.items():
        merged = list(card.rows.get(number, []))
        for row in added:
            keys = [row_key(r, descriptors, mappings) for r in merged]
            merged.insert(upper_bound(keys, row_key(row, descriptors, mappings)), row)
        final_rows[number] = merged

    new_field6 = replace_fields(card.top6, {
        1: b"".join(descriptors), 2: len(descriptors),
        3: b"".join(struct.pack("<HH", a, b) for a, b in mappings), 4: len(mappings),
    })
    entries = protobuf_fields(card.field5)
    replacements = {}
    inserts = []
    for number in sorted(appended):
        payload = b"".join(struct.pack(f"<{len(r)}H", *r) for r in final_rows[number])
        if any(e[0] == number for e in entries):
            replacements[number] = payload
        else:
            lower_fields = [n for n in ENDC_FIELDS if n < number and (any(e[0] == n for e in entries) or n in [i[1] for i in inserts])]
            if not lower_fields:
                raise ValueError(f"cannot place new EN-DC route field {number}")
            inserts.append((max(lower_fields), number, payload))
    if len(r31) > len(card.r31):
        replacements[32] = len(r31)
    if len(r61) > len(card.r61):
        replacements[62] = len(r61)
    field5 = replace_fields(card.field5, replacements) if replacements else card.field5
    for existing, number, payload in inserts:
        field5 = insert_after(field5, existing, number, payload)
    if len(r31) > len(card.r31):
        field5 = insert_repeated_after(field5, 31, [encode_resource(v) for v in r31[len(card.r31):]])
    if len(r61) > len(card.r61):
        field5 = insert_repeated_after(field5, 61, [encode_resource(v) for v in r61[len(card.r61):]])

    # RRC side.
    bg_list = [rrc.bg(i) for i in range(len(rrc.bgs) // 12)]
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
            same = [b for b in bg_list[:len(rrc.bgs) // 12] if bg_get(b, "tech") == bg_get(bg, "tech")
                    and bg_get(b, "band") == bg_get(bg, "band")]
            pick = [b for b in same if (bg_get(b, "ul_bw_class") > 0) == (bg_get(bg, "ul_bw_class") > 0)] or same
            if pick:
                bg = bg_set(bg, "ul_qam_cap_index", bg_get(pick[0], "ul_qam_cap_index"))
                bg = bg_set(bg, "num_tx_meeting_combo_pc", bg_get(pick[0], "num_tx_meeting_combo_pc"))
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
    if check.descriptors[:len(card.descriptors)] != card.descriptors or check.mappings[:len(card.mappings)] != card.mappings:
        raise ValueError("original descriptors or mappings changed")
    if check.r31[:len(card.r31)] != card.r31 or check.r61[:len(card.r61)] != card.r61:
        raise ValueError("original 5.31 / 5.61 resources changed")
    for number in list(LTE_FIELDS) + list(NRCA_FIELDS):
        if check.rows.get(number) != card.rows.get(number):
            raise ValueError(f"route field {number} changed")
    for number in ENDC_FIELDS:
        kept = [r for r in check.rows.get(number, []) if r not in appended.get(number, [])]
        if kept != card.rows.get(number, []):
            raise ValueError(f"original EN-DC field {number} changed")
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
        number = ENDC_TABLE_FOR_COMPONENTS[len(bgs)]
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
        if [c["resources"][0] for c in comps] != list(plan["resources"]):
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
        "lte_resources_after_endc": len(r31), "nr_resources_before": len(card.r61), "nr_resources_after": len(r61),
        "descriptors_after_endc": len(descriptors), "mappings_after_endc": len(mappings),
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
