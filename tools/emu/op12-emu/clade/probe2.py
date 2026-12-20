import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct, sys, collections, subprocess, os
sys.path.insert(0,str(_paths.RESEARCH) + '/qualcomm-clade2')
import clade
d=open(str(_paths.RESEARCH) + '/modem-full.elf','rb').read()
BASE=0xc4490000; OFF=0x4077000; COMP=0x26a28c0; N=COMP//64
dicts=[list(struct.unpack_from('<2048I',d,OFF+(0xc6ec0000-BASE)+i*0x2000)) for i in range(3)]
NUM=clade.NUM; POS=clade.POS
def dec(acc, valid, nwords):
    out=[]; total=0
    while len(out)<nwords and valid>=13:
        op=acc&3
        if op<3:
            n=NUM[op]; idx=(acc>>2)&0x7ff; missing=(acc>>13)&0x7ffff
            if valid<13+n: break
            dw=clade.reconstruct(dicts[op][idx],missing,POS[op],n); k=13+n
        else:
            if valid<34: break
            acc>>=2; valid-=2; total+=2; dw=acc&0xffffffff; k=32
        acc>>=k; valid-=k; total+=k; out.append(dw)
    return out,total,valid,acc
def dis(words, addr):
    open('t.bin','wb').write(struct.pack('<%dI'%len(words),*words))
    L='/opt/homebrew/opt/llvm/bin/'
    subprocess.run([L+'llvm-objcopy','-I','binary','-O','elf32-hexagon','--rename-section','.data=.text,code','t.bin','t.elf'],check=True)
    r=subprocess.run([L+'llvm-objdump','-d','--mcpu=hexagonv73','--adjust-vma=0x%x'%addr,'t.elf'],capture_output=True,text=True).stdout
    return '\n'.join(l for l in r.splitlines() if ':' in l and '\t' in l)
for i in [int(a,0) for a in sys.argv[1:]]:
    v=int.from_bytes(d[OFF+i*64:OFF+i*64+64],'little')
    if v&1: print(i,'literal'); continue
    hi,total,valid,acc=dec(v>>1,494,16)
    pad=(-total)&7; acc>>=pad; valid-=pad
    lo,t2,v2,acc2=dec(acc,valid,16)
    print('chunk',i,'hi bits',total,'lo words',len(lo),'bits',t2,'left',v2,'top17 %05x'%(v>>495))
    print(dis(lo,0xd8000000+(N+i)*64))
