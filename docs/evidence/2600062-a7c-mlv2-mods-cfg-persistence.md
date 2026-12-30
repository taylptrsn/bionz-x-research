# E2600062 — Mod Loader v2 RAM + SD (`A:/MODS/MODS.CFG`) Persistence (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-30`
- **Status:** `verified-offline` (compiled cleanly, unit-tested, volately staged to `/tmp_bt/mlv2/core.bin`; live `A:/MODS/MODS.CFG` write verification awaits a fresh boot loading the new `core.bin` with SD mounted as `A:`)
- **Artifact:** `core.bin` (`44,664 B`, `bytes=44,644`, `fnv1a_32=0x14d00f57`, SHA-256 `7cab55c171bb81bef02713662f0d6a0de257e5f51d05adf5578019bfb43607c1`)

## 1. Summary

Extended `tools/native_camera/mlv2/core.c` so Mod Loader v2 persists both per-mod `ON/OFF` (`AUTO_ON`) toggles and last-used `SMNU` submenu values in RAM (`/tmp_bt/mlv2/mods.cfg`) and atomically on SD (`A:/MODS/MODS.CFG`) via Sony's own `libInfraFsys.so` (zero concurrent Linux SD mounts, zero NAND/Backup writes):

1. **Separate `FsysWriteApi` resolver (`fsys_resolve_write_api`):** Keeps read-only `fsys_resolve_api()` unchanged. Pins `ILCE-7C` FW 2.03 `libInfraFsys.so` FNV-1a hashes for `Fsys_Open` (`0x0001e57c`, `0xff2623dd`), `Fsys_WriteAndFlush` (`0x0001939c`, `0x487c5b98`), `Fsys_Close` (`0x00018fc0`, `0xa0fd0e8c`), `Fsys_Remove` (`0x0001a1dc`, `0xee864f85`), and `Fsys_Rename` (`0x0001a6c4`, `0x7fa70338`).
2. **`mods_cfg_apply(Ctx *c, Mod *nm)`:** Extends `mods_cfg_lookup()` to parse both legacy `NAME=1`/`0` and extended `NAME=1:v0,v1,...` (up to `2,047 B`). Bounds-checks every submenu value against `opt_count` / `sub_radio_count` before populating `nm->sub_vals[]` (called in `rescan()` before `auto_on` executes).
3. **`mods_cfg_save(Ctx *c)`:** Serializes non-invalid, non-action mods into a `2 KiB` buffer, writes `/tmp_bt/mlv2/mods.cfg`, and on `MLV2_TARGET_A7C_203` writes atomically to `A:/MODS/MODS.TMP` → `Fsys_WriteAndFlush` → `Fsys_Close` → `Fsys_Remove(MODS.CFG)` → `Fsys_Rename(MODS.TMP, MODS.CFG)`. Strictly gated on **`!sd_disabled(c) && c->fsys_drv == 'A'`** (never `B:` internal flash per `E0222`).
4. **UI-thread only:** Called from `core_before_enter()`, `ui_toggle_mod()`, and `ui_set_sub_val()` — never from background worker threads.

## 2. Verification

- **Build:** `bash tools/native_camera/mlv2/build_macos.sh /tmp/mlv2-a7c203-cfg --target a7c_203 --core-only` — clean (`-Wall -Wextra -Werror`, zero VFP, zero div/memcpy/memset, zero GOT/ABS32 relocs).
- **Tests:** `tests/test_mlv2_mods_cfg_persistence.py`, `tests/test_mlv2_a7c203_layout.py`, `tests/test_mlv2_bus_gates.py`, `tests/test_mlv2_excl_and_composable.py` — **`34/34 PASS`** (`2` skipped, `0.256 s`).
- **Volatile stage note:** `prism_link stage --core /tmp/mlv2-a7c203-cfg/core.bin` staged `44,664 B` to `/tmp_bt/mlv2/core.bin` and hopped back cleanly to PC Remote (`054C:0D2B`, `pid=162`, `bus_caps=511`, `plu0_errs=0`, `cmd_drops=0`). Because the already-running `im.elf` kept the previous `core.bin` resident (and logged `fsys_drvmask 00000002` while parked in MSC), live `A:/MODS/MODS.CFG` write/readback remains an open physical check on the next fresh boot.
