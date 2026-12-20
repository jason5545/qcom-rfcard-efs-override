# tools/emu: emulator runs and offline simulations

The scripts behind the emulator and simulation results in `docs/findings.md`. Until 2026-12-20 they were kept only under `out/` and in temporary folders; the findings named them by those paths (`out/op12-emu/emu5/`, `emu/cardsel.py`, …). Each folder here keeps the name it had under `out/`, so `out/X/y.py` is now `tools/emu/X/y.py`.

Only the scripts are here. No firmware, decoded image, card file, EFS file or run output is in the repository.

## Layout

| Folder | What it holds |
| --- | --- |
| `op12-emu/emu`, `emu5`, `emu6` | OnePlus 12 (SM8650) modem functions run in `qemu-system-hexagon` through its gdb stub: `rsp.py` (launcher and minimal gdb client), `run.py`, then one script per run. `emu5` and `emu6` are the later rounds of the findings |
| `op12-emu/analysis` | Card-table reading and candidate building used by the emulator runs (`lib.py`) |
| `op12-emu/clade` | CLADE decoding of the modem image (`clade_op12.py`) and two probes |
| `op12-emu/fwtools` | Fetch, list and compare PJD110 firmware versions |
| `op12-emu/scripts`, `op12-emu/op13` | Early helpers (route merge, capability and radio-resource sims, ELF building) |
| `op12-research` | Earlier OnePlus 12 simulations (MDB flash, NV 28874, NR EFS strings) and disassembly cross-reference helpers |
| `op12-card513-flash-sim`, `op12-card516-flash-sim` | Rebuilt card 513 / 516 in the modem image: build, validation, DLFS hash, route check |
| `op12-card513-efs-sim` | The EFS directory redirect that loads a card from the writable RFS directory |
| `op12-nr-efs-sim` | `cap_band_combo_v2` / `cap_prune` model against card 513 |
| `9560`, `9560-gsm-tx`, `second-instance-test` | OnePlus 13 (card 0542) 28A / 28B sub-band simulations and builds |

## Where the data is

`_paths.py` sets every input and output location. Each script that needs one starts with a line that finds `_paths.py` and imports it; the emulator scripts also call `_paths.setup()`, which puts `tools/` and the emulator folders on `sys.path`, because those scripts were written in one flat folder and import each other by name.

| Variable | Default | Contents |
| --- | --- | --- |
| `OP12_SCRATCH` | `out/op12-scratch` | `emu/seg/` (modem segments at their virtual addresses), `emu/nr_rrc_efs_registry.json`, `clade/`, `work/qdb-cn.txt` (QShrink strings), `fw/<version>/` (unpacked firmware), `modem-cn/`, `efs/`, `out2/` (emulator outputs), `graft/` |
| `OP12_RESEARCH` | `out/op12-research` | `modem-cn.img`, `modem-full.elf`, `card513-parsed/`, `card513.s`, and the public clones below |
| `OP13_RES` | `~/Documents/OnePlus13-RES-解析-20261214` | OnePlus 13 working folder read by `9560-gsm-tx` and `second-instance-test` |
| `OP12_HIGH`, `OP12_LOW` | `out/op12-emu/clade/op12-{high,low}.bin` | Decoded CLADE high and low-priority lines (`rsp.py`) |

The firmware is the public PJD110 17.0.0.100 full OTA (modem build 02491 .299) unless a script says otherwise; `fwtools/fw_fetch.py` reads the public packages.

## Requirements

- `qemu-system-hexagon` from upstream QEMU. The runs in the findings used Homebrew `qemu` 11.1.3 (machine `V66G_1024`).
- Python 3. Scripts that import `tools/efs_rw.py` or `tools/efs_tool.py` need QCSuper, as the main README says (use its venv).
- Public repositories, cloned into `OP12_RESEARCH` at these commits:
  - [AlecDusheck/qualcomm-clade2](https://github.com/AlecDusheck/qualcomm-clade2) `7e15042` (MIT): `clade/probe1.py`, `clade/probe2.py`, `op12-research/check_clade_decode.py`
  - [Bartixxx32/OnePlus-antirollchecker](https://github.com/Bartixxx32/OnePlus-antirollchecker) `a3af856`, as `arb/`: `fwtools/fw_fetch.py`, `fwtools/list_versions.py`, `op12-research/extract_partition.py`
  - [jason-akw/qcom-rfcard-mbn-parser](https://github.com/jason-akw/qcom-rfcard-mbn-parser) `3401412`: `legacy_rfcard_parser.py` wrote the card tables that `emu/cardsel.py`, `fwtools/fw_compare.py` and `op12-nr-efs-sim` read
- `clade_op12.py` follows [CUB3D/CLADE_rs](https://github.com/CUB3D/CLADE_rs) `5d51045` (Unlicense) for the low-line container and qualcomm-clade2 for the dictionary stream.
- `llvm-objdump` with Hexagon support for the two scripts that disassemble (`clade/probe2.py`, `scripts/mkelf.py`).

## Checked after the move (2026-12-20)

Run from the new paths and compared with the outputs kept under `out/`:

- `op12-card513-efs-sim/path_sim.py`: `path-report.json`, `path-sim.txt` byte for byte.
- `op12-card513-flash-sim/simulate.py`, `validate.py`, `dlfs_hash.py`, `route_verify.py`: every card, image and report byte for byte, except the input paths recorded in `build-report.json` and `dlfs-hash-report.json`.
- `op12-emu/emu/pos_run.py 513` (run from another working directory): byte for byte. `pos_run.py 516`: the same apart from the elapsed seconds on one line.
- `op12-emu/emu/rr_stock.py <card 516> lte_nr5g_3cc 8` (vendor parser and search, through `analysis/lib.py`): byte for byte with `out2/stock516.txt`.
- `9560/simulate.py` and `op12-nr-efs-sim/simulate.py`: every output byte for byte.
- All 140 scripts compile.

The other scripts were moved with the same path rules but not run again.
