import sys,re,subprocess
qdb,asm=sys.argv[1],sys.argv[2]
d={}
for l in open(qdb,encoding='utf-8',errors='replace'):
    p=l.rstrip('\n').split(':',5)
    if p[0].isdigit() and len(p)>5: d[int(p[0])]=(p[1],p[4],p[5][:95])
for addr in sys.argv[3:]:
    L=int(subprocess.run(['grep','-n','^%s:'%addr,asm],capture_output=True,text=True).stdout.split(':')[0])
    lines=subprocess.run(['sed','-n','%d,%dp'%(L,L+1500),asm],capture_output=True,text=True).stdout.splitlines()
    # stop at first function end heuristics: next 'allocframe' after a 'jump 0xc62a' / dealloc_return
    out=[];ended=False
    for i,l in enumerate(lines):
        if i>3 and ended and 'allocframe' in l: break
        if 'dealloc_return' in l or re.search(r'jump 0xc62a[0-9a-f]{4}\b',l) or 'jumpr r31' in l: ended=True
        elif 'allocframe' not in l and '{' in l and ended and not l.strip().startswith(addr): pass
        out.append(l)
    print('==',addr,'approx lines',len(out),'end',out[-1][:9])
    seen=[]
    for l in out:
        for t in re.findall(r'##-0x6[0-9a-f]{6}\b|##0xf9[0-9a-f]{6}\b',l):
            v=(1<<32)-int(t[3:],16) if t.startswith('##-') else int(t[2:],16)
            if v in d and v not in seen: seen.append(v); print('  ',l[:9],d[v])
