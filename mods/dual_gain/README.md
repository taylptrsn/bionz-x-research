# Dual Gain (`DualGain.mod`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`) mod controlling the `IMX410` Dual Conversion Gain (`Mconv`: HCG vs LCG) across three 2-byte Thumb-2 sites in `av-cam.bin` (single 4 KiB physical page `0x037b1000`, `PA = VA - 0x60000000`):

- `SetReadZ` `VA 0x637b12b6` (`PA 0x037b12b6`): stock `b3 78` (`ldrb r3, [r6, #2]`) -> `01 23` (`Force HCG`) / `00 23` (`Force LCG`)
- `SetRead`  `VA 0x637b1d60` (`PA 0x037b1d60`): stock `b3 79` (`ldrb r3, [r6, #6]`) -> `01 23` (`Force HCG`) / `00 23` (`Force LCG`)
- `SetRead`  `VA 0x637b1e46` (`PA 0x037b1e46`): stock `b2 79` (`ldrb r2, [r6, #6]`) -> `01 22` (`Force HCG`) / `00 22` (`Force LCG`)

Downstream `IMX410` registers driven by these sites (`E2600034`, `E2600036`): `0x05E1`, `0x05A6`/`0x05F7` (`0x2a` HCG vs `0x29` LCG), `0x05A8`/`0x05F8`, `0x041F` (`0x1d`/`0x0e`, `0x23`/`0x1b`), `0x05E2` (OR `0x01`/`0x02`), and `[r4+0x17]` bit 3.

## Artifact

- File: `mods/dual_gain/DualGain.mod` (`1,132 B`, `code_bytes=912`, `bss=32`, `flags=0x20`)
- SHA-256: `0c866e8533590d38aa9bbf90f368bf1a1872db39cd3bb08ca6879bed903ffbb5`

## Build & Offline Verification

```bash
bash mods/dual_gain/build_v2_macos.sh
./venv/bin/python -m unittest mods/dual_gain/test_mod_v2_unicorn.py -v
```
