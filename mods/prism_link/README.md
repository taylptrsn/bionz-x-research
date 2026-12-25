# Prism Link (`PrismLink.mod`)

| | |
| :--- | :--- |
| **Author** | [taylptrsn](https://github.com/taylptrsn) |
| **Status** | **Verified on camera** (`ILCE-7C` FW 2.03 `a7c_203` via [E2600003](../../docs/evidence/2600003-prism-link-physical-a7c-203.md)–[E2600008](../../docs/evidence/2600008-prism-link-audit-hardening-and-physical-a7c-verification.md), [E2600010](../../docs/evidence/2600010-ilce-7c-203-seven-mod-effect-verification.md)–[E2600013](../../docs/evidence/2600013-prism-link-phase1-phase2-freeze-hardening-a7c-203.md); Phase 2 `30,600 B` `9393201c...` verified on live `ILCE-7C` FW 2.03 `054C:0D2B`)<br>**Emulator only** (`ILCE-6400` FW 2.00 `8.2.5.7` via Unicorn dual-base + `sony-a6400` QEMU in [E2600002](../../docs/evidence/2600002-prism-link-dev-backplane.md) and [E2600004](../../docs/evidence/2600004-prism-link-phase2-busv2-and-targets.md); never run on physical `ILCE-6400`)<br>**Not run on a camera yet** (tools-only / offline-checked `TGT1` targets: `ILCE-6400` `8.2.6.0`, `ILCE-7M3` `4.04`, `ILCE-6400A`, `ILCE-7RM4A` `1.13`, `ZV-E10` `2.03`; `ZV-E10` `2.02` omitted pending local unpack) |
| **Tested on** | `ILCE-7C` FW 2.03 (2026-12-21..2026-12-25); `ILCE-6400` `8.2.5.7` in QEMU & Unicorn only |
| **Known issues** | `usb` (`Bkup_Read`/`Bkup_Write` GOT override) and `debugger` (`prism_usb_debugd.elf`) are live-verified on `ILCE-7C` FW 2.03 only (fail-closed `ERR_UNSUPPORTED` on unverified bodies); `liveview`/`composite`/`shoot`/`pull-latest`/`snapshot-bundle` require PC Remote PTP (`--ptp` or `--qemu-socket`); bare `debugger on` over Senser (`054C:0336`) is refused by default (`E2600008`). |
| **Not tested yet** | Physical `ILCE-6400` (`8.2.5.7` / `8.2.6.0`), `ILCE-7M3` `4.04`, `ILCE-6400A`, `ILCE-7RM4A` `1.13`, `ZV-E10` `2.03` |
| **How to revert** | Run `python -m tools.research.prism_link teardown` (or toggle `OFF` in `MENU -> Mods`, or power-off / battery pull — volatile `/tmp_bt` clears on cold boot) |
| **What to send back** | `prism_link doctor --json` / `prism_check --backend usb --suite all` receipt and `/tmp_bt/prism/status.json`, via a [physical test report](../../.github/ISSUE_TEMPLATE/physical-test-report.yml) |

Single ON/OFF developer & agent backplane for Mod Loader v2 (`SMOD v2`, `flags=0x140` `TGT1 | BUS1`, `AUTO_ON=0`, `PL_ABI_VER=2`, `PL_ENABLE_ML_CTRL=1`). Provides bidirectional PC Remote PTP (`0x9203`/`0x9205`/`0x9207`/`0x9209`), `@end`-framed `/tmp_bt/prism/cmd` IPC, silent `ViewManager::dispatchEvent` UI-thread mod control (`MLV2_BUS_CAP_UI_DISPATCH`), active front-buffer OSD capture & HUD, virtual keypad/wheel/PTP property control, guarded physical-memory reads, and live USB mode switching.

## Packaged Binary & Targets

- **Artifact:** `PrismLink.mod` (`31,456 B`, `code_bytes=27,824` mod 8 == 0, `1,312 B` headroom to 32 KiB, SHA-256 `96c87fb10e43871644d5a73f5e1a66951b5c09e54094f39486aad4aeca8bf77e`; includes Slice 3 in-RAM 64-entry flight-recorder ring via `flight [--clear]`, `PL_CH_FLIGHT=12`, and `flight_count` in `status.json` — offline/Unicorn-verified, pending SD deploy; prior Phase 2 `30,600 B` `9393201c...` live-verified on `ILCE-7C` FW 2.03 via `E2600013` with `PL_UI_PING` heartbeat + `hb.bin`, `MLV2_KEY_POWER_OFF` `suspending` flag, `boot_id` + `mem_avail_kb` + `last_cmd`, `SIGBUS`+`SIGSEGV` guard in `phys-peek`, tightened `/proc` allowlist including finite `/proc/klog` & `/proc/tmonitor`, table-driven `exec_line`, raw `PLSH` `RGBA4444` shots, and `ILCE-7C` FW 2.03 boot Playback-escape)
- **Identical copies:**
  - `mods/prism_link/PrismLink.mod`
  - `mods/ilce_7c_203/PrismLink.mod`
  - `mods/ilce_6400_8257/PrismLink.mod`
  - `mods/ilce_7m3/PrismLink.mod`
- **SMOD name note:** Although Prism Link is promoted as a full mod, the packaged `SMOD v2` header name remains `"Prism Link (Dev)"` so the self-unload guard (`prism_link.c`), host CLI, and `tests/test_prism_link_mod.py` remain compatible.
- **7 `TGT1` entries (`libInfraRemote.so`):**
  - `0`: `ILCE-7C` FW 2.03 (`0x64588400`, `0x000CA5C4`) — `MrpwDeviceManager` (`Verified on camera`)
  - `1`: `ILCE-6400` FW 2.00 `8.2.6.0` (`0x644F1000`, `0x000D0798`, `aux=0xFA005A12`) — `CtrlCode2InputKey` (`Not run on a camera yet`)
  - `2`: `ILCE-6400` FW 2.00 `8.2.5.7` (`0x644D3380`, `0x000CEE64`) — `CtrlCode2InputKey` (`Emulator only`)
  - `3`: `ILCE-7M3` FW 4.04 (`0x64696C80`, `0x000BCC34`, `aux=0xFA0072F6`) — tools-only (`Not run on a camera yet`)
  - `4`: `ILCE-6400A` (`0x644F5B80`, `0x000D079C`) — tools-only (`Not run on a camera yet`)
  - `5`: `ILCE-7RM4A` FW 1.13 (`0x645B1A00`, `0x000C8B1C`) — tools-only (`Not run on a camera yet`)
  - `6`: `ZV-E10` FW 2.03 (`0x64560700`, `0x000D7A20`, `aux=0xFA006288`) — `MrpwDeviceManager` (`Not run on a camera yet`)

## Features & Host CLI (`tools.research.prism_link`)

See [docs/PRISM_LINK_QUICKREF.md](../../docs/PRISM_LINK_QUICKREF.md) for the full one-page flag, recipe, exit-code, and error-hint reference.

| Group | Capabilities & Subcommands |
| :--- | :--- |
| **Health & lifecycle** | `doctor`, `status [--brief]`, `preflight`, `stage` (volatile `/tmp_bt` + touchless `a2` cold-boot / auto-hop to PC Remote), `rebootstrap`, `wait-reboot`, `prepare-off`, `teardown`, `selftest --mode unicorn\|qemu\|live`, `recover` |
| **Mod dev & reload** | `push [--watch \| --wifi \| --if-changed \| --unload-first \| --no-reload]`, `reload [mod\|all]`, `unload-all` (self-protected), `mods`, `enable`, `disable`, `set`, `uxc-push` (`PLU0` `.uxc`/`.uxd` upload into `/tmp_bt/mods/uxc/`) |
| **Inspect & capture** | `maps`, `peek [--fmt\|--symbolicate]`, `diff`, `watch`, `read`, `truncate`, `logs [--loader\|--mod\|--dmesg]`, `klog [--tail\|--prev-boot\|--out]`, `tmonitor [--tail\|--out]`, `flight [--clear]`, `crash-bundle --out <dir>`, `trace [--interval\|--duration\|--count\|--events\|--proc-every\|--out]`, `phys-peek`, `phys-diff`, `phys-watch`, `reg-dump`, `phys-ring`, `shot [--buf\|--ram\|--half\|--ppm]` (raw `PLSH` `RGBA4444` over `0x9209` chan 8 or `/tmp_bt/prism/shot.bin`; host converts to PNG/PPM), `liveview`, `record`, `composite`, `shoot`, `pull-latest`, `snapshot-bundle`, `dump` |
| **Control & debug** | `cmd`, `batch`, `shell [--jsonl]`, `sweep`, `key` (`0xD2F1..0xD2FD`), `key-seq`, `menu-goto`, `ntsc-pal-swap`, `wheel`, `props`, `prop-set`, `wait-dial-cycle`, `events` (`uxc`), `hud` (active front-buffer overlay), `keypad`, `breadcrumbs`, `widget`, `emit`, `tap`, `ui-ping`, `watchd start\|status\|stop\|report [--sd] [--sysrq]`, `usb [--apply\|--debugger]` (RAM-only `Bkup_Read`/`Bkup_Write` GOT override), `debugger`, `dbg-ping`, `usb-state` |
| **Wi-Fi LCC** | `lcc-bank`, `lcc-bypass`, `lcc-stat` |

## Safety Boundaries

- **Guarded `/dev/mem` only (`E0647`):** `phys-peek` enforces `tools/devmem_policy.py` (`<= 256 B`, single 4 KiB 32-bit PA page, `O_RDONLY | O_SYNC` `mmap()` inside an isolated `fork()` child with `SIGBUS` guard). `GO`-classified pages require `--go-ahead`, and `--ptp` refuses silent MSC transitions unless `--allow-usb-switch` is passed.
- **No `/dev/usb/usb_extcmd` contention (`E2600008`):** Bare `debugger on` over an active Senser (`054C:0336`) session is refused by default (exit `2`) to prevent USB disconnects. Launch `prism_usb_debugd.elf` from PC Remote via `prism_link --ptp usb msc --apply --debugger`.
- **Safe process-memory & file reads:** `peek` is restricted to anonymous, `[heap]`, `[stack]`, `/lib/`, `/usr/`, and `/tmp_bt/` mappings and uses a kernel `pipe()` copy (`-EFAULT` returns `ERR_RANGE` without crashing `im.elf`). `read` is allowlisted strictly to `/proc/*` and `/tmp_bt/*` (`<= 64 KiB`, `O_NONBLOCK`, never `/sys` or `/dev/`). `truncate` is allowlisted to flat `/tmp_bt/mods/*.log` and `/tmp_bt/prism/*.log` files only.
- **No internal flash writes & denylist:** `dump` and `breadcrumbs` resolve SD mount paths from `/proc/mounts` and refuse `nflash` / `/dev/` paths. `SubmenuTest.mod` is denylisted across all push/stage/reload paths (`E0846`), and `PrismLink.mod` refuses self-unload (`self_protected`).
- **Hermetic routine tests:** CI and routine checks use `prism_check --backend sim --suite all` (zero live USB access).

## Revert & Cleanup

1. **Recommended:** Run `sudo ./venv/bin/python -m tools.research.prism_link teardown` (sends `prepare-off`, stops helper/debugd/OSD/hooks, unlinks `/tmp_bt/prism/*`, and verifies monotonic `uptime_ms` and clean post-status).
2. **On-camera menu:** Toggle `Prism Link (Dev)` to `OFF` in `MENU -> Mods` (`pl_off()` restores hooks in reverse order and cleans up `/tmp_bt/prism/status.json`).
3. **Cold boot:** Powering off the camera (or pulling the battery) clears all volatile `/tmp_bt` files; Prism Link makes zero NAND `/setting` writes.

## Build & Offline Verification

```bash
# Rebuild on macOS with Homebrew llvm@22 + lld@22 (requires local libInfraRemote.so inputs):
bash mods/prism_link/build_macos.sh

# Offline verification (hermetic, zero USB):
python -m unittest tests/test_prism_link_mod.py -q
python -m unittest mods/prism_link/test_prism_link_unicorn.py -q
python -m tools.research.prism_check --backend sim --suite all --summary
```
