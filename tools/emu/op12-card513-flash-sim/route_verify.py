import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json
import struct
import sys
from pathlib import Path

REPO = _paths.REPO
SCRATCH = _paths.SCRATCH
sys.path.insert(0, str(REPO / 'tools'))
_paths.setup()
from legacy_radio_resource import LegacyCardRoutes, group_from_descriptor, radio_from_row, build, parse
import rr_search
import rr_run
from rsp import Emu, IMAGE
from run import Runner, load_qdb

OUT = REPO / 'out/op12-card513-flash-sim'
CONTROL = [(4, 4), (104, 12)]
CANDIDATE = [(4, 4), (45, 39), (104, 32)]


def combo(card, pairs):
    groups = card.band_groups()
    return {
        'band_groups': [group_from_descriptor(groups[bg], index) for index, (bg, _) in enumerate(pairs)],
        'radios': [radio_from_row(card.resources('lte' if groups[bg][2] & 7 == 2 else 'nr5g')[resource])
                   for bg, resource in pairs],
    }


def expected(card, pairs):
    groups = card.band_groups()
    rows = [card.resources('lte' if groups[bg][2] & 7 == 2 else 'nr5g')[resource] for bg, resource in pairs]
    return [row['raw'][:14] + bytes([row['mask'] & 31]) for row in rows]


def search(data, queries):
    load_qdb(str(SCRATCH / 'work/qdb-cn.txt'))
    e = Emu(str(SCRATCH / 'emu/seg'), IMAGE)
    results = []
    try:
        e.write(0x10000000, data + b'\0' * 64)
        r = Runner(e, dict(rr_run.STUBS), verbose=False)
        r.stubs.update({0xc4491994: ('msg', 0), 0xc449296c: ('msg', 0)})
        ret, _ = r.call(0xc481629c, [0x10000000, len(data)])
        assert ret == 1
        for name, tech, groups, expected_radios in queries:
            req, out = 0x11000000, 0x12000000
            e.write(req, rr_search.request(groups) + b'\0' * 64)
            e.write(out, b'\0' * 0x200)
            r.msgs.clear()
            try:
                ret, steps = r.call(0xc4816b0c, [0, tech, req, out, len(groups), 0])
                radios = None
                if ret == 1:
                    a, b = struct.unpack('<2I', e.mem(out, 8))
                    words = struct.unpack('<%dI' % ((b - a) // 4), e.mem(a, b - a))
                    radios = [e.mem(words[4] + i * 20, 15).hex() for i in range(expected_radios)]
                results.append({'query': name, 'return': ret, 'instructions': steps, 'radios': radios,
                                'messages': [m[0][1].strip() for m in r.msgs]})
            except RuntimeError as exc:
                results.append({'query': name, 'error': str(exc)[:800],
                                'messages': [m[0][1].strip() for m in r.msgs]})
        return results
    finally:
        e.close()


def main():
    card = LegacyCardRoutes(OUT / '513-c.mbn')
    routes = card.routes('lte_nr5g_3cc')
    assert routes[-1] == (CANDIDATE, 0x1fff)
    table = {'hwid': 513, 'techs': [{'tech': 8, 'combos': [combo(card, CONTROL), combo(card, CANDIDATE)]}]}
    data = build(table)
    assert parse(data, 513) == table
    b7 = dict(pcell=1, band=7, tech=2, txbw=200, dl=2, ul=1)
    b3 = dict(pcell=0, band=3, tech=2, txbw=0, dl=2, ul=0)
    n78 = dict(pcell=1, band=78, tech=7, txbw=1000, dl=4, ul=1)
    queries = [
        ('B7+B3+n78 candidate', 8, [b7, b3, n78], 3),
        ('B7+n78 control', 8, [b7, n78], 2),
        ('B7+B1+n78 negative', 8, [b7, dict(b3, band=1), n78], 3),
        ('B3 UL+B7+n78 negative', 8, [dict(b3, pcell=1, txbw=200, ul=1), dict(b7, pcell=0, txbw=0, ul=0), n78], 3),
    ]
    results = search(data, queries)
    assert results[0]['return'] == results[1]['return'] == 1
    assert results[0]['radios'] == [row.hex() for row in expected(card, CANDIDATE)]
    assert results[1]['radios'] == [row.hex() for row in expected(card, CONTROL)]
    assert results[2]['return'] == results[3]['return'] == 0
    report = {
        'method': 'The two route records read from rebuilt 513-c, converted to the vendor resource-table input and run through the vendor parser/search. This validates route contents, not the full C++ card-object loading path.',
        'card_routes': {'control': CONTROL, 'candidate': CANDIDATE},
        'results': results,
    }
    (OUT / 'route-verify-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
