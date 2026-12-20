import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib
import json
import struct
import sys
from pathlib import Path

REPO = _paths.REPO
sys.path.insert(0, str(REPO / 'tools'))
from legacy_lte_ca import LegacyCard, PHDR, align
from legacy_radio_resource import LegacyCardRoutes

SCRATCH = _paths.SCRATCH
SOURCE = Path(str(_paths.RESEARCH) + '/modem-cn.img')
STOCK = SCRATCH / 'fw/cn-17.0.0.100/files/image/modem_pr/so/513_0_0.mbn'
OUT = REPO / 'out/op12-card513-flash-sim'
B7A_NOUL = bytes.fromhex('1d 08 04 00 80 01 20 04 00 00 00 00')
B3A_NOUL2 = bytes.fromhex('0d 08 04 00 00 01 20 84 00 00 00 00')
ROUTE = ((4, 4), (45, 39), (104, 32))
VARIANTS = {
    'a': ([('B7A', B7A_NOUL)], [
        ('B3A+B7A+n78A', [30, 56, 12], 0x33, 24, 2, 1),
        ('B3A+B7A+n78A', [51, 33, 12], 0x33, 24, 2, 1),
    ]),
    'b': ([], [
        ('B3A+B7A+n78A', [51, 33, 12], 0x33, 24, 2, 1),
    ]),
    'c': ([('B3A', B3A_NOUL2)], [
        ('B3A+B7A+n78A', [56, 33, 12], 0x33, 24, 2, 1),
    ]),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def row(groups, flags, mask, subset, third):
    return (struct.pack('<12H', *(groups + [0xffff] + [0] * (11 - len(groups))))
            + struct.pack('<HHIII', flags, len(groups), mask, subset, third))


def rebuild(variant):
    card = LegacyCard(STOCK)
    assert card.hashes_valid()
    assert card.rebuild(card.records)[0] == card.blob
    descriptor = card._one_symbol('_lte_nr5g_combos_info_table_sub_cap_high')
    combos_symbol = card._one_symbol('_lte_nr5g_info_per_band_sub_cap_high')
    groups_symbol = card._one_symbol('_NR_band_group_table_high')
    descriptor_offset = card.va_to_offset(descriptor['value'], descriptor['size'])
    count, combos_va, groups_va = struct.unpack_from('<3I', card.blob, descriptor_offset)
    group_count = struct.unpack_from('<I', card.blob, descriptor_offset + 0x5c)[0]
    assert (count, group_count) == (40, 56)
    assert combos_va == combos_symbol['value'] and combos_symbol['size'] == count * 40
    assert groups_va == groups_symbol['value'] and groups_symbol['size'] == group_count * 12
    assert struct.unpack_from('<I', card.blob, descriptor_offset + 0x4c)[0] == count
    assert struct.unpack_from('<I', card.blob, descriptor_offset + 0x60)[0] == group_count
    combos_offset = card.va_to_offset(combos_va, count * 40)
    groups_offset = card.va_to_offset(groups_va, group_count * 12)
    combos = [card.blob[combos_offset + i * 40:combos_offset + (i + 1) * 40] for i in range(count)]
    groups = [card.blob[groups_offset + i * 12:groups_offset + (i + 1) * 12] for i in range(group_count)]
    new_groups, new_rows = VARIANTS[variant]
    groups += [raw for _, raw in new_groups]
    for name, indices, flags, mask, subset, third in new_rows:
        assert all(index < len(groups) for index in indices)
        combos.append(row(indices, flags, mask, subset, third))
    assert len(combos) == 40 + len(new_rows)

    final_loads = [p for p in card.loads if p['values'][1] + p['values'][4] == len(card.blob)]
    assert len(final_loads) == 1
    final = final_loads[0]
    values = list(final['values'])
    cursor = values[2] + values[5]
    allocations = []
    if new_groups:
        cursor = align(cursor, 8)
        allocations.append(('groups', cursor, b''.join(groups)))
        cursor += len(groups) * 12
    cursor = align(cursor, 8)
    allocations.append(('combos', cursor, b''.join(combos)))
    cursor += len(combos) * 40
    route_symbol = None
    if variant == 'c':
        route_symbol = card._one_symbol('_lte_nr5g_3cc_pll_sel_search_key_entries_sub_cap_high')
        route_count_symbol = card._one_symbol('_lte_nr5g_3cc_pll_sel_search_key_entries_sub_cap_high_num')
        entries_symbol = card._one_symbol('_pll_sel_lte_nr5g_entries_tbl_sub_cap_high')
        route_offset = card.va_to_offset(route_symbol['value'], route_symbol['size'])
        route_count_offset = card.va_to_offset(route_count_symbol['value'], 4)
        entries_offset = card.va_to_offset(entries_symbol['value'], entries_symbol['size'])
        assert route_symbol['size'] == 4 * 14
        assert struct.unpack_from('<I', card.blob, route_count_offset)[0] == 4
        assert struct.unpack_from('<I', card.blob, entries_offset + 0x10)[0] == 4
        assert struct.unpack_from('<I', card.blob, entries_offset + 0x14)[0] == route_symbol['value']
        routes = card.blob[route_offset:route_offset + route_symbol['size']]
        routes += struct.pack('<7H', *(value for pair in ROUTE for value in pair), 0x1fff)
        cursor = align(cursor, 8)
        allocations.append(('routes', cursor, routes))
        cursor += len(routes)
    for kind, va, data in allocations:
        for symbol in card.symbols:
            if (symbol['shndx'] and symbol['size']
                    and va < symbol['value'] + symbol['size']
                    and symbol['value'] < va + len(data)):
                raise ValueError(f'{kind} overlaps {symbol["name"]}')

    output = bytearray(card.blob)
    layout = {}
    for kind, va, data in allocations:
        offset = values[1] + va - values[2]
        output.extend(bytes(offset - len(output)))
        output.extend(data)
        layout[kind] = {'va': hex(va), 'file_offset': hex(offset), 'bytes': len(data)}
        if kind == 'groups':
            struct.pack_into('<I', output, descriptor_offset + 8, va)
            struct.pack_into('<II', output, descriptor_offset + 0x5c, len(groups), len(groups))
        elif kind == 'combos':
            struct.pack_into('<I', output, descriptor_offset, len(combos))
            struct.pack_into('<I', output, descriptor_offset + 4, va)
            struct.pack_into('<I', output, descriptor_offset + 0x4c, len(combos))
            struct.pack_into('<I', output, combos_symbol['offset'] + 4, va)
            struct.pack_into('<I', output, combos_symbol['offset'] + 8, len(data))
        if kind == 'routes':
            struct.pack_into('<I', output, route_count_offset, 5)
            struct.pack_into('<I', output, entries_offset + 0x10, 5)
            struct.pack_into('<I', output, entries_offset + 0x14, va)
            struct.pack_into('<I', output, route_symbol['offset'] + 4, va)
            struct.pack_into('<I', output, route_symbol['offset'] + 8, len(data))
    values[4] = values[5] = cursor - values[2]
    PHDR.pack_into(output, final['header_offset'], *values)
    final['values'] = tuple(values)
    for index, digest in enumerate(card.expected_hashes(output, card.phdrs)):
        start = card.hash_table_offset + index * 48
        output[start:start + 48] = digest
    rebuilt = bytes(output)
    path = OUT / f'513-{variant}.mbn'
    path.write_bytes(rebuilt)

    checked = LegacyCard(path)
    assert checked.hashes_valid() and checked.count == 84 and checked.bg_count == 207
    new_count, new_combos_va, new_groups_va = struct.unpack_from('<3I', rebuilt, descriptor_offset)
    assert new_count == len(combos)
    assert rebuilt[checked.va_to_offset(new_combos_va, len(combos) * 40):][:len(combos) * 40] == b''.join(combos)
    if new_groups:
        assert rebuilt[checked.va_to_offset(new_groups_va, len(groups) * 12):][:len(groups) * 12] == b''.join(groups)
    else:
        assert new_groups_va == groups_va
    nrca_name = card.name + '_nr5g_combos_info_table_sub_cap_high'
    nrca_matches = [s for s in card.symbols if s['name'] == nrca_name]
    assert len(nrca_matches) == 1
    nrca_descriptor = nrca_matches[0]
    nrca_offset = card.va_to_offset(nrca_descriptor['value'], nrca_descriptor['size'])
    assert struct.unpack_from('<I', rebuilt, nrca_offset)[0] == 37
    assert struct.unpack_from('<I', rebuilt, nrca_offset + 8)[0] == groups_va
    route_report = None
    if variant == 'c':
        route_card = LegacyCardRoutes(path)
        parsed_routes = route_card.routes('lte_nr5g_3cc')
        assert len(parsed_routes) == 5 and parsed_routes[-1] == (list(ROUTE), 0x1fff)
        assert not route_card.problems(list(ROUTE))
        assert not route_card.unbacked_pairs(list(ROUTE))
        route_report = {
            'table': 'lte_nr5g_3cc',
            'rows_before': 4,
            'rows_after': len(parsed_routes),
            'added_pairs': ROUTE,
            'flags': 0x1fff,
            'resource_problems': route_card.problems(list(ROUTE)),
            'unbacked_pairs': route_card.unbacked_pairs(list(ROUTE)),
        }
    trailer_start = card.hash_table_offset + len(card.phdrs) * 48
    trailer_end = card.hash_offset + card.hash_phdr['values'][4]
    assert rebuilt[trailer_start:trailer_end] == card.blob[trailer_start:trailer_end]
    return path, {
        'variant': variant,
        'sha256': sha(rebuilt),
        'bytes': len(rebuilt),
        'lte_ca_rows': checked.count,
        'nr_ca_rows': 37,
        'endc_rows_before': count,
        'endc_rows_after': len(combos),
        'shared_band_groups_before': group_count,
        'endc_band_groups_after': len(groups),
        'nr_ca_still_uses_original_band_groups': True,
        'layout': layout,
        'final_load_filesz': values[4],
        'final_load_memsz': values[5],
        'hashes_verified': True,
        'signature_bytes_preserved': card.hash_values[8],
        'certificate_chain_bytes_preserved': card.hash_values[9],
        'signature_regenerated': False,
        'route': route_report,
    }


def fat_info(blob):
    bps, spc, reserved, nfats, root_entries, total16 = struct.unpack_from('<HBHBHH', blob, 11)
    fatsz = struct.unpack_from('<H', blob, 22)[0] or struct.unpack_from('<I', blob, 36)[0]
    total = total16 or struct.unpack_from('<I', blob, 32)[0]
    root_sectors = (root_entries * 32 + bps - 1) // bps
    first_data = reserved + nfats * fatsz + root_sectors
    return bps, spc, reserved, fatsz, first_data, total * bps


def cluster_offset(info, cluster):
    bps, spc, _, _, first_data, _ = info
    return (first_data + (cluster - 2) * spc) * bps


def fat_chain(blob, info, start):
    bps, _, reserved, _, _, _ = info
    chain = []
    current = start
    while current < 0xfff8:
        assert current >= 2 and current not in chain
        chain.append(current)
        current = struct.unpack_from('<H', blob, reserved * bps + current * 2)[0]
    return chain


def read_chain(blob, info, chain, size):
    data = b''.join(blob[cluster_offset(info, c):cluster_offset(info, c) + info[0] * info[1]] for c in chain)
    return data[:size]


def flash(card_path):
    source = SOURCE.read_bytes()
    card = card_path.read_bytes()
    assert sha(source) == 'f2b887decd5d3c07cf25ed0ec9d4d18e553206d2624e9598b43d2e00ec2bc439'
    info = fat_info(source)
    hits = []
    for pos in range(0, len(source) - 32, 4):
        if (source[pos + 11] == 0x20
                and struct.unpack_from('<H', source, pos + 26)[0] == 2825
                and struct.unpack_from('<I', source, pos + 28)[0] == 397972):
            hits.append(pos)
    assert len(hits) == 1
    entry = hits[0]
    chain = fat_chain(source, info, 2825)
    assert chain == list(range(2825, 2850))
    assert read_chain(source, info, chain, 397972) == STOCK.read_bytes()
    capacity = len(chain) * info[0] * info[1]
    assert len(card) <= capacity
    modified = bytearray(source)
    start = cluster_offset(info, chain[0])
    modified[start:start + len(card)] = card
    struct.pack_into('<I', modified, entry + 28, len(card))
    output = OUT / 'modem-513-c.img'
    output.write_bytes(modified)
    extracted = read_chain(modified, info, chain, len(card))
    assert extracted == card
    checked = LegacyCard(card_path)
    assert checked.hashes_valid()
    changed = [i for i, (a, b) in enumerate(zip(source, modified)) if a != b]
    assert all(start <= i < start + len(card) or entry + 28 <= i < entry + 32 for i in changed)
    assert modified[start + len(card):start + capacity] == source[start + len(card):start + capacity]
    return output, {
        'source_partition_sha256': sha(source),
        'modified_partition_sha256': sha(modified),
        'partition_bytes': len(modified),
        'fat_type': 16,
        'bytes_per_sector': info[0],
        'sectors_per_cluster': info[1],
        'directory_entry_offset': hex(entry),
        'first_cluster': chain[0],
        'chain': chain,
        'cluster_capacity_bytes': capacity,
        'stock_card_bytes': 397972,
        'rebuilt_card_bytes': len(card),
        'slack_bytes_remaining': capacity - len(card),
        'cluster_chain_changed': False,
        'other_files_moved': False,
        'changed_bytes': len(changed),
        'extracted_card_equals_rebuilt_card': extracted == card,
        'extracted_card_sha256': sha(extracted),
        'bpb_filesystem_bytes': info[-1],
        'ota_byte_count_preserved': len(source) == len(modified),
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    assert sha(STOCK.read_bytes()) == '61e744417c8609566d1b509cea660a5591af03526dbabf2b62db94e3a02ba498'
    cards = {}
    for variant in VARIANTS:
        path, report = rebuild(variant)
        cards[variant] = {'path': str(path), **report}
    image, flash_report = flash(OUT / '513-c.mbn')
    bad = bytearray((OUT / '513-c.mbn').read_bytes())
    bad[0x39840] ^= 1
    (OUT / '513-c-bad-hash-control.mbn').write_bytes(bad)
    assert not LegacyCard(OUT / '513-c-bad-hash-control.mbn').hashes_valid()
    report = {
        'source': {
            'firmware': 'PJD110_17.0.0.100(CN01)',
            'stock_card': str(STOCK),
            'stock_card_sha256': sha(STOCK.read_bytes()),
            'modem_partition': str(SOURCE),
        },
        'cards': cards,
        'flash_simulation': {'path': str(image), **flash_report},
        'negative_control': {
            'path': str(OUT / '513-c-bad-hash-control.mbn'),
            'change': 'one bit in the original EN-DC array, without rebuilding hashes',
            'hashes_verified': False,
        },
        'scope': 'Offline card rebuild and FAT16 in-place replacement. No phone was written. Authentication is tested separately from segment hashes.',
    }
    (OUT / 'build-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
