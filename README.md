# Sony BIONZ X Mods & Camera Emulator

Reversible mods for Sony **BIONZ X** cameras (a6400, a6400A, a6100, ZV-E10), and emulators
that boot the real camera firmware on a PC. Every claim below links to a dated evidence record.

**[Install mods](#install-in-5-minutes)** · **[What works](#what-works-today)** · **[Is it safe?](#is-it-safe-how-do-i-undo-it)** · **[Help us test](#help-us-test)** · **[Developers](docs/DEVELOPERS.md)** · **[All docs](docs/INDEX.md)**

---

## What works today

Status labels ([definitions](docs/STATUS_LABELS.md)): **Verified on camera** · **Emulator only** (Unicorn/QEMU) · **Not run on a camera yet**.

| Mod | What it does | Status |
| :--- | :--- | :--- |
| **[Fujifilm Film Simulations & FilmPost](mods/film_sims/README.md)** *(Flagship · by [taylptrsn](https://github.com/taylptrsn))* | 13 Fujifilm & film looks across Photo & Movie (`PP Off` + `S-Log3 PP8`) with Live View ribbon, plus companion in-camera JPEG grain, halation & Color Chrome (`FilmPost`), built in [BIONZ Look Lab](docs/BIONZ_LOOK_LAB.md) | **Verified on camera (device tested):** `ILCE-6400` 2.00 (`8.2.5.7` — all 13 looks, `KEY_POWER_OFF` auto-restore, `FilmPost` Follow mode, and Movie `PP8`; [E0822](docs/evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md), [E0823](docs/evidence/0823-a6400-8257-physical-hardware-movie-film-sims.md)); **Emulator only:** `ILCE-6400` `8.2.6.0` ([E9316](docs/evidence/9316-m4-filmsims-round4-hardening-and-qemu-follow-ipc.md)), `ILCE-7C` 2.03 & `ILCE-7M3` 4.04 ([E0833](docs/evidence/0833-a7c-203-and-a7m3-404-filmsim-filmpost-and-video-mod-ports.md), [E0840](docs/evidence/0840-a7c-203-a7m3-404-lvm2-filmsim-and-movienr-packages.md)) |
| [MenuTouchFull](mods/menu_touch_full/README.md) | Tap tabs, swipe pages and use dropdowns in Sony's menu with the touchscreen | **Verified on camera:** `ILCE-6400` ([E0520](docs/evidence/0520-mtf2-full-menu-touch-verified-on-a6400.md)), `ZV-E10` by direct RAM injection ([guide](tools/native_camera/zve10/README.md)) |
| [SilentShutterUnlock](mods/silent_shutter_unlock/README.md) | Picture Profile, Picture Effect, Auto HDR/DRO, Multi Frame NR and Auto/SCN while **Silent Shooting** is on | **Verified on camera:** `ILCE-6400` 2.00, RAM-only |
| [Arrivederci](mods/arri_isp/arrivederci/README.md) | ARRI LogC3 Classic tone curve and fitted color matrix for PP S-Log3 / S-Gamut3.Cine | **Verified on camera:** `ILCE-6400` RAM stage ([E0556](docs/evidence/0556-arrivederci-classic-fitted-matrix.md)). **Turn it OFF before power-off** (see below) |
| PhotonBin 6MP | 6 MP low-light 16-bit `.ARW` with high conversion gain | **Verified on camera:** `ILCE-6100` ([E9104](docs/evidence/9104-a6100-photonbin-6mp-port.md)); **Emulator only** on `ILCE-6400A` ([E0680](docs/evidence/0680-photonbin-6mp-and-mlv2-nested-submenus.md)) |
| [Rear LCD 60 fps](docs/evidence/0740-rear-lcd-60fps-high-quality-mod.md) | 59.94 fps live view on the rear LCD with Display Quality High | **Emulator only** ([E0740](docs/evidence/0740-rear-lcd-60fps-high-quality-mod.md)); tried once on a real `ILCE-6400` `8.2.5.7` (owner's observation, 2026-12-04, no log collected, so not Verified on camera) |
| [Remote Keypad](mods/remote_keypad/README.md) | Press MENU, Fn, C1, Enter, Play and the four arrows from a computer over PC Remote (PTP) | **Emulator only** (QEMU, [E0820](docs/evidence/0820-qemu-pc-remote-0x9207-controls-and-remote-keypad.md)); never run on a camera |
| [WiFiSync](mods/wifisync/README.md) | Background `.JPG`/`.ARW` transfer over 5 GHz Wi-Fi | **Not run on a camera yet:** camera half verified offline ([E0698](docs/evidence/0698-wifisync-camera-side-mod.md)); the 5 GHz AP gate is open |
| [Open Gate 3:2](mods/open_gate/README.md) | Full-sensor 3:2 movie recording | **Emulator only:** Unicorn + QEMU ([E0741](docs/evidence/0741-open-gate-32-mode10-smod-v2.md)). Live RAM tests on `ILCE-6400` restore cleanly but no 3:2 clip is recorded yet ([E0752](docs/evidence/0752-a6400-open-gate-a12-to-a19-dual-pipe-live.md)). Guarded [test kit](mods/opengate_a1/kit/README.md) ran once on `ILCE-6400`: OpenGateA1 applies and restores cleanly but the **output stays 16:9** and its MP4 hooks are not on the recording path ([E0757](docs/evidence/0757-opengate-a1-captured-libmpr-hooks-and-fast-loop-kit.md)) |

More mods, formats and per-build notes: [mods/README.md](mods/README.md).

### Cameras

| Camera | Level |
| :--- | :--- |
| `ILCE-6400` | Mods and SD auto-boot verified on camera; full-system QEMU + user-space Unicorn emulation (HLE codecs, synthetic sensor data) |
| `ILCE-6400A` | Mods and SD auto-boot verified in QEMU ([`mods/ilce_6400a/`](mods/ilce_6400a/README.md)) |
| `ILCE-6100` | PhotonBin 6MP and Mod Loader v2 SD boot verified on camera |
| `DSC-RX100M7` | Firmware 1.00, build `29110_03.2021050601`. The build CLI selects the original Phase B menu core. Verified offline against the owner's release. [Target guide](docs/evidence/mods/rx100m7-phase-b-core.md) |
| `ZV-E10` | Touch menu by direct RAM injection verified on camera; Mod Loader untested |
| `ILCE-7C` | Experimental `sony-a7c` QEMU machine and `mlv2 --target a7c` port ([E9203](docs/evidence/9203-ilce-7c-qemu-and-mlv2-port.md), [E9204](docs/evidence/9204-ilce-7c-menu-after-liveview-and-focus-bracket.md), [E9317](docs/evidence/9317-ilce-7c-camcore-sequence-errors-and-s-ele-refresh-assert.md), [E9318](docs/evidence/9318-ilce-7c-mod-loader-core-load-cpu-pin-and-menu-relayout.md)) |
| `ILCE-6600` · `ILCE-7M3` · `ILCE-7RM4A` | Reference profiles: symbols and USB IDs mapped offline, waiting for testers |
| `ILCE-6700` (BIONZ XR) | Research only: the AP machine boots the camera-derived kernel through userspace, reaches the first GPE draw and answers the CP-bound reply chain through the icdt `0x2a` resolve; the standalone CP machine runs the real AArch64 EL3 loader, the unit-config/registry path, the full `tsk_init` sequence, a fail-closed PCIe DMAC model, the mapped AIF/AIC and CamCore register windows and the CP side of the typed link, and the co-simulation harness bridges both machines' link endpoints, and the CP's first bank-A publish now reaches the link as WRITE frames (E9295). The AP display head now walks to idx 30 through the ADF service rows `0x909C015B`, `0x909A015A` and `0x92840747` `0x0161` (E9302-E9304), the counted RdcL0 groups move the CP stop to `0xF3820158` (E9299), and the CAM_INIT `0x6C` overlay passes both gates while `0x00FA007B` still aborts without a derivable value (E9300, E9301). The retail BK4 volume carries the all-ones sentinel in map A and the real pointer `0x8_09139000` in map B (E9311); that address holds the preload `sabin/idt_cam.bin`, whose first halfword is the required `0x003D`, so the derived `0x6C`+`0x7B` overlay removes the NULL read but CAM_INIT still does not complete (E9312, E9313), and the `0x90040193` pid `0x4037` still-unlock row is decoded as send-only with the head now freezing on an unmodelled `0x90030001` pid `0x4022` row (E9314). Preloading the found `sabin/idt_cam.bin` block at `0x09139000` together with the `0x6C`+`0x7B` overlay opens the IDT TOP gate `0x17AF0D8` and clears the `0x002F95A6` NULL read, with a fail-closed no-preload control (E9315). An observer-free CAM_INIT rerun to 180 s and 300 s still does not complete (E9342), and an opt-in PCIe-spec root-status model moves the F28 boot one line past its PME stall without a verified completion (E9344). Static decodes of the F28 `/proc/osal/uipc` path (E9345, E9346) and of the CP cmd `0x0330` SET_VOLUME handler (E9347) feed an opt-in ack of that row: the CP ring head moves 27 -> 28 and stops on an undecoded `0x9059000E` row (E9348). A decoded AP link-speed contract (`pcie_set_link`) gives an opt-in `pcie-link-gen3` model that removes its 104 speed errors, and the boot still stops at the same UART line (E9349). An opt-in CP `mmio-trace` logs the catch-all accesses of an observer-free run: a sustained poll of `0xF1054000` and a 13 s zero-clear of an unmapped span are observed, while the device behind the poll and the boot-log anchor remain open (E9350). A log-only AP send trace names the `0x9059000E` row's sender as the boot sequence's VDF set_timecode, which waits for a reply; an opt-in constant status-0 reply moves the CP ring head 27 -> 28, where a `0x92840747` cmd `0x033F` row is refused (E9352). Details: [CP reports](docs/a6700-cp/README.md), [qemu-a6700 map](docs/map/qemu-a6700.md); the technical reports are numbered evidence E9230-E9553 ([E9376](docs/evidence/9376-a6700-f17-cp-link-bell-ap-doorbell-wired.md): the opt-in cp-link-bell wires the AP doorbell, 36 CP INTID 290 bells; [E9372](docs/evidence/9372-a6700-cp-abort-input-matrix-link-not-the-trigger.md): the CP abort follows missing CP inputs, not the link; [E9363](docs/evidence/9363-a6700-cp-bell-latched-then-data-abort-and-exception-halt.md): the INTID 290 bell is latched but not taken, and a publish plus bell gives a NULL data abort on the CP; [E9362](docs/evidence/9362-a6700-f12-head28-0x033f-system-sound-address-opt-in-head-29.md): the opt-in `cp-adf-svc033f` answers the head-28 row 0x033F and the ring head moves 28 -> 29) ([E9359](docs/evidence/9359-a6700-cp-idle-producers-log-sink-and-link-attach.md) (the idle CP is timer-paced and waits for AP input; its milestone text is queued to a log channel, and with the AP link attached it sends only HELLO), [E9358](docs/evidence/9358-a6700-cp-store-loop-window-overrun-and-idle.md) (the store loop is a memset past the model DRAM; [E9357](docs/evidence/9357-a6700-cp-ospi-flash-stig-rdid-sweep.md) (an opt-in CP OSPI flash model on a constructed NOR image answers the controller init's RDSR, RDID and PHY-ready polls; the boot then runs a memset past the model's DRAM, and an opt-in window backing removes that overrun; the boot then idles with no UART milestone ([E9358](docs/evidence/9358-a6700-cp-store-loop-window-overrun-and-idle.md)), and no run reads the flash data yet), [E9352](docs/evidence/9352-a6700-f12-vdf-set-timecode-sender-trace-and-opt-in.md), and [E9353](docs/evidence/9353-a6700-cp-ospi-readback-and-status-refusal.md) (the CP OSPI read-back waits pass with plain storage; the boot is refused at the undecoded command status `+0x90`), and [E9354](docs/evidence/9354-a6700-f12-head28-0x033f-sender-and-trace-filter.md) (the head-28 `0x033F` row's AP sender is not identified at the send and its data-returning reply gets no opt-in; a log-only `ap-send-trace-dst-w0` filter and the flag-off / flag-on controls are recorded), and [E9355](docs/evidence/9355-a6700-cp-stig-status-data-source-boundary.md) (the OSPI STIG label is corrected; no flash data source is declared, so the `+0x90` status stays refused and no device model is built), and [E9356](docs/evidence/9356-a6700-f12-head28-0x033f-system-sound-address-identity.md) (the head-28 `0x033F` row is the system-sound address query, whose reply is a runtime resource lookup, so no opt-in; the E9354 `adf_get_func` guess is superseded)). Latest ([E9553](docs/evidence/9553-a6700-cosim-ap-ui-thread-stall-is-the-process-event-std-function-handler-scr0039-boot-controller-process-power-on-for-type-3-event-0x01000081-not-model-future-wait-last-ungated-wait-open.md)): in AP+CP co-sim with an assumed map-A Backup value (the camera's own map-B `0x8_09000000` for item `0x00FA006C`) the real CP capidtbl server and `mpr::Init` pass (E9513); the AP then blocked in `init_hdmi` because the CP ADF readiness callbacks wait for a SYS_EVENT class-5 tick (E9516-E9519); CP INTID `0xFB` is the MTG RECV sync tick (E9550), and the opt-in, default-off `cp-mtg-recv-tick` model (period read from the guest-written register) lets the AP leave `init_hdmi`, reach the first screen request, the boot presenter, the redraw and the OSD present (E9551). The next open boundary is the AP UI thread stalled in `process_power_on` for event `0x01000081` on a not yet gated blocking primitive (E9553; the Icdt PCIe DMA refusal is a side effect, E9552). AP-only probes render the firmware OSD and navigate the MENU with stand-in CP replies (E9452); playback needs the unmodelled CP JPEG codec and VPH/VFXMIX display path (E9464, E9470, E9480, E9481). CP static census: 41.31 % after local-model batches 1-10 ([E9556](docs/evidence/9556-a6700-cp-static-census-local-model-batch-1-pipe-bit17-16-setter-functions-unicorn-verified.md)-[E9565](docs/evidence/9565-a6700-cp-static-census-local-model-batch-10-read-only-field-accessor-unicorn-verified.md); Unicorn-verified). Milestones: [docs/a6700-cp/MILESTONES.md](docs/a6700-cp/MILESTONES.md). |

Another Sony body? See [Adding a BIONZ X camera](docs/ADDING_A_BIONZX_CAMERA.md).

---

## Install in 5 minutes

Windows, `ILCE-6400` / `ILCE-6400A` / `ILCE-6100`, no coding:

1. Install [Python 3.11+](https://www.python.org/downloads/) with **"Add python.exe to PATH"** (or use a `BionzX-Mod-Manager.exe` release).
2. Double-click [`scripts/launch_mod_manager.bat`](scripts/launch_mod_manager.bat) (macOS/Linux: [`scripts/launch_mod_manager.sh`](scripts/launch_mod_manager.sh)).
3. Click **Download Official Release** when asked.
4. On the camera: `MENU → Setup → USB Connection` → **Mass Storage**. Connect USB and click **Scan Camera**.
5. Switch the mods you want **ON**, click **1-Click Install to Camera**, unplug, and open `MENU → Mods`.

Full guide: [Mod Manager](docs/MOD_MANAGER_GUI.md).

---

## Is it safe? How do I undo it?

- **Nothing is flashed.** Mods live in camera RAM through Mod Loader v2. Internal firmware partitions are never written.
- **Power-off normally returns the camera to stock.** One exception: Sony saves some settings to its own backup at power-off. **Arrivederci's color matrix is one of them**, so turn Arrivederci **OFF** in `MENU → Mods` before you switch the camera off. A battery pull does not undo it. If you forget, follow the [verified recovery](mods/arri_isp/arrivederci/README.md#color-matrix-persistence-reversible-by-design): ON, OFF, a Color Mode round trip, then a normal power-off.
- **Each camera and firmware build gets its own loader and mods.** Never copy `.mod` files between bodies.
- **Read-only first.** Diagnostic tools read; anything that writes says so and asks first. Bulk `/dev/mem` scans that can reboot a camera are banned ([AGENTS.MD](AGENTS.MD)).

---

## Help us test

Most rows above say **Not run on a camera yet** because nobody has run them on that body.
If you have the camera:

1. Run the mod or kit as its README says.
2. Open a **[Physical test report](.github/ISSUE_TEMPLATE/physical-test-report.yml)** issue: camera, firmware version, kit commit, what each step printed, what the screen showed, and the log zip.
3. A failed run is as useful as a working one. Say exactly what happened.

---

## For developers

About 90 % of the work runs offline: a QEMU machine family that boots captured firmware to the real
Sony menu ([`emulators/qemu-a6400/`](emulators/qemu-a6400/README.md)) and a fast Unicorn engine
that checks mods and OS contracts in CI ([`src/a6400/`](src/a6400/README.md)). Start with
the **[Interactive Contributor Portal](https://ivica00.github.io/bionz-x-research/)** or
[docs/DEVELOPERS.md](docs/DEVELOPERS.md); USB video work is in [UVC / PTP](docs/CONTRIBUTING_UVC_PTP.md).

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -q
```

The last recorded full offline suite had 4616 tests (2026-11-30, [`docs/TOOLCHAIN.md`](docs/TOOLCHAIN.md)); skips are never counted as passes. Latest Tier 1 RE record: [`E9620`](docs/evidence/9620-a6700-0x0119-request-parks-in-the-devpanel-pool-release-needs-a-second-message-on-0x90590819.md).

![Research status: demonstrated results and remaining boundaries](docs/images/research-status.svg?v=e29f82e1c488)

[Test suite growth over time](docs/images/test-growth.svg) · [av-cam.bin deep-analysis progress](docs/images/avcam-status.svg) · [DFE output-path progress](docs/DFEOUT_RESEARCH_MAP.md) · [Current technical state](docs/CURRENT_STATE.md) · [Knowledge map](docs/map/README.md)

### Repository map

| Folder | What's inside |
| :--- | :--- |
| [`mods/`](mods/README.md) | Camera mods and install guides |
| [`apps/`](apps/README.md) | BIONZ Look Lab, LUT converter, Android clients, camera daemon |
| [`emulators/`](emulators/README.md) | QEMU machines (`sony-a6400` family, a6700, a6000) |
| `src/a6400/` | Python package: Unicorn engine, camera profiles, Mod Manager logic, USB debugger |
| `tools/` | Research tools (`python -m tools.research.<tool>`), Mod Manager UI, native helpers |
| `tests/` | Offline test suite |
| `scripts/` | Launchers and build scripts (Windows + macOS/Linux) |
| [`research/`](research/README.md) | Preserved prototypes, read-only probes, telemetry captures |
| [`docs/`](docs/INDEX.md) | Guides, [knowledge map](docs/map/README.md), [evidence records](docs/evidence/README.md) |

Layout details: [docs/REPOSITORY.md](docs/REPOSITORY.md).

---

## Credits

- [taylptrsn](https://github.com/taylptrsn): flagship [Fujifilm Film Simulations & FilmPost](mods/film_sims/README.md) mods and BIONZ Look Lab hardware calibration.
- [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE): the USB service-mode switch the Mod Manager builds on.
- [ma1co/fwtool.py](https://github.com/ma1co/fwtool.py) and [DavidBuchanan314/fwtool.py](https://github.com/DavidBuchanan314/fwtool.py): firmware unpacking.
- [Oein/a5000-emulator](https://github.com/Oein/a5000-emulator) by Park SungHyun (Oein): clean-room reference for DMP SMAPH/P3D GPU commands, interrupt pre-routing and `im.elf` UI bring-up.
- Everyone who sent physical test reports. More upstream work: [docs/RELATED_REPOSITORIES.md](docs/RELATED_REPOSITORIES.md).

Independent research; not affiliated with or endorsed by Sony. Sony, a6400, ILCE-6400 and BIONZ X
are trademarks of their respective owners. [Contributing](CONTRIBUTING.MD) · [Roadmap](docs/ROADMAP.md) · [Agent rules](AGENTS.MD)
