# E2600006 — Prism Link Bidirectional PC Remote (`0x9209`/`0x9205` + `0x9207`), `shot ram`/`shot buf`, and `mod_v2.ld` `ALIGN(8)` Silicon Fix

- **Date:** 2026-12-21
- **Status:** `verified-physical` (`ILCE-7C` FW 2.03 volatile `/tmp_bt`, zero NAND/SD writes; `ILCE-6400` remains QEMU-only)
- **Branch:** `feat/prism-link-phase2`
- **Extends:** [E2600005](2600005-prism-link-phase2-physical-a7c-203.md); keeps `E2600002`–`E2600005` immutable.

## Summary

Streamlined `PrismLink.mod` and `tools/research/prism_link.py` into a **single-mode, hands-free PC Remote (`054C:0D2B`)** developer/agent toolkit verified on both `sony-a7c` QEMU (strict DWC3) and physical **`ILCE-7C` FW 2.03** hardware:

1. **Size compaction (`-Oz` + `--gc-sections`):** Switching `mods/prism_link/build_macos.sh` to `-Oz -ffunction-sections -fdata-sections` + `--gc-sections` shrank `PrismLink.mod` from `30,676 B` to **`28,408 B`** (`4,360 B` headroom to 32 KiB, code `24,776 B`, `flags=0x140`, `targets=7`, `sha256: a1c1ea989e2477608a924ad842be317babb3a18fd2bff72f649123309455b3cc`) even after adding 4 new hooks + 2 word patches across all 5 hooked targets (`ILCE-7C` 2.03, `ILCE-6400` `8.2.6.0`/`8.2.5.7`, `ILCE-7M3` 4.04, `ZV-E10` 2.03).
2. **`mod_v2.ld` `ALIGN(8)` silicon alignment fix:** Physical `ILCE-7C` FW 2.03 exposed a hard Cortex-A5 alignment trap on `MENU` press whenever `code_bytes % 8 == 4` (`0x60c4`): Clang emitted `strd r5, r0, [r4]` targeting `__smod_bss` (`pl_on()` `0x902`), which passed on QEMU (`SCTLR.A = 0`) but crashed on real silicon. Updated `tools/native_camera/mlv2/mod_v2.ld` from `ALIGN(4)` to **`ALIGN(8)`** (`code_bytes = 24,776 = 0x60c8`, `mod 8 == 0`) and added `assert csz % 8 == 0` in `mods/prism_link/build_macos.sh`.
3. **Bidirectional PC Remote over stock Sony PTP (`0x9209`/`0x9205` + `0x9207`):**
   - Legacy `0x9203` (`SDIOGetExtDevicePropDesc`) stalled EP3 in `ver=200` (`SDIOConnect 0x12C`) on `sony-a7c` QEMU even on stock `0x5005`, whereas `0x9205(0xD2FE)` (Data-Out) and `0x9209()` (`SDIOGetAllExtDevicePropInfo`, Data-In) both succeed in `ver=200`.
   - Hooked the single 4-byte `blx` call sites to `MrpwDeviceManager::GetAllExtDevicePropInfo` (`0x9209`: `a7c 0x6af990`, `a64 0x00fe46`, `a7m3 0x00fe22`, `zve10 0x6b2378`) and `MrpwDeviceManager::SetExtDevicePropValue` (`0x9205`: `a7c 0x6b1fb8`, `a64 0x00fc3c`, `a7m3 0x00fc18`, `zve10 0x6b4a2c`) via zero-reloc PIC Thumb-2 trampolines (`pl_ptp_get_desc`, `pl_ptp_set_val`).
   - `0x9209` is gated by a self-disarming `bss->ptp_rd_armed` flag (`PL_OFF_PTP_RD_ARMED = 18`): when disarmed (`0`), `0x9209()` tail-branches straight to stock Sony properties with `r0..r3, lr, sp` untouched.
   - Binary framing on `0x9205(0xD2FE)`: `PLS0` (seek/arm/disarm channel `0..9`), `PLW0` (atomic `@end`-framed `/tmp_bt/prism/cmd` write + `cmd_kick` `<= 50 ms` helper wakeup), `PLU0` (chunked `.mod` upload to `/tmp_bt/mods/<name>.mod` with strict filename/`<= 64 KiB` validation). Streaming readback on `0x9209()`: `PLR0` (16 B header + payload, auto-advancing offset, self-disarming on EOF).
4. **1 MiB `/tmp_bt`-safe `shot ram` + zero-tmpfs `shot buf`:**
   - `shot ram` defaults to 2×2 downsampled raw `320×240` `RGBA4444` (`PLSH`, `153,616 B` at `/tmp_bt/prism/shot.bin`), leaving > 700 KiB free on `1 MiB` `/tmp_bt` and preserving 4-bit OSD alpha.
   - `shot buf` captures full `640×480` `RGBA4444` (`614,416 B`) into `st->shot_buf_va` with **zero bytes written to `/tmp_bt`**, streamed directly over `0x9209` channel `8` (`PL_CH_SHOT_BUF`).
   - `tools/research/prism_link.py` adds persistent `PtpLinkSession` (using `client.drv.sendWriteCommand`/`sendReadCommand`), automatic `0x9207(0xD2F1=1)` Menu pulse (`0.85 s` hold + readback poll), proactive macOS `ptpcamerad`/`icdd` reclaim + `GenericUsbException` retry, USB PID auto-detection, `--reset-state`, `batch` mode, and pure-stdlib `PLSH` `RGBA4444` → transparent PNG encoding.

## Verification Receipts

- **Unicorn & unit tests (`29/29 OK`):** `mods/prism_link/test_prism_link_unicorn.py` (6/6), `tests/test_prism_link_mod.py` (9/9), `tests/test_mlv2_phase2_unicorn.py` (4/4), `tests/test_mlv2_hooks_revert_unicorn.py` (2/2), `tests/test_pack_mod_v2_targets.py` (8/8).
- **Strict DWC3 `sony-a7c` QEMU (`artifacts/tests/prism-link-phase2/verify_qemu_c2_a7c.py`, `101.8 s`, `ALL_A7C_C2_PTP_CHECKS_PASS`, receipt `artifacts/tests/prism-link-phase2/qemu-c2-a7c/report.json`):**
  - `0x9202 054C:0D2B`: `props=112 controls=28 prism=15/15`
  - `PLW0` + `0x9209`: `status` (`ver=2 ml_ctrl_en=True ptp_io_hits=1 osd_src=2`), `maps`, `peek libtestcmd.so` = `7f454c46`
  - Stock `0x9209()` passthrough (auto-disarmed): `rc=0x2001 len=2990`
  - Auto-Menu `ui_drain` `mods.json` over `0x9209`: `{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}`
  - Zero-tmpfs `shot buf`: `NO_SHOT_FILE` on `/tmp_bt`, streamed `614,416 B` → `640×480` PNG `17,589 B` (`nonzero_px=27976`)
  - `PLU0` upload: `../evil.mod` rejected (`CLEAN`); 3-chunk `4,096 B` `QemuC2Test.mod` verified via `read` + `PL_CH_READ` (`sha256=5b8d1e559b0f247e85c97ea1fe466b280de16d01b9b18545afbf2f4579dc868b`)
- **Physical `ILCE-7C` FW 2.03 (volatile `/tmp_bt`, zero NAND/SD writes, single-mode PC Remote `054C:0D2B`):**
  - `status` (`--reset-state`): `ver=2`, `body=ilce_7c_203`, `pid=162`, `helper_tid=870`, `threads=196`, `ml_ctrl_en=true`, `osd_src=2` (`640×480`), `live_view=1`, `ptp_io_hits=1`, `uptime_ms=920320`
  - `mods` (hands-free auto-Menu pulse + `0x9209` readback): `{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}`
  - `shot --buf --out /tmp/a7c_osd.png`: zero-tmpfs `640×480` RGBA PNG (`6,344 B`, `8,322` non-zero OSD pixels)
  - `batch "selftest" "status"`: `463822273 OK selftest` → `463822350 OK status` (**77 ms** round-trip over persistent PC Remote session)

## Honest Boundaries & Remaining Follow-ups

- Remaining CLI subcommands (`maps`, `diff`, `watch`, `widget`, `emit`, `tap`, `gfx-off`, `dump`, `prepare-off`, `teardown`) are not yet wired onto the `PtpLinkSession` branch in `tools/research/prism_link.py` (host-only follow-up).
- Live USB mode toggle (`usb pcremote --apply` / `usb msc --apply` synthetic disconnect/reconnect trigger), silent in-camera `ui_drain`, active front-buffer HUD compositing, `ILCE-7C` `usb_debugd` qualification, `ZV-E10` 2.02 unpack, physical `ILCE-6400` verification, and `prism-mods` port (`AlphaPrism-dev/prism-loader#8`) remain open follow-ups.
