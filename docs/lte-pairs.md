# LTE A+A selection on stock resources

For requests whose base card lacks the necessary resource, see the separate
[CMN and field-4 reconstruction experiment](cmn-synthesis.md). It runs in memory after a merge.

The optional `--experimental-lte-pairs` pass runs after the last LTE donor and before any 5G steps. It takes only
requested, uniquely mapped A+A records with one uplink, including the original version of a record lowered by the
first pass. It skips records and route signatures already covered. Each added row points to two existing 5.31
resources on the unmodified base card. No extra path, PLL, calibration or switch state is synthesized.
`summary.json` lists the additions under `experimental_lte_pairs`. The ordinary build has no such field.

These are offline tests. A replay checks table lookup and resource identity. It cannot test a radio, confirm a
cold boot or show that a network scheduled the carriers. The test set was also used to develop the ranking.

## Reproduce

Use Python 3.12 and set `RF13` and `RF15` to the respective stock `mcfg_ddr/rf` directories. The reference sets
have 43 OnePlus 13 cards and 61 OnePlus 15 cards (PLK110 17.0.2.301). Neither firmware nor a solver is required
for the small unit tests. The full tests run when the corresponding variables are set.

```sh
mkdir -p out
PYTHONPATH=tools python3 -m unittest discover -s tests -v
python3 tools/res_lte_pairs_audit.py "$RF13" "$RF15" --tsv out/pairs.tsv
python3 tools/res_lte_pairs_audit.py "$RF15/rf_config_0305_0_0.mbn" --explain 3 4 38 4
python3 tools/res_twca_routes.py "$RF13/rf_config_0542_0_0.mbn" "$RF13/rf_config_0850_0_0.mbn" \
  --targets 38A-3A --experimental-lte-pairs --output-dir out/pair-0542
```

The four arguments to `--explain` give the uplink band, its RX count, the downlink-only band and its RX count.
This reads all stock rows. The JSON lists structural conflicts by category (counts can overlap), one example
per combination of conflicts, and all remaining pairs with any unresolved switch settings. Only `accepted` pairs
can be picked. In the TSV, identify a row by input number (starting at 1), card and zero-based 5.38 row. Card
numbers such as 0850 recur in different inputs. A rank of zero means the candidate set lacks the stock answer.

## What changed on 2026-12-30

All three builds used `--targets all --ul-ca --lower-mimo --endc --nrca`. The 0542 builds also used
`--endc-nrca-donor data/myron-5g.txt`. The ranked case fixes the order of the 37 cards that built individually,
following [RfCardDonor.rank without a scan](https://github.com/jason5545/rfcard-studio/blob/a85cdcec5d5be46a2d1ccf887c7f2f8695fabc7a/core/src/main/kotlin/im/hiroki/rfcardstudio/rfcard/RfCardDonor.kt).
This is a separate input from all 42 donors sorted by filename. The unit tests pin the baseline RES hashes.

| Base and donor order | LTE before | LTE with option | New rows replayed | EN-DC both | NR-CA both |
|---|---:|---:|---:|---:|---:|
| 0542, ranked | 767 | 779 | 12/12 | 530 | 1,998 |
| 0542, filename | 767 | 779 | 12/12 | 528 | 2,001 |
| 0305, filename, 60 donors | 1,196 | 1,206 | 10/10 | 625 | 1,513 |

Checks compare the original LTE record prefix, every route expanded to descriptors and resource indices, the
resource tables and the rest of the RRC fields. Mapping IDs can move when new LTE mappings precede the 5G steps.
The LTE matcher still cannot classify two stock records on 0542 and five on 0305. The sets did not grow.
Both 0542 builds also passed the 0543 sub-band conversion with `--keep-28a --28a-port` and preserved all route
rows and LTE records. The NR-CA totals count raw records.

## Constraints and evidence

The search enumerates both resource pools. Each path must support the LTE codes common to the band's single-carrier
rows. With no single-carrier row, infer a code only when other observations on the same card leave exactly one.
For example B32 has code 31 on the test cards that supply this evidence. This does not establish B32 support on 0305.

* RX paths must have identifiable receive chains and LNA inputs. TX paths must have tracker outputs. The ordered
  TX path tuple must have occurred on that band. Repeated paths, duplicate RX chains or LNA inputs within a
  resource, and inter-band RES receiver or PLL overlap are excluded. CMN type 0 device 49 is decoded for this
  search alongside 48. The 5G translator keeps its old defaults.
* A switch key is the CMN device and logical index. For different settings, require the same pair of **complete**
  setting payloads on that switch in a stock cross-band LTE row. RX/RX is symmetric. TX/RX preserves direction.
  Zero is a value. This is stricter than a precedent for the port alone or matching just the first byte.
* An exception for 2+2 requires both LTE roles and **both exact 5.31 indices together** on one stock EN-DC row
  of this card. That row also supplies the exact TX tuple. Only the second RX chain and LNA input may coincide,
  optionally with the same second path. First branches must differ, receivers and PLLs must remain separate and
  no inter-band switch disagreement is allowed. An LTE/NR resemblance alone does not qualify.

Of 64 missed B20/B28 rows, 38 have different paths to the same second chain and LNA, and 26 even use the same
path. The exact EN-DC witness recovered 38 and 20 respectively, all at rank one. The remaining six come from
0850–0852 on OnePlus 13. Their mixed LTE/NR rows lack the joint LTE evidence. This cross-table check has access
to the target bands in EN-DC. It measures recoverability, not prediction from unrelated bands.

On 0542, B20 paths 69/70 and B28 paths 73/74 both use chains 19/6 and LNA inputs 69/0 and 69/2. Their first
branches also request 2 and 6 at 51/0. The shared-secondary result does not resolve that conflict.

## B3+B38

0542 can reuse the 5.31 pairs 69+8 (2+4) and 23+14 (4+2) with the 0850 records. For 4+4, 28 pairs remain after
the structural and TX checks. All require unconfirmed switch combinations, including 11 and 12 at 62/19.
Even 23+8, one of the four pairs with the fewest unresolved settings, also requires 0 and 4 at 61/18 and
11 and 12 at 63/24.

On 0305 the stock 2+4 and 4+2 rows remain. Three 4+4 pairs clear the structural and TX checks. They all use
B3 paths 220/222/224/228 and B38 paths 292/298/302/306, with RX numbers 22/9/15/2 and 21/8/14/1. These agree
with the [40C3 demonstration](https://media.ccc.de/v/40c3-3915-modem-citizens-unleashing-qualcomm-s-hidden-rf-capabilities#t=1532).
Resources 24 and 32 occur in stock LTE rows. The full catalog also finds 105, used by LTE components in EN-DC
only. It has the same paths and PLL as 24 with different trailing values (10,31 vs 74,30). The B38 resource is 62.

All three require 2 on path 228 and 0 on path 306 at 52/19. No joint setting was found. The device table gives
MID 0x381, PID 0x55. Neither the receive numbers nor the logical index establish the electrical behavior of the
switch. Resolving this needs the actual CMN/RES used in the demonstration, a matching switch specification or a
simultaneous measurement of the fourth branch of **each** band. The experiment leaves 4+4 unresolved on both cards.
[RFCQlite at dfa127a](https://github.com/Roosted7/RFCQlite/tree/dfa127a1c715f500b3ebc7f09458f2140fb9047a)
contained a README only when checked. The enumeration here is independent.

## Ranking and regressions

For each target, subtract every LTE row containing both bands, including reversed and higher-order rows, before
learning usage, switch and ranking counts. Keep CMN, stock resources and single-carrier rows. An exact hit requires
the ordered pair of original resource indices. The old and prototype columns reproduce the original resource
pool and port-only comparison for diagnosis. That comparison cannot enable a generated route.

The prototype first counts paired patterns (PLL and first two chains on each side), then preferences by role and
resource, then the old order (fewest unseen path pairs, usage, indices). The new order first checks whether the
pattern and the two opaque resource tails occur together for bands with the same single-carrier profiles. Each
profile is a set of single-carrier patterns and tails. This is a yes/no tie to comparable rows. After overall
pattern frequency, prefer matches with the same RX counts. No electrical meaning is assigned to the tails.

| Sample | Rows | Old first | Prototype first | New first, same pool | Guarded coverage | Guarded prototype first | Guarded new first |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0542 | 43 | 24 | 30 | 33 | 39 | 26 | 29 |
| 0305 | 57 | 30 | 45 | 46 | 39 | 28 | 29 |
| Other B3+B38 4+4 | 33 | 18 | 32 | 32 | 33 | 32 | 32 |
| Additional, 101 cards | 7,144 | 3,439 | 5,344 | 5,632 | 5,996 | 4,716 | 4,992 |

* The additional sample excludes 0542, 0305 and both orders of B3/B38. Its prototype pool covers 6,871 rows.
  On that fixed pool 298 moved to first and 10 dropped out. Of the 230 earlier regressions, 40 returned to first.
  The 0542 rows for B5+B1, B5+B3 and B8+B1 moved from ranks 9, 9 and 5 to first. B3+B8 still favors 67+13 over
  the stock 16+3. On 0305 B1+B38 moved from second to first.
* With the generation checks, 286 moved to first and 10 dropped out. These same ten losses are B3+B5 on
  0701–0704 (rank 3) and 0320–0321 (rank 4), and B71+B2 on 0401–0404 (rank 2). For example 0701 prefers
  34+25 over 33+25. One comparable row outweighed the more common overall pattern. No stock record was removed.
* Masking hides the only qualifying switch or TX observation for 1,064 previously covered rows. Of the 273
  original misses the stricter pool recovers 131 of 192 B32 rows (94 first) and 58 shared-secondary rows.
  Hence 6,871 − 1,064 + 131 + 58 = 5,996. A missing witness is a limitation of the model.
  Related cards often repeat the same design, so these are correlated examples.

## Follow-up on the ten regressions and missing switch evidence

`res_lte_pair_study.py` runs only in the audit. The Android trial and the Python generator use the guarded
selection above. To reproduce the study, run the same `--tsv` command. To check a real merge, give the original
stock RF directory and the output directory of a `--targets all --experimental-lte-pairs` build.

```sh
python3 tools/res_lte_pairs_audit.py "$RF13" --remaining out/merged-0542
```

### Changing the order without expanding the candidate set

The `revised_rank` experiment changes two decisions. These rules were developed on the same cards being scored.

1. When the context winner's paired pattern occurs only once in the other rows, compare it with the winner
   without that context preference. If the latter pattern occurs repeatedly and the primary's first 16 resource
   values differ, keep that more common allocation. For example on 0701 the B3+B8 row alone had displaced
   33+25 with 34+25 for B3+B5. Requiring two examples everywhere was too broad. It cost 119 correct first
   choices across the additional sample.
2. With identical primary receiver allocation and paths, and the exact same secondary resource, distinguish
   the two trailing values by checking which primary resource the same band already uses with the secondary's
   PLL and trailing values. On 0401, 77 and 204 both use RX 45/46 and TX 47. B5 and B26 favored 204's tail
   (135,30). B71 itself uses 77 (199,30) alongside B4 and B66 with the relevant secondary PLL and tail.
   The physical meaning of the differing bit remains open.

With the **same guarded pool**, first place went from 4,992 to 5,002 of 7,144. All ten previous regressions
returned to first. Two other first choices changed on 0325 and 0326 (B5+B3), both still wrong. 0542, 0305 and
the 33 controls retained their first choices. Other wrong answers from earlier rounds remain.

### Additional evidence, kept separate

`study_rank` keeps the revised candidates first, then considers evidence from the same card's EN-DC tables.
Only a single row with both LTE bands and the same uplink direction qualifies. It must contain the entire
ordered TX path tuple and the corresponding paths for **every** unresolved switch setting, on their respective
sides. The experiment never combines partial evidence from two rows. It cannot excuse a receiver, PLL, path,
chain or LNA conflict. The TSV records the witness as ((field, row), (primary index, secondary index)).
This has access to EN-DC rows containing the held-out LTE pair, so it is a cross-table recovery test.

* In the additional sample, the original answer was retrievable in 6,482 rows, up from 5,996. In 186 of the
  486 recoveries, EN-DC uses the exact LTE resource indices. The other 300 match the necessary paths but
  differ elsewhere, for example in receiver allocation. Of 473 previously empty searches with a new candidate,
  329 put the original answer first and 144 chose a different one. The total at rank one was 5,331.
* On 0305 this recovers six more first choices, including both directions of B1+B3. On 0542 it adds none.
  Neither card has evidence to resolve the B3+B38 4+4 switch settings.
* `tx_analogue` is a separate hypothesis, excluded from both rankings. A single-band 4RX resource has two TX
  slots. Test whether the corresponding pair of RX paths and one TX path occur in a 2RX candidate. Require
  the same branch position, tracker outputs, chains, inputs, receiver allocation and tail on another primary
  with the exact same secondary band and resource. Only a missing TX tuple may remain. On 0542, B1+B7
  and B3+B7 predict one another (60+61 and 68+61). TX 28 and 46 are the second TX paths of resources 41 and 42.
  Each masked test sees the other row. Hiding both would remove this evidence. The additional sample has 15
  such matches, all alongside B7. This does not establish that any secondary TX path works on its own.

### Impact on real donor requests

`--remaining` checks the original RRC targets, excluding occupied signatures. It groups unique single-uplink
A+A requests by ordered bands and layer counts. It also checks the original experimental additions against
the revised ranking. Counts below are exclusive, with missing resources checked before overlap, TX and switches.

| Input | Existing additions changed | Missing role pairs | No resource pair | Resource overlap | TX | Switch |
|---|---:|---:|---:|---:|---:|---:|
| 0542, 37 ranked donors | 0 of 12 | 162 | 140 | 2 | 0 | 20 |
| 0542, all 42 donors | 0 of 12 | 165 | 142 | 2 | 0 | 21 |
| 0305, all 60 donors | 0 of 10 | 202 | 172 | 10 | 2 | 18 |

None of the three builds gained another pair from these hypotheses. A missing catalog entry means the current
model cannot compose the requested role from existing resources and the available CMN band evidence. It does
not establish a hardware limitation.
