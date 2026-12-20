"""Where the scripts in tools/emu find their inputs and write their outputs.

Only the scripts are in git. Firmware, decoded images, extracted card files and
run outputs stay under out/, which is ignored. Set the variables below when the
data lives elsewhere.

OP12_SCRATCH   working tree of the emulator runs, default out/op12-scratch:
               emu/seg/ (modem segments at their virtual addresses),
               emu/nr_rrc_efs_registry.json, clade/, work/qdb-cn.txt (QShrink
               strings), fw/<version>/ (unpacked firmware), modem-cn/, efs/,
               out2/ (emulator outputs), graft/
OP12_RESEARCH  images and public clones, default out/op12-research:
               modem-cn.img, modem-full.elf, card513-parsed/, card513.s,
               qualcomm-clade2/ (AlecDusheck/qualcomm-clade2),
               arb/ (Bartixxx32/OnePlus-antirollchecker)
OP13_RES       OnePlus 13 working folder read by 9560-gsm-tx and
               second-instance-test, default ~/Documents/OnePlus13-RES-解析-20261214
"""
import os
import sys
from pathlib import Path

EMU = Path(__file__).resolve().parent
REPO = EMU.parents[1]
TOOLS = REPO / 'tools'
OUT = REPO / 'out'
SCRATCH = Path(os.environ.get('OP12_SCRATCH', OUT / 'op12-scratch'))
RESEARCH = Path(os.environ.get('OP12_RESEARCH', OUT / 'op12-research'))
OP13_RES = Path(os.environ.get('OP13_RES', Path.home() / 'Documents' / 'OnePlus13-RES-解析-20261214'))
CACHE = Path.home() / '.cache' / 'rfcard-studio'

# The emulator scripts were written in one flat folder and import each other by
# name; they are kept in rounds here (emu, emu5, emu6), so all rounds go on the path.
OP12_DIRS = [EMU / 'op12-emu' / d for d in ('emu', 'emu5', 'emu6', 'analysis')]


def setup():
    """Put tools/ and the emulator folders on sys.path, after what is already there."""
    for d in (TOOLS, *OP12_DIRS):
        if str(d) not in sys.path:
            sys.path.append(str(d))
