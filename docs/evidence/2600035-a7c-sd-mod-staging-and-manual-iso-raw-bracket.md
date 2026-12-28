# E2600035 — SD `/MODS/` Staging of 4 Verified Mods & EXIF-Verified Manual-ISO `±2 EV` RAW Bracket

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`

## 1. Touchless MSC Round-Trip — SD `/MODS/` Staging (`AUTO_ON=0`)

Switched touchlessly `PC Remote (054C:0D2B) -> MSC (054C:0D29)` via `prism_link --ptp usb msc --apply`, staged 4 verified `ALIGN(8)` `AUTO_ON=0` mods via `tools.research.camlink.gates.prepare_mod_bytes(src, auto_on=False, strict_align8=True)` (leaving `PRISMLNK.MOD`, `FILMSIMS.MOD`, `card.tar`, and `/setting` untouched), removed all 4 macOS `._*` AppleDouble files, verified bit-exact SHA-256 readback, ejected `/Volumes/Untitled`, and switched touchlessly back to PC Remote via `sudo -n ./venv/bin/python -m tools.research.prism_link usb pcremote --apply`:

| SD file (`/Volumes/Untitled/MODS/`) | Source | Size | `flags` | `AUTO_ON` | Verified SHA-256 |
| :--- | :--- | ---: | :--- | :--- | :--- |
| `PERFFIX.MOD` | `mods/ilce_7c_203/PerfFix.mod` (v2.1) | `4,080 B` | `0x24` | `False` | `9536c0421707e1d44b456d2fe5a81a2f47cb80a36f80dfd726eceee89daddced` |
| `LRUBUMP.MOD` | `mods/lru_bump/LruBump.mod` | `1,236 B` | `0x20` | `False` | `e38f45ed2c574fbfc2a739d0f1497fe53b20e4d409feede4c2517a4891b86f39` |
| `CAPTOOLS.MOD` | `mods/capture_tools/CaptureTools.mod` | `3,868 B` | `0x20` | `False` | `6925e0f7e1440ca20d5cd5f8bcd0d667a5dca301de6ae66f71e9b632218aa93c` |
| `ARRILIVE.MOD` | `mods/arri_isp/arrivederci/ArrivederciLive.mod` | `28,844 B` | `0x110` | `False` | `840cf04ce1efae5a50c715da079dde31d0803462bdea64fc2a9632948e5ab157` |

- Post-return health check (`prism_link --ptp doctor --json`): `ok=true`, `warm_reboot_detected=false`, `pid=162`, `uptime_ms=11884630`, `mod_count=21`, `mem_avail_kb=29892`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`.

## 2. EXIF-Verified Manual-ISO `±2 EV` RAW Bracket & 16-bit Linear TIFF Export

Root cause of earlier `0xD215` timeouts (`E2600034`): `0x500A` (`MF=1`) had not finished settling when `S1/S2` fired. Polling `0x500A == 1` to settle, switching temporarily to RAW-only (`0x5004=16`), draining any stale object in `0xFFFFC001`, waiting `0.8 s` after `0x9207` shutter stepping (`+1` = faster on `ILCE-7C`), and verifying EXIF `exposure_sec` / `iso` immediately after pulling each frame produced 3 clean manual-`ISO 3200` 14-bit ARW2 frames (`artifacts/tests/a7c-raw-bracket-manual-v2/`):

| Frame | File | Size | `ptp_tv` | EXIF `exposure_sec` | EXIF `iso` | `ev_offset` |
| :--- | :--- | ---: | :--- | ---: | ---: | ---: |
| `bracket_m2ev` | `DSC01416.ARW` | `24,849,152 B` | `1/640s` | `0.0015625 s` | `3200` | `-2.0` |
| `bracket_0ev` | `DSC01417.ARW` | `24,849,152 B` | `1/160s` | `0.00625 s` | `3200` | `0.0` |
| `bracket_p2ev` | `DSC01418.ARW` | `24,845,056 B` | `1/40s` | `0.025 s` | `3200` | `+2.0` |

- Camera restored cleanly: `pid=162`, `uptime_ms=12143330`, `iso=3200`, `tv=1/200s`, `comp=19` (zero crashes, monotonic uptime).
- Executed `tools/research/raw_burst_fusion.py --bracket --preview --export-tiff` (using EXIF `black_level=512.0`, `white_level=16383.0`):

| Run | `mean` | `flat_std_med` | `flat_mean_med` | `flat_snr_db` | `shadow_std_med` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `single_0_ev-2.00` (`1/640 s`) | `0.032040` | `0.0010766` | `0.004146` | `11.711 dB` | `0.0028207` |
| `single_1_ev+0.00` (`1/160 s`) | `0.031543` | `0.0010633` | `0.003946` | `11.389 dB` | `0.0028223` |
| `single_2_ev+2.00` (`1/40 s`) | `0.030721` | `0.0010642` | `0.003910` | `11.302 dB` | `0.0027914` |
| **`bracket` merged (0 EV norm)** | **`0.009520`** | **`0.0002647`** | **`0.001247`** | **`13.464 dB`** | **`0.0007531`** |

- Exported artifacts (gitignored): `merged_bracket_lin16.tiff` (`35 MiB` uncompressed 16-bit RGB linear baseline TIFF), `preview_bracket.png` (`12 MiB`), `fusion_report.json`.

## 3. Honest Scientific Observation

Although EXIF recorded exact `1/640 s` / `1/160 s` / `1/40 s` (`4×` steps at locked manual `ISO 3200`), all three single frames had nearly identical raw linear mean (`0.0307–0.0320`) rather than scaling `0.25× / 1× / 4×`. Because `E-Shutter Speed` (`idx=6`) was `ON` during capture, its active override is the leading hypothesis for clamping sensor integration time while EXIF still logged the nominal `0xD20D` shutter value. A follow-up bracket with `E-Shutter Speed` `OFF` is needed to verify true physical `4×` exposure scaling and highlight/shadow DR recovery.
