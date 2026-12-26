# E2600018 — Physical `ILCE-7C` FW 2.03 Verification: `RearLcd60fps` (`rc >= 0` + Live-Apply) and `ModsUI` (Dynamic `BUS1` OSD Tab 7)

- **Date:** 2026-12-26
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Status:** `verified-physical` (**`ILCE-7C` FW 2.03 only**; `ILCE-6400` / other bodies untested for these changes, though the `RearLcd60fps` `rc >= 0` fix applies to all 6 targets in shared source)
- **Camera:** Physical Sony `ILCE-7C` FW 2.03 (`ilc8g-astra`, build `8.2.7.6`, `im.elf` `pid=162`, `boot_id=93c1615f-2ed0-40be-8169-0a9b533861ec`, monotonic `uptime_ms` `1429970 -> 3107510`, zero crashes/reboots)
- **Base commit:** `b037463fc` (`origin/main`)
- **Claims:** `C2600018`

## 1. Summary

This session resolved and physically verified both remaining mod gaps from [E2600017](2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md) on `ILCE-7C` FW 2.03 (`taylptrsn`), and synchronized `device_tested=True` flags for `EShutterSpeed` and `WiFiSync`:

1. **`RearLcd60fps` — Universal `Backup_read` `rc >= 0` bug fix + `ILCE-7C` FW 2.03 live-apply (PASS):**
   - **Root cause #1 (all 6 bodies):** Real Sony `Backup_read(unit, dst_ptr)` (`libbackup.so + 0x1204`, confirmed in `src/a6400/execution/backup_service.py` and `libObj.so + 0x167ac8` error translator `adds r0, #4; cmp r0, #3; bhi ok`) returns the **byte count read** (`1` for 1-byte `BK4 0x01071489`) on success and negative error codes (`-1..-4`) on failure. Previously `rlcd_hook_backup_read()` checked `rc == 0`, silently dropping every real hit on silicon and QEMU (`E0829`, `E2600016`, `E2600017`). Unicorn had missed it because `test_mod_v2_unicorn.py` mocked `rc = 0`.
   - **Root cause #2 (`ILCE-7C` FW 2.03 live-apply helper):** `FeatureManager::TARGET_SETS_val[+0xc1]` (`viewUnified2.so + 0x27b7d8`) is statically `0x03` and `[+0xad]` (`+0x3f17c0`) is statically `0x02` (body capability flags, not runtime mount-adapter values). Disassembly of `ViewStlrecToInstance` (`0x2833d6`), `ViewFtpSettingTransferToInstance` (`0x1b8bb8`), and `CmnPanelCommonPattern::getPanelDisplayPattern()` (`0x5b3ed2`) proved Sony gates `WithAdapter` vs `NoAdapter` on `CmnViewModelWrpPowerState::isCameraNotBatteryPowered()` (`viewUnified2.so + 0x44a28e` = `0x15a3028f`, returning `0` on Battery/USB and `1` on AC).
   - **Wired `ILCE-7C` FW 2.03 helpers (`reference_layout_ilce7c_203.txt`):** `libbackup.so + 0x1204` (`resume +0x1213`), `isCameraNotBatteryPowered()` `+0x44a28e` (`0x15a3028f`), panel-output getter `+0x473f70` (`0x15a59f71`, raw `dev`: `1` = Rear LCD, `2` = EVF), and `setCameraDispResolutionEEFrameRateNoAdapter` `+0x437664` (`0x15a1d665`). Added `all=` and `orig=` logging for `TARGET_A7C_203` / `RLCD_UNIVERSAL` and added `rc == 1` regression coverage in `mods/rear_lcd_60fps/test_mod_v2_unicorn.py` (which immediately caught the pre-fix `mods/ilce_6400a/RearLcd60fps.mod` before rebuild).
   - **Factory `ILCE-7C` FW 2.03 `Backup.bin` (`artifacts/a7c-203-inputs/setting.tar`):** confirmed `0x01070c8a` (`00=High, 01=Std`), `0x01071489=02` (`High LCD 29.97 fps`), `0x0107148a=01` (`Std LCD 59.94 fps`), `0x0107147d == 0x0107147e == 01`.
   - **Live hardware proof (`Display Quality = High`, Stills `M` mode, universal `RearLcd60fps.mod` `idx=10` `flags=64`):**
     ```
     rear_lcd_60fps on=1 ovr=0x00000001 hits=0x00000001 apply=0x00000001 dev=0x00000001 adp=0x00000000 all=0x00000008 orig=0x00000002
     rear_lcd_60fps on=0 ovr=0x0000000d hits=0x0000000e apply=0x00000002 dev=0x00000001 adp=0x00000000 all=0x000096bf orig=0x00000002
     ```
     13 overrides (`0x0d`) out of 14 hits (`0x0e`), with the 14th hit cleanly restoring stock `0x02` on `OFF` (`apply=1 -> 2`, `dev=1`, `adp=0`, `38,591` total `Backup_read` calls, `orig=0x02`).
   - **Negative controls captured earlier in the same session:**
     - With wrong `TARGET_SETS_val[+0xc1]`: `apply=0x00000000 dev=0x00000001 adp=0x00000003 all=0x0000c649`.
     - With `isCameraNotBatteryPowered()` + pre-fix `rc == 0`: `apply=0x00000001->0x00000002 dev=0x00000001 adp=0x00000000 all=0x000081ae hits=0x00000000`.

2. **`ModsUI` — Streaming `/proc/self/maps` + `BUS1` dynamic OSD discovery (PASS):**
   - **Root cause:** `discover_maps()` previously required hardcoded `0x22AB2000`/`0x22B48000` `/dev/stream` mappings and spun forever when absent (as in Movie/4K mode, where only larger `/dev/stream` pools are mapped), never even locating `shim_slot_addr`.
   - **Fix:** Switched `discover_maps()` to a streaming 512 B stack reader, decoupled `shim_slot_addr` discovery from OSD discovery, subscribed to `MlBusApi` (`BUS1`) `MLV2_RENDER_BEFORE` (prio `100`) to capture up to 2 dynamic `640×480` `rec_fmt == 2` PAs with static `OSD_A_PA`/`OSD_B_PA` fallback, checked full-span `osd_map_alive()`, allowed single- or dual-plane `flush_to_osd()`, cleanly unsubscribed on `OFF`/`thread_exit`, and appended all new fields strictly at the end of `mui_state_t` (`_Static_assert(sizeof(mui_state_t) <= 2048u)`).
   - **Added 3 `--no-reloc` event constants** (`0x1501007f`, `0x1501010f`, `0x1507002f`) to `mods/mods_ui/build_v2_macos.sh` for `ilce_7rm4a` so `RLC1 nlib=1` (`libObj.so` only). All 4 builds pass `mods/mods_ui/test_mod_v2_unicorn.py`.
   - **Live hardware proof (`mods/ilce_7c_203/ModsUI.mod`):**
     ```
     mui ON 00000000
     mui clone 00000355
     mui thread 00000001
     mui shim_ok 0400e800
     mui bus_ok 00000601
     mui maps_ok 0ea75000
     mui dyn_pa 22b48000
     mui enter_tab 0000000e
     mui flush_ok 15754000
     mui OFF 00000001
     ```
     User (`taylptrsn`) visually confirmed the dark card UI rendered on physical Tab 7 in Stills `M` mode (control ergonomics noted as out of scope).

3. **Catalog `device_tested` sync:**
   - Set `device_tested=True` on `eshutter_speed` (`status="verified"`, `E2600001`) and `wifisync` (kept `status="experimental"`, `E2600016`/`E2600017`, `allow_untested=1` + `country=US`).
   - Promoted both `rear_lcd_60fps` and `mods_ui` to `status="verified"`, `device_tested=True` on `BUILTIN_RUNTIME_MODS_ILCE7C_203`.

## 2. Build Artifacts (SHA-256)

| File | SHA-256 |
| :--- | :--- |
| `mods/rear_lcd_60fps/RearLcd60fps.mod` (universal `TGT1`, 6 targets) | `bc088adde8871330b95012e7bc0e420c77f557ec0f9ce54cf55fb3d02011b26c` |
| `mods/ilce_7c_203/RearLcd60fps.mod` | `129226ca02af904072b421b91ed7623320caa39d337b96bb2113480ea70a5092` |
| `mods/ilce_6400a/RearLcd60fps.mod` | `86524dc21936e95d90753c4d9f5aaa3b476ad85755fdba52cee9fb69f9304de8` |
| `mods/mods_ui/ModsUI.mod` (`ilce_6400`) | `2e159a0ab3630826cb4bfff3e09c57fb76e39aa6484c54f87a8fc0c884ad4a5a` |
| `mods/ilce_6400_8257/ModsUI.mod` | `891d98451af3f9a7b6302ab1c049c6cfc02927fa0d13999f22c07eecc4fed491` |
| `mods/ilce_7c_203/ModsUI.mod` | `3e147c3000c32671276b5e2dca2e715955ade9001d456b1ab7756876d7285e74` |
| `mods/ilce_7rm4a/ModsUI.mod` | `9252fc38a60e3d9b5b90a4934a50c5cce4e3abfe19ea4617910936beb1d3aadf` |

## 3. Notes / Follow-Ups
- `ILCE-6400`, `ILCE-6400A`, `ILCE-7M3`, and `ILCE-7RM4A` hardware re-tests of the `RearLcd60fps` `rc >= 0` fix remain untested on physical bodies.
- `ModsUI` control ergonomics on `ILCE-7C` FW 2.03 remain a separate UX follow-up.
- `SilentShutterUnlock` physical hotshoe strobe firing remains hardware-gated (no strobe accessory).
