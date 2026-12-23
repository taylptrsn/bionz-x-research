# E2600009 — ILCE-7C FW 2.03 `MrpwDeviceManager` remote-keypad port (`kpguard_mrpw`)

> *Renumbered from `E2600001` to `E2600009` when merging `origin/main` PR #22 (`EShutterSpeed`, which owns `E2600001`).*

- **Date:** 2026-12-21
- **Status:** `verified-physical`
- **Target:** `ILCE-7C` FW 2.03 (`libInfraRemote.so`, `8,692,096 B`, SHA-256 `86f9ef5109233102b5e574412007b04aebfdad6e3e0e6cf9f256bc04a2bad858`)
- **Related:** `E0834` (identified `MrpwDeviceManager` architecture), `E0888` (`0x9205`/`0xD23F` workaround)

## Summary

Ported `remote_keypad` / `kpguard` to `ILCE-7C` FW 2.03's `MrpwDeviceManager` architecture using a `210 B` ARM Thumb-2 cave payload (`mrpw_c2k.S`) placed in the `408 B` zero-filled RX page tail of `libInfraRemote.so` (`0x81ae68..0x81afff`). Only `8 B` of stock `.text` are modified:

- `0x691d8c` (`4 B`): `MrpwDeviceManager::ControlDevice(uint16_t, uint32_t, uint8_t **)` stock `2de9f043` (`push.w {r4-r8, sb, lr}`) → `b.w 0x81ae68` (`89f16cb8`), resuming stock at `0x691d90` with `r0/r1/r2/r4-r11/sp/lr` preserved (`r3`/`r12` scratch).
- `0x6930be` (`4 B`): `MrpwDeviceManager::MakeSupportedCodeListFromBoard` stock `d6f7beee` (`blx #0x669e3c`) → `bl 0x81aeec` (`87f115ff`), appending `0xD2F1..0xD2FD` via `std::vector<uint16_t>::push_back` before the `0x0000` terminator.

Verified PLTs (via `.rel.plt`): `osal_valloc_msg_wait` (`0x65feec`), `osal_snd_msg` (`0x67412c`), `_ZNSt6vectorItSaItEE9push_backERKt` (`0x669e3c`), `_ZN17MrpwDeviceManager13ControlDeviceEtjPPh` (`0x65babc`).
`InfraInput` queue/msg IDs match `ILCE-6400` (`QUEUE=0x7A0020`, `MSG_ID=0x016A8471`). All 13 key/wheel codes were verified in `ILCE-7C` FW 2.03 `libObj.so` (`0x01AB`, `0x7095`, `0x0066`, `0x01F8`, `0x01AC`, `0x01F7`, `0x0003`, `0x0030`, `0x0015`, `0x01AF`, `0x01F9`, `0x10000016`, `0x10000017`).

## Files and Build Artifacts

- Sources: `mods/remote_keypad/mrpw_c2k.S`, `mods/remote_keypad/gen_patch_mrpw.py`, `mods/remote_keypad/verify_mrpw.py`, `mods/remote_keypad/kpguard_mrpw.c`, `mods/remote_keypad/build_mrpw_macos.sh`
- Tests: `tests/test_remote_keypad_mrpw.py`
- Local git-ignored build artifacts (`artifacts/tests/remote-keypad-a7c203/`):
  - `mrpw_c2k.bin` (`210 B`, SHA-256 `b00c75a80c575376e883093c69f8b69096ef50018e3d305a05be966c8dd20041`)
  - `kp_mrpw_patch.h` (SHA-256 `e10e7de5aed9d77461fd7e266ea195db88e92e460a86819146af0eca43daf3fe`)
  - `kpguard_mrpw` (`12,724 B` static freestanding ARMv7-A/Thumb-2, `-Wall -Wextra -Werror`, SHA-256 `b02a11976ba2f74d172a63da5ace716fbc7c549e28a23dabb42510eab59ad6ec`)

## Verification

### 1. Offline Build, Unicorn, and Unit Tests
- `bash mods/remote_keypad/build_mrpw_macos.sh` → `VERDICT PASS` (`210 B`, `adv_hook=0x0081aeec`, `end=0x0081af3a`).
- `./venv/bin/python -m unittest tests/test_remote_keypad_mrpw.py tests/test_remote_keypad_mod.py -v` → `15` OK (`1` skipped: `arm-linux-gnueabi` not installed on macOS).

### 2. QEMU (`sony-a7c`, strict DWC3 USB gadget)
- Receipt: `artifacts/tests/remote-keypad-a7c203/qemu-run/report.json` (SHA-256 `f417fc03aee7a9e25fa6405b14d2dd6e116ba36e61da44e372f8ffef8cd07b9d`, `ALL_PASS` in `168.4 s`, exit code `0`).
- Environment: `RECIPE=ilce_7c`, `strict-ep0=on`, `strict-bulk=on`, `captured-start-gate=on`, `054C:0D2B` (`out_ep=0x4`, `in_ep=0x3`), `libInfraRemote.so` mapped at `0x25851000..0x2606c000` (`pid=157`).
- Stock `0x9202`: `version=200`, `props=65`, `controls=15`, `keypad_present=[]`.
- `kpguard_mrpw status` → `STATE stock`; `install` → `FREEZE threads=191`, `INSTALLED mrpw-v1`; `status` → `STATE mrpw-v1`.
- After VBUS cycle, `0x9202`: **`props=78` (+13)**, `controls=15`, all `0xD2F1..0xD2FD` present.
  - Note: `MrpwDeviceManager::MakeSupportedCodeListFromBoard` appends into the **first** list in Sony's `0x9202` dataset (`props`: `65 → 78`), not the second (`controls`: `15`).
- `0x9207` reactions (all `rc=0x2001`):
  - `0xD2F1=1` (MENU open): `303,625` px diff (Live View `-PC-` → `Network1 > PC Remote Function`).
  - `0xD2FC=1` (wheel +1): `55,558` px diff (row highlight `PC Remote Function` → `Airplane Mode`).
  - `0xD2FD=1` (dial +1): `0` px diff (accepted; no effect on a menu list row).
  - `0xD2F1=1` (MENU close): `303,567` px diff (returned to Live View `-PC-`).
  - `0xD2F2=1` (Fn open): `128,960` px diff (opened Fn Quick Menu `Drive Mode`).
- `kpguard_mrpw remove` → `FREEZE threads=192`, `REMOVED mrpw-v1`; post-VBUS `0x9202` returned identically to `props=65`, `controls=15`, `keypad_present=[]`.

### 3. Physical `ILCE-7C` FW 2.03 Hardware (volatile `/tmp_bt` only)
- Receipts:
  - `artifacts/tests/remote-keypad-a7c203/live_mrpw_install.txt` (SHA-256 `caa4fe55e1f7a0fcaf3278d1eb3d7c5cf424ad1d5ed895a1187a17e605ca2e61`)
  - `artifacts/tests/remote-keypad-a7c203/live_mrpw_remove.txt` (SHA-256 `493e8b7a1e9be03db4ed205e6ecd9e561092c5abbdc88ec66b076ae4bf7a3d45`)
- Install via Senser (`054C:0D29 → 054C:0336`) + one-shot `VcdProbe.mod` runner in volatile `/tmp_bt`:
  - `pid=162`, `libInfraRemote.so` `0x2070d000..0x20f28000` (`0x81b000` RX).
  - `STATUS_PRE`: `STATE stock` (`RC_STATUS_PRE=0`).
  - `INSTALL`: `FREEZE threads=192`, `INSTALLED mrpw-v1` (`RC_INSTALL=0`).
  - `STATUS_POST`: `STATE mrpw-v1` (`cave=mrpw-v1 ctrl_hook=mrpw-v1 adv_hook=mrpw-v1`, `RC_STATUS_POST=0`).
  - `/proc/uptime`: `1877.49 → 1878.01 s` (`0.52 s`).
- Live USB PC Remote (`054C:0D2B`, `pyusb` after releasing `ptpcamerad`/`icdd`):
  - `GetDeviceInfo (0x1001)` `rc=0x2001` (`303 B`), `CloseSession (0x1003)` `rc=0x2001` (after `0x201e` from `ptpcamerad`), `OpenSession (0x1002)` `rc=0x2001`, `SDIOConnect(1..3)` `rc=0x2001`.
  - `0x9202`: `version=200`, **`props=78`**, `controls=15`, **`keypad_present=13/13`** (`0xd2f1..0xd2fd`).
  - `0x9207`: `0xd2f1=1` (MENU), `0xd2fc=1` (wheel +1), `0xd2f1=1` (MENU), `0xd2f2=1` (Fn) all `rc=0x2001`. Physical LCD opened the Menu and navigated to `Playback1` first entry.
- Remove & cleanup via Senser (`054C:0D29 → 054C:0336`):
  - `REMOVE`: `FREEZE threads=192`, `REMOVED mrpw-v1` (`RC_REMOVE=0`).
  - `STATUS_AFTER`: `TEXT cave=stock ctrl_hook=stock adv_hook=stock`, `STATE stock` (`RC_STATUS_AFTER=0`).
  - `/proc/uptime`: `2449.49 → 2449.75 s` (`0.26 s`).
  - Removed `/tmp_bt/kpguard_mrpw`, `/tmp_bt/vcd_probe.sh`, `/tmp_bt/mods/MrpwInst.mod`, `/tmp_bt/mods/MrpwRem.mod`, and temporary receipts.
- Overall `/proc/uptime` was strictly monotonic across the session (`1877.49 → 1878.01 → 2449.49 → 2449.75 s`); zero reboots, zero NAND/flash or SD writes.

## Open Follow-Ups
- `ILCE-7C` FW 2.00 `menu_touch_full` parity (`9/29` sites missing, `a7c.toml` fail-closed) remains blocked on a FW 2.00 user-space dump (not available locally).
