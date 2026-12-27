"""Run the vendor's card authentication (a98ccf20 -> a967bc78 / secboot_util) in the emulator.

The vendor code runs as it is; only the boundaries outside the emulated environment are supplied:
  * SHA-384 hash calls (a967c860/c940/c9a0/c8e0) are implemented with Python hashlib,
  * ECDSA P-384 verify calls (a968d880) are checked with Python cryptography against the
    same raw X||Y public key, SHA-384 digest and r||s signature the vendor passes,
  * the QFPROM shadow is loaded with the values the stock phone must have (root cert SHA-384
    at 0xb01c8500 in the 7+1 byte layout a98d1db4 reads, fuse bits 0x30 at 0xb01c8604,
    fuse-bound metadata values at 0xb01c8700/04), and chip ID high half 0xa00c at 0xa2ac8000,
  * alloc/log/RTOS hooks are stubbed (same approach as dlfs_dec.py / qdi_run.py).

Stock 513 returns 0x2ecb770 (accepted). The rebuilt 513-c, whose hash table was updated but
whose signature is the old one, fails the final signature check and returns 0xc.

usage: auth_run.py [CARD.mbn ...] [--json out.json]
  (default card: scratch/fw/cn-17.0.0.100/files/image/modem_pr/so/513_0_0.mbn)
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
import struct
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from rsp import K, Emu, IMAGE
from run import Runner, load_qdb

S = str(_paths.SCRATCH)
STOCK_ROOT_HASH = bytes.fromhex(
    '24dc0d1232feb8539eb45488b9455e90d33c4e35b56cb21fb4245cdd8aeecb26'
    '0f176741e728840aaa8b93a37e86af63')
CHIP_ID = 0xa00c          # metadata word +0x10; register 0xa2ac8000 high half
FUSE_FIELD_8700 = 0x51    # metadata word +0x88
FUSE_FIELD_8704 = 0x0     # metadata word +0x8c
V7 = struct.Struct('<16I')
SUCCESS = 0x2ecb770


def parse_hash_segment(blob):
    if blob[:7] != b'\x7fELF\x01\x01\x01':
        raise ValueError('not an ELF32 image')
    phoff, = struct.unpack_from('<I', blob, 28)
    phentsize, phnum = struct.unpack_from('<HH', blob, 42)
    for i in range(phnum):
        p_type, p_offset, _, _, p_filesz, p_memsz, p_flags, _ = struct.unpack_from(
            '<8I', blob, phoff + i * phentsize)
        if p_type == 0 and p_flags & 0x07000000 == 0x02000000:
            return blob[p_offset:p_offset + p_filesz], p_offset, p_filesz, V7.unpack_from(blob, p_offset)
    raise ValueError('hash segment not found')


def split_cert_chain(raw):
    certs, i = [], 0
    while i < len(raw) and raw[i] == 0x30:
        ln = raw[i + 1]
        if ln & 0x80:
            n = ln & 0x7f
            total = 2 + n + int.from_bytes(raw[i + 2:i + 2 + n], 'big')
        else:
            total = 2 + ln
        certs.append(raw[i:i + total])
        i += total
    return certs


def der_item(buf, off):
    """Return (total_length, content_offset) of the DER TLV at off."""
    first = buf[off + 1]
    if first & 0x80:
        n = first & 0x7f
        length = int.from_bytes(buf[off + 2:off + 2 + n], 'big')
        return off + 2 + n + length, off + 2 + n
    return off + 2 + first, off + 2


def cert_tbs(der):
    end, start = der_item(der, 0)
    tbs_end, _ = der_item(der, start)
    return der[start:tbs_end]


def encode_shadow_hash(digest):
    """The layout a98d1db4 reads: 7 bytes of hash, one skipped byte, repeated (55 bytes for 48)."""
    return b''.join(digest[i:i + 7] + b'\xff' for i in range(0, len(digest), 7))


def sha384(data):
    return hashlib.sha384(data).digest()


def run_card(card_path, verbose=True):
    blob = Path(card_path).read_bytes()
    hs, hs_file_off, hs_size, hv = parse_hash_segment(blob)
    if hv[1] != 7 or len(hs) < 0x120:
        raise ValueError('not an MBN v7 hash segment')
    table_off = 64 + hv[3] + hv[4]
    sig_off = table_off + hv[5] + hv[6] + hv[7]
    sig_der = hs[sig_off:sig_off + hv[8]]
    cert_raw = hs[sig_off + hv[8]:sig_off + hv[8] + hv[9]]
    certs = split_cert_chain(cert_raw)
    if len(certs) != 3:
        raise ValueError('expected leaf, intermediate and root certificates')
    leaf, inter, root = certs
    leaf_tbs = cert_tbs(leaf)
    inter_tbs = cert_tbs(inter)
    table_digest = sha384(hs[:0x28] + hs[0x28:table_off + hv[5]])
    expected = {
        sha384(leaf_tbs).hex(): 'leaf certificate TBS (signed by intermediate)',
        sha384(inter_tbs).hex(): 'intermediate certificate TBS (signed by root)',
        table_digest.hex(): 'MBN header + hash table (signed by leaf)',
    }

    e = Emu(S + '/emu/seg', IMAGE)
    # Runner's NATIVE list predates some segments; accept every loaded segment and both CLADE lines.
    segs = json.load(open(S + '/emu/seg/segs.json'))
    import run as runmod
    runmod.NATIVE[:] = [(0xc4490000, 0xc6b32000), (0xc8490000, 0xc97e1400),
                        (0xa8f90000, 0xa9023000), (0xa92c0000, 0xa9d3e000)] + [
        ((va - K) & 0xffffffff, (va + sz - K) & 0xffffffff) for _n, va, sz in segs]

    BUF, CTX, HEAP = 0x52000000, 0x40100000, 0x40300000
    e.write(BUF, hs)
    e.write(CTX, b'\0' * 0x2000)
    e.write(0x20000000 - 0x400, b'\0' * 0x800)
    e.write(0xc445f000 + 0x6518, struct.pack('<I', 1))       # skip the init path of a987f218
    # Fuse shadow values the stock phone has to provide.
    e.write(0xb01c8500, encode_shadow_hash(STOCK_ROOT_HASH))  # root cert SHA-384 in fuse shadow
    e.write(0xb01c8604, struct.pack('<I', 0x30))             # bit4 fuse root hash, bit5 Auth_EN=1
    e.write(0xb01c8700, struct.pack('<I', FUSE_FIELD_8700))
    e.write(0xb01c8704, struct.pack('<I', FUSE_FIELD_8704))
    e.write(0xa2ac8000, struct.pack('<I', CHIP_ID << 16))

    events = []
    verifies = []

    def P(s):
        events.append(s)
        if verbose:
            print(s, flush=True)

    def mymalloc(r, regs):
        n = regs[0] or 1
        p = r.alloc(n)
        r.e.write(p, b'\0' * n)
        return p

    hash_state = {}

    def h_init(r, regs):
        hash_state[regs[0]] = hashlib.sha384()
        return 0

    def h_update(r, regs):
        desc, data, ln = regs[0], regs[1], regs[2]
        hash_state[desc].update(bytes(r.e.mem(data, ln)))
        return 0

    def h_final(r, regs):
        desc, out = regs[0], regs[1]
        digest = hash_state.pop(desc).digest()
        r.e.write(out, digest)
        return 0

    def h_deinit(r, regs):
        hash_state.pop(regs[0], None)
        return 0

    def pyverify(r, regs):
        curve, pubptr, publen, digptr, diglen, sigptr = regs[:6]
        data = bytes(r.e.mem(pubptr, publen))
        digest = bytes(r.e.mem(digptr, diglen))
        sig = bytes(r.e.mem(sigptr, 96))
        ok = False
        try:
            x = int.from_bytes(data[:48], 'big')
            y = int.from_bytes(data[48:96], 'big')
            key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP384R1()).public_key()
            der = utils.encode_dss_signature(int.from_bytes(sig[:48], 'big'),
                                             int.from_bytes(sig[48:96], 'big'))
            key.verify(der, digest, ec.ECDSA(utils.Prehashed(hashes.SHA384())))
            ok = True
        except (InvalidSignature, ValueError):
            pass
        label = expected.get(digest.hex(), 'unknown digest')
        verifies.append({'digest_sha384': digest.hex(), 'what': label, 'ok': ok,
                         'signature_r_s_prefix': sig[:12].hex()})
        P('ECDSA_P384_VERIFY %-48s digest=%s sig=%s -> %s' % (
            label, digest.hex()[:24], sig[:16].hex(), 'OK' if ok else 'FAIL'))
        return 0 if ok else 1

    def memset(r, regs):
        r.e.write(regs[0], bytes([regs[1] & 0xff]) * regs[2])
        return 0

    def qfread(r, regs):
        # a9d327f8 is the raw QFPROM read polled by a967c7f0; the 0x55aa guard accepts 0x00.
        r.e.write(regs[0], b'\0' * regs[1])
        return 0

    def msg(r, regs):
        return 0

    stubs = {
        0xa981e700: ('lock', 0), 0xa981e708: ('unlock', 0),
        0xa9d327f8: ('qfprom_read', qfread),
        0xa98176bc: ('malloc', mymalloc), 0xa97fcdc8: ('pool_malloc', mymalloc),
        0xa981ed94: ('free', 0), 0xa97fd110: ('pool_free', 0),
        0xa981d938: ('digest_size', 0x30),
        0xa97b8798: ('memset', memset),
        0xa98f2040: ('log', 0), 0xa8faaa24: ('emit', 0), 0xa8faaa1c: ('emit', 0),
        0xa98d6aa8: ('log', 0),
        0xa97bb978: ('msg', msg), 0xa97bb980: ('msg', msg),
        0xa97bbb28: ('msg', msg), 0xa97c271c: ('msg', msg),
        0xa967c860: ('hash_init', h_init), 0xa967c940: ('hash_update', h_update),
        0xa967c9a0: ('hash_final', h_final), 0xa967c8e0: ('hash_deinit', h_deinit),
        0xa968d880: ('ecdsa_verify', pyverify),
    }
    r = Runner(e, stubs, heap=HEAP, verbose=False)
    try:
        try:
            ret, steps = r.call(0xa98ccf20, [CTX, BUF, len(hs), 3, 0x3e, 0],
                                sp=0x20000000, max_steps=60000)
        except RuntimeError as ex:
            P('STOPPED: ' + str(ex)[:400])
            ret, steps = None, None
    finally:
        e.close()
    P('%s: ret=%s (%s), %s steps, hash segment file offset %#x size %d, v7 header %s' % (
        Path(card_path).name, hex(ret) if ret is not None else None,
        'ACCEPTED' if ret == SUCCESS else 'rejected', steps, hs_file_off, hs_size,
        [hex(x) for x in hv[:16]]))
    return {'card': str(card_path), 'sha256': hashlib.sha256(blob).hexdigest(),
            'hash_segment_offset': hs_file_off, 'hash_segment_size': hs_size,
            'hash_values': [hex(x) for x in hv], 'verifies': verifies,
            'ret': ret, 'accepted': ret == SUCCESS, 'steps': steps}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    json_path = None
    if '--json' in sys.argv:
        json_path = sys.argv[sys.argv.index('--json') + 1]
        args = [a for a in args if a != json_path]
    if not args:
        args = [S + '/fw/cn-17.0.0.100/files/image/modem_pr/so/513_0_0.mbn']
    load_qdb(S + '/work/qdb-cn.txt')
    results = [run_card(a) for a in args]
    if json_path:
        Path(json_path).write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
