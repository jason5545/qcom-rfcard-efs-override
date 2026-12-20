import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(_paths.REPO) + '/tools')
from legacy_lte_ca import LegacyCard

card = LegacyCard(str(_paths.SCRATCH) + '/modem-cn/image/modem_pr/so/513_0_0.mbn')
tags = card._dynamic_tags()
start = card.va_to_offset(tags[7], tags[8])
rela = card.blob[start:start + tags[8]]
got = {}
for pos in range(0, len(rela), 12):
    offset, info, addend = struct.unpack_from('<IIi', rela, pos)
    kind, symbol_index = info & 0xff, info >> 8
    if kind == 33 and symbol_index < len(card.symbols):
        symbol = card.symbols[symbol_index]
        got[offset] = (symbol['value'], symbol['name'])

INTERNAL = 0x5f2e0
EXTERNAL = 0x3894c
functions = sorted((s['value'], s['size'], s['name']) for s in card.symbols if s['shndx'] != 0 and s['info'] & 0xf == 2 and s['size'])
starts = {f[0] for f in functions}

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
    if address in starts:
        regs = {}
    if match.group(2):
        packet = address
    text = match.group(3).split(';')[0].strip()
    add_pc = re.search(r'\b(r\d+) = add\(pc,##(0x[0-9a-f]+)\)', text)
    if add_pc:
        regs[add_pc.group(1)] = (packet + signed(int(add_pc.group(2), 16))) & 0xffffffff
        continue
    add_reg = re.search(r'\b(r\d+) = add\((r\d+),#(-?0x[0-9a-f]+|-?\d+)\)', text)
    if add_reg and add_reg.group(2) in regs:
        regs[add_reg.group(1)] = (regs[add_reg.group(2)] + int(add_reg.group(3), 0)) & 0xffffffff
        continue
    absolute = re.search(r'\b(r\d+) = ##(0x[0-9a-f]+)', text)
    if absolute:
        regs[absolute.group(1)] = int(absolute.group(2), 16)
        continue
    store = re.search(r'\bmem([wdbh])\((r\d+)\+#+(-?0x[0-9a-f]+|-?\d+)\)\s*=', text)
    if store and store.group(2) in regs:
        target = (regs[store.group(2)] + int(store.group(3), 0)) & 0xffffffff
        if target in (INTERNAL, EXTERNAL) or target in got:
            print(f'{address:06x} STORE target={target:06x} {text} function={function_at(address)}')
        continue
    load = re.search(r'\b(r\d+)\s*=\s*mem([wdbh])\((r\d+)\+#+(-?0x[0-9a-f]+|-?\d+)\)', text)
    if load and load.group(3) in regs:
        target = (regs[load.group(3)] + int(load.group(4), 0)) & 0xffffffff
        destination = load.group(1)
        if target in got:
            regs[destination] = got[target][0]
            if got[target][0] in (INTERNAL, EXTERNAL):
                print(f'{address:06x} LOAD {destination}={got[target][0]:06x} via {target:06x} function={function_at(address)}')
        else:
            regs.pop(destination, None)
        continue
    if re.search(r'\b(call|jump)\b', text):
        used = [(reg, value) for reg, value in regs.items() if value in (INTERNAL, EXTERNAL)]
        if used:
            print(f'{address:06x} CALL {text} args={used} function={function_at(address)}')
