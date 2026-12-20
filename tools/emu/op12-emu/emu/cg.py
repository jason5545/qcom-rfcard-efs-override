"""Call graph over a disassembly slice: python3 cg.py <file.s> <addr> [depth] -> the function containing addr and its callers, upwards."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import re, sys, bisect, pickle, os
def load(path):
    cache = path + '.cg'
    if os.path.exists(cache) and os.path.getmtime(cache) > os.path.getmtime(path): return pickle.load(open(cache, 'rb'))
    starts = []; calls = []            # (site, target, kind)
    pend = None
    for l in open(path):
        m = re.match(r'([0-9a-f]{8}):\t(?:[0-9a-f]{2} ?){4}\t[0-9a-f]{8}\s+(.*)', l)
        if not m: continue
        a = int(m.group(1), 16); t = m.group(2)
        if 'allocframe' in t:
            # the packet may start one or two words earlier; take the '{' line of this packet
            starts.append(pend if pend is not None else a)
        if '{' in t: pend = a
        for k, x in re.findall(r'(call|jump) 0x([0-9a-f]+)', t): calls.append((a, int(x, 16), k))
        if '}' in t: pend = None
    starts = sorted(set(starts)); out = (starts, calls); pickle.dump(out, open(cache, 'wb')); return out
if __name__ == '__main__':
    starts, calls = load(sys.argv[1]); addr = int(sys.argv[2], 16); depth = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    fn = lambda a: starts[bisect.bisect_right(starts, a) - 1]
    seen = set()
    def up(f, d, ind):
        if d < 0 or f in seen: return
        seen.add(f)
        for site, tgt, k in calls:
            if tgt == f or (k == 'call' and f - 8 <= tgt <= f):
                g = fn(site); print('%s%08x <- %s at %08x (in %08x)' % (ind, f, k, site, g)); up(g, d - 1, ind + '  ')
    f = fn(addr); print('function of %08x starts near %08x' % (addr, f)); up(f, depth, '')
