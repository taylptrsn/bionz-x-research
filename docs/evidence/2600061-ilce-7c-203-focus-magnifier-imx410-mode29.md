# E2600061 — `ILCE-7C` FW 2.03 Focus Magnifier Control Path & `IMX410` Mode-29 `FE_REC` Mapping (Negative `FzApscT` Isolation Test)

- **Date:** 2026-12-30
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Target scope:** **`ILCE-7C` FW 2.03 only** (untested on `ILCE-6400` / other bodies).
- **Status:** `verified-physical` for the control-path observations and negative `FzApscT` test; custom `1.0x..4.0x` Focus Magnifier multiples remain **not implemented**.

## 1. Summary

Offline static analysis of `ILCE-7C` FW 2.03 `libObj.so` and `av-cam.bin` (`0c77df57`) plus live physical tests on `BUS1 v3` (`core.bin` `0x6f50f207`, `bus_caps=511`, `pid=162`) established why custom `1.0x, 1.5x, 2.0x, 2.5x, 3.0x, 3.5x, 4.0x` zoom multiples cannot be achieved by patching a ratio constant in `libObj.so` or `av-cam.bin`:

- Stock Focus Magnifier (`5.9x` / `11.7x` in RAW) selects **`IMX410` sensor readout mode `29`** (`1024x684` valid ROI, `raw=1056x732`, `6000/1024 = 5.86x` ≈ `5.9x`), returning `FE_REC_FM` (`0x63e7abac`) via getter `0x637849aa` (`PA 0x03784cf8 = 0x006f61f4`).
- Swapping `PA 0x03784cf8` **alone** to `FE_REC_APSC` (`0x63e7eaac`, `3936x2624`, `1.5x`, `0x006fa0f4`) stayed stable in `1x`, displayed the hardcoded `5.9x` OSD badge on entering magnification, and **crashed immediately** because the `IMX410` sensor itself was still configured for mode-`29` timing (`hv1.V=924` NTSC / `1000` PAL, `684` active rows).

## 2. Live `libObj.so` Control-Path Probes (`FzProbe4.mod`)

Built `/tmp/fz-probe4/FzProbe4.mod` (`820 B`, `code_bytes=576`, `3` `RLC1`-relocated `libObj.so` hooks, read-only counters) and pushed live over `PLU0` (`pid=162`, `plu0_errs=0`, `cmd_drops=0`):

| `libObj.so` Offset | Function / Contract | Live Result |
| --- | --- | --- |
| `+0x27e3e8` | `ObjRenderer::ExpandedFocusUtil::GetAppParams` | **0 hits** |
| `+0x266454` | `ObjRenderer::SetExpandedFocusLayout` | **0 hits** |
| `+0x4626b4` | `ExFcsRq` (`PARAMID_CAM_EXPAND_FOCUS_MODE_REQ`, `0x9832..0x9835`) | **Hits on every press** (`cam 2a687708 1603b8e8 06896c8d`) |

Disassembly of `0x4626b4` + converter `0x4879c4` confirms `0x9832` is mapped to a **discrete enum only** (`0x1f3->0`, `0x1f4->1`, `0x1f5->2`, `0x35c->3`, `0x3e4->4`); no continuous ratio or crop dimension is sent to `av-cam.bin`.

## 3. Ruled-Out `av-cam.bin` & MMIO Paths

- **`LiroSeq` (`PA 0x044b6150`):** `mf_assist_mode` (`+0x85c`, `PA 0x044b69ac`) stayed `[1, 1, 1, 1]` across Focus Magnifier steps. `ezoom_mode` (`+0x838`, `0x044b6988` = `0`), `ezoom_rate` (`+0x83c`, `0x044b698c` = `1`), `ezoom_rate_dec` (`+0x83d`, `0x044b698d` = `0`), and center `(320, 240)` (`+0x844`, `0x044b6994`) belong to separate `SET_EZOOM_ON` (`0x63c33480`), blocked in RAW mode (`"option not available for raw"`).
- **`SetYuvLayoutCmdExecutor` (`0x6372b670` / `0x6372b686`):** both layout structs at `PA 0x04269af8` remained all zeros live across all 4 steps.
- **`VPH` / `RC0` / `RC1` MMIO:** `0xF3441100..0xF34413FF`, `0xF3880000..0xF38813FF`, `0xF3890000..0xF38902FF` showed zero crop/scale diffs (DMA ping-pong pointers only; PC Remote `liveview` JPEG stayed ~`91..96 KB` `1024x680` `1x`).
- **`RCWrapper::GetCutOutParam` twin:** located at `0x63928634` (`delta=+0x43ef8` vs `ILCE-6400` `0x638e473c`), with 3 `BL` callers (`0x638ebcc2`, `0x6391888a`, `0x639265f0`).
- **Software CPU zoom in `im.elf`:** remains blocked by existing hardware boundaries (`/dev/stream` reads reboot per `E0297`/`E0298`; `VPH ch51` is `pbl_dce`-compressed; `AIF0 W2` targets forbidden `fe_xram`).

## 4. `IMX410` `FE_REC` Table & Mode-29 Sensor Timing Map (`av-cam.bin`)

### 4.1 `FE_REC` Descriptors (`stride 0x540`, `0x63e7a120..0x63e7ffa0`)

19 readout descriptors were enumerated. Key entries:

| Mode | Base VA | Getter / Ref | `raw` | `active` | `valid` | Role |
| --- | --- | --- | --- | --- | --- | --- |
| `FM` (`29`) | `0x63e7aba0` (`+0x0c = 0x63e7abac`) | `0x637849aa` (lit `PA 0x03784cf8 = 0x006f61f4`) | `1056x732` | `1048x708` | **`1024x684`** | Stock `5.9x` Focus Magnifier (sole `1056x732` entry in `av-cam.bin`) |
| `STILL` (`30`) | `0x63e7b0e0` (`+0x0c = 0x63e7b0ec`) | `0x63784bc4` / `0x63784bdc` | `6048x4064` | `6024x4024` | `6000x4000` | Full-frame still (`1.0x`) |
| `APSC` (`35`) | `0x63e7eaa0` (`+0x0c = 0x63e7eaac`) | `0x63784c00` (PC-rel `0x63784bfc`) | `4032x2976` | `3960x2648` | **`3936x2624`** | Stock APS-C 3:2 (`1.52x`, downscaled to `1312x1118`) |
| `4K` (`27/28`) | `0x63e7d060` (`+0x0c = 0x63e7d06c`) | `0x63784b92` | `3168x3426` | `3168x3392` | `3156x3376` | Oversampled 4K (`FE_REC_0A`, patched by `OpenGate.mod`) |

### 4.2 Paired `IMX410` Mode-29 Timing & Geometry Tables

Aligned with the existing `OpenGate` `ilce_7c_203` anchors in `src/a6400/avcam/og_patch_specs.py`:

| Table | Stride | `FM [29]` | `STILL [30]` | `APSC [35]` |
| --- | --- | --- | --- | --- |
| `SIZE_ROWS` (`[27]=0x63e92b4c`) | `0x4C` | `@0x63e92bbc`: `w=1024, h=684` | `@0x63e92c08`: `w=2000(x3), h=4000` | `@0x63e92d84`: `w=1312(x3), h=2624` |
| `t20` `Y_START` (`[27]=0x63e913aa`) | `0x08` | `@0x63e913ba`: `Y_START=0` | `@0x63e913c2`: `Y_START=8` | `@0x63e913ea`: `Y_START=696, [3]=344` |
| `TIMING_NTSC` (`[28]=0x63e91cc8`) | `0x18` | `@0x63e91ce0`: `hv1.V=924, hv2.H=1300` | `@0x63e91cf8`: `4500 / 1120 / 4064` | `@0x63e91d70`: `3260 / 1120 / 2976` |
| `TIMING_PAL` (`[27]=0x63e92118`) | `0x18` | `@0x63e92148`: `hv1.V=1000, hv2.H=1440` | `@0x63e92160`: `4500 / 1120 / 4064` | `@0x63e921d8`: `3260 / 1120 / 2976` |

`t20_0` (`0x63e912d2`) is referenced at `0x637b1056`. The `IMX410` SPI/I2C register-init list sits near `0x645e5536` (`PA 0x045e5536`).

## 5. Negative Live Test: `FzApscT.mod` (`FE_REC_FM -> FE_REC_APSC` Alone)

- Built `/tmp/fz-apsc-test/FzApscT.mod` (`544 B`, `code_bytes=476`, zero hooks, stock-word guarded `O_RDWR | O_SYNC` on single 4 KiB page `PA 0x03784000`, `dsb sy; isb`, clean `OFF` restore).
- Live readback confirmed `PA 0x03784cf8: 0x006f61f4 -> 0x006fa0f4` (`on 006fa0f4`), stable in `1x` (`pid=162`, `drops=0`, `plu0_errs=0`).
- Initial `C/Trash` press did not open Focus Magnifier because `FocusZoom.mod` was not loaded on that boot (`focus_zoom.log` absent). After pushing `mods/focus_zoom/FocusZoom.mod` (`fz_on 000001ff`) and pressing physical `C/Trash`, the camera displayed `1x`, then `5.9x`, **then crashed and dropped off USB** (`No Sony PC Remote camera found on libusb for 054c:auto`).
- Because `FzApscT.mod` was volatile only (`/tmp_bt/mods/`), a normal cold power-cycle restores stock `PA 0x03784cf8 = 0x006f61f4`.

## 6. Open Follow-Up (Paused)

To safely implement custom zoom multiples (`1.5x..4.0x`) on `ILCE-7C` FW 2.03 in RAW mode:
1. Map the `IMX410` mode-`29` sensor SPI/I2C register-init entries near `0x645e5536` and mode-selection caller of `0x637849aa` / `0x637b1056`.
2. Switch `FE_REC`, `SIZE_ROWS`, `t20`, `TIMING_NTSC/PAL`, and sensor window registers **together** (starting with verified stock `3936x2624` `1.52x` mode `35`).
3. Alternatively, evaluate bypassing the `libObj.so` `EZoom` RAW-mode gate (`0x1b9b6e`, `0x1cf4cc`, `0x4645b6`) after verifying it does not crop recorded `.ARW` output.
