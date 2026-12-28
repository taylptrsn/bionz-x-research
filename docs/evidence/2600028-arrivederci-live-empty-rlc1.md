# E2600028 — `ArrivederciLive.mod` Empty-`RLC1` Trailer Fix (Offline)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** SMOD v2 loader invariant (all bodies); `ArrivederciLive.mod` ships for `ILCE-6400` 2.00 (see [Arrivederci README](../../mods/arri_isp/arrivederci/README.md))
- **Mode:** Offline verification only (no camera run; physical re-test remains open)

## 1. Root Cause

`mods/arri_isp/arrivederci/build_live_wsl.sh` passed `--reloc-layout tools/native_camera/mlv2/reference_layout_ilce6400.txt` to `pack_mod_v2` even though the mod has no static relocations.

- `mods/arri_isp/arrivederci/ArrivederciLive.mod` (`28,856 B`, `flags=0x114` = BUS | ACTION | RELOC) ended with a 12-byte empty `RLC1` trailer (`524c4331 00000000 8bf1c18c`, `nlib=0, nrel=0`), matching the `CaptureTools.mod` rejection in [E2600024](2600024-a7c-capturetools-fix.md).
- `tools/native_camera/mlv2/core.c` `reloc_apply()` rejects `!nlib` with `-1`, so `parse_mod()` logs `scan_bad 444f4d53` and refuses to load the mod.
- `src/a6400/mod_manager/smod.py` `_validate_reloc_table()` accepted `nlib=0`, so the Python integrity gate did not catch it.

## 2. Fix & Offline Verification

- Removed `--reloc-layout ...` from `mods/arri_isp/arrivederci/build_live_wsl.sh` (`SHA-256 cf26c45cb533c34c85462fdff814521aa5f3a4764c8d9be3ad416b47b196b1e6`); future builds emit no `RLC1` trailer.
- The preset header `arrivederci_live_data.h` is produced from external LUTs and is not tracked, so the binary was repaired mechanically from the existing build: dropped the trailing empty 12-byte `RLC1` table and cleared `SMOD_V2_FLAG_RELOC` (`0x4`) in the header flags (`0x114 -> 0x110`). Code bytes, FNV-1a (`0xa9fa344d`), `bss=192`, and lifecycle offset `0x2ee9` are unchanged. Result: `28,844 B`, `flags=0x110` (BUS | ACTION), `has_reloc=False`, SHA-256 `840cf04ce1efae5a50c715da079dde31d0803462bdea64fc2a9632948e5ab157`.
- Tightened `src/a6400/mod_manager/smod.py` `_validate_reloc_table()` to reject `nlib == 0` like `core.c` `reloc_apply()`, and added `test_empty_reloc_trailer_rejected_like_loader` to `tests/test_mod_integrity_ci.py`.
- Audited all 94 tracked `.mod` files: `ArrivederciLive.mod` was the only empty/misaligned `RLC1` trailer (`flags & 4`). After the fix, every tracked `.mod` parses cleanly through `parse_smod` (`test_mod_integrity_ci` 9/9 PASS, `test_camlink` 17/17 PASS, `ci_check --summary` 7/7 PASS).
- Updated `mods/arri_isp/arrivederci/README.md` with the no-`--reloc-layout` build rule and the repaired binary hash.

## 3. Open / Untested

- No physical camera run was performed in this record. The existing `ArrivederciLive.mod` live-UI verification on `ILCE-6400` 2.00 is recorded in the mod README; loading this repaired build on camera remains to be re-checked when the camera is free.
