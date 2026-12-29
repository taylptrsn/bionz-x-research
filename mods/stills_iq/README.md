# StillsIQ (`StillsIQ.mod` / `STILLSIQ.MOD`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).
> **Scope:** Unified camera-side Tier 1/2 stills IQ mod. Keeps Look Lab calibration (host-side), `PerfFix`/`LruBump` (UI/cache), and `SilentShutterUnlock` (`ExcMgr` hooks/`RLC1`) separate.

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) performing a **single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000`**, a **single `dsb sy`**, and **one clean `OFF` restore** across the 3 verified `IMX410` `Mconv` sites plus optional `MNT_DETACH` on `/usr/sabin/dcv_psf_table_still.bin`.

## Submenu (`SMNU`, 5 Verified Items, `--excl-group 2`)

| # | Item | Options | Target / Calibration |
| :-: | :--- | :--- | :--- |
| **0** | `DualGain` | `Auto (OPD)` \| `Stock` \| `Force HCG` \| `Force LCG` | `PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46` (pixel-verified `E2600037`; live 5 Hz OPD watcher with 3-tick `600 ms` debounce + gain-compensated hysteresis: `> 231,368` → LCG, `< 32,000` from LCG / `< 115,684` from Stock → HCG) |
| **1** | `ETTR Margin` | `-0.5 EV` \| `-1.0 EV` \| `0.0 EV` | `9×11` linear AE OPD ring (`PA 0x0447cb38` + `0x04494e04`/`0x04495668`), VD-atomic double-read, `√2 = 1.4140625×`. **Physically calibrated against hard-clipped ARW2 (`DSC01496.ARW`, `55.80%` clipped): `w2_max = 462,735`, `w1_max = 65,520`, `w2/w1 = 9.416`** (`E2600047`). |
| **2** | `Still Detail` | `Stock` \| `Natural 75%` \| `Soft 50%` \| `Subtle 87.5%` | `MS_BIND` `/usr/sabin/dcv_psf_table_still.bin` (`57,848 B`, `IMX157`, `5×4`, `11×7`, stride `1600`, stock FNV `0x550a9864`, `E2600042`). |
| **3** | `ETTR HUD` | `On` \| `Off` | Live 5 Hz top-right RGBA4444 OSD pill (`(472, 10, 156, 26)` on `/dev/stream` `0x22AB2000`/`0x22B48000`) with per-tick `/proc/self/maps` rescan; shows live OPD headroom (`+X.Y HCG`/`LCG`/`STK`, `E±N` when Auto-ETTR shifts EC, `CLIP`, or `SP!` when `Ydet` specular guard triggers). Erases cleanly on `Off`/`OFF`. |
| **4** | `Auto-ETTR` | `Off (HUD)` \| `On (0.2% Sp)` \| `On (0.5% Sp)` \| `On (OPD)` | Default `Off (HUD)`. Drives RAM-only `LiroSeq` `sc_ExposureBias` (`PA 0x044b6360`, `SW=1` `0x044b635f`, `Step=1` `0x044b6364`, `±0.3 EV` deadband, 3-tick `600 ms` consistent-direction debounce, `[-9,+6]` clamp, `600 ms` DualGain cooldown) with **40-bin `PQD_Ydet` specular guard** (`PA 0x044b9f40`/`0x044ba088`, write idx `PA 0x044ba1d0`, read bank `idx ^ 1`, physically verified hard-clip **bin `31`**, `sum = 50,274 px`, `total <= 1,000,000` + `uint64_t` overflow guard). `ev10` steps run only when `cur_dg == STOCK` (preventing `HCG -> LCG` `~5.3×–5.9×` OPD-shift overexposure); `Ydet` specular pull-down runs in all modes. Restores exact pre-mod `sc_ExposureBias` immediately on `Off`/`OFF` (non-silent error return). |

> **`Readout` (`ADnum`, `PA 0x037b1e4e`) intentionally pruned:** Silent-shutter `cRAW` A/B (`E2600044`: `DSC04242`/`43`/`44`) showed identical `mod 4` LSB distribution (`[~54.3%, 0%, ~45.7%, 0%]`) and noise floor across `Stock`, `Force 1H2H`, and `Force 1H1H`.

Diagnostics log: `/tmp_bt/mods/stills_iq.log`.

## Artifact

- File: `mods/stills_iq/StillsIQ.mod` (`7,088 B`, `code_bytes=6,312`, `bss=104`, `flags=0xa0`, `excl_group=2`)
- SD filename: `STILLSIQ.MOD`
- SHA-256: `ce993a5dd6f9cc9f43ac7acd03c3127f82877d846ae4a62cbe5cd523df85f5bc`

## Build & Offline Verification

```bash
bash mods/stills_iq/build_v2_macos.sh
./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v
```
