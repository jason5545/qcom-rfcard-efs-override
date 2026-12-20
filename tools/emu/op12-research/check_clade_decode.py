import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import importlib.util
import subprocess
from pathlib import Path

spec = importlib.util.spec_from_file_location('clade', str(_paths.RESEARCH) + '/qualcomm-clade2/clade.py')
clade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clade)

BASE = 0xc4490000
COMP_SIZE = 0x26a28c0
DICT = 0xc6ec0000
EXC = BASE + COMP_SIZE
SAMPLE_LINES = 4096

image = Path(str(_paths.RESEARCH) + '/modem-full.elf')
codec = clade.Clade1(image.read_bytes(), comp_v=BASE, comp_size=COMP_SIZE,
                     dict_v=DICT, exc_hi_v=EXC, out_v=BASE)
dicts = codec.dicts()
out = b''.join(codec.decode_line(i, dicts) for i in range(SAMPLE_LINES))
path = Path(str(_paths.RESEARCH) + '/clade-v1-sample.bin')
path.write_bytes(out)
text = clade.disassemble(str(path), BASE)
Path(str(_paths.RESEARCH) + '/clade-v1-sample.s').write_text(text)
print('dictionary ORs:', [hex(__import__('functools').reduce(int.__or__, d)) for d in dicts])
print('size:', hex(len(out)), 'unknown:', clade.unknown_rate(text))
print('\n'.join(text.splitlines()[:160]))
