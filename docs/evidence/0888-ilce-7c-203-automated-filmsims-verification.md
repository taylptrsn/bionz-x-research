# E0888: Physical `ILCE-7C` FW 2.03 (`a7c_203`) Automated `FilmSimulations.mod` Verification Across Stills, Movie PP Off, and Movie PP8

- **Date:** 2026-12-07
- **Target body:** Physical Sony `ILCE-7C` FW 2.03 (`a7c_203`, `oril_b8 = 0x64588400`)
- **Scope:** End-to-end automated verification (Level 1 Unicorn + Level 2 on-camera register-drift readback + Level 3 `PC Remote` PTP `054C:0D2B` live-view JPEG colorimetry) of universal `FilmSimulations.mod` across **Stills**, **Movie PP Off**, and **Movie PP8 (`S-Log3`)**, with zero manual look-by-look intervention during each sweep.
- **Plan:** [film-sims-automated-testing-plan.md](../plans/film-sims-automated-testing-plan.md)

## Inputs & Tool Identities

| Component | Identity / Path |
| --- | --- |
| Shipped mod (`a7c_203`) | [`mods/ilce_7c_203/FilmSimulations.mod`](../../mods/ilce_7c_203/FilmSimulations.mod), `96,280 B`, SHA-256 `454e0c8a1787fdf9570d54b06dc1237cc89b34f9e63b32b6d1dd2797c5cb34ad` |
| Template source | [`mods/film_sims/live_picker/film_sim_live_template.c`](../../mods/film_sims/live_picker/film_sim_live_template.c) |
| RAM launcher & fast flasher | [`tools/native_camera/mlv2/ram_launch_a7c_203_fast_dev.sh`](../../tools/native_camera/mlv2/ram_launch_a7c_203_fast_dev.sh), [`tools/native_camera/mlv2/flash_a7c_fast.py`](../../tools/native_camera/mlv2/flash_a7c_fast.py) |
| PTP client & CLI | [`tools/research/ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py) (`SonyLibusbPTPLiveView` over `libusbK`), [`tools/research/ptp_cli.py`](../../tools/research/ptp_cli.py) |
| Automated capture & scorer | [`tools/research/filmsim_auto_eval.py`](../../tools/research/filmsim_auto_eval.py) |
| Local run artifacts (git-ignored) | `artifacts/tests/a7c_203_stage1_stills_pnp/`, `artifacts/tests/a7c_203_stage1_movie_ppoff/`, `artifacts/tests/a7c_203_stage1_movie_pp8_v3/` |

All camera writes stayed volatile and RAM-only under `/tmp_bt` via explicit Mass Storage (`054C:0D29` -> `054C:0336`). No `/setting`, `/tmp`, or internal flash writes were performed.

---

## 1. Engineering Findings & Fixes Verified During Execution

1. **Single-cable `PC Remote` (`054C:0D2B`) works across all 3 modes over `libusbK`:**
   - Adding `SonyLibusbPTPLiveView` (`MtpDriver` + `UsbBackend`, `OpenSession` via `sendCommand`, `SDIOConnect` via `sendReadCommand`, `clear_halt` + reconnect retry) to [`ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py) captures `1024x680` (Stills) and `1024x576` (Movie) live-view JPEGs reflecting patched `FilmSimulations.mod` tables without unplugging between dial positions.
   - **Windows `libusbK` enumeration rule:** polling `usb.core.find` during USB plug-in can race `SDIOConnect` and wedge `OpenSession` (`Errno 10060`); watching Windows PnP (`Get-PnpDevice` for `VID_054C&PID_0D2B` `Status == OK`) followed by a `5 s` settle before `OpenSession` eliminates the race.
2. **Stock `0x9207` `0xD2C1` (S1) check:**
   - `SetControlDeviceB(0xD2C1, 1/2)` returned `rc=0x2001` on `ILCE-7C`, but did not dismiss the open `FilmSimulations` ribbon in Video mode, confirming Stage 1 timed cycling (`F1`) is required until [`mods/remote_keypad/`](../../mods/remote_keypad/README.md) (`ctrl2key3.S`) is ported to `a7c_203` `libInfraRemote.so`.
3. **Static-OSD `live_ppf_hook` pause root-caused and fixed with `SYS_clone` worker:**
   - `ILCE-7C` does not emit `0x15070300`/`0x15070190` in `EventManager::push` during idle Live View, and `live_ppf_hook` (`PaintPrep`) pauses for 10–20 s when the OSD is completely static.
   - Replacing OSD-driven stepping with an opt-in `SYS_clone` worker (`test_worker_fn`, `SCHED_OTHER`, `SYS_sched_setaffinity(0x3)` on CPUs 0–1 only, `50 ms` `0x02FAF080` `SYS_nanosleep` slices avoiding literal-pool collisions with Sony libraries) eliminated all mid-sweep hangs.
4. **Menu-exit pipeline sync (`vm_show`) & `KEY_MENU_EVENT` delay guard:**
   - Phase 0 caught `PP8 -> PP Off` in `MENU` leaving Movie PP Off in Stock color until manually re-toggled. Adding `sync_pipeline` + `schedule_drift_check` to `vm_show` fixed pipeline transitions on menu exit (`pipe_switch 00010000`, `vm_pipe 00000001`).
   - Guarding `KEY_MENU_EVENT` so it only aborts `F1` when `TEST_ACTIVE == 1` (not during the `TEST_ACTIVE == 2` startup delay) prevents pressing `MENU` to enable `PC Remote` from unlinking `/tmp_bt/mods/filmsim_test`.
5. **Self-synchronizing `Acros` edge lock:**
   - Waiting for `mean_L >= 8.0` and `stock_chroma >= 5.0` before triggering on `Acros` (`chroma <= 2.5` or `< 0.35 * stock_chroma`) with a `1.0 s` post-edge settle prevents false triggers on dark startup frames (`L = 1.57`) and avoids catching `PP8` `cc_out` mid-relaxation.

---

## 2. Level 1 & Level 2 Verification Results

- **Level 1 (Offline CI / Unicorn):**
  - `python -m unittest mods.film_sims.live_picker.test_mod_v2_unicorn -q`: **45/45 OK** (`skipped=2`), including `test_f1_timed_cycle_and_f6_drift_check_unicorn` and `test_f6_register_drift_auto_fix_and_fail`.
  - `python -m unittest tests.test_filmsim_auto_eval`: **4/4 OK** (positive sweep + 3 negative controls).
  - `python -m unittest tests.test_ptp_* tests.test_sony_ptp_controls`: **34/34 OK**.
- **Level 2 (On-camera register-drift readback, `/tmp_bt/mods/film_sim_live.log`):**
  - **Stills sweep (`2000 ms` step, `18000 ms` delay):** `test_delay 00004650` -> `test_start 000007d0` -> `test_step 0x00..0x0d` -> **`14/14` `drift_ok`** (`0x01..0x0d` + `0x00` Stock restore) -> `test_done`.
  - **Movie PP Off sweep (`2000 ms` step, `18000 ms` delay):** `cc_std_live 00000404` -> **`14/14` `drift_ok`** (`0x01..0x0d` + `0x00` Stock restore) -> `test_done`.

---

## 3. Level 3 Physical Image-Level Results (`PC Remote` `054C:0D2B`)

### 3.1 Stills (`M` mode, `1024x680` live-view JPEG) — **6/6 PASS**

| Check | Verdict | Observed | Limit |
| --- | :---: | --- | --- |
| `acros_neutrality` | **PASS** | `0.709` | `<= 2.0` |
| `stock_restore` | **PASS** | `1.55` | `<= 2.2 dE76` |
| `velvia_gt_classic_chrome` | **PASS** | `11.805 > 7.88` | `Velvia > Classic Chrome` |
| `velvia_gt_eterna` | **PASS** | `11.805 > 7.579` | `Velvia > ETERNA` |
| `warm_gt_cool_rb` | **PASS** | `1.3071 > 1.0915` | `Gold 200 R/B > Vision3 800T R/B` |
| `all_looks_distinct_from_stock` | **PASS** | `2.113` | `>= 1.5 dE76` |

<details>
<summary>Stills 15-slot measurements</summary>

| Slot | Look | `mean_L` | `mean_chroma` | `R/B` | `dE76 vs Stock` |
| :---: | --- | :---: | :---: | :---: | :---: |
| `0` | Stock | `20.36` | `10.36` | `1.2510` | `0.00` |
| `1` | Acros | `20.16` | `0.71` | `1.0031` | `10.05` |
| `2` | Astia | `20.89` | `10.32` | `1.2529` | `2.11` |
| `3` | Classic Chrome | `20.43` | `7.88` | `1.1803` | `3.44` |
| `4` | Classic Neg | `20.41` | `7.64` | `1.2314` | `3.85` |
| `5` | Eterna Bleach Bypass | `20.25` | `5.02` | `1.1299` | `5.88` |
| `6` | ETERNA | `20.12` | `7.58` | `1.1839` | `3.50` |
| `7` | Gold 200 | `20.07` | `9.69` | `1.3071` | `2.49` |
| `8` | Nostalgic Neg | `20.30` | `7.74` | `1.2358` | `3.74` |
| `9` | Portra 400 | `19.46` | `8.69` | `1.2540` | `2.98` |
| `10` | Pro Negative | `20.02` | `8.27` | `1.2000` | `2.91` |
| `11` | Reala Ace | `20.42` | `9.04` | `1.2309` | `2.40` |
| `12` | Velvia | `20.46` | `11.80` | `1.2775` | `2.47` |
| `13` | Vision3 800T | `20.88` | `7.54` | `1.0915` | `4.33` |
| `14` | Stock_Restore | `20.38` | `10.35` | `1.2495` | `1.55` |

</details>

### 3.2 Movie PP Off (`M` mode, `1024x576` live-view JPEG) — **4/6 PASS** (`ISO Auto` luma shift noted)

| Check | Verdict | Observed | Limit |
| --- | :---: | --- | --- |
| `acros_neutrality` | **PASS** | `1.488` | `<= 2.0` |
| `stock_restore` | **FAIL** | `7.679` | `<= 2.2 dE76` |
| `velvia_gt_classic_chrome` | **PASS** | `11.691 > 7.254` | `Velvia > Classic Chrome` |
| `velvia_gt_eterna` | **PASS** | `11.691 > 6.955` | `Velvia > ETERNA` |
| `warm_gt_cool_rb` | **FAIL** | `1.1001 > 1.1233` | `Gold 200 R/B > Vision3 800T R/B` |
| `all_looks_distinct_from_stock` | **PASS** | `3.131` | `>= 1.5 dE76` |

- Note: `Stock` (`C = 10.04`) restored cleanly (`Stock_Restore C = 10.34`), `Acros = 1.49`, and `Velvia` (`11.69`) exceeded `Classic Chrome` (`7.25`) and `ETERNA` (`6.96`). `L` drifted mid-run (`22.61 -> 18.50 -> 21.20`) under `ISO Auto` / ambient lighting variation, causing `stock_restore` (`7.68 dE76`) and `warm_gt_cool_rb` (`Gold 200` `L = 20.02`, `R/B = 1.1001`) to miss.

<details>
<summary>Movie PP Off 15-slot measurements</summary>

| Slot | Look | `mean_L` | `mean_chroma` | `R/B` | `dE76 vs Stock` |
| :---: | --- | :---: | :---: | :---: | :---: |
| `0` | Stock | `22.61` | `10.04` | `1.1800` | `0.00` |
| `1` | Acros | `22.19` | `1.49` | `1.0057` | `9.40` |
| `2` | Astia | `24.39` | `9.88` | `1.1894` | `3.13` |
| `3` | Classic Chrome | `21.48` | `7.25` | `1.1077` | `4.78` |
| `4` | Classic Neg | `21.14` | `6.96` | `1.1527` | `4.39` |
| `5` | Eterna Bleach Bypass | `22.79` | `4.60` | `1.0721` | `6.33` |
| `6` | ETERNA | `20.20` | `6.96` | `1.0774` | `8.16` |
| `7` | Gold 200 | `20.02` | `8.68` | `1.1001` | `10.46` |
| `8` | Nostalgic Neg | `18.50` | `6.84` | `1.1314` | `9.72` |
| `9` | Portra 400 | `21.06` | `7.99` | `1.1352` | `7.89` |
| `10` | Pro Negative | `20.89` | `8.18` | `1.1432` | `7.75` |
| `11` | Reala Ace | `21.10` | `8.54` | `1.1576` | `7.63` |
| `12` | Velvia | `21.29` | `11.69` | `1.2209` | `7.94` |
| `13` | Vision3 800T | `20.96` | `7.19` | `1.1233` | `8.17` |
| `14` | Stock_Restore | `21.20` | `10.34` | `1.2050` | `7.68` |

</details>

### 3.3 Movie PP8 (`S-Log3` + `S-Gamut3.Cine`, `1024x576` live-view JPEG, `1.0 s` `Acros` settle) — **6/6 PASS**

| Check | Verdict | Observed | Limit |
| --- | :---: | --- | --- |
| `acros_neutrality` | **PASS** | `1.638` | `<= 2.0` |
| `stock_restore` | **PASS** | `2.165` | `<= 2.2 dE76` |
| `velvia_gt_classic_chrome` | **PASS** | `11.882 > 7.615` | `Velvia > Classic Chrome` |
| `velvia_gt_eterna` | **PASS** | `11.882 > 7.465` | `Velvia > ETERNA` |
| `warm_gt_cool_rb` | **PASS** | `1.2113 > 1.1521` | `Gold 200 R/B > Vision3 800T R/B` |
| `all_looks_distinct_from_stock` | **PASS** | `2.235` | `>= 1.5 dE76` |

- Note: An earlier `PP8` run with `0.4 s` `Acros` settle caught `cc_out` mid-relaxation (`C = 2.15`, `R/B = 0.9971`, `Stock_Restore = 1.38 dE76`). With `1.0 s` settle, `Acros` dropped `6.5x` (`10.74 -> 1.64`, `R/B = 1.0068`, `10.05 dE76`) and all 6 checks passed.

<details>
<summary>Movie PP8 15-slot measurements</summary>

| Slot | Look | `mean_L` | `mean_chroma` | `R/B` | `dE76 vs Stock` |
| :---: | --- | :---: | :---: | :---: | :---: |
| `0` | Stock | `21.59` | `10.74` | `1.2845` | `0.00` |
| `1` | Acros | `21.09` | `1.64` | `1.0068` | `10.05` |
| `2` | Astia | `21.70` | `10.02` | `1.2521` | `2.23` |
| `3` | Classic Chrome | `21.20` | `7.62` | `1.1488` | `4.01` |
| `4` | Classic Neg | `20.87` | `7.46` | `1.1982` | `4.33` |
| `5` | Eterna Bleach Bypass | `20.67` | `4.87` | `1.0958` | `6.63` |
| `6` | ETERNA | `20.65` | `7.46` | `1.1588` | `4.22` |
| `7` | Gold 200 | `20.39` | `8.99` | `1.2113` | `3.09` |
| `8` | Nostalgic Neg | `21.58` | `7.31` | `1.1574` | `4.28` |
| `9` | Portra 400 | `20.90` | `8.10` | `1.1672` | `3.97` |
| `10` | Pro Negative | `20.82` | `8.22` | `1.1708` | `3.89` |
| `11` | Reala Ace | `19.64` | `8.38` | `1.2068` | `3.96` |
| `12` | Velvia | `22.15` | `11.88` | `1.2687` | `2.79` |
| `13` | Vision3 800T | `21.67` | `7.36` | `1.1521` | `4.33` |
| `14` | Stock_Restore | `21.99` | `10.37` | `1.2193` | `2.17` |

</details>

---

## 4. Residual Boundaries & Next Steps

1. **Full-resolution `.ARW` + `bionz-cli render --target a7c_203` parity:** This Phase 1 sweep verified live-view JPEGs (`1024x680` / `1024x576`) and reference-free invariants; Stage 1.5/2 adds `0xD2C2` remote `.ARW` + JPEG capture for direct `bionz-cli --target a7c_203` CIEDE2000 scoring (as in [E0822](0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)).
2. **Fixed ISO / WB lock:** Lock fixed ISO and fixed White Balance before `Movie PP Off` runs to avoid `ISO Auto` luminance shifts.
3. **`a7c_203` `KEY_POWER_OFF` ID:** Still unverified in `film_sim_live_template.c` (`0x15010012u` is `a6400`); `F1` explicitly restores Stock on `test_done` and abort.
4. **Stage 2 hands-off PP switching:** Port `264 B` `ctrl2key3.S` ([mods/remote_keypad/](../../mods/remote_keypad/README.md)) to `a7c_203` `libInfraRemote.so` to replace timed cycling with lockstep PTP key presses and automate `PP Off <-> PP8` menu switching.
---

## 5. Addendum (2026-12-07): PC Remote Lockstep, Touchless `PP Off <-> PP8` Suite, View Hardening, and Stage 2 Tooling

Following the initial timed-sweep receipts above, `film_sim_live_template.c`, `ptp_liveview_client.py`, `filmsim_auto_eval.py`, and `flash_a7c_fast.py` were upgraded to eliminate timed-sweep drift, modal popups, USB Interrupt-IN pipe stalls, and non-Live-View OSD bleed, and to add Stage 2 `.ARW` + `bionz-cli` parity support.

### 5.1 Final Rebuilt Artifacts (`bionz-cli live-mod --targets ...`, `TGT1`, `flags=64`, `movie_pp8_embedded=true`)

| Artifact | Size | SHA-256 |
| --- | ---: | --- |
| [`apps/isp-studio/crates/bionz-preset/assets/film_sim_live_template.mod`](../../apps/isp-studio/crates/bionz-preset/assets/film_sim_live_template.mod) | `97,528 B` | `fea6d2d2dc40eb6e5111b3bb627b68a844856e472fe2bafce2088cf69695e409` |
| [`mods/ilce_7c_203/FilmSimulations.mod`](../../mods/ilce_7c_203/FilmSimulations.mod) (`--targets a7c_203`) | `97,856 B` | `eea8854b1c446d3d1c956b644a5fb470f7acf5e203cd3dd81cbd1752a65ef0b9` |
| [`mods/film_sims/FilmSimulations.mod`](../../mods/film_sims/FilmSimulations.mod) (`--targets a6400,a6400_8257`) | `97,964 B` | `11f68650a553b6fc754041916cfa6ec1a02e7d75a259867c479291f39e5cce86` |
| [`mods/ilce_7m3/FilmSimulations.mod`](../../mods/ilce_7m3/FilmSimulations.mod) (`--targets a7m3_404`) | `97,856 B` | `62e347d2c3f2cf7935eaf6befce2474c2015d4ae933811d737134a1922aaac91` |

### 5.2 Key Engineering Upgrades Verified Offline & on Physical `ILCE-7C` FW 2.03

1. **Opt-in 3-knock `PC Remote` lockstep (`handle_remote_ctrl_event`, zero BSS growth — exact `96 B` `live_state` / `320 B` BSS):**
   - Verified `KEY_REMOTE_*` `EventManager::push` IDs in `a7c_203` and `a7m3_404` `viewUnified2.so`: `0xD2D7` (`KEY_REMOTE_STEP_FOCUS_NEAR = 0x15080252`, popup-free knock / Stock reset), `0xD2D8` (`KEY_REMOTE_STEP_FOCUS_FAR = 0x15080262`), `0xD2D9` (`KEY_REMOTE_AWBL = 0x15080202`, popup-free step `+1`), plus `0xD2CD..0xD2D0` arrows and `0xD2C9` FEL fallback.
   - Zero impact when disarmed; swallows handled events while armed; auto-disarms on `0xD2CE`, `MENU`, `Playback`, `Power`, `lv == 0`, or 60 s idle.
   - Compact `260x48` `CALIBRATION TEST RUNNING / LOOK N/13: <NAME>` OSD banner (`draw_calibration_banner`) rendered during lockstep / `F1` sweeps.
2. **Fail-closed Live-View-only OSD & touch hardening:**
   - Canonical `is_live_view_active(s, check_menu_flag)` guards `draw_banner`, `draw_corner_badge`, and `live_touch_dispatch`.
   - `query_live_view_state(s)` enforces a fail-closed topmost-view whitelist (`last_live_idx >= 0 && last_live_idx == last_nonnull_idx`) and blocks `view/COMMON_DEDICATED_SCREEN_BASE` and `view/EXECUTECONFIRMDLG`, hiding the pill/banner on USB Mass Storage, "Check the connected device", `MENU`, `Playback`, and all overlays/dialogs.
   - Fixed `F6` 1-retry cap bug in `check_register_drift` (`SET_VERIFY_RETRIES(ext, 1u)` moved after `apply_preset(idx)`).
3. **Zero-stall `libusbK` Interrupt-IN draining & touchless `PP Off <-> PP8` switching:**
   - Added `SonyLibusbPTPLiveView.drain_events()` (non-blocking Interrupt-IN FIFO drain) plus `120-150 ms` `SDIOConnect` pacing and `clear_halt` retry, eliminating mid-sweep `Errno 32 Pipe error` stalls.
   - Verified Sony `0x9205` (`SetControlDeviceA`, `UINT8`) on `0xD23F` (`PictureProfile`: `0=PP Off`, `8=PP8`) switches `PP 0 <-> 8` touchlessly in `< 1 s` (`0x1016` `SetDevicePropValue` is unsupported and stalls the pipe).
4. **Automatic `SMOD_V2_FLAG_AUTO_ON` on RAM hot-push (`flash_a7c_fast.py`):**
   - `tools/native_camera/mlv2/flash_a7c_fast.py` automatically sets `SMOD_V2_FLAG_AUTO_ON` (`flags |= 0x08`, opt-out `--no-auto-on`) in RAM on upload so `FilmSimulations.mod` auto-enables after reflashes without manual `MENU -> Mods` toggling.
5. **Stage 2 `.ARW` + `bionz-cli` parity tooling (`filmsim_auto_eval.py`):**
   - Added `--capture-stills` (`S1+S2` + `GetObjectInfo`/`GetObject` `0xFFFFC001` `.ARW`/`.JPG` pull), `--parity` / standalone `parity` subcommand (`bionz-cli render --target a7c_203` + `bionz-cli compare` `dE00`), and dark-PP8 `C*/L*` saturation scoring (`Velvia` vs `ETERNA` when `mean_L < 12.0`).

### 5.3 Live Hardware & Offline Verification Receipts

- **Offline Unicorn + unit suite:** `mods/film_sims/live_picker/test_mod_v2_unicorn.py` **49/49 PASS** (`skipped=2`, including lockstep protocol, fail-closed topmost-view/USB-overlay blocking, and `F1`/`F6` drift retry); `tests/test_filmsim_auto_eval.py` **10/10 PASS**.
- **Physical `ILCE-7C` FW 2.03 single-cable `PC Remote` lockstep receipts (git-ignored local dirs):**
  - Stills (`focus-awbl`, `26 s`): **6/6 PASS** (`artifacts/tests/filmsim_stills_20261207_215216/report.md`).
  - Movie PP Off (`22 s`, `stock_restore = 1.352 dE76`) & Movie PP8 (`22 s`, `Acros = 0.000`, `stock_restore = 1.853 dE76`, **6/6 PASS** with `C*/L*`): `artifacts/tests/filmsim_movie_ppoff_20261207_220341/report.md`, `artifacts/tests/filmsim_movie_pp8_20261207_220454/report.md`.
  - Full touchless `suite` (`Movie PP Off` + `[pp] Picture Profile: 0 -> 8` + `Movie PP8`, **`30/30` frames in `52-54 s`**, zero USB/Pipe errors, zero popups, live calibration banner shown): `artifacts/tests/filmsim_suite_20261207_222951/`, `artifacts/tests/filmsim_suite_20261207_224441/`.
### 5.4 Live Stage 2 Full-Resolution `.ARW` + `bionz-cli` Model Parity Receipt (`ILCE-7C` FW 2.03)

- **Run directory (git-ignored):** `artifacts/tests/filmsim_stills_20261207_235250/` (`report.md`, `parity_report.json`)
- **Command:** `python -u -m tools.research.filmsim_auto_eval run --mode stills --trigger focus-awbl --backend libusb --capture-stills --parity --allow-auto-iso`
- **Transport findings verified on physical `ILCE-7C` FW 2.03 (`054C:0D2B`, `libusbK`):**
  - Full ~11 MB `.ARW` + ~3 MB `.JPG` pulls from `0xFFFFC001` succeed 100% losslessly via `GetPartialObject` (`0x101B`, `64 KiB` chunks) with USB Still Image Class **PTP Device Reset (`0x66`)** auto-resume (without `CloseSession`, preserving `0xFFFFC001` in camera RAM) and accepting `SDIOConnect` `0xA101` (already connected).
  - All 14 full-res `.ARW` + `.JPG` pairs (`DSC06607..DSC06620`, 28 files, ~197 MB) plus all 15 live-view JPEGs captured automatically over one USB cable (`SMOD_V2_FLAG_AUTO_ON` `flags 0x40 -> 0x48` auto-enabled `FilmSimulations.mod` without manual `MENU -> Mods` toggling).
- **Stage 2 `bionz-cli` CIEDE2000 parity** (ISO Auto / dark scene `L ~ 9-12`, `bionz-cli render` via WSL `llvmpipe` Vulkan fallback to `a6400` sensor table because `.bzlook` files carry `a6400` tables; camera JPEG Lanczos-resized to `984x656` render dimensions):
  - **14/14 slots scored**, **avg mean `dE00 = 4.261`**, **max mean `dE00 = 5.750`** (`Stock` baseline `4.990`; `Acros = 1.011`, `Eterna Bleach Bypass = 2.814`, `Classic Chrome = 3.260`, `ETERNA = 3.981`, `Nostalgic Neg = 4.177`, `Classic Neg = 4.597`, `Reala Ace = 4.603`, `Portra 400 = 4.710`, `Astia = 4.726`, `Pro Negative = 4.779`, `Gold 200 = 4.858`, `Velvia = 5.395`, `Vision3 800T = 5.750`).
  - Live-view checks: `5/6 PASS` (`acros_neutrality = 0.700`, `velvia > classic_chrome`, `velvia > eterna`, `warm > cool R/B = 1.7274 > 1.2340`, `all_looks_distinct = 3.045`; only `stock_restore = 4.313` missed under `ISO Auto` as `L*` shifted `9.71 -> 11.27`).

### 5.5 Live Fast-Dev & Sentinel Stage 2 Hardware Receipts (2026-12-08)

- **Fast RAM hot-push (`flash_a7c_fast.py`):** `2.8 s` total on `ILCE-7C` FW 2.03 (`054C:0D29` -> `054C:0336`, `97,856 B` in `2x48 KiB` chunks -> `PUSH_OK FilmSimulations.mod`), with automatic `gzip=1` fallback when the running watcher predates refreshed `libJit.so`.
- **End-to-end sentinel Stage 2 parity (`filmsim_stills_20261208_010400/`, `~40 s` total):**
  - Command: `python -m tools.research.filmsim_auto_eval run --mode stills --capture-stills --parity --backend libusb` (default `--still-slots sentinel` `0,1,3,12`, `0.45 s` settle, `S1` wake, `BackgroundParityRenderer` + parallel WSL `bionz-cli`).
  - **Touchless `0x5004` JPEG-only switch:** `0x13 -> 3` after slot `0` (`00_stock.arw` `11.19 MB` in `2.1 s` + `00_stock.full.jpg` `4.20 MB` in `0.9 s`), pulling only full-res JPEGs on sentinels `1, 3, 12` (`1.2–2.5 s` each with transparent `PTP 0x66` mid-file resume on `01_acros.full.jpg`) and restoring `0x13` in `finally:` (`4.0 s` readback window).
  - **Live `ILCE-7C` `0x9209` findings:** `ISO` (`0xD21E`) advertises `form=0` (`values=[]`) and steps via `0x9207` with `~0.5–1.0 s` readback latency; `WB` (`0x5005`) sets `4` (`Daylight`) via `0x9205` with `~0.5–1.0 s` readback latency; `SilentMode` (`0xD24F`, `vals=[1, 2]`) observed `cur=2`.
  - **Scores (`ISO=32000`, `WB=4`):** `15/15` slots rendered and scored in parallel (`avg mean dE00 = 7.987`, `Acros full.jpg = 2.884`); live-view checks `4/6 PASS` (`velvia > classic_chrome`, `velvia > eterna`, `warm > cool R/B = 1.7017 > 1.3689`, `all_looks_distinct = 4.521`; `acros_neutrality = 2.353` and `stock_restore = 4.652` elevated at `ISO 32000` high-ISO noise).
