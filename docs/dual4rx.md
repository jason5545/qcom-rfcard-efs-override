# B3 + B38 with four receive paths per band

The follow-up [041d control survey](041d-control.md) distinguishes both logical functions at each address.
The [EN-DC replay](endc-replay.md) measures the effect of reusing the LTE assignments with NR.
The [single-address replay](dual4rx-transfer.md) tests B3+B41 as a precedent and compares the fourth
branches with 0542 and 0305, including paths available only to NR.
The [fourth-branch study](dual4rx-branches.md) reconstructs ordered dual-TX links, checks CMN 1.22
against stock routes and distinguishes TX-associated and RX controls on 0305.

The two base cards still have no verified 4+4 allocation. We can now locate the conflict without assuming
that every value of CMN 1.42 word 6 names a different antenna. This is an offline study of the available
configuration data. It leaves the generator, the Android trial and the existing 2+4 and 4+2 rows unchanged.

## Reproduce

Use the 43 OnePlus 13 and 61 OnePlus 15 stock cards from [the synthesis study](cmn-synthesis.md).
The first directory is source 1, the second is source 2. The report uses decimal device numbers and state
payloads in hexadecimal. An instance is a component address on one card, not an additional logical control.

```sh
mkdir -p out
python3 tools/res_dual4rx.py "$RF13" "$RF15" >out/dual4rx.json
PYTHONPATH=tools python3 -m unittest discover -s tests -p test_dual4rx.py -v
```

## What the positive controls have in common

The comparison counts stock 5.38 A+A rows with B3 as the sole uplink, B38 as secondary and four actual RX
paths on each side. A component with manufacturer/product IDs 0x217/0x41d appears at two addresses on every
positive card. Both addresses participate in the same row with a 4/13 setting combination at each. We compare
the entire eight-byte payloads. The first byte is 4 or 13 and all remaining bytes are zero.

| Addresses in CMN 1.1 | Cards | Cards with the target row |
|---:|---:|---:|
| 0 | 4 | 0 |
| 1 | 59 | 0 |
| 2 | 41 | 33 |

The address count uses bus and assigned USID from CMN 1.1. We independently mapped the type-1 controls in
1.2 back to these addresses on all 104 cards. One address can have several logical functions. The two
counts agree on all cards. The sample contains related designs. Two addresses are neither a sufficient
condition nor a proven hardware requirement.

* 0542 has bus 0x22, assigned USID 12. Control 62/3 already carries 4 and 13 together. Stock 0550 has that
  address and another at 0x23/8. Its 5.38 row 119 uses 62/30 and 62/38. The two fourth branches share
  setting 10 at a different control, 62/21. On 0542 the corresponding control 62/19 would need 11 and 12.
  The [previously recorded 0542 scan](findings.md) matched the card's device list. This run made no new scan.
* 0305 has bus 0x23, assigned USID 12. Its control 63/13 carries 4 and 13 together. On 0310 the second
  address is 0x23/7, and row 101 uses 63/37 and 63/44. Both 0550 and 0310 use chain numbers 22/9/15/2 and
  21/8/14/1. The same chain numbers alone say nothing about which switches feed them.
* Of the eight cards with two addresses but no target row, the [synthesis model](cmn-synthesis.md) encounters
  switch conflicts on OnePlus 13 cards 0650–0652, 0661, 0662 and OnePlus 15 card 0460. The available template
  pairs on 0300 and 0450 overlap. The first five already mix 4 and 13 at both addresses, but they have other
  conflicts at 61/2 and 61/10.

## An independent check using receiver devices

All 11,468 four-RX LTE resources examined, including ones the generator would reject, occupy one complete
group of four devices on a PLL. All have LNA data. The three groups are devices 0–3, 4–7 and 8–11.
B3 and B38 must tune separately in the [receiver model](findings.md#what-the-receivers-are-rx-plls-and-their-receive-chains-2026-12-16-evening).
That gives six ordered PLL assignments. For each one we retained every device/path reference in the band's
field-4 RX table. We dropped template, TX, pair-link and antenna-slot constraints. A reversed pair is still
included. This admits extra options and does not introduce a preferred chain order.

For each control, remove the paths using it. If a subset of receiver devices has fewer distinct remaining
LNA inputs than devices, at least one device in that subset needs the control to keep distinct inputs. The
report records the subset, paths remaining, inputs remaining and the settings available through the control.
For each cross-band pair of settings we look for equal values or an exact mixed-setting precedent on that
control on the original card.

**0542.** In every group the last device (3, 7 or 11) has no path avoiding 62/19 on either band. B3 requires
11 and B38 requires 12. B3's last device and B38's third device also have no path avoiding 63/24. The former
needs 10 or 11 and the latter needs 4, 5, 12 or 13 depending on PLL. There is no compatible pair in the
stock evidence for any of the six assignments. This result needs no LNA uniqueness assumption.

**0305.** With 52/19 removed, the two odd-numbered devices per group share only input 72/11 on B3 and
74/13 on B38. Keeping distinct inputs forces 52/19 with 2 on B3 and 0 on B38. Zero is an actual setting.
We found seven stock exceptions to distinct LNA inputs, all low-band single-carrier rows on 0400 (5, 8,
18, 19, 20, 26 and 28). We therefore also dropped this constraint. On each band the two odd devices now
have 9, 36 and 9 path pairs across the three PLLs. All 54 on B3 require different settings on 255/16.
All 54 on B38 do so on 257/18. No such setting pair occurs inside any stock 5.31 or 5.61 resource of 0305.
The search thus encounters a second, independent lack of switch evidence even if LNA sharing is allowed.

Swapping the uplink to B38 did not resolve the RX conflicts on either card. The template search also reported
a switch conflict in that direction.

## Limits of the evidence

We also checked full state pairs across bands in LTE, EN-DC and NR-CA, comparing only the same logical
function on the same manufacturer/product type. We saw 0/8 on function 62 of 0x3c6/0x82 on 0400 and
6/10 on function 63 of 0x3c6/0x2b on OnePlus 13 0850 and 0851. None matches the states needed by 0542.
No mixed RX setting pair appeared on function 52 of 0x381/0x55. Matching function and product on another
card is useful for finding counterexamples but cannot establish the wiring of the target board.

The data do not tell us whether a switch can combine the disputed states or whether another configuration
can expose different field-4 paths. Useful discriminating evidence would be a working 4+4 card with the
same device addresses and control mappings, exact component documentation, or simultaneous measurements
of both fourth branches. An advertised RRC combination alone would not answer that question.
