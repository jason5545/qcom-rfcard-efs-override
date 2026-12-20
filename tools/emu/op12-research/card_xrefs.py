import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import re
import sys
from pathlib import Path

sys.path.insert(0, str(_paths.REPO) + '/tools')
from legacy_lte_ca import LegacyCard

card_path = Path(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/513_0_0.mbn')
card = LegacyCard(card_path)
functions = sorted((s['value'], s['size'], s['name']) for s in card.symbols if s['shndx'] != 0 and s['info'] & 0xf == 2 and s['size'])
def function_at(address):
    candidates = [f for f in functions if f[0] <= address < f[0] + max(f[1], 4)]
    return candidates[-1] if candidates else None

def signed(value):
    return value - (1 << 32) if value & 0x80000000 else value

regs = {}
packet = 0
for line in Path(str(_paths.RESEARCH) + '/card513.s').read_text().splitlines():
    match = re.match(r'^\s*([0-9a-f]+):\s+(\{)?\s*(.*?)\s*$', line)
    if not match:
        continue
    address = int(match.group(1), 16)
    if match.group(2):
        packet = address
    text = match.group(3).split(';')[0].strip()
    add_pc = re.search(r'\b(r\d+) = add\(pc,##(0x[0-9a-f]+)\)', text)
    if add_pc:
        reg = add_pc.group(1)
        regs[reg] = (packet + signed(int(add_pc.group(2), 16))) & 0xffffffff
        continue
    add_reg = re.search(r'\b(r\d+) = add\((r\d+),#(-?0x[0-9a-f]+|-?\d+)\)', text)
    if add_reg and add_reg.group(2) in regs:
        reg = add_reg.group(1)
        regs[reg] = (regs[add_reg.group(2)] + int(add_reg.group(3), 0)) & 0xffffffff
        continue
    absolute = re.search(r'\b(r\d+) = ##(0x[0-9a-f]+)', text)
    if absolute:
        regs[absolute.group(1)] = int(absolute.group(2), 16)
        continue
    memory = re.search(r'(r\d+)?\s*=?\s*mem([wdbh])\((r\d+)\+#+(-?0x[0-9a-f]+|-?\d+)\)(?:\s*=\s*(r\d+))?', text)
    if not memory or memory.group(3) not in regs:
        continue
    target = (regs[memory.group(3)] + int(memory.group(4), 0)) & 0xffffffff
    if 0x5f000 <= target < 0x5f300:
        function = function_at(address)
        print(f'{address:06x} target={target:06x} {text}  function={function}')
    if memory.group(1):
        regs.pop(memory.group(1), None)
