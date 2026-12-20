import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
import struct
import sys
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from legacy_lte_ca import LegacyCard

SOURCE = Path(str(_paths.RESEARCH) + '/modem-cn.img')
CARD516 = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/516_0_0.mbn')
SOURCE_META = REPO / 'out/op12-emu/fw/cn-17.0.0.100/source.json'
OUT = REPO / 'out/op12-card516-flash-sim'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def find_entry(blob, cluster, size):
    hits = []
    for pos in range(0, len(blob) - 32, 4):
        if (struct.unpack_from('<H', blob, pos + 26)[0] == cluster
                and struct.unpack_from('<I', blob, pos + 28)[0] == size
                and blob[pos + 11] == 0x20):
            hits.append(pos)
    assert len(hits) == 1, (cluster, size, hits)
    return hits[0]


def cluster_offset(blob, cluster):
    bps, spc, rsvd, nfats, rootent, tot16 = struct.unpack_from('<HBHBHH', blob, 11)
    fatsz16 = struct.unpack_from('<H', blob, 22)[0]
    tot32 = struct.unpack_from('<I', blob, 32)[0]
    fatsz32 = struct.unpack_from('<I', blob, 36)[0]
    fatsz = fatsz16 or fatsz32
    total = tot16 or tot32
    rootsecs = (rootent * 32 + bps - 1) // bps
    first_data = rsvd + nfats * fatsz + rootsecs
    return (first_data + (cluster - 2) * spc) * bps, total * bps


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source = SOURCE.read_bytes()
    card516 = CARD516.read_bytes()
    source_meta = json.loads(SOURCE_META.read_text())
    assert len(source) == source_meta['modem_partition_bytes'] == 317386752
    assert sha(source) == source_meta['modem_partition_sha256']
    assert sha(card516) == '2e8711bf6341c24328cfa96bd287ea6f539a329f7c57c8e9c2164bc966d6d603'

    entry513 = find_entry(source, 2825, 397972)
    entry516 = find_entry(source, 2850, 839572)
    card516_offset, filesystem_bytes = cluster_offset(source, 2850)
    assert source[card516_offset:card516_offset + len(card516)] == card516

    modified = bytearray(source)
    struct.pack_into('<H', modified, entry513 + 20, 0)
    struct.pack_into('<H', modified, entry513 + 26, 2850)
    struct.pack_into('<I', modified, entry513 + 28, len(card516))
    changed = [i for i, (a, b) in enumerate(zip(source, modified)) if a != b]
    assert changed and all(entry513 + 26 <= i < entry513 + 32 for i in changed)
    output = OUT / 'modem.img'
    output.write_bytes(modified)

    extracted513_offset, _ = cluster_offset(modified, 2850)
    extracted513 = modified[extracted513_offset:extracted513_offset + len(card516)]
    assert extracted513 == card516
    (OUT / '513_0_0.mbn').write_bytes(extracted513)
    card = LegacyCard(OUT / '513_0_0.mbn')
    summary = card.summary()
    assert summary['hashes_verified'] is True
    assert summary['card'] == 'rfc_hwid516_sm8650_oplus_aa549_eu_na_pvt_ag'
    assert summary['signature_size'] == 104
    assert summary['certificate_chain_size'] == 3360

    report = {
        'source': {
            'firmware': 'PJD110_17.0.0.100(CN01)',
            'partition_bytes': len(source),
            'partition_sha256': sha(source),
            'fat_bytes_from_bpb': filesystem_bytes,
            'note': 'The OTA partition is smaller than the filesystem size recorded in its BPB; the OTA byte count is preserved.',
        },
        'change': {
            'directory_entry_513_offset': hex(entry513),
            'directory_entry_516_offset': hex(entry516),
            'cluster_before': 2825,
            'cluster_after': 2850,
            'size_before': 397972,
            'size_after': len(card516),
            'changed_bytes': len(changed),
            'card_content_changed': False,
            'card516_sha256': sha(card516),
            'extracted_513_sha256': sha(extracted513),
            'modified_partition_sha256': sha(modified),
        },
        'validation': {
            'extracted_513_equals_stock_516_byte_for_byte': extracted513 == card516,
            'card_hashes_verified': summary['hashes_verified'],
            'signature_size_preserved': summary['signature_size'],
            'certificate_chain_size_preserved': summary['certificate_chain_size'],
            'card_internal_hwid': summary['card'],
            'rrc_reference': 'out/op12-emu/pos-516.txt: B3A+B7A+n78A is accepted in both uplink arrangements by the same vendor code that rejects it with 513.',
        },
        'scope': 'Offline FAT metadata substitution and validation. The modem was not booted with this image. RFFE and actual RF behavior on the OnePlus 12 are untested.',
    }
    (OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
