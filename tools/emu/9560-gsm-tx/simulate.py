#!/usr/bin/env python3
"""9560 的上行：方案 A（28A 雙工器）和 G（GSM 低頻發射路徑，不經雙工器）的離線模擬。不碰手機。

  python3.12 out/9560-gsm-tx/simulate.py

量到的（出處寫在各常數旁）和假設的分開列。假設的數字都給範圍，結論用範圍兩端各算一次。
算不出來、只有上機才知道的事不在這裡算：LTE 走 2G PA 有沒有輸出、開關跟不跟發射路徑走、實際的雜訊和天線隔離度。
"""
import math

# ---------------------------------------------------------------- 量到的
# TS 36.101 / 36.211：UL EARFCN 27560 = 738.0 MHz，20 MHz，100 個 RB，RB k 佔 729 + 0.18k 起的 180 kHz
RB0_MHZ, RB_MHZ, N_RB = 729.0, 0.18, 100
# SIB2（0xB0C0，sib.py 解）：PCI 342 取自 12/17 b28-field-test e.f3raw.dlf，PCI 429 取自 12/18 t1.dlf
CELLS = {
    "PCI 342（家）": dict(prach_offset=5, n_rb_cqi=4, n1_an=72, rs_power=11, p0_pusch=-97, p0_pucch=-100, alpha=0.9,
                        prach_target=-104, ramp=4,
                        rsrp=-97.2),     # 12/17 現場測試，第二支天線（Rx1），34 筆中位數
    "PCI 429（辦公室）": dict(prach_offset=83, n_rb_cqi=16, n1_an=72, rs_power=18, p0_pusch=-97, p0_pucch=-100, alpha=0.9,
                           prach_target=-104, ramp=4,
                           rsrp=-115.8),  # 12/18 中午，第二支天線（Rx1），66 筆中位數
}
P_MAX = 23.0      # dBm，Power Class 3
# 12/18 中午在 PCI 429 的實測：方案 A，PRACH 在 RB 83-88，189 次前導 0 次回應（0xB062）

# ---------------------------------------------------------------- 別家零件的曲線（代替 28A 發射濾波器）
# 太陽誘電 FSDCSR8N773MK3NC（Band 28 Block A 雙工器）規格書第 7 頁圖 4-1，Tx to Ant，726-749 MHz 每 MHz 一點。
# 數字是 Astra 讀的（out/9560/simulate.py），我對過圖：733 MHz 標記 -1.8 dB、738 約 -7、742 約 -30、746 約 -60，相符。
# 這不是手機裡那顆（Qorvo 77052B 內建）。同一份規格書的接收曲線（圖 4-2）在 793 MHz 約 -10 dB，
# 手機實測 9560 走 28A 埠的主天線只比第二支天線低 0.8 dB（12/18，-116.6 / -115.8），所以手機那顆的接收通帶
# 比這顆至少寬 5 MHz。發射側的上緣可能也不一樣，這條曲線只能當「典型 28A 零件」看。
CURVE = [1.1, 1.1, 1.2, 1.3, 1.5, 1.6, 1.6, 1.7, 2.1, 2.5, 3.4, 5.0, 7.1, 10.6, 15.8, 23.6,
         32.9, 42.1, 51.1, 57.9, 61.4, 67.5, 70.8, 72.8]
# 同一張圖在 783-803 MHz（9560 的下行）讀到的發射側抑制：788 MHz 標記 -56.6 dB，800 MHz 約 -50 dB
A_RX_BAND_REJECTION = 50.0

# ---------------------------------------------------------------- 假設（G 用）
G_PATH_LOSS = 1.5                 # dB，2G 低通濾波器加開關；QM77063 規格書沒給 2G 路徑的插入損耗，取常見值
# PA 輸出端在接收頻段（偏移 55 MHz）的雜訊密度，dBm/Hz。沒有 77052B 的數字。
#   高增益：熱雜訊 -174 + PA 雜訊指數 6 + 增益 33 = -135，加收發器雜訊約 -160 dBc/Hz（23 dBm 時 -137）合計約 -133
#   低增益（低功率時 PA 換增益級，假設少 15 dB）：約 -148
# LTE 借 2G PA 時實際用哪個增益級不知道，兩個都算。
PA_NOISE = {"高增益": (-138.0, -133.0, -128.0), "低增益": (-153.0, -148.0, -143.0)}   # 樂觀、中間、悲觀
ISOLATION = (16.0, 12.0, 8.0)     # dB，主天線到第二支天線在 793 MHz 的隔離度；手機低頻常見 8-16，沒有這支的數字
RX_FLOOR = -169.0                 # dBm/Hz，第二支天線接收鏈的雜訊（熱雜訊 -174 加整鏈雜訊指數 5）
RE_HZ = 15000.0


def loss_a(mhz):
    x = mhz - 726
    i = min(max(math.floor(x), 0), len(CURVE) - 2)
    return CURVE[i] + (CURVE[i + 1] - CURVE[i]) * (x - i)


def rb_centre(k):
    return RB0_MHZ + RB_MHZ * (k + 0.5)


def mean_loss(rbs, fn):
    """等功率分佈在這些 RB 上時的平均損耗（線性功率域平均）。"""
    lin = sum(10 ** (-fn(rb_centre(k)) / 10) for k in rbs) / len(rbs)
    return -10 * math.log10(lin)


def pucch_rbs(m):
    """TS 36.211 5.4.3：PUCCH 資源 m 在兩個時槽用的 RB。"""
    return m // 2 if m % 2 == 0 else N_RB - 1 - m // 2, N_RB - 1 - m // 2 if m % 2 == 0 else m // 2


def ack_m(cell, n_cce):
    """格式 1a/1b 的 ACK：n1 = n1PUCCH-AN + nCCE，deltaShift 1、一般 CP 時每個 RB 36 個資源，排在 CQI 區之後。"""
    return cell["n_rb_cqi"] + (cell["n1_an"] + n_cce) // 36


def two_slot(lo, hi):
    """兩個時槽各一半能量，基地臺兩槽合併：收到的總能量相對無損耗的比例（dB，負值是損失）。"""
    return 10 * math.log10((10 ** (-lo / 10) + 10 ** (-hi / 10)) / 2)


def desense(noise_dbm_hz, isolation):
    at_rx = noise_dbm_hz - isolation
    return 10 * math.log10(1 + 10 ** ((at_rx - RX_FLOOR) / 10)), at_rx


def main():
    fn = {"A": loss_a, "G": lambda mhz: G_PATH_LOSS}
    print("== 1. 上行各通道落在哪、損耗多少（A 用別家零件曲線，G 假設平坦 %.1f dB）" % G_PATH_LOSS)
    for name, cell in CELLS.items():
        pl = cell["rs_power"] - cell["rsrp"]
        print(f"\n{name}：RS 功率 {cell['rs_power']} dBm、RSRP {cell['rsrp']} dBm，路徑損耗 {pl:.1f} dB")
        prach = range(cell["prach_offset"], cell["prach_offset"] + 6)
        f0, f1 = RB0_MHZ + RB_MHZ * prach[0], RB0_MHZ + RB_MHZ * (prach[-1] + 1)
        for k in ("A", "G"):
            lo = mean_loss(prach, fn[k])
            need = cell["prach_target"] + pl + lo            # 第一次前導要的功率
            got = [min(P_MAX, cell["prach_target"] + pl + cell["ramp"] * n) - pl - lo for n in range(10)]
            short = cell["prach_target"] - max(got)
            print(f"  {k} PRACH RB {prach[0]}-{prach[-1]}（{f0:.2f}-{f1:.2f} MHz）損耗 {lo:5.1f} dB；目標 {cell['prach_target']} dBm 要 "
                  f"{need:6.1f} dBm，最大功率時基地臺收到 {max(got):7.1f} dBm（比目標{'低' if short > 0 else '高'} {abs(short):.1f} dB）")
        for label, m in (("CQI 區最外側", 0), ("ACK，nCCE 0", ack_m(cell, 0)), ("ACK，nCCE 80", ack_m(cell, 80))):
            a, b = pucch_rbs(m)
            for k in ("A", "G"):
                la, lb = fn[k](rb_centre(a)), fn[k](rb_centre(b))
                print(f"  {k} PUCCH {label:12s} m={m:2d} 兩槽 RB {a:2d} / {b:2d}：{la:5.1f} / {lb:5.1f} dB，兩槽合併 {two_slot(la, lb):6.1f} dB")
        need_pucch = cell["p0_pucch"] + pl
        need_pusch = cell["p0_pusch"] + cell["alpha"] * pl
        print(f"  功率控制（開迴路，不含基地臺的修正）：PUCCH 要 {need_pucch:.1f} dBm；PUSCH 每個 RB 要 {need_pusch:.1f} dBm，"
              f"{'一個 RB 就到頂' if need_pusch >= P_MAX else '100 個 RB 全排也不到上限' if 10 ** ((P_MAX - need_pusch) / 10) >= N_RB else '到 %d 個 RB 時碰到 %.0f dBm 上限' % (10 ** ((P_MAX - need_pusch) / 10), P_MAX)}")

    print("\n== 2. 不看基地臺怎麼排，上行頻寬有多少能用")
    for k in ("A", "G"):
        ok3 = [r for r in range(N_RB) if fn[k](rb_centre(r)) <= 3.0]
        ok10 = [r for r in range(N_RB) if fn[k](rb_centre(r)) <= 10.0]
        offs = [o for o in range(0, N_RB - 5) if mean_loss(range(o, o + 6), fn[k]) <= 3.0]
        offs10 = [o for o in range(0, N_RB - 5) if mean_loss(range(o, o + 6), fn[k]) <= 10.0]
        both = [m for m in range(0, 100) if max(fn[k](rb_centre(r)) for r in pucch_rbs(m)) <= 10.0]
        print(f"  {k}：損耗 3 dB 內的 RB {len(ok3)} 個（到 RB {max(ok3)}），10 dB 內 {len(ok10)} 個（到 RB {max(ok10)}）；"
              f"95 個可能的 PRACH 位置 3 dB 內 {len(offs)} 個、10 dB 內 {len(offs10)} 個；PUCCH 兩個時槽都在 10 dB 內的 m：{len(both)} 個")

    print("\n== 3. G 沒有雙工器：發射雜訊落進自己的接收頻段（783-803 MHz）")
    print("  主天線這時接在 2G 發射路徑上收不到，接收只剩第二支天線；雜訊經兩支天線之間的耦合進去。")
    print(f"  第二支天線的接收雜訊底 {RX_FLOOR} dBm/Hz。隔離度取 {ISOLATION} dB，PA 雜訊取樂觀、中間、悲觀三組。")
    for mode, noises in PA_NOISE.items():
        for tag, n, iso in zip(("樂觀", "中間", "悲觀"), noises, ISOLATION):
            d, at_rx = desense(n, iso)
            per_re = at_rx + 10 * math.log10(RE_HZ)
            line = f"  PA {mode}、{tag}：PA 輸出 {n} dBm/Hz，隔離 {iso:.0f} dB，接收靈敏度退 {d:4.1f} dB"
            for name, cell in CELLS.items():
                floor_re = RX_FLOOR + 10 * math.log10(RE_HZ)
                idle = cell["rsrp"] - floor_re
                busy = cell["rsrp"] - 10 * math.log10(10 ** (floor_re / 10) + 10 ** (per_re / 10))
                line += f"；{name.split('（')[1][:-1]} SNR {idle:5.1f} -> {busy:5.1f} dB"
            print(line)
    print("  （SNR 是單支天線、每個資源單元、只算熱雜訊和自己的發射雜訊；沒算鄰區干擾。發射和接收不同時的子訊框不受影響：")
    print("    隨機接取的前導和回應不重疊，所以接取本身不受這個影響；連續下載時每個子訊框都要回 ACK，才會整段被壓。）")
    print("  LTE 的 PDCCH 大約要 -5 dB 以上才收得穩。照中間值，辦公室（-116 dBm）一發射就低於這條線，家裡（-97 dBm）還在線上。")

    print("\n== 4. A 的發射雜訊")
    n = PA_NOISE["高增益"][1] - A_RX_BAND_REJECTION
    print(f"  經 28A 發射濾波器（別家零件在 788-800 MHz 抑制 {A_RX_BAND_REJECTION:.0f}-57 dB）：天線端 {n:.0f} dBm/Hz，比接收雜訊底低，沒有退敏。")

    print("\n== 5. G 對外的雜散（供參考）")
    eirp = PA_NOISE["高增益"][1] - G_PATH_LOSS + 60
    print(f"  783-803 MHz 的雜訊約 {eirp:.0f} dBm/MHz（中間值，未計天線增益）。TS 36.101 6.6.3.2 對受保護頻段的要求是 -50 dBm/MHz。")
    print("  諧波由 2G 路徑自己的低通濾波器處理（GSM 在 33 dBm 時就靠它），這裡沒有數字可算。")


if __name__ == "__main__":
    main()
