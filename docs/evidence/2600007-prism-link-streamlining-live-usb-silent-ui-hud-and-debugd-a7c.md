# E2600007 — Prism Link Streamlining: Live USB Re-enumeration, Silent `ui_drain`, Active Front-Buffer HUD, and `prism_usb_debugd.elf` on Physical `ILCE-7C` FW 2.03

- **Date:** 2026-12-21
- **Status:** `verified-physical` (`ILCE-7C` FW 2.03 volatile `/tmp_bt`, zero NAND/SD writes; `ILCE-6400` remains QEMU-only)
- **Branch:** `feat/prism-link-phase2`
- **Extends:** [E2600006](2600006-prism-link-bidirectional-pcremote-and-align8.md); keeps `E2600002`–`E2600006` immutable.

## Summary

Completed and physically verified all six Prism Link streamlining upgrades on **`ILCE-7C` FW 2.03** silicon (with zero Senser `auth.stop()` disconnects during the MSC ↔ PC Remote debugger round-trip):

1. **Full PC Remote CLI parity (`tools/research/prism_link.py`):** Wired `maps`, `diff`, `watch`, `widget`, `emit`, `tap`, `gfx-off`, `dump`, `prepare-off`, `teardown`, `usb`, `hud`, `debugger`, `keypad`, `breadcrumbs`, `reload`, `unload-all`, and `stage` onto `PtpLinkSession` (`PLW0` + `0x9209`).
2. **Silent `ui_drain` without Menu flash (`tools/native_camera/mlv2/mlv2.h`, `core.c`):** Added `MLV2_BUS_CAP_UI_DISPATCH` (`1u << 6`) and a lazy `ViewManager::dispatchEvent` hook (`a7c_203` `libObj.so + 0x008a2d8c`, `a6400 8.2.5.7` `0x00843a84`, `a7m3 4.04` `0x00865474`; fail-closed `0u` elsewhere) triggered via queue-3 wake event `MLV2_UI_DRAIN_EVENT` (`0x150FFF01u`). Drains `mods`, `enable`, `disable`, `reload`, and `push` silently in Live View.
3. **Active front-buffer HUD compositing (`mods/prism_link/prism_link.c`):** `probe_maps_osd()` caches up to 8 `rw-s /dev/stream` `(pa, va, sz)` mappings; `pl_render_cb` (`MLV2_RENDER_BEFORE`, zero syscalls) matches `records[i].pa` → active `va` (`osd_src=3`), composites the HUD badge, and clears cleanly on `hud off`.
4. **Live USB mode re-enumeration (`usb <stock|pcremote|msc> --apply [--debugger]`):** Calls `UsbControl::GetInstance`/`sendJackStatusToInput` (`a7c_203` `0x11c20`/`0x12f08`, `a6400` `0x11968`/`0x12b24`, `a7m3` `0x11984`/`0x12b40`) and `CmnViewNetworkUtil::startRemoteUSB`/`stopRemoteUsb` (`a7c_203` `0x474ac0`/`0x474402`), and unlinks `/tmp_bt/mlv2/usb_pc_remote` on `usb stock` / `usb msc`.
5. **Freestanding zero-libc `prism_usb_debugd.elf` (`tools/native_camera/prism_usb_debugd.c`, `build_prism_usb_debugd_macos.sh`):** Protocol v2 USB debugger daemon over `/dev/usb/usb_extcmd` (feature `0x23`, opcode `0x7a`, `USB_REG=0xc00ceb00`, `USB_UNREG=0xc002eb01`, `USB_RECV=0xc014eb02`, `USB_SEND=0xc014eb03`, MSC-only per `E0401 §7`).
6. **One-command `stage` + touchless cold-boot `a2` `auto_boot` + warm hands-free `core.bin` activation:** `prism_link.py stage` stages `core.bin`, `PrismLink.mod` (`AUTO_ON=1`), and optional `--stage-debugger`, uses `usb_pc_remote_arm` (`a2 2` → `ml_before_set_root(0, 0)`) when `A7M3_RAM_WATCH_READY` is active, and pulses `0x9207(0xD2F1=1)` once over PTP on warm `core.bin` upgrades.

## Hardware & Build Defects Caught and Fixed

1. **LLVM 22 `.thumb_func` label-diff offset bug (`mods/usb_pc_remote/usb_pc_remote_stub.S`):** Under macOS LLVM 22, `(sym - _start) + 1` evaluated to an **even** offset (`+2`) instead of odd (`+1`), crashing immediately in Unicorn (`6` errors, `2` failures). Fixed portably to `(sym - _start) | 1` (**8/8 Unicorn OK**). Also updated `mods/usb_pc_remote/build_macos.sh` for `-static -Wl,--image-base=0`, `objcopy -j .text` (`508 B`), bash 3.2 `set -u`, `--ld-path`, and Zig ARM Linux glibc headers.
2. **Non-executable Senser-staged debugger binary (`Sense 0x2 0xff 0xff`):** Senser `j_write` created `/tmp_bt/prism_usb_debugd.elf` with mode `0644`, so the `vfork` child's `execve` failed with `-EACCES` while the parent reported `dbg_running`. Fixed in `mods/prism_link/prism_link.h` / `prism_link.c` by calling `pl_chmod(bin, 0755u)` (`SYS_chmod = 15`) before `pl_vfork_exec()` and checking `pl_wait4(pid, &ws, PL_WNOHANG)` after a 50 ms settle (returning `ERR_IO dbg_exited` on immediate exit, and reaping stale `dbg_pid` before `dbg_already_running`).
3. **Open `/dev/usb/usb_extcmd` fd blocking USB gadget teardown (`"Check the connected device"`):** Starting `prism_usb_debugd.elf` before `usb msc --apply` caused `sendJackStatusToInput` to stall. Fixed in `run_usb_apply()` by calling `pl_stop_debugger(st)` (closing `/dev/usb/usb_extcmd`) **before** synthetic USB disconnect, and adding `usb msc apply dbg` (`prism_link.py usb msc --apply --debugger`) to launch `prism_usb_debugd.elf` **2.5 s after** stock MSC `054C:0D29` binds.

## Artifacts & SHA-256 Identities

| Artifact | Size | SHA-256 |
| --- | ---: | --- |
| `PrismLink.mod` (identical in `mods/prism_link/`, `ilce_7c_203/`, `ilce_6400_8257/`, `ilce_7m3/`) | `30,160 B` (`code_bytes=26,528`, `2,608 B` headroom to 32 KiB) | `b8bdce248958c54a1e9912ff31ad702623039c51a67e334c283a9bf641c47580` |
| `artifacts/tests/prism-link-phase2/mlv2-a7c203/core.bin` (git-ignored) | `33,648 B` | `77ab28d86d6094019357974efe283ff987c5ac59e5a2882fff65d4d82bf9421d` |
| `artifacts/native/prism-usb-debugd/prism_usb_debugd.elf` (git-ignored) | `6,424 B` | `b370754010ab7309c102f7fabdb17fe4287ee30aed7a8912c0f473292e7e8ce1` |
| `artifacts/tests/usb_pc_remote_a7c_203/usb_pc_remote_arm` (git-ignored, `usb_stub.bin` `508 B`) | `12,208 B` | `62485f1b300aa770d2a59f20b17e30139a75fc62f1737a609d25866159ceefee` |
| `artifacts/tests/prism-link-a7c203/live_e2600007_hud_full.png` (git-ignored) | `10,764 B` (`640×480`) | `0ae8922dda416324c93182ad130f20f2a79a8b81496973b81d5126df53fca625` |
| `artifacts/tests/prism-link-a7c203/live_e2600007_hud_off.png` (git-ignored) | `10,599 B` (`640×480`) | `78a3b6033f936fd6602b46474422500a449097168b014075e61498b7a6e02612` |

## Verification Receipts

- **Offline Unicorn & unit tests (`40/40 OK`):** `mods/prism_link/test_prism_link_unicorn.py` (6/6), `tests/test_prism_link_mod.py` (11/11), `tests/test_mlv2_phase2_unicorn.py` (5/5), `tests/test_mlv2_hooks_revert_unicorn.py` (2/2), `tests/test_pack_mod_v2_targets.py` (8/8), `mods/usb_pc_remote/test_usb_pc_remote_unicorn.py` (8/8).
- **`sony-a7c` QEMU streamline (`artifacts/tests/prism-link-phase2/verify_qemu_streamline_a7c.py`, `98.2 s`):** PASS — `bus_caps=0x7f`, silent `mods` (`tab=live`), active front-buffer HUD (`osd_src=3`, `render_hits=5`, `hud_draws=46`, `PL 157 0 R74028 T193`), clean clear, zero-tmpfs `shot buf` (`640×480`, `28,816` non-zero px).
- **`sony-a7c` QEMU USB re-enumeration + `usb_debugd` (`artifacts/tests/prism-link-phase2/verify_qemu_usb_switch_a7c.py`, `133.2 s`):** PASS — `054C:0D28` → `054C:0D29` → `prism_usb_debugd.elf` feature `0x23` (`OP_PING`, `OP_INFO`, `OP_DMESG`, `OP_EXEC`) → `054C:0D2B` (`15/15`) → `054C:0D29`, constant `pid=157`.
- **Physical `ILCE-7C` FW 2.03 (volatile `/tmp_bt`, zero NAND/SD writes):**
  - Live MSC (`054C:0D29`) → PC Remote (`054C:0D2B`) `stage` auto-hop: `bus_caps=127`, `usb_mode=1`, `usb_hits=494` / `521`, `pid=162`, `STAGE_AND_HOP_OK pid=0x0d2b`.
  - Silent `ui_drain` `mods`: `467476438 OK mods` (`{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}` — zero Menu flash).
  - Active front-buffer HUD + zero-tmpfs `shot --buf`: `live_e2600007_hud_full.png` (`10,764 B`, visually confirmed **`PL 162 525 R65680 T197`**) and `live_e2600007_hud_off.png` (`10,599 B`, visually confirmed clean clear).
  - Live PC Remote → stock MSC + post-MSC `prism_usb_debugd.elf` (`usb msc --apply --debugger`): `469339107 OK usb_apply_started` → `USB_MODE_SWITCHED kind=msc pid=0x0d29 debugger=armed`; `camera_debugger.py ping` (`PONG protocol=2 nonce=0xa6400001 pid=860 transport=usb_extcmd`), `info` (`PRISM_USB_DEBUG_V2 protocol=2 pid=860 uid=0 transport=usb_extcmd feature=0x23 op=0x7a`), `dmesg` (live `ILCE-7C` kernel log).
  - Zero-Senser MSC → PC Remote round-trip via `camera_debugger.py exec` (`echo '@1 usb pcremote apply' > /tmp_bt/prism/cmd; echo '@end' >> /tmp_bt/prism/cmd`): cleanly stopped `prism_usb_debugd.elf` (`debugger=0`) and re-enumerated `054C:0D2B` with constant `pid=162` / `helper_tid=827`, strictly monotonic `uptime_ms 77060 -> 111210`, `usb_hits 521 -> 1652`, `ptp_io_hits=9`, `threads=196`.

## Honest Boundaries

- The `touchless_a2` cold-boot path is unit-tested (`test_stage_touchless_cold_boot_and_warm_core_upgrade`) and `usb_pc_remote_arm` is Unicorn-verified (`8/8 OK`), but the physical `ILCE-7C` runs booted via SD-boot (without `A7M3_RAM_WATCH_READY`), so bare SD-boot cold boot still requires one initial `MENU` press until an opt-in SD-boot auto-boot trigger is added.
- Note: `WARM_REBOOT_DETECTED` printed at the final `status` call only because `last_state.json` still held the prior pre-power-cycle `uptime_ms` from the earlier run; within the verified session `pid=162` and `helper_tid=827` stayed constant and `uptime_ms` progressed strictly monotonically (`77060 -> 111210`).
- Physical `ILCE-6400` remains QEMU-only pending separate explicit approval. `prism-mods` port awaits `AlphaPrism-dev/prism-loader#8`.
