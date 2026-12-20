"""Known-answer test: every single-radio stock route of a card, written as an EFS table, parsed and searched by the vendor code."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json, collections
HERE = os.path.dirname(os.path.abspath(__file__)); S = str(_paths.SCRATCH)
sys.path.insert(0, HERE); sys.path.insert(0, str(_paths.EMU / 'op12-emu/analysis')); sys.path.insert(0, str(_paths.REPO) + '/tools')
from rsp import *; from run import *
import rr_run, rr_search
from lib import Card, rr
card = Card(sys.argv[1]); only = sys.argv[2].split(',') if len(sys.argv) > 2 else None
TECH = {'lte': 2, 'nr5g': 7, 'lte_nr5g': 8}
blocks = collections.OrderedDict(); cases = []
for t, routes in card.tables.items():
    if only and t not in only: continue
    tech = TECH[t.rsplit('_', 1)[0]]
    for pairs, flags in routes:
        if any(card.nrad(b) != 1 for b, _ in pairs): continue
        combo = {'band_groups': [rr.group_from_descriptor(card.bg[b], n) for n, (b, r) in enumerate(pairs)], 'radios': [rr.radio_from_row(card.row(p)) for p in pairs]}
        req = [dict(pcell=int(g['is_pcell']), band=g['band'], tech=g['tech'], txbw=g['tx_bw_khz'] // 100, dl=g['dl_layers'], ul=g['ul_layers']) for g in combo['band_groups']]
        blocks.setdefault(tech, []).append(combo); cases.append((t, tech, pairs, req))
table = {'hwid': card.hwid, 'techs': [{'tech': k, 'combos': v} for k, v in blocks.items()]}
data = rr.build(table); assert rr.parse(data, card.hwid) == table
print('card', card.hwid, 'stock routes written:', len(cases), 'file bytes:', len(data), {k: len(v) for k, v in blocks.items()}, flush=True)
# what any stock route with the same request would answer
def key(tech, req): return (tech, json.dumps(req, sort_keys=True))
answers = collections.defaultdict(set)
for t, tech, pairs, req in cases:
    answers[key(tech, req)].add(tuple(card.row(p)['raw'][:14] + bytes([card.row(p)['mask'] & 31]) for p in pairs))
load_qdb(S + '/work/qdb-cn.txt')
e = Emu(S + '/emu/seg', IMAGE)
try:
    e.write(0x10000000, data + b'\0' * 64)
    stubs = dict(rr_run.STUBS); stubs[0xc458bb98] = ('hwid', card.hwid); stubs.update({0xc4491994: ('msg', 0), 0xc449296c: ('msg', 0)})
    r = Runner(e, stubs, verbose=False)
    ret, steps = r.call(0xc481629c, [0x10000000, len(data)], max_steps=40000000)
    said = [(t.split('| ')[-1][:70], a[:2]) for (f, t), a in r.msgs if 'rfc_' in t and 'Clean up' not in t]
    print('vendor parser returned', ret, 'after', steps, 'instructions; combos it reported:', sum(1 for t, a in said if 'return byte_index' in t), '; last:', said[-1], flush=True)
    res = collections.Counter(); bad = []; r.quiet_msgs = True
    stride = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    want = {(2, 3), (2, 7), (7, 78)}
    for n, (t, tech, pairs, req) in enumerate(cases):
        special = {(card.tech(b), card.band(b)) for b, _ in pairs} == want
        if n % stride and not special: continue
        res['searched'] += 1; res['of them B7+B3+n78'] += special
        e.write(0x11000000, rr_search.request(req) + b'\0' * 64); e.write(0x12000000, b'\0' * 0x40); r.msgs.clear()
        found, steps = r.call(0xc4816b0c, [0, tech, 0x11000000, 0x12000000, len(req), 0])
        if not found: res['not found'] += 1; bad.append((t, pairs, 'not found')); continue
        a, b = struct.unpack('<2I', e.mem(0x12000000, 8)); words = struct.unpack('<%dI' % ((b - a) // 4), e.mem(a, b - a))
        radios = e.mem(words[4], 20 * len(pairs)); got = tuple(radios[i * 20:i * 20 + 15] for i in range(len(pairs)))
        mine = tuple(card.row(p)['raw'][:14] + bytes([card.row(p)['mask'] & 31]) for p in pairs)
        if got == mine: res['found, radios equal to this stock route'] += 1
        elif got in answers[key(tech, req)]: res['found, radios of another stock route with the same request'] += 1
        else: res['found, radios differ'] += 1; bad.append((t, pairs, [g.hex() for g in got]))
    print(json.dumps(dict(res))); print('by table', dict(collections.Counter(t for t, *_ in cases)))
    for b in bad[:12]: print('  ', b)
finally:
    e.close()
