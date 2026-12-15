# EShutterSpeed (`SMOD v2 + SMNU`) — Sony ILCE-7C FW 2.03 (`a7c_203`)

| | |
| :--- | :--- |
| **Status** | **Hardware-verified on `ILCE-7C` FW 2.03 up to `1/25600 s` (`1/25000` dial)** via linear `.ARW` receipts (`Section 10`) |
| **Target** | `ILCE-7C` FW 2.03 (`a7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`) |
| **Submenu (`SMNU`)** | `Max Speed`: `1/8000 s` (`0x1D00`, default) \| `1/16000 s` (`0x1E00`) \| `1/25000 s` (`0x1EAA`, EXIF `1/25600`, verified `IMX410` physical limit)<br>`Silent Mode`: `Hybrid M+E` (default: auto-switches Mechanical/EFCS <= `1/4000 s` <-> Silent > `1/4000 s` in `A`/`P` and `M`/`S` with Flash/BULB/CWB/S1/LiveView guards & 1.05 s hysteresis) \| `Auto On` (enables Silent on ON, restores Off on OFF) \| `Manual` (zero-thread pure unlock) |
| **Coexistence** | Zero `libObj.so` / `viewUnified2.so` hooks; coexists cleanly with `SilentShutterUnlock`, `FilmSimulations` v3, and `MenuTouchFull` |
| **How to revert** | Toggle `OFF` in `MENU -> Mods`, or power off (`MlBusApi` `KEY_POWER_OFF` H01 listener restores stock bytes; cold boot always reloads clean `av-cam.bin`) |
| **Diagnostics** | `/tmp_bt/mods/eshutter_speed.log` |

## Safety Invariants

- **Zero `BK4` RAM mutation:** All `BK4` RAM copies (`0x644d6cde`, `0x644d99f4`, `0x644d4e54`) remain stock `0x1C00` (`1/4000 s`) at all times, eliminating any cross-core race window.
- **Electronic/Silent gate only:** The `av-cam.bin` code cave (`PA 0x035c6600`, 256 B) only lifts the ceiling when `([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)`. Mechanical, EFCS, and Custom WB Set display remain strictly capped at `1/4000 s`.
- **Fail-closed preflight:** Verifies the `ORIL` header, clean/owned cave bytes, and exact `prev`/`cur`/`next` 32-bit words at all 5 aligned hook sites before writing a single byte, with automatic rollback on write error.

## Build & Offline Verification

```powershell
wsl.exe -d Ubuntu-24.04 -- bash -lc "cd /path/to/bionz-x-research && bash mods/eshutter_speed/build_wsl.sh /tmp/eshutter_build --install"
python -m unittest tests.test_eshutter_speed_unicorn -v
```

See [docs/plans/ilce-7c-eshutter-speed-and-hybrid-auto.md](../../docs/plans/ilce-7c-eshutter-speed-and-hybrid-auto.md) for the full reverse-engineering analysis and physical `.ARW` RAW linearity test protocol.
## Hands-Free Automated Test (PC Remote)

Switch the camera to **PC Remote** (`M` mode, **Silent Shooting ON**, **RAW**), lay it flat facing a steady daylight/DC target, and run:

```powershell
python -m tools.research.eshutter_auto_eval probe --target ilce_7c_203
python -m tools.research.eshutter_auto_eval run --target ilce_7c_203 --lock-mf
```
