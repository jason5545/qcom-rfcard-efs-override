#!/usr/bin/env python3
"""9560 的 LTE 發射改走 GSM 低頻發射路徑（不經雙工器），離線組檔與檢查。不碰手機。

  python3.12 out/9560-gsm-tx/build.py

起點是手機 12/18 13:41 讀回的 cmn（方案 A，9dfb2e79…）和 RES（1496ce57…）。
0542 的 GSM 850 / 900 發射（路徑 4、7）共用同一條鏈：收發器輸出埠 0a、PA 67.0 = 0d、天線開關 51.0 = 00，
824-915 MHz 都走它，所以這條路上沒有分頻段的雙工器。候選檔把 28B 的 LTE 發射路徑 220 換成這條鏈：

  g1  220 = 收發器埠 0a、PA 0d、開關 00（新增一個元件，照 NR 發射路徑的位置放），電源追蹤器 110.1 留 LTE 的 0a
  g2  g1，再把 28B 主接收路徑 218 的開關 06 -> 00（開關不跟著發射路徑走時的備案；9560 的主天線接收會沒有）
  g3  g1，但收發器埠留 0d（PA 的 2G 輸入和 4G 輸入如果是同一支腳）
  g4  220 = 路徑 4 的鏈原樣（電源追蹤器也用 GSM 的 07）

每個候選只動上面寫的路徑，其他位元組不變；RES 不動。
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = _paths.REPO
sys.path.insert(0, str(ROOT / "tools"))
import res_endc as E  # noqa: E402
from res_subband import Cmn, b28_fields, chain_elements, entries, join, only, read_dat, setv, with_setting  # noqa: E402

HERE = _paths.OUT / '9560-gsm-tx'
PHONE = _paths.OP13_RES / "subband-candidate-20261216/9560-28a-tx-20261218/app-written-1.4.6"
STOCK = _paths.OP13_RES / "efira-fixtures/mbn-all/rf_config_0542_0_0.mbn"
CMN_SHA, RES_SHA = "9dfb2e79", "1496ce57"
TRX, PA, PAPM, ASM = (0, 48, 0), (4, 67, 0), (2, 110, 1), (1, 51, 0)
GSM_TX, LTE_TX, RX_TWIN, TX_TWIN = 4, 77, 218, 220


def sha(data):
    return hashlib.sha256(data).hexdigest()


def element(cmn, path, key):
    found = [e for k, _, e in cmn.chain(path)[1] if k == key]
    assert len(found) == 1, (path, key)
    return found[0]


def chain_of(cmn, path, picks, count):
    """A chain made of whole elements taken from existing paths: picks = [(source path, key)]."""
    ents = entries(cmn.e44[cmn.index[path]][2])
    head = [list(e) for e in ents if e[0] != 2]
    assert [e[0] for e in head] == [1], "chain head is its count only"
    setv(head[0], count)
    body = [list(element(cmn, src, key)) for src, key in picks]
    assert len(body) == count
    return join(head + body)


def build(raw, variant):
    c = Cmn(raw)
    gsm = [(GSM_TX, k) for k, _, _ in c.chain(GSM_TX)[1]]
    assert [k for _, k in gsm] == [TRX, PA, (3, 111, 1), PAPM, ASM, (7, 48, 0)], "GSM 850 TX chain is not the one read on 2026-12-18"
    picks = list(gsm)
    if variant in ("g1", "g2", "g3"):
        picks[3] = (LTE_TX, PAPM)       # the tracker stays in LTE's mode
    if variant == "g3":
        picks[0] = (LTE_TX, TRX)        # the 4G input of the PA
    setv(c.e44[c.index[TX_TWIN]], chain_of(c, TX_TWIN, picks, len(picks)))
    if variant == "g2":
        i = c.index[RX_TWIN]
        ents = entries(c.e44[i][2])
        out = []
        for e in ents:
            if e[0] == 2 and chain_elements(join([[1, 0, 1, None], e]))[1][0][0] == ASM:
                e = with_setting(e, element(c, GSM_TX, ASM) and bytes(8))
            out.append(e)
        setv(c.e44[i], join(out))
    return c.serialize()


def states(cmn, path):
    return [(k, s.hex()) for k, s, _ in cmn.chain(path)[1]]


def check(raw, new, variant):
    old, n = Cmn(raw), Cmn(new)
    want = {"g1": [TX_TWIN], "g2": [RX_TWIN, TX_TWIN], "g3": [TX_TWIN], "g4": [TX_TWIN]}[variant]
    assert n.paths == old.paths and n.twins() == old.twins(), "path list / sub-band groups"
    assert [e[3] for e in n.f2] == [e[3] for e in old.f2], "field 2 (sub-band ranges and switch points)"
    assert n.f42_entry[2] == old.f42_entry[2], "1.42"
    changed = []
    for p in old.paths:
        i = old.index[p]
        assert old.e43[i][2] == n.e43[i][2], f"1.43 of {p}"
        if old.e44[i][2] != n.e44[i][2]:
            changed.append(p)
    assert changed == want, changed
    # every other field of the file, byte for byte
    strip = lambda c: [(e[0], e[2]) for e in c.inner if e[0] != 44]
    assert strip(old) == strip(n) and [(e[0], e[2]) for e in old.top if e[0] != 1] == [(e[0], e[2]) for e in n.top if e[0] != 1]
    # every element of the new chains is one cmn 1.2 maps to a device, and every (element, setting) is one a stock
    # path of this card already runs
    known = n.elements()
    used = set()
    stock = Cmn(E_cmn_stock())
    for p in stock.paths:
        try:
            used.update(states(stock, p))
        except ValueError:      # a path without elements has no count either (0542: 193, 195)
            assert not [e for e in entries(stock.e44[stock.index[p]][2]) if e[0] == 2], p
    for p in want:
        for k, s in states(n, p):
            assert k in known, f"path {p}: element {k} is not in cmn 1.2"
            assert (k, s) in used, f"path {p}: {k} = {s} is not a setting any stock 0542 path uses"
    # 9310 / 9435 (28A, paths 73 / 74 / 77) and 9560's receive paths keep their chains
    for p in (73, 74, 77, 79, 219, 221) + (() if variant == "g2" else (218,)):
        assert states(n, p) == states(old, p), p
    # the 2.4 switch points still put 9310 and 9435 in sub-band 0 and 9560 in sub-band 1
    assert b28_fields(n.f2) == b28_fields(old.f2)
    # the route side's reader still takes every path
    assert set(E.cmn_paths(new)) == set(n.paths)
    return changed


_stock = []


def E_cmn_stock():
    if not _stock:
        from res_cht5cc import read_card
        from res_twca_routes import card_cmn
        _stock.append(card_cmn(read_card(STOCK)))
    return _stock[0]


def main():
    cmn_dat = (PHONE / "0542_0_cmn.dat").read_bytes()
    res_dat = (PHONE / "0542_0_res.dat").read_bytes()
    assert sha(cmn_dat).startswith(CMN_SHA) and sha(res_dat).startswith(RES_SHA), "not the files read back on 12-18 13:41"
    raw = read_dat(cmn_dat)
    base = Cmn(raw)
    assert base.serialize() == raw
    print("start  cmn", sha(cmn_dat)[:12], len(raw), "bytes decompressed; RES", sha(res_dat)[:12], "(not changed by any variant)")
    show = lambda c, p: " ".join(f"{k[0]}:{k[1]}.{k[2]}={s.hex()[:2]}" for k, s, _ in c.chain(p)[1])
    for p in (GSM_TX, 7, LTE_TX, RX_TWIN, 219, TX_TWIN):
        print(f"  before {p:3d} {show(base, p)}")
    for variant in ("g1", "g2", "g3", "g4"):
        new = build(raw, variant)
        changed = check(raw, new, variant)
        n = Cmn(new)
        out = b"\x07" + struct.pack("<I", len(new)) + zlib.compress(new, 9)
        assert read_dat(out) == new
        d = HERE / variant
        d.mkdir(exist_ok=True)
        (d / "0542_0_cmn.dat").write_bytes(out)
        print(f"{variant}: paths changed {changed}, {len(new) - len(raw):+d} bytes decompressed, EFS file {len(out)} B sha256 {sha(out)}")
        for p in changed:
            print(f"  after  {p:3d} {show(n, p)}")
    # the RES on the phone against the card as shipped (it is not changed here; this is the state the variants run on)
    r = subprocess.run([sys.executable, str(ROOT / "tools/res_audit.py"), str(PHONE / "0542_0_res.dat"), "--stock", str(STOCK)],
                       capture_output=True, text=True)
    print("res_audit.py (phone RES vs stock 0542): exit", r.returncode)
    print("  " + r.stdout.strip().replace("\n", "\n  "))


if __name__ == "__main__":
    main()
