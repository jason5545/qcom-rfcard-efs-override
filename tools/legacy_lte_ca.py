#!/usr/bin/env python3
"""Inspect and extend the 50-byte LTE CA table in an SM8650 legacy RFCard ELF.

The new table is appended after the final LOAD segment's memory image. The LTE
descriptor and the array's dynamic symbol are pointed at it, the segment sizes
are extended, and the MBN v7 SHA-384 segment hashes are rebuilt. The OPLUS
signature is preserved, not regenerated; this tool produces an offline research
image, not proof that a modem will load it.

Merges check every component against the 12-byte bg_infos descriptors. Only
resource variants the base can express are added. --lower-mimo tries the 2RX
form when a donor component is missing at 4RX; records that still lack a
compatible descriptor are skipped and listed in the report.

  legacy_lte_ca.py inspect CARD.mbn [--records] [--json]
  legacy_lte_ca.py merge BASE.mbn DONOR.mbn --output OUT.mbn \
      (--targets 7A-3A-1A 28A-3A | --all-missing) [--report REPORT.json]

Targets use the donor record's band order; inspect --records shows those keys.
"""

import argparse
import collections
import hashlib
import json
import re
import struct
from pathlib import Path

from res_cht5cc import lte_expression, simple_lte
import rf_descriptor as rd
from res_mbn_v7 import (
    DIGEST_SIZE,
    HASH_SEGMENT_TYPE,
    PHDR,
    SEGMENT_TYPE_MASK,
    V7_HEADER,
    parse_elf32,
)

RECORD_SIZE = 50
COMPONENT_SIZE = 8
MAX_COMPONENTS = 6
DESCRIPTOR_SUFFIX = "_lte_combos_info_table_sub_cap_high"
ARRAY_SUFFIX = "_lte_info_per_band_sub_cap_high"
BG_TABLE_SUFFIX = "_bg_info_tbl_sub_cap_high"
BG_ARRAY_SUFFIX = "_bg_infos_sub_cap_high"
BG_COUNT_SUFFIX = "_bg_infos_sub_cap_high_num"
BG_RECORD_SIZE = 12
LOWER_ANTENNAS = {3: 2, 8: 6}
MIMO_BYTES = {(1, 2): 0x12, (1, 3): 0x22, (3, 6): 0x12, (3, 8): 0x22}
CLASS_CARRIERS = {1: 1, 2: 2, 3: 2, 4: 3, 5: 4, 6: 5}
PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_HASH = 4
DT_STRTAB = 5
DT_SYMTAB = 6
DT_STRSZ = 10
DT_SYMENT = 11
DT_GNU_HASH = 0x6FFFFEF5


def align(value, boundary):
    return (value + boundary - 1) & -boundary


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def normalize_target(text):
    parts = re.findall(r"(?:B)?(\d+[A-Z])", text.upper())
    if not parts or not re.fullmatch(r"(?:B?\d+[A-Z][-+ ]*)+", text.upper()):
        raise ValueError(f"invalid LTE CA target: {text}")
    return "-".join(parts)


def record_key(record):
    return simple_lte(lte_expression(record))


def validate_record(record):
    if len(record) != RECORD_SIZE:
        raise ValueError("LTE CA record is not 50 bytes")
    empty = False
    populated = 0
    for index in range(MAX_COMPONENTS):
        pos = 2 + index * COMPONENT_SIZE
        band, dl_class, dl_ant, ul_class, ul_ant, ul_qam = struct.unpack_from(
            "<HBBBBB", record, pos
        )
        reserved = record[pos + 7]
        if band == 0:
            if any(record[pos:pos + COMPONENT_SIZE]):
                raise ValueError("nonzero padding in an empty LTE component")
            empty = True
            continue
        if empty:
            raise ValueError("LTE components after an empty component")
        if (
            not 1 <= band <= 511
            or not 1 <= dl_class <= 26
            or ul_class > 26
            or dl_ant > 127
            or ul_ant > 31
            or ul_qam > 15
            or reserved != 0
        ):
            raise ValueError(f"invalid LTE component at index {index}")
        populated += 1
    if not 1 <= populated <= MAX_COMPONENTS:
        raise ValueError("LTE CA record has no components")


def qam_indexes(records):
    seen = collections.defaultdict(set)
    for record in records:
        for index in range(MAX_COMPONENTS):
            pos = 2 + index * COMPONENT_SIZE
            band, _, _, ul_class, ul_ant, ul_qam = struct.unpack_from(
                "<HBBBBB", record, pos
            )
            if band and ul_class:
                seen[(ul_class, ul_ant)].add(ul_qam)
    return {key: next(iter(values)) for key, values in seen.items() if len(values) == 1}


class LegacyCard:
    def __init__(self, path):
        self.path = Path(path)
        self.blob = self.path.read_bytes()
        self.elf_header, self.phdrs = parse_elf32(self.blob)
        self.loads = [p for p in self.phdrs if p["values"][0] == PT_LOAD]
        if not self.loads:
            raise ValueError("ELF has no LOAD segments")
        self.symbols = self._read_dynamic_symbols()
        self._read_hash_segment()
        self._read_lte_table()

    def va_to_offset(self, va, size=1):
        for phdr in self.loads:
            values = phdr["values"]
            start, filesz = values[2], values[4]
            if start <= va and va + size <= start + filesz:
                return values[1] + va - start
        raise ValueError(f"VA 0x{va:X} (+0x{size:X}) is not file-backed")

    def read_va(self, va, size):
        offset = self.va_to_offset(va, size)
        return self.blob[offset:offset + size]

    def _dynamic_tags(self):
        dynamic = [p for p in self.phdrs if p["values"][0] == PT_DYNAMIC]
        if len(dynamic) != 1:
            raise ValueError(f"expected one DYNAMIC segment, found {len(dynamic)}")
        values = dynamic[0]["values"]
        tags = {}
        for pos in range(values[1], values[1] + values[4], 8):
            tag, value = struct.unpack_from("<II", self.blob, pos)
            if tag == DT_NULL:
                break
            tags[tag] = value
        return tags

    def _gnu_symbol_count(self, va):
        offset = self.va_to_offset(va, 16)
        nbuckets, symoffset, bloom_size, _ = struct.unpack_from("<4I", self.blob, offset)
        buckets = self.va_to_offset(va + 16 + bloom_size * 4, nbuckets * 4)
        count = symoffset
        for index in range(nbuckets):
            bucket = struct.unpack_from("<I", self.blob, buckets + index * 4)[0]
            if bucket == 0:
                continue
            if bucket < symoffset:
                raise ValueError("invalid GNU hash bucket")
            current = bucket
            while True:
                chain_va = va + 16 + bloom_size * 4 + nbuckets * 4 + (current - symoffset) * 4
                chain = struct.unpack_from("<I", self.blob, self.va_to_offset(chain_va, 4))[0]
                count = max(count, current + 1)
                if chain & 1:
                    break
                current += 1
        return count

    def _read_dynamic_symbols(self):
        tags = self._dynamic_tags()
        required = {DT_STRTAB, DT_SYMTAB, DT_STRSZ, DT_SYMENT}
        if not required <= tags.keys():
            raise ValueError("dynamic symbol table tags are incomplete")
        if tags[DT_SYMENT] != 16:
            raise ValueError("unexpected ELF32 symbol size")
        if DT_HASH in tags:
            offset = self.va_to_offset(tags[DT_HASH], 8)
            _, count = struct.unpack_from("<II", self.blob, offset)
        elif DT_GNU_HASH in tags:
            count = self._gnu_symbol_count(tags[DT_GNU_HASH])
        else:
            raise ValueError("neither DT_HASH nor DT_GNU_HASH is present")
        symtab = self.va_to_offset(tags[DT_SYMTAB], count * tags[DT_SYMENT])
        strtab = self.va_to_offset(tags[DT_STRTAB], tags[DT_STRSZ])
        symbols = []
        for index in range(count):
            offset = symtab + index * tags[DT_SYMENT]
            name_offset, value, size, info, other, shndx = struct.unpack_from(
                "<IIIBBH", self.blob, offset
            )
            if name_offset >= tags[DT_STRSZ]:
                raise ValueError("symbol name is outside the string table")
            start = strtab + name_offset
            end = self.blob.find(b"\0", start, strtab + tags[DT_STRSZ])
            if end < 0:
                raise ValueError("unterminated symbol name")
            symbols.append({
                "index": index,
                "offset": offset,
                "name": self.blob[start:end].decode("ascii"),
                "value": value,
                "size": size,
                "info": info,
                "other": other,
                "shndx": shndx,
            })
        return symbols

    def _read_hash_segment(self):
        matches = [
            p for p in self.phdrs
            if p["values"][0] == 0
            and p["values"][6] & SEGMENT_TYPE_MASK == HASH_SEGMENT_TYPE
        ]
        if len(matches) != 1:
            raise ValueError(f"expected one MBN hash segment, found {len(matches)}")
        self.hash_phdr = matches[0]
        self.hash_offset = self.hash_phdr["values"][1]
        self.hash_values = V7_HEADER.unpack_from(self.blob, self.hash_offset)
        if self.hash_values[1] != 7 or self.hash_values[2] != 24:
            raise ValueError("unsupported MBN hash metadata")
        if self.hash_values[5] != len(self.phdrs) * DIGEST_SIZE:
            raise ValueError("hash table does not match the program-header count")
        self.hash_table_offset = (
            self.hash_offset + V7_HEADER.size + self.hash_values[3] + self.hash_values[4]
        )

    def _one_symbol(self, suffix):
        matches = [
            s for s in self.symbols
            if s["name"].endswith(suffix) and "internal" not in s["name"].lower()
        ]
        if len(matches) != 1:
            raise ValueError(f"expected one {suffix} symbol, found {len(matches)}")
        return matches[0]

    def _read_lte_table(self):
        self.descriptor_symbol = self._one_symbol(DESCRIPTOR_SUFFIX)
        self.array_symbol = self._one_symbol(ARRAY_SUFFIX)
        self.descriptor_offset = self.va_to_offset(self.descriptor_symbol["value"], 8)
        self.count = struct.unpack_from("<H", self.blob, self.descriptor_offset)[0]
        self.array_va = struct.unpack_from("<I", self.blob, self.descriptor_offset + 4)[0]
        if self.array_va != self.array_symbol["value"]:
            raise ValueError("LTE descriptor and array symbol disagree")
        if self.array_symbol["size"] != self.count * RECORD_SIZE:
            raise ValueError("LTE array symbol size does not match its count")
        self.array_offset = self.va_to_offset(self.array_va, self.count * RECORD_SIZE)
        self.records = [
            self.blob[self.array_offset + index * RECORD_SIZE:self.array_offset + (index + 1) * RECORD_SIZE]
            for index in range(self.count)
        ]
        for record in self.records:
            validate_record(record)
        pointer = struct.pack("<I", self.array_va)
        occurrences = []
        start = 0
        while True:
            found = self.blob.find(pointer, start)
            if found < 0:
                break
            occurrences.append(found)
            start = found + 1
        self.array_reference_offsets = occurrences
        expected = {self.descriptor_offset + 4, self.array_symbol["offset"] + 4}
        missing = expected - set(occurrences)
        if missing:
            raise ValueError(
                "LTE array VA is missing references: "
                + ", ".join(f"0x{offset:X}" for offset in sorted(missing))
            )
        self.name = self.descriptor_symbol["name"][:-len(DESCRIPTOR_SUFFIX)]
        self._read_bg_infos()

    def _read_bg_infos(self):
        self.bg_table_symbol = self._one_symbol(BG_TABLE_SUFFIX)
        self.bg_array_symbol = self._one_symbol(BG_ARRAY_SUFFIX)
        self.bg_count_symbol = self._one_symbol(BG_COUNT_SUFFIX)
        self.bg_table_offset = self.va_to_offset(self.bg_table_symbol["value"], 8)
        self.bg_count_offset = self.va_to_offset(self.bg_count_symbol["value"], 2)
        self.bg_count = struct.unpack_from("<I", self.blob, self.bg_table_offset)[0]
        self.bg_array_va = struct.unpack_from("<I", self.blob, self.bg_table_offset + 4)[0]
        if self.bg_array_va != self.bg_array_symbol["value"]:
            raise ValueError("BG info table and array symbol disagree")
        if self.bg_array_symbol["size"] != self.bg_count * BG_RECORD_SIZE:
            raise ValueError("BG info array size does not match its count")
        if struct.unpack_from("<H", self.blob, self.bg_count_offset)[0] != self.bg_count:
            raise ValueError("BG info count symbols disagree")
        self.bg_array_offset = self.va_to_offset(self.bg_array_va, self.bg_count * BG_RECORD_SIZE)
        self.bg_descriptors = [
            self.blob[self.bg_array_offset + index * BG_RECORD_SIZE:self.bg_array_offset + (index + 1) * BG_RECORD_SIZE]
            for index in range(self.bg_count)
        ]
        pointer = struct.pack("<I", self.bg_array_va)
        occurrences = []
        start = 0
        while True:
            found = self.blob.find(pointer, start)
            if found < 0:
                break
            occurrences.append(found)
            start = found + 1
        self.bg_reference_offsets = occurrences
        expected = {self.bg_table_offset + 4, self.bg_array_symbol["offset"] + 4}
        if not expected <= set(occurrences):
            raise ValueError("BG info array VA is missing references")

    def expected_hashes(self, blob, phdrs):
        hashes = []
        for phdr in phdrs:
            if phdr["index"] == self.hash_phdr["index"]:
                hashes.append(bytes(DIGEST_SIZE))
                continue
            values = phdr["values"]
            offset, size = values[1], values[4]
            hashes.append(hashlib.sha384(blob[offset:offset + size]).digest())
        return hashes

    def hashes_valid(self):
        expected = self.expected_hashes(self.blob, self.phdrs)
        stored = [
            self.blob[self.hash_table_offset + index * DIGEST_SIZE:self.hash_table_offset + (index + 1) * DIGEST_SIZE]
            for index in range(len(expected))
        ]
        return stored == expected

    def summary(self):
        return {
            "source": str(self.path),
            "sha256": sha256(self.blob),
            "card": self.name,
            "file_size": len(self.blob),
            "lte_ca_count": self.count,
            "bg_info_count": self.bg_count,
            "descriptor_va": f"0x{self.descriptor_symbol['value']:X}",
            "array_va": f"0x{self.array_va:X}",
            "array_file_offset": f"0x{self.array_offset:X}",
            "array_size": self.array_symbol["size"],
            "mbn_version": self.hash_values[1],
            "hashes_verified": self.hashes_valid(),
            "signature_size": self.hash_values[8],
            "certificate_chain_size": self.hash_values[9],
        }

    def rebuild(self, records, bg_descriptors=None):
        records = list(records)
        bg_descriptors = self.bg_descriptors if bg_descriptors is None else list(bg_descriptors)
        lte_changed = records != self.records
        bg_changed = bg_descriptors != self.bg_descriptors
        if not lte_changed and not bg_changed:
            return self.blob, {"relocated": False}
        if not 1 <= len(records) <= 0xFFFF or not 1 <= len(bg_descriptors) <= 0xFFFF:
            raise ValueError("LTE CA and BG info counts must fit 16 bits")
        for record in records:
            validate_record(record)
        if any(len(descriptor) != BG_RECORD_SIZE for descriptor in bg_descriptors):
            raise ValueError("BG info descriptor is not 12 bytes")
        if lte_changed:
            expected = {self.descriptor_offset + 4, self.array_symbol["offset"] + 4}
            aligned = {offset for offset in self.array_reference_offsets if offset % 4 == 0}
            if aligned != expected:
                raise ValueError("cannot relocate an LTE array with unexpected aligned references")
        if bg_changed:
            expected = {self.bg_table_offset + 4, self.bg_array_symbol["offset"] + 4}
            aligned = {offset for offset in self.bg_reference_offsets if offset % 4 == 0}
            if aligned != expected:
                raise ValueError("cannot relocate a BG info array with unexpected aligned references")

        final_loads = [
            p for p in self.loads if p["values"][1] + p["values"][4] == len(self.blob)
        ]
        if len(final_loads) != 1:
            raise ValueError("the final file range is not exactly one LOAD segment")
        final = final_loads[0]
        values = list(final["values"])
        cursor = values[2] + values[5]
        allocations = []
        if lte_changed:
            cursor = align(cursor, 8)
            allocations.append(("lte", cursor, b"".join(records)))
            cursor += len(records) * RECORD_SIZE
        if bg_changed:
            cursor = align(cursor, 8)
            allocations.append(("bg", cursor, b"".join(bg_descriptors)))
            cursor += len(bg_descriptors) * BG_RECORD_SIZE
        for kind, va, table in allocations:
            for symbol in self.symbols:
                if (
                    symbol["shndx"] != 0
                    and symbol["size"]
                    and va < symbol["value"] + symbol["size"]
                    and symbol["value"] < va + len(table)
                ):
                    raise ValueError(f"new {kind} array overlaps {symbol['name']}")

        output = bytearray(self.blob)
        layout = {"relocated": True}
        for kind, va, table in allocations:
            offset = values[1] + va - values[2]
            output.extend(bytes(offset - len(output)))
            output.extend(table)
            if kind == "lte":
                struct.pack_into("<H", output, self.descriptor_offset, len(records))
                struct.pack_into("<I", output, self.descriptor_offset + 4, va)
                struct.pack_into("<I", output, self.array_symbol["offset"] + 4, va)
                struct.pack_into("<I", output, self.array_symbol["offset"] + 8, len(table))
                layout.update({
                    "new_array_va": f"0x{va:X}",
                    "new_array_file_offset": f"0x{offset:X}",
                    "new_array_size": len(table),
                })
            else:
                struct.pack_into("<I", output, self.bg_table_offset, len(bg_descriptors))
                struct.pack_into("<I", output, self.bg_table_offset + 4, va)
                struct.pack_into("<H", output, self.bg_count_offset, len(bg_descriptors))
                struct.pack_into("<I", output, self.bg_array_symbol["offset"] + 4, va)
                struct.pack_into("<I", output, self.bg_array_symbol["offset"] + 8, len(table))
                layout["bg_info"] = {
                    "new_array_va": f"0x{va:X}",
                    "new_array_file_offset": f"0x{offset:X}",
                    "new_array_size": len(table),
                    "new_count": len(bg_descriptors),
                }
        values[4] = cursor - values[2]
        values[5] = values[4]
        layout["new_filesz"] = values[4]
        layout["new_memsz"] = values[5]
        PHDR.pack_into(output, final["header_offset"], *values)
        final["values"] = tuple(values)

        for index, digest in enumerate(self.expected_hashes(output, self.phdrs)):
            start = self.hash_table_offset + index * DIGEST_SIZE
            output[start:start + DIGEST_SIZE] = digest
        rebuilt = bytes(output)
        expected = self.expected_hashes(rebuilt, self.phdrs)
        stored = [
            rebuilt[self.hash_table_offset + index * DIGEST_SIZE:self.hash_table_offset + (index + 1) * DIGEST_SIZE]
            for index in range(len(expected))
        ]
        if stored != expected:
            raise ValueError("rebuilt MBN hash verification failed")
        return rebuilt, layout


def component_route_signature(part):
    band, dl_class, dl_ant, ul_class, _, _ = part
    if (dl_class, dl_ant) not in MIMO_BYTES:
        raise ValueError(f"unsupported DL class/antenna: {dl_class}/{dl_ant}")
    if dl_class not in CLASS_CARRIERS or (ul_class and ul_class not in CLASS_CARRIERS):
        raise ValueError(f"unsupported bandwidth class: DL {dl_class}, UL {ul_class}")
    return (
        band,
        ul_class > 0,
        MIMO_BYTES[(dl_class, dl_ant)],
        CLASS_CARRIERS[ul_class] * 200 if ul_class else 0,
        CLASS_CARRIERS[dl_class] * 200,
    )


def descriptor_route_signature(descriptor):
    code = rd.code(descriptor)
    if code % 4 not in (0, 2):
        raise ValueError(f"unsupported descriptor direction code: 0x{code:04x}")
    return (
        rd.band(descriptor),
        rd.has_ul(descriptor),
        descriptor[2],
        rd.ul_bandwidth(descriptor),
        rd.dl_bandwidth(descriptor),
    )


def descriptor_index(descriptors):
    result = collections.defaultdict(list)
    for descriptor in descriptors:
        try:
            signature = descriptor_route_signature(descriptor)
        except ValueError:
            continue
        result[signature].append(descriptor)
    return result


def descriptor_can_be_expressed(base_descriptors, donor_descriptor):
    if rd.code(donor_descriptor) % 4 not in (0, 2):
        return False
    for base in base_descriptors:
        if (
            rd.band(base) == rd.band(donor_descriptor)
            and rd.tech(base) == rd.tech(donor_descriptor) == 2
            and rd.rx_layers(base) == rd.rx_layers(donor_descriptor)
            and rd.dl_bandwidth(base) == rd.dl_bandwidth(donor_descriptor)
            and rd.dl_class(base) == rd.dl_class(donor_descriptor)
            and (not rd.has_ul(donor_descriptor) or rd.has_ul(base))
            and (not rd.has_ul(donor_descriptor) or rd.ul_bandwidth(base) == rd.ul_bandwidth(donor_descriptor))
        ):
            return True
    return False


def plan_resources(base, donor, records, lower_mimo):
    base_index = descriptor_index(base.bg_descriptors)
    donor_index = descriptor_index(donor.bg_descriptors)
    known_descriptors = set(base.bg_descriptors)
    extra_descriptors = []
    accepted = []
    rows = []
    for original in records:
        record = bytearray(original)
        lowered_bands = []
        needed = []
        missing = None
        for index in range(MAX_COMPONENTS):
            pos = 2 + index * COMPONENT_SIZE
            part = struct.unpack_from("<HBBBBB", record, pos)
            if not part[0]:
                continue
            signature = component_route_signature(part)
            if signature in base_index:
                continue
            if lower_mimo and part[2] in LOWER_ANTENNAS:
                record[pos + 3] = LOWER_ANTENNAS[part[2]]
                part = struct.unpack_from("<HBBBBB", record, pos)
                signature = component_route_signature(part)
                lowered_bands.append(part[0])
            if signature in base_index:
                continue
            donor_matches = donor_index.get(signature)
            if not donor_matches:
                missing = {"component": index, "band": part[0], "reason": "donor has no matching descriptor"}
                break
            descriptor = donor_matches[0]
            if not descriptor_can_be_expressed(base.bg_descriptors, descriptor):
                missing = {"component": index, "band": part[0], "reason": "base lacks this RX/UL/bandwidth resource"}
                break
            needed.append(descriptor)
        if missing:
            rows.append({"key": record_key(original), "status": "skipped", "missing": missing})
            continue
        added_descriptor_count = 0
        for descriptor in needed:
            if descriptor not in known_descriptors:
                known_descriptors.add(descriptor)
                extra_descriptors.append(descriptor)
                added_descriptor_count += 1
        final = bytes(record)
        if final in base.records or final in accepted:
            rows.append({"key": record_key(original), "status": "duplicate_after_translation"})
            continue
        accepted.append(final)
        rows.append({
            "key": record_key(original),
            "status": "added",
            "lowered_bands": lowered_bands,
            "descriptors_added": added_descriptor_count,
        })
    return accepted, extra_descriptors, rows


def merge_records(base, donor, targets, all_missing):
    taken = set(base.records)
    selected = []
    target_rows = []
    if all_missing:
        for record in donor.records:
            if record not in taken:
                selected.append(record)
                taken.add(record)
    else:
        for target in targets:
            donor_matches = [record for record in donor.records if record_key(record) == target]
            if not donor_matches and not any(record_key(record) == target for record in base.records):
                raise ValueError(f"LTE CA target not found in base or donor: {target}")
            matches = [record for record in donor_matches if record not in taken]
            for record in matches:
                taken.add(record)
                if record not in selected:
                    selected.append(record)
            target_rows.append({
                "target": target,
                "donor_records": len(donor_matches),
                "candidate_records": len(matches),
            })
    return selected, target_rows


def inspect_command(args):
    card = LegacyCard(args.card)
    result = card.summary()
    result["original_roundtrip_exact"] = card.rebuild(card.records)[0] == card.blob
    if args.records:
        result["records"] = [
            {"index": index, "key": record_key(record), "expression": lte_expression(record)}
            for index, record in enumerate(card.records)
        ]
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text)
    print(text, end="")
    if not result["hashes_verified"] or not result["original_roundtrip_exact"]:
        raise SystemExit(1)


def merge_command(args):
    base = LegacyCard(args.base)
    donor = LegacyCard(args.donor)
    if "sm8650" not in base.name.lower() or "sm8650" not in donor.name.lower():
        raise ValueError("merge currently requires two SM8650 cards")
    if base.rebuild(base.records)[0] != base.blob or donor.rebuild(donor.records)[0] != donor.blob:
        raise ValueError("original card round trip failed")
    targets = [normalize_target(text) for text in args.targets or []]
    selected, target_rows = merge_records(base, donor, targets, args.all_missing)
    base_qam = qam_indexes(base.records)
    donor_qam = qam_indexes(donor.records)
    conflicts = {
        key: {"base": base_qam[key], "donor": donor_qam[key]}
        for key in base_qam.keys() & donor_qam.keys()
        if base_qam[key] != donor_qam[key]
    }
    if conflicts:
        raise ValueError(f"base/donor UL QAM indexes conflict: {conflicts}")
    accepted, extra_bg, resource_rows = plan_resources(base, donor, selected, args.lower_mimo)
    final_records = base.records + accepted
    final_bg = base.bg_descriptors + extra_bg
    rebuilt, layout = base.rebuild(final_records, final_bg)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(rebuilt)
    checked = LegacyCard(args.output)
    if (
        checked.records != final_records
        or checked.bg_descriptors != final_bg
        or not checked.hashes_valid()
    ):
        raise ValueError("rebuilt card did not pass the independent read-back")
    report = {
        "base": base.summary(),
        "donor": donor.summary(),
        "output": str(args.output),
        "output_sha256": sha256(rebuilt),
        "output_size": len(rebuilt),
        "targets": target_rows,
        "all_missing": args.all_missing,
        "lower_mimo": args.lower_mimo,
        "added_records": len(accepted),
        "added_keys": [record_key(record) for record in accepted],
        "resource_records": resource_rows,
        "resource_descriptors_added": len(extra_bg),
        "records_skipped_missing_resources": sum(row["status"] == "skipped" for row in resource_rows),
        "final_lte_ca_count": checked.count,
        "final_bg_info_count": checked.bg_count,
        "layout": layout,
        "hashes_verified": True,
        "read_back_verified": True,
        "component_descriptors_verified": True,
        "signature_regenerated": False,
        "bg_info_extended": bool(extra_bg),
    }
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text)
    print(text, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser("inspect")
    inspect_parser.add_argument("card", type=Path)
    inspect_parser.add_argument("--records", action="store_true")
    inspect_parser.add_argument("--json", type=Path)
    inspect_parser.set_defaults(run=inspect_command)

    merge_parser = subparsers.add_parser("merge")
    merge_parser.add_argument("base", type=Path)
    merge_parser.add_argument("donor", type=Path)
    merge_parser.add_argument("--output", required=True, type=Path)
    merge_parser.add_argument("--report", type=Path)
    selection = merge_parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--targets", nargs="+")
    selection.add_argument("--all-missing", action="store_true")
    merge_parser.add_argument("--lower-mimo", action="store_true")
    merge_parser.set_defaults(run=merge_command)
    args = parser.parse_args()
    try:
        args.run(args)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
