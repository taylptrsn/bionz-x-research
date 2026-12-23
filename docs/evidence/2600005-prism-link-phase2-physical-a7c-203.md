# E2600005 — Prism Link Phase 2 Physical Verification (`ILCE-7C` FW 2.03) & Two Hardware Bugs Fixed

- **Date:** 2026-12-21
- **Status:** `verified-physical` (`ILCE-7C` FW 2.03 only; volatile `/tmp_bt`, zero NAND/SD writes; `ILCE-6400` remains QEMU-only)
- **Branch:** `feat/prism-link-phase2`
- **Supersedes / extends:** extends [E2600004](2600004-prism-link-phase2-busv2-and-targets.md) (Phase 2 offline/QEMU); keeps [E2600002](2600002-prism-link-dev-backplane.md), [E2600003](2600003-prism-link-physical-a7c-203.md), and `E2600004` immutable.

## Summary

On a physical **`ILCE-7C` FW 2.03** camera over volatile `/tmp_bt` (zero NAND `/setting` or SD writes), `PrismLink.mod` Phase 2 (`PL_ABI_VER=2`, `PL_ENABLE_ML_CTRL=1`) + `BUS1 v2` `core.bin` (`117470e9b22bf3a959d4d2f7a9a9fbe281d9312caf8f3cf5591c65da3dcbac85`) passed **18/18** Senser/guard/OSD/USB checks (`PHASE2_VERIFY=PASS`), real **`events uxc`** capture (`evt_count=256`, `last_uxc='lang_cmn.uxc'`), **`/dev/stream` OSD pixel capture** (`37,762` non-zero bytes across 399 rows), and **`BUS1 v2` `ui_drain` (`mods`)** (`{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}`), with constant `pid=162`, constant `threads=196`, and strictly monotonic `uptime_ms` (`322280 -> 389030 -> 986090 -> 1122300 ms`).

Physical hardware testing also exposed and fixed **three concrete defects**:

1. **Hot-upgrade `BUS1 v1 -> v2` crash on `MENU` press (`tools/native_camera/mlv2/core.c`):** `MlBusApi` grew `+8 B` and `MlBusState` shifted field offsets in `BUS1 v2`. `bus_init()` previously reused an existing `BUS1 v1` `MlBusState` page in place, causing garbage callback pointers in `bus_ui_drain_run()` when exiting the menu/media view. Fixed by checking `b->pub.version != MLV2_BUS_API_VER` and allocating a fresh zeroed 4 KiB page. Added Unicorn regression test `test_bus_v1_to_v2_live_upgrade_does_not_reuse_shifted_state` (`tests/test_mlv2_phase2_unicorn.py`, 4/4 OK).
2. **`shot ram` 1 MiB `/tmp_bt` tmpfs overflow (`mods/prism_link/prism_link.c`):** On retail `ILCE-7C`, `/tmp_bt` is a 1,024 KiB tmpfs. Writing an uncompressed `921,615 B` `640x480` `P6` PPM filled `/tmp_bt` to 100% at **`888,832 B` (`0xd9000`, exact 4 KiB page multiple)**. `flush_shot_ppm()` previously ignored `ml_write()` return values and still renamed `shot.ppm.tmp` -> `shot.ppm`, leaving 0 bytes free and causing `Jiritsu cmd=0x0010 status=0x10000009` on `j_write`, frozen `status.json`, and empty `mods.json`/`events.txt`. Fixed `flush_shot_ppm()` to check every `ml_write()` return value, unlink the temp file on error, reset `shot_state=0`, and return `ERR_IO shot_write`. Rebuilt `PrismLink.mod` across all 4 packaged dirs (`29,968 B`, `2,800 B` headroom to 32 KiB, `sha256: ea782fb6a4d5cae27dfc2a5e7cda3d73edacd0ef7a90a85c6cfc278bf944cebb`).
3. **macOS `libusb` hang on exit (`tools/research/prism_link.py`):** Bare `sess.close()` in `finally:` could block indefinitely in `libusb` / `jiritsu(0x02)` unmount after printing command output. Fixed by flushing stdout and running `sess.close()` in a daemon thread with `join(timeout=2.0)` (matching `artifacts/tests/prism-link-a7c203/live_prism_phase2.py`).

## Physical Receipts (git-ignored local paths)

| Artifact | Size | SHA-256 |
| --- | --- | --- |
| `artifacts/tests/prism-link-phase2/mlv2-a7c203/core.bin` | `32,724 B` | `117470e9b22bf3a959d4d2f7a9a9fbe281d9312caf8f3cf5591c65da3dcbac85` |
| `mods/prism_link/PrismLink.mod` (post-fix rebuild, all 4 dirs identical) | `29,968 B` | `ea782fb6a4d5cae27dfc2a5e7cda3d73edacd0ef7a90a85c6cfc278bf944cebb` |
| `artifacts/tests/prism-link-a7c203/live_phase2_verify.json` | — | `8ee0103262d12c481effcf701ca50bd5d43f7fe7ce6f4ff5861911f2ed3f9de5` |
| `artifacts/tests/prism-link-a7c203/live_phase2_after_menu.json` | — | `9c4e723248cfb9f70985c200c5cfe388150bf960d8fd506fb923944b1c67b2cd` |
| `artifacts/tests/prism-link-a7c203/live_phase2_shot_after_menu.ppm` | `888,832 B` (`0xd9000`, truncated by 1 MiB `/tmp_bt`) | `022a54c7962a81e418eacfe27ef554fc765e932163522a8cfc4f325f231f8e4b` |

## Key Measured Results (`ILCE-7C` FW 2.03)

- **`--verify` (`PHASE2_VERIFY=PASS`, 18/18):**
  - `ver=2`, `body=ilce_7c_203`, `ml_ctrl_en=True`, `bus_caps=63`, `SUMMARY 6/6`, `@end` framing held.
  - `read /proc/uptime`: `372.71 1397.06`; `/dev/mem` and `/sys` refused (`ERR_RANGE`).
  - `maps` + `peek libtestcmd.so` (`0x0400c000`) = `7f454c46`; `peek 0x0` refused (`ERR_RANGE`).
  - Exact silicon `/dev/stream` match (10 VMAs): `0x96000` pair `0ea75000-0eb0b000` (`PA 0x22ab2000`) & `0f26f000-0f305000` (`PA 0x22b48000`); `0x81000` pair `0ed61000-0ede1000` (`PA 0x22ce3000`) & `0efe7000-0f067000` (`PA 0x22c63000`); `osd_src=2`, `geom=640x480`.
  - `debugger on` fail-closed: `212 ERR_UNSUPPORTED dbg_unqualified`.
  - `usb` GOT round-trip: `pcremote` (`mode=1`) -> `msc` (`mode=2`) -> `stock` (`mode=0`, `hits=0`).
  - `events uxc` armed (`216 OK events`); `ui_drain` `mods` queued (`217 OK queued_ui`).
- **`--after-menu` (after freeing `/tmp_bt/prism/shot.ppm` before `j_write`):**
  - `j_write` immediately recovered (`300 OK status`, zero `0x10000009`).
  - **`events_uxc_captured`: PASS** — `evt_count=256`, `lines=256`, `last_uxc='lang_cmn.uxc'`, real `985910 UXC 0x87f70d11 0x1` entries.
  - **`shot.ppm`:** `37,762` non-zero pixel bytes across 399 rows (`y = 3..462`), `shot_count=1`, `shot_state=0` (truncated at `888,832 B` / `0xd9000` by 1 MiB `/tmp_bt` before the `flush_shot_ppm()` fix).
  - **`ppf_frames=1132 -> 2093`**, `fps_x10=42 -> 41`, `hud_draws=0` (expected while `live_view=0`).
- **Follow-up `mods` check (after `/tmp_bt` freed):**
  - **`ui_drain`: PASS** — `{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}`.
- **Liveness:** `pid=162`, `helper_tid=920`, `threads=196` constant; `uptime_ms` strictly monotonic `322280 -> 389030 -> 986090 -> 1122300`. (CLI printed `WARM_REBOOT_DETECTED` only because its saved state still held the previous v1 session's `1381050 ms` uptime.)

## Honest Boundaries & Remaining Follow-ups

- `shot ram` was verified with the **pre-fix** `PrismLink.mod` (`c3f3b4c6…`) and truncated at `888,832 B` due to the 1 MiB `/tmp_bt` limit; an uncompressed `921,615 B` `640x480` `P6` PPM cannot fit in a 1,024 KiB `/tmp_bt` once `core.bin` + `PrismLink.mod` + Sony files occupy > ~120 KiB. Full-size `shot` on retail 1 MiB `/tmp_bt` bodies should target SD (`shot`) or a future compressed/half-res RAM option.
- The post-fix `PrismLink.mod` (`ea782fb6…`) is Unicorn/unit verified (`test_prism_link_mod` 7/7, `test_mlv2_phase2_unicorn` 4/4) and has not yet been re-flashed to the physical camera.
- `hud_draws=0` because `live_view` was `0` during MSC/menu transitions; on-LCD HUD badge rendering in active Live View (`query_live_view() == 1`) was not captured in this run.
- Physical `ILCE-6400` remains QEMU-only pending separate explicit approval.
- `prism-mods` port stays gated on `AlphaPrism-dev/prism-loader#8`.
