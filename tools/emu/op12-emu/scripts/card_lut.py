import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import struct,sys,re
class Card:
    def __init__(s,path):
        d=s.d=open(path,'rb').read()
        phoff,=struct.unpack_from('<I',d,0x1c); phentsize,phnum=struct.unpack_from('<HH',d,0x2a)
        s.segs=[struct.unpack_from('<8I',d,phoff+i*phentsize) for i in range(phnum)]
        dyn=[x for x in s.segs if x[0]==2][0]; tags={}; o=dyn[1]
        while True:
            t,v=struct.unpack_from('<II',d,o); o+=8
            if t==0: break
            tags[t]=v
        symtab=s.v2o(tags[6]); strtab=s.v2o(tags[5]); nc=struct.unpack_from('<II',d,s.v2o(tags[4]))[1]
        s.sym={}
        for i in range(nc):
            n,val,sz,info,oth,shn=struct.unpack_from('<IIIBBH',d,symtab+i*16)
            e=d.index(b'\0',strtab+n); nm=d[strtab+n:e].decode()
            m=re.match(r'rfc_hwid\d+_[a-z0-9_]+?_ag_(.*)',nm)
            s.sym[m.group(1) if m else nm]=(val,sz)
    def v2o(s,va):
        for t,off,v,p,fs,ms,fl,al in s.segs:
            if t==1 and v<=va<v+fs: return off+va-v
        return None
    def bytes(s,name):
        va,sz=s.sym[name]; o=s.v2o(va); return s.d[o:o+sz]
    def num(s,name):
        b=s.bytes(name); return int.from_bytes(b,'little')
if __name__=='__main__':
    c=Card(sys.argv[1])
    for n in ['lte_sr_rsrc_sub_cap_high','nr5g_sr_rsrc_sub_cap_high','lte_1cc_pll_sel_search_key_entries_sub_cap_high','lte_2cc_pll_sel_search_key_entries_sub_cap_high','lte_3cc_pll_sel_search_key_entries_sub_cap_high','nr5g_1cc_pll_sel_search_key_entries_sub_cap_high','nr5g_2cc_pll_sel_search_key_entries_sub_cap_high','lte_nr5g_2cc_pll_sel_search_key_entries_sub_cap_high','lte_nr5g_3cc_pll_sel_search_key_entries_sub_cap_high']:
        b=c.bytes(n); k=c.num(n+'_num'); print(n,len(b),'num',k,'entry',len(b)/k if k else None)
        es=len(b)//k
        for i in range(min(k,6)): print('   ',b[i*es:(i+1)*es].hex(' '))
    for n in ['sr_rsrc_tbl_sub_cap_high','pll_sel_nr5g_entries_tbl_sub_cap_high','ca_pll_sel_tbls_nr5g_info_sub_cap_high','ca_pll_sel_tbls_info_ca_cap_high','bg_info_tbl_sub_cap_high','nr5g_rsrc_indices_maps_2radio_arr_sub_cap_high','sig_path_info']:
        if n in c.sym: print(n,c.bytes(n).hex(' '))
    print('bg_infos num',c.num('bg_infos_sub_cap_high_num'))
