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
- **field 6** holds route nodes. Field 1 is 12-byte descriptors (10 on SM8975, see «SM8975» below; field 2 is their count) and field 3 is 4-byte mappings, two uint16 descriptor indexes each (field 4 is their count). A route ID indexes the mapping table.
- The first descriptor of each mapping is a component signature:
  - uint16 `band*4+2` (has UL) or `band*4` (DL-only)
  - byte 2 is MIMO: `0x12` = 2Rx, `0x22` = 4Rx
  - uint16 at offset 6 is UL bandwidth and uint16 at offset 8 is DL bandwidth, both in 100 kHz units, so class C DL is 400

`tools/res_twca_routes.py` takes a base card and a donor card. For each target combo sub-variant in the donor it finds the route row whose multiset of component signatures matches exactly, refusing anything ambiguous. It then appends the needed descriptors, mappings, route rows and RRC records to the base card. The base card's own records, order and other sections are kept as they are. For 0542 + donor 0550 and six Taiwan targets (`8A-7A-7A-3A-3A`, `7A-7A-3A-3A-1A`, `41C-28A-3A`, `41C-3A-1A`, `7A-3C-1A`, `8A-3C-1A`), all 21 sub-variants matched uniquely. The result: descriptors 266→308, mappings 584→643, 13 new rows in field 40 and 8 in field 44.

The signature matching is a structural inference. The physical meaning of the rest of each descriptor (and of the second descriptor in each mapping) has not been confirmed. Donor descriptors are copied verbatim, so the new routes are the donor card's routes. The donor card's front-end differs slightly from this phone's (see `tools/rffe_parse.py` for comparing cmn device lists with `rffe_scan.dat`).

### UL CA variants

A combo's RRC records include variants with UL on two components (UL CA). None of them has a route row with its exact signature, because in a row only one component carries direction code 2. The other UL component keeps code 0 but has a non-zero UL bandwidth. The donor keeps one row for each UL band that can take the UL path: for UL on B28 and B7, one row has code 2 on B28 and another has code 2 on B7, and both have UL bandwidth on both bands.

Read UL presence from the UL bandwidth instead, and card 0550's 1,045 single-UL records still match exactly as before. Of its 184 UL CA records, 180 match exactly two rows, one per UL band on the UL path. The other 4 put UL twice on one band and match four rows. The stock China card 0542 has no UL CA record at all.

`res_twca_routes.py --ul-ca` takes such a variant with all of its rows, and only when they form this clean set: each matching row has exactly one code-2 component, on a UL band, and together they cover each UL band once. The RRC record goes in once. Without the flag, or when the rows are not clean, those sub-variants are left out.

The six B28 targets (`28A-7A-3A`, `28A-7A-1A`, `28A-3A-1A`, `28A-7A`, `28A-3A`, `28A-1A`) need this: card 0542 has no LTE CA with B28 at all. With the original six and donor 0550, the result is 132 → 184 LTE records, 14 of them UL CA with 28 rows. On the phone this build (appended, `3af7c3ab…`) crash-looped the modem; see the next section.

### Route tables must stay in band order

The modem does not scan a route table: it binary-searches it. In the RF QSH trace the "resources LUT" of `rfc_ca_search_mc_bg_entry` is exactly field 5's table for that many band groups (`there are 76 entries for 2 BGs` = the 76 rows of field 38 in the B28 build), `bg_info_idx` is a field 6.1 descriptor index, and `rfc_ca_bg_entries_binary_search` probes it as a lower bound with `mid = (lo + hi) / 2`:

```
B3+B7  probes 38, 19, 9, 14, 17, 18  → row 18   (same as a simulation on the band key)
B7+B3  probes 38, 19, 29, 34, 36, 37 → row 38
```

The sort key is the band of each component in row order. All 43 stock cards on this firmware have zero inversions on that key in every table (field 36–44), including 983 rows in card 0550's field 40.

The first builds appended new rows at the end. Out of order, none of them could be found: with B28 targets FET configured 28A-7A-3A, the RF allocation failed and TRM took the modem down every ~50 s (`trm_rf_alloc.cpp:1696:RF alloc returned FALSE for bands: 0x0 0x0 0x8000044`, bits 2/6/27 = B3/B7/B28). The original six had the same problem (`3d51723e…`); the networks had apparently not configured any of them yet.

`res_twca_routes.py` now inserts each row after the rows with an equal key, checks that every table stays in order and that a simulated lower-bound search finds every target row. Those sorted builds (the original six `a175d7cb…`, the B28 build `bc9fcb65…`, donor 0552 `e9350c4a…`) still copied the donor's second index; see the next two sections.

### The second index selects a single-radio resource

A field 6.3 mapping is `(bg_info_idx, sr_rsrc_idx)`. The trace pairs match the mapping table (`bg_info_idx 25 → sr_rsrc_idx[0] 96` is mapping 223 `(25, 96)`; `(134, 16)`, `(135, 25)`, `(15, 68)`, `(60, 61)` likewise). The second index is not a descriptor index. In the observed allocations LTE reads field 5.31 and NR reads field 5.61; the table is selected by technology and receive form, so the largest second index over all mappings is not a useful bound for either table. Seventeen of the 43 stock cards disprove the earlier claim that this maximum always equals the 5.31 count minus one:

```
0650 0700 0701 0702 0703 0704 0800 0801 0802
0841 0842 0843 0860 0861 0862 0950 0951
```

Fields 5.31 and 5.61 have the same nesting: an outer field 1 message, whose field 1 contains packed varints. Every one of the 8,422 field-5.31 and 7,347 field-5.61 entries across the 43 cards has exactly 18 values. The trace establishes the positions below; it does not establish all of the remaining field names.

```
v[0], v[1]       small enum/mask values, exact meaning open
v[2], v[4]       RX0, RX1 sig_path, low byte
v[6], v[8]       RX2, RX3 sig_path, low byte
v[10], v[12]     TX0, TX1 sig_path, low byte
v[3,5,7,9,11,13] the high byte of the sig_path before it; 255, 255 is an unused slot (see "A sig_path is two bytes")
v[14], v[15]     always 255
v[16], v[17]     mode/tail values; v[17] is only 30 or 31, exact meaning open
```

For example, stock 0542's B3 4RX resource and the NR n78 resource at the same numeric index in the other table decode as follows:

```
5.31[42] = [67,51,36,0,39,0,42,0,44,0,45,0,46,0,255,255,74,30]
           → B3 RX 36/39/42/44, TX 45/46 in the RF trace

5.31[68] = [244,243,42,0,44,0,255,255,255,255,46,0,255,255,255,255,74,30]
           → B3 2RX 42/44, TX 46; devices 2/3/12 in the RF trace

5.61[16] = [135,85,136,0,137,0,138,0,139,0,141,0,255,255,255,255,83,30]
           → NR n78 RX 136/137/138/139, TX 141 in the RF trace
```

The binary search described above searches the route rows. After a mapping matches, `sr_rsrc_idx` directly indexes the resource table; there is no second binary search within 5.31 or 5.61. Appending resources and updating 5.32 therefore does not introduce a sort-order constraint. All 43 stock cards have zero band-order inversions over 17,208 route rows.

### A sig_path is two bytes

Found on 2026-12-18. A resource's slots are pairs, the path's low byte and then its high byte. 0542's 201 paths end
at 220, so on it the second value is always 0, and it was taken for a value that goes with the path. It is not: read
as `low + 256 * high`, every one of 0305's 2,663 used slots (OnePlus 15, China, 418 paths up to 970, 352 of them above
255) is a path of its cmn; the low byte alone is one for 1,965. 26 of the OnePlus 13 firmware's 43 cards have paths
above 255 too, 61 of the OnePlus 15's 64, 13 of the 15R's 20 and all of the 16's. A slot of `255, 0` is path 255, not
an empty one.

What that did. The translators voted "donor path → base path" by the low byte and then wrote the high byte most often
seen with that low byte anywhere on the base card. On 0305 n41 transmits on 316 (`60, 1`) and B8 receives on 60
(`60, 0`), which is seen more often: a translated n41 resource came out with B8's receive path for its TX. n79's first
receive path 490 (`234, 1`) came out as 234, B3's transmit path. The merged build of 0305 held 1,093 such slots
without `myron-5g.txt` and 1,140 with it; of the NR-CA records of n28 / n41 / n79 alone, 61 and 90 look-ups ended on
such a row. The cmn checks (LNA inputs, switch states, tracker outputs) looked up the low byte as well, another path
or none, so they saw nothing. A China OnePlus 15 on China Mobile SA would not connect on n41 with the pack, and its
modem crashed five times after the write; without the pack it did neither, with the same defect in the build.

0305's own transmit side, for the record: n41 has three path groups (294 / 298 / 302 / 306 with TX 316; 295 / 299 /
303 / 307 with TX 316 or 319; 918 / 875 / 922 / 881 with TX 882). 316 and 882 run through PA 112.0 and tracker output
111.0, 319 through PA 112.1 and 111.1. n79 transmits on 496 (111.0), n28 on 106 (111.1). Its rows put n41 on 316
next to n28 and on 319 next to n79: two uplinks, two outputs, every time. So the card has two n41 transmit paths on
two transmit devices; "one n41 TX path", said of it on 12/18 for the power class rule, was wrong.

`slot_path` / `slot_used` (`res_endc.py`, `res_twca_routes.py`) and `slotPath` in RFCard Studio now read both bytes
everywhere, and the vote table is keyed by the whole donor path. Results: 0305 merged 1097 → 1439 LTE CA before the
next rule, 510 → 588 EN-DC, 1060 → 1561 NR-CA; no slot of another band's path is left, and RFCard Studio's check
(`receiverClashes`) fails a build that has one.

**Two bands that transmit, by the TX path and not by the descriptor.** The tracker rule of 12/17 asked whether both
components carry direction code 2. In an NR-CA or LTE CA row with two uplinks only the first does; the other has code
0, an uplink bandwidth and a TX path. The rule now holds for any two bands whose resources have TX paths, and the LTE
translator has it too (`tracker_ports`). With the pack, 0305's n41 + n79 + n28 row had n41 on 882 and n79 on 496,
both output 111.0; it now takes 319. On 0542 the build that ran until 12/18 had 62 LTE rows with two bands on one
output, ten of them B1 + B3 + B8 with B3 on 45 and B8 on 66, both output 1 (rfm device 13): the bands of the four
`trm_rf_alloc.cpp:1696 ... 0x0 0x0 0x85` crashes of 12/17 that had no explanation. Not confirmed on air. 0542 merged:
783 → 761 LTE CA; with the pack 2025 → 1998 NR-CA, 25 of those 27 from the path fix (a donor path above 255 had been
given the mapping of another path with its low byte) and 2 from this rule. 0305 merged: 1439 → 1307 LTE CA, 1561 →
1500 NR-CA, with the pack 631 EN-DC and 1690 NR-CA.

Checked: OnePlus 13 (43 cards, 1,892 builds), OnePlus 15 (61 cards, 3,782 builds), 15R (20 cards, 420 builds) and 16
(10 cards, 100 builds), no failures; the Python builds of the samples match RFCard Studio's byte for byte. Nothing of
it has been on a OnePlus 15.

### Picking the base card's resources for a donor row

The earlier generator copied the donor's second index as if it were a descriptor index: with B28 + UL CA, 68 of 101 new mappings pointed past 0542's 148 entries. A donor's 5.31 entry cannot be copied either, because it names the donor's own sig_paths.

What the RF trace shows about devices matters here. On 0542, B3 RX 36/39/42/44 are devices 0/1/2/3 and 41/43 are 10/11; B7 56/59 are devices 0/1 and 55/58 are 8/9; B8 63/64 are devices 0/1 too. Low and mid bands can share a device (the stock rows put B8 63/64 next to B3 36/39/42/44), but the stock rows never put two mid bands on the same one: with B1 and B3 together, one takes the 15/35 group and the other the 16/36 group, and any row with B7 keeps B1/B3 at 2RX. So a choice made one mapping at a time, without the rest of the row, can put B7 56/59 next to B3 36/39/42/44 on devices 0/1. A sig_path conflict check does not see that.

`res_twca_routes.py` now translates the donor row instead (`ResourceTranslator`):

- **Votes.** For every descriptor both cards route, base and donor resources with the same first/tail values and the same used slots are aligned slot by slot; each aligned pair is a vote "donor path → base path" for that band.
- **Candidates.** For each component, every base resource of the same band and shape (RX count, TX count). When none agrees with the votes in every slot, a new resource with the top-voted paths (the donor's other values kept) is offered and appended to 5.31 if picked, with 5.32 updated.
- **Row choice.** The combination with the fewest mid/high-band path pairs the base never routes together, then the fewest such pairs overall plus vote mismatches, then the most top-vote and first/tail matches. Paths of different bands in a row must not repeat.
- **LNA inputs.** The base card's cmn names, for every sig_path, the devices along it (field 1.31 lists the paths, field 1.44 has one entry per path; type 13 is the transceiver, with device and port). Two bands in one row must not use the same transceiver LNA input. On 0542, B3 36 and B7 56 are both transceiver 70 port 8 (the RF trace's device 0), B8 63 is port 1; none of its stock rows puts two bands on one input. Cards with wideband LNAs (0550, 0680) do share some (about one pair in ten), so this is 0542's own rule, read from its own cmn.
- **Acceptance.** A row is taken only when every donor path has a base counterpart, no LNA input is shared, and every path pair between two bands that are not low bands (< 1 GHz) is one the base's own rows show together. Otherwise the sub-variant is left out and listed in summary.json; the rest is built.

Checked on the 43 rows both cards carry with identical descriptors: 39 come out exactly as 0542 routes them, 3 differ only in using one TX where 0542 uses two, 1 cannot be translated.

With base 0542 and donor 0550 (0551 and 0552 give the same file), the twelve targets with `--ul-ca` give 132 → 146 LTE combos, 14 records (4 UL CA): 28A-3A-1A (5), 28A-3A (3), 28A-1A (3), 8A-3C-1A (3). It appends 7 descriptors, 7 mappings and one 5.31 entry, B28 DL-only on 0542's paths 73/74 (`[245,244,73,0,74,0,255…,135,31]`). EFS layout `f9d55cb8…`. Donor 0850 gives 162 combos (30 records, with 41C-28A-3A and 41C-3A-1A; EFS `f218c1d7…`); its RF front end matches the phone's in 8 of 21 devices against 19 for 0552, which matters less now that the resources are the base card's own. The 0850 build ran on the phone without a modem crash (2026-12-15); the 0550/0552 one has not been on the phone yet.

Left out with either donor: everything with B7. B7 with four antennas needs paths 0542 does not have; B7 at 2RX next to B3 or B1 at 4RX is a pairing 0542 never routes.

**Separate LNA inputs are not enough.** One build accepted a mid/high-band pairing the base never routes whenever the cmn showed the LNA inputs apart. From donor 0850 it took 28A-7A-3A with B28 as PCell (B3 on 35/38/41/43, B7 on 56/59). FET configured it within seconds and the modem crash-looped every ~45 s with `trm_rf_alloc.cpp:1696:RF alloc returned FALSE for bands: 0x0 0x0 0x8000044`; the same build from donor 0552 had no B28-PCell sub-variant of it and stayed up. What the LNA view misses: 0542's sig_paths 35 and 150 (and 36/151, B1's 15/147, 16/148) run through exactly the same devices in the cmn, yet the stock rows use the 150 group only next to a high band (B41), and the donor does the same next to B7 (its 228–242 group). The path number carries a front-end state the device chain does not show. The votes cannot tell 35 from 150 (the two cards use them differently in the rows they share), so B7 pairings stay out until that state is read from the cmn.

**What the path number hides is a switch state.** Each device in a path's cmn chain (field 1.44) carries a setting after its type, device and port. For the antenna switch on the first antenna (0542: type 1, device 61, port 10) that setting is 00 on B1/B3's usual paths (15/16, 35/36), 03 on their second set (147–152) and on B41's 153–155, and 0b on B7's 55/56. The stock rows never mix settings on that port: B1/B3 sit at 00 together, move to 03 together next to B41, and are simply absent from it next to B7, where they keep to their third and fourth antenna (41–44, 21–24) at 2RX. So on 0542 B7 at 2RX leaves B3 and B1 two antennas, and B7 itself has no path for a third and fourth. The same field's first element holds the receive chain (36 and 56: 0x16, the trace's device 0; 38 and 58: 0x08, device 9), finer than the LNA input, which 38 and 39 share. These rules do not carry across cards (device numbers are per card, and cards with wideband front ends share chains and LNA inputs), so they are read from the base card's own rows.

### Lowered MIMO (`--lower-mimo`)

The donors have no sub-variant small enough for 0542's B7: theirs are B7 at four antennas, or B7 at two next to B3/B1 at four. With `--lower-mimo`, a sub-variant the base cannot route is tried with the fewest mid/high-band components taken at 2RX: each takes one of the base's own 2RX resources, the row passes the same checks as any other (so every B7 row is one of the four B7 pairings stock 0542 has, plus low bands), the descriptor's MIMO byte becomes 0x12 and the RRC record's `dl_ant` 3 → 2 (class C 8 → 6). Records of one combo that differ in MIMO differ in those bytes only (0542, 0550, 0850), and 2RX/4RX descriptor twins differ in byte 2 only. UL CA sub-variants are not lowered. A new 5.31 entry puts after each sig_path the value the base's own resources put there (always 0 on 0542; the donors use 1 and 2).

With the twelve targets and `--ul-ca --lower-mimo`: donor 0550/0552 gives 160 LTE combos (14 lowered records; EFS `159f2ed3…`), donor 0850 172 (10 lowered; `92cdf39b…`), adding 28A-7A, 28A-7A-3A, 28A-7A-1A and 8A-7A-7A-3A-3A with every band at two layers (and, from 055x, 41C-28A-3A and 41C-3A-1A with one band lowered). 7A-3C-1A and 7A-7A-3A-3A-1A stay out: next to B7, B3 and B1 would both need the third and fourth antenna. The 0850 one ran on the phone without a modem crash (2026-12-15 22:29); off by default.

### Receive chain groups: why B7 + B3 + B1 does not fit 0542

The receive chain byte sorts 0542's mid/high-band paths into three groups: a (0x15, 0x08, 0x0e, 0x01: four antennas), b (0x16, 0x09, 0x0f, 0x02: four antennas) and c (0x14, 0x07: the first two antennas only). In all 131 stock rows a group serves one mid/high band at a time, and every row with three mid/high bands takes exactly one of each (B3 on b, B1 on a, B41 on c, for example); a group behaves like a receiver with one local oscillator. B7 has paths in a and b only, on the first two antennas, with the first-antenna switch at 0b. A second band then has the other full group's third and fourth antenna; a third would need group c, which only reaches the first two antennas, where its switch state (03) is not B7's. So no combo of B7 with two more mid/high bands can be routed on 0542, not even 1A-3A-7A: 7A-3C-1A and 7A-7A-3A-3A-1A are out of reach by editing RES.

The international card does route them because its group c is complete (chain bytes 0x0d and 0x00 on the third and fourth antenna, which no 054x cmn defines) and its front end is wired differently (B3's first antenna is transceiver 70 port 5 for all three groups, against 69/7, 70/8 and 71/9 on 0542; it also has a transceiver 74). Its 7A-3C-1A puts B7 on b's first two antennas, B1 on all of a and B3 on all of c. Doing the same on the China hardware would mean new sig_path definitions in cmn for chains the files do not show it has.

The RF trace also shows how a route row is matched after the band search: `compare_ra_entry_with_req` compares, per component, band, UL and DL layers, TX bandwidth and class, RX bandwidth class, PCell flag and technology against the descriptor (`have/need`). A configuration the network sets up needs a row whose descriptors meet it.


### EN-DC (`res_endc.py`, `--endc`)

With n78 on air, all three Taiwan networks schedule EN-DC almost every time (telecom-watch's record of what the phone was actually given, 2026-12-15/16), so LTE combos added alone rarely get used. Stock 0542 has 64 EN-DC combos; within the Taiwan bands it has none that put B7 or B28 next to another LTE band under n78 (28A-3A+n78A, 41C-3A+n78A and so on), which the international card 0552 has.

- **Tables.** RES field 5 holds the EN-DC route tables in the LTE format: field 100 / 102 / 104 / 106 for 2 / 3 / 4 / 5 band components, LTE components first (NR-CA is 68 / 70 / 72 / 74 / 76). They are ordered by the number of NR components first, then the band of each component (10,909 rows on 36 stock cards, no inversion; band order alone has one inversion in 102 and 104 on every card).
- **Descriptors.** Byte 2: technology in bits 0–2 (2 = LTE, 7 = NR), RX layers in bits 3–7 (0x12 = LTE 2RX, 0x22 = LTE 4RX, 0x0f = NR 1RX; see «myron as the base card»). Byte 3 is `(DL carriers << 3) | n`; byte 4 is 0x01 on an EN-DC NR component and has bit 0x10 for contiguous NR carriers; bytes 10/11 are the UL/DL class (1 = A, 3 = C, 4 = D).
- **Resources.** An LTE component's second index reads 5.31, an NR one 5.61 (same 18-value format). Contiguous NR carriers read 5.65 (two 5.61 indexes) or 5.66 (three); not built.
- **RRC.** Field 7.1 NR band groups (12-byte bit fields, shared with NR-CA), 7.5 references (index tuple row, property), 7.9 their count, 7.14 the index tuples in one segment per component count with 7.15 each segment's first entry, 7.16 12-byte properties. All 64 EN-DC records of stock 0542 match exactly one route row on (technology, band, UL bandwidth, RX layers, DL bandwidth). Two property fields are card-specific indexes: `env_mode_mask_idx` / `env_mode_subset_mask_idx` point into 7.77 (64-byte masks, 42 on 0542 and 243 on 0552), so a new record takes them from the most similar stock record.
- **cmn.** Field 1.43 lists the (technology, band) each sig_path serves: 8 = LTE, 0x13 = NR. n1 and n3 share B1's and B3's paths and receive chains; n78 has its own chains (136-139 on 0542) and its own antenna switch. On stock 0542, no row of any table puts two bands on one receive chain or LNA input.
- **Translation.** On the 48 EN-DC rows 0542 and 0552 share, the first two and last two resource values are identical on both cards; only the sig_paths differ. So a donor resource keeps those values and gets its paths translated by votes (EN-DC rows first: B41's two path sets tie in LTE rows). The result must use a receive set and a transmit set the base's own rows use, with as many receive paths as the descriptor has layers (card 0850 routes 238 "4RX" descriptors on two paths; 0542, 0550 and 0552 never do). Rows are checked against the base cmn (receive chain, LNA input, antenna switch ports the stock rows never set two ways) and, for LTE mid/high-band pairs and LTE with n1/n3, against stock pairs. With `--lower-mimo` an LTE mid/high-band component may take one of the base's own 2RX resources (B7).

Base 0542 with the twelve LTE targets, `--ul-ca --lower-mimo --endc`: donor 0550 or 0552 gives 191 EN-DC combos (64 + 127, 60 lowered; EFS `693e46ae…`), donor 0850 gives 157 (64 + 93; EFS `23f84ce0…`). The 0850 one ran on the phone without trouble (2026-12-16).

### Several donors, and the UL QAM index

`res_twca_routes.py` takes more than one donor card: each adds only the sub-variants the ones before it did not give. Every donor is translated against the base card as shipped, never against what an earlier donor added. Where two donors route the same descriptors, the first one's row stays, since the modem matches a configuration on the descriptors.

Byte 6 of a record component with UL is an index of the card's own. 0542 and 0850 write 1 on every class A UL and 3 on class C; 055x and 068x write 2 and 5. Earlier builds copied it, so a build from 0550 or 0552 named 0542 indexes that no 0542 record uses, and one sub-variant from 0552 and 0850 looked like two (17 of the 51 they give together). Donor records now take the base card's index. Builds from 0850 are unchanged; those from 0550 and 0552 differ in that byte only.

Base 0542, twelve targets, `--ul-ca --lower-mimo --endc`, donors 0850 0851 0852 0552 0550 0551 0682 0680 0681: 186 LTE combos (40 from 0850, 11 from 0552, 3 from 0680) and 238 EN-DC (93 from 0850, 9 from 0852, 55 from 0552, 16 from 0682, 1 from 0680), EFS `d9f3f2d9…`. It holds every record of the 0850 build with the same routes. It ran on the phone without trouble (2026-12-16); which of the new combos the networks schedule has not been checked. Some of its rows put two bands on one receiver (see «Receivers» below); without them it is 184 / 199, `71280619…`. Singles with the new index: 0550 `4c1302fa…`, 0850 `23f84ce0…` as before.

### Receivers: the first two resource values (2026-12-16)

The receive chain groups above are also written in every resource. v[0] and v[1] of a 5.31 / 5.61 entry name the
receivers it holds, one per hex digit, 0xF for none: B3 4RX on 0542 is `67, 51` (0x43, 0x33: receivers 4 and 3, and
3), a 2RX resource `243, 243` (0xF3, 0xF3). All cards of SM8750, SM8850 and SM8975 use the same pairs, in three
groups: 4RX 0x34/0x43 + 0x33, 0x56/0x65 + 0x44, 0x78/0x87 + 0x55, and 2RX 0xF3/0xF4 + 0xF3, 0xF5/0xF6 + 0xF4,
0xF7/0xF8 + 0xF5 (SM8975 adds 0x43 + 0xF3 and 0x65 + 0xF4).

| Stock rows (137 cards: 43 SM8750, 84 SM8850, 10 SM8975) | Rows | Two bands on one receiver |
|---|---|---|
| LTE CA (36–44) | 96,125 | 0 |
| EN-DC (100–106) | 63,189 | 0 |
| NR-CA (68–76) | 58,530 | 0 |

Correction (same evening): the first count gave 199 EN-DC and 1,082 NR-CA rows "of the card's own" (0542: B3 4RX
`67, 51` next to n78 4RX `67, 51` on paths 214/215/206/207). Those were the analysis script's: it read every NR
component's second index in 5.61, but a component spanning contiguous NR carriers indexes 5.65 / 5.66 (the
generator's `res_endc.Card` already does this). Read that way, no stock row of any kind puts two bands on one
receiver, and `shared_receivers` is empty on every card.

The sig_paths do not show it: on 0542 B1 2RX [148, 19] and B41 2RX [153, 93] both hold 0xF3, on paths that never
meet, so the path-pair and LNA checks let such rows through. Lowering made most of them: a lowered component took any
of the base's 2RX resources, whatever receiver it held.

RFCard Studio 1.2.2 built 0542 with every combo of 36 donors (797 LTE CA, 500 EN-DC); 69 of its LTE CA rows and 103
of its EN-DC rows put two bands on one receiver. Written to the phone at 15:51, the modem crash-looped as soon as the
networks used some of them (persist_log stamp.db, `ModemReason`):

```
16:45:33–16:48:31  9 x  trm_rf_alloc.cpp:1696:RF alloc returned FALSE for bands: 0x20000 0x40000000 0x4
17:03:33              rf_nr5g_scout_cfg.c:1287:Assertion (req_cfg_p->is_active == FALSE) failed. slot ... already taken (phys_path_p ... rfm_dev 12)
17:07:18              trm_rf_alloc.cpp:1696:RF alloc returned FALSE for bands: 0x0 0x100 0x5
```

The band mask is three words, high to low, bit n − 1 for LTE band n: `0x0 0x100 0x5` is B1 + B3 + B41 (the build
had B1 4RX `67, 51` with B41 2RX `243, 243` in one row), and the 2026-12-15 `0x0 0x0 0x8000044` is B3 + B7 + B28.
The upper bits of `0x20000 0x40000000 0x4` (62 and 81) are not LTE bands and were not decoded. The NR assertion was
first read as the same clash on the NR side; it came back on 1.2.4, which has no such row (see «The NR slot
assertion» below), so its cause is open.

`res_twca_routes.py` and `res_endc.py` now refuse a row where two bands hold one receiver unless the base card's own
rows pair those two resources (`resource_receivers`). Base 0542 with every combo of the same 36 donors: 783 LTE CA,
425 EN-DC; the twelve targets with the nine donors above: 184 / 199 (was 186 / 238). RFCard Studio 1.2.4, written to
the phone at 17:31.

### What the receivers are: RX PLLs and their receive chains (2026-12-16, evening)

The firmware calls RES's route side a PLL selection table: `rfc_populate_mc_pll_sel_lut_from_efs_dat` loads it, the
row search is `rfc_ca_pll_sel_entries_binary_search`, and TRM prints every allocated path as (rfm device, sig_path,
antenna switch path, PLL, NB) (`trm_rf_alloc.cpp::scouting … dev, sigpath, ant_switch_path, ant_num, pll, nb`; TRM
is QSH client 0x36). Read against that:

- **v[0]** has one hex digit per receive pair: the low digit for RX0/RX1 (v[2], v[4]), the high one for RX2/RX3
  (v[6], v[8]), 0xF for none. Digit d is rfm devices 2(d − 3) and 2(d − 3) + 1: 3 → 0/1, 4 → 2/3, … 8 → 10/11.
- **v[1]** has one digit per pair too: the RX PLL that tunes it, p → PLL p − 3. It always equals 3 + (d − 3) // 2
  (90,459 of 90,459 pairs on the 137 cards), so v[1] repeats v[0]: devices 0–3 hang off PLL 0, 4–7 off PLL 1 and
  8–11 off PLL 2. A 4RX resource uses both pairs of one PLL; 0x34 and 0x43 only swap which pair takes RX0/RX1.
- Transmit is not in v[0]/v[1]: LTE TX was rfm device 13 on PLL 4 and NR TX device 12 on PLL 3 in every trace.

Trace evidence (QSH, stock 0542 on 2026-12-15 13:31 and RFCard Studio 1.2.4 on 2026-12-16 18:07–18:17; raw captures
and excerpts in `receiver-analysis-20261216/qsh-20261216/`):

| Resource | v[0] / v[1] | RX paths | Trace: rfm device, PLL |
|---|---|---|---|
| 0542 5.31[16], B3 4RX (`sr_rsrc_idx` 16) | 0x43 / 0x33 | 36 39 42 44 | 0 1 2 3, PLL 0 |
| 0542 5.31[3], B8 2RX (`sr_rsrc_idx` 3, both days) | 0xF5 / 0xF4 | 63 64 | 4 5, PLL 1 |
| 1.2.4 5.31[44], B7 2RX (`sr_rsrc_idx` 44) | 0xF3 / 0xF3 | 56 59 | 0 1 |
| 1.2.4 5.31[74], B3 2RX (`sr_rsrc_idx` 74) | 0xF8 / 0xF5 | 41 43 | 10 11 |
| B8 2RX with TX 66 | 0xF3 / 0xF3 | 63 64 | 0 1, PLL 0 |
| n1 4RX | 0x56 or 0x65 / 0x44 | 16 19 22 24 | 4 5 6 7, PLL 1 |
| n78 4RX | 0x87 / 0x55 | 136 137 138 139 | 8 9 10 11, PLL 2 |

The first four are identified by `sr_rsrc_idx` in the RF trace (devices from TRM on 2026-12-15, from the LTE
scouting lines on 2026-12-16); the last three only by sig_path in the TRM trace, which also prints the PLL. The 1.2.4
capture held two configurations: B8 (UL) + n1 + n78 on PLL 0, 1 and 2, and LTE 8A-7A-7A-3A-3A with both B7 carriers on
one resource (PLL 0), both B3 carriers on one (PLL 2) and B8 on PLL 1. One RX PLL is one local oscillator, so it can
tune one band at a time; that is the rule the stock rows follow:

- Two different bands never share a PLL: 0 of 217,844 stock rows (table above).
- Two carriers of one band either share the whole resource (same PLL and pair: 23,443 LTE pairs) or use another PLL
  and pair (10,942); never the same PLL with another pair. A contiguous NR component's resources (5.65 / 5.66) are on
  different PLLs in all 4,312 such components.
- So a row has at most three bands, LTE and NR together: the most any stock row has on all 137 cards.

It may also explain «Separate LNA inputs are not enough» without the switch-state reading, but only as an inference:
0542's only B28 resources with UL (paths 73/74, TX 77) are on PLL 0, and so is B7 [56, 59], so 28A-7A-3A with B28 as
PCell and B7 on 56/59 clashes unless B28 took a new resource. That build (2026-12-15 21:44) was not kept; rebuilding
from the nearest commit (fb81c81, donor 0850, `--ul-ca`) gives 5 LTE CA rows with a PLL clash but not that one. On
1.2.2 (69 LTE CA and 101 EN-DC rows with a clash, counted with 5.65 / 5.66 read correctly), 17:07's bands B1 + B3 +
B41 are those of two clash rows (B3 UL + B1 + B41, B1 UL + B3 + B41), and B3, the one LTE band in 16:45's mask, is in
63 of them.

The other per-path checks are not universal. Stock rows that give two bands one sig_path, one LNA input or one
receive chain byte (cmn) exist on 61, 90 and 24 of the 137 cards (LTE CA; wideband front ends), and rows that set one
switch port to two settings on 131 cards. Stock 0542 has none of the first three, and the last only on switch 62
port 3 (B1/B3 at 04 next to B40/B41 at 07/0d: 47 LTE CA and 20 EN-DC rows); its first-antenna switch, 61 port 10,
is never set two ways. So these stay rules read from the base card's own rows.

The other resource values, as far as they go:

- **v[16]**: the low five bits are a band group, the same on every card: 7 for low bands (B5, B8, B28, n28), 5 for
  B20, 10 or 14 for B1, B3, B7, B38, n1 and n3, 16 or 19 for B40, B41, B42, n41, n77, n78 and n79; a few cards add
  32. B7 and B41 overlap in frequency but not in group, so it reads as the transceiver's band group, not the
  frequency (inference). The top two bits are open.
- **v[17]** is 31 whenever v[16]'s top bits are 0 (5,221 of 5,221) and also on 2,380 others; open.
- **v[3, 5, … 13]**, the value after each sig_path: 0 (166,864), 1 (46,820), 2 (4,347), 3 (1,022); the same for one
  path of one card in 20,681 of 22,979 cases. Open.
- The 16:45 band mask: SIM 1 was then on another operator's B3 cell (EARFCN 1750) whose stamp counters show NR n1 and
  n28, so bits 62 and 81 may be NR bands in TRM's mask (not confirmed).

### The NR slot assertion

`rf_nr5g_scout_cfg.c:1287 … slot already taken (phys_path_p … rfm_dev 12)` happened at 17:03 on 1.2.2 and again at
18:16:50 on 1.2.4, during the capture above (a 60 MB download on the cellular interface). stamp.db has no other
since 2026-11-26. Device 12 is NR TX. Just before it, LTE ran 8A-7A-7A-3A-3A on all three RX PLLs and NR scouted n78
on devices 8/9 (PLL 2's group) receive-only; the trace stops 4 s before the crash. 1.2.4 has no row with a PLL clash,
and its transmit use is that of the stock rows (an UL component has one TX path; stock EN-DC never pairs LTE with
two TX paths and NR with one, and 1.2.4 does not either). Stock 0542 has three-band LTE CA rows too (29 records, such
as 41A-8A-3A), so three busy PLLs alone are not new. Cause open.

### Generator rules: from the field meaning or from the stock rows

With base 0542, the 42 other SM8750 cards as donors and `--targets all --ul-ca --lower-mimo --endc` (current tools:
783 LTE CA, 414 EN-DC). The variants are monkeypatches in `receiver-analysis-20261216/relax.py`; the tools are
unchanged. Every variant still refuses PLL clashes and has none (checked on the output), and no row has more than
three bands.

| Rule | Basis now | If changed |
|---|---|---|
| Two bands never on one PLL (`resource_receivers`) | Field meaning, trace and 217,844 stock rows | Keep. `shared_receivers` is always empty; the docstrings that cite 199 / 1,082 are wrong |
| EN-DC keeps the donor's v[0] / v[1] for each component | Copy | Let each component take any of the base's own resources of its band and shape when the donor's PLLs clash: EN-DC 414 → 489 (+75), all stock resources |
| LTE mid/high-band path pairs the base never routes together | Stock rows; its one crash may be a PLL clash (inference) | Drop it, keep every other check: LTE 783 → 1,186 (+403); also refuse a switch port the stock rows never set two ways (61/10 on 0542): 1,049 (+266) |
| EN-DC LTE mid/high (and LTE + n1/n3) path pairs | Stock rows | Drop it: EN-DC 414 → 426 (+12) |
| A switch port set two ways only where the stock rows do | Stock rows (setting meaning not decoded) | Keep; nine donors with the pair rule dropped: EN-DC 429 → 501 if this goes too |
| sig_path, LNA input, receive chain byte not shared | Stock rows (other cards share all three) | Keep for 0542 |

The second row is the one that needs no new risk: every resource it picks is one of the base card's own, on its own
PLL. It builds 7A-7A-8A+n78A with UL on B8 as B8 (UL) [63, 64] + TX 66 on PLL 0, n78 on PLL 1 and B7 [55, 58] on
PLL 2. The 1.2.2 row for it put B8 (UL) and B7 [55, 58] both on PLL 2, which no modem can tune; 1.2.4 dropped it.
From 09:31 to 15:12 on 2026-12-16 the phone had no RF allocation crash, so if that build had the same row, the
networks never configured it. The UL-on-B7 row (B7 on PLL 0, B8 on PLL 1, n78 on PLL 2) is in 1.2.4.

`res_endc.py` does the second row now (`EndcTranslator.reassign`, RFCard Studio 1.2.5): when neither the translated
resources nor lowering pass, each component may take any of the base's own resources of its band, RX count and TX
count (and a 4RX LTE mid/high-band one a 2RX resource when lowering), the first combination in `itertools.product`
order that passes `check`, rows of more than 200,000 combinations left out. Base 0542, `--ul-ca --lower-mimo --endc`:
the twelve targets with the nine donors 184 / 199 → 184 / 223, every combo with 0850 alone 578 / 222 → 578 / 287, with
the 36 donors RFCard Studio merges 783 / 425 → 783 / 500 (EFS `3df681d9…`; none of its rows puts two bands on one PLL,
and its transmit use is that of the stock rows). The Kotlin port builds the same bytes.

### NR-CA (`res_nrca.py`, `--nrca`) and contiguous NR carriers (2026-12-17)

Read off the stock cards of four firmwares (43 SM8750 of the OnePlus 13, 64 SM8850 of the OnePlus 15, 20 of the
OnePlus 15R, 10 SM8975 of the OnePlus 16; 137 cards, three of the OnePlus 16's unreadable):

- **Tables.** NR-CA routes are in field 5.68 / 70 / 72 / 74 / 76 (1-5 components); the RRC side is 7.4 / 7.8 / 7.11 /
  7.12 / 7.13 on the 7.1 band groups. A contiguous component (n78C, n78D, n41C) is one component; its mapping indexes
  5.65 (class C, two 5.61 indexes) or 5.66 (class D, three). Neither list has a count field.
- **Order.** Every NR-CA table is sorted by the band of each component in row order: 58,530 rows, no inversion.
- **Rows are upper limits, not records.** The first component is the PCell (UL flag); then SCells that can carry UL
  (UL bandwidth and class set, no flag), then receive-only SCells. Byte 4 of the 12-byte descriptor is the component
  index (0x10 added on contiguous carriers). Only 23,277 of 169,859 stock records match one row on the EN-DC
  signature; but every record, for every band group with UL taken as PCell, has a row that serves it (same band and
  DL class, at least its DL bandwidth and layers, UL with at least its UL bandwidth where it carries UL) at the search
  key PCell, UL SCells by band, DL SCells by band. The exceptions are 38 SUL records (n80 / n83 with no DL; no route at
  all, 0542's N41A + N83 among them) and two of the OnePlus 16 whose donor has no row either. So the modem looks a
  configuration up by that key and takes the first row of the run that serves it.
- **Receivers.** Each carrier holds a receiver pair and an RX PLL of its own, on the same sig_paths: stock 0542 n78C is
  [0x87 / 0x55, 0x65 / 0x44] on paths 136-139 (devices 8-11 on PLL 2, 4-7 on PLL 1), n78D adds 0x43 / 0x33 (PLL 0), and
  n78A + n78A splits the same way. The carriers of a contiguous component never share a receiver (4,312 components);
  two components of one band either hold the same resource or none in common, never one PLL with other pairs (6,938
  same-band pairs share; 0550 keeps n41 + n41 + n41 on PLL 2). Different bands never share (0 of 217,844 rows).

Stock 0542 has 66 NR-CA records, eleven of them with two or three n78 carriers (n78C, n78D, n78A + n78A alone; n78C
with n1, n5, n8, n28; EN-DC B1A / B3A + n78C). The international card 0552 has 196 such NR-CA records (n78A + n78A next
to n1, n3, n7 ...).

`res_nrca.py` adds a donor record when, for every band group with UL as PCell for which the donor has a serving row,
the first such row of the donor's run translates to the base card's resources (`EndcTranslator`, contiguous carriers
one by one) and passes the checks; the row goes at the end of its run, after the base's own rows. `res_endc.py` now
builds contiguous NR in EN-DC too, and its checks, like `res_twca_routes.py`'s, hold two carriers of one band to the
rule above (the LTE builder had put B3 + B3 on one PLL with two receiver pairs in a OnePlus 15 build, 0305 with
donors 0300 0310 0360 0400). `res_audit.py` checks a built RES against these rules without the builder's state; it
passes every stock card (but the six OnePlus 16 cards whose class D component has no 5.66) and every build below.

Base 0542, `--targets all --ul-ca --lower-mimo --endc --nrca`, the nine donors 0850 0851 0852 0552 0550 0551 0682
0680 0681: LTE 763, EN-DC 64 → 499 (490 before; the nine new ones carry n77C / n78C), NR-CA 66 → 1,613 with 460 new
rows (n1A + n78A + n78A, n3A + n78C, n28A + n78A + n78A, n41A + n78C ...). With the 36 donors RFCard Studio merges:
783 / 509 / 1,696. With the twelve Taiwan targets (NR-CA of n1, n3, n28, n78) and the nine donors: 184 / 226 / 517.
Not yet on the phone's air interface: which of these the networks configure is open.

### B28 sub-bands (28A / 28B) are defined in cmn, and 0542 has none (2026-12-16)

The international cards split B28 and n28 into two sub-bands; the China card does not. The split is in the cmn's
top-level field 2, which is byte for byte the same on 0550 and 0850 (1,075 bytes). On 0542 that field is 405 bytes
and holds only fields 9 and 10.

- **2.3 / 2.5** list the split bands: LTE band 27 (B28; in this numbering 0 is B1 and 2 is B3, the same band field 1.43 gives B28's paths) with
  sub-bands 0 and 1, and NR band 13 (n28) with sub-bands 0 and 1.
- **2.6** gives each sub-band's range in kHz. UL: sub-band 0 is 703,000–733,000 and sub-band 1 is 718,000–748,000.
  DL: 758,000–788,000 and 773,000–803,000. The two overlap by 15 MHz.
- **2.4** gives the EARFCN where a carrier switches from sub-band 0 to 1, in seven entries per direction (field 5 =
  0–6). DL: sub-band 0 runs up to 9374, 9374, 9384, 9409, 9434, 9459, 9459, and sub-band 1 starts one above. UL is the
  same offset from 27210. Field 5 looks like the LTE bandwidth index (1.4, 3, 5, 10, 15, 20 MHz): entry 5's 9460 is
  783 MHz, the lowest centre at which a 20 MHz carrier fits in sub-band 1 (773–803). That is an inference.

Each band entry of a sig_path in cmn field 1.43 carries the sub-band in its field 3. On all three cards it is 4 on
every band except B28 and n28. On 0550 and 0850 it is 0 or 1 on the B28 / n28 paths. On 0542 it is 4 on B28's paths
too, so 4 reads as "not split" (inference).

| Card | Sub-band 0 (LTE) | Sub-band 1 (LTE) |
|---|---|---|
| 0550 | RX 119/120, TX 123; also 287/288, TX 291 | RX 121/122, TX 124; also 289/290, TX 292 |
| 0850 | RX 76/77, TX 78; also 538/539 | RX 298/299, TX 300; also 541/542 |
| 0542 | RX 73/74, TX 77, all marked 4 | none |

A sub-band 0 path and its sub-band 1 twin run through the same LNA and PA (cmn field 1.44). Only the state of
antenna switch 51 differs (0550: 0x06 / 0x01; 0850: 0x06 / 0x05), plus the PA and LNA settings. So the switch
probably picks the filter. 0542's RX 73 has the same chain as 0850's sub-band 0 path 76: switch 51 at 0x06, LNA 69
setting 01. So 0542 runs all of B28 on what the other cards use as sub-band 0.

The RES never names a sub-band 1 path. In 5.31 and 5.61, 0550 uses only 119, 120, 123 and 125, and 0850 only 76, 77,
78 and 79. The modem presumably moves to the twin by EARFCN from field 2 (inference; not traced).

Taiwan's B28 carriers (telecom-watch `TaiwanSpectrum`, from the public allocation table) are FET 9310 (20 MHz,
758–778 MHz), FET 9435 (5 MHz, 778–783 MHz) and TWM 9560 (20 MHz, 783–803 MHz). By 0550's table, 9310 is sub-band 0,
9560 is sub-band 1, and 9435 is sub-band 1 if entry 2 is 5 MHz. On 2026-12-15 the phone's station records held
9310 on 13 sites and 9435 on 2 sites, and no 9560 (the TWM SIM was on SA). TWM's 9560 extends 15 MHz above the
758–788 MHz range that 0550 assigns to sub-band 0. Stock 0542 defines no split, so its files alone cannot tell us
how much of that carrier its front end can receive. On 0542 the LTE split changes cmn. The n28 split also changes RES field 4
(see the comparison with 0543 below).

#### Where a sig_path is referenced (scan of 0542 and 0850)

Every varint, packed varint and uint16 array in both files was searched for the B28 / n28 path numbers (0542: 73,
74, 77, 79; 0850's sub-band 1 paths: 298–301, 541–543), and every repeated field was counted against the number of
paths (201 / 358). Hits on a single number in an unrelated table (cmn 1.2, 1.43.2.6, 1.44's device numbers, RES route
and mapping tables) are left out below.

cmn, four places, all keyed by path number or in path order:

- **1.31**: the path list, one entry per path.
- **1.42**: one 60-byte record per path (30 uint16, in 1.31's order). u16[2] is the path number, or on a second instance of a path the first one's (0850's 538, an exact copy of 76's chain, holds 76). u16[12..15] list
  the sub-band group: on 0850 both 76 and 298 hold `76, 298, -, -`, and likewise 77/299, 78/300, 79/301, 538/541,
  539/542 and 540/543. Everywhere else, and on all of 0542, they are 0xFFFF. So the twin of a path is named here, not
  found by searching. u16[0] is 1 on TX paths, and u16[1] is 0x300 for LTE TX and 0x301 for NR TX. A twin's record is
  its sub-band 0 record with only u16[2] changed.
- **1.43**: the bands each path serves, with the sub-band.
- **1.44**: the device chain of each path.

RES, field 4: **a path table per band**. 4.30 holds the LTE bands and 4.33 the NR ones (4.31 and 4.32 are other
technologies). Each entry has sub 1 (RX) and sub 2 (TX), made of 104-byte records (52 uint16):

- u16[4] is the path. u16[14..15] read as one u32 hold the path again (bits 0–11) and the TX path (bits 12–23): the same
  path on TX records, 0xfff on RX ones. This was first read as a path with a flag in the top nibble; see "u16[14..15]
  is two path numbers" below.
- u16[8] and u16[9] are record indexes within the table.
- u16[12] is an even/odd pair id. On 0542, 12/13 is shared by the B5, B8, B20 and B28 tables and n28.
- u16[13] is 0x100/0x101 on the first antenna set and 0x200/0x201 on the second.

4.21 (LTE) and 4.24 (NR) hold one entry per band, keyed by (technology, band, 4). Each gives a count and lists of
record indexes into that band's table (0542 B28: count 3, pairs 0/2, 4/6, 8/10).

How 0850 puts sub-band 1 into RES:

- **n28 (4.33[7]) lists both sub-bands.** Its 48 RX records run A, A, B, B within each block. The B rows copy the A
  rows with the path changed (298, 299, 541, 542) and a pair id of their own (0x32/0x33 against A's 0x30/0x31). TX
  adds 301 and 543.
- **The indexes count the B rows.** The index pairs in 4.24 point at A rows only, but step by 4 instead of 2 because
  B rows sit between them, and u16[8]/[9] of every row are renumbered to match.
- **LTE B28 (4.30[14]) lists sub-band 0 only**: 76, 77, 538, 539, TX 78. Path 300, LTE's sub-band 1 TX, appears
  nowhere in RES.

So giving 0542 sub-band 1 also touches RES field 4, not cmn alone. That means the n28 table, n28's 4.24 entry, and
probably B28's if LTE should take sub-band 1 too. Open: what the pair id u16[12] indexes (it might be a calibration
group; inference), so whether 0542's B rows take a new pair, as 0850's do, or reuse 12/13; and whether LTE on 0850
ever reaches 298/300 without RES rows.

#### Building it: `tools/res_subband.py` (2026-12-16)

`res_subband.py BASE_MBN DONOR_MBN --output-dir DIR [--res RES_DAT]` does the above on any base, read off the donor.

- **Matching paths.** Each base path of B28 / n28 (sub-band 4) is matched to a donor sub-band 0 path. The donor path
  must have the same direction and bands, must name itself in 1.42 u16[2], and must have the most chain elements
  equal to the base path's.
- **cmn.** The twin goes after the base's last path. Its chain is the base path's own with the donor's 0 → 1
  differences applied. An element the base chain lacks is inserted, unless the base uses that device on another
  port, which is refused as different wiring.
- **RES.** Records are added only to a band whose donor table lists twins, so for n28 only. The donor's A → B
  differences are applied: the pair id step
  and the other columns where the donor maps a value one way.
- **Checks.** The script checks that nothing else changed: other paths, the RES outside field 4, the route side
  still reads (`Card`), and every record index is in range.

With base 0542:

- **0850, 0851 and 0852 give the same files.** Paths 73/74/77/79 get twins 218/219/220/221:
  - 218: LNA 69 setting 01 → 04 and switch 51 06 → 05.
  - 219: a plain copy.
  - 220: PA 67 0a → 07, and switch 51 at 05 inserted after 110.
  - 221: PA 0a → 07 and switch 51 06 → 05.
  - n28's table grows from 12 + 2 records to 24 + 4. The pair ids of the twins are 0x0e / 0x0f, which 0542 does
    not use. TX twins get u16[24] 3 → 1. (As built then, they also named 0850's TX path 301 instead of their own; fixed
    on 2026-12-17.)
  - Output: cmn EFS `e58852d5…` (205 paths), res `812007d7…` on the stock RES, and `2fbd9003…` on top of a
    `res_twca_routes.py` build (0850, `--ul-ca --lower-mimo --endc`), whose route side it keeps byte for byte.
- **The other cards are refused**, each for a stated reason:
  - 0550, 0551 and 0552 have the LNA on another port. (The port is only a running number; by device, see "A chain
    element's port" below, they still differ.)
  - 0682's TX flag is 6, where 0542's is f. (Not a real difference: the "flag" is part of the TX path number.) Its LNA and PA settings (02, 09) also differ from 0850's.
  - 0680 and 0681: no unique match.
  - 0541, 0543, 0560–0566, 0600, 0650–0652, 0661, 0662, 0950 and 0951 also split another band. They were refused on
    2026-12-16 because no field says which 2.4 / 2.6 entry is whose. The ranges do say it; see "Any card, any phone".
  - The other 16 cards define no sub-bands.

**On the phone (2026-12-16 20:12): the modem crash-looped on missing calibration.** The build went on top of
the RES the phone was running (RFCard Studio 1.2.5, `3df681d9…`), giving res `59dd15d1…` and cmn `e58852d5…`. Ten
seconds after the modem started, it crashed three times in 30 s with:

    rflte_dm_rx.c:10421: Please recalibrate for Band 28 or use Ref QCN.
    Rx cal data is NULL for [ant_path(31:24)|sig_path(23:8)|rfm_dev(7:0)] 100da00

That is ant_path 1, sig_path 0xda = 218 (73's twin), rfm_dev 0. RX calibration is kept per sig_path, and a new
path has none. The modem did reach the twin, from LTE, without any B28 record in RES: FET's 9435 (5 MHz) was the
serving cell, and it falls in sub-band 1 by the 2.4 switch points. So LTE moves to the twin through cmn alone (1.42
and 2.4); that is inferred from the crash, not traced.

Writing back the phone's own pair (`phone-before/`) between crashes and restarting the modem brought both SIMs back
(TWM on SA, FET on B28 9435). To get further, the twins need calibration data. Where the cal is kept, and whether
73's can be given to 218, is not known yet.

#### Where the calibration is: EFS `/nv/item_files/rfnv` (2026-12-16, evening)

Read-only over diag (`efs_tool.py dump`). The large items `00029618`–`00029624` (LTE, technology 10) and
`00030006`–`00030016` (NR, technology 18), plus `00029653`/`00029654`, start with `VTNV 01 00 <u16 node count>`
followed by zlib. The decompressed payload is a list of nodes. Each node is `<u16 type><u32 value><u16 id><u16 parent>
<u16 n>` followed by n attributes `<u16 key><u32 length><bytes>`. Ids run 1..N in file order, and all 17 files parse
and re-serialize byte for byte.

- **Keys.** 0x18 is the sig_path, 0x17 the rfm_dev, 0x14 the technology and 0x15 the band. 0x1b and 0x19 are open.
  0xFFFF means any.
- **0x16** is 0–3 on B28, B40, B41, n77 and n78, which reads as a sub-band (inference).
- **Leaves.** Below these keys sits a leaf whose attribute 0x140 = `<u16 data key><u16 index>`. It names the
  type-4 node with that value under the data key's type-3 group. The data starts at the one node of type 2.
- **Sharing.** Several leaves can name one data node (00029623, 00030007, 00030011).
- **Example.** The RX calibration the crash asked for is in `00029620` (LTE) and `00030008` / `00030016` (NR):
  0x18 73 → 0x17 0 → 0x1b 0 → 0x19 0 → LTE → B28 → 0x16 0 → leaf → data 0x23a/78. 74 is next to it.

`tools/rfnv_twin_cal.py` gives each twin its source path's calibration. It copies every branch under the source's
0x18 node with the value set to the twin, and the copied leaves name the same data. Where a branch has 0x16 = 0 and
no 1, it also adds a copy with 1, since which value the modem asks for on a twin is not known. The new nodes go
before the data root; later ids shift and the header count follows. No data node changes.

With the twins of 0542 + 0850 (73→218, 74→219, 77→220, 79→221), ten items change: 00029618, 00029620, 00029622,
00029623, 00030006, 00030007, 00030008, 00030010, 00030011 and 00030016. Nothing has been written to the phone yet.
`efs_rw.py` only writes `/rfc/` and would need these paths added. This is factory calibration, so the read-back
copies kept off the phone are the only way back.

**On the phone (2026-12-16 20:28 and 20:33, with F3): the modem never read the new calibration.** All ten items
and the sub-band cmn + res were written and read back, the modem restarted, and it crash-looped with the same
`Rx cal data is NULL … 100da00`. Writing back the phone's own files between crashes restored service both times. The
F3 / QSH capture (`f3cap.py … --restart-at 5 --qsh`) shows:

- `rfc_cmw.cpp: get_sub_band_sig_path_from_split_band_mapping - sig_path 73 sub_band_type 1 sub_band_sig_path 218`
  (and 74 → 219). `rf_srgl: rfm_srgl_identify_rfc_sub_band_lte` gives rx subband 0 at DL 9459 and 1 at 9659, so the
  split works as cmn field 2 and 1.42 describe.
- NVMGR's calibration lookup is keyed `sig_path, rfm_device, pll_id, ant_switch_path, ndr_state` and `tech, band,
  subBand, trxDev` (nv_tree_api.cpp:4555/4556; the decoder drops the arguments, which are 2-byte values). So the
  tree levels are 0x18 sig_path, 0x17 rfm_device, 0x1b pll_id, 0x19 ant_switch_path, 0x14 tech, 0x15 band and
  0x16 subBand.
- NVMGR logs `Reading NV item 29620 … Reading Tree NV with 184 nodes` at every start. 184 is 1,208 mod 256, the
  stock file's count, and every other item matches its stock count the same way. The modified files (29620: 1,228,
  which would log 204) were in EFS, read back, and synced.
- So the cmn came from EFS and took effect on a modem restart, but the RF calibration trees did not. They come from
  somewhere else. The reads go through `mcfg_ddr_map_get_record`, which logs `item not found` only for items absent
  from that map, so a DDR copy of the rfnv items, kept across a modem restart, is the likely source (inference).
  `/nv/item_store/rfnv/rfnv.bl` holds just `/nv/item_files/rfnv/` (and `rfc.bl` holds `/rfc/`).

Next: check this without a crash. Write a modified calibration item with the stock cmn (no path 218, so nothing
asks for it), restart the modem, and see which node count NVMGR logs. If it is still the stock count, do the same
across a full phone reboot.

**Checked (2026-12-16 20:46): a modem restart does not reload the rfnv items.** Only the modified `00029620` was
written (11,756 B, count 1,228, readback sha `d00e572d…`), with the stock cmn and res, then the modem was restarted
under F3. NVMGR again logged `Reading Tree NV with 184 nodes`, and this time also `File size is 42 bytes`. 42 is
12,074 mod 256, the size of the **stock** file; the modified one would give 236. So the modem read the stock bytes
(size and count both), not the file in EFS. The phone stayed in service (TWM SA, FET B28 9435), as expected with no
path 218. The modified 29620 was left in EFS for the reboot test. Next: a full phone reboot, then the same F3 check.

**Found (2026-12-16 21:00): the modem restores rfnv from OnePlus's NV backup partitions on every boot.** After a
full reboot, EFS held the stock 29620 again (12,074 B, `31f6865d…`), while `/rfc` cmn and res kept the phone's
versions. Writing the modified 29620 again (sync confirmed by an rmt_storage flash write) and restarting only the
modem gave the same: the file in EFS was stock afterwards. So the modem itself rewrites these items while it boots:

- dmesg shows the modem reading `/oem/nvbk/static` and `/oem/nvbk/dynamic` through rmt_storage at start. These are
  the partitions `oplusstanvbk_a/_b` and `oplusdycnvbk` (20 MiB each). No write to them was seen.
- `/oem_nv_restore.log` in EFS (zlib after an 8-byte header) lists the restored items; its binary part holds the
  u16 ids 29618, 29620, 29622, 29653, 29654, 30007–30016 and so on. It is byte-identical across boots.
- `oplusdycnvbk` starts with `OEMNVBK\0`. Its large RFNV records are
  `<u32 record length = data + 18><f3 09 ff 10><u16 item><u32 size><u32 size><data>`, followed by `f2 09 ff 10`
  records that carry EFS paths. The files are stored plain: 29618, 29620, 29622, 30006, 30008, 30010 and 30016
  match the stock EFS files byte for byte. 29623, 30007 and 30011 are in `oplusstanvbk` (static).
- `mcfg_ddr/rf/rf_config_0542_0_0.mbn`, which the modem also loads at boot, carries only `/rfc` res/cmn (and is
  signed by OPLUS); it is not the rfnv source.

**Solved offline (2026-12-16 21:20): the OEMNVBK check value is ordinary SHA-256, and the dynamic partition can be
patched without a key.** The initial keyed-hash guess was wrong. The public
[denysvitali/nvbk_parser](https://github.com/denysvitali/nvbk_parser) (used at commit `ad05ec4`) documents and
verifies the format; its Go tests pass, and independent Python checks on this phone's images agree:

- The 512-byte header has the sub-file count at 0x0c and descriptor table offset at 0x0d (0x1c here). Each 0x29-byte
  descriptor is `<u32 record_count><u16 start_sector><u16 num_sectors><sha256:32><u8 rf_id>`. The hash covers the
  complete `num_sectors * 512` payload, including trailing zero padding. There is no global signature.
- Dynamic has one RF 0xff sub-file: 29 records, start sector 1, 628 sectors. Its original SHA-256 is `8cf1bdce…`;
  static A and B are byte-identical, with 12 sub-files and 523 records. Every descriptor hash in all three original
  images verifies.
- Static holds 29623, 30007 and 30011 for each RF variant. The current EFS 30007/30011 differ from the RF 11/12
  static copies, so these static copies do not explain the overwrite seen in the modem-restart test. The candidate
  below changes only the seven dynamic records; the three static partitions are not needed for that test.
- `tools/oem_nvbk_patch.py` checks every original descriptor hash and every selected record against the stock RFNV
  file, rebuilds only the selected 0xF3 records, keeps the sector allocation and all other records unchanged, pads
  with zeros and regenerates SHA-256. Rebuilding with the stock replacements is byte-identical to the original.
- Candidate: `subband-candidate-20261216/static-research/candidate-rfnv-twin/oplusdycnvbk-rfnv-twin.img` (20 MiB,
  SHA-256 `4ddfc4d3f1ba7289cb0d26a61196a5edbfe455d89021c487669f006f10c86a3a`). Its dynamic sub-file SHA-256 is
  `c1c9799c6b01ef8ec98ada78f4c4f2a1eb390e3292804cd3e3e56270ec2f2328`. The seven replacements shrink the live
  stream by 4,234 bytes, leaving 4,492 bytes of zero padding. The public parser reports 29/29 records and
  `Verify: true`; each replacement also reads back with the expected RFNV node count (29620: 1,228).
- The QShrink strings name explicit backup/restore entry points in `qmi_vs_nvbackup.c` and `vendor_diag_nvbackup.c`,
  plus `oem_mcfg_sha.c`. Existing F3 logs say `Revision hasn't changed, don't nvbackup` at every boot, so the normal
  boot path does not regenerate dynamic from current EFS. The main modem MBN segments are encrypted, so the exact
  QMI/DIAG packet ids were not recovered in this offline pass; they are not needed for the candidate.

For the next phone test, write all ten modified EFS RFNV files, this dynamic candidate and the sub-band cmn/res,
then restart the modem. The dynamic restore will supply the seven modified files it replaces at boot, while the
three static-only files come from EFS. Rollback is the original dynamic image, the ten stock RFNV files and the
stock cmn/res. No phone was accessed during this offline research.

**On the phone (2026-12-16 22:00): the partition cannot be written from Android.** Root `dd` to `oplusdycnvbk`
fails with `Operation not permitted`; dmesg says `baseband_guard: deny write to protected partition dev=8:87`. The
phone's kernel has the Baseband-guard LSM, which stops processes that run as su/ksu from writing modem-side
partitions. Reading is allowed. Nothing was written.

**Who drives the restore (2026-12-17, read-only).** No Android service asks for it. In F3 the modem's own MCFG task
does it at every start: `oem_mcfg_sha.c: mcfg_auth_verify_hash() hash matches!!`, `Update Nv file from rf_id …`,
`oem_modem_cfg_process nv restore success`, and only later `Revision hasn't changed, don't nvbackup`. The Android
side only serves the bytes: `/vendor/bin/rmt_storage` (domain `vendor_rmt_storage`) holds the partitions open and
its strings map `/oem/nvbk/dynamic` → `oplusdycnvbk`, `/oem/nvbk/static` → `oplusstanvbk`, `/oem/nvbk/miscinfo`.
It opens them through `/dev/block/bootdevice/by-name/<name>`.

That is the lever, and it is already in use on this phone. The public KernelSU module
[K58/fix-signal-oneplus13](https://github.com/K58/fix-signal-oneplus13) (v4.1, post-fs-data, credit rapperskull)
copies its own `nvbk/oplusstanvbk.img` (1,110,016 B), attaches it to a loop device, renames that to
`/dev/block/sdf8_mod`, sets `vendor_custom_ab_block_device`, and points
`/dev/block/bootdevice/by-name/oplusstanvbk_a` at it before `rmt_storage` starts. `rmt_storage` has `sdf8_mod` open
(and the real `sdf7` for dynamic). No partition is written, so Baseband-guard does not apply. `/dev/block/by-name/`
(a different directory) still points at the real `sdf8`, which is what the earlier copies read.

- **The static image the modem reads is the module's, not the partition.** It has 4 sub-files (RF 0xff, 1, 2, 3) and
  every SHA-256 verifies. The phone uses **RF 3**: the EFS files 29623, 30007 and 30011 are byte-identical to RF 3's
  records there. So the static restore does overwrite these three files at boot; the earlier "static copies differ
  from EFS" compared against the real partition.
- In static, 29623 and 30007 are kind 0x01 records, `<u32 total><01 09 03 10><u16 item><u16 data_len><data>`
  (12-byte header). 30011 is 0xF3 like the dynamic ones. The twin versions are all smaller than stock (57,213 /
  24,292 / 107,921 vs 58,450 / 25,853 / 110,192), so they fit RF 3's sectors.

So the app-only route is: build a patched dynamic image (done, `4ddfc4d3…`) and a patched copy of the module's
static image (RF 3 sub-file; `oem_nvbk_patch.py` needs kind 0x01 support), serve both through loop devices from a
post-fs-data module, and reboot. The modem then restores the twin calibration itself. Removing the module serves
the stock bytes again on the next boot.

**Built and rehearsed (2026-12-17 07:15).** `oem_nvbk_patch.py` now takes kind 0x01 records and `--rfid`. The static
image is the module's with RF 3's 29623, 30007 and 30011 replaced (`8a09d47f…`; sub-file 3 SHA-256 `2f68b2c3…` →
`c284f3f3…`; rebuilding with the stock files gives the module's image back byte for byte; nvbk_parser: 4 sub-files,
200/200, `Verify: true`). `tools/nvbk_module/` is a KernelSU module (`build.sh` makes the zip) whose `post-mount.sh`
serves both images. post-mount runs after every module's post-fs-data, so fix-signal-oneplus13 has already set
its link. The rehearsal ran the script on the phone against a scratch by-name directory; both links ended on new
loop devices that read back `4ddfc4d3…` and `8a09d47f…`, and the real links were untouched. Three traps, now
handled in the script:

- toybox `losetup` refuses backing paths of 64 bytes or more, but may still attach the device.
- `losetup -f` can pick a loop device whose node ueventd has not created yet; nothing gets attached then. And
  at post-mount every existing loop device is already taken (48 on this phone: APEXes and fix-signal's), as the
  first boot with the module showed: it skipped both links ("no loop device took …") and the phone came up on
  the stock bytes. The script now uses a free existing node if there is one, otherwise has `losetup -f` allocate
  a new device and makes its node from sysfs with mknod. Either way it checks `backing_file` and size in sysfs and
  makes its own `sdXN_rfc` node instead of renaming the loop node.

- The loop worker gets I/O errors on a backing file labelled `adb_data_file` or `shell_data_file`; `system_file`
  (what the module directory uses) works. The script relabels its copy.

**On the phone (2026-12-17 07:19–07:24): the twins have calibration and the modem stays up.**

- With the module installed and a reboot, `rmt_storage` held `/dev/block/sdf7_rfc` and `sdf8_rfc` open (fds 8 and
  9), and dmesg shows it registering `/oem/nvbk/dynamic` and `/oem/nvbk/static` on those links. After boot all ten
  EFS rfnv files read back as the twin versions (29620: 11,756 B, 1,228 nodes), with the stock cmn/res still in
  place and both SIMs in service. The modem wrote them itself from the served images; nothing was written over
  diag.
- The RES on the phone had changed since 12-16 (49,461 B, `4cbfd59a…`, from the NR-CA work). The sub-band build was
  redone on top of it: `res_subband.py` gives the same twins (73→218, 74→219, 77→220, 79→221), cmn `e58852d5…` and
  res `5d146370…`. The RES grows by exactly 1,456 B, 14 records of 104 B (n28 12 + 2 → 24 + 4).
- Both were written with `efs_rw.py` (read back, synced) and the modem restarted under F3 + QSH. **No crash** in the
  45 s watch or afterwards (12-16: three crashes in 30 s). NVMGR reads every changed item at its twin size and count
  (mod 256: 29620 236 B / 204 nodes, 29618 252 / 74, 29622 193 / 204, 29623 125 / 79, 30007 228 / 131, 30011
  145 / 13 …). `get_sub_band_sig_path_from_split_band_mapping` maps 73 → 218 and 74 → 219 for sub-band 1,
  `rfm_srgl_identify_rfc_sub_band_lte` puts FET's 9435 in rx sub-band 1 and 9310 in 0, and there is no
  `Rx cal data is NULL`. FET came back on B28 9310 (20 MHz), TWM on LTE.
- Captures: `subband-candidate-20261216/app-route/f3/subband-twin.{f3raw,txt}`; the phone's cmn/res before the
  write are in `app-route/efs-after-boot/`.

**In RFCard Studio (2026-12-17 07:47–07:55).** The app does the whole route on the phone: `RfCardSubband.pickDonor`
tries every other card on both sides (0550–0552 and 0680/0681 refuse on the cmn, 0682 only on the RES: its u16[14]
flag is 6 where 0542's is f, which turned out to be part of a path number; 0850, 0851 and 0852 give the same output), `SubbandCal` reads the backups as the links
show them, finds the static variant from the EFS files (stock, or with the twins added when the module already
runs) and patches both, and `NvbkModule` installs `rfcard_nvbk` with ksud. Built on the phone (Android's zlib), its
images were byte-identical to the ones above (`4ddfc4d3…`, `8a09d47f…`), with the same ten file hashes. After the
restart the app showed the calibration active, and with the sub-bands on, its build was the pair already in place.
Two things the device run found: a donor has to pass the RES side too, and a sub-band cmn has to be compared
decompressed (the Python-written one and the app's differ in their zlib bytes), or the app does not see the pair in
place and would let the calibration be removed under it.

#### Any card, any phone: what the files say by themselves (2026-12-17)

`res_subband.py` and RFCard Studio no longer need a donor that splits exactly B28 and n28, or an SM8750 RES. For 0542 on
0850 both still wrote the same files before the fix to n28's counts below (cmn `e58852d5…`, res `812007d7…` on the stock
RES; NV backups `4ddfc4d3…`,
`8a09d47f…`).

- **Field 2.3–2.6.** A 2.4 entry spans EARFCNs and a 2.6 entry kHz, so the span names the band: B28 is 9210–9659 /
  27210–27659, B28 / n28 is 703–748 / 758–803 MHz. On every card read (OnePlus 13, 15, Ace 6T) B28 + n28 is two entries of
  each field. cmn NR band 41 (its number, not n41) has a 2.6 entry with n28's uplink range; it is probably n83, the
  uplink-only band on 703–748 MHz, which oneplus.com lists for the China OnePlus 13 as n83A. Added to a card that splits
  LTE band 40 itself (EARFCN 39650–41589, so B41), they go ahead of its own entries within each field, as on the stock cards.
- **RES on SM8850** (OnePlus 15, Ace 6T): path tables 4.33 / 4.36 with 96-byte records, index lists 4.22 / 4.25. The u16s
  used here are in the same places. Twins follow a whole antenna block (A A B B a a b b), not each path's run as on 0850.
  Check: the stock twins were taken out of a card's n28 table and put back with the tool. On OnePlus 15 and Ace 6T every
  card that was not refused came back byte for byte. On OnePlus 13 0651 and 0850–0852 did not: they differ on a second
  instance of a path (0850's 542) or on row order, which 0542 has no case of.
- **OnePlus 16** (PYB110): nine of the ten cards that read split B28 and n28 as shipped; only 0660 does not. Its cmn has another layout
  (1.42 is the chain) and is not handled.

**A chain element's port is the card's own running number (2026-12-17).** An element of 1.44 is (type, device, port), and
the tool used to compare all three. The port only counts the elements of its card. cmn 1.2 maps the three to a device
of 1.1, and (type, device) plus that device's bus, manufacturer, product, revision and USIDs name the same element on any
card. On the OnePlus 15, B28's antenna switch is (1, 52, 1) on 0305 and 0307 and (1, 52, 18) on 0310: bus 0x21,
`0x217:0xd13`, USID 1 each time. `PortMap` in `res_subband.py` now writes the donor's chains in the base's numbers first, and
RFCard Studio does the same. Two results change:

- **OnePlus 15's 0301–0305 have donors after all**: 0306, 0307 and 0308, whose four B28 / n28 chains are theirs device for
  device. All three give the same files. An earlier version of this section said no card has their front end.
- **0850 is refused for 0542.** Its LNA 69 (`0x3C6:0x69`) is on bus 0x22, 0542's is on 0x23. It is another board, and the
  07:24 build from it should not have been made.

**u16[14..15] is two path numbers (2026-12-17).** What was read as a flag in u16[14]'s top nibble is the low part of the
TX path number (RES 4.30 / 4.33, SM8850 4.33 / 4.36). 0305's n28 TX record on path 106 has 0xa06a, 0xc006: path 0x06a,
TX path 0x06a. On all 254 stock card files read (OnePlus 13, 15, Ace 6T, myron; some cards are in two firmwares), 44,037 TX records repeat their path and 581,480
RX records hold 0xfff, with no exception. Copying the donor's "flag" therefore wrote the donor's path number into the
twins. With 0543 the two n28 TX twin records on 0542's path 221 named TX path 81, which 0542 does not have. Every sub-band
RES built before this has it, **including the one on the phone (`52429ae9…`)**. It concerns n28's uplink on sub-band 1 only:
LTE B28's tables are not changed by the split, and the cmn is unaffected. What the modem does with the wrong number is not
known. Both tools now write the twin's own path, and check every record. 0542 + 0543 on its stock RES becomes `624ed102…`
(was `97439d1a…`), with four u16 changed and nothing else.

**Which donor to trust.** Leave-one-out: every card that splits B28 itself was given its sub-band 1 chains from each other
card of its firmware, and the result compared with its stock ones (repeated on 2026-12-17 with elements compared by device).

| Firmware | Same device chain on every B28 / n28 path | Only partly alike | Nearest card as donor |
|---|---|---|---|
| OnePlus 13 | 25 right, 0 wrong | 14 right, 6 wrong | 16 right, 0 wrong |
| OnePlus 15 | 66 right, 15 wrong | 36 right, 228 wrong | 21 right, 0 wrong |
| Ace 6T | 48 right, 0 wrong | 0 right, 42 wrong | 10 right, 0 wrong |
| myron | 32 right, 0 wrong | 36 right, 56 wrong | 18 right, 0 wrong |

(Pairs of cards; many cards are siblings. "Nearest" is the same-chain donor that shares the most paths on any band.) So
the same B28 chains are not enough: 0300 has 0306's and gives another LNA setting. The 15 wrong pairs share at most 25 % of
the base's paths, and the 171 right ones at least 30 %. A donor therefore counts only when all the base's B28 / n28
chains are its own **and** it has at least a third of all the base's paths; of several, the nearest is taken. RFCard Studio
installs nothing from another. The cut lies in the gap of these four firmwares; another one may need another.

| Card without the split | Donor taken | Paths shared |
|---|---|---|
| OnePlus 13: 0540, 0542 | 0543 (0541 gives the same files) | 196 of 201, 201 of 201 |
| OnePlus 13: 0840–0843 | 0850 (0851 and 0852 the same) | 97 of 222 to 114 of 225 |
| OnePlus 15: 0301–0305 | 0308 (0306 and 0307 the same) | 141 of 256, 241 of 335, 282 of 413–418 |
| Ace 6T: 0350, 0355 | 0352 (0351 and 0353 the same) | 188 of 227 |

0800 and 0801 have 0541's and 0543's B28 chains but share 34 paths of over 300, so they get no donor.

**Checked on the OnePlus 15, offline only.** 0305 with 0308: RX 96 → its twin changes LNA 03 → 07 (`0x217:0x835`), its
switch 4a → 44 and the antenna switch 04 → 07. LTE TX 105 changes PA 80 → 9b, and NR TX 106 changes 83 → a0. RX 97's
twin is a copy. After renaming paths, all 28 n28 records and all eight chains are those of stock 0308. cmn `d0fa9fc0…`,
res `2fb1ef54…` on the stock RES. Over 975 pairs of cards (OnePlus 13, 15, Ace 6T), RFCard Studio and `res_subband.py`
refuse the same 842 and build the same 133 byte for byte. No OnePlus 15 has run this. It also needs the twins'
calibration, built from that phone's own NV backups, so the app's check has to pass on the phone first.

**Choosing a donor for 0542.** 0850 matches 0542 on two of its four B28 paths. Counting distinct combinations of
direction, technology/band list (ignoring sub-band) and device chain, 0850 shares 10 of 0542's 184 and 0543 shares
all 184. The B28 / n28 sub-band 1 paths on 0543 are 75 and 76 (RX), 78 (LTE TX) and 81 (NR TX). Path 82 belongs
to a separate split for cmn NR band index 41. The two donors give different settings.

| | From 0850 (written 2026-12-17 07:24) | From 0543 / 0541 |
|---|---|---|
| Switch 51 | 05 | 01 |
| LNA 69 | 04 | 02 |
| PA 67 | 07 | 09 |
| Switch on LTE TX (77) | added | none |
| cmn / res (stock RES) | `e58852d5…` / `812007d7…` | `003c8662…` / `8d69781f…` |

No path of 0542 or 0543 uses switch 51 at 05. On 0850 that state is B28's upper half, and 01 is cmn LTE band 12.
The 07:24 trace with 0850's settings shows that the modem tuned 9435 on 218 / 219 without crashing. It gives no
per-path signal measurement. Stock 0542 received 9435 on path 73, so a change in reception there is worth checking. The
calibration does not depend on the donor: twins 218–221 are the same and both NV backups come out byte for byte alike, so
changing the donor means writing cmn and res only. Jason chose 0543 the same day: RFCard Studio takes, of the donors with
the card's B28 front end, the one that shares most of its paths, which for 0542 is 0543 (cmn `003c8662…`). 0541 gives the same files.

(The 0850 column is what the tool built then; it now refuses 0850 for 0542.)

**0543 as the answer sheet.** 0543 is 0542 with the split: same bands, same routes (RES field 5 byte for byte), cmn 1.17
and 1.28 differ only in the hardware id (0x21e / 0x21f). What the tool makes of 0542 can therefore be compared whole. That
showed two things it had missed, both in n28 only (LTE B28's tables do not change):

- **4.7** (SM8850: 4.8; LTE 4.4 / 4.5) says, per band, how many RX and TX records its path table has, and lists indexes
  into them. n28's stayed at 12 / 2 with the old indexes where 0543 has 24 / 4. On all 137 stock cards read the counts are
  the tables' (checked now, for every band), and every list element of a split n28 has field 8 = 0 and 9 = 0xFFFF.
- **u16[12]**: 0543 gives n28 ids of its own, 18–1b, where 0542's n28 shares c / d with the other low bands; the tool gave
  the twins e / f. The donor's are used now when it has the base's front end and no other band of the base has them (Ace
  6T's 0350 uses 18 elsewhere, so it keeps e / f).

After that, 0542 + 0543's n28 table, index lists and count entry are 0543's, apart from path numbers; what is left is 0543's
other split (NR band 41) and a build hash. The files written at 07:24 and 09:39 on 2026-12-17 lack both. With 0543: cmn
`003c8662…` unchanged, res `74b20611…` on the RES above. (That still had the wrong TX path number in n28's two TX twin
records, see above; without it, `cc5cff25…`.)

**On the phone with 0543's split (2026-12-17).** Written from RFCard Studio at 09:39 (before the two fixes: cmn `003c8662…`,
res `6d7ebcc1…`) and at 09:51 (with them: the same cmn, res `74b20611…`). Both read back byte for byte as the Python tool
builds them, and every band's counts match its table. The calibration module stayed as it was, without a phone restart. The
modem was still up three minutes after the second write, with both SIMs in service (FET on B28 9310, TWM on B3 1275). The only modem
failures logged are "Crash injected via Diag" at each write, which is how the app restarts the modem.

**What 0543's split changes on 0542.** After adding myron EN-DC and NR-CA combinations, the phone's RES
(`52429ae9…`) still references RX 73 / 74, LTE TX 77 and NR TX 79 for band 28. In the matching cmn (`003c8662…`),
all eight device chains in field 1.44 match stock 0543 byte for byte after pairing the paths below.

| Direction | 0542 with split | Stock 0543 | Change from sub-band 0 to 1 |
|---|---|---|---|
| Shared LTE / NR RX | 73 → 218 | 73 → 75 | LNA 69.0 01 → 02, switch 51.0 06 → 01 |
| Shared LTE / NR RX | 74 → 219 | 74 → 76 | None |
| LTE TX | 77 → 220 | 77 → 78 | PA 67.0 0a → 09. Neither chain lists a switch. |
| NR TX | 79 → 221 | 79 → 81 | PA 67.0 0a → 09, switch 51.0 06 → 01 |

**Qorvo devices on the B28 paths.** The PJZ110's saved `rffe_scan.dat` names 0542. Of 24 records, 21 pass
[`rffe_parse.py`](../tools/rffe_parse.py)'s manufacturer ID check, with 15 distinct manufacturer/product pairs.
Of the 43 stock OnePlus 13 cards, only 0542 and 0543 match all 21 records in order on the seven fields the parser
compares. Their complete cmn device tables (1.1, 1,500 bytes) and logical mappings (1.2, 1,392 bytes) are also
byte-for-byte identical between the two cards. Switching to 0543's B28 paths calls for no additional RFFE device.

The following mapping is inferred from the files. Match each 1.44 chain element's (type, device, port) to the
first three values of a 16-byte cmn 1.2 record (`<HHIII`, little-endian). The fourth value indexes the 60-byte
records in 1.1, starting at zero. This resolves all 2,502 distinct chain keys counted separately per card across
the 43 cards. For 0542 and 0543 the three entries below also match the phone's scan at the same indexes.

| Index | Manufacturer : product | Bus | Default → assigned USID | Role on B28 / n28 | Commercial part number |
|---:|---|---|---|---|---|
| 5 | `0x3C6:0x67` | `0x21` | 8 → 8 | Switch 51.0 | Unverified |
| 6 | `0x3C6:0x68` | `0x21` | 15 → 15 | PA 67.0 | Unverified |
| 7 | `0x3C6:0x69` | `0x23` | 3 → 4 | LNA 69.0 and switch 51.1 | Unverified |

[Qorvo's QM55003 data sheet, p. 15](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/6378/QM55003%20Data%20Sheet%20%281%29.pdf#page=15)
identifies manufacturer `0x3C6` as Qorvo. The QM55003 itself has product ID `0x07`.
[Efira's public part table](https://github.com/reyzzxx/efira/blob/5e5649fd1b0487054cb4fa9104c4bbf5180d5cca/android/app/src/main/java/com/efira/app/modem/qc/RfFrontEnd.kt#L543-L558)
has no entry for these three pairs. No public register map or board evidence was found tying them to specific part
numbers. Three RFFE addresses need not mean three packages. In particular, the PA role of `0x68` does not establish
whether its module contains a duplexer.

All three IDs occur together on 31 cards. Of those, 17 split B28 and n28 and 14 do not. The other 12 cards have
none of the three IDs, and three of those cards also split both bands. The scan alone therefore cannot tell
whether 28B is enabled or whether the board has a working RF path for it.

**What the hardware supports remains open.** [OnePlus lists the China OnePlus 13](https://www.oneplus.com/cn/13/specs)
with B28A, n28A and n83A. The next two blocks say what speaks for and against a 28B path on it. One possible layout uses a switched
duplexer for each half on a shared TX/RX antenna and a single wideband filter on the other RX antenna. The chain
settings alone cannot establish the antenna wiring, the number of filters or duplexers, or which parts are fitted
on 0542. Whether RX sets the switch for LTE TX is also unknown.

**The split follows the region (2026-12-17).** The bands of each card's RES routes were compared with the band lists on
OnePlus's product pages. These match exactly, n83 aside, which no route of 0540–0543 has:

| Model | B28 on the product page | Cards | Split |
|---|---|---|---|
| 13 India | 28 | 0540–0543 | 0541, 0543 only |
| 13 China | 28A (and n83A) | 0540–0543 | 0541, 0543 only |
| 13 Global | 28 | 0550–0552 | yes |
| 13T China | 28A | 0560, 0562, 0564, 0566 | no |
| 15 China | 28A | 0302–0305 | no |
| 15 India | 28 | 0306–0308 | yes |
| 15 Global | 28 | 0310–0313 | yes |
| Ace 6T China | 28A | 0350, 0355 | no |
| 15R India | 28 | 0351–0353 | yes |
| 15R Global | 28 | 0600–0606 | yes |

Cards of models listed with 28A do not split, cards of models listed with 28 do. The 16's China page lists 28A and 28B, and
nine of the ten cards of its firmware that read split. So 0542 is most likely the China 13's card and 0543 the India 13's, the
same front end otherwise. No card names its model; this is read from the bands.

**28B looks like an add-on to the module (inference).** On the 31 OnePlus 13 cards with `0x3C6:0x67`, `0x68` and `0x69`,
sub-band 0 always has switch 06, PA 0a and, on the main RX path, LNA 01. B5 / B18 / B19 / B26 (switch 04, LNA 01) and B8 (switch 09, PA 03, LNA
02) are as fixed. Sub-band 1 varies by board: switch 01 or 05, PA 09 or 07, LNA 02, 03 or 04. So does B20, which on 0701–0704
sits on the switch and PA positions 0543 gives to 28B. The OnePlus 15's `0x217:0xd13` shows the same: switch 04 for sub-band 0
on all 54 cards that use it, 05, 07, 08 or 09 for sub-band 1. That reads as filters for 28A, B5 and B8 inside the module and
28B on a spare port with a part of its own. 0542 uses none of the three positions 0543 gives to 28B. A passive part does not
answer on RFFE, so the China board can lack it and still scan as 0543. This makes a missing 28B filter on 0542 more likely
than not; only the field test or a look at the board can tell.

**Field test.** Prefer TWM 9560 (783–803 MHz) with confirmed local coverage. Its centre and most of its bandwidth
lie above sub-band 0. Record which paths the modem selects and measure reception on 218 and 219 separately.
A usable signal on either path establishes reception on that path under the test conditions. A missing signal alone
cannot identify a missing component. Check uplink separately with a confirmed B28 transmission. FET 9435 (778–783 MHz)
fits in both halves, so it can reveal a regression against stock 0542 even when upper-band coverage remains uncertain.

**Field test on 0542 (2026-12-17): 28B receives on the RX-only antenna alone and cannot transmit.** TWM 9560 (PCI 342,
783-803 MHz), the phone locked to B28, the card carrying 0543's split and the twins' calibration. LTE ML1 log 0xB193 gives
RSRP per receiver (`Rx0` device 0, `Rx1` device 1; medians):

| Channel | Paths | Samples | Rx0 (main) | Rx1 (RX only) |
|---|---|---:|---:|---:|
| FET 9310, sub-band 0 | 73 / 74 | 612 | -85.8 dBm | -84.6 dBm |
| TWM 9560, sub-band 1 | 218 / 219 | 34 | -128.7 dBm | -97.2 dBm |

Path 218 is about 31 dB below 219, at the noise floor, while its sub-band 0 twin is level with the other antenna. The uplink
was tuned as intended (27560, rfm device 13, path 220, both antenna switch positions). 0xB062 has 86 preambles on it,
target power ramping from -104 dBm, and no random access response; FET on 9310 was answered at the first preamble 26 times
out of 26. The phone camps on 9560, T300 expires, NAS gives up, so it shows bars and has no service. 218 and 220 share the
28B port 0543 uses, so nothing usable is on that port of this board. That, the 28A of the product page and the 28A limit
below all fit a China board without the part. A 28B part on another port is not ruled out.

So as a PCell the split does harm on 0542 (as an SCell it is usable, below): 9560 can be camped on but not used, and FET 9435 (778-783 MHz), which 28A's filter
passes, is sent to 218 / 220 as well (expected to lose its main antenna and uplink; not measured).

**9560 as a receive-only SCell on 0542 (2026-12-17): it works.** Slot 1 (TWM) set to LTE only, traffic bound to its
rmnet, RRC (0xB0C0), PDSCH (0xB173) and per-antenna RSRP (0xB193) recorded. Same override and split as the field test.

- The UE capability TWM received has 122 combos, 32 with B28. B28 is there receive-only under a B1, B3 or B7 PCell. There is
  **no B8 + B28**. At this site the phone picks B8 3525 by itself, and the network then neither measures nor adds 9560
  (it gave B8 + B7 2850 + B1 250).
- With the band list at B1 / B3 / B7 / B28 (registered without B28 first, then B28 added), the next RRC connection
  measured 9560 and added it in all three configurations seen: PCell B3 1275 PCI 140, PCell B3 1275 PCI 100 and PCell B1 250
  PCI 342. The decoded add (PCI 140) has no UL carrier for 9560, only CQI on the PCell's PUCCH.
- Traffic depends on the cell. Under PCI 140 and PCI 100 9560 had next to none (4 transport blocks, then 0). Under PCI 342:

| Component | Blocks | Passed | Delivered | Average MCS |
|---|---|---|---|---|
| B1 250 (PCell) | 7225 | 91% | 17.3 MB | 18.2 |
| B7 2850 | 6720 | 91% | 13.2 MB | 17.6 |
| B28 9560 | 5734 | 92% | 7.4 MB | 16.9 |

- 9560 ran on one layer (5733 of 5734 blocks). Per antenna it read -127.9 / -97.0 dBm (737 samples), as in the field test.
- This shows the SCell carries data, not that the total is faster: about 30 Mbps in that stretch, against 40 Mbps for
  B8 + B7 + B1 a few minutes earlier on another PCell. There was no like-for-like comparison.

**Blocking 9560 as PCell only (2026-12-17): `blacklist_freq_list`.** `/nv/item_files/modem/lte/rrc/efs/blacklist_freq_list`
(slot 1) and `..._Subscription01` (slot 2) hold LTE DL EARFCNs, u32 little-endian, no header or count. Neither exists on the
phone as shipped, and no MCFG has one; the layout was taken from `/nv/reg_files/modem/lte/rrc/csp/pref_freq_list`, which the
same function reads and 16 MCFGs carry. Written for slot 1 only: `58 25 00 00` (a regular file, `efs_rw.py put`), then the modem
was restarted.

- At start-up it logged `CSP: 1 blacklisted freq read from EFS` for slot 1 and `No blacklist pref freq from EFS` for slot 2.
- SCell: not blocked. With B1 / B3 / B7 / B28 allowed, B1 250 (PCI 342) got 9560 and B7 2850. Two downloads of 90 MB ran at 62
  and 64 Mbps; 9560 delivered 52 MB, 91% of 21,395 blocks, one layer. Why this run was faster than the first was not tested.
- PCell: blocked. With B28 alone allowed the modem acquired 9560, read SIB1, logged `Earfcn 9560 is a blacklisted earfcn`
  and moved on. It then tried FET 9310, where the TWM SIM was refused: with only B28 allowed, slot 1 has no service.
- Not tested: idle reselection and a network-commanded handover to 9560.
- The list goes with the slot, not the SIM. To undo: `efs_rw.py rm` the file, restart the modem.

**9560 on the main antenna through B20's port (2026-12-17): it receives.** 0542's B20 main receive path (69) has the devices
of 28B's (218) with other settings: LNA 69.0 at 03 for 02, switch 51.0 at 02 for 01. B20's downlink is 791-821 MHz, so its filter
should pass 12 of 9560's 20 MHz and the centre. Path 218's chain was set to path 69's, two bytes of the cmn (`a97b8694…`
from `003c8662…`), and the RES left alone. Slot 1 LTE only, PCell B3 1275 PCI 140, 9560 PCI 74 as an SCell, three downloads of
90 MB a run (the last run was cut short after two), old and new in turn, the modem restarted between them:

| Run | Rx0 (218) | Rx1 (219) | Delivered bits per resource block on 9560 |
|---|---:|---:|---:|
| old | -131.8 dBm | -100.9 dBm | 80 |
| new | -101.3 dBm | -101.6 dBm | 153 |
| old | -134.3 dBm | -102.8 dBm | 81 |
| new | -102.1 dBm | -103.3 dBm | 153 |

- Nearly all blocks stayed at one layer. The downloads averaged 63 Mbps (old, nine, three of them before the first logged run)
  and 68 Mbps (new, five), and the single runs overlap.
- No modem crash in either direction. The uplink (220) is not changed and still has no part.
- 219's chain is B20's second path (70) byte for byte, so that antenna has one path for both bands.
- The China OnePlus 15's cards 0301-0305 have B20 (79) on the devices of 28B's main path too. Not tried on one. The Ace 6T's
  0350 and 0355 have no B20.

**9435 back on 28A.** The stock 2.4 switch points are the lowest centre at which each bandwidth fits in sub-band 1 (773 MHz
and half the carrier; field 5 = 1–5 is 3, 5, 10, 15, 20 MHz), so 9435 with 5 MHz (778-783) goes to 28B though it fits in 28A.
`res_subband.py --keep-28a` moves each switch point to the highest centre that still fits in sub-band 0 (788 MHz less half the
carrier), never down: 9495, 9495, 9485, 9460, 9435 for field 5 = 0–4, 20 MHz unchanged, and the same for UL. 9310 and 9435 are then on
28A and 9560 on 28B, for every field 5 value that could apply. `--b20-port` does the above. 0542 with 0543's split and both:
cmn `b9efc571…`, RES unchanged. Computed from the tables; not on the air yet. RFCard Studio 1.4.4 does both.

Written from RFCard Studio 1.4.4 on 2026-12-18 at 00:03 and read back: cmn `b9efc571…`, RES `80d147e7…` as before. Both SIMs in
service and no crash in the first minutes. Reception on 9435 was not measured.

**Which combinations 9560 can be in on 0542 (2026-12-18, from the files).**

- **Four bands: no.** A row has three bands at most, LTE and NR together, one per RX PLL (above). So B1 + B7 + B28 + n78 and B1 + B3 + B7 +
  B28 cannot be built; no OnePlus 13 card has them.
- **B28 receive-only with n78 and one of B1, B3, B7 as PCell: on the phone already.** Not seen configured by the network yet.
- **B8 + B28: not with the stock settings.** On 0542 the two bands use the same parts in different states on both antennas: switch 51.0
  at 09 for B8 and 06 (28A) or 02 (28B through B20's port), and on the second antenna LNA 69.2 at 00 / 02 and switch 61.2 at 11 / 10. The only
  OnePlus 13 cards with the pair, 0680 and 0681, put it on other antenna paths (elements 264, 265, 266), which 0542's low bands
  do not use. Whether a switch state exists that passes both is unknown.

**Photos of the China board: two empty footprints next to the low-band module (2026-12-18).** The RF parts sit on the upper board of
the stack, 3AA569. [WekiHome's teardown](https://www.youtube.com/watch?v=wJgNwn2YnHM) (4:10-4:45, in 4K) shows it without its shields on a
China phone: label 23821 (PJZ110's project number), board 3AA569-0, low-band module marked 77052B, two modules marked 77058L. The
internal photos of the US CPH2655 in its FCC filing show 3AA569-C1, with the same outline and module places.

- Between 77052B and the 77058L beside it the China board has two parts and, above and below them, two groups of nine bare pads with
  solder, about 1.3 x 1.7 mm and 1.5 x 1.1 mm: the size and pad pattern of a duplexer. Both the top view and the angled one show them.
  On the US board the same two places look filled with dark parts (that photo is coarse).
- **28B is an external part on every OnePlus 13 card of this module.** Qorvo's data sheet of a relative, the
  [QM77063](https://www.qorvo.com/products/p/QM77063) (rev 3.0, registers on pp. 19-27), has filters for some bands inside and ports for external
  duplexers: antenna (LB_TRX), PA output (LB_TXOUT) and LNA input (LNA_AUX). Its codes are not this module's, but the cards show the same
  division. 28A, B5 / B26, B8 and B12 have one code each on all 31 cards. 28B, B13 and some cards' B20 move among switch 01 / 02 / 05, PA 07 / 08 / 09 and LNA 02 / 03 / 04: three external ports.
- 0542 uses one of the three, for B20 (switch 02, PA 08, LNA 03). 0543 adds 28B on 01 / 09 / 02, which is dead on this phone. That leaves
  two external ports unused on a China board, as many as the empty footprints.

So the 28B duplexer is most likely not fitted on the China OnePlus 13, and with that 9560 has no uplink over its whole width by any setting (for the part 28A's filter passes, see below). The pads
carry no names: which of the two is 28B is not known, and neither is whether the India board fills it (no photo without shields was
found). Trying 0850's port (05) for the uplink is not worth it: no card of this board, 0540-0543, uses it.

**9560 on 28A's own part (2026-12-18): it receives there too; the uplink depends on where the cell puts random access.** 28A's
transmit filter (703-733 MHz) overlaps the lowest quarter of 9560's uplink (728-748 MHz, 100 resource blocks from 729 MHz). The cell
of the 12-17 field test (PCI 342) has `prach-ConfigIndex` 3 and `prach-FreqOffset` 5 in SIB2: blocks 5-10, 729.90-730.98 MHz, inside
28A. The 86 unanswered preambles of that test went out on the port 0543 names (PA 09), not on 28A's (PA 0a).

- **The build.** On the phone's cmn (`b9efc571…`) path 218 was given path 73's chain (LNA 69.0 03 → 01, switch 51.0 02 → 06) and
  path 220 path 77's (PA 67.0 09 → 0a): three bytes, cmn `2b696dc5…`. RES (`1496ce57…`) and the calibration as they were, slot 1's
  `blacklist_freq_list` removed for the test. `res_subband.py --keep-28a --28a-port` writes the same cmn: every twin with LTE B28
  takes the chain of the path it is the twin of. 221 (n28's transmit twin) is left on the donor's port.
- **On the phone, at another place.** No crash, both SIMs in service. Slot 1 on LTE and B28 only camped on 9560, here PCI 429 at
  about -116 dBm. Five connection requests, 189 preambles (0xB062), no response. That cell's SIB2 has `prach-ConfigIndex` 19 and
  `prach-FreqOffset` 83: blocks 83-88, 743.94-745.02 MHz, outside 28A. (Also nRB-CQI 16, n1PUCCH-AN 72, pusch-HoppingOffset 6.) So
  this run says nothing about 28A's part at 730 MHz; that needs PCI 342. FET's 9310 on paths 73 / 77 was answered at the first
  preamble three times of three during the run.
- **Random access is placed cell by cell.** So even where it works, 9560 as a PCell would work on some cells only, and the phone
  cannot tell before it tries. The blacklist stays.
- **Receiving, same place, 9560 as the cell camped on, 0xB193, one run each:**

| Main antenna through | Rx0 (218) | Rx1 (219) | Samples |
|---|---:|---:|---:|
| 28A's part (switch 06, LNA 01) | -116.6 dBm | -115.8 dBm | 66 |
| B20's port (switch 02, LNA 03) | -118.5 dBm | -116.4 dBm | 34 |

  28A's receive filter passes 793 MHz no worse than B20's. (Yesterday's -132 dBm was the port 0543 names.) RFCard Studio 1.4.6
  uses 28A's part on the China OnePlus 13 and leaves the China OnePlus 15 on B20's port, whose 28A part was not measured.
- The phone was put back as it was (cmn `b9efc571…`, both blacklist files) and read back. Records:
  `subband-candidate-20261216/9560-28a-tx-20261218/`.
- Written from RFCard Studio 1.4.6 at 13:41 and read back: cmn `9dfb2e79…`, the bytes `--keep-28a --28a-port` writes and, decompressed,
  the cmn of the test; RES `1496ce57…` as before; 9560 in both slots' blacklist files. Both SIMs in service afterwards.
- **9560 locked as the PCell works on PCI 472 (2026-12-18 evening, Jason's report).** The blacklist was lifted with RFCard
  Studio's «Allow 28B as the main carrier» (1.4.6 on; `UpperB28.Channels(main = true)`: 9560 out of both slots'
  `blacklist_freq_list`, modem restarted; switched off, the list is written back). With 9560 then locked the phone stays on it
  with service, and RSRP and RSRQ look normal. Read over adb at the time: TWM in service for voice and data on LTE, EARFCN 9560,
  band 28, 20 MHz, PCI 472, CI 28438740 (eNB 111088, cell 212), TAC 22730, no CA, TA 1; RSRP -67 / -73 dBm, RSRQ -9 / -10 dB,
  RSSNR 22. Data in service on the PCell means random access was answered, so this is the first cell where 9560's uplink works
  through 28A's part. Not read: PCI 472's `prach-FreqOffset` (by the reasoning above it should fall inside 28A, below about
  block 20), and the cmn and blacklist files on the phone at the time (taken from the app's switch, not read back). PCI 429 (blocks 83-88) is still expected to
  fail, so the blacklist question above stands: the lock works where the cell's random access sits low, not everywhere.
- **On the move with B28 locked, 19:31-20:12 the same evening (Telecom Watch's station records, `stations.csv`).** The
  phone's serving cell changed 20 times among 12 TWM cells on 9560, 9 eNBs, from PCI 472 to home (PCI 342 / 343): 472, 408,
  111, 82, 81, 51, 469, 343, 295, 139, 342, 74. Jason had Facebook playing the whole way, on foot from a department store
  (PCI 472) to home, with no break: data, and with it the uplink, went through on every cell of the list (the records alone
  list only the cell camped on). No cell's `prach-FreqOffset` was read. PCI 429 (eNB 244059), the
  cell where 189 preambles went unanswered, was not among them.
- **Daily use, 2026-12-18 to 12-20 (Jason's report and Telecom Watch's records, read 12-20 21:49).** Moving around over those
  days with the 1.4.6 card on the phone, Jason met no 9560 cell where the phone had signal but no service, as on PCI 429; on
  the routes he uses such cells are rare. RFCard Studio's «Allow 28B as the main carrier» was still on (`upper_main` true in
  its preferences), so 9560 was out of both blacklists the whole time. What Telecom Watch's `stations.csv` adds (its history
  notes the cell camped on each time the site changes, not secondaries and not failures):
  - TWM LTE camped on 9560: 21 entries, 13 cells, 9 eNBs, PCI 472, 408, 111, 82, 81, 51, 469, 343, 295, 139, 342, 74 and 140.
    All but one are the walk of 12-18 19:31-20:12 above; the other is PCI 140 (eNB 111019) on 12-19 05:44. Of the 42 TWM LTE
    entries from 12-18 19:31 on, 21 are 9560, 12 B3 1275, 5 B1 250, 3 B7 2850, 1 B8 3525.
  - From 12-19 06:00 on the TWM slot camped on B1 250, B3 1275, B7 2850 and NR SA n78 (620736, 634752), never on 9560. 9560
    was still listed among the channels of four eNBs (100101, 103041, 103063, 103068, 12-19 17:45-18:24) while the cell camped
    on was their B1 or B3, most likely as a secondary carrier. On 12-20 the records hold two TWM entries, both NR SA.
  - PCI 429 (eNB 244059) appears in no entry of the history; its cell row was last seen 12-18 17:05, the test above.

  So in these records 9560 carried the PCell on 13 cells and failed on none; the records cannot show a failure by themselves,
  and that part rests on Jason's report. The conclusion above still holds as stated, the uplink works only where a cell's
  random access sits inside 28A, but PCI 429 stays the only cell known to fail, and taking 9560 as the PCell is usable in
  daily use rather than a test.
- **Why 9560 is rarely the PCell in daily use (Jason, 12-20).** The 12-18 runs had B28 locked alone; from 12-19 on nothing
  was locked, and with all bands open the PCell lands on B1 / B3 or NR SA, with 9560 paired with them as a secondary. In
  Telecom Watch's station list Jason sees 9560 paired at those cells with normal RSRP and RSRQ (the values are not in
  `stations.csv`; its band lists only show 9560 at the same cells as the B1 / B3 PCell). A PCI 429 case, signal and no
  service, needs 9560 as the PCell on a cell whose random access sits above 28A; with B28 not locked alone that has not
  come up, and locking B28 alone is a deliberate test setting, not a way to use the phone: B28 alone gives some 10-20 Mbps
  (Jason's figure, not measured here; B28 is a narrow band), too slow for a phone that also serves as a hotspot. Locking
  FET's 9435 alone is the same kind of lab test.

**The B28 limit outside the RF card.** Before that test the modem never tuned to 9560: its band scans of B28 covered
756.8-789.3 MHz, 28A. `/nv/item_files/modem/lte/ML1/update_band_range` limits LTE bands: `<u32 count>` and three
`<u32 band><u32 first><u32 last>` entries, 40 bytes; here 1, 28, 9210, 9510. The modem restores it at each start from the
static NV backup. The one fix-signal-oneplus13 v4.1 serves has it for RF 2 and 3 (record kind 0x02, an EFS path and its
content); the partition of this CPH2653 firmware does not. The Ace 6T's MCFG files carry the same entry.
`oem_nvbk_patch.py --lift-band 28` takes the entry out (38 bytes differ: 6 of the entry, the sub-file's SHA-256). After a
restart both EFS copies read as zeros, all ten calibration files are still the twins' and the modem found 9560.

**B28 / n28 on myron (POCO F8 Ultra, SM8850, 2026-12-17).** The xiaomi.eu OS3.0.310.0 installer selects
`modemfirmware_ww.img` for non-China hardware. All 34 RF cards extracted from that image match its
`mbn_ota.md5sum` manifest. All split B28 and n28. The card selected on any particular handset is unknown.

- **LTE switch points.** Both B28 tables in cmn 2.4 match 0543 and 0850 byte for byte. For field 5 values 0–6,
  sub-band 1 starts at DL EARFCN 9375, 9375, 9385, 9410, 9435, 9460 and 9460 respectively. Add 18000 for UL.
- **Frequency ranges.** The UL and DL limits in cmn 2.6 agree across all 34 cards. In both directions the range
  records' field 4 is 1 for sub-band 0 and 2 for sub-band 1 on 15 cards, as on 0543 and 0850. The other 19
  (1330–1339, 1340–1343, 1345–1347, 1350–1351) reverse those values. Their meaning is unknown.

For each B28 / n28 component in the RES route tables, read the RX and TX path IDs in 5.31 / 5.61 as little-endian
byte pairs (e.g. 24, 1 gives path 280). Follow cmn 1.42 to its twin, check the band and sub-band in 1.43 and compare
the full 1.44 chains. The table counts only paths referenced by the routes. Max RX is the largest number of simultaneous
RX paths for one component, the same for B28 and n28 on each card. An LNA input change means the device or port ID changes.

| Cards | Count | Max RX | Changes LNA input | LTE TX change | NR TX change |
|---|---:|---:|---|---|---|
| 1306, 1310, 1311 | 3 | 4 | Yes | PA and switch | PA and switch |
| 1315, 1316 | 2 | 4 | Yes | PA and switch on one path, none on the other | Same as LTE |
| 1320–1324, 1335–1339 | 10 | 2 | No | PA only | None |
| 1325–1327, 1330–1334, 1340–1343, 1345–1347, 1350–1351 | 17 | 2 | No | PA and switches | PA and switches |
| 1380, 1381 | 2 | 4 | No | PA and switches | PA and switches |

Seven cards have 4RX routes. On 24 cards at least one TX chain changes a switch setting for each technology.
On the other ten, including 1322 and 1335, every n28 TX chain is identical across the split. Switch values are
specific to each board.

**1315 and 1316 in detail.** RX 280 → 284 and 282 → 286 move from LNA 71.7 to 70.6 and change switches
52.11 (06 → 05) and 52.12 (00 → 01). The other five RX pairs have identical chains. LTE TX 288 → 289 and NR TX
298 → 299 change PA 68.1 (0a → 08) and switch 52.11 (06 → 05). LTE 308 → 309 and NR 318 → 319 keep the same
chain through PA 68.2 and switches 258 / 257. The routes can select that second TX path alone or together with
the first. Its use on air has not been traced.

Counting 4RX band entries in RES field 7, both cards have 281 B28 entries in the LTE table and 182 B28 entries in
EN-DC. For n28, 1315 has 503 (231 EN-DC + 272 NR-CA) and 1316 has 518 (232 EN-DC + 286 NR-CA). These counts
include repeated uses of a band across combinations.

**myron as the base card (2026-12-17).** The cards are in a partition of their own: the vendor `fstab.qcom`
(OS3.0.1.0.WPMTWXM) mounts `modem` on `/vendor/firmware_mnt` and `modemfirmware` on `/vendor/modem_firmware`, and only
the second has `image/modem_pr/mcfg/configs/mcfg_ddr/rf/`.

Two cards needed a fix. 1315 and 1316 route n1 + n75 EN-DC combinations with an n1 descriptor `06000f09…`, byte 2 = 0x0f.
Read as two nibbles that is technology 15 at 0 layers, so the row counted one NR component instead of two and its table
looked out of order (1 row in 5.102, 4 in 5.104, 3 in 5.106), which stopped every EN-DC build. Byte 2 is the technology
in bits 0–2 and the RX layers in bits 3–7: 0x0f is NR at one layer. The rows agree: their 5.61 entries hold one receive
path and TX path 109, n1's own. Every other value (0x12, 0x22, 0x17, 0x27) reads as before, and with this all 34 cards'
tables are in order. EN-DC records of six components (5.108, on 1315, 1316, 1335, 1338, 1339) are kept as they are;
none are added.

Each card in turn as the base, alone and merged: 1,156 builds on the 34 cards of `modemfirmware_ww.img` and 1,089 on the
33 of the China `modemfirmware.img` (no 1381), no failure, and the sampled builds are byte for byte the Kotlin port's.
The OnePlus 13's 1,849 builds did not change. Nothing was written to a myron.

**The other files in SM8850 and SM8975 cards.** Every such card read (34 myron, 64 OnePlus 15, 20 OnePlus 15R / Ace 6T,
10 OnePlus 16) also carries small EFS files (MCFG item type 26): `/rfc/device_lut/lut_pid…_mid…_rev….dat`, which names the settings file for a
part by product, manufacturer and revision ID, and `/rfc/device_settings/….dat`, the settings. Card 1315 has 28 of each. No
OnePlus 13 card has any. The override does not write them, and does not need to:

- The modem loads the whole MBN with the override in place too. In the OnePlus 13's restart captures with a stock and a
  modified pair in EFS, `mcfg_ddr.c` loads `rf_config_0542_0_0.mbn`, res and cmn are then read from EFS, every RF device is
  created, and only after that is the MBN unloaded.
- `rfdevice_efs_utils.cpp`, which reads the device files, falls back one file at a time: "read efs failed, try to read from
  ddr", "ddr" being that loaded MBN. The string is in the modem of all five phones (SM8750, SM8850, SM8975).

Copies in EFS would win over a later firmware's. The fallback itself has not been seen in a trace: the OnePlus 13 has no
such file, and, as far as we know, no override has been written to a phone that has them.

**myron's combos without its cards (`five_g_pack.py`, `data/myron-5g.txt`).** As an EN-DC / NR-CA donor a card gives its
records, the route rows that serve them, and, for the path votes, the first route row of each set of components (LTE
rows included). The file holds that for the 34 cards and nothing else, with what the cards share written once: 596 kB of
text against 2.3 MB of MBNs. Left out are LTE CA combos, cmn, and records the tools never build (453 of 1315's 1,771
EN-DC ones: six or more components, or no route row of their own).
With every card of the OnePlus 13 (43), OnePlus 15 (61) and OnePlus 15R / Ace 6T (20) as the base, the merged build with
the file is byte for byte the one with the 34 MBNs (124 of 124), in the app and, on a sample of three, in these tools.

**What the file adds to a phone, and `--donor-new-bands-only` (2026-12-19).** A China OnePlus 15 (PLK110, card 0305) on
China Mobile SA would not stay on n41 with the file's combos in its build, and its modem went down in `trm_rf_alloc.cpp:2441`
(«RF alloc returned FALSE for bands: 0x80 0x0 0x0», 28 times in OPLUS's record, four to five in a row 8 to 29 s after a
restart); without them the same phone ran eight hours on n41. What the file gave that 0305 (the 1.4.9 build, 55 of the
phone's own cards merged first):

| | records | of bands the build has a record of | of bands it has none of |
|---|---|---|---|
| EN-DC | 43 | 40 | 3 (B1 + n41, B19 + n79, B20 + n40) |
| NR-CA | 190 | 190 | 0 |

and 43 band groups (7.1) the build did not have, 336 → 379, used by 101 of the 233. A band group states how one band is
used (bandwidths, layers, SRS switching, UL), so those are bands the phone's own cards use, used in ways they do not.
On the OnePlus 13's 0542 (36 own cards first) it is 415 records, 382 of bands the build has, and 57 band groups, 336 →
393. None of the 233 breaks a rule the tools know: res_audit.py passes the build, every path is the base card's own for
its band, and the three records of n41 alone that the file adds (n41C) are served by rows the card shipped with. Which
of them the modem could not allocate is not found.

So the rule does not depend on finding it. With `--donor-new-bands-only` an `--endc-nrca-donor` card gives a record only
when the build, as it stands when the first such card is reached, has no record of the same bands (LTE and NR apart,
whatever their class), and every band group of the record, with the UL QAM index and TX count the base gives it, is one
the build has. The phone's own records and band groups then stand byte for byte, with no record beside them of bands
they cover: on a network that configures only what the phone's cards were made for, the modem is asked nothing it was
not asked before. 0305 keeps the 3 EN-DC records above; 0542 keeps 26 EN-DC and 1 NR-CA (n28 + n7). Not written to a
phone yet, so that it runs is not shown either.

What it leaves out falls into groups by band set, the band sets of which the two builds do not hold the same records:
64 on 0305, 88 on 0542. A band set counts where the records differ, not their number: where the file gives two records
alike but for a band group, the full build holds the first and the other build the one made of the phone's band
groups. `--donor-whole-bands` gives the named groups back whole, `--donor-held-bands` holds back the named ones alone;
all of them given back, or none held, is the full build byte for byte, and holding the odd ones is giving the even ones
back (0542, the app's build and this tool's the same). RFCard Studio 1.4.10 uses that to ask the phone: on China
hardware with a China SIM, when the modem crashes by itself on a build with the file's combos, it offers to write the
build without the groups as a baseline, see that the modem runs it, and give the groups back by halves, with two
restarts and a look at the registration for each, keeping a record of every step (the app's README has the method and
what it cannot tell). With any other SIM, and until someone agrees to the test, the build is the full one as before.
Run once on the OnePlus 13 (0542, Taiwan SIMs taken for a China one, 12/19 09:13–09:18): the baseline, then all 88
groups, four restarts of 80 s with no crash, and the res left in place the one from before (`1a21e40a…`). SIM 1 came
back on B7 after one restart of the baseline and on B3 after the other, which is why an LTE band is not held to.

**The bands of that message (an inference).** The three words are a mask, highest first, and LTE band n is bit n − 1:
that much the OnePlus 13's crashes show (0x0 0x0 0x5 on B1 + B3, 0x0 0x0 0x85 on B1 + B3 + B8, the carriers Telecom
Watch recorded at those seconds). If the words are 32 bits each and the NR bands follow from bit 62 in the order of
QMI's active band list (libqmi `QmiNasActiveBand`: n1 250, n2, n3, n5, n7, n8, n20, n28 257, n38, n41 259, … n78 269,
n79 270), then 0x80 0x0 0x0 is bit 71, n41 alone, which is the band that phone was on; and the OnePlus 13's
0x20000 0x40000000 0x4 of 12/16 and 12/18 is B3 + n1 + n78, each time while its SIM was on Chunghwa Telecom, which
runs those three. No trace of the allocation itself confirms it.

**The calibration side** (`SubbandCheck`, `SubbandCal`) names no item, variant or phone. It takes every VTNV file in the
backups, finds the static variant from EFS, and requires: calibration on band 28 for every path and technology the cmn says
the card serves it on; EFS holding the dynamic backup's copy (or the built one) of each item it changes, which shows the modem
restores from there; and room in the sub-file. Room was no problem: zlib level 9 packs the files smaller than the backups
have them, so a build shrinks by 3.5–5 kB. That held for the OnePlus 13's two backups and all eleven variants of the static
backup in the CPH2653 16.0.10.600 OTA. The OTAs of PLK110, PLR110, PYB110 and CPH2747 carry no `oplusstanvbk`.

## 4. Seeing why the modem rejects something: F3 and QSH trace

- The modem image ships its QShrink4 string database at `image/pakala/qdsp6m.qdb` in `modem.img`. It is a 64-byte header with magic `\x7fQDB`, followed by zlib-compressed text. `<Content>` maps F3 (0x99) hashes and `<MtraceContent>` maps QSH trace (0x9D) hashes. fgsect/scat's `load_qsr4_hash` documents the format.
- **F3**: `DIAG_EXT_MSG_CONFIG_F` (0x7D) sub-command 5 ("set all runtime masks") with `0xFFFFFFFF` turns everything on, and `0` turns it off. On this phone's userspace diag-router, sub-commands 2 and 3 return a different layout than scat expects, and sub 4 answers `BAD_LEN`. Sub 5 works.
- **QSH trace** is a separate plane: `0x4B` subsystem `0x44` command `0x9001`. The body is `u32 arg_count (=3+N)`, `u32 1`, `u32 1`, `u32 N`, then N × (`u16 client id`, `u16 level`) in ascending id order. The reply is `4B 44 01 90 <u32 status>`, where 0 means accepted, and N = 0 disarms. The layout comes from kismetwireless/kismet `capture_cell_diag/diag_config.c`. On this modem:
  - any list containing id 0 is refused
  - ids 1–127 at level `0xFFFF` are accepted
  - arming one id at a time and decoding the tags shows **RF is client 0x49** and **TRM is client 0x36** (its
    `scouting` lines give every allocated path's rfm device, sig_path and PLL)
  - QSH works without the F3 message masks: arming one id alone, with no modem restart, gave ~4,000 messages a second
    (2026-12-16, 0x36 and 0x49 each for 100–240 s, `qsh-20261216/qshcap.py`)
- **Warning:** arming *all* QSH clients and then restarting the modem made it crash-loop immediately (`nb1_ml1_gm` / `nr5g_ml1_tick` fatal errors, 9 times). Arming only 0x49 was fine. Disconnecting the diag client (`diag_socket_log -k`) cleared the arm.

## 5. Modem-only restart

`/sys/class/remoteproc/<4080000.remoteproc-mss>/state`: write `stop`, then `start`. The phone, Wi-Fi and USB adb stay up, and both SIMs are back in service about 20 s later.

**The kernel counts `start` writes.** A `start` while the modem is already up, or while SSR is bringing it back after a crash, increments the count, and each `stop` only decrements it. An older script wrote `start` five times during a crash loop, after which a single `stop` did nothing. `tools/mss_restart.sh` writes `stop` until the state is really `offline`, then writes `start` exactly once.

## 6. EFS write notes

- The EFS2 sync status (`SYNC_GET_STATUS`) always answered 0 on this modem. Confirm the flush with the kernel's `rmt_storage … Done Write … /boot/modem_fs1|2` line instead. `tools/efs_rw.py` does this.
- Early after boot, the diag channel carries a lot of unsolicited traffic (opcode 0x9E), which can make QCSuper match the wrong response. Retry if a first EFS call fails.
- A QSH-trace arm left on floods the channel with 0x9D packets (85,000 in 4 s on 2026-12-16, left armed from an earlier capture that day), and then every EFS write of the res fails with `unmatched response`. `f3cap.py --qsh-off` disarms it; check with a short count of incoming opcodes before writing.

## SM8975

The OnePlus 16 (PYB110, modem `MPSS.KI.1.0-02874.5`) keeps the RES and cmn of the earlier cards except in two places,
both read off its stock cards. With the fields below, 93–100 % of each card's stock LTE CA records and 79–100 % of its
EN-DC records match a route row of their own card, the rates the 12-byte OnePlus 15R cards reach (92–100 %, 80–100 %).

- **Route descriptors are 10 bytes** (`tools/rf_descriptor.py`): bytes 0–1 band × 4 + 2 for UL, as before; byte 2 RX
  layers in the low nibble (2 or 4), 0x10 on the UL component, 0x80 on contiguous NR carriers; byte 3 low bits 2 on
  contiguous NR carriers, else 1; bytes 4–5 UL and 6–7 DL bandwidth (100 kHz); byte 8 technology << 5 (2 LTE, 7 NR) |
  UL class; byte 9 DL class. Tables 190–252 also use bit 0 of the code and bits 11+ (n28 and n41 variants); the
  LTE CA and EN-DC tables (36–44, 100–106) never do. There is no 5.66.
- **cmn path chains** are field 42 instead of 44 (43 / 44 became 41 / 42); the RFFE table is unchanged.
- **Card files carry a version**, `rf_config_0601_0_0_0170.mbn`. Cards 0650, 0651 and 0660 come twice, `_0170` and
  `_0173`; in each pair one is a stub without a combo or route. Both hold the same `/rfc/0650_0_res.dat`.

The generator runs unchanged on top of these fields; a donor in the other layout is refused. Nothing has been written
to an SM8975 phone.


## OnePlus 12 / SM8650: legacy cards, DLFS and the remaining EFS question (2026-12-19)

This is a different card format and loading path from the SM8750/SM8850 work above. The inputs were the public PJD110 17.0.0.100(CN01) and CPH2581 17.0.0.100(EX01) OTAs (both `MPSS.DE.5.0-02708-LANAI_GEN_PACK-1`), and a real OnePlus 12 EFS dump supplied separately (1,646 files, card 513, `aa545_cn_dvt`, modem 02491). The firmware and the phone that supplied the EFS dump therefore run different modem builds. No OnePlus 12 was written during this research.

> Correction (2026-12-20, fourth round): `02708` is only the label in the package's `verinfo/ver_info.txt`. The modem binary of both packages reports `MPSS.DE.5.0-02491-LANAI_GEN_PACK-1.60417.299` (`QC_IMAGE_VERSION_STRING` in `modem.b13`, `.b27`, `.b40`; the string `02708` does not occur in any segment). The EFS dump reports `…02491-…1.60417.273`, the build string found in PJD110 16.0.1.300 among the nine packages read (other packages may carry it too, see below). So the baseline is the same and the difference is the OEM sub-build, .273 against .299. Wherever this document says «the 02708 modem», read «the 17.0.0.100 modem, 02491 .299». Details in «Versions, a positive control, and the vendor's own initialiser» below.

### What the firmware and the real EFS contain

- There is no `modem_pr/mcfg/configs/mcfg_ddr/rf/rf_config_*.mbn`. The legacy cards are files such as `modem_pr/so/513_0_0.mbn`; the modem also has old-style `mcfg_hw.mbn` and `mcfg_sw.mbn` containing individual NV items and EFS files.
- The real `/rfc/` has only `rffe_scan`, no override. Card 513 has 84 LTE CA records. Card 511 has the same 84 apart from the uplink QAM index. A rough byte search over 34 cards for the 15 distinct manufacturer/product pairs in the phone's RFFE scan left only 511, 512 and 513 containing all 15. The overseas 1,215-combo cards each lacked four. This is evidence against simply renaming an overseas card, not a full electrical compatibility proof.
- The public CN and Global packages have byte-identical `/mdb/lte/plmn2cacombos_lte.mdb` (45,780 bytes, SHA-256 `82fc46e02fe5bc48ac9b47413e039cfe623130cade611866e9fd4e832a2735f6`) and `/mdb/nr/plmn2cacombos_nr.mdb` (1,322 bytes, SHA-256 `4c91201bb4f2762ed1855ebaee5d16ba8ed0ce5c05a61b476f7a2b5050ecca43`).

### The MDB experiment, and why it is not the RF-card override

The LTE MDB was parsed and rebuilt offline. It contains an index stream and 66 zlib-compressed CA-list streams, with 246 PLMN index entries. PLMN 466-97 / 466-99 / 466-89 share stream 3 (216 entries); 466-01 / 466-06 / 466-88 share stream 5 (273); 466-11 / 466-92 share stream 6 (234). All 67 stock streams also recompress byte-exactly with zlib level 6.

A simulation took `41C-3A-1AA-mAll`, already present in the 466-01 list, and appended it to the 466-97 list: 216 → 217 entries, 45,780 → 45,783 bytes, SHA-256 `0b29b550484b9598b84978583ab8b45125b187d7070e2c93e635e273fb7ffbd4`. Every other stream stayed unchanged. A mocked DIAG EFS2 endpoint accepted it in 90 writes, returned the same hash on readback, completed sync, and accepted the stock file back with its original hash. The modified file and machine-readable report are in `out/op12-mdb-sim/`.

That experiment does **not** establish a usable way to add modem capability:

- The real EFS copy of this MDB is 45,781 bytes, one byte longer than the copy shipped in both OTAs. The simulated replacement therefore does not match the live file's container and must not be flashed as-is.
- This MDB is a per-PLMN list, not the base card's complete capability table. The stock 466-01 list already includes `7A-3A-1A` and `28A-3A`, although card 513 has neither. Adding an entry to a PLMN list cannot create a combination the selected card does not advertise.
- The NR MDB in this firmware has only Japanese (440-xx) PLMN overrides, no Taiwan-specific entry to edit.

### Rebuilt legacy cards and the DLFS loader

`tools/legacy_lte_ca.py` can read and rebuild the legacy 50-byte LTE records, add resource descriptors the base card can express, extend the ELF, and rebuild its MBN v7 SHA-384 segment. Two scratch builds used base 513 and donor 516, with the donor's uplink QAM indexes changed to 513's values:

| Build | LTE CA | Bytes | SHA-256 |
|---|---:|---:|---|
| small | 84 → 93 | 405,368 | `486d15dfdc71c9b733f105bbdb356dd06ed01df4377cb6e9d43a528e2c4cafd9` |
| all missing | 84 → 501 | 425,792 | `312b6958131d681d970e503ba4363362241dc891564f8c8534e473fbbebdcd6d` |

Both rebuilt files parse and pass their internal hash checks. A mocked EFS2 write of the 501-record file took 832 chunks and read back byte-exactly, with the other 1,646 real-EFS files unchanged. The mock wrote `/dlfs/513_0_0.mbn`; later loader analysis showed that this is not an EFS location the card loader reads, so this was only a transport test.

Read-only disassembly of the card-loading functions in the public PJD110 02708 modem gave these results:

- Card files are opened through RFS (files supplied by Android), not EFS. `/dlfs/` is a virtual prefix used by the dynamic loader, not an EFS override directory.
- The loader does read `/nvm/msf/dmm/dlfs_ext_cust_param` from EFS at initialization. Its content is a path string of up to 180 bytes, which replaces the default read-only card directory; `/readwrite/` is accepted. This provides a directory redirection mechanism without bind mounting, but it does not bypass card authentication.
- The loader checks the segment hashes and authenticates the card through `dlfs_auth_img`. On a device whose hardware secure-boot state is enabled, a modified card with the preserved OPLUS signature is rejected. Recomputing SHA-384 does not regenerate that signature. `/nv/item_files/msf/dlfs_img_verify_err_fatal` controls whether an authentication error is fatal; it is not a verification bypass and should not be created as an experiment.
- Consequently, bind mounting a modified card reaches the same authentication check. This conclusion is from the loader code, not an on-phone authentication attempt, and it does not answer whether a separate EFS resource table can alter advertised combinations.

An unlocked Android bootloader is not evidence that this hardware authentication is disabled. On Jason's OnePlus 13, `/proc/bootconfig` reported `verifiedbootstate = orange` and `device_state = unlocked`, while `/proc/oplus_secure_common/secureType` and `oplusboot.secure_type` were 3. Public OnePlus kernel code defines 0 as off, 1 as on, 2 as stage 1 and 3 as stage 2; the driver derives this value from the hardware security registers. The OnePlus 12's value was not read. The `getprop` values `green` / `locked` on that rooted OnePlus 13 were hidden by a module and were not used as evidence.

### The remaining open path

`/rfc/radio_resources_selection_table_hw0513_fs0000` is a real EFS resource-table entry on this platform. The message strings found so far suggest that it describes radio-resource selection, while the advertised combination list comes from the card itself. That distinction has only been established from strings, not from the functions that consume the table. NV item 28874 still has a parser, but its query interface is marked disabled.

The next code paths to check are `rfc_cmw_radio.cpp` and `rf_endc_band_combos_algorithms.cpp`: whether a table read from EFS can affect the combination list used for UE capability advertisement, or only the resources used after the network selects a combination. Until those consumers are traced, the SM8650 EFS route is not closed by the DLFS result alone.


### A new unsigned candidate: NV 28874 and the internal CA table (2026-12-19, later)

The 513 dynamic symbols and relocations give a more precise answer than the strings-only analysis. Its `get_rrc_ca_table(this, a, b)` is at `0x1dba4`. It returns one of two tables, and the caller chooses which with its second argument:

```text
if a != 0: return NULL
if b == 0: return *(0x5f058)   // GOT, relocated to 0x3894c
else:      return *(0x5f054)   // GOT, relocated to 0x5f2e0
```

`0x3894c` is `rfc_hwid513...final_rfm_band_bw_class_combo_info_table_sub_cap_high`, 16 bytes of initialized data: four pointers, to the LTE, NR, LTE + NR and NR + NR combo tables (see «NR, EN-DC and SA» below). `0x5f2e0` is `...final_rfm_band_bw_class_internal_combo_info_table_sub_cap_high`, 16 bytes of BSS, zero in the file. All 34 legacy cards in the PJD110 firmware have both symbols. The card's own code reads the two GOT entries only in this getter and never writes the internal table.

**Correction (2026-12-19, evening).** Two earlier readings of this getter in this section were wrong. It does not test whether the internal table is non-empty, and it does not prefer the internal table at stock boot. `p0 = cmp.eq(r2,#0)` is evaluated on the incoming argument, in the packet before `r2` is reused for the GOT load. The stock card's 84 LTE combinations therefore come straight from the initialized table at `0x3894c`, with nothing filled in at boot, and the internal table is a second, empty list that a caller asks for by flag. Nothing found so far writes it, so there is no evidence that NV 28874 or any other file feeds it.

NV item 28874 (`RFNV_LTE_CA_BW_CLASS_COMBO_I`) is a separate candidate. The PJD110 QDB still contains `rflte_nv_populate_ca_bw_class_combo_nv`, including its decompression, allocation and «New structure is updated» messages, and `rflte_nv_parse_band_combos.c`. The real EFS dump has no `/nv/item_files/rfnv/00028874`. Its ID (`0x70ca`) sits in a table of NV IDs in `modem.b27` (file offset `0x3e3c08`, after the `rflte_mc_meas.c` strings), which fits the item being read when present; the reader was not traced. The old query function `rflte_mc_get_lte_ca_band_combo_support` only logs that it is deprecated, and `rf_get_lte_ca_combo_pointer` logs two separate failures, `rfc_get_rrc_ca_table returned NULL` and `rf_lte_band_bw_class_combo_ptr is NULL`. Which data the second pointer holds, the card's table or the parsed NV, has not been traced. Parser presence alone does not prove that this build advertises what the NV item lists.

The public [denysvitali/ca-combos-editor](https://github.com/denysvitali/ca-combos-editor) and its [format document](https://github.com/denysvitali/ca-combos-editor/blob/master/docs/FORMAT.md) provide an independent 201/202 parser and writer. For an offline test, 513's 84 records were converted into DL 201 / UL 202 entries (six 4-byte slots per 26-byte entry). The DL MIMO mapping used was `2→2, 3→4, 6→2, 8→4, 15→8`, inferred from the route descriptors. UL QAM indexes are not represented in this NV format. Two records already built for the small signed-card experiment were added: `7A-3A-1A` and `28A-3A`.

| | stock NV | modified NV |
|---|---:|---:|
| CA records | 84 | 86 |
| DL + UL entries | 168 | 170 |
| Uncompressed bytes | 4,372 | 4,476 |
| zlib bytes | 397 | 408 |
| Uncompressed SHA-256 | `c29a919c0ac5578435d13d00ebea58625b91a4c0017d088ddceb3bc232ea84a3` | `47163d54968019e5b4e5fd66b699537edfcb6c26c4f268f6cfc1f9aaf9499fb7` |
| zlib SHA-256 | `793526e5106f9b8782f3d564151d03105f597fc421786a76cefb8c2691e39212` | `2a1a3e031d1283a1bb10ebf18a1931bdde47292770c0e4355b77e153990981ed` |

The first 84 records are unchanged. The public parser reads both files correctly and reports the two added combinations at the end (`DL: 7A2-3A4-1A4 / UL: 7A-3A`, `DL: 28A2-3A4 / UL: 28A-3A`). `go test ./...` passes for ca-combos-editor. A mocked DIAG EFS2 endpoint loaded all 1,646 real EFS files, accepted the 408-byte item, read back the same hash, synced, and removed it with `stat` returning ENOENT; every pre-existing file stayed unchanged. Artifacts are in `out/op12-nv28874-sim/`.

This keeps a no-mount route open for LTE only: if this modem build advertises from the parsed NV 28874, capability can change without modifying or re-signing the legacy card. The missing proof is the consumer, not the file format: write the item on a phone and compare 0xB0CD, or trace what `rf_lte_band_bw_class_combo_ptr` points to. The other EFS resource-table path (`rfc_populate_mc_pll_sel_lut_from_efs_dat`) is still a separate question.


### What the relocation and MCFG checks establish

The GOT entries are `R_HEX_GLOB_DAT` relocations, so they resolve to the addresses of the two table symbols. That says where each table is, not which one a caller gets: the getter's second argument decides that (see the correction above).

All 444 `mcfg_hw` / `mcfg_sw` profiles in both the CN and Global firmware were also checked for a type-1 NV item with ID 28874 (`0x70ca`). None contains it, and the real EFS has no `/nv/item_files/rfnv/00028874`. A stock OnePlus 12 therefore runs without this item, and its LTE combinations are the card's.

**Superseded (2026-12-19, late night).** The getter that LTE RRC uses was traced afterwards: it returns the card's LTE table and NV 28874 is not on that path (see «The EFS radio-resource table, and where the declared list comes from» below). The next paragraph is kept as written at the time.

The practical result is an unsigned test path for LTE with one open question. The modified NV item is valid, the public parser accepts it, and the mocked EFS2 write/readback/rollback works. What still has to be shown on a OnePlus 12 is that 0xB0CD changes when the item is present. No signature and no mount are involved.


### NR, EN-DC and SA (2026-12-19, evening; corrected after tracing the consumer)

NV 28874 is an LTE item. It cannot carry EN-DC or NR-CA, and nothing like it was found for NR: `rf_nr5g_nv.c` has 87 messages in the QDB and none is about combinations.

The four pointers of the card's final table are one table per technology. On 513:

| Table | Symbol suffix | Records | Record |
|---|---|---:|---|
| LTE CA | `lte_combos_info_table` | 84 | 50 bytes, band and class in the record |
| NR (SA single carrier and NR-CA) | `nr5g_combos_info_table` | 37 | 40 bytes, uint16 band-group indexes ended by `0xffff` |
| EN-DC | `lte_nr5g_combos_info_table` | 40 | 40 bytes, same layout |
| NR + NR | `nr5g_nr5g_combos_info_table` | 0 | (its array is the BSS address `0x5f2e0`) |

Of 513's 37 NR records, 15 have one band group and 22 have two. Contiguous carriers are inside a band group, not extra band groups: the table also contains `n41C`, `n78C` and the three-carrier `n78D`. Of its 40 EN-DC records, 36 have two band groups and 4 have three. The Global 516 has 1,470 NR records (30 / 273 / 698 / 469 with one to four band groups) and 973 EN-DC records. `tools/legacy_lte_ca.py` reads and writes the LTE table only.

The modem takes the NR and EN-DC tables from the card through `rfm_get_ca_combo_pointer_v2` (`rf_endc_band_combos_algorithms.cpp`: «CA Combo table not supported for tech LTE. Use rf_get_lte_ca_combo_pointer for LTE table», «CA Combo table is not populated for tech %d»). The RF source for these combinations is therefore the signed card. This does not mean that every string accepted by NR RRC can become an RF-supported combination.

The earlier attempt to turn the uint16 values directly into the order of the `n41AA;…n105AA;` strings in `modem.b27` was wrong. It produced impossible LTE bands and bogus stock strings. The actual data path is `nr5g_info_per_band_*` → band-group index → `NR_band_group_table_high`. The packed 12-byte group has RAT and band in word 0, DL class in its high bits, and DL/UL class, bandwidth and antenna fields in the following words. The public [legacy_rfcard_parser.py](https://github.com/jason-akw/qcom-rfcard-mbn-parser/blob/34014129df3d4a98dcd1b5e96c14d0926589d984/legacy_rfcard_parser.py) independently reads all 37 NR and 40 EN-DC records on 513 and gives the same addresses and counts as the dynamic symbols. Its output is what the corrected simulation uses.


### `cap_band_combo_v2`: the actual consumer and its RF boundary (2026-12-19, later)

`cap_prune` is an allowlist: [MT-TECH's worked example](https://mt-tech.fi/en/modify-cap_prune-to-change-5g-en_dc-sa-ca-combinations-on-qualcomm-5g-devices/) says explicitly that it reduces the hardware-defined list and cannot add to it. `cap_band_combo_v2` is a separate input and must not be inferred to have the same semantics merely from its name.

The first CLADE attempt was also invalid: it treated `modem.b31` as one continuous bitstream and produced broken control flow. The correct [qualcomm-clade2](https://github.com/AlecDusheck/qualcomm-clade2) v1 format has independent 64-byte records and a separate exception pool for literal records. Using compressed size `0x26a28c0`, dictionaries at `0xc6ec0000` and the exception pool immediately after that stream produced 40,511,680 bytes with 692 `<unknown>` lines. The first 4,096 records disassemble with no unknown instructions. The earlier candidate addresses based on the bad disassembly are discarded.

The consumer is now traced:

1. `cap_band_combo_v2` is registry item 16 in the `NR5G_RRC` table, with capacity `0x7530` (30,000). Its default value area is empty. `0xc65056f4` is its getter. At `0xc63b05a4`, the capability initializer calls that getter with `global+0x1a430` as its destination. The same registry family's `cap_add_bw` exists in the real EFS as `/nv/item_files/modem/nr5g/RRC/cap_add_bw`, confirming the path family used by the test; `bc_info_db` is separately under `/nv/reg_files/modem/nr5g/rrc/config/`.
2. In `0xc63e19e8`, source 1 selects this buffer at `0xc63e1aa4` and reads it at `0xc63e1ac4`. Source 2 is the PM string and source 3 is `cap_prune`. This matches the QDB message that the valid sources are `cap_prune/cap_band_combo/pm_string`.
3. `0xc63e1c54` calls the common string parser at `0xc63ed60c`. Thus this is an actual read-and-parse consumer, not just a registry name or a diagnostic string.
4. `0xc63e19e8` takes its source in the stack word at `+4` and a mode in the word at `+8`. Mode 1 is the validating branch: at `0xc63e20f0` it calls `0xc63e5b94` for each candidate, failure jumps to `0xc63e226c` and skips it, `0xc63e0c48` compares RAT, band, class, bandwidth and antenna fields against RF candidates, and at `0xc63e123c` the component count must equal the number of matched RF components. Any other mode jumps (`0xc63e1d10`) to `0xc63e23a8`, which allocates three lists and copies every parsed combination into them by type with no comparison against RF.

**Correction (2026-12-19, night): which branch `cap_band_combo_v2` takes.** The earlier text here said that `nr5g_rrc_cap_efs_get_add_band_combo` uses the validating branch. It does not. That function (`0xc63e35a8`) passes source 1 as a constant and hands on its own caller's stack word as the mode, and its only caller (`0xc63b0c0c`) writes 0 there. The validating branch is what the other caller of `0xc63e19e8` uses (`0xc63dd608`: mode 1, source from a register), which is the `cap_prune` / policy-manager string path in `nr5g_rrc_capabilities_ca_common.c`. So the RF-record comparison describes `cap_prune`, and `cap_band_combo_v2` is parsed and copied without it.

What happens next was read as far as the capability builder. The three lists land at `+0x19a40`, `+0x19a48` and `+0x19a50` of the capability context (MRDC, NR-CA, NR-DC; an earlier version of this sentence had the first two the wrong way round, corrected 2026-12-20 from a run of the parser). In the builder (`0xc5e85b48` on), when all three counts are zero it calls `0xc63b346c`, whose messages are «RRCCAP_PM:MDB not found» and «RRCCAP_PM:PM string not found for current PLMN»: the per-PLMN string from `/mdb/nr/plmn2cacombos_nr.mdb`. When any count is non-zero it skips that call and feeds the three lists to `0xc63dcc74`, once per type. `0xc63dcc74` converts every listed combination and counts each one; it has no branch that drops one. So `cap_band_combo_v2` and the MDB string are two sources of the same thing, a configured combination list, and the EFS file wins when it has entries.

**Superseded (2026-12-19, late night): see «The EFS radio-resource table, and where the declared list comes from» below.** Both messages were located afterwards, neither is a filter on this file, and the «wrongly decoded immediates» were a wrong base address, not a decoding fault. The paragraph is kept as written at the time.

Not found: the code behind «Envelope cap check failed! Ignore EFS combo:%d» (`nr5g_rrc_capabilities_ca_common.c` line 17935) and «RRCCAP: No RF supported band combo indices found for configured band combo» (`nr5g_rrc_capabilities_ca.c`). By their wording a later stage maps each configured combination onto the RF list and drops what has no counterpart, which would make the file a selection from the card's combinations and not a way to add to them. That stage has not been read, so whether it needs an exact RF record or something looser is open. The decompressed `modem.b31` used here also has 33,726 jumps to addresses outside every segment (for example `jump 0xa8fa370c` where the neighbours have `jump 0xc62a3720`), so some extended immediates are decoded wrongly; it is good enough to follow these functions, not to prove by search that a reference does not exist.

### Corrected direct-EFS simulation (2026-12-19, later)

**Correction (2026-12-19, night).** This simulation models the validating branch, which `cap_band_combo_v2` does not take (see above), so its match / no-match column says what `cap_prune` would keep, not what this file does. The statement that `B1+B3+n78` and `n28+n78` are «absent from the stock NR MDB for both 466-97 and 466-01» is true only because `/mdb/nr/plmn2cacombos_nr.mdb` has nine entries, all Japanese (440-10, 440-11, 440-20, 440-01 and 440-50 to 440-54), and none for any 466 PLMN; the real EFS dump does not contain this file at all. Nothing shows that a stock OnePlus 12 withholds these two combinations in Taiwan.

Three positive controls have exact RF matches in 513:

| Combination | Test string | RF match in the offline model |
|---|---|---|
| `B1+B3+n78` | `b1A[4]-b3A[4]A[1]-n78A[4]A[1];` | match |
| `B7+n40` | `b7A[2]A[1]-n40A[2]A[1];` | match |
| `n28+n78` | `n28A[2]A[1]-n78A[4];` | match |

Three negative controls deliberately do not have a full RF match:

- `n77+n78`: `n77A[4]A[1]-n78A[4]A[1];` — n77 and n78 exist separately, but no complete `n77+n78` RF record exists on 513.
- `B7+B7+B3+B3+n40`: `b7A[2]A[1]-b7A[2]A[1]-b3A[4]A[1]-b3A[4]A[1]-n40A[2]A[1];` — five components; 513's EN-DC records have at most three band groups.
- `B7+B3+n40`: `b7A[2]A[1]-b3A[4]A[1]-n40A[2]A[1];` — the individual bands exist, but this complete three-component record is absent.

The model checks exact ordered RAT/band, DL class, UL class and antenna patterns against the public parser's 37/40 card records. It does not model bandwidth because these probes omit it. This is a static model derived from the traced validation, not an execution of the modem parser or the UE capability encoder.

The old 794/468-byte files and their hashes are withdrawn: their band mapping was wrong, the claimed preserved stock combinations were not the card's combinations, and `b7AA-b3AA-n40A` described three components rather than the intended five. The corrected files are:

| Path | Contents | Bytes | SHA-256 |
|---|---|---:|---|
| `/nv/item_files/modem/nr5g/RRC/cap_prune` | the three positive controls | 73 | `14f785f088c8a72088b8b798a11babea1f12d6b5dfd40ac1db373250486641e8` |
| `/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2` | the three positive and three negative controls | 187 | `3418a25079d7371913ac1bcebe44df5980d0e9d807af11a66d2c28df85eea658` |

A mocked DIAG EFS2 endpoint loaded 1,646 real EFS files. Each test file was written in one chunk, read back with the same hash, synced, and read back with the same hash after a simulated reboot. Every pre-existing file stayed unchanged. Deletion followed by sync returned ENOENT on stat. Artifacts and the machine-readable results are in `out/op12-nr-efs-sim/`, including `simulation-report.json`; the script is `tools/emu/op12-nr-efs-sim/simulate.py`.

**Answer for the OnePlus 12 (rewritten 2026-12-19, night).** `cap_band_combo_v2` can be written to EFS without a mount, and the modem reads it. It is a configured list that takes the place of the per-PLMN MDB string. For a Taiwan SIM there is no MDB string to displace, so the likely effect of the six-string diagnostic file is that the phone advertises at most those six NR and EN-DC combinations instead of the card's 37 and 40: do not write it as it is. A test of whether a combination outside the card can be added should list all of 513's records plus the candidate, and its outcome depends on the later RF mapping, which is not traced. Even if such a combination were advertised, the card's resource tables (`ca_pll_sel_tbls_*`) have no route for it, and what the modem does when the network configures it is unknown. `card513-combos.txt` was checked independently against the 12-byte band-group table (RAT in bits 0-1, band in bits 2-10, class from bit 11, UL flag in bit 7 of byte 2) and is right.

### The EFS radio-resource table, and where the declared list comes from (2026-12-19, late night)

On the OnePlus 13 a combination needs two things in RES: a row in the RRC table (what the modem declares) and a route table (which radios serve it). This section asks where each of the two comes from on the OnePlus 12. Everything below is read from the PJD110 02708 modem; nothing was written to a phone.

**Addresses.** The CLADE-compressed `modem.b31` is stored at `0xc4490000` but runs at `0xd8000000`. The 33,726 «jumps to addresses outside every segment» reported earlier are jumps to the uncompressed segments, printed `0x13b70000` too low because the disassembly used the storage address: adding `0x13b70000` puts 264 of the 300 most common targets on function entries of the other segments. The decompressed image is therefore sound. (Corrected 2026-12-20: it was sound for what was read here, but 888 of its words were wrong and the low-priority half of the code was missing; see «The whole CLADE image» below.) Addresses in this file stay in the storage view; add `0x13b70000` for the real one. The second ID that many QDB messages carry (`0xd9…`) is the real return address of the logging call, so a message can be located directly: «Envelope cap check failed! Ignore EFS combo:%d» has `0xd9f4b270`, which is `0xc63db270` here.

**Routes: an unsigned EFS table, searched before the card.** `/rfc/radio_resources_selection_table_hw%04d_fs%04d` (`hw0513_fs0000` for this phone) is read at RF initialisation by `rfc_populate_mc_pll_sel_lut_from_efs_dat` (`0xc4816418`, called from `0xc4d43724`). Its parser gives the layout:

| Offset | Field | Check |
|---|---|---|
| 0 | u32 magic | must be `0x12345678`, otherwise «The radio resource EFS file has been destroyed» |
| 4 | u16 version | must be 2 |
| 6 | u16 hwid | must equal the active card's hwid |
| 16 | first technology block | |

A technology block starts with a u16 technology (accepted: 0, 1, 2, 3, 4, 7, 8; 7 is NR5G and 8 is LTE + NR5G in the same numbering `rfm_get_ca_combo_pointer_v2` uses) and a u16 number of combinations; the combinations start 16 bytes into the block. Each combination has a u16 running index, a u16 number of band groups (at most 12) and a u16 number of radios (at most 17), then one entry per band group (its index, a PCell flag, technology, band, UL and DL layers, TX and RX bandwidth in kHz, the radios it uses) and one per radio (maximum RX bandwidth, RX and TX indexes). Blocks repeat until the end of the file, at most seven. The exact entry layout was read afterwards and is in «The two files, built and simulated» below.

The table is used. `rfc_ca_search_mc_bg_entry` (`rfc_cmw_radio.cpp`) logs «Searching EFS CA LUT», then «EFS CA resources found? %d», and only then goes on to the card's `rfc_ca_pll_sel_tbls`; the call is at `0xc481ba48`. `rfc_get_sc_radio_options_v2` does the same for a single carrier («EFS Search: tech %d band %d», «Resources from EFS: rx sigpath %d and %d, tx sigpath %d», `0xc459eaec`). So the half that on the OnePlus 13 is the route table can be supplied on the OnePlus 12 by an EFS file, with no signature and no mount, and it takes precedence over the signed card.

**Declared list at the RF level: the signed card, with no EFS substitute.** The modem-side wrapper `rfc_get_rrc_ca_table` (`0xc4596750`) calls the card's getter through its vtable with the third argument fixed at 0, so it always receives the final table (`0x3894c` on 513), never the internal one. Its own argument, combined with a global byte, goes into the second argument, for which the card returns NULL unless it is 0: a sub-capability selector, not an internal-table flag. The wrapper copies the four pointers to a global that nothing else writes. `rf_get_lte_ca_combo_pointer` (`0xc49989c0`) returns the first of them, so the `rf_lte_band_bw_class_combo_ptr` of its error message is the card's LTE table, not the parsed NV 28874. `rfm_get_ca_combo_pointer_v2` (`0xc49987fc`) returns the second for NR5G and the third for LTE + NR5G, and NR RRC copies those two at start-up (`0xc63b12a8`, `0xc63b12cc`). Nothing was found that makes NV 28874 part of what LTE RRC is given. This corrects the earlier statement that the caller chooses the internal table with the getter's last argument.

For LTE this closes the EFS route as far as it can be closed without a phone: the declared LTE list is in the signed card, `lte_rrc_cap_efs.c` only prunes («Prune CA combos from EFS»), and the route table from EFS has nothing new to serve.

**Declared list in NR RRC: the configured list is turned into tables without consulting RF.** Two corrections to the previous section first:

- «RRCCAP: No RF supported band combo indices found for configured band combo» is not a filter on an EFS list. Its two sites (`nr5g_rrc_capabilities_ca.c` lines 5821 and 6398) sit among «LTE and NR intraband-ENDC frequencies are Overlapping, Trigger RLF», «srs-carrier-switch validation failed» and «Checking if LTE combo is part of Supported MRDC combo»: it is the check of a combination the network has configured.
- «Envelope cap check failed! Ignore EFS combo:%d» is the call at `0xc63db26c`, in `0xc63da4b8`. That function is called only from `0xc63dd548`, the `cap_prune` / policy-manager string function, after its validating parse. The check itself is `0xc63e6438`, which the build from the RF tables also uses (`0xc63baa2c`). It is not on the `cap_band_combo_v2` path.

For `cap_band_combo_v2` the builder goes straight from the three lists to `0xc63dcc74` (`0xc5e85bb8` on). Read again, that function frees the old table of the type, allocates a new one (count, 40-byte combination records, 12-byte band groups, the card's layout) and fills it from the configured list. A band group is looked up among the band groups already put in the new table and appended when absent; the card's tables are not read. At the end it sizes the per-band-group capability array of that type from the new band-group count. The policy-manager path ends in the same three calls (`0xc63b5e5c` on), and its message «New PM String available, len:%d, PM report_other_bc_allowed:%d» shows what such a list is for the modem: the combinations to report, with a flag for whether others may be reported too.

The consumers were read afterwards (next section): the capability is built from these tables, and no comparison with the card was found on this path.

**Where this leaves the OnePlus 12.**

| | Declared list | Routes |
|---|---|---|
| LTE CA | signed card only | EFS table first, then card |
| NR-CA, EN-DC | signed card at the RF level; in RRC a configured list (`cap_band_combo_v2` or the per-PLMN string) is built into tables without an RF check, consumer not read | EFS table first, then card |

Adding an LTE combination needs a modified card, which a phone with secure boot enabled rejects. Adding an NR-CA or EN-DC combination has a candidate recipe that touches no signed file: list it in `cap_band_combo_v2` together with all of the card's own combinations, and give it a route in the radio-resource table. Both files are built and simulated in the next section.

The public repositories of the three authors of `jason-akw/qcom-rfcard-mbn-parser` were checked again for this (Fronsipswu, h3nnes, jason-akw: the parser, `qc-combo-dumper`, `qcom-band-menu`, `mtbtool-android-app`, their forks of `qcom-efs-browser` and `uecapabilityparser`). None writes an RF card, `cap_band_combo_v2`, `cap_prune` or the radio-resource table. The NR RRC items their apps do write are feature switches (`cap_control_fdd_ul_mimo`, `cap_limit_rf_mimo`, `cap_nrca_downgrade_1cc`, `cap_feature_band_nr_v2` and similar). The «full X75 efs_override set» in the parser's commit `2181b18` is a set of `*_res.dat` cards (the commit names `1153_0_res_8_3_1_n41_n28_v6.dat`, and the two commits before it add Quectel UBI images and bare `res.dat` input), the format the OnePlus 13 uses, not the legacy ELF cards of the OnePlus 12.

### The two files, built and simulated (2026-12-19, late night, continued)

**What consumes the configured tables.** Each capability container (MRDC, NR-CA, NR-DC) has a mode byte (`+0x7e5`, `+0x7e0`, `+0x820` of the three containers). The build from the card at start-up sets it to 0 (`0xc63b1588`); `0xc63dcc74` sets it to 1 when the configured list has entries (`0xc63dce5c`), and `0xc63da10c`, called before the three conversions, clears it. The builders read it: `0xc63d6144` takes a combination from the card's table with `0xc63fba38` when the byte is 0 and from the configured table at `+0x198ec` with `0xc63fba44` / `0xc63fbd4c` when it is 1, and then indexes the per-band-group array that the conversion sized from the configured table. `0xc63d35d4` and `0xc63d67f8` are the same for the other two types. So with `cap_band_combo_v2` present the capability is built from the file's combinations. On this path (parse in mode 0, conversion, builders) nothing compares a combination with the card's tables, and the envelope check is not called. The 0xB826 logging function (`0xc5e860b0`, `nr5g_rrc_log.c`) confirms the two sources: it logs the card's tables as «Band combos read from RF» and these tables as «Band combos read from efs cap_prune».

This is a static reading of one firmware build. It says that a combination listed in the file is advertised whether or not card 513 has it; it has not been run. When the network later configures a combination, `0xc63c1780` looks it up with `0xc63db730`, which searches the indexes of the same containers, so the lookup follows whichever table the container was built from. **Corrected on 2026-12-20 (last section): it does not. Each container has two indexes, and this lookup reads the card's one whatever the mode byte says.** One of its callers (`0xc63c34f0`, «Checking if LTE combo is part of Supported MRDC combo») then reads a combination from the card's table pointer at `+0x1cb9c`; whether that is right for a container in mode 1 was not followed.

**Exact layout of the radio-resource table.** All integers are little-endian. «skipped» bytes are read past or read and discarded by the parser.

| Part | Bytes |
|---|---|
| File header | u32 magic, u16 version, u16 hwid, 8 skipped |
| Technology block | u16 technology, u16 combinations, 12 skipped |
| Combination | u16 index, u16 band groups (1 to 12), u16 radios (0 to 17) |
| Band group | u8 index, u16 skipped, u8 PCell (1 = yes), u16 band (13 bits kept), u8 technology (3 bits), u8 UL layers (2 bits), u8 DL layers (4 bits), u32 TX bandwidth, u32 RX bandwidth (both in kHz, divided by 100 when stored), u8 radios used by this group, then one u8 radio index per radio (only the first is read; the rest are taken as consecutive), then one u8 MAX_RX_BW_MHZ enum per radio (at most 0x15) |
| Radio | u8 index, u8 skipped, u8 RX entries (at most 4) |
| RX entry | u8 index, u8 nibble a, u16 RX signal path, 2 skipped, u8 nibble b |
| after the RX entries | u8 skipped, u8 TX entries (at most 2) |
| TX entry | u8 index, u16 TX signal path, u8 skipped |

Every index must equal its position, otherwise the parser stops with a «MISMATCHED» message. RX entries 0 and 1 share one pair of nibbles of the radio's first word and entries 2 and 3 the other pair. The field names are the parser's own (its log line prints «is pcell, rftech, rfband, ul/dllayers, num_radio, radio_idx, is_ilna, tx/rxbwkhz»), and `rfc_get_sc_radio_options_v2` prints the first two RX values and the first TX value as signal paths.

**The card's own routes.** They decode with the existing descriptor module. `<tech>_sr_rsrc_sub_cap_high` has 16-byte rows (a word of four nibbles, four RX signal paths, two TX signal paths, a mask word): 124 LTE and 106 NR rows on 513. `<table>_pll_sel_search_key_entries_sub_cap_high` has one entry per route: (index into `bg_infos`, resource row) per band group, then a flags word. On 513 `DC_7A_n78A` is B7 with LTE row 4 (RX 61, 64; TX 66) plus n78 with NR row 12 (RX 130 to 133; TX 135), and LTE `7A-3A` is B7 row 4 plus B3 row 39 (RX 47, 49). 513 has no route and no declared combination for B7 + B3 + n78.

**Value domains (2026-12-19, continued).** The search that uses the table (`0xc4813c30`, called from `rfc_bg_search_mc_efs_pll_sel_lut`) compares each stored band group with a request entry: technology equal, band equal, PCell flag equal, requested TX bandwidth not above the stored one, and DL and UL layers equal or not above, depending on a flag. The card's own search (`rfc_ca_pll_sel_entries_binary_search`) compares the same request entry with the card's `bg_infos` descriptor and takes the fields from the same bit positions. What the parser stores for a band group is therefore the card's 12-byte descriptor: bit 1 of word 0 is the PCell flag (the descriptor module's «has UL»), bits 2 to 14 the band, byte 2 the technology (2 LTE, 7 NR) and the DL layers, byte 3 the UL layers and the number of radios, byte 4 the radio index, then TX and RX bandwidth in units of 100 kHz. The file's values are the descriptor's values, and its bandwidths are in kHz. This also corrects the layer order given by the parser's log line: the two-bit field is UL and the four-bit one DL.

A stored radio matches a card `sr_rsrc` row in its first 14 bytes, and the row's first word is what the OnePlus 13 section calls v[0] and v[1]: one hex digit per receive pair for the receiver, then one per pair for the RX PLL, with the same values (0x43 + 0x33, 0x65 + 0x44, 0x87 + 0x55, 0xF3 + 0xF3). In the file, RX entries 0 and 1 carry the two receiver digits and entries 2 and 3 the two PLL digits, so all four entries are needed even for a 2RX row. The MAX_RX_BW_MHZ enum is taken to be the low five bits of the row's last word (5 on 20 MHz rows, 7 on n28, 10 on 40 MHz rows, 19 on n78 and n41); that is inferred from the values, not read from code.

Checked on 513: of its 130 LTE, NR and LTE + NR routes, 123 convert (7 have a band group on two radios, which the converter does not handle), what the modem would keep for each band group equals the card's descriptor in every compared byte, and no stock route puts two bands on one receiver, as on every SM8750 / SM8850 / SM8975 card.

> **Superseded the same night.** The candidate in the next paragraph (B3 row 75) and the two hashes in the table below it were replaced: see «Blind test, sibling cards, the vendor parser in an emulator, and a corrected candidate». Row 75 holds no receiver of the other two bands, but it uses B3's first two receive chains next to B7, which no stock route of this card does.

**The candidate.** B7 + B3 + n78 is absent from 513, both as a declared combination and as a route. The first attempt took B3 from the stock LTE `7A-3A` route (row 39, receiver 8) next to n78 row 12 (receivers 7 and 8): two bands on one receiver, the condition that made the OnePlus 13 crash. Of the 14 B3 secondary-cell rows in stock routes, four hold no receiver of the other two and share no signal path; two of those are row 75, which the stock `DC_1A-3A_n78A` already pairs with n78 row 12. The candidate is B7 row 4 (receiver 3; RX 61, 64; TX 66), B3 row 75 (receivers 5 and 6; RX 41, 44, 47, 49) and n78 row 12 (receivers 7 and 8; RX 130 to 133; TX 135), after the stock `DC_7A_n78A` as a control.

**The combination strings.** The stock per-PLMN strings in `/mdb/nr/plmn2cacombos_nr.mdb` show the grammar this modem is fed: LTE `b3A[4]A[1]`, `b42C[4,4]`; NR with a bandwidth after each layer count, `n78A[4:100]A[1:100]`, `n257I[2:100,2:100,2:100,2:100]G[2:100,2:100]`. The parser counts combinations by `;` up to a NUL (`0xc63dbf54`) and is given the start of the buffer for all three sources. `cap_band_combo_v2` was rebuilt in that form: all 37 NR and 40 EN-DC records of 513, each checked against the card record it came from and against the stock token shapes, plus `b7A[2]A[1]-b3A[4]-n78A[4:100]A[1:100];`.

| EFS path | Bytes | SHA-256 |
|---|---:|---|
| `/rfc/radio_resources_selection_table_hw0513_fs0000` | 325 | `5c5d15140fe6c7efca2019619b645e09578041302e11a52909443cb69936230c` |
| `/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2` | 2,313 | `cbe29aa880651f2c21ed37e06bde1f0b7f08db1f130fa1f4b82da4e389474755` |

Both passed the mocked DIAG EFS2 write, readback, sync, simulated reboot and removal against the 1,646 files of the real dump, with every other file unchanged. They are in `out/op12-rr-sim/`; `tools/legacy_radio_resource.py` holds the parser port, the writer, the card reader and the two converters.

> **Superseded the same night.** Two statements of the next paragraph no longer hold. The skipped bytes were tested with the vendor parser in an emulator and do not matter. And the on-phone step it proposes (the 77-string control alone) was dropped: an unchanged baseline cannot show that the file is read, so the check is by addition (77 + 1). See the next section.

**What is still not established.** Nothing here has been written to a phone. The bytes the parser skips are zero in the file, and what the vendor tool puts there is unknown. The two bandwidth-class bytes of a band group and the upper bits of a resource row's last word exist in the card and cannot be carried by the file; the search does not compare them, and what else reads them was not followed. The string parser itself was not read, so a combination string is known to have the stock shape, not to be parsed as intended. And the reading that `cap_band_combo_v2` is advertised as listed is static. The first on-phone step that tests the least is the control alone: write a `cap_band_combo_v2` that lists exactly the card's 77 combinations and check that 0xB826 and service are unchanged (`cap_band_combo_v2.control-77`, 2,275 bytes, SHA-256 `0d5b113409271eb9ce8e25a4a6ddc14b6584cb69fd15667bfd9b280cb799bab9`).

### Blind test, sibling cards, the vendor parser in an emulator, and a corrected candidate (2026-12-19, night)

Four things were asked of the two files above: rebuild a stock combination blind, compare with sibling SM8650 cards, run the vendor parser on the files, and keep the 77 stock strings as the baseline while adding one. The lessons of the OnePlus 13 section were to be applied beyond receivers. The first two changed the candidate.

**What a route occupies.** A legacy card has one `<tech>_band<N>_rx_path_info` and `_tx_path_info` table per band, in 104-byte entries with the signal path at +8 and a device number at +10. RX devices are 0 to 11 and TX devices 12 and 13, the same numbering as on the OnePlus 13. A receiver digit d of a resource row stands for devices 2(d-3) and 2(d-3)+1, and its PLL digit is 3 + (d-3)/2, so receivers 5 and 6 are two receivers on one PLL. A signal path is listed on one or two devices (B3 path 42 on devices 0 and 4, path 41 on 4 and 8), and every TX path on exactly one.

The 34 cards of the PJD110 package (`modem_pr/so`, ten hardware families) were read with this: 53,785 routes in the LTE, NR and LTE + NR tables.

| Check over all stock routes | Result |
|---|---|
| RX path sits on a device its `path_info` lists for the row's receiver digit | 91,730 of 91,790 (the 60 others are intra-band n77 routes of the large cards, not explained) |
| TX path is listed on exactly one device | 15,367 of 15,367 |
| Two different bands on one receiver, one RX PLL or one RX device | 0 routes |
| Two different bands on one TX device | 6 routes (cards 601 to 603, an n1 row with two TX paths) |
| Two different bands with a signal-path number in common | 1,431 routes |

So distinct path numbers are neither needed nor enough; receivers, PLLs and devices are what stock never shares. A band group on two radios (n78 at 200 MHz) does not name a resource row but an entry of `nr5g_rsrc_indices_maps_2radio_arr_sub_cap_high`, a pair of rows (12 and 15 for n78 on 513, receivers 7/8 and 5/6). These are the seven routes the previous section could not convert, and the reason its count said «123 of 130».

Two notes on the row's last word. Its low five bits depend on the receiver, not only on the band: n78 is 19 on receivers 7/8 and 16 on 5/6, on 513, 516 and 540 alike, so the value has to be copied from the row that is used. Bits 6 to 8 take the values 1, 2, 3, 4 and 6 and differ between rows that are otherwise identical (LTE rows 40 and 70 of 513); bits 9 and up are always set. The EFS file cannot carry them and what reads them is still unknown.

**Blind test.** For a stock three-band LTE + NR route: hide every stock route with the same set of bands, rebuild it from what is left, then compare with the hidden answer.

The method that produced the earlier candidate (take the stock two-band anchor, add the third band from any row that holds no receiver of the others) failed on 513's only testable case. For `DC_1A-3A_n78A` it rebuilt B3 as row 42 (receivers 5/6, RX 42, 45, 48, 50); stock has row 75 (receivers 5/6, RX 41, 44, 47, 49). For `DC_3A-1A_n78A` it kept n78 on receivers 7/8 and put B1 on 5/6; stock has B1 on 7/8 with its other path set and n78 on 5/6. Same receivers, different signal paths: the path set a band uses depends on which other bands are active, and a receiver check does not see that.

The method was changed to require stock backing for every pair of bands: a pair of front ends (RX paths, TX paths) is backed when some stock route has both bands at once, each using at least those RX paths and exactly those TX paths. Receivers are then assigned so that every path is on a listed device and no two bands share a PLL. Result of the leave-one-out test with this method (at most 100 targets per card; cards of one family are near copies, so one card per family is shown):

| Card (family) | Targets | Testable | A stock route is among the builds | Top build has stock's signal paths | Top build equals stock, receivers included |
|---|---:|---:|---:|---:|---:|
| 502 (aa549 T0) | 100 | 49 | 46 | 44 | 25 |
| 516 (aa549 PVT) | 100 | 68 | 62 | 58 | 32 |
| 536 (aa578) | 21 | 9 | 8 | 6 | 5 |
| 540 (aa579) | 100 | 72 | 58 | 40 | 23 |
| 513 (aa545, this phone) | 2 | 0 | | | |
| all 34 files | 1,280 | 789 | 700 | 612 | 346 |

«Not testable» means that with the combination hidden no stock route backs one of its pairs, and the method declines to build. That is the case for both targets of 513: its only three-band LTE + NR combination is B1 + B3 + n78, and B3 as a secondary cell next to n78 exists nowhere else on the card. What the test shows: where the method builds, stock's own route is among the builds in 89% of cases and the first choice has stock's signal paths in 78%; the receiver assignment matches stock in only 44%, so which of the valid receiver assignments the vendor tool would pick is not predicted. What it cannot show is whether a build that differs from stock would work.

**What this means for B7 + B3 + n78 on 513.** B7 has two receive chains on this hardware (paths 60 to 65). In all four stock routes that have B7 together with B1 or B3, the other band uses only its third and fourth chains (B3 RX 47, 49 or 48, 50; B1 RX 28, 30 or 29, 31) and is declared with two layers. The candidate of `abc4eb0` put B3 on all four chains (row 75) next to B7 and declared `b3A[4]`: it passes the receiver check and has no stock backing for the B7–B3 pair. It was wrong, and it is the kind of route the OnePlus 13 section warns about.

With every pair backed there are two builds, with the same signal paths and different receivers:

| | B7 (PCell) | B3 | n78 |
|---|---|---|---|
| Chosen | row 4: receiver 3, RX 61, 64, TX 66 | row 39: receiver 8, RX 47, 49 | row 32: receivers 5/6, RX 130 to 133, TX 135 |
| Alternative | the same | receiver 6, RX 47, 49 (not a row of the card) | row 12: receivers 7/8 |

The chosen one consists of three stock rows: B7 and B3 exactly as in the stock LTE `7A-3A` route, and n78 on the row stock uses in `DC_3A-1A_n78A`. B7 transmits on device 13 and n78 on device 12, as in the stock `DC_7A_n78A`. The three earlier and current routes as an offline regression (`legacy_radio_resource.py audit`): the first try (B3 row 39 with n78 row 12) is rejected for a shared receiver, PLL and RX devices; the `abc4eb0` route for the unbacked pair; the chosen route passes.

**Sibling cards.** Twelve of the 34 cards have B7 + B3 + n78 in stock (502 to 508, 516, 517 of family aa549; 540 to 542 of aa579); none of the aa545 cards (510 to 513) do. Their encodings are the ones above: same entry size, same device numbering, same receiver and PLL digits, same MAX_RX_BW values. With B7 as PCell both families keep n78 on receivers 7/8 and put B3 on PLL 4: aa549 with four chains (`3343` + `4465` + `5587`), aa579 with two (`f3f3` + `f4f6` + `5587`, B3 declared with two layers). aa549 keeps the B3 signal paths of its LTE `7A-3A` route and moves them from receivers 7/8 to 5/6. That is the shape of the alternative above; the chosen build is the other shape, which 513 itself uses in `DC_3A-1A_n78A`. Path numbers were not carried over from other hardware.

**The vendor parser, run.** `qemu-system-hexagon` 11.1.3 (machine `V66G_1024`, flat 4 GiB) was loaded with the segments of the modem image at their virtual addresses and the decompressed CLADE image at 0xd8000000, and single functions were called through the debugger stub. GP is 0xc445f000 (segment 30; `gp+0x1cd10` holds the 4/3 load factor a hash-table sizing routine multiplies by). Replaced by stubs: heap allocation and release, the message routines (their arguments were recorded and resolved with the QShrink database), the hardware-ID getter (513) and one precondition call. Everything else is the firmware's own code.

| Run | Result |
|---|---|
| `rfc_radio_resource_get_all_combinations_from_efs` on the 325-byte table | returns 1; logs «There are 2 band groups», «2 radios», «return byte_index 152», «3 band groups», «3 radios», «return byte_index 325», «END EFS processing» |
| What it stored | the five band groups and five radios are byte for byte what `memory_band_group` and `memory_radio` predict |
| The 85 bytes the port ignores, set to 0xFF, to 0xA5, to random values, and each alone to 0xFF | same return value and identical stored data every time |
| 480 single-byte corruptions of the bytes the port does read, given to both | same verdict in 470; in the other 10 the port refuses and the vendor accepts (an RX entry count above 4 is clamped to 4 by the vendor); nothing the port accepts was refused by the vendor |
| `rfc_bg_search_mc_efs_pll_sel_lut` for B7 (PCell) + B3 + n78 as declared | found; the result points at the candidate's radios |
| The same with fewer layers (1, 1, 2), or with smaller TX bandwidth | found |
| B3 asked with four layers; B1 instead of B3; B7 as a secondary cell; the three bands in another order | not found |

So the skipped bytes do not matter to this parser, the stored form is understood, and the table answers the request the declared string leads to. Two things follow for the declaration: the string must not ask for more layers than the route has (hence `b3A[2]`), and the search is order-sensitive. The table follows the card's own order (LTE PCell, LTE secondary, NR); whether the modem builds its request in that order for an EFS entry was not run.

The NR RRC string parser (`0xc63e19e8`, source 1, mode 0) was started the same way on the 77-string file. It reads the string (2,275 bytes), sets up its lists and logs «Start processing … combo from EFS/PM str», then asks for the duplex mode of the first band through a routine at run address 0xdc82aae4, which lies outside the decompressed image (which segment holds it was not found), and which reads band tables filled at boot. It was not taken further: stubbing that lookup would replace vendor behaviour with a guess. How many of the 77 strings parse, and whether the 78th reaches the capability tables, are therefore still a static reading.

**The two files (77 + 1).** The 77 stock strings are kept as they are and one is appended; nothing is removed.

| EFS path | Bytes | SHA-256 |
|---|---:|---|
| `/rfc/radio_resources_selection_table_hw0513_fs0000` | 325 | `610fd198ca7dd17385a34f1f24ff0e6dc52da9c2df3f1755244ed5fb583ed94a` |
| `/nv/item_files/modem/nr5g/RRC/cap_band_combo_v2` | 2,313 | `86a8e3adb6e29c27af0dafed81d6c77ef61133b0e73678b619403f4346aa8e5b` |

> **Superseded.** The list was rebuilt with the LTE bands in ascending order (next section); its hash is now `4749add2…`. The table is unchanged.

The table holds the stock `DC_7A_n78A` route as a control and the chosen route. The list is the 77-string baseline (2,275 bytes, SHA-256 `0d5b1134…`) followed by `b7A[2]A[1]-b3A[2]-n78A[4:100]A[1:100];`: its first 2,275 bytes are the baseline, and the stock string of the control route, `b7A[2]A[1]-n78A[4:100]A[1:100]`, is among the 77. Both files passed the mocked DIAG EFS2 write, readback, sync, simulated reboot and removal against the real dump again.

**How the addition is to be checked on a phone (not done).** An unchanged baseline proves nothing by itself: a modem that ignores the file shows the same 77. The evidence is the added item.

1. Before writing: record 0xB826 with its source field and the UE capability (MR-DC and NR band-combination lists).
2. Write both files, restart the modem, record the same two again and the F3 messages of `nr5g_rrc_capabilities_efs.c` and `rfc_cmw_radio.cpp` (`tools/f3cap.py`, `tools/f3decode.py`).
3. The file took effect if 0xB826 names the EFS source and lists 78 combinations, the first 77 equal to step 1 and the 78th `DC_7A-3A_n78A`, and the UE capability carries the new combination with two layers on B3. «[78] valid combo parsed from EFS/PM string» and «END EFS processing» are the matching F3 lines.
4. 77 unchanged and no 78th: the file was ignored or the entry dropped; the F3 lines («No valid combo parsed», «Envelope cap check failed», «String too short») say which.
5. The route is only exercised when a network configures B7 + B3 + n78; «rfc_bg_search_mc_efs_pll_sel_lut … found? 1» is the line to look for.

**OnePlus 13 lessons, applied.**

| Lesson | State for this candidate |
|---|---|
| Two bands on one receiver or PLL crash the modem | excluded; checked on devices, not only digits; the old route is caught |
| A receiver group the phone does not have | excluded; only rows and devices of card 513 are used |
| Two uplinks on one TX device | excluded; B7 on 13, n78 on 12, as in stock |
| Path numbers are two bytes; a path must belong to the band and direction | excluded; rows are read as 16-bit paths and each path is checked against the band's `path_info` |
| Distinct path numbers do not make a route valid | applied; the receive-chain conflict between B7 and B3 was found this way |
| Declared and routed must agree | layers, bandwidth and PCell agree with the route, and the vendor search finds it; the request order is an assumption |
| A crash that static rules did not explain (B1 PCell on the OnePlus 13) | open; static checks are not proof |

**Still not established.** Nothing was written to a phone. The three upper bits of the resource row's last word are lost in the file. The receiver assignment is one of two valid ones. The string parser was not run to the end. Antenna-switch conflicts are covered only through stock backing of each pair, not by reading `asp_conflict_matrix`.

### Known-answer test, a second review, and what changed (2026-12-19, late night)

**The OnePlus 13 cannot calibrate the emulator.** The idea was to run the files that are known to work on the OnePlus 13 (card 0542) through that phone's modem code in the same emulator. Its modem image cannot be loaded: every segment but the first few kilobytes has a byte entropy of 8.00, including the one that holds plain ASCII on the OnePlus 12 (`devcfgManage…`), with file size equal to memory size. That holds for firmware 15.0.0.402, 16.0.10.600 and the phone's own `modem` partition backup. The SM8750 image is encrypted at rest; only the phone's secure loader sees the code. The OnePlus 12 image (SM8650) is plain apart from CLADE.

**Known answers from the same firmware instead.** Stock routes are data the real modem uses, so they serve as the test set: all 168 single-radio routes of card 513 (31 + 43 + 14 LTE, 14 + 27 NR, 35 + 4 LTE + NR) were written as one 18,433-byte table with three technology blocks and given to the vendor parser and search in the emulator, one request per route built from the card's descriptor.

| | Result |
|---|---|
| Parser | returns 1, reports 168 combinations, «END EFS processing» |
| Search finds the route | 168 of 168 |
| Radios returned, read through the result's pointer | 162 are the route's own rows; 6 are the rows of another stock route with an identical request |
| Not found, or other radios | 0 |

The six are routes the card tells apart by RX bandwidth class. The EFS search prints the two class bytes and does not compare them: requests with class 0, 1, 2 or 3 give the same result. The candidate and the control were rechecked the same way: the search returns, byte for byte, the 20-byte radios of rows 4, 39, 32 and of rows 4, 12.

The same was done with a card of other hardware that has B7 + B3 + n78 in stock: all 770 three-band LTE + NR routes of card 516 in one 133,242-byte table. The parser reports 770 combinations; of 104 routes searched (the eight B7 + B3 + n78 routes and every eighth of the rest) all 104 are found with their own rows.

This tests the emulator, the file format and the request layout against 168 routes instead of two. It is still not a phone: the expected answers are this repository's reading of the card.

**What the outer function does (static, with the firmware's own message texts).** `rfc_ca_search_mc_bg_entry` (`0xc481b9…`) reads a flag byte at `0xc4461a47`; when it is 0 the EFS table is not searched at all. Otherwise it logs «Searching EFS CA LUT», calls the search with its last argument 0, logs «EFS CA resources found? %d», and on a miss goes to the card: the card's table getters, then `rfc_ca_bg_entries_binary_search`. The last argument selects the layer rule: 0 accepts a request with fewer layers than the entry, 1 requires equal layers (both run in the emulator). The flag byte is set to 1 in `rfc_populate_mc_pll_sel_lut_from_efs_dat` only after `efs_get()` and the parser succeeded. On a parse failure it logs «EFS parse faild» and raises a fatal error only if `/rfc/radio_resrc_sel_tbl_crash_efs_read_fails.dat` exists; that file is not in the real dump, so a malformed table is skipped and the card is used. The one precondition stubbed in the emulator is the «RFC Not Present» check.

**Second review (GPT-6.3 Astra, read-only), verified here before acting.**

Changed:

- *Order of the declared string.* In the 77 stock strings the LTE bands are always in ascending order, also when the second one carries the uplink (`b1A[4]-b3A[4]A[1]-n78A[4:100]A[1:100]`); the reviewer counted 0 exceptions in 8,910 multi-LTE combinations of the 34 cards. The 78th string is now `b3A[2]-b7A[2]A[1]-n78A[4:100]A[1:100];`. The route keeps its own order (PCell first), which is the order the search key has in the card's tables. `cap_band_combo_v2`: 2,313 bytes, SHA-256 `4749add2e03c041607112ce2d92de73e45b59d4aa3b24ce3ee5c7deed26ff271`; the first 2,275 bytes are still the baseline.
- *Layers against the row.* `audit` accepted a four-layer band group on a two-path row. In 148,412 parts of stock routes the DL layers never exceed the RX paths of the row and a band group with UL layers always has a TX path; both are now checked (0 of 55,126 stock routes flagged, the bad example is refused).
- *0xB826 expectations.* The log has separate MR-DC and NR-CA lists with a source field each. The addition should show as MR-DC 40 → 41 and NR-CA 37 → 37, compared as sets per list and source, not as «a 78th entry».

Open, in this order of weight:

1. *The 77 are unchanged as strings, not as capabilities.* **Answered on 2026-12-20, see the next section: the records are rebuilt with fixed defaults and differ from the card's in 140 of 143 band groups.** A component of a stock combination is a 12-byte group, and a string carries only band, bandwidth class, bandwidth and layers. On 513, 11 of the 44 component strings stand for two different groups (ten differ in `num_tx_meeting_combo_pc`, `n78C…` in `srs_carrier_hop`), and every one of the 77 combinations has a non-default value in a field no string can express (`srs_tx_switch_type` 1, 3, 4, 7; `num_tx_meeting_combo_pc` 0, 1, 2; `max_scs`; `ul_qam_cap_index`; field names are those of the newer card format). What the conversion fills in for these when the list comes from the file was not traced. Until it is, writing even the 77 baseline strings may alter what the phone advertises for stock combinations, and the phone check has to compare the UE capability of the 77, not only their presence.
2. *The check at `0xc63c34f0`* (card table pointer `+0x1cb9c` with a container built from the file) is still not followed. **Followed and run on 2026-12-20, see the last section: it reads the card's table through the card's index, and so does the validation of every configured combination.**
3. *Transitions.* Going from B7 + n78 (n78 on receivers 7/8) to the candidate moves n78 to receivers 5/6 while B3 takes receiver 8. Stock does the same on this card (`DC_3A_n78A` has n78 on 7/8, `DC_3A-1A_n78A` on 5/6), so there is precedent, and the alternative assignment has the mirror problem when n78 is added to LTE `7A-3A`. What the modem does during the move was not looked at.
4. *Dual SIM.* `rfc_dsda_alloc_get_next_option` has its own «Searching EFS CA LUT» messages and a key with a subscription ID, so the table is in play there too. A first phone test should be with one SIM.
5. *Blind test.* 240 of the 1,280 sampled targets have a stock answer inside a retained four- or five-band route, which makes them easier than the 513 case; the column «receivers included» compares paths and the first word, not layers or the last word. And on 513 the B3 – n78 pair is backed only by the two `DC_1A-3A_n78A` routes, through a superset of RX paths.

The phone procedure of the previous section is amended accordingly: capture from before the modem restarts; judge 0xB826, the over-the-air capability and an actual configuration as three separate results; fix SIM, PLMN and firmware; and read both files back and compare hashes before and after the restart.

### The whole CLADE image, the string parser run to the end, and what the file does to the 77 stock combinations (2026-12-20)

The open item with the most weight was what the modem puts into the fields a string cannot carry. It is answered here by running the vendor code. The answer changes the plan: listing the 77 stock strings does not leave the 77 stock combinations as they were.

**The code image was incomplete.** The string parser stopped at «a routine at run address 0xdc82aae4 outside the decompressed image». That address is code, in the half of the CLADE region the first decoder did not produce. The region's configuration is at file offset `0x3e1d8` of the modem ELF: compressed stream at physical `0x93490000`, declared size `0x5400000`, then `0x95b90f80` and `0x95b33000`. Read with the public [CUB3D/CLADE_rs](https://github.com/CUB3D/CLADE_rs) (Unlicense, commit `5d51045`) and the `clade_pd_params` structure of the public Hexagon SDK header `clade_api.h`:

| Part | Where (stored view) | What it is |
|---|---|---|
| High-priority lines | `0xc4490000`, 632,995 chunks of 64 bytes | one 64-byte line per chunk, read from the front of the chunk; run address `0xd8000000` |
| Low-priority lines | the same chunks, read backwards from the end | chunk `2j` and chunk `2j+1` each end with a bit-reversed header (5-bit length in bytes, 12 bits of a pointer) and up to 239 payload bits; together they are line `j` at run address `0xdc000000` |
| Low exception area | `0xc6b33000` to `0xc6ec0000` | the rest of a low line: 64-byte blocks below `0xc6b90f80` (6,014 blocks, the area is exactly full), blocks of up to 32 bytes above it |
| Word 16 of a literal high line | file offset `0x9193000`, the start of segment 35 (`0xbcb00000`) | one word per literal line; the 888 literal lines carry the indexes 0 to 887 in order |
| Dictionaries | `0xc6ec0000`, 3 × 0x2000 bytes | as before |

The first decode took the sixteenth word of literal lines from the bytes after the compressed stream, which are zero, so 888 words of the high image were wrong. The place was found by predicting two of them from the repeating instructions around them (`0d6076xx`, `f32013xx`) and searching the image: one hit, the start of segment 35.

| | Before | Now |
|---|---:|---:|
| High image, instruction words `llvm-objdump` cannot decode | 692 | 66 |
| Low image (316,497 lines, 20,255,808 bytes) | not decoded | 0 of 5,063,952 words undecodable |

SHA-256: high `b7828a46dd71b2cf2e34a75be4b15a7c3aac9ae7335c6dbe2b7c3fedc0198b1b`, low `bc0a422d1ae7912e5c3faede9271304cd6cb970bd8f82531e1dfeb96f7418fd1`. The earlier runs were repeated on the corrected image with the low half loaded at `0xdc000000`: the known-answer test of card 513 gives the same 168 combinations, the same 175,608 instructions and the same 162 + 6 answers, and the candidate table parses in the same 7,458 instructions with the same messages. `0xdc82aae4` turns out to be a two-instruction trampoline to a bit test at `0xc44ae25c`.

**Band types.** The parser asks whether a band is FDD, TDD, SDL or SUL through four bit masks in zero-initialised memory (`0xc390d938 + 0x5d0`, `+0x610`, `+0x650`, `+0x690`), so in an emulator that has not booted every band is «none of them». The modem fills them in `0xc656c094`: it waits for a flag that RF initialisation sets («Waiting for RF Init»; the flag is stubbed as set, like the «RFC Not Present» check) and then runs bands 1 to 261 through `0xc63a60f8`, a switch of constants. Run in the emulator (16,971 instructions) it gives 26 FDD bands, 19 TDD (n34, n38 to n41, n48, n50, n51, n53, n77 to n79, n102, n104, n257 to n261), 4 SDL (n29, n67, n75, n76) and 5 SUL (n80 to n84). That is the 3GPP classification, which also says the low half is decoded correctly.

**The parser, run as the modem calls it.** `nr5g_rrc_cap_efs_get_add_band_combo` (`0xc63e35a8`) was called with its caller's arguments (`0xc63b0c0c`) on the 2,313-byte file, after the band-type initialisation. Stubbed: the context getter, a lock, the heap, the message routines.

| | Result |
|---|---|
| Instructions | 200,888 |
| Its own message | «[78] valid combo parsed from EFS/PM string» |
| Lists | MRDC 41, NR-CA 37, NR-DC 0 |
| Other messages | 18 × «RRCCAP: Invalid BW default is set, num_of_cc[0]», one per NR band group without an uplink; it comes from the step below and changes nothing |

So all 77 stock strings and the added one are accepted by the vendor parser, and the added one lands in the MRDC list. This replaces the static reading in the earlier sections.

**What the parser leaves in a band group.** After parsing, the same function passes each of the three lists through `0xc63e3680`. For every NR band group it does the following; LTE band groups are not touched:

| Field (names of the newer card format) | Rule |
|---|---|
| `dl_bw_per_cc`, `ul_bw_per_cc`, the two antenna fields | filled from the bandwidth class only when the string left them zero |
| `max_scs` | always overwritten: 4 for a band above 255, else 2 for TDD, else 1 |
| `srs_tx_switch_type` | always overwritten: 6 when the band is n78, 1 for every other band (the comparison is with the constant `0x138`, band 78 shifted by two) |
| `ul_qam_cap_index` | always overwritten: 2 |

Nothing between this step and the conversion reads the card: `0xc63da10c`, called before the three conversions, only clears state.

**The conversion.** `0xc63dcc74` was then run as the builder calls it (`0xc5e85bb8`, `0xc5e85be0`) on empty containers, with its two per-band bookkeeping calls (`0xc63d9130`, `0xc63d9370`) stubbed because they need structures built at boot. It sets the mode byte to 1 and builds 41 combinations with 87 band groups (MRDC) and 37 with 59 (NR-CA). The band groups are copied as the previous step left them. In the 40-byte combination record it writes the band-group indexes, the count and a flags word made from four bytes of the parsed combination that the parser never sets, and it zeroes the two words after the count.

**Compared with card 513, combination by combination.** 143 band groups in the 77 stock combinations:

| Field | Groups that differ | Card → file |
|---|---:|---|
| any | 140 of 143 | |
| `num_tx_meeting_combo_pc` | 109 | 1 or 2 → 0 (NR 78, LTE 31) |
| `srs_tx_switch_type` | 104 | NR: 4 → 6 (32), 1 → 6 (1), 3 → 1 (14), 4 → 1 (10), 7 → 1 (3); LTE: 1 → 0 (44) |
| `ul_qam_cap_index` | 58 | NR without uplink: 0 → 2 (18); LTE: 1 → 0 (40) |
| `dl_bw_per_cc`, `max_scs` | 44 each | LTE only: 4 or 5 → 0, 1 or 2 → 0 |
| `ul_bw_per_cc` | 40 | LTE only: 4 → 0 |
| `srs_carrier_hop`, `srs_carrier_hop_src` | 6 each | 1 → 0 |
| Combination flags word | 77 of 77 | `0x0033`, `0x0032`, `0x0833`, `0x1032`, `0x0022` → 0 |
| The three words after the count | 77 of 77 | non-zero on the card (for example `0x18`, `2`, `1`) → 0, 0 and whatever the allocation held |

A firmware message names the SRS switch types as a bit list, «[t4r4|t1r4-t2r4|t2r4|t2r2|t1r4|t1r2|t1r1|none|invalid]». Read from the right as values 0 to 8 it makes the card consistent: every FDD NR band is «none», n38, n40 and n41 are «t1r2», n77 and n78 «t1r4», and the three n41 groups with two uplink layers «t1r4-t2r4». With that reading the file turns n38, n40, n41 and n77 into «none» and n78 into «t2r4». The reading is an inference from the message, not a decoded enum.

**The builder uses these fields.** In the capability builder that serves the configured tables, `0xc63d4b40` takes `ul_qam_cap_index` (1, and 2 behind a flag of the context, choose between two modulation values), `0xc63d4bd4` takes `max_scs`, and `0xc63d4bf0` takes `srs_tx_switch_type`. So the fields are inputs of what the phone advertises; how each value ends up in the encoded capability, and what other settings (`cap_srs_tx_switch_control`, `cap_srs_2t4r_fallback_1t4r`, `cap_ctrl_srs_as_and_ul_mimo`, `cap_disable_ul_256qam` are item names in the same registry) do to it, was not followed.

**No way was found to say «the card's list plus this one».**

- The grammar has nothing for these fields. The parser's messages name a combination type (DC, CA, swUL), band, SCS, bandwidth class, layers and a maximum bandwidth per carrier, and nothing else.
- `report_other_bc_allowed` is set only by the policy-manager path (`0xc63b36d8`), and where it is read (`0xc63cef20`) it marks entries of the report list that are in the policy manager's set; it appends nothing. The policy-manager string itself goes through the validating branch, where a combination the card does not have is dropped (`0xc63e20fc`).
- `cap_band_combo_v2` is the only one of the three sources parsed without the card, and it replaces the card's list as a whole.

**What this means for the two files.** The radio-resource table is unaffected. For `cap_band_combo_v2`:

- The 78 strings are accepted, and the added combination enters the tables the capability is built from. That part of the recipe now rests on executed vendor code.
- The 77 stock combinations do not stay as they are. Their records are rebuilt from the strings with fixed defaults. On the reading above, a phone with this file would advertise SRS antenna switching differently on every TDD band (n78 as two transmit ports where the card says one, the others as none), and its combination flags (power class, the bits the public parser calls simultaneous RX/TX) would be zero. The earlier statement that the first 2,275 bytes «are the baseline» is true of the bytes and was wrong as a description of the effect.
- The 2,275-byte control file is therefore not a harmless control. Written alone it would show, on a phone, exactly what the string path changes for stock combinations, and it would change them.

**The replacement is per type.** The conversion is called once per list, and for an empty list it writes the mode byte back to 0, which is the card. Run with a file that holds only the 41 strings with an LTE band (the 40 stock EN-DC strings and the added one): the parser reports 41, the lists are MRDC 41 and NR-CA 0, the MRDC conversion sets its mode byte to 1 and the NR-CA conversion sets its own to 0 and builds nothing. So a file without NR-only strings leaves the 37 NR-CA combinations, standalone included, to the card with every field as it is, and only the 40 EN-DC combinations are rebuilt. That file is `out/op12-rr-sim/cap_band_combo_v2.endc-41` (1,309 bytes, SHA-256 `476a0b2e1b441ffc56ab7f02f35d8754761756cbfcf5461a13a2da2e631c10a2`). It narrows the effect; it does not remove it, and EN-DC is what a non-standalone network uses.

**Not established.** What the differing fields do to the encoded UE capability, and what a network does with the result. The builders were read, not run: they need the context the modem builds at boot (the card's tables behind the RF interface, the per-band structures). Nothing was written to a phone.

### The third gate: a configured combination is checked against the card's table, whatever the file says (2026-12-20, later)

The two files were meant to cover two things: the radio-resource table lets RF build the routes, and `cap_band_combo_v2` puts the combination into what the phone advertises. There is a third step, and neither file reaches it. When the network configures a combination, the modem validates it against the combination table of the card itself, and it does so in mode 1 exactly as in mode 0. Run in the emulator on card 513: all 40 stock EN-DC combinations of the file are found, the added B3 + B7 + n78 is not, before and after the file's tables are built.

**Where.** `nr5g_rrc_llcdb.c` calls `0xc63b30b8` (three sites, `0xc645a410`, `0xc645a8fc`, `0xc645a978`), which calls `0xc63bfff4`, the function with «RRCCAP_BC_VLD: Band combo type is MRDC / NRCA / NRDC».

- It picks the RF table by type and by nothing else: `D+0x1cb9c` for MRDC (`0xc63c016c`), `D+0x1cb98` for NR-CA (`0xc63c031c`), `D+0x1cba0` for NR-DC (`0xc63c01f0`). There is no read of the mode byte, and the only settings it reads are the two logging bytes `D+0x19a51` and `D+0x19a52`.
- It hands that table to `0xc63c1780`. Candidates come from `0xc63db730`, each candidate is fetched with the RF accessor `0xc4998a9c` and compared.
- With no result it prints «RRCCAP: No RF supported band combo indices found for configured band combo» (`0xc63c0c88`) and returns 0.
- The caller at `0xc645a428` then prints «LLCDB: Band combo rejected» and returns error `0x15`, unless a flag returned by `0xc5e9fbcc` is set. That flag depends on connection state and was not characterised. **Followed on 2026-12-20 (next section):** the flag means that no PSCell is configured, and it is 0 while a secondary cell group is being added.

**Two indexes in every container.** This is what the earlier reading missed. A container holds per-band lists of combination numbers twice:

| | Index [0] | Index [1] |
|---|---|---|
| MRDC, NR bands | `+0x18678` | `+0x1a33c` (`+0x1cc4`) |
| MRDC, LTE bands | `+0x7e8` | `+0x7e8 + 0xbf48` |
| NR-CA | `+0x7e4` | `+0x24a8` |
| NR-DC | `+0x824` | `+0x24e8` |
| Filled by | the walk over the RF table at start-up (`0xc5e88e78` → `0xc63d8b6c`, `0xc63d9634`, `0xc63d9aa8`) | the conversion `0xc63dcc74` of the string lists |
| Combination numbers refer to | the RF (card) table | the table built from the file |

The capability builders multiply the mode byte into the offset (`0xc63d3838`: `mode × 0x1cc4`, `mode × 0xbf48`) and take the matching table. `0xc63db730` does not: it adds the constants of index [0]. The list objects of the two indexes are separate; the context initialiser attaches them from two different pools (run: slot 0 of MRDC index [0] points to `0xe0329ef0`, of index [1] to `0xe0331438`).

**The context, as the modem lays it out** (from the initialiser `0xc5e80030`; this also corrects the offsets used in the earlier sections, where C and D were treated as unrelated):

- The context getter `0xc62ecc80` returns C = `0xc37005f8` for subscription 0, and the word at C is D = C + 8. `C+0x198e8` and `D+0x198e0` are the same word.
- The containers are static: NR-CA `0xe022b840` (`D+0x1330`), NR-DC `0xe0233b18` (`D+0x1334`), MRDC `0xe023be78` (`D+0x1338`), the per-band NR records `0xe02bee88` (`D+0x1340`).
- An RF table is the descriptor inside the card image: count, combinations (40 bytes), band groups (12 bytes), a count and an array of 32-byte entries, an array of 16-byte entries, at `+0x4c` the count again. For card 513's EN-DC table it is at virtual address `0x377d0` (40 combinations, 56 band groups, 28 entries of 32 bytes). The modem keeps a `0x6c`-byte copy at `0xc37004b0` (MRDC), `0xc370051c` (NR-CA), `0xc3700588` (NR-DC) and the three pointers in D point there.
- The 306 NR RRC EFS items sit in a registry at `0xbfc13790` (36 bytes each: name, storage, size) and are read through one small function per item that calls `0xc6355fec` with the item number.

**The run** (`tools/emu/op12-emu/emu/vld_ctx.py`, `vld_run.py`, `vld_ctl.py`, `vld_nrca.py`).

- The context is placed at the modem's own addresses. Card 513's file is loaded as it is and its two descriptors are copied to the fixed addresses.
- The part of the initialiser that attaches the list objects (`0xc5e803f8` to `0xc5e80608`) is run as it is: 5,549 instructions.
- Index [0] is built by the vendor's own function, one call per combination of the card (`0xc63d8b6c` after the RF accessor): 40 combinations, 47,249 instructions.
- The file is parsed by `0xc63e35a8` (200,879 instructions, «[78] valid combo»), and later converted by `0xc63dcc74` with its real per-band bookkeeping this time (MRDC 35,045 instructions, mode byte 1, table of 41; NR-CA 25,880, mode byte 1, table of 37).
- For each of the 41 EN-DC combinations of the file, `0xc63c1780` is called as `0xc63c34ec` calls it (list set up with `0xc63facdc`, type 2, the RF table), once before the conversion and once after.
- Set by hand: the single-SIM byte `0xc3908265` = 1, and a band preference with every band enabled (the masks `0xc63cd558` copies from the block at `D+0x1cc08`; with empty masks nothing matches, stock included). Stubbed: heap, messages, a lock, the sub-id getter, the RF-init flag. EFS items that are not set read as zeros; the code asked for `cap_add_bw`, `cap_disable_bw_limit` and `cap_limit_bw`.

| Configured combination | Before the conversion (mode 0) | After (mode 1) |
|---|---|---|
| The 40 stock EN-DC combinations of the file | 40 found | 40 found, the same answers |
| of these, answered with their own card record | 37 | 37 |
| answered with a neighbour of a wider class (B1A + B3A + n78A → B1A + B3C + n78A twice, B1A + n78A → B1A + n78C) | 3 | 3 |
| B3A + B7A + n78A, the added one | none, after 862 instructions | none, after 862 instructions |

Controls in the same set-up, identical before and after a conversion that had put all nine into table [1]:

| Configured | RF combination found |
|---|---|
| B3A + n78A | B3C + n78A |
| B7A + n78A | B7A + n78A |
| B1A + B3A + n78A | B1A + B3C + n78A |
| B3A + B7A + n78A, three variants (uplink on B7, uplink on B3, two layers on n78) | none |
| B7A + n41A, B1A + B7A + n78A, B3A + B28A + n78A | none |

NR-CA behaves the same (type 3, the card's NR-CA table, index built by `0xc63d9634` in 52,445 instructions): the 37 NR-only combinations of the file are all found, and three that the card does not have (n3A + n8A, n1A + n3A + n78A, n7A + n78A) are not, before and after a conversion that built a table of 40. With the EN-DC-only file (`cap_band_combo_v2.endc-41`) the EN-DC result is the same and the NR-CA conversion leaves its mode byte at 0.

**Related settings.** `cap_ctrl_combo_validation` (item `0x43`, three bytes, stored at `D+0x1cacc`) is read in one place, `0xc63da4b8`, which is the check of a policy-manager string against RF (`0xc63dd540`). It is not read by the validation of a configured combination. No EFS item was found that switches that validation off.

**What this means.**

- The recipe of two files does not add a usable NR combination on this phone. The radio-resource table and the advertised list can both be made to contain B7 + B3 + n78, and the phone would then advertise a combination that its own modem refuses when the network configures it. That is worse than not advertising it. **Narrowed on 2026-12-20 (last section):** this is shown for the lookup on the card's table and read for the path of an `SCG_CFG_REQ`; it is not shown for every order of reconfiguration, and the advertised capability was not encoded.
- The table the validation reads is the card's, and the card is authenticated (see «Rebuilt legacy cards and the DLFS loader»). Nothing in EFS was found that feeds it.
- The same holds for NR-CA and, by the code, NR-DC. LTE-only carrier aggregation does not go through this function and is not covered by this result.
- The open question of the previous section (what the rebuilt fields do to the encoded capability) no longer decides anything for this candidate.

**Not established.**

- The flag from `0xc5e9fbcc` that lets a failed validation pass, and the other two call sites. **Followed and run, see the next section.**
- Everything `0xc63bfff4` does after the lookup (MIMO, bandwidth, SRS checks). Only the lookup was run, and its input was built from the file's strings by the vendor parser, not from an RRC message; a real configuration carries the same bands and classes, and `0xc63c34ec` builds its input with band and class only.
- The band preference was set to all bands. A phone has its own.
- One firmware build, one card, in an emulator. Nothing was written to a phone.

### The flag that lets a failed check pass: «Pscell not present» (2026-12-20, after the third gate)

The flag left open in the previous section does not open the third gate. It is the answer of the serving-cell getter to «is there a PSCell», it is 1 only when the configuration holds no PSCell (NR radio link failure, or no secondary cell group), and while a secondary cell group is being added the PSCell is written before the check runs. A second release exists for the standalone check; its byte is set to 0 at start-up and no EFS item feeds it. Both were run in the emulator.

**The three call sites of `0xc63b30b8` are two functions.**

| | Function A, `0xc645a34c` | Function B, `0xc645a7c0` |
|---|---|---|
| Call sites of the check | `0xc645a410` | `0xc645a8fc`, `0xc645a978` |
| Called from | the end of the processing of an `SCG_CFG_REQ` (`0xc64591a4`), when the request carries the EN-DC information | the same place, after A (`0xc64591e4`), and three other sites |
| Checks in EN-DC (connectivity mode 1) | yes | no: it returns 0 before the check when the mode is not 2 |
| Checks in standalone (mode 2) | not called | yes, when `0xc64608dc` says so |
| On a failed check | «LLCDB: Band combo rejected», error `0x15`, unless r22 is not 0 | «LLCDB: Band combo rejected», error `0x15`, unless byte `+6` of the LLC settings is not 0 |
| Vendor's name for the area | «LLCDB_ENDC_PM»: the check also yields the power class of the matched combination | |

The connectivity mode is a byte read through the context (`0xc640eb78`); the vendor's message «Not kicking in ENDC power Management, connectivity_mode (%d) != 1» fixes 1 as EN-DC.

**The flag of function A.** r22 is the return value of `0xc5e9fbcc(out, sub)`, a getter with about 200 callers that fills band, PCI and ARFCN of the serving cell.

- In mode 1 it tail-calls `0xc644df08`, which reads the LLCDB configuration: DB1 is word 4 of the LLCDB data (`0xc644d620`), the cell group is the pointer at `DB1+0xb8`, with the band at `+0`, the PCI at `+2` and the SSB ARFCN at `+4`. It returns 1 with «Pscell not present» when the pointer or the ARFCN is 0, else 0 with «Pscell info found».
- In mode 2 it reads the camped cell of cell selection instead, and returns 1 when that is not in state 4 or 5.
- Function A prints the value as `NR_active = (r22 == 0)`, and `populate_ca_combo_info` (`0xc64598ec`), which runs just before A, says what 1 means: «LLCDB: No Pscell configured (RLF or not in ENDC)- skip populating CA combo info».

**Order within one `SCG_CFG_REQ`** (read, not run). The top-level function `0xc6457c24` takes DB1 once and passes it down: `0xc64592b4` (RRCReconfiguration) → `0xc645d260` (cell group configuration) → `0xc64768e8` (the common configuration of the SpCell), which sets the cell-group bit in `DB1+0xa`, writes the PCI to `+2` (`0xc6476990`), and writes the SSB ARFCN to `+4` and the band to `+0` (`0xc64770f8`). These are the fields the getter reads. The same function refuses a PSCell addition without `absoluteFrequencySSB`. `populate_ca_combo_info` and function A come after, at `0xc64590f4` and `0xc64591a4`. So on the request that adds the secondary cell group, the PSCell is present and r22 is 0. The field is cleared on release or abort (`0xc644d38c`, next to «NR5G_RRC_CFG_CONN_REL/NR5G_RRC_CFG_ABORT_ML1»).

**The byte of function B.** `0xc5ecbaec(sub)` returns the per-subscription LLC settings, 0x34 bytes at `0xbdfb9950`. The initialiser `0xc646ecbc` fills them from EFS: `+4` `skip_ota_trans_coherence_check`, `+5` `skip_ul_max_rank_ota`, `+8` `num_rx_cfg`, `+0xc` `endc_pwr_mgt`, `+0x1a` `llc_enable_profiling`, `+0x20` `llc_suppress_aggr_carrier_bw_check`, `+0x30` `skip_ota_as_srs_resource_set`, and others. Byte `+6` is the exception: the initialiser stores the constant 0 there. It is read at many validation failures as «carry on although the check failed». A search of the 768 call sites of the getter found no other store to `+6`; that is a search, not a proof.

**The run** (`tools/emu/op12-emu/emu/flag_run.py`, output in `out/op12-emu/flag.txt`). The getter, both functions and the initialiser are the vendor's code. The capability check `0xc63b30b8` is replaced by its verdict. Of that check only the inner lookup `0xc63c1780` was run in the previous section, with the card's table handed to it by the script; that `0xc63bfff4` passes the card's table and how an empty result travels back to `0xc63b30b8` were read, not run. Also stubbed: the mode getter, logging, the function called on the combination record before the check, and six helpers named in the script. The request is all zeros and the PSCell is written by the script.

| Run | Result |
|---|---|
| Getter, mode 1, PSCell not set | returns 1, «Pscell not present» |
| Getter, mode 1, PSCell set (band 78, PCI 101, ARFCN 630000) | returns 0, «Pscell info found», the three values come back |
| A, PSCell set, check says not found | «LLCDB: Band combo rejected», returns `0x15` |
| A, PSCell set, check says found | goes on to the power-class stage |
| A, PSCell not set, check says not found | returns 0, with «LLCDB_ENDC_PM (2): … Not kicking in ENDC power Management …» |
| B, mode 1, check would say not found | returns 0, the check is not called |
| B, mode 2, check says not found, byte `+6` = 0 | «LLCDB: Band combo rejected», returns `0x15` |
| B, mode 2, check says found | goes on |
| B, mode 2, check says not found, byte `+6` poked to 1 | «LLCDB: Band combo rejected», returns 0 |
| Initialiser with every EFS item reading `0xff` (except `llc_enable_profiling`, kept at 0 so the profiler does not start) | `+4`, `+5`, `+0xc` become `0xff`; `+6` is 0 |

**What this means.**

- For B7 + B3 + n78 the flag changes nothing. The network adds n78 with an `SCG_CFG_REQ` that carries the PSCell; at the check the PSCell is set, the lookup finds no card combination, and the request is refused with `0x15`. The case the flag covers is a request with no PSCell in it, where there is no NR combination to check.
- For NR-CA in standalone mode the release is byte `+6`, and nothing in EFS sets it.
- For the request that adds the secondary cell group, the conclusion of the previous section stands. It does not cover every order of reconfiguration; see the next section.

**Not established.**

- The order «PSCell written, then checked» comes from reading the call chain and the three stores. `0xc64768e8` was not run; it needs a decoded `ServingCellConfigCommon`.
- A writer of byte `+6` outside the patterns searched (a store through a pointer passed on to another function).
- What the caller does with `0x15`: SCG failure, re-establishment or something else. Several other validation failures in EN-DC are tolerated when the failure manager already has the cell on its list (`0xc6490018`, «misconfig silence»); the rejection in function A does not go through that path.
- As before: one firmware build, in an emulator, nothing written to a phone.

### What the two runs do not cover (2026-12-20, after a review)

A review of the two sections above (a second model, asked by the owner) found the conclusion wider than the evidence. The numbers hold: recounting `vld41.json` and `vld78.json` gives 40 of 41 found before and after, the added combination not found. What does not hold is «run and therefore always refused».

**The middle of the check was read, not run.** `vld_run.py` hands the card's table to the lookup itself, in both modes. `flag_run.py` gives function A and B the verdict. Between the two lie the choice of the table in `0xc63bfff4`, the building of the combination record from a real configuration, and the way an empty result becomes a 0 for the caller. Those rest on reading the code.

**An order of events that function A may not see.** The case analysed is: LTE carrier aggregation B3 + B7 first, then the network adds n78. The other order is: EN-DC with B3 + n78 or B7 + n78 first (both are in the card and found, see the controls), then an LTE `RRCConnectionReconfiguration` that adds the other LTE band as an SCell and carries no NR configuration (TS 36.331 lists `sCellToAddModList-r10` and `nr-SecondaryCellGroupConfig-r15` as separate optional fields). First look at the LTE side of this image:

- `lte_rrc_config_nr5g.c` at `0xc5940494`: when the message carries an NR configuration, the flag `nr5g_cfg_present` (byte `+0x85` of the configuration data) is set («Setting nr5g_cfg_present - as NR5G config present»). When it does not, and the EN-DC state from `0xc59f94b8` is neither 0 nor 1, the flag is set only if `0xc593f5dc` returns true («Setting nr5g_cfg_present - as in endc mode»).
- `0xc593f5dc` returns true («Returning TRUE for SRB or DRB Cfg Change») for three things: bearer fields in the dedicated configuration (mask `0x6000007` of the word at `+0x44c`), pending NR-PDCP bearer masks (`0xc59b8b0c`), and a flag of the LTE configuration database (`0xc5996220`). An added SCell is none of the three.
- So by this function an SCell-only reconfiguration in EN-DC does not, by itself, lead to an `SCG_CFG_REQ`, and function A would not run. Whether another path sends one (the LTE configuration code has «Scell Info present, getting updated sCell info from LLCDB» next to «Preparing SCG CFG REQ for NR5G», and «Send scg cfg req for TDD config change») was not followed.
- The LTE side has its own handling of the combination: «[MRDC LTE info] Populated band info list with %d LTE Bands», «Peak layer band combo req sent. Combo type: %d (0:LTE only, 1:MRDC)», «LLC NR5G: Post Process reconfig OTA with STAT UPD IND MRDC combo», «LLC NR5G: mimo cfg validation failed for combo at idx = %d», «LLC DB: exit ENDC, validate LTE CA CAP». Which table the NR side answers such a request from (the card's index [0] or the file's index [1]) is not known. This is the open question now.
- After a refusal by function A the LTE side has «Received NR5G_RRC_CFG_STAT_UPD_IND(status:%d) FAILURE due to validatn from NR5G-RRC, Triggering RLF»: the text of the message, its condition was not read.

**Where this leaves the two files.** There is no evidence that supports writing them to a phone: on the path that was analysed the modem refuses the combination. There is also no proof that they fail on every path. The second order above, the LTE-side combination handling and the encoded capability (previous sections) are the three things still open offline.

### The second order of events, and the outer check functions run (2026-12-20, after the review)

Two things were done for the open points of the previous section. The outer functions of the check were run as they are, so that the vendor code picks the table: it hands the card's MRDC table to the lookup, with and without the file's tables, from both entry points. And the LTE side was read for the order «EN-DC first, LTE SCell later»: at the moment the SCell is added no check was found that sees the three bands together; if a later `SCG_CFG_REQ` carries the LTE band list with both LTE bands into the check that was run, that check refuses B3 + B7 + n78. The two reconfigurations were not run one after the other; see the corrections at the end of this section. (They were run afterwards: «The second order run step by step…» below.)

**Run: the two entry points** (`tools/emu/op12-emu/emu/mid_run.py`, output `out/op12-emu/mid.txt`). The context is the one of the third-gate section (card 513, index [0] built by the vendor code). A probe at the entry of the lookup `0xc63c1780` records the table argument and the key; it changes nothing.

- `0xc63c34ec` is what the LTE side reaches through `0xc63b7634` («Checking if LTE combo is part of Supported MRDC combo»). Input: the configured LTE bands (a count byte, then band, DL class, UL class per band; A = 1). It reads `D+0x1cb9c` itself (`0xc63c35b4`).
- `0xc63b30b8` → `0xc63bfff4` («RRCCAP_BC_VLD») is what `nr5g_rrc_llcdb.c` calls for an `SCG_CFG_REQ`. Input: the same LTE list and an NR record. The record was worked out from the function's own log lines (`0xc63c1370`) and from `0xc63bf9c0`: number of bands at `+3`, 0x32c bytes per band from `+4`; in a band, band − 1 at `+0`, six DL class slots from `+2`, six UL class slots from `+0x18`, `num_ul_cc` at `+0x28`, `num_dl_cc` at `+0x29`, DL carriers of 0x20 bytes from `+0x2c` (max MIMO `+2`, num_rx `+3`, bandwidth in MHz `+8`), UL carriers from `+0x1ac` (max MIMO `+1`, num_tx `+2`, bandwidth `+8`, full-power mode `+0xc`, 3 = not configured).

| Input | Mode 0 (card only) | Mode 1 (after the 78-combination file is parsed and converted) |
|---|---|---|
| LTE query: B3A | 1, «Match with MRDC combo» | the same |
| LTE query: B7A | 1 | the same |
| LTE query: B1A + B3A | 1 | the same |
| LTE query: B3A + B7A, B7A + B3A, B1A + B7A | 0, «No RF supported band combo indices found for configured band combo» | the same |
| `SCG_CFG_REQ` check: B3A + n78A | 1 (25,552 instructions) | 1 |
| B7A + n78A | 1 | 1 |
| B1A + B3A + n78A | 1 | 1 |
| B3A + B7A + n78A (PCell B3), B7A + B3A + n78A (PCell B7) | 0, «No RF supported …» (3,347 and 3,391 instructions) | 0, the same |
| B7A + n41A | 0 | 0 |
| Table handed to the lookup, every row | the card's MRDC table | the card's MRDC table |

Set by hand or stubbed, beyond the third-gate set-up: the second context word `C+4` (the function only requires it to be set); the failure report `0xc63aafbc`; the LTE feature-set check `0xc59ba3c8` that `0xc63c34ec` calls back into the LTE side for a match (returns 1); in the NR record, DL MIMO and num_rx are left at 0, because with a value the MIMO check («MIMO_VLD: DL MIMO not supported») needs more of the record than was worked out. So for the three stock rows «1» means: found and nothing in the checks that ran objected.

**Read: what the LTE side does when an SCell is added while EN-DC is up.**

- The query to NR is a fallback. `0xc5998b08` first takes the LTE carrier-aggregation combinations (`0xc590f2ac` → `0xc590e92c`, «RRC_CA: num_combos extracted from db») and validates against them (`0xc5998cd4`, «Using combo at idx: %d for validation and cfg»). Only when that fails does it call `0xc5934404` («RRC_CA: Check if combo is valid in MRDC»), which fills the LTE band list (`0xc59b79cc`) and jumps into NR at `0xc63b7634`. A positive answer is stored at `+0x1cf2` of the LTE configuration.
- The post-processing in `lte_rrc_llc.c` (`0xc5ce4730`) chooses: when `0xc59f8674` is 0 or `0xc593fbb0` is not 0, «LTE SA MIMO validation» (`0xc59ab4f4` → `0xc5998b08`); otherwise, when the procedure type byte is `0x11`, «Post Process reconfig OTA with STAT UPD IND MRDC combo» (`0xc59b6d7c`, against the list NR returned with its status indication); otherwise nothing. The meaning of the two getters was not read; by position `0xc59f8674` is the EN-DC state.
- An `SCG_CFG_REQ` is not sent for an SCell alone (previous section, `0xc593f5dc`).
- An `SCG_CFG_REQ` carries the LTE bands («SCG CFG Req: Populated with %d LTE Bands», «[SCG CFG REQ]  PCELL: band_info_list[0] … No CA cfgd»), and function A passes that list (`+0xaa8` of the request) to `0xc63b30b8`.
- After a refusal the LTE side has «Received NR5G_RRC_CFG_STAT_UPD_IND(status:%d) FAILURE due to validatn from NR5G-RRC, Triggering RLF» and «SCG_CFG_CNF failure, treat as success to complete the reconfig and Trigger 4G RLF».

**What this means for the second order.** What is established is narrow: an input with B3, B7 and n78 together is refused by the check that was run, whichever LTE band is the PCell. The rest is a reading with gaps, and none of it is settled (corrected after a second review, 2026-12-20):

- *At the moment the SCell is added.* No check that sees the three bands was found, but the outcome is not known. Whether the LTE validation passes without asking NR depends on the LTE combination table of the card, which was not parsed (routes for B7 next to B3 in the route table do not show that the LTE combination list has the pair), and on the two getters of the post-processing branch, whose meaning was not read.
- *The next `SCG_CFG_REQ`.* The request carries an LTE band list by the vendor's messages; that it then holds both LTE bands, and that function A is reached with it, was not run. The run above hands the three bands to the check in one call; the two rows differ in which LTE band is the PCell and has the uplink, not in the order of two reconfigurations.
- *After a refusal.* The LTE side has messages that say «Triggering RLF». Their conditions were not read, so a dropped connection is a possibility that the code names, not a shown consequence.

**Not established.**

- Whether ML1 or the baseband resource manager refuses the SCell first (`lte_rrc_llcdb_nr5g.c` has «LTE_CPHY_DEDICATED_CFG_REQ pre-validation failed through ML1's API» and the «LLCDB_BBRM» calls). That is the RF side, where the radio-resource table of the first file applies.
- The LTE combination table of card 513 was not parsed here; «B3 + B7 is stock» rests on the route table.
- How soon a network sends the next NR-related reconfiguration. It decides how long the combination would live, not whether it is refused.
- The failure manager («Cell already blacklisted … is_endc», «CAP: Current serving CELL is ENDC blacklisted») after repeated refusals was not followed. If it bars EN-DC on the cell, a refused added combination could cost the stock EN-DC there as well.
- The LTE list and the NR record were written by hand in the format the functions read; they were not produced by the LTE code or by `populate_ca_combo_info`.
- Nothing was written to a phone.

### Whether the added combination is advertised: what was added, and what is still not run (2026-12-20, after the review)

The encoded UE capability was still not produced. Two things were settled on the way, and one attempt failed.

**`cap_ctrl_combo_validation` does not filter the EFS file.** Its registry storage holds the default `01 01 01` (`0xbfbf9144`); the earlier runs had the three bytes at 0, so this had to be checked. The item is read in `0xc63da4b8`, and that function is called from `0xc63dd540` only («%d MRDC combo read from PM String, %d are valid», and the same for NRCA and NRDC). `0xc63dd540` is the policy-manager string path: the start-up routine `0xc63b5ce8` converts the three EFS lists first (`0xc63dcc74` three times, nothing before them but the reset `0xc63da10c`), and calls the string path afterwards, and only when a policy-manager string is present (`D+0x19894`). Run (`tools/emu/op12-emu/emu/ccv_run.py`): the conversion of the 78-combination file with the bytes at `00 00 00` and at `01 01 01` is the same, 35,045 instructions for MRDC and 25,880 for NR-CA, tables of 41 and 37, and `0xc63da4b8` is not called in either. That is what this run shows: equal counts, and the check not called. It does not list the table. The script's listing is wrong (it reads the output of the RF accessor, a 0x178-byte record, as a 0xb8-byte parser record), so every line of `ccv.txt` that says a combination is missing or «False» is an artefact, for all 41 + 37 and for the added one alike. That the converted table holds the added combination by name was shown in the earlier conversion run (40-byte records and 12-byte band groups read directly, `conv78.json` against `lists78.json`), which was a different set-up. What a policy-manager string on a real phone does to that table afterwards was not followed.

**The builder was started and did nothing in this context.** `0xc63d6e9c` clears the per-band lists and calls the three builders (`0xc63d35d4`, `0xc63d6144`, `0xc63d67f8`). `0xc63d6144` was run in mode 0 only (`bld_run.py` without a file; `bld.txt`): it returns after 490 instructions, because the work list it walks (count at `+0x45c` of the block at `D+0x1344`, array at `+0x44c`) is empty here. Mode 1, with the file loaded, was not run. An earlier stage fills that list; it was not identified. (Identified afterwards, with the stage before it: last section.) This attempt supports no statement about what is advertised, in either direction. «The file's combination is advertised» rests on the reading of the builders (they take combinations from the configured table when the mode byte is 1), and the ASN.1 encoding after the builders was not looked at.

### The second order run step by step, the LTE table of the card, the listing redone, and the stage before the builders (2026-12-20, third round)

> Point 4 of this section (the evaluation stage «not reproducible», NR-CA elements all at 2, MRDC never evaluated) described an environment that was wrong in two ways found in the fourth round: the per-band NR records were overwritten by hand, and the LTE band mask was empty. The second explains «MRDC never evaluated»; whether the first caused the 2 is not shown, because NR-CA was not evaluated again. See «Versions, a positive control, and the vendor's own initialiser» at the end.

Four points were left open by the second review. Each is taken in turn: what was run, what was read, what is still not known. Scripts are in `tools/emu/op12-emu/emu/`, outputs in `out/op12-emu/` (not in version control). Nothing was written to a phone.

**1. The LTE carrier-aggregation table of card 513, and which table decides.** `tools/legacy_lte_ca.py inspect … --records` (output `lte513.txt`): the 84 records have 53 distinct keys, and `7A-3A` is there twice, record 55 `B7A[2];A[1]+B3A[2]` (uplink on B7) and record 56 `B7A[2]+B3A[2];A[1]` (uplink on B3). So for B3 + B7 the three levels are:

| Level | B3 + B7 (LTE only) | B3 + B7 + n78 |
|---|---|---|
| Route table (`/rfc/radio_resources_selection_table_…`) | present in the stock table | row added by the first file |
| Combination table of the card | LTE table: present (records 55, 56) | EN-DC table: absent |
| What decides while EN-DC is up | not the LTE table, see point 2 | the NR check against the card's EN-DC table |

A side observation on the EN-DC table: it has no plain `B3A+n78A` (it has `B3C+n78A`, `B3A+n78C`, `B1A+B3A+n78A`), yet B3A + n78A is found in every run, so the lookup accepts a configuration that is a subset of a listed combination. B3A + B7A + n78A is a subset of none.

The LTE-side validation that uses the LTE table (`0xc5998b08`) has two callers only: the «Handle NR RLF CFG REQ» path (`0xc59ab07c`) and «LTE CA post MIMO validation» (`0xc59ab5a0`, inside «LTE SA MIMO validation»). In the post-processing of a configuration request (`0xc5ce4730`) the latter is taken when `0xc59f8674` returns 0, or when `0xc593fbb0` returns non-zero. The first getter returns byte 0 of the NR5G manager's data, the byte `0xc59f9c18` logs as «NR5G scg_cfg_type = %d, setting endc mode = %d»: the EN-DC mode. The second reads a byte at `+0x18c` of the configuration module's data; what sets it was not read. So the LTE table is the judge when the phone is not in EN-DC, and it can also be consulted in EN-DC when that second byte is set, in a request that reaches the post-processing (a request for which step 1 of point 2 returns non-zero does not). «The LTE table plays no part in EN-DC» is therefore not established. The validation `0xc5998b08` itself was not run (it needs the LTE capability database built from the card).

**2. EN-DC first, the other LTE band added later: run in sequence** (`seq_run.py`, output `seq.txt`). Three vendor functions on the same two LTE configurations, for B3 + n78 then B7, and for B7 + n78 then B3, in mode 0 and after the 78-combination file is parsed and converted (mode 1, 35,045 instructions, table of 41).

- *Step 1, does the LTE side tell NR?* `lte_rrc_llcdb_nr5g.c` `0xc59b71c4`, called by the LLC for a dedicated configuration (`0xc5ce4690`), compares the current and the ordered LTE configuration: number of SCells (byte `+0x1ec`), and per carrier the band and the bandwidth classes (0x1c-byte entries at `+0x1c2c`: band `+8`, DL class `+0xd`, UL class `+0xe`). Run: SCell added while in EN-DC → returns 3 (137 instructions). Controls: nothing changed → 0; SCell added while not in EN-DC → 0 (25 instructions). By the caller's code a non-zero return makes the LLC answer «Sending Confirmation for Current CFG REQI with WT FOR NR5G CFG UPD» (`0xc59b7910`) and stop before the post-processing validations.
- *Step 2, which bands does the request carry?* `0xc59b7b1c`, called by the sender of `NR5G_RRC_SCG_CFG_REQ` (`0xc593fdf0`), fills the request's LTE list from the ordered configuration. Run: 2 bands, `B3 DL class 1 UL class 1`, `B7 DL class 1 UL class 0` (raw `02 00 | 03 00 01 01 | 07 00 01 00`), with the vendor's «SCG CFG Req: Populated with %d LTE Bands»; for the other order `B7 … UL 1`, `B3 … UL 0`. The format is the one `mid_run.py` wrote by hand.
- *Step 3, what does NR do with it?* Function A (`0xc645a34c`) with the capability check `0xc63b30b8` running, not given, PSCell set (band 78), the list of step 2 at request `+0xaa8`: the key the vendor code builds is `B3A+B7A+n78A`, the table it hands to the lookup is the card's MRDC table, «RRCCAP: No RF supported band combo indices found for configured band combo», «LLCDB: Band combo rejected», returns `0x15` (3,409 and 3,453 instructions). Control, the list before the SCell (PCell only): key `B3A+n78A` or `B7A+n78A`, check passed, goes on to the power-class stage.
- Mode 1 gives the same returns, lists, keys and tables in every row. The instruction counts are the same too except for one control (nothing changed: 1,242 instructions the first time it runs in the session, 288 afterwards).
- What is chained and what is not (noted by the third review): the list that step 3 checks is the bytes step 2 wrote, unchanged. Step 1's return value is only printed: the script sets the LTE state again and calls step 2 whatever step 1 returned, and it resets the NR side and sets the PSCell before step 3. So the run shows three segments that agree with each other (the comparison says «tell NR», the list the sender would write has both bands, the check refuses that list). It does not show the request travelling from the LLC's answer to function A.

| | B3 + n78, then B7 | B7 + n78, then B3 |
|---|---|---|
| Step 1, SCell added in EN-DC | 3 | 3 |
| Step 2, list from the ordered configuration | B3 (UL), B7 | B7 (UL), B3 |
| Step 3, list before the SCell | passes | passes |
| Step 3, list of step 2 | `0x15`, «Band combo rejected» | `0x15`, «Band combo rejected» |

What was set by hand or stubbed: the two LTE configurations (the carrier entries), «in EN-DC», the PSCell, the NR record (one n78 carrier as in `mid_run.py`; the vendor builder of that record, `0xc644ae10`, was replaced), the module-data and NS-value getters of step 1, ML1's pre-validation (`0xc59b76a0`, reached only when nothing changed), the LLC helpers of `flag_run.py`. The list sits at `+0xae0` of the sender's buffer and at `+0xaa8` of the request function A is given; the difference of 0x38 is the same for two other fields (`+0xa8c` / `+0xa54`, `+0x44` / `+0xc`) and was not traced further.

Read, not run, between the steps: that the LLC's answer leads the configuration module to send the request (`0xc593fcdc`, «LAPP: Sent NR5G_RRC_SCG_CFG_REQ …»); on the NR side `0xc6457c24` takes the request pointer for message type 1 and calls function A at its end (`0xc64591a4`) when no earlier step of that function has failed.

*After the refusal.* Read: `0xc6457c24` returns function A's code to its only caller (`0xc6448000`). On the LTE side the handler of `NR5G_RRC_CFG_STAT_UPD_IND` (`lte_rrc_config_nr5g.c`, from `0xc5c9a134`) takes the «FAILURE due to validatn from NR5G-RRC, Triggering RLF» branch whenever the status word (`+0x10` of the message) is not 0, the controller is not closing and the procedure is not a handover to E-UTRA; the handler of `NR5G_RRC_SCG_CFG_CNF` has its own «SCG_CFG_CNF failure, treat as success to complete the reconfig and Trigger 4G RLF». Which of the two NR sends after function A's `0x15`, and with which status, was not followed, and neither handler was run. So «a refusal ends in a radio-link failure» is now a reading with the conditions known on the LTE side and one link missing on the NR side; it is still not a run.

**What this changes.** The previous section said the two reconfigurations had not been run one after the other. They have now, as three segments: in this order too the list the LTE code writes has both LTE bands, and the check refuses that list, with or without the file. That the request really travels from one segment to the next is read, not run. Not covered: ML1 and the baseband resource manager, the NR record as the vendor code builds it, the reporting of the failure back to LTE, and how a network reacts.

**3. The listing of the converted table, redone** (`ccv2_run.py`, `ccv2.txt`, `ccv2.json`; `ccv.txt` stays as it was and is not to be quoted). The converted table is read directly (count, 40-byte records of band-group indexes with the number of groups at `+0x1a`, 12-byte band groups). With the control bytes at `00 00 00` and at `01 01 01`: MRDC 35,045 instructions, table of 41, same order as the parsed list name by name, all 40 combinations of the card present, one entry the card does not have, `B3A+B7A+n78A` at position 40; NR-CA 25,880 instructions, table of 37, all 37 of the card present, nothing else. «Present» is by name here: bands, bandwidth classes and the number of times a name occurs (the 37 NR-CA records have 24 distinct names, the 41 MRDC records 39). The fields of the band groups are not compared by this script; the earlier comparison of the same conversion («Compared with card 513, combination by combination» above) found that 140 of the 143 band groups of the 77 stock combinations differ from the card's, 3 are identical, and the flags word of all 77 records differs; a third review compared the raw groups of `ccv2.json` with the card's for both control values and got the same (MRDC 84 different, NR-CA 56 different and 3 identical). An earlier version of this sentence had «identical» and «different» the wrong way round. So the file rebuilds the stock combinations with other field values than the card has, and «if the added combination is not advertised the files do nothing» does not follow. The tables of the two runs are byte-identical, and neither `0xc63da4b8` nor `0xc63dd540` is called.

**4. Advertising: two stages found before the builders, and the reason the builders had nothing to do.**

- The builder call has a wrapper, `0xc63d6f60`: `0xc63cff24` fills three work lists in the block at `D+0x1344` (`+0x428` MRDC, `+0x44c` NR-CA, `+0x470` NR-DC), `0xc63d2ac0` works on them, then `0xc63d6e9c` runs the builders. `0xc63cff24` walks the context's list of supported bands (count at `C+0x1ba0`, 8-byte entries, type 0 = LTE), tests four band masks at the start of the block, and takes from each band's index list the elements whose byte `+9` is 1 (`0xc63cfe54`). It picks the index by the container's mode byte: 0 = the card's, 1 = the file's.
- Byte `+9` is written by a stage before that: `0xc63dec48`, called from the capability set-up at `0xc5e86678`, has `0xc63df0ec` evaluate every element. It picks the table by the same mode byte (`D+0x198e0…` for 1, `D+0x1cb98…` for 0).
- Run (`bld2_dbg2.py`): after the conversion the file's index holds the added combination, under n78 (16 elements against 15 in the card's index, the extra one is index 40) and under B7 (3 against 2). Byte `+9` is 0 in every element of both indexes at that point.
- Run (`eval_run.py`, `eval.txt`, `eval-mode1.txt`), with the NR band list of the block set by hand: in mode 0 the evaluation is handed the card's NR-CA table (`0xc370051c`, 41 fetches through `0xc63fba24`), in mode 1 the converted table (41 fetches through `0xc63fba44`). So the advertising side does take its combinations from the file when the file has entries, where the configuration check takes the card's.
- The evaluation's verdict is not usable here. Counted per index element (`eval2_run.py`, `eval2.txt`; `eval_run.py` keyed its result by name and reported 24, the number of distinct names): the NR-CA index has 41 elements in 13 band lists for 37 combination indexes, and every one gets status 2, not 1, in mode 0 and in mode 1. `0xc63df0ec` is called 26 times, 13 for NR-CA and 13 for NR-DC, never for MRDC, so the 40 (mode 0) or 41 (mode 1) MRDC elements keep status 0 and the only table seen handed over is the NR-CA one. Why the status is 2 was not read. The per-band records at `D+0x1340` are empty here apart from the band number and the LTE side of the block is not set, which may be the reason; it is a guess.
- The wrapper `0xc63d6f60` run in the same session right after the evaluation leaves the three work lists empty and the builders produce nothing, in both modes. `bld2_run.py` (`bld2.txt`) had run the wrapper without the evaluation, on elements whose status was still 0, so its empty lists said nothing about the evaluation. Empty lists are what «no element at 1» gives; they are not evidence about a phone.

So for «is the added combination advertised»: the path is now known as far as the builders (conversion → evaluation → work lists → builders), the file's table is what the evaluation reads, and what the evaluation decides for B3A + B7A + n78A is not known. The ASN.1 encoding was not reached.

**Where this leaves the two files.** No evidence supports writing them to a phone. In both orders of events that were run, the three bands reach the check and are refused. What is still open: the advertising side (if the combination is not advertised, a network would not configure it; what else the file changes for the stock combinations is a separate question, see point 3), and the parts that were read and not run (the glue between the three steps, ML1, the failure report from NR to LTE). None of the runs has shown a path on which the combination is accepted; that the read parts hold on a phone is not shown either.


### Versions, a positive control, and the vendor's own initialiser (2026-12-20, fourth round)

*Note (fifth round, below):* three things said in this section are settled or corrected there. The empty bandwidth masks come from the RF driver's bandwidth query, not from `0xc63f1f94`. The sets at +0x280 of the block at D+0x1cc08, called a «band preference» here and filled with ones by hand, are not band masks. Status 2 and 3 are decided by two masks each card row names; the rule is read and reproduces every status of the runs.

Four things were asked for after the third review: the firmware versions, card 516 as a positive control, a more complete start-up environment, and a first look at stock combinations that may not be advertised. Everything is offline; no phone was written. Scripts are in `tools/emu/op12-emu/emu/` and `tools/emu/op12-emu/fwtools/`, raw output in `out/op12-emu/` (file names given per point). As before, each statement is marked as run, read, or not known.

**1. Versions (run).** `fwtools/fw_fetch.py` reads a public full OTA without downloading it: the ZIP directory, the payload manifest, and only the install operations that cover the FAT, the directories and the wanted files of the `modem` partition (HTTP range requests; about 6 MB per version for all 34 cards plus `modem.b13`, `modem.mdt` and `ver_info.txt`). The tool was checked against the complete image used so far (same SHA-256 for `513_0_0.mbn` and `modem.b13`). The public source (the list of the ARB checker of Bartixxx32, which queries roms.danielspringer.at) offers twelve PJD110 packages; nine could be read (16.0.0.201 to 17.0.0.100), three had no link (14.0.0.860, 15.0.0.502, 15.0.0.860). The index repository snowwolf725/OnePlus12-fw-repos lists 45 PJD110 versions, but its releases hold boot images only, no modem.

| PJD110 | modem binary (`QC_IMAGE_VERSION_STRING`) | `ver_info.txt` |
|---|---|---|
| 16.0.0.201 | 02491 … .271 | 02708 |
| 16.0.1.300 | 02491 … .273 | 02708 |
| 16.0.3.500 | 02491 … .282 | 02708 |
| 16.0.5.702 | 02491 … .283 | 02708 |
| 16.0.7.200 | 02491 … .285 | 02708 |
| 16.0.8.300 | 02491 … .289 | 02708 |
| 16.0.9.400 | 02491 … .292 | 02708 |
| 16.0.10.501 | 02491 … .293 | 02708 |
| 17.0.0.100 | 02491 … .299 | 02708 |

So the premise «the EFS is 02491, the emulation is 02708» does not hold: all nine binaries are 02491, and the build string of the EFS dump (.273) is the one of the 16.0.1.300 package. That does not fix the system version of that phone: the index lists PJD110 16.0.2.400 between 16.0.1.300 (.273) and 16.0.3.500 (.282), it could not be read, and a baseband string alone does not name a system version. An Android version does not name a modem build either, and neither does `ver_info.txt`.

*Cards over the nine versions* (`fwcmp.txt`, `fwcmp.json`; `fwtools/fw_compare.py` on the output of the public `legacy_rfcard_parser.py` and of `tools/legacy_lte_ca.py`). Every card file differs from version to version, and so do the raw combination records. Resolved the way the modem's accessor `0xc4998a9c` resolves them (band-group index → the 12 bytes of the group; the words at +0x1c and +0x20 → the 32-byte entry of the array at descriptor +0x10; the word at +0x24 → the 16-byte entry of the array at +0x14), the EN-DC table and the NR-CA table of **each of the 33 cards the public parser reads are the same in all nine versions**, record by record in the same order; what changes is the order of the 32-byte array from build to build. 520_1_0 is not read by that parser, so for it the two tables were not compared. For the LTE CA table the comparison is weaker and covers all 34 cards: the sorted list of the records' CA expressions (with their multiplicity) is the same in all nine versions; raw fields and record order were not compared. The four aa545 cards (510 to 513) have no EN-DC row with B3, B7 and n78 in any version; 513 has 40 EN-DC, 37 NR-CA and 84 LTE CA rows in all nine. Cards with such rows: 502 to 508, 516, 517 (aa549; 12 rows each) and 540 to 542 (aa579; 9 rows).

*Modem code, .273 against .299.* The segments differ in size (`modem.b19`, `.b27`, `.b28`, `.b31` among others; `fw/*/listing.tsv`), so the code is not the same build. The .273 modem (16.0.1.300) was fetched, its CLADE image decoded with that build's own parameters (`emu/clade_273.py`: stream at 0xc4570000, size 0x26a1980, exception areas 0xc6c12000 and 0xc6c6db40, read from its CLADE block) and disassembled, only to compare the functions used here. `fwtools/fn_match.py` normalises each instruction (hexadecimal numbers of four or more digits become X) and looks for the first 14 instructions of a function in the other build. All 23 starting points asked for were found once (`fnmatch-273-299.txt`): the validation (`0xc63b30b8`, `0xc63bfff4`, `0xc63c1780`, function A `0xc645a34c`, `0xc6457c24`), the LTE pair (`0xc59b71c4`, `0xc59b7b1c`), the parser `0xc63e35a8`, the conversion `0xc63dcc74`, the index builders, the initialiser, the refresh, the evaluation and the work-list wrapper; for 22 of them the whole window is equal (400 normalised lines; 154, 127 and 297 lines for the three that are cut short by the next starting point). For the accessor `0xc4998a9c` 223 of 400 lines are equal and the first difference is at line 216; the accessor itself ends after 123 instructions (0xc4998c84), so the difference lies in code after it. Limits: a window is not a function (routines longer than 400 instructions were compared for their first 400 only); constants of four or more hexadecimal digits are masked, so a changed structure offset above 0xfff would not show; nothing was run on the .273 image.

*Other settings.* Between 16.0.1.300 and 17.0.0.100 the partition gains 18 carrier files and loses one; 167 files change size, among them the Chinese `mcfg_sw.mbn` files (CMCC, CT, CU). Their contents were not compared.

**2. Card 516 as a positive control (run).** `emu/cardsel.py` takes the card by hardware id from the 17.0.0.100 files (same firmware as the emulated modem); `emu/pos_run.py <hwid>` runs the same inputs for any card (`pos-513.txt`, `pos-516.txt`). All earlier scripts name 513 through `vld_ctx.card513()`; the tables they use are the descriptors inside that card file, nothing else is tied to 513.

| input | 513 | 516 |
|---|---|---|
| rows named DC_B3A+B7A_n78A in the table | none | 414, 418 |
| index of the EN-DC table (vendor builder) | 40 rows, 46,937 instructions | 973 rows, 1,062,092 instructions |
| LTE-side query `0xc63c34ec`, B3A+B7A / B7A+B3A | 0 / 0 | 1 / 1 |
| `0xc63b30b8`, B3A + n78A | 1 | 1 |
| `0xc63b30b8`, B3A+B7A + n78A / B7A+B3A + n78A | 0 / 0 («No RF supported band combo indices found») | 1 / 1 |
| `0xc63b30b8`, B1A+B7A + n78A | 0 | 1 (rows 63, 65) |
| `0xc63b30b8`, B7A + n41A (in neither table) | 0 | 0 |
| function A with the list of step 2 (B3 then B7) | returns 0x15, 3,409 instructions | passes to the power-class stage, 34,657 |
| function A with the list of step 2 (B7 then B3) | returns 0x15, 3,453 | passes, 41,358 |

So with a stock card that has the combination, the same vendor code with the same hand-written inputs accepts what it refuses with 513; and it still refuses a combination that 516 does not have. The refusal with 513 comes from the table, not from the environment. The hand-written parts are the same as in `seq_run.py` (LTE configurations, PSCell, NR record); step 1 → 2 → 3 are still three separate calls. Only 513 and 516 were run; the other cards with the rows (517 and the rest) were not.

**3. Start-up environment (run, with the stand-ins listed).** Two errors of mine were found first.

- *The per-band NR records were overwritten.* The vendor index builders create them themselves (`rec_probe.py`: 13 records for 513 after the two builders, in the order n78, n40, n41, n77, n1, …). `eval_run.py` and `eval2_run.py` wrote band numbers in sorted order into the `+0xa0` field of those records and built the NR band list by hand. The records then no longer matched their own contents. «All NR-CA elements at 2» was measured in that environment; that the overwriting caused it is not shown, because NR-CA is not evaluated at all in this round (see «Not reached»).
- *The parsed lists were placed 8 bytes too high.* The refresh hands the conversion the lists at C+0x19a40 (MRDC), C+0x19a48 (NR-CA), C+0x19a50 (NR-DC). `vld_ctx.LISTS` has D+0x19a40 and so on (D = C + 8). Earlier runs gave the parser and the conversion the same pointers themselves, so their results stand; as soon as the vendor code picks the lists itself the EN-DC list is taken for the NR-CA list. `cap2_run.py` uses the true places.

«MRDC evaluated 0 times» had this cause: the evaluation `0xc63dec48` walks the LTE bands of the request (count at block P +0x2d0) and then every LTE band that has an index list and is set in the LTE band mask at D+0x158; both were empty.

*What now runs as the vendor wrote it* (`emu/boot.py`, `emu/cap2_run.py`):

1. the whole context initialiser `0xc5e80030` from its entry to its end (0xc5e80794): 300,291 instructions with 513, 7,423,136 with 516. It sets every pointer, walks the RF tables (`0xc63b1098`), builds the indexes and the per-band records, and allocates the per-band-group tables (`0xc63aef80` with its «first time» argument; without that call the refresh stops in a vendor assertion);
2. with a file: the parser `0xc63e35a8`;
3. the refresh `0xc63b5ce4` (called by three handlers), which converts the three lists itself and copies the RF band masks;
4. the four functions of the handler `0xc5e865e8` in its order: `0xc63d2b70` (settings compared with the saved ones; a difference sets «re-evaluate everything»), `0xc63de7e4` (band lists of the request), `0xc63dea4c` (NR band list from the per-band records), `0xc63dec48` (evaluation);
5. the work-list wrapper `0xc63d6f60`.

*Replaced by a constant* (each named in `boot.py`): the RF feature query `0xc662421c` (answers «not available»), `0xc63f1f94` (answers 1; it was taken for the RF table fetch and is a larger routine that fills a settings block at D+0x178 — a stand-in that should be removed), the device-settings reader `0xc63af200`, `0xc63a9df4`, the modem feature query behind `0xc61585fc` (reads hardware data that is not in the image; answered 1, an assumption), the lock, timer and message helpers, the policy-manager query `0xc656c49c` at the end, and the stand-ins of `vld_ctx` (among them `0xc5e88a84`, answered 1 since the first runs, which sits on the path that asks for a band's bandwidths). *Set by hand:* the RF tables (the descriptors copied from the card file), the RF band masks in the second context block (every band), the LTE band mask that LTE RRC supplies (`0xc63adad8`, every band), the band preference (every band), the three flag bytes of the refresh (all 1), and every EFS item at zero.

*Results* (`cap2-*.txt`). The status byte is counted per index element; the LTE-side element of an EN-DC combination is the one that gets a value.

| run | table the evaluation is handed | EN-DC combinations by status of the LTE-side element | EN-DC work list after the wrapper |
|---|---|---|---|
| 513, no file | card (11 calls of `0xc63df0ec`, type 2) | 37 at 1, 3 at 3 (B1A+B3A+n78A twice, B1A+n78A) | 37 |
| 513, 77-combination control file | converted, 40 rows | 40 at 1 | 40 |
| 513, candidate file (78) | converted, 41 rows | 41 at 1, among them B3A+B7A+n78A (row 40) | 41, row 40 among them |
| 516, no file | card (23 calls) | 548 at 1, 148 at 2, 277 at 3 | wrapper run without a request: empty; not run with the hand-set request |

The work list is filled only when a list of requested bands is present (C+0x1ba0, C+0x1ba4) and the four band masks at the start of block P are set; both were set by hand (every band named in the tables), as a capability enquiry would leave them. Without them the wrapper leaves the lists empty, which is what the third round saw.

For 516 the rows with B3, B7 and n78 split: B3C+B7C+n78A, B3A+B3A+B7A+n78A and B3A+B7A+B7A+n78A are at 1; B3A+B7A+n78A, B3C+B7A+n78A and B3A+B7C+n78A are at 3. The three rows at 3 of card 513 have the same shape (B1A+B3A+n78A beside B1A+B3C+n78A; B1A+n78A beside B1A+n78C): a combination that another row contains. That 3 means «covered by a larger row, not listed on its own» fits all of these; it is an inference from the outputs, the code that sets 3 was not read. A count over `cap2-516.json` by the reviewer, repeated here (band sets only: bandwidth classes and repeated bands ignored): all 277 rows at 3 have a row at 1 with the same or a larger band set; none of the 148 rows at 2 has one. All 148 rows at 2 have two different NR bands, but so do 27 rows at 1, so «two NR bands» alone does not explain 2. For 513 the 3 rows at 3 are covered in the same sense. This is an association in the status bytes; it says nothing about what is sent to a network. What 2 means is not known.

So one stock control now passes on this path: the stock EN-DC combinations of 513 reach status 1 and the work list through the vendor's code. With the candidate file, the added combination is treated like the 40 others of the file: status 1, and in the work list. With the file, the three rows that were at 3 are at 1 as well, so the file changes what the evaluation decides for stock combinations, not only what it adds.

*Not reached.* The NR-side elements and all NR-CA elements stay at 0: `0xc63dea4c` returns an empty NR band list, because the bandwidth masks in the per-band records (+0x20 of each record, per subcarrier spacing) are zero here (`bw_probe.py`, `bw_probe2.py`: the accessor `0xc63aa424` returns 0 for n78, n1, n41). Why they are zero is not established: candidates are the stand-in for `0xc5e88a84` (it sits on the path of the bandwidth accessor `0xc63a7634`), the stand-in for `0xc63f1f94`, or RF data that is simply not in this environment. Pending. The three builders are each called once by the wrapper; what they write was not read (the reader in `bld2_run.py` is not validated and is no longer used). The ASN.1 encoding was not reached. The capability enquiry itself (the handler around `0xc5e85938`, which receives the LTE band list and the flags from LTE RRC) was read in part and not run. LTE/NR message hand-over is as in the third round.

**4. Stock combinations that may not be advertised (first look).** Nothing here shows a combination being filtered; these are the places where the outcome can be decided, and how far each can be checked offline.

- *Status 3 on the card's own rows* (513: three rows; 516: 277 of 973). If the inference above holds, these are advertised through the larger row and are not «lost». To be verified: read the code that sets 3, or compare with a capability log of a phone.
- *Status 2* (516: 148 rows, e.g. B1A+n3A+n77A; none has a row at 1 with the same or a larger band set). Not known; pending.
- *The inputs the evaluation and the work lists depend on:* the band preference (block at D+0x1cc08), the RF band masks, the LTE band mask and the LTE band list from LTE RRC, the requested bands of the enquiry, EFS items (all zero here), the settings compared by `0xc63d2b70`. Each can now be varied in `cap2_run.py`; none was varied in this round except the request (absent / every band).
- *The per-PLMN lists* (`plmn2cacombos_*.mdb`, first section of this chapter) and the carrier `mcfg_sw.mbn` files, which changed between versions: not run through any code here.

Nothing in this round shows which stock combinations a real phone leaves out. Pending, not «filtered».

**Where this leaves the two files.** No evidence supports writing them to a phone, and this round adds a reason for caution rather than removing one: on the advertising side the added combination now gets as far as the EN-DC work list like a stock one (LTE-side evaluation only, request set by hand), while on the validation side every run still refuses it with card 513 and accepts it only with a card that has the row. If both hold on a phone, the combination would be offered and then refused when configured. Neither the final capability message nor the behaviour after the refusal has been observed.


### Bandwidth masks, what statuses 2 and 3 are, and the encoders (2026-12-20, fifth round)

Offline as before; nothing written to a phone. Scripts: `tools/emu/op12-emu/emu5/` (new ones; the older ones are unchanged). Raw outputs: `out/op12-emu/` (`bw5-513.txt`, `cap3-*.txt/.json`, `predict.txt`, `st_probe-513.txt`, `st516.txt`, `outprobe-*.txt/.json`, `outcmp-513.txt`, `enc-*.txt`). Card 513 unless said otherwise; card 516 where named. Three classes are kept apart below: **run** (executed in the emulator), **read** (disassembly only), **not known**.

**1. Why the per-band bandwidth masks were empty.** The three candidates of the fourth round, one by one (`bw3.py`, `bw4.py`, `bw5.py`):

- *The static per-band table is not the cause* (run). `0xc63a60f8` fills a record with masks (n78: 0x2be, 0x7ebe, 0x7ebe for the three first spacings). `0xc63a7aac` then ANDs them with what `0xc63a76f4` returns, and that is where they become 0.
- *`0xc63f1f94` is not the cause* (run). With its stand-in removed the routine runs whole (the initialiser takes 301,725 instructions instead of 300,291), the 13 per-band records are byte-identical (same hash) and the masks are still 0. Only the settings block D+0x178.. differs. It is no longer replaced.
- *The cause is the RF driver's bandwidth query* (read and run). `0xc63a7634(band, spacing)` asks `0xc5e88a84`, which is one instruction: `r0 = memub(gp+0x8ab)`. That byte is 2 in the image; the RF initialiser around `0xc4d73030` writes 1 into it when it succeeds (writes at `0xc4d7335c` and `0xc4d73478`). The stand-in answered 1, which is the state of a phone whose radio works, and the code then calls `0xc6333b00` -> `0xc47c41e0` (RF band, spacing, mask). The RF code reads the same byte from memory through its own trampoline `0xc45b2fac` and finds 2; with the byte set to 1 it goes on to `0xc47c4308`, which asks the RF card object (`0xc44b8e1c`) and stops in the vendor's fatal-error path because that object does not exist here (trace in `bw4.py`). Any other answer than 1 makes `0xc63a7634` return 0xffff (read; not run as a whole, because the initialiser takes another path into operating-system code with that answer).

So the input that is missing is the RF driver's per-band bandwidth table, built on a phone by the RF initialiser from the card's signal paths. It was **not** reproduced. `boot2.py` puts a stand-in at `0xc6333b00`: every bandwidth for every band and spacing; the vendor's static table then limits it (n78: 30 kHz 0x7ebe; n1: 15 kHz 0xbf). This is an upper bound, not the phone's values. Two further inputs of the same function were read and left at «not set»: the per-band lists read by `0xc63e2898` and `0xc63e25f4` (they AND and OR further masks; EFS-backed, all zero here) and the item `cap_disable_bw_limit`.

With that stand-in (run, `cap3_run.py`; `0xc5ad4e88`, the context getter the sort comparator `0xc5e88fc4` uses, also needed a stand-in):

| card 513, table in use | NR band index list | calls of `0xc63df0ec` type 2 / 3 / 4 | NR-CA rows at status 1 / 2 | EN-DC rows at 1 / 3 | work lists EN-DC / NR-CA (request set by hand) |
|---|---|---|---|---|---|
| stock | 13 bands | 11 / 13 / 13 | 6 / 31 | 37 / 3 | 37 / 6 |
| 77-row control file | 13 | 11 / 13 / 13 | 37 / 0 | 40 / 0 | 40 / 41 elements |
| 78-row candidate file | 13 | 11 / 13 / 13 | 37 / 0 | 41 / 0 | 41 / 41 elements |

NR-CA is now evaluated and counted. Type 4 (NR-DC) is called 13 times on a table that is empty here (the public parser does not read an NR-DC table, so none is loaded). The 6 stock NR-CA rows at 1 are n38A, n40A, n41C, n77A, n78C, n78A; the other 31 are at 2, for the reason in point 2. The candidate's row 40 (B3A+B7A+n78A) is in the EN-DC work list, as in the fourth round. Card 516 in the same environment (boot 7,428,975 instructions): EN-DC 548 / 148 / 277 as before, NR-CA 32 rows at 1 and 1,438 at 2, work lists 548 and 32 with the request set by hand; B3A+B7A+n78A (rows 414, 418) is at 3 and not in the work list, the six larger rows (355, 356, 383, 384, 411, 415) are.

**2. What statuses 2 and 3 are.** Read in `0xc63df0ec` and checked against every run.

Each 40-byte combination of a card table names two 32-byte masks of the table's mask array: one at +0x1c (A below) and one at +0x20 (B). The function compares them with a 32-byte «enabled» mask E picked by type from block P: P+0x178 for type 2 (EN-DC), P+0x198 for type 3 (NR-CA), P+0x1b8 for type 4.

- A and E share no bit: status 2.
- A, B and E share a bit: status 3 (when a flag of the function is set; it was in every run).
- Otherwise 1, unless bits 0xc0 of the row's flags lead to 7, 8 or 9 (not seen).

`predict.py` applies this to the card file alone, with E taken from the run: card 516 EN-DC 973 of 973 rows (548 / 148 / 277), 516 NR-CA 1,470 of 1,470, card 513 EN-DC 40 of 40, NR-CA 37 of 37. No row differs.

*What the bits are* (read, partly run). They are entry numbers of a table the modem holds at `0xc3742240`: 60,240 bytes, first byte a flag, then a 32-byte identifier. `0xc63ed258` copies it from one of two tables built into the modem image (`0xbfbb70c4`, `0xbfbc5c14`). Every card table carries a 32-byte identifier at +0x28 of its descriptor (the same in cards 513 and 516, EN-DC and NR-CA), and `0xc63ecf88` compares it with the modem table's; the cards' identifier equals that of the first built-in table. The built-in table defines entries 0 to 9, each with a type byte; the card masks use 75 of the positions 0 to 77 (the same in the five cards looked at, 502, 510, 513, 516 and 540, both tables each). `0xc63e945c` turns the entries into sets by type in the block at D+0x1cc08, and `0xc63cd778` computes E from those sets, subtracting further sets under conditions on flags that are zero here. In every run: E = {0,1,2,3,4,8,9} for EN-DC, {2} for NR-CA (plus 55, which came only from the ones written by hand and changes no status: `cap3-513-prefvendor.txt`), {2,4} for NR-DC.

What an entry *means* is not known. The record of each entry holds numbers such as 100, 120, 40, 8, 4, 12; not decoded.

*Correction of the fourth round.* The four sets at +0x280.. of the block at D+0x1cc08 are sets of these entry numbers, not band masks, and the vendor code fills them itself; writing ones into them was a wrong stand-in of the third round, harmless for the statuses as shown above.

*The 148 rows at 2 on card 516, and the 27 rows with two NR bands that are at 1* (`st516.py`, card file only). All 27 name mask 107 = {0}; their NR pairs are n38+n78, n40+n77, n40+n78, n41+n77, n41+n78. The 148 name mask 109 = {7} (77 rows) or mask 111 = {6} (71 rows); their NR pairs are 25 others, each with an FDD band (n1+n78, n3+n78, n28+n41, ...). No NR pair occurs with both statuses, and no mask is shared between the two groups. So in the runs the difference is which table entry the row names: 0, or 6 / 7, and entries 6 and 7 are not in E. «Two NR bands» is not the condition; the flags word is not either (0x0033 and 0x003b occur in both groups).

*Status 3.* The fourth round's guess (a row covered by a larger one) now has a mechanism rather than a correlation only: the second mask B, which the public parser labels `envelope_mask`, is non-empty exactly on such rows (513: 3 of 40 rows; 516: 282 of 973, 277 of which end at 3), and status 3 keeps the row out of the work list while the larger rows are in it. What the network is told about the smaller row was not observed.

*What this does not establish.* E depends on the table entries' types and on flags answered by stand-ins (EFS items as zeros, single-SIM mode, two feature queries). A phone may enable other entries. The 31 NR-CA rows at 2 on card 513 include n1A, n3A and n28A alone; a phone that offers those bands standalone from this card's table cannot have E = {2} (my inference from the rule, not an observation), so the E of these runs is, at least for NR-CA, probably not a phone's. Which rows end at 2 on a phone is therefore **not known**; the rule and its inputs are.

*An effect of the string file.* With `cap_band_combo_v2` in place the converted tables are used and every row ends at 1 (control file: NR-CA 37 of 37, EN-DC 40 of 40): the selection by the cards' masks, which leaves 31 stock NR-CA rows and 3 stock EN-DC rows out in these runs, does not happen. Whether the converted tables carry masks at all was not read.

**3. From the work lists to the encoders.** Layers kept apart: evaluation (point 1), work list (point 1), builder output, value structure, encoded bytes, decoded message.

*Builder output* (run, `out_probe.py`, `out_cmp.py`). The wrapper `0xc63d6f60` calls `0xc63d2ac0` (work lists) and then `0xc63d6e9c`, which clears and refills a table of 200 buckets of 0x28 bytes at D+0x19a00 (0xe02fd428); each bucket has a list of 74-byte elements: six bytes per band (band minus 1, a type byte, four more), then the number of bands and one more byte. Decoded that far, each element is one set of bands:

| card 513 | elements | of which with an LTE band | difference to stock |
|---|---|---|---|
| stock | 39 | 34 | |
| 77-row control file | 50 | 34 | 13 NR sets added (n1+n8, n1+n78, n28+n41, n7, n20, n66, ...); n41 and n78 alone absent |
| 78-row candidate file | 50 | 34 | as the control, plus **B3+B7+n78** added and **B7+n78 absent** |

So one layer below the work list the added combination is there, and the two-band B7+n78 element is no longer separate (the stock run has no separate B1+n78 or B3+n78 element either, with B1+B3+n78 present: the builder keeps the larger set). Not decoded: the four other bytes per band, the last byte, the object at D+0x1b6c (5 elements of 70 bytes for stock, 15 with either file).

*The two encoders* (read, then run as far as they go, `enc_run.py`). The handler around `0xc5e83900` calls `0xc63f0288` for UE-MRDC-Capability (PDU number 0x27, value structure at D+0x1b90) and `0xc63ef5a0` for UE-NR-Capability (PDU 0x29, D+0x1b8c). The function names come from the vendor's own messages («Failed to encode UE_NR_Capability PDU», call site `0xc63ef858`). The request handling in front of them (`0xc63d6f84`, which compares the band masks at D+0x98.. with those of block P and re-evaluates) was read and not run; the request is still set by hand.

- *UE-MRDC-Capability:* runs through the fill of 34 combinations in all three cases (the LTE RRC query `0xc5934234`, reached through `0xc65790e4`, is called 34 times; it is answered 1 with empty output, so nothing of the LTE side is in the structure), reaches the vendor's encode wrapper, and the ASN.1 runtime returns -10. The vendor code logs «Encoding failed. Status = -10» for PDU 0x27. **No encoded bytes.** The library's global state (pointer at gp+0x13a3c) is not initialised here; its initialiser was not looked for. Stand-ins added for this path: the memory-pool calls `0xc6356e0c`, `0xc6356c64`, `0xc63571d4`, `0xc6375d94`, and the byte `0xc3908266` set to 1 by hand (an assertion at `0xc65787b8` requires it; meaning not read).
- *UE-NR-Capability:* logs «Populating [5] NR CA combos» for stock and [10] for either file, then stops in a vendor assertion at `0xc6574808` («Param passed is out of range», value 0, allowed 1 to 6): a field of a 64-byte per-band record that is zero here. Which input fills it was not traced (the message «EFS to LIMIT UL MIMO» printed just before suggests the per-band MIMO data; not checked). **No encoded bytes.**

*Not reached:* any encoded message, hence nothing decodable; the LTE part of the EN-DC combinations; the feature sets; the capability enquiry handler as a whole; card 516 through the builders and encoders.

**4. Stand-ins and hand-set inputs of this round, in one place.** RF bandwidth query: every bandwidth (stand-in). RF-initialised query: 1. Modem feature query `0xc61585fc`: 1 (assumption, unchanged). RF feature query `0xc662421c`: not available. EFS items: all zero. RF band masks and LTE band mask: every band (by hand). Single-SIM mode byte: 1. Requested bands and the four masks at the start of block P: by hand. For the encoders: four memory-pool calls, the LTE RRC query, one mode byte.

**Where this leaves the two files.** No evidence supports writing them to a phone. This round moves the added combination one layer further on the advertising side (present in the builder output, with B7+n78 folded into it) and still does not reach an encoded message. On the validation side nothing changed: card 513 refuses the configuration, card 516 accepts it. Two new reasons for caution are specific: with the string file the selection by the cards' own masks is not applied to any row, and a stock element (B7+n78) changes form.

### What has to be added, tested by adding it: rows grafted into the card's table (2026-12-20, sixth round)

The owner's question for this round: now that the vendor code runs in an emulator, can it say how a combination is added? The earlier rounds changed the two EFS files and left the card as it is. This round changes the other side: rows are added to the card's own combination table as the modem sees it, and the vendor's check, evaluation, work list and builders are run on that. With such a row the modem accepts and lists B3A + B7A + n78A without any `cap_band_combo_v2`. So what has to be added is known and tested in the emulator; where it has to be is the signed card, and this round found nothing in EFS that puts a row there. Everything is offline; nothing was written to a phone.

**The graft** (`tools/emu/op12-emu/emu6/gcard.py`). The combination array of card 513's EN-DC table (40-byte records) is copied to the end of the card image with the new records appended, and the table descriptor is pointed at the copy (count at `+0` and `+0x4c`, array at `+4`; for a new band group the same with the 12-byte array at `+8` and its count at `+0x5c` and `+0x60`). This is the table as the modem would have it after loading such a card. It is not a loadable card: the ELF segments are not extended and nothing is hashed or signed. A row is written like its stock neighbours: band-group indexes ended by `0xffff`, flags `0x33`, number of band groups, then the three words at `+0x1c`, `+0x20`, `+0x24`.

| Variant | Rows added |
|---|---|
| a | the two rows card 516 has (its 414 and 418): uplink on B3 `[30, new, 12]` with one new band group (B7A without uplink, copied from 516's group 229), and uplink on B7 `[51, 33, 12]` from 513's own band groups; masks 24 / 2 as 34 of the 40 stock rows have them |
| b | the uplink-on-B7 row alone (no new band group) |
| c | as b, but the first mask index is 23 (a mask with no bit of the enabled set) |
| d | as b, but the first mask index is 2 (the empty mask) |
| n | NR-CA table: n7A + n78A `[3, 15]`, written like the stock row 8 (n3A + n78A: flags `0x833`, masks 19 / 2) |

**Runs** (`g_gate.py`, `cap3_run.py --filter`, `out_probe.py`, `g_nrca.py`, all through `g.py`; outputs `gate-513*.txt`, `cap3-513+*-filter.txt`, `outprobe-513+*.txt`, `outcmp-g.txt`, `gnrca-513*.txt` in `out/op12-emu/`). The vendor's whole initialiser builds index [0] from the grafted table itself (boot 306,656 to 309,539 instructions against 304,709 for stock). No string file is loaded; the mode bytes stay 0.

| Card table | `SCG_CFG_REQ` check `0xc63b30b8`, uplink on B3 | uplink on B7 | Status of the added row(s) | EN-DC work list | Builder output |
|---|---|---|---|---|---|
| stock 513 | 0, «No RF supported band combo indices …» | 0 | – | 37 | 39 elements |
| a | 1 (16,617 instructions) | 1 (16,672) | 1, 1 | 39, both rows in it | 40 elements: both B3 + B7 + n78 elements (one per uplink), the separate B7 + n78 element gone |
| b | 0 | 1 | 1 | 38, the row in it | 39 elements: one B3 + B7 + n78 element, B7 + n78 gone |
| c | 0 | 1 | 2 | 37, not in it | not run |
| d | 0 | 0 | 2 | 37, not in it | not run |

- The stock controls keep their answers in every variant (B3A + n78A, B7A + n78A, B1A + B3A + n78A: 1; B1A + B7A + n78A, B7A + n41A: 0), and the stock rows keep their statuses (37 rows 1, 3 rows 3).
- The LTE-side query `0xc63c34ec` answers 1 for B3A + B7A in both orders with variant a, and only for B7A + B3A with b (stock: 0 for both).
- The check gives the same verdicts when the capability sequence (refresh, `0xc63d2b70`, the two list functions, the evaluation) is run before it (`gate-513*-eval.txt`).
- NR-CA, variant n: the lookup `0xc63c1780` finds n7A + n78A with the uplink on n7 (the new row 37) and not with the uplink on n78; stock finds neither. Its status is 2 and it is not in the work list, exactly like its stock sibling n3A + n78A in this environment (the enabled NR-CA mask here is {2, 55}, which is probably not a phone's; fifth round).

**What a row needs, as far as these runs go.**

- One row per uplink arrangement. The uplink-on-B7 row does not serve a configuration with the uplink on B3, in the check or in the LTE-side query.
- A first mask that is not empty, for the check: the lookup compares the row's first mask with a mask that had all 256 bits set in every run, before and after the capability sequence (which mask that is on a phone was not read). Variant c passes the check and d does not.
- A first mask that shares a bit with the enabled mask of the type, for being advertised: c and d get status 2, as the rule of the fifth round predicts, and stay out of the work list.
- Band groups: the card's existing ones are enough for the uplink-on-B7 row; the uplink-on-B3 row needs a B7 group without uplink, which 513 does not have.
- The flags word, the third word and the `0x40` bit that separates otherwise equal band groups were copied from the neighbours and not varied.

**The vendor's name for the masks.** `rf_endc_band_combos_algorithms.cpp` has «rfm_get_band_combo_info: env_mode_mask_idx %d or env_mode_subset_mask_idx %d exceed». A combination record has two mask indexes that behave as that message names them: the one at `+0x1c` is compared with the enabled set, the one at `+0x20` marks a row as contained in a larger one. So the bits are envelope modes in the vendor's terms (that the first index is `env_mode_mask_idx` and the second the subset one is my reading from their roles; the function was not read, and what an envelope mode is physically is still not known). That file's eight messages are all getters; nothing in it builds combinations.

**Still no unsigned source for such a row.** Looked at again this round:

- *Callers* (searched in both listings). The three functions that fill index [0] (`0xc63d8b6c`, `0xc63d9634`, `0xc63d9aa8`) are called from the walk over the RF table only (`0xc5e88ec8`, `0xc5e88f50`, `0xc5e88f7c`). The walk `0xc63b1098` is called from the initialiser and from `0xc5e827f8` and `0xc5e842b0`; the RF table fetch `0xc63f1f94` from the initialiser and `0xc63b1dec`. The low-priority listing has no call to any of them.
- *EFS items* (`g_efs.py`, `gefs-513-01.txt`, `gefs-513-ff.txt`). During the initialiser as emulated the NR RRC item store is asked for four items (`cap_add_bw`, `cap_disable_bw_limit`, `cap_limit_bw`, `rqos_config`) and during the check for none. With every item reading as bytes of `0x01`, and again `0xff`, the boot takes 304,527 instructions and the three verdicts are unchanged (B7A + n78A 1, B3A + B7A + n78A 0 for either uplink). This is a narrow search: the device settings reader `0xc63af200` is replaced in this set-up, so items that reach the context through it were not varied.
- *Other cards of the same firmware.* 511 and 512, the two that carry all 15 RFFE parts of the phone by the rough search of the first section, have no EN-DC or NR-CA combination that 513 lacks (40 / 34 and 40 / 35 rows). The cards that have B3A + B7A + n78A are 502 to 508, 516, 517 and 540 to 542.
- *NV 28874 (LTE carrier aggregation), located and read, not run.* `0xc46572a4` reads three RF NV items from a table and hands each to `0xc4657230`, which sends item `0x70ca` to `0xc4657154` (`rflte_nv_populate_ca_bw_class_combo_nv`). That function counts and parses the item (`0xc4669c18`, `0xc466949c`) into the LTE common NV table (pointer at `gp+0x7b94`): a copy of the item at `+8`, its size at `+0xc`, the parsed structure at `+0x10`. All 58 loads of that pointer are in the RF LTE NV code (`0xc4655d3c` to `0xc46690cc`), and the only read of `+0x10` found within six instructions of a load is the «already populated» test at `0xc465718c`. So the item is read and parsed when present, and no reader of the result was found. That is a search by pattern; a reader that takes the address by arithmetic would not show.

**One thing that did not reproduce.** After the capability sequence the LTE-side query `0xc63c34ec` returns 0 in 109 instructions for every input, stock rows included: it leaves early when the 8-byte value at `D+0x1cb78` is 1. What sets that value was not read. The LTE-side results of this and the earlier sections are therefore for the state before that sequence.

**What this means.**

- In the emulator a card row is sufficient for both halves on the RRC side: the configured combination is accepted and the combination is advertised as far as the builder output. The string file is not needed for it. The two-file recipe lacks exactly this row.
- The removal of the separate B7 + n78 element happens with a card row as it does with the string file, so it is what the builders do when a larger row with the same bands is in the work list, as with B1 + n78 and B3 + n78 on the stock card.
- The row has to be in the table the RF driver hands to NR RRC, and that is the card's, which is authenticated (see «Rebuilt legacy cards and the DLFS loader»). For this phone the answer to «how is it added» is therefore: by a row in a card the loader accepts, plus a route (the EFS route table of the first file, or the card). No evidence supports writing the two files to a phone, as before.

**Not established.**

- Anything on a phone. The enabled masks of a phone, hence which stock or added rows it would advertise.
- The RF side of a grafted table: routes, the bandwidth table, and what RF itself does with a combination record (`rfm_get_band_combo_info` checks the two mask indexes against a count). Only NR RRC was run.
- The encoders stop where they stopped in the fifth round, so there is still no encoded capability for any case.
- The LTE carrier-aggregation table of the card was not touched; whether LTE B3 + B7 with the layers a network would use is in it was not rechecked here.
- Row fields other than the band groups and the first mask were not varied. The NR-CA variant was run through the lookup and the evaluation only.

### Is the signature checked at all? The loader's decision, run (2026-12-20, seventh round)

The owner's objection to the previous section: «the card is authenticated» had only been read, and a signature that sits in a file is not the same as a signature that is checked. That is right, and the previous section stated it too flatly. The decision in `DLFS_OPEN` was run in the emulator this time. Result: the signature is checked only when the hardware reports that authentication is enabled for the modem code segment. Whether a OnePlus 12 reports that is a fuse value, which the emulator cannot supply and which was not read from a phone.

**The decision** (`dlfs.c`, stored address `0xa9b584bc` to `0xa9b58718`; `tools/emu/op12-emu/emu6/dlfs_dec.py`, output `out/op12-emu/dlfs_dec.txt`). The vendor code runs as it is; its three inputs are answered by the script.

| Input | Card file |
|---|---|
| the word at `0xc07937a8` is 0 | opened; the hardware is not asked and nothing is authenticated |
| word 1, hardware query `0xa98cd258(3, &auth_en)` answers 0 | opened; the authentication `0xa98ccf20` is not called |
| word 1, Auth_EN 1, authentication answers `0x2ecb770` | opened |
| word 1, Auth_EN 1, any other answer, `/nv/item_files/msf/dlfs_img_verify_err_fatal` absent | not opened: «dlfs_auth_img() failed with error», «MBN hash auth failed», «dlfs_open() FAILED», returns −1 |
| the same with that EFS file present | the vendor's fatal-error routine |
| the hardware query itself fails | not opened: «failed TO get HW Auth_EN» |

- *The word at `0xc07937a8`.* It is 1 in the image. Searched again now that all code is readable (the two CLADE listings and the plain code segments, by the extender word that covers its 64-byte window): five places use that window, all in `dlfs.c`; the other four take the 8-byte table before it (`0xc07937a0`) or the array after it (`0xc07937b0`). Only `DLFS_OPEN` reads the word and nothing writes it by address. A write through a computed pointer would not show in this search.
- *The hardware query.* `0xa98cd258` is in `secboot_qdi.c` («Return value from secboot_qdi_is_auth_enabled is %d», «Error in reading auth_en fuse»): a call into the secure-boot driver, outside what is emulated. Its first argument is 3. In the public source of an older platform (`secboot_hw.h` of MSM8909W) 3 is `SECBOOT_HW_MSS_CODE_SEGMENT`, «code segment in SECURE_BOOTn register» for the modem; the SM8650 header is not public, so that the number means the same here is an assumption.
- *The authentication.* `0xa98ccf20` is given the hash segment and its length. It was not run; only its verdict was supplied. So this round shows what the loader does with a verdict, not that a rebuilt card gets a bad one. That a changed hash segment fails a signature check is how such a check works, not something run here.
- The per-segment hash comparison in `DLFS_READ` («full segment _fread done, now hash-verify») is separate from all this and was read, not run. `tools/legacy_lte_ca.py` recomputes those hashes.

**What this means.**

- «The card must be signed» is conditional. If the phone's Auth_EN for the modem code segment is 0, a rebuilt card with correct hashes is opened and the row of the previous section could come from a rebuilt card. If it is 1, a rebuilt card is not opened, and without the EFS file the result is a failed open, not a crash.
- Which of the two a OnePlus 12 is cannot be settled offline. It is the same kind of fuse that decides whether the modem firmware itself has to be signed, and retail phones normally have it set; the owner's OnePlus 13 reports `secureType` 3. For the OnePlus 12 it was not read. (2026-12-27, tenth round: settled — it is 1; see below. Neither `/proc/oplus_secure_common/secureType` (the overall state, not this exact bit) nor the F3 message «Return value from secboot_qdi_is_auth_enabled is %d» could have answered it: that message logs only the QDI wrapper's status, and DLFS is not a QDI client.)
- Why the OnePlus 13 needs no signature: the cards used there are data files that RF code reads from EFS, and no loader step of this kind is on that path. The OnePlus 12 card is a shared object with code (`get_rrc_ca_table` is a function in it) that the dynamic loader opens through DLFS, and the check is in that open. The EFS files of the OnePlus 12 (route table, `cap_band_combo_v2`) are unsigned in the same way as on the OnePlus 13.

**Not established.** The Auth_EN value of any OnePlus 12. What the authentication checks in detail and its verdict for a rebuilt card. What RF does when the card is not opened. Whether anything writes the word at `0xc07937a8` through a pointer.

**The EFS dump does not show the fuse state (checked 2026-12-20).** The 1,646 files of the real OnePlus 12 dump were searched for it: file names and contents for secure-boot, Auth_EN, fuse, debug-policy and similar words (three hits, none related), the two empty `qmct/QMS_BOOT` and `qmct/QMS_AUTH`, the three flags under `nv/item_files/oem`, the restore log (not readable text) and the EFS debug logs. Nothing in it records the answer of the hardware query. That fits the code: the loader asks the secure-boot driver each time and stores nothing in EFS. The encrypted directories with hashed names and `data/secure` are there, but their presence says nothing about this fuse. The value has to come from the phone itself.

### Has anyone added combinations on a OnePlus 12? The public capability store (checked 2026-12-20)

The store this project started from (`uecapability.smartphonecombo.it`, `/store/list`, 49,334 uploads on the day) was searched for the OnePlus 12 (model names and numbers, SM8650, X75): 20 uploads. None says that an RF card or an EFS file was changed, unlike the 110 uploads for newer phones that say «custom RF card» in so many words. Three are worth a note:

- *«oneplus 12 china mod» and «oneplus 12 china mod 2»* (2026-02-20, over-the-air capability messages). Every combination in them is one the stock card 513 covers: 39 LTE rows, 10 EN-DC rows (`B7A + n78A`, `B1A + B3C + n78A`, `B3C + n78A` and so on). The network had asked for LTE bands 1, 3, 7, 8, 20, 28 and NR n3, n78, so a combination outside those bands would not show; within them there is nothing added, B3 + B7 + n78 included. What the «mod» was is not stated.
- *«Oneplus 12 China»* (2024-03-14, the modem's own LTE table read through FTM): 84 rows, the count of card 513.
- *«OnePlus 12 CN LTE»* (2024-11-11, the same kind of dump): 132 rows. It matches none of the 34 cards of the 17.0.0.100 firmware (each lacks at least 11 of its band sets; 513 lacks 32). Row by row it is not «the stock 84 plus additions» either: 76 rows are identical, 8 stock rows are absent (the uplink carrier-aggregation rows and four B39 + B41 variants) and 56 are different or new (B40 pairs, B42, B48, four-carrier rows). That pattern reads as another card build, not as rows added to 513; which card it is was not found. The firmware versions at hand are all 16.x and 17.x, so a 2024 build could not be compared.

So the store holds no record of a combination added on a OnePlus 12. That is an absence in one public database, not evidence that it cannot be done.


### A flashable 513, with the combination and its route in the same card (2026-12-20, eighth round)

This round stays on card 513. It does not substitute another card, bind-mount a file, or use `cap_band_combo_v2`. The question is whether a modem partition can be rebuilt so that 513 itself gains B3 + B7 + n78. The answer offline is more specific than «signed card, impossible»: such a partition can be built, its segment hashes pass the vendor's own hash-verification routine, and the vendor's NR RRC accepts and builds the added combination. The remaining hardware authentication and real-RF checks are separate and are not claimed here.

**The EFS resource-table consumer does not provide another combination table.** The targeted read of `rfc_ca_search_mc_bg_entry` in the corrected CLADE listing confirms the earlier boundary: after the request is prepared, the flag at `0xc4461a47` selects the EFS radio-resource search (`0xc481ba48`); a miss or a clear flag falls through to the card's table getters and the card route search. The table is for radio resources, not a second source of RRC combination records. The rest of this round therefore changes only 513's own combination and route data.

**The card built for the flash simulation** (`out/op12-card513-flash-sim/513-c.mbn`):

| Item | Stock 513 | Rebuilt 513-c |
|---|---:|---:|
| Bytes | 397,972 | 400,614 |
| LTE CA records | 84 | 84 |
| NR-CA records | 37 | 37 |
| EN-DC records | 40 | 41 |
| EN-DC band groups | 56 | 57 |
| LTE + NR 3CC route records | 4 | 5 |

The added EN-DC row is B3A with two RX layers and no uplink, B7A with two RX layers and uplink, and n78A with four RX layers and uplink. It uses the same `0x33` flags and mask indices as the neighbouring stock rows. The new B3 band-group descriptor is appended to an EN-DC-specific copy of the band-group array; NR-CA still points at the original array, so it is not changed along with EN-DC.

The matching card route is `[(4, 4), (45, 39), (104, 32)]`, flags `0x1fff`: B7 resource row 4 (RX 61, 64, TX 66), B3 resource row 39 (RX 47, 49, no TX), and n78 resource row 32 (RX 130–133, TX 135). These are existing 513 resource rows. `LegacyCardRoutes.problems()` reports no receiver, PLL, device, direction or layer problem, and `unbacked_pairs()` reports no band pair that lacks stock backing. The route is appended after the four stock 3CC routes, preserving the ordering of their first bands (B1, B1, B3, B3, then the new B7). Its array pointer, dynamic symbol and both count fields are updated. This is a data and resource audit, not an RF allocation on a phone.

The route contents were also executed through the vendor's resource-table parser and search (`route_verify.py`, `route-verify-report.json`). The two records are read from rebuilt 513-c, converted to that parser's input format, and run with the same request used by the earlier 168-route known-answer test. The candidate returns 1 after 1,621 instructions and the stock B7 + n78 control returns 1 after 1,080; B7 + B1 + n78 and the B3-uplink arrangement return 0. The three returned radio rows are byte-for-byte the expected stock B7 row 4, B3 row 39 and n78 row 32. This validates the route contents and the vendor's resource search, not the full C++ card-object loading path or RF allocation on a phone.

The new arrays follow the final LOAD memory image. The EN-DC descriptor and combination-array symbol point to the expanded table; the 3CC route descriptor, array symbol and count point to the expanded route table. The MBN v7 SHA-384 entries are recomputed. The 104-byte signature and 3,360-byte certificate chain are preserved byte for byte, **not regenerated**. SHA-256 of the rebuilt card is `08e17c44ca9a10424c4ba61ae0bf3efcf11da5b0ab08919b987a00b4b61c22cd`.

Two earlier RRC-only controls are kept in the same directory as `513-a.mbn` and `513-b.mbn`. The first has both uplink arrangements, the second only B7 uplink with a four-layer B3 component. They are controls for what the RRC table can express; they are not the final route-consistent candidate and must not be confused with 513-c.

**The partition really can hold it without moving another file.** `simulate.py` writes 513-c into the 513 file's existing FAT16 chain in the public 17.0.0.100 CN modem partition. The chain is clusters 2825 through 2849, 409,600 bytes in total, so the 400,614-byte card needs no new cluster and leaves 8,986 bytes of slack. Only the card data and the directory entry's file-size field change; the chain and all other file locations stay as they are. The script then reads the chain back and requires the extracted card to equal `513-c.mbn` byte for byte. The modified partition is `modem-513-c.img`, SHA-256 `efa7cf140efe7f1643595ced249bcc2ce8e82b555a3b7c65f702785f43d70767`. It differs from the source in 1,004 bytes. This validates the FAT write and readback, not a bootloader flash.

**The vendor's DLFS hash routine was run, including a negative control.** `dlfs_hash.py` calls the routine at stored address `0xa9b58b78` on the final LOAD segment. The crypto driver is outside the emulated environment, so the script supplies the SHA-384 result; the vendor's digest comparison, success and error paths execute as written. Stock 513 returns 1, rebuilt 513-c returns 1, and a copy with one bit flipped without rebuilding the hashes logs `DLFS_HASH_VERIFY: error, hash doesn't match` and enters the vendor's error path. This closes the narrower question of whether the rebuilt segment and its updated size pass the segment-hash check. It is not a run of full `DLFS_OPEN`, and it says nothing about the separate signature verdict or the phone's Auth_EN fuse. That fuse remains unknown; if authentication is required, preserving the old signature is not a way to make the changed card authentic.

**The same rebuilt card was then read by the vendor's NR RRC code.** No EFS string file was supplied. The whole capability initialiser completes at `0xc5e80794` after 309,209 instructions, compared with 304,709 for stock 513. The results in `gate-stock.txt`, `gate-513-c.txt`, `cap3-513-c.txt` and `outcmp-513-c.txt` are:

| Input or output | Stock 513 | Rebuilt 513-c |
|---|---|---|
| LTE-side B7A + B3A query | 0 | 1 |
| LTE-side B3A + B7A query | 0 | 0 |
| SCG configuration, B7 uplink + B3 + n78 | 0 | 1 |
| SCG configuration, B3 uplink + B7 + n78 | 0 | 0 |
| B1A + B7A + n78A, and B7A + n41A | 0 | 0 |
| EN-DC work list | 37 | 38, including new row 40 |
| NR-CA work list | 6, indexes 29, 30, 31, 33, 35, 36 | unchanged |
| Builder output | 39 band-set elements | 39: the new B3 (2RX) + B7 (uplink) + n78 element replaces the separate B7 + n78 element |

The added row reaches the builder through the card's own mode-0 table, not through a converted EFS table. The output is still a builder structure, not an encoded UE-capability message. The stand-ins and hand-set request inputs are the same as in rounds five and six, including the RF bandwidth stand-in, so this does not prove what a real phone advertises over the air.

**Where the flash route stands.** The offline construction and RRC half now work on 513 itself, with a matching card route and without any mount or EFS combination file. A real flash still has two independent gates: the modem-segment Auth_EN / signature decision, and actual RF search/allocation followed by an on-air configuration. (2026-12-27, tenth round: the first gate is closed against this route — the phone's answer is 1, and it was never readable from the F3 `secboot_qdi_is_auth_enabled` message; the answer came from the query's own code plus SIM Lock's shared read. The second gate stands.) Neither is inferred from the successful FAT, SHA-384 or RRC runs above.


### The row through EFS without flashing or mounting: the DLFS directory redirect (2026-12-20, ninth round)

The question taken over from the eighth round: can the missing EN-DC row be supplied on the original EFS route, without flashing a modem partition and without a mount? One thing is closed and one thing is new. EFS still cannot put a row into the combination table that the configured-combination check reads; that table is in a card loaded through DLFS. But EFS can change the directory from which DLFS reads the card, and the vendor code that does this was run in the emulator. So the rebuilt 513-c card (with the B3+B7+n78 row and its route) can be placed in the writable RFS directory and loaded from there as `/readwrite/513_0_0.mbn`. No modem partition is touched and no mount is used.

**No EFS item adds the row to the validation table.** The check `0xc63b30b8` → `0xc63bfff4` builds its lookup with `D+0x1cb9c` for MRDC (`0xc63c016c`), and that pointer is written at one place, `0xc63b1390`, from the card-table getter (`rfm_get_ca_combo_pointer_v2(r0, r1)` at `0xc49987fc` calls `rfc_get_rrc_ca_table` at `0xc4596750`, which calls the DLFS card's `get_rrc_ca_table`). EFS combination sources (`cap_band_combo_v2`, `cap_prune`, the policy-manager string) feed the configured side, index [1], and the table built for advertising; none writes index [0] or `D+0x1cb9c`. The card's internal table (`0x5f2e0` on 513) is BSS and is never populated. This confirms, with the addresses, why «fill the row from EFS» cannot mean «create a row in the validation table from EFS»: the row has to travel in the card image, and EFS can only choose where that image is read from.

**The vendor's directory redirect.** In `dlfs_std_io.c`, `dlfs_ext_get_rfs_path_discover` (run address `0xbd874278`) stats and reads the EFS item `/nvm/msf/dmm/dlfs_ext_cust_param` (string at `0xbf9a0bfe`; the read buffer is 0xb4 = 180 bytes; the source lines named in the QDB strings for this function are 57–111). `dlfs_std_io_init` (`0xbd874754`) zeroes the RFS path buffer at `0xc1ec81a8` and calls it. If the EFS item is absent, it copies the firmware default `/readonly/firmware/image/modem_pr/so` (string at `0xbf9a0ca2`) into that buffer. If the EFS item exists and the read succeeds, the buffer keeps its contents as the RFS directory. The card file names, including `513_0_0.mbn` at `0xbf9a0d0a`, are in the firmware's card-name selection; `_rfs_fopen` (format string `0xbf9a0cf0`, used at `0xbd874398`) opens the chosen file under the RFS directory. The redirect is therefore an EFS item setting a directory string, not an EFS copy of the card.

**Run in the emulator** (`tools/emu/op12-card513-efs-sim/path_sim.py`, output `path-report.json`, `path-sim.txt`). The EFS stat and read calls, `memset`, the logging routines and one cleanup routine are stubs; the path discovery and `dlfs_std_io_init` are the vendor instructions. Two cases:

| EFS item `/nvm/msf/dmm/dlfs_ext_cust_param` | `dlfs_ext_get_rfs_path_discover` | `dlfs_std_io_init` global path at `0xc1ec81a8` |
|---|---|---|
| absent | returns 0 (14 instructions), buffer empty | `/readonly/firmware/image/modem_pr/so` (68 instructions) |
| 10 bytes `/readwrite` | returns 1 (14 instructions), buffer `/readwrite` | `/readwrite` (21 instructions) |

The first case is the default path; the second is the EFS redirect. The events recorded in the run show `/nvm/msf/dmm/dlfs_ext_cust_param` as the stat and read target (`events` in `path-report.json`). This is a run of the vendor path code, not a run of the full RFS file open or of `DLFS_OPEN` on a phone.

**The two files for the EFS delivery route** (`out/op12-card513-efs-sim/`):

| File / EFS path | Bytes | SHA-256 |
|---|---:|---|
| `dlfs_ext_cust_param` → `/nvm/msf/dmm/dlfs_ext_cust_param` | 10 (`/readwrite`, no newline or NUL) | `411ca4db8b163a95e0c1ff311cabf1d7a1f6521cb875dd943740920c3183e7cb` |
| `513_0_0.mbn` → RFS `/readwrite/513_0_0.mbn` | 400,614 | `08e17c44ca9a10424c4ba61ae0bf3efcf11da5b0ab08919b987a00b4b61c22cd` |

The second file is a byte-for-byte copy of the eighth round's `513-c.mbn`: stock 513 plus the B3+B7+n78 EN-DC row and the matching 3CC route; the fourth-round card parse and the eighth-round gate, work-list and route-search results apply to it unchanged. On Android the RFS `/readwrite` share is normally backed by `/mnt/vendor/persist/rfs/msm/mpss` (the symlink target in the public Qualcomm/Lineage RFS install targets; the target on this phone was not read because no phone was attached). A phone-side delivery, not done here, is: write the 10-byte file to `/nvm/msf/dmm/dlfs_ext_cust_param` with `efs_rw.py put`; copy `513_0_0.mbn` to the actual directory behind RFS `/readwrite` (verify the symlink first) and make it root-readable; restart only the modem with `tools/mss_restart.sh`. Rollback is removing the EFS item and the RFS card file and restarting the modem again. No modem partition is written and nothing is bind-mounted.

**The signature gate is unchanged.** `DLFS_OPEN` still runs the auth decision already run separately (`out/op12-emu/dlfs_dec.txt`): with the hardware Auth_EN for the modem code segment 0, the rebuilt card opens; with Auth_EN 1, the 104-byte OPLUS signature (preserved, not regenerated) fails and the card is not opened. The EFS directory redirect does not alter that check and the writable RFS path is not a bypass. (2026-12-27, tenth round: the phone's Auth_EN is now known — 1 — and it was never answerable from the F3 message `Return value from secboot_qdi_is_auth_enabled is %d` or the secure-type proc entry; see the tenth round for what that message is and how the answer was actually obtained.) Since Auth_EN is 1 on the phone, a rebuilt card with the old signature cannot be loaded from any directory, and flashing a modem image containing the same card does not change that either.

**Public repositories for an existing OnePlus 12 row tool (2026-12-20).** GitHub repository and code searches were repeated for the terms this route uses: `cap_band_combo_v2`, `dlfs_ext_cust_param`, `radio_resources_override_lte_single_carrier`, `radio_resources_selection_table`, `lte_nr5g_combos_info_table`, `PJD110`, `OnePlus 12` with RF card / EFS / CA combo, and Chinese equivalents. `lte_nr5g_combos_info_table` occurs only in `jason-akw/qcom-rfcard-mbn-parser` (and the parsers derived from it: reading and JSON/CSV export, no writer); `denysvitali/ca-combos-editor` edits the LTE CA NV item format only. No public repository, code hit, issue or README was found that adds an EN-DC row to an OnePlus 12 / SM8650 legacy card, uses `dlfs_ext_cust_param`, or writes an EFS cap-band combo file for this phone. That is a search result, not proof that no one has done it privately.

**What is still not established.** Nothing here was written to a phone; the RFS `/readwrite` backing path on this phone and the Auth_EN fuse value were not read; the full RFS open of `/readwrite/513_0_0.mbn`, a modem boot, RF allocation, an encoded UE capability and an on-air configuration were not run. The RFS redirect, card row, route and RRC checks are offline results; the hardware signature and real RF remain the two gates.


### The Auth_EN answer, and what accepts a card (2026-12-27, tenth round)

The open question since the seventh round is closed: **on the owner's OnePlus 12 (CPH2581 17.0.0.100 EX01), the Auth_EN the DLFS query returns when the stock card 513 is opened is 1.** The answer comes from reading the query's own code and running it, plus one recorded value that shares that code — not from the F3 message named in earlier rounds, which turned out to sit on a path DLFS never uses.

**The recording (2026-12-26, stock phone, one modem restart).** 49,243 F3 records over 48.48 seconds of a stock boot (`op12-rfcard-research/evidence/boot.json`). MCFG logs `mcfg_sfs_init: PASSED is_secboot_enabled - 1` and SIM Lock logs `simlock_init firstly read secure_boot: 0x1`. Every `secboot_qdi*` message is absent. The absence is not a mask effect: the recording set every SSID's mask to `0x0c0c0c0c` and read it back (SSID 0 included); the QDB entries for the missing messages are level 4, SSID 0, and the capture holds 7,135 SSID-0 records and 18,190 level-4 records from other files. The query path simply never printed.

**The card was opened during the recording.** Seven TFTP messages (20:12:58.585848–.639867) stat and read `/readonly/firmware/image/modem_pr/so/513_0_0.mbn` in sequential pieces totalling the card's exact 397,972 bytes — between the MCFG (58.441) and SIM Lock (58.665) messages. Nothing else was read from `modem_pr/so` except `rf_static_513_00_00.mbn`.

**What the query is (`dlfs.c`'s call at stored `0xa9b58560`, run `0xbd6c8560`).** `DLFS_OPEN` calls the thunk at `0xa98cd258` with `(3, &auth_en)`. The thunk builds a two-pointer block {`0xbd1ec7f0`, `0xbd1ec850`} and calls `0xa98d1938`. That function writes `*auth_en = bit 5 of memw(0xb01c8604)`, reading the word twice with a call between the reads (a shadow refresh whose chain polls QFPROM status registers at `0xa1ec2000`), and returns the magic `0x5a9d3aa0` when the two reads agree; the thunk returns 0 on that magic and 1 otherwise. There is no message call anywhere in the thunk or in `0xa98d1938`. The segment argument is ignored — a caller at `0xbd8557ec` passes 1 and gets the same bit — so the seventh round's «first argument 3 = `SECBOOT_HW_MSS_CODE_SEGMENT`» from public MSM8909W headers does not apply on this build. `0xbd1ec850` (the read-mismatch path) is a self-jump stub in this build. Four callers use the thunk: `DLFS_OPEN`, a fatal-error path at `0xbd489b64`, an auth-not-required path at `0xbd738634`, and the segment-1 caller.

**Run in the emulator** (`tools/emu/op12-emu/emu6/qdi_run.py`, output `out/op12-scratch/out2/secboot_qdi.txt`). The only outbound call on the query path (`0xa987d3e0`, with `r6` = refresh or mismatch handler) is the boundary stub; the shadow word is the script's input; every message routine is stubbed and counted. Bit 5 set: 21 instructions, return 0, `auth_en` 1, zero messages. Bit 5 clear: identical shape, `auth_en` 0. Shadow flipped between reads: three boundary calls (refresh, then the mismatch handler twice), return 1, zero messages. Null output pointer: return 1, zero messages. `DLFS_OPEN` with the real query in place of the seventh round's stub: bit 5 set and a good authentication verdict → the authentication `0xa98ccf20` is called and the card opens, zero messages; bit 5 clear and a bad verdict → the authentication is never called and the card opens, zero messages. Both cases look exactly like the recording.

**Where the message lives.** The QSR4 message id is the print-site address. `Return value from secboot_qdi_is_auth_enabled is %d` (id `0xbd1ecaf0`) is printed only in the QDI server wrapper at `0xbd1eca94–0xbd1ecaf0`, which calls the same `0xa98d1938` and logs after a successful answer. DLFS does not go through QDI, and no other component did during this boot: the `secboot_hw_get_serial_num` QDI messages are absent too. The OEM-side stub messages (`secboot_qdi_user.c`, ids 10/11/12) are the client end of the same unused service. The capture's silence is structural, not a filter.

**Who else reads the same bit.** SIM Lock's getter at `0xdc0fc058` checks a `0x55aa` guard on a cache word at `0xc4473590` and, on first use, tail-jumps through a veneer to the same thunk `0xa98cd258`, then caches the value. Its recorded `0x1` is therefore the same bit 5 of the same shadow word that DLFS's query returns — read 80 ms after `DLFS_OPEN`, within one boot, from a shadow written at boot time. MCFG reaches its `is_secboot_enabled` through its own configuration machinery (no thunk call near its print site); its 1 is corroboration, not chain-identical.

**What this settles.**

- Auth_EN for DLFS opening stock 513 on this phone is 1. The seventh round's two open cases are decided: the phone is the «Auth_EN 1» case. A rebuilt card with the preserved signature is not opened; the flash route and the EFS redirect both end at that.
- Earlier rounds said the F3 message above «answers» Auth_EN on a phone. It does not: it logs the QDI wrapper's status, only for QDI clients, and DLFS is not one. The three places saying so are corrected in place.
- The «secureType»/«Secure Boot: On» corroboration was never the mechanism; it only agreed with it.

**What still accepts a card: the stock-donor check.** A rebuilt 513 fails, but the gate verifies a card's signature against the attached chain, and every stock card in this firmware carries the same three certificates, byte for byte (leaf `OPLUS SM8650 Attestation`, intermediate `OPLUS Attestation CA`, root `OPLUS ROOT CA 1`); only the 104-byte signatures differ. All 306 unique cards across the nine local CN firmware versions (16.0.0.201–17.0.0.100) were scanned with `tools/emu/op12-emu/analysis/lib.py`: eleven carry {B3, B7, n78} EN-DC rows, and the exact form this project adds (`b7U` 2RX + `b3` 2RX + `n78U` 4RX) is present in stock 540, 541 and 542 — the EU (`aa579`) front-end cards — in every version. So a stock foreign card would pass `DLFS_OPEN` on this phone. It would still not give the combination: those cards are built for a different RF front end (EU `aa579` vs this phone's CN `aa545`), and their routes program resources this hardware does not have. Transplanting the row into 513 is a modified card again and fails the same gate. The donor path exists and is closed by hardware, not by the signature.

**Not established.** Who writes the shadow at `0xb01c8604` (the boot-time fuse read behind the refresh path; the QDI wrapper's own string calls it the «auth_en fuse»). What the authentication `0xa98ccf20` checks in detail and its verdict for any modified card (still supplied, not run). Whether the EU cards' resource tables conflict with this phone's RFFE in detail — the mismatch is stated at the front-end level, not per component. The source of the 2024 «OnePlus 12 CN LTE» 132-row dump: it matches no card in any of the nine versions. Whether Roosted's 40C3 tooling (talk 2026-12-29) covers signed legacy cards. RF behaviour if the card is not opened, and everything on-air, as before.

### The signature is actually checked, end to end, and the root is pinned in fuse shadow (2026-12-27, eleventh round)

The tenth round left open what `a98ccf20` (the authentication `DLFS_OPEN` calls when Auth_EN is 1) checks and what verdict a rebuilt card gets. It was run this round, in the emulator: `tools/emu/op12-emu/emu6/auth_run.py`. Stock 513 returns `0x2ecb770` (accepted); the rebuilt 513-c returns `0xc` (rejected) at the final signature check; a copy of stock 513 with one byte of the root certificate flipped returns `0xb` (rejected) before any ECDSA check.

**The hash segment on stock 513.** The v7 hash segment is the file range `0x1000..0x1f98` (3,992 bytes). Its header fields are the usual `7 / 0x18 / 0xe0 / 0xf0`; `signature_size` is `0x68` (104 bytes) and `certificate_chain_size` is `0xd20` (3,360). The 48-byte-aligned hash table starts at segment offset `0x120` (five SHA-384 segment digests, 240 bytes), the 104-byte DER signature sits at `0x210`, and the certificate chain at `0x278`: leaf `OPLUS SM8650 Attestation` (656 bytes), intermediate `OPLUS Attestation CA` (668), root `OPLUS ROOT CA 1` (630), then `0xff` padding to the end of the declared chain. All three are `ecdsa-with-SHA384` on P-384 (`secp384r1`). The 104-byte signature is a DER `SEQUENCE` of two 48-byte integers; the vendor passes its `r||s` form (96 bytes) to the verify function.

**What the vendor code checks, and what it calls.** `a98ccf20` initializes a security context (`a967bad0`), validates the v7 header (`a98ccd90`), and calls `a967bc78`. Inside that path the emulator made three ECDSA checks and the metadata/fuse checks below; all are in the vendor code below the emulated boundaries.

| Step | Vendor evidence | Value on stock 513 |
|---|---|---|
| root certificate SHA-384 vs fuse shadow | `a98cdd2c` → `a98d1e7c`: with fuse word `0xb01c8604` bit 4 set (`0x10`), `a98d1db4` reconstructs a 48-byte hash from QFPROM shadow `0xb01c8500` (7 bytes of each 8-byte slot); `a98ce5c0` hashes the 630-byte root cert with SHA-384 and compares at `a98016d0` | `24dc0d1232feb8539eb45488b9455e90d33c4e35b56cb21fb4245cdd8aeecb260f176741e728840aaa8b93a37e86af63` |
| leaf cert signed by intermediate | `a98d8ab8` → `a98d93b0` → `a968d880`: curve id 4, issuer public key `X||Y` (96 bytes), hash of the 533-byte leaf TBS, signature `r||s` (96 bytes) from the leaf cert | SHA-384 TBS `6e518e9c…`; sig `a1189041…`; verified |
| intermediate cert signed by root | same call with the 546-byte intermediate TBS and the root public key | SHA-384 TBS `c4dd6e78…`; sig `680dec5b…`; verified |
| MBN header + hash table signed by leaf | `a967c0…` uses the leaf public key on the hash-segment bytes `[0x0,0x210)` (40 + 488 bytes) | SHA-384 `c6aa1b3d6037e7ce…`; stock sig `938c8ca2…`; verified |

The metadata block at hash-segment `0x40..0x11f` is also checked against the hardware environment: `a98d2028` reads chip ID high half from `0xa2ac8000` (`0xa00c`), the device word at `0xb01c8700` (`0x51`), `0xb01c8704` (`0`), and the tag `0x00155a56` at `0x11c`, and compares them with metadata words `+0x10`, `+0x88`, `+0x8c` before accepting. The bounds/consistency checks of `a98d2028` run as written. So the check is not just "does an attached certificate chain validate": the root certificate's SHA-384 is pinned in QFPROM shadow, and the metadata ties the card to this chip/fuse population. The bit-4-clear fallback at `0xbf96a3f8` indexes two 48-byte slots (`0xa5` filler and `ad51ef28…` in this image), neither the stock root hash, so stock passes only through the fuse-shadow path.

**How the run is wired.** Everything from `a98ccf20` down through `a967bc78` and the `secboot_util` code runs as in the image; only the boundary pieces are supplied: SHA-384 init/update/final (the `a967c860/c940/c9a0/c8e0` context callbacks, which wrap CeML) by Python `hashlib`, the ECDSA P-384 check at `a968d880` by Python `cryptography` using the same raw `X||Y`, digest and `r||s` the caller passed, the QFPROM shadow/fuse words (`0xb01c8500`, `0xb01c8604 = 0x30`, `0xb01c8700 = 0x51`, `0xb01c8704 = 0`, chip register `0xa2ac8000 = 0xa00c0000`) as emulator input, and the allocator/log/mutex hooks as in the earlier emulator scripts. The internal CeML/secapi hardware crypto driver is not run to completion; the vendor decision logic above it is.

**What this settles.**

- The signature is genuinely verified: all three P-384/SHA-384 checks execute on stock 513, and `a98ccf20` returns the success magic `0x2ecb770` only when they and the fuse/metadata checks pass. With Auth_EN = 1, DLFS then opens the stock card.
- A rebuilt card keeps the certificate chain and signatures but changes the hash table (513-c's header+table SHA-384 becomes `2b3c74c7…`). The leaf key's check on header+table fails (`InvalidSignature`), `a98ccf20` returns `0xc`, and `DLFS_OPEN` rejects it. The old 104-byte signature cannot be re-used for changed data.
- Writing our own signature/certificate chain does not help while the fuse is fixed: a different root certificate changes the root hash at `a98016d0` and fails first (`0xb`); signing a new leaf with a new key fails the issuer-key check. Android root does not change QFPROM fuses or the modem's DLFS check. Only altering the fuse shadow/secure-boot state, or finding a bug in this verifier, would open a path; none was found here.
- The card signature scheme itself is not cryptographically old: P-384 ECDSA with SHA-384 (certificates valid 2023-06-13 to 2043-06-08). The MBN v7 container is the legacy part, not a weak hash/key.

**Not established.** The actual fuse words on the phone were not read this round; the shadow values above are the ones stock 513 needs and the metadata/chip values are read from the stock card. Whether the real verifier's `a968d880` gives the same verdict as the Python ECDSA check was not run through the internal hardware/crypto driver (only the caller's inputs and return contract were reproduced). The fuse bit 4 and the shadow contents on a real phone are inferred, as Auth_EN was in the tenth round; no phone access or write was done.

### Stock foreign cards: filename selection, BID file and the RFFE skip switch (2026-12-31, twelfth round)

The previous round closed "rebuilt card with an old signature" and left three stock signed cards with the exact `b7U + b3 + n78U` row as the only card-image route. This round asked what the modem actually requires in order to pick such a card and accept it: the filename selector, the inputs that feed it, and the hardware RFFE comparison. Everything below was run or read offline; no phone was touched and no card was changed.

**Stock cards pass the real authentication routine.** `auth_run.py` was run on the stock files in the 17.0.0.100 CN firmware: 512, 513, 540, 541 and 542 all return `0x2ecb770` (ACCEPTED), with the same 3,992-byte hash segment, v7 header and three P-384 checks as 513. So the signature gate is open for 540/541/542 without any modification; their remaining problem is hardware and selection, not signing.

**The selector is a pure lookup on three numbers, and it was run.** `c4a9dfdc` is the routine that turns `(hwid, fsid, bid)` into an MBN filename. `tools/emu/op12-emu/emu6/card_select_probe.py` calls it with only the logging and helper boundaries stubbed:

```
502 -> 502_0_0.mbn   503 -> 503_0_0.mbn   510 -> 510_0_0.mbn   511 -> 511_0_0.mbn
512 -> 512_0_0.mbn   513 -> 513_0_0.mbn   516 -> 516_0_0.mbn   517 -> 517_0_0.mbn
540 -> 540_0_0.mbn   541 -> 541_0_0.mbn   542 -> 542_0_0.mbn
600 -> 600_0_0.mbn   608 -> 608_0_0.mbn   820 -> 820_0_0.mbn
```

For a known hwid with `fsid = bid = 0` the static branch reads the name directly from the string table. If either of the other two numbers is nonzero or the hwid is not in the table, the fallback at `c4a9e314` checks `hwid <= 0xfff`, `fsid <= 0xff`, `bid <= 0xf` and formats `%lu_%lx_%lx.mbn`; that branch uses the same three arguments. The card content is not consulted to choose the name.

**Where those three arguments come from.** In `c4822c88` (the `rfc_autogen_factory` path), the call to `c4a9dfdc` receives the first two numbers from the 16-byte block at `0xc3ad4d57` (copied by `c4585e6c`), and the third from the word at `0xc3c8afb1+6`. Running `c4822c88` in the emulator with marker words at `0xc3ad4d57` confirmed the mapping: the dwords at `0xc3ad4d5b` and `0xc3ad4d5f` arrive as the first two arguments, and the config block word arrives as the third. Those two locations are therefore the **RFNV HWID and FSID**; they are the two numbers `rfcommon_core_rfcard_data_init` compares against the RFHW EEPROM HWID at `0xc3c8afb1+0x16`, and the card filename selector is downstream of them.

**BID has an EFS input.** `c4823dc8` is the BID initialisation path. It builds the 20-byte path name from data fragments at `0xc447c758` (`_cmw_bid`) and `0xc447c760` (`/rfc/rfc`), appends `.dat` at `c4823e64`, and calls the EFS helper `c4506420`. Running it with an EFS stub printed the exact request:

```
EFS_GET path='/rfc/rfc_cmw_bid.dat'
```

The file does not exist in the real OnePlus 12 EFS dump (`/rfc/` has only `rffe_scan`), so the stock phone takes the default BID 0. This is a real EFS-controlled input for the `bid` argument; the `hwid` and `fsid` inputs sit in the BSS block read through `c4585e6c`, and no writer to `0xc3ad4d5b`/`0xc3ad4d5f` was found in the loaded code by direct address search. Their source is still open; `rfc_common_nv.c` reads compressed RFC NV data, but the item ID and whether EFS can overwrite it were not traced this round.

**What the RFFE skip switch does (run).** `rffe_read_device_info` (`c4560d80`) has two paths. With the caller's config word `+0x24` bit 31 clear and `gp+0x29d5 == 0`, it calls the RFFE scan helpers `c45373f8`, `c4560a8c` and `c4560a98` (five calls in the probe). With **either** `memw(cfg+0x24) & 0x80000000` or `memb(gp+0x29d5) != 0`, it makes zero hardware calls and writes the card's AG fields directly (probe outputs `[0x1111, 0x22, 0x2222, 0xff]`). The QDB message at that branch is `rffe_read_device_info(): Skip check is enabled,returning back rfc ag data` (rf_rffe_common.cpp line 2353). The reader `c458c5e0` requests `/rfc/rffe_skip_check.dat` through the same EFS helper; the path from that file to `gp+0x29d5` was not run, so "the file sets this global" is an inference from the two halves, not a verified link.

**Hardware comparison of the 540/541/542 front end.** The 0x40-byte RFFE records in each legacy card were parsed and matched as 7-tuples `(type, bus, maker, product, revision, default_usid, assigned_usid)` against the phone's `rffe_scan.dat` (21 records):

| Card | Records | Phone devices absent from card | Card devices absent from phone |
|---|---:|---:|---:|
| 513, 512 | 21 | 0 | 0 |
| 540, 541, 542 | 21 | 12 | 12 |
| 516, 517 | 18 | 13 | 10 |
| 502–508 | 18–19 | 13–16 | 10–14 |

So the EU cards differ from the CN board on 12 of 21 RFFE entries, not only in a count. The B3/B7/n78 routes also use different signal-path numbers: e.g. 540's `b7U` row 151 uses RX paths 84/87 and TX 95, `b3` row 514 uses RX 68/71, and `n78U` row 19 uses RX 178–181 and TX 183, whereas 513's B7/B3/n78 routes use its own paths 60–72, 130–135. Thus loading 540 gives a table built around the aa579 path/device numbering; an EFS route table for a 540 card would have to be written against 540's path tables, and some of the front-end devices still differ physically. A stock 540 row is not directly usable on the CN board.

**What this changes.**

- The signature is not the only gate for a stock foreign card, but the card selector is a clean three-number function and has no signed-card dependency of its own. Its inputs are HWID, FSID and BID; BID is demonstrably EFS-fed (`/rfc/rfc_cmw_bid.dat`), while HWID and FSID are still of unknown origin/writability.
- `/rfc/rffe_skip_check.dat` has a real skip path in `rffe_read_device_info` which returns the card's AG data without touching the RFFE buses; the file is queried from EFS. Whether this is enough for the full `rfc_common` init (beyond this one device-info function), and how it interacts with `/rfc/ignore_eeprom.dat` (`c4823330`) and the EEPROM-vs-NV checks, was not run.
- The 540/541/542 cards do carry the exact B3+B7+n78 EN-DC rows and the signature passes, but their RFFE list and route path numbers differ substantially from the CN hardware, so the "renamed stock card" path still needs per-device hardware compatibility work. It is not yet a working card swap.

**Next checks.** (1) Trace the writer of `0xc3ad4d5b/0xc3ad4d5f`: run the `rfc_common_nv`/QCN loader with an EFS/NV capture to identify the NV item and whether EFS can replace it; also test the simpler rename experiment in the emulator (stock 540 bytes under the `513_0_0.mbn` name via the DLFS directory redirect) against `rfcard_data_init`/`rfcard_init` to see whether the card-internal HWID is compared. (2) Run `rfc_common_init` with card 540 and the skip-check file present to find any remaining RFFE/EEPROM rejection. (3) Only if those close, evaluate the `c458c5e0` parser's required file contents and the `/rfc/ignore_eeprom.dat` semantics.

### The legacy card's RFFE device map, and the 540 front end against the phone (2027-01-01, thirteenth round)

This round closes the two inputs the twelfth round left open — the origin of the RFNV HWID and the device map behind
the foreign card's paths — and corrects the hardware comparison made there. Everything below was read, decoded or
run offline; no phone was touched and no EFS item was written.

**The NV item is 0x7127 and the replacement is a 16-byte zlib stream.** The real EFS dump has
`/nv/item_files/rfnv/00028967__E1FF_F`, 16 bytes `789c6360606060646280030000320004`; zlib-decompressing gives
`00000000010200000000000000000000`. Dword +4 is `0x201` = 513, dword +8 is FSID 0. For HWID 540 the raw block is
`000000001c0200000000000000000000` and its zlib encoding is `78da636060609061628003000176001f` (16 bytes, round
trip checked). The vendor loader `rfc_cmw_nv_get_rfc_nv_data` (`c4d4234c`; source lines name `rf_card_config_nv`)
reads NV item `0x7127` (`28967`) and `0x71d9` (`29145`); in the emulator with the 540 payload returned for `0x7127`,
`0xc3ad4d57` becomes `000000001c0200000000000000000000` and the memscpy copies 16 bytes into it
(`tools/emu/op12-emu/emu6/nv28967_probe.py`). Combined with the selector and validation runs of the twelfth round
(`c4a9dfdc(540, 0, 0)` → `540_0_0.mbn`; `rfc_mbn_validation` `c4822fe8` accepts a 540 `cmn_properties` when the
expected HWID is 540 and rejects mismatches; the stock 540/541/542 signatures return `0x2ecb770`), the filename
selection, HWID/FSID/BID validation and signature gate are open for a stock 540/541/542 card without changing its
signature. The remaining questions are RF hardware and initialization.

**Correction: the RFFE record table is larger than 21 records.** The twelfth round compared "21 records" because
both tables were read as fixed-length lists. The getter `get_phy_device_cfg` (`0x1e254` on 513 → `0x1ea00`;
`0x28edc` on 540 → `0x299c8`) returns a 0x40-byte header followed by 64-byte records until a `0xffffffff` sentinel:

| Card | Entries incl. sentinel | Real RFFE devices | Placeholder slots (maker=product=0, w4=0x200) |
|---|---:|---:|---:|
| 513 | 22 | 21 | 0 |
| 540 | 31 | 23 (21 ordinary + 217:688, 217:68b) | 7 (indices 22–28) |
| 541, 542 | 33 | 25 (same base + two 3c6:83) | 7 |

The placeholders are valid index targets in the logical table but carry no maker or product and have `w4=0x200`
instead of `0x202`; they are not devices that appear in `rffe_scan.dat`. Likewise `get_logical_device_cfg`
(`0x1e260` → `0x1efc0` on 513; `0x28ee8` → `0x2a1c8` on 540) returns 20-byte entries
`(kind, device, port, index, extra)` until a kind-`0xff` sentinel: 79 entries on 513 and 111 on 540/541/542 (the
twelfth round stopped at the first kind `0xb`, which is a real entry kind). `index` is 1-based into the RFFE record
table; the PA entries (kind 3/2, devices `0x6f`/`0x6e`) hit exactly the type-`0x6f`/`0x6e` records.

**The signal-path chain format was decoded and validated against the phone scan.** `get_sig_path_table_cfg`
(513 `0x1e678` → `0x2d260`, 177 paths; 540 `0x292e0` → `0x44164`, 347 paths) returns a header (count, pointer to
entries) and 8-byte entries `(path, 0, 68-byte_struct_pointer)`. The 68-byte struct carries two pointers at +52 and
+64 and counts at +56/+60. The chain sits at `ptr2 + 0x58`: `count - 2` records of 44 bytes each, whose first four
words are `(kind, device, port, x)`. Looking `(kind, device, port)` up in the logical table gives the physical record.
With this reader, all 498 elements of the 177 paths of card 513 resolve to a record that matches one of the 21
devices of the phone's `rffe_scan.dat` exactly (type, bus, maker, product, revision, default/assigned USID), apart
from 47 kind-7/device-`0x30` transceiver elements which carry no record; there are no placeholders and no unmatched
elements. The phone scan and 513's 21 records are identical as sets. This is both a check of the decoder and of the
claim that `rffe_scan.dat` is the 513 front end.

**What the 540 B3+B7+n78 routes actually ask for.** In 540 the B3A+B7A+n78A routes that use resource rows 151 (B7
2RX with UL; RX 84/87, TX 95), 514 (B3 2RX; RX 68/71) and 19 (n78 4RX with UL; RX 178–181, TX 183) resolve as
follows (the chain of each path; a card record matches the phone if type, bus, maker, product and revision match):

| Path | Band / role | Chain records (maker:product@bus/rev) | Against the phone scan |
|---|---|---|---|
| 87 | B7 RX | 3c6:82@21/r0, 217:41d@22/r31, 217:82b@22/r12 | all present |
| 84 | B7 RX | 3c6:82@21/r0, 3c6:2b@23/r0 | product/bus present; card `assigned_usid` 3 vs scan 5 (default USID is 3 on both; the scan's 5 belongs to the active 513 card) |
| 68 | B3 RX | 3c6:82@20/r0, 3c6:8a@22/r0 (twice) | `3c6:8a` is absent from the phone |
| 71 | B3 RX | 217:41d@23/r31, 217:82b@23/r12 | phone has both only on bus 22 |
| 95 | B7 TX | 217:33e@21/r0, 217:33d@21/r0, 3c6:82@21/r0, placeholder i25, kind7 | PAs are rev 1 on the phone; placeholder has no device |
| 178/179/180/181 | n78 RX | 217:714@20/r220 (178), none (179), 217:827@23/r16 (180), none (181) | all present / empty chain (like stock 513 path 131) |
| 183 | n78 TX | 217:33e@20/r0, 217:33d@20/r0, 217:714@20/r220, kind7 | PAs are rev 1 on the phone; 714 present |

Every B3+B7+n78 route in 540 (22 routes in `lte_nr5g_3cc` across nine resource-row sets) uses at least one of the
mismatches above. One route set is much closer than the default B7-uplink rows: routes 264 and 267
(`b3U1` row 468, `b7` row 49, `n78U1` row 380) use B3 RX 277/66, B7 RX 239/86, n78 RX 178–181 and TX 74/183. All
eight RX paths match the phone exactly; the only mismatch is the PA stepping in TX 74 and TX 183
(217:33e/217:33d rev 0 on the card vs rev 1 on the phone), with no missing product and no placeholder. That route
corresponds by its band groups and uplink mix to the card's B3A+B7A+n78A row 422 (uplink on B3 and n78, no UL on
B7).

**No stock donor card has both the combination and the phone's front end.** Parsing the RFFE tables of all 34
cards in the CN firmware and matching them to the phone scan gives: 512 and 513 match 21/21 records exactly, 511
17/23, 510 16/26, and every other card 12 or fewer exact matches. The twelve cards carrying B3A+B7A+n78A rows
(502–508, 516, 517, 540–542) have 23–28 real records of which only 7–11 match the phone exactly (10–13 when bus
and USID are ignored); 541 and 542 share 540's base list plus two 3c6:83 records. So there is no
stock signed card whose RFFE list equals the CN board and whose combination table contains B3+B7+n78; 540 and its
siblings are built for the aa579 front end (3c6:8a, 3f3:2d, 3aa:a9, 338:e, duplicated bus-23 41d/82b, placeholder
slots), not for the aa545 board.

**`/rfc/rffe_skip_check.dat` is a simple byte list, run in the emulator.** `rfc_get_pysical_device_status_from_efs`
(`c458c5e0`) requests the EFS item from the string at `0xbfcb1e54` (`rfc/rffe_skip_check.dat`; the string itself
has no leading slash, while the twelfth round recorded the EFS path as `/rfc/rffe_skip_check.dat`), allocates the
file, reads it with `c452006c`, and then calls `rfdevice_efs_read_byte`
(`c454ed60`) for every byte offset. Each byte is a 1-based physical-device index; it is compared with the card's
device count (argument r2 of the function), rejected with the QDB message
«skip_efs_file_size %d exceeds RFC_PHYSICAL_DEVICE_SKIP_CHECK_EFS_SIZE_MAX» if the file is larger than 100 bytes,
and with «physical_dev_index=%d is greater than phy device count present in rfc %d» if the index exceeds the count.
Valid bytes are passed one at a time to `c45aa9e4` / `c45aaa30` (the status-list update). The emulator probe
(`tools/emu/op12-emu/emu6/rffe_skip_file_probe.py`) returned 0 for an absent file and no entries; for bytes
`01 02 03` with phy count 31 it appended 1, 2 and 3; byte 40 with count 31 was rejected with the vendor message and
not appended; 100 bytes were accepted and 101 bytes rejected by the size check. The caller is
`create_cmn_rf_devices` (`c4587760`), which calls it once during the device-creation sequence. What the resulting
list is used for (whether listed devices skip creation or only the AG/device-ID check) was not traced this round; the
QDB strings also contain a separate `rfc_intf::is_nv_based_skip_check_enabled` path (rfc_cmw.cpp lines 22287–22340)
that was not decoded.

**What this changes.**

- The non-signature route is now specific: EFS NV item `00028967` (zlib-compressed 16 bytes, HWID at +4) selects
  `540_0_0.mbn`; the stock 540/541/542 signature passes; the `cmn_properties` HWID/FSID/BID/version check passes.
- The foreign card does not match the CN RFFE board: 540 has 23 real devices of which 9 match the phone scan exactly
  (11 ignoring the two USID fields), 14 differ or are absent, plus 7 placeholder slots. All 22 B3+B7+n78 routes in
  the card have at least one mismatch: the B7-uplink route through rows 151/514/19 uses `3c6:8a` and the bus-23
  `41d`/`82b` copies which the phone lacks, and every TX path uses PA rev 0 while the phone reports rev 1 (several
  TX paths also name a placeholder). One B3-uplink route (rows 468/49/380) avoids every mismatch except the PA
  revision; its RX side is entirely CN-compatible.
- Because every donor card with B3+B7+n78 has the same class of front-end mismatch, this is a hardware-compatibility
  problem, not a signature or filename problem. Any next step has to test whether the card can be brought up with
  `/rfc/rffe_skip_check.dat`, what the skip list actually skips, and whether a PA revision-0 driver/config can drive
  the phone's revision-1 part — the route 468/49/380 gives the smallest test case (only the two PA PNs differ).
- The EFS route table can only select routes inside a loaded card; it cannot change the card's combination table or
  its RFFE list. For a 540 card its filename/header would have to use hwid 540 (`radio_resources_selection_table_hw0540_fs0000`
  if the name is built from the active hwid), and `efs_rw.py`'s allowlist does not currently include that legacy
  name or `/rfc/rffe_skip_check.dat` (it only allows `/rfc/NNNN_0_(res|cmn).dat` and the blacklist/NV items), so a
  phone-side test would need an allowlist change first.

**Next checks.** (1) Trace how `create_cmn_rf_devices` consumes the `rfc_get_pysical_device_status_from_efs` list:
does a skipped physical index avoid device creation, or only the AG/manufacturer/product/revision check in
`rffe_read_device_info` / `rf_device_factory`? Does a skipped device still get a driver object from card data?
(2) Decode `is_nv_based_skip_check_enabled` and its per-logical-device NV input. (3) Run the vendor
`validate_devices_on_sigpath` / `rf_device_factory_create_phys_device` on the card 540 route 468/49/380 with the
phone scan and a skip list, to see whether rev 0 vs 1 is the only remaining rejection and whether TX 74/183 can be
instantiated. (4) Only if that works, evaluate writing the NV 28967 payload plus skip/route items and booting the
modem; none of this has been tried on a phone.

### Where the `/rfc/rffe_skip_check.dat` list actually lands: per-device status, consumed by self-calibration (2027-01-01, follow-up)

The thirteenth round left open what the byte list does after `rfc_get_pysical_device_status_from_efs` returns it.
Following the caller `create_cmn_rf_devices` (`c4587760`) shows that the list does **not** feed `gp+0x29d5`.

`create_cmn_rf_devices` builds a 12-byte status record per physical device at `[rfc_common + 0x37c]`
(`memw(r16+0x37c)`, count at `memw(r16+0xbc)`): initially `+4 = 0`, `+8 = 0xff` (`c4587714`, `c4587720`), +0 holds
the created device object pointer. After device creation it calls `rfc_get_pysical_device_status_from_efs`
(`c458c5e0`) with the output list in two words at stack `+0x40` (start) and `+0x44` (end), then walks the list
(`c4587c98`..`c4587cb8`): for each byte matching the current physical device index (`memb(r29+0xa7)`) it writes
`memb(status_record + 8) = 1`. Device creation itself sets the status byte to 0 on success (`c4587b38` region) and
some paths set 2. So status 1 is the "listed in the EFS file" state.

The only decision use found for that status byte outside `create_cmn_rf_devices` is
`rfc_intf::do_internal_device_calibration_top` (`c4d459b0` region; the log strings resolve to QDB addresses
`0xf9ea244e` «rfc_intf::do_internal_device_calibration_top Phyiscal device NOT available for Self calibration» and
`0xf9ea2af8` «Tuner phyiscal device NOT available for Tuner Self cal»):
- its first loop (`c4d45a90`..`c4d45ae4`) walks all physical devices, reads `status_record+8`, and when it is
  non-zero logs the "NOT available for Self calibration" message and skips the self-calibration of that device
  (when the status is zero it requires the device object at `status_record+0` and runs calibration);
- its later loop (`c4d45d6c`..) checks a logical-device entry's physical index, reads the same status byte and skips
  the tuner/transceiver self-calibration path when non-zero.

Thus the EFS file suppresses per-device **self-calibration**; it does not by itself change `rffe_read_device_info`'s
skip branch (`gp+0x29d5`) and no direct store to `gp+0x29d5` was found in the loaded code. The earlier suggestion that
the file sets that global is withdrawn. The status array is also copied into a diagnostic structure (`c4596d80`
region), which does not gate anything. The creation/validation of RFFE devices (`rf_device_factory`,
`validate_devices_on_sigpath`) happens before this status is used and was not shown to consult it; that is the next
gate to run for the stock 540 card.

**Device creation gate located, not yet run.** `rf_device_factory`'s per-physical-device construction path is the
call `c630f560` → `c6314aa8` (log strings at QDB addresses `0xc6314b07`/`0xc6314c12` .. «rf_device_factory ERROR with
RFFE Physical device ID %d instance %d M_ID %d P_ID %d P_REV %d. Cannot use RFC»). That routine works on the
factory/device-object context (`r16+0x33a90` / `r16+0x33a9c`, the scan/RFFE tables at `r17+0x7b8`, and the card
physical config at `r19+0x1f8`) and does not read the `[rfc_common+0x37c]` self-calibration status byte traced
above. Running it in the emulator requires a populated `rfc_common`/factory context and was not done; this is the
remaining gate to test with a 540 physical record (especially `217:33e/33d` rev 0 against the phone's rev 1) and a
skipped/absent `3c6:8a`.

**Trying `c631568c` alone (run, blocked on context).** Calling `rf_device_factory`'s device routine `c631568c` with
gutted arguments in the emulator enters `c5e19a24` (jump to the external/OS helper chain and then an unmapped
`0xec490008`), and with `c5e19a24` stubbed to return 0 it takes the no-context branch at `c63156d0` to `c6315e40`.
Its argument 0 selects an entry in the global registry at `0xc36f9850` (zero in a cold emulator) and it calls
`c5c04774` on that entry; the routine therefore needs a populated `rfc_common`/factory context before it can be
asked whether a 540 physical record is accepted. No result for the 540 records was obtained from this attempt.

**`c631568c` is the device-object factory, not a record comparison (read).** Its body (`c631568c`–`c6315e40`) builds
and registers a physical device object: it reads the 6-entry band list at `r16+0x146b0`, selects by the caller's
tech/band bytes, calls `c5c04774`/`c62f0ba4` on the global factory registry at `0xc36f9850`, and later calls
`c6319648`, `c63192d4`, `c63197f4` and `c6317900` to allocate/insert the device object. The `M_ID`/`P_ID`/`P_REV`
check is buried inside that object construction path; there is no small standalone comparator to call with a 540
record. A cold emulator has an empty `0xc36f9850` registry and no `rfc_common` object, so populating enough context
to run `c631568c` means reconstructing the relevant part of `rfc_common_init`/`create_cmn_rf_devices` first.

### The RFFE physical-device validator located: `c458554c`, its RFFE branch `c455fe20`, and the cold-context blocker (2027-01-01, continued)

The QDB message «RFC rf_device_factory ERROR with RFFE Physical device ID %d instance %d M_ID %d P_ID %d P_REV %d. Cannot use RFC …»
is emitted from the function at `c458554c` (the message pointers `0xf9e84b07`/`0xf9e84c12` are selected at `c4585614`/`c4585620`).
It takes a pointer to one 64-byte card physical-device record in `r0` and a flag in `r1`; the printed M_ID/P_ID/P_REV are the record's
maker/product/rev words at `+0x1c`/`+0x20`/`+0x24` (same layout as the records parsed by `tools/legacy_rffe_paths.py`). It returns
non-zero when the record passes. The callers found in the loaded code are:

- `c4586ca8` — `rfc_get_efs_rfdevice_settings_path` (rfc_cmw.cpp, lines ~20945–21150). It calls `rffe_read_device_info` (`c4560d7c`)
  for each card record (`c4586e70`), then builds EFS setting paths; it calls `c458554c` at `c4586f08`/`c4586f44`.
- `c456f398` — inside `rfcommon_atuner_manager.cpp` (calls `c458554c` at `c456f4f4`).
- `c458c894` — the rfc_cmw.c helper whose message is «RFC ERROR with phy dev table. Phy dev idx %d id %d num valid devices found %d»
  (rfc_cmw.cpp:5754); calls `c458554c` at `c458c928`.

Dispatch inside `c458554c`: it switches on the record's type word `memw(r16+0)`. The PA types `0x6e`/`0x6f` (and the other RFFE types
in the `0x33..0xa1` switch ranges) reach `c455fe20` at `c45855f4`. `c455fe20` first checks `memb(record+0x10)` (the low byte of the
`w4` field, 2 for normal `0x202` records); for `== 2` it calls `c45600c8`. That builds a 12-byte descriptor on the stack from the
record's bus (`+0x14`), product/assign fields (`+0x1c..+0x30`) and calls `c455fe0c` → `c44cbf38` with `(descriptor, bus)`, unless
the global byte `gp+0x297d` is non-zero (`c4560118`→`c456015c`; with `gp+0x297d != 0` the lookup is skipped and the function returns
success without checking). No writer to `gp+0x297d` was found among the loaded high/low code; the byte is read at many places
(`c455fe7c`, `c455fef0`, `c455ff70`, `c455fff0`, `c4560118`, `c45605cc`, `c4560640`, `c45606b8`, `c4560720`, `c4560a38`, `c4560c5c`,
`c45629b0`, `c4562ad0`, `c44cbf90`).

**Run result (blocked by uninitialized global state, not by a decision).** Calling `c458554c` directly in the emulator with a 540
record (`type=0x6f`, bus 0x20, maker 0x217, product 0x33e, rev 0) reaches `c455fe20` and `c45600c8`; `c455fe0c` calls `c44cbf38`,
which reads `memw(0xc3f8c0f0 + (r1>>5)*4)` (and `c3f8c0d8`) — a table in the BSS/unloaded gap of the emulator segments, so it
reads 0. The bounds test fails, `c4490360` (logging) runs into the common-code log path and ends at `trap0(#7)` (`a97fbecc`), which
the emulator reports as PC 8 (`left the image at ec490008`). The same run with `gp+0x297d = 1` would skip the lookup, but that is
not a validation result.

So `rfc_common_init` / `create_cmn_rf_devices` (now located: `create_cmn_rf_devices` is `c45873bc`, called from `c4d43a0c`; the
earlier note that it was `c4587760` was the interior call to `c458c5e0`) must run first to populate the RFFE bus tables at
`0xc3f8c0d8`/`0xc3f8c0f0` and the RF device state; a cold fake context cannot get a meaningful accept/reject verdict from `c458554c`.
Also `rfc_get_efs_rfdevice_settings_path` (`c4586ca8`) consumes `rffe_read_device_info` output — the card's AG fields when the skip
switch is on, or scanned values when it is off — so the skip switch changes the M_ID/P_ID/P_REV values seen by the callers but is
not itself the validator; that distinction remains to be tested once the device tables exist.

### Running `c458554c` on every 513/540 record: what it checks, what the emulator can and cannot show (2027-01-01, continued)

A reusable probe is in `tools/emu/op12-emu/emu6/rffe_record_probe.py`. It calls `c458554c` (the
per-record check that prints the RFFE M_ID/P_ID/P_REV error) with each non-sentinel 64-byte record of
the stock 513 and 540 cards. For the PA types 0x6e/0x6f (and the other types in its switch range)
`c458554c` calls `c455fe20`; for a normal record (`w4` low byte 2) `c455fe20` tail-calls the USID
program routine `c45600c8`, which builds a 0x24-byte descriptor from the record and calls
`c455fe0c` → `c44cbf38(descriptor, bus)` unless `gp+0x297d != 0`.

Run results (same boundary stubs as `auth_run.py`; no phone touched):

| mode | 513 records | 540 records |
|---|---|---|
| `skip` (`gp+0x297d=1`) | 21/21 return 1 | 23/23 real records return 1; the 7 placeholder records (type 0x5e, w4=0x200, low byte 0) go to another branch and hit the trap0(#7) log path |
| `bus2` (`gp+0x297d=0`, synthetic word `0xc3f8c0f4=2`) | 10 records return 0, 11 hit other unloaded-table branches | 6 records return 0, 24 hit other branches |
| `fakewrite` (`bus2` plus `c4537314` returning 0) | 10 records return 1, 11 other branches | 11 records return 1, 19 other branches |

What the `bus2` failure is: `c44cbf38` reads `memw(0xc3f8c0f0 + (bus>>5)*4)` and requires it to be
greater than `bus & 0x1f`; the table is in the emulator's unloaded BSS gap. With `0xc3f8c0f4 = 2` it
passes the bounds test and enters `c4537314` (the RFFE write path: `c44b57fc` → `c44b5910` →
`c44c61a8` → `c449a7a4` → `c44c6204` → `c44c6330`), which returns error 2 because there is no
RFFE device model; `c45600c8` logs `Fail to write to hw: Error %d` (`rf_rffe_common.cpp:1714`) and
`USID Program: rffe_bus = ... default usid=... assigned_usid=... prd_id=... mfg_id=... prd_rev=...`
(line 1232), returns 0, and `c458554c` logs the `rf_device_factory.cpp` M_ID/P_ID/P_REV message.

With `gp+0x297d=1` the descriptor call is skipped and **every real RFFE record of both cards returns
1**; the record's maker/product/rev are not compared against a supported list in this path. So the
M_ID/P_ID/P_REV line is diagnostic of the record whose programming step failed, not the result of
an explicit card-vs-phone comparison inside `c458554c`. What is still missing to decide the 540 case
is the real RFFE bus/USID response model (or a later read-back check); the emulator has neither.

As a static input to that model, matching the 540 real records to the phone's 513 scan by
`(type, bus, assigned_usid)` gives 15/23 slots present, 8 absent and 6 present with a different
maker/product/rev:

- absent slots: `3c6:8a@b22/usid5`, `3f3:2d@b20/usid15`, `217:41d@b23/usid12`,
  `217:82b@b23/usid8`, `3aa:a9@b23/usid9`, `338:e@b20/usid8`, `217:688@b24/usid14`,
  `217:68b@b24/usid13`;
- same slot, different part: the four PA records `217:33e/33d@b20,b21` (rev 0 vs 1),
  `217:81f@b22/usid7` (rev 0x220 vs 0x210), and `3c6:2b@b23/usid3` (phone slot holds `217:827` rev 0x10).

That list is a prediction of where USID programming/read-back would fail on hardware; it has not
been run on the phone.

### Inside the RFFE USID-program transaction: the descriptor and the missing controller queue (2027-01-01, continued)

Tracing the `c458554c` → `c455fe20` → `c45600c8` path one layer further (same `rffe_record_probe.py`
record `217:33e@bus0x20`, 540 rev 0):

- `c45600c8` builds a 0x24-byte descriptor at stack `+0x14` and calls `c455fe0c` → `c44cbf38`.
  For `217:33e` the descriptor bytes `+0x18..+0x1b` are `3e 17 26 03` = 32-bit `0x0326173e`:
  product low byte `0x3e`, maker low byte `0x17`, `(maker>>4 & 0xf0) | assigned_usid` = `0x20 | 6`,
  product high byte `0x03`. The revision (`+0x24`) is **not** included in this descriptor.
  The descriptor also carries `bus` (`+0x14` low byte = `0x20`), `default_usid` (`+0x28` low byte, `0x06`),
  the register word `0x1d` and opcode bytes `04 01`.
- `c44cbf38` checks the bus table `memw(0xc3f8c0f0 + (bus>>5)*4) > (bus & 0x1f)`, then jumps to
  `c4537314` → `c44b57fc`, a queued RFFE transaction submitter. `c44b57fc` takes a 0x680-byte slot
  (global region around `0xc085e5b8`; template copy at `c085e5ac`), fills it in `c44c61a8`, and
  checks `memw(0xc3f8c0d8 + (bus>>5)*4) != 0` (a per-bus context pointer array); with that pointer
  null it returns 2 early.
- Supplying a synthetic `c3f8c0f4 = 2` and a zeroed 0x4000-byte buffer as `c3f8c0dc` gets past that
  check: `c44c61a8` → `c44c6350` → `c44c63f8` → `c44c63ac` → `c44c0a00` with
  `r0 = 0x20 (bus), r1 = 0x06 (USID), r2 = 0x1d (register), r3 = 0x0326173e (the descriptor word)`.
  So the transaction being submitted is an RFFE write to register 0x1D for bus 0x20 / USID 6 with
  the maker/product/assigned-USID word. After that the call enters the common-code OS services
  (`c44b5498` → `a98176bc` malloc of 0x20 → `a9293560` → …) and dies at `trap0(#7)` (`a97fc4e8`),
  because the controller/OS side is not in the emulator.

Both `0xc3f8c0d8` and `0xc3f8c0f0` are part of the RFFE driver state that only the real boot
initializes; no writer to them was found in the loaded image as a simple constant store (they are
filled through computed pointers in the RFFE init code around `c493xxxx`, e.g. `c4935c48` stores
into `c3f8c0f0 + r17*4`). Running the USID program therefore cannot be completed in the cold
emulator without the controller driver/OS model, which is outside the existing probes.

What this settles (read from the code, not a hardware verdict): the value submitted by the USID
program encodes bus, default/assigned USID, maker and product, but not the revision. The phone-side
mismatch that can block this command is therefore the missing RFFE parts on the CN front end (7 of
540's 23 real records name parts the phone's 513 scan does not contain) and bus/USID slot conflicts;
the PA rev-0-vs-rev-1 difference does not enter this particular descriptor. This does not rule out
another check later in `rf_device_factory` that does use the revision; it remains untested on hardware.

### Putting a phone-scan model behind the RFFE transaction and running all records (2027-01-01, model run)

`rffe_record_probe.py` now has a `model` mode. It supplies:
- `0xc3f8c0f4 = 0x20` (the bus-group table entry `c44cbf38` checks), and
- a replacement for `c44b57fc` (the RFFE transaction submitter) that decodes the 0x24-byte
  descriptor and returns success (0) when the phone's `rffe_scan.dat` (513 card, 21 devices) has a
  device with the same `(bus, maker, product)`, otherwise error 2. Revision and USID are ignored,
  matching what the descriptor actually carries. This is a model of the controller, not vendor
  hardware execution: the real `c44b57fc` path reaches the controller vtable method (`+0x138`,
  called at `c44c6468` with `r0 = object, r1 = 0x218e001d, r2 = 2, r4 = 5, r5 = 0x1d`) and then
  the RTOS queue/wait (`c44b5a50`, `c44b5c3c`, `c44b5c44`) which traps in the cold emulator.

Model run (`MODES=model python3 tools/emu/op12-emu/emu6/rffe_record_probe.py`):

| card | records | result |
|---|---:|---|
| 513 | 21 real | 21 return 1 (accepted) |
| 540 | 23 real + 7 placeholders | 16 real return 1, 7 real return 0, 7 placeholders hit an unloaded branch (trap0 #7) |

The seven 540 records the model rejects are exactly the parts absent from the phone scan:
record 11 `3c6:8a@bus0x22`, 14 `3f3:2d@bus0x20`, 17 `217:41d@bus0x23`,
18 `217:82b@bus0x23`, 20 `3aa:a9@bus0x23`, 21 `338:e@bus0x20`, 30 `217:68b@bus0x24`
(descriptor `(bus, maker, product)` = `(34,0x3c6,0x8a)`, `(32,0x3f3,0x2d)`, `(35,0x217,0x41d)`,
`(35,0x217,0x82b)`, `(35,0x3aa,0xa9)`, `(32,0x338,0xe)`, `(36,0x217,0x68b)`). The 16 records
that pass include the four PA records with revision 0 vs the phone's revision 1, `217:81f`
(rev 0x220 vs 0x210) and `3c6:2b@bus23`, because the descriptor has no revision and the model keys
only on bus/maker/product. The seven placeholder slots (`w4 = 0x200`, low byte 0 → a different
branch of `c455fe20`) were not modeled and still end in the trap0(#7) block.

So under the phone-scan model the 540 card is **rejected at `c458554c` on its first RFFE record
whose part is not on the CN board**, while 513 passes all 21. This is the concrete predicted
accept/reject result from the emulator model; the real phone would add the controller's own
response and any later factory checks. The revision mismatch is not what fails here; the seven
absent parts are.

### Which records the init path touches, the EEPROM gate, and `/rfc/ignore_eeprom.dat` (2027-01-01, fourteenth round)

This round answers the two questions left by the thirteenth/follow-up: whether the RFFE checks run on every physical record or only on records reached from a logical device or signal path, and whether any unsigned EFS/skip/NV input avoids the checks. Everything below was run or read offline; no phone was touched. Three probes were added under `tools/emu/op12-emu/emu6/`: `create_cmn_probe.py`, `rfdev_settings_probe.py`, `eeprom_ignore_probe.py`.

**1. `create_cmn_rf_devices` runs the per-record check on all real records before any logical device or route (run).** `create_cmn_probe.py` calls `c45873bc` with synthetic card tables copied from the stock files, the same phone-scan model for `c458554c` as `rffe_record_probe.py`, and records calls at `c458c898`, `c458554c` and `c45859f8`. The context's device count is set to the number of physical table entries; logging, allocation, `c458c5e0` (empty skip list) and `c45859f8` are stubbed. The physical function's logical-device loop is stopped at its first `c4519278` call.

`c45873bc` calls `c458c898` four times with `(ctx, phy_table, 1,1)`, `(0,1)`, `(1,0)`, `(0,0)`. Only the two calls whose second argument is `1` iterate the normal `w4` low-byte-2 records; the `0` calls skip all of them (`p1 = (arg2 == 0)` skips byte-2 records and processes only byte-1 records, of which these cards have none). Results:

| Card | `c458c898` batches (args r2,r3 → `c458554c` calls) | `c458554c` total | Distinct records | `c45859f8` calls | Placeholder indices |
|---|---|---:|---:|---:|---|
| 513 | `(1,1)`→21, `(0,1)`→0, `(1,0)`→21, `(0,0)`→0 | 42 | 21 | 21 | none |
| 540 | `(1,1)`→23, `(0,1)`→0, `(1,0)`→23, `(0,0)`→0 | 46 | 23 | 30 | 22–28 |

- In both `r2=1` passes, all 23 real 540 records are passed to `c458554c`, including the seven parts absent from the phone (records 11, 14, 17, 18, 20, 21, 30). With the phone-scan model rejecting those seven, the two passes still return to `c45873bc` and it reaches the logical-device loop; the 46 calls and 30 physical calls are unchanged.
- The physical-device creation loop calls `c45859f8` (`rf_device_factory_create_phys_device`) for **every record index 1–30** of 540, including all seven placeholder slots 22–28. The earlier “placeholders go to another branch / not modeled” description applied to `c455fe20` and to the USID passes; in `create_cmn_rf_devices` they are passed to `c45859f8` like any other record. This probe stubs `c45859f8` to return 0, so the object constructors' own verdicts were not run; what is shown is that all 30 are submitted, with no filter by logical references, active signal path, or route table.
- `c458554c`'s return is not propagated by `c458c898`: a direct call with every `c458554c` call forced to 0 still returned 1, and `c458c898` returns 0 only on the record-type-range error path (`c458c984`). `c45873bc` checks the return of `c458c898` at `c458744c`/`c4587598`/etc., so the model's seven per-record failures do not make this stage return 0. They are logged inside `c458554c` (`rf_device_factory.cpp` RFFE error message) and skipped. Whether anything later fails because of them is open (section 5).

**2. `rfc_get_efs_rfdevice_settings_path` reads every real record but checks only USID-reassigned ones (run).** `rfdev_settings_probe.py` calls `c4586ca8` with the same card tables; `c4560d7c` (`rffe_read_device_info`) is modeled to fill outputs from the record and optionally fail the absent set, `c458554c` is recorded, `c454ea9c` returns “no EFS settings” and the EFS/skip probes are stubbed. Results for 540:

- `rffe_read_device_info` is called for records **1–21, 29, 30** — every record with `w3 == 1`; the header (index 0) and the seven placeholders (`w3 == 2`) are skipped by this function's own `w3` check.
- `c458554c` is called only for **record 9** (`3c6:69` bus 0x23, default 3, assigned 4; present in the phone scan with those USIDs) and **record 29** (`217:688` bus 0x24, default 13, assigned 14; the phone scan has two `217:688` bus 0x24 entries with USID 13 and 12, so this slot is present but the card's assigned USID 14 differs). For 513 the same calls are records 7 and 13 (`3c6:69`/`3c6:2b`, both present).
- The function returns **1** in all four runs: with and without failures of `rffe_read_device_info` on the seven absent 540 records, and with `c458554c` forced to 0 for records 9 and 29. A read failure only logs “Failed to read device info …” and moves to the next record (`c4586e7c`→`c458722c`).
- In `c4560d7c`, a record whose word at +0x24 (revision) has bit 31 set takes the card-AG branch without hardware calls. On 540 that is records 29 and 30 (both `rev = 0x80000000`); the other 21 take the five-helper RFFE read path. `gp+0x29d5 == 1` makes all records take the card-AG branch (confirmed in `card_select_probe.py` and here); no writer to `gp+0x29d5` was found (section 4).

**3. A second gate for the NV-28967 route: EEPROM HWID vs NV HWID, and `/rfc/ignore_eeprom.dat` (run/read).** The thirteenth round showed NV item 28967 selects `540_0_0.mbn` and that the card signature and `cmn_properties` check pass. A further gate sits before the card init: `rfcard_data_init` calls `check_eeprom_matches_nv_hwid` (`c4823240` at `c48244f0`); on 0 it logs «Mismatch in HW's EEPROM HWID %d vs RFC NV HWID %d … Failing rfc init.» and returns failure. `c4823240` compares the EEPROM block's magic at `0xc3c8afb1` with `0x5246432a` and its HWID at `0xc3c8afc7` with the RW block at `0xc3ad4d5b` (the NV 28967 target).

`c4823330` (called by `rfc_common_read_eeprom` at `c4824634`) resets the block, queries the EFS path at `0xbfcd08a4` — `/rfc/ignore_eeprom.dat` — through `c4506420`, and:
- if the helper returns `-1`, calls `c48231e4` (the EEPROM reader path; stubbed in the probe to write a valid magic and HWID);
- if it returns anything else, sets the block's byte +1 and returns 1 **without calling the reader**, leaving the magic/HWID bytes at `0xff` (the `memset` filled 0x14f bytes with `0xff`).

Then `c4823240` sees the magic mismatch and logs «RFC eeprom magic number mismatch.Skip eeprom hwid check. Returning TRUE». `eeprom_ignore_probe.py` runs both functions for the cases:

| `/rfc/ignore_eeprom.dat` | NV HWID | EEPROM HWID | `c4823330` ret | block magic | `c4823240` ret |
|---|---:|---:|---:|---|---:|
| present (EFS helper returns 0) | 540 | 513 | 1 | `0xffffffff` | **1** (skip) |
| present | 540 | 540 | 1 | `0xffffffff` | **1** (skip) |
| absent (helper returns -1) | 540 | 513 | 1 | `0x5246432a` | **0** (fail) |
| absent | 540 | 540 | 1 | `0x5246432a` | **1** |
| absent | 513 | 513 | 1 | `0x5246432a` | **1** |
| absent, magic 0 | 540 | 513 | 1 | `0x00000000` | **1** (skip) |

So the existence check of `/rfc/ignore_eeprom.dat` is an unsigned EFS switch that bypasses the EEPROM-HWID comparison in this code (the file body is not read in this path; only the helper's return is tested). It closes the EEPROM gate the thirteenth round did not list, but it does not affect any RFFE record check. The actual EFS helper's not-found return and the phone's real EEPROM HWID were not measured here; the probe supplies both.

**4. The skip mechanisms that exist and what they do not cover.**
- **`/rfc/rffe_skip_check.dat`** remains the self-calibration status list (previous follow-up). In `create_cmn_rf_devices` it is read by `c458c5e0` at `c4587760`, after the `c458c898` passes at `c4587438`–`c458766c` and after the status array is allocated at `c45876d4`; its bytes are applied to status records after the physical creation loop. It cannot change the `c458c898`/`c458554c` calls or the `c45859f8` calls.
- **`gp+0x297d`** is read by `c45600c8` (`c4560118`) and other USID helpers; when nonzero it skips the bus-write path and returns success without a descriptor (`c45600c8` still takes the PA-type branch). **`gp+0x29d5`** is read by `c4560d7c` and other scan helpers to return card AG data without hardware reads. Searching the full `op12-high.s` and `op12-low.s` listings finds only reads of both bytes (`gp+#0x297d`, `gp+#0x29d5`); no store to either was found in loaded code.
- **`is_nv_based_skip_check_enabled`** (located at `c459702c`–`c45971cc`; caller addresses `c458aa10` in `create_ant_switch_path_rfc` and `c45957e8` in `create_sig_path_based_ant_tuner_mgr`): it takes `(ctx, logical_dev_type, logical_dev_instance)`, scans the logical table for matching kind and instance, indexes the physical status array at `[ctx+0x37c]` by the entry's +0xc byte, reads the byte at `(status+4 pointer)+0x27` and tests bit 6. When set it logs «NV based skip check is enabled for this device» and returns 1 so the tuner/ASM manager creation can use a dummy when the device object is NULL. It is not consulted by `c458554c`, `c458c898`, or `c45859f8`, and its input flag was not traced to an NV item. It does not bypass the RFFE per-record check.
- **`/rfc/rffe_skip_check.dat`'s hardware effect**: no new writer of `gp+0x29d5` was found; the earlier withdrawal of the claim that this file sets `gp+0x29d5` stands.

**5. What this settles for the 540-on-CN question.**
- The seven absent 540 parts are not reached “only if a route uses them”. `c458c898` walks all 23 real records in its two `r2=1` passes inside `create_cmn_rf_devices`, and `c4586ca8` reads all 23 before that. The `c45859f8` creation loop walks all 30 records including the seven placeholders. None of these loops reads the logical table, signal-path table, active route, or the EFS radio-resource selection table; an EFS `radio_resources_selection_table_hw0540_fs0000` route (such as rows 468/49/380) cannot prevent the init-time calls to records 11/14/17/18/20/21/30.
- However, the model's “7 rejected” is `c458554c` returning 0, and in the emulator that return is not propagated by `c458c898`: `create_cmn_rf_devices` still reaches the logical-device loop with the phone-scan model rejecting all seven. What remains untested is whether `create_cmn_rf_devices` or later init eventually returns failure when real `c45859f8` constructors/self-cal paths and logical devices are run; `create_cmn_probe.py` stops before the logical loop and stubs `c45859f8`. The real RFFE controller's response to a USID write to an absent device is also not known (the controller/RTOS path is outside the cold emulator). So the minimal blocker at the record-check level is “those seven RFFE devices are absent on the CN board and every init pass asks for them”; whether their failed replies abort init or only those records are unavailable is the next gate.
- No other stock signed card replaces 540 more cleanly. Re-parsing all 34 cards via their `get_phy_device_cfg` symbol: 540 has 23 real records, 7 placeholders and 7 records absent from the phone (bus/maker/product), the fewest among the cards with B3A+B7A+n78A. 541/542 have 25 real, 7 placeholders, 9 absent; 516/517 have 24 real, 4 placeholders, 11 absent; 502–504 have 28 real, 4 placeholders, 15 absent; 505–508 have 24–25 real, 4 placeholders, 11–12 absent. 511/512/513 match the phone better (511: 2 absent; 512/513: 0) but carry no B3A+B7A+n78A row in any of the nine firmware versions (thirteenth round). The route/resource-table idea cannot change this either, because the record loops ignore routes and all these cards' record lists differ from the CN board.
- `/rfc/ignore_eeprom.dat` is therefore a newly confirmed prerequisite for the NV-28967 route (unless the phone's EEPROM HWID is already 540; not read), but it is orthogonal to the RFFE device checks. `efs_rw.py` does not currently allowlist this path.

**6. Missing experiments/data to decide the 540 path.**
1. Complete `create_cmn_rf_devices` through the logical-device loop and the post-loops with real `c45859f8` constructors for the 30 records and with `c458554c` returning 0 for the seven absent records; record its return and the status bytes. (Current probe stops at the first logical-loop helper.)
2. Model the RFFE controller's reply to `c45600c8`'s writes for an absent `(bus, maker, product)` or find/read a later readback; the cold emulator lacks the controller queue.
3. Check the PA revision 0 vs 1 path after the descriptor (QET/bus check `c4560214` runs for types 0x6e/0x6f with `r22 &= result`) and the callers of `c458554c` that use its return (`c456f398` in atuner manager, `c4586ca8` for records 9/29) to see if any later check makes rev difference or a failed USID programming fatal.
4. Build and parse a `radio_resources_selection_table_hw0540_fs0000` for route 468/49/380 (or 264/267) and confirm the vendor parser/search accepts it with card 540; this only helps runtime route selection, not the init record loops above.
5. Verify on real EFS/phone (later, with authorization) that `/rfc/ignore_eeprom.dat` is the path queried by `c4506420` and that its presence leaves the EEPROM block magic at `0xff` / makes `c4823240` return 1; the probe supplies the EFS return and EEPROM reader.

### Addendum to the fourteenth round: building the hw0540 route table for rows 468/49/380, and the PA revision check (2027-01-01, continued)

`hw0540_route_probe.py` converts card 540's two B3-uplink+B7+n78 card routes — route 264 `[(64,468),(72,49),(636,380)]` and route 267 `[(64,468),(157,49),(636,380)]` — into the version-2 EFS radio-resource table for `hwid=540` (205 bytes each; band groups B3 2RX/UL 20 MHz + B7 2RX/DL only + n78 4RX/UL 100 MHz, with the 20/20/100 MHz and 20/40/100 MHz bandwidths of the two routes). With the active-card hwid stub set to 540, the vendor parser `c481629c` accepts both tables and the vendor search `c4816b0c` matches the declared three-band-group query in 1,621 instructions (return 1). The same search with a B7-PCell query for B7+B3+n78 returns 0 in 118 instructions, because the converted card descriptors mark B3 and n78 with the PCell bit and B7 without (the table copies the card descriptors). With the hwid stub left at 513 the parser rejects the same file with «Get rf hwid = %d, hwid = %d in EFS Dat», as expected.

This only validates the EFS table contents and the vendor search; it does not change the init-time record loops in sections 1–2, which still call `c458554c` and `c45859f8` for every real/placeholder record of 540 regardless of the EFS route table.

**PA revision in the two checks (read).** `c45600c8` reads record word +0x24 (revision) only to pass it to its QSPR log call (`c45601c8`, stack argument); the descriptor it writes contains maker/product/bus/USID (no revision). For PA types 0x6e/0x6f it also calls `c4560214` (QET bus check), whose record reads are +0x14 (bus) and +0x30 (assigned USID); it does not read +0x24. So the rev0-on-card vs rev1-on-phone difference does not enter either check; any later failure from that difference must be outside these factory routines.
