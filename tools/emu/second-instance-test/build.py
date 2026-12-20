#!/usr/bin/env python3
"""新增一條「借別條路徑校正」的接收路徑，離線組檔與檢查。不碰手機。

  python3.12 out/second-instance-test/build.py

要驗證的事：cmn 1.42 的 u16[2] 是校正參考路徑（數據機紀錄裡叫 cal_ref_sig_path / ref sigpath）。
原廠 0542 有 42 條路徑的 u16[2] 指向別條，它們在 RFNV 校正樹裡沒有自己的接收校正，數據機照樣在用（12/17 的紀錄：
LTE B3 調到 151，訊息寫 ref sigpath:36 req sigpath151）。這裡自己加一條看數據機認不認：

  路徑 222 = 218（9560 主天線接收，28B 的 twin）的第二實例：1.42 的 u16[2] 留 218，所以 222 自己沒有校正。
  73 的上半段對應從 218 改成 222（1.42 u16[13]），218 原封不動留著（校正、n28 的 RES 紀錄都還指它）。
  222 的元件鏈用 0543 路徑 75 的（開關 01、LNA 02，這片板子上沒有零件的那個埠），當作記號：
  9560 的主天線（Rx0）如果掉到底噪，就是數據機真的在用 222。

RES 不動。只有 9560（和台灣大 n28 上半段）會走到 222；遠傳 9310 / 9435 走的 73 / 74 / 77 元件鏈不變。
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import struct
import sys
import zlib
from pathlib import Path

ROOT = _paths.REPO
sys.path.insert(0, str(ROOT / "tools"))
import res_endc as E  # noqa: E402
from res_cht5cc import read_card  # noqa: E402
from res_subband import RECORD_42, Cmn, chain_elements, encode, new_entry, only, read_dat, setv  # noqa: E402
from res_twca_routes import card_cmn  # noqa: E402

HERE = _paths.OUT / 'second-instance-test'
PHONE = ROOT / "out/9560-gsm-tx/run-1218/after/0542_0_cmn.dat"      # 12/18 14:42 還原後讀回的
DONOR = _paths.OP13_RES / "efira-fixtures/mbn-all/rf_config_0543_0_0.mbn"
S0, SRC, NEW, DONOR_TWIN = 73, 218, 222, 75
# 校正參考路徑：218（twin，校正是 rfcard_nvbk 模組做的，上下半段都有）或 73（原廠校正，只有下半段的項目）
REF = int(sys.argv[1]) if len(sys.argv) > 1 else SRC
assert REF in (SRC, S0)
sha = lambda d: hashlib.sha256(d).hexdigest()


def main():
    dat = PHONE.read_bytes()
    assert sha(dat).startswith("9dfb2e79"), "not the cmn read back on 12-18"
    raw = read_dat(dat)
    c = Cmn(raw)
    assert c.serialize() == raw and NEW not in c.index and max(c.paths) == NEW - 1
    donor = Cmn(card_cmn(read_card(DONOR)))
    # 0542 和 0543 的元件表（1.1）、元件對應（1.2）逐位元組相同，0543 的鏈可以原樣搬過來
    assert only(c.inner, 1)[2] == only(donor.inner, 1)[2] and only(c.inner, 2)[2] == only(donor.inner, 2)[2]
    chain = donor.e44[donor.index[DONOR_TWIN]][2]
    assert [k for k, _, _ in chain_elements(chain)[1]] == [k for k, _, _ in c.chain(SRC)[1]]

    records = bytearray(c.f42_entry[2])
    r = c.record42(S0)
    assert r[2] == S0 and r[12:14] == [S0, SRC]
    r[13] = NEW
    struct.pack_into("<30H", records, c.index[S0] * RECORD_42, *r)
    t = c.record42(SRC)
    assert t[2] == SRC and t[12:14] == [S0, SRC]
    t[12:14] = [S0, NEW]
    t[2] = REF                      # 222 的校正參考路徑
    setv(c.f42_entry, bytes(records) + struct.pack("<30H", *t))
    last31 = max(i for i, e in enumerate(c.f31) if e[0] == 2)
    c.f31.insert(last31 + 1, new_entry(2, 2, encode(1, 0, NEW)))
    setv(only(c.f31, 1), len(c.paths) + 1)
    for number, value in ((43, c.e43[c.index[SRC]][2]), (44, chain)):
        last = max(i for i, e in enumerate(c.inner) if e[0] == number)
        c.inner.insert(last + 1, new_entry(number, 2, value))
    new = c.serialize()

    old, n = Cmn(raw), Cmn(new)
    assert n.paths == old.paths + [NEW] and n.paths == sorted(n.paths)
    assert n.twins() == {**old.twins(), S0: NEW}, n.twins()
    assert [e[3] for e in n.f2] == [e[3] for e in old.f2], "field 2"
    for p in old.paths:
        i, j = old.index[p], n.index[p]
        assert old.e43[i][2] == n.e43[j][2] and old.e44[i][2] == n.e44[j][2], f"path {p} changed"
        want = old.record42(p)
        if p == S0:
            want[13] = NEW
        assert n.record42(p) == want, f"1.42 of {p}"
    rn = n.record42(NEW)
    assert rn[2] == REF and rn[12:14] == [S0, NEW] and rn[:2] == old.record42(SRC)[:2]
    assert [x for i, x in enumerate(rn) if i not in (2, 12, 13)] == [x for i, x in enumerate(old.record42(SRC)) if i not in (2, 12, 13)]
    assert n.bands(NEW) == old.bands(SRC) and n.kind(NEW) == old.kind(SRC)
    strip = lambda x: [(e[0], e[2]) for e in x.inner if e[0] not in (31, 42, 43, 44)]
    assert strip(old) == strip(n) and [(e[0], e[2]) for e in old.top if e[0] != 1] == [(e[0], e[2]) for e in n.top if e[0] != 1]
    assert set(E.cmn_paths(new)) == set(n.paths)
    show = lambda x, p: " ".join(f"{k[0]}:{k[1]}.{k[2]}={s.hex()[:2]}" for k, s, _ in x.chain(p)[1])
    for p in (S0, SRC, NEW):
        rr = n.record42(p)
        print(f"path {p}: 1.42 u16[2]={rr[2]} group={rr[12:14]} bands={n.bands(p)}  {show(n, p)}")
    out = b"\x07" + struct.pack("<I", len(new)) + zlib.compress(new, 9)
    assert read_dat(out) == new
    d = HERE / f"ref{REF}"
    d.mkdir(exist_ok=True)
    (d / "0542_0_cmn.dat").write_bytes(out)
    print(f"paths {len(old.paths)} -> {len(n.paths)}, {len(new) - len(raw):+d} bytes decompressed, EFS file {len(out)} B sha256 {sha(out)}")


if __name__ == "__main__":
    main()
