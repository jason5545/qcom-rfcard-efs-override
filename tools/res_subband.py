#!/usr/bin/env python3
"""Give a card the B28 / n28 sub-bands (28A / 28B) another card defines, in cmn and RES (docs/findings.md).

  res_subband.py BASE_MBN DONOR_MBN --output-dir DIR [--res RES_DAT] [--keep-28a] [--b20-port | --28a-port]

The international cards (0550, 0850) split B28 and n28 in two; the China card 0542 does not. What the split is made
of, all read off the donor:

cmn
  field 2.3 / 2.5   the split LTE / NR bands and their sub-bands; 2.4 the EARFCN switch points; 2.6 the ranges (kHz)
  1.31              the sig_path list (1.31.1 is its count)
  1.42              one 60-byte record per path; u16[12..15] name the sub-band group (76, 298 on both of 0850's)
  1.43              the bands of each path, with the sub-band (field 3: 0 / 1 split, 4 not split)
  1.44              the device chain of each path

RES field 4
  4.30 / 4.33       a path table per LTE / NR band: RX (sub 1) and TX (sub 2) records of 104 bytes. u16[4] path,
                    u16[8] / u16[9] record indexes (TX records index the RX records), u16[12] a pair id, u16[14..15]
                    one u32: bits 0-11 the path, bits 12-23 the TX path (the same number on TX records, 0xfff on RX
                    ones; every record of the 254 stock cards read), bits 24-31 not known
  4.21 / 4.24       per band, keyed (technology, band, 4), in the same order as 4.30 / 4.33: lists of RX record indexes

For every base path of a split band (sub-band 4) a twin is added, numbered after the base's last path:

- the base path's sub-band becomes 0 and the twin's 1 (1.43), the pair is named in 1.42, the twin is appended to
  1.31 / 1.42 / 1.43 / 1.44;
- the twin's chain is the base path's own with the donor's sub-band 0 -> 1 differences applied (switch state, PA and
  LNA settings). Each base path is matched to the donor path with the same direction, the same bands and the most
  equal chain elements. A changed element the base chain lacks is inserted where the donor has it. Chain elements are
  compared by the RFFE device they stand for: an element's port is only the card's own running number (1.2 maps it to
  a device of 1.1), so the donor's chains are first put in the base's numbers (PortMap);
- the donor's 2.3-2.6 are inserted into the base's field 2;
- in RES, only a band whose donor table lists the donor's twins gets twin records (0850: n28, not B28). Each run of
  records of one path is followed by its twins: the donor's A -> B differences applied (u16[12] + the donor's
  step, the other columns where the donor maps a value one way), both paths of u16[14..15] onto the base's own twins,
  u16[8] / u16[9] renumbered, and
  the band's 4.21 / 4.24 index lists renumbered.

For a board without a 28B part, as the China OnePlus 13 (all change the cmn only, after the split):

- --keep-28a: a carrier stays in sub-band 0 as long as it fits there. The stock 2.4 tables move it to sub-band 1 as
  soon as it fits in that one, which takes FET 9435 (778-783 MHz) off the 28A part that receives and transmits it;
- --b20-port: an RX twin takes the settings of the B20 path on the same devices. B20's filter (791-821 MHz) passes most
  of 9560 (783-803 MHz), where the port the donor names has nothing on it;
- --28a-port: instead, every twin with LTE B28 takes the settings of the path it is the twin of, so LTE's 28B receives
  and transmits through 28A's own part, as the card does without the split. On the China OnePlus 13 that part received
  9560 as well as B20's (2026-12-18); what of 9560's uplink (728-748 MHz) passes it is the part below 733 MHz.

Nothing else in either file changes. The outputs are DATs in the MBN layout (`07 <meta> <size> <zlib>`), as
res_twca_routes.py writes them; dat_to_efs.py turns them into the EFS layout. With --res the RES side is applied to
that DAT (a res_twca_routes.py output, either layout) instead of the base card's own.
"""

import argparse
import collections
import hashlib
import json
import struct
import zlib
from pathlib import Path

from res_cht5cc import encode_varint, protobuf_fields, read_card, read_varint
from res_endc import Card
from res_roundtrip import build_dat
from res_twca_routes import base_card_id, card_cmn

LTE, NR = 8, 19
NOT_SPLIT = 4
SUPPORTED = {(LTE, 27), (NR, 13)}  # cmn band numbers of B28 and n28
# B28's EARFCNs and B28 / n28's kHz, per direction (3GPP TS 36.101 / 38.101-1): what a 2.4 / 2.6 entry spans names its band
B28_EARFCN = ((9210, 9659), (27210, 27659))
B28_KHZ = ((703000, 748000), (758000, 803000))
RECORD_42 = 60
RECORD_1 = 60   # a device of cmn 1.1: 15 u32, [4] bus, [6] manufacturer, [7] product, [8] revision, [9] / [11] USIDs
RECORD_2 = 16   # an element of cmn 1.2: u16 type, u16 device, u32 port, u32 index into 1.1, u32
NONE16 = 0xFFFF
# RES field 4 per modem generation: the record size, and (path tables, per-band index lists) per technology. The columns
# the sub-bands touch are the same u16s in both.
RES_LAYOUTS = (
    {"record": 104, LTE: (30, 21), NR: (33, 24), "counts": {LTE: 4, NR: 7}},  # SM8750 (OnePlus 13)
    {"record": 96, LTE: (33, 22), NR: (36, 25), "counts": {LTE: 5, NR: 8}},   # SM8850 (OnePlus 15, Ace 6T)
)
# In a band's count entry: the one list (of the field 4s) whose record indexes are TX ones; the others' are RX
TX_LIST = 6
# A donor with the base's B28 / n28 chains still has to share this part of the base's paths (leave-one-out, findings.md)
SAME_BOARD = 1 / 3
# u16[14..15] bits 12-23 of an RX record
NO_TX = 0xFFF
B20 = (LTE, 19)
B28 = (LTE, 27)
# The narrowest carrier of each 2.4 field 5 value, kHz: 3, 3, 5, 10, 15, 20, 20 MHz give the stock switch points
BANDWIDTH_KHZ = (3000, 3000, 5000, 10000, 15000, 20000, 20000)


# ---------------------------------------------------------------- protobuf entries

def entries(data):
    """[number, wire, value, raw] for each field; raw is None once value is changed."""
    return [[f[0], f[1], f[6], data[f[2]:f[5]]] for f in protobuf_fields(data)]


def encode(number, wire, value):
    key = encode_varint(number << 3 | wire)
    if wire == 0:
        return key + encode_varint(value)
    if wire == 2:
        return key + encode_varint(len(value)) + value
    raise ValueError("only varint and length-delimited fields are written")


def join(ents):
    return b"".join(e[3] if e[3] is not None else encode(e[0], e[1], e[2]) for e in ents)


def setv(entry, value):
    entry[2] = value
    entry[3] = None


def new_entry(number, wire, value):
    return [number, wire, value, None]


def only(ents, number):
    found = [e for e in ents if e[0] == number]
    if len(found) != 1:
        raise ValueError(f"field {number}: expected one entry, found {len(found)}")
    return found[0]


def packed(data):
    out, pos = [], 0
    while pos < len(data):
        value, pos = read_varint(data, pos)
        out.append(value)
    return out


def pack(values):
    return b"".join(encode_varint(v) for v in values)


def read_dat(data):
    """Decompressed payload of a DAT in either layout: EFS `07 <size> <zlib>` or MBN `07 <meta> <size> <zlib>`."""
    if data[0] != 0x07:
        raise ValueError("not a DAT")
    for offset in (1, 2):
        size = struct.unpack_from("<I", data, offset)[0]
        try:
            raw = zlib.decompress(data[offset + 4:])
        except zlib.error:
            continue
        if len(raw) == size:
            return raw
    raise ValueError("DAT size field does not match either layout")


# ---------------------------------------------------------------- cmn

def band_entries(entry43):
    """[(technology, band, sub-band)] of a 1.43 entry."""
    out = []
    for e in entries(entry43):
        if e[0] != 2:
            continue
        sub = {x[0]: x[2] for x in entries(e[2]) if x[1] == 0}
        band_msg = [x for x in entries(e[2]) if x[0] == 2 and x[1] == 2]
        band = {x[0]: x[2] for x in entries(band_msg[0][2])}.get(1, 0) if band_msg else 0
        out.append((sub.get(1, 0), band, sub.get(3, 0)))
    return out


def path_kind(entry43):
    return {e[0]: e[2] for e in entries(entry43) if e[1] == 0}.get(1, 0)


def set_sub_bands(entry43, split, value):
    """entry43 with the sub-band of every split (technology, band) set to value (0 is written as absent)."""
    top = entries(entry43)
    for e in top:
        if e[0] != 2:
            continue
        inner = entries(e[2])
        tech = {x[0]: x[2] for x in inner if x[1] == 0}.get(1, 0)
        band_msg = [x for x in inner if x[0] == 2 and x[1] == 2]
        band = {x[0]: x[2] for x in entries(band_msg[0][2])}.get(1, 0) if band_msg else 0
        if (tech, band) not in split:
            continue
        subs = [x for x in inner if x[0] == 3]
        if value == 0:
            inner = [x for x in inner if x[0] != 3]
        elif subs:
            setv(subs[0], value)
        else:
            at = max(i for i, x in enumerate(inner) if x[0] <= 2) + 1
            inner.insert(at, new_entry(3, 0, value))
        setv(e, join(inner))
    return join(top)


def chain_elements(chain):
    """(count, [(key, setting, raw element entry)]) of a 1.44 chain; key is (type, device, port)."""
    ents = entries(chain)
    count = {e[0]: e[2] for e in ents if e[1] == 0}.get(1)
    elements = []
    for e in ents:
        if e[0] != 2:
            continue
        values = {x[0]: x[2] for x in entries(e[2]) if x[1] == 0}
        setting = next((x[2] for x in entries(e[2]) if x[0] == 4 and x[1] == 2), b"")
        elements.append(((values.get(1, 0), values.get(2, 0), values.get(3, 0)), setting, e))
    if count != len(elements):
        raise ValueError("chain count does not match its elements")
    return count, elements


def with_setting(element_entry, setting):
    inner = entries(element_entry[2])
    setv(only(inner, 4), setting)
    out = list(element_entry)
    setv(out, join(inner))
    return out


def with_port(element_entry, port):
    inner = [e for e in entries(element_entry[2]) if e[0] != 3]
    if port:  # 0 is written as absent
        at = max(i for i, e in enumerate(inner) if e[0] < 3) + 1
        inner.insert(at, new_entry(3, 0, port))
    out = list(element_entry)
    setv(out, join(inner))
    return out


class PortMap:
    """A donor's chains in the base card's element numbers.

    The port of a chain element counts the elements of its card: B28's switch on the OnePlus 15 is (1, 52, 1) on 0305
    and 0307 and (1, 52, 18) on 0310, the same device (bus 0x21, 217:d13, USID 1) each time. (type, device) and the
    RFFE device it stands for name the element on any card; elements of no RFFE device keep their numbers."""

    def __init__(self, base, donor):
        self.donor = donor.elements()
        self.base = {}
        for key, identity in base.elements().items():
            # Two elements of one device with one number cannot be told apart: None, so neither is used.
            name = (key[:2], identity)
            self.base[name] = None if name in self.base else key

    def key(self, key):
        """The base's key of a donor element, or None when the base card does not have that device."""
        identity = self.donor.get(key)
        return key if identity is None else self.base.get((key[:2], identity))

    def chain(self, raw):
        """[(base key or None, setting, raw element entry in the base's numbers)] of a donor chain."""
        out = []
        for key, setting, e in chain_elements(raw)[1]:
            mapped = self.key(key)
            out.append((mapped, setting, e if mapped in (None, key) else with_port(e, mapped[2])))
        return out

    def raw(self, raw):
        """A donor chain written in the base's numbers, or None when it uses a device the base does not have."""
        elements = iter(self.chain(raw))
        out = []
        for e in entries(raw):
            if e[0] == 2:
                key, _, e = next(elements)
                if key is None:
                    return None
            out.append(e)
        return join(out)


class Cmn:
    def __init__(self, raw):
        self.top = entries(raw)
        self.inner_entry = only(self.top, 1)
        self.inner = entries(self.inner_entry[2])
        self.f31_entry = only(self.inner, 31)
        self.f31 = entries(self.f31_entry[2])
        self.paths = []
        for e in self.f31:
            if e[0] == 2:
                self.paths.append({x[0]: x[2] for x in entries(e[2])}.get(1, 0))
        if only(self.f31, 1)[2] != len(self.paths):
            raise ValueError("cmn 1.31.1 does not count the paths")
        self.f42_entry = only(self.inner, 42)
        if len(self.f42_entry[2]) != RECORD_42 * len(self.paths):
            raise ValueError("cmn 1.42 is not one 60-byte record per path")
        self.e43 = [e for e in self.inner if e[0] == 43]
        self.e44 = [e for e in self.inner if e[0] == 44]
        if not len(self.e43) == len(self.e44) == len(self.paths):
            raise ValueError("cmn 1.43 / 1.44 do not follow the path list")
        self.index = {p: i for i, p in enumerate(self.paths)}
        self.f2_entry = only(self.top, 2)
        self.f2 = entries(self.f2_entry[2])

    def record42(self, path):
        return list(struct.unpack_from("<30H", self.f42_entry[2], self.index[path] * RECORD_42))

    def bands(self, path):
        return band_entries(self.e43[self.index[path]][2])

    def kind(self, path):
        return path_kind(self.e43[self.index[path]][2])

    def chain(self, path):
        return chain_elements(self.e44[self.index[path]][2])

    def elements(self):
        """{(type, device, port): RFFE identity} of cmn 1.2; None where it is no RFFE device."""
        devices = only(self.inner, 1)[2]
        out = {}
        for kind, device, port, index, _ in struct.iter_unpack("<HHIII", only(self.inner, 2)[2]):
            identity = None
            if (index + 1) * RECORD_1 <= len(devices):
                d = struct.unpack_from("<15I", devices, index * RECORD_1)
                if 0x100 <= d[6] < 0xA00:  # a manufacturer ID, as rffe_parse.py tells them
                    identity = (d[4], d[6], d[7], d[8], d[9], d[11])
            out[(kind, device, port)] = identity
        return out

    def split_bands(self):
        """{(technology, band): sorted sub-bands} from field 2.3 (LTE) and 2.5 (NR)."""
        out = collections.defaultdict(set)
        for number, tech in ((3, LTE), (5, NR)):
            for e in self.f2:
                if e[0] == number:
                    values = {x[0]: x[2] for x in entries(e[2])}
                    out[(tech, values.get(2, 0))].add(values.get(1, 0))
        return {k: sorted(v) for k, v in out.items()}

    def twins(self):
        """{sub-band 0 path: sub-band 1 path} from 1.42 u16[12..13]."""
        out = {}
        for path in self.paths:
            r = self.record42(path)
            if r[12] == path and r[13] != NONE16:
                out[path] = r[13]
        return out

    def serialize(self):
        setv(self.f31_entry, join(self.f31))
        setv(self.inner_entry, join(self.inner))
        setv(self.f2_entry, join(self.f2))
        return join(self.top)


def span(entry, low, high):
    """(lowest, highest) of a 2.4 / 2.6 entry's ranges."""
    ranges = [{x[0]: x[2] for x in entries(e[2])} for e in entries(entry[2]) if e[0] == 2]
    return min(r.get(low, 0) for r in ranges), max(r.get(high, 0) for r in ranges)


def b28_fields(f2):
    """The 2.3-2.6 entries of B28 and n28 in a cmn's field 2, whatever else it splits.

    2.3 / 2.5 name their band. 2.4 gives EARFCNs and 2.6 kHz, so the span does. NR band 41 (SUL on the same uplink,
    0300 / 0400 / 0541) has a 2.6 entry of its own with n28's uplink bytes; one of the two is taken. Checked on
    OnePlus 15: 0305 (splits B41 only) given these entries has byte for byte the 2.3-2.6 of 0306, which splits both."""
    out = []
    for e in f2:
        if e[0] in (3, 5):
            tech = LTE if e[0] == 3 else NR
            keep = (tech, {x[0]: x[2] for x in entries(e[2])}.get(2, 0)) in SUPPORTED
        elif e[0] == 4:
            keep = span(e, 1, 2) in B28_EARFCN
        elif e[0] == 6:
            keep = span(e, 2, 3) in B28_KHZ and all(o[3] != e[3] for o in out if o[0] == 6)
        else:
            keep = False
        if keep:
            out.append(e)
    counts = collections.Counter(e[0] for e in out)
    if any(counts[n] != 2 for n in (3, 4, 5, 6)):
        raise SystemExit(f"donor's B28 / n28 entries in field 2.3-2.6 are {dict(counts)}, not two of each")
    return out


def match_donor_path(base, path, donor, donor_twins, split, ports):
    """The donor's sub-band 0 path that plays this base path's part: same direction and bands, most equal elements.
    Donor paths that match equally are one answer when they give the twin the same chain."""
    def key_bands(card, p):
        return sorted((t, b) for t, b, _ in card.bands(p))

    want = key_bands(base, path)
    kind = base.kind(path)
    _, base_elements = base.chain(path)
    base_set = {(k, s) for k, s, _ in base_elements}
    scored = []
    for d in donor_twins:
        # A path whose 1.42 u16[2] names another path is a second instance of that one (0850's 538 -> 76).
        if donor.record42(d)[2] != d or donor.kind(d) != kind or key_bands(donor, d) != want:
            continue
        if any(s != 0 for t, b, s in donor.bands(d) if (t, b) in split):
            continue
        elements = ports.chain(donor.e44[donor.index[d]][2])
        scored.append((sum((k, s) in base_set for k, s, _ in elements), d))
    if not scored:
        raise SystemExit(f"base path {path}: no donor sub-band 0 path with its direction and bands")
    scored.sort(reverse=True)
    if scored[0][0] == 0:
        raise SystemExit(f"base path {path}: no donor path shares a chain element with it")
    best = [d for n, d in scored if n == scored[0][0]]
    if len(best) > 1:
        chain = lambda card, p: card.e44[card.index[p]][2]
        outcomes = set()
        for d in best:
            try:
                outcomes.add(twin_chain(chain(base, path), chain(donor, d), chain(donor, donor_twins[d]), ports)[0])
            except SystemExit as refused:
                outcomes.add(str(refused))
        if len(outcomes) > 1 or isinstance(next(iter(outcomes)), str):
            raise SystemExit(f"base path {path}: donor paths {best} match it equally and give different twins")
    return best[0]


def twin_chain(base_chain_raw, donor_a_raw, donor_b_raw, ports):
    """The base chain with the donor's A -> B element differences applied; returns (raw, list of changes)."""
    count, base_elements = chain_elements(base_chain_raw)
    if [k for k, _, _ in chain_elements(donor_a_raw)[1]] != [k for k, _, _ in chain_elements(donor_b_raw)[1]]:
        raise SystemExit("donor sub-band 0 and 1 chains do not have the same elements")
    a_elements, b_elements = ports.chain(donor_a_raw), ports.chain(donor_b_raw)
    out = [list(e) for _, _, e in base_elements]
    keys = [k for k, _, _ in base_elements]
    base_setting = {k: s for k, s, _ in base_elements}
    changes = []
    for position, ((key, a_setting, _), (_, b_setting, b_entry)) in enumerate(zip(a_elements, b_elements)):
        if a_setting == b_setting:
            continue
        if key is None:
            raise SystemExit(f"donor element {chain_elements(donor_a_raw)[1][position][0]}: the base card does not "
                             "have that device")
        if key in base_setting:
            if base_setting[key] != a_setting:
                raise SystemExit(f"element {key}: base setting {base_setting[key].hex()} is not the donor's "
                                 f"sub-band 0 one {a_setting.hex()}")
            i = keys.index(key)
            out[i] = with_setting(out[i], b_setting)
            changes.append({"element": key, "from": a_setting.hex(), "to": b_setting.hex()})
        else:
            # Inserted only when the base chain does not use that device at all: the same device on another port
            # means the front end is wired differently (0550's B28 switch is on port 1, 0542's on port 0).
            other = [k for k in base_setting if k[:2] == key[:2]]
            if other:
                raise SystemExit(f"element {key}: the base chain has that device on {other}; wired differently")
            before = [k for k, _, _ in a_elements[:position] if k in keys]
            at = keys.index(before[-1]) + 1 if before else 0
            out.insert(at, list(b_entry))
            keys.insert(at, key)
            changes.append({"element": key, "inserted": b_setting.hex()})
    ents = entries(base_chain_raw)
    first = next(i for i, e in enumerate(ents) if e[0] == 2)
    if any(e[0] != 2 for e in ents[first:]):
        raise SystemExit("chain has fields after its elements; layout not handled")
    head = [list(e) for e in ents[:first]]
    setv(only(head, 1), len(out))
    return join(head + out), changes


def shared_paths(base, donor):
    """How many of the base's paths, on any band, the donor has too: same direction, bands and device chain."""
    ports = PortMap(base, donor)

    def key(card, path, chain):
        return card.kind(path), tuple(sorted((t, b) for t, b, _ in card.bands(path))), chain

    def donor_chain(raw):
        try:
            return ports.raw(raw)
        except ValueError:  # a chain that does not read (0542 has four empty ones) is compared as it is
            return raw

    have = {key(donor, p, donor_chain(donor.e44[donor.index[p]][2])) for p in donor.paths}
    return sum(key(base, p, base.e44[base.index[p]][2]) in have for p in base.paths)


def same_paths(base_raw, donor_raw):
    """The donor's paths the base card has as they are: the same path number, direction and bands, and the same device
    chain, element for element with the same settings (the donor's chain put in the base's element numbers, PortMap).

    Such a path is the same RF path on both cards, whatever the card. On the Ace 6T's 0355 and its sister cards
    0351-0353 (the same China bands, a second transmit chain more) 169-171 paths are; of 0351's other 36, 12 use the
    second chain's devices, 3 are not on 0355, 15 run through other devices or settings and 6 serve other bands there.
    Cards of other boards share two or three. Empty when either cmn does not read as Cmn
    (SM8975 keeps its chains in other fields); a chain that does not read is not one of them."""
    try:
        base, donor = Cmn(base_raw), Cmn(donor_raw)
        ports = PortMap(base, donor)
    except Exception:  # RfCardSubband.samePaths: any failure to read
        return frozenset()
    out = set()
    for p in donor.paths:
        if p not in base.index:
            continue
        try:
            chain = ports.raw(donor.e44[donor.index[p]][2])
            if chain is None or chain != base.e44[base.index[p]][2] or donor.kind(p) != base.kind(p):
                continue
            if sorted((t, b) for t, b, _ in donor.bands(p)) != sorted((t, b) for t, b, _ in base.bands(p)):
                continue
        except Exception:
            continue
        out.add(p)
    return frozenset(out)


def add_cmn_sub_bands(base_raw, donor_raw):
    base, donor = Cmn(base_raw), Cmn(donor_raw)
    split = donor.split_bands()
    if not split:
        raise SystemExit("donor cmn defines no sub-bands (field 2.3 / 2.5)")
    if not SUPPORTED <= set(split):
        raise SystemExit(f"donor splits {sorted(split)}, not both B28 and n28 {sorted(SUPPORTED)}")
    split = {k: split[k] for k in split if k in SUPPORTED}
    if SUPPORTED & set(base.split_bands()):
        raise SystemExit("base cmn already splits B28 or n28")
    donor_twins = donor.twins()
    split_keys = set(split)
    ports = PortMap(base, donor)
    plan = []
    for path in base.paths:
        subs = [s for t, b, s in base.bands(path) if (t, b) in split_keys]
        if not subs:
            continue
        if any(s != NOT_SPLIT for s in subs):
            raise SystemExit(f"base path {path}: sub-band {subs} where {NOT_SPLIT} (not split) was expected")
        d = match_donor_path(base, path, donor, donor_twins, split_keys, ports)
        plan.append((path, d, donor_twins[d]))
    if not plan:
        raise SystemExit("base has no path of a split band")
    first_new = max(base.paths) + 1
    twins = {path: first_new + i for i, (path, _, _) in enumerate(plan)}

    records = bytearray(base.f42_entry[2])
    new_records, new43, new44, report = [], [], [], []
    for path, d, d_twin in plan:
        twin = twins[path]
        i = base.index[path]
        r = base.record42(path)
        r[12:14] = [path, twin]
        struct.pack_into("<30H", records, i * RECORD_42, *r)
        t = list(r)
        if r[2] == path:
            t[2] = twin
        elif r[2] in twins:
            t[2] = twins[r[2]]
        else:
            raise SystemExit(f"path {path}: 1.42 names path {r[2]}, which gets no twin")
        new_records.append(struct.pack("<30H", *t))
        a43 = base.e43[i][2]
        setv(base.e43[i], set_sub_bands(a43, split_keys, 0))
        new43.append(new_entry(43, 2, set_sub_bands(a43, split_keys, 1)))
        chain, changes = twin_chain(base.e44[i][2], donor.e44[donor.index[d]][2],
                                    donor.e44[donor.index[d_twin]][2], ports)
        new44.append(new_entry(44, 2, chain))
        report.append({"path": path, "twin": twin, "donor": d, "donor_twin": d_twin, "chain_changes": changes,
                       "same_chain": base.e44[i][2] == ports.raw(donor.e44[donor.index[d]][2])})
    setv(base.f42_entry, bytes(records) + b"".join(new_records))

    last31 = max(i for i, e in enumerate(base.f31) if e[0] == 2)
    for k, (path, _, _) in enumerate(plan):
        base.f31.insert(last31 + 1 + k, new_entry(2, 2, encode(1, 0, twins[path])))
    setv(only(base.f31, 1), len(base.paths) + len(plan))
    for number, new in ((43, new43), (44, new44)):
        last = max(i for i, e in enumerate(base.inner) if e[0] == number)
        base.inner[last + 1:last + 1] = new

    # Fields stay in number order, B28's entries ahead of what the base splits itself, as the stock cards have them.
    donor_part = b28_fields(donor.f2)
    for number in (3, 4, 5, 6):
        at = max((i for i, e in enumerate(base.f2) if e[0] < number), default=-1) + 1
        base.f2[at:at] = [list(e) for e in donor_part if e[0] == number]
    return base.serialize(), split, twins, report


# ---------------------------------------------------------------- a board without a 28B part

def range_entries(entry):
    """[(range entry, its fields, {number: value})] of a 2.4 / 2.6 entry."""
    out = []
    for e in entries(entry[2]):
        if e[0] == 2:
            fields = entries(e[2])
            out.append((e, fields, {x[0]: x[2] for x in fields}))
    return out


def keep_lower_half(cmn):
    """2.4's switch points as late as the carrier fits in sub-band 0 (2.6's kHz), never earlier than they are.
    Returns {first EARFCN of the band: [(field 5, old last EARFCN of sub-band 0, new)]}."""
    report = {}
    fields = b28_fields(cmn.f2)
    for e in [e for e in fields if e[0] == 4]:
        first = span(e, 1, 2)[0]
        khz = B28_KHZ[B28_EARFCN.index(span(e, 1, 2))]
        limits = next(x for x in fields if x[0] == 6 and span(x, 2, 3) == khz)
        top = next(v[3] for _, _, v in range_entries(limits) if v.get(1, 0) == 0)
        outer = entries(e[2])
        ranges = range_entries([None, None, e[2]])
        halves = [{v.get(5, 0): (i, f, v) for i, (_, f, v) in enumerate(ranges) if v.get(3, 0) == half} for half in (0, 1)]
        if not set(halves[0]) == set(halves[1]) == set(range(len(BANDWIDTH_KHZ))):
            raise SystemExit("field 2.4 does not have one switch point per bandwidth")
        items = [x for x in outer if x[0] == 2]
        changes = []
        for width, (i, lower, v) in sorted(halves[0].items()):
            j, upper, w = halves[1][width]
            if w[1] != v[2] + 1:
                raise SystemExit("field 2.4: the sub-bands do not follow each other")
            last = max(v[2], first + (top - BANDWIDTH_KHZ[width] // 2 - khz[0]) // 100)
            if last == v[2]:
                continue
            setv(only(lower, 2), last)
            setv(only(upper, 1), last + 1)
            setv(items[i], join(lower))
            setv(items[j], join(upper))
            changes.append((width, v[2], last))
        target = next(x for x in cmn.f2 if x[3] == e[3])
        setv(target, join(outer))
        report[first] = changes
    return report


def borrow_b20_port(cmn, twins):
    """Every RX twin whose devices a B20 RX path uses too gets that path's chain. Returns {twin: B20 path} changed."""
    devices = lambda p: [k for k, _, _ in cmn.chain(p)[1]]
    receives = lambda p: cmn.record42(p)[0] == 0
    b20 = [p for p in cmn.paths if receives(p) and any((t, b) == B20 for t, b, _ in cmn.bands(p))]
    report = {}
    for twin in sorted(twins.values()):
        if not receives(twin):
            continue
        same = [p for p in b20 if devices(p) == devices(twin)]
        if len(same) != 1:
            raise SystemExit(f"twin {twin}: {len(same)} B20 paths use its devices, not one")
        entry, source = (cmn.e44[cmn.index[p]] for p in (twin, same[0]))
        if entry[2] != source[2]:
            setv(entry, source[2])
            report[twin] = same[0]
    if not report:
        raise SystemExit("no RX twin differs from B20's path; there is nothing to borrow")
    return report


def take_28a_port(cmn, twins):
    """Every twin with LTE B28 gets the chain of the path it is the twin of. Returns {twin: that path} changed."""
    report = {}
    for path, twin in sorted(twins.items()):
        if not any((t, b) == B28 for t, b, _ in cmn.bands(twin)):
            continue
        entry, source = (cmn.e44[cmn.index[p]] for p in (twin, path))
        if entry[2] != source[2]:
            setv(entry, source[2])
            report[twin] = path
    if not report:
        raise SystemExit("no LTE B28 twin differs from its sub-band 0 path; there is nothing to change")
    return report


def adapt(raw, twins, keep_28a, b20_port, port_28a=False):
    cmn = Cmn(raw)
    report = {}
    if keep_28a:
        report["switch_points"] = keep_lower_half(cmn)
    if b20_port:
        report["b20_port"] = borrow_b20_port(cmn, twins)
    if port_28a:
        report["28a_port"] = take_28a_port(cmn, twins)
    new = cmn.serialize()
    # Nothing but 2.4 and the chains named.
    old, out = Cmn(raw), Cmn(new)
    assert [(e[0], e[3]) for e in old.f2 if e[0] != 4] == [(e[0], e[3]) for e in out.f2 if e[0] != 4], "field 2 outside 2.4"
    moved = set(report.get("b20_port", {})) | set(report.get("28a_port", {}))
    number = lambda c: [(e[0], e[3]) for e in c.inner if e[0] != 44]
    assert number(old) == number(out), "field 1 outside 1.44"
    assert {p for p in old.paths if old.e44[old.index[p]][2] != out.e44[out.index[p]][2]} == moved, "chains"
    return new, report


# ---------------------------------------------------------------- RES field 4

def band_key(entry21):
    """(technology, band) of a 4.21 / 4.24 entry."""
    key = only(entries(entry21), 1)[2]
    values = entries(key)
    tech = {x[0]: x[2] for x in values if x[1] == 0}.get(1, 0)
    band_msg = [x for x in values if x[0] == 2 and x[1] == 2]
    band = {x[0]: x[2] for x in entries(band_msg[0][2])}.get(1, 0) if band_msg else 0
    return tech, band


def res_layout(f4):
    """The RES_LAYOUTS entry whose index lists are keyed by the technology they stand for, one per path table."""
    def fits(layout):
        for tech in (LTE, NR):
            table_no, index_no = layout[tech]
            parents = [e for e in f4 if e[0] == index_no and e[1] == 2]
            if len(parents) != 1:
                return False
            try:
                keys = [band_key(e[2]) for e in entries(parents[0][2]) if e[0] == 2]
            except (ValueError, TypeError, SystemExit):
                return False
            if not keys or any(t != tech for t, _ in keys) or len(keys) != sum(e[0] == table_no for e in f4):
                return False
        return True

    found = [layout for layout in RES_LAYOUTS if fits(layout)]
    if len(found) != 1:
        raise SystemExit("RES field 4 has none of the known layouts")
    return found[0]


def band_tables(f4, tech, layout):
    """{(technology, band): (index list entry, path table entry)} in their shared order."""
    table_no, index_no = layout[tech]
    index_parent = only(f4, index_no)
    items = [e for e in entries(index_parent[2]) if e[0] == 2]
    tables = [e for e in f4 if e[0] == table_no]
    if len(items) != len(tables):
        raise ValueError(f"4.{index_no} and 4.{table_no} do not have the same number of bands")
    return index_parent, {band_key(item[2]): k for k, item in enumerate(items)}, tables


def table_records(table_entry, size):
    out = {}
    for e in entries(table_entry[2]):
        if e[1] != 2 or len(e[2]) % size:
            raise ValueError(f"path table sub-field is not a list of {size}-byte records")
        out[e[0]] = [list(struct.unpack_from(f"<{size // 2}H", e[2], i * size)) for i in range(len(e[2]) // size)]
    return out


def twins_follow_runs(rows, twins):
    """How the donor places its twins: True where each run of one path's records is followed by its twin's (SM8750's
    0850: A A a a B B b b), False where a whole block is followed by its twins (SM8850's 0360: A A B B a a b b)."""
    i = next(i for i, r in enumerate(rows) if r[4] in twins)
    j = i
    while j < len(rows) and rows[j][4] == rows[i][4]:
        j += 1
    return j < len(rows) and rows[j][4] == twins[rows[i][4]]


def record_groups(rows, rx_rows, by_run):
    """Rows as consecutive groups [start, end) after each of which its twins go. A block is the rows whose u16[8] /
    u16[9] name each other's: those of one pair of antennas. A TX row belongs to the RX block it names."""
    def runs(keys):
        out, i = [], 0
        while i < len(keys):
            j = i
            while j < len(keys) and keys[j] == keys[i]:
                j += 1
            out.append((i, j))
            i = j
        return out

    if by_run:
        return runs([r[4] for r in rows])
    block, start, reach = [], 0, 0
    for i, r in enumerate(rx_rows):
        if i > reach:
            start = i
        reach = max([reach, i] + [r[c] for c in (8, 9) if r[c] != NONE16])
        block.append(start)
    if rows is rx_rows:
        return runs(block)
    return runs([(block[r[8]] if r[8] != NONE16 else None, r[13] >> 8) for r in rows])


def count_items(f4, tech, layout):
    """4.4 / 4.7 (SM8850: 4.5 / 4.8): per band, in the path tables' order, how many RX and TX records its table has (the
    two field 3s) and lists of indexes into them (the field 4s). Returns (its entry, its sub-entries, the band items)."""
    parent = only(f4, layout["counts"][tech])
    inner = entries(parent[2])
    return parent, inner, [e for e in inner if e[0] == 2 and e[1] == 2]


def check_counts(f4, layout):
    """Every band's counts are its table's. True of every band of the 137 stock cards read."""
    for tech in (LTE, NR):
        _, order, tables = band_tables(f4, tech, layout)
        items = count_items(f4, tech, layout)[2]
        assert [band_key(e[2]) for e in items] == sorted(order, key=order.get), "count entries follow the tables"
        for item, table in zip(items, tables):
            records = table_records(table, layout["record"])
            counts = [{x[0]: x[2] for x in entries(e[2])}.get(1, 0) for e in entries(item[2]) if e[0] == 3]
            assert counts == [len(records.get(1, [])), len(records.get(2, []))], f"band {band_key(item[2])}: record counts"


def update_counts(item, donor_item, sizes, rx_new, tx_new):
    """A band's count entry after its table grew. On every stock card that splits n28 each list element also has
    fields 8 and 9, the same on all of them, and no element of an unsplit n28 has; they are taken from the donor."""
    def elements(entry):
        return [y for e in entries(entry[2]) if e[0] == 4 for y in entries(e[2]) if y[0] == 2 and y[1] == 2]

    marks = {b"".join(x[3] for x in entries(y[2]) if x[0] in (8, 9)) for y in elements(donor_item)}
    if len(marks) != 1 or any(x[0] >= 8 for y in elements(item) for x in entries(y[2])):
        raise SystemExit("the split band's count entry is not marked as on the stock cards")
    mark = entries(marks.pop())
    inner = entries(item[2])
    for e, size in zip([e for e in inner if e[0] == 3], sizes, strict=True):
        fields = entries(e[2])
        setv(only(fields, 1), size)
        setv(e, join(fields))
    for k, e in enumerate([e for e in inner if e[0] == 4]):
        fields = entries(e[2])
        for y in fields:
            if y[0] != 2 or y[1] != 2:
                continue
            element = entries(y[2])
            for x in element:
                if x[0] == 1:  # absent: record 0, which stays first
                    setv(x, (tx_new if k == TX_LIST else rx_new)[x[2]])
            setv(y, join(element + [list(m) for m in mark]))
        if fields:
            setv(e, join(fields))
    setv(item, join(inner))


def donor_pair_ids(records, donor_records, donor_twins, taken):
    """{the base's pair id: the donor's} where the donor gave its split band ids of its own (0543's n28 has 18-1b where
    0542's shares c / d with the other low bands) and the base uses none of them on another band; else {}."""
    ids = lambda rows: sorted({r[12] for r in rows if r[12] != NONE16})
    base = ids(records[1])
    lower = ids(r for r in donor_records[1] if r[4] in donor_twins)
    if len(base) != len(lower) or set(ids(donor_records[1])) & taken:
        return {}
    return dict(zip(base, lower))


def record_paths(record):
    """(path, TX path or NO_TX) of a path table record's u16[14..15]."""
    value = record[14] | record[15] << 16
    return value & 0xFFF, value >> 12 & 0xFFF


def set_record_paths(record, path, tx_path):
    value = (record[14] | record[15] << 16) & 0xFF000000 | tx_path << 12 | path
    record[14], record[15] = value & 0xFFFF, value >> 16


def donor_rules(records, twins):
    """Per sub-table, the donor's A -> B rules: u16[12] step, and value maps of the other columns but the path ones."""
    rules = {}
    for sub, rows in records.items():
        pairs = []
        for i, a in enumerate(rows):
            if a[4] not in twins:
                continue
            for b in rows:
                if b[4] == twins[a[4]] and b[13] == a[13] and b[5] == a[5] and b[6] == a[6]:
                    pairs.append((a, b))
        if not pairs:
            continue
        steps = {b[12] - a[12] for a, b in pairs if a[12] != NONE16}
        if len(steps) > 1:
            raise SystemExit(f"donor sub-table {sub}: pair ids step by {sorted(steps)}")
        maps = {}
        for col in range(len(rows[0])):
            if col in (4, 8, 9, 12, 14, 15):
                continue
            seen = collections.defaultdict(set)
            for a, b in pairs:
                seen[a[col]].add(b[col])
            consistent = {k: next(iter(v)) for k, v in seen.items() if len(v) == 1 and next(iter(v)) != k}
            if consistent:
                maps[col] = consistent
        rules[sub] = {"step": steps.pop() if steps else 0, "maps": maps, "pairs": len(pairs)}
    return rules


def add_res_twins(raw, donor_raw, split, base_twins, donor_twins, same_front_end=False):
    """same_front_end: the donor has the base's chain on every split path, so its record ids fit the base too."""
    top = entries(raw)
    f4_entry = only(top, 4)
    f4 = entries(f4_entry[2])
    donor_f4 = entries(only(entries(donor_raw), 4)[2])
    layout4 = res_layout(f4)
    if res_layout(donor_f4) is not layout4:
        raise SystemExit("the donor's RES field 4 has another layout")
    size = layout4["record"]
    report = []
    ids12 = [(e, {r[12] for rows in table_records(e, size).values() for r in rows})
             for e in f4 if layout4[LTE][0] <= e[0] <= layout4[NR][0]]
    used12 = set().union(*(ids for _, ids in ids12))
    for (tech, band) in sorted(split):
        if tech not in layout4:
            continue
        index_parent, order, tables = band_tables(f4, tech, layout4)
        _, donor_order, donor_tables = band_tables(donor_f4, tech, layout4)
        if (tech, band) not in order or (tech, band) not in donor_order:
            continue
        donor_records = table_records(donor_tables[donor_order[(tech, band)]], size)
        donor_listed = {r[4] for rows in donor_records.values() for r in rows}
        if not donor_listed & set(donor_twins.values()):
            report.append({"technology": tech, "band": band, "records": "left as they are: the donor's table "
                           "lists no sub-band 1 path"})
            continue
        rules = donor_rules(donor_records, donor_twins)
        table = tables[order[(tech, band)]]
        records = table_records(table, size)
        by_run = twins_follow_runs(donor_records[1], donor_twins)
        taken = set().union(*(ids for e, ids in ids12 if e is not table)) - {NONE16}
        pair_ids = donor_pair_ids(records, donor_records, donor_twins, taken) if same_front_end else {}
        rx_new, rx_twin = None, None
        new_tables = {}
        added = {}
        for sub in sorted(records):
            rows = records[sub]
            rule = rules.get(sub)
            new_index, twin_index, layout = {}, {}, []
            for i, j in record_groups(rows, records[1], by_run):
                for k in range(i, j):
                    new_index[k] = len(layout)
                    layout.append(("a", k))
                for k in range(i, j):
                    if rows[k][4] not in base_twins:
                        continue
                    if rule is None:
                        raise SystemExit(f"band {band}: the donor has no rule for sub-table {sub}")
                    twin_index[k] = len(layout)
                    layout.append(("b", k))
            # TX records index the RX records; RX records index their own table.
            ref_new, ref_twin = (new_index, twin_index) if sub == 1 else (rx_new, rx_twin)
            if ref_new is None:
                raise SystemExit("a TX table came before its RX table")
            out = []
            for role, k in layout:
                r = list(rows[k])
                r[12] = pair_ids.get(r[12], r[12])
                for col in (8, 9):
                    if r[col] == NONE16:
                        continue
                    if role == "b" and r[col] in ref_twin:
                        r[col] = ref_twin[r[col]]
                    else:
                        r[col] = ref_new[r[col]]
                if role == "b":
                    r[4] = base_twins[r[4]]
                    if r[12] != NONE16:
                        r[12] += rule["step"]
                        if r[12] in (taken if pair_ids else used12):
                            raise SystemExit(f"band {band}: pair id {r[12]} is already used by the base")
                    path, tx_path = record_paths(r)
                    for p in {path, tx_path} - {NO_TX}:
                        if p not in base_twins:
                            raise SystemExit(f"band {band}: u16[14..15] names path {p}, which has no twin")
                    set_record_paths(r, base_twins[path], tx_path if tx_path == NO_TX else base_twins[tx_path])
                    for col, mapping in rule["maps"].items():
                        if r[col] in mapping:
                            r[col] = mapping[r[col]]
                out.append(r)
            new_tables[sub] = out
            added[sub] = sum(role == "b" for role, _ in layout)
            if sub == 1:
                rx_new, rx_twin = new_index, twin_index
            else:
                tx_new = new_index
        tbl = entries(table[2])
        for e in tbl:
            setv(e, b"".join(struct.pack(f"<{size // 2}H", *r) for r in new_tables[e[0]]))
        setv(table, join(tbl))
        # The band's index lists point at RX records.
        parent = entries(index_parent[2])
        item = [e for e in parent if e[0] == 2][order[(tech, band)]]
        inner = entries(item[2])
        for e in inner:
            if e[0] != 3:
                continue
            lists = entries(e[2])
            for x in lists:
                if x[0] == 1 and x[1] == 2:
                    combo = entries(x[2])
                    for y in combo:
                        if y[1] == 2 and y[0] in (3, 5):
                            setv(y, pack([rx_new[v] for v in packed(y[2])]))
                    setv(x, join(combo))
            setv(e, join(lists))
        setv(item, join(inner))
        setv(index_parent, join(parent))
        counts, counts_inner, items = count_items(f4, tech, layout4)
        update_counts(items[order[(tech, band)]], count_items(donor_f4, tech, layout4)[2][donor_order[(tech, band)]],
                      [len(new_tables[1]), len(new_tables[2])], rx_new, tx_new)
        setv(counts, join(counts_inner))
        report.append({"technology": tech, "band": band, "added_records": added,
                       "rules": {sub: {"pair_id_step": r["step"],
                                       "maps": {str(c): {hex(k): hex(v) for k, v in m.items()}
                                                for c, m in r["maps"].items()}}
                                 for sub, r in rules.items()}})
    setv(f4_entry, join(f4))
    return join(top), report


# ---------------------------------------------------------------- checks

def check(base_cmn, new_cmn, base_res, new_res, donor_cmn, twins, split):
    old, new, donor = Cmn(base_cmn), Cmn(new_cmn), Cmn(donor_cmn)
    assert new.paths == old.paths + sorted(twins.values()), "path list"
    assert new.paths == sorted(new.paths), "path list order"
    assert new.twins() == {**old.twins(), **twins}, "1.42 sub-band groups"
    added = [e[3] for e in b28_fields(donor.f2)]
    assert [e[3] for e in b28_fields(new.f2)] == added, "field 2: B28 / n28"
    rest = [e[3] for e in new.f2]
    for raw in added:
        rest.remove(raw)
    assert rest == [e[3] for e in old.f2], "field 2: the base's own entries"
    assert [e[0] for e in new.f2] == sorted(e[0] for e in new.f2), "field 2 order"
    for path in old.paths:
        if path in twins:
            continue
        i, j = old.index[path], new.index[path]
        assert old.e43[i][3] == new.e43[j][3] and old.e44[i][3] == new.e44[j][3], f"path {path} changed"
        assert old.record42(path) == new.record42(path), f"1.42 of {path} changed"
    for path, twin in twins.items():
        assert {s for t, b, s in new.bands(path) if (t, b) in split} == {0}, f"path {path} sub-band"
        assert {s for t, b, s in new.bands(twin) if (t, b) in split} == {1}, f"twin {twin} sub-band"
        assert new.kind(twin) == new.kind(path)
        new.chain(twin)
    # Everything in RES but field 4 is unchanged, and the route side still reads.
    strip = lambda raw: [(e[0], e[3]) for e in entries(raw) if e[0] != 4]
    assert strip(base_res) == strip(new_res), "RES outside field 4 changed"
    Card(new_res)
    f4 = entries(only(entries(new_res), 4)[2])
    old_f4 = entries(only(entries(base_res), 4)[2])
    changed = [k for k, (a, b) in enumerate(zip(old_f4, f4)) if a[3] != b[3] and join([a]) != join([b])]
    layout4 = res_layout(f4)
    check_counts(f4, layout4)
    for tech in (LTE, NR):
        table_no, _ = layout4[tech]
        for e in f4:
            if e[0] != table_no:
                continue
            records = table_records(e, layout4["record"])
            n_rx = len(records.get(1, []))
            for sub, rows in records.items():
                for r in rows:
                    path, tx_path = record_paths(r)
                    assert path in new.index, f"4.{table_no}: path {path} is not in the cmn"
                    assert tx_path == (NO_TX if sub == 1 else path), f"4.{table_no}: path {path} names TX path {tx_path}"
                    for col in (8, 9):
                        assert r[col] == NONE16 or r[col] < n_rx, f"4.{table_no}: index {r[col]} out of range"
    return changed


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", type=Path)
    parser.add_argument("donor", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--res", type=Path, help="a res DAT to apply the RES side to instead of the base card's own")
    parser.add_argument("--keep-28a", action="store_true", help="a carrier that fits in 28A stays there")
    port = parser.add_mutually_exclusive_group()
    port.add_argument("--b20-port", action="store_true", help="28B receives through B20's port")
    port.add_argument("--28a-port", dest="port_28a", action="store_true",
                      help="LTE's 28B receives and transmits through 28A's own part")
    args = parser.parse_args()

    base, donor = read_card(args.base), read_card(args.donor)
    base_cmn, donor_cmn = card_cmn(base), card_cmn(donor)
    base_res = read_dat(args.res.read_bytes()) if args.res else base["raw"]
    card = base_card_id(args.base)
    donor_id = base_card_id(args.donor)

    new_cmn, split, twins, cmn_report = add_cmn_sub_bands(base_cmn, donor_cmn)
    new_res, res_report = add_res_twins(base_res, donor["raw"], set(split), twins, Cmn(donor_cmn).twins(),
                                        all(t["same_chain"] for t in cmn_report))
    check(base_cmn, new_cmn, base_res, new_res, donor_cmn, twins, set(split))

    adapted = {}
    if args.keep_28a or args.b20_port or args.port_28a:
        new_cmn, adapted = adapt(new_cmn, twins, args.keep_28a, args.b20_port, args.port_28a)
    shared = shared_paths(Cmn(base_cmn), Cmn(donor_cmn))

    cmn_item = next(item for item in base["items"] if item.get("path", "").endswith("_cmn.dat"))
    cmn_dat = build_dat(new_cmn, cmn_item["data"][1])
    res_dat = build_dat(new_res, base["dat"][1])
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    prefix = f"{card}-subband-{donor_id}"
    (out / f"{prefix}-cmn.dat").write_bytes(cmn_dat)
    (out / f"{prefix}-res.dat").write_bytes(res_dat)
    efs = lambda dat: dat[:1] + dat[2:]
    report = {
        "base": card, "donor": donor_id, "res_input": str(args.res) if args.res else "base card",
        "split_bands": {f"{'LTE' if t == LTE else 'NR'} {b}": subs for (t, b), subs in sorted(split.items())},
        "twins": cmn_report, "no_28b_part": adapted, "res": res_report, "shared_paths": [shared, len(Cmn(base_cmn).paths)],
        "cmn": {"dat_sha256": sha(cmn_dat), "efs_sha256": sha(efs(cmn_dat)), "paths": len(Cmn(new_cmn).paths)},
        "res_out": {"dat_sha256": sha(res_dat), "efs_sha256": sha(efs(res_dat))},
    }
    (out / f"{prefix}-report.json").write_text(json.dumps(report, indent=1, default=str) + "\n")
    for t in cmn_report:
        print(f"path {t['path']} -> twin {t['twin']} (donor {t['donor']} -> {t['donor_twin']}): "
              + ", ".join(f"{c['element']} {c.get('from', '')}->{c.get('to', c.get('inserted'))}"
                          + (" inserted" if "inserted" in c else "") for c in t["chain_changes"]))
    for first, changes in adapted.get("switch_points", {}).items():
        print(f"sub-band 0 of {first}- now ends at: " + ", ".join(f"[{w}] {a} -> {b}" for w, a, b in changes))
    for twin, path in adapted.get("b20_port", {}).items():
        print(f"twin {twin}: B20's chain (path {path})")
    for twin, path in adapted.get("28a_port", {}).items():
        print(f"twin {twin}: 28A's chain (path {path})")
    for r in res_report:
        print(f"RES {'LTE' if r['technology'] == LTE else 'NR'} band {r['band']}: "
              + (str(r.get("added_records")) if "added_records" in r else r["records"]))
    same, total = sum(t["same_chain"] for t in cmn_report), len(Cmn(base_cmn).paths)
    alike = same == len(cmn_report) and shared >= SAME_BOARD * total
    print(f"{same} of {len(cmn_report)} B28 / n28 paths have the donor path's chain, device for device; of all paths "
          f"{shared} of {total}" + ("" if alike else ": this donor is another board, so its sub-band 1 settings may be "
                                    "wrong here (docs/findings.md, leave-one-out)"))
    print(f"cmn {sha(efs(cmn_dat))[:8]}…  res {sha(efs(res_dat))[:8]}…  -> {out}/{prefix}-*.dat")


if __name__ == "__main__":
    main()
