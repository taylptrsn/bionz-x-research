# Flasher Robustness and Speed Plan (Mod Loader v2 install, mod push, hot reload)

- **Date:** 2026-12-07
- **Status:** Phases 1, 2, and offline Phase 4 implemented and unit-tested on `feat/flasher-robustness`; Phase 3 (live read-only BusyBox inventory), Phase 4 live `GET_FILE2` check, and Phase 5 remain gated on physical camera sessions.
- **Branch:** all work under this plan lives on the feature branch `feat/flasher-robustness`
  (see section 2a), never on `main` or another general work branch.
- **Scope:** the host-side tools that install Mod Loader v2 (`mlv2`) and push or hot-reload SMOD v2
  mods on every studied `CXD90045` body, plus the on-camera launcher scripts they drive.
- **Companion telemetry & USB stability spec:** [usb-debugger-telemetry-and-flasher-enhancements.md](usb-debugger-telemetry-and-flasher-enhancements.md) (adds `snapshot`/`watch`/`preflight`, the `E0811` `MemFree+Buffers+Cached` fix, and USB mode-flipping guidance).
- **Out of scope:** firmware installation, persistent `/setting` or `/etc/ld.so.preload` changes
  beyond the existing approved installers, `/dev/mem` writes, and any upstream write-path tool.

## 1. Why this plan exists

Physical iteration is slow and power-cycle heavy, worst on the `ILCE-7C` FW 2.03:

- [E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md): the RAM-only install on the
  `ILCE-7C` 2.03 pushes the whole `645,120 B` `MLV2.TAR` as 20 Senser `SET_FILE2` packets of 32 KiB
  (single packets of 93 KiB or more are rejected with `0x1000001c`), then waits 5 s blind before
  `auth.stop()`. Total 43.8 s, and leaving Senser suspends the USB gadget until a replug or power
  cycle ([E0084](../evidence/0084-live-hardware-touch-subsystem-and-input-event-architecture.md)).
- On bodies with the native USB debugger, [`Debugger.push()`](../../tools/camera_debugger.py)
  hex-escapes every byte into 768-byte `echo -ne` shell commands and then reads the whole file back.
  [`camera_service.py`](../../src/a6400/mod_manager/camera_service.py) pushes the ~678 KiB
  `mlv2_guard` on every sync, even when the v2 hooks are already installed (about 904 exec round
  trips plus about 171 read round trips for that file alone; not timed).

## 2. Current flasher components

| Component | Role | Bodies |
| --- | --- | --- |
| [camera_debugger.py](../../tools/camera_debugger.py) | Native debugger client (`feature 0x23`, USB MSC/PTP or TCP), `push`, `read_all`, `memory` | Bodies with a qualified debugger |
| [camera_service.py](../../src/a6400/mod_manager/camera_service.py) | Mod Manager install/sync: guard check, `core.bin`, mod push, hot reload, hook read-back | Bodies in `TARGET_MLV2_LAYOUTS` |
| [install_mlv2.py](../../tools/research/install_mlv2.py) | Research installer | Hard-coded to `ILCE-6400` (PID 149, fixed hook addresses, no address bias) |
| [reload_mod.py](../../tools/research/reload_mod.py) | Single-mod hot reload through `/tmp_bt/mlv2/reload` | Any body with a reload-capable core (dynamic `im.elf` PID since `0e27f374`) |
| [ram_launch_ilce7m3_usb.sh](../../tools/native_camera/mlv2/ram_launch_ilce7m3_usb.sh) | On-camera one-shot RAM launcher fed by `SET_FILE2` chunks | `ILCE-7M3` 4.04, `ILCE-7C` 2.03 (E0846) |
| [run_a7m3_ram_test.py](../../tools/research/run_a7m3_ram_test.py) | Host runner for the `ILCE-7M3` SD-card `libJit.so` launch | `ILCE-7M3` 4.04 |
| [usb_debugger_compat.py](../../src/a6400/targets/usb_debugger_compat.py) | Per-body debugger qualification and `bootstrap_mode` | All registered bodies |

### Body coverage today

| Target | `bootstrap_mode` | Debugger qualification | In `TARGET_MLV2_LAYOUTS` |
| --- | --- | --- | --- |
| `ilce_6400` (2.00) | `senser_ff01` | verified | yes |
| `ilce_7c` (2.00) | `senser_ff01` | verified | yes |
| `ilce_7c_203` (2.03) | `sd_boot_only` | reference (ABI matches `zv_e10` offline, not live-tested) | yes |
| `ilce_7m3` (4.04) | `jiritsu_ram_only` | reference | yes |
| `ilce_6400a` (1.01) | `jiritsu_ram_only` | reference | yes |
| `ilce_6100` (1.00) | `sd_boot_only` | reference | yes |
| `zv_e10` (2.00-2.03) | `senser_ff01` | verified | **no** |
| `ilce_7rm3a`, `ilce_7rm4a` | not registered | not registered | **no** (mlv2 targets exist) |

## 2a. Branch and integration policy

All flasher work is isolated on one feature branch, separate from general research work.

- **Branch:** `feat/flasher-robustness`, created from the current `origin/main`.
- **Working copy:** a separate `git worktree` (for example
  `git worktree add ../bionz-x-research-flasher -b feat/flasher-robustness origin/main`), so the general
  work branch and its uncommitted changes are never touched, stashed or switched.
- **What goes on the branch:** this plan, every code change in Phases 1-5 of section 5, their tests,
  fixtures, launcher scripts, packaging changes, and any evidence records and `docs/map/sources`
  updates produced by flasher work.
- **What never goes on the branch:** unrelated research, mods, emulator or map work. If such a fix is
  needed to make CI pass, land it on `main` separately and merge `main` into the branch.
- **What never goes on `main` directly:** flasher changes. They reach `main` only through a reviewed
  pull request from `feat/flasher-robustness` (one PR, or one stacked PR per phase).
- **Commits:** one or more commits per phase, each with passing focused tests; run the full suite and
  `ci_check --summary` before opening or updating a PR.
- **Keeping current:** merge `origin/main` into the branch regularly. Expect conflicts in shared files
  (`camera_service.py`, `camera_debugger.py`, `opengate_a6400.py`, `usb_debugger_compat.py`,
  `docs/map/sources/*.toml`); resolve them on the branch, never by editing `main`.
- **Evidence IDs:** check the next free `E` number at merge time, since general work allocates IDs
  in parallel; renumber on the branch if needed.
- **Physical runs:** every camera receipt records the branch name and commit hash it ran.
- **Already on `main`:** `0e27f374` (dynamic `im.elf` PID in `reload_mod.py`, `ilce_7c_203` debugger
  ABI match) and `f1cf66d3` (`ilce7c-fast-dev` skill) predate this policy and stay on `main`; the
  branch builds on them.

## 3. Review of the first proposals

| # | Proposal | Verdict | Required change |
| --- | --- | --- | --- |
| 1 | Skip pushing `mlv2_guard` and unchanged files when v2 is already installed | Good, with a fix | `guard check` also checks the shim. Before skipping it, read and hash the shim region as well as the hook branches. |
| 2a | Verify uploads with an on-camera hash instead of a full read-back | Good, with a fallback | Use `busybox sha256sum`, then `sha256sum`, then full read-back (see section 4). |
| 2b | Retry failed upload chunks | Wrong as first written | Chunks are appended with `>>`, so retrying after a lost reply can duplicate data. Restart the whole file into `.part`, hash it, then `mv`. |
| 2c | `base64`/`uudecode` encoding or selective escaping | Drop | No applet is confirmed on any body. `core.bin`, `guard` and `.mod` files are mostly non-printable, so selective escaping saves little. |
| 3 | Make `install_mlv2.py` multi-body | Good but redundant | `camera_service.py` already resolves PID and biases. Reuse that code or retire the research installer. |
| 4 | Narrow the persistent-state check in the launcher | Rejected as proposed | It weakens a safety guard (forbidden by `AGENTS.md`), and E0846 does not show the check locking. Only an explicit, evidence-backed allowlist of Sony-owned `/setting` files, as an opt-in. |
| 5 | Shrink `mlv2_guard` (no glibc, or gzip on the wire) | Plausible, medium effort | The guard freezes threads and uses ptrace; needs full Unicorn and host re-tests. `gunzip` availability is unconfirmed. |
| 6 | Binary `OP_WRITE` in the debugger daemon | Highest payoff, highest risk | Daemon binaries are SHA-pinned release assets; every body must be re-qualified and installing the debugger writes `/etc/ld.so.preload`. |

None of #1-#3 speed up the `ILCE-7C` 2.03 install, which uses Senser `SET_FILE2`, not the debugger.
Timings in the first proposals were estimates, not measurements.

## 4. Prior work in this repository that the flasher does not use

| # | Source | What it provides | Verified on |
| --- | --- | --- | --- |
| P1 | OpenGate kit [`opengate_a6400.py`](../../tools/kits/opengate_a6400.py), [E0757](../evidence/0757-opengate-a1-captured-libmpr-hooks-and-fast-loop-kit.md) | `remote_sha256` (`busybox sha256sum`, `sha256sum`, bounded read-back), `probe_transport` (`OP_INFO`), a reconnecting debugger that retries read-only requests only, per-step `timings_ms`, failure context (kernel log tail, loader log, `reload.result`), `watch` with restart detection by uptime regression, `require_fresh_ready`, a simulated camera for offline tests (35 unit tests), and `cycle --build` (WSL build, Unicorn gate, apply or reload, verify) | `ILCE-6400` 2.00 |
| P2 | Wi-Fi TCP debugger [`camera_wifi_debugger.py`](../../tools/camera_wifi_debugger.py), `TcpExchange`, [E0813](../evidence/0813-a6400-camera-lab-opengate-hd-m10-and-tkhd-writers.md) | No USB mode switch; a 4,660 B push took 229 ms | `ILCE-6400` 2.00 |
| P3 | Jiritsu worker exchange, [E0811](../evidence/0811-ilce-7m3-jiritsu-ram-route-and-read-only-partition-capture-on-the-camera.md), [E0643](../evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md), [`a6700_jiritsu_dump.py`](../../tools/research/a6700_jiritsu_dump.py) `Channel` | Host reads camera RAM files back with `GET_FILE2` and acknowledges with `FILE_DELETE2` (`../../tmp_bt/<name>`), per-chunk on-camera hash, spot re-reads, single-slot chunks of at most 512 KiB, `read_retry` | `ILCE-7M3` 4.04 (`../..` names); `ILCE-6400A` (chunk planner) |
| P4 | Memory floor, `a6400a-acquisition` hazard H01, [E0643](../evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md) | Keep MemFree above 8,192 KiB. `libJiritsu` runs `dlopen` on the `im.elf` thread; filling tmpfs can cause OOM and a watchdog reset | `ILCE-6400A` |
| P5 | E0846 session practice | Native WinUSB instead of `usbipd`; a child process with a fresh libusb context after re-enumeration; 5 s quiet wait after `usb_ready` before `auth.stop()` | `ILCE-7C` 2.03 |
| P6 | `tcp_debugd` lessons, [E0757](../evidence/0757-opengate-a1-captured-libmpr-hooks-and-fast-loop-kit.md) | Listen/client sockets need `FD_CLOEXEC`; one client at a time; Wi-Fi bring-up dropped MemFree from 9,348 kB to about 2,736 kB; power-save suspend hazard ([E2760](../evidence/2760-wifisync-power-save-suspend-dead-wifi-chip-and-pre-suspend-teardown.md)) | `ILCE-6400` 2.00 |
| P7 | Shell inventory, [E2763](../evidence/2763-busybox-shell-and-wifi-tools-per-body-and-wl-reg-on.md) | `ILCE-6400` BusyBox 1.13.4 (90 applets), `ILCE-6400A` BusyBox 1.34.1 (200 applets); no `tee`, `head`, `awk`, `stat`; `printf` only as an `ILCE-6400A` ash built-in; unlinked applets run as `busybox NAME` | `ILCE-6400`, `ILCE-6400A` |

Gaps found while surveying:

- The host installer that performed the E0846 `ILCE-7C` 2.03 install (32 KiB `SET_FILE2` chunks,
  child process, quiet wait) is **not committed**; only the on-camera launcher is.
- Mod Manager has no `jiritsu_ram_only` install path.
- `zv_e10`, `ilce_7rm3a` and `ilce_7rm4a` are missing from `TARGET_MLV2_LAYOUTS`.

External repositories in [RELATED_REPOSITORIES.md](../RELATED_REPOSITORIES.md) are leads only
(README summaries; nothing cloned or run). Possibly worth a read-only review for transfer
techniques: `masterflai/pmca-re-reloaded` and `YuuLuo/a7c2-service-preload`. ZVE10-Plugin `camtool`
staging and the Pilot/FireHydrant flashing tools stay excluded from camera authorization.

## 5. Plan

Every phase below is implemented and committed on `feat/flasher-robustness` (section 2a).

### Phase 1 - Shared transport module (offline, all debugger bodies)

1. Extract P1's transport pieces into a shared module (for example `tools/camera_transport.py`):
   reconnecting debugger (retry read-only requests only), `probe_transport`, `remote_sha256` with the
   `busybox sha256sum` / `sha256sum` / read-back chain, `timed` steps, failure-context capture,
   uptime-regression restart detection, and the simulated camera.
2. Make `opengate_a6400.py` import from it with no behavior change (its 35 tests must still pass).
3. Add `push_atomic(path, data)`: write to `.<name>.part`; on any error delete `.part` and restart
   the whole file (never re-send a single appended chunk); verify by hash with fallback; `mv -f` into
   place; delete `.part` on failure.
4. Unit tests with the simulated camera: missing `sha256sum`, lost reply mid-push, hash mismatch,
   restart during push.

### Phase 2 - Faster, safer debugger sync (offline, `camera_service.py`)

1. Before pushing anything, read hooks and **hash the shim region** in `im.elf`; skip `mlv2_guard`
   only when hooks, shim and on-camera `core.bin` hash all match the build.
2. Skip any `.mod` whose on-camera hash already matches; hot-reload changed v2 mods when the core is
   reload-capable (existing path).
3. Use `push_atomic` for every upload; record per-step timings in the receipt.
4. Retire or thin-wrap [install_mlv2.py](../../tools/research/install_mlv2.py) over the
   `camera_service.py` code path so it works on every body in `TARGET_MLV2_LAYOUTS`.
5. Add `zv_e10`, `ilce_7rm3a` and `ilce_7rm4a` layouts only where an evidence-backed reference
   layout exists; otherwise fail closed with a clear message.

### Phase 3 - Read-only shell inventory per body (camera, standing read-only authorization)

1. On each available body run `busybox --list`, `ls -l /bin /usr/bin`, and read `/proc/meminfo`.
2. Record per-body applet availability (`sha256sum`, `dd`, `gunzip`, `tail`) in an evidence record
   and the map; Phase 1 fallbacks stay in place for bodies not yet inventoried.

### Phase 4 - `ILCE-7C` 2.03 and `ILCE-7M3` Senser/Jiritsu path (offline build; camera runs need go-ahead)

1. Commit the host installer for the USB-chunk RAM launch: chunk size from a per-body table
   (`ilce_7c_203` below 93 KiB, default 32 KiB; others only after measurement), child process with a
   fresh libusb context after re-enumeration, native WinUSB, and the 5 s quiet wait before
   `auth.stop()`.
2. Replace the blind wait with polling `/tmp_bt/mlv2/receipt` through `GET_FILE2` until
   `A7M3_RAM_USB_DONE` or a failure marker. First confirm, read-only, that `GET_FILE2` with
   `../../tmp_bt/` works on the `ILCE-7C` 2.03 (proven only on the `ILCE-7M3` 4.04).
3. Add a "slim archive" option to the packager: `guard`, `mlv2.req`, `core.bin` plus only the mods
   under test; large mods (for example `FilmSimulations.mod`) go to SD `/mods/`.
4. Launcher changes, without weakening any guard:
   - refuse to stage when MemFree is below 8,192 KiB (P4);
   - delete each `pNNN` chunk as it is appended to `card.tar` to cut peak tmpfs use;
   - keep the persistent-state check as is; any allowlist of Sony-owned `/setting` files needs
     separate evidence and an explicit opt-in.
5. Wire a `jiritsu_ram_only` install path into Mod Manager behind the existing per-body gates.
6. Unicorn/QEMU and host tests for the launcher changes before any physical run.

### Phase 5 - Optional, after measurement and go-ahead

1. Wi-Fi TCP transport (P2) for bodies that already run an agent, carrying the P6 fixes and
   hazards (FD_CLOEXEC, single client, MemFree, suspend teardown).
2. Smaller `mlv2_guard` (no glibc or compressed transfer), with full guard re-verification.
3. Binary `OP_WRITE` in the debugger daemon with `OP_INFO` capability negotiation, re-qualified per
   body.
4. Live check of the native debugger on the `ILCE-7C` 2.03 (offline ABI match recorded in
   `0e27f374`); only then consider changing its `bootstrap_mode`.

## 6. Safety boundaries that apply to every phase

- Camera writes stay under `/tmp_bt` (RAM) unless an approved installer path says otherwise; no
  `/dev/mem` writes; `B:/dev/nflasha23` is never written ([AGENTS.md](../../AGENTS.md)).
- No guard is weakened to make a run succeed; new behavior is opt-in and fails closed.
- Never stage `SubmenuTest.mod` on a camera (E0846).
- Physical runs beyond read-only observation need explicit go-ahead per session; every run keeps a
  complete receipt and ends with `/proc/uptime` monotonic and `/tmp_bt` cleaned of owned helpers.

## 7. Verification ladder

1. Unit tests with the simulated camera (Phase 1-2), `py_compile`, `knowledge_map check`,
   `ci_check --summary`.
2. Unicorn guard/core harnesses and QEMU (`RECIPE=ilce_7c`, `sony-a7m3`) for launcher changes.
3. Read-only camera inventory (Phase 3).
4. Physical install and push with go-ahead, one body at a time, measuring wall time per step against
   the E0846 baseline (43.8 s on the `ILCE-7C` 2.03).

## 8. Open questions

- Does `GET_FILE2` with `../..` names work on the `ILCE-7C` 2.03?
- Which applets (`sha256sum`, `dd`, `gunzip`) are linked or available on the `ILCE-7C`, `ILCE-7M3`,
  `ZV-E10` and `ILCE-6100`?
- What is the real per-step time split of a debugger sync and of a Senser install (no measurements
  exist yet)?
- Can a Senser session stay open across several mod pushes and reloads without `auth.stop()`?
  (Inference only; not observed.)
