# EShutterSpeed v3 (`SMOD v2 + 8-Row SMNU`) — Sony ILCE-7C FW 2.03 (`a7c_203`)

| | |
| :--- | :--- |
| **Status** | **Hardware-verified on physical `ILCE-7C` FW 2.03 (`2a3753cc…`, `code_bytes=28,328`, `29,500 B`):** Extended ceiling (`1/8000`–`1/25600 s`) via linear `.ARW` receipts & live LCD; **Variable Shutter Speed v3 (`Sites 6–16`, `ESS2` 640 B cave v4 single-word `var_us_q8`/`var_tv_q8` IPC, RTOS I-cache-safe `es_off()` pass-through disarm), Auto Scan v3 (`9×11` linear hardware AE OPD ring `PA 0x0447CB38`/`0x04494E04`/`0x04495668`, `corr=0.9893` vs Live View JPEG, `log2_q8` `Q12` stop scoring + live-measured `T_lv` reference subtraction, `"ESD2"` profile dump, live silicon lock `1/160.0 -> 1/174.699 s` `etemp 139->4`), and pure-`us_q8` subharmonic Dial Sync:** verified both offline (Unicorn `9/9 OK` `Parts A–G` + coexistence + `ES_ALIGN8_GUARD=1`) and live on physical `ILCE-7C` FW 2.03 (`PrismLink --ptp`, zero reboots across hot-reload, scan, and `disable`/`enable`). |
| **Target** | `ILCE-7C` FW 2.03 (`a7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`) |
| **Menu (`SMNU` 8-row)** | **Max E-Shutter:** `1/8000 s` \| `1/16000 s` \| `1/25000 s` \| `Stock (1/4000)`<br>**Var. Shutter:** `Off` \| `On (Live Tune)` \| `1/48.0 (24p)` \| `1/47.95 (23.98)` \| `1/100.0 (50Hz)` \| `1/120.0 (60Hz)`<br>**Auto Silent:** `On` *(default)* \| `Off (Warn)`<br>**Fine Step:** `0.1 Fine` \| `0.5 Medium` \| `Exact 1H`<br>**Live HUD/Key:** `Menu+Dpad` \| `Menu Only` \| `HUD Off`<br>**Dial Sync:** `On (Harmonic)` *(default)* \| `Off`<br>**Auto Scan:** `Ready` \| `Run Now`<br>**Scan Range:** `1 Oct (All)` *(default)* \| `+-10% (Fast)` |
| **Live-View Controls** | **Locked Live View** *(when `Live HUD/Key = Menu+Dpad`)*: **Hold `DOWN` (`0.6 s`)** = enter Live Tune; **Hold `UP` (`0.6 s`)** = run one-shot **Auto Scan** directly.<br>**While Live Tune is armed:** **Dial / Wheel / `LEFT` / `RIGHT`** = fine step; **tap `UP` / `DOWN`** = `×2` / `÷2` harmonic jump; **hold `UP` (`0.6 s`)** = run **Auto Scan**; **`CENTER`** = lock (`S1`/`S2`/`MENU`/`PLAYBACK` also auto-lock & pass through).<br>**During Auto Scan:** **`CENTER` / `S1` / `S2` / `REC`** cancels immediately and restores the previous shutter speed. Selecting **Auto Scan: `Run Now`** from `MENU -> Mods` also runs a single scan once back in Live View. |
| **HUD & EXIF Note** | Sony's native shutter text and `.ARW`/`.MP4` EXIF `ExposureTime` continue to report the dialed base speed because `viewUnified2.so` on `ILCE-7C 2.03` omits `HighResoShut`. A native-style opaque `RGBA4444` bottom shutter badge (`x=76, y=434, 140×38`, matching the adjacent Film Sims `0 FS` badge `0x222F` with zero overlap) replaces the stock shutter slot with a 2× scaled decimal readout (`1/139.9`), cyan `SCAN...` with a 3-px progress bar, green `LOCK` (`2.5 s`) / slate `OK` (`1.5 s`) confirmation flashes, amber `TUNE OK` when armed, amber-red `SLOW!` (`3.5 s`) when faster than one PWM cycle, or `MECH!`. Single-pass row compositing eliminates overdraw flicker, and `es_query_lv(st)` clears the badge once when leaving Live View (hidden in Menu, Mass Storage, and Playback). |
| **Coexistence** | Zero `libObj.so` / `viewUnified2.so` hooks; coexists cleanly with `SilentShutterUnlock`, `FilmSimulations` v3, and `MenuTouchFull` |
| **How to revert** | Toggle `OFF` in `MENU -> Mods` (disarms cave to stock pass-through `var_us_q8=0, tv_max=0x1C00`, stops worker, unsubscribes `MlBusApi`, restores all 16 hook sites in reverse order without zeroing cave code so stale RTOS I-cache `BL cave` entries execute cleanly); cold boot always reloads clean `av-cam.bin`. |
| **Diagnostics** | `/tmp_bt/mods/eshutter_speed.log`, `/tmp_bt/mods/eshutter_scan.bin` (`"ESD2"` Stage 1 `9`-row log-luma profile dump, `52 B` header + `36 B`/record) |

## Safety Invariants

- **Zero `BK4` RAM mutation:** All `BK4` RAM copies (`0x644d6cde`, `0x644d99f4`, `0x644d4e54`) remain stock `0x1C00` (`1/4000 s`) at all times.
- **Electronic/Silent & Movie gate only:** The `av-cam.bin` code cave (`PA 0x035c6600`, 640 B, magic `"ESS2"`, version `4`) only lifts the ceiling (Sites 1–5) when `CWB == 0`, `tv_elec_max > 0x1C00`, and `Silent == 1 || shutterType == 2`. Variable Shutter (Sites 6–16: Sites 6–11 for S2/main `EC_ElecShutter_Main`/`Sec`, Sites 12–16 for Live View `EE` `0x63BD5B14`/`0x63E2C824`/`0x63BD6FA4`/`0x63BD78D4`/`0x63BE4828`) uses a single-word parameter block (`cave + 0x26C var_us_q8`, `0` = off; `cave + 0x270 var_tv_q8`; writer stores `tv_q8`, `dsb`, then `us_q8`; each reader loads one aligned 32-bit word with no ABA race) and activates strictly when `CWB == 0` and one of: Movie/S&Q (`([0x644b6290]-1) <= 2`), active Movie REC (`[0x644b6264] == 1`), or Silent/Electronic Still (`[0x644b641c] == 1 || [0x644b6420] == 2`). Mechanical/EFCS stills remain 100% stock.
- **Pure canonical `us_q8` state:** Exposure time (`var_us_q8_lo`, `1/256 µs`) and harmonic anchor (`var_base_us_q8`) are canonical across stepping, presets, `es_us_q8_to_tv_q8` (`ES_LOG2_Q8_LUT`, `<= 0.002 EV` error), Auto Scan Stages 1–3, and subharmonic Dial Sync; `var_denom_x1000` is a display/telemetry shadow only. `Exact 1H` steps directly by `±4530` Q8 (`17.695 µs` on `IMX410`, zero drift, never stalls at `1/2..1/5.3 s`); `Fine`/`Medium` use symmetric piecewise thresholds with a `0.5H` floor.
- **Movie-aware Hybrid M+E Auto:** Never calls `SetSilentUI` while in Movie/S&Q or active Movie REC, never auto-reverts `Silent = On` while `Var. Shutter` is enabled in Stills mode, and caps consecutive blocked `es_hyb_on` attempts (`ES_HYBRID_MAX_FAILS = 3`, preventing `iAUTO` log spam).
- **One-Shot Auto Scan v3 (`E0647`-safe `9×11` linear hardware AE OPD ring):** Reads `av-cam.bin`'s live double-buffered `9×11` AE OPD metering ring (`EC_DetectGetIDT` `0x63b80844`: active slot index at `PA 0x0447CB38`, pointer table at `PA 0x0447AAA4` → `PA 0x04494E04`/`0x04495668`, 3 fixed `O_RDONLY | O_SYNC` 4 KiB pages with post-read `idx` tear retry; replaces `VPH ch51` which physical silicon proved carries 50% `pbl_dce` DPCM-compressed bytes). Converts 9 linear row sums to mean-centered `log2_q8` (`Q12` stop units, 100% exposure-invariant), measures live sensor period `T_lv` via `2 ms` VD-flip polling, and selects cleanly between Mode 0 (drifting flicker `max_et >= 160 Q12` → pure scene/saturation-invariant `E_temp`), Mode 1 (stationary flicker → `E_temp + E_stat(T_lv_ref)`), and Mode 2 (`L ∈ {1,2}` fallback if `T_lv` clips). Waits 4 VD flips (`>= 50 ms`) per candidate, rejects stale identical frames, averages only the winning min-diff pair, skips clamped duplicates, writes `/tmp_bt/mods/eshutter_scan.bin` (`"ESD2"`), and aborts/restores `start_us` on `S1`/`S2`, Movie `REC`, `CWB`, or `CENTER`.
- **Subharmonic-only Dial Sync:** When `Var. Shutter` is locked and `Dial Sync = On (Harmonic)`, turning the shutter dial (`ss_num/ss_den`, including `>= 1 s` speeds) snaps strictly to guaranteed flicker-free slower subharmonics (`k * var_base_us_q8`, `k = 1..16`, division-free 64-bit cross-multiplied EV distance) without overwriting `var_base_us_q8` (zero cumulative drift) and without jumping to unverified faster multiples. Gated strictly on an explicit physical dial pulse within `800 ms` and blocked during `S1`/`S2` and Movie `REC`.
- **Fail-closed preflight & RTOS I-cache-safe `es_off()`:** Verifies the `ORIL` header, clean/owned `"ESS2"` v4 cave bytes, and exact `prev`/`cur`/`next` 32-bit words at all 16 aligned hook sites before writing a single byte, with automatic rollback on write error. On disable, `es_restore_mem()` disarms the cave to stock pass-through (`var_us_q8=0, tv_max=0x1C00`) and restores all 16 hook sites without zeroing cave code, preventing unsnooped RTOS I-cache crashes on hot 60 fps Live View hooks.

## Build & Offline Verification

```bash
# Container-first cross-build (macOS / Linux):
docker run --rm -v "$PWD":/work -w /work ubuntu:24.04 bash -lc '
  apt-get update -qq && apt-get install -y -qq gcc-arm-linux-gnueabi binutils-arm-linux-gnueabi python3 >/dev/null
  bash mods/eshutter_speed/build_wsl.sh artifacts/build-eshutter-v2 --install'

# Offline Unicorn verification (executes real patched ILCE-7C 2.03 av-cam.bin code):
./venv/bin/python -m unittest tests.test_eshutter_speed_unicorn -v
```

See [docs/plans/ilce-7c-eshutter-speed-and-hybrid-auto.md](../../docs/plans/ilce-7c-eshutter-speed-and-hybrid-auto.md) for the full reverse-engineering analysis and physical `.ARW` RAW linearity test protocol.

## Hands-Free Automated Test (PC Remote)

Switch the camera to **PC Remote** (`M` mode, **Silent Shooting ON**, **RAW**), lay it flat facing a steady daylight/DC target, and run:

```powershell
python -m tools.research.eshutter_auto_eval probe --target ilce_7c_203
python -m tools.research.eshutter_auto_eval run --target ilce_7c_203 --lock-mf
```
