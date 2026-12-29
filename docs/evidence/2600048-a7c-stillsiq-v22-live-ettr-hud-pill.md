# E2600048 — `StillsIQ.mod` v2.2 Live On-Screen ETTR + Gain HUD Pill (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-29`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`5,492 B`, `code_bytes=4,864`, `bss=76`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `7773c8551ab9e5d36bba563b4c8d6c0201c6d42f2d86848b54644b9a0dd77ded`)

## 1. Summary

Added **Option 1A — Live On-Screen ETTR + Gain HUD Pill** to `mods/stills_iq/StillsIQ.mod` **v2.2** (submenu item 3: `ETTR HUD: On | Off`), reusing the verified `/proc/self/maps` `/dev/stream` `640×480` RGBA4444 OSD buffers (`0x22AB2000` / `0x22B48000`) with zero `RLC1`, zero runtime division, and zero VFP instructions.

- **Pill geometry:** `(472, 10, 156, 26)` (top-right, clear of Sony's native icons and `EShutterSpeed`'s bottom-left pill).
- **Readout & color coding:**
  - `+X.Y HCG` / `+X.Y LCG` / `+X.Y STK` (green `0x142F` when `>= +1.0 EV` headroom, amber `0x640F` when `0.0..+0.5 EV`).
  - `CLIP HCG` / `CLIP LCG` / `CLIP STK` (red `0x811F` when over the selected `ETTR Margin`).
- **Refresh & cleanup:** Redrawn on every 5 Hz worker tick (`hud_scan_ticks` rescans `/proc/self/maps` every `5 s` or if unmapped) and cleanly erased to `0x0000` when `ETTR HUD = Off` or `StillsIQ OFF`.

## 2. Offline Verification (`Unicorn 5/5 PASS`)

`./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v`:
- `test_format_and_readme_sha256`: PASS (`bss=76`, `submenu_items=4`, `flags=0x20`, `ALIGN(8)`, SHA-256 matches `README.md`).
- `test_auto_hcg_lcg_calibrated_and_clean_off_restore`: PASS.
- `test_worker_5hz_debounce_and_hysteresis`: PASS.
- `test_ettr_hud_draws_and_clears_on_off`: PASS (serves fake `/proc/self/maps` for `0x22AB2000`, asserts exactly `156×26 = 4,056` opaque pixels inside ROI and `0` outside, verifies full `0x0000` erase on both `cfg_hud=1` and `siq_off()`).
- `test_fails_closed_on_foreign_imx_bytes`: PASS.

## 3. Physical Proof — Live `shot --buf` RGBA4444 Pixel Diff (`ILCE-7C` FW 2.03)

Hot-pushed `StillsIQ.mod` v2.2 (`idx=15`, `AUTO_ON=0`) over `PLU0` (`pid=162`, `PA 0x044B641C == 1`). Captured 4 live `614,416 B` `PLSH` frames into `artifacts/tests/stillsiq-v22-hud/`:

| Frame | State | ROI `(472,10,156,26)` Opaque px | Changed In | Changed Out | BBox |
| :--- | :--- | ---: | ---: | ---: | :--- |
| `01_off_before.png` | `StillsIQ OFF` | `0` | — | — | — |
| `02_on_hud.png` | `ON`, `ETTR HUD = On` | **`4,056`** (`156×26`) | **`4,056`** | **`0`** | `[472, 10, 627, 35]` |
| `03_on_hud_off.png` | `ON`, `ETTR HUD = Off` | **`0`** | — | — | — |
| `04_off_after.png` | `StillsIQ OFF` | **`0`** | — | — | — |

Exact `/tmp_bt/mods/stills_iq.log` receipt (`err=00000000` on every entry):
```text
siq_on  w2=00043327 ev=00000000 dg=00000002 ad=00000000 sd=00000000 err=00000000
siq_cfg w2=0000d5d3 ev=00000019 dg=00000002 ad=00000000 sd=00000000 err=00000000
siq_cfg w2=0000d5e5 ev=00000019 dg=00000002 ad=00000000 sd=00000000 err=00000000
siq_off w2=0000d63a ev=00000019 dg=00000000 ad=00000000 sd=00000000 err=00000000
```

## 4. Camera Health

- `pid=162`, monotonic `uptime_ms 14,645,440 → 14,655,410` (zero reboots), `mod_count=16`, `plu0_errs=0`, `cmd_drops=0`, `mem_avail_kb=40,112`, `StillsIQ OFF`.
