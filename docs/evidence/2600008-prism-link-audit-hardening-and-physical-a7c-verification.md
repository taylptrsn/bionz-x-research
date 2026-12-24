# E2600008 — Prism Link Audit Hardening, Camlink Reuse, and Physical ILCE-7C FW 2.03 Verification

- **Date:** 2026-12-22
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Target:** Physical `ILCE-7C` FW 2.03 (`a7c_203`, `im.elf` `pid=162`); `ILCE-6400` remains QEMU-only.
- **Scope:** Volatile RAM / PC Remote verification of rebuilt `PrismLink.mod` (`31,432 B`, `code_bytes=27,800` mod 8 == 0, `sha256: 0a7615a14ef735f32b974afbaf0caf918086b8127d42983af4ec11210962de4f`), `tools/research/camlink/`, `tools/research/prism_check.py`, `tools/research/prism_link.py`, and `prism_usb_debugd.elf` (`7,452 B`, `sha256: d7d3545c...`).
- **Artifacts (local, git-ignored):**
  - `artifacts/tests/prism-link-a7c203/live_e2600008_usb_all_final.json` (`sha256: d78fd057bf66ec01425742445672a203faf11bb2adfba7ee4914a5d33acfc4b7`, `bus_caps=127`, **18/18 PASS**)
  - `artifacts/tests/prism-link-a7c203/live_audit_usb_all.json` (`sha256: 0e462cf3571d8d696342d60ecbb3d5c9c5a3d78f37920813307246cfc67c5024`, earlier `bus_caps=63` run)
  - `artifacts/native/prism-usb-debugd/prism_usb_debugd.elf` (`7,452 B`, `sha256: cd3f84c9592126d77292d58dadafac29bdc58e410f9867258f64b8003480583f`)
  - `artifacts/tests/prism-link-phase2/mlv2-a7c203/core.bin` (`34,368 B`, `sha256: 16fa96ab6aa2c153415e12327893a846695ffd0ac92e64ff7bfd033480c1af41`)

## 1. Summary

1. **Offline & Unicorn verification (4-iteration audit hardening, `T-01`–`T-148`, 0 Open):**
   - `mods/prism_link/test_prism_link_unicorn.py`: **7/7 OK** (`25.7 s`), including multi-target Phase 2 (`tgt_idx in (1, 3, 6)`), `live_view == 0` HUD gating, multi-chunk `PLR0` EOF auto-disarm + re-seek, out-of-order `PLU0` abort (`plu0_errs`), `vfork` failure (`ERR_IO`), and both `pl_off()` clean-exit (`thread_alive == 0` -> `magic == 0`, `status.json` unlinked) and timeout (`thread_alive == 1` -> `ERR_THREAD thread_timeout`) paths.
   - 9 targeted host modules (`test_camlink`, `test_prism_check`, `test_prism_link_mod`, `test_flash_ram_fast_watch`, `test_reload_mod`, `test_install_mlv2`, `test_camera_transport`, `test_camera_telemetry`, `test_build_mod`): **118/118 OK** (`skipped=2`, WSL Windows-only).
   - `prism_check --backend sim --suite all`: **18/18 PASS**; `ci_check --summary`: **7/7 PASS** (`216` guardrail tests).

2. **Full Touchless Physical `ILCE-7C` FW 2.03 Verification (`bus_caps=127`, `pid=162`, monotonic `uptime_ms 178350 -> 191470 -> 197250 -> 264230`, zero reboots):**
   - **Touchless MSC (`054C:0D29`) → PC Remote (`054C:0D2B`):** `prism_link --msc-pid 0x0D29 usb pcremote --apply` → `520064575 OK usb_apply_started` → `USB_MODE_SWITCHED kind=ptp pid=0x0d2b`.
   - **Unified `prism_check --backend usb --ptp-pid 0x0D2B --suite all --allow-usb-switch`:** **18/18 PASS, 0 FAIL, 0 SKIPPED**, and non-`sudo` `prism_check --compare` vs `--backend sim` returned **`OK expected=0 unexpected=0`**.
   - **Verified PTP mod push & warm `AUTO_ON` / `reload_mod_tag`:** `push BitrateBoost.mod` auto-loaded and auto-enabled `Bitrate Boost` (`T-80`, `"on": true`, zero Menu press), and re-push confirmed `520116303 OK reload_queued (reload_ok 04055000\nreload_mod_tag BitrateBoost.mod 04055000)` in `642.2 ms` (`T-81`).
   - **Touchless PC Remote → MSC + upgraded `prism_usb_debugd.elf` (`7,452 B`, `cd3f84c9...`):** `usb msc --apply --debugger` → `USB_MODE_SWITCHED kind=msc pid=0x0d29 debugger=armed`; `dbg-ping` (`PONG protocol=2 pid=1006`), `usb-state` (`daemon=PRISM_USB_DEBUG_V2 pid=1006 node=/dev/usb/usb_extcmd:present`), `info`, **`OP_PS`** (`1 launch_shell.el`, `2 kthreadd`, ...), and **`OP_THREADS`** (`162 im.elf`, `163 uipc_proxy_0`, `166 ULOGIOD_MAIN`, `172 mwf_monitor_inp`, `318 THREAD_INFRA0`, ...).
   - **Zero-Senser MSC → PC Remote return:** `camera_debugger.py exec` (`usb pcremote apply`) stopped `prism_usb_debugd.elf` (`debugger=0`) and returned to `054C:0D2B` with constant `pid=162`, `bus_caps=127`, `mod_count=2`, `threads=196`, `uptime_ms=264230`.
   - **First physical silicon proof of:** `plu0_uxc_roundtrip` (`16 B`), `shot cancel` (`OK shot_cancelled`), `shell --jsonl` (`72–93 ms/cmd`), `OP_PS`/`OP_THREADS` in `prism_usb_debugd.elf`, `reload_mod_tag` + warm `AUTO_ON` in `core.c`, and enriched `status.json`/`mods.json` fields (`usb_got`, `dbg_pid`, `shot_bytes`, `cmd_drops`, `plu0_errs`, `last_msg`, `folder`/`status`/`stale`/`flags`/`act`/`has_off`).

## 2. Hardware Hazards & Bugs Caught and Fixed on Silicon

1. **Wire header version in `prism_usb_debugd.c` (`T-92` regression):** Changing `g_resp.version` from `1u` to `2u` caused `tools/camera_debugger.py:decode()` (`PROTOCOL_VERSION = 1`) to raise `ProtocolError`. **Fix:** Restored `g_resp.version = 1u` (while `OP_INFO` text continues advertising `protocol=2`) and rebuilt `prism_usb_debugd.elf` (`7,452 B`, `cd3f84c9...`).
2. **Duplicate `_next_seq()` pairs in `tools/research/prism_link.py`:** `itertools.count(start)` with `(next(...) & 0x7FFFFFFE) | 1` mapped consecutive even/odd integers to the same odd `seq`, letting `peek_null_refused` read `maps_present`'s prior `OK maps_ok` reply. **Fix:** Stepped `_SEQ_COUNTER` by `2` starting on an odd seed.
3. **Brand-new `AUTO_ON` mod push confirmation (`push_mod()`):** Newly staged mods trigger `scan_mods()` + `AUTO_ON` in `core.c` without writing `reload.result`. **Fix:** Fall back to checking live `mods.json` for the pushed mod's SMOD name before timing out.
4. **Senser `debugger on` `/dev/usb/usb_extcmd` contention:** Launching `prism_usb_debugd.elf` directly while Senser (`054C:0336`) holds `/dev/usb/usb_extcmd` triggered a USB disconnect (`"Check the connected device"`). **Fix:** `prism_link.py` refuses bare `debugger on` over Senser (exit `2`, pointing to `prism_link --ptp usb msc --apply --debugger`; override via `--allow-senser-debugger`).
5. **`sudo` receipt mode `0600`:** `atomic_write_bytes()` in `tools/research/camlink/receipts.py` used `mkstemp()` (`0600`), blocking non-`sudo` `prism_check --compare`. **Fix:** `os.chmod(tmp_path, 0o644)` before `os.replace()` on POSIX.
6. **Cold-boot `install-a2` with `AUTO_ON` `BUS1` mods:** When persistent boot loads `AUTO_ON` `BUS1` mods, `EventManager::push` (`libObj.so+0x8a1894`) is already hooked, so `usb_pc_remote_bin install-a2` refuses cleanly (`rc=-13`) and `prism_autoboot_jit.c` logs `PRISM_AUTOBOOT_ERR install-a2`. Upgrading boot `core.bin` to `BUS1 v2` (`bus_caps=127`) avoids `install-a2` entirely.
