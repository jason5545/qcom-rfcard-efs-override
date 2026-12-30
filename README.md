# qcom-rfcard-efs-override

Add LTE carrier-aggregation combos on a recent Qualcomm modem by placing an RF card override in modem EFS. You don't flash `modem.img` and you don't re-sign an MBN.

[正體中文說明](README.zh-TW.md)

> [!CAUTION]
> **Qualcomm modems only.** Phones with a MediaTek (Dimensity), Samsung Exynos, Google Tensor or other non-Qualcomm
> chip have no RF cards of this kind and cannot use these tools.

On a OnePlus 13 (SM8750 "Pakala", `MPSS.DE.7.0`), writing two files to EFS `/rfc/` makes the modem load its RF card from EFS instead of from the built-in `mcfg_ddr` MBN:

```
/rfc/<card>_0_res.dat
/rfc/<card>_0_cmn.dat
```

With a modified res, the advertised LTE combo list (log 0xB0CD) went from **132 to 153** entries. The change survives modem restarts and cold boots, and both SIMs keep normal service.

The catch, and the reason earlier attempts failed: the files are **not** the DATs exactly as stored in the MBN. The EFS loader expects `07 <raw_size:u32> <zlib>`, while the MBN items are `07 <meta:1> <raw_size:u32> <zlib>`. Copy the MBN DATs as they are and the modem misreads the size, fails to parse the RF card, and comes up with no RF at all (no service). Drop that one byte and it works. See [docs/findings.md](docs/findings.md) for the logs that show this.

No computer? [RFCard Studio](https://github.com/jason5545/rfcard-studio) does this on a rooted phone. It builds the files from the phone's own RF cards, writes them to EFS and restarts the modem. It has a [desktop app](https://github.com/jason5545/rfcard-studio#desktop-app-macos-windows-linux) too (macOS, Windows, Linux): a window over the same ways to the modem as the tools here.

## Why this exists

The hardware can do more than the configuration lets it. On this phone (Chinese-market hardware), the active RF card 0542 declares 132 LTE CA combos, at most 3CC. The international cards for the same phone (0550–0552) declare 1,445, including 4CC and 5CC combos that Taiwanese carriers actually use. The RF front ends are nearly identical: 19 of the phone's 21 RFFE device records match card 0552 exactly. When we added 21 of those combos, the modem accepted them and both SIMs kept normal service.

Roosted noticed the same on the OnePlus 15: many missing combos don't look deliberately disabled. They simply weren't configured for that market. A plausible reason, which we have not verified, is that every combo has to be RF-validated (intermodulation, desense, SAR) and tested with each carrier, so manufacturers only enable what the target market needs. If the combos were all enabled to begin with, none of this would be necessary.

## The aim: more combos

This project exists to add band combos: the ones the hardware can run and the stock card does not list. When a build
goes wrong, the thing to fix is the build (the routes, their order, the resources they name), so that the combos stay.
Cutting combos until the trouble stops is not a fix. Anyone who wants fewer combos already has the stock card.

- That no stock card does something is a lead to follow, not proof that the hardware cannot do it.
- A combo is given up for good only on evidence that the hardware cannot run it, and only as far as that evidence goes.
- A build with fewer combos is a fair experiment, but a crash that goes away with it does not prove those combos
  impossible: taking rows out also changes the length of the route tables and where the modem's search lands in them.

`res_twca_routes.py` does leave some combos out today. Where the reason is a rule read off the stock cards, or a crash
that is not explained yet, that is open work, not a settled limit of the hardware.

For offline experiments, `res_twca_routes.py --experimental-lte-pairs` adds a second pass for missing LTE A+A
records with one uplink. It is off by default. See [LTE pair selection](docs/lte-pairs.md) for the switch checks,
the B20/B28 counterexamples and the unresolved B3+B38 4+4 case.

## Status

- Tested with these tools on one phone, one firmware build, one RF card (0542). Other devices may differ.
- Also works on a China OnePlus 15 running the international ROM (CPH2747, OxygenOS 16), card 0305, written on 12/18 with [RFCard Studio](https://github.com/jason5545/rfcard-studio) 1.4.9, whose files are byte for byte those of these tools: 139 → 1179 LTE CA, 76 → 543 EN-DC, 105 → 1220 NR-CA. Open: on the China ROM (PLK110) it does not connect on n41 on China Mobile SA.
- B28's upper half (28B) on the China OnePlus 13 (PJZ110, card 0542, which does not split B28): the board has no 28B duplexer, so 28B is given 28A's own receive and transmit parts (`res_subband.py --keep-28a --28a-port`, RFCard Studio 1.4.6, with the twins' calibration added to the static NV backup by `oem_nvbk_patch.py`). Taiwan Mobile's 9560 is received on both antennas, and its uplink works wherever the cell puts random access in the part of 9560 that 28A's filter passes. In daily use, 2026-12-18 to 12-20, with no band locked, the PCell is B1, B3 or NR SA and 9560 is paired with it as a secondary at normal RSRP and RSRQ. With B28 locked alone 9560 carried the PCell on 13 cells, 9 eNBs, and failed on one (PCI 429, whose random access sits above 28A). Locking B28 alone is a lab test, not daily use: it gives some 10-20 Mbps. Details in docs/findings.md («9560 on 28A's own part», «Daily use»).
- The build has also been run offline, without writing anything, on the OnePlus 15 (61 cards) and OnePlus 15R / Ace 6T (20 cards) firmware, each card in turn as the base: every build passes its checks. The OnePlus 16 (SM8975, PYB110) firmware too (10 cards): its route descriptors are 10 bytes instead of 12, which `tools/rf_descriptor.py` reads (docs/findings.md, «SM8975»). The POCO F8 Ultra / Redmi K90 Pro Max (myron, SM8850) firmware as well: 34 cards, 33 in the China one.
- Proven: the modem loads the EFS pair, accepts a modified res, **advertises** the new combos, and the network **schedules** them: on Chunghwa Telecom the OnePlus 15 aggregates B7 + B7 + B3 + B3, which stock 0305 does not have.
- The route-table extension in `res_twca_routes.py` is a structural inference (section 3 of the findings). Its routes come from donor cards with a slightly different RF front-end, translated to the base card's own resources.

## Prior work

This is not the first time someone has done this. **Thomas Roos (Roosted)** got there first, on a Chinese-market OnePlus 15 (X85 modem):

- On [XDA, 2026-08-30/31](https://xdaforums.com/t/t-mobile-network-bands.4767969/), he described reverse-engineering the RF card format and running a rebuilt card based on the stock China card 0305, with 6 more LTE CA and 4 more EN-DC combinations. He also wrote that the way to do it is to "rebuild the RF Card (RFC), against the RFFE of your specific model, and then override it using EFS".
- He is giving a talk at 40C3, [*Modem Citizens: Unleashing Qualcomm's Hidden RF Capabilities*](https://fahrplan.events.ccc.de/congress/2026/fahrplan/event/modem-citizens-unleashing-qualcomms-hidden-rf-capa/) (2026-12-29), and has announced that his tooling will be released as open source alongside it.

This repo, public since 2026-12-15, has working tools and a complete procedure: build a modified RF card, write it to EFS in the layout the modem accepts, and verify what the modem advertises. The public RF-card parsers (`jason-akw/qcom-rfcard-mbn-parser` and its forks) can decode cards and import a modified DAT, but have no encoder, no route-table builder and no EFS loading.

The work here was done independently on a OnePlus 13 (SM8750 / X80) between 2026-12-14 and 2026-12-15, without access to his tools, which were not public as of 2026-12-15. What this repo adds is what we measured on this platform and the tools we used:

- the EFS file layout (one byte different from the MBN item)
- the requirement that res and cmn both be present
- the route tables needed to add 4CC/5CC combos
- how to get the modem's own RF-card load messages out of QSH trace

When his tools come out, they will very likely be more complete. Please compare.

## Requirements

- Access to the modem diag channel, either as root through the vendor's `/vendor/bin/diag_socket_log` and `adb reverse`, or directly over USB from a firmware/mode that exposes diag (such as FTM). The TCP route leaves USB settings unchanged. The direct USB route needs no root, but cannot make the modem-partition backups described below.
- [QCSuper](https://github.com/P1sec/QCSuper) (GPL-3.0) in a Python venv. The tools import it. Direct USB uses its PyUSB/PySerial inputs; install the libusb backend and driver required for your OS.
- The RF card MBNs from your own firmware's `modem.img` (`modem_pr/mcfg/configs/mcfg_ddr/rf/`); on myron they are in `modemfirmware.img`, same folder. **No firmware files are included in this repo.** `data/myron-5g.txt` is a list of EN-DC / NR-CA combos and their routes, taken from one phone's cards by `tools/five_g_pack.py`.
- Optional: [uecapabilityparser](https://github.com/HandyMenny/uecapabilityparser) to decode 0xB0CD, and `qdsp6m.qdb` from your `modem.img` to decode F3/QSH messages.

## Straight over USB diag

`efs_tool.py` and `efs_rw.py` connect to `relay.py`'s TCP port (`127.0.0.1:2501`) unless told otherwise. Where the phone shows its DIAG interface by itself (factory test mode, or a USB setting that includes `diag`), they can go over USB instead, with no root and no `diag_socket_log`. The option comes before the command:

```sh
$PY tools/efs_tool.py --usb auto get /rfc/rffe_scan/rffe_scan.dat out/rffe_scan.dat
$PY tools/efs_rw.py --usb auto stat /rfc/0542_0_res.dat
$PY tools/efs_rw.py --usb auto put out/0542_0_res.dat /rfc/0542_0_res.dat
```

`--usb` takes `auto`, or QCSuper's `vid:pid[:cfg:interface]`, `bus:address[:cfg:interface]`, `COMx` and `/dev/...`. `auto` and the numeric forms use PyUSB, which needs libusb; Windows may need the driver QCSuper's documentation names. `--tcp HOST:PORT` names another relay.

Over TCP the flash write is confirmed through adb and root, as before. Over USB the tools poll EFS's `SYNC_GET_STATUS`; when the modem never marks the token done they still compare the SHA-256 of what they read back, and say `FLASH SYNC UNCONFIRMED`. A TCP connection without root can pass `--sync-confirm status`.

Tried on macOS with a OnePlus 13 (RF card 0542), 2026-12-18: with USB switched to `diag,adb` as root and no restart, `efs_tool.py --usb auto` read the 1,084-byte scan and `efs_rw.py --usb auto stat` worked; `put` has not run over USB yet. On this firmware (16.0.10.600) `adb reboot ftm` brought up a screen saying the AT current test had been entered, yet the boot mode still read normal and USB showed no DIAG interface, so whether a phone without root can show the interface depends on its firmware.

## Find your RF card number

The header of `/rfc/rffe_scan/rffe_scan.dat` in EFS names the active card. Its 7-word header includes the words per record, the card number and the record count; on this phone it read 11 words, card 542, 24 records. You can read it with `tools/efs_tool.py get`.

## Procedure

```sh
# 0. Back up modemst1, modemst2, fsg, fsc first (dd from /dev/block/by-name/ as root, pull to the PC).

# 1. diag over TCP
python3 tools/relay.py relay.log &                 # 2500 for the phone, 2501 for clients
adb reverse tcp:2500 tcp:2500
adb shell 'su -c "nohup /vendor/bin/diag_socket_log -a 127.0.0.1 -p 2500 -r 3 >/data/local/tmp/dsl.log 2>&1 &"'

# 2. Build the files (EFS layout)
python3 tools/extract_rfcard.py rf_config_0542_0_0.mbn out/       # stock pair, a safe first test
#   or build a modified res (example: six Taiwan combos from donor 0550):
python3 tools/res_twca_routes.py rf_config_0542_0_0.mbn rf_config_0550_0_0.mbn --output-dir build/
#   (more than one donor card can be given: the later ones add what the first lacks;
#    --targets all takes every combo the donors have, and EN-DC of every band, as RFCard Studio does from 1.2.0;
#    --nrca adds NR-CA (SA) combos too, n78C and n78A + n78A included, as RFCard Studio does from 1.3.0;
#    --endc-nrca-donor CARD... takes EN-DC and NR-CA only from more cards, after the donors, LTE CA unchanged,
#    as RFCard Studio 1.4.0 does with cards from another phone; data/myron-5g.txt there stands for the 34 cards of the
#    POCO F8 Ultra / Redmi K90 Pro Max;
#    --donor-new-bands-only takes from those cards only combos of bands the build has no combo of, made of band groups
#    it has: the baseline of RFCard Studio 1.4.10's test of the built-in combos. --donor-whole-bands n28+n41 b3+n41
#    gives the named band sets back whole, as a trial of that test does; --donor-held-bands holds back those alone,
#    as its result does)
python3 tools/res_audit.py build/0542-twca-routed-res.dat --stock rf_config_0542_0_0.mbn   # the rules, checked apart
python3 tools/dat_to_efs.py build/0542-twca-routed-res.dat out/0542_0_res.dat

# 3. Write both files, verify read-back, sync (QCSuper venv python)
$PY tools/efs_rw.py put out/0542_0_cmn.dat /rfc/0542_0_cmn.dat
$PY tools/efs_rw.py put out/0542_0_res.dat /rfc/0542_0_res.dat

# 4. Restart only the modem
adb push tools/mss_restart.sh /data/local/tmp/
adb shell 'su -c "nohup setsid sh /data/local/tmp/mss_restart.sh >/data/local/tmp/mss_restart.log 2>&1 &"'

# 5. Check: service back within ~20 s, then record 0xB0CD (toggles airplane mode once)
QCSUPER_PY=$PY sh tools/capture_b0cd.sh out stage1
java -jar uecapabilityparser.jar cli -i out/stage1_0xB0CD_r1.txt -t QLTE -j out/stage1.json
```

Start with the stock pair. If both SIMs come back in service and 0xB0CD is unchanged, the EFS path works on your phone, and you can try a modified res next.

### Roll back

```sh
$PY tools/efs_rw.py rm /rfc/0542_0_res.dat
$PY tools/efs_rw.py rm /rfc/0542_0_cmn.dat
adb shell 'su -c "nohup setsid sh /data/local/tmp/mss_restart.sh >/data/local/tmp/mss_restart.log 2>&1 &"'
```

If the files are wrong, the modem usually stays up with no RF (no service) and diag still works, so rolling back is just the two `rm` commands and a restart. Keep the partition backup anyway, and a way to write it back from recovery.

## Debugging with F3 / QSH trace

```sh
$PY tools/f3cap.py cap.f3raw 45 --restart-at 5 --qsh      # masks on, restart modem at 5 s, record 45 s
python3 tools/f3decode.py qdsp6m.qdb cap.f3raw > cap.txt
grep -E 'RF/(RF_CARD|RFC_INITIALIZATION)' cap.txt
```

`--qsh` arms only the RF client (0x49 on this modem). **Do not arm every QSH client and then restart the modem:** here that crash-looped the modem until the diag client was disconnected.

## Tools

| Tool | Purpose |
|---|---|
| `diag_connection.py` | Shared TCP / direct USB QCSuper input, including filtering unrelated asynchronous packets out of request responses |
| `relay.py` | TCP relay between `diag_socket_log` (via adb reverse) and QCSuper clients |
| `efs_tool.py` | Read-only EFS over TCP or USB: `ls`, `get`, recursive `dump` |
| `efs_rw.py` | Write over TCP or USB, read back and compare, sync, or remove, limited to `/rfc/XXXX_0_{res,cmn}.dat` |
| `mss_restart.sh` | Restart only the modem remoteproc (stops until offline, starts once) |
| `logcap.py`, `capture_b0cd.sh`, `dlf_b0cd.py` | Record log 0xB0CD / 0xB826 and turn it into hexdumps for uecapabilityparser |
| `f3cap.py`, `f3decode.py` | Record F3 + QSH trace (optionally across a modem restart) and decode them with `qdsp6m.qdb` |
| `extract_rfcard.py`, `dat_to_efs.py` | MBN → res/cmn in EFS layout; MBN-layout DAT → EFS layout |
| `res_roundtrip.py` | Parse the MBN's ELF/MCFG/Large-EFS items and check byte-exact round trips |
| `res_twca_routes.py` | Add combos with matched route rows from a donor card; `--ul-ca` also takes UL CA variants (findings §3) (helpers in `res_cht5cc.py`, `res_route_tables.py`, `res_target_summary.py`) |
| `five_g_pack.py` | The EN-DC / NR-CA combos of another phone's cards, with their routes, as one text file for `--endc-nrca-donor` |
| `res_mbn_v7.py` | Verify or rebuild the MBN v7 hash segment (only needed to feed a modified card to MBN-based parsers) |
| `res_subband.py` | Split B28 / n28 into 28A / 28B on a card that does not, from a donor card that does; `--28a-port` runs 28B through 28A's own parts on a board without a 28B duplexer, `--b20-port` receives it through B20's port |
| `rfnv_twin_cal.py`, `oem_nvbk_patch.py` | Calibration for the new sub-band paths, written into the static NV backup the modem restores at each start |
| `rffe_parse.py` | Compare a card's cmn RFFE device list with the phone's `rffe_scan.dat` |

## Credits

- [P1sec/QCSuper](https://github.com/P1sec/QCSuper): diag transport and EFS2 protocol.
- [fgsect/scat](https://github.com/fgsect/scat): QShrink4 (`qdsp6m.qdb`) format and the 0x99 / 0x9D layouts.
- [kismetwireless/kismet](https://github.com/kismetwireless/kismet) `capture_cell_diag`: the QSH-trace arm/disarm command layout and the warning that it latches.
- [jason-akw/qcom-rfcard-mbn-parser](https://github.com/jason-akw/qcom-rfcard-mbn-parser): RES decoder, used only to verify the modified cards (not included).
- [HandyMenny/uecapabilityparser](https://github.com/HandyMenny/uecapabilityparser): 0xB0CD decoding.
- [msm8916-mainline/qtestsign](https://github.com/msm8916-mainline/qtestsign): MBN hash segment layout.
- [reyzzxx/efira](https://github.com/reyzzxx/efira): `rffe_scan.dat` layout and EFS diag notes.

## License

GPL-3.0 (the tools import QCSuper, which is GPL-3.0). Use at your own risk. Changing what the modem advertises can affect regulatory compliance and network behaviour. You are responsible for what you do with your device.
