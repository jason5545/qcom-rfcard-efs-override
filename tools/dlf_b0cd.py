#!/usr/bin/env python3
"""Split a logcap.py DLF into 0xB0CD / 0xB826 payload hexdumps (one file per capture round)
for uecapabilityparser -t QLTE / QNR.  dlf_b0cd.py <in.dlf> <out_prefix>
A round starts at a packet whose payload index byte (offset 3) is 0x42 / first packet."""
import struct, sys
from collections import defaultdict

data = open(sys.argv[1], 'rb').read()
prefix = sys.argv[2]
packets = defaultdict(list)
pos = 0
while pos < len(data):
    length, code = struct.unpack_from('<HH', data, pos)
    packets[code].append(data[pos + 12:pos + length])
    pos += length
for code, plist in packets.items():
    rounds, cur = [], []
    for p in plist:
        # B0CD v41: byte 2 = total combos? group by repeating first-packet pattern
        if cur and p[:4] == plist[0][:4]:
            rounds.append(cur); cur = []
        cur.append(p)
    if cur:
        rounds.append(cur)
    for i, r in enumerate(rounds):
        name = f'{prefix}_0x{code:04X}_r{i + 1}.txt'
        with open(name, 'w') as f:
            f.write('# Headerless Qualcomm DIAG log payloads\n\n')
            for p in r:
                f.write('Payload: ' + p.hex() + '\n\n')
        print(name, len(r), 'packets', [len(p) for p in r])
