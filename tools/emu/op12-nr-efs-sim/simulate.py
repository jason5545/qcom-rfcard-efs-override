import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from efs_rw import stat, sync, unlink, write_file

spec = importlib.util.spec_from_file_location('nv_sim', str(_paths.EMU / 'op12-research/simulate_nv28874.py'))
nv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nv)

spec = importlib.util.spec_from_file_location('mdb_sim', str(_paths.EMU / 'op12-research/simulate_mdb_flash.py'))
mdb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mdb)

OUT = REPO / 'out' / 'op12-nr-efs-sim'
PARSED = Path(str(_paths.RESEARCH) + '/card513-parsed')
CARD = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/513_0_0.mbn')
REMOTE_PRUNE = '/nv/item_files/modem/nr5g/RRC/cap_prune'
REMOTE_COMBO = '/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2'

POSITIVE = {
    'B1+B3+n78': 'b1A[4]-b3A[4]A[1]-n78A[4]A[1];',
    'B7+n40': 'b7A[2]A[1]-n40A[2]A[1];',
    'n28+n78': 'n28A[2]A[1]-n78A[4];',
}
NEGATIVE = {
    'n77+n78': 'n77A[4]A[1]-n78A[4]A[1];',
    'B7+B7+B3+B3+n40': 'b7A[2]A[1]-b7A[2]A[1]-b3A[4]A[1]-b3A[4]A[1]-n40A[2]A[1];',
    'B7+B3+n40': 'b7A[2]A[1]-b3A[4]A[1]-n40A[2]A[1];',
}
COMPONENT = re.compile(r'([bn])(\d{1,3})([A-Q]?)\[?([\d,]{0,8})]?([A-Q]?)\[?([\d,]{0,8})]?')
CLASS = {letter: index for index, letter in enumerate('ABCDEFGHIJKLMNOPQ', 1)}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def antennas(text):
    return [int(value) for value in text.split(',') if value] if text else []


def parse_combo(text):
    result = []
    for token in text.rstrip(';').split('-'):
        match = COMPONENT.fullmatch(token)
        assert match, token
        rat, band, dl_class, dl_ant, ul_class, ul_ant = match.groups()
        result.append({
            'rat': 'LTE' if rat == 'b' else 'NR',
            'band': int(band),
            'dl_bw_class_code': CLASS.get(dl_class, 0),
            'ul_bw_class_code': CLASS.get(ul_class, 0),
            'dl_antenna_pattern': antennas(dl_ant),
            'ul_antenna_pattern': antennas(ul_ant),
        })
    return result


def group_signature(group):
    signature = {key: group[key] for key in (
        'rat', 'band', 'dl_bw_class_code', 'ul_bw_class_code')}
    for key in ('dl_antenna_pattern', 'ul_antenna_pattern'):
        pattern = list(group[key])
        while pattern and pattern[-1] == 0:
            pattern.pop()
        signature[key] = pattern
    return signature


def rf_match(combo_text, groups):
    parsed = parse_combo(combo_text)
    for offset in range(len(groups) - len(parsed) + 1):
        if all(group_signature(group) == component
               for group, component in zip(groups[offset:offset + len(parsed)], parsed)):
            return True
    return False


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    card_sha = sha(CARD.read_bytes())
    datasets = {}
    for tech in ('nrca', 'endc'):
        data = json.loads((PARSED / f'513_0_0_rf_{tech}.json').read_text())
        assert data['metadata']['input_sha256'] == card_sha
        datasets[tech] = data
    nr_groups = datasets['nrca']['band_groups']
    endc_groups = datasets['endc']['band_groups']
    nr_records = [combo['group_indices'] for combo in datasets['nrca']['combinations']]
    endc_records = [combo['group_indices'] for combo in datasets['endc']['combinations']]
    assert len(nr_records) == 37 and len(endc_records) == 40
    assert 77 in {group['band'] for group in nr_groups}
    assert 78 in {group['band'] for group in nr_groups}

    def card_match(text):
        if text.startswith('n'):
            return any(rf_match(text, [nr_groups[index] for index in indices]) for indices in nr_records)
        return any(rf_match(text, [endc_groups[index] for index in indices]) for indices in endc_records)

    results = {}
    for name, text in POSITIVE.items():
        results[name] = {'text': text, 'rf_match': card_match(text), 'expected': True}
        assert results[name]['rf_match'], name
    for name, text in NEGATIVE.items():
        results[name] = {'text': text, 'rf_match': card_match(text), 'expected': False}
        assert not results[name]['rf_match'], name

    _, records, entries, values = mdb.parse_mdb(mdb.SOURCE.read_bytes())
    mdb_results = {}
    for plmn in ('466-97', '466-01'):
        index = mdb.record_index(entries, values, plmn)
        band_sequences = [tuple(re.findall(rb'[bn]\d+', combo)) for combo in mdb.combos(records[index]['raw'])]
        for name in ('B1+B3+n78', 'n28+n78'):
            wanted = tuple(part.encode() for part in name.split('+'))
            present = wanted in band_sequences
            assert not present, (plmn, name)
            mdb_results[f'{plmn}:{name}'] = {'present_in_stock_mdb': present}

    files_to_write = {
        REMOTE_PRUNE: ''.join(POSITIVE.values()).encode(),
        REMOTE_COMBO: ''.join([*POSITIVE.values(), *NEGATIVE.values()]).encode(),
    }
    original_files = nv.load_real_efs()
    write_results = {}
    for remote, content in files_to_write.items():
        assert remote not in original_files
        path = OUT / remote.rsplit('/', 1)[-1]
        path.write_bytes(content)
        modem = nv.MockWithUnlink(original_files)
        write_file(modem, remote, content)
        assert modem.read_file(remote) == content
        assert sync(modem, use_adb=False)
        err, mode, size = stat(modem, remote)
        assert err == 0 and size == len(content)
        rebooted = nv.MockWithUnlink(modem.persisted)
        assert rebooted.read_file(remote) == content
        assert all(modem.files[path] == data for path, data in original_files.items())
        unlink(modem, remote)
        assert sync(modem, use_adb=False)
        err, _, _ = stat(modem, remote)
        assert err == 2
        write_results[remote] = {
            'text': content.decode(),
            'bytes': len(content),
            'sha256': sha(content),
            'write_chunks': modem.operations.count(nv.mock.EFS2_DIAG_WRITE),
            'mock_reboot_readback_sha256': sha(rebooted.read_file(remote)),
            'rollback_stat_errno': err,
        }

    report = {
        'source': {
            'card': CARD.name,
            'sha256': card_sha,
            'nr_records': len(nr_records),
            'endc_records': len(endc_records),
            'card_parser': 'https://github.com/jason-akw/qcom-rfcard-mbn-parser/blob/34014129df3d4a98dcd1b5e96c14d0926589d984/legacy_rfcard_parser.py',
            'string_grammar': 'https://github.com/handymenny/uecapabilityparser/blob/master/src/main/java/it/smartphonecombo/uecapabilityparser/importer/ImportNrCapPrune.kt',
            'model': 'Exact ordered band/RAT, DL class, UL class and antenna-pattern match against the card. Bandwidth is omitted from these probes and therefore not modeled.',
        },
        'positive_controls_absent_from_stock_mdb': mdb_results,
        'rf_match_model': results,
        'expected_source_behavior': {
            'cap_prune': 'Allowlist only; a positive RF match does not make this file an additive source.',
            'cap_band_combo_v2': 'Source 1 is read and parsed. The normal get_add path validates each combo against RF; positive controls have a candidate, while negative controls do not.',
            'consumer_addresses': {
                'registry_read': '0xc63b05a4',
                'source_1_buffer': '0xc63e1ac4',
                'parser_call': '0xc63e1c54',
                'rf_validation_call': '0xc63e20f0',
                'matched_component_count_check': '0xc63e123c',
                'direct_copy_alternate_branch': '0xc63e23a8',
            },
        },
        'mock_efs2': {
            'real_efs_files_loaded': len(original_files),
            'other_files_unchanged': True,
            'files': write_results,
        },
        'scope': 'Static RF matching model based on disassembled OnePlus 12 firmware plus mocked DIAG EFS2 transport. The modem parser and UE capability encoder were not executed, and no phone or RF behavior was tested.',
    }
    (OUT / 'simulation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
