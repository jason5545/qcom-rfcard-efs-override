"""A stock card with rows added to its EN-DC (or NR-CA) combination table, for the emulator only (sixth round).

The question: what does the modem need in order to accept and to advertise a combination the card does not have?
The earlier rounds changed the two EFS files and the card stayed as it is. Here the card's table is what changes: the
combination array (40-byte records) and, when a band group is missing, the band-group array (12-byte records) are
copied to the end of the card file with the new records appended, and the table descriptor is pointed at the copies
(count at +0 and +0x4c, combinations at +4, band groups at +8, their count at +0x5c and +0x60).
The result is the table as the modem would see it after loading such a card. It is NOT a loadable card: the ELF
segments are not extended and nothing is hashed or signed. It is written to the scratchpad only.

hwid strings: '513' (stock), '513+a', '513+b', ... (variants below). install() makes cardsel.card()/describe() know them.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import copy, hashlib, json, os, struct
import cardsel
OUT = cardsel.S + '/graft'
B7A_NOUL = bytes.fromhex('1d 08 04 00 80 01 20 04 00 00 00 00')      # card 516, EN-DC band group 229 (B7A, no uplink), as it is
# variant -> (kind, new band groups [(label, bytes)], rows [(name, groups, flags, A, B, s)]); 'NEW0' = first new band group
# 513 band groups: 30 = B3A with UL (4 RX, word 2 = 0x40), 51 = B3A no UL, 33 = B7A with UL (0x40), 48 = B7A with UL (0), 12 = n78A with UL
# 513 masks: 24 = {0,1,2,7} (what 34 of the 40 stock rows name at +0x1c), 2 = {} (what 37 of 40 name at +0x20), 23 = {14,17,...}: no bit of the enabled set
VARIANTS = {
    'a': ('mrdc', [('B7A', B7A_NOUL)], [('B3A+B7A+n78A', [30, 'NEW0', 12], 0x33, 24, 2, 1), ('B3A+B7A+n78A', [51, 33, 12], 0x33, 24, 2, 1)]),   # the two rows card 516 has (414, 418), with 513's band groups and masks
    'b': ('mrdc', [], [('B3A+B7A+n78A', [51, 33, 12], 0x33, 24, 2, 1)]),                                                                       # one row, uplink on B7, no new band group
    'c': ('mrdc', [], [('B3A+B7A+n78A', [51, 33, 12], 0x33, 23, 2, 1)]),                                                                       # control: the row names a mask that shares no bit with the enabled set
    'd': ('mrdc', [], [('B3A+B7A+n78A', [51, 33, 12], 0x33, 2, 2, 1)]),
    # NR-CA: n7A + n78A, which 513 does not have, written like its stock row 8 (n3A + n78A: groups [1, 15], flags 0x833, masks 19 / 2); 3 = n7A with UL, 15 = n78A no UL
    'n': ('nrca', [], [('n7A+n78A', [3, 15], 0x833, 19, 2, 1)]),                                                                        # control: the row names the empty mask
}
def build(hwid):
    base, var = hwid.split('+'); kind, groups_new, rows = VARIANTS[var]
    path, tabs = cardsel._card(base); tabs = copy.deepcopy(tabs); j = tabs[kind]; d = j['descriptor']
    img = bytearray(open(path, 'rb').read()); off = d['file_offset']; delta = off - d['virtual_address']
    count, combos, groups = struct.unpack_from('<3I', img, off); ngroups, = struct.unpack_from('<I', img, off + 0x5c)
    assert count == len(j['combinations']) and struct.unpack_from('<I', img, off + 0x4c)[0] == count and (not groups_new or ngroups == len(j['band_groups']))
    img += b'\0' * (((len(img) + 0x1ffff) & ~0xffff) - len(img))
    new_idx = {}
    if groups_new:
        va = len(img) - delta; img += img[groups + delta:groups + delta + ngroups * 12]
        for i, (label, raw) in enumerate(groups_new):
            new_idx['NEW%d' % i] = ngroups + i; img += raw
            g = dict(j['band_groups'][0]); g.update(group_index=ngroups + i, band_class_label=label, raw_hex=raw.hex(' '), ul_present=False); j['band_groups'].append(g)
        struct.pack_into('<I', img, off + 8, va); struct.pack_into('<II', img, off + 0x5c, ngroups + len(groups_new), ngroups + len(groups_new))
    va = len(img) - delta; img += img[combos + delta:combos + delta + count * 40]
    for i, (name, gi, flags, a, b, s) in enumerate(rows):
        gi = [new_idx.get(x, x) for x in gi]; rec = struct.pack('<12H', *(gi + [0xffff] + [0] * (11 - len(gi)))) + struct.pack('<HHIII', flags, len(gi), a, b, s); assert len(rec) == 40
        img += rec; c = dict(j['combinations'][0]); c.update(combo_index=count + i, combination_source_order_with_classes=name, group_indices=gi, raw_hex=rec.hex(' '), grafted=True); j['combinations'].append(c)
    n = count + len(rows); struct.pack_into('<I', img, off, n); struct.pack_into('<I', img, off + 4, va); struct.pack_into('<I', img, off + 0x4c, n); d['combo_count'] = n
    os.makedirs(OUT, exist_ok=True); p = '%s/%s.bin' % (OUT, hwid.replace('+', '_')); open(p, 'wb').write(img)
    return p, tabs
def install():
    if hasattr(cardsel, '_card'): return
    cardsel._card = cardsel.card; cardsel._describe = cardsel.describe
    def card(hwid, fw=cardsel.FW): return build(hwid) if '+' in hwid else cardsel._card(hwid, fw)
    def describe(hwid, fw=cardsel.FW):
        if '+' not in hwid: return cardsel._describe(hwid, fw)
        p, t = build(hwid); kind, g, rows = VARIANTS[hwid.split('+')[1]]
        return '%s with %d row(s) and %d band group(s) added to its %s table by gcard.py (variant %s: %s); image sha256 %s, EN-DC %d, NR-CA %d' % (cardsel._describe(hwid.split('+')[0], fw), len(rows), len(g), kind, hwid.split('+')[1], [(r[0], r[1], 'flags %x A=%d B=%d s=%d' % r[2:]) for r in rows], hashlib.sha256(open(p, 'rb').read()).hexdigest()[:16], len(t['mrdc']['combinations']), len(t['nrca']['combinations']))
    cardsel.card = card; cardsel.describe = describe
