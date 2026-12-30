# Logical control of 0217:041d

The [MIPI manufacturer list](https://mid.mipi.org/) assigns 02h 17h to Qualcomm. The product value 0x041d
here is the value in CMN 1.1. The analysis below concerns **requests in RF card data**. We have neither a
product-specific register map nor a trace of the bus transactions implementing those requests. In particular,
do not OR the values together, issue them as register writes or interpret zero as a disconnected path.

## Mapping and layout

For each card, read the type-1 entries in CMN 1.2 and group them by the referenced row in 1.1. Record the
bus and assigned USID as the device address. Use the complete (function, index) key from 1.2 to look up an
element in each 1.44 chain. The two function numbers are consecutive on each of the 141 instances in the
104-card reference set. The two groups below use the lower and higher numbers on that particular instance.

| Firmware | Instances | 1.1 type | Lower function | Higher function |
|---|---:|---:|---:|---:|
| OnePlus 13 | 51 | 94 | 61 | 62 |
| OnePlus 15 | 90 | 95 | 62 | 63 |

Function 62 alone is ambiguous across the two generations. Each function can request different settings on
different paths. A path can also name multiple instances. For example, OnePlus 13 card 0650 path 44 uses
61/26 with 14 and 61/19 with 20. Overwriting one with the other would lose an entire control.

* Every occurrence is on an RX path with an LNA and no TX tracker. The eight-byte payloads have a variable
  first byte followed by seven zeros. The code compares the complete payload. Numbers below are decimal.
* The lower function has states 14, 15, 16, 17, 20 and 21. Its routed LTE bands include B5, B8, B12, B13,
  B17–20, B26, B28 and B71. On 21 instances this function has no path. Each of the 93,209 active
  (card, row, instance) observations requests only one distinct state on this function.
* The higher function has routed states 0, 1, 3, 4, 7, 9, 11, 12 and 13. On every instance its paths share
  one CMN 1.42 word-6 slot. Across LTE, EN-DC and NR-CA we counted 141,315 observations with one distinct
  state, 98,220 with two, and 1,833 with three. States 24–27 appear in CMN with word-4 tag 16 but in no
  routed resource of these tables. This is not evidence for a new carrier aggregation mode.
* In 22,863 observations the higher function has both 4 and 13, including 22,021 with exactly that pair.
  The two demands never share an RX chain number or LNA input. This is consistent with one control serving
  separate receive branches. It does not establish how a modem programs the component.

In 0542 the two controls on bus 0x22, USID 12 are 61/2 and 62/3. In 0305 on bus 0x23, USID 12 they are
62/12 and 63/13. On both, 4 covers B1/B3/B4/B66 and 13 covers B38/B41 on the higher function. 0542's
stock EN-DC row 2 of field 100 routes B1 and n41 through paths 18 and 94, requesting 4 and 13 from 62/3.
0305's row 0 of field 100 does the same with B1 and n38 via paths 835 and 881 at 63/13.

## What to check before reusing a setting

Use a set per control, then compare the two sets together at the same address. The unused lower function of
a second device cannot substitute for another higher function. On 0550 the higher functions reach slots
0xc03 and 0xc05 on separate addresses. On 0542 the only higher function reaches 0xc03. On 0310 they reach
0x1104 and 0x1107. On 0305 there is only 0x1103. This helps explain the [dual 4RX result](dual4rx.md).
It does not rule out a different front-end design.

Pairwise precedent is weaker. For each control in each card, form triples whose three pairs each appear
together somewhere in the stock tables. Of 139 such triples, 36 never appear together. On 0550 control 62/30
the pairs 0+4, 0+9 and 4+9 are all present, while 0+4+9 is absent. The replay reports missing whole-device
precedents for review, without changing the generator or treating the absence as an electrical impossibility.

## Reproduce

Set the two stock-card directory variables as in [the LTE study](lte-pairs.md). Each report contains
the original card ID and a source number because names repeat between firmware sets.

```sh
mkdir -p out
python3 tools/res_041d.py "$RF13" "$RF15" >out/041d.json
PYTHONPATH=tools python3 -m unittest discover -s tests -v
```
