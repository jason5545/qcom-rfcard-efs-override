"""Shared model: a legacy card with its routes, and each row resolved to underlying devices."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, struct, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from paths import path_map, rr, rd
TABLES = ['lte_1cc','lte_2cc','lte_3cc','lte_4cc','lte_5cc','nr5g_1cc','nr5g_2cc','nr5g_3cc','lte_nr5g_2cc','lte_nr5g_3cc','lte_nr5g_4cc','lte_nr5g_5cc']
class Card:
    def __init__(self, path):
        self.path = Path(path); self.c = rr.LegacyCardRoutes(path); self.hwid = self.c.hwid
        self.pm = path_map(self.c); self.pm.pop('_bss', None)
        self.bg = self.c.band_groups(); self.res = {2: self.c.resources('lte'), 7: self.c.resources('nr5g')}
        self.maps = {}
        for tname, tech in (('lte', 2), ('nr5g', 7)):
            for n in (2, 3):
                try: blob = self.c.blob('%s_rsrc_indices_maps_%dradio_arr_sub_cap_high' % (tname, n))
                except (KeyError, ValueError): continue
                self.maps[(tech, n)] = [struct.unpack_from('<%dH' % n, blob, i) for i in range(0, len(blob), 2 * n)]
        self.tables = {}
        for t in TABLES:
            try: self.tables[t] = self.c.routes(t)
            except KeyError: pass
    def tech(self, b): return rd.tech(self.bg[b])
    def band(self, b): return rd.band(self.bg[b])
    def name(self, b):
        d = self.bg[b]; return ('b' if rd.tech(d) == 2 else 'n') + str(rd.band(d)) + ('U' if rd.has_ul(d) else '')
    def nrad(self, b): return self.bg[b][3] >> 3 & 3
    def row_indices(self, pair):
        b, r = pair; n = self.nrad(b)
        return [r] if n == 1 else list(self.maps[(self.tech(b), n)][r])
    def rows(self, pair): return [self.res[self.tech(pair[0])][i] for i in self.row_indices(pair)]
    def row(self, pair): return self.rows(pair)[0]
    def use(self, pair):
        """What a (band group, resource) component occupies, over all its radios."""
        total = None
        for row in self.rows(pair):
            u = self._use_row(pair[0], row)
            if total is None: total = u
            else:
                for k in ('receivers', 'plls', 'rxdev', 'txdev'): total[k] |= u[k]
                for k in ('rx', 'tx', 'problems', 'h0'): total[k] += u[k]
        return total
    def _use_row(self, b, row):
        tech = self.tech(b); band = self.band(b)
        v = struct.unpack('<8H', row['raw']); h0 = v[0]
        u = {'key': (tech, band), 'receivers': set(), 'plls': set(), 'rxdev': set(), 'txdev': set(), 'rx': [], 'tx': [], 'problems': [], 'h0': [h0]}
        for j in range(4):
            p = v[1 + j]; digit = h0 >> (4 if j > 1 else 0) & 0xF; pll = h0 >> (12 if j > 1 else 8) & 0xF
            if p == 0xFFFF: continue
            u['rx'].append(p)
            if digit == 0xF: u['problems'].append('rx path %d without a receiver' % p); continue
            u['receivers'].add(digit); u['plls'].add(pll)
            dev = 2 * (digit - 3) + j % 2; u['rxdev'].add(dev)
            e = self.pm.get((tech, 'rx', p))
            if e is None: u['problems'].append('rx path %d unknown' % p)
            else:
                if band not in e['bands']: u['problems'].append('rx path %d belongs to band %s' % (p, sorted(e['bands'])))
                if dev not in e['devices']: u['problems'].append('rx path %d is on device %s, row says %d' % (p, sorted(e['devices']), dev))
            if pll != 3 + (digit - 3) // 2: u['problems'].append('pll %d with receiver %d' % (pll, digit))
        for j in range(2):
            p = v[5 + j]
            if p == 0xFFFF: continue
            u['tx'].append(p); e = self.pm.get((tech, 'tx', p))
            if e is None: u['problems'].append('tx path %d unknown' % p)
            else:
                if band not in e['bands']: u['problems'].append('tx path %d belongs to band %s' % (p, sorted(e['bands'])))
                u['txdev'] |= e['devices']
        return u
def clashes(uses):
    """Resources held by two components of different bands. Same-band components may share (contiguous carriers)."""
    out = []
    for i in range(len(uses)):
        for j in range(i):
            a, b = uses[j], uses[i]
            if a['key'] == b['key']: continue
            for field in ('receivers', 'plls', 'rxdev', 'txdev'):
                if a[field] & b[field]: out.append((field, j, i, sorted(a[field] & b[field])))
            if set(a['rx'] + a['tx']) & set(b['rx'] + b['tx']): out.append(('paths', j, i, sorted(set(a['rx'] + a['tx']) & set(b['rx'] + b['tx']))))
    return out
