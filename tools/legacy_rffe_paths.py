#!/usr/bin/env python3
"""Map a legacy (ELF) OnePlus 12 RF card's signal paths to its RFFE physical device records.

What the card data contains (docs/findings.md, thirteenth round):
  * get_phy_device_cfg()   -> 0x40-byte header, then 64-byte RFFE records until a 0xffffffff sentinel.
                              A record with maker = product = 0 (w7, w8) and w4 = 0x200 is a placeholder slot.
  * get_logical_device_cfg() -> header, then 20-byte entries (kind, device, port, index, extra)
                              until kind 0xff. `index` is the 1-based physical record number.
  * get_sig_path_table_cfg() -> header (count u16, entries pointer), then entries
                              (path u16, 0 u16, 68-byte struct pointer).
                              The 68-byte struct has ptr1 at +52, counts at +56/+60 and ptr2 at +64.
                              The chain lives at ptr2 + 0x58: `count - 2` records of 44 bytes each,
                              the first word fields being (kind, device, port, x).
  * A chain element (kind, device, port) is looked up in the logical table; its index selects a
    physical record. Plain kind-7 / device-0x30 elements are the transceiver and have no record.

Only the card layouts already decoded are listed in GEOMETRY (513/540/541/542). All addresses are the
card's own link-time virtual addresses; this script converts them with the file's program headers.
"""
import argparse
import struct
from pathlib import Path

CARD_DIR = Path('out/op12-scratch/fw/cn-17.0.0.100/files/image/modem_pr/so')
SCAN = Path('out/op12-readonly-20261226.Zw12BA/rffe_scan.dat')
GEOMETRY = {
    '513': {'path_table': 0x2d260, 'phy': 0x1ea00, 'logical': 0x1efc0},
    '540': {'path_table': 0x44164, 'phy': 0x299c8, 'logical': 0x2a1c8},
    '541': {'path_table': 0x44164, 'phy': 0x298d8, 'logical': 0x2a158},
    '542': {'path_table': 0x44230, 'phy': 0x299a0, 'logical': 0x2a220},
}


def read_scan(path=SCAN):
    blob = Path(path).read_bytes()
    words, card, count = struct.unpack_from('<III', blob, 8)
    out = []
    for i in range(count):
        w = struct.unpack_from('<11I', blob, 28 + i * words * 4)
        if w[4] == 0:
            continue
        out.append({'type': w[0], 'bus': w[3], 'maker': w[4], 'product': w[5], 'rev': w[6],
                    'dusid': w[7], 'ausid': w[9]})
    return out


class Card:
    def __init__(self, hwid, name=None):
        self.hwid = str(hwid)
        self.name = name or f'{self.hwid}_0_0.mbn'
        self.d = (CARD_DIR / self.name).read_bytes()
        phoff = struct.unpack_from('<I', self.d, 0x1c)[0]
        pe, pn = struct.unpack_from('<HH', self.d, 0x2a)
        self.segs = [struct.unpack_from('<8I', self.d, phoff + i * pe) for i in range(pn)]
        g = GEOMETRY[self.hwid]
        self.phy = self._read_phys(g['phy'], g['logical'])
        self.e12 = self._read_logical(g['logical'])
        self.l12 = {(k, dev, port): (idx, extra) for k, dev, port, idx, extra in self.e12}
        self.paths = self._read_paths(g['path_table'])

    def _rd(self, va, n):
        for kind, off, start, _, fsz, *_ in self.segs:
            if kind == 1 and start <= va < start + fsz:
                o = off + va - start
                return self.d[o:o + n]
        raise ValueError(f'VA {va:#x} not in a LOAD segment')

    def _read_phys(self, va, next_va):
        start = va + 0x40
        count = (next_va - start) // 64
        return [struct.unpack('<16I', self._rd(start + k * 64, 64)) for k in range(count)]

    def _read_logical(self, va):
        ents, i = [], 0
        while True:
            v = struct.unpack_from('<5I', self._rd(va + 40 + i * 20, 20))
            if v[0] >= 0x20 or v[1] >= 0x4000 or v[2] >= 0x200 or v[3] >= 0x1000 or v[4] >= 0x100:
                break
            ents.append(v)
            i += 1
        return ents

    def _read_paths(self, va):
        hw = struct.unpack_from('<4I', self._rd(va, 16))
        count, entries = hw[0] & 0xffff, hw[1]
        out = {}
        for i in range(count):
            p, _, ptr = struct.unpack_from('<HHI', self._rd(entries + i * 8, 8))
            out[p] = ptr
        return out

    def struct(self, path):
        return struct.unpack('<17I', self._rd(self.paths[path], 68))

    def chain(self, path):
        st = self.struct(path)
        p2, n = st[16], max(0, st[14] - 2)
        out = []
        for j in range(n):
            kind, dev, port, x = struct.unpack_from('<4I', self._rd(p2 + 0x58 + j * 44, 16))
            hit = self.l12.get((kind, dev, port))
            if hit:
                idx, extra = hit
                w = self.phy[idx - 1] if 1 <= idx <= len(self.phy) else None
                out.append((kind, dev, port, x, idx, w))
            else:
                out.append((kind, dev, port, x, None, None))
        return st, out


def phys_dict(w):
    return {'type': w[0], 'idx': w[1], 'w2': w[2], 'w3': w[3], 'w4': w[4], 'bus': w[5],
            'maker': w[7], 'product': w[8], 'rev': w[9], 'dusid': w[10], 'ausid': w[12]}


def keyset(d):
    return (d['type'], d['bus'], d['maker'], d['product'], d['rev'], d['dusid'], d['ausid'])


def describe_chain(card, path, scan_keys):
    st, els = card.chain(path)
    parts = []
    for kind, dev, port, x, idx, w in els:
        if w is None:
            parts.append(f'{kind}/{dev:#x}/{port}:kind7')
            continue
        d = phys_dict(w)
        if d['maker'] == 0:
            status = 'PLACEHOLDER'
        elif keyset(d) in scan_keys:
            status = 'OK'
        else:
            status = 'MISS'
        parts.append(f'{kind}/{dev:#x}/{port}->i{idx} {d["maker"]:#x}:{d["product"]:#x}'
                     f'@b{d["bus"]:#x}/r{d["rev"]:#x} {status}')
    return st[14], parts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('hwid', choices=sorted(GEOMETRY))
    ap.add_argument('paths', nargs='*', type=int, help='signal paths to print; omit for a summary')
    ap.add_argument('--scan', type=Path, default=SCAN)
    args = ap.parse_args()
    card = Card(args.hwid)
    scan = read_scan(args.scan)
    scan_keys = {keyset(x) for x in scan}
    real = [phys_dict(w) for w in card.phy if w[7] or w[8]]
    placeholders = sum(1 for w in card.phy if w[0] != 0xffffffff and not (w[7] or w[8]))
    if not args.paths:
        exact = sum(1 for d in real if keyset(d) in scan_keys)
        strict_no_usid = {(d['type'], d['bus'], d['maker'], d['product'], d['rev']) for d in scan}
        no_usid = sum(1 for d in real if (d['type'], d['bus'], d['maker'], d['product'], d['rev']) in strict_no_usid)
        print(f'card {args.hwid}: records={len(card.phy)} real={len(real)} placeholders={placeholders} '
              f'logical={len(card.e12)} paths={len(card.paths)}')
        print(f'  phone scan {args.scan}: {len(scan)} devices; exact record matches {exact}/{len(real)}, '
              f'ignoring USID fields {no_usid}/{len(real)}')
        print('  phone scan not on card:', [f"{d['maker']:#x}:{d['product']:#x}@b{d['bus']:#x}/r{d['rev']:#x}"
                                            for d in scan if keyset(d) not in {keyset(x) for x in real}])
        print('  card devices not on phone:', [f"{d['maker']:#x}:{d['product']:#x}@b{d['bus']:#x}/r{d['rev']:#x}"
                                               for d in real if keyset(d) not in scan_keys])
        return
    for path in args.paths:
        if path not in card.paths:
            print(f'path {path}: not in card')
            continue
        c, parts = describe_chain(card, path, scan_keys)
        print(f'path {path} (count {c}): ' + ' | '.join(parts))


if __name__ == '__main__':
    main()
