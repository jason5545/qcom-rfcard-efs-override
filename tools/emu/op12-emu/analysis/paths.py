"""sig path -> underlying device, from a legacy card's <tech>_band<N>_{rx,tx}_path_info tables."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import re, struct, sys, collections
from pathlib import Path
REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
import legacy_radio_resource as rr
import rf_descriptor as rd
ENTRY = 104
TECH = {'lte': 2, 'nr5g': 7}
def path_map(card):
    """{(tech, 'rx'|'tx', sig_path): {'bands': set, 'devices': set, 'w12': set}}"""
    out = {}
    for name in card.symbols:
        m = re.fullmatch(r'(lte|nr5g)_band(\d+)_(rx|tx)_path_info', name)
        if not m: continue
        try: blob = card.blob(name)
        except ValueError:
            out.setdefault('_bss', []).append(name); continue
        assert len(blob) % ENTRY == 0, (name, len(blob))
        for i in range(0, len(blob), ENTRY):
            sig, dev, w12 = struct.unpack_from('<HHH', blob, i + 8)
            e = out.setdefault((TECH[m.group(1)], m.group(3), sig), {'bands': set(), 'devices': set(), 'w12': set()})
            e['bands'].add(int(m.group(2))); e['devices'].add(dev); e['w12'].add(w12)
    return out
if __name__ == '__main__':
    for path in sorted(Path(sys.argv[1]).glob('*.mbn')):
        card = rr.LegacyCardRoutes(path); pm = path_map(card)
        bss0 = pm.get('_bss', []); pm = {k: v for k, v in pm.items() if k != '_bss'}; multi_dev = sum(1 for e in pm.values() if len(e['devices']) > 1)
        multi_band = sum(1 for e in pm.values() if len(e['bands']) > 1)
        rxdev = collections.Counter(d for (t, k, s), e in pm.items() if k == 'rx' for d in e['devices'])
        txdev = collections.Counter(d for (t, k, s), e in pm.items() if k == 'tx' for d in e['devices'])
        maxsig = max(s for (_, _, s) in pm)
        print(path.name, 'paths', len(pm), 'max', maxsig, 'multi_dev', multi_dev, 'multi_band', multi_band, 'rx devices', dict(sorted(rxdev.items())), 'tx devices', dict(sorted(txdev.items())), 'bss', len(bss0))
