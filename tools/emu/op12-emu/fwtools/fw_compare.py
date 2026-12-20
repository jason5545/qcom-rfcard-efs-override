#!/usr/bin/env python3
"""Compare the stock cards of several PJD110 modem images (as fw_fetch.py + the public legacy_rfcard_parser left them).

usage: fw_compare.py <fw dir> <repo dir> <out.json>
For every version: the modem build string of the binary, the label in ver_info.txt, and per card the EN-DC and NR-CA
tables as sets of content records (combination resolved to the raw bytes of its band groups plus its own flag bytes, so
that a renumbering of band groups does not count as a change), and the LTE CA table of the repo's own reader.
"""
import sys, json, re, hashlib, subprocess, collections
from pathlib import Path
fw, repo, outp = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(repo / 'tools'))
from legacy_lte_ca import LegacyCard, lte_expression, simple_lte
def vkey(p): return [int(x) for x in p.name[3:].split('.')]
vers = sorted([p for p in fw.iterdir() if p.is_dir() and p.name.startswith('cn-')], key=vkey)
def strings(b, key):
    m = re.search(key + rb'=([ -~]+)', b); return m.group(1).decode() if m else None
import struct
def table(path, mbn):
    """Combination records with every index resolved the way the modem's accessor 0xc4998a9c does it: band-group
    indices to the 12 raw bytes of the group, the words at +0x1c and +0x20 to the 32-byte (256-bit) entry of the array
    at descriptor +0x10 (count at +0xc), the word at +0x24 to the 16-byte entry of the array at descriptor +0x14.
    The 32-byte array holds the same entries in a different order from build to build."""
    if not path.exists(): return None
    j = json.load(open(path)); bg = {g['group_index']: g for g in j['band_groups']}
    d = j['descriptor']; img = mbn.read_bytes(); off = d['file_offset']; delta = off - d['virtual_address']
    w = struct.unpack_from('<27I', img, off); masks = [img[w[4] + delta + i * 32:][:32].hex() for i in range(w[3])]
    recs = []
    for c in j['combinations']:
        raw = bytes.fromhex(c['raw_hex'].replace(' ', ''))
        groups = tuple(bg[i]['raw_hex'] for i in c['group_indices'])
        m1, m2, w3 = struct.unpack_from('<III', raw, 0x1c)
        recs.append({'name': c['combination_with_classes'], 'src': c['combination_source_order_with_classes'],
                     'tail': raw[24:28].hex() + '|' + (masks[m1] if m1 < len(masks) else 'idx%d' % m1) + '|' + (masks[m2] if m2 < len(masks) else 'idx%d' % m2) + '|' + img[w[5] + delta + w3 * 16:][:16].hex(),
                     'rawtail': raw[24:].hex(), 'groups': groups})
    return recs, bytes(img[off + 40:off + 72]).hex(), [r_ for r_ in masks]
def content(recs): return sorted((r['src'], r['tail'], r['groups']) for r in recs)
def digest(recs): return hashlib.sha256(json.dumps(content(recs)).encode()).hexdigest()[:12]
def is_target(name):
    parts = re.split(r'[+_]', name.replace('DC_', ''))
    bands = set(re.match(r'([Bn]\d+)', p).group(1) for p in parts if re.match(r'[Bn]\d+', p))
    return {'B3', 'B7', 'n78'} <= bands
out = {'versions': []}
for v in vers:
    b13 = (v / 'files/image/modem.b13').read_bytes(); vi = json.load(open(v / 'files/verinfo/ver_info.txt')); src = json.load(open(v / 'source.json'))
    e = {'dir': v.name, 'version': src['version'], 'ota_version': src['ota_version'], 'modem_partition_sha256': src['modem_partition_sha256'],
         'binary_build': strings(b13, rb'QC_IMAGE_VERSION_STRING'), 'oem_uuid': strings(b13, rb'OEM_IMAGE_UUID_STRING'),
         'ver_info_modem': vi['Image_Build_IDs']['modem'], 'ver_info_time': vi['Metabuild_Info']['Time_Stamp'], 'cards': {}}
    for mbn in sorted((v / 'files/image/modem_pr/so').glob('*.mbn')):
        stem = mbn.stem; c = {'sha256': hashlib.sha256(mbn.read_bytes()).hexdigest(), 'bytes': mbn.stat().st_size}
        fam = re.findall(rb'aa\d{3}[a-z0-9_]*', mbn.read_bytes()); c['family'] = sorted(set(x.decode() for x in fam))[:3]
        for kind in ('endc', 'nrca'):
            t = table(v / 'parsed' / f'{stem}_rf_{kind}.json', mbn)
            if t is None: c[kind] = None; continue
            t, dh, masks = t
            c[kind] = {'count': len(t), 'digest': digest(t), 'ordered_digest': hashlib.sha256(json.dumps([(r['src'], r['tail'], r['groups']) for r in t]).encode()).hexdigest()[:12],
                       'raw_digest': hashlib.sha256(json.dumps([(r['src'], r['rawtail'], r['groups']) for r in t]).encode()).hexdigest()[:12],
                       'descriptor_hash': dh, 'names': [r['name'] for r in t], 'targets': [r['name'] for r in t if is_target(r['name'])], '_recs': t}
        try:
            lc = LegacyCard(mbn); exprs = [lte_expression(r) for r in lc.records]
            c['lte'] = {'count': len(exprs), 'keys': len(set(simple_lte(x) for x in exprs)), 'digest': hashlib.sha256(json.dumps(sorted(exprs)).encode()).hexdigest()[:12],
                        'has_7A_3A': sum(1 for x in exprs if simple_lte(x) in ('7A-3A', '3A-7A')), 'hashes_verified': lc.summary()['hashes_verified'], 'card': lc.summary()['card']}
        except Exception as ex:
            c['lte'] = {'count': None, 'keys': None, 'digest': 'fail:' + type(ex).__name__, 'has_7A_3A': None, 'hashes_verified': None, 'card': None}
        c['lte_raw'] = c['lte']['digest']
        e['cards'][stem] = c
    out['versions'].append(e)
# report
V = out['versions']
print('version | binary build | ver_info.txt label | cards')
for e in V: print(f"{e['version']} | {e['binary_build']} | {e['ver_info_modem']} | {len(e['cards'])}")
print()
cards = sorted(set(k for e in V for k in e['cards']))
print('Per card over the %d versions: distinct values of (file hash) / (EN-DC raw records) / (EN-DC with the mask index resolved, same order) / (NR-CA raw) / (NR-CA resolved) / (LTE CA expressions)' % len(V))
print('card | name | files | EN-DC rec | EN-DC raw | EN-DC resolved | NR-CA rec | NR-CA raw | NR-CA resolved | LTE rec | LTE | EN-DC rows with B3,B7,n78 | LTE 7A-3A rows | hashes ok')
for k in cards:
    row = [e['cards'].get(k) for e in V]
    ds = lambda kind, f: len(set(r[kind][f] if r and r[kind] else '-' for r in row))
    cnt = lambda kind: '/'.join(sorted(set(str(r[kind]['count']) for r in row if r and r[kind]))) or '-'
    tg = sorted(set(len(r['endc']['targets']) for r in row if r and r['endc']))
    print(f"{k} | {row[-1]['lte']['card']} | {len(set(r['sha256'] for r in row))} | {cnt('endc')} | {ds('endc','raw_digest')} | {ds('endc','ordered_digest')} | {cnt('nrca')} | {ds('nrca','raw_digest')} | {ds('nrca','ordered_digest')} | {cnt('lte')} | {ds('lte','digest')} | {tg} | {sorted(set(r['lte']['has_7A_3A'] for r in row))} | {sorted(set(str(r['lte']['hashes_verified']) for r in row))}")
print()
for k in ('510_0_0', '511_0_0', '512_0_0', '513_0_0', '516_0_0'):
    print('==', k)
    for e in V:
        c = e['cards'][k]
        print(f"  {e['version']}: file {c['sha256'][:12]} {c['bytes']} B; EN-DC {c['endc']['count']} raw {c['endc']['raw_digest']} resolved {c['endc']['ordered_digest']}; NR-CA {c['nrca']['count']} raw {c['nrca']['raw_digest']} resolved {c['nrca']['ordered_digest']}; LTE {c['lte']['count']} {c['lte']['digest']}")
print()
c = V[-1]['cards']
for k in cards:
    if c[k]['endc'] and c[k]['endc']['targets']: print(k, 'EN-DC rows with B3, B7 and n78:', c[k]['endc']['targets'])
for e in V:
    for c in e['cards'].values():
        for kind in ('endc', 'nrca'):
            if c[kind]: c[kind].pop('_recs')
json.dump(out, open(outp, 'w'), indent=1)
