# Multi-Body 4-Stage LIRO CC & Zero-Touch Calibration Learnings (`ILCE-6400`, `ILCE-7C`, `ILCE-7M3`)

**Date:** 2026-12-08  
**Branch / Commit:** `feat/a7c-filmsim-auto-eval` (`69cbf6918`)  
**Scope:** Engineering learnings, verified memory/USB contracts, failure modes, and exact reproducible workflows from implementing the clean-room MIT 4-stage LIRO CC pipeline (`LCC1`) and 100% zero-touch automated `FilmSimulations.mod` calibration across `ILCE-6400` (`a6400_8257`), `ILCE-7C` (`a7c_203`), and `ILCE-7M3` (`a7m3_404`).

---

## 1. Cross-Body Comparison Table

| Property | `ILCE-6400` (`a6400_8257`, FW 2.00) | `ILCE-7C` (`a7c_203`, FW 2.03) | `ILCE-7M3` (`a7m3_404`, FW 4.04) |
| :--- | :--- | :--- | :--- |
| **USB PC Remote PID** | `054C:0CAA` (WPD) | `054C:0D2A` (`libusb` / WPD) | `054C:0C34` (WPD) |
| **Fast RAM Flash Tool** | `install_mlv2` + `a6400_pc_remote_switch` | `flash_ram_fast --target a7c_203 --auto-pc-remote` | `flash_ram_fast --target ilce_7m3 --auto-pc-remote` |
| **`ml_before_set_root` offset** | `testcmd_base + 0x2960` | `testcmd_base + 0x2960` | `testcmd_base + 0x2960` |
| **PC Remote Eval Trigger** | `auto` (`focus-awbl`) | `auto` (`focus-awbl`) | `auto` -> `arrows` (`57e0779c2`) |
| **`CC_Cap` VTable A (PA)** | `0x04560A68` | `0x0461B64C` | `0x04725618` |
| **`CC_MonLV` VTable B (PA)** | `0x04560A88` | `0x0461B66C` | `0x04725638` |
| **`EC_DIR` (VA)** | `0x64564EC8` | `0x64620A10` | `0x647293A0` |
| **EC Record Format** | `u32[96]` + `exps` | `u32[96]` + `exps` | `u16[109]` (`ec_u16 = 1`) |
| **Free LIRO Tail RAM (SHM / CODE PA)** | `0x04700000` / `0x04704000` | `0x04780000` / `0x04784000` | `0x04860000` / `0x04864000` |
| **Tail RAM Verification** | Live `ro_page` v2 (`0xAAAAAAAA`, `0x046C0000..0x04780000`) | `liro_dump_a.bin` (`0x04660000..0x048C0000`) | Verified (`a7m3_404` descriptor) |
| **Shipped `.mod` Artifact** | `mods/film_sims/FilmSimulations.mod` (universal, `178,076 B`) | `mods/ilce_7c_203/FilmSimulations.mod` (single-target, `102,112 B`) | `mods/ilce_7m3/FilmSimulations.mod` (single-target, `102,112 B`) |
| **Live Hardware Receipts** | True-`LCC1` 100% zero-touch `1m21s` **`PASS (6/6)`** (**`Acros C=0.000`**, `stock_restore=1.823`) | True-`LCC1` Movie suite (`PP Off` `stock_restore=1.78`, `PP8` `5/5` color PASS, **`Acros C=0.000`**) + GUI `PC Remote -> Off` verified (`75fd88abf`) | True-`LCC1` 100% zero-touch `<10s` sweep (`5/5` color PASS, **`Acros C=0.120`**, `u16[109]` `EC_DIR`) |

---

## 2. Architecture & Universal Learnings

### 2.1 Clean-Room MIT 4-Stage LIRO CC Hook (`LCC1`)
- **Structural VTable Signature (`tools/research/cc_vtable_scanner.py`):** Across all three `CXD90045` `av-cam.bin` builds, `CC_MonLV` VTable B has a unique fail-closed signature: `w[4]==w[5]==w[7]==w[21]`, `w[8]==w[9]`, `w[3]==w[19]`, `w[10]==w[18]`, with `CC_Cap` VTable A located exactly `-0x20` bytes before VTable B. The scanner returns exactly 1 unique hit per firmware image (`3/3` unit tests PASS).
- **Syscall-Free Thumb-2 Trampoline (`mods/film_sims/liro_cc/`):** `av-cam.bin` executes in RTOS context with no Linux `svc #0` syscalls. The entire hook (`bionz_cc_hook.c` + `bionz_cc_trampoline.S`) compiles to `1,300 B` of pure Thumb-2 code communicating with `im.elf` exclusively via a 16 KiB ping-pong shared-memory block (`bionz_cc_shm.h`).
- **Four Active Hardware Channels:**
  1. **3x3 Color Matrix (`mat3x3`)** with `MATRIX_MUL` support and per-`coord_out` pre-call stock restore to prevent `M^N` compounding when firmware reuses `coord_out` without rewriting it.
  2. **8-Axis Chroma Vector (`coef8[8]`)** fitted via closed-form 8-sector Q10 solver (`fit_coef8` in `bionz-fit`, `fit_coef8_from_refadr` in `bionz-preset`).
  3. **96-Knot `EC` Gamma (`EC_DIR` redirect)** supporting both `u16[109]` (`a7m3_404`) and `u32[96]` (`a6400_8257`, `a7c_203`) via `ec_sub0`/`ec_sub1`.
  4. **Direct `coord_out` 5x9x9 Hardware 3D LUT (`lut3d_hw[405]`)** bypassing `RefAdr[0]`/`Create3DLUT` packing gates.
- **Clean Restore (`BYPASS`):** Switching a look OFF triggers a 3-frame counted stock restore in the hook so stale look matrices/LUTs never linger in `coord_out`.
- **Single-Target vs. Universal `.mod` Packing:** `mods/film_sims/FilmSimulations.mod` is packed with `--targets a6400,a6400_8257,a7c_203,a7m3_404` (universal), while `mods/ilce_7c_203/FilmSimulations.mod` and `mods/ilce_7m3/FilmSimulations.mod` must be packed with single-target `--targets a7c_203` / `--targets a7m3_404` to stay compact (~102 KiB) and satisfy `TestShippedFullFrameFilmSimulations` (`51/51` Unicorn PASS).

### 2.2 Zero-Touch Option A2 PC Remote Switch + Silent `auto_boot`
- **Do not run `auto_boot` inside `bkup_read_wrapper`:** Calling `ml_before_set_root` during the `Backup.bin` read hook blocks `SDIOConnect(3)` and hangs USB enumeration. `auto_boot` must run on the Sony UI event thread inside `ev_push_wrapper` (`tools/native_camera/usb_pc_remote_stub.S`).
- **Deterministic `reconn` -> `auto_boot` Fallthrough (`e2ad35b78`):** Previously, `b 6f` after `reconn` returned early and waited for a *second* UI event within 3 seconds before running `auto_boot`, making auto-enable non-deterministic on quiet cameras (especially `ILCE-7M3`). Removing `b 6f` lets `reconn` fall directly into `auto_boot` on the first event, every time.
- **Self-Restoring `EventManager::push` Prologue:** Because Option A2 temporarily hooks `EventManager::push`, `FilmSimulations.mod` would skip hooking `EventManager::push` if the A2 trampoline were still present. `ev_push_wrapper` therefore self-restores the original 16-byte stock prologue (`mprotect` + `ldmia`/`stmia` + `cacheflush`) immediately before calling `ml_before_set_root(0, 0)`.
- **ARM/Thumb Alignment Pitfall (`SIGBUS`):** Using `.thumb_func` on the saved-prologue label sets bit 0 (odd address `0x121`), causing `ldmia.w` to raise `SIGBUS`. Always place `orig_ev_push_bytes:` under `.align 2` *without* `.thumb_func`.
- **No Synthetic Stack `Event` Structs (`ca5d0ca1e`):** Trying to synthesize a fake `KEY_MENU` `Event` on the stack crashes `im.elf` because Sony's `Event` class expects a valid vtable and heap allocation. Calling `ml_before_set_root(0, 0)` directly (`rescan(c)` + `AUTO_ON`) avoids synthetic UI events altogether.

### 2.3 Reliable First-Try Calibration Banner & PC Remote Arming
- **Unblock PC Remote Events When `menu_hidden == 1` (`5e23d1220`):** When `FilmSimulations.mod` starts via silent `auto_boot` (no physical `MENU` button press), `s->menu_hidden` starts at `1`. Previously, `if (is_remote_ctrl_event(id) && !s->menu_hidden)` silently dropped `rc_arm` on `ILCE-7M3`. Removing `&& !s->menu_hidden` on `is_remote_ctrl_event(id)` and clearing `s->menu_hidden = 0u` inside `rc_arm` fixes auto-armed PC Remote sweeps across all bodies.
- **Retry `find_osd_maps(s)` on `rc_step` / `rc_prev` (`4a18e1352`):** If `osd_a`/`osd_b` was not yet mapped when `rc_arm` fired, the `"CALIBRATION TEST RUNNING / LOOK X/13"` banner stayed invisible for the entire first run. Adding `if (!s->osd_a && !s->osd_b) find_osd_maps(s);` inside `rc_step` and `rc_prev` guarantees the banner appears and updates on the first try.
- **`SMOD v2` `flags` Header Offset:** In the `SMOD v2` binary header, `flags` (including `AUTO_ON`) lives at byte offset `8`, not `12` (offset `12` is the ASCII mod name).

---

## 3. Per-Body Notes & Verified Commands

### 3.1 `ILCE-6400` (`a6400_8257`, FW 2.00)
- **What we learned:**
  - Live `ro_page` v2 reads (`AGENTS.md` compliant, bounded single-page `O_RDONLY | O_SYNC` with `SIGBUS` guard) confirmed `0xAAAAAAAA` free LIRO tail RAM across `0x046C0000..0x04780000`, placing `SHM = 0x04700000` and `CODE = 0x04704000` with safe guard margins on both sides.
  - Standalone `liro_cc_ctl_a6400` achieved exact `0.00` monochrome (`|R-G|=0.00`, `|G-B|=0.00`, `|R-B|=0.00`, `artifacts/tests/liro_cc/a6400_acros_live.jpg`).
  - Full zero-touch flow (`install_mlv2` -> `a6400_pc_remote_switch` -> `filmsim_auto_eval`) completes in **1m29s** with 0 camera touches and `5/5` color invariants PASS (`artifacts/tests/a6400_suite_zerotouch_final5/movie_ppoff/report.md`).
- **Standard zero-touch command sequence:**
  ```powershell
  # 1. Stage FilmSimulations.mod (AUTO_ON) and install mlv2 + switch to PC Remote
  # (Use mlv2_guard_arm install via camera_debugger with pmca.apk stub, then:)
  python -m tools.research.a6400_pc_remote_switch
  # 2. Run automated 13-look evaluation sweep
  python -m tools.research.filmsim_auto_eval suite --target a6400 --iso 800 --shutter 1/50 --fnumber 4.0 --wb 5500K --backend wpd
  ```

### 3.2 `ILCE-7C` (`a7c_203`, FW 2.03)
- **What we learned:**
  - `liro_dump_a.bin` confirmed free LIRO tail RAM across `0x04660000..0x048C0000`, placing `SHM = 0x04780000` and `CODE = 0x04784000`.
  - Standalone `liro_cc_ctl_a7c` achieved exact `0.00` monochrome live (`artifacts/tests/liro_cc/a7c_acros_live.jpg`).
  - `SET_FILE2` rejects single packets `>= 93 KiB` (`0x1000001c`); `flash_ram_fast` uses a slim `MLV2.TAR` (`guard + mlv2.req + core.bin` + single mod) and rebuilt `libJit.so` (`32,072 B`) with `MLV2_AUTO_BOOT_OFF = 0x2960u` and deterministic `reconn -> auto_boot` fallthrough.
- **Standard zero-touch command sequence:**
  ```powershell
  python -m tools.native_camera.mlv2.flash_ram_fast --target a7c_203 --mod mods/ilce_7c_203/FilmSimulations.mod --auto-pc-remote
  python -m tools.research.filmsim_auto_eval suite --target a7c_203 --backend libusb
  ```

### 3.3 `ILCE-7M3` (`a7m3_404`, FW 4.04)
- **What we learned:**
  - **PC Remote PID is `054C:0C34`** (added to `ptp_liveview_client.py` and `flash_ram_fast.py`).
  - **Trigger protocol:** `ILCE-7M3` requires `--trigger arrows` (not `focus-awbl`); `filmsim_auto_eval.py` now defaults `--trigger auto` to `arrows` for `a7m3`/`ilce_7m3`/`a7m3_404` (`57e0779c2`).
  - **Avoiding extra Senser reboots during flashing (`4c1eda00f`):** Polling immediately after injecting `guard` caused a premature Senser USB reconnect and stuck media-screen delays. Waiting `2.5 s` in `flash_ram_fast.py` after guard install eliminates the extra reboot cycle.
  - **EC Record Format:** `a7m3_404` uses `u16[109]` EC records (`ec_u16 = 1`), unlike `a6400_8257`/`a7c_203` (`u32[96]`).
  - **100% Zero-Touch Live Receipt (`artifacts/tests/a7m3_stills_lcc1_zerotouch4/report.md`):** End-to-end flash + PC Remote switch + silent `auto_boot` + 13-look `LCC1` sweep completed in **53 seconds** with 0 camera touches and `5/5` color-science invariants PASS (`acros_neutrality = 0.264 <= 2.0`, `velvia = 6.234 > classic_chrome = 3.840`, `velvia > eterna = 3.906`, `warm/cool R/B = 1.1032 > 1.0124`, `all_looks_distinct = 3.022 >= 1.5 dE76`). Note: lock ISO manually (or disable Auto-ISO) when checking `stock_restore <= 2.2 dE76`, as Auto-ISO shifted `L*` by `+2.0` (`35.86 -> 37.87`) even though chroma restored cleanly (`5.01 -> 5.17`).
- **Standard zero-touch command sequence:**
  ```powershell
  python -m tools.native_camera.mlv2.flash_ram_fast --target ilce_7m3 --mod mods/ilce_7m3/FilmSimulations.mod --auto-pc-remote
  python -m tools.research.filmsim_auto_eval run --mode stills --target a7m3 --backend wpd --out-dir artifacts/tests/a7m3_stills_lcc1
  ```

---

## 4. Automated Test Flow Setup & Operational Learnings (`flash_ram_fast` + `usb_pc_remote` + `filmsim_auto_eval`)

### 4.1 Single-Cable Lockstep Architecture
- **Why PTP Live View (`GetObject 0xFFFFC002`) beats UVC / OSD scraping:** Sony's `640x480` RGBA4444 OSD plane (`VPH ch53`) is completely separate from the clean Live View / UVC video stream (`VPH ch51`), and UVC `USB Streaming` is Movie-dial only. Using stock `PC Remote` PTP (`ptp_liveview_client.py` + `filmsim_auto_eval.py`) works in **both Stills and Movie** modes over a single USB cable with deterministic host-driven lockstep (`trigger look -> settle 0.45 s -> capture JPEG -> compute Lab/chroma/dE76`).
- **Windows WPD vs. `libusb` backends:**
  - `ILCE-6400` (`054C:0CAA`) and `ILCE-7M3` (`054C:0C34`) work cleanly with `--backend wpd` on stock Windows drivers (no Zadig/WinUSB driver swap needed).
  - `ILCE-7C` (`054C:0D2A` / `054C:0D2B`) runs cleanly with `--backend libusb`.
  - Every body has its own PC Remote PID (`0C37`, `0D2A`/`0D2B`, `0C34`), which must be registered in both `tools/research/ptp_liveview_client.py` and `tools/research/flash_ram_fast.py`.

### 4.2 Zero-Touch Flash -> PC Remote Handoff
- **RAM-only USB mode switch (Option A2):** Rather than modifying persistent USB settings in `/setting/Backup.*`, `usb_pc_remote_stub.S` intercepts `Backup.bin` reads in RAM (`bkup_read_wrapper`) to present PC Remote mode to `im.elf` and triggers a clean USB reconnect. Power-cycling returns the camera to stock Mass Storage mode with zero flash wear.
- **Slim `MLV2.TAR` + `2.5 s` guard settle:**
  - Pack only `guard + mlv2.req + core.bin` plus the single `.mod` under test (~100 KiB) so Senser flashing completes in seconds and never hits the `ILCE-7C` 93 KiB `SET_FILE2` packet limit.
  - Waiting `2.5 s` after `guard` injection (`4c1eda00f`) avoids racing the camera's internal guard init, eliminating extra Senser USB reconnects and stuck "media" screens.
- **Silent `auto_boot` + Hook Handoff:**
  - `auto_boot` runs on the UI event thread (`ev_push_wrapper`), falls through directly after `reconn` (`e2ad35b78`), self-restores `EventManager::push`'s 16-byte stock prologue (`mprotect` + `ldmia`/`stmia` + `cacheflush`), and calls `ml_before_set_root(0, 0)` (`rescan` + `AUTO_ON`).
  - Because `EventManager::push` is restored before `FilmSimulations.mod` loads, the mod's own `EventManager::push` hook installs cleanly without colliding with Option A2.

### 4.3 Per-Body Lockstep Triggers & Live Calibration Banner
- **Trigger protocol differs by body:**
  - `ILCE-6400` and `ILCE-7C` use `focus-awbl` PTP control codes to drive `rc_arm` / `rc_step` / `rc_prev`.
  - `ILCE-7M3` uses `arrows` (PTP directional key events); `filmsim_auto_eval.py` now maps `--trigger auto` -> `arrows` automatically for `a7m3`/`ilce_7m3`/`a7m3_404` (`57e0779c2`).
- **Two subtle bugs that broke hands-off runs until fixed:**
  1. **Hidden-menu drop (`5e23d1220`):** Under silent `auto_boot`, `s->menu_hidden` starts at `1`. Gating `is_remote_ctrl_event(id)` on `!s->menu_hidden` silently ignored `rc_arm`. Unblocking `is_remote_ctrl_event` and clearing `s->menu_hidden = 0u` inside `rc_arm` fixed hands-off arming.
  2. **Invisible first-run banner (`4a18e1352`):** If `osd_a`/`osd_b` were not yet mapped at `rc_arm`, the `"CALIBRATION TEST RUNNING / LOOK X/13"` banner stayed blank for the entire sweep. Retrying `find_osd_maps(s)` inside `rc_step`/`rc_prev` guarantees first-try banner visibility.

### 4.4 Exposure Hygiene & Invariant Interpretation
- **Lock manual exposure & WB for strict `6/6` passes:** Using `--allow-auto-iso` is useful for fast smoke tests, but Auto-ISO can drift `L*` by `~2.0` between `Stock` (slot 00) and `Stock_Restore` (slot 14), tripping `stock_restore <= 2.2 dE76` even when chroma restores cleanly (`5.01 -> 5.17` on `a7m3`). For formal verification, lock manual exposure (`--iso`, `--shutter`, `--fnumber`, `--wb`).
- **Reference-free invariants catch pipeline regressions reliably:** Aim the camera at any moderately colorful static scene (so Stock chroma is `>= 4–5`) and verify all 5 color-science checks: `acros_neutrality <= 2.0`, `velvia > classic_chrome`, `velvia > eterna`, `warm_gt_cool_rb` (`Gold 200 > Vision3 800T`), and `all_looks_distinct_from_stock >= 1.5 dE76`.
- **Mandatory offline pre-gates before touching hardware:**
  ```powershell
  python -m unittest mods.film_sims.live_picker.test_mod_v2_unicorn -q   # 51/51 PASS
  python -m unittest mods.film_sims.liro_cc.test_liro_cc_unicorn -q       # 2/2 PASS
  python -m unittest tests.test_cc_vtable_scanner -q                      # 3/3 PASS
  ```


### 4.5 Remote Control, Auto-Enable, Color Profile, Exposure & WB Mechanics

#### A. Remotely Auto-Enabling Mods Without Touching `MENU`
1. **`SMOD v2` `AUTO_ON` Flag (Byte Offset `8`):** Setting `AUTO_ON` in the `.mod` header (`flags` at offset `8`, not `12`) tells `mlv2` (`core.bin`) to enable the mod automatically during `rescan(c)` without waiting for a user toggle in `MENU -> Mods`.
2. **RAM-Only USB Switch (`usb_pc_remote_stub.S`, Option A2):**
   - `bkup_read_wrapper` intercepts `Backup.bin` reads in RAM so `im.elf` switches to `PC Remote` mode without writing `/setting/Backup.*` flash.
   - `ev_push_wrapper` runs on Sony's UI event thread, triggers `reconn` (`SDIOConnect` USB re-enumeration), falls directly through into `auto_boot` (`e2ad35b78`), restores `EventManager::push`'s original 16-byte stock prologue (`mprotect` + `ldmia`/`stmia` + `cacheflush` from `.align 2` `orig_ev_push_bytes`), and calls `ml_before_set_root(0, 0)` (`testcmd_base + 0x2960` on all three bodies).
   - `core_before_set_root(0, 0)` executes `rescan(c)` and activates every `AUTO_ON` mod (`FilmSimulations.mod`), which then hooks the freshly restored `EventManager::push` cleanly.

#### B. Remote Device Control via Stock Sony PTP (`0x9209` / `0x9205` / `0x9207`)
All live camera inspection and control runs through `tools/research/sony_ptp_controls.py` and `tools/research/filmsim_auto_eval.py`:
- **Read all properties & capabilities:** `0x9209` (`GetAllDevicePropData`) returns each property's `current` value, `enabled` (writable) flag, `datatype`, and supported `values[]` enum. Every write is followed by a `0x9209` readback loop (fail-closed if the camera rejects or ignores a change due to dial/lens constraints).
- **Write strategy (`_set_prop_with_readback`):**
  1. First try direct set via **`0x9205` (`SetControlDeviceA`)** with the property's exact wire datatype.
  2. If the body advertises `form=0` (empty `values[]`, e.g., `ILCE-7C` ISO `0xD21E`) or ignores `0x9205`, fall back to signed ±1 stepping via **`0x9207` (`SetControlDeviceB`, `<b` payload `+1`/`-1`)**, polling `0x9209` after each step until `current` reaches the target.
- **Snapshot & Clean Restore (`auto_lock_camera_controls` / `restore_camera_controls`):** Before any sweep, the runner snapshots the original values of ISO, White Balance, Color Temp, Shutter, Aperture, Focus Mode, and Picture Profile, and restores them at exit (including stepping back the exact `iso_steps` count on `form=0` bodies).

#### C. Color Profile, Exposure, White Balance, Focus & Capture Codes

| Control | PTP Property / Code | Opcode & Encoding | How `filmsim_auto_eval.py` Uses It |
| :--- | :--- | :--- | :--- |
| **Picture Profile (Color Profile)** | `0xD23F` (`SONY_PROP_PICTURE_PROFILE`) | `0x9205`, `UINT8` (`0` = PP Off, `1..10` = PP1..PP10) | Switches touchlessly between `0` (`movie-ppoff`) and `8` (`movie-pp8` / S-Log3), polls `0x9209` until confirmed, then sleeps `0.8 s` for ISP pipeline reconfiguration; restores `prev_pp` on exit. |
| **ISO** | `0xD21E` (`SONY_PROP_ISO`) | `0x9205` `UINT32` (`0xFFFFFF` = Auto) or `0x9207` `±1` step | If `current == 0xFFFFFF`, auto-locks to `--iso` (default `400` or `800`). On `form=0` bodies (`a7c_203`), steps via `0x9207` and records `iso_steps` to restore `Auto` cleanly. |
| **White Balance & Kelvin** | `0x5005` (`WhiteBalance`), `0xD20F` (`ColorTemp`) | `0x9205`, `UINT16` (`2`=Auto, `4`=Daylight, `0x8012`=ColorTemp; `0xD20F`=Kelvin e.g. `5500`) | If `0x5005 == 2` (Auto WB), locks to Daylight (`4`) or explicit `--wb` (`5500K` sets `0x5005=0x8012` then `0xD20F=5500`), saving original WB (`2`) even on readback timeout so `restore_camera_controls` always restores Auto WB. |
| **Shutter Speed** | `0xD20D` (`ShutterSpeed`) | `0x9205` `UINT32` `(num << 16) | den` (e.g. `1/50` = `0x00010032`) or `0x9207` `±1` step | Locked via `--shutter` (e.g. `1/50`) and restored via `_step_prop_to_target` after the sweep. |
| **Aperture (F-Number)** | `0x5007` (`FNumber`) | `0x9205` `UINT16` (`f * 100`, e.g. `400` = `f/4.0`) or `0x9207` `±1` step | Locked via `--fnumber` and restored on exit. |
| **Exposure Bias (EV)** | `0x5010` (`ExposureBiasCompensation`) | `0x9205` / `0x9207`, `INT16` (`EV * 1000` millistops) | Read/checked via `sony_ptp_controls.py`. |
| **Mode Dial Detection** | `0x500E` (`ExposureProgramMode`) | Read-only via `0x9209` (`1..7` / `0x8000..0x804F` = Stills; `0x8050..0x805F` = Movie) | Pre-flight guard rejects `--mode stills` vs `--mode movie-*` dial mismatches before sweeping. |
| **Focus Mode** | `0x500A` (`FocusMode`) | `0x9205` / `0x9207`, `UINT16` (`1` = MF) | Auto-switches to MF (`1`) before sweeping so AF hunting never alters framing or stalls shutter release; restores original AF mode on exit. |
| **Live View Frame** | Object `0xFFFFC002` | `GetObject` (`0x1009`) | Captures clean ISP-rendered Live View JPEG per look (`1024x680` on `a6400`). |
| **Still Shutter & Full-Res Capture** | `0xD2C1` (S1), `0xD2C2` (S2), `0xD215` (`ObjectInMemory`), `0xFFFFC001` | `0x9207` (`<H` press=`2`, release=`1`), then `GetObjectInfo` + chunked `GetPartialObject` (`0xFFFFC001`) | Fires half-press S1 + full-press S2, waits for `0xD215` `0x8001` object-ready, and pulls the full-resolution JPEG/ARW in chunks (with retry on `0x2009`). |
| **Movie Record Toggle** | `0xD2C8` (`MovieRec`) | `0x9207`, `<H` press=`2`, release=`1` | Fails closed if `0xD2C8` is not advertised/enabled in the current dial mode. |

#### D. Remote Look-Cycling Commands (`FilmSimulations.mod` PC Remote Lockstep)
All look-stepping commands use 2-byte `0x9207` (`SetControlDeviceB`) payloads (`E0820` payload safety) and are intercepted in `FilmSimulations.mod`'s `EventManager::push` hook:
- **`focus-awbl` trigger (`ILCE-6400`, `ILCE-7C` — popup-free):**
  - `0xD2D7` (`KEY_REMOTE_STEP_FOCUS_NEAR`, press `2` / release `1`) -> arm / knock / reset to Stock (`slot 00`).
  - `0xD2D8` (`KEY_REMOTE_STEP_FOCUS_FAR`) or `0xD2D9` (`KEY_REMOTE_AWBL`, press `2` / release `1`) -> step next look (`+1`).
  - `0xD2C9` (`KEY_REMOTE_FEL`, press `2` / release `1`) -> alternate knock / Stock reset.
- **`arrows` trigger (`ILCE-7M3` default via `--trigger auto`):**
  - `0xD2CD` (`KEY_REMOTE_UP`, `val=1`) -> arm / knock / reset to Stock (`slot 00`).
  - `0xD2D0` (`KEY_REMOTE_RIGHT`, `val=1`) -> step next look (`+1`).
  - `0xD2CF` (`KEY_REMOTE_LEFT`, `val=1`) -> step previous look (`-1`).
  - `0xD2CE` (`KEY_REMOTE_DOWN`, `val=1`) -> disarm + Stock restore (`BYPASS`).

---

## 5. Pitfalls & Fixes Quick Reference

| Symptom | Root Cause | Fix (Commit) |
| :--- | :--- | :--- |
| Camera hangs on USB Connecting screen during `auto_boot` | Calling `ml_before_set_root` inside `bkup_read_wrapper` blocked `SDIOConnect(3)` | Move `auto_boot` to `ev_push_wrapper` (UI event thread) (`1d739df7d`) |
| `SIGBUS` when restoring `EventManager::push` prologue | `.thumb_func` set bit 0 on `adr` target (`0x121`), faulting `ldmia.w` | Use non-`.thumb_func` `.align 2` label `orig_ev_push_bytes:` (`1d739df7d`) |
| `FilmSimulations.mod` not active after PC Remote switch | `b 6f` after `reconn` needed a 2nd UI event within 3 s | Remove `b 6f` so `reconn` falls through directly into `auto_boot` (`e2ad35b78`) |
| PC Remote `rc_arm` ignored after silent `auto_boot` on `a7m3` | `s->menu_hidden == 1` blocked `is_remote_ctrl_event(id)` | Drop `&& !s->menu_hidden` on `is_remote_ctrl_event` and clear `s->menu_hidden = 0u` in `rc_arm` (`5e23d1220`) |
| Calibration banner missing on first sweep | `osd_a`/`osd_b` were `NULL` at `rc_arm` and never retried | Retry `find_osd_maps(s)` in `rc_step`/`rc_prev` (`4a18e1352`) |
| Extra Senser reboots / stuck media screen while flashing | Immediate reconnect poll raced `guard` installation | Sleep `2.5 s` after guard install in `flash_ram_fast.py` (`4c1eda00f`) |
| `AUTO_ON` flag ignored in patched `.mod` | Patched offset `12` (ASCII name) instead of offset `8` (`flags`) | Patch `SMOD v2` `flags` at byte offset `8` |
| `TestShippedFullFrameFilmSimulations` fails on repacked `.mod` | Universal `--targets` packed into `mods/ilce_7c_203/` or `mods/ilce_7m3/` | Pack single-target `.mod` for `ilce_7c_203` (`a7c_203`) and `ilce_7m3` (`a7m3_404`); universal for `mods/film_sims/` (`f702561e3`) |
| Cannot turn PC Remote Off / switch USB Connection in camera GUI after `--auto-pc-remote` | `bkup_read_wrapper` kept overriding `0x0107001F`/`0x01071C92`/`0x01071C93` forever while `/tmp_bt/mlv2/usb_pc_remote` existed | Hook `BackupManager::Bkup_Write` GOT in `viewUnified2.so` + `libObj.so` (verifying shared 8-byte `libObj` prologue to avoid lazy-PLT mismatch); `bkup_write_wrapper` unlinks `/tmp_bt/mlv2/usb_pc_remote` (`75fd88abf`, live-verified on `a7c_203`) |
| `LCC1` silently omitted from all repacked `.mod` files (`lcc_installed` never logged) | `build_live_template_*.sh` & `emit_live_template_assets.py` did not export `liro_cc_magic`/`liro_cc_targets`/`liro_coef8` into `film_sim_live_template.json` | Export all 3 fields in template build scripts, rebuild skeleton + `bionz-cli`, and log `lcc_err` on install refusal (`3987fe20e`) |
| `Movie PP8` (`S-Log3`) applied `EC` gamma but left chroma stock on `a7c_203` | `LIVE_PIPE_PP8` did not call `lcc_publish_slot` / `lcc_set_bypass` | Wire `lcc_publish_slot(LP->b8[p])` + `lcc_set_bypass` into `LIVE_PIPE_PP8` (`3987fe20e`; live `Acros C = 0.000`, `5/5` color PASS) |
| `LCC1` `lut3d_hw` / `coef8` scrambled chroma (`ETERNA`/`Pro Neg` desaturated in `PP Off`) | Raw signed `RefAdr` `int8` deltas packed as 7-bit unsigned into `lut3d_hw`, and small `RefAdr`-derived `coef8` near `0` overwrote Sony stock `coef8` | Keep `coord_out->lut_ptr` driven by Sony `Create3DLUT` (`write_refadr`) and stock `coef8` untouched until exact HW word packing & stock `coef8` scale are calibrated (`dc667fb73`, `9cf30fea3`) |
| `libusb` `[Errno 32] Pipe error` between `suite` legs & during `set_picture_profile` | Back-to-back `CloseSession -> OpenSession` without settle, and bare `settings.refresh()` / `0x9205` without `drain_events` + `clear_halt` retry | Add `0.8 s` `libusb` post-close settle in `ptp_cli._close_ptp` (`7f62e2438`) and `_refresh_settings_safe` + `set_picture_profile` retry (`3987fe20e`, `686f19768`, `30dd74c3a`) |
| Extra Mass Storage flashes / "Check the connected device" during Senser flash | `48 KiB` chunk stalls + `2.5 s` guard wait triggered eager `auth.stop()` reconnects, and `sess.close()` bounced through MSC before A2 armed | Use `32 KiB` chunks + `50 ms` pacing + `4.5 s` guard wait + 2x same-session `clear_pipes()` (`bd9b6feda`), and pre-arm `install-a2` + `usb_pc_remote` before `sess.close()` (`a96372cf7`) |

---

## 6. Remaining Open Items

1. **All 3 primary bodies live-verified on true-`LCC1` (`9cf30fea3`):** `ILCE-6400` **`PASS (6/6)`** (`Acros C=0.000`, `stock_restore=1.823`, `artifacts/tests/a6400_suite_true_lcc1_1/`), `ILCE-7C` Movie `PP Off` + `PP8` (`Acros C=0.000`, `5/5` color PASS, `artifacts/tests/a7c_suite_lcc1_6of6/`), and `ILCE-7M3` Stills (`Acros C=0.120`, `5/5` color PASS, `<10s` sweep, `artifacts/tests/a7m3_stills_true_lcc1_2/`).
2. **Calibrate `coord_out` `Create3DLUT` word packing & stock `coef8` scale:** Dump live stock `coord_out+0x36` (`coef8[8]`) and `Create3DLUT` output (`405 x u32`) before re-enabling `BIONZ_CC_CH_COEF8` and `BIONZ_CC_CH_LUT3D` in `lcc_publish_slot`.
2. **Custom `exps[9]` knot optimizer & `bionz-cli preset-eval`:** Extend `bionz-fit` to jointly optimize `exps[9]` alongside `coef8[8]` and benchmark before/after ΔE2000 on `.ARW` captures.
3. **`a7m3_404` Movie CC entry:** Map the Movie CC dispatch on `a7m3_404` so Movie mode also routes through `LCC1` (closing `E0867`'s movie gap).
4. **Phase 4 scaling:** Run `tools/research/cc_vtable_scanner.py` across remaining `CXD90045` bodies (`zv-e10`, `a6100`, `a6600`, `a7rm3a`, `a7rm4a`, `rx100m7`).
