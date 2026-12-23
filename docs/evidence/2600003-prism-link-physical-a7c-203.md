# E2600003 — Physical `ILCE-7C` FW 2.03 verification of Prism Link (Dev) (`PrismLink.mod`)

- **Date:** 2026-12-21
- **Status:** `verified-physical` (`ILCE-7C` FW 2.03 only; `ILCE-6400` remains QEMU-only, and `ILCE-7M3` / `ILCE-6400A` / `ILCE-7RM4A` tools-only targets remain unverified)
- **Target:** `ILCE-7C` FW 2.03 (`ilce_7c_203`, `tgt_idx=0`, `im.elf` `pid=162`, `ui_tid=404`, `helper_tid=1407`, `libtestcmd.so` `0400c000-0400e000`)
- **Artifact:** `mods/ilce_7c_203/PrismLink.mod` (`22,568 B`, code `21,288 B`, SHA-256 `74530631e8d9626389a614863fa976d1e6af38670f16f23785452e3bb8d1efa0`, volatile `/tmp_bt` only)
- **Related:** `E2600002` (implementation, Unicorn, and QEMU verification), `E2600009` (`MrpwDeviceManager` remote-keypad port)

## Claim

On a physical **`ILCE-7C` FW 2.03** camera over volatile `/tmp_bt` (zero NAND or SD writes), `PrismLink.mod` (`E2600002`) passed all **13/13** Senser/guard/framing/peek checks (`SENSER_VERIFY=PASS`) and full USB **PC Remote (`054C:0D2B`)** PTP verification (`PTP_VERIFY=PASS`, `0x9202` `props=80` / `+15`, `15/15` codes `0xD2F1..0xD2FF`, all eight `0x9207` calls `rc=0x2001` with physical LCD confirmation, and `hook_hits=8` on post-PTP Senser readback), with strictly monotonic `pid=162` and `uptime_ms` (`1017370 -> 1150050 -> 1381050 ms`, constant `threads=196`).

Two host-CLI bugs in `tools/research/prism_link.py` were caught and fixed prior to running on hardware:
1. Added `senser_path()` mapping `/tmp_bt/...` to Jiritsu's required `/tmp/jiritsu/../../tmp_bt/...` traversal prefix (matching `flash_ram_fast.py`).
2. Added macOS `_unmount_sony_disks()` before `SenserSession()` so `IOUSBMassStorageDriver` releases external camera volumes.

## Receipts

- `artifacts/tests/prism-link-a7c203/live_senser_verify.json` (git-ignored, SHA-256 `9b77bc9635303d654a6f63d15d6a61c701296c00e1cac0d68f36060a7d3cba82`)
- `artifacts/tests/prism-link-a7c203/live_ptp_verify.json` (git-ignored, SHA-256 `e3c4fef4af0892247f7c116143eeba815f66914eee224f054c197cf5300466a0`)
- Scripts (git-ignored): `artifacts/tests/prism-link-a7c203/live_prism_stage.py`, `artifacts/tests/prism-link-a7c203/live_prism_verify.py`
- Host unit & Unicorn regression after `prism_link.py` fix: `tests/test_prism_link_mod.py` **7/7 OK** (added `test_senser_path`), `tools.research.prism_link selftest --mode unicorn` **4/4 OK**.

## Observations

### 1. Initial Senser `selftest` & `status` (`054C:0D29 -> 054C:0336`)
- `430509878 OK selftest`: `PASS 1_target ilce_7c_203`, `PASS 2_mlv2_bus caps=0x3f`, `PASS 3_helper tid=1407`, `PASS 4_hooks keypad_en=1`, `PASS 5_read_guard`, `PASS 6_peek_guard`, `SUMMARY 6/6`.
- `status.json`: `magic="PLNK"`, `ver=1`, `tgt_idx=0`, `body="ilce_7c_203"`, `verified=true`, `hooks=true`, `pid=162`, `ui_tid=404`, `helper_tid=1407`, `uptime_ms=1017370`, `bus_caps=63`, `ml_ctrl_en=false`, `keypad_en=true`, `on_mods_tab=1`, `enter_seq=114`, `mod_count=12`, `rss_kb=68944`, `threads=196`.

### 2. Single-Session Senser Verification (`live_prism_verify.py --senser`, `13/13 PASS`)
- `selftest_6_of_6`: `SUMMARY 6/6`
- `end_framing`: `held=True after=101 OK status`
- `read_proc_uptime`: `1142.81 3775.12`
- `read_dev_mem_refused`: `103 ERR_RANGE read_denied`
- `read_sys_refused`: `104 ERR_RANGE read_denied`
- `maps_libtestcmd`: `0400c000-0400e000 r-xp 00000000 fc:0f 37012      /usr/lib/libtestcmd.so`
- `peek_libtestcmd_elf`: `7f454c46` (`\x7fELF`)
- `peek_null_refused`: `107 ERR_RANGE peek_denied`
- `debugger_fail_closed`: `108 ERR_UNSUPPORTED dbg_unqualified`
- `usb_fail_closed`: `109 ERR_UNSUPPORTED usb_unsupported`
- `ml_ctrl_gated`: `110 ERR_THREAD ml_ctrl_disabled`
- `hud_full`: `hud_mode=2`
- `uptime_monotonic`: `pid 162->162 uptime_ms 1017370->1150050`

### 3. USB PC Remote PTP Verification (`live_prism_verify.py --ptp`, `054C:0D2B`)
- `GetDeviceInfo` `rc=0x2001` (`303 B`), `CloseSession` `rc=0x2001`, `OpenSession` `rc=0x2001`, `SDIOConnect(1..3)` `rc=0x2001`.
- `0x9202`: `version=200`, **`props=80`** (`+15` over stock `65`), `controls=15`, **`prism_present=15/15`** (`0xd2f1..0xd2ff`).
- `0x9207` (all `rc=0x2001`): `0xd2f1=1` (MENU open), `0xd2fc=1` (wheel +1), `0xd2f1=1` (MENU close), `0xd2f2=1` (Fn open), `0xd2ff=2` (`arg=2`), `0xd2fe=6` (`hud full`), `0xd2ff=0`, `0xd2fe=1` (`status`).
- Physical LCD confirmation (user observed): opened Menu, scrolled one step, closed Menu, and opened Fn.

### 4. Post-PTP Senser `status` (`054C:0D29 -> 054C:0336`)
- `pid=162`, `uptime_ms=1381050` (strictly monotonic `1017370 -> 1150050 -> 1381050 ms`, zero reboot).
- `hook_hits=8` (exact match to the 8 `0x9207` transactions), `hud_mode=2`, `usb_mode=3`, `debugger=3`, `on_mods_tab=0`, `enter_seq=114`, `mod_count=12`, `ppf_frames=4084`, `fps_x10=275` (`27.5 FPS`), `rss_kb=73552`, `threads=196`.

## Scope & Remaining Boundaries

- **Physical verification covers `ILCE-7C` FW 2.03 only.** `ILCE-6400` (`8.2.5.7`) remains QEMU-only pending explicit approval; `ILCE-7M3`, `ILCE-6400A`, and `ILCE-7RM4A` tools-only targets remain unverified.
- **`usb` (`Bkup_Read` override) and `debugger` (`usb_debugd`) stay fail-closed (`ERR_UNSUPPORTED`).** Switching `MSC <-> PC Remote` was performed manually on the camera menu.
- **`PL_ENABLE_ML_CTRL=0`** remains locked in v1 (`mods`/`reload`/`emit`/`tap`/`widget` return `ERR_THREAD`).
- **`PrismLink.mod` left running in volatile `/tmp_bt`** after verification (clears on power cycle or `prism_link.py teardown`).
