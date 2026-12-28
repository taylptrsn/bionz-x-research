# Readout 14-bit (`Readout14b.mod`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`) mod controlling the `IMX410` `ADnum` (`1H1H` vs `1H2H`) field consumed by `C_ImagerCtrl_IMX410::SetRead` at a single 2-byte Thumb-2 site on physical page `0x037b1000` (`PA = VA - 0x60000000`, does **not** overlap `DualGain.mod`'s sites `0x2b6`/`0xd60`/`0xe46`):

- `SetRead VA 0x637b1e4e` (`PA 0x037b1e4e`):
  - Stock: `b2 7a` (`ldrb r2, [r6, #0xa]` → `[r4+0x17]` bits `[7:5]`)
  - Context guard: pre `c3 03`, post `6f f3`
  - `Force 1H2H (14b)`: `02 22` (`movs r2, #2`)
  - `Force 1H1H (12b)`: `01 22` (`movs r2, #1`)

## Submenu (`SMNU`, 1 Item)

- `Readout Mode`: `Force 1H2H (14b)` | `Auto (Stock)` | `Force 1H1H (12b)`

Diagnostics log: `/tmp_bt/mods/readout_14b.log`.

## Artifact

- File: `mods/readout_14b/Readout14b.mod` (`1,076 B`, `code_bytes=856`, `bss=16`, `flags=0x20`)
- SHA-256: `66fddf3a33647b8d3bdb4eb095f3373b3e54dff74498a223ca5e9380ed88a080`

## Build & Offline Verification

```bash
bash mods/readout_14b/build_v2_macos.sh
./venv/bin/python -m unittest mods/readout_14b/test_mod_v2_unicorn.py -v
```
