"""Build the hw0540 EFS radio-resource table for card 540's routes 264/267 and run the vendor parser/search.

Routes 264 = [(64,468),(72,49),(636,380)] and 267 = [(64,468),(157,49),(636,380)] are the two
B3-uplink+B7+n78 card-540 routes whose RX chains match the CN phone scan (the PA revision is the
only remaining front-end difference; see docs/findings.md, thirteenth round).  This script converts
the card band-group descriptors and resource rows into a version-2 EFS table for hwid 540, then calls
the vendor parser c481629c (with the card hwid stub set to 540) and the search c4816b0c through
rr_search.session.  It shows the EFS table is accepted and the declared three-group query matches;
a B7-PCell query for the same bands returns 0 because card 540's B3 descriptor has the PCell bit set.

Run from any directory: python3 hw0540_route_probe.py
"""
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file())))
import _paths
_paths.setup()
import rf_descriptor as rd
import legacy_radio_resource as R
import rr_search
import rr_run

CARD = _paths.SCRATCH / 'fw/cn-17.0.0.100/files/image/modem_pr/so/540_0_0.mbn'


def build_table(card, pairs):
    bg = card.band_groups()
    res = {2: card.resources('lte'), 7: card.resources('nr5g')}
    combo = {
        'band_groups': [R.group_from_descriptor(bg[p[0]], n) for n, p in enumerate(pairs)],
        'radios': [R.radio_from_row(res[rd.tech(bg[p[0]])][p[1]]) for p in pairs],
    }
    table = {'hwid': card.hwid, 'techs': [{'tech': 8, 'combos': [combo]}]}
    data = R.build(table)
    assert R.parse(data, card.hwid) == table
    return table, data


def main():
    card = R.LegacyCardRoutes(CARD)
    routes = card.routes('lte_nr5g_3cc')
    rr_run.STUBS[0xc458bb98] = ('hwid', 540)
    for idx in (264, 267):
        pairs, flags = routes[idx]
        table, data = build_table(card, pairs)
        groups = table['techs'][0]['combos'][0]['band_groups']
        q_declared = [dict(pcell=1 if g['is_pcell'] else 0, band=g['band'], tech=g['tech'],
                           txbw=g['tx_bw_khz'] // 100, dl=g['dl_layers'], ul=g['ul_layers'])
                       for g in groups]
        queries = [
            ('declared', 8, q_declared),
            ('B7p+B3+n78', 8, [
                dict(pcell=1, band=7, tech=2, txbw=200, dl=2, ul=1),
                dict(pcell=0, band=3, tech=2, txbw=0, dl=2, ul=0),
                dict(pcell=1, band=78, tech=7, txbw=1000, dl=4, ul=1),
            ]),
        ]
        results = rr_search.session(data, queries, verbose=False)
        print(f'card 540 route {idx} pairs={pairs} flags={flags:#x} table_bytes={len(data)}')
        print('  groups:', [(g['band'], g['tech'], g['is_pcell'], g['dl_layers'],
                             g['ul_layers'], g['tx_bw_khz'], g['rx_bw_khz']) for g in groups])
        for name, ret, steps, out, msgs in results:
            print(f'  query {name}: return={ret} steps={steps} out={out[:16].hex()}')
        assert results[0][1] == 1 and results[1][1] == 0


if __name__ == '__main__':
    main()
