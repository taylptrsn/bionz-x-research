# EShutterSpeed v2 (`SMOD v2 + 4-Row SMNU`) — Sony ILCE-7C FW 2.03 (`a7c_203`)

| | |
| :--- | :--- |
| **Status** | **Ceiling (`1/8000`–`1/25600 s`): hardware-verified** on `ILCE-7C` FW 2.03 via linear `.ARW` receipts. **Variable Shutter Speed (`Sites 6–11`, `ESS2` 512 B cave): offline Unicorn-verified** against real `ILCE-7C 2.03` `av-cam.bin` instructions (`tests/test_eshutter_speed_unicorn.py`); physical `.ARW`/`.MP4` anti-flicker test pending. |
| **Target** | `ILCE-7C` FW 2.03 (`a7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`) |
| **Menu (`SMNU` 4-row)** | **Max E-Shutter:** `1/8000 s` \| `1/16000 s` \| `1/25000 s` \| `Stock (1/4000)`<br>**Var. Shutter:** `Off` \| `On (Live Tune)` \| `1/48.0 (24p)` \| `1/47.95 (23.98)` \| `1/100.0 (50Hz)` \| `1/120.0 (60Hz)`<br>**Fine Step:** `0.1 Fine` \| `0.5 Medium` \| `Exact 1H`<br>**Live HUD/Key:** `Menu+Hold DN` \| `Menu Only` \| `HUD Off` |
| **Live-View Controls** | While `Var. Shutter` is armed: **Dial / Wheel / `LEFT` / `RIGHT`** = fine step; **`UP` / `DOWN`** = `×2` / `÷2` harmonic jump; **`CENTER`** = lock (`S1`/`S2`/`MENU`/`PLAYBACK` also auto-lock & pass through). Long-press **`DOWN` (0.6 s)** re-arms Live Tune when `Live HUD/Key = Menu+Hold DN`. |
| **HUD & EXIF Note** | Sony's native shutter text and `.ARW`/`.MP4` EXIF `ExposureTime` continue to report the dialed base speed because `viewUnified2.so` on `ILCE-7C 2.03` omits `HighResoShut`. The RGBA4444 Live-View pill (`x=212, y=92`) displays the exact active fractional denominator (`VS 1/100.3`, `VS 1/48.0`, or amber `VS MECH!`). |
| **Coexistence** | Zero `libObj.so` / `viewUnified2.so` hooks; coexists cleanly with `SilentShutterUnlock`, `FilmSimulations` v3, and `MenuTouchFull` |
| **How to revert** | Toggle `OFF` in `MENU -> Mods` (disables `var_ctrl`, stops worker, unsubscribes `MlBusApi`, restores all 11 hook sites, zeroes cave); cold boot always reloads clean `av-cam.bin`. |
| **Diagnostics** | `/tmp_bt/mods/eshutter_speed.log` |

## Safety Invariants

- **Zero `BK4` RAM mutation:** All `BK4` RAM copies (`0x644d6cde`, `0x644d99f4`, `0x644d4e54`) remain stock `0x1C00` (`1/4000 s`) at all times.
- **Electronic/Silent & Movie gate only:** The `av-cam.bin` code cave (`PA 0x035c6600`, 512 B, magic `"ESS2"`) only lifts the ceiling (Sites 1–5) when `CWB == 0`, `tv_elec_max > 0x1C00`, and `Silent == 1 || shutterType == 2`. Variable Shutter (Sites 6–11) uses a lock-free double-buffered ping-pong slot selector (`cave + 0x1F0`: `0=off`, `1=bank0@0x1D0`, `2=bank1@0x1E0`) and activates strictly when `CWB == 0` and one of: Movie/S&Q (`([0x644b6290]-1) <= 2`), active Movie REC (`[0x644b6264] == 1`), or Silent/Electronic Still (`[0x644b641c] == 1 || [0x644b6420] == 2`). Mechanical/EFCS stills remain 100% stock.
- **Movie-aware Hybrid M+E Auto:** Never calls `SetSilentUI` while in Movie/S&Q or active Movie REC, and never auto-reverts `Silent = On` while `Var. Shutter` is enabled in Stills mode.
- **Fail-closed preflight:** Verifies the `ORIL` header, clean/owned `"ESS2"` cave bytes, and exact `prev`/`cur`/`next` 32-bit words at all 11 aligned hook sites before writing a single byte, with automatic rollback on write error.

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
