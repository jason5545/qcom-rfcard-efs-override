#!/usr/bin/env python3
"""Find functions of one modem build in the disassembly of another and say how far they agree.

usage: fn_match.py <a.s> <b.s> <lines> <hex address> ...
Each instruction line is normalised: the address column and the raw bytes are dropped, every hexadecimal number of four
or more digits (addresses, large constants, branch targets) becomes X, the <.text+...> annotation is removed. For every
given address of build A the first 14 normalised lines are looked for in build B (streaming, hashed); for a hit the
next <lines> lines of both are compared and the number of equal normalised lines before the first difference and in
total is printed."""
import sys, re, hashlib, collections
a_path, b_path, nlines = sys.argv[1], sys.argv[2], int(sys.argv[3]); addrs = [int(x, 16) for x in sys.argv[4:]]
num = re.compile(r'0x[0-9a-f]{4,}'); ann = re.compile(r' <[^>]*>')
def norm(line):
    p = line.rstrip('\n').split('\t')
    if len(p) < 3 or not p[0].endswith(':'): return None
    t = p[-1] if len(p) == 3 else '\t'.join(p[3:]) if len(p) > 3 else p[-1]
    t = re.sub(r'^[0-9a-f]{8} ', '', t) if False else t
    return num.sub('X', ann.sub('', t)).replace('-X', 'X').strip()
def norm_line(line):
    p = line.rstrip('\n').split('\t')
    if len(p) < 4 or not p[0].endswith(':'): return None, None
    t = num.sub('X', ann.sub('', '\t'.join(p[3:]))).replace('-X', 'X').replace('#X', 'X').strip()
    return p[0][:-1], t
K = 14
want = {}; grab = {}
targets = set('%08x' % a for a in addrs); cur = None
with open(a_path, errors='replace') as f:
    for line in f:
        ad, t = norm_line(line)
        if ad is None: continue
        if ad in targets: cur = ad; grab[cur] = []
        if cur is not None:
            grab[cur].append(t)
            if len(grab[cur]) >= nlines: cur = None
for ad, lines in grab.items(): want[hashlib.md5('\n'.join(lines[:K]).encode()).digest()] = ad
hits = collections.defaultdict(list); win = collections.deque(maxlen=K); wad = collections.deque(maxlen=K)
need = {}
with open(b_path, errors='replace') as f:
    for line in f:
        ad, t = norm_line(line)
        if ad is None: continue
        win.append(t); wad.append(ad)
        for k in list(need):
            need[k][1].append(t)
            if len(need[k][1]) >= nlines: hits[need[k][0]].append((k[1], need[k][1])); del need[k]
        if len(win) == K:
            h = hashlib.md5('\n'.join(win).encode()).digest()
            if h in want: need[(want[h], wad[0])] = (want[h], list(win))
for k, vv in need.items(): hits[vv[0]].append((k[1], vv[1]))
for ad in sorted(grab):
    la = grab[ad]
    if not hits.get(ad): print('%s: first %d instructions not found in the other build' % (ad, K)); continue
    for bad, lb in hits[ad][:3]:
        n = min(len(la), len(lb)); first = next((i for i in range(n) if la[i] != lb[i]), n); same = sum(1 for i in range(n) if la[i] == lb[i])
        print('%s -> %s: %d of %d normalised lines equal, first difference at line %d%s' % (ad, bad, same, n, first, '' if first == n else ' (A: %s | B: %s)' % (la[first][:60], lb[first][:60])))
    if len(hits[ad]) > 3: print('   (%d places match the first %d instructions)' % (len(hits[ad]), K))
