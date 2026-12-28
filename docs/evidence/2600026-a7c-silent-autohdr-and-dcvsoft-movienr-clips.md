# E2600026 — Physical `DcvSoft` + `MovieNR` 4K Paired Clips & Silent Auto HDR Capture (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies)
- **Mode:** Physical hardware verification on volatile `BUS1 v3` (`pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`; persistent SD `core.bin` and `/setting` NAND untouched; no `ffmpeg` used — verified via `mp4_verify` + macOS `AVFoundation` `AVAssetImageGenerator`)
- **Receipts:**
  - `artifacts/tests/a7c-silent-hdr/hdr_capture_receipt.json`
  - `artifacts/tests/a7c-dcv-movienr/record_receipt.json`
  - `artifacts/tests/a7c-dcv-movienr/analysis_receipt.json`

## 1. Part A — Paired `DcvSoft` + `MovieNR` 4K Clips (`C0051..C0054.MP4`)

Hot-pushed `origin/main` `mods/dcv_soft/DcvSoft.mod` (`2,560 B`, SHA-256 `162b60de8f56d962a868f5538b17a9cbd9162b33be00b0e3bcf862ece0d89353`, `idx=4`) and recorded 4 paired 4K 25p 8-bit 4:2:0 clips (`gop=24`, `97.88–104.87 Mbps`, `stop_attempts=1` each, `rec_before=0 -> rec_mid=1 -> rec_after=0`):

- `DcvSoft` log: `DCV_ON  g=1/2 mov=m 4k=m bay=m` (3 tmpfs bind-mounts) → `DCV_OFF g=1/2 mov=u 4k=u bay=u` (0 mounts).
- `MovieNR` (`idx=11`) set to both blocks OFF (`subs=[0, 1]`) for clips 3–4, restored to `OFF` (`subs=[0, 0]`).
- All 4 temporary `.MP4`/`.XML` clips were removed from SD after analysis.

### Quantitative 4K Frame Metrics (`t = 1.48 s`, `3840×2160` YCbCr)

| Clip | Mod State | `mp4_verify` | `lap_var` | `edge_overshoot_p95` | `flat_y_std_med` | `flat_cb_std_med` | `flat_cr_std_med` | `mad_vs_stock` |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `C0051.MP4` | Stock (`DcvSoft OFF`, `MovieNR OFF`) | `2.88 s`, `72 f`, `104.87 Mbps` | `24.559` | `0.5718` | `0.7443` | `0.1076` | `0.1076` | `0.0000` |
| `C0052.MP4` | `DcvSoft ON` (3/3 bind-mounts) | `2.40 s`, `60 f`, `97.88 Mbps` | `24.048` (-2.1%) | `0.5701` | `0.7322` (-1.6%) | `0.1076` | `0.1076` | `1.7194` |
| `C0053.MP4` | `MovieNR ON` (`[0, 1]`, both blocks OFF) | `3.36 s`, `84 f`, `99.88 Mbps` | `24.872` (+1.3%) | `0.5647` | `0.7949` (+6.8%) | `0.4762` (4.43×) | `0.5788` (5.38×) | `1.8818` |
| `C0054.MP4` | `DcvSoft ON` + `MovieNR ON` (`[0, 1]`) | `2.88 s`, `72 f`, `104.87 Mbps` | `24.791` (+0.9%) | `0.5644` | `0.7810` (+4.9%) | `0.4681` (4.35×) | `0.5750` (5.34×) | `2.2993` |

### Key Observations

- **`DcvSoft` measurably softens the 4K deconvolution path** (`lap_var` `-2.1%`, `edge_overshoot_p95` `0.5718 -> 0.5701`, `flat_y_std_med` `-1.6%`) while leaving chroma noise flat (`0.1076`).
- **`MovieNR` (both blocks OFF) unmasks real in-sensor chroma and luma noise** (`flat_cb_std_med` `0.1076 -> 0.4762` = **4.43×**, `flat_cr_std_med` `0.1076 -> 0.5788` = **5.38×**, `flat_y_std_med` `+6.8%`) with **`+1.3%` higher `lap_var`**.
- **Combined `DcvSoft + MovieNR`** retains the unmasked chroma/luma grain character (`cb=0.4681`, `cr=0.5750`), stays above stock `lap_var` (`24.791`), and yields the **lowest edge overshoot** (`0.5644`).

## 2. Part B — Silent Auto HDR Shutter Capture (`JPEG Fine`, `0x5004 = 3`)

On the same live session (`M` mode, Silent Shooting ON `PA 0x044B641C == 1`):

- `CTRL1 DRO Off` (`0xD201=1`, `SilentShutterUnlock OFF`): shutter `rcs=['0x2001', '0x2001', '0x2001', '0x2001']`.
- `CTRL2 DRO Lv5` (`0xD201=21`, `SilentShutterUnlock OFF`): shutter `rcs=['0x2001', '0x2001', '0x2001', '0x2001']`.
- **`HDR SILENT` (`0xD201=35`, Auto HDR +3 EV, `SilentShutterUnlock ON` `idx=17`, `gate=0x1`):** shutter `rcs=['0x2001', '0x2001', '0x2001', '0x2001']`, `silent_unlock on=0 bypass=0x00000006 total=0x000001ae inh=0x00000000 gate=w` (`6` live `ExcMgr` bypasses out of `430` checks, clean restore to `inh=0x0`, `0xD201=31`, `0x5004=19`, `pid=162`, `uptime_ms=1998380`, `threads=199`, zero crashes).
- **Open item:** With `SaveMedia` in `PC Only` (`0xD222=1`), `list_still_objects()` did not return the pending `0xFFFFC001` JPEG handles in-loop, so saved-JPEG pixel-level HDR dynamic-range comparison remains open for a follow-up with `SaveMedia = PC+Camera` (`0xD222=17`).
