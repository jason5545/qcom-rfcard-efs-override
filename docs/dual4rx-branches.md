# B3+B38 fourth branches and the second transmitter

This study extends the [single-address comparison](dual4rx-transfer.md). It enumerates assignments in
memory and never emits firmware. It does not change the default generator, the LTE trial or EN-DC.
The [MIPI manufacturer list](https://mid.mipi.org/) identifies 03c6 as Qorvo and 0381 as Maxscend.
Product numbers here come from CMN. An ID does not specify switch wiring or register semantics.
The [switch request study](switch-requests.md) checks concurrent settings, LNA selection and the
auxiliary path links in CMN 1.47 and 1.51.

## Reproduce

Use the OnePlus 13 and 15 directories from the [CMN study](cmn-synthesis.md), in that order.

```sh
mkdir -p out
python3 tools/res_dual4rx_branches.py "$RF13" "$RF15" >out/dual4rx-branches.json
PYTHONPATH=tools python3 -m unittest discover -s tests -p test_dual4rx_branches.py -v
```

The JSON groups the results by input directory because several card numbers occur in both sets.
Path numbers, local function/index pairs and state values in this text are decimal unless marked.

## What could be reconstructed

Enumerate ordered RX pairs from actual field-4 links, two pairs on one PLL per band. Keep four distinct
CMN slots within a band, independent receive chains and LNA inputs, and no overlap between bands.
This search does not require a four-path 5.31 seed. Learn the B3 TX tuples and cross-band RX/RX and
directional TX/RX settings from other LTE rows on that card, excluding **every** row containing both
test bands. The single-band CMN code, field-4 links and within-resource examples from the entire stock
5.31 remain visible. The ordered comparison covers the first 14 bytes of each resource, including both
16-bit TX paths. It does not predict the last four bytes, rank the candidates or test the radio.

| Cumulative method | B3+B38 found / 33 | B3+B41 found / 44 |
|---|---:|---:|
| One TX, first RX pair linked by reference | 18 | 24 |
| Also link the second TX to the second RX pair | 25 | 31 |
| Also allow the observed Qorvo 0082 revision 0 change | 33 | 40 |
| Also check revision 2 separately | 33 | 44 |
| Require all cross-band setting pairs outside the held-out bands | 33 | 33 |

All 77 comparisons use B3 as the uplink and four receive paths per side. Fourteen of the 15 B3+B38
misses in the first pass have two transmit paths. Never construct a TX tuple by combining distinct
single-TX examples. Each TX must match its own ordered RX pair. On 0402 these links are 96 to 85/88
and 97 to 91/94. Actual path 268 refers to 85. The assignment keeps 268.

On 0681 the two TX references use 131 and 137 where the actual first paths of the two RX pairs are
149 and 155. In each comparison the ordered element keys, slot, receive chain, LNA and all but one
setting agree. The lower switch function of 03c6:0082 requests 3 in place of 0, both eight-byte
payloads with the remaining seven bytes zero. The study checks that precise change on existing CMN
paths. It never substitutes a setting. This accounts for 0680–0682 and 0461–0465. The latter cards
use function 62 in place of 61. The higher function on 0542 also has number 62 and does not qualify.

B3+B41 initially recovered 40 allocations using the B3+B38 rules. Inspecting the remaining four
(0651, 0652, 0661, 0662) showed the same change on revision 2. The 44 count includes that follow-up.
Of the 11 without independent LTE setting evidence, only 0320 and 0321 have every missing path pair
in 1.22. The other nine are OnePlus 13 cards. The configuration patterns were identified on this
corpus. These related cards are not independent hardware trials.

## Two additional CMN observations

* **1.22** is absent on all 43 OnePlus 13 cards. On all 61 OnePlus 15 cards it parses as distinct,
  ascending pairs of little-endian 16-bit path IDs. Of 60,721 pairs, 59,788 request different payloads
  on at least one common switch. All 27 stock B3+B38 4+4 rows in that firmware list every such
  cross-band pair. Across all LTE, EN-DC and NR-CA rows, only 6,847 of 11,473 distinct mixed path pairs
  appear in 1.22 (counted once per card, different numeric bands, TX included). A missing entry
  cannot establish an electrical conflict. Presence alone is never used to accept a route.
* **1.32** contains indexed chains. Interpret bytes 14–17 of each 60-byte 1.42 record as four possible
  indices, retaining zero and repeated indices and ignoring 0xff. Across 30,436 paths every index
  resolves. Exactly the 7,826 paths with a tracker in 1.44 reference 1.32, including 259 with more
  than one distinct index. None has an RX LNA. This supports a TX association, without assigning a
  hardware purpose to the individual positions.

On 0305 the two 0381:0055 components both have assigned USID 10. Bus 0x21 (52/0) occurs in auxiliary
chains 3–17 associated with 76 TX paths and in no direct RX chain. B3 TX 234 points to entry 12 in
all four positions. Bus 0x23 (52/19) occurs in 70 direct RX paths and no auxiliary chain. The settings
0, 1, 2 and 3 appear on 8, 6, 48 and 8 paths respectively. These tables provide no support for routing
the fourth RX branch through 52/0.

## Remaining gaps

For the two study boards we count distinct sets of RX paths, PLLs and ordered TX tuples after checking
their links. We then include intact stock allocations used in the requested LTE role, since some valid
stock rows lack a direct TX link. For example 0305 uses resource 65 in B3+B5, with TX 234 and first RX
pair 219/221 even though its TX reference points to 220/222. The latter change involves the receive
chain itself and does not qualify for the Qorvo rule. We compare these proposals with all original LTE
setting examples, including lower-layer rows. Neither card supplies a 4+4 example of the target.

| Base | Direct one TX | Expanded links | Including intact stock | Fewest missing requests |
|---|---:|---:|---:|---|
| 0542 | 360 | 468 | 495 | 2 on 13 assignments |
| 0305 | 360 | 360 | 390 | 1 on 338 assignments |

* On 0542 all 495 require unobserved combinations at 62/19 and 63/24. The closest cases involve either
  43 with 99 and 157, or 44 with 98 and 156. Stock B1+B3 4+4 requests 11 on both sides at 62/19.
  B39+B41 requests 12 on both sides. They do not demonstrate 11 and 12 together.
* On 0305 all 390 require 2 and 0 at 52/19. The six closest path pairs use 227 with 307, 689 or 758,
  or 228 with 306, 688 or 757. Stock B1+B3 4+4 uses 2 on both sides. No 1.22 entry resolves the gap.
* The peer comparison matches the band, receive chain, LNA function and device identity (including
  bus, revision and assigned USID), then checks the complete LNA payload separately. The same 0542
  fourth branches occur on 0540–0543 with unchanged requests. On 0301–0308 the matching paths still
  use the same Maxscend settings even where the local index changes. On 0857 B3 path 138 matches
  0305 path 228 at the LNA, but its switch is a non-RFFE entry. B38 path 295 also has a different LNA
  payload from 306. The corresponding controls cannot be transferred by matching chain numbers.

A component-specific description or a trace of the two simultaneous fourth branches would discriminate
between an unrepresented joint mode and incompatible settings. No such measurement was made.
