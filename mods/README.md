# Camera Mods & Installation Guide

> [!WARNING]
> **Active development has moved.** This directory is a frozen pre-split copy retained temporarily for legacy test compatibility.
> Please open mod issues and pull requests in **[`AlphaPrism-dev/prism-mods`](https://github.com/AlphaPrism-dev/prism-mods)** (or **[`AlphaPrism-dev/prism-loader`](https://github.com/AlphaPrism-dev/prism-loader)** for Mod Loader v2 / SDK). See [`CONTRIBUTING.md`](../CONTRIBUTING.md).

Runtime mods for Sony **BIONZ X (`CXD90045`)** cameras load through a guarded RAM-only loader (`Mods` tab 7 in the Sony menu). The loader does not write firmware to flash. Sony can still save settings that a mod changes, as with the Arrivederci color matrix.

> [!TIP]
> **Windows GUI (1-Click Install & ON/OFF Toggles):** Double-click [`scripts/launch_mod_manager.bat`](../scripts/launch_mod_manager.bat) or see **[BIONZ X Mod Manager GUI](../docs/MOD_MANAGER_GUI.md)** to toggle runtime mods & PMCA tweaks ON/OFF, sync SD cards, or build a standalone `.exe` bundle.

> [!IMPORTANT]
> **Target boundary:** Each camera/firmware build uses its own verified loader and `.mod` set—never mix builds across bodies:
> - **`DSC-RX100M7` 1.00, build `29110_03.2021050601`** uses `--target rx100m7` with the model's released Phase B archive. The CLI outputs its menu core for use with the matching platform. [Offline build and qualification](../docs/evidence/mods/rx100m7-phase-b-core.md)
> - **`ILCE-6400` (`2.00` captured layout):** default `mlv2` (`0x05662800` cave) and root mod directories (`mods/menu_touch_full/`, `mods/arri_isp/arrivederci/`, etc.). The official `2.00` updater package differs from captured `ILCE-6400` user-space libraries.
> - **`ILCE-6400A` (`1.01`):** `--target ilce_6400a` `mlv2` (`0x05D76800` cave) and **[`mods/ilce_6400a/`](ilce_6400a/README.md)** (all 11 `SMOD v2` mods verified in Unicorn / live QEMU `ILCE-6400A` `1.01`, [E0679](../docs/evidence/0679-ilce-6400a-mod-loader-v2-and-mods-port.md), [E0680](../docs/evidence/0680-photonbin-6mp-and-mlv2-nested-submenus.md), [E0681](../docs/evidence/0681-ilce-6400a-standalone-sd-boot-and-exfat-reader.md), [E0740](../docs/evidence/0740-rear-lcd-60fps-high-quality-mod.md)). Captured `ILCE-6400A` `1.01` matches `Update_ILCE6400AV101.exe` bit-for-bit.
> - **`ZV-E10` (`2.02`, build `8.2.7.6`):** `--target zv_e10` `mlv2` (`0x05662800` reference cave, relocated for the live layout). Checked offline only: Unicorn on the 2.02 libraries, no camera and no emulator ([E2770](../docs/evidence/2770-zve10-202-mod-loader-v2-target-and-two-hand-resolved-sites.md)). Only 2.02 was checked: on another build the guard writes nothing if the bytes at the three hook sites differ from the 2.02 ones.
> - **`ILCE-7RM4A` (`1.13`, build `39103_07.2026013101`):** `--target ilce_7rm4a` `mlv2` (`0x05662800` reference cave, relocated for the live layout). Its menu code is the `ILCE-6400` one. Run only in QEMU (`sony-a7rm4a`: Mods tab, toggle, action and submenu; SD auto-boot companion on cold boot, with card removal and reinsertion) and Unicorn, not on a camera. No camera-side install path for the companion is qualified ([E0828](../docs/evidence/0828-ilce-7rm4a-one-switch-recipe-and-mod-loader-v2.md)). `ModsTabLook`, `MenuTouchFull`, `RearLcd60fps` and `DcvSoft` build for this target, emulator only: **[`mods/ilce_7rm4a/`](ilce_7rm4a/README.md)** ([E0829](../docs/evidence/0829-ilce-7rm4a-ilce-6400-mods-port-in-qemu.md)).

See the [firmware qualification matrix and replay receipts](../docs/evidence/mods/2026-11-19-firmware-qualification.md) for what was verified on each build.

> [!WARNING]
> **Sony ZV-E10 Support (Direct RAM Injection — Mod Loader Untested):**
> Mod Loader v1 and v2 are **currently untested on the ZV-E10**. Mod Loader v2 has a `--target zv_e10` port for firmware 2.02, checked offline only ([E2770](../docs/evidence/2770-zve10-202-mod-loader-v2-target-and-two-hand-resolved-sites.md)); no install path for this body is qualified. At the moment, `MenuTouchFull` (including Fn menu touch in live preview) is injected directly into `im.elf` volatile DRAM via USB Senser terminal mode. See [`tools/native_camera/zve10/README.md`](../tools/native_camera/zve10/README.md).

---

## Available Mods

| Mod | Format | What it does | Status & Notes |
| :--- | :--- | :--- | :--- |
| **[Fujifilm Film Simulations (`FilmSimulations.mod`) & `FilmPost.mod`](film_sims/README.md)** *(Flagship · by [taylptrsn](https://github.com/taylptrsn))* | `SMOD v2` | 13 Fujifilm & film looks across Photo (`PP Off`) & Movie (`PP Off` + `S-Log3 PP8`) with a HUD-safe Live View ribbon & badge, `KEY_POWER_OFF` stock restore, and companion JPEG grain, halation, Color Chrome & clarity (`FilmPost` Follow mode) | Camera results cover ILCE-6400 `8.2.5.7` with FilmPost Follow ([E0822](../docs/evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)), ILCE-7C 2.03 stills and Movie live view ([E0888](../docs/evidence/0888-ilce-7c-203-automated-filmsims-verification.md)) and ILCE-7M3 4.04 LCC1 stills only ([multi-body results §6](../docs/evidence/notes/2026-12-08-multibody-liro-cc-and-zerotouch-learnings.md#6-remaining-open-items)). See [build and mode limits](film_sims/README.md#supported-targets). |
| **[WiFiSync](wifisync/README.md)** | `SMOD v2` | 5 GHz AP + background `.JPG`/`.ARW` transfer over HTTP `:8765`: Smart Single-Best (RAW+JPG sends only `.ARW`), Range resume, CRC-32, read-only Sony Fsys reads, 3-stage power management | Ten [camera profiles](wifisync/README.md#camera-profiles) include ILCE-7C 2.00 and 2.03. Earlier builds ran on ILCE-6400 `8.2.5.7` and `8.2.6.0` ([E0894](../docs/evidence/0894-wifisync-capture-hook-fires-in-qemu-on-ilce-6400-8260.md)). The [tracked package](wifisync/README.md#install-ram-only) and physical 5 GHz throughput still need camera verification. |
| **[MenuTouchFull (`MTF2`)](menu_touch_full/README.md)** | `SMOD v1` / `SMOD v2` / Direct RAM (`ZV-E10`) | Adds full touch support to Sony's main menu: tab taps, page-dot taps, horizontal swipe paging, 1st-tap select / 2nd-tap open, popup option tap & vertical swipe scroll, outside-tap close | v1 verified on `ILCE-6400` ([E0520](../docs/evidence/0520-mtf2-full-menu-touch-verified-on-a6400.md)); v2 navigation, popup highlights, and dismissal verified in [guest ON/OFF replays](../docs/evidence/mods/2026-11-19-firmware-qualification.md#native-touch-follow-up). **`ZV-E10`**: hardware-verified full main menu + 12-tile Fn menu touch via direct RAM injection ([details](../tools/native_camera/zve10/README.md); *Mod Loader is untested on ZV-E10 at the moment*) |
| **[Arrivederci](arri_isp/arrivederci/README.md)** | `SMOD v1` / `SMOD v2` | ARRI LogC3 Classic tone curve (EC record 31) + fitted Q10 color matrix (entry B8) for Picture Profile **S-Log3 / S-Gamut3.Cine** | **Usable in Modset v2** ([E0555](../docs/evidence/0555-arrivederci-menu-exit-recompute-and-cc8-refill.md), [E0556](../docs/evidence/0556-arrivederci-classic-fitted-matrix.md)). **Turn OFF before power-off** so Sony's backup does not retain the matrix |
| **[SilentShutterUnlock](silent_shutter_unlock/README.md)** | `SMOD v2` | Unlocks Picture Profile (+ sub-items), Picture Effect, Auto HDR/DRO, Multi Frame NR, and Auto/SCN/Panorama exposure modes while **Silent Shooting** is active (`libObj.so` `ExcMgr` + `0xc00d` hook & reversible `libSysDef.so` `DefInh::sm_refTbl` patch) | Physical `ILCE-6400` 2.00 tests covered v5. The [standalone flash result](silent_shutter_unlock/README.md) is a separate report. **Emulator only** for combined v6 (24 unlocked, four preserved). |
| **[RearLcd60fps (`Rear LCD 60fps`)](rear_lcd_60fps/README.md)** | `SMOD v2` | Unlocks **`59.94 fps` (`60 fps`)** Live-View (`EE`) on the rear LCD monitor while keeping **`Display Quality = High`** active for the EVF (`libbackup.so` `Backup_read` RAM override of `BK4 0x01071489` + live `NoAdapter(1)` apply on `ON`/`OFF`; zero `Backup.bin` writes) | Offline & Cortex-A5 Unicorn verified for both `ILCE-6400` (`2.00` captured layout) and `ILCE-6400A` (`1.01`, [`mods/ilce_6400a/RearLcd60fps.mod`](ilce_6400a/RearLcd60fps.mod)) ([E0740](../docs/evidence/0740-rear-lcd-60fps-high-quality-mod.md)); tried once on a real `ILCE-6400` `8.2.5.7` (owner's observation, 2026-12-04, no log collected) |
| **ModsTabLook** | `SMOD v2` | Renders the custom `MODS` tab icon artwork (`E0522`) instead of reusing the 6th tab's ★ icon | Auto-enabled in QEMU mod-dev mode ([E0522](../docs/evidence/0522-mods-tab-icon-and-uxd-image-container.md), [MOD_DEVELOPMENT.md](../emulators/qemu-a6400/MOD_DEVELOPMENT.md)) |
| **[OpenGate v3 (`OpenGate.mod`)](opengate_v3/README.md)** *(by [ivica00](https://github.com/ivica00); ILCE-7C 2.03 / 6K port by [taylptrsn](https://github.com/taylptrsn))* | `SMOD v2` (`SMNU` + `RLC1`) | Unified Path A (stock encoder canvas + live `libmpr.so` `tkhd` 3:2 DAR) Open Gate mod: **`5.1K OpenGate`** (`5063×3376`, zero `S-Ele` stutter) + **`1080p M10`** on `ILCE-6400` (`2.00`), and **Tier C `Open Gate (6K)`** (`6000×4000` NTSC 4K 24p `dy=+624` & `6000×3920` PAL 4K 25p `dy=+528` + `5.1K` + `3/2 DAR`) on `ILCE-7C` FW 2.03 | **Verified on camera** (`ILCE-6400` `8.2.6.0` [E0895](../docs/evidence/0895-a6400-opengate-v3-4k-wrap-and-5k1-fixes.md), [E0898](../docs/evidence/0898-a6400-opengate-4k-camcore-smooth-24p.md); `ILCE-7C` FW 2.03 Tier C 6K [E1300007](../docs/evidence/1300007-ilce-7c-203-tierc-6k-opengate-physical.md)); **Emulator only** (`ILCE-6400` `8.2.5.7` [E0894](../docs/evidence/0894-a6400-opengate-v3-unified-smod-qemu-e2e.md)) |
| **[Prism Link (`PrismLink.mod`)](prism_link/README.md)** *(by [taylptrsn](https://github.com/taylptrsn))* | `SMOD v2` (`TGT1 \| BUS1`) | Promoted developer & agent backplane (`31,432 B`, `7395029d...`): bidirectional PC Remote PTP (`0x9203`/`0x9205`/`0x9207`/`0x9209`), silent `ui_drain` mod control (`MLV2_BUS_CAP_UI_DISPATCH`), active front-buffer HUD, `shot` capture (`--buf`/`--ram`), virtual keypad/wheel, guarded `/dev/mem` `phys-peek` (`E0647`), live USB mode switch + MSC `prism_usb_debugd.elf`, and `.uxc`/`.uxd` `uxc-push` (`tools/research/prism_link.py`, [Quickref](../docs/PRISM_LINK_QUICKREF.md)) | **Verified on camera** (`ILCE-7C` FW 2.03 [E2600003](../docs/evidence/2600003-prism-link-physical-a7c-203.md)–[E2600008](../docs/evidence/2600008-prism-link-audit-hardening-and-physical-a7c-verification.md)); **Emulator only** (`ILCE-6400` `8.2.5.7` [E2600002](../docs/evidence/2600002-prism-link-dev-backplane.md), [E2600004](../docs/evidence/2600004-prism-link-phase2-busv2-and-targets.md)); remaining `TGT1` targets not run on a camera yet |
| **[OpenGate32 & OpenGateSensor](open_gate/README.md)** | `SMOD v2` (`SMNU`) | 3-tier **4K & HD 3:2 Open Gate** Movie recording: **`5.1K True 4K`** default (`5064×3376` `17.1 MP` @ `24p`/`25p` & `4140×2760` `11.4 MP` @ `30p` unbinned `1:1` Bayer with stock `FE <= 3445` → **`3240×2160`**), **`6K Reg01 Full`** (`6000×4000` `24 MP` via `reg 0x0001 = 0x40` + `S-Ele` crash guard), and **`Full-FOV 2K`** (`Mode 10` `1996×1332` `1.00×` FOV), synchronized across `ExlHelper` + `DMM` + `VPI` + `ZIMA DVENC` + `libmpr.so` (`MprLibCore::EncOpen` `.text` + `.rodata`) | Verified in Cortex-A5 Unicorn across real `ILCE-6400` (`2.00` captured) and `ILCE-6400A` (`1.01`) firmware + full-system `sony-a6400` QEMU (`11.1.3`) across all 3 `Sensor Gate` tiers ([E0741](../docs/evidence/0741-open-gate-32-mode10-smod-v2.md)). Physical on-camera clip recording awaits supervised hardware testing |
| **[BitrateBoost](bitrate_boost/README.md)** | `SMOD v2` (`SMNU`) | Raises the XAVC S bitrate by patching Sony's `config_start_param_avc` rows in RAM: HD 24-60p **50 → 100 Mbps** (level 5.1, Sony's own 100M words), 4K 24-30p stock 100 or **150 / 200 / 240 Mbps**, HD slices 4 or 8, GOP stock / short / short without B-frames | `ILCE-6400` `2.00` retail (`8.2.5.7`) only ([`mods/ilce_6400_8257/BitrateBoost.mod`](ilce_6400_8257/BitrateBoost.mod)). Verified in Unicorn with Sony's lookup, start-parameter and open-complete code, and in QEMU through Mod Loader v2 (the emulator's encoder is a stub); not tested on a camera ([receipt](../docs/evidence/external-bitrate-boost-retail-200/README.md)) |
| **[MovieNR (`Movie NR`)](movie_nr/README.md)** | `SMOD v2` | Two options for the two YC NR blocks Sony computes every frame from the NR tuning working copy in RAM (`0x64338B70`, Backup property `0x3002E`): `Movie NR` Off (default) clears the six switches `NR::CalcOnOff` reads (block 1, `CAMNRMOV`); `2nd NR block` Off puts the `CAMNRSTL` block into Sony's own all-off state; OFF restores the words it found; while ON a CamShadow save cannot store them | `ILCE-6400` `2.00` retail (`8.2.5.7`) only ([`mods/ilce_6400_8257/MovieNR.mod`](ilce_6400_8257/MovieNR.mod)). Verified in Unicorn with Sony's on/off code and in QEMU through Mod Loader v2 (computed switches and hardware parameter buffers; the emulator ISP applies no NR); not tested on a camera ([receipt](../docs/evidence/external-movie-nr-retail-200/README.md)) |
| **[DcvSoft (`DCV Soft 50%`)](dcv_soft/README.md)** | `SMOD v2` | Halves the three movie deconvolution (sharpening) kernel tables Sony loads from `/usr/sabin` (`dcv_psf_table_movie*.bin`), rebuilt with the corrected E0678 layout (data at byte 144, 63 symmetric zones) and bind-mounted from tmpfs; OFF detaches the mounts | `ILCE-6400` `2.00` retail (`8.2.5.7`) only ([`mods/ilce_6400_8257/DcvSoft.mod`](ilce_6400_8257/DcvSoft.mod)). Verified in Unicorn (the mod's own code on the retail tables) and in QEMU through Mod Loader v2 (mounts and visible bytes; the emulator never loads these tables); not tested on a camera ([receipt](../docs/evidence/external-dcv-soft-retail-200/README.md)) |
| **[SLog3Ext (`S-Log3 Ext`)](slog3_ext/README.md)** | `SMOD v2` | Continues Sony's S-Log3 curve (EC record 31) above input 4096, where the stock record stays at code 803, with the published S-Log3 formula (816 … 882); every knot below is unchanged; only helps if the sensor/ISP delivers data above that point | `ILCE-6400` `2.00` retail (`8.2.5.7`) only ([`mods/ilce_6400_8257/SLog3Ext.mod`](ilce_6400_8257/SLog3Ext.mod)). Verified in Unicorn (the mod's code and Sony's EC evaluator on the retail image) and in QEMU through Mod Loader v2 with PP8 (all curve copies carry the new codes); not tested on a camera ([receipt](../docs/evidence/external-slog3-ext-retail-200/README.md)) |
| **[Remote Keypad v3 (`kpguard3`)](remote_keypad/README.md)** | ptrace guard (not a `.mod`) | Adds PC Remote (`0x9207`) codes `0xD2F1`–`0xD2FD` so a PTP host can press MENU, Fn, C1, C2, Enter, Play, DISP and the four body arrows and turn the control wheel and dial (signed notches); the codes are advertised in `0x9202`. RAM-only text patch of `libInfraRemote.so` (`install` / `status` / `remove`), power and format excluded | `ILCE-6400` `2.00` retail (`8.2.5.7`) only. **Emulator only:** Unicorn proof of the rewritten function and QEMU PC Remote runs ([E0825](../docs/evidence/0825-qemu-pc-remote-keypad-v3-wheel-dial-disp-c2-and-advertised-codes.md); v2: E0820); never run on a camera. Survives USB reconnects; no reinstall needed |
| **[LVQ+ (`lvqguard`)](liveview_quality/README.md)** | `/dev/mem` data guard (not a `.mod`) | Raises the PC Remote live-view JPEG quality at the stock 1024 × 680: two words of av-cam's live-view JPEG object (ratio 5 → 6, quality-index cap 40 → 80); frames about 165 → 195 KB, finer quantisation. No code loaded, no ptrace (`install` / `status` / `remove`) | `ILCE-6400` `2.00` retail (`8.2.5.7`) only. **Emulator only:** QEMU PC Remote runs ([E0826](../docs/evidence/0826-qemu-pc-remote-live-view-jpeg-producer-and-lvq-plus.md)); never run on a camera. Re-run `install` after every USB connect; 720p/1080p is not possible from this source |
| **[ISO Min SS](iso_min_ss/README.md)** | `SMOD v2` | Enables **ISO AUTO Minimum Shutter Speed** (`1/250s`–`1/25600s` floors via `CheckSetIsoAutoMinShutSpeed` `0x4104`) on Sony ZV-E10 FW 2.02/2.03 & `ILCE-7C` FW 2.03 (`taylptrsn`) | Verified live on ZV-E10; `ILCE-7C` FW 2.03 Unicorn-verified only |

**ILCE-6000 (`CXD90014`, not this loader):** [`a6000/look/`](a6000/look/README.md) is a RAM-only root-shell kit that writes the ILCE-6000 ISP gamma and colour matrix through `/dev/mem`. Gamma and matrix writes are verified on a real ILCE-6000 (firmware 3.21); the other tools are experimental. [`a6000/mods_menu/`](a6000/mods_menu/README.md) adds RAM-only rows to Sony's own Setup menu (page 6). **Look** offers Off / LogC3 / S-Log2 / Black & White / Classic Chrome, using those verified registers. **PhotonBin 6MP** ([`a6000/photon_bin_6mp/`](a6000/photon_bin_6mp/README.md)) is the a6000 port of PhotonBin Option 1: 3008x2008 14-bit binned ARWs. Both were verified on one physical ILCE-6000 3.21 ([receipt](../docs/evidence/external-a6000-mods/README.md)); [docs/a6000/MODS_SURVEY.md](../docs/a6000/MODS_SURVEY.md) explains which other mods apply to the a6000.

**ILCE-5000 (`CXD90014`, not this loader):** [`a5000/mods_menu/`](a5000/mods_menu/README.md) ports the menu part of the a6000 Mods menu to the ILCE-5000 1.10: RAM-only rows on the Application tab, with new pages when there are more than fit (40 rows on 7 pages tried). The rows only keep their own value so far. Emulator only, never run on a camera ([receipt](../docs/evidence/external-a5000-mods/README.md)). [`a5000/sd_boot/`](a5000/sd_boot/README.md) installs Sony init's own LD_PRELOAD autostart (verified end-to-end in the emulator), and [`a5000/mods_loader/`](a5000/mods_loader/README.md) is a preload `.so` that discovers and validates SMOD v2 mods from the card inside `im.elf` at boot and, via an opt-in deferred worker thread, presents them as named toggle rows on the Application tab of Sony's own MENU — switching a row On applies the mod inside `im.elf` (all verified in the emulator). Mod Manager support and the full port plan are in [docs/a5000/SD_LOADER_PORT.md](../docs/a5000/SD_LOADER_PORT.md).

---

### Command items (`SMOD_V2_FLAG_ACTION`)

A mod packed with `pack_mod_v2 --action` appears in the `Mods` tab as a command instead of an ON/OFF switch, like the ZV-E10's "USB Streaming" entry. Pressing it starts the mod, and the menu closes to the shooting screen. The row then reads `Active`, and pressing it again stops the mod. Verified in Unicorn and QEMU only ([E0592](../docs/evidence/0592-mod-loader-command-items-usb-streaming-entry.md)). A UVC streaming mod that uses it does not exist yet.

---

## Option 1: Install & Run in QEMU (No Camera Needed)

You can develop, install, and hot-reload real `SMOD v2` mods inside the emulated `sony-a6400` machine before touching hardware:

1. Follow the setup and launch steps in **[Developing camera mods in QEMU](../emulators/qemu-a6400/MOD_DEVELOPMENT.md)**.
2. On Windows, double-click `a6400_QEMU.bat` (or run `rear_panel.py` in WSL) to boot into mod-development mode.
3. Drop `.mod` files onto the browser panel or watch a build path—the panel stages them via the unchanged guard and hot-reloads them live in the Sony `Mods` menu ([E0577](../docs/evidence/0577-qemu-real-mods-relocation-and-hot-reload.md)).

---

## Option 2: Install on a Physical `ILCE-6400` (RAM-Only)

### Using Mod Loader v2 (`MLCR` / `SMOD v2`, Recommended)

Mod Loader v2 ([design & status](../docs/MOD_LOADER_V2_DESIGN.md)) splits a tiny permanent RAM shim from a replaceable position-independent core (`core.bin`), supports relocatable `SMOD v2` mods without fixed code caves, rescans mods live when opening the `Mods` tab, and can be installed regardless of whether the menu was already opened.

1. **Build the loader & mods (WSL):**
   ```bash
   wsl.exe --exec bash tools/native_camera/mlv2/build_wsl.sh artifacts/tests/mlv2-build
   wsl.exe --exec bash mods/menu_touch_full/build_mtf_v2_wsl.sh artifacts/tests/mtf-v2-build
   wsl.exe --exec bash mods/arri_isp/arrivederci/build_v3_wsl.sh artifacts/tests/arrivederci-v3-build
   ```
2. **Stage `.mod` files:** Copy your built `.mod` files (e.g., `MenuTouchFull.mod`, `Arrivederci.mod`) into `mods/` on your SD card (`E:\mods\`) or push them to `/tmp_bt/mods/` over the [Mass Storage debugger](../docs/NATIVE_USB_DEBUGGER.md).
3. **Install RAM-only via the debugger:**
   Use `tools/research/install_mlv2.py` against a fresh Mass Storage (MSC) boot—the guard freezes `im.elf` threads via `ptrace`, verifies stock hooks and library hashes, installs the shim + core with readback/rollback, and resumes the camera.
4. **Toggle in the camera menu:** Open `MENU` → tab 7 (`Mods`) and press the center button on any listed mod to toggle it `ON` or `OFF`.

### Using Mod Loader v1 (`SMOD v1` / SD-Card Quick Tutorial)

If you are using the legacy `SMOD v1` build ([E0523](../docs/evidence/0523-mod-loader-ok-routing-diagnostics.md)):

1. **Get the touch mod:** Use the tested [`MenuTouchFull.mod`](menu_touch_full/MenuTouchFull.mod) or follow its [rebuild instructions](menu_touch_full/README.md#rebuild).
2. **Copy it to the SD card:** Create a `mods/` folder at the SD card root (`E:\mods\`) and place the `.mod` file inside (the v1 loader scans up to 12 `.mod` files).
3. **Build the v1 loader & guard:**
   ```powershell
   wsl.exe --exec bash tools/native_camera/build_mod_loader_wsl.sh
   ```
   This emits `mod-loader-{check,install,remove}.req` and `native_mod_loader_guard` under `artifacts/hardware/`.
4. **Install RAM-only via the [Mass Storage debugger](../docs/NATIVE_USB_DEBUGGER.md):**
   - After a fresh MSC boot (before opening the camera menu), `push` `native_mod_loader_guard` to `/tmp_bt/native_mod_loader_guard` and `mod-loader-check.req` to `/tmp_bt/mod_loader.req`. Confirm readback for both.
   - Run `chmod 700 /tmp_bt/native_mod_loader_guard` and execute it. Verify it reports both `CHECK_OK` and `THEME_OK`.
   - Push `mod-loader-install.req` to `/tmp_bt/mod_loader.req`, confirm readback, and run the guard again. It reports `INSTALLED` and resumes camera threads.
5. **Toggle & use:** Open `MENU` → tab 7 (`Mods`) and press the center button on `Menu Touch Full` to switch it on or off.
6. **Undo:** Restart the camera to unload the loader and all mods. (Or push `mod-loader-remove.req` during the same boot before the menu is first built.)

---

## Universal Relocation (`--reloc-layout`)

To make a single `SMOD v2` `.mod` binary run across different memory layouts (such as QEMU vs. physical camera, or future `CXD90045` bodies) without recompiling per address:
- Write mod sources against the canonical `ILCE-6400` reference addresses (`tools/native_camera/mlv2/reference_layout_ilce6400.txt`).
- Pack with `--reloc-layout tools/native_camera/mlv2/reference_layout_ilce6400.txt` (use `--no-reloc VALUE` for constants that merely resemble addresses).
- At load time, Mod Loader v2 shifts every relocated literal word and hook target by each library's live runtime base ([E0577](../docs/evidence/0577-qemu-real-mods-relocation-and-hot-reload.md)).

---

## Safety Rules

- **RAM-only, zero flash writes:** Never modify internal flash or boot partitions. Restarting the camera restores stock code.
- **Fail-closed guards:** Both `mlv2_guard` and the v1 guard verify firmware mappings and original hook bytes before patching, refuse on any mismatch, and roll back on error.
- **Arrivederci power-off rule:** Sony saves the color matrix table to `/setting/Backup.bin` on normal power-off. Always toggle **Arrivederci OFF** in the `Mods` tab before powering off the camera ([details](arri_isp/arrivederci/README.md#color-matrix-persistence-reversible-by-design)).
