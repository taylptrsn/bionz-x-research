# StillsIQ (`StillsIQ.mod` / `STILLSIQ.MOD`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).
> **Scope:** Unified camera-side Tier 1/2 stills IQ mod. Keeps Look Lab calibration (host-side), `PerfFix`/`LruBump` (UI/cache), and `SilentShutterUnlock` (`ExcMgr` hooks/`RLC1`) separate.

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) performing a **single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000`**, a **single `dsb sy`**, and **one clean `OFF` restore** across all four `IMX410` sites plus optional `MS_BIND` detach on `/usr/sabin/dcv_psf_table_still.bin`.

## Submenu (`SMNU`, 4 Items)

| # | Item | Options | Target / Notes |
| :-: | :--- | :--- | :--- |
| **0** | `DualGain` | `Auto (OPD)` \| `Stock` \| `Force HCG` \| `Force LCG` | `PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46` (pixel-verified `E2600037`) |
| **1** | `ETTR Margin` | `-0.5 EV` \| `-1.0 EV` \| `0.0 EV` | `9×11` linear AE OPD ring (`PA 0x0447cb38` + `0x04494e04`/`0x04495668`), VD-atomic `idx` double-read, `√2 = 1.4140625×` (`E2600042`). *`SIQ_CEIL_00_EV = 65535` awaits clipped-ARW2 calibration.* |
| **2** | `Readout` | `Auto (Stock)` \| `Force 1H2H (14b)` \| `Force 1H1H (12b)` | `PA 0x037b1e4e` (`b2 7a` → `02 22` / `01 22`, byte-exact `E2600041`). *Defaults to `Auto (Stock)` pending Silent ARW2 LSB/shadow A/B.* |
| **3** | `Still Detail` | `Stock` \| `Natural 75%` \| `Soft 50%` \| `Subtle 87.5%` | `MS_BIND` `/usr/sabin/dcv_psf_table_still.bin` (`57,848 B`, `IMX157`, `5×4`, `11×7`, stride `1600`, stock FNV `0x550a9864`, `E2600042`). |

Diagnostics log: `/tmp_bt/mods/stills_iq.log`.

## Artifact

- File: `mods/stills_iq/StillsIQ.mod` (`3,396 B`, `code_bytes=2,768`, `bss=40`, `flags=0x20`)
- SD filename: `STILLSIQ.MOD`
- SHA-256: `25e527990607d631cb6af2a57c16ba3a7aa5e1dbb86f279a301afa1be225d2b6`

## Build & Offline Verification

```bash
bash mods/stills_iq/build_v2_macos.sh
./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v
```
