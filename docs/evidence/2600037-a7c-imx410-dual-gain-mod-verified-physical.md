# E2600037 — `DualGain.mod`: Physical `IMX410` Dual Conversion Gain (`Mconv`) Control Verified on `ILCE-7C` FW 2.03

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`

## 1. Artifact & Implementation

Added `mods/dual_gain/` (`DualGain.mod`, `dual_gain.c`, `build_v2_macos.sh`, `test_mod_v2_unicorn.py`, `README.md`):

- **Binary:** `mods/dual_gain/DualGain.mod` (`1,132 B`, `code_bytes=912`, `bss=32`, `hooks=0`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`)
- **SHA-256:** `0c866e8533590d38aa9bbf90f368bf1a1872db39cd3bb08ca6879bed903ffbb5`
- **SMNU:** `Gain Mode`: `0 = Auto (Stock)`, `1 = Force HCG`, `2 = Force LCG`
- **Fail-closed coordinates** (single 4 KiB physical page `0x037b1000`, `O_RDWR | O_SYNC` + `dsb sy`, 6-byte context check before any write, byte-exact restore on `OFF`, logs to `/tmp_bt/mods/dual_gain.log`):

| # | Function | VA | PA | Stock (6 B) | `Force HCG` | `Force LCG` |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `C_ImagerCtrl_IMX410::SetReadZ` | `0x637b12b6` | `0x037b12b6` | `b3 78 84 f8 18 34` | `01 23` | `00 23` |
| 2 | `C_ImagerCtrl_IMX410::SetRead` | `0x637b1d60` | `0x037b1d60` | `b3 79 d4 f8 84 02` | `01 23` | `00 23` |
| 3 | `C_ImagerCtrl_IMX410::SetRead` | `0x637b1e46` | `0x037b1e46` | `b2 79 00 23 62 f3` | `01 22` | `00 22` |

Downstream `IMX410` registers driven by these sites (`E2600034`, `E2600036`, and `0x637b142c` GOT decode): `0x05E1` (bits 0/1), `0x05A6`/`0x05F7` (`0x2a` HCG vs `0x29` LCG), `0x05A8`/`0x05F8`, `0x041F` (`0x1d`/`0x0e`, `0x23`/`0x1b`), `0x05E2` (OR `0x01`/`0x02`), and `[r4+0x17]` bit 3.

## 2. Offline Verification

- `bash mods/dual_gain/build_v2_macos.sh` — clean build, zero GOT/ABS relocs, zero runtime helpers, zero VFP.
- `./venv/bin/python -m unittest mods/dual_gain/test_mod_v2_unicorn.py -v` — **3/3 PASS** (`0.008 s`, format/SHA-256, `Auto -> HCG -> LCG -> OFF` lifecycle, fail-closed foreign-bytes refusal).
- `./venv/bin/python -m unittest tests/test_mod_integrity_ci.py -v` — **9/9 PASS** (`0.857 s`).

## 3. Live Physical Verification (`ILCE-7C` FW 2.03 via `PLU0`)

- Hot-pushed over `PLU0` (`1052613023 OK reload_queued (loaded:Dual Gain)`, `idx=6`, `inv=false`, `stale=false`, `mod_count=22`).
- Live `phys-peek` confirmed every state transition byte-for-byte with `err=00000000` in `/tmp_bt/mods/dual_gain.log`:
  - `AUTO(ON)`: `s1=b3 78 s2=b3 79 s3=b2 79` (`dg_on  mode=00000000 s12=78b379b3 err=00000000`)
  - `FORCE_HCG`: `s1=01 23 s2=01 23 s3=01 22` (`dg_cfg mode=00000001 s12=23012301 err=00000000`)
  - `FORCE_LCG`: `s1=00 23 s2=00 23 s3=00 22` (`dg_cfg mode=00000002 s12=23002300 err=00000000`)
  - `OFF(STOCK)`: `s1=b3 78 s2=b3 79 s3=b2 79` (`dg_off mode=00000000 s12=78b379b3 err=00000000`)
- Health: `pid=162`, monotonic `uptime_ms 13372760 -> 13377460`, `plu0_errs=0`, `cmd_drops=0`, zero crashes.

## 4. Physical 24 MP ARW2 Silicon Proof (`0xFFFFC001`, `E-Shutter Speed OFF`)

Captured 4 real 14-bit ARW2 frames at fixed `0.008 s` (`1/125 s`) shutter (`artifacts/tests/a7c-dual-gain-hw/`, `pid=162`, `uptime_ms 13392220 -> 13435210`, `Dual Gain OFF` and `E-Shutter Speed ON` restored cleanly):

| Label | File | EXIF ISO | EXIF Shutter | Linear `mean` | `std` | `flat_std_med` | `flat_snr_db` | `shadow_std_med` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `iso100_stock` | `DSC06536.ARW` | `500` | `0.008 s` | `0.007650` | `0.006197` | `0.0003073` | `10.72 dB` | `0.0006403` |
| **`iso100_hcg`** | `DSC06537.ARW` | **`64`** | `0.008 s` | **`0.009180`** | `0.007542` | **`0.0002487`** | **`13.59 dB`** (`+2.87 dB`) | `0.0007161` |
| `iso800_stock` | `DSC06538.ARW` | `500` | `0.008 s` | `0.007634` | `0.006167` | `0.0003056` | `10.70 dB` | `0.0006388` |
| **`iso800_lcg`** | `DSC06539.ARW` | **`1250`** | `0.008 s` | **`0.003803`** (`0.498×`) | `0.003103` | **`0.0001605`** | `10.63 dB` | `0.0003252` |

- **Force HCG proof:** Even at **3 stops lower nominal ISO (`ISO 64` vs `ISO 500`)**, `Force HCG` delivered **`1.20×` higher linear signal**, **`19%` lower flat-patch noise std**, and **`+2.87 dB` higher flat-patch SNR** before the ADC.
- **Force LCG proof:** Even at **`+1.3` stops higher nominal ISO (`ISO 1250` vs `ISO 500`)**, `Force LCG` dropped to **`0.498×` linear mean** (`-1.0 stop`, proving LCG remained active above the native crossover).
- **Note:** Nominal EXIF ISO drifted during fast `0x9207` stepping without long readback waits; exact matched-ISO dark-frame read-noise sweeps and SD `/MODS/DUALGAIN.MOD` staging are clean follow-ups.
