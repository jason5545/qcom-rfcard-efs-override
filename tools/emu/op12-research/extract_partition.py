import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import bz2
import hashlib
import json
import lzma
import sys
from pathlib import Path

sys.path.insert(0, str(_paths.RESEARCH) + "/arb")
from ota_arb import _read_range
from ota_proto import update_metadata_pb2

source_path, manifest_path, partition_name, output_path = sys.argv[1:]
source = json.loads(Path(source_path).read_text())
manifest = update_metadata_pb2.DeltaArchiveManifest()
manifest.ParseFromString(Path(manifest_path).read_bytes())
partition = next(p for p in manifest.partitions if p.partition_name == partition_name)
blob_data_start = source["blob_data_start"]
url = source["url"]
operations = [o for o in partition.operations if o.data_length]
first = min(o.data_offset for o in operations)
last = max(o.data_offset + o.data_length for o in operations)
print(f"DOWNLOAD_RANGE {first}..{last - 1} ({last - first} bytes compressed)")
blob = _read_range(url, blob_data_start + first, blob_data_start + last - 1, timeout=(30, 300))
assert len(blob) == last - first
out = bytearray(partition.new_partition_info.size)
for index, op in enumerate(partition.operations):
    dst_offset = 0
    for extent in op.dst_extents:
        dst_offset = extent.start_block * manifest.block_size
        break
    expected = sum(e.num_blocks for e in op.dst_extents) * manifest.block_size
    if op.type == 6:
        data = bytes(expected)
    else:
        start = op.data_offset - first
        raw = blob[start:start + op.data_length]
        if op.type == 0:
            data = raw
        elif op.type == 1:
            data = bz2.decompress(raw)
        elif op.type == 8:
            data = lzma.decompress(raw)
        else:
            raise RuntimeError(f"unsupported operation {op.type} at {index}")
    assert len(data) == expected, (index, op.type, len(data), expected)
    out[dst_offset:dst_offset + len(data)] = data
actual = hashlib.sha256(out).hexdigest()
expected = partition.new_partition_info.hash.hex()
print(f"OUTPUT_SIZE {len(out)}")
print(f"EXPECTED_SHA256 {expected}")
print(f"ACTUAL_SHA256   {actual}")
assert actual == expected
Path(output_path).write_bytes(out)
print(f"WROTE {output_path}")
