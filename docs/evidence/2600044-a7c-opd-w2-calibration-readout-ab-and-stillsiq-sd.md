# E2600044 — Physical `OPD w2` Calibration (`233,408 ± 1.5%`), Silent `cRAW` `Readout` A/B, and Calibrated `STILLSIQ.MOD` Staging (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`

## 1. Summary

Completed the physical calibration and A/B proofs via SD-card captures (`DSC04240..DSC04245.ARW`, pulled touchlessly over MSC `054C:0D29`, Silent Shooting verified `PA 0x044B641C == 1` for `DSC04242..DSC04245`):

1. **Physical `OPD w2` Saturation Calibration (`±1.5%` repeatability):**
   - Replaced the uncalibrated `65,535` placeholder (which was **3.56× / ~1.83 stops too low**) with the physically measured linear ratio `max_w2 / raw_p999`:

| File | Setting | `ISO` | `exp_s` | `raw_p999` | Live `opd_max_w2` | Implied `w2 @ 1.0` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `DSC04240.ARW` | `Stock` (`iAUTO`) | `3200` | `0.00625` | `0.25808` | `60,662` | **`235,050`** |
| `DSC04243.ARW` | `Force 1H1H` (Silent) | `4000` | `0.00625` | `0.32058` | `75,474` | **`235,426`** |
| `DSC04244.ARW` | `StillDet 75%` (Silent) | `4000` | `0.00625` | `0.33445` | `75,907` | **`226,963`** |
| `DSC04245.ARW` | `StillDet 50%` (Silent) | `4000` | `0.00625` | `0.32210` | `76,077` | **`236,193`** |

   - **Calibrated constants installed in `StillsIQ.mod`:** `SIQ_CEIL_00_EV = 233408`, `SIQ_CEIL_M05_EV = 165044`, `SIQ_CEIL_M10_EV = 116704`, hysteresis `SIQ_HCG_MAX_W2 = 58352` (`>= 2.0 EV` headroom → `HCG`) / `SIQ_LCG_MIN_W2 = 116704` (`< 1.0 EV` headroom → `LCG`).
   - *(Note: `DSC04242.ARW` implied `173,198` because its pre-shot `w2=58,100` was logged immediately after rotating from `iAUTO` to `M` before the next VD settled.)*

2. **Honest Silent `cRAW` `Readout` (`ADnum`) A/B — Pruned from `StillsIQ.mod`:**

| File | Setting | `ISO` | `mean` | `flat_std` | `shdw_std` | `mod4_pct` | `uniq_cc` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `DSC04242.ARW` | `Force 1H2H` (`ADnum=2`) | `4000` | `0.04164` | `0.001442` | `0.003202` | `[54.29, 0.0, 45.71, 0.0]` | `756` |
| `DSC04243.ARW` | `Force 1H1H` (`ADnum=1`) | `4000` | `0.04139` | `0.001476` | `0.003243` | `[54.51, 0.0, 45.49, 0.0]` | `839` |
| `DSC04244.ARW` | `Auto (Stock)` | `4000` | `0.04163` | `0.001431` | `0.003166` | `[54.23, 0.0, 45.77, 0.0]` | `804` |

   - All three produced identical `[~54.3%, 0.0%, ~45.7%, 0.0%]` LSB distribution and noise floor within `~2%` shot-to-shot variance. Per project fidelity discipline, the unverified `Readout` submenu item was **pruned** from `StillsIQ.mod`.

3. **Embedded `1616×1080` ARW Preview `StillDetail` Check (`ISO 4000`, `1/160 s`):**
   - `Stock` (`DSC04243`): `364,272 B`, `mean_y=84.146`, `lap_var=11.7265`, `ov_p95=7.0`, `flat_std_p20=4.9177`.
   - `Natural 75%` (`DSC04244`): `363,122 B`, `mean_y=84.344`, `lap_var=12.0137`, `ov_p95=7.0`, `flat_std_p20=5.0824`.
   - `Soft 50%` (`DSC04245`): `362,136 B` (`-0.6%`), `mean_y=84.090`, `lap_var=11.6202` (`-0.9%`), `ov_p95=7.0`, `flat_std_p20=5.0094`.
   - *(Full-resolution `6000×4000` SOOC JPEG chart A/B remains an optional future check since embedded previews are downsampled.)*

## 2. Rebuilt & SD-Staged Artifact

- **File:** `mods/stills_iq/StillsIQ.mod` (`3,116 B`, `code_bytes=2,624`, `bss=36`, `flags=0x20` `SMNU`, `submenu_items=3`, `hooks=0`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`)
- **SHA-256:** **`1f8795a0b8da782f196ea6138f9f25df598b7e0a2a0a380bb91b383e551b3974`**
- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`3/3 PASS`** in `0.007 s` (tests calibrated `58,352` / `116,704` thresholds, hysteresis deadband, clean 3-site restore, and foreign-byte fail-closed guard).
- **SD card staging:** Copied bit-exact to `/Volumes/Untitled/MODS/STILLSIQ.MOD` (`3,116 B`, `flags=0x20`, `AUTO_ON=0`, zero `._*` AppleDouble files).
