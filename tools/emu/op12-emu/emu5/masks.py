"""The 32-byte mask array of a card table and, per combination, the two masks it names (+0x1c and +0x20), read from
the card file itself (no emulator). usage: masks.py <hwid> <mrdc|nrca> [--all]"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, json
_paths.setup()
import cardsel
def bits(m): return [i for i in range(len(m) * 8) if m[i // 8] >> (i % 8) & 1]
def load(hwid, kind):
    path, t = cardsel.card(hwid); j = t[kind]; d = j['descriptor']; img = open(path, 'rb').read(); off = d['file_offset']; delta = off - d['virtual_address']
    count, combos, groups, nmask, masks, arr16 = struct.unpack_from('<6I', img, off)
    M = [img[masks + delta + i * 32:][:32] for i in range(nmask)]
    rows = []
    for i, c in enumerate(j['combinations']):
        rec = img[combos + delta + i * 40:][:40]; a, b, s = struct.unpack_from('<III', rec, 0x1c)
        rows.append({'i': i, 'name': c['combination_source_order_with_classes'], 'flags': struct.unpack_from('<H', rec, 0x18)[0], 'a': a, 'b': b, 's': s, 'A': bits(M[a]) if a < nmask else None, 'B': bits(M[b]) if b < nmask else None})
    return M, rows, d
if __name__ == '__main__':
    M, rows, d = load(sys.argv[1], sys.argv[2]); print('masks: %d' % len(M))
    for i, m in enumerate(M): print('  mask %d: %s' % (i, bits(m)))
    for r in rows[:None if '--all' in sys.argv else 60]: print('  #%d %s flags %04x  A=%d B=%d s=%d' % (r['i'], r['name'], r['flags'], r['a'], r['b'], r['s']))
