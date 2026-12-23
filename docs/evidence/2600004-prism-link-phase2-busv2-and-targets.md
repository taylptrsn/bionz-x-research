# E2600004 — Prism Link (Dev) Phase 2: `BUS1 v2`, `events uxc`, async `shot`, `usb` GOT override, `debugger`, and multi-body `TGT1` expansion

- **Date:** 2026-12-21
- **Status:** `verified-offline` (Unicorn + `sony-a7c` & `sony-a6400` QEMU; physical `ILCE-7C` FW 2.03 v1 remains `E2600003`; physical `ILCE-6400` remains QEMU-only pending explicit approval)
- **Artifacts:**
  - `mods/prism_link/PrismLink.mod` (copied identically to `mods/ilce_7c_203/`, `mods/ilce_6400_8257/`, `mods/ilce_7m3/`): `29,900 B` (code `27,868 B`, headroom `2,868 B` below `32 KiB`, flags `0x140` `TGT1|BUS1`, `AUTO_ON=0`, no `SMNU`, `7` `TGT1` entries, SHA-256 `c3f3b4c65198384f109cdee5e126fe158e29b76f47ba671842aa37741ff4e4f7`)
  - Phase 2 `mlv2` `core.bin` builds (git-ignored under `artifacts/tests/prism-link-phase2/`):
    - `mlv2-a7c203/core.bin`: `32,716 B`, SHA-256 `388b8fb83bc9d64d11647e997efac3e0f4fbfcec739b2b40528b0023e4924607`
    - `mlv2-a6400/core.bin`: `34,644 B`, SHA-256 `dc19b7404c016257bd8efca0bfff92033cef6f5d788c42ee48a3c1c284b14f6c`
    - `mlv2-a7m3/core.bin`: `32,788 B`, SHA-256 `4591bc3e9bed2b12b44f2f5b2c8a495082d7b3b26e73be119fa2767bb1f704a7`
- **Related:** `E2600009`, `E2600002`, `E2600003`, `E0222`, `E0297`, `E0298`, `E0589`, `E0647`, `E9905`

## Claim

Phase 2 upgrades `PrismLink.mod` (`PL_ABI_VER=2`, `PL_ENABLE_ML_CTRL=1`) and Mod Loader v2 (`MLV2_BUS_API_VER=2`, strictly append-only) to close all offline-implementable backlog items from the Prism Link plan while preserving every safety boundary (`AUTO_ON=0`, no `/dev/mem` or `/dev/stream` `open()`, no `nflasha23` writes, fail-closed on unqualified bodies):

1. **`BUS1 v2` `ui_drain` (`mlv2.h`, `core.c`):** Appends `ui_drain_register` / `ui_drain_unregister` (up to 4 slots), invoked from `core_before_set_root()` and `core_after_refresh()` on the genuine UI thread and cleaned up by `cleanup_owner()`. `PrismLink` enables `ml_ctrl_en=true` safely even when `ev_tid != ui_tid` (as on `ILCE-7C`), while falling back to `ev_tid == ui_tid` gating on `BUS1 v1`.
2. **`events uxc` (`core.c` `libra::getArchive` detour):** Lazily hooks the verified 12-byte prologue (`2de9f04786b0054602af0846`) on `a7c_203` (`0x008539ec`), `a64_8257` (`0x0079dcf4`), and `a7m3_404` (`0x008161cc`; `a64_8260` stays `0` fail-closed). Extracts `name_obj + 1` when `name_obj[0] & 0x80` (`E9905`), broadcasts passively post-load to `"*"` or exact subscribers, and restores stock bytes on unregister. `PrismLink` records `UXC 0x<fnv> 0x<ok>` and `last_uxc`.
3. **Opt-in thread-frozen hook install (`core.c` `MLV2_FREEZE_HOOKS_FLAG`):** When `/tmp_bt/mlv2/freeze-hooks` exists (default off), `enable_loaded_arg()` applies hooks via a raw `clone(SIGCHLD)` + `ptrace` child (`ATTACH`/`GETREGS`/`POKETEXT`/`PEEKTEXT`/`DETACH`, skipping `psm_dig_level_m` `utime <= 256`, PC-busy `rc=17`, reverse-order rollback `rc=15`, reverse detach), followed by parent `ml_flush_all()`.
4. **7-target `TGT1` table:** Adds full hooks for **`ILCE-7M3` FW 4.04** (`CtrlCode2InputKey`, `oril_aux=0xfa0072f6`, dedicated `pl_a7m3_c2k` fixing the `0xD2D9` diff `0` vs `0x29`, real non-zero RX cave `orig_bytes` at `0x110ec`) and **`ZV-E10` FW 2.03** (`MrpwDeviceManager`, `oril_aux=0xfa006288`, cave `0x81e394`, verified from `artifacts/tests/qemu-cp12/`). `ILCE-6400A` and `ILCE-7RM4A 1.13` remain tools-only. `ZV-E10 2.02` is omitted from `TGT1` until unpacked locally (cannot invent a distinct `oril_aux`).
5. **RAM-only `usb stock|pcremote|msc` (`BackupManager::Bkup_Read` / `Bkup_Write` GOT override):** Verified ELF GOT offsets for `a7c_203`, `a64_8260`/`8257`, `a7m3_404`, and `zve10_203` (`GNU_RELRO=False`), `rw` mapping check via `maps_allow_got_write()`, `view_got == obj_got` check, PIC wrapper helpers `pl_get_bkup_{read,write}_wrap()`, `0x0107001F`/`0x01071C92`/`0x01071C93` override (`E0589`), manual `Bkup_Write` auto-clear, and clean 4-word restore on `usb stock` and `pl_off()`.
6. **Gated `debugger off|on` (`pl_vfork_exec`):** Launches `/setting/usb_debugd`, `/setting/a6400_usb_debugd.elf`, `/tmp_bt/a6400_usb_debugd.elf`, or `/tmp_bt/usb_debugd.elf` via `clone(CLONE_VM|CLONE_VFORK|SIGCHLD)` + `execve` with `A6400_EPHEMERAL_RAM=1` on `ILCE-6400` (`8.2.5.7`/`8.2.6.0`) or when `/tmp_bt/prism/allow_dbg` exists; otherwise fails closed with `dbg_unqualified` / `dbg_no_bin`. Reaps on exit, `debugger off`, and `pl_off()`.
7. **OSD discovery + async `shot` (`shot`, `shot ram`, PTP `0x09`):** Supports opt-in `gfx-off <hex>` pipe-guarded `g_gfx_ctx` chain walk (`osd_src=1`) with fallback to `im.elf`'s own already-mapped `rw-s` `/dev/stream` OSD VMA (`osd_src=2`, `E0298`, zero `open("/dev/stream")` or `open("/dev/mem")`). `pl_ppf_cb` performs a pure word copy (`shot_state 1->2`, zero syscalls); `pl_helper_tick` encodes RGBA4444 `(R<<12)|(G<<8)|(B<<4)|A` -> RGB24 `P6` PPM in 960 B stack chunks (`shot_state 2->0`). SD output refuses `nflash` / `/dev/`.
8. **Startup race fix:** `pl_on()` executes `pl_run_selftest()` and initial `pl_write_status()` **before** `pl_clone_thread()` and uses `__atomic_load_n`/`__atomic_store_n` (`ACQUIRE`/`RELEASE`) on `stop_flag` and `thread_alive`.

## Receipts & Verification

### Build & Offline Tests (all PASS)
- `bash mods/prism_link/build_macos.sh`: 0 warnings, 0 forbidden relocs, 0 runtime helpers, 0 VFP/NEON, `29,900 B` (`headroom 2,868 B`).
- `mods/prism_link/test_prism_link_unicorn.py`: **6/6 OK** (dual-base `a7c`/`a64`, `a7m3` `0xD2D9 == 0`, `zve10_203`, `pl_on()` rename-before-`clone` race check, `usb` GOT install/override/auto-clear/restore, `gfx-off` valid & bad offsets, `hud_draws=1`, `shot ram` exact `P6` RGB24 pixels, `no_sd` on `nflash`, `events uxc`, `BUS1 v2` `ui_drain` with `ev_tid != ui_tid`, `BUS1 v1` `ev_thread_mismatch`, `debugger` `vfork`/`kill`/`wait4`).
- `tests/test_prism_link_mod.py`: **7/7 OK** (4 identical copies, 7 `TGT1` entries, real `orig_bytes` verified against local `a7c`/`a64`/`a7m3`/`zve10` `libInfraRemote.so`, new CLI helpers).
- `tests/test_mlv2_phase2_unicorn.py`: **3/3 OK** (`BUS1 v2` `ui_drain` + `cleanup_owner`, lazy `uxc_hook` install & exact 12-byte restore, `freeze-hooks` flag invokes `clone(SIGCHLD)` + `wait4`).
- `tests/test_mlv2_hooks_revert_unicorn.py`: **2/2 OK**; `tests/test_pack_mod_v2_targets.py`: **8/8 OK**; `tests/test_mlv2_bus_unicorn.py`: static/SD-boot **2/2 OK** (`11` GCC-gated skipped on macOS).

### QEMU End-to-End Verification
- **`sony-a7c` (`artifacts/tests/prism-link-phase2/qemu-a7c/report.json`, SHA-256 `8ab377e09859657557208173e4e793ee3dba941eea4908fcb2080255bd3c8625`, `78 s`):**
  - `ver=2`, `body="ilce_7c_203"`, `bus_caps=63`, `ml_ctrl_en=true`, `helper_tid=522`, `SUMMARY 6/6`.
  - `ui_drain_mods=true`: `mods.json` lists `Prism Link (Dev)` after Menu close/reopen.
  - `events uxc`: `evt_count=256`, real `UXC 0x87f70d11 0x1` / `0xe7211bbb` / `0x307fc050`, `last_uxc="lang_cmn.uxc"`.
  - `usb`: `110 OK usb_pcremote` (`mode=1`) -> `111 OK usb_msc` (`mode=2`) -> `112 OK usb_stock` (`mode=0`). Prior run (same GOT hooks before widening poll waits) also recorded `usb_hits=154` real `Bkup_Read` interceptions with zero crash.
  - `debugger`: `120 ERR_UNSUPPORTED dbg_unqualified` -> `121 ERR_UNSUPPORTED dbg_no_bin` (`allow_dbg`).
  - `osd_src=2` (`640×480` mapped `/dev/stream` `0c212000-0c2a8000` / `PA 0x22ab2000`, zero `open()`), `hud_draws=118`, `ppf_frames=219`, `shot_count=1` (`shot.ppm` exact `921,615 B`).
- **`sony-a6400` `8.2.5.7` (`artifacts/tests/prism-link-phase2/qemu-a6400/report.json`, SHA-256 `4a915d93bb3eaeb36786eb45fe2570e57d5140f8f0288d20bce6a1fbf0963985`, `130.3 s`):**
  - `ver=2`, `body="ilce_6400_8257"`, `bus_caps=63`, `ml_ctrl_en=true`, `helper_tid=495`, `SUMMARY 6/6`.
  - `ui_drain_mods=true`, `events uxc` `evt_count=176` (`last_uxc="lang_cmn.uxc"`), `usb` `pcremote (1) -> msc (2) -> stock (0)`, `debugger` `120 ERR_UNSUPPORTED dbg_no_bin` (qualified without flag).
  - `osd_src=2` (`640×480` mapped `/dev/stream` `0c42a000-0c4c0000` / `PA 0x23a80000`, zero `open()`), `hud_draws=120`, `ppf_frames=381`, `shot_count=1` (`shot.ppm` exact `921,615 B`).

## Key Negative Finding (`g_gfx_ctx`) & Remaining Boundaries

- **Empirical `g_gfx_ctx` finding (QEMU):** Zero-hook `pipe()`-guarded `GfxProbe.mod` runs proved `*(libobj_base + 0x013f0118) == 0xffffffff` on `sony-a6400` QEMU (adjacent to `0x013f0100 = 0x02800000`, `0x013f0104 = 0x000001e0`), and full `.bss` scans on both `sony-a6400` (`0x013ec858..0x0142afe0`, `27.0 s`) and `sony-a7c` (`0x01454480..0x01493f20`, `46.4 s`) yielded `0` full `g_gfx_ctx -> rt -> surf -> nwin -> dwin -> ring -> bmp -> info(fmt==1)` matches. Therefore `gfx_ctx_off` defaults to `0` (opt-in via `gfx-off <hex>`), and `osd_src=2` uses `im.elf`'s own mapped `/dev/stream` `rw-s` buffer.
- **HUD visual compositing note:** Although `hud_draws=118`/`120` wrote `3×5` RGBA4444 glyphs into `osd_va` (`0x22ab2000` / `0x23a80000`), the `03-hud.png` / `03-hud-live.png` QEMU screendumps did not show the top-left badge on the active front buffer (single buffer of the `0x96000` pair vs the `0x81000` Live View plane). Painting both buffers or selecting the active `0x81000` Live View pair remains a small follow-up.
- **Externally gated items:**
  - `AlphaPrism-dev/prism-loader#8` remains `OPEN`/`MERGEABLE`; per dependency order (`devices -> prism-loader -> prism-mods`), porting `mods/prism_link/` to `AlphaPrism-dev/prism-mods` awaits its merge.
  - Physical `ILCE-6400` verification remains QEMU-only pending explicit device approval (checklist staged at git-ignored `artifacts/tests/prism-link-a6400/CHECKLIST.md`).
  - `ZV-E10 2.02`, `ILCE-7M3 4.04`, and `ZV-E10 2.03` remain unverified on hardware/QEMU (the latter two are Unicorn-verified).
