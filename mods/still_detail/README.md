# Still Detail (`StillDetail.mod`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) mod that dynamically reads `/usr/sabin/dcv_psf_table_still.bin` on `ON`, verifies its exact `57,848 B` `E0679` layout (`data_off = 248`, `360` zones × `80` `int16_t`), scales every zone kernel with shift-only arithmetic (folding rounding error into centre tap `38`), stages to `/tmp_bt/mods/still_detail/dcv_psf_table_still.bin`, and `MS_BIND` mounts it over `/usr/sabin/dcv_psf_table_still.bin` (**0% CPU cost**).

## Submenu (`SMNU`, 1 Item)

- `Strength`: `Natural 75%` (`3/4`) | `Soft 50%` (`1/2`) | `Subtle 87.5%` (`7/8`)

Logs exact stock size, stock FNV-1a 32, output FNV-1a 32, and mount/umount rc to `/tmp_bt/mods/still_detail.log`.

## Artifact

- File: `mods/still_detail/StillDetail.mod` (`2,900 B`, `code_bytes=2,680`, `bss=32`, `flags=0x20`)
- SHA-256: `4c2af5b585eac9f530af1eb44c76b680f6c64054a465435bdd84afffc80a9c1e`

## Build & Offline Verification

```bash
bash mods/still_detail/build_v2_macos.sh
./venv/bin/python -m unittest mods/still_detail/test_mod_v2_unicorn.py -v
```
