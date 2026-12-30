# B3+B38 retest on cards with a single 041d address

The 33 stock B3+B38 rows in [the initial survey](dual4rx.md) all use two addresses for MID/PID
0x217/0x41d. That is a property of the sample. The new experiment found 14 additional cards with one
such address on which a 4+4 row can be reconstructed and looked up in memory. **Neither 0542 nor 0305
is one of the 14.** This is not a measurement of simultaneous RF reception.

## Reproduce

Use the same OnePlus 13 and OnePlus 15 stock directories as in the [CMN study](cmn-synthesis.md).

```sh
mkdir -p out
python3 tools/res_dual4rx_transfer.py "$RF13" "$RF15" >out/dual4rx-transfer.json
PYTHONPATH=tools python3 -m unittest discover -s tests -p test_dual4rx_transfer.py -v
```

The tool checks the base as shipped, independently of an all-donor merge. In each firmware set it uses the
first uniquely routed B3 uplink + B38 downlink LTE A+A 4+4 donor, 0550 and 0310 respectively. The candidate
takes its own base's UL QAM index and resources. Keep actual RX layer counts, distinct receivers/PLLs,
paths, receive chains and LNA inputs, and the stock control checks with full payloads and TX/RX direction.
[The CMN enumeration](cmn-synthesis.md) may supply a missing resource. Do not submit a pair with even
one unresolved setting to the replay. Re-read the in-memory result, check the original rows, and require
a unique route and no new audit failures. No RF card file is written.

The additional check collects the **complete set of different payloads on each shared logical control**,
including TX. Each such set must appear at that control in one and the same original row to count as a
joint example. Single-valued controls, unrelated extra controls and the rest of the wiring need not be
identical. Thus this is a stronger cross-check than separate examples for each control, still short of a
working hardware configuration. The JSON includes table and row numbers (zero-based) and the witness bands.

## What the 14 cards show

* OnePlus 13 cards 0560, 0562, 0564, 0566 and OnePlus 15 cards 0320, 0321 have a stock B3+B41 4+4 row
  covering all the mixed settings in the selected B3+B38 proposal at once. Each proposal uses a stock B3
  resource and removes TX from the card's own 4RX B38 single-band template. It retains the B38 paths and
  tail. No B41-only path is relabeled. Both sides have direct field-4 RX pair references. The same rows
  also match the [complete 041d requests](041d-control.md) on both functions, including idle functions.
* OnePlus 15 cards 0857–0859, 0860–0863 and 0865 can reuse two stock 5.31 entries each. The selected rows
  replay, but none of the enumerated pairs has all mixed requests together in a stock row. For example 0857's
  52/25 has two different payloads starting with 0x8f. The comparison must include the rest of each payload.
  These are weaker examples. The 14 are reconstructions relative to stock, not 14 new additions on one phone.
* The survey counts four actual RX paths per component in other technologies too. It finds 33 cards with
  B3+n38, 33 with n3+B38 and 32 with n3+n38. These counts overlap. The transfer experiment only builds LTE
  B3+B38 with B3 carrying the uplink.

| Base | B3 resource | B38 seed → new resource | B3 RX | B38 RX | Joint example |
|---|---:|---:|---|---|---|
| 0560 | 55 | 9 → 113 | 35, 37, 285, 41 | 71, 73, 75, 79 | 5.38 rows 17 and 19 |
| 0320 | 14 | 34 → 88 | 93, 97, 103, 111 | 160, 172, 178, 182 | 5.38 row 9 |

## Why these examples do not transfer directly

Freeze the first two resource values, the four ordered receive chain numbers and the opaque tail of each
component. Search again using only the target board's CMN, field 4, 5.31 templates and switch evidence.
Compare control and LNA elements by type, function, manufacturer, product, revision and complete setting.
Bus, USID and local index are not compared in this step. Matching these reduced keys does not establish
device or wiring equivalence.

**0560 → 0542.** The matching allocation uses B3 35/38/41/43 and B38 91/94/97/99. It has four unobserved
control combinations. Searching all templates without freezing the peer allocation leaves six candidates
with just two unobserved combinations. One uses B3 151/39/172/44 with TX 45 and B38 153/93/156/98.
Paths 172 and 156 both request 3 at 61/18. This resolves the disagreement on that control. The remaining
requests are 11 and 12 at 62/19 and 4 and 11 at 63/24. The [receiver-group analysis](dual4rx.md) explains
why the fourth paths cannot simply skip those controls.

**0320 → 0305.** B3 219/221/223/227 and B38 293/299/303/307 match the peer allocation, including PLLs
2 and 0. The fourth branches on 0320 (111 and 182) have no 0x381/0x55 control at that location.
On 0305, 227 and 307 additionally pass through the same 52/19 and require 2 and 0 respectively. Other
differences include a control on 223 and longer LNA payloads on the B38 paths. Matching the 5.31 headers
does not supply the missing switch behavior. The unrestricted search has five pairs clearing the other
constraints. All five still need the same 2/0 combination.

## Could another local path table supply the missing branches?

Use the intersection of CMN band codes on the stock TX paths for each routed band. This separates n38
(code 17) from n41 (code 20) even where both labels appear on the same RX path. On the two targets,
every CMN path with an LNA and a matching band tag occurs in the corresponding field-4 RX table and
vice versa. The counts below are unique path IDs. The JSON separately counts (device, path) links.

| Base | B3 / n3 | B38 / n38 | B41 / n41 |
|---|---:|---:|---:|
| 0542 | 15 / 15 | 20 / 20 | 27 / 27 |
| 0305 | 60 / 60 | 46 / 52 | 54 / 54 |

On 0305 n38 adds 872–875 and 880–881. All 12 extra links have a byte-identical CMN 1.44 chain on
the same receiver device in B38. For example n38 path 875 matches 307 and 758 and still requests 0
at 52/19. This equality covers the chain, not the path tag, calibration or eligibility on another RAT.

For a diagnostic upper bound, allow the first carrier to draw from B3 and n3 together, and the second
from B38, n38, B41 and n41 together. Retain only the device links, independent PLL groups, LNA inputs
and the [control test](dual4rx.md). This deliberately includes assignments with no band authorization.
No such assignment is fed to the generator. On all six PLL assignments, 0542 still needs unobserved
requests at both 62/19 and 63/24. On 0305 all six still need 2 and 0 at 52/19. Allowing a repeated
LNA input to avoid 52/19 gives 54 pairs of odd-device paths on the first carrier and 72 on the second.
Every pair requires an unobserved setting combination within a single resource on 255/16 or 257/18
respectively. These are tests against the supplied tables only.

The next discriminating evidence would be a board with the same extra switch in the fourth branches
and an observed joint 2/0 setting, or a component-level trace showing how those requests are handled.
The one-address examples do not justify bypassing 52/19 or changing its states on 0305.
