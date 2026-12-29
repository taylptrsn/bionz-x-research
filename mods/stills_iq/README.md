# StillsIQ (`StillsIQ.mod` / `STILLSIQ.MOD`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).
> **Scope:** Unified camera-side Tier 1/2 stills IQ mod. Keeps Look Lab calibration (host-side), `PerfFix`/`LruBump` (UI/cache), and `SilentShutterUnlock` (`ExcMgr` hooks/`RLC1`) separate.

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) performing a **single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000`**, a **single `dsb sy`**, and **one clean `OFF` restore** across the 3 verified `IMX410` `Mconv` sites plus optional `MNT_DETACH` on `/usr/sabin/dcv_psf_table_still.bin`.

## Submenu (`SMNU`, 4 Verified Items)

| # | Item | Options | Target / Calibration |
| :-: | :--- | :--- | :--- |
| **0** | `DualGain` | `Auto (OPD)` \| `Stock` \| `Force HCG` \| `Force LCG` | `PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46` (pixel-verified `E2600037`; live 5 Hz OPD watcher with 3-tick `600 ms` debounce + gain-compensated hysteresis: `> 231,368` → LCG, `< 32,000` from LCG / `< 115,684` from Stock → HCG) |
| **1** | `ETTR Margin` | `-0.5 EV` \| `-1.0 EV` \| `0.0 EV` | `9×11` linear AE OPD ring (`PA 0x0447cb38` + `0x04494e04`/`0x04495668`), VD-atomic double-read, `√2 = 1.4140625×`. **Physically calibrated against hard-clipped ARW2 (`DSC01496.ARW`, `55.80%` clipped): `w2_max = 462,735`, `w1_max = 65,520`, `w2/w1 = 9.416`** (`E2600047`). |
| **2** | `Still Detail` | `Stock` \| `Natural 75%` \| `Soft 50%` \| `Subtle 87.5%` | `MS_BIND` `/usr/sabin/dcv_psf_table_still.bin` (`57,848 B`, `IMX157`, `5×4`, `11×7`, stride `1600`, stock FNV `0x550a9864`, `E2600042`). |
| **3** | `ETTR HUD` | `On` \| `Off` | Live 5 Hz top-right RGBA4444 OSD pill (`(472, 10, 156, 26)` on `/dev/stream` `0x22AB2000`/`0x22B48000`) with per-tick `/proc/self/maps` rescan; shows live OPD headroom (`+X.Y HCG`/`LCG`/`STK` or conservative `CLIP`, green/amber/red). Note: `Force HCG`/`LCG` shift live-OPD-to-RAW by `~2 EV` vs Stock (`E2600047`/`E2600050`). Erases cleanly on `Off`/`OFF`. |

> **`Readout` (`ADnum`, `PA 0x037b1e4e`) intentionally pruned:** Silent-shutter `cRAW` A/B (`E2600044`: `DSC04242`/`43`/`44`) showed identical `mod 4` LSB distribution (`[~54.3%, 0%, ~45.7%, 0%]`) and noise floor across `Stock`, `Force 1H2H`, and `Force 1H1H`.

Diagnostics log: `/tmp_bt/mods/stills_iq.log`.

## Artifact

- File: `mods/stills_iq/StillsIQ.mod` (`6,084 B`, `code_bytes=5,456`, `bss=80`, `flags=0x20`)
- SD filename: `STILLSIQ.MOD`
- SHA-256: `c2312906459b5d039636cc7b555c0f6919bac88528498e576b1ed0104cae291b`

## Build & Offline Verification

```bash
bash mods/stills_iq/build_v2_macos.sh
./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v
```
