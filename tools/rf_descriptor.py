"""The fields of a route descriptor (RES field 6.1) in either of the two layouts the cards use.

The layout is told by the descriptor's size.

12 bytes, every card up to SM8850 (MPSS.DE / MPSS.HI; docs/findings.md):
  0-1   band * 4, + 2 when the component carries UL
  2     technology in bits 0-2 (2 LTE, 7 NR), RX layers in bits 3-7: 0x12 = LTE 2RX, 0x22 = LTE 4RX, 0x0f = NR 1RX
        (n1 next to n75 on myron's 1315 and 1316, the only 1RX components of the cards read)
  3     (DL carriers << 3) | n
  4     0x10 set on contiguous NR carriers (their resources are lists in 5.65 / 5.66)
  6-7   UL bandwidth, 100 kHz;  8-9  DL bandwidth
  10    UL bandwidth class;  11  DL bandwidth class (1 = A, 3 = C, 4 = D)

10 bytes, SM8975 (OnePlus 16, MPSS.KI.1.0), read off the stock cards of PYB110_16.0 (every card's stock LTE CA and
EN-DC records match their own route rows with these fields at the rates the 12-byte cards do):
  0-1   band * 4, + 2 when the component carries UL (bit 0 and bits 11+ only in tables 190-252, never read here)
  2     RX layers in the low nibble (2 or 4); 0x10 on a component that carries UL; 0x80 on contiguous NR carriers
  3     low two bits 2 on contiguous NR carriers, else 1
  4-5   UL bandwidth, 100 kHz;  6-7  DL bandwidth
  8     technology << 5 (2 LTE, 7 NR) | UL bandwidth class
  9     DL bandwidth class in the low bits

The two layouts never meet in one build: a donor whose descriptors are not the base card's size is refused.
"""
import struct

LEGACY_SIZE = 12
KI_SIZE = 10
SIZES = (LEGACY_SIZE, KI_SIZE)
LTE_TECH = 2
NR_TECH = 7


def descriptor_size(nbytes, count):
    """The descriptor size of a field 6.1 of nbytes holding count descriptors."""
    for size in SIZES:
        if count > 0 and nbytes == count * size:
            return size
    raise ValueError("field 6 table sizes do not match their counts")


def split(data, size):
    return [data[pos:pos + size] for pos in range(0, len(data), size)]


def is_ki(d):
    return len(d) == KI_SIZE


def code(d):
    return struct.unpack_from("<H", d)[0]


def band(d):
    return (code(d) >> 2) & 0x1FF if is_ki(d) else code(d) // 4


def has_ul(d):
    return code(d) % 4 == 2


def tech(d):
    return d[8] >> 5 if is_ki(d) else d[2] & 7


def rx_layers(d):
    return d[2] & 0x0F if is_ki(d) else d[2] >> 3


def mimo(d):
    """The MIMO byte the LTE route signature compares, in the 12-byte layout's terms (0x12 = 2RX, 0x22 = 4RX)."""
    return (rx_layers(d) // 2) << 4 | tech(d) if is_ki(d) else d[2]


def ul_bandwidth(d):
    return struct.unpack_from("<H", d, 4 if is_ki(d) else 6)[0]


def dl_bandwidth(d):
    return struct.unpack_from("<H", d, 6 if is_ki(d) else 8)[0]


def dl_class(d):
    return d[9] & 0x0F if is_ki(d) else d[11]


def ul_class(d):
    return d[8] & 0x1F if is_ki(d) else d[10]


def contiguous_nr(d):
    if tech(d) != NR_TECH:
        return False
    return (d[3] & 3) == 2 if is_ki(d) else bool(d[4] & 0x10)


def at_two_layers(d):
    """The descriptor at 2RX: its 4RX twin with only the RX layers changed (lowered MIMO)."""
    b2 = (d[2] & 0xF0) | 2 if is_ki(d) else 0x12
    return d[:2] + bytes([b2]) + d[3:]


def cmn_path_chains(inner, paths):
    """The device chain of each sig_path: cmn field 1's field 44 up to SM8850, field 42 on SM8975 (43/44 became 41/42)."""
    for number in (44, 42):
        chains = [entry[6] for entry in inner if entry[0] == number]
        if len(chains) == len(paths):
            return chains
    raise ValueError("cmn field 44 does not follow the sig_path list")
