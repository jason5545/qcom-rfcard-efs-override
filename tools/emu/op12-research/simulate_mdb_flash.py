import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from efs_rw import stat, sync, write_file
from efs_tool import Efs
from qcsuper.protocol.efs2 import (EFS2_DIAG_CLOSE, EFS2_DIAG_OPEN, EFS2_DIAG_READ,
                                   EFS2_DIAG_STAT, EFS2_DIAG_SYNC_GET_STATUS,
                                   EFS2_DIAG_SYNC_NO_WAIT, EFS2_DIAG_WRITE)
from qcsuper.protocol.messages import DIAG_SUBSYS_CMD_F

SOURCE = Path(str(_paths.RESEARCH) + '/plmn2cacombos_lte-cn.mdb')
OUT_DIR = REPO / 'out' / 'op12-mdb-sim'
REMOTE = '/mdb/lte/plmn2cacombos_lte.mdb'
COMBO = b'41C-3A-1AA-mAll'
TARGET_PLMNS = ('466-97', '466-99', '466-89')
DONOR_PLMN = '466-01'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse_mdb(blob):
    first_z, first_raw = struct.unpack_from('<II', blob, 0x2f)
    index_compressed = blob[0x37:0x37 + first_z]
    index = zlib.decompress(index_compressed)
    assert len(index) == first_raw
    records = [{'raw': index, 'compressed': index_compressed, 'kind': 'index'}]
    pos = 0x37 + first_z
    while pos < len(blob):
        raw_size, z_size = struct.unpack_from('<HH', blob, pos)
        compressed = blob[pos + 4:pos + 4 + z_size]
        raw = zlib.decompress(compressed)
        assert len(raw) == raw_size
        records.append({'raw': raw, 'compressed': compressed, 'kind': 'data'})
        pos += 4 + z_size
    assert pos == len(blob)
    entries = [struct.unpack_from('<II', index, off) for off in range(24, len(index), 8)]
    values = sorted({value for _, value in entries})
    assert len(values) == len(records) - 1
    return blob[:0x37], records, entries, values


def decode_plmn(key):
    b = key.to_bytes(3, 'big')
    return (f'{b[0] & 15}{b[0] >> 4}{b[1] & 15}-'
            f'{b[2] & 15}{b[2] >> 4}' + ('' if b[1] >> 4 == 15 else str(b[1] >> 4)))


def record_index(entries, values, plmn):
    value = next(value for key, value in entries if decode_plmn(key) == plmn)
    return values.index(value) + 1


def combos(raw):
    return raw.rstrip(b';').split(b';')


def rebuild(header, records):
    return header + records[0]['compressed'] + b''.join(
        struct.pack('<HH', len(record['raw']), len(record['compressed'])) + record['compressed']
        for record in records[1:]
    )


class MockEfs(Efs):
    def __init__(self, files):
        self.files = {path: bytes(data) for path, data in files.items()}
        self.persisted = dict(self.files)
        self.fds = {}
        self.next_fd = 1
        self.next_token = 1
        self.operations = []

    def response(self, command, body):
        return struct.pack('<BH', DIAG_SUBSYS_CMD_F, command) + body

    def req(self, command, body):
        self.operations.append(command)
        if command == EFS2_DIAG_OPEN:
            flags, mode = struct.unpack_from('<ii', body, 0)
            path = body[8:].split(b'\0')[0].decode('latin1')
            err = 0
            if flags == 0 and path not in self.files:
                err = 2
            if not err:
                if flags != 0:
                    self.files[path] = b''
                fd = self.next_fd
                self.next_fd += 1
                self.fds[fd] = path
            else:
                fd = 0
            return self.response(command, struct.pack('<ii', fd, err))
        if command == EFS2_DIAG_WRITE:
            fd, offset = struct.unpack_from('<iI', body, 0)
            chunk = body[8:]
            path = self.fds[fd]
            data = bytearray(self.files[path])
            if len(data) < offset:
                data.extend(bytes(offset - len(data)))
            data[offset:offset + len(chunk)] = chunk
            self.files[path] = bytes(data)
            return self.response(command, struct.pack('<iIii', fd, offset, len(chunk), 0))
        if command == EFS2_DIAG_READ:
            fd, count, offset = struct.unpack_from('<iII', body, 0)
            chunk = self.files[self.fds[fd]][offset:offset + count]
            return self.response(command, struct.pack('<iIii', fd, offset, len(chunk), 0) + chunk)
        if command == EFS2_DIAG_CLOSE:
            fd = struct.unpack_from('<i', body, 0)[0]
            self.fds.pop(fd, None)
            return self.response(command, struct.pack('<i', 0))
        if command == EFS2_DIAG_STAT:
            path = body.split(b'\0')[0].decode('latin1')
            if path not in self.files:
                return self.response(command, struct.pack('<7i', 2, 0, 0, 0, 0, 0, 0))
            return self.response(command, struct.pack('<7i', 0, 0o100644, len(self.files[path]), 1, 0, 0, 0))
        if command == EFS2_DIAG_SYNC_NO_WAIT:
            token = self.next_token
            self.next_token += 1
            self.persisted = dict(self.files)
            return self.response(command, struct.pack('<HIi', 0, token, 0))
        if command == EFS2_DIAG_SYNC_GET_STATUS:
            return struct.pack('<BHBBBi', DIAG_SUBSYS_CMD_F, command, 0, 0, 1, 0)
        raise AssertionError(f'unexpected EFS command {command}')


def flash(files, payload):
    modem = MockEfs(files)
    write_file(modem, REMOTE, payload)
    readback = modem.read_file(REMOTE)
    assert readback == payload
    assert sync(modem, use_adb=False)
    err, mode, size = stat(modem, REMOTE)
    assert err == 0 and size == len(payload)
    rebooted = MockEfs(modem.persisted)
    assert rebooted.read_file(REMOTE) == payload
    return {
        'write_chunks': modem.operations.count(EFS2_DIAG_WRITE),
        'readback_sha256': sha(readback),
        'stat_size_after_sync': size,
        'sync_completed': True,
        'mock_reboot_readback_sha256': sha(rebooted.read_file(REMOTE)),
        'persisted_files': modem.persisted,
    }


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stock = SOURCE.read_bytes()
    header, records, entries, values = parse_mdb(stock)
    assert rebuild(header, records) == stock
    stock_zlib_matches = sum(zlib.compress(record['raw'], 6) == record['compressed'] for record in records)

    target_index = record_index(entries, values, TARGET_PLMNS[0])
    donor_index = record_index(entries, values, DONOR_PLMN)
    assert all(record_index(entries, values, plmn) == target_index for plmn in TARGET_PLMNS)
    target_before = combos(records[target_index]['raw'])
    donor = combos(records[donor_index]['raw'])
    assert COMBO in donor and COMBO not in target_before
    separator = b'' if records[target_index]['raw'].endswith(b';') else b';'
    modified_raw = records[target_index]['raw'] + separator + COMBO
    modified_records = [dict(record) for record in records]
    modified_records[target_index]['raw'] = modified_raw
    modified_records[target_index]['compressed'] = zlib.compress(modified_raw, 6)
    modified = rebuild(header, modified_records)
    modified_path = OUT_DIR / 'plmn2cacombos_lte-twm-sim.mdb'
    modified_path.write_bytes(modified)

    _, check_records, check_entries, check_values = parse_mdb(modified)
    assert len(combos(check_records[target_index]['raw'])) == len(target_before) + 1
    assert combos(check_records[target_index]['raw']).count(COMBO) == 1
    for index, (old, new) in enumerate(zip(records, check_records)):
        if index != target_index:
            assert old['raw'] == new['raw'] and old['compressed'] == new['compressed']

    first = flash({REMOTE: stock}, modified)
    modified_store = first.pop('persisted_files')
    second = flash(modified_store, stock)
    second.pop('persisted_files')
    assert second['readback_sha256'] == sha(stock)

    report = {
        'source': {
            'device': 'OnePlus 12 PJD110',
            'firmware': 'PJD110_17.0.0.100(CN01)',
            'modem': 'MPSS.DE.5.0-02708-LANAI_GEN_PACK-1',
            'remote_path': REMOTE,
            'sha256': sha(stock),
            'bytes': len(stock),
            'mdb_records': len(records),
            'plmn_index_entries': len(entries),
            'stock_rebuild_byte_exact': True,
            'stock_zlib_level6_exact_records': stock_zlib_matches,
        },
        'change': {
            'target_plmns': TARGET_PLMNS,
            'donor_plmn': DONOR_PLMN,
            'target_record': target_index,
            'donor_record': donor_index,
            'combo': COMBO.decode(),
            'combo_count_before': len(target_before),
            'combo_count_after': len(target_before) + 1,
            'other_records_unchanged': True,
            'modified_sha256': sha(modified),
            'modified_bytes': len(modified),
        },
        'mock_efs2_flash': first,
        'mock_efs2_rollback': second,
        'scope': 'Offline MDB reconstruction and mocked DIAG EFS2 transport; no physical phone or radio behavior tested.',
    }
    (OUT_DIR / 'simulation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
