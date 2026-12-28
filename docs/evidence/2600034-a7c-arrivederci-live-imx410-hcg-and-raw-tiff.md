# E2600034 — `ArrivederciLive.mod` Live Verification, `IMX410` `Mconv` HCG Map, and `raw_burst_fusion.py` Dark Guard / 16-bit TIFF Export

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical` (`ArrivederciLive.mod` live `PLU0` toggle), `verified-offline` (`raw_burst_fusion.py` dark guard + 16-bit linear TIFF export; `IMX410` `Mconv` binary contract in `av-cam.bin`)

## 1. Live Physical Verification — `ArrivederciLive.mod` (`PLU0`)

Promotes `E2600028` (`ArrivederciLive.mod` empty-`RLC1` fix, `28,844 B`, `flags=0x110`, SHA-256 `840cf04ce1efae5a50c715da079dde31d0803462bdea64fc2a9632948e5ab157`) to live physical verification on `ILCE-7C` FW 2.03 (volatile `BUS1 v3`):

- Hot-push over `PLU0` (`prism_link --ptp push mods/arri_isp/arrivederci/ArrivederciLive.mod`): `1049699903 OK reload_queued (loaded:Arrivederci)`.
- Loaded cleanly in `mods` JSON (`mod_count=21`): `{"idx":0,"name":"Arrivederci","status":"Active","on":true,"inv":false,"stale":false,"flags":24,"act":1,"has_off":1,"subs":[]}`.
- Single-session `PtpLinkSession` toggle:
  - `BEFORE`: `pid=162 uptime_ms=10465580 mc=21 plu0_errs=0 cmd_drops=0`
  - `OFF1`: `1049733693 OK mod_off`
  - `ON`: `1049733695 OK mod_on` (+ `1.0 s` soak)
  - `OFF2`: `1049733697 OK mod_off`
  - `AFTER`: `pid=162 uptime_ms=10469020 mc=21 plu0_errs=0 cmd_drops=0 last_rc=OK` (zero crashes, monotonic uptime).

## 2. Host Tooling — Uncapped-Dark Guard & 16-bit Linear RGB TIFF Export

Updated `tools/research/raw_burst_fusion.py` and `tests/test_raw_burst_fusion.py`:

- Added `validate_dark_frame(dark_cfa, signal_cfa, max_mean_ratio=0.25)` raising `ValueError` when a `--dark` frame appears uncapped/illuminated (bypassable via `--force-dark`).
- Added stdlib `struct` + NumPy `write_linear_rgb16_tiff()` (uncompressed 16-bit little-endian RGB baseline TIFF on the phase-exact half-res RGGB plane) wired to `--export-tiff` (`merged_bracket_lin16.tiff` / `merged_n{n}_lin16.tiff`).
- Added `test_uncapped_dark_frame_raises_value_error` and `test_export_linear_rgb16_tiff_roundtrip`.
- Verification: `./venv/bin/python -m unittest tests.test_raw_burst_fusion -q` → `Ran 10 tests in 0.058s OK`.

## 3. Offline Binary RE — `IMX410` `Mconv` Dual Conversion Gain (`ILCE-7C` FW 2.03 `av-cam.bin`)

Read-only analysis of `artifacts/a7c-203-inputs/av-cam.bin` (`17,398,676 B`, LIRO base VA `0x635c6000`):

- **`C_ImagerCtrl_IMX410`:** typeinfo name at file `0x9be843` (`N6Camera6Imager6IMX41019C_ImagerCtrl_IMX410E`), vtable at file `0xfeac08` (VA `0x645b0c08`), code block `0x637b0520..0x637b3800`. All string refs use PIC `ldr rX, [pc, #imm]; add rX, pc`.
- **Format string refs:** `SetReadZ` (`0x637b1340` / `0x637b1364`, `Mconv:%d`) and `SetRead` (`0x637b1ee8` / `0x637b1f16`, `Mconv:%d FdBlm:%d`).
- **Verified `Mconv` sites and stock Thumb-2 bytes (`PA = VA - 0x60000000`):**

| Function / site | VA | PA | Stock bytes (hex) | Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `SetReadZ` load `Mconv` | `0x637b12b6` | `0x037b12b6` | `b3 78 84 f8 18 34` | `ldrb r3, [r6, #2]` → `strb.w r3, [r4, #0x418]` |
| `SetReadZ` gate 1 (`r7` in `[0xdfd, 0xf7e]`) | `0x637b12e4` | `0x037b12e4` | `94 f8 18 24 eb 58 0a b1 1d 22 11 e0 0e 22 0f e0` | `cbz r2`: `0x1d` (HCG) vs `0x0e` (LCG) |
| `SetReadZ` gate 2 (`r7 > 0xf7e`) | `0x637b1306` | `0x037b1306` | `94 f8 18 24 eb 58 0a b1 23 22 00 e0 1b 22 9a 70` | `cbz r2`: `0x23` (HCG) vs `0x1b` (LCG) |
| `SetRead` load `Mconv` | `0x637b1d60` | `0x037b1d60` | `b3 79 d4 f8 84 02 00 22 94 f8 28 11 84 f8 17 34` | `ldrb r3, [r6, #6]` → `strb.w r3, [r4, #0x417]` |
| `SetRead` gate 1 (`r7` in `[0xdfd, 0xf7e]`) | `0x637b1de6` | `0x037b1de6` | `94 f8 17 24 eb 58 0a b1 1d 22 11 e0 0e 22 0f e0` | `cbz r2`: `0x1d` (HCG) vs `0x0e` (LCG) |
| `SetRead` gate 2 (`r7 > 0xf7e`) | `0x637b1e08` | `0x037b1e08` | `94 f8 17 24 eb 58 0a b1 23 22 00 e0 1b 22 9a 70` | `cbz r2`: `0x23` (HCG) vs `0x1b` (LCG) |
| `SetRead` bit-3 pack | `0x637b1e46` | `0x037b1e46` | `b2 79 00 23 62 f3 c3 03` | `bfi r3, r2, #3, #1` → `[r4+0x17]` |

## 4. Honest Boundaries & Open Follow-Ups

- **Manual-ISO `±2 EV` RAW bracket capture (open):** With `ILCE-7C` in `M` mode (`comp=19`, `iso=3200`, `tv=1/200 s`), `0xD215` remained `0x0` after `0x9207` `S1=2/S2=2/S2=1/S1=1` even with `E-Shutter Speed` temporarily `OFF` (`idx=5`, restored `ON`).
- **SD `/MODS/` staging (deferred, SD untouched):** `prism_link --ptp usb msc --apply` switched cleanly to `054C:0D29`, but an initial argument bug (`bytes` instead of `Path` to `prepare_mod_bytes()`) aborted before writing any file, and the trailing `diskutil eject /Volumes/Untitled` ejected the SD LUN. Returning from MSC to PC Remote requires macOS `sudo` (`sudo: a password is required`), so staging `PerfFix.mod`, `LruBump.mod`, `CaptureTools.mod`, and `ArrivederciLive.mod` remains pending.
- **`IMX410` `Mconv` (offline only):** The upstream `ECDrvParam` producer feeding `[r6+6]`/`[r6+2]` and live dark-frame read-noise proof for forcing HCG are not yet mapped or tested.
