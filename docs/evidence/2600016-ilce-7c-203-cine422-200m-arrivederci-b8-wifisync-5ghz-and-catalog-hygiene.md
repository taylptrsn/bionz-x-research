# E2600016 — Physical `ILCE-7C` FW 2.03 Proof & Repo-Hygiene Sweep: `Cine422` `mode == 1` `<= 200M`, `Arrivederci` `B6`/`B8`, `WiFiSync` 5 GHz (`allow_untested=1`), Optional Glances, and `CUsbSvc::unregisterGadget` Guard Fix

- **Date:** 2026-12-26
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Status:** `verified-physical` (**`ILCE-7C` FW 2.03 only**; `ILCE-6400` / other bodies untested for these changes)
- **Camera:** Physical Sony `ILCE-7C` FW 2.03 (`ilc8g-astra`, build `8.2.7.6`, `im.elf` `pid=162`, `av-cam.bin` `0c77df57...`)
- **Base commit:** `63a616713` (`origin/main`)
- **Claims:** `C2600016`

## 1. Summary

This session closed the open `ILCE-7C` FW 2.03 proof and catalog-hygiene items while capturing and fixing a real USB-gadget teardown warm reboot discovered during live `WiFiSync` testing:

1. **`Arrivederci.mod` (`ILCE-7C` FW 2.03 `GAMMA` + IMX410 `B6`/`B8` ARRI Classic Q10 matrix):** Built (`2,164 B`, SHA-256 `73e47a5f3849cbf5e331549b5d8882d0c3a190ffc7e279eae51301377b043cc4`), Unicorn-verified (`6/6`), and hardware-verified ON (`gamma=w color=w sabin=n lut3d=n`) and OFF with **100% byte-exact restore** of `GAMMA_PA` (`0x03EBF190`), `B6` (`0x044DFC4A`), and `B8` (`0x044DFC6E`).
2. **`Cine422.mod` (`mode == 1` `4K 10b 422 I` clamp lifted `100M -> <= 200M`):** Updated `mods/cine422/cine422.c` (keeping `mode == 2` at `100M`), added `--target universal` to `mods/cine422/build_macos.sh`, rebuilt universal (`12,508 B`, `7202bcbf...`), `ilce_7c_203` (`8,660 B`, `289006c1...`), and `ilce_6400_8257` (`8,660 B`, `1565dd7f...`), synced `mods/freshness_manifest.json`, and updated `tests/test_cine422_mod.py`. Live `phys-peek` confirmed `cfg=12211` patched `row0` (`0x03EA59A8`) to `M=1, N=1`, `High 4:2:2 (122) L5.1 10-bit`, `0x002E40D1` (`200 Mbps`) and restored `0x00172068` (`M=3, N=15`) on `OFF`. Recorded `C0038.MP4` verified via `mp4_verify` as `1920x1080 | High 4:2:2 L5.1 10-bit 4:2:2 | gop=60 | 4.004s 240f (59.94 fps, const=True) | 100.58 Mbps` (camera Movie File Format was `1080p60`; 4K-dial `200 Mbps` All-Intra `.MP4` clip remains open).
3. **`WiFiSync.mod` 5 GHz (`allow_untested=1`) live bring-up:** On physical `ILCE-7C` FW 2.03 (`boot_id=3552d36e-...` and `7f3d2348-...`), `WiFiSync.mod` (`200,152 B`) brought up the 5 GHz AP on the first try: `body_code 39119`, `camera_profile 2801306516` (`0xa6f88b94`), `shadow_same 0`, `pin_raw_group 7` / `pin_raw_bit 5` (`pin_source 1`), `unknown_watcher_8.2.7.6 39119`, `card_watcher 3`, `folder_files 99`, `listen_fd 91..93`, `chanspec now 36/80 (0xe02a)`, `up ok 36/80`, **`ap_health 15`**, and ISC DHCP listening on `192.168.122.0/24`. (OTA client throughput and clean OFF log verification remain open.)
4. **Optional glances on physical `ILCE-7C` FW 2.03:**
   - `SilentShutterUnlock.mod`: Software unlock verified live (`on=1 inh=0x00000155 gate=w` clearing 341 `DefInh` bits; `on=0 bypass=0x0000000a total=0x000007b8 inh=0x00000000 gate=w` with 10 live `ExcMgr` bypasses out of 1,976 checks and clean restore). Physical hotshoe strobe firing untested.
   - `RearLcd60fps.mod`: Hook installed and removed cleanly across a `playback` round-trip (`ovr=0 hits=0 apply=0 dev=0 adp=0`, zero errors/reboots; `0x01071489` override trigger pending `Display Quality = High`).
   - `ModsUI.mod`: Hot-pushed (`28,808 B`), auto-enabled, and toggled ON/OFF cleanly (visual Tab-7 capture pending physical `MENU` press).
5. **Forensic crash capture & fix (`CUsbSvc::unregisterGadget`):** Switching USB from PC Remote to MSC while `WiFiSync` (`bcmdhd` + `card_watcher`) was active triggered a warm reboot captured live by `prism_link crash-bundle` (`/proc/klog` boot 1):
   - Thread: `/usr/bin/im.elf(UsbControl)` (`pid: 1847`, `cpu: 3`)
   - Preceding kernel line: `[ 4542.975856] usb_otgcore: mode error`
   - Exception: `page translation fault (0x017) at 0x00006510`
   - Registers: `r4=0x299ca468 r5=0x0000650c r6=0x00000000 lr=0x047b6681 pc=0x047b144c`
   - Stack:
     - `CUsbSvc::unregisterGadget(CUsbGadget*) @ /usr/lib/libInfraUsbCmn.so + 0xa44c` (`ldr r3, [r5, #4]`, reading corrupted list head `r5 = [CUsbSvc+0xc0] = 0x0000650c`)
     - `CUsbGadgetSen::receive(unsigned char*, int, unsigned int) @ /usr/lib/libInfraUsbCmn.so + 0xf67d`
   - **Fix landed (both camera & host):**
     - `mods/prism_link/prism_link.c`: `cmd_usb()` scans `/proc/modules` for `bcmdhd ` before MSC switch and fails closed with `ERR_BUSY usb_wifi_active`; `run_usb_apply()` polls `/proc/modules` for `usbg_storage ` (up to 4 s) before spawning `prism_usb_debugd.elf`, failing closed with `ERR_BUSY dbg_no_msc`. Rebuilt `PrismLink.mod` (`32,928 B`, `code_bytes=29,296`, `16,224 B` headroom to 48 KiB, SHA-256 `f7be26f90157d3cc3f0e2dc1cd113ba71ba7e235a597dc4e7350f474f77afcaa`; deployed `AUTO_ON=1` `flags=0x148` `846741e0...` to SD `/MODS/PRISMLNK.MOD`).
     - `tools/research/prism_link.py`: Added `FIRMWARE_ERROR_HINTS` for `usb_wifi_active`/`dbg_no_msc`, `--force` flag on `usb`, and host-side `WiFiSync` active guard via `sess_p.ui_cmd("mods", ...)` + `read_channel(PL_CH_MODS)` (unit-tested in `tests/test_prism_link_mod.py`).
6. **Catalog & README hygiene:** Updated `BUILTIN_RUNTIME_MODS_ILCE7C_203` in `src/a6400/mod_manager/catalog.py`, `tests/test_mod_manager.py`, and the READMEs for `cine422`, `wifisync`, `arrivederci`, `rear_lcd_60fps`, `silent_shutter_unlock`, and `mods_ui`.

## 2. Verification Receipts

| Check | Result |
| :--- | :--- |
| `Arrivederci` Unicorn (`test_mod_v2_unicorn.py`) | `6/6 PASS` (`ON`, `OFF`, repeated `ON`/`OFF`, foreign `B8`/`B6` untouched) |
| `Arrivederci` live `ILCE-7C` FW 2.03 | `on=1 gamma=w color=w sabin=n lut3d=n` (`B6`/`B8` = `1800,-491,-285,-185,1412,-203,2,-321,1343`); `on=0 gamma=w color=w` byte-exact restore to stock (`1229,-50,-155,-17,1060,-19,35,-209,1198`) |
| `Cine422` live `phys-peek` `cfg=12211` | `row0+0x1C=00010001`, `row0+0x20=08000001`, `row0+0x25=7a3302010606`, `row0+0x38=002e40d1` (`200M`), `ch_4k=010201000606`; `OFF` restored `000f0003`, `643301000507`, `00172068` (`100M`) |
| `mp4_verify C0038.MP4` | `1920x1080 (tkhd 1920x1080) \| High 4:2:2 L5.1 10-bit 4:2:2 \| gop=60 \| 4.004s 240f (59.94 fps, const=True) \| 100.58 Mbps` |
| `WiFiSync` live `allow_untested=1` | `shadow_same 0`, `pin_raw_group 7`, `pin_raw_bit 5`, `card_watcher 3`, `folder_files 99`, `listen_fd 91`, `chanspec now 36/80 (0xe02a)`, `up ok 36/80`, `ap_health 15` |
| `SilentUnlock` live | `on=1 inh=0x00000155 gate=w`; `on=0 bypass=0x0000000a total=0x000007b8 inh=0x00000000 gate=w` |
| `RearLcd60fps` live | Clean hook install/remove across `playback` cycle (`ovr=0 hits=0 apply=0 dev=0 adp=0`) |
| `ModsUI` live | Hot-push (`28,808 B`), auto-ON, clean OFF (no errors/reboots) |
| `PrismLink.mod` build & tests | `32,928 B` (`code_bytes=29,296`, `flags=0x140`, `align8`), `test_prism_link_mod` + `test_mod_integrity_ci` `39/39 PASS` |

## 3. Open Follow-Ups

- Record and `mp4_verify` a true **4K** (`3840x2160`) `Cine422` `mode == 1` `200 Mbps` All-Intra `.MP4` clip with Movie File Format set to `XAVC S 4K`.
- Complete `WiFiSync` OTA client throughput measurement and clean `OFF` log capture (plus remove test `/Volumes/Untitled/MODS/wifisync.cfg` from SD after testing).
- Capture `ModsUI` Tab-7 visual screenshot after a physical `MENU` press, and test `RearLcd60fps` with `Display Quality = High` to fire `0x01071489`.
- Test physical hotshoe strobe firing with `SilentShutterUnlock` on `ILCE-7C` FW 2.03.
- Note: Second plain `usb msc --apply` while `WiFiSync` was ON (during first guard test before the `sess_p.mods()` -> `ui_cmd("mods")` fix and before rebooting into the new `PRISMLNK.MOD`) reproduced the same USB drop, confirming the `usb_wifi_active` guard is required even without `--debugger`.
