# E2600024 — `CaptureTools.mod` Empty-`RLC1` Fix & Live `ILCE-7C` FW 2.03 Verification

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies)
- **Mode:** Physical hardware verification on volatile `BUS1 v3` (`CTX_VERSION 8`, `core.bin.busv3` `0aaddaca...`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`, `pid=162`; persistent SD `core.bin` and `/setting` NAND untouched)
- **Receipt:** `artifacts/tests/a7c-capturetools/live_verify_receipt.json`

## 1. Root Cause of `E2600023` Rejection (`scan_bad 444f4d53`)

In `E2600023`, `CaptureTools.mod` (`3,880 B`, `flags=0x24` `SMOD_V2_FLAG_SUBMENU | SMOD_V2_FLAG_RELOC`) was rejected fail-closed by `tools/native_camera/mlv2/core.c` `parse_mod()` with `scan_bad 444f4d53`.

- `mods/capture_tools/build_v2_macos.sh` passed `--reloc-layout "tools/native_camera/mlv2/reference_layout_ilce7c_203.txt"` to `pack_mod_v2`.
- `mods/capture_tools/capture_tools.c` resolves `libObj.so` dynamically from `/proc/self/maps` and has zero static relocations, so `pack_mod_v2` emitted an empty 12-byte `RLC1` trailer (`524c4331 00000000 8bf1c18c`, `nlib=0, nrel=0`).
- `core.c:638` (`reloc_apply()`) rejects `!nlib` with `-1`, causing `parse_mod()` to log `scan_bad 444f4d53`.

## 2. Fix & Offline Verification

- Removed `--reloc-layout "tools/native_camera/mlv2/reference_layout_ilce7c_203.txt"` from `mods/capture_tools/build_v2_macos.sh` (new SHA-256 `6da3dede242e927a9ce180167ea9e6550c76f4bb86c64bbfb15711d3813a619c`).
- Rebuilt `mods/capture_tools/CaptureTools.mod` (`3,868 B`, `flags=0x20` `SMOD_V2_FLAG_SUBMENU` only, no `RLC1` trailer, SHA-256 `6925e0f7e1440ca20d5cd5f8bcd0d667a5dca301de6ae66f71e9b632218aa93c`).
- Updated `mods/capture_tools/README.md`, `mods/freshness_manifest.json`, and added `self.assertEqual(mod.flags & 4, 0, ...)` to `tests/test_capture_tools_a7c.py`.
- Offline tests: `tests.test_capture_tools_a7c` (`8/8` incl. all Unicorn tests) and `tests.test_mod_integrity_ci` (`8/8`) — **16/16 PASS**.

## 3. Physical Hardware Verification (`ILCE-7C` FW 2.03, Volatile `BUS1 v3`)

Single `PtpLinkSession` against `054C:0D2B`:

- **Hot-push (`PLU0`, `auto_on=False`, `strict_align8=True`):** `984953483 OK reload_queued (loaded:Capture Tools)`, `mod_count: 17 -> 18`, loaded at `idx=1` (`name="Capture Tools"`, `flags=32` / `0x20`, `subs=[0, 1, 2, 0]`, `inv=False`, `stale=False`).
- **Single toggle (`OFF -> ON -> +1.0 s -> OFF`):**
  - `mod-on 1`: `984971669 OK mod_on`, `status=ON`, `pid=162`, `uptime_ms=1432670`, `threads=198`, `plu0_errs=0`, `cmd_drops=0`.
  - `mod-off 1`: `984971675 OK mod_off`, `status=OFF`, `pid=162`, `uptime_ms=1433630`, `threads=199`.
- **Coexistence (`Capture Tools` `idx=1` + `Focus Bracket` `idx=7`):**
  - Both `ON` simultaneously for `1.0 s`: `pid=162`, `uptime_ms=1435630`, `threads=199`, `last_rc=OK`, `plu0_errs=0`, `cmd_drops=0`.
  - Both restored `OFF`: `pid=162`, `uptime_ms=1436250`, `threads=199`, `boot_id` unchanged (`980556da-c425-41a8-9fed-a6c8fc351258`).

## 4. Open / Untested

- Bulb Timer and Intervalometer live S2 shutter sequences remain Unicorn-only until run with physical exposure captures.
- Note from audit of `origin/main` `.mod` files: `mods/arri_isp/arrivederci/ArrivederciLive.mod` (`flags=0x114`) also contains an empty `RLC1` trailer (`nlib=0, nrel=0`); left out of scope for this commit. Followed up in [E2600028](2600028-arrivederci-live-empty-rlc1.md).
