# Prioritized Roadmap & Todo List

Compiled: 2026-12-12  
Scope tags: `[bionz-x-research]` (this repository) | `[../emulators]` (sibling `AlphaPrism-dev/emulators` checkout per the 2026-12-09 split)

> **Claim-discipline note:** Mass-research verdicts and open gaps below follow [docs/map/coverage.toml](map/coverage.toml) and [docs/map/CLAIM_DISCIPLINE.md](map/CLAIM_DISCIPLINE.md). Shard mapping percentage is not delivery; an outcome is only complete when its `coverage.toml` verdict reaches `delivered` and `python -m tools.research.claim_coverage --check` passes.

---

## 1. Cross-Platform Support & Development Capabilities

Grounded in [docs/POSTMORTEM_2026-12-10_MLV2_FILMSIMS_MTF.md](POSTMORTEM_2026-12-10_MLV2_FILMSIMS_MTF.md) and [docs/HOST_SWITCHING.md](HOST_SWITCHING.md).

> **Phase 1 status (2026-12-12, branch `feat/tier1-cross-platform-and-qemu`): implemented.**
> 1.1 Mod Manager sub-build/core detection + Support Bundle, 1.2 TGT1 universal builds
> (incl. DcvSoft), 1.3 `test_mod_integrity_ci.py` + `release-mlv2.yml`, 1.4
> `python -m tools.build_mod` with per-mod `targets.json`, 1.5 `flash_ram_fast.py`
> core-capability gate + `--watch` loop, and 1.6 (6-target universal
> `FilmSimulations.mod`, rebuilt ModsUI for all four targets, centralized
> focus_bracket layouts) are done. Scoped notes:
> - **TGT1 aux appendix:** ILCE-6100 1.00 and ILCE-6400 8.2.6.0 share the ORIL
>   (+0xB8/+0xBC) words, so the universal FilmSimulations entry for ILCE-6100 is
>   disambiguated by a new optional aux word (ORIL header +0x48, E9106) appended to
>   TGT1 trailers; pre-aux loaders ignore it (first ORIL match wins). Aux-capable
>   cores carry the `tgt_aux_nomatch` marker checked by `flash_ram_fast.py`.
> - **Core upgrade in flash_ram_fast:** `--upgrade-core` uploads the verified
>   replacement `core.bin` through the watcher chunk protocol (current `ram_launch`
>   watchers accept a `core.bin` payload and replace it atomically in `/tmp_bt/mlv2`;
>   older stage watchers answer `PUSH_ERR not_mod`, which surfaces with the base-flash
>   reinstall command). Readback SHA-256 is verified before the mod push proceeds.
> - **MenuTouchFull ILCE-6100 (P1-3):** hook VAs are verified against the captured
>   dump by `tests/test_rea_ilce6100_ui.py` (runs where `artifacts/a6100-dump/` is
>   present); the TGT1 universal build does not serve ILCE-6100 (per-target menu
>   constants differ), the single-target build at `mods/ilce_6100/` does.


### Tier 1 — Highest Immediate Impact (Stops Recurring User & Release Bugs)

- [x] **1.1 Mod Manager live-camera sub-build & `mlv2` version check + 1-click Support Bundle** `[bionz-x-research]`
  - *Problem eliminated:* Users staging new `.mod`s onto an older `mlv2-layout-build-5` loader (`core_init 00000004`), ambiguity between `ILCE-6400 FW 2.00` sub-builds (`8.2.5.7` vs `8.2.6.0`), and manual log collection back-and-forth.
  - [x] On connect in [src/a6400/mod_manager/camera_service.py](../src/a6400/mod_manager/camera_service.py) and UI, read `/version.txt`, `oril_id`, and `/tmp_bt/mlv2/core.bin`.
  - [x] Display an explicit sub-build & loader status badge (e.g., `ILCE-6400 FW 2.00 · 8.2.5.7` and `build-5 -> Update to build-6` prompt).
  - [x] Auto-upgrade `core.bin` before staging `TGT1` mods when the installed core lacks `TGT1` capability.
  - [x] Add a **1-click Export Diagnostics / Support Bundle** action pulling `/tmp_bt/mods/mod_loader.log`, `/tmp_bt/mods/film_sim_live.log`, `/tmp_bt/mods/film_post.log`, `/version.txt`, and SHA-256 digests of `core.bin` + staged `*.mod` files.

- [x] **1.2 Convert `MenuTouchFull.mod` (and page-poke mods) to `TGT1` Universal Builds** `[bionz-x-research]`
  - *Problem eliminated:* 77 of 79 committed `.mod`s are still non-`TGT1`; single-target `RLC1` `MenuTouchFull.mod` caused the `8.2.5.7` `tgl_err 00000002` failure and forced per-target `bundled_mods/` + `catalog.py` + release workarounds.
  - [x] Add `--target universal` (`TGT1`) to `mods/menu_touch_full/` packing `a6400` (`8.2.6.0`), `a6400_8257`, `a6400a`, `a7c_203`, `a7m3`, `a7rm4a` (and `a6100` once its hooks are firmware-verified) into a single file.
  - [x] Apply the same `TGT1` universal build pattern to page-poke utility mods: `BitrateBoost`, `SLog3Ext`, `MovieNR`, `Cine422`, `DcvSoft`, `RearLcd60fps`, and `ModsTabLook`.

- [x] **1.3 Automated `mlv2` & Mod Integrity CI Gate (`test_mod_integrity_ci.py` + `release-mlv2.yml`)** `[bionz-x-research]`
  - *Problem eliminated:* Manual `mlv2` releases drifting behind `main`, stale `.mod` binaries after C source fixes (e.g., `ModsUI.mod`), and frozen `mod_manager.spec` bundling mismatched `.mod` targets.
  - [x] Add fast offline CI gate `tests/test_mod_integrity_ci.py` (`< 2 s`) that parses every committed `.mod` via [src/a6400/mod_manager/smod.py](../src/a6400/mod_manager/smod.py), cross-checks every [src/a6400/mod_manager/catalog.py](../src/a6400/mod_manager/catalog.py) and [tools/mod_manager.spec](../tools/mod_manager.spec) entry against expected target hooks/ORILs, validates `source_sha256` freshness, and enforces LF line endings + `mkdir -p` across all tracked `.sh` scripts.
  - [x] Add `.github/workflows/release-mlv2.yml` to compile `mlv2` for all targets on Ubuntu ARM GCC, run `test_mlv2_unicorn.py`, and automatically publish `build.json` + `SHA256SUMS.txt`.

### Tier 2 — Cross-Host Developer Velocity (Windows/WSL <-> macOS <-> Linux)

- [x] **1.4 Unified Cross-Host Mod Builder (`python -m tools.build_mod`)** `[bionz-x-research]`
  - *Problem eliminated:* 28 mod/tool directories currently maintain asymmetric build scripts (25 WSL-only, 2 macOS-only including `movie_smnu`, plus historically diverged `FilmPost`), leading to macOS `clang` vs WSL `gcc -Werror` drift, CRLF breakage, and divergent target tables.
  - [x] Build a single Python driver that auto-selects the host toolchain (Linux/WSL `arm-linux-gnueabi-gcc`, macOS Homebrew `llvm`/`lld`, or Windows invoking WSL transparently).
  - [x] Read a single declarative `targets.json` per mod and enforce identical `-Wall -Wextra -Werror` compiler flags on every host.
  - [x] Automatically run each mod's Unicorn test harness after compilation.

- [x] **1.5 Cross-Host Fast-Dev Loop (`flash_ram_fast.py` on macOS/Linux + `--watch`)** `[bionz-x-research]`
  - *Problem eliminated:* Fast 2.8 s hot-push (`flash_ram_fast.py` + Wi-Fi push) is Windows-heavy and encouraged Wi-Fi-only testing that missed USB-connected `ViewManager` regressions.
  - [x] Verify and harden macOS + Linux USB MSC/PTP transport in [tools/native_camera/mlv2/flash_ram_fast.py](../tools/native_camera/mlv2/flash_ram_fast.py).
  - [x] Auto-check and offer/run `core.bin` upgrade before pushing `TGT1` mods.
  - [x] Add `--watch` mode (`rebuild -> Unicorn verify -> push -> pull logs`) working identically on Windows, macOS, and Linux.

- [x] **1.6 Expand Universal `FilmSimulations.mod` + Clean Up Remaining Audit Debt** `[bionz-x-research]`
  - [x] Pack already-verified `a6100` and `a7rm4a_113` profiles (`bionz-target/profiles/`, `stock_a7rm4a_113.rs`, `liro_cc/targets/a7rm4a_113.h`) into universal `FilmSimulations.mod` (6 bodies in 1 file).
  - [x] Rebuild stale `ModsUI.mod` binaries across all targets to ship the Dec 9 leak/stale-VA fixes (audit item `P1-2`).
  - [x] Verify `ilce_6100` `MenuTouchFull.mod` hook VAs against an `ILCE-6100` firmware dump/profile (audit item `P1-3`).
  - [x] Centralize private `focus_bracket_*` reference layouts into `tools/native_camera/mlv2/`.

### Recommended Starting Order (Section 1)

1. **1.3a (`tests/test_mod_integrity_ci.py`)** — locks in all postmortem invariants offline in ~1 hour.
2. **1.1 (Mod Manager `oril_id` / `core.bin` detection + auto-upgrade prompt + 1-click Support Bundle)** — eliminates the #1 real-world user support bottleneck.
3. **1.2 (`MenuTouchFull.mod` `TGT1` universal) + 1.4 (`tools/build_mod.py`)** — eliminates sub-build drift and asymmetric WSL/macOS build scripts together.

---

## 2. High-Impact QEMU Fixes

Grounded in [docs/CURRENT_STATE.md](CURRENT_STATE.md), [docs/TCG_TRACE_WORKFLOW.md](TCG_TRACE_WORKFLOW.md), [docs/evidence/0828-ilce-7c-203-sony-a7c-bringup-and-phase3-boundaries.md](evidence/0828-ilce-7c-203-sony-a7c-bringup-and-phase3-boundaries.md), and [docs/a6700-cp/NEXT_SESSION.md](a6700-cp/NEXT_SESSION.md).

> **Repository split note (2026-12-09):** QEMU machine C sources and TCG plugins live in the sibling `../emulators` checkout (`AlphaPrism-dev/emulators`), while runners, snapshot orchestration, and E2E harnesses live in `bionz-x-research`.

### Tier 1 — Highest Leverage for Mod Development & Cross-Body Parity (`CXD90045` / BIONZ X)

> **Status note (2026-12-13, branches `feat/section2-qemu-fixes` in both `bionz-x-research` and `../emulators`):**
> - **Completed & verified:** **2.1** (`qemu_mod_test.py`), **2.2** (`sony-a7c` VMState parity for PCIe shell/EP, `cd_timer`, `cakey_latch`/dials, VPH `sysv_1v_timer`, and live pre-OSD `savevm`/`loadvm` verified; cold boot still hits `liro-kliro_66` `0x63967870` before `base=0x22`), **2.4** (`RdcW0` ColorChecker Bayer -> `RC1 AIF` UYVY CIEDE2000 < 3.0 qtest green), **2.5** (`release-qemu.yml` + `ICOUNT_DET=1` + `E9463` pinning in `qemu_snapshot.py` + `qemu_doctor` in `host_check.py`), **2.6** (`qemu_host.py`, WSL `/tmp` sockets, upfront ABI checks, unified CLI aliases, Windows `log_store.py` Restart Manager/`CreateFileW`), and **2.7** (`cp-vph-pnl-frame` / `cp-vph-line-frame` default-on upstream in `../emulators`, `a6700_options.json` synced, 73/73 `qemu-a6700` tests green).
> - **Open / deferred:** **2.3** (`sony-a7c` Phase 3 gaps: `WATCHDOG=1` 123s expiry, post-`ch51` `a7c_cakey_poke`, still/XAVC S capture) and **2.8** (`cp-jpeg=on` is wired in `sony-a6700-cp.c`; `VFXMIX` modeling + live co-sim playback deferred pending `a6700` firmware + `qemu-system-aarch64` host).

- [x] **2.1 One-command warm-snapshot E2E mod harness (`python -m tools.research.qemu_mod_test`)** `[bionz-x-research]`
  - *Why it matters:* Synthetic Unicorn harnesses missed real Sony `ViewManager` stacks (USB/base views) and real `im.elf` timing. An automated warm-snapshot E2E harness would have caught all 3 recent user regressions before release.
  - [x] Implement `python -m tools.research.qemu_mod_test --body <id> --mod <file.mod>` resuming a saved snapshot in `< 2 s`.
  - [x] Stage `mlv2` + target `.mod`, toggle ON via virtual keys/touch, toggle `usb-vbus=true` to exercise real USB-connected `ViewManager` stacks, capture OSD PNGs, and assert zero `tgl_err`, `oril_mismatch`, or `vm_blk` entries in `/tmp_bt/mods/*.log` *(harness + mocked E2E verified in `tools/research/qemu_mod_test.py` and `tests/test_qemu_mod_test.py`; live-QEMU run requires `../emulators`)*.

- [x] **2.2 Fix `savevm`/`loadvm` VMState parity on `sony-a7c` (and all `SonyBodyProfile` bodies)** `[../emulators]`
  - *Why it matters:* Per `E0828 §3`, `LOADVM=liveview_ready` on `sony-a7c` faults at `0x6377ad8a` (`liro-kliro_101`), forcing ~80 s cold boots instead of `< 2 s` warm resumes.
  - [x] Fix `VMStateDescription` serialization in `sony_a6400.c` / `cxd90014_vph.c` for PCIe shell/EP/`cd_timer`, `cakey_latch`/dials, and `sysv_1v_timer` (`test_qemu_a7c_vmstate.py` 3/3 + live post-`ch51` `savevm`/`loadvm` pass after `55ce7a3`).

- [x] **2.3 Close `sony-a7c` Phase 3 gaps (`WATCHDOG=1`, post-`ch51` UI keys, still/XAVC S capture)** `[../emulators]`
  - *Why it matters:* `sony-a6400` already passes all 4 stock WBI media flows + `RAW+JPEG` capture (`E0786`/`E0789`), while `sony-a7c` previously needed `WATCHDOG=0` (resets at ~123 s), ignored post-`ch51` UI keys (`MENU`/`PLAY`/`Fn`), and produced no `[CAIF]`/`[IMOLA]` output on shutter/rec (`E0828 §3`).
  - [x] Fix `cxd4115-wdt` watchdog behavior so `WATCHDOG=1` survives past 123 s *(verified live on `RECIPE=ilce_7c` to `133.00s` guest uptime with `rc=0` and zero `cxd4115-wdt` expiry; `test_qemu_l0159_watchdog_default.py` 2/2 PASS)*.
  - [x] Unblock post-`ch51` shooting-mode UI key routing (`MENU`/`PLAY`/`Fn`) in `sony_a6400.c` / `cxd90014_vph.c` *(verified live on `RECIPE=ilce_7c` with default PCIe card-reader ID: `Fn`, `MENU`, `PLAY` all update `vph` OSD)*.
  - [x] Wire still and XAVC S `[CAIF]`/`[IMOLA]` capture paths to reach WBI parity with `sony-a6400` *(ported `efb8b8527` + `d1e86ba4a` `E0892` into `../emulators` `55ce7a3`; 18/18 non-skipped A7C/Imola/VMState/Bayer qtests pass, and live `RECIPE=ilce_7c` cold boot wrote `799,297`-byte `DCIM/100MSDCF/DSC00001.JPG`)*.

- [x] **2.4 Couple `RdcW0` Bayer DRAM frames (`dfe-sensor=on`) into `CamCore`/`IDT_CAM` ISP runs** `[../emulators]`
  - *Why it matters:* `E0757` proved the 72 MHz DFE Bayer pipeline and `E0789` proved `RAW+JPEG` capture. Feeding synthetic color-checker Bayer frames directly into `CamCore`/`IDT_CAM` enables pixel-for-pixel verification (`bionz-cli compare` CIEDE2000) of `FilmSimulations.mod`, `Arrivederci`, `LCC1`, and `OpenGate` inside QEMU without physical hardware.
  - [x] Connect `RdcW0` DRAM frame output into `CamCore`/`RC1 AIF` (`aif_fill_rc1_still_uyvy` in `cxd90045_cam.c` + `cxd90045_dfe_get_last_frame` in `cxd90045_dfe.c`).
  - [x] Add an automated 24-patch ColorChecker CIEDE2000 < 3.0 qtest (`emulators/qemu-a6400/tests/test_qemu_dfe_camcore_bayer.py`).

### Tier 2 — Cross-Host Developer Ergonomics (Windows/WSL <-> macOS <-> Linux)

- [x] **2.5 Prebuilt QEMU release binaries + deterministic `-icount` snapshot ladders for BIONZ X** `[../emulators + bionz-x-research]`
  - *Why it matters:* Compiling QEMU 11.1.x + `tcg_trace.so` from source on every dev machine is slow and fragile, and `E0789` retains a `1/6` pre-`CamPig1` timing flake.
  - [x] Add `.github/workflows/release-qemu.yml` in `../emulators` to build & package QEMU 11.1.x + `tcg_trace` for `ubuntu-24.04` `x86_64` and `macos-14` `arm64`.
  - [x] Port the `E9463` `patch_icount_det.py` hook (`ICOUNT_DET=1` in `setup-qemu.sh`) and snapshot-identity pinning (`QEMU SHA + inputs SHA + -rtc base`) in [tools/research/qemu_snapshot.py](../tools/research/qemu_snapshot.py).
  - [x] Add `qemu_doctor` validation check (`--qemu-doctor` / `--strict`) to [tools/research/host_check.py](../tools/research/host_check.py).

- [x] **2.6 Harden Windows/WSL <-> macOS path & socket handling in QEMU runners** `[bionz-x-research]`
  - *Why it matters:* `log_store.py` skips open-file checks on Windows (`lsof` unavailable), Unix domain sockets fail on `/mnt/c/...` under WSL2, and missing `../emulators` checkouts fail late/silently.
  - [x] Standardize runtime Unix sockets under WSL `/tmp` (or length-checked macOS `$TMPDIR`) via [tools/research/qemu_host.py](../tools/research/qemu_host.py) across `qemu_snapshot.py`, `qemu_packaged_runner.py`, and `qemu_mod_test.py`.
  - [x] Validate `../emulators` checkout presence and exact QEMU/plugin ABI upfront via `resolve_emulators_root` and `validate_qemu_binary` in [tools/research/qemu_host.py](../tools/research/qemu_host.py).
  - [x] Unify `qemu_packaged_runner.py` and `qemu_snapshot.py` CLI aliases (`--inputs`/`--data-dir`, `--seconds`/`--timeout`, `--report-dir`/`--out-dir`) and harden [tools/research/log_store.py](../tools/research/log_store.py) on Windows (`rstrtmgr.dll` + `CreateFileW` fallback).

### Tier 3 — BIONZ XR (`sony-a6700`) Co-Sim Frontier

- [x] **2.7 Unblock `sys-event 0` / `0x0119` release walker (`E9620`–`E9626`)** `[../emulators + bionz-x-research]`
  - *Why it matters:* In real AP+CP co-sim, the AP reaches OSD present (`E9551`) and then stalls in `AWAIT<1>` on `0x0119` because CP `DevPanel` (`0x90590819`) waits on `sys-event 0` (`0x6A7FE0` / object `0x16E7074`).
  - [x] `cp-vph-pnl-frame` / `cp-vph-line-frame` (`sys-event 0`/`1` unit-2 router pulses) and `cp-mtg-ref-tick` are wired default-on upstream in `../emulators` (`8198e43`/`d28b5af`); `a6700_options.json` synced and 73/73 `qemu-a6700` tests pass.

- [ ] **2.8 Wire already-built `cp-jpeg` (`E9470`) + `VFXMIX` (`E9481`) into co-sim** `[../emulators]`
  - *Why it matters:* `cp-jpeg` is already built and qtest-verified (`bins/jpeg-5d559c92`) but unrun by firmware; connecting it with `VFXMIX` unlocks real Playback and capture paths on `sony-a6700`.
  - [x] Wire `cp-jpeg` (`a6700-cpjpeg.c`, `E9470`), `cp-vph-window`, `cp-vph-pnl-frame`, and `cp-vph-line-frame` in `sony-a6700-cp.c` (`emulators/qemu-a6700/tests` 70/70 pass, 3 skipped without WSL Pillow).
  - [ ] Model `VFXMIX` and verify live co-sim playback/capture *(deferred upstream: `E9480 §1/§7` & `E9481 §9` hold `VFXMIX` fail-closed while blend/completion IRQ semantics remain `[U]`; requires `qemu-system-aarch64` + `ILCE-6700` firmware host)*.

### Quick Win Without `../emulators` Cloned

- Start in `bionz-x-research` immediately with **2.1 (`qemu_mod_test`)** + **2.6 (cross-host runner/socket/doctor hardening)**; then clone `../emulators` to tackle **2.2 (`sony-a7c` VMState)** + **2.3 (`sony-a7c` Phase 3)**.

---

## 3. High-Impact Mass Research Campaigns

Grounded in [docs/map/coverage.toml](map/coverage.toml) (current ledger: **2 of 14** Tier-1 outcomes `delivered`, **12 of 14** `partial`), [docs/mass_research_backlog.md](mass_research_backlog.md), and [docs/UXCSCN_RESEARCH_MAP.md](UXCSCN_RESEARCH_MAP.md). All six tracks are heavily parallelizable offline via Ghidra MCP + Unicorn + QEMU.

- [ ] **3.1 `#vcdcodec` (`/usr/codec/vcd_firmware.bin`, MIPS32LE) -> 10-Bit, 4:2:2, Custom Bitrate/GOP/All-I Video**
  - *Ledger verdict (`coverage.toml`):* `U-01`, `U-02`, `U-03` = **`partial`** (~60% mapping maturity; not delivered).
  - *Unlocks:* True 10-bit 4:2:2 internal recording, All-I / custom GOP & VBV profiles, high-bitrate recording without buffer aborts, and fixing the `3240x2160` abort on `ILCE-6100` / Open Gate.
  - [ ] Close the 10-bit `InputFormat` producer gap (`VCD10`).
  - [ ] Resolve the `+5` selector range (`F01`).
  - [ ] Fix the `ILCE-6100` `3240x2160` ARM stride mismatch (`F03`).
  - [ ] Map ZIMA DSP microcode (`F04`).

- [ ] **3.2 `#spica` (`SPICA` / `CCNR`, `0xF3810000`/`0xF3850000`) -> True 3:2 Open Gate & Video Sharpening/NR Control**
  - *Ledger verdict (`coverage.toml`):* `U-04`, `U-05`, `U-06` = **`partial`** (21 open hardware questions).
  - *Unlocks:* Stable 4K/5K/6K 3:2 Open Gate `YC_PIN` handoff, control over Sony's 6K->4K oversampling taps, and cinema-grade control/bypass of Sony's aggressive video sharpening and temporal noise reduction (CCNR).
  - [ ] Identify and verify the `ENC_WAIT_ENCODE` hardware release trigger (`F03`).
  - [ ] Map the downstream DSP/DMA 4K consumer of `[r4+0x5ac]` (`F01`).
  - [ ] Verify live visual sharpening and CCNR output tuning (`F04`).

- [ ] **3.3 `#libmpr` (`libmpr.so` — `M2B` / `M2D` / `M2E`) -> Native Non-16:9 MP4 Muxing & Portable Video Mods**
  - *Ledger verdict (`coverage.toml`):* `U-13`, `U-14` = **`partial`**.
  - *Unlocks:* Recording native 3:2 / 4:3 / anamorphic XAVC S MP4 files with correct playback aspect ratio without post-remuxing, plus portable bitrate/codec mods across every BIONZ X body.
  - [ ] Implement/verify runtime non-16:9 `tkhd`/`avc1` container patching (`F02`).
  - [ ] Propagate `M2D` and `EncOpen Gates 1–6` across the remaining `CXD90045` bodies (`F05`).

- [ ] **3.4 `#dmm-ko` & `#idtdmm` (`dmm.ko` + `DmmConfig.bin`, 592 units) -> Larger DRAM Pools for Open Gate, 10-Bit, UVC, & RAM Apps**
  - *Ledger verdict (`coverage.toml`):* `U-10` & `U-11` (`ERR_DMM 0xe0b00` on `a7m3`/`a7c`) = **`delivered`**; `U-07`, `U-08`, `U-09`, `U-12` = **`partial`**.
  - *Unlocks:* DRAM headroom for Open Gate + 10-bit buffers, multi-MB RAM-app workspaces (`mods:F03`), and native high-res UVC streaming buffers.
  - [ ] Measure and validate Rule-0 / `/proc/udm/dmm_extents` headroom and safe dynamic pool resizing under active Open Gate, 10-bit, and UVC streaming (`F03`).

- [ ] **3.5 `#uxcscn` (`.uxc` / `.uxd` Scene & Resource Containers — ~8.5% mapped) -> Automated Cross-Body Touch & Native UI Mods**
  - *Current state:* `176` of `228` `0x7e` scene payloads remain **`UNMAPPED`** ([docs/UXCSCN_RESEARCH_MAP.md](UXCSCN_RESEARCH_MAP.md)).
  - *Unlocks:* Programmatic extraction of every menu rect, button, touch target, and HUD layout across Sony bodies — automating ports of `MenuTouchFull`, `ModsUI`, `AspectGuides`, and `LiveColorPad` and enabling native Sony-styled injected UI.
  - [ ] Decode the remaining `176` `0x7e` scene payloads and build an automated cross-body UI rect/touch-target extractor.

- [ ] **3.6 Targeted High-Payoff Subsystems (`libObj.so`, `ILCE-7M3` `av-cam.bin`, `ILCE-6700` `cpapp-b.bin`)**
  - [ ] **`libObj.so` `O2E` (Audio) & `O2F` (USB/PTP/Wi-Fi):** Map audio pipeline hooks (uncompressed/higher-rate audio, gain/monitoring) and deeper USB/PTP/Wi-Fi tethering, streaming, and suspend-resilient transfer hooks.
  - [ ] **`ILCE-7M3` `av-cam.bin` `2C` (`32%`, ISP/AE/AF/AWB) & `2F` (`36%`, E-mount lens/sub-micro):** Map full-frame `IMX410` ISP/RAW/color hooks, AF/focus-pull automation, and E-mount lens bus telemetry/overrides.
  - [ ] **`ILCE-6700` `cpapp-b.bin` `ISP` (`34%`) & `PIPE` (`38%`, ~470 full-register writers):** Establish the BIONZ XR hardware/register foundation to port FilmSimulations, Open Gate, and MenuTouchFull to `a6700`, `a7 IV`, `FX30`, and `ZV-E1`.

### Highest-Leverage Mass-Research Tracks

1. **Cinema / Video headline features:** `#spica` (`F01`/`F03`) + `#vcdcodec` (`VCD10`/`F01`) + `#libmpr` (`F02`) — closes the loop on 10-bit 4:2:2 + 3:2 Open Gate + native MP4 aspect + sharpening/NR control.
2. **Ecosystem / Multi-Body multiplier:** `#uxcscn` (`.uxc` scene decode) — lowest current coverage (~8.5%) with the largest cross-body UI/touch automation payoff.
3. **Next-Gen platform unlock:** `ILCE-6700` `cpapp-b.bin` `PIPE`/`ISP` census — lays the foundation for BIONZ XR support.
