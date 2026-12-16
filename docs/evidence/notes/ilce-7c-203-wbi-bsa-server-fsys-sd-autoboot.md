# ILCE-7C FW 2.03 (`a7c_203`) — Post-WBI-Resume `bsa_server` Auto-Boot & `libInfraFsys.so` UHS-II SD Mod Loader

Date: 2026-12-15
Target: Physical Sony `ILCE-7C` FW `2.03` (`/version.txt` = `39119_08.2026013101`, Sony CE Linux `8.2.7.6`)
Status: **Physically verified across hard battery pulls on retail WBI hardware**

## 1. Summary

First physically verified standalone, battery-pull-persistent Mod Loader v2 (`BUS1`) auto-boot on a retail Sony Warm-Boot-Image (`WBI1`) camera without modifying or dropping the factory WBI (`warm.mode=2` stays stock):

1. **Post-WBI-resume trigger (`bsa_server`):** Unlike `/usr/bin/im.elf` (`pid 162, start=103`, frozen inside factory `WBI1` `nflasha5`, matching `E0866`), `/usr/bin/bsa_server` is dynamically linked against `//lib/ld-linux.so.3` and spawns fresh after every WBI wake when `Bluetooth Function = On` (`uptime ≈ 21.6 s`).
2. **Fast compact loader (`~40 KiB` `MLV2.TAR`, `1.37 s` install):** Linking `mlv2_guard` dynamically against `ILCE-7C FW 2.03`'s `libc-2.11.2.so` (`13,844 B`, `GLIBC_2.4`/`2.7` only, zero NEON) and keeping `.mod` files on the SD card shrinks `/setting/mlv2/MLV2.TAR` from `798,720 B` to `40,960 B`, cutting on-camera install time from `11.55 s` (`21.61 s → 33.16 s`) down to **`1.37 s` (`21.67 s → 23.04 s`)**.
3. **UHS-II SD card `.MOD` loading via Sony `libInfraFsys.so`:** Raw Linux block reads on `ILCE-7C`'s O2Micro `[1217:8520]` PCIe UHS-II slot (`/dev/mmca1`, `250:11`) return `EIO` (`card_read_rc=2`) in both Senser and normal shooting mode (matching `ILCE-7M3` Slot 1 in `E0866`). Instead, `core.bin` (`sync_sd_mods_via_fsys()` in `tools/native_camera/mlv2/core.c`) verifies all 5 `ILCE-7C FW 2.03` `libInfraFsys.so` prologues (`ilce7c-fw203-8276.json`) fail-closed, scans `Fsys` drives `A:`–`Z:` for `<drv>:/MODS/*`, copies strict 8.3 `.MOD` files into `/tmp_bt/mods/*.mod` (normalizing `.MOD → .mod`), and honors `<drv>:/MLV2.OFF`.

## 2. Key Firmware Findings Confirmed on Hardware & Offline

| Finding | Evidence |
| :--- | :--- |
| **WBI frozen user space vs. fresh `bsa_server`** | Phase 1 read-only survey (`0x4007` RAM-only `libJit.so`): `[LIRO]: liro resume complete`, `bootin.elf` (`start=97`), `ash` (`start=102`), `im.elf` (`pid 162, start=103`), while `/usr/bin/bsa_server` spawned post-resume (`pid 1708` / `pid 695` at `uptime=21.6 s`) and mounted `tmpfs` (`4096k`) on `/tmp_bt`. |
| **PCIe UHS-II `/dev/mmca1` raw `EIO`** | Phase 3 RAM-only dry-run outside Senser: `mlv2_card_read.elf` retried 90 s in shooting mode and timed out with `last_rc=2` (`EIO`). |
| **`libJiritsu.so` `SET_FILE2` path prefix** | Disassembly of `get_access_filename` (`0x5948` in `libJiritsu.so`): any path not starting with `/tmp/jiritsu` is prefixed with `/tmp/jiritsu`. Staging uses `/tmp/jiritsu/pa_stage/`. |
| **`A:` is `PMHOME`, not SD on `ILCE-7C`** | Live `Fsys_FindFirst("A:/*", 0x80u, fb)` returned `rc=0` with entries `INFO` and `LICENSE` (`PMHOME`). Scanning `A:`..`Z:` auto-discovers the mounted SD card drive letter without hardcoding. |
| **`fsys_CreatePathInfo` 8.3 validator** | Disassembly of `0x1ed74` in `libInfraFsys.so` (`cmp r3, #12` at `0x1edc6`, dot jump to `9` at `0x1ee0c`) + live `Fsys_Open("A:/mods/EShutterSpeed.mod")` → `0x80000041`. Using strict 8.3 filenames in `<SD>:\MODS\` (`ESHUTTER.MOD`, `FILMSIMS.MOD`, `MENUTCH.MOD`, etc.) works across all FAT/exFAT paths; `core.bin` reads each mod's display title from its SMOD v2 header. |
| **`posix_attr` on `/setting` and `/etc`** | `/proc/mounts` shows `vfat rw,sync,dirsync,...,posix_attr`. Installer explicitly applies `chmod 0755` on `/setting/mlv2`, `/setting/mlv2/lib`, `mlv2_sd_boot_hook.so`, and `boot.sh`, and `chmod 0644` on `MLV2.TAR` and `/etc/ld.so.preload`. |

## 3. Safety Architecture (`E0866` Protocol)

- **Isolated preload directory:** `/setting/mlv2/lib/mlv2_sd_boot_hook.so` (`4,872 B`, freestanding `-nostdlib`, zero `DT_NEEDED`, 1 `R_ARM_RELATIVE`, zero VFP/NEON) matches **only** `/usr/bin/bsa_server` and `uid == 0`. It never runs inside `bootin.elf` or `im.elf`.
- **Pre/post `dosfsck -n` gates:** Both `/dev/nflasha2` (`/setting`) and `/dev/nflasha10` (`/etc`) passed `/sbin/dosfsck -n` (`rc=0`) before and after install (`469 → 522 → 476 / 1278` clusters on `/dev/nflasha2`; `364 → 365 / 766` clusters on `/dev/nflasha10`).
- **Live `LD_PRELOAD` verification before `/etc/ld.so.preload` write:** `LD_PRELOAD=/setting/mlv2/lib/mlv2_sd_boot_hook.so /bin/busybox grep -q 'mlv2_sd_boot_hook\.so' /proc/self/maps` verified prior to atomic `mv /etc/ld.so.preload.new /etc/ld.so.preload`.
- **Quadruple kill-switch:**
  1. Sony stock menu **Bluetooth Function = Off** (`bsa_server` never starts → 100% stock boot).
  2. Empty `MLV2.OFF` in SD root (or any SD card without `MODS\`) → zero mods loaded.
  3. `/setting/disable_sd_boot` file → hook exits immediately.
  4. 3-fail counter in `/etc/mlv2_fails` → auto-disables hook after 3 consecutive failed installs.
- **2-pass uninstaller (`uninstall_a7c203_wbi_autoboot.sh`):** Pass 1 removes `/etc/ld.so.preload`, `boot.sh`, and `MLV2.TAR` while preserving any mapped `hook.so`; Pass 2 (after battery pull) removes `/setting/mlv2/lib/mlv2_sd_boot_hook.so` and `/setting/mlv2` with `dosfsck -n`.

## 4. Physical Verification Receipts (2026-12-15)

- **Unicorn harnesses:** `test_mlv2_a7c203_guard_unicorn.py` (`RESULT PASS 0`) and `test_mlv2_a7c203_unicorn.py` (`RESULT PASS 0`, `CTX 7`, `BUS1`).
- **Path A full install:** `dosfsck -n` `rc=0` pre/post on `nflasha2` + `nflasha10`; `drop_caches` flash SHA-256 readback 3/3 match; `LD_PRELOAD_TEST_OK`; independent host `GET_FILE` readback `/etc/ld.so.preload == b'/setting/mlv2/lib/mlv2_sd_boot_hook.so\n'`.
- **Path B compact + `Fsys` upgrade (`40,960 B` `MLV2.TAR`, SHA-256 `5095d6ed…`):** `pre/post dosfsck -n /dev/nflasha2 rc=0` (`476/1278` clusters); completed in `0.69 s`.
- **Hard battery-pull standalone boot:** `A7C203_PATHB_START` at `uptime=21.68 s` → `A7C203_PATHB_INSTALLED` at `uptime=23.12 s` (`1.44 s` install, `FREEZE threads=182`, `MLV2_RESULT=0 changed=1`); all 10 SD-hosted `.MOD` files (`ESHUTTER.MOD`, `FILMSIMS.MOD`, `MENUTCH.MOD`, `MODSTAB.MOD`, `LCD60FPS.MOD`, `SILENTSH.MOD`, `SLOG3EXT.MOD`, `BITRATE.MOD`, `MOVIENR.MOD`, `CINE422.MOD`) loaded live in `MENU → Tab 7 (Mods)` with zero USB cable.
