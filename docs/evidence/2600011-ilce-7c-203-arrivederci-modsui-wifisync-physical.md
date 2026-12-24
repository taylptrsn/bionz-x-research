# E2600011 — Physical `ILCE-7C` FW 2.03 Runs for `Arrivederci.mod`, `ModsUI.mod`, and `WiFiSync.mod`

- **Date:** 2026-12-24
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical` *(scoped per mod below; promotes previously offline-only 7C surfaces)*
- **Target:** Sony `ILCE-7C` FW `2.03` (`ilce_7c_203`, `sys_39119_08.2026013101`, `build 8.2.7.6`, `ORIL` `0x64588400`, `im.elf` `pid=162`)
- **Transport:** `PrismLink.mod` (`31,432 B`, `bus_caps=127`) over PC Remote PTP (`054C:0D2B`), volatile `/tmp_bt` for `Arrivederci.mod` / `ModsUI.mod`, and SD `/MODS/WIFISYNC.MOD` for `WiFiSync.mod` (`200,152 B` exceeds the `65,536 B` `PLU0` upload cap).

> [!IMPORTANT]
> **Platform Scope:** Verified on physical Sony `ILCE-7C` FW `2.03` only. Other bodies are unaffected by this receipt.

## 1. Per-Mod Physical Receipts

| Mod | Binary | Result | Exact Hardware Receipt | Remaining / Caveat |
| :--- | :--- | :---: | :--- | :--- |
| **`Arrivederci.mod`** | `mods/ilce_7c_203/Arrivederci.mod` (`1,740 B`) | **PASS (gamma + revert)** | Pushed to `/tmp_bt`, reloaded cleanly; `/tmp_bt/mods/arrivederci.log`: `arrivederci on=1 gamma=w color=u sabin=n lut3d=n` → `disable`: `arrivederci on=0 gamma=w color=u sabin=n lut3d=n` (EC record-31 LogC3 gamma applied & restored cleanly; zero backup mutation). | `B8` color matrix remains unverified on `ILCE-7C` FW 2.03 (`color=u`, matching `BM-3.4`). |
| **`ModsUI.mod`** | `mods/ilce_7c_203/ModsUI.mod` (`28,808 B`) | **PASS (load/unload)** | Pushed to `/tmp_bt`, reloaded cleanly (`mod_on 0ba43000`, `mod_fnv 5998c83b`, `auto_on 0ba43000`, `status: "ON"`); cleanly unloaded via `disable` (`mod_off`). | Visual check inside `MENU -> Mods` remains manual (`shot --buf` only captures Live View OSD `0xfe33a000`). |
| **`WiFiSync.mod`** | `mods/wifisync/WiFiSync.mod` (`200,152 B`, `sha256: 1c615421da94a7c268a33d72e293ce244e2edbff2f47dde253bd26c7aba79a79`) | **PASS (resolver + pin + fail-closed dry run)** | Staged via SD `/MODS/WIFISYNC.MOD` + battery-pull cold boot; `mod_on 15270000` (`mod_fnv 006331aa`); `/tmp_bt/mods/wifisync.log` reported `body_code 39119`, `sys_39119_08.2026013101`, `rs_lib_mpr=0`, `rs_lib_fsys=0`, `rs_im_elf=0`, `rs_lib_backup=0`, `rs_libc=1`, `rs_libpthread=1`, `rs_fsys=0`, `rs_capture=0` (`rs_capture_off 9033320`), `rs_suspend=0`, **`shadow_same=0`**, Wi-Fi pin read in **`0 ms`** (`pin_raw_group=7 pin_raw_bit=5 pin_cfg=11 pin_shadow=3 pin_source=1`), `resolved=31`, `allow_untested=0`, **`unknown_dry_run_8.2.7.6 39119`**, `why_dry_run 31`, `on_refused_dry_run 31` → clean `mod_off 0`. | Allowlist entry & live 5 GHz AP throughput test (requires `allow_untested=1`). |

## 2. Diagnostic Side Finding: `libJit.so a2` `install-a2` `cave=other`

During cold-boot re-staging after the battery pull, `/tmp_bt/mlv2/prism_autoboot.log` recorded `PRISM_AUTOBOOT_ERR install-a2`, and `/tmp_bt/mlv2/prism_guard.log` recorded:

```text
TARGET /proc/162 view=162a0000 libobj=063bd000 testcmd=0400c000
STATE a1=0 a2=0 got=06525141 ev=stock cave=other auto_boot=0400e80d
USB_SWITCH_RESULT=-12 changed=0
```

`install-a2` fail-closed cleanly without modifying `im.elf` because `libtestcmd.so+0x2d00` already held non-stock bytes (`cave=other`). Pressing `MENU` once loaded `PrismLink` and `WIFISYNC.MOD` cleanly.
