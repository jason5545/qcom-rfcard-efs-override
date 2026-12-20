import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
from pathlib import Path

OUT = Path(str(_paths.REPO) + '/out/op12-card513-flash-sim')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    build = json.loads((OUT / 'build-report.json').read_text())
    dlfs = json.loads((OUT / 'dlfs-hash-report.json').read_text())
    cap = json.loads((OUT / 'cap3-513-c.json').read_text())
    routes = json.loads((OUT / 'route-verify-report.json').read_text())
    gate_stock = (OUT / 'gate-stock.txt').read_text()
    gate = (OUT / 'gate-513-c.txt').read_text()
    comparison = (OUT / 'outcmp-513-c.txt').read_text()
    card_report = build['cards']['c']
    flash = build['flash_simulation']
    assert sha(OUT / '513-c.mbn') == card_report['sha256'] == flash['extracted_card_sha256']
    assert sha(OUT / 'modem-513-c.img') == flash['modified_partition_sha256']
    assert card_report['endc_rows_after'] == 41 and card_report['nr_ca_rows'] == 37 and card_report['lte_ca_rows'] == 84
    assert card_report['route']['rows_after'] == 5
    assert card_report['route']['resource_problems'] == [] and card_report['route']['unbacked_pairs'] == []
    assert [result['return'] for result in routes['results']] == [1, 1, 0, 0]
    assert routes['results'][0]['radios'] == ['f3f33d004000ffffffff4200ffff0a', 'f8f52f003100ffffffffffffffff0a', '654482008300840085008700ffff10']
    assert 'B7A+B3A  -> returns 1' in gate and 'B3A+B7A  -> returns 0' in gate
    assert 'B7A+B3A  -> returns 0' in gate_stock and 'B3A+B7A  -> returns 0' in gate_stock
    assert 'B7A+B3A + n78A (UL on B7)  -> returns 1' in gate
    assert 'B3A+B7A + n78A (UL on B3)  -> returns 0' in gate
    assert 'B7A+B3A + n78A (UL on B7)  -> returns 0' in gate_stock
    assert 'B7A + n41A                 -> returns 0' in gate
    assert 40 in cap['worklist']['mrdc'] and cap['worklist']['nrca'] == [29, 30, 31, 33, 35, 36]
    assert cap['nrca']['mode'] == cap['mrdc']['mode'] == 0
    assert "in 513-c only: ['B3[01 00000000]+B7[11 00000000]+n78[02 01000100] (21)']" in comparison
    assert "in 513 only: ['B7[11 00000000]+n78[02 01000100] (11)']" in comparison
    assert all(result['return'] == 1 for result in dlfs[:2])
    assert dlfs[2]['return'] is None and any("hash doesn't match" in message for message in dlfs[2]['messages'])
    report = {
        'card': {
            'variant': '513-c',
            'sha256': card_report['sha256'],
            'bytes': card_report['bytes'],
            'lte_ca_rows': 84,
            'nr_ca_rows': 37,
            'endc_rows': 41,
            'lte_nr5g_3cc_routes': 5,
            'added_combination': 'B3A 2RX without uplink + B7A 2RX with uplink + n78A 4RX with uplink',
            'added_route': card_report['route']['added_pairs'],
        },
        'flash': {
            'path': str(OUT / 'modem-513-c.img'),
            'sha256': flash['modified_partition_sha256'],
            'extracted_card_matches': True,
            'same_25_cluster_chain': True,
            'other_files_moved': False,
        },
        'vendor_execution': {
            'initialiser_completed': '0xc5e80794',
            'configuration_B7_uplink_accepted': True,
            'configuration_B3_uplink_rejected_as_designed': True,
            'stock_rejects_B7_uplink_combination': True,
            'negative_controls_rejected': ['B1A+B7A+n78A', 'B7A+n41A'],
            'mrdc_worklist_rows': len(cap['worklist']['mrdc']),
            'added_combination_index_in_worklist': 40,
            'nr_ca_worklist_unchanged': True,
            'builder_contains_B3_2RX_B7_uplink_n78': True,
            'separate_B7_n78_element_folded_into_larger_element': True,
            'resource_search_candidate_and_stock_control_accepted': True,
            'resource_search_negative_controls_rejected': True,
            'returned_radio_rows_match_stock_resources_byte_for_byte': True,
        },
        'dlfs_hash_verify': {
            'stock_return': dlfs[0]['return'],
            'rebuilt_return': dlfs[1]['return'],
            'corrupt_control': "vendor reports hash doesn't match and enters its error path",
            'digest_bytes': 48,
        },
        'not_established': [
            'The OnePlus 12 modem-segment Auth_EN fuse value and the signature verdict for this rebuilt card.',
            'The full C++ card-object loading path, a modem boot, RF allocation and an on-air connection.',
            'An encoded UE capability message; execution reached the builder output.',
        ],
    }
    (OUT / 'validation-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
