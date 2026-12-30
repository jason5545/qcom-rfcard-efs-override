# Can the new LTE routes increase EN-DC?

Yes, when the EN-DC planner can reuse a component in its new LTE role. The six new 0542 LTE resources do
not by themselves account for the gain. These measurements are in-memory experiments using the 37 ranked
OnePlus 13 donors and all 34 cards of the built-in 5G pack. No change is made to the installed app.

## Why the previous count stayed at 530

LTE CA, EN-DC and NR-CA have separate route tables and capability records. EN-DC can refer to LTE 5.31 and
NR 5.61 resources in the same row. A new LTE 5.38 row supplies neither the NR component nor the EN-DC band
groups and properties. The trial's second pass runs after EN-DC and NR-CA and only appends LTE records.

There is a second distinction. The EN-DC writer starts from the current merge, while the translator learns
its options from the original base. Moving the synthesis step earlier leaves this distinction intact.
On 0542 the original LTE components use indices 8 and 14 only for B41. Their RX paths also support B38 in
CMN. The first LTE pair trial had already used them for B38 before the six CMN additions.

## Reproduction

Follow [CMN synthesis](cmn-synthesis.md) for the input directories. Use an all-target build with UL CA and
MIMO lowering enabled. Give the same optional 5G pack as the baseline. This experiment is for the unrestricted
donor mode only. Do not use it to evaluate donor exclusion lists. For the OnePlus 15 comparison, use the
55 individually accepted donors in ranked order and no pack.

```sh
python3 tools/res_endc_replay.py "$RF13" out/merged-0542 --pack data/myron-5g.txt >out/0542-endc.json
python3 tools/res_endc_replay.py "$RF15" out/merged-0305 >out/0305-endc.json
```

All runs start from the same completed RES, after CMN synthesis. The words before and after below refer
to the LTE candidate source. Each run replays the same donors in the original order. A role is keyed by
technology, band, RX count and TX count, matching the existing EN-DC reassignment algorithm. Stock options
stay first. No added row is used to learn switch sharing, votes, transmitter sharing or path pairs.
`--modes` selects one or more tests. The alternatives overlap and their counts do not add up.

| Candidate source | 0542 EN-DC records | 0305 EN-DC records |
|---|---:|---:|
| stock, no additional assignment | 530 | 588 |
| new, only the entries appended by the CMN pass | 530 | 588 |
| reused, the already present components in the CMN proposals | 535 | 590 |
| lab2, the earlier experimental LTE pair rows | 547 | 589 |
| pairs-before / pairs-after, all A+A rows before / after CMN | 552 / 552 | 604 / 604 |
| all-before / all-after, every LTE route before / after CMN | 580 / 580 | 604 / 604 |
| synth-only, only synthesized resources outside the completed RES | 617 | 590 |
| catalog, all eligible templates and synthesized choices | 623 | 605 |
| combined, previous two LTE sources (all-after and catalog) | 630 | 605 |

Both before/after comparisons have identical decompressed RES hashes for each phone. The 0542 all-after
experiment adds 50 records representing 18 new band/class names. In the combined experiment, letting EN-DC
request allocations beyond those selected for LTE adds 100 records representing 41 new names, using eight
additional 5.31 entries. This is a search result, not an estimate of network success.

## The first five records

The most direct 0542 test exposes only the existing components of the CMN proposals. Every new EN-DC row
uses B38 with index 14 (paths 153, 93) or index 8 (153, 93, 96, 98). The five all have a stock EN-DC
precedent for the complete 041d control profile, including 4 and 13 on 62/3. They add four new names.
The second n78 in a row is another NR component. The numbers in parentheses are RX layer counts.

| Donor | LTE primary | LTE secondary | NR | B38 index |
|---|---|---|---|---:|
| 0850 | B1 (4) | B38 (2) | n78 (4) | 14 |
| 0850 | B3 (4) | B38 (2) | n78 (4) | 14 |
| Pack 1325 | B3 (2) | B38 (4) | n78 (4) | 8 |
| Pack 1335 | B1 (4) | B38 (2) | n78 (4) + n78 (4) | 14 |
| Pack 1335 | B3 (4) | B38 (2) | n78 (4) + n78 (4) | 14 |

None asks for four simultaneous branches on both LTE bands. In particular this does not resolve the
[dual 4RX control conflict](dual4rx.md).

## How to interpret 580 and 630

The totals above count every additional record that passes the existing structural generator. The audit
then checks each new row for complete switch payload pairs (including TX/RX direction), receiver chains
including device 49, repeated inputs, TX trackers, and the [complete 041d state sets](041d-control.md).
For each address, require the same request on **both** functions in one stock row, including an idle
function. A lower-function value seen in one row and a higher-function value in a different row are not
a joint example. No newly created row becomes evidence.

| 0542 pool | New records | Same-card EN-DC precedent | Other same-card modes only | Other cards only |
|---|---:|---:|---:|---:|
| Reused parts from the six proposals | 5 | 5 | 0 | 0 |
| Earlier experimental LTE rows | 17 | 14 | 3 | 0 |
| All LTE A+A | 22 | 18 | 3 | 1 |
| All merged LTE | 50 | 32 | 12 | 6 |
| All merged LTE and CMN catalog | 100 | 50 | 21 | 29 |

The first 50-record experiment uses 32 records from the phone's donors and 18 from the pack, adding no
5.31 entry. The 100-record experiment uses 72 and 28, respectively. Its 29 records without a base-card
profile request state 9 on 62/3 with 14, 16 or 17 on 61/2. Each profile appears in stock EN-DC on other
OnePlus 13 cards with the same 041d type, revision, bus and assigned USID. Three such cards have 14+9,
five have 16+9 and three have 17+9, where the plus sign here separates the two functions. This does not
verify the rest of the front end on 0542. These are review categories, not claims that a profile with
a precedent has been measured or that a missing profile is impossible.

For each mode the script preserves the original EN-DC record prefix, LTE and NR-CA rows and their
capability records, checks every addition against the final route table, round-trips the compressed
result and runs the existing resource and ordering audit relative to the input. The report lists the
donor, expression, final row, reused LTE indices, per-function values, matching peers and review flags.
The antenna settings and transmitter behavior still require measurement. No physical modem test was run.
