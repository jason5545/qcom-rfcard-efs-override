import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys,re
qdb,asm,a,b=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4])
d={}
for l in open(qdb,encoding='utf-8',errors='replace'):
    p=l.rstrip('\n').split(':',5)
    if p[0].isdigit() and len(p)>5: d[int(p[0])]=(p[1],p[4],p[5][:150])
seen=set()
import itertools
with open(asm,encoding='utf-8',errors='replace') as f:
    for i,l in enumerate(itertools.islice(f,a-1,b),a):
        for t in re.findall(r'##-0x[0-9a-f]{6,8}\b|##0xf[0-9a-f]{7}\b',l):
            v=(1<<32)-int(t[3:],16) if t.startswith('##-') else int(t[2:],16)
            if v in d and v not in seen:
                seen.add(v); print(l[:8],'L'+d[v][0],d[v][1],d[v][2])
