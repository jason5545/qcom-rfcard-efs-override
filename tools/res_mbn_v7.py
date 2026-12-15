#!/usr/bin/env python3
"""Verify and rebuild the MBN v7 container used by OPLUS RF cards."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

from res_roundtrip import mcfg_segment, parse_segment, rebuild_segment

PHDR = struct.Struct("<IIIIIIII")
V7_HEADER = struct.Struct("<16I")
SEGMENT_TYPE_MASK = 0x07000000
HASH_SEGMENT_TYPE = 0x02000000
DIGEST_SIZE = 48


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_elf32(blob):
    header = struct.unpack_from("<16sHHIIIIIHHHHHH", blob, 0)
    if header[0][:5] != b"\x7fELF\x01" or header[0][5] != 1:
        raise ValueError("expected little-endian ELF32")
    phoff, phentsize, phnum = header[5], header[9], header[10]
    if phentsize != PHDR.size:
        raise ValueError("unexpected ELF32 program-header size")
    phdrs = []
    for index in range(phnum):
        offset = phoff + index * phentsize
        values = struct.unpack_from("<IIIIIIII", blob, offset)
        p_offset, p_filesz = values[1], values[4]
        if p_offset + p_filesz > len(blob):
            raise ValueError(f"segment {index} exceeds the file")
        phdrs.append({"index": index, "header_offset": offset, "values": values})
    return header, phdrs


def parse_v7(blob):
    elf_header, phdrs = parse_elf32(blob)
    hash_phdrs = [
        phdr for phdr in phdrs
        if phdr["values"][0] == 0
        and phdr["values"][6] & SEGMENT_TYPE_MASK == HASH_SEGMENT_TYPE
    ]
    if len(hash_phdrs) != 1:
        raise ValueError(f"expected one v7 hash segment, found {len(hash_phdrs)}")
    hash_phdr = hash_phdrs[0]
    hash_offset = hash_phdr["values"][1]
    hash_data = blob[hash_offset:hash_offset + hash_phdr["values"][4]]
    values = V7_HEADER.unpack_from(hash_data, 0)
    if values[1] != 7 or values[2] != 24 or values[14] != 3:
        raise ValueError("unsupported MBN v7 common metadata")
    if values[5] != len(phdrs) * DIGEST_SIZE:
        raise ValueError("hash table does not match the program-header count")
    table_offset = V7_HEADER.size + values[3] + values[4]
    signature_offset = table_offset + values[5]
    cert_offset = signature_offset + values[6] + values[7] + values[8]
    if cert_offset + values[9] != len(hash_data):
        raise ValueError("v7 signature/certificate sizes do not fill the hash segment")

    mcfg_offset, segment = mcfg_segment(blob)
    mcfg_phdrs = [
        phdr for phdr in phdrs
        if phdr["values"][1] == mcfg_offset and phdr["values"][4] == len(segment)
    ]
    if len(mcfg_phdrs) != 1:
        raise ValueError("MCFG program header not found")
    mcfg_phdr = mcfg_phdrs[0]
    if mcfg_offset + len(segment) != len(blob):
        raise ValueError("only a final MCFG segment is supported")
    return {
        "elf_header": elf_header,
        "phdrs": phdrs,
        "hash_phdr": hash_phdr,
        "hash_offset": hash_offset,
        "hash_values": values,
        "table_offset": table_offset,
        "mcfg_phdr": mcfg_phdr,
        "mcfg_offset": mcfg_offset,
        "segment": segment,
    }


def expected_hashes(blob, parsed):
    hashes = []
    hash_index = parsed["hash_phdr"]["index"]
    for phdr in parsed["phdrs"]:
        if phdr["index"] == hash_index:
            hashes.append(bytes(DIGEST_SIZE))
            continue
        offset, size = phdr["values"][1], phdr["values"][4]
        hashes.append(hashlib.sha384(blob[offset:offset + size]).digest())
    return hashes


def verify_hashes(blob):
    parsed = parse_v7(blob)
    values = parsed["hash_values"]
    table_start = parsed["hash_offset"] + parsed["table_offset"]
    expected = expected_hashes(blob, parsed)
    stored = [
        blob[table_start + index * DIGEST_SIZE:table_start + (index + 1) * DIGEST_SIZE]
        for index in range(len(expected))
    ]
    return parsed, stored == expected, stored, expected


def rebuild(blob, new_segment):
    parsed = parse_v7(blob)
    phdr = parsed["mcfg_phdr"]
    old_values = phdr["values"]
    if old_values[4] != old_values[5]:
        raise ValueError("MCFG filesz and memsz differ")
    output = bytearray(blob[:parsed["mcfg_offset"]] + new_segment)
    values = list(old_values)
    values[4] = values[5] = len(new_segment)
    struct.pack_into("<IIIIIIII", output, phdr["header_offset"], *values)

    reparsed = parse_v7(bytes(output))
    hashes = expected_hashes(output, reparsed)
    table_start = reparsed["hash_offset"] + reparsed["table_offset"]
    for index, digest in enumerate(hashes):
        output[table_start + index * DIGEST_SIZE:table_start + (index + 1) * DIGEST_SIZE] = digest
    _, valid, _, _ = verify_hashes(bytes(output))
    if not valid:
        raise ValueError("rebuilt MBN hash verification failed")
    return bytes(output)


def rebuild_res_dat(mbn_path, dat_path):
    blob = mbn_path.read_bytes()
    parsed = parse_v7(blob)
    header, items, trailer = parse_segment(parsed["segment"])
    res_items = [item for item in items if item.get("path", "").endswith("_res.dat")]
    if len(res_items) != 1:
        raise ValueError(f"expected one RES item, found {len(res_items)}")
    original_dat = res_items[0]["data"]
    if rebuild_segment(header, items, trailer, {res_items[0]["path"]: original_dat}) != parsed["segment"]:
        raise ValueError("original MCFG segment round trip failed")
    if rebuild(blob, parsed["segment"]) != blob:
        raise ValueError("original MBN v7 round trip failed")

    new_segment = rebuild_segment(
        header, items, trailer, {res_items[0]["path"]: dat_path.read_bytes()}
    )
    rebuilt = rebuild(blob, new_segment)
    return blob, rebuilt, {
        "source": str(mbn_path),
        "res_dat": str(dat_path),
        "source_size": len(blob),
        "rebuilt_size": len(rebuilt),
        "source_sha256": sha256(blob),
        "rebuilt_sha256": sha256(rebuilt),
        "mcfg_size_before": len(parsed["segment"]),
        "mcfg_size_after": len(new_segment),
        "mbn_version": 7,
        "hash_algorithm": "SHA-384",
        "hashes_verified": True,
        "original_roundtrip_exact": True,
        "signature_size": parsed["hash_values"][8],
        "certificate_chain_size": parsed["hash_values"][9],
        "original_signature_and_certificates_preserved": True,
        "signature_regenerated": False,
    }


def main():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("mbn", nargs="+", type=Path)
    repack_parser = subparsers.add_parser("repack")
    repack_parser.add_argument("mbn", type=Path)
    repack_parser.add_argument("--res-dat", required=True, type=Path)
    repack_parser.add_argument("--output", required=True, type=Path)
    repack_parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    if args.command == "verify":
        for path in args.mbn:
            parsed, valid, _, _ = verify_hashes(path.read_bytes())
            values = parsed["hash_values"]
            print(f"{path}: MBN v7 SHA-384 hashes={'OK' if valid else 'FAIL'} "
                  f"signature={values[8]} cert_chain={values[9]}")
            if not valid:
                raise SystemExit(1)
        return

    _, rebuilt, report = rebuild_res_dat(args.mbn, args.res_dat)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(rebuilt)
    report["output"] = str(args.output)
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
