# Findings

Everything here was measured on one phone between 2026-12-14 and 2026-12-15:

| | |
|---|---|
| Device | OnePlus 13 (PJZ110 hardware running CPH2653 / OxygenOS 16.0.10.600 firmware) |
| SoC / modem | SM8750 "Pakala", `MPSS.DE.7.0-02698-PAKALA_GEN_PACK-1.105244.225` |
| Active RF card | 0542 (from the header of `/rfc/rffe_scan/rffe_scan.dat`) |
| Access | root (KernelSU), adb over USB |

Other phones, firmware builds and RF cards may behave differently.

## 1. Where the CA combo list comes from

The LTE CA combos the modem reports (log 0xB0CD) come from the RF card's RES data. The RF cards ship as `rf_config_XXXX_0_0.mbn` under `modem_pr/mcfg/configs/mcfg_ddr/rf/` in `modem.img`. The modem picks the card from the RF front-end devices it finds on the RFFE buses at boot. On this firmware each MBN is ELF32 + MBN v7, and its MCFG segment carries two Large-EFS items:

- `/rfc/XXXX_0_res.dat`: combos (RRC table), route tables, route descriptors.
- `/rfc/XXXX_0_cmn.dat`: common data, including the RFFE device list.

Neither file exists in the phone's EFS by default. `/rfc/` only holds `force_logical_device_share_check_for_tdd.dat` and `rffe_scan/`.

## 2. The EFS override, and why the first four attempts failed

| Attempt | Files in EFS `/rfc/` | Result after a modem-only restart |
|---|---|---|
| A | res only (stock, then "one combo removed") | ignored: still 132 combos |
| A' | res only, then a full cold boot | ignored |
| B | card 0552's res + cmn, renamed to 0542 | **no service on both SIMs, no 0xB0CD at all** |
| C | 0552 res + stock 0542 cmn | no service |
| D | modified 0542 res + stock 0542 cmn | no service |
| E | stock 0542 res + stock 0542 cmn, byte for byte from the MBN | no service |

The modem loads the override only when **both** res and cmn are present, which is why A was ignored and B–E were not. B–E all failed for the same reason, and the F3 messages only show the end of it. With a stock pair (E), the only lines that differ from a normal modem start are:

```
rfcommon_core.c:535  rfcommon_core_init(): rfc nv read failed.returning FALSE.
rfcommon_core.c:558  rfcommon_core_init(): rfc nv read failed.returning RFM_INIT_FAILURE_SW.
rfm.c:2970           rf_bandset_init - Failed. No bands provided.
rfm.c:1727           rfm_init: Failed RF initialization.
```

The cause is only visible in the QSH trace (section 4):

```
rfc_cmn_class.cpp:565   rfcard_data_init for CMW Card - (RFC HWID=542) (FSID=0) (BID=0)
rfc_cmn_class.cpp:2866  Read protobuf data from EFS file.
rfc_cmn_class.cpp:2886  dat file hash id:7.
rfc_cmn_class.cpp:2921  Parsing protobuf file/config=6691/16620556 bytes
rfc_cmn_class.cpp:2926  Error parsing protobuf data
rfc_cmn_class.cpp:590   rfc_read_nanopb_data-proto_cmn decode rf config mbn failed.
rfc_common_intf.cpp:405 rfcard_data_init: RFC Init failure. Common Class could not be initialized.
```

`16620556` is `0x00FD9C0C`, which is bytes 1–4 of the file we wrote (`07 0C 9C FD 00 00 …`).

### The EFS layout

| | Layout |
|---|---|
| Inside the MBN item | `07` `<meta:1>` `<raw_size:u32 LE>` `<zlib stream>` |
| What the EFS loader reads | `07` `<raw_size:u32 LE>` `<zlib stream>` |

Drop byte 1 and the modem accepts the file:

```
rfc_cmn_class.cpp:2866  Read protobuf data from EFS file.
rfc_cmn_class.cpp:2886  dat file hash id:7.
rfc_cmn_class.cpp:2921  Parsing protobuf file/config=26669/211916 bytes
rfc_cmw.cpp:1861        rfc_read_nanopb_data proto_res success
```

Byte 1 differs per card and per firmware build for res (39 distinct values over 43 cards). For cmn it is one constant per build (`0xA4` on 402, `0x0C` on 600). It looked like a keyed checksum, but the EFS loader never reads it, so it does not matter here. `tools/extract_rfcard.py` and `tools/dat_to_efs.py` drop it.

### Result

| Files in EFS `/rfc/` (EFS layout) | Service | 0xB0CD LTE combos |
|---|---|---|
| none (stock) | yes | 132 |
| stock 0542 res + cmn | yes | 132 |
| 0542 res + 21 Taiwan CA sub-variants (section 3) + stock cmn | yes | **153**, identical to the offline build |

The 153 entries survive a modem-only restart and a full cold boot. The first 132 entries are unchanged, NR-CA and EN-DC are untouched, and the RFFE scan is the same.

**What this does not prove yet:** that the network actually schedules the new combinations. The modem advertising them is necessary for that, but it is not enough.

## 3. Adding combos to RES (route tables)

RES is a schema-less protobuf. The parts that matter:

- **field 7** is the RRC table. Field 3 holds packed 50-byte LTE combo records and field 7 holds their count. `jason-akw/qcom-rfcard-mbn-parser` decodes this (used here for verification only; that repo has no license, so none of its code is included).
- **field 36 / 38 / 40 / 42 / 44** are the route tables for combos with **1 / 2 / 3 / 4 / 5 RRC band components**. The key is the component count, not the carrier count: `41C-28A-3A` is 4CC, but it has three components, so its route lives in field 40. Rows are uint16 route IDs terminated by `0x1fff` / `0x3fff`.
- **field 6** holds route nodes. Field 1 is 12-byte descriptors (field 2 is their count) and field 3 is 4-byte mappings, two uint16 descriptor indexes each (field 4 is their count). A route ID indexes the mapping table.
- The first descriptor of each mapping is a component signature:
  - uint16 `band*4+2` (has UL) or `band*4` (DL-only)
  - byte 2 is MIMO: `0x12` = 2Rx, `0x22` = 4Rx
  - uint16 at offset 6 is UL bandwidth and uint16 at offset 8 is DL bandwidth, both in 100 kHz units, so class C DL is 400

`tools/res_twca_routes.py` takes a base card and a donor card. For each target combo sub-variant in the donor it finds the route row whose multiset of component signatures matches exactly, refusing anything ambiguous. It then appends the needed descriptors, mappings, route rows and RRC records to the base card. The base card's own records, order and other sections are kept as they are. For 0542 + donor 0550 and six Taiwan targets (`8A-7A-7A-3A-3A`, `7A-7A-3A-3A-1A`, `41C-28A-3A`, `41C-3A-1A`, `7A-3C-1A`, `8A-3C-1A`), all 21 sub-variants matched uniquely. The result: descriptors 266→308, mappings 584→643, 13 new rows in field 40 and 8 in field 44.

The signature matching is a structural inference. The physical meaning of the rest of each descriptor (and of the second descriptor in each mapping) has not been confirmed. Donor descriptors are copied verbatim, so the new routes are the donor card's routes. The donor card's front-end differs slightly from this phone's (see `tools/rffe_parse.py` for comparing cmn device lists with `rffe_scan.dat`).

### UL CA variants

A combo's RRC records include variants with UL on two components (UL CA). None of them has a route row with its exact signature, because in a row only one component carries direction code 2. The other UL component keeps code 0 but has a non-zero UL bandwidth. The donor keeps one row for each UL band that can take the UL path: for UL on B28 and B7, one row has code 2 on B28 and another has code 2 on B7, and both have UL bandwidth on both bands.

Read UL presence from the UL bandwidth instead, and card 0550's 1,045 single-UL records still match exactly as before. Of its 184 UL CA records, 180 match exactly two rows, one per UL band on the UL path. The other 4 put UL twice on one band and match four rows. The stock China card 0542 has no UL CA record at all.

`res_twca_routes.py --ul-ca` takes such a variant with all of its rows, and only when they form this clean set: each matching row has exactly one code-2 component, on a UL band, and together they cover each UL band once. The RRC record goes in once. Without the flag, or when the rows are not clean, the build stops as before. With the flag, the original six targets give the same file (EFS layout `3d51723e…`).

The six B28 targets (`28A-7A-3A`, `28A-7A-1A`, `28A-3A-1A`, `28A-7A`, `28A-3A`, `28A-1A`) need this: card 0542 has no LTE CA with B28 at all. With the original six and donor 0550, the result is 132 → 184 LTE records, 14 of them UL CA with 28 rows. Neither the modem nor the network has seen this build yet.

## 4. Seeing why the modem rejects something: F3 and QSH trace

- The modem image ships its QShrink4 string database at `image/pakala/qdsp6m.qdb` in `modem.img`. It is a 64-byte header with magic `\x7fQDB`, followed by zlib-compressed text. `<Content>` maps F3 (0x99) hashes and `<MtraceContent>` maps QSH trace (0x9D) hashes. fgsect/scat's `load_qsr4_hash` documents the format.
- **F3**: `DIAG_EXT_MSG_CONFIG_F` (0x7D) sub-command 5 ("set all runtime masks") with `0xFFFFFFFF` turns everything on, and `0` turns it off. On this phone's userspace diag-router, sub-commands 2 and 3 return a different layout than scat expects, and sub 4 answers `BAD_LEN`. Sub 5 works.
- **QSH trace** is a separate plane: `0x4B` subsystem `0x44` command `0x9001`. The body is `u32 arg_count (=3+N)`, `u32 1`, `u32 1`, `u32 N`, then N × (`u16 client id`, `u16 level`) in ascending id order. The reply is `4B 44 01 90 <u32 status>`, where 0 means accepted, and N = 0 disarms. The layout comes from kismetwireless/kismet `capture_cell_diag/diag_config.c`. On this modem:
  - any list containing id 0 is refused
  - ids 1–127 at level `0xFFFF` are accepted
  - arming one id at a time and decoding the tags shows **RF is client 0x49**
- **Warning:** arming *all* QSH clients and then restarting the modem made it crash-loop immediately (`nb1_ml1_gm` / `nr5g_ml1_tick` fatal errors, 9 times). Arming only 0x49 was fine. Disconnecting the diag client (`diag_socket_log -k`) cleared the arm.

## 5. Modem-only restart

`/sys/class/remoteproc/<4080000.remoteproc-mss>/state`: write `stop`, then `start`. The phone, Wi-Fi and USB adb stay up, and both SIMs are back in service about 20 s later.

**The kernel counts `start` writes.** A `start` while the modem is already up, or while SSR is bringing it back after a crash, increments the count, and each `stop` only decrements it. An older script wrote `start` five times during a crash loop, after which a single `stop` did nothing. `tools/mss_restart.sh` writes `stop` until the state is really `offline`, then writes `start` exactly once.

## 6. EFS write notes

- The EFS2 sync status (`SYNC_GET_STATUS`) always answered 0 on this modem. Confirm the flush with the kernel's `rmt_storage … Done Write … /boot/modem_fs1|2` line instead. `tools/efs_rw.py` does this.
- Early after boot, the diag channel carries a lot of unsolicited traffic (opcode 0x9E), which can make QCSuper match the wrong response. Retry if a first EFS call fails.
