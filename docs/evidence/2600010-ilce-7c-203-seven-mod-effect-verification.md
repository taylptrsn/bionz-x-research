# E2600010 — Physical `ILCE-7C` FW 2.03 Effect Verification of 7 Loaded Mods (`BitrateBoost`, `Cine422`, `MovieNR`, `SLog3Ext`, `SilentShutterUnlock`, `RearLcd60fps`, `ModsTabLook`)

- **Date:** 2026-12-24
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical` *(follow-up to [E0846](0846-ilce-7c-203-winusb-senser-ram-mlv2-and-mtf2-fix.md), which only toggled these mods)*
- **Target:** Sony `ILCE-7C` FW `2.03` (`ilce_7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`, `im.elf` `pid=162`)
- **Transport:** `PrismLink.mod` (`31,432 B`, `bus_caps=127`) over PC Remote PTP (`054C:0D2B`) + `E0647`-safe single-page `phys-peek --go-ahead` + pure-Python H.264 SPS / MP4 container inspection over Mass Storage (`054C:0D29`, `/Volumes/Untitled/PRIVATE/M4ROOT/CLIP/`).

> [!IMPORTANT]
> **Platform Scope:** Verified on physical Sony `ILCE-7C` FW `2.03` only. Other bodies are unaffected by this receipt.

## 1. Live RAM / Hook / Mount / Revert Receipts

Run across a single healthy PC Remote session (`uptime_ms 8849770 → 9097550`, `warm_reboot_detected=false`, `avail_kib=64216`).

| Mod (`idx`) | Live Effect Verified | Exact `OFF` Restore Verified | Remaining Manual Check |
| :--- | :--- | :--- | :--- |
| **`BitrateBoost`** (`0`) | `row10` (`0x03EA5D90`): HD `50M L4.2` (`000bebc1/00003937/012a6401`) → `100M L5.1` (`00172068/00002fae/01336401`, `w=30 u=25 st=ok`); `row0` (`0x03EA59A8`) 4K `100M` → `200M` (`002e40d1/00005f5d/000f0003`, `w=9 u=46 st=ok`) | Both `row0` and `row10` restored byte-exact (`w=39 u=16 st=ok`) | None (encoded `.MP4` verified in §2) |
| **`Cine422`** (`1`) | `row0` → High 10 `L5.1` (`016e3301`), `M=1/N=6/Nd=12`, `EbcMode=(4,6)`, `200M`; `ch4k0` (`0x03EAA348`) → `0101010104060001…`; `/proc/mounts` showed all 3 `/usr/sabin/dcv_psf_table_movie*.bin` tmpfs bind-mounts (`dcv=mmm nr=o`) | All 3 bind-mounts unmounted (`dcv=uuu nr=s`); `row0` & `ch4k0` restored byte-exact | None (encoded `.MP4` verified in §2) |
| **`MovieNR`** (`6`) | `NR_ON rsn=1 mov=o stl=s st=ok w=00000002 saved=01010101/01020001 now=00000000/01020000 a60=01010101/00000001 cs=62eccd14` (all 6 `CAMNRMOV` switches cleared + `CamShadow` redirected) | `NR_OFF rsn=0 mov=s stl=s st=ok now=01010101/01020001 cs=643ec99c` | Optional high-ISO A/B `.MP4` noise/detail comparison |
| **`SLog3Ext`** (`10`) | `SL3X_ON rsn=1 top=0000c8c0 st=ok w=00000008 now=0000dc80` (`803 << 6 → 882 << 6`, 8 tail knots written) | `SL3X_OFF rsn=0 top=0000dc80 st=ok w=00000008 now=0000c8c0` | Optional clipped-highlight `PP8` capture checking luma `> 803` |
| **`SilentShutterUnlock`** (`11`) | `libObj.so` hook `07048d80`: `41f0e92d f24c4604 af00003a 69bd4281` → `f004f8df bf00bf00 04017025 69bd4281`; log `on=1 inh=0x155` (`341` `DefInh` bits cleared) `gate=w`; active run recorded `bypass=0xf total=0xb7f` (`15` live `ExcMgr` bypasses out of `2,943` calls) | Hook restored byte-exact on `disable 11`; log `on=0 inh=0x0 gate=w` | Physical flash/strobe sync & menu grey-out visual check |
| **`RearLcd60fps`** (`9`) | `libbackup.so` hook `0406c204`: `b084b580 f107af02 f04f0308 f84332ff` → `f004f8df bf00bf00 0b7e2001 f8430000` (`mod_fnv 6812a6f7`) | Hook restored byte-exact on `disable 9` | Visual / high-speed video confirmation of physical `59.94 fps` rear LCD motion with `Display Quality = High` |
| **`ModsTabLook`** (`5`) | `libObj.so + 0x00853220` (`06c10220`): `f000f8df 05898129` confirmed live (`has_off=0`, auto-on) | Auto-on (`has_off=0`, cold boot restores stock) | One glance at `MENU` to confirm the teal `MODS` tab icon (`shot --buf` only captures Live View OSD `0xfe33a000`) |

## 2. Encoded `.MP4` Bitstream Receipts (`BitrateBoost` & `Cine422`)

Recorded via `prism_link --ptp record --duration 4` (without `--pull-latest`, zero warm reboots, baseline restored to `OFF` after recording), switched back to Mass Storage via `prism_link --ptp usb msc --apply`, and parsed directly from the SD card H.264 SPS (`avcC`) and MP4 container boxes (`moov`/`mdhd`/`stsd`/`stss`/`stsz`):

| Clip | Mode | Res | H.264 Profile / Bit Depth / Chroma | GOP / Keyframes | Duration / Frames | Measured Bitrate |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: |
| `C0019.MP4` | Stock baseline | `3840×2160` | `High (100) L5.1` · `8/8-bit 4:2:0` | `gop=24` (`3` / `72`) | `2.88 s` / `72` | `104.87 Mbps` (`36.0 MB`) |
| `C0020.MP4` | `BitrateBoost` `4K 200M` | `3840×2160` | `High (100) L5.1` · `8/8-bit 4:2:0` | `gop=24` (`3` / `72`) | `2.88 s` / `72` | **`198.08 Mbps`** (`68.0 MB`, `1.89×`) |
| `C0021.MP4` | `Cine422` `4K 10b 420` (`200M`, Short) | `3840×2160` | **`High 10 (110) L5.1` · `10/10-bit 4:2:0`** | **`gop=12`** (`6` / `72`) | `2.88 s` / `72` | **`198.08 Mbps`** (`68.0 MB`) |
| `C0022.MP4` | `Cine422` `4K 10b 422 I` (All-Intra) | `3840×2160` | **`High 4:2:2 (122) L5.1` · `10/10-bit 4:2:2`** | **No `stss` (All-Intra)** | `3.84 s` / `96` | `104.87 Mbps` (`48.0 MB`) |

> [!NOTE]
> `C0022.MP4` verified **10-bit 4:2:2 (`High 4:2:2`)** and **All-Intra** (no `stss` box across all 96 frames), but measured **`104.87 Mbps`** instead of `200 Mbps` (likely `4K Bitrate` sub-item was left/clamped at `100M` for that capture; follow-up re-test if `200M` All-Intra bitrate needs explicit confirmation).
