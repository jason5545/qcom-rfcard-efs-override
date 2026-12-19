#!/usr/bin/env python3
"""Read and write the SM8650 radio-resource EFS table.

The legacy (ELF) RF cards of MPSS.DE.5.0 keep their routes in
`ca_pll_sel_tbls_*`. The modem also reads
`/rfc/radio_resources_selection_table_hw%04d_fs%04d` at RF initialisation and
searches it before the card (docs/findings.md, OnePlus 12 section). This module
is a port of that parser (`rfc_cmw_radio.cpp`, PJD110 02708), plus a writer and
a reader for the card's own route tables.

What is established and what is not:

- The byte layout and every check in `parse()` follow the modem's parser.
- What the parser stores for a band group has the layout of the card's 12-byte
  `bg_infos` descriptor, and the search compares it with the same request the
  card's descriptors are compared with. So band, technology, layers and
  bandwidth use the card's own values (`group_from_descriptor`).
- A radio is stored like a card `sr_rsrc` row: receiver digits, RX PLL digits,
  four RX and two TX signal paths (`radio_from_row`). The MAX_RX_BW_MHZ enum is
  taken to be the low five bits of the row's last word (5 on 20 MHz rows, 7 on
  n28, 19 on n78): inferred from the values, not read from code.
- Not established: the bytes the parser skips (written as zero), the two
  bandwidth-class bytes and the upper bits of the row's last word, which this
  file cannot carry. Nothing built here has been written to a phone.

Usage:
  legacy_radio_resource.py inspect FILE [--hwid N]
  legacy_radio_resource.py card CARD.mbn [--table nr5g_2cc]
  legacy_radio_resource.py selftest
"""

import argparse
import json
import re
import struct
import sys

MAGIC = 0x12345678
VERSION = 2
HEADER_SIZE = 16
TECH_HEADER_SIZE = 16
TECHS = (0, 1, 2, 3, 4, 7, 8)       # 2 LTE, 7 NR5G, 8 LTE + NR5G
MAX_TECH_BLOCKS = 7
MAX_BAND_GROUPS = 12
MAX_RADIOS = 17
MAX_RX = 4
MAX_TX = 2
MAX_RX_BW_ENUM = 0x15


class FormatError(ValueError):
    pass


class _Reader:
    def __init__(self, data):
        self.data = data

    def _need(self, offset, size):
        if offset + size > len(self.data):
            raise FormatError(f"read of {size} bytes at {offset} runs past the end ({len(self.data)})")

    def u8(self, offset):
        self._need(offset, 1)
        return self.data[offset]

    def u16(self, offset):
        self._need(offset, 2)
        return struct.unpack_from("<H", self.data, offset)[0]

    def u32(self, offset):
        self._need(offset, 4)
        return struct.unpack_from("<I", self.data, offset)[0]


def parse(data, hwid=None):
    """Parse a table the way the modem does. Raises FormatError where it would reject."""
    r = _Reader(data)
    if r.u32(0) != MAGIC:
        raise FormatError("magic is not 0x12345678 (modem: file has been destroyed)")
    version = r.u16(4)
    if version != VERSION:
        raise FormatError(f"version {version}, modem requires {VERSION}")
    file_hwid = r.u16(6)
    if hwid is not None and file_hwid != hwid:
        raise FormatError(f"hwid {file_hwid} in file, card is {hwid}")
    result = {"hwid": file_hwid, "techs": []}
    offset = HEADER_SIZE
    while offset < len(data):
        if len(result["techs"]) == MAX_TECH_BLOCKS:
            raise FormatError("more than seven technology blocks")
        tech = r.u16(offset) & 0xFF
        if tech not in TECHS:
            raise FormatError(f"technology {tech} not supported")
        count = r.u16(offset + 2)
        offset += TECH_HEADER_SIZE
        combos = []
        for index in range(count):
            if r.u16(offset) != index:
                raise FormatError(f"tech {tech} combo {index}: index mismatch")
            combo, offset = _parse_combo(r, offset + 2, tech, index)
            combos.append(combo)
        result["techs"].append({"tech": tech, "combos": combos})
    return result


def _parse_combo(r, offset, tech, index):
    where = f"tech {tech} combo {index}"
    group_count = r.u16(offset)
    radio_count = r.u16(offset + 2)
    if not 1 <= group_count <= MAX_BAND_GROUPS:
        raise FormatError(f"{where}: {group_count} band groups (1 to {MAX_BAND_GROUPS})")
    if radio_count > MAX_RADIOS:
        raise FormatError(f"{where}: {radio_count} radios (at most {MAX_RADIOS})")
    offset += 4
    max_rx_bw = {}
    groups = []
    for g in range(group_count):
        if r.u8(offset) != g:
            raise FormatError(f"{where}: band group {g} index mismatch")
        group = {
            "is_pcell": r.u8(offset + 3) == 1,
            "band": r.u16(offset + 4) & 0x1FFF,
            "tech": r.u8(offset + 6) & 0x7,
            "ul_layers": r.u8(offset + 7) & 0x3,
            "dl_layers": r.u8(offset + 8) & 0xF,
            "tx_bw_khz": r.u32(offset + 9),
            "rx_bw_khz": r.u32(offset + 13),
            "radios": [],
        }
        radios_here = r.u8(offset + 17)
        if radios_here > 3:
            raise FormatError(f"{where}: band group {g} lists {radios_here} radios (field is two bits)")
        offset += 18
        if radios_here:
            first = r.u8(offset)
            offset += radios_here
            for k in range(radios_here):
                radio = first + k
                if radio >= radio_count or radio > 0x10:
                    raise FormatError(f"{where}: band group {g} uses radio {radio}, combo has {radio_count}")
                value = r.u8(offset)
                if value > MAX_RX_BW_ENUM:
                    raise FormatError(f"{where}: MAX_RX_BW_MHZ enum {value} for radio {radio}")
                max_rx_bw[radio] = value
                group["radios"].append(radio)
                offset += 1
        groups.append(group)
    radios = []
    for n in range(radio_count):
        if r.u8(offset) != n:
            raise FormatError(f"{where}: radio {n} index mismatch")
        rx_count = r.u8(offset + 2)
        if rx_count > MAX_RX:
            raise FormatError(f"{where}: radio {n} has {rx_count} RX entries (at most {MAX_RX})")
        offset += 3
        rx = []
        for j in range(rx_count):
            if r.u8(offset) != j:
                raise FormatError(f"{where}: radio {n} rx {j} index mismatch")
            rx.append({"a": r.u8(offset + 1) & 0xF, "sig_path": r.u16(offset + 2), "b": r.u8(offset + 6) & 0xF})
            offset += 7
        tx_count = r.u8(offset + 1)
        if tx_count > MAX_TX:
            raise FormatError(f"{where}: radio {n} has {tx_count} TX entries (at most {MAX_TX})")
        offset += 2
        tx = []
        for k in range(tx_count):
            if r.u8(offset) != k:
                raise FormatError(f"{where}: radio {n} tx {k} index mismatch")
            tx.append(r.u16(offset + 1))
            offset += 4
        radios.append({"rx": rx, "tx": tx, "max_rx_bw": max_rx_bw.get(n)})
    return {"band_groups": groups, "radios": radios}, offset


def build(table):
    """Serialise the structure `parse()` returns."""
    out = bytearray(struct.pack("<IHH8x", MAGIC, VERSION, table["hwid"]))
    if len(table["techs"]) > MAX_TECH_BLOCKS:
        raise FormatError("more than seven technology blocks")
    for block in table["techs"]:
        if block["tech"] not in TECHS:
            raise FormatError(f"technology {block['tech']} not supported")
        out += struct.pack("<HH12x", block["tech"], len(block["combos"]))
        for index, combo in enumerate(block["combos"]):
            radios = combo["radios"]
            groups = combo["band_groups"]
            out += struct.pack("<HHH", index, len(groups), len(radios))
            for g, group in enumerate(groups):
                used = group["radios"]
                if used != list(range(used[0], used[0] + len(used))) if used else False:
                    raise FormatError("a band group's radios must be consecutive")
                out += struct.pack(
                    "<BHBHBBBIIB", g, 0, 1 if group["is_pcell"] else 0, group["band"], group["tech"],
                    group["ul_layers"], group["dl_layers"], group["tx_bw_khz"], group["rx_bw_khz"], len(used),
                )
                out += bytes(used)
                out += bytes(radios[n]["max_rx_bw"] or 0 for n in used)
            for n, radio in enumerate(radios):
                out += struct.pack("<BBB", n, 0, len(radio["rx"]))
                for j, rx in enumerate(radio["rx"]):
                    out += struct.pack("<BBHHB", j, rx["a"], rx["sig_path"], 0, rx["b"])
                out += struct.pack("<BB", 0, len(radio["tx"]))
                for k, sig_path in enumerate(radio["tx"]):
                    out += struct.pack("<BHB", k, sig_path, 0)
    data = bytes(out)
    parse(data, table["hwid"])
    return data


# The card's own route tables ---------------------------------------------------

class LegacyCardRoutes:
    """`sr_rsrc` rows and `pll_sel_search_key_entries` of a legacy ELF card."""

    def __init__(self, path):
        data = self.data = open(path, "rb").read()
        phoff = struct.unpack_from("<I", data, 0x1C)[0]
        phentsize, phnum = struct.unpack_from("<HH", data, 0x2A)
        self.segments = [struct.unpack_from("<8I", data, phoff + i * phentsize) for i in range(phnum)]
        dynamic = [s for s in self.segments if s[0] == 2][0]
        tags, offset = {}, dynamic[1]
        while True:
            tag, value = struct.unpack_from("<II", data, offset)
            offset += 8
            if tag == 0:
                break
            tags[tag] = value
        symtab, strtab = self.offset(tags[6]), self.offset(tags[5])
        count = struct.unpack_from("<II", data, self.offset(tags[4]))[1]
        self.symbols = {}
        self.hwid = None
        for i in range(count):
            name_offset, value, size = struct.unpack_from("<III", data, symtab + i * 16)
            end = data.index(b"\0", strtab + name_offset)
            name = data[strtab + name_offset:end].decode()
            match = re.match(r"rfc_hwid(\d+)_[a-z0-9_]+?_ag_(.*)", name)
            if match:
                self.hwid = int(match.group(1))
                self.symbols[match.group(2)] = (value, size)

    def offset(self, va):
        for kind, file_offset, start, _, file_size, *_ in self.segments:
            if kind == 1 and start <= va < start + file_size:
                return file_offset + va - start
        raise ValueError(f"address 0x{va:x} is not in the file")

    def blob(self, name):
        va, size = self.symbols[name]
        start = self.offset(va)
        return self.data[start:start + size]

    def band_groups(self):
        count, va = struct.unpack("<II", self.blob("bg_info_tbl_sub_cap_high"))
        start = self.offset(va)
        return [self.data[start + i * 12:start + i * 12 + 12] for i in range(count)]

    def resources(self, tech):
        """tech is 'lte' or 'nr5g'. Each row: h0, four RX signal paths, two TX, mask."""
        rows = []
        blob = self.blob(f"{tech}_sr_rsrc_sub_cap_high")
        for i in range(0, len(blob), 16):
            values = struct.unpack_from("<8H", blob, i)
            rows.append({
                "raw": blob[i:i + 16],
                "h0": values[0],
                "rx": [v for v in values[1:5] if v != 0xFFFF],
                "tx": [v for v in values[5:7] if v != 0xFFFF],
                "mask": values[7],
            })
        return rows

    def routes(self, table):
        """table such as 'nr5g_2cc' or 'lte_nr5g_3cc': [(bg_info index, resource row), ...], flags."""
        blob = self.blob(f"{table}_pll_sel_search_key_entries_sub_cap_high")
        count = int.from_bytes(self.blob(f"{table}_pll_sel_search_key_entries_sub_cap_high_num"), "little")
        size = len(blob) // count
        pairs = (size - 2) // 4
        result = []
        for i in range(count):
            values = struct.unpack_from(f"<{2 * pairs + 1}H", blob, i * size)
            result.append(([(values[2 * j], values[2 * j + 1]) for j in range(pairs)], values[-1]))
        return result


def memory_band_group(group):
    """The 12 bytes the modem keeps for a parsed band group."""
    radios = group["radios"]
    word = (2 if group["is_pcell"] else 0) | (group["band"] & 0x1FFF) << 2
    byte3 = group["ul_layers"] & 3 | (len(radios) & 3) << 3
    byte4 = (radios[0] & 0xF if radios else 0) | (0x10 if len(radios) > 1 else 0)
    return struct.pack("<HBBBxHHxx", word, group["tech"] & 7 | (group["dl_layers"] & 0xF) << 3, byte3, byte4,
                       group["tx_bw_khz"] // 100 & 0xFFFF, group["rx_bw_khz"] // 100 & 0xFFFF)


def memory_radio(radio):
    """The 20 bytes the modem keeps for a parsed radio."""
    word = 0xFFFF
    paths = [0xFFFF] * 4
    for j, rx in enumerate(radio["rx"]):
        shift = 8 if j > 1 else 0
        word = word & ~(0xFF << shift) | (rx["a"] | rx["b"] << 4) << shift
        paths[j] = rx["sig_path"]
    tx = (list(radio["tx"]) + [0xFFFF, 0xFFFF])[:2]
    return struct.pack("<H4H2HB3xH", word, *paths, *tx, radio["max_rx_bw"] or 0, 0x1FFF)


def group_from_descriptor(descriptor, radio):
    """A band group with the values of a card `bg_infos` descriptor, served by one radio."""
    word = struct.unpack_from("<H", descriptor)[0]
    if (descriptor[3] >> 3) & 3 != 1:
        raise FormatError("descriptor spans more than one radio (contiguous carriers), not handled")
    return {
        "is_pcell": bool(word & 2), "band": word >> 2 & 0x1FFF, "tech": descriptor[2] & 7,
        "ul_layers": descriptor[3] & 3, "dl_layers": descriptor[2] >> 3 & 0xF,
        "tx_bw_khz": struct.unpack_from("<H", descriptor, 6)[0] * 100,
        "rx_bw_khz": struct.unpack_from("<H", descriptor, 8)[0] * 100,
        "radios": [radio],
    }


def radio_from_row(row):
    """A radio with the receivers, PLLs and signal paths of a card `sr_rsrc` row.

    Entries 0 and 1 carry the receiver digits and entries 2 and 3 the PLL digits, so all four are
    written even on a 2RX row (with 0xFFFF as the path, as in the card).
    """
    values = struct.unpack("<8H", row["raw"])
    word = values[0]
    rx = [{"a": word >> (8 if j > 1 else 0) & 0xF, "sig_path": values[1 + j], "b": word >> (12 if j > 1 else 4) & 0xF}
          for j in range(4)]
    radio = {"rx": rx, "tx": [v for v in values[5:7] if v != 0xFFFF], "max_rx_bw": values[7] & 0x1F}
    if memory_radio(radio)[:14] != row["raw"][:14]:
        raise FormatError("row does not survive the conversion")
    return radio


def shared_receivers(rows):
    """Receivers (first byte of a row, one hex digit per RX pair) held by more than one of the rows."""
    seen, shared = {}, set()
    for index, row in enumerate(rows):
        for digit in {row["h0"] & 0xF, row["h0"] >> 4 & 0xF} - {0xF}:
            if digit in seen and seen[digit] != index:
                shared.add(digit)
            seen.setdefault(digit, index)
    return sorted(shared)


def _selftest():
    table = {"hwid": 513, "techs": [{"tech": 7, "combos": [{
        "band_groups": [
            {"is_pcell": True, "band": 78, "tech": 7, "dl_layers": 4, "ul_layers": 1,
             "tx_bw_khz": 100000, "rx_bw_khz": 100000, "radios": [0]},
            {"is_pcell": False, "band": 28, "tech": 7, "dl_layers": 2, "ul_layers": 0,
             "tx_bw_khz": 0, "rx_bw_khz": 30000, "radios": [1]},
        ],
        "radios": [
            {"rx": [{"a": 7, "sig_path": 130, "b": 8}, {"a": 7, "sig_path": 131, "b": 8},
                    {"a": 5, "sig_path": 132, "b": 5}, {"a": 5, "sig_path": 133, "b": 5}],
             "tx": [135], "max_rx_bw": 0},
            {"rx": [{"a": 3, "sig_path": 77, "b": 15}, {"a": 3, "sig_path": 78, "b": 15}],
             "tx": [], "max_rx_bw": 0},
        ],
    }]}]}
    data = build(table)
    assert memory_band_group(table["techs"][0]["combos"][0]["band_groups"][0]) == bytes.fromhex("3a0127090000e803e8030000")
    row = {"raw": bytes.fromhex("f3f34d004e00ffffffff5000ffffc71e"), "h0": 0xF3F3}
    assert memory_radio(radio_from_row(row))[:15] == row["raw"][:14] + b"\x07"
    assert shared_receivers([{"h0": 0xF3F3}, {"h0": 0x3343}]) == [3] and shared_receivers([{"h0": 0xF3F3}, {"h0": 0x5587}]) == []
    assert parse(data, 513) == table
    assert build(parse(data)) == data
    for change, text in (
        (lambda d: d.__setitem__(0, 0), "magic"),
        (lambda d: d.__setitem__(4, 3), "version"),
        (lambda d: d.__setitem__(6, 0), "hwid"),
        (lambda d: d.__setitem__(16, 5), "technology"),
        (lambda d: d.__setitem__(32, 1), "combo 0: index"),
        (lambda d: d.__setitem__(38, 1), "band group 0 index"),
    ):
        broken = bytearray(data)
        change(broken)
        try:
            parse(bytes(broken), 513)
        except FormatError as error:
            assert text in str(error), (text, str(error))
        else:
            raise AssertionError(f"accepted a file with a bad {text}")
    try:
        parse(data[:-1], 513)
    except FormatError:
        pass
    else:
        raise AssertionError("accepted a truncated file")
    print(f"selftest ok: {len(data)} bytes, round trip and 7 rejections")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("file")
    inspect.add_argument("--hwid", type=int)
    card = commands.add_parser("card")
    card.add_argument("card")
    card.add_argument("--table", default="nr5g_2cc")
    commands.add_parser("selftest")
    args = parser.parse_args()
    if args.command == "selftest":
        _selftest()
    elif args.command == "inspect":
        print(json.dumps(parse(open(args.file, "rb").read(), args.hwid), indent=2))
    else:
        routes = LegacyCardRoutes(args.card)
        print(json.dumps({"hwid": routes.hwid, "table": args.table,
                          "routes": [{"pairs": pairs, "flags": flags} for pairs, flags in routes.routes(args.table)]}))


if __name__ == "__main__":
    try:
        main()
    except FormatError as error:
        sys.exit(f"rejected: {error}")
