# Reconstructing LTE 5.31 resources from CMN and RES field 4

On 2026-12-30 the offline experiment added six replayable LTE A+A records to the ranked OnePlus 13 build.
All six require a 5.31 entry absent from both stock 0542 and the preceding merge. This result concerns the
configuration tables. We have no measurement of RF allocation, calibration, network scheduling or stability
for these six records. The generator, Android app and phone configuration are unchanged.

## Reproduction

Use the reference firmware directories in [the LTE pair study](lte-pairs.md). The synthesis step reads the
existing merge's summary and decompressed RES and checks its DAT hash. It looks up the input cards by filename
inside the specified RF directory. It runs both the main experiment and a separate alternative in memory.
Standard output is a JSON report. The tool writes no firmware, EFS image or device file.

```sh
PYTHONPATH=tools python3 -m unittest discover -s tests -v
python3 tools/res_cmn_synthesis.py "$RF13" "$RF15" --validate
python3 tools/res_cmn_synthesis.py "$RF13" --build out/merged-0542 >out/0542-cmn.json
```

The tests make the baseline directories temporarily. To keep one for the last command, pass the 37 donor
files in the order of `test_0542_ranked_donors` in [the tests](../tests/test_lte_pair_cards.py) to
`res_twca_routes.py` after the base card, with `--targets all --ul-ca --lower-mimo --endc --nrca
--endc-nrca-donor data/myron-5g.txt --experimental-lte-pairs --output-dir out/merged-0542`.
The other runs use every other card in filename order, with the extra 5G pack only for 0542.

| Base and donor order | LTE records | 5.31 entries, stock → merge → experiment | New rows replayed | EN-DC | NR-CA |
|---|---:|---:|---:|---:|---:|
| 0542, 37 ranked | 779 → 785 | 148 → 188 → 194 | 6/6 | 530 | 1,998 |
| 0542, 42 by filename | 779 → 786 | 148 → 189 → 196 | 7/7 | 528 | 2,001 |
| 0305, 60 by filename | 1,206 → 1,218 | 195 → 243 → 245 | 12/12 | 625 | 1,513 |

On 0305, ten of the twelve new rows reuse entries the earlier merge had already synthesized. Only B40+B3
and B4+B7 need an additional entry each. The two 0542 configurations differ in donor order and membership.
The all-donor case also supplies B39 4RX with B41 2RX.

## Evidence in the stock cards

All u16 offsets below are zero-based. In each LTE path table in RES field 4, RX record word 4 names the actual
path and word 5 the receiver device. The low 12 bits at word 14 point to CMN 1.42 word 2. The high byte of
word 13 agrees with CMN 1.42 word 4. Both correspondences held for all 135,377 RX records across the 104
cards. In 27,769 records the reference path and the actual path differ. Keeping just the reference would erase
individual switch settings. We only use word 4 of CMN 1.42 as a tag for equality.

* Words 8 and 9 of a field-4 RX record refer to two records in the same RX table. For synthesis require the
  reference to include the source and to name an even device and its consecutive odd device. Order the two by
  device, since the references sometimes run backwards. The even device gives digit `d = 3 + device / 2`.
  The PLL digit is `3 + floor((d-3)/2)`. Two pairs in one 4RX component must have different digits on the
  same PLL. See [receiver evidence](findings.md#what-the-receivers-are-rx-plls-and-their-receive-chains-2026-12-16-evening).
* Checking all stock 5.31 resources accepted by the existing resource parser, 24,039 of 24,041 had the
  individual devices in the expected order. The exceptions were OnePlus 13 0800 index 114 and OnePlus 15
  0302 index 124, both reversed. **Only 20,790 had every direct pair link.** A missing link therefore
  does not establish impossibility. We require a link for a new assignment, and preserve existing rows.
* All 24,041 had distinct CMN 1.42 word 6 values across the RX slots of the resource. This is a useful
  constraint on the sample. It does not identify a physical antenna. Of the resources with zero or one TX,
  all 22,878 re-encoded to their original 18 values given their device digits, actual paths and original tail.
  This round trip tests the encoding only.

## Inference and negative controls

CMN by itself does not determine the last two values. Use the original single-carrier rows to establish each
band's CMN codes, keeping shared codes together. A seed contributes the ordered device groups and the opaque
tail. Use either the full RX shape or the first pair of a 4RX seed. Each path needs the required LTE codes.
An alternative path must match the seed's reference, tag, slot, receive chain and LNA inputs, and the actual
pair must occur in the field-4 index. The tail must also occur in an eligible base resource serving those codes.
The TX path must be a stock LTE tuple of that band and its field-4 TX record must reference the first RX
pair's reference paths in order. A downlink-only component can omit TX.

Recheck the full switch payloads, including zero and direction for TX/RX. Intra-resource disagreements require
stock evidence together within a resource. Inter-band disagreements require a joint stock LTE row. No RX
device, PLL, LNA input, receive chain or path can overlap between the two components in this experiment.
Existing resources always remain available. Prefer fewer reconstructed components, fewer path substitutions,
reuse of already merged values, and preservation of the primary TX. Apply the LTE ranking to break ties.

The experiment interns the selected 18-value entries and new mappings, inserts the new 5.38 rows in band order,
updates counts and appends the original donor RRC records with base QAM indices. After compression and decoding,
each new RRC record must resolve to exactly one row with the intended mappings. Checks preserve prior rows,
resources and other technologies and compare the audit findings against the merge. The 0542 tests also check
the 0543 B28 sub-band conversion.

For a stronger test, hide **every** resource with the target shape (RX count and UL presence) and matching CMN
codes. Retain a separate single-band anchor and take TX tuples only from that anchor. Skip cases where the
anchor itself would be hidden. The unit of measurement is a distinct (card, band, shape, resource index) used
by an eligible stock A+A component. Among 3,960 held-out cases, the candidate set contained the ordered paths
in 2,804 cases, the first 16 values in 2,602, and the entire 18-value entry in 2,545. Of those exact recoveries,
34 required a CMN path substitution. This measures set coverage. It does not test which candidate ranks first,
and related firmware cards repeat designs.

## Ranked 0542

The [follow-up on B3+B38](dual4rx.md) checks all six PLL assignments without the distinct-slot assumption
and compares the controls used in 33 stock 4+4 rows.

The left band has the single uplink. A donor comparison checks the ordered receiver/PLL digits, all RX chain
numbers and both trailing values, after selecting the candidate. It never compares raw path numbers across
boards. A matching allocation does not imply identical hardware.

| LTE pair, RX layers | Newly assigned part | RX paths | TX | Donors matching both allocations / donors with that shape |
|---|---|---|---|---:|
| B4 2 + B48 4 | B4 | 16, 19 | 32 | 4/4 |
| B66 2 + B48 4 | B66 | 16, 19 | 33 | 3/3 |
| B66 4 + B38 2 | B66 | 148, 19, 22, 24 | 33 | 0/6 |
| B66 2 + B38 4 | B66 | 148, 19 | 33 | 0/3 |
| B38 2 + B40 2 | B38 | 91, 94 | 100 | 0/6 |
| B40 2 + B38 2 | B38 | 97, 99 | none | 0/6 |

B4+B48 and B66+B48 have the strongest comparisons. Both B66+B38 cases match the primary allocation in every
eligible donor. Neither B38+B40 direction has a match for either full component allocation. The latter two
deserve further work on the opaque tail and TX assignment before any on-device test.

The main six reuse individual paths in new configurations. The separate `alternate_probe` also tests actual
paths absent from both stock 5.31 and 5.61. On B66 4RX, 170 can take the place of 22. On B38 4RX, 156 can take
the place of 145. On 61/18, 170 asks for 3 instead of 0, and 156 asks for 3 instead of 8. Both variants
replay in a second in-memory build. They cover the same records and do not increase the count.

Of the original 140 catalog misses, 85 lack a single-band anchor. In another 47, B5, B7, B8 or B28 needs 4RX.
On 0542 those bands list only one receiver pair per PLL and two distinct slots per band. On 0305 B7 lists
all receiver devices but only two LNA inputs and two slots. Four distinct paths alone would be misleading.
Of the remaining eight on 0542, four replay, two overlap, one lacks switch evidence, and one has an unknown
route suffix. Two more successes came from previously switch-blocked requests by using different resources.
Both directions of B39+B41 2+2 have candidates, but the source rows end in 0 or 1. Stock 0542 uses 0x1fff
or 0x3fff. We do not know what the other suffixes select, so neither row is inserted.

For B3+B38 4+4, enumerate every field-4 path in each of the four distinct slots per band, even before template
and PLL checks. On 0542 all paths for the two last slots require an unobserved 11/12 combination at 62/19.
B3's last slot also conflicts with B38's third at 63/24. On 0305 all paths for the last slots still require
2/0 at 52/19. This conclusion depends on the distinct-slot model and the available path tables.
