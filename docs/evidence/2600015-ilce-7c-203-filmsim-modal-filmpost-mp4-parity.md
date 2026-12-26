# E2600015 — `ILCE-7C` FW 2.03 FilmSimulations Modal Controls, `FilmPost` Hook Check, and Recorded MP4 Color Parity

- **Date:** 2026-12-25
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Status:** `verified-physical` (`ILCE-7C` FW 2.03 only; `ILCE-6400` and other bodies untested for this modal/MP4/FilmPost receipt)
- **Hardware / Firmware:** Physical Sony `ILCE-7C` FW 2.03 (`oril_b8 = 0x64588400`, `pid=162`, `boot_id=3552d36e-38aa-4956-807b-f27b1d78242a`, `PrismLink.mod` Slice 4 `bus_caps=127`, PC Remote `054C:0D2B`, zero crashes / zero warm reboots)
- **Baseline:** Detached worktree from `origin/main` (`562765b20`) + cherry-picked `30cc60f17` (`067e2ad69`) and `5b040968d` (`8a0fce6b4`)

---

## 1. Modal Picker Bug Fixes (`mods/film_sims/live_picker/film_sim_live_template.c`)

Four defects found in `30cc60f17` were fixed before rebuilding:

1. **`LK_ENTER_REL` leak inside `LIVE_ARMED`:** `hold_arm` set `s->armed = LIVE_ARMED`, `ext->enter_hold_fired = 1u`, and `s->swallow_enter_rel = 1u`, so the following release skipped `if (s->armed != LIVE_ARMED)` and leaked `MLV2_EVT_PASS` to Sony. Added an explicit `if (nav == LK_ENTER_REL)` handler inside `LIVE_ARMED` that clears `enter_down_ms`, `enter_hold_fired`, and `swallow_enter_rel` and returns `MLV2_EVT_SWALLOW`.
2. **Static-OSD timer ticks on `ILCE-7C`:** Checking `KEY_HOLD_ARM_MS` (`550 ms`) and `KEY_IDLE_LOCK_MS` (`8000 ms`) solely inside `0x15070300`/`0x15070190` fails when OSD is static (per [E0888](0888-ilce-7c-203-automated-filmsims-verification.md) §1.3). Factored `tick_key_modal(s, redraw)` and invoked it from `0x15070300`/`0x15070190`, `live_render_body`, `live_ppf_body`, the on-demand `test_worker_fn` (spawned on `LK_ENTER_PRESS`, exiting automatically when idle), and a release-edge fallback in unarmed `LK_ENTER_REL`.
3. **Cleanup on non-key transitions:** Cleared `enter_down_ms`/`enter_hold_fired` on `menu_disarm` and `playback_disarm`.
4. **Touch coexistence (`live_touch_dispatch`):** Cleared `armed_by_key`/`enter_down_ms`/`enter_hold_fired`/`last_nav_ms` on `touch_summon` (preserving Sony `MENU` passthrough for touch-armed ribbons), cleared `armed_by_key`/`last_nav_ms` on `touch_hide`/`touch_lock`, and refreshed `last_nav_ms` on touch navigation while key-armed.

### Rebuilt Artifacts & Integrity

| Artifact | Size | Code / Flags | SHA-256 |
| :--- | ---: | :--- | :--- |
| `mods/film_sims/live_picker/film_sim_live_template.c` | — | — | `8bf8496bf72a4f5260ad51d5dce29b8c6fbf56ef28b3e601fb0016fb21aade43` |
| `apps/isp-studio/crates/bionz-preset/assets/film_sim_live_template.mod` | `109,180 B` | `code_len=109,024`, `on_off=0x619`, `reloc_words=1` | — |
| `mods/film_sims/FilmSimulations.mod` (6 targets) | `184,760 B` | `flags=0x148` (`BUS1 \| TGT1 \| AUTO_ON`), `bss=384` | `140e440ffd109c90636142c5a9d5c805f30c625bff748840ed53a353006d09ab` |
| `mods/ilce_7c_203/FilmSimulations.mod` (`a7c_203`) | `109,220 B` | `flags=0x148`, `FNV=c83dcea9`, `ALIGN(8)` OK | `e4959f8fa539e2143f3414379a7632ca500177edb587c0767550d4104a48e220` |
| `mods/ilce_7m3/FilmSimulations.mod` (`a7m3_404`) | `109,220 B` | `flags=0x148`, `ALIGN(8)` OK | `2f06ada0ff89a7a7a2f5f945f47b63b0a9d99b9dd657b139b7d0aaed195bdaf5` |
| `mods/film_sims/film_post_mod/FilmPost.mod` (universal) | `43,764 B` | `code_bytes=41,800`, `flags=0x60`, `bss=69,632`, `ALIGN(8)` OK | `3d7a6393a474e74a6c52d4b44a683b05964f465afdaa2062ac1ba277b3868356` |

- **Note on `FilmPost.mod`:** The previously tracked `mods/film_sims/film_post_mod/FilmPost.mod` failed `parse_smod(..., require_align8=True)` (`code_size=42,684` mod 8 != 0, Cortex-A5 `STRD` alignment hazard per [E2600006](2600006-prism-link-bidirectional-pcremote-and-align8.md)). Rebuilding with `build_macos.sh --target universal` fixed alignment (`code_bytes=41,800`).
- **Offline Unicorn tests:** Added `TestModalControls` (**8/8 PASS**) covering short `CENTER` tap passthrough, hold `CENTER` via timer tick + `LK_ENTER_REL` swallow, release-edge fallback (zero ticks), `live_render_hook` hold/idle-lock, `MENU` cancel/revert from `0` and non-zero `pre_arm_idx`, touch-armed `MENU` passthrough, idle auto-lock reset at `8000 ms`, and `S1`/Playback cleanup. All **73** pre-existing tests in `mods/film_sims/live_picker/test_mod_v2_unicorn.py` passed (`81` pass, `1` skipped). `tests/test_mod_integrity_ci.py` passed (`5/5`).

---

## 2. Physical `ILCE-7C` FW 2.03 Modal Control Soak (`artifacts/tests/a7c-filmsim-modal-soak-20261225/`)

Deployed `mods/ilce_7c_203/FilmSimulations.mod` (`FNV=c83dcea9`) hands-free via touchless `usb msc --apply` → Senser push → `usb pcremote --apply`, disabled older SD copy (`FNV=96eab55b`), and verified in Movie `M` mode (`0x500E=0x8050`, `pid=162`, `boot_id=3552d36e-38aa-4956-807b-f27b1d78242a`):

- **Short `CENTER` tap (single `sess.cmd` batch):** `reply='810599283 OK queued_ui'`, `log_delta=[]` (zero `hold_arm`). **PASS**
- **Hold `CENTER` + `CENTER` lock:** `hold_arm` and `lock` logged on real silicon. **PASS**
- **Non-zero `pre_arm_idx` `MENU` cancel/revert:** Locked `Acros` (`preset 1`, `lv mean_sat=2.72, R/B=1.0098`) → `hold_arm 00000001` → stepped to slot `3` (`mean_sat=12.42, R/B=1.4399`) → `MENU` → `cancel_revert 00000001` → live view reverted cleanly to monochrome `Acros` (`mean_sat=2.73, R/B=1.0104`). **PASS**
- **Idle auto-lock (`8000 ms`):** `preset 00000003` at `0x001999f4` → `idle_lock 00000003` at `0x0019b954` (`8,032 ms` elapsed). **PASS**
- **Collapsed `MENU` passthrough:** `menu_disarm 00000003`. **PASS**
- **5-cycle stability soak + Stock reset:** Returned to `preset 00000000` / `lock 00000000`, `same_pid=True`, `same_boot_id=True`, `uptime_monotonic=True`. **PASS**

*(Note: `shot --buf` returned `shot_timeout` after `emit` in Movie mode, so modal assertions used `film_sim_live.log` + live-view JPEG colorimetry.)*

---

## 3. Physical `ILCE-7C` FW 2.03 Recorded MP4 Color Parity (`artifacts/tests/a7c-mp4-parity-20261225/`)

Recorded paired live-view JPEGs and `.MP4` clips (`0xD2C8`, `rc=0x2001`) for `Stock` (`0`), `Acros` (`1`), and `Velvia` (`12`) in both **Movie `PP Off`** (`0xD23F=0`) and **Movie `PP8`** (`0x9205 0xD23F=8`, readback `8`), restored `PP Off` + `Stock`, switched touchlessly to MSC (`diskutil mountDisk /dev/disk4`), verified containers via `python -m tools.research.mp4_verify`, updated `/Volumes/Untitled/MODS/FILMSIMS.MOD` to `e4959f8f...` (`FNV=c83dcea9`), ejected cleanly, and returned to PC Remote (`054C:0D2B`).

All 5 bounded clips passed `mp4_verify`: `1920×1080`, `High L4.2 8-bit 4:2:0`, `gop=60`, `59.94 fps (const=True)`, `52.69–56.74 Mbps` (`C0037.MP4` recorded to `3.6 GB` before stop and was frame-extracted directly via macOS `AVFoundation`).

| Label | Clip | LV `mean_sat` | LV `R/B` | LV `L` | MP4 `mean_sat` | MP4 `R/B` | MP4 `L` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `ppoff_00_stock` | `C0029.MP4` | `19.11` | `1.7905` | `53.15` | `21.92` | `1.8558` | `58.31` |
| `ppoff_01_acros` | `C0030.MP4` | `2.71` | `1.0097` | `52.82` | `2.54` | `1.0225` | `58.06` |
| `ppoff_12_velvia` | `C0031.MP4` | `23.06` | `2.1084` | `52.98` | `26.39` | `2.1923` | `58.25` |
| `pp8_real_00_stock` | `C0035.MP4` | `8.24` | `1.2057` | `66.06` | `7.32` | `1.1725` | `68.64` |
| `pp8_real_01_acros` | `C0036.MP4` | `0.92` | `0.9936` | `63.07` | `0.48` | `0.9979` | `65.57` |
| `pp8_real_12_velvia` | `C0037.MP4` | `7.20` | `1.2251` | `52.93` | `7.63` | `1.1896` | `65.96` |

- **Verdict — Recorded MP4 color parity confirmed in both `PP Off` and `PP8`:**
  - `PP Off`: `Acros` drops saturation **8.6×** vs `Stock` (`21.92 → 2.54`, `R/B 1.8558 → 1.0225`); `Velvia` boosts saturation **+20.4%** (`21.92 → 26.39`, `R/B 2.1923`).
  - `PP8` (`S-Log3` / `S-Gamut3.Cine`): `Acros` drops saturation **15.2×** vs `Stock` (`7.32 → 0.48`, `R/B 1.1725 → 0.9979`); `Velvia` boosts saturation **+4.2%** (`7.32 → 7.63`, `R/B 1.1896`).

---

## 4. Physical `ILCE-7C` FW 2.03 `FilmPost.mod` Recorded-JPEG Check (`artifacts/tests/a7c-filmpost-jpeg-20261225/`)

Hot-pushed rebuilt `ALIGN(8)` `FilmPost.mod` (`43,764 B`, `FNV=04782d57`) over PTP (`PLU0`) in `4.4 s` with zero `tgl_err`/`tgt_nomatch`/`tgt_nolib` in `mod_loader.log`. In Still `M` mode (`0x500E=1`, temporarily `0x5004=3` JPEG-only and `0x500A=1` MF, restored afterward), captured and pulled all 5 full-resolution `6000×4000` JPEGs (`DSC05116.JPG`–`DSC05120.JPG`, ~`7.0 MB` each) via `0xD215=0x8001` / `0xFFFFC001`:

- **Shot A (OFF):** `7,001,276 B`, `mean_luma=36.50`, `lap_std=7.152`, `fp_off ok=0000 skip=0000`
- **Shot B (ON Follow/Stock):** `6,980,204 B`, `mean_luma=36.75`, `lap_std=7.266`, `fp_on cfg=00100`
- **Shot C (ON Manual Hal=35mm 100%, Grain=35mm ISO 500, Qual=High 92):** `7,010,399 B`, `mean_luma=36.36`, `lap_std=7.179`, `fp_cfg rsn=02 cfg=00101`
- **Shot D (ON Manual Hal=35mm 125%, Grain=Off, Qual=High 92):** `7,010,099 B`, `mean_luma=36.20`, `lap_std=7.248`, `fp_cfg rsn=02 cfg=03401`
- **Shot E (OFF revert):** `6,975,768 B`, `mean_luma=37.14`, `lap_std=7.215`, `fp_off ok=0000 skip=0000`

- **Finding (honest boundary):** Both `libmpr.so` hooks (`+0x008A59F4` `WriteStill` and `+0x008A5974` `EncodeStill`) matched their prologues and loaded cleanly, and live submenu updates logged cleanly, but **zero `fp_jpg` or `fp_enc` records fired** (`ok=0000 skip=0000`). Inspection of `/Volumes/Untitled/DCIM/100MSDCF/` stopped at `DSC04103.JPG` (Dec 2), confirming `DSC05116`–`DSC05120.JPG` were saved **PC Only** (not written to SD). Testing `FilmPost` on an SD-card-written Still shot (and verifying whether `ILCE-7C` FW 2.03 uses a different `libmpr.so` write path for PC-Only captures) remains an open follow-up.

---

## 5. Open Follow-Ups

1. Test `FilmPost.mod` on an SD-card-written (`Save Dest = Camera` / disconnected from PC Remote) JPEG on `ILCE-7C` FW 2.03 to distinguish PC-Only bypass from a `libmpr.so` hook-path mismatch.
2. Refresh pre-v3 expectations in `tests/test_look_lab_live_smod_v2.py` (`flags=0x40` → `0x148`, collapsed boot) and investigate the pre-existing `test_shipped_universal_auto_on_bypasses_when_unpaired_and_follows_when_valid` failure in `mods/film_sims/film_post_mod/test_mod_v2_unicorn.py`.
3. Run a cold-boot QEMU interaction test for `sony-a7c` modal controls (`snap-a7c-ready` hit a QMP timeout).
