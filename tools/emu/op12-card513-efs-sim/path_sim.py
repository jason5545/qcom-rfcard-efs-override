"""Run the vendor's DLFS path discovery (`dlfs_ext_get_rfs_path_discover`, run address 0xbd874278)
and its caller `dlfs_std_io_init` (0xbd874754) in the emulator, with the EFS item
`/nvm/msf/dmm/dlfs_ext_cust_param` answered by the script.

The script verifies that the EFS file changes the RFS directory used for card files from the firmware
default `/readonly/firmware/image/modem_pr/so` to the content of that EFS file.  Only the EFS users are
stubbed; the path-discovery and init code is the vendor binary.
"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import hashlib, json, os, struct, sys
from pathlib import Path

REPO = _paths.REPO
SCRATCH = _paths.SCRATCH
_paths.setup()
from rsp import Emu, IMAGE, K
from run import Runner

OUT = REPO / 'out/op12-card513-efs-sim'
GLOBAL = 0xc1ec81a8            # global RFS directory buffer written by dlfs_std_io_init
DISCOVER_RUN = 0xbd874278       # dlfs_ext_get_rfs_path_discover (stored = run - K)
INIT_RUN = 0xbd874754           # dlfs_std_io_init


def run_case(content):
    """content: bytes placed in the EFS item, or None when the item does not exist."""
    e = Emu(str(SCRATCH / 'emu/seg'), IMAGE)
    events = []

    def memset(r, regs):
        dst, val, n = regs[0], regs[1], regs[2]
        if dst and n < 0x10000:
            r.e.write(dst, bytes([val & 0xff]) * n)
        return dst

    def efs_stat(r, regs):
        # r0=path, r1=stat buffer; 0 success, negative error
        path = r.e.mem(regs[0], 64).split(b'\0')[0].decode('latin1')
        events.append({'call': 'efs_stat', 'path': path})
        return 0 if content is not None else -1

    def efs_read(r, regs):
        # r0=path, r1=destination buffer; 0 success, negative error
        path = r.e.mem(regs[0], 64).split(b'\0')[0].decode('latin1')
        events.append({'call': 'efs_read', 'path': path, 'dest': hex(regs[1])})
        if content is None:
            return -1
        r.e.write(regs[1], content)
        return 0

    stubs = {
        0xbd328798 - K: ('memset', memset),
        0xbd6cf7e0 - K: ('efs_stat', efs_stat),
        0xbd2b8ea4 - K: ('efs_read', efs_read),
        0xbd32b978 - K: ('log', 0),
        0xbd32cbec - K: ('log', 0),
        0xbd32bab8 - K: ('log', 0),
        0xbd36ed94 - K: ('log', 0),
        0xbd38ed94 - K: ('log', 0),
        0xbd874340 - K: ('cleanup', 0),
    }
    r = Runner(e, stubs, verbose=False)
    buf = 0x52000000
    e.write(buf, b'\0' * 0x200)
    e.write(GLOBAL, b'\0' * 0x200)
    try:
        discover_ret, discover_steps = r.call(DISCOVER_RUN - K, [buf], sp=0x20000000, max_steps=200000)
        discover_path = e.mem(buf, 180).split(b'\0')[0].decode('latin1')
        init_ret, init_steps = r.call(INIT_RUN - K, [], sp=0x20000000, max_steps=200000)
        init_path = e.mem(GLOBAL, 180).split(b'\0')[0].decode('latin1')
        stopped = None
    except Exception as exc:
        discover_ret = discover_steps = init_ret = init_steps = None
        discover_path = e.mem(buf, 180).split(b'\0')[0].decode('latin1')
        init_path = e.mem(GLOBAL, 180).split(b'\0')[0].decode('latin1')
        stopped = str(exc)[:400]
    finally:
        e.close()
    return {
        'content': None if content is None else content.decode('latin1'),
        'dlfs_ext_get_rfs_path_discover': {'return': discover_ret, 'instructions': discover_steps, 'buffer': discover_path},
        'dlfs_std_io_init': {'return': init_ret, 'instructions': init_steps, 'global_rfs_path': init_path},
        'events': events,
        'stopped': stopped,
    }


def main():
    param = (OUT / 'dlfs_ext_cust_param').read_bytes()
    card = OUT / '513_0_0.mbn'
    report = {
        'card': {
            'path': str(card),
            'bytes': card.stat().st_size,
            'sha256': hashlib.sha256(card.read_bytes()).hexdigest(),
            'same_as_513_c': hashlib.sha256(card.read_bytes()).hexdigest() == '08e17c44ca9a10424c4ba61ae0bf3efcf11da5b0ab08919b987a00b4b61c22cd',
        },
        'efs_item': {
            'path': '/nvm/msf/dmm/dlfs_ext_cust_param',
            'bytes': len(param),
            'hex': param.hex(),
            'text': param.decode('latin1'),
            'sha256': hashlib.sha256(param).hexdigest(),
        },
        'cases': {
            'efs_item_present': run_case(param),
            'efs_item_absent_brief': run_case(None),
        },
    }
    (OUT / 'path-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
