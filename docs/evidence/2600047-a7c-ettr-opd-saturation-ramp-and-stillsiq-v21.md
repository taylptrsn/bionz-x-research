# E2600047 — Physical ETTR `9×11` OPD Saturation Ramp (`462,735`) and `StillsIQ.mod` v2.1 Recalibration (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-29`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`3,876 B`, `code_bytes=3,384`, `bss=60`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `30cc5e5ffb6fd377600138fd7e316971da6ff76f07f35a970e4ca76afb0f1211`)

## 1. Summary

Audited `StillsIQ`'s ETTR headroom calibration with a 10-frame hands-free Silent `.ARW` saturation ramp on Sony `ILCE-7C` FW 2.03 (`PA 0x044B641C == 1`, zero mechanical shutter actuations; receipts in `artifacts/tests/ettr-audit-2026-12-28/`):

1. **True hard-clip OPD ceiling is `w2 = 462,735` / `w1 = 65,520` (`DSC01496.ARW`, `55.80%` clipped)** — **`1.98×` (~1.0 EV) higher** than `E2600044`'s linearly extrapolated `233,408` placeholder, explaining why `E2600046` observed `w2 = 442,790` right before clipping.
2. **Channel & black-floor proof:** `w2 / w1` is constant **`9.416–9.417`** across every frame; both `w1` and `w2` correlate tightly with linear luma `Y` (`r(w1, Y) = 0.970`, `r(w2, Y) = 0.962–0.970`, `w2/Y ≈ 397k–409k` in Stock). `w0` is uncorrelated (`r ≈ 0.0–0.3`). Dark floor at `1/8000 s` (`ISO 6400`) is clean: `w1 min=0 / mean=15.47`, `w2 min=0 / mean=121.82` (`0.026%` of clip).
3. **Open refinement noted honestly:** When `DualGain` is forced (`Force HCG` / `Force LCG`), `w2 / Y_blk` shifts **`~5×` higher** (`1.87–2.05M` vs `399k` Stock) while both `w2` and `.ARW` shift together by `4.52× / 3.87×`; and `9×11` block averaging lets small specular highlights clip (`0.02%` at `1/100 s`, `w2 = 124,815`). Manual-ISO (`100 / 640 / 4000`) invariance could not be swept over PTP because `0xD21E` reported `access=0` (Auto ISO).
4. **Recalibrated `StillsIQ.mod` v2.1** to the true `462,735` ceiling (`M05 = 327,203`, `M10 = 231,368`, `LCG > 231,368`, `HCG < 115,684`, gain-compensated return `LCG → HCG < 32,000`), verified `4/4` in Unicorn and live zero-oscillation (`sw_count = 2`) on `ILCE-7C` FW 2.03.

## 2. Physical Proof A — 10-Frame Silent `.ARW` Saturation Ramp & `HCG`/`LCG` Comparison

| Mode | Shutter | File | `G p99.9` | `clip%` | `w1_max` | `w2_max` | `w2 / blk_max` | `w2 / p99.9` | `w2 / w1` |
| :--- | :---: | :--- | :---: | :---: | ---: | ---: | ---: | ---: | :---: |
| Stock | `1/5000` | `DSC02521.ARW` | `0.020` | `0.00%` | `337` | `2,380` | `277,310` | `121,848` | — |
| Stock | `1/1250` | `DSC02522.ARW` | `0.074` | `0.00%` | `1,299` | `9,174` | `290,353` | `123,286` | — |
| Stock | `1/1000` | `DSC02523.ARW` | `0.099` | `0.00%` | `1,610` | `11,370` | `260,887` | `115,158` | — |
| Stock | `1/500` | `DSC02524.ARW` | `0.193` | `0.00%` | `3,592` | `25,368` | `266,064` | `131,402` | — |
| Stock | `1/400` | `DSC02525.ARW` | `0.211` | `0.00%` | `4,202` | `29,782` | `285,154` | `141,180` | — |
| Stock | `1/200` | `DSC02526.ARW` | `0.367` | `0.00%` | `8,994` | `60,702` | `307,638` | `165,306` | `9.416` |
| Stock | `1/100` | `DSC02527.ARW` | `0.634` | `0.02%` | `17,713` | `124,815` | `292,744` | `196,756` | `9.416` |
| **Stock (clip)** | **`1/5`** | **`DSC01496.ARW`** | **`1.000`** | **`55.80%`** | **`65,520`** | **`462,735`** | **`463,056`** | **`462,735`** | `9.417` |
| `Force HCG` | `1/160` | `DSC01497.ARW` | `0.360` | `0.00%` | `43,712` | `308,716` | `1,196,166` | `857,178` | `9.417` |
| `Force LCG` | `1/160` | `DSC01498.ARW` | `0.093` | `0.00%` | `9,600` | `68,336` | `1,156,748` | `737,295` | `9.416` |

Dark floor (`1/8000 s`, `ISO 6400`): `w1 = {min: 0, mean: 15.47, max: 156}`, `w2 = {min: 0, mean: 121.82, max: 1172}`.

## 3. Physical Proof B — `StillsIQ.mod` v2.1 Live 5 Hz Sweep

Hot-pushed `StillsIQ.mod` v2.1 (`3,876 B`, `30cc5e5f...`, `AUTO_ON=0`, `SIQ_CEIL_00_EV = 462,735`, `M05 = 327,203`, `M10 = 231,368`, `LCG > 231,368`, `HCG < 115,684`, `LCG → HCG < 32,000`) over `PLU0` (`pid=162`, `PA 0x044B641C == 1`):

| Step | Action | Live `max_w2` | `0x037b12b6` (`S1`) | `0x037b1d60` (`S2`) | `0x037b1e46` (`S3`) | Verdict |
| :--- | :--- | ---: | :--- | :--- | :--- | :--- |
| 1 | `ON` dark (`+9` clicks) | `22,197` | `01 23` (HCG) | `01 23` (HCG) | `01 22` (HCG) | Immediate HCG (`ev=+3.5`) |
| 2 | Bright (`+2.5 s` soak) | `271,383` | `00 23` (LCG) | `00 23` (LCG) | `00 22` (LCG) | Auto `HCG→LCG`, **0 oscillation** |
| 3 | Deadband (`0` clicks, `+1.5 s`) | `35,849` | `00 23` (LCG) | — | — | Held LCG (`35,849 > 32,000`) |
| 4 | Dark (`+9` clicks, `+1.5 s`) | `116,707` | `01 23` (HCG) | `01 23` (HCG) | `01 22` (HCG) | Auto `LCG→HCG`, **0 oscillation** |
| 5 | `OFF` | — | `b3 78` (Stock) | `b3 79` (Stock) | `b2 79` (Stock) | Byte-exact stock restore |

Exact `/tmp_bt/mods/stills_iq.log` receipt (`ad` logs `sw_count`):
```text
siq_on  w2=000056f5 ev=00000023 dg=00000001 ad=00000000 sd=00000000 err=00000000
siq_sw  w2=000439a3 ev=00000000 dg=00000002 ad=00000001 sd=00000000 err=00000000
siq_sw  w2=00005726 ev=00000023 dg=00000001 ad=00000002 sd=00000000 err=00000000
siq_off w2=0001c5d2 ev=0000000a dg=00000000 ad=00000002 sd=00000000 err=00000000
```

## 4. Verification & Camera Health

- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`4/4 PASS`** in `0.013 s`.
- **Camera health:** `pid=162`, monotonic `uptime_ms 12,037,950 → 12,065,980` (zero reboots), `plu0_errs=0`, `cmd_drops=0`, `mem_avail_kb=41,476`, restored `ss=1/60`, `StillsIQ OFF`.
