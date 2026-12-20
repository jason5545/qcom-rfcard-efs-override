"""The NR RRC capability context at the addresses the modem itself uses (subscription 0), with card 513's own
combination tables in it, for running the lookup the modem does when the network configures a combination.

Read from the vendor's context initialiser 0xc5e80030: the context C is at 0xc37005f8, its first word points to C + 8
(D below), the containers are static: NR-CA 0xe022b840 (D+0x1330), NR-DC 0xe0233b18 (D+0x1334), MRDC 0xe023be78
(D+0x1338), the per-band NR records 0xe02bee88 (D+0x1340). Each container holds two per-band indexes, [0] for the RF
(card) table and [1] for the table built from cap_band_combo_v2; the list objects their slots point to are attached by
two loops of the same initialiser (0xc5e803f8 to 0xc5e80608), which are run here as they are.
An RF table is the descriptor inside the card image (count, combinations, band groups, two further arrays); the modem
keeps a 0x6c-byte copy of each at 0xc37004b0 (MRDC), 0xc370051c (NR-CA), 0xc3700588 (NR-DC)."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, os, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsp import *; from run import *
import bandinit
S = str(_paths.SCRATCH)
C = 0xc37005f8; D = C + 8
CONT = {'nrca': 0xe022b840, 'nrdc': 0xe0233b18, 'mrdc': 0xe023be78}
CONT_OFF = {'nrca': 0x1330, 'nrdc': 0x1334, 'mrdc': 0x1338}                 # from D
STATIC = {'mrdc': 0xc37004b0, 'nrca': 0xc370051c, 'nrdc': 0xc3700588}
RFPTR = {'nrca': 0x1cb98, 'mrdc': 0x1cb9c, 'nrdc': 0x1cba0}                 # from D
EFSTAB = {'mrdc': 0x198e0, 'nrca': 0x198e4, 'nrdc': 0x198e8}                # from D (C+0x198e8, ...)
LISTS = {'mrdc': D + 0x19a40, 'nrca': D + 0x19a48, 'nrdc': D + 0x19a50}
TYPE = {'mrdc': 2, 'nrca': 3, 'nrdc': 4}
MODE = {'mrdc': 0x7e5, 'nrca': 0x7e0, 'nrdc': 0x820}
INDEX0 = {'mrdc': 0x18678, 'nrca': 0x7e4, 'nrdc': 0x824}
INDEX1 = {'mrdc': 0x1a33c, 'nrca': 0x24a8, 'nrdc': 0x24e8}
BANDPREF = 0xe0305128
CARD = 0x66000000                      # card image: address = CARD + virtual address
STR, SCR, SP, EXP = 0x51000000, 0x52000000, 0x20000000, 0x53000000
A = lambda r, regs: r.alloc(regs[0])
STUBS = {0xc62ecc80: ('ctx', C), 0xc63e25b4: ('lock', 0), 0xc5e7cf10: ('subid', 0), 0xc5e88a84: ('rf init done', 1),
         0xc6237830: ('msg', 0), 0xc6237828: ('msg', 0), 0xc6237058: ('msg', 0), 0xc623727c: ('msg', 0), 0xc626e7e0: ('msg', 0),
         0xc6237274: ('msg', 0), 0xc623afc8: ('msg', 0), 0xc62e4330: ('msg', 0), 0xc62e6120: ('msg', 0), 0xc627d53c: ('msg', 0),
         0xc5a29268: ('msg', 0), 0xc5a297f8: ('msg', 0), 0xc5a29458: ('msg', 0),
         0xc64b6878: ('malloc', A), 0xc64b6bfc: ('malloc', A), 0xc64b67c4: ('malloc', A), 0xc64b6d30: ('free', 0), 0xc64b6c9c: ('free', 0),
         0xc64b6d98: ('free', 0), 0xc64b6ad0: ('realloc', lambda r, regs: r.realloc(regs[0], regs[1])), 0xc6237060: ('fatal', 0), 0xc623b9f4: ('fatal', 0),
         0xc625a970: ('fatal', 0), 0xc625ae88: ('fatal', 0),
         0xa9c1bf98: ('new', A), 0xa9005ee0: ('alloc', A), 0xa9006d44: ('free', 0), 0xa9c1bfa0: ('delete', 0)}
ZERO = 0x54000000                      # an EFS item that is not set reads as zeros
REG = [x[0] for x in json.load(open(str(_paths.SCRATCH / 'emu' / 'nr_rrc_efs_registry.json')))]
EFS_READS = []
def efs_get(r, regs):
    """0xc6355fec, the NR RRC item store: r1 is the item number, r4 where the pointer to its value goes."""
    EFS_READS.append(REG[regs[1]] if regs[1] < len(REG) else regs[1])
    if regs[4]: r.e.write(regs[4], struct.pack('<I', ZERO))
    return 0
STUBS[0xc6355fec] = ('efs item', efs_get)
STUBS.update({0xc5c04774: ('lock', 0), 0xc5c0477c: ('unlock', 0), 0xa9000068: ('lock', 0), 0xa9000034: ('unlock', 0)})
def start(card, tables, verbose=False):
    """tables: {'mrdc': parsed json of the card's EN-DC table, 'nrca': ...} as the public parser writes them."""
    load_qdb(S + '/work/qdb-cn.txt')
    e = Emu(S + '/emu/seg', IMAGE); r = Runner(e, dict(STUBS), verbose=verbose)
    e.write(C, struct.pack('<I', D))
    for k, o in CONT_OFF.items(): e.write(D + o, struct.pack('<I', CONT[k]))
    e.write(D + 0x133c, struct.pack('<4I', 0xe0273e78, 0xe02bee88, 0xe02d0c20, 0xe02d1650))
    image = bytearray(open(card, 'rb').read()); delta = None
    for kind, j in tables.items():
        d = j['descriptor']; off = d['file_offset']; delta = off - d['virtual_address']
        for o in (4, 8, 0x10, 0x14, 0x54, 0x58, 0x64, 0x68):
            v, = struct.unpack_from('<I', image, off + o)
            if v: struct.pack_into('<I', image, off + o, v + CARD)
    e.write(CARD, bytes(image[delta:]))
    for kind, j in tables.items():
        e.write(STATIC[kind], bytes(image[j['descriptor']['file_offset']:][:0x6c])); e.write(D + RFPTR[kind], struct.pack('<I', STATIC[kind]))
    # single-SIM device mode (0xc64ffaf4 reads this byte) and the band preference: every LTE and NR band enabled
    # (0xc63cd558 copies an LTE mask of 0x40 bytes and three NR masks of 0x20 bytes from the block at D+0x1cc08)
    e.write(0xc3908265, b'\x01'); e.write(D + 0x1cc08, struct.pack('<I', BANDPREF)); e.write(BANDPREF + 0x280, b'\xff' * 0xa0)
    bandinit.band_init(r)
    # the two loops of the context initialiser that attach the list objects of every index slot
    for reg, v in ((16, 0), (17, C), (18, 0x1990c), (21, 0)): e.setreg(reg, v)
    r.stubs[0xc5e80608] = ('stop', 0)
    ret, steps = r.call(0xc5e803f8, [], sp=SP, max_steps=200000); del r.stubs[0xc5e80608]
    return e, r, steps
def rf_table(e, kind): return struct.unpack('<I', e.mem(D + RFPTR[kind], 4))[0]
def expand(e, r, kind, index, out=EXP):
    """The RF accessor 0xc4998a9c: combination `index` of an RF table as the 0x178-byte record the RRC code works on."""
    ret, steps = r.call(0xc4998a9c, [out, rf_table(e, kind), index], sp=SP)
    return e.mem(out, 0x178)
def card513():
    card = S + '/modem-cn/image/modem_pr/so/513_0_0.mbn'
    return card, {'mrdc': json.load(open(str(_paths.RESEARCH) + '/card513-parsed/513_0_0_rf_endc.json')), 'nrca': json.load(open(str(_paths.RESEARCH) + '/card513-parsed/513_0_0_rf_nrca.json'))}
