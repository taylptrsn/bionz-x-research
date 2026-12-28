# E2600036 — Pre-Prototype Proof Pack: True `4×` `±2 EV` Bracket, `IMX410` `Mconv` Registers, Video Full-Range `0–255`, & `PP_Detail`

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical` (Proof 1 bracket + Proof 3 real MP4 VUI/Y-plane), `verified-offline` (Proof 2 `IMX410` `Mconv` registers + Proof 3 `PP_Detail` string table)

## 1. Proof 1 — True Physical `4×` Exposure Scaling & Silicon DR Bracket (`E-Shutter Speed OFF`)

Confirms the `E2600035` hypothesis 100%: turning `E-Shutter Speed` (`idx=6`) temporarily `OFF` restored true linear exposure scaling (`0.261× / 1.000× / 4.047×` vs ideal `0.25× / 1.00× / 4.00×`) across 3 EXIF-verified manual-`ISO 3200` 14-bit ARW2 frames pulled over USB `0xFFFFC001` (`artifacts/tests/a7c-raw-bracket-eshutter-off/`, `pid=162`, `uptime_ms 12526790 -> 12548820`, `E-Shutter Speed` restored `ON`, zero crashes):

| Run | File | EXIF `exposure_sec` | `mean` (linear) | Ratio vs 0 EV | `flat_std_med` | `flat_snr_db` | `shadow_std_med` | `clip_hi_pct` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `single_0_ev-2.00` | `DSC02441.ARW` | `1/640 s` | `0.010104` | `0.261×` | `0.0006204` | `5.454 dB` | `0.0015840` | `0.0000%` |
| `single_1_ev+0.00` | `DSC02442.ARW` | `1/160 s` | `0.038652` | `1.000×` | `0.0011907` | `12.584 dB` | `0.0030410` | `0.0000%` |
| `single_2_ev+2.00` | `DSC02443.ARW` | `1/40 s` | `0.156429` | `4.047×` | `0.0025937` | `18.992 dB` | `0.0035498` | `0.0104%` |
| **`bracket` merged (0 EV norm)** | 3-frame | — | **`0.039075`** | **`1.011×`** | **`0.0006227`** | **`19.390 dB`** (`+6.81 dB` vs 0 EV) | **`0.0015654`** (`1.94×` lower) | **`0.0000%`** |

- Clipped highlights in the `+2 EV` frame (`0.0104%`) are cleanly recovered to `0.0000%` in the merged output while gaining **`+6.81 dB`** flat-patch SNR and **`1.94×`** lower shadow noise vs the `0 EV` frame.

## 2. Proof 2 — `IMX410` `Mconv` Dual Conversion Gain Sensor Registers (`av-cam.bin`)

Extends `E2600034` (`ILCE-7C` FW 2.03 `av-cam.bin`, LIRO base VA `0x635c6000`) to exact SPI/I2C register structs `[u16 reg_addr, u8 val]` via `SetRead` GOT base `r5 = 0x646529c4` (file `0x108c9c4`) and register writer helper `0x63d3f5d4` (`asrs r0, r3, #8; strb r0, [r1, #2]; strb r3, [r2, #2]; bx lr`):

| GOT slot | Target VA (file offset) | `u16 reg_addr` | Behavior in `SetRead` / `SetReadZ` |
| :--- | :--- | :--- | :--- |
| `GOT[+0x41f8]` | `0x64643442` (`0x107d442`) | **`0x041F`** | Direct `Mconv` HCG/LCG value: `r7` in `[0xdfd, 0xf7e]` → `0x1d` (HCG) / `0x0e` (LCG); `r7 > 0xf7e` → `0x23` (HCG) / `0x1b` (LCG) |
| `GOT[+0x873c]` | `0x646437f2` (`0x107d7f2`) | **`0x05E2`** | OR'd with `0x01` (`SetRead`) or `0x02` (`SetReadZ`) when `r7` crosses `0xdfd` or `0xf7e` |
| `GOT[+0x74fc]` | `0x6464355e` (`0x107d55e`) | `0x0096` | Written when `r7 <= 0x500` (`2`, else `0`) |
| `GOT[+0x9034]` | `0x64643916` (`0x107d916`) | `0x0097` | Written when `r7 <= 0x500` (`0x6e`, else `0`) |
| `GOT[+0x5ccc]` | `0x64643526` (`0x107d526`) | `0x0099` | Written when `r7 <= 0x500` (`0x0e` or `0x28`, else `0`) |
| `GOT[+0x20fc]` | `0x6464351a` (`0x107d51a`) | `0x07D2` | Saved into `[r4+0x18]` |

- `SetReadZ` vtable slot: `0xfeac48` (VA `0x645b0c48`); `SetRead` entry: `0x637b1c7c` (vtable[15] = `0x637b1c7d`).
- Remaining before prototyping: identify the upstream `ECDrvParam` producer feeding `[r6+6]`/`[r6+2]` and validate a fail-closed Unicorn patch forcing `0x041F` HCG vs LCG on a dark frame.

## 3. Proof 3 — Video Full-Range `0–255` & `PP_Detail` (`ILCE-7C` FW 2.03)

### H.264 SPS VUI `video_full_range_flag` + Native 8-bit Y-Plane Histogram

Measured on real physical `ILCE-7C` MP4 clips using stdlib SPS VUI RBSP parsing + macOS `AVAssetReader` (`kCVPixelFormatType_420YpCbCr8BiPlanarFullRange`, 5 sampled frames per clip, stride 4×4):

| Clip | Mode | Container (`mp4_verify`) | VUI `full_range` | `p/t/m` | Y `min..max` (`p1/p50/p99`) | `% < 16` | `% > 235` |
| :--- | :--- | :--- | :---: | :---: | :--- | ---: | ---: |
| `C0029.MP4` | Stock PP Off (`1080p60`) | `High L4.2 8-bit 4:2:0`, `53.64 Mbps` | **`0`** | `1/11/1` | `0..255` (`2/36/220`) | `20.845%` | `0.501%` |
| `C0035.MP4` | Stock PP8 / S-Log3 (`1080p60`) | `High L4.2 8-bit 4:2:0`, `54.86 Mbps` | **`1`** | `2/2/2` | `7..169` (`22/60/144`) | `0.038%` | `0.000%` |
| `C0010.MP4` | OpenGate `4K25p` | `High L5.1 8-bit 4:2:0`, `64.09 Mbps` | **`0`** | `1/11/1` | `0..255` (`5/80/205`) | `8.797%` | `0.030%` |

- **Key proof:** Stock `ILCE-7C` **already emits full `0–255` luma codes** in `C0029.MP4` (PP Off) and `C0010.MP4` (4K25p) even when SPS VUI tags `video_full_range_flag = 0`, and natively tags `video_full_range_flag = 1` in `C0035.MP4` (PP8). Any "full-range mod" should be scoped to **VUI signaling accuracy** rather than claiming to unlock clipped `16–235` sensor precision.

### `PP_Detail` Parameter Table (`av-cam.bin`)

All 7 `LiroSeq ParamCheckErr` strings located contiguously at file `0xa51b90..0xa51d00` (VA `0x64017b90..0x64017d00`):
`PP_DetailMode`, `PP_DetailLevel`, `PP_DetailVHBalance`, `PP_DetailBWBalance`, `PP_DetailLimit`, `PP_DetailCrispening`, `PP_DetailHighlight`.
(PIC xref resolution to the `PP_Detail` setter/MMIO registers remains open for prototyping.)
