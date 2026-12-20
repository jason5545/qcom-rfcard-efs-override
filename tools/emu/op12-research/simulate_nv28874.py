import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import importlib.util
import json
import re
import struct
import sys
import zlib
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
import legacy_lte_ca as L
from efs_rw import stat, sync, unlink, write_file

spec = importlib.util.spec_from_file_location('mock_modem', str(_paths.EMU / 'op12-research/simulate_mdb_flash.py'))
mock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mock)
from qcsuper.protocol.efs2 import EFS2_DIAG_UNLINK

BASE = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/513_0_0.mbn')
SMALL = Path(str(_paths.CACHE) + '/legacy-lte/op12-513-20261219/513_0_0-small-93.mbn')
EFS_ROOT = Path(str(_paths.SCRATCH) + '/efs')
OUT = REPO / 'out' / 'op12-nv28874-sim'
REMOTE = '/nv/item_files/rfnv/00028874'
MIMO = {2: 2, 3: 4, 6: 2, 8: 4, 15: 8}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def convert(records):
    payload = bytearray(struct.pack('<HH', 0, len(records) * 2))
    for record in records:
        L.validate_record(record)
        dl = bytearray(struct.pack('<H', 201))
        ul = bytearray(struct.pack('<H', 202))
        for index in range(L.MAX_COMPONENTS):
            band, dl_class, dl_ant, ul_class, ul_ant, _ = struct.unpack_from('<HBBBBB', record, 2 + index * 8)
            if band:
                dl += struct.pack('<HBB', band, dl_class, MIMO[dl_ant])
                if ul_class:
                    ul += struct.pack('<HBB', band, ul_class, ul_ant)
        dl += bytes(24 - (len(dl) - 2))
        ul += bytes(24 - (len(ul) - 2))
        payload += dl + ul
    return bytes(payload)


def parse(payload):
    zero, count = struct.unpack_from('<HH', payload, 0)
    assert zero == 0 and count % 2 == 0 and len(payload) == 4 + count * 26
    records = []
    for index in range(0, count, 2):
        dl_type = struct.unpack_from('<H', payload, 4 + index * 26)[0]
        ul_type = struct.unpack_from('<H', payload, 4 + (index + 1) * 26)[0]
        assert (dl_type, ul_type) == (201, 202)
        dl, ul = [], []
        for slot in range(6):
            band, bw, mimo = struct.unpack_from('<HBB', payload, 6 + index * 26 + slot * 4)
            if band:
                dl.append((band, bw, mimo))
            band, bw, mimo = struct.unpack_from('<HBB', payload, 6 + (index + 1) * 26 + slot * 4)
            if band:
                ul.append((band, bw, mimo))
        for slot in range(6):
            for entry in (index, index + 1):
                offset = 6 + entry * 26 + slot * 4
                band, bw, mimo = struct.unpack_from('<HBB', payload, offset)
                if not band:
                    assert bw == 0 and mimo == 0
        records.append((dl, ul))
    return records


class MockWithUnlink(mock.MockEfs):
    def req(self, command, body):
        if command == EFS2_DIAG_UNLINK:
            path = body.split(b'\0')[0].decode('latin1')
            existed = self.files.pop(path, None) is not None
            self.operations.append(command)
            return self.response(command, struct.pack('<i', 0 if existed else 2))
        return super().req(command, body)


def load_real_efs():
    files = {}
    for path in EFS_ROOT.rglob('*'):
        if path.is_file():
            rel = '/' + str(path.relative_to(EFS_ROOT))
            files[re.sub(r'__[0-9A-F]{4}_[0-9A-F]$', '', rel)] = path.read_bytes()
    return files


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    base = L.LegacyCard(BASE)
    small = L.LegacyCard(SMALL)
    base_keys = {L.record_key(record) for record in base.records}
    added = []
    for target in ('7A-3A-1A', '28A-3A'):
        matches = [record for record in small.records if L.record_key(record) == target and target not in base_keys]
        assert matches, target
        added.append(matches[0])
    modified_records = base.records + added
    stock_raw = convert(base.records)
    modified_raw = convert(modified_records)
    stock_parsed = parse(stock_raw)
    modified_parsed = parse(modified_raw)
    assert len(stock_parsed) == 84 and len(modified_parsed) == 86
    assert stock_parsed == modified_parsed[:84]
    stock_zlib = zlib.compress(stock_raw, 6)
    modified_zlib = zlib.compress(modified_raw, 6)
    assert zlib.decompress(stock_zlib) == stock_raw and zlib.decompress(modified_zlib) == modified_raw
    for name, raw, compressed in (('stock-84', stock_raw, stock_zlib), ('small-86', modified_raw, modified_zlib)):
        (OUT / f'{name}.bin').write_bytes(raw)
        (OUT / name).write_bytes(compressed)

    files = load_real_efs()
    assert REMOTE not in files
    modem = MockWithUnlink(files)
    write_file(modem, REMOTE, modified_zlib)
    assert modem.read_file(REMOTE) == modified_zlib
    assert sync(modem, use_adb=False)
    readback_hash = sha(modem.read_file(REMOTE))
    err, mode, size = stat(modem, REMOTE)
    assert err == 0 and size == len(modified_zlib)
    untouched = all(modem.files[path] == data for path, data in files.items())
    assert untouched
    unlink(modem, REMOTE)
    assert sync(modem, use_adb=False)
    err, _, _ = stat(modem, REMOTE)
    assert err == 2

    report = {
        'source_card': {'file': BASE.name, 'records': base.count, 'sha256': sha(base.blob)},
        'nv_format': {'downlink_type': 201, 'uplink_type': 202, 'slots_per_entry': 6, 'bytes_per_entry': 26,
                      'mimo_mapping_from_card': MIMO, 'ul_qam_preserved_in_nv': False},
        'stock_nv': {'records': 84, 'entry_count': 168, 'raw_bytes': len(stock_raw), 'zlib_bytes': len(stock_zlib),
                     'raw_sha256': sha(stock_raw), 'zlib_sha256': sha(stock_zlib)},
        'modified_nv': {'records': 86, 'entry_count': 170, 'added': ['7A-3A-1A', '28A-3A'],
                        'raw_bytes': len(modified_raw), 'zlib_bytes': len(modified_zlib),
                        'raw_sha256': sha(modified_raw), 'zlib_sha256': sha(modified_zlib),
                        'first_84_records_unchanged': True},
        'mock_efs2': {'real_efs_files_loaded': len(files), 'write_chunks': modem.operations.count(mock.EFS2_DIAG_WRITE),
                      'readback_sha256': readback_hash,
                      'other_files_unchanged': untouched, 'rollback_stat_errno': err},
        'getter_model': 'GOT relocations resolve to the internal table address, so stock also uses it. Its contents must be initialized by the external framework. NV 28874 may replace those contents, but the link from the NV parser to this table still requires a phone trace.',
    }
    (OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
