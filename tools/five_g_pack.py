#!/usr/bin/env python3
"""EN-DC / NR-CA combos of another phone's RF cards as one text file, for use as --endc-nrca-donor without the cards.

  five_g_pack.py OUT.txt --name "POCO F8 Ultra" --source "..." rf_config_XXXX_0_0.mbn ...

The file is a list of combos and the routes they need, not a copy of the cards. It holds, for each card, only what
res_endc.py and res_nrca.py read from a donor:

  - the EN-DC and NR-CA records those tools can build, each with the route rows that serve it;
  - the first route row of each set of components, LTE CA rows included: the tools learn from those which of the base
    card's antenna paths stands for which of the donor's (EndcTranslator's votes).

Left out: LTE CA combos, rows nothing above uses, records that are never built (more than five components, a component
without DL, an NR class other than A / C / D, no route row of their own), the card's own property indexes (bytes 4-9),
all of cmn and every other RES field. Builds come out byte for byte as with the cards themselves.

The format, one item a line; a number refers to a line of an earlier section, counted from 0:

  [descriptors]  a route descriptor, 12 bytes in hex (rf_descriptor.py)
  [resources]    a single-radio resource's 18 values (RES field 5.31 / 5.61)
  [routes]       descriptor, then its resources: one, one per carrier joined with "+" (contiguous NR), or "-" for none
  [groups]       an RRC band group, 12 bytes in hex (res_endc.py BG_FIELDS)
  [properties]   a combo's properties, bytes 0-3 and 10-11 in hex
  [rows]         RES field 5 table, terminator, routes
  [combos]       e (EN-DC) or n (NR-CA), property, groups
  [cards]        card id, then "rows" and "combos" with the lines it has, in its order ("4-9" is 4 5 6 7 8 9)

Only cards with 12-byte descriptors (up to SM8850) can be packed.
"""
import argparse
import collections
import struct
from pathlib import Path

import res_endc as E
import res_nrca as N
import rf_descriptor as rd
from res_cht5cc import encode_varint, protobuf_fields, read_card

MAGIC = "rfcard-5g 1"
SECTIONS = ("descriptors", "resources", "routes", "groups", "properties", "rows", "combos", "cards")
NO_LIST = 0xFFFF


def wanted(raw):
    """The route rows and records of a card the tools read: ([(field, row)], [(kind, groups, property)])."""
    card = E.Card(raw)
    if rd.is_ki(card.descriptors[0]):
        raise ValueError("10-byte route descriptors (SM8975) are not packed")
    keep = collections.defaultdict(set)
    for fields in (E.ENDC_FIELDS, E.LTE_FIELDS, E.NRCA_FIELDS):
        seen = set()
        for number in fields:
            for i, row in enumerate(card.rows.get(number, [])):
                key = tuple(sorted(c["descriptor"] for c in card.components(row)))
                if key not in seen:
                    seen.add(key)
                    keep[number].add(i)
    rrc_raw = E.field(protobuf_fields(raw), 7)[6]
    combos = []

    def buildable(bgs, nr_only):
        for bg in bgs:
            tech = E.bg_get(bg, "tech")
            if tech not in (1, 2) or nr_only and tech != 2 or E.bg_get(bg, "dl_bw_class") == 0:
                return False
            if tech == 2 and E.nr_class_reason(bg, False):
                return False
        return True

    if E.has_endc(raw):
        hits = collections.defaultdict(list)
        for number in E.ENDC_FIELDS:
            for i, row in enumerate(card.rows.get(number, [])):
                hits[(number, tuple(sorted(E.descriptor_signature(c["descriptor"]) for c in card.components(row))))].append(i)
        rrc = E.Rrc(rrc_raw)
        for k in range(len(rrc.refs)):
            bgs, prop = rrc.record(k)
            number = E.ENDC_TABLE_FOR_COMPONENTS.get(len(bgs))
            own = hits.get((number, tuple(sorted(E.bg_signature(bg) for bg in bgs))), [])
            if buildable(bgs, False) and len(own) == 1:
                keep[number].add(own[0])
                combos.append(("e", bgs, prop))
    if N.has_nrca(raw):
        runs = collections.defaultdict(list)
        for number in N.NRCA_FIELDS:
            for i, row in enumerate(card.rows.get(number, [])):
                ds = [card.descriptors[card.mappings[r][0]] for r in row[:-1]]
                runs[(number, tuple(rd.band(d) for d in ds))].append((i, ds))
        rrc = E.Rrc(rrc_raw, E.NRCA_RRC)
        for k in range(len(rrc.refs)):
            bgs, prop = rrc.record(k)
            number = N.NRCA_TABLE_FOR_COMPONENTS.get(len(bgs))
            if number is None or prop[10:12] != b"\0\0" or not buildable(bgs, True):
                continue
            uls = [i for i, bg in enumerate(bgs) if E.bg_get(bg, "ul_bw_class")]
            found = [next((i for i, ds in runs.get((number, N.search_key(bgs, p)), []) if N.row_serves(bgs, p, ds)), None)
                     for p in uls]
            if None not in found:
                keep[number].update(found)
                combos.append(("n", bgs, prop))
    # Two EN-DC rows with one signature stay two, or a record the cards leave out as ambiguous would be built: such
    # records are not kept above, so a kept one still finds its row alone.
    rows = [(number, card.rows[number][i]) for number in sorted(keep) for i in sorted(keep[number])]
    return card, rows, combos


def spans(numbers):
    out = []
    for n in numbers:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return " ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def unspan(words):
    for word in words:
        a, _, b = word.partition("-")
        yield from range(int(a), int(b or a) + 1)


def pack(name, source, cards):
    """The file's text for [cards], (card id, RES) pairs."""
    pools = {section: {} for section in SECTIONS}

    def at(section, item):
        return pools[section].setdefault(item, len(pools[section]))

    for card_id, raw in cards:
        card, rows, combos = wanted(raw)

        def route(route_id):
            c = card.component(route_id)
            refs = "+".join(str(at("resources", " ".join(map(str, v)))) for v in c["resources"]) or "-"
            return at("routes", f"{at('descriptors', c['descriptor'].hex())} {refs}")

        row_ids = [at("rows", " ".join(map(str, [number, row[-1], *map(route, row[:-1])]))) for number, row in rows]
        combo_ids = [at("combos", " ".join(map(str, [kind, at("properties", (prop[:4] + prop[10:]).hex()),
                                                     *(at("groups", bg.hex()) for bg in bgs)])))
                     for kind, bgs, prop in combos]
        at("cards", f"{card_id} rows {spans(row_ids)} combos {spans(combo_ids)}")
    lines = [MAGIC, f"name {name}", f"source {source}"]
    for section in SECTIONS:
        lines.append(f"[{section}]")
        lines.extend(pools[section])
    return "\n".join(lines) + "\n"


def is_pack(path):
    with open(path, "rb") as stream:
        return stream.read(len(MAGIC)) == MAGIC.encode()


def message(*fields):
    out = b""
    for number, value in fields:
        if isinstance(value, int):
            out += encode_varint(number << 3) + encode_varint(value)
        else:
            out += encode_varint(number << 3 | 2) + encode_varint(len(value)) + value
    return out


def minimal_res(descriptors, resources, routes, groups, properties, rows, combos):
    """A RES with the given rows and combos and nothing else, for res_endc.py and res_nrca.py to read as a donor."""
    tables = {"d": {}, "m": {}, 31: {}, 61: {}, 65: {}, 66: {}, "g": {}}

    def at(table, item):
        return tables[table].setdefault(item, len(tables[table]))

    def route_id(index):
        d, values = routes[index]
        descriptor = descriptors[d]
        if rd.contiguous_nr(descriptor):
            number = {3: 65, 4: 66}.get(rd.dl_class(descriptor))
            b = at(number, tuple(at(61, resources[v]) for v in values)) if number and values else NO_LIST
        else:
            b = at(61 if rd.tech(descriptor) == rd.NR_TECH else 31, resources[values[0]])
        return at("m", (at("d", descriptor), b))

    payloads = collections.defaultdict(bytes)
    for number, terminator, members in rows:
        ids = [route_id(m) for m in members] + [terminator]
        payloads[number] += struct.pack(f"<{len(ids)}H", *ids)
    field5 = [(31, E.encode_resource(v)) for v in tables[31]] + [(32, len(tables[31]))]
    field5 += [(number, payloads[number]) for number in sorted(payloads) if number < 61]
    field5 += [(61, E.encode_resource(v)) for v in tables[61]] + [(62, len(tables[61]))]
    field5 += [(number, E.encode_list(v)) for number in (65, 66) for v in tables[number]]
    field5 += [(number, payloads[number]) for number in sorted(payloads) if number > 61]
    field6 = [(1, b"".join(tables["d"])), (2, len(tables["d"])),
              (3, b"".join(struct.pack("<HH", *m) for m in tables["m"])), (4, len(tables["m"]))]
    rrc = {}
    for kind, (f_refs, f_count, f_index, f_offsets, f_props) in (("e", E.ENDC_RRC), ("n", E.NRCA_RRC)):
        mine = [c for c in combos if c[0] == kind]
        if not mine:
            continue
        props, segments, refs = {}, collections.defaultdict(list), []
        for _, prop, members in mine:
            segment = segments[len(members)]
            segment.append([at("g", groups[g]) for g in members])
            refs.append((len(segment) - 1, props.setdefault(properties[prop], len(props))))
        index, offsets = [], []
        for n in range(1, max(segments) + 1):
            offsets.append(len(index) if segments.get(n) else 0)
            for members in segments.get(n, []):
                index.extend(members)
        rrc.update({f_refs: b"".join(struct.pack("<HH", *r) for r in refs), f_count: len(refs),
                    f_index: struct.pack(f"<{len(index)}H", *index),
                    f_offsets: b"".join(map(encode_varint, offsets)), f_props: b"".join(props)})
    rrc[1] = b"".join(tables["g"])
    return message((5, message(*field5)), (6, message(*field6)), (7, message(*sorted(rrc.items()))))


def read_pack(path):
    """[(card id, RES as minimal_res gives)] of a file this tool wrote."""
    lines = Path(path).read_text().splitlines()
    if not lines or lines[0] != MAGIC:
        raise ValueError(f"{path}: not a {MAGIC} file")
    sections = {section: [] for section in SECTIONS}
    current = None
    for line in lines[1:]:
        if line.startswith("["):
            current = sections[line.strip("[]")]
        elif current is not None:
            current.append(line)
    descriptors = [bytes.fromhex(x) for x in sections["descriptors"]]
    resources = [tuple(map(int, x.split())) for x in sections["resources"]]
    routes = []
    for line in sections["routes"]:
        d, values = line.split()
        routes.append((int(d), [] if values == "-" else [int(v) for v in values.split("+")]))
    groups = [bytes.fromhex(x) for x in sections["groups"]]
    properties = [bytes.fromhex(x[:8]) + bytes(6) + bytes.fromhex(x[8:]) for x in sections["properties"]]
    rows = [(v[0], v[1], v[2:]) for v in (list(map(int, x.split())) for x in sections["rows"])]
    combos = [(v[0], int(v[1]), [int(g) for g in v[2:]]) for v in (x.split() for x in sections["combos"])]
    out = []
    for line in sections["cards"]:
        words = line.split()
        split = words.index("combos")
        out.append((words[0], minimal_res(descriptors, resources, routes, groups, properties,
                                          [rows[i] for i in unspan(words[2:split])],
                                          [combos[i] for i in unspan(words[split + 1:])])))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("cards", nargs="+", type=Path)
    parser.add_argument("--name", required=True, help="the phone the cards are from")
    parser.add_argument("--source", required=True, help="the firmware they are from")
    args = parser.parse_args()
    cards = [(path.name[10:14], read_card(path)["raw"]) for path in sorted(args.cards)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(pack(args.name, args.source, cards))
    for (card_id, res), (_, raw) in zip(read_pack(args.output), cards):
        print(f"{card_id}: EN-DC {E.endc_count(res)} of {E.endc_count(raw)}, NR-CA {N.nrca_count(res)} of {N.nrca_count(raw)}")
    print(f"{args.output}: {args.output.stat().st_size} bytes, {len(cards)} cards")


if __name__ == "__main__":
    main()
