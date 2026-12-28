# E2600032 — Real `ILCE-7C` 14-Bit `.ARW` Burst Capture & Host-Side Multi-Frame RAW Fusion Prototype

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 (real `.ARW` burst over USB `0xFFFFC001`) + host-side Python/NumPy prototype (`tools/research/raw_burst_fusion.py`, zero `rawpy`/`scipy` dependency)
- **Receipts (gitignored under `artifacts/tests/a7c-raw-burst/`):**
  - `artifacts/tests/a7c-raw-burst/capture_receipt.json`
  - `artifacts/tests/a7c-raw-burst/fusion_eval/fusion_report.json`
  - `artifacts/tests/a7c-raw-burst/fusion_eval/preview_n{1,4,8}.png`

## 1. Real 8-Frame `.ARW` Burst Capture (`ILCE-7C` FW 2.03, USB `0xFFFFC001`)

Single `PtpLinkSession` (`054C:0D2B`, `pid=162`, temporary `MF 0x500a=1` + RAW-only `0x5004=16`, restored cleanly afterward):
- Captured **8/8** consecutive 14-bit ARW2 frames (`DSC01955.ARW`–`DSC01962.ARW` → `burst_00.arw`–`burst_07.arw`, `24,636,160 B` each, `1.60–1.69 s/frame`, zero drops).
- Decoded 8/8 cleanly via `tools.research.arw_linearity_check` (no `rawpy` required): `6048×4024`, `compression=32767` (ARW2), `bps=14`, `black=512.0`, `white=16383.0`, `ISO 800`, `1/160 s`, `f/2.5`, `sony_curve=(8000, 10400, 12900, 14100)`, frame means `596.95–597.44`.

## 2. Host-Side Prototype & Synthetic Positive Controls

- Added `tools/research/raw_burst_fusion.py` (`load_linear_cfa`, `split_bayer_rggb`, `merge_bayer_rggb`, regularized FFT phase correlation `estimate_shift_fft`, `fuse_burst_cfa`, `fuse_bracket_cfa`, `evaluate_cfa_metrics`, `demosaic_preview_srgb`, CLI).
- Added `tests/test_raw_burst_fusion.py` (**6/6 PASS** in `0.036 s`):
  - `split/merge` RGGB phase roundtrip.
  - Static 4-frame / 8-frame bursts matching `√N` noise reduction.
  - Shifted burst (`dy=+4, dx=-6` Bayer cells) — caught and fixed unweighted phase-correlation shot-noise sensitivity by adding `0.05 * max(|cross|)` regularization.
  - Moving-object burst with tile motion rejection (`mean_rejected_frac > 0`, reference patch preserved).
  - `±2 EV` linear-light exposure bracket recovering clipped highlights from `-2 EV` and reducing shadow noise via `+2 EV`.

## 3. Real `ILCE-7C` 14-Bit Burst Evaluation (`1` vs `4` vs `8` Frames)

Command: `./venv/bin/python -m tools.research.raw_burst_fusion --inputs artifacts/tests/a7c-raw-burst/burst_0*.arw --out-dir artifacts/tests/a7c-raw-burst/fusion_eval --subsets 1 4 8 --preview`

| Frames | `flat_std_med` | Reduction vs `N=1` | Ideal `√N` | `flat_snr_db` | `shadow_std_med` | Shadow Gain |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `N = 1` | `0.0001948` | `1.00×` | `1.00×` | `6.813 dB` | `0.0006061` | `1.00×` |
| `N = 4` | `0.0001007` | **`1.93×`** | `2.00×` | **`13.076 dB` (`+6.26 dB`)** | `0.0003226` | **`1.88×`** |
| `N = 8` | `0.0000729` | **`2.67×`** | `2.83×` | **`15.868 dB` (`+9.06 dB` ≈ +1.5 stops)** | `0.0002372` | **`2.56×`** |

## 4. Honest Finding & Follow-Up

- Because this indoor capture was very low-key (`mean=0.00647`, `std=0.00515`), `estimate_shift_fft` locked onto spurious offsets (e.g. `[32, 7]`, `[-18, -1]`) in the 512×512 center crop, triggering `23.2–27.3%` tile rejection even on a stationary camera.
- Follow-up: add a shift-confidence gate (or `--static` tripod mode) and test with a higher-contrast handheld burst, moving-object burst, and real `±2 EV` exposure bracket + dark frame.
