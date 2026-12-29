# E2600046 — `StillsIQ` v2 Live 5 Hz OPD Watcher, Gain-Compensated Hysteresis, and 24 MP `StillDetail` SOOC JPEG A/B (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-29
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`
- **Artifacts:** `mods/stills_iq/StillsIQ.mod` (`3,876 B`, `code_bytes=3,384`, `bss=60`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `dbe2f0f29305db12085742be4856d220f0e7ec5647213cb4239e39c553f04d1f`)

## 1. Summary

Upgraded `mods/stills_iq/StillsIQ.mod` to **v2** with a zero-dependency bare-metal Linux ARM `SYS_clone` (`120`) 5 Hz (`200 ms` `SYS_nanosleep`) background OPD watcher thread + 3-tick (`600 ms`) debounce, and ran hands-free physical verification on Sony `ILCE-7C` FW 2.03 (`M` mode, Silent Shooting verified `PA 0x044B641C == 1`, zero mechanical shutter actuations):

1. **Closed-loop `HCG <-> LCG` gain-step discovery & fix:** The initial live sweep exposed a real silicon feedback oscillation (`w2 = 265,274` in `HCG` ↔ `w2 = 51,612` in `LCG`, **`5.14×` / `~2.36 EV` live OPD gain step**) under symmetric `< 58,352` / `> 116,704` hysteresis. Adding a gain-compensated return threshold **`SIQ_LCG_TO_HCG_W2 = 16,000`** (`16,000 × 5.14 ≈ 82,240 < 116,704`) eliminated oscillation completely.
2. **Zero-oscillation 5 Hz live sweep (`sw_count = 2`):** Hands-free `0x9207` shutter sweep (`DARK → BRIGHT (+2.5 s soak) → DEADBAND (+1.5 s hold) → DARK (+1.5 s) → OFF`) produced **exact byte-verified transitions** across all 3 `IMX410` `Mconv` sites (`PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46`) with `err=00000000` and clean stock restore (`b3 78`, `b3 79`, `b2 79`).
3. **24 MP `6000×4000` `StillDetail` SOOC JPEG A/B:** Hands-free `PtpLinkSession.shoot_and_pull()` (`0x5004 = 3` JPEG Fine, `DualGain = Stock`, `dt = 1.74–1.78 s/shot`) proved **strictly monotonic softening** across `Stock` → `Natural 75%` → `Soft 50%` on every measured metric (`file_size`, `lap_var`, `overshoot_p95`, `flat_y_p20`).

## 2. Offline Verification (`Unicorn 4/4 PASS`)

`./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v`:
- `test_format_and_readme_sha256`: PASS (`SMOD v2`, `flags=0x20`, `bss=60`, `3` submenu items, `ALIGN(8)`, SHA-256 matches `mods/stills_iq/README.md`).
- `test_auto_hcg_lcg_calibrated_and_clean_off_restore`: PASS.
- `test_worker_5hz_debounce_and_hysteresis`: PASS (executes compiled `siq_worker_thread` directly: rejects 1-tick bright glint, resets on deadband, switches `HCG → LCG` on 3rd consecutive bright tick, holds `LCG` across 4 ticks at `w2 = 51,612` simulating the `5.14×` gain drop with `sw_count == 1`, exits cleanly with `worker_running == 0`).
- `test_fails_closed_on_foreign_imx_bytes`: PASS (returns `-1` and does not spawn worker thread).

## 3. Physical Proof A — 5 Hz `Auto (OPD)` Dynamic Shutter Sweep

Camera state: `ILCE-7C` FW 2.03, `PC Remote` (`054C:0D2B`), `M` mode, `ISO 4000`, `PA 0x044B641C == 1` (Silent Shooting ON), `StillsIQ.mod` v2 hot-pushed over `PLU0` (`idx=15`, `AUTO_ON=0`, `DualGain=0 Auto (OPD)`, `ETTR Margin=0 -0.5 EV`, `Still Detail=0 Stock`).

### 3.1 Root-cause observation (v2-rc1 symmetric hysteresis)
Under symmetric `< 58,352` / `> 116,704` thresholds at `1/40 s`:
- `HCG`: `w2 = 0x040c3a` (`265,274 > 116,704`) → switched to `LCG`
- `LCG`: `w2 = 0x00c99c` (`51,612 < 58,352`, ratio **`5.14×`**) → switched back to `HCG` after `600 ms`

### 3.2 Gain-compensated v2 verification (`SIQ_LCG_TO_HCG_W2 = 16,000`)

| Step | Action | Live OPD `max_w2` | `0x037b12b6` (`S1`) | `0x037b1d60` (`S2`) | `0x037b1e46` (`S3`) | Verdict |
| :--- | :--- | ---: | :--- | :--- | :--- | :--- |
| 1 | `ON` dark (`+9` clicks) | `8,277` | `01 23` (HCG) | `01 23` (HCG) | `01 22` (HCG) | Immediate HCG |
| 2 | Bright (`-15` clicks, `+2.5 s` soak) | `442,790` → `54,353` | `00 23` (LCG) | `00 23` (LCG) | `00 22` (LCG) | Auto `HCG→LCG`, **0 oscillation** |
| 3 | Deadband (`0` clicks, `+1.5 s` hold) | `69,650` | `00 23` (LCG) | — | — | Deadband hold |
| 4 | Dark (`+9` clicks, `+1.5 s`) | `8,220` → `40,941` | `01 23` (HCG) | `01 23` (HCG) | `01 22` (HCG) | Auto `LCG→HCG`, **0 oscillation** |
| 5 | `OFF` | — | `b3 78` (Stock) | `b3 79` (Stock) | `b2 79` (Stock) | Byte-exact stock restore |

Exact `/tmp_bt/mods/stills_iq.log` receipt (`ad` field logs `sw_count`):
```text
siq_on  w2=0000207f ev=00000028 dg=00000001 ad=00000000 sd=00000000 err=00000000
siq_sw  w2=0006c1a6 ev=fffffff1 dg=00000002 ad=00000001 sd=00000000 err=00000000
siq_sw  w2=0000201c ev=00000028 dg=00000001 ad=00000002 sd=00000000 err=00000000
siq_off w2=0000afae ev=0000000f dg=00000000 ad=00000002 sd=00000000 err=00000000
```

## 4. Physical Proof B — Full-Res `6000×4000` `StillDetail` SOOC JPEG A/B

Captured hands-free via `PtpLinkSession.shoot_and_pull()` (`0x5004 = 3` JPEG Fine, `M` mode, `1/160 s`, `ISO 4000`, Silent Shooting `PA 0x044B641C == 1`, `DualGain = 1 Stock`, center `2000×2000` luma crop metrics):

| Mode | Camera File | Size (B) | Capture `dt` | `lap_var` (Δ vs Stock) | `overshoot_p95` (Δ) | `flat_y_p20` (Δ) | `y_mad` vs Stock |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Stock` (`OFF`) | `DSC06377.JPG` | `6,578,419` | `1.76 s` | `21.881` (`0.0%`) | `12.598` (`0.0%`) | `1.576` (`0.0%`) | `0.000` |
| `Natural 75%` | `DSC06378.JPG` | `6,490,950` (`-1.33%`) | `1.74 s` | `20.614` (`-5.8%`) | `12.136` (`-3.7%`) | `1.554` (`-1.4%`) | `13.522` |
| `Soft 50%` | `DSC06379.JPG` | `6,433,121` (`-2.21%`) | `1.78 s` | `19.939` (`-8.9%`) | `12.000` (`-4.7%`) | `1.528` (`-3.0%`) | `10.675` |

## 5. Health & Staging Status

- **Camera health:** `pid=162`, `boot_id=ff7fe22c-cc2f-4f11-bc39-551054d8325b` (monotonic `uptime_ms 4,122,210 → 9,723,430`, zero reboots), `plu0_errs=0`, `cmd_drops=0`, `mem_avail_kb=42,376`, `threads=197`. Restored `0x5004 = 16`, `0xD20D = 0x000100a0`, `StillsIQ OFF`.
- **SD card staging note:** Touchless `PC Remote → MSC (054C:0D29) → PC Remote (054C:0D2B)` round-trip succeeded cleanly, but Sony's RTOS did not export the SD LUN to macOS on hot-switched MSC on this boot (`MOUNTED: []`). `StillsIQ.mod` v2 (`3,876 B`, `AUTO_ON=0`, `dbe2f0f2...`) is verified in RAM and committed in `mods/stills_iq/StillsIQ.mod` ready for `/Volumes/Untitled/MODS/STILLSIQ.MOD` staging on the next cold MSC mount.
