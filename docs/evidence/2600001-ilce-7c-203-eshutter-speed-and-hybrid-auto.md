# E2600001 — Sony ILCE-7C FW 2.03 `EShutterSpeed.mod` (`1/8000`–`1/25600 s` + `Hybrid M+E`) Hardware Verification & Release Qualification

- **Date:** 2026-12-20 *(physical sweeps captured 2026-12-14 & 2026-12-15; formalized from [ilce-7c-eshutter-speed-and-hybrid-auto.md](../plans/ilce-7c-eshutter-speed-and-hybrid-auto.md) §10–§11)*
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical`
- **Target:** Sony `ILCE-7C` FW `2.03` (`ilce_7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`, serial `D010204E9039`)
- **Shipped binary:** `mods/ilce_7c_203/EShutterSpeed.mod` (`7,924` B, `SMOD v2 + SMNU`, `sha256:df65a78873a7d6e11dda117f91fdd155a49747e1eb55b76fd7e5735616e5b01a`, tracked in `mods/freshness_manifest.json`)
- **Automated evaluation & tests:** `tools/research/eshutter_auto_eval.py`, `tools/research/arw_linearity_check.py`, `tests/test_eshutter_speed_unicorn.py`, `tests/test_eshutter_auto_eval.py`, `tests/test_mod_manager.py`

## 1. Architecture & Safety Invariants

- **Lock-free `av-cam.bin` code cave (`PA 0x035c6600`, `256` B):** Zero `BK4` RAM mutation (`0x644d6cde`, `0x644d99f4`, `0x644d4e54` remain stock `0x1C00` = `1/4000 s` at all times).
- **Electronic/Silent gate only:** The cave lifts the shutter ceiling only when `([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)` (`custom_wb_setting_display == 0` and `SilentShooting == 1` or `shutterType == 2`). Mechanical, EFCS, and Custom WB Set display remain strictly capped at `1/4000 s`.
- **Fail-closed preflight & clean teardown:** Verifies `ORIL` header, clean/owned cave bytes, and exact `prev`/`cur`/`next` 32-bit words at all 5 aligned hook sites before writing, with rollback on write error and `MlBusApi` `"BUS1"` `KEY_POWER_OFF` listener restoring stock words and zeroing the cave on shutdown.
- **Flat 1-tap `SMNU` radio menu (`Off` | `1/8000 s` `0x1D00` | `1/16000 s` `0x1E00` | `1/25000 s` `0x1EAA`, EXIF `1/25600`):** **`1/32000 s` (`0x1F00`) is intentionally excluded** because physical `.ARW` sweeps (§2.3) prove the `IMX410` electronic exposure hits a physical floor near `1/25600 s` (`~41.6 µs`).

> [!WARNING]
> **Physics limitation:** Shorter electronic shutter exposure time does **not** shorten the `IMX410`'s `~36 ms` rolling-shutter sensor readout. Fast shutter speeds (`1/8000`–`1/25600 s`) therefore do **not** eliminate rolling-shutter distortion on fast-moving subjects or horizontal banding under flickering artificial light / PWM LEDs.

## 2. Physical `.ARW` Hardware Receipts (`ILCE-7C` FW `2.03`)

All sweeps were captured via hands-free PC Remote (`054C:0D2B`, `libusb`) with `tools/research/eshutter_auto_eval.py` and decoded linearly with `tools/research/arw_linearity_check.py` (`black_level = 512.0`, `clip = 0.0000`).

### 2.1 Positive Mechanical / EFCS Safety Control
- With `E-Shutter Speed = ON` and **`Silent Shooting = Off`**, both the physical rear shutter dial and PC Remote `0xD20D` remained strictly capped at **`1/4000 s`** (`0x1C00`) with zero faults.

### 2.2 Indoor High-Gain Linearity (`ISO 8000`, `f/5.0` & `f/1.8`, 2026-12-14)
- **`1/8000 s` (`artifacts/tests/eshutter-live-20261214-f18/receipt.json` & `run2`):** `0.000 EV` flicker at `1/4000 s`; `1/2000 -> 1/4000` `+1.000 EV`, `1/4000 -> 1/8000` `+0.977 EV` (and `+1.000 EV` / `+1.000 EV` on steady non-PWM ambient edge).
- **`1/16000 s` (`artifacts/tests/eshutter-live-20261214-16000/receipt.json`):** `0.0000 EV` ROI flicker (`0.0027 EV` receipt); `1/2000 -> 1/4000 -> 1/8000 -> 1/16000` measured `+0.989`, `+0.973`, `+0.925 EV` (`<= 0.03 EV` normalized `mid` vs `bot` band tracking).

### 2.3 `1/20000`–`1/32000 s` Quantization & `IMX410` Physical Floor (`ISO 8000`, `f/1.8`)
- **`artifacts/tests/eshutter-live-20261214-32000/receipt.json` (`0.0000 EV` flicker at `1/4000 s`):**
  - `1/16000 -> 1/20000` (`50.00 µs` nominal, `54.24 µs` effective): **`+0.329` / `+0.332 EV`** vs `+0.322 EV` expected (`PASS`).
  - `1/20000 -> 1/25600` (`39.06 µs` nominal, `42.24 µs` effective): **`+0.355` / `+0.361 EV`** vs `+0.356 EV` expected (`PASS`, within `0.007 EV`).
  - `1/25600 -> 1/32000` (`31.25 µs` nominal, `41.61 µs` effective): **`+0.026` / `+0.021 EV`** vs `+0.322 EV` expected (`+0.000 EV` on `bot_band` and `right_edge`) — proving the `IMX410` physical floor at `~1/25600 s` (`~41.6 µs`) with a `~4.5 µs` pulse offset.

### 2.4 Outdoor Daylight Base-ISO Characterization (`ISO 100`, `f/1.8`, Low Conversion Gain, 2026-12-15)
- **Sweep 1 (`artifacts/tests/eshutter-live-daylight-iso100/receipt.json`, `0.013 EV` flicker):** `5/5` linear steps PASS across `1/2000 -> 1/25600 s` (`+0.981`, `+0.974`, `+0.926`, `+0.322`, `+0.337 EV`); weighted linear-fit pulse offset `+4.50 µs` (`all_med`, `42.41 µs` effective at `1/25600 s`, matching `ISO 8000` within `0.3 µs`).
- **Sweep 2 (`artifacts/tests/eshutter-live-daylight-iso100-flat/receipt.json`, `0.000 EV` flicker):** `5/5` linear steps PASS (`+0.986`, `+0.971`, `+0.918`, `+0.329`, `+0.297 EV`), weighted pulse offset `+4.90 µs` (`g_med`), normalized `top/bot` band stability within `-0.036 to +0.009 EV` across a `12.8×` shutter span (zero measurable daylight readout charge-leakage gradient).
- **Sweep 3 (`artifacts/tests/eshutter-live-daylight-iso100-specular/receipt.json`, `6.7 EV` in-frame DR):** Deep shadows (`p01`), midtones (`p50`), and highlights (`p99`, `max = 5392 DN`) track linearly across `1/4000`, `1/16000`, `1/25600 s` with zero black-level shift (`bl = 512`) and sub-1 DN dark-strip horizontal banding RMS (`1.18`, `0.70`, `0.63 DN`).

## 3. Phase 2 `Auto On` & `Hybrid M+E` Verification & Release Coexistence

- **Physical `Hybrid M+E` & `Auto On/Off` (2026-12-15):** Verified live on `ILCE-7C` FW `2.03` with `"BUS1"` `core.bin`: automatic `Auto On` / `Auto Off` toggling of `Silent Shooting` (preserving manual user `Silent = On`), automatic Mechanical (`<= 1/4000 s`) <-> Silent (`> 1/4000 s`) switching on bright-scene overexposure in `A` mode, seamless dial-up past `1/4000 s` in `M` mode via `MlBusApi` `KEY_DIAL_CW`, and `7`-tick hysteresis + immediate Flash revert back to Mechanical/EFCS.
- **Offline Unicorn & Release-Combination Coexistence:**
  - `tests/test_eshutter_speed_unicorn.py` + `tests/test_eshutter_auto_eval.py`: `9/9 PASS`.
  - Registered in `BUILTIN_RUNTIME_MODS_ILCE7C_203` (`src/a6400/mod_manager/catalog.py`) as `eshutter_speed` (`status="verified"`).
  - Verified in `tests/test_mod_manager.py` (`TestIlce7c203EShutterSpeedRelease`) that the 4-mod release combination (`EShutterSpeed.mod` + `SilentShutterUnlock.mod` + `FilmSimulations.mod` + `MenuTouchFull.mod`) parses cleanly via `parse_smod()` with zero `im.elf` hook-target collisions (`EShutterSpeed.mod` installs `0` `im.elf` hooks) and zero `EXC1` mutual-exclusion conflicts.
