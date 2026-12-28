# E2600038 — Look Lab Pure-Rust Multi-Frame RAW Burst & `±EV` Bracket Fusion (`bionz-core`, `bionz-raw`, `bionz-cli`)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Host-side Look Lab (`apps/isp-studio/` Rust workspace), verified on real `ILCE-7C` FW 2.03 14-bit `.ARW` captures
- **Status:** `verified-physical`

## 1. Implementation Summary

Ported the verified linear-Bayer multi-frame fusion pipeline (`tools/research/raw_burst_fusion.py`, `E2600032`–`E2600036`) into Look Lab with **zero new Cargo dependencies**:

- **`crates/bionz-core/src/fusion.rs`:** pure-Rust `split_bayer_rggb`/`merge_bayer_rggb`, `validate_dark_frame`, zero-dependency radix-2 2D FFT phase correlation (`estimate_shift_fft_with_conf` with `min_shift_conf=6.0` PSR fallback), `fuse_burst_cfa` (tile-wise `MAD` ghost rejection), `fuse_bracket_cfa` (inverse-variance linear-light merge with `sat_threshold=0.96`), and `evaluate_cfa_metrics`.
- **`crates/bionz-raw/src/lib.rs`:** added `LinearCfaFrame`, `decode_raw_cfa_linear()` (black-subtracted, white-normalized, un-WB-scaled linear CFA + EXIF `iso` & `exposure_sec`), and `write_linear_rgb16_tiff()` (uncompressed 16-bit LE RGB baseline TIFF).
- **`crates/bionz-cli/src/main.rs`:** added `bionz-cli fuse --mode burst|static|bracket [--dark] [--force-dark] [--min-shift-conf] [--export-tiff] [--report-json] <ARW...>`.

## 2. Automated Verification

- `cargo test -p bionz-core fusion` → **6/6 PASS** (`0.10 s`: `split_merge_roundtrip`, `static_burst_sqrt_n_snr_gain`, `shifted_burst_recovers_exact_shift`, `low_contrast_falls_back_to_zero_shift`, `bracket_recovers_highlights_and_shadows`, `uncapped_dark_frame_errors`).
- `cargo build --release -p bionz-cli` → clean release build (`18.68 s`).

## 3. Real `ILCE-7C` FW 2.03 Hardware Regression Parity (vs Python `E2600033` / `E2600036`)

| Dataset | Metric | Python Reference | Rust `bionz-cli fuse` | Parity |
| :--- | :--- | ---: | ---: | :--- |
| **8-frame burst** (`burst_00..07.arw`, `ISO 800`, `1/160 s`) | `n1` `flat_snr_db` | `6.813 dB` | `5.980 dB` | Crop `6000×4000` vs `6048×4024` |
| **8-frame burst** | `n8` `flat_snr_db` | `15.083 dB` (**`+8.27 dB`**) | `14.249 dB` (**`+8.27 dB`**) | Exact delta match |
| **8-frame burst** | `flat_std` reduction | `2.59×` | `2.59×` | Exact match |
| **8-frame burst** | `shadow_std` reduction | `2.50×` | `2.52×` | Match |
| **8-frame burst** | `shifts_bayer_cells` | all `[0, 0]` | all `[0, 0]` | Exact match (`mean_rej=1.26%`) |
| **`±2 EV` bracket** (`DSC02441..DSC02443.ARW`, `ISO 3200`) | `ev_offsets` | `[-2.0, 0.0, 2.0]` | `[-2.0, 0.0, 2.0]` | Exact match |
| **`±2 EV` bracket** | `flat_snr_db` | `19.390 dB` | **`19.395 dB`** | **`0.005 dB` parity** |
| **`±2 EV` bracket** | `clip_hi_pct` | `0.0000%` | `0.0000%` | Exact match (TIFF exported) |

## 4. Follow-Up

- Wire `bionz-app` multi-file `.ARW` drag-and-drop / "Open Burst / Bracket…" UI action directly into `bionz_core::fusion` → `bionz-gpu` directional demosaic when ready.
