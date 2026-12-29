# StillsIQ (`StillsIQ.mod` / `STILLSIQ.MOD`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).
> **Scope:** Unified camera-side Tier 1/2 stills IQ mod. Keeps Look Lab calibration (host-side), `PerfFix`/`LruBump` (UI/cache), and `SilentShutterUnlock` (`ExcMgr` hooks/`RLC1`) separate.

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) performing a **single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000`**, a **single `dsb sy`**, and **one clean `OFF` restore** across the 3 verified `IMX410` `Mconv` sites plus optional `MNT_DETACH` on `/usr/sabin/dcv_psf_table_still.bin`.

## Submenu (`SMNU`, 5 Verified Items, `--excl-group 2`)

| # | Item | Options | Target / Calibration |
| :-: | :--- | :--- | :--- |
| **0** | `DualGain` | `Auto (OPD)` \| `Stock` \| `Force HCG` \| `Force LCG` | `PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46` (pixel-verified `E2600037`; live 5 Hz OPD watcher with 3-tick `600 ms` debounce + gain-compensated hysteresis: `> 231,368` → LCG, `< 32,000` from LCG / `< 115,684` from Stock → HCG) |
| **1** | `ETTR Margin` | `-0.5 EV` \| `-1.0 EV` \| `0.0 EV` | `9×11` linear AE OPD ring (`PA 0x0447cb38` + `0x04494e04`/`0x04495668`), VD-atomic double-read, strictly conservative `√2 = 1.415039×` (`425/1024 + 1023`, `0` non-conservative hits over `1.8M` inputs). **Physically calibrated against hard-clipped ARW2 (`DSC01496.ARW`, `55.80%` clipped): `w2_max = 462,735`, `w1_max = 65,520`, `w2/w1 = 9.416`** (`E2600047`). |
| **2** | `Still Detail` | `Stock` \| `Natural 75%` \| `Soft 50%` \| `Subtle 87.5%` | `MS_BIND` `/usr/sabin/dcv_psf_table_still.bin` (`57,848 B`, `IMX157`, `5×4`, `11×7`, stride `1600`, stock FNV `0x550a9864`, `E2600042`). |
| **3** | `ETTR HUD` | `On` \| `Off` | Live 5 Hz top-right RGBA4444 OSD pill (`(472, 10, 156, 26)` on `/dev/stream` `0x22AB2000`/`0x22B48000`) with per-tick & `siq_cfg_changed()` `/proc/self/maps` rescan; shows live OPD headroom (`+X.Y HCG`/`LCG`/`STK`, `E±N` / `E±!` mod-applied `1/3 EV` step delta when `cur_eb != orig_eb`, `CLIP`, or `SP!` when `Ydet` specular guard triggers). Erases cleanly on `Off`/`OFF`. |
| **4** | `Auto-ETTR` | `Off (HUD)` \| `On (0.2% Sp)` \| `On (0.5% Sp)` \| `On (OPD)` | Default `Off (HUD)`. Drives RAM-only `LiroSeq` `sc_ExposureBias` (`PA 0x044b6360`, `SW=1` `0x044b635f`, `Step=1` `0x044b6364`, `±0.3 EV` deadband, 3-tick `600 ms` direction-tracked debounce, `[-9,+6]` clamp preserving out-of-range user `orig_eb`, `600 ms` DualGain cooldown, manual dial override respect) with **40-bin `PQD_Ydet` specular guard** (`PA 0x044b9f40`/`0x044ba088`, write idx `PA 0x044ba1d0`, read bank `idx ^ 1`, `50,274 px = 294×171`, physically verified hard-clip **bin `31`**, `total <= 1,000,000` + `uint64_t` overflow guard). **`A`-mode verified (`E2600051`):** `1/320 s (+0.00 EV)` → `1/100 s (+1.70 EV)`, **`+5.98 dB` 14-bit RAW SNR**, `clip_hi_pct = 0.0137%`, stopped at `ydet_clip = 0.21%`. Note: `ev10` steps run when `DualGain = Stock` (preventing `HCG → LCG` `~5.3×–5.9×` OPD-shift overexposure); `Ydet` specular pull-down stays active in all DualGain modes. |

> **`Readout` (`ADnum`, `PA 0x037b1e4e`) intentionally pruned:** Silent-shutter `cRAW` A/B (`E2600044`: `DSC04242`/`43`/`44`) showed identical `mod 4` LSB distribution (`[~54.3%, 0%, ~45.7%, 0%]`) and noise floor across `Stock`, `Force 1H2H`, and `Force 1H1H`.

Diagnostics log: `/tmp_bt/mods/stills_iq.log`.

## Artifact

- File: `mods/stills_iq/StillsIQ.mod` (`8,336 B`, `code_bytes=7,560`, `bss=128`, `flags=0xa0`, `excl_group=2`)
- SD filename: `STILLSIQ.MOD`
- SHA-256: `3aa2cdf072c64e3ca2f8433208a084948def7abea98ff966da1017fbb2b0199c`
- v3.6 adds optional `BUS1` Live-View / Menu / Playback (`query_live_view`, `query_fn_menu`) and passive `S1` half-press (`ev_subscribe`) gating: pauses `Auto-ETTR` steps and clears the HUD pill outside Live View, gracefully falling back when `BUS1` is absent.
- v3.5 closes the final items from `REVIEW_v3_3.md`: stale `MS_BIND` one-shot `MNT_DETACH` + stock FNV re-verify on hot-reload (#5), literal `rw-s ` maps permission check (#10), and `mods/freshness_manifest.json` registration.

## Build & Offline Verification

```bash
bash mods/stills_iq/build_v2_macos.sh
./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v
```
