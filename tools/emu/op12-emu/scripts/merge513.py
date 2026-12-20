"""Scratch: merge donor LTE CA records into base 513, rewriting the donor's UL QAM index
to the base card's value for the same (ul_class, ul_ant). Uses tools/legacy_lte_ca.py."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json, hashlib, struct
sys.path.insert(0, sys.argv[1])
import legacy_lte_ca as L
base = L.LegacyCard(sys.argv[2]); donor = L.LegacyCard(sys.argv[3]); out = sys.argv[4]
targets = [L.normalize_target(t) for t in sys.argv[5:]]
assert base.rebuild(base.records)[0] == base.blob and donor.rebuild(donor.records)[0] == donor.blob
bq = L.qam_indexes(base.records)
def remap(rec):
    r = bytearray(rec)
    for i in range(L.MAX_COMPONENTS):
        pos = 2 + i * L.COMPONENT_SIZE
        band, _, _, ulc, ula, q = struct.unpack_from('<HBBBBB', r, pos)
        if band and ulc:
            if (ulc, ula) not in bq: return None      # base has no UL of this kind
            r[pos + 6] = bq[(ulc, ula)]
    return bytes(r)
orig = donor.records
remapped = [remap(r) for r in orig]
dropped = sum(r is None for r in remapped)
donor.records = [r for r in remapped if r is not None]
selected, target_rows = L.merge_records(base, donor, targets, not targets)
def ok(rec):
    for i in range(L.MAX_COMPONENTS):
        part = struct.unpack_from('<HBBBBB', rec, 2 + i * L.COMPONENT_SIZE)
        if part[0]:
            try: L.component_route_signature(part)
            except ValueError: return False
    return True
unsupported = sum(not ok(r) for r in selected)
selected = [r for r in selected if ok(r)]
accepted, extra_bg, rows = L.plan_resources(base, donor, selected, True)
final_records = base.records + accepted; final_bg = base.bg_descriptors + extra_bg
rebuilt, layout = base.rebuild(final_records, final_bg)
open(out, 'wb').write(rebuilt)
chk = L.LegacyCard(out)
assert chk.records == final_records and chk.bg_descriptors == final_bg and chk.hashes_valid()
print(json.dumps({'base': base.name, 'donor': donor.name, 'donor_records_dropped_no_base_ul': dropped,
  'selected': len(selected), 'skipped_class_b_or_8rx': unsupported, 'added': len(accepted),
  'skipped_missing_resources': sum(r['status'] == 'skipped' for r in rows),
  'lte_ca': [base.count, chk.count], 'bg_infos': [base.bg_count, chk.bg_count],
  'size': [len(base.blob), len(rebuilt)], 'sha256': hashlib.sha256(rebuilt).hexdigest(),
  'hashes_valid': chk.hashes_valid(), 'added_keys_sample': [L.record_key(r) for r in accepted][:12]}, indent=1))
