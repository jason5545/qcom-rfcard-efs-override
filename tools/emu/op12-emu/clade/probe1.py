import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys, collections
sys.path.insert(0,str(_paths.RESEARCH) + '/qualcomm-clade2')
import clade
d=open(str(_paths.RESEARCH) + '/modem-full.elf','rb').read()
BASE=0xc4490000; OFF=0x4077000; COMP=0x26a28c0; N=COMP//64
dicts=[list(struct.unpack_from('<2048I',d,OFF+(0xc6ec0000-BASE)+i*0x2000)) for i in range(3)]
NUM=clade.NUM; POS=clade.POS
def dec(acc, valid, nwords):
    out=[]; total=0
    while len(out)<nwords and valid>0:
        op=acc&3
        if op<3:
            n=NUM[op]; idx=(acc>>2)&0x7ff; missing=(acc>>13)&0x7ffff
            dw=clade.reconstruct(dicts[op][idx],missing,POS[op],n); k=13+n
        else:
            acc>>=2; valid-=2; total+=2; dw=acc&0xffffffff; k=32
        acc>>=k; valid-=k; total+=k; out.append(dw)
    return out,total,valid
flags=collections.Counter(); used=collections.Counter(); tails=collections.Counter()
import random
random.seed(1)
for i in random.sample(range(N),20000):
    v=int.from_bytes(d[OFF+i*64:OFF+i*64+64],'little')
    flags[v&1]+=1
    if v&1: tails[(v>>493)]+=1; continue
    out,total,valid=dec(v>>1,494,16)
    used[total//32]+=1
print('flag',flags); print('bits used by 16 words (/32):',sorted(used.items()))
print('literal-line tail values top:',tails.most_common(8), len(tails))
# show a few chunks: bits used, remaining bits raw
for i in (0,1,2,1000,549128,549129):
    v=int.from_bytes(d[OFF+i*64:OFF+i*64+64],'little')
    if v&1: print(i,'literal', hex((v>>1)&0xfff), hex(v>>493)); continue
    out,total,valid=dec(v>>1,494,16)
    print(i,'used',total,'left',valid,'top17 bits %05x'%(v>>495), 'rest', hex((v>>1)>>total & ((1<<max(valid,0))-1))[:80])
