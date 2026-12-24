# E2600012 — ILCE-7C FW 2.03 OpenGate v3 Endurance (NTSC 4K 24p & PAL 4K 25p) and 50p/60p HD Regression

- **Date:** 2026-12-24
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Target:** Physical Sony `ILCE-7C` FW 2.03 (`8.2.7.6`, `IMX410`, `pid=162`, `PrismLink.mod` `bus_caps=127`)
- **Mod:** `Open Gate (6K)` (`mods/ilce_7c_203/OpenGate.mod`, `8,572 B`, SHA-256 `9bb29377701e5448c7b74253a0a7ba869d5cbcaa1aecf443a8ea15c00c6ff5d6`)
- **Follow-up to:** [E1300007](1300007-ilce-7c-203-tierc-6k-opengate-physical.md)
- **Status:** `verified-physical`

## 1. Objective

Close the two open items left after [E1300007](1300007-ilce-7c-203-tierc-6k-opengate-physical.md):
1. **Extended endurance recordings** (~60 s each) in both **NTSC 4K 24p (`6000×4000`, `dy=+624`)** and **PAL 4K 25p (`6000×3920`, `dy=+528`)** to verify sustained card throughput, constant frame cadence (`stts`), clean MP4 closure (`moov`), `tkhd` 3:2 DAR, memory stability, and zero warm reboots.
2. **Untested `50p` / `60p` HD regression checks** with `Open Gate (6K)` active in RAM, verifying that 4K OpenGate tables do not disturb stock HD `50p`/`60p` sensor readout (`TrsSgc`/`SGC2`) or MP4 encoding.
3. **PAL 6K `100%` height (`dy=+624`) status:** Already proven hardware-bounded in `E1300007` (`dy=+536` fails with `SELG L0=0x70` while holding stock `hv1.V=2740` and `TrsSgc_H >= 722`); `dy=+528` (`6000×3920`, `98.0%`) remains the certified PAL 25p ceiling.

## 2. Physical Silicon Receipts (`prism_link --ptp` + `tools.research.mp4_verify`)

All clips were recorded on physical `ILCE-7C` FW 2.03 over PC Remote (`054C:0D2B`) and verified directly from the SD card (`/PRIVATE/M4ROOT/CLIP/C0023.MP4`–`C0027.MP4`) in MSC (`054C:0D29`) using `python -m tools.research.mp4_verify`:

| Clip | Camera Mode | `Open Gate (6K)` `subs` | Live `TrsSgc` (`0xFC0A1520`) / `SGC2` (`0xF3120320`) | Coded Res (`tkhd` DAR) | H.264 SPS / GOP | Duration / Frames / FPS | `stts` Constant (`deltas`) | Measured Bitrate (Size) | `uptime_ms` / `avail_kib` / `rss_kb` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| **`C0024.MP4`** | **PAL 4K 25p 100M** | `[2,0]` `6K 25p (PAL)` (`dy=+528`) | `0x02d20f7c` (`3,964×722`) / `0x05f70f72` (`3,954×1527`) | `3840x2160` (**`3840x2560`**) | `High L5.1` 8-bit 4:2:0, `gop=24` (`62` keyframes) | `59.04 s` / `1,476 f` (`25.0 fps`) | **`True`** (`[1000]`) | `98.89 Mbps` (`696.02 MB`) | `1940310 → 2015800` / `65084 → 63596` / `67988 → 69788` |
| **`C0025.MP4`** | **PAL HD 50p 50M** | `[2,0]` `6K 25p (PAL)` ON | `0x038d0481` (`1,153×909`) / `0x01fe047a` (`1,146×510`) *(stock)* | `1920x1080` (`1920x1080`) | `High L4.2` 8-bit 4:2:0, `gop=48` (`4` keyframes) | `3.36 s` / `168 f` (`50.0 fps`) | **`True`** (`[1000]`) | `59.93 Mbps` (`24.01 MB`) | `257840 → 279700` / `65748 → 64352` / `67200 → 68868` |
| **`C0026.MP4`** | **NTSC 4K 24p 100M** | `[1,0]` `6K 24p (NTSC)` (`dy=+624`) | `0x02d20fdc` (`4,060×722`) / `0x05f70fd2` (`4,050×1527`) | `3840x2160` (**`3840x2560`**) | `High L5.1` 8-bit 4:2:0, `gop=24` (`58` keyframes) | `58.058 s` / `1,392 f` (`23.976 fps`) | **`True`** (`[1001]`) | `98.83 Mbps` (`684.02 MB`) | `71800 → 151200` / `66692 → 63700` / `63348 → 67276` |
| **`C0027.MP4`** | **NTSC HD 60p 50M** | `[1,0]` `6K 24p (NTSC)` ON | `0x038d0481` (`1,153×909`) / `0x01fe047a` (`1,146×510`) *(stock)* | `1920x1080` (`1920x1080`) | `High L4.2` 8-bit 4:2:0, `gop=60` (`3` keyframes) | `3.003 s` / `180 f` (`59.94 fps`) | **`True`** (`[1001]`) | `55.88 Mbps` (`20.01 MB`) | `151200 → 285710` / `63700 → 63236` / `67276 → 68476` |
| `C0023.MP4` *(bonus)* | PAL 4K 25p 100M | `[1,0]` (`dy=+624` active) | `0x02d20fdc` / `0x05f70fd2` | `3840x2160` (`3840x2560`) | `High L5.1` 8-bit 4:2:0, `gop=24` (`62` keyframes) | `59.04 s` / `1,476 f` (`25.0 fps`) | **`True`** (`[1000]`) | `98.32 Mbps` (`692.02 MB`) | `1207440 → 1331060` / `62256 → 61068` / `72604 → 73924` |

- **Clean `OFF` & MSC handoff:** After `C0027.MP4`, `prism_link --ptp disable 7` returned `711064209 OK mod_off`, followed by touchless `prism_link --ptp usb msc --apply` (`USB_MODE_SWITCHED kind=msc pid=0x0d29`).
- **Zero dropped frames / zero reboots during recording:** Every clip closed cleanly with a valid `moov` atom, single constant `stts` delta (`1000` for PAL `25p`/`50p`, `1001` for NTSC `23.976p`/`59.94p`), and identical pre- and post-record `TrsSgc`/`SGC2` registers.
- **Note on `C0023.MP4`:** Although `subs=[1,0]` (`dy=+624`) completed a 59 s PAL 25p recording without rebooting, `dy=+528` (`subs=[2,0]`, `C0024.MP4`) remains the `E1300007`-verified `SELG L0=0` PAL 25p ceiling.

## 3. Side Finding (`PrismLink` `shot --buf` in Movie Mode)

Calling `prism_link --ptp shot --buf` (`osd_src=2`) in Movie mode after a 60 s recording triggered a warm reboot back to MSC (`054C:0D29`) twice (`17:43` and `18:16`). Track as a separate `PrismLink.mod` follow-up; it did not affect recording or `OpenGate.mod`.
