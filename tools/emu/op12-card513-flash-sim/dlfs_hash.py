import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
import struct
import sys
from pathlib import Path

REPO = _paths.REPO
SCRATCH = _paths.SCRATCH
_paths.setup()
from rsp import K, Emu, IMAGE, SP, LR, PC
from run import Runner, load_qdb

OUT = REPO / 'out/op12-card513-flash-sim'
sys.path.insert(0, str(REPO / 'tools'))
from legacy_lte_ca import LegacyCard

BUF = 0x56000000
DIGEST = 0x56100000
CONTEXT = 0x56200000


def stored(run_address):
    return run_address - K


def case(path, label):
    card = LegacyCard(path)
    phdr = card.loads[-1]
    values = phdr['values']
    offset, size = values[1], values[4]
    data = card.blob[offset:offset + size]
    expected = card.blob[card.hash_table_offset + phdr['index'] * 48:card.hash_table_offset + (phdr['index'] + 1) * 48]
    actual = hashlib.sha384(data).digest()
    e = Emu(str(SCRATCH / 'emu/seg'), IMAGE)
    events = []
    try:
        def init(r, regs):
            events.append(('hash init', [hex(x) for x in regs]))
            e.write(regs[0], struct.pack('<I', CONTEXT))
            return 0

        def update(r, regs):
            events.append(('hash update', [hex(x) for x in regs]))
            return 0

        def final(r, regs):
            events.append(('hash final', [hex(x) for x in regs]))
            e.write(regs[4], actual)
            return 0

        def cleanup(r, regs):
            events.append(('hash cleanup', [hex(x) for x in regs]))
            return 0

        def compare(r, regs):
            left = e.mem(regs[0], regs[2])
            right = e.mem(regs[1], regs[2])
            result = 0 if left == right else 1
            events.append(('digest compare', {'bytes': regs[2], 'equal': not result}))
            return result

        stubs = {
            stored(0xbd425d40): ('hash init', init),
            stored(0xbd4260a0): ('hash update', update),
            stored(0xbd4260b0): ('hash final', final),
            stored(0xbd425d48): ('hash cleanup', cleanup),
            stored(0xbd3716d0): ('digest compare', compare),
            stored(0xbd32bab0): ('msg', 0),
            stored(0xbd32bab8): ('msg', 0),
            stored(0xbd32b980): ('msg', 0),
            stored(0xbd32b978): ('msg', 0),
            stored(0xbd32bb28): ('msg', 0),
            stored(0xbd32cbe4): ('msg', 0),
        }
        r = Runner(e, stubs, verbose=False)
        e.write(BUF, data)
        e.write(DIGEST, expected)
        try:
            ret, steps = r.call(stored(0xbd6c8b78), [BUF, size, DIGEST, 48, 23], sp=0x20000000, max_steps=20000)
            stopped = 'returned to caller'
        except RuntimeError as exc:
            ret, steps, stopped = None, None, str(exc)[:800]
        messages = [m[0][1].strip() for m in r.msgs]
        result = {
            'case': label,
            'card': str(path),
            'segment_index': phdr['index'],
            'segment_bytes': size,
            'python_sha384_matches_stored_digest': actual == expected,
            'return': ret,
            'instructions': steps,
            'stopped_at': stopped,
            'events': events,
            'messages': messages,
        }
        print(json.dumps(result, indent=2), flush=True)
        return result
    finally:
        e.close()


def main():
    load_qdb(str(SCRATCH / 'work/qdb-cn.txt'))
    stock = SCRATCH / 'fw/cn-17.0.0.100/files/image/modem_pr/so/513_0_0.mbn'
    results = [
        case(stock, 'stock 513, unchanged final LOAD'),
        case(OUT / '513-c.mbn', 'rebuilt 513-c, extended final LOAD'),
        case(OUT / '513-c-bad-hash-control.mbn', 'one-bit corruption, stale digest'),
    ]
    assert all(result['return'] == 1 and result['python_sha384_matches_stored_digest'] for result in results[:2])
    assert results[2]['return'] is None and not results[2]['python_sha384_matches_stored_digest']
    assert any("hash doesn't match" in message for message in results[2]['messages'])
    (OUT / 'dlfs-hash-report.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
