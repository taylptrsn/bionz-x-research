# E2600041 — Remaining Tier 1 & 2 Stills IQ Items: `StillDetail.mod`, Look Lab Flat-Field/Defect Calibration, and `Readout14b.mod` (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical` (`StillDetail.mod`, `Readout14b.mod`), `verified-offline` (Look Lab flat-field & defect calibration)

## 1. Summary

Completes the remaining 3 Tier 1 & Tier 2 stills IQ items on `ILCE-7C` FW 2.03:

1. **`mods/still_detail/StillDetail.mod` (Tier 1, zero embedded table, 0% CPU):**
   - Dynamically reads `/usr/sabin/dcv_psf_table_still.bin` on `ON`, verifies its exact `57,848 B` (`0xe1f8`) `E0679` layout (`data_off = 248`, `360` zones × `80` `int16_t`), scales every zone kernel with shift-only arithmetic (`Natural 75% = 3/4`, `Soft 50% = 1/2`, `Subtle 87.5% = 7/8`, rounding folded into centre tap `38`), stages to `/tmp_bt/mods/still_detail/dcv_psf_table_still.bin`, and `MS_BIND` mounts it over `/usr/sabin/dcv_psf_table_still.bin`.
   - **Artifact:** `2,340 B` (`code_bytes=2,120`, `bss=32`, `flags=0x20` `SMNU`), SHA-256 `5bbe045580c205ed88886fcbdf2a5bfcecf96c33258fed5722f5e51c83e4990b`, Unicorn `3/3 PASS` (`0.021 s`).
2. **Look Lab Master Calibration — Flat-Field Normalization & Defect/Hot-Pixel Repair (Tier 1, zero new Cargo deps):**
   - Added `CalibrationStats`, `normalize_flat_field_cfa()`, `apply_flat_field_cfa()`, `detect_defect_pixels_from_dark()`, and `repair_defect_pixels_cfa()` (same-phase 8-neighbor Bayer median) in `apps/isp-studio/crates/bionz-core/src/fusion.rs` (`8/8 PASS` in `0.10 s`), wired `--flat`, `--defect-sigma`, and `--no-defect-repair` into `bionz-cli fuse` (`cargo check -p bionz-cli` OK).
   - Added matching Python implementation + CLI flags in `tools/research/raw_burst_fusion.py` (`tests/test_raw_burst_fusion.py` `12/12 PASS` in `0.111 s`).
3. **`mods/readout_14b/Readout14b.mod` (Tier 2, `IMX410` `ADnum` `1H2H`/`1H1H`):**
   - Mapped `ADnum` in `ILCE-7C` FW 2.03 `av-cam.bin` `C_ImagerCtrl_IMX410::SetRead`: single 2-byte Thumb-2 site `VA 0x637b1e4e` (`PA 0x037b1e4e`, `b2 7a` `ldrb r2, [r6, #0xa]` → `[r4+0x17]` bits `[7:5]`, ctx pre `c3 03` / post `6f f3`; does not overlap `DualGain.mod`). Also logged at `0x637b1eea` (`IMG:N:SetRead`) and `0x637b1f18` (`IMG:S:SetRead`).
   - **Artifact:** `1,076 B` (`code_bytes=856`, `bss=16`, `flags=0x20` `SMNU`), SHA-256 `66fddf3a33647b8d3bdb4eb095f3373b3e54dff74498a223ca5e9380ed88a080`, Unicorn `3/3 PASS` (`0.005 s`).

## 2. Physical `ILCE-7C` FW 2.03 Verification (`PLU0`)

### `StillDetail.mod` (`idx=24`, `mod_count=24`)

Hot-push: `1054696521 OK reload_queued (loaded:Still Detail)`. Live `/tmp_bt/mods/still_detail.log` (`350/350 B`):

```text
sd_on  sz=0000e1f8 sfnv=550a9864 ofnv=d7175f64 c=00000000 rc=00000000
sd_cfg sz=0000e1f8 sfnv=550a9864 ofnv=fd661434 c=00000001 rc=00000000
sd_cfg sz=0000e1f8 sfnv=550a9864 ofnv=0c717664 c=00000002 rc=00000000
sd_cfg sz=0000e1f8 sfnv=550a9864 ofnv=d7175f64 c=00000000 rc=00000000
sd_off sz=0000e1f8 sfnv=550a9864 ofnv=d7175f64 c=00000000 rc=00000000
```

Confirms physical `ILCE-7C` FW 2.03 `/usr/sabin/dcv_psf_table_still.bin` is **`57,848 B`** (`0x0000e1f8`) with stock FNV-1a 32 **`0x550a9864`**, producing distinct verified scaled tables (`75%` `0xd7175f64`, `50%` `0xfd661434`, `87.5%` `0x0c717664`) and clean `MS_BIND` mount / `MNT_DETACH` (`rc=00000000`).

### `Readout14b.mod` (`idx=20`, `mod_count=25`)

Hot-push: `1054761121 OK reload_queued (loaded:Readout 14b)`. Byte-exact `phys-peek 0x037b1e4c 6 1 --go-ahead`:

| State | Bytes @ `PA 0x037b1e4c` | `readout_14b.log` |
| :--- | :--- | :--- |
| `ON` (`Force 1H2H (14b)`) | `c303 0222 6ff3` | `r14_on  c=0000 hw=2202 err=00000000` |
| `mod-set 20 0 2` (`Force 1H1H (12b)`) | `c303 0122 6ff3` | `r14_cfg c=0002 hw=2201 err=00000000` |
| `mod-set 20 0 1` (`Auto (Stock)`) | `c303 b27a 6ff3` | `r14_cfg c=0001 hw=7ab2 err=00000000` |
| `mod-set 20 0 0` (`Force 1H2H (14b)`) | `c303 0222 6ff3` | `r14_cfg c=0000 hw=2202 err=00000000` |
| `OFF` (Restored) | `c303 b27a 6ff3` | `r14_off c=0001 hw=7ab2 err=00000000` |

### Health & Cleanup

- `pid=162`, monotonic `uptime_ms 15451760 -> 15517300`, `plu0_errs=0`, `cmd_drops=0`, `threads=198`, `mem_avail_kb=29388`, zero crashes.
- Camera left clean in PC Remote (`054C:0D2B`) with `Still Detail` and `Readout 14b` both `OFF` and stock table/bytes restored.

## 3. Open Follow-Ups

- Paired physical SOOC JPEG MTF/flat-noise A/B shots with `StillDetail.mod` `OFF` vs `Natural 75%` / `Soft 50%`.
- Paired physical Silent/Bulb 14-bit vs 12-bit `.ARW` shadow-histogram/readout-time comparison with `Readout14b.mod` `Force 1H2H` vs `Force 1H1H`.
