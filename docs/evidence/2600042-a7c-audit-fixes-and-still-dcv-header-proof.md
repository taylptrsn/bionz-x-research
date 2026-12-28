# E2600042 — Audit Fixes (`defect_map` ADU Floor, `AutoIQ` `√2`/VD-Atomic Read) & Physical `StillDetail` Header Proof (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical` (`StillDetail` header & `sd_hdr` receipt), `verified-offline` (`defect_map` ADU floor, `AutoIQ` math/VD-atomic fix)

## 1. Summary

Follow-up verification audit closing concrete code/math gaps found after `E2600040`/`E2600041`:

1. **Look Lab `detect_defect_pixels_from_dark()` ADU floor bug fixed:**
   - Previously, `mad = max(MAD * 1.4826, 1e-6)` allowed quantized 14-bit dark frames with `MAD == 0` to flag normal 1–2 ADU read noise (`1 ADU ≈ 6.3e-5 >> 8e-6`) as defects.
   - Added physical 14-bit ADU floor `min_abs_dev = 3.0 / 15871.0` (~3 ADU) in both `apps/isp-studio/crates/bionz-core/src/fusion.rs` (`detect_defect_pixels_from_dark_with_floor`) and `tools/research/raw_burst_fusion.py`, plus regression tests proving `MAD == 0` + 1-ADU noise yields **0** false positives while a 20-ADU hot pixel is still detected.
   - Tests: `bionz-core fusion::tests` **`9/9 PASS`** (`0.10 s`), `tests/test_raw_burst_fusion.py` **`13/13 PASS`** (`0.063 s`).
2. **`StillDetail.mod` physical `ILCE-7C` FW 2.03 header layout proven on silicon:**
   - Added `sd_log_hdr()` to `mods/still_detail/still_detail.c`, rebuilt (`2,900 B`, `code_bytes=2,680`, `bss=32`, SHA-256 `4c2af5b585eac9f530af1eb44c76b680f6c64054a465435bdd84afffc80a9c1e`), hot-pushed over `PLU0`, and read physical `/usr/sabin/dcv_psf_table_still.bin` header + zone-0 kernel:
     ```text
     sd_hdr id=IMX157 z=00050004 k=000b0007 st=00000640 c38=00000a54 l37=fffffd64
     sd_on  sz=0000e1f8 sfnv=550a9864 ofnv=d7175f64 c=00000000 rc=00000000
     ```
   - Confirms exact `E0679` layout match on physical `ILCE-7C` FW 2.03: zone grid `(5, 4)` (`20` zones), kernel `(11, 7)` (`77` active taps), block stride `1,600` (`0x640`), centre tap `[38] = +2,644` (`0x0a54`), negative lobe `[37] = -668` (`0xfffffd64`).
3. **`AutoIQ.mod` math & VD-atomic fixes:**
   - Fixed `√2` half-step approximation in `aiq_headroom_ev10()` (`v + (((v >> 2) * 424u) >> 8)` = `1.4140625 × v`, error `< 0.0002 EV`), added `-0.5 EV` negative rounding, and added 3-attempt VD-atomic double-read of active OPD slot `idx` in `aiq_read_opd()`.
   - Rebuilt (`1,796 B`, `code_bytes=1,440`, `bss=32`, SHA-256 `3b055045f063045a3d9821f85bddbbfaa3a1b249d016b054effb09ab24f55c1c`).
   - All 3 mod Unicorn suites pass: `mods/still_detail`, `mods/auto_iq`, `mods/readout_14b` (**`9/9 PASS`** in `0.034 s`).
4. **Honest open physical captures (not faked):**
   - Silent Shooting confirmed `ON` (`PA 0x044B641C == 1`), live OPD sampled (`idx=1 max_w2=31,350 mean_w2=8,819.0` in dim `1/200 s F2.5 ISO 5000` scene), and camera left healthy (`pid=162`, `uptime_ms=16721860`, `plu0_errs=0`, `cmd_drops=0`, `mem_avail_kb=29376`, all test mods restored `OFF`, `E-Shutter Speed ON`).
   - Paired shutter pulls returned `0x2009` (`0xFFFFC001` empty; `0xD2C1`/`0xD2C2` stayed `current=2` in PC Remote during this session), so three physical pixel proofs remain open:
     - `AutoIQ.mod`: clipped-highlight ARW2 sweep to replace the uncalibrated `AIQ_CEIL_00_EV = 65535` constant and `16384`/`32768` hysteresis thresholds.
     - `Readout14b.mod`: Silent-shutter `.ARW` `raw % 4` LSB/shadow-noise A/B confirming `ADnum = 2` (`14-bit 1H2H`) vs `1` (`12-bit 1H1H`) on `IMX410`.
     - `StillDetail.mod`: paired SOOC JPEG `lap_var`/overshoot/`flat_y_std` A/B (`OFF` vs `Natural 75%` vs `Soft 50%`).
