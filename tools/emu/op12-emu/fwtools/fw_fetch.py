#!/usr/bin/env python3
"""Fetch selected files of the `modem` partition of a public OnePlus 12 full OTA
without downloading the package.

The package is a ZIP with payload.bin stored; the payload manifest gives, per
install operation, the destination blocks and the compressed data range.  The
modem partition is a FAT image.  Only the operations that cover the FAT, the
directories and the wanted files are requested (HTTP range).

usage: fw_fetch.py <region> <version substring> <outdir> [glob ...]

Globs are matched (fnmatch, case-insensitive) against the path inside the image.
Writes <outdir>/listing.tsv (every file: path, size, first cluster),
<outdir>/source.json (version, md5, sizes; the signed URL is kept out of it and
goes to <outdir>/url.txt), <outdir>/fetched.tsv (path, size, sha256) and the
files under <outdir>/files/.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import bz2
import fnmatch
import hashlib
import json
import lzma
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(_paths.RESEARCH) + "/arb")
from fetch_firmware import get_signed_url_springer  # noqa: E402
from ota_arb import (  # noqa: E402
    _get_file_size,
    _parse_payload_manifest,
    _parse_zip_find_entry,
    _read_range,
    _resolve_if_needed,
)

region, want, outdir = sys.argv[1:4]
globs = sys.argv[4:]
out = Path(outdir)
(out / "files").mkdir(parents=True, exist_ok=True)

info = get_signed_url_springer("12", region, want)
if not info:
    sys.exit("no URL")
url = _resolve_if_needed(info["url"])
size = _get_file_size(url)
entry = _parse_zip_find_entry(url, size, "payload.bin")
manifest, blob_start = _parse_payload_manifest(url, entry["dataOffset"])
(out / "url.txt").write_text(url + "\n")
part = next(p for p in manifest.partitions if p.partition_name == "modem")
BS = manifest.block_size

ops = []  # (dst_start_byte, dst_len, type, data_offset, data_length)
for op in part.operations:
    pos = 0
    exts = [(e.start_block * BS, e.num_blocks * BS) for e in op.dst_extents]
    ops.append((exts, op.type, op.data_offset, op.data_length))

cache = {}
stats = {"requests": 0, "bytes": 0}


def op_data(i):
    if i in cache:
        return cache[i]
    exts, typ, off, ln = ops[i]
    total = sum(n for _, n in exts)
    if typ == 6 or ln == 0:  # ZERO
        data = bytes(total)
    else:
        raw = _read_range(url, blob_start + off, blob_start + off + ln - 1, timeout=(30, 300))
        stats["requests"] += 1
        stats["bytes"] += len(raw)
        if typ == 0:
            data = raw
        elif typ == 1:
            data = bz2.decompress(raw)
        elif typ == 8:
            data = lzma.decompress(raw)
        else:
            raise RuntimeError(f"unsupported op type {typ}")
        assert len(data) == total, (i, typ, len(data), total)
    cache[i] = data
    return data


# index: sorted list of (start, length, op index, offset inside op data)
index = []
for i, (exts, typ, off, ln) in enumerate(ops):
    inner = 0
    for s, n in exts:
        index.append((s, n, i, inner))
        inner += n
index.sort()
starts = [e[0] for e in index]
import bisect  # noqa: E402


def read(offset, length):
    outb = bytearray()
    while length > 0:
        k = bisect.bisect_right(starts, offset) - 1
        if k < 0:
            raise RuntimeError(f"offset {offset} not covered")
        s, n, i, inner = index[k]
        if offset >= s + n:
            # hole: not written by this payload (treated as zero)
            nxt = starts[k + 1] if k + 1 < len(starts) else offset + length
            take = min(length, nxt - offset)
            outb += bytes(take)
        else:
            take = min(length, s + n - offset)
            d = op_data(i)
            outb += d[inner + offset - s: inner + offset - s + take]
        offset += take
        length -= take
    return bytes(outb)


# ---- FAT ----
bpb = read(0, 512)
bps, spc, rsvd, nfats, rootent, tot16 = struct.unpack_from("<HBHBHH", bpb, 11)
fatsz16 = struct.unpack_from("<H", bpb, 22)[0]
tot32 = struct.unpack_from("<I", bpb, 32)[0]
fatsz32, = struct.unpack_from("<I", bpb, 36)
rootclus, = struct.unpack_from("<I", bpb, 44)
fatsz = fatsz16 or fatsz32
total = tot16 or tot32
rootsecs = (rootent * 32 + bps - 1) // bps
first_data = rsvd + nfats * fatsz + rootsecs
nclus = (total - first_data) // spc
fat_type = 12 if nclus < 4085 else 16 if nclus < 65525 else 32
csize = bps * spc
fat = read(rsvd * bps, fatsz * bps)


def nextc(c):
    if fat_type == 32:
        v = struct.unpack_from("<I", fat, c * 4)[0] & 0x0FFFFFFF
        return None if v >= 0x0FFFFFF8 or v < 2 else v
    if fat_type == 16:
        v = struct.unpack_from("<H", fat, c * 2)[0]
        return None if v >= 0xFFF8 or v < 2 else v
    raise RuntimeError("FAT12 not handled")


def chain(c):
    res = []
    while c is not None and c >= 2:
        res.append(c)
        c = nextc(c)
        if len(res) > 10_000_000:
            raise RuntimeError("loop")
    return res


def cluster_off(c):
    return (first_data + (c - 2) * spc) * bps


def read_chain(c, size=None):
    cl = chain(c)
    # coalesce contiguous clusters
    data = bytearray()
    i = 0
    while i < len(cl):
        j = i
        while j + 1 < len(cl) and cl[j + 1] == cl[j] + 1:
            j += 1
        data += read(cluster_off(cl[i]), (j - i + 1) * csize)
        i = j + 1
        if size is not None and len(data) >= size:
            break
    return bytes(data if size is None else data[:size])


def parse_dir(raw):
    ents = []
    lfn = []
    for o in range(0, len(raw), 32):
        e = raw[o:o + 32]
        if e[0] == 0:
            break
        if e[0] == 0xE5:
            lfn = []
            continue
        attr = e[11]
        if attr == 0x0F:
            seq = e[0]
            chars = e[1:11] + e[14:26] + e[28:32]
            lfn.insert(0, chars)
            continue
        if attr & 0x08:
            lfn = []
            continue
        if lfn:
            name = b"".join(lfn).decode("utf-16-le", errors="replace")
            name = name.split("\x00")[0]
        else:
            base = e[0:8].decode("ascii", errors="replace").rstrip()
            ext = e[8:11].decode("ascii", errors="replace").rstrip()
            if e[12] & 0x08:
                base = base.lower()
            if e[12] & 0x10:
                ext = ext.lower()
            name = base + ("." + ext if ext else "")
        lfn = []
        hi, = struct.unpack_from("<H", e, 20)
        lo, = struct.unpack_from("<H", e, 26)
        fsize, = struct.unpack_from("<I", e, 28)
        ents.append((name, attr, (hi << 16) | lo if fat_type == 32 else lo, fsize))
    return ents


files = []


def walk(raw, prefix):
    for name, attr, clus, fsize in parse_dir(raw):
        if name in (".", ".."):
            continue
        path = prefix + name
        if attr & 0x10:
            walk(read_chain(clus), path + "/")
        else:
            files.append((path, fsize, clus))


if fat_type == 32:
    root = read_chain(rootclus)
else:
    root = read((rsvd + nfats * fatsz) * bps, rootsecs * bps)
walk(root, "")
files.sort()
with open(out / "listing.tsv", "w") as f:
    for p, s, c in files:
        f.write(f"{p}\t{s}\t{c}\n")

fetched = []
for p, s, c in files:
    if not any(fnmatch.fnmatch(p.lower(), g.lower()) for g in globs):
        continue
    data = read_chain(c, s) if s else b""
    dst = out / "files" / p
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    fetched.append((p, s, hashlib.sha256(data).hexdigest()))
with open(out / "fetched.tsv", "w") as f:
    for p, s, h in fetched:
        f.write(f"{p}\t{s}\t{h}\n")

json.dump({
    "version": info.get("version"),
    "md5": info.get("md5"),
    "ota_version": info.get("ota_version"),
    "package_bytes": size,
    "modem_partition_bytes": part.new_partition_info.size,
    "modem_partition_sha256": part.new_partition_info.hash.hex(),
    "fat": {"type": fat_type, "bytes_per_sector": bps, "sectors_per_cluster": spc, "clusters": nclus},
    "files_in_image": len(files),
    "fetched_files": len(fetched),
    "range_requests": stats["requests"],
    "compressed_bytes_fetched": stats["bytes"],
    "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
}, open(out / "source.json", "w"), indent=1, ensure_ascii=False)
print(json.dumps(json.load(open(out / "source.json")), ensure_ascii=False))
