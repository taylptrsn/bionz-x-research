# E2600033 — `raw_burst_fusion.py` Shift-Confidence Gate, `--static`, & Real `±2 EV` `.ARW` Bracket

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 (real 14-bit ARW2 captures over USB `0xFFFFC001`) + host-side `tools/research/raw_burst_fusion.py`
- **Receipts (gitignored under `artifacts/tests/`):**
  - `artifacts/tests/a7c-raw-burst/fusion_eval_gated/fusion_report.json`
  - `artifacts/tests/a7c-raw-bracket/capture_receipt.json`
  - `artifacts/tests/a7c-raw-bracket/bracket_eval/fusion_report.json`

## 1. Upgrades to `tools/research/raw_burst_fusion.py`

- Added `estimate_shift_fft_with_conf()` computing peak-to-sidelobe ratio (`PSR = (peak - median) / (1.4826 * MAD + 1e-8)`) and gated `estimate_shift_fft(..., min_shift_conf=6.0)` / `fuse_burst_cfa(..., align=True, min_shift_conf=6.0)` to fall back to `(0, 0)` on low-contrast/flat scenes.
- Added `--static` (tripod mode, `align=False`), `--min-shift-conf`, and `--bracket` (EXIF `exposure_sec` EV offsets -> `fuse_bracket_cfa`).
- Added unit tests `test_low_contrast_flat_burst_falls_back_to_zero_shift` and `test_static_mode_skips_alignment` to `tests/test_raw_burst_fusion.py` (**8/8 PASS** in `0.040 s`).

## 2. Real 8-Frame Burst Re-Evaluation (Shift-Confidence Gate Verified)

On the real `E2600032` low-key indoor burst (`DSC01955..DSC01962.ARW`, `ISO 800`, `1/160 s`, `f/2.5`):
- **All 7 moving frames** had `PSR = 1.201–1.466` (`<< 6.0`) and **cleanly fell back to `[0, 0]`** (eliminating all spurious offsets seen in `E2600032`).
- `N = 1`: `flat_std_med = 0.0001948` (`6.813 dB`), `shadow_std_med = 0.0006061`
- `N = 4`: `flat_std_med = 0.0001020` (**`1.91×`**, `12.418 dB`, `+5.61 dB`), `shadow_std_med = 0.0003246` (**`1.87×`**)
- `N = 8`: `flat_std_med = 0.0000753` (**`2.59×`**, `15.083 dB`, `+8.27 dB`), `shadow_std_med = 0.0002427` (**`2.50×`**)

## 3. Real `±2 EV` Bracket + `1/8000 s` Bias Reference Capture (`--bracket` End-to-End)

Single `PtpLinkSession` (`054C:0D2B`, `pid=162`, `MF 0x500a=1`, `RAW-only 0x5004=16`, shutter via `0xD229`, restored cleanly):
- `bracket_m2ev.arw` (`DSC05032.ARW`, `1/640 s`, `-2.0 EV`, `24,722,176 B`, `dt=1.72 s`)
- `bracket_0ev.arw`  (`DSC05033.ARW`, `1/160 s`, ` 0.0 EV`, `24,722,176 B`, `dt=1.64 s`)
- `bracket_p2ev.arw` (`DSC05034.ARW`, `1/40 s`,  `+2.0 EV`, `24,722,176 B`, `dt=1.66 s`)
- `bias_1_8000s.arw` (`DSC05035.ARW`, `1/8000 s`, uncapped bias reference, `24,722,176 B`, `dt=1.77 s`)
- `--bracket` decoded all 4 frames, computed exact EXIF EV offsets `[-2.0, 0.0, +2.0]`, subtracted the bias frame, and wrote `fusion_report.json` + `preview_bracket.png` (`all_clipped_frac=0.0`).
- **Honest caveat:** The camera was at `ISO 8000` (Auto ISO) and `bias_1_8000s.arw` was uncapped (`mean=5215`, matching the `5200` bracket frames), so subtracting it yielded near-zero mean (`-0.000316`). A future manual-ISO, high-contrast scene with a capped optical dark frame is needed to measure true highlight/shadow DR recovery on real silicon.
