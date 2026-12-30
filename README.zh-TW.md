# qcom-rfcard-efs-override

在數據機的 EFS 放一組 RF card 覆寫檔，替新一代 Qualcomm 數據機加上 LTE 載波聚合（CA）組合。不用刷 `modem.img`，也不用重新簽 MBN。

[English](README.md)

> [!CAUTION]
> **僅限 Qualcomm（高通）數據機。** 聯發科（天璣）、Samsung Exynos、Google Tensor 等其他晶片的手機沒有這種 RF card，無法使用這些工具。

在 OnePlus 13（SM8750「Pakala」、`MPSS.DE.7.0`）上，只要在 EFS 的 `/rfc/` 放這兩個檔，數據機就會改從 EFS 讀 RF card，不再用內建 `mcfg_ddr` 的 MBN：

```
/rfc/<卡號>_0_res.dat
/rfc/<卡號>_0_cmn.dat
```

換上修改過的 res 之後，數據機宣告的 LTE 組合（log 0xB0CD）從 **132 筆變成 153 筆**。只重啟數據機或整台冷開機都一樣生效，兩張卡的服務都正常。

關鍵在格式：EFS 裡的檔案**不是** MBN 裡 DAT 的原樣。EFS 讀取端要的是 `07 <解壓後大小:u32> <zlib>`，MBN 裡的項目是 `07 <metadata:1> <解壓後大小:u32> <zlib>`。直接照搬，數據機會把大小讀錯、RF card 解析失敗，整個 RF 不初始化，兩張卡都沒服務。拿掉那一個 byte 就正常了。完整的 log 在 [docs/findings.md](docs/findings.md)（英文）。

沒有電腦也行：[RFCard Studio](https://github.com/jason5545/rfcard-studio) 可以在有 root 的手機上做這件事，直接用手機自己的 RF card 產生檔案、寫進 EFS，再重新啟動數據機。它也有[電腦版](https://github.com/jason5545/rfcard-studio/blob/main/README.zh-TW.md#電腦版macoswindowslinux)（macOS、Windows、Linux），有視窗介面，連線方式跟這裡的工具相同。

## 為什麼要做這個

硬體做得到的，比設定檔允許的多。這支手機是國行硬體，現用的 RF card 0542 只宣告 132 筆 LTE CA 組合，最多 3CC。同一款手機的國際版卡（0550～0552）有 1,445 筆，台灣電信實際會用到的 4CC、5CC 都在裡面。兩邊的 RF 前端幾乎一樣：手機 21 筆 RFFE 裝置紀錄裡，有 19 筆跟 0552 完全相同。我們加進去 21 筆組合，數據機照樣接受，兩張卡的服務也都正常。

Roosted 在 OnePlus 15 上也看到同樣的狀況：缺的組合多半不像是刻意關掉，而是那個市場用不到，沒人去設定。可能的原因（我們沒查證）是每一組 CA 都要做 RF 驗證（互調干擾、靈敏度劣化、SAR），還要跟各家電信做互通測試，所以廠商只開目標市場需要的。如果一開始就全部開好，這些事都不用做。

## 目標：擴充組合

這個專案的目的是增加頻段組合：硬體做得到、原廠卡卻沒列出來的，都要讓它能用。產生的檔案出問題時，要修的是檔案本身（路由、路由的排序、路由指定的資源），把組合保住。一直刪組合刪到不出問題，不算修好；想要組合少一點，用原廠卡就好。

- 原廠卡沒有這樣做過，只是調查的線索，不能證明硬體做不到。
- 有證據證明硬體做不到，才會永久放棄一個組合，而且只限於證據涵蓋的範圍。
- 可以用減少組合的版本做實驗，但當機因此消失，不代表那些組合不可行：刪掉幾列，路由表的長度和數據機查表時落在哪一列也會跟著變。

`res_twca_routes.py` 目前確實會略過一些組合。如果理由只是從原廠卡歸納出來的規則，或是還沒查清楚的當機，那就是待解的問題，不是已經確定的硬體限制。

離線實驗可在 `res_twca_routes.py` 加上 `--experimental-lte-pairs`，在原本的合併流程結束後，補找只有一個上行的 LTE A＋A 路由。預設關閉。[雙頻選路實驗](docs/lte-pairs.md) 記錄了開關檢查、B20／B28 共用接收鏈的反例，以及 B3＋B38 雙 4RX 還缺的證據。

## 目前狀態

- 用這些工具只在一支手機、一個韌體版本、一張 RF card（0542）上測過，其他機型可能不同。
- 國行硬體刷國際版 ROM（CPH2747，OxygenOS 16）的 OnePlus 15 也實際可用：卡 0305，12/18 用 [RFCard Studio](https://github.com/jason5545/rfcard-studio) 1.4.9（產生的檔案跟這些工具逐位元相同）寫入，LTE CA 139 → 1179，EN-DC 76 → 543，NR-CA 105 → 1220。待解：國行 ROM（PLK110）在中國移動 SA 連不上 n41。
- 國行 OnePlus 13（PJZ110，卡 0542 不分 B28）的 28B（B28 上半段）：板子上沒有 28B 雙工器，所以讓 28B 收發都走 28A 自己的元件（`res_subband.py --keep-28a --28a-port`，RFCard Studio 1.4.6；新路徑的校正由 `oem_nvbk_patch.py` 寫進靜態 NV 備份）。兩根天線都收得到台灣大的 9560。細胞把隨機接取放在 28A 濾波器涵蓋的那一段時，9560 的上行就能通。12/18～12/20 日常使用沒有鎖頻：主載波落在 B1、B3 或 NR SA，9560 配成次載波，RSRP、RSRQ 都正常。只鎖 B28 時，9560 在 13 個細胞（9 個 eNB）當過主載波，只有一個不通（PCI 429，它的隨機接取在 28A 範圍外）。只鎖 B28 速度只有 10～20 Mbps 左右，屬於實驗設定，不是日常用法。細節見 docs/findings.md 的「9560 on 28A's own part」「Daily use」。
- 另外在 OnePlus 15（61 張卡）和 OnePlus 15R／Ace 6T（20 張卡）的韌體上離線跑過，每張卡輪流當底卡，每份產出都通過檢查，沒有寫入手機。OnePlus 16（SM8975，PYB110）的韌體也跑過（10 張卡）：它的路由描述子從 12 位元組改成 10 位元組，由 `tools/rf_descriptor.py` 讀（docs/findings.md 的「SM8975」）。POCO F8 Ultra／Redmi K90 Pro Max（myron，SM8850）的韌體也跑過：34 張卡，國行韌體是 33 張。
- 已證實：數據機會讀 EFS 的這一對檔案、接受修改過的 res、**宣告**新增的組合，網路也會**排到**：那支 OnePlus 15 在中華電信聚合了 B7 + B7 + B3 + B3，原廠 0305 沒有這個組合。
- `res_twca_routes.py` 擴充路線表的做法是從結構推出來的（findings 第 3 節）。路線取自其他卡（可以一次給好幾張），再換成本卡自己的資源；那些卡的 RF 前端跟這支手機不完全相同。

## 前人成果

這件事不是我們最早做到的。**Thomas Roos（XDA 上的 Roosted）** 先在國行 OnePlus 15（X85 數據機）上做到了：

- 他在 [XDA（2026-08-30、31）](https://xdaforums.com/t/t-mobile-network-bands.4767969/) 說明自己逆向了 RF card 格式，用國行原廠卡 0305 重建了一張卡，多了 6 組 LTE CA、4 組 EN-DC，而且已經實際在用。他也寫到，做法是「針對自己機型的 RFFE 重建 RF Card，再用 EFS 覆寫」。
- 他會在 40C3 演講 [*Modem Citizens: Unleashing Qualcomm's Hidden RF Capabilities*](https://fahrplan.events.ccc.de/congress/2026/fahrplan/event/modem-citizens-unleashing-qualcomms-hidden-rf-capa/)（2026-12-29），並表示工具會在演講時開源。

這個 repo 在 2026-12-15 公開，包含可用的工具和完整做法：做出修改過的 RF card、用數據機接受的格式寫進 EFS，以及驗證數據機宣告的內容。公開的 RF card 解析工具（`jason-akw/qcom-rfcard-mbn-parser` 和它的 fork）能解碼，也能匯入改好的 DAT，但沒有產生器、沒有路線表的建法，也沒有寫進 EFS 的方法。

這個 repo 是 2026-12-14～15 在 OnePlus 13（SM8750／X80）上獨立做出來的，沒有用到他的工具；到 2026-12-15 為止，他的工具還沒公開。這裡補上的是我們在這個平台實測到的東西和用到的工具：

- EFS 檔案格式（跟 MBN 裡的項目差一個 byte）
- res 和 cmn 要同時存在
- 加 4CC／5CC 需要補的路線表
- 怎麼從 QSH trace 拿到數據機自己載入 RF card 的訊息

他的工具公開後很可能更完整，請一併參考比較。

## 需要的東西

- 能存取數據機的 diag：有 root 時用廠商內建的 `/vendor/bin/diag_socket_log` 接到 TCP，再透過 `adb reverse` 連回電腦；或由韌體／模式直接提供 USB diag（例如 FTM）。TCP 路徑不用改 USB 設定。直接 USB 不需要 root，但無法做下面說明的數據機分割區備份。
- [QCSuper](https://github.com/P1sec/QCSuper)（GPL-3.0），裝在 Python venv。這裡的工具會 import 它。直接 USB 使用 QCSuper 的 PyUSB／PySerial 輸入，電腦要裝好對應作業系統的 libusb 後端與驅動程式。
- 從你自己韌體的 `modem.img` 取出 RF card MBN（`modem_pr/mcfg/configs/mcfg_ddr/rf/`）；myron 的卡片在 `modemfirmware.img`，資料夾相同。**這個 repo 不附任何韌體檔案。** `data/myron-5g.txt` 是用 `tools/five_g_pack.py` 從一支手機的卡片整理出來的 EN-DC／NR-CA 組合和路由清單。
- 選用：用 [uecapabilityparser](https://github.com/HandyMenny/uecapabilityparser) 解 0xB0CD；用 `modem.img` 裡的 `qdsp6m.qdb` 解 F3／QSH 訊息。

## 直接走 USB diag

`efs_tool.py` 和 `efs_rw.py` 預設連 `relay.py` 的 TCP（`127.0.0.1:2501`）。手機自己開出 DIAG 介面時（例如工程測試模式，或 USB 設定含 `diag`），可以改走 USB，不用 root，也不用 `diag_socket_log`。連線參數放在子指令前面：

```sh
$PY tools/efs_tool.py --usb auto get /rfc/rffe_scan/rffe_scan.dat out/rffe_scan.dat
$PY tools/efs_rw.py --usb auto stat /rfc/0542_0_res.dat
$PY tools/efs_rw.py --usb auto put out/0542_0_res.dat /rfc/0542_0_res.dat
```

`--usb` 接受 `auto`，或 QCSuper 的 `vid:pid[:cfg:interface]`、`bus:address[:cfg:interface]`、`COMx`、`/dev/...`。`auto` 和數字格式用 PyUSB，電腦要有 libusb；Windows 可能需要 QCSuper 文件說明的驅動程式。`--tcp 主機:埠號` 可以指定別的 relay。

TCP 預設用 adb／root 檢查快取有沒有寫進 flash。USB 預設輪詢 EFS 的 `SYNC_GET_STATUS`；數據機一直沒把 token 標成完成時，工具仍會比對讀回檔案的 SHA-256，但結果會標成 `FLASH SYNC UNCONFIRMED`。沒有 root 的 TCP 連線可以加 `--sync-confirm status`。

2026/12/18 在 macOS 對 OnePlus 13（RF card 0542）試過：用 root 把 USB 切成 `diag,adb`，沒有重開機，`efs_tool.py --usb auto` 讀回 1,084 bytes 的掃描檔，`efs_rw.py --usb auto stat` 也成功；`put` 還沒有經 USB 跑過。這版 16.0.10.600 韌體執行 `adb reboot ftm` 後，螢幕顯示已進入 AT 電流測試，但開機模式的屬性仍是 normal，USB 沒有出現 DIAG 介面，所以沒有 root 時開不開得出這個介面，要看韌體。

## 找出自己的 RF card 卡號

EFS 的 `/rfc/rffe_scan/rffe_scan.dat` 開頭有 7 個 word 的標頭，裡面有每筆紀錄的長度、卡號和筆數。這支手機讀到的是每筆 11 個 word、卡號 542、24 筆。可以用 `tools/efs_tool.py get` 讀出來。

## 步驟

指令和註解見 [README.md](README.md#procedure)，順序如下：

0. 先備份 modemst1、modemst2、fsg、fsc（root 下從 `/dev/block/by-name/` 用 dd 讀出，拉回電腦）。
1. 架 diag：電腦跑 `relay.py`，`adb reverse tcp:2500 tcp:2500`，手機跑 `diag_socket_log`。
2. 產生 EFS 格式的檔案：
   - `extract_rfcard.py` 取出原廠的 res、cmn，第一次先用這組測。
   - 要加組合的話，用 `res_twca_routes.py` 產生修改版 res，再用 `dat_to_efs.py` 轉成 EFS 格式。加 `--targets all` 就是其他卡有的組合全部拿，EN-DC 也不限頻段（RFCard Studio 1.2.0 起的做法）。加 `--endc-nrca-donor 卡片…` 會在其他卡之後，另外從這些卡只拿 EN-DC 和 NR-CA，LTE CA 不變（RFCard Studio 1.4.0「其他手機的卡片」的做法）；給 `data/myron-5g.txt` 就等於給 POCO F8 Ultra／Redmi K90 Pro Max 的 34 張卡，不用另外準備檔案。
3. 用 `efs_rw.py put` 寫入兩個檔，工具會讀回比對雜湊並 sync。
4. 用 `mss_restart.sh` 只重啟數據機。手機、Wi-Fi、adb 都不會斷。
5. 確認兩張卡大約 20 秒內回到服務中，再用 `capture_b0cd.sh` 錄 0xB0CD（會開關一次飛航模式），交給 uecapabilityparser 看筆數。

先放原廠那一組。兩張卡都有服務、0xB0CD 也跟原本一樣，就代表這條路在你的手機上可行，再換修改版。

### 退回

用 `efs_rw.py rm` 刪掉兩個檔，再跑一次 `mss_restart.sh`。

檔案不對時，數據機通常還是活著，只是沒有 RF、沒有服務，diag 照常可以用，所以退回只要刪檔再重啟數據機。分區備份還是要留著，也要準備好從 recovery 寫回去的方法。

## 用 F3／QSH trace 除錯

```sh
$PY tools/f3cap.py cap.f3raw 45 --restart-at 5 --qsh
python3 tools/f3decode.py qdsp6m.qdb cap.f3raw > cap.txt
grep -E 'RF/(RF_CARD|RFC_INITIALIZATION)' cap.txt
```

`--qsh` 只打開 RF 的 client（這顆數據機是 0x49）。**不要把所有 QSH client 全部打開再重啟數據機**：這樣做的時候，數據機一開機就反覆當機，直到斷開 diag 用戶端才停。

## 授權

GPL-3.0（這些工具 import 了 GPL-3.0 的 QCSuper）。使用風險自負。改變數據機宣告的能力，可能影響法規符合性和網路行為；你要為自己的裝置負責。
