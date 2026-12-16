#!/usr/bin/env python3
"""Give new sig_paths the RF calibration of the paths they were copied from (docs/findings.md).

  rfnv_twin_cal.py RFNV_DIR --twins 73:218,74:219,... --output-dir DIR
  rfnv_twin_cal.py RFNV_DIR --report SUBBAND_REPORT.json --output-dir DIR

RFNV_DIR holds the files of EFS /nv/item_files/rfnv as efs_tool.py dump reads them. A sig_path with no calibration
crashes the modem as soon as it is tuned ("Rx cal data is NULL for [ant_path|sig_path|rfm_dev]", 2026-12-16), so
the twins res_subband.py adds need calibration, and the phone has none for them.

The calibration files (`VTNV` 01 00 <u16 node count> <zlib>) hold a tree of nodes, each
`<u16 type><u32 value><u16 id><u16 parent><u16 n>` and n attributes `<u16 key><u32 length><bytes>`. Ids run 1..N in
file order. The keys read off this phone's files:

  0x18 sig_path   0x17 rfm_dev   0x1b, 0x19 (open)   0x14 technology (10 LTE, 18 NR)   0x15 band
  0x16 0 / 1 / 2 / 3 on bands that are split elsewhere (B28, B40, B41, n77, n78; sub-band, an inference)
  below them a leaf whose attribute 0x140 = <u16 data key><u16 index> names a data node

and from the node of type 2 on, the data: one type-3 group per data key, its type-4 nodes numbered by their value.
0xFFFF is "any". Several leaves can name one data node (00029623, 00030007, 00030011 do).

For each (path, twin), every branch under a 0x18 node of path is copied with the value set to twin, its leaves
naming the same data. That is the source path's calibration, so a twin's RX in the other sub-band is calibrated with
sub-band 0's values. Where such a branch has a 0x16 node of 0 and none of 1 under the same band, a copy with 1 is
added too, because which value the modem asks for on a twin is not known. The new nodes go before the type-2 node;
the nodes after them are renumbered and the count in the header follows. No data node changes. Outputs are only the
files that change, in the same layout, ready for EFS.
"""

import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

MAGIC = b"VTNV"
SIG_PATH, SUB_BAND, DATA_ROOT = 0x18, 0x16, 2


def parse(raw):
    nodes, pos = [], 0
    while pos < len(raw):
        typ, val, nid, parent, n = struct.unpack_from("<HIHHH", raw, pos)
        pos += 12
        attrs = []
        for _ in range(n):
            key, length = struct.unpack_from("<HI", raw, pos)
            pos += 6
            attrs.append((key, raw[pos:pos + length]))
            pos += length
        nodes.append({"type": typ, "val": val, "id": nid, "parent": parent, "attrs": attrs})
    if [n["id"] for n in nodes] != list(range(1, len(nodes) + 1)):
        raise ValueError("node ids do not run 1..N in file order")
    return nodes


def serialize(nodes):
    out = bytearray()
    for n in nodes:
        out += struct.pack("<HIHHH", n["type"], n["val"], n["id"], n["parent"], len(n["attrs"]))
        for key, data in n["attrs"]:
            out += struct.pack("<HI", key, len(data)) + data
    return bytes(out)


def read_file(data):
    if data[:4] != MAGIC or struct.unpack_from("<H", data, 4)[0] != 1:
        return None
    raw = zlib.decompress(data[8:])
    nodes = parse(raw)
    if struct.unpack_from("<H", data, 6)[0] != len(nodes):
        raise ValueError("header count does not match the nodes")
    if serialize(nodes) != raw:
        raise ValueError("node layout does not round-trip")
    return nodes


def write_file(nodes):
    return MAGIC + struct.pack("<HH", 1, len(nodes)) + zlib.compress(serialize(nodes), 9)


def add_twins(nodes, twins):
    """nodes with the twins' branches inserted before the data; returns (nodes, list of what was added)."""
    by_id = {n["id"]: n for n in nodes}
    kids = {}
    for n in nodes:
        kids.setdefault(n["parent"], []).append(n["id"])
    data_at = next(i for i, n in enumerate(nodes) if n["type"] == DATA_ROOT)
    if any(n["type"] in (SIG_PATH, SUB_BAND) for n in nodes[data_at:]):
        raise ValueError("structure nodes after the data root")
    new, added, source = [], [], {}
    next_id = data_at + 1  # ids run 1..N, so the data root's id is data_at + 1

    def copy(nid, parent, override=None):
        nonlocal next_id
        src = by_id[nid]
        node = {"type": src["type"], "val": src["val"] if override is None else override, "id": next_id,
                "parent": parent, "attrs": list(src["attrs"])}
        next_id += 1
        new.append(node)
        source[node["id"]] = nid
        for k in kids.get(nid, []):
            copy(k, node["id"])
        return node

    for n in nodes[:data_at]:
        if n["type"] != SIG_PATH or n["val"] not in twins:
            continue
        twin = twins[n["val"]]
        if any(m["type"] == SIG_PATH and m["val"] == twin and m["parent"] == n["parent"] for m in nodes):
            raise ValueError(f"sig_path {twin} already has calibration")
        start = len(new)
        copy(n["id"], n["parent"], twin)
        # A 0x16 of 1 next to each 0x16 of 0 that has none.
        for node in list(new[start:]):
            if node["type"] != SUB_BAND or node["val"] != 0:
                continue
            siblings = [m for m in new[start:] if m["parent"] == node["parent"] and m["type"] == SUB_BAND]
            if any(m["val"] == 1 for m in siblings):
                continue
            copy(source[node["id"]], node["parent"], 1)
        added.append({"path": n["val"], "twin": twin, "nodes": len(new) - start,
                      "leaves": sum(1 for m in new[start:] if any(k == 0x140 for k, _ in m["attrs"])),
                      "sub_band_1_added": sum(1 for m in new[start:] if m["type"] == SUB_BAND and m["val"] == 1)})
    if not new:
        return None, []
    shift = len(new)
    out = [dict(m) for m in nodes[:data_at]] + new
    for m in nodes[data_at:]:
        m = dict(m)
        m["id"] += shift
        if m["parent"] > data_at:  # a parent at or after the data root moved too
            m["parent"] += shift
        out.append(m)
    return out, added


def check(old, new, twins):
    """Every old node is still there with its parent, every leaf of a twin names data that exists."""
    old_ids = {n["id"]: n for n in old}
    data_at = next(i for i, n in enumerate(old) if n["type"] == DATA_ROOT)
    shift = len(new) - len(old)
    for n in old:
        m = new[n["id"] - 1 + (shift if n["id"] > data_at else 0)]
        parent = n["parent"] + (shift if n["parent"] > data_at else 0)
        assert (m["type"], m["val"], m["attrs"], m["parent"]) == (n["type"], n["val"], n["attrs"], parent), n["id"]
    groups = {}
    by_id = {n["id"]: n for n in new}
    for n in new:
        if n["type"] == 4:
            for key, _ in n["attrs"]:
                groups.setdefault(key, set()).add(n["val"])
    for n in new:
        for key, data in n["attrs"]:
            if key == 0x140:
                k, i = struct.unpack_from("<HH", data)
                assert i in groups.get(k, ()), f"leaf {n['id']} names missing data {k:#x}/{i}"
    assert sum(1 for n in new if n["type"] == SIG_PATH and n["val"] in twins.values()) > 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("rfnv_dir", type=Path)
    parser.add_argument("--twins", help="path:twin,... (e.g. 73:218,74:219)")
    parser.add_argument("--report", type=Path, help="a res_subband.py report; its twins are used")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.report:
        twins = {t["path"]: t["twin"] for t in json.loads(args.report.read_text())["twins"]}
    elif args.twins:
        twins = {int(a): int(b) for a, b in (p.split(":") for p in args.twins.split(","))}
    else:
        parser.error("give --twins or --report")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {"twins": twins, "files": {}}
    for f in sorted(args.rfnv_dir.iterdir()):
        data = f.read_bytes()
        nodes = read_file(data)
        if nodes is None:
            continue
        new, added = add_twins(nodes, twins)
        if new is None:
            continue
        check(nodes, new, twins)
        out = write_file(new)
        if read_file(out) != new:
            raise SystemExit(f"{f.name}: written file does not read back")
        (args.output_dir / f.name).write_bytes(out)
        report["files"][f.name] = {"added": added, "nodes": [len(nodes), len(new)],
                                   "sha256_before": hashlib.sha256(data).hexdigest(),
                                   "sha256_after": hashlib.sha256(out).hexdigest(), "bytes": len(out)}
        print(f"{f.name}: {len(nodes)} -> {len(new)} nodes; "
              + "; ".join(f"{a['path']}->{a['twin']} {a['leaves']} leaves"
                          + (f" (+{a['sub_band_1_added']} with 0x16=1)" if a["sub_band_1_added"] else "")
                          for a in added))
    (args.output_dir / "report.json").write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
