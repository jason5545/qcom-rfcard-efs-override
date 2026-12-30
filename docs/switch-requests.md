# What happens when two paths request different settings?

**One RF card row can contain several distinct requests for one logical switch.** Keeping the full
set is necessary to represent what the row asks for. These files do not show the sequence of RFFE
writes, the driver's choice of registers or whether both signals reach independent receivers.

[Qualcomm's shared-component patent application](https://patents.google.com/patent/US20240155328A1/en)
distinguishes voting to keep a shared component powered from controlling separate internal switch paths
(Fig. 7 and claims 4–5). Its example concerns EN-DC and multiple SIMs. [MIPI's RFFE trigger overview,
slide 8](https://www.mipi.org/hubfs/MIPI-DevCon-2020-Snapshot-on-MIPI-RFFE-v3-from-A-Systems-Architecture-Perspective.pdf#page=8)
describes staging writes and applying a group of settings together. Neither source defines the state
numbers on these boards. A power vote or a synchronized transfer cannot supply a product's routing table.

## Reproduce

Use the OnePlus 13 and 15 stock directories from the [CMN study](cmn-synthesis.md).

```sh
mkdir -p out
python3 tools/res_switch_requests.py "$RF13" "$RF15" >out/switch-requests.json
PYTHONPATH=tools python3 -m unittest discover -s tests -p test_switch_requests.py -v
```

The report contains no output RF card. Each observation below uses a local (function, index) from CMN
1.2, its actual 1.1 device identity and a single stock LTE, EN-DC or NR-CA row. Order functions within
one device by function number for comparisons across generations. The same number can mean a different
function on another generation. RX counts require at least two distinct RX path IDs on the same control.
Multiple appearances of one path in a row count once. Card variants need not be independent designs.

## Settings, order and information loss

All 61,921 type-1 settings in CMN 1.44 round-trip as eight unsigned varints. In these data only the
first can be nonzero. There are 50,196 eight-byte, 7,432 nine-byte and 4,293 twelve-byte settings.
The leading byte alone loses information. For example the two 0857 settings starting with 8f in the
[single-address comparison](dual4rx-transfer.md) decode to 0x1ff0008f and 0x1ff1008f. These are labels
in the analysis, not register values. The matching code retains the full original bytes.

On 0542, 041d function 62/3 has three distinct observed profiles {13}, {1,13} and {4,13} which all
collapse to 13 under a bitwise OR. On 0305, 63/13 also has {4,9} with that result. Across both
firmware sets 138 local upper functions have at least one such collision. This rules out OR as a
lossless representation of the requests. It does not reveal what an actual driver writes.

Exactly {4,13} occurs in 22,021 stock observations. The first distinct request is 4 in 16,207 and
13 in 5,814. Even the same two CMN path IDs appear in both orders on one card. For example,
0305 field 5.40 row 32 contains B8+B3+B41 with 221 then 299, requesting 4 then 13. Field 5.38 row 62
contains B41+B3 with 299 then 221, requesting 13 then 4. These are zero-based row positions.
Taking just the first or last element makes the result depend on row layout. Table order need not be
bus transaction order.

## Where stock requests actually differ

| Product and function | Shared RX observations | Different RX settings |
|---|---:|---:|
| Qualcomm 0217:041d, upper | 119,847 | 100,053 |
| Qorvo 03c6:0082, second | 38,657 | 0 |
| Qorvo 03c6:002b, third | 5 | 2 |
| Maxscend 0381:0055, only | 211 | 0 |

The 16 mixed observations on the second function of 0082 are all RX with TX. On 0701 field 5.70
row 26, n41 RX 82 requests 10 and n41 TX 184 requests 16. On 0542, 62/19 is used by distinct RX
paths in 32 rows, 27 requesting 11 on both sides and five requesting 12 on both sides.

On 002b, order the four type-13 functions on the same device from zero. In 2,452 of 2,457 type-1
elements an LNA on that device is identifiable. **The low two bits of the switch setting equal that
LNA's ordinal in all 2,452.** Four elements on 0541 and one on 0600 lack the matching LNA. The upper
part of the setting is less clear. Grouping by card, control and setting divided by four gives a
single CMN 1.42 word-6 slot in 468 of 469 groups. On 0852, 254/17 group 2 spans two slots.
No physical input pin numbering is assumed.

The two mixed cases on the third function of 002b are 0850 and 0851 field 5.40 row 236. B7 path 255
and B38 path 428 request 10 and 6 on 63/15. Both use chain 21 and LNA 71/9. On 0542 the candidate
4 and 11 on 63/24 instead point to different LNAs, 69/11 and 72/14. There are nine stock observations
of four LNA functions driven through three logical switch functions on 002b. Their repeated function
is the second or fourth. They supply a precedent for the overall count, not the required mapping.

## Two auxiliary tables

On 44 cards CMN 1.47 contains 2,223 little-endian triples. The second and third words name a path
with tag 1 or 2 and a path with tag 16, respectively (tag is 1.42 word 4). All preserve the receive
chain number and 1,657 change the LNA input. No destination occurs directly in stock 5.31 or 5.61.
The analysis does not assign a meaning to the first word.

On 40 cards all 9,427 CMN 1.51 triples pair a non-16 path with a tag-16 destination from 1.47.
The final word separates two cases perfectly in this sample.

* Value 1 occurs 4,789 times. The paths share an LNA input. For example 0305 paths 223 and 798
  both use 71/3. The 1.47 link to 798 starts at 293.
* Value 2 occurs 4,638 times. The inputs are disjoint and the paths request different settings on
  a common control. On 0305, 221 and 802 request 4 and 24 on 63/13. The link to 802 starts at 299.
  Of these 4,638 pairs, 291 still share a receive chain number. Value 2 cannot by itself authorize
  an additional independent receive chain.

The offline [fourth-branch search](dual4rx-branches.md) still finds 11 and 12 on 62/19 for all
495 allocations on 0542, and 0 and 2 on 52/19 for all 390 on 0305. None of the paths making
these disputed requests has a 1.47 replacement. The auxiliary tables do not explain away the
conflicts. A component truth table or time-aligned control and reception measurements would be
needed to distinguish a supported joint state from competing requests. No generator rule was changed.
