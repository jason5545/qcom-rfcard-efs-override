"""Scratch: load the real OnePlus 12 EFS dump into the mocked DIAG EFS2 modem, then write
the rebuilt card and the path file through tools/efs_rw.py and read them back."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, re, json, hashlib, importlib.util
from pathlib import Path
efs_root, card, sim = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
spec = importlib.util.spec_from_file_location('sim', sim); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
from efs_rw import stat, sync, write_file
files = {}
for p in efs_root.rglob('*'):
    if p.is_file():
        rel = '/' + str(p.relative_to(efs_root))
        files[re.sub(r'__[0-9A-F]{4}_[0-9A-F]$', '', rel)] = p.read_bytes()
before = sum(map(len, files.values()))
modem = m.MockEfs(dict(files))
payload = card.read_bytes()
plan = {'/dlfs/513_0_0.mbn': payload, '/nvm/msf/dmm/dlfs_ext_cust_param': b'/readwrite/so'}
out = {'efs_files_loaded': len(files), 'efs_bytes_before': before, 'writes': {}}
for path, data in plan.items():
    assert path not in files, path + ' already exists in the dump'
    n0 = modem.operations.count(m.EFS2_DIAG_WRITE)
    write_file(modem, path, data)
    assert modem.read_file(path) == data
    err, mode, size = stat(modem, path); assert err == 0 and size == len(data)
    out['writes'][path] = {'bytes': len(data), 'chunks': modem.operations.count(m.EFS2_DIAG_WRITE) - n0,
                          'readback_sha256': hashlib.sha256(modem.read_file(path)).hexdigest()}
assert sync(modem, use_adb=False)
reboot = m.MockEfs(modem.persisted)
for path, data in plan.items(): assert reboot.read_file(path) == data
untouched = all(reboot.files[k] == v for k, v in files.items())
out.update(efs_bytes_after=sum(map(len, reboot.files.values())), other_files_unchanged=untouched,
           survives_mock_reboot=True)
print(json.dumps(out, indent=1))
