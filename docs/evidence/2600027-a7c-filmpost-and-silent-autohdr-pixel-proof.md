# E2600027 — Physical 24 MP Pixel Proof for `FilmPost.mod` & Silent Auto HDR +3 EV (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies)
- **Mode:** Physical hardware verification over PC Remote PTP (`054C:0D2B`, volatile `BUS1 v3`, `pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`; temporary `MF` `0x500a=1` + `JPEG Fine` `0x5004=3`, Silent Shooting ON `PA 0x044B641C == 1`; full 24 MP `6000×4000` JPEGs pulled directly from Sony RAM handle `0xFFFFC001` via `0xD215 & 0x8000` + `0x1008`/`0x1009`)
- **Note on `0xD222` (`SaveMedia`):** `0xD222` is read-only (`access=0`) over Sony `0x9205`; pulling directly from `0xFFFFC001` requires no MSC switch.
- **Receipts:**
  - `artifacts/tests/a7c-hdr-filmpost-sd/mf_capture_receipt.json`
  - `artifacts/tests/a7c-hdr-filmpost-sd/pixel_analysis_part1.json`
  - `artifacts/tests/a7c-hdr-filmpost-sd/autohdr_3ev_receipt.json`

## 1. `FilmPost.mod` Full 24 MP Pixel Delta (`DSC08650` OFF vs `DSC08651` ON)

Paired `6000×4000` captures in `MF`, `JPEG Fine`, `DRO Lv5` (`0xD201=21`). `FilmPost.mod` (`idx=6`, SHA-256 `3ca93351…`) ran Manual recipe `[0, 0, 1, 0, 1]` (`Halation=35mm`, `Mix=100%`, `Grain=35mm ISO 500`, `JPEG Quality=High 92`, `Mode=Manual`) and logged:

```text
fp_jpg #0001 wh=1770x0fa0 sz=005b19f4->004bd500 mm=00896000 cfg=0010 nw=3 sl=1 ms=00a75d sig=4d57,ffdb,d5c5
```

| Metric | `filmpost_off.jpg` (`DSC08650`) | `filmpost_on.jpg` (`DSC08651`) | Delta |
| :--- | :---: | :---: | :---: |
| File size | `6,367,677 B` | `6,367,165 B` | `byte_identical=False` |
| Capture latency (`dt_s`) | `0.95 s` | `43.7 s` | `+42.75 s` (3-worker `ms=0x00a75d`) |
| `y_mean` / `y_std` | `65.049` / `47.785` | `64.523` / `47.931` | `-0.526` / `+0.146` |
| **`lap_var`** (grain / texture) | `49.019` | **`71.187`** | **`+45.2%`** |
| **`flat_y_std_med`** (16×16 flat-patch) | `1.0209` | **`1.4021`** | **`+37.3%`** |
| **`red_excess_all`** (`R - (G+B)/2`) | `32.804` | **`33.460`** | **`+0.6563`** |
| `hi_gt245_pct` | `0.035%` | `0.008%` | `-77%` clipped |
| Paired `y_mad` / `p99` / `max` | — | **`3.9272` / `14.608` / `76.5`** | Real in-camera pixel transform |

## 2. Silent Auto HDR +3 EV (`0xD201=35`, `gate=0x1`) & DRO Controls

| Capture | `0xD201` | `SilentShutterUnlock` | `dt_s` | Bytes | `y_mean` / `y_std` | `p05` / `p50` / `p95` / `p99` | `sh<16` | `hi>245` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `dro_off_0.jpg` (`DSC04555`) | `1` (DRO Off) | `OFF` | — | `4,312,555` | `40.46` / `33.82` | `2.0 / 28.0 / 99.3 / 119.0` | `34.40%` | `0.000%` |
| `dro_lv5.jpg` (`DSC08648`) | `21` (DRO Lv5) | `OFF` | `0.90 s` | `6,362,717` | `65.09` / `47.74` | `2.0 / 55.1 / 147.3 / 161.9` | `21.40%` | `0.034%` |
| **`autohdr_3ev_verified.jpg` (`DSC01722`)** | **`35` (Auto HDR +3 EV)** | **`ON` (`inh=0x155`)** | **`3.06 s`** | `3,723,082` | `32.19` / `32.69` | `1.0 / 16.9 / 101.0 / 117.1` | `48.42%` | `0.025%` |

- **`autohdr_3ev_verified.jpg` (`0xD201=35`, `gate=0x1` Silent Shooting ON):**
  - Capture latency jumped from **`0.90–0.95 s`** (single frame) to **`3.06 s`** (**3.3× longer**), confirming real multi-frame silent burst + HDR merge execution under `SilentShutterUnlock`.
  - `silent_shutter_unlock.log`: `on=1 bypass=0x00000000 total=0x00000000 inh=0x00000155 gate=w` → `on=0 bypass=0x00000001 total=0x000000e9 inh=0x00000000 gate=w`.
  - All settings cleanly restored (`0x500a=DMF`, `0x5004=19`, `0xD201=31`, both mods `OFF`; `pid=162`, `uptime_ms=2745240`, `threads=199`, `last_rc=OK`, zero crashes).

## 3. Open Items

- **Auto HDR scene note:** The indoor low-key scene (`hi>245 < 0.04%`) had minimal highlights, so a high-contrast scene comparison of `DRO Off` vs `Auto HDR +3 EV` (with identical manual exposure) would further quantify highlight retention.
- **Multi-Frame NR** remains untested (not advertised as a standalone writable PTP property in PC Remote).
