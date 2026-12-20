"""在專案根目錄執行 python3.12 out/9560/simulate.py [--dlf 路徑]。只做離線運算。"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import argparse
import csv
import json
import math
import struct
import subprocess
import sys
from pathlib import Path

OUT = _paths.OUT / '9560'
ROOT = _paths.REPO
sys.path.insert(0, str(ROOT / "tools"))
import res_subband as rf

BASE = Path(json.loads((ROOT / "docs/sr-resource-b28ulca/solver_summary.json").read_text())["base"])
# 0542 的 LTE 低頻 TX。頻率為標稱範圍，上限採 0543 的 28A 子頻段。
UL = {5:(824,849), 8:(880,915), 18:(815,830), 19:(830,845), 20:(832,862), 26:(814,849), 28:(703,733)}
PA, SW, LNA = (4,67,0), (1,51,0), (13,69,0)
# 太陽誘電 FSDCSR8N773MK3NC，圖 4-1，從 726 到 749 MHz 每 MHz 讀一點，非手機零件實測。
CURVE = [1.1,1.1,1.2,1.3,1.5,1.6,1.6,1.7,2.1,2.5,3.4,5.0,7.1,10.6,15.8,23.6,
         32.9,42.1,51.1,57.9,61.4,67.5,70.8,72.8]

def get_sib2(path):
    from pycrate_asn1dir import RRCLTE
    rrc = RRCLTE.EUTRA_RRC_Definitions.BCCH_DL_SCH_Message
    data = path.read_bytes()
    pos, found = 0, []
    while pos < len(data):
        length, code = struct.unpack_from("<HH", data, pos)
        assert 12 <= length <= len(data)-pos
        b = data[pos+12:pos+length]
        pos += length
        if code != 0xb0c0 or b[0] != 30 or b[6:12] != struct.pack("<HI",342,9560) or b[14:16] != b'\x03\x04':
            continue
        assert len(b)-24 == struct.unpack_from("<H",b,19)[0]
        rrc.from_uper(b[24:])
        msg = rrc.get_val()
        rrc.from_uper(rrc.to_uper())
        assert rrc.get_val() == msg
        sibs = msg["message"][1][1]["criticalExtensions"][1]["sib-TypeAndInfo"]
        for key, sib in sibs:
            if key != "sib2":
                continue
            radio = sib["radioResourceConfigCommon"]
            prach = radio["prach-Config"]["prach-ConfigInfo"]
            found.append((sib["freqInfo"]["ul-CarrierFreq"], sib["freqInfo"]["ul-Bandwidth"],
                          prach["prach-FreqOffset"], prach["prach-ConfigIndex"],radio["pucch-ConfigCommon"]["nRB-CQI"]))
    assert found and len(set(found)) == 1
    print("PCI 342 SIB2",len(found),found[0])
    return found[0]

def states(c,p):
    return {k:v[0] for k,v,_ in c.chain(p)[1] if v}

def routing(base):
    b, d = rf.read_card(base), rf.read_card(base.with_name("rf_config_0543_0_0.mbn"))
    bc, dc = rf.card_cmn(b), rf.card_cmn(d)
    orig = rf.Cmn(bc)
    bands = {}
    for p in orig.paths:
        if orig.record42(p)[0] != 1 or not any(t == rf.LTE for t,_,_ in orig.bands(p)):
            continue
        st = states(orig,p)
        if PA in st:
            for t,num,_ in orig.bands(p):
                if t == rf.LTE:
                    bands[num+1] = (p,st[PA])
    assert set(bands) == set(UL)
    for band in sorted(bands, key=lambda k:max(0,UL[k][0]-738,738-UL[k][1])):
        p,pa = bands[band]
        lo,hi = UL[band]
        print(f"B{band} {lo}-{hi} MHz  TX {p} PA {pa:02X}  gap to centre {max(0,lo-738,738-hi)} MHz")
    cm,split,tw,rep = rf.add_cmn_sub_bands(bc,dc)
    assert tw == {73:218,74:219,77:220,79:221}
    res,_ = rf.add_res_twins(b["raw"],d["raw"],set(split),tw,rf.Cmn(dc).twins(),all(t["same_chain"] for t in rep))
    rf.check(bc,cm,b["raw"],res,dc,tw,set(split))
    res_file = OUT / "0542-simulation-res.dat"
    res_file.write_bytes(rf.build_dat(res,b["dat"][1]))
    assert rf.read_dat(res_file.read_bytes()) == res
    subprocess.run([sys.executable,ROOT/"tools/res_audit.py",res_file,"--stock",base],check=True)
    tag = next(i["data"][1] for i in b["items"] if i.get("path","").endswith("_cmn.dat"))
    ref,_ = rf.adapt(cm,tw,True,False)
    baseline = rf.Cmn(ref)
    assert baseline.chain(219)[0] == orig.chain(74)[0]
    assert baseline.e44[baseline.index[219]][2] == orig.e44[orig.index[74]][2]
    matrix = []
    for rx in (73,69,218):
        for tx in (77,71,53,66,220):
            trial = rf.Cmn(cm)
            for dest,src in [(218,rx),(220,tx)]:
                assert list(states(trial,dest)) == list(states(trial,src))
                rf.setv(trial.e44[trial.index[dest]],trial.e44[trial.index[src]][2])
            raw = trial.serialize()
            rf.check(bc,raw,b["raw"],res,dc,tw,set(split))
            raw,_ = rf.adapt(raw,tw,True,False)
            dat = rf.build_dat(raw,tag)
            assert rf.read_dat(dat) == raw
            c = rf.Cmn(raw)
            assert c.twins() == baseline.twins() and c.paths == baseline.paths
            changed = [p for p in c.paths if c.e44[c.index[p]][2] != baseline.e44[baseline.index[p]][2]]
            assert set(changed) <= {218,220}
            s,r = states(c,220),states(c,218)
            pair = (r[SW],s[PA])
            matched = pair in [(6,10),(2,8),(1,9)]
            count = sum(lo>=a*1000 and lo+180<=z*1000 for lo in range(729000,747000,180)
                        for a,z in [{77:(703,733),71:(832,862),53:(814,849),66:(880,915),220:(718,748)}[tx]])
            matrix.append([rx,tx,f"{r[SW]:02X}",f"{r[LNA]:02X}",f"{s[PA]:02X}",matched,count,changed])
            if (rx,tx) == (69,77):
                # 僅供比較。沒有證據顯示開關 02 能接通 PA 0A。
                assert c.e44[c.index[218]][2] == orig.e44[orig.index[69]][2]
                (OUT/"0542-b20rx-28atx-unverified-cmn.dat").write_bytes(dat)
            if (rx,tx) == (73,77):
                assert changed == [218,220] and sum(x!=y for x,y in zip(raw,ref,strict=True)) == 3
                assert all(c.e44[c.index[p]][2]==orig.e44[orig.index[q]][2] for p,q in [(218,73),(219,74),(220,77)])
                (OUT/"0542-28a-simulation-cmn.dat").write_bytes(dat)
                print("28A cmn",rf.sha(dat),"RES",rf.sha(res_file.read_bytes()))
    with (OUT/"paths.csv").open("w") as f:
        w=csv.writer(f)
        w.writerow(["RX0 source","TX source","SW","LNA","PA","known pair","nominal full TX RB before switch","changed paths"])
        w.writerows(matrix)
    print("CMN/RES checks",len(matrix),"known pairs",sum(row[5] for row in matrix))

def loss(freq):
    x=freq-726
    i=math.floor(x)
    assert 0<=i<len(CURVE)-1
    return CURVE[i]+(CURVE[i+1]-CURVE[i])*(x-i)

def spectrum(sib):
    ul,bw,offset,idx,cqi=sib
    assert (ul,bw,offset,idx,cqi)==(27560,"n100",5,3,4)
    edge=703000+100*(ul-27210)-9000
    starts=[edge+i*180 for i in range(100)]
    print("PRACH kHz",starts[offset],starts[offset+6])
    with (OUT/"rb.csv").open("w") as f:
        w=csv.writer(f)
        w.writerow(["RB","start kHz","end kHz","PRACH","28A nominal","proxy dB at centre"])
        for i,lo in enumerate(starts):
            w.writerow([i,lo,lo+180,offset<=i<offset+6,lo+180<=733000,round(loss((lo+90)/1000),2)])
    for shift in (-2,0,2):
        # 正值代表參考通帶往高頻平移，並非可設定參數。
        values=[loss((lo+90)/1000-shift) for lo in starts]
        print("shift MHz",shift,"PRACH dB",round(values[offset],1),round(values[offset+5],1),
              "outer RB pair dB",round(values[0],1),round(values[-1],1))
        if shift==0:
            for i in (0,1,2,3,4):
                print("PUCCH example",i,99-i,round(values[i],1),round(values[99-i],1))
    # 僅將參考振幅響應套到等功率頻點，不含相位、天線、路損或接收機判決。
    def power_loss(freqs):
        losses = [loss(f) for f in freqs]
        return (-10*math.log10(sum(10**(-v/10) for v in losses)/len(losses)),min(losses),max(losses))
    def tones(i,n):
        return [(starts[i]+7.5+15*k)/1000 for k in range(12*n)]
    with (OUT/"windows.csv").open("w") as f:
        w=csv.writer(f)
        w.writerow(["channel","first RB","last RB","mean power loss dB","min loss dB","max loss dB"])
        for i in range(95):
            centre=(starts[i]+540)/1000
            values=power_loss(centre+k*0.00125 for k in range(-419,420))
            w.writerow(["PRACH",i,i+5,*[round(v,2) for v in values]])
            if i==offset:
                print("PRACH approximate mean/min/max dB",*[round(v,2) for v in values])
        for n in (3,6,12,15,20,25,50,100):
            for i in range(101-n):
                values=power_loss(tones(i,n))
                w.writerow(["PUSCH",i,i+n-1,*[round(v,2) for v in values]])
                if n==6 and i in (11,47,89):
                    print("6 RB",i,i+5,"mean/min/max dB",*[round(v,2) for v in values])
        for i in range(50):
            values=power_loss(tones(i,1)+tones(99-i,1))
            w.writerow(["PUCCH pair",i,99-i,*[round(v,2) for v in values]])
            if i==3:
                print("Example pair 3/96 equal slot average power loss dB",round(values[0],2))
    for bound in (733000,735000,738000,741000,747000):
        valid=[lo+180<=bound for lo in starts]
        def fits(width):
            return [i for i in range(101-width) if all(valid[i:i+width])]
        print("edge kHz",bound,"full RB",sum(valid),"PRACH offsets",len(fits(6)),
              "both slots",sum(valid[i] and valid[-1-i] for i in range(50)),
              "contiguous windows (width, all, low 5 + high 5 excluded, also PRACH excluded)",
              [(n,len(fits(n)),sum(5<=i<=95-n for i in fits(n)),
                sum(5<=i<=95-n and (i+n<=offset or i>=offset+6) for i in fits(n))) for n in (3,6,12,15,20,25)])
    assert starts[5]==729900 and starts[11]==730980 and starts[22]==732960

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=BASE)
    parser.add_argument("--dlf",type=Path)
    args=parser.parse_args()
    spectrum(get_sib2(args.dlf) if args.dlf else (27560,"n100",5,3,4))
    routing(args.base)
