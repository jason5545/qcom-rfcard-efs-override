import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import copy
import hashlib
import os
import runpy
import sys
from pathlib import Path

EMU = Path(str(_paths.SCRATCH) + '/emu')
OUT = Path(str(_paths.REPO) + '/out/op12-card513-flash-sim')
_paths.setup()
import cardsel
import gcard

gcard.install()
_, tables_a = gcard.build('513+a')
_, tables_b = gcard.build('513+b')
tables_c = copy.deepcopy(tables_b)
tables_c['mrdc']['combinations'][40]['group_indices'] = [56, 33, 12]
new_group = copy.deepcopy(tables_c['mrdc']['band_groups'][51])
new_group.update(group_index=56, raw_hex='0d 08 04 00 00 01 20 84 00 00 00 00',
                 dl_antenna_index=2, dl_antenna='ANTENNA_2', dl_antenna_pattern=[2, 0, 0, 0, 0, 0, 0, 0])
tables_c['mrdc']['band_groups'].append(new_group)
stock_card = cardsel._card
stock_describe = cardsel._describe


def card(hwid, fw=cardsel.FW):
    if hwid == '513+fa':
        return str(OUT / '513-a.mbn'), tables_a
    if hwid == '513+fb':
        return str(OUT / '513-b.mbn'), tables_b
    if hwid == '513+fc':
        return str(OUT / '513-c.mbn'), tables_c
    return stock_card(hwid, fw)


def describe(hwid, fw=cardsel.FW):
    path, tables = card(hwid, fw)
    if hwid in ('513+fa', '513+fb', '513+fc'):
        data = Path(path).read_bytes()
        return ('rebuilt 513, %s, sha256 %s, EN-DC %d, NR-CA %d'
                % (Path(path).name, hashlib.sha256(data).hexdigest(),
                   len(tables['mrdc']['combinations']), len(tables['nrca']['combinations'])))
    return stock_describe(hwid, fw)


cardsel.card = card
cardsel.describe = describe
script = sys.argv[1]
sys.argv = sys.argv[1:]
runpy.run_path(str(EMU / script), run_name='__main__')
