#!/usr/bin/env python3
"""Decode an f3cap.py capture with the modem's QShrink4 database (qdsp6m.qdb).

  f3decode.py <qdsp6m.qdb> <capture.f3raw> [> out.txt]

qdb layout (as read by fgsect/scat load_qsr4_hash): 64-byte header starting with
b'\\x7fQDB', then zlib text. <Content> lines are hash:ss_mask:ssid:line:file:format,
<MtraceContent> lines are hash:line:level:client:file:tag:format.
Packets: 0x79 ext msg (format string inline), 0x99 QSR4 terse (hash into Content),
0x9D QSH trace (hash into MtraceContent). Others are counted and listed as hex.
"""
import re
import struct
import sys
import time
import zlib
from collections import Counter

FMT = re.compile(r'%([-+ #0]*)(\d+|\*)?(?:\.(\d+))?(hh|h|ll|l|z|j|t)?([diouxXcspn%])')


def cformat(fmt, args):
    args = list(args)

    def rep(m):
        flags, width, prec, _, conv = m.groups()
        if conv == '%':
            return '%'
        if width == '*':
            width = str(args.pop(0)) if args else ''
        if not args:
            return m.group(0)
        v = args.pop(0)
        if conv in 'di':
            v = struct.unpack('<i', struct.pack('<I', v & 0xFFFFFFFF))[0]
            spec = 'd'
        elif conv == 'u':
            spec = 'd'
        elif conv in 'xXo':
            spec = conv
        elif conv == 'c':
            return chr(v & 0xFF) if 32 <= (v & 0xFF) < 127 else '\\x%02x' % (v & 0xFF)
        elif conv == 'p':
            return '0x%08x' % v
        else:  # %s: the pointer value is all the modem sends
            return '<str@0x%08x>' % v
        return ('%' + (flags or '') + (width or '') + ('.' + prec if prec and conv not in 'xX' else '') + spec) % v

    try:
        return FMT.sub(rep, fmt)
    except Exception:
        return fmt + ' ' + repr(args)


def load_qdb(path):
    data = open(path, 'rb').read()
    if data[:4] != b'\x7fQDB':
        raise SystemExit('not a QShrink4 database')
    text = zlib.decompress(data[64:]).decode('utf-8', 'backslashreplace')
    content, mtrace, mode = {}, {}, 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] == '#':
            continue
        if line in ('<Content>', '<MtraceContent>', '<QtraceStrContent>'):
            mode = {'<Content>': 1, '<MtraceContent>': 2, '<QtraceStrContent>': 3}[line]
            continue
        if line.startswith('<\\'):
            mode = 0
            continue
        if mode == 1:
            p = line.split(':', 5)
            if len(p) == 6 and p[0].isdigit():
                content[int(p[0])] = (p[2], p[3], p[4], p[5])          # ssid, line, file, fmt
        elif mode == 2:
            p = line.split(':', 6)
            if len(p) == 7 and p[0].isdigit():
                mtrace[int(p[0])] = (p[3], p[1], p[4], p[5], p[6])     # client, line, file, tag, fmt
    return content, mtrace


def qsr4_args(num_size, extra):
    n, size = num_size >> 4, num_size & 0x0F
    if size == 0 or n == 0:
        return []
    if len(extra) < n * size:
        return None
    if size == 3:
        return [int.from_bytes(extra[i * 3:i * 3 + 3], 'little') for i in range(n)]
    code = {1: 'B', 2: 'H', 4: 'I'}.get(size)
    if not code:
        return None
    return list(struct.unpack_from('<%d%s' % (n, code), extra))


def main():
    content, mtrace = load_qdb(sys.argv[1])
    raw = open(sys.argv[2], 'rb').read()
    pos, stats, unknown = 0, Counter(), Counter()
    while pos + 12 <= len(raw):
        ts, ln = struct.unpack_from('<dI', raw, pos)
        pkt = raw[pos + 12:pos + 12 + ln]
        pos += 12 + ln
        op = pkt[0]
        stats[op] += 1
        t = time.strftime('%H:%M:%S', time.localtime(ts)) + ('%.3f' % (ts % 1))[1:]
        if op == 0x99 and len(pkt) >= 18:
            num_size = pkt[2]
            h = struct.unpack_from('<I', pkt, 12)[0]
            args = qsr4_args(num_size, pkt[18:])
            if h in content:
                ssid, line, fn, fmt = content[h]
                print('%s F3 [%s] %s:%s  %s' % (t, ssid, fn, line, cformat(fmt, args or [])))
            else:
                unknown['qsr4'] += 1
                print('%s F3 ?hash=%d args=%s' % (t, h, args))
        elif op == 0x9D and len(pkt) >= 16:
            h = struct.unpack_from('<I', pkt, 12)[0]
            n = max(pkt[4] - 0x13, 0)
            args = list(struct.unpack_from('<%dI' % min(n, (len(pkt) - 16) // 4), pkt, 16))
            if h in mtrace:
                client, line, fn, tag, fmt = mtrace[h]
                print('%s QSH [%s/%s] %s:%s  %s' % (t, client, tag, fn, line, cformat(fmt, args)))
            else:
                unknown['qsh'] += 1
                print('%s QSH ?hash=%d %s' % (t, h, pkt[:48].hex()))
        elif op == 0x79 and len(pkt) >= 20:
            nargs = pkt[2]
            line, ssid = struct.unpack_from('<HH', pkt, 12)
            args = list(struct.unpack_from('<%dI' % nargs, pkt, 20))
            body = pkt[20 + 4 * nargs:].rstrip(b'\0').split(b'\0')
            fmt = body[0].decode('utf-8', 'backslashreplace')
            fn = body[1].decode('utf-8', 'backslashreplace') if len(body) > 1 else ''
            print('%s EXT [%d] %s:%d  %s' % (t, ssid, fn, line, cformat(fmt, args)))
        else:
            print('%s op=0x%02x %s' % (t, op, pkt[:48].hex()))
    print('# packets', {hex(k): v for k, v in stats.items()}, 'unresolved', dict(unknown), file=sys.stderr)


main()
