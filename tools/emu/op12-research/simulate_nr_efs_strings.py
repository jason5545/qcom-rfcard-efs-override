import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import importlib.util
import json
import re
import struct
import sys
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from efs_rw import stat, sync, unlink, write_file

spec = importlib.util.spec_from_file_location('nv_sim', str(_paths.EMU / 'op12-research/simulate_nv28874.py'))
nv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nv)

OUT = REPO / 'out' / 'op12-nr-efs-sim'
CARD = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/513_0_0.mbn')
RODATA = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem.b27')
BAND_TABLE = RODATA.read_bytes()[0x2e1de0:0x2e2000]
BANDS = [int(x) for x in re.findall(rb'n(\d+)AA;', BAND_TABLE)]
NEW_NR = 'n77AA-n78A;'
NEW_ENDC = 'b7AA-b3AA-n40A;'
NEW_MDB_EXAMPLE = 'b1A[4]A[1]-n40A[4:100]A[1:100];'


def nr_text(combo):
    return '-'.join(f'n{band}AA' for band in combo) + ';'


def endc_text(combo):
    return '-'.join([*(f'b{band}AA' for band in combo[:-1]), f'n{combo[-1]}A']) + ';'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def card_offset(blob, va):
    phoff = struct.unpack_from('<I', blob, 28)[0]
    entsize, count = struct.unpack_from('<HH', blob, 42)
    for values in [struct.unpack_from('<8I', blob, phoff + i * entsize) for i in range(count)]:
        kind, offset, vaddr, _, filesz, _, _, _ = values
        if kind == 1 and vaddr <= va < vaddr + filesz:
            return offset + va - vaddr
    raise ValueError(hex(va))


def read_combos(blob, va, count):
    start = card_offset(blob, va)
    combos = []
    for index in range(count):
        values = struct.unpack_from('<12H', blob, start + index * 40)
        combo = []
        for value in values:
            if value == 0xffff:
                break
            combo.append(BANDS[value] if value < len(BANDS) else f'idx{value}')
        combos.append(combo)
    return combos


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    blob = CARD.read_bytes()
    nr = read_combos(blob, 0x36b58, 37)
    endc = read_combos(blob, 0x37190, 40)
    assert [77, 78] not in nr
    assert 77 in {band for combo in nr for band in combo}
    assert 78 in {band for combo in nr for band in combo}
    assert max(map(len, nr)) == 2
    assert max(map(len, endc)) == 3
    target_endc = [7, 7, 3, 3, 40]
    assert target_endc not in endc
    assert 40 in {band for combo in endc for band in combo}
    stock_nr_text = ''.join(nr_text(combo) for combo in nr)
    unmappable = [combo for combo in endc if any(isinstance(band, str) for band in combo)]
    assert unmappable == [[18, 'idx54', 5], [104, 'idx55', 5]]
    stock_endc = [combo for combo in endc if not any(isinstance(band, str) for band in combo)]
    stock_endc_text = ''.join(endc_text(combo) for combo in stock_endc)
    FILES = {
        '/nv/item_files/modem/nr5g/RRC/cap_prune': (NEW_NR + NEW_ENDC + stock_nr_text + stock_endc_text).encode(),
        '/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2': (NEW_ENDC + stock_endc_text + NEW_MDB_EXAMPLE).encode(),
    }

    files = nv.load_real_efs()
    results = {}
    for remote, content in FILES.items():
        assert remote not in files
        path = OUT / remote.rsplit('/', 1)[-1]
        path.write_bytes(content)
        modem = nv.MockWithUnlink(files)
        write_file(modem, remote, content)
        readback = modem.read_file(remote)
        assert readback == content
        assert sync(modem, use_adb=False)
        err, mode, size = stat(modem, remote)
        assert err == 0 and size == len(content)
        assert all(modem.files[path] == data for path, data in files.items())
        unlink(modem, remote)
        assert sync(modem, use_adb=False)
        err, _, _ = stat(modem, remote)
        assert err == 2
        results[remote] = {
            'text': content.decode(),
            'bytes': len(content),
            'sha256': sha(content),
            'write_chunks': modem.operations.count(nv.mock.EFS2_DIAG_WRITE),
            'readback_sha256': sha(readback),
            'rollback_stat_errno': err,
        }

    report = {
        'card': {
            'file': CARD.name,
            'nr_records': len(nr),
            'nr_max_components': max(map(len, nr)),
            'endc_records': len(endc),
            'endc_max_components': max(map(len, endc)),
            'nr_combo_n77_n78_present': False,
            'nr_bands_n77_n78_individually_present': True,
            'endc_b7_b7_b3_b3_n40_present': False,
            'endc_n40_individually_present': True,
            'stock_combos_preserved_in_files': f'{len(stock_endc)} of {len(endc)} EN-DC records; {len(nr)} of {len(nr)} NR records',
            'unmapped_endc_records_skipped': unmappable,
            'stock_nr_strings': len(nr),
            'stock_endc_strings': len(stock_endc),
        },
        'mock_efs2': results,
        'scope': 'Valid EFS string construction and mocked DIAG EFS2 write/readback/sync/delete. The RRC consumer was not executed, so this does not prove that the modem accepts these combos or that RF hardware can use them.',
    }
    (OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
