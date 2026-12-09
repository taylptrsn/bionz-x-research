# Remaining Opens Across Tiers 1–4 (`bionz-x-research`)

> **Baseline (`E0887` strict-bar maturity, PR #1269):** All **12** binary rows in [mass_research_backlog.md §2.1](mass_research_backlog.md#21-overall-binary-maturity--10-channel-discord-alignment) are mapped in [docs/map/](map/README.md) (`31` areas, `389` entities, `3,090+` active claims, `84` hazards, `69/86` non-done frontiers after closing `spica:F02` in `E0863`), **0 greenfield (`0%`) binaries** remain, **16 of 31** knowledge-map areas are `100%` deep-reviewed, and the 4 Tier 1 slice paths stand at strict-bar maturity (`#spica` `60.75%`, `#vcdcodec` `60.21%`, `#dmm-ko`/`#idtdmm` `58.58%`, `#libmpr` `52.62%`; `E0862`–`E0887`, PR #1269).
>
> Per [CLAIM_DISCIPLINE.md](map/CLAIM_DISCIPLINE.md), *"mapped" is not "delivered."* This document lists everything that still remains **open** across Tiers 1–4 along with the exact **QEMU dependencies** for every item.

---

## 0. QEMU Baseline & Device-Model Readiness Legend

> **Tier 0 (`QEMU-READY` macOS Host Baseline) — COMPLETE ([E0861](evidence/0861-macos-qemu-tier0-baseline-snapshots-tcg-trace-and-multibody-boot.md)):**
> - **QEMU binary:** `~/sony-a6400-qemu-11.1.3/build/qemu-system-arm` (v11.1.3, SHA-256 `de7fa3d3...`, overlay synced).
> - **Native TCG v7 plugin:** `qemu_tcg_trace.py` (`libtcg_trace.so` `dc6845f0...`), verified end-to-end on macOS (`32` SYSV MMIO events in `2.741 s`).
> - **3-body SQLite symbol index:** `artifacts/cache/symbol-index/symbol_index.sqlite3` (`12` binaries, `12,452` symbols, `2,440,442` edges across `ILCE-6400`, `ILCE-7M3`, `DSC-ZV1`).
> - **Packaged body inputs:** `emulators/qemu-a6400/data/` (`ILCE-6400`), `artifacts/a7c-203-inputs/` (`ILCE-7C` 2.03), and `artifacts/a7m3-404-inputs/` (`ILCE-7M3` 4.04).
> - **4 SHA-256-pinned warm snapshots (`< 1.6 s` resume):** `artifacts/qemu-a6400/snap-ready` (`/tmp/a6400-snap-ready`, `0.538 s`), `snap-media-ready` (`MOVIE_CODEC_HLE=1`, `CODEC_LIMITS=1`, `STILL_CAPTURE=1`, `ZMA1_*`, `SD_SLOT=empty`, `1.523 s`), `snap-a7c-ready` (`1.063 s`), and `snap-a7m3-ready` (`1.444 s`).

| Tag | Meaning | What Exists / What Is Missing |
| :--- | :--- | :--- |
| **`QEMU-NONE`** | **100% Offline** | Needs only `firmware/extracted_*` + Python/Capstone/Unicorn/Ghidra; zero QEMU dependency. |
| **`QEMU-READY`** | **Runs Today (Zero QEMU C Edits)** | Supported on existing QEMU v11.1.3 `-M sony-a6400` (`emulators/qemu-a6400/`): `qemu_snapshot` (`savevm`/`loadvm`), `tcg_trace.c`, `rear_panel.py`, `dmp_smaph.c`, `cxd90014_vph.c`, `cxd90045_touch.c`, `cxd90045_audio.c`, `cxd90045_imola.c` (`movie-codec-hle=on`), `cxd90045_cam.c`, `cxd90045_dwc3.c`, `dmm.ko`, and virtual `sd0.img`. Requires compiled `qemu-system-arm` + captured boot partitions (`nflasha1`/`2`/`3`/rootfs + `SUBMICRO_SYNTHETIC=1` or sub-micro fixture) + warm snapshot. |
| **`QEMU-MODEL-GAP`** | **Blocked on Missing/HLE QEMU Model or Machine Bug** | 1. **No MIPS32LE VCD CPU in QEMU:** `cxd90045_imola.c` (`movie-codec-hle=on`, `codec-limits=on`, `0xF4000000` IRQ 58) is an ARM-side HLE stub emitting filler-NAL H.264 — it never executes `vcd_firmware.bin` (`0x80000000`).<br>2. **`cxd90045-ccnr` (`0xF3850000` IRQ 74 / `0xF3950000` IRQ 75) & `F381` (`0xF3810000` IRQ 81) are test-pattern HLE:** `cxd90045_cam.c` fires IRQs and handles `+0x24/+0x28/+0x2C/+0x4A4`, but does not execute 6K→4K tap-table math (`0x64351e44`), sharpening/chroma NR, or `0xF3A50000` unit 2.<br>3. **`-M sony-a7c` capture & ~80 s `Camera Error` (`qemu-a7c:F1`–`F2`):** Boots FW 2.03 to OSD/liveview/MENU (`fe_xram`, `SGC3` one-shot, 2 ms VPH AIF busy), but hits `Camera Error` ~80 s in (`F1`) and `S1`/movie capture writes no JPG/ARW/MP4 (`F2`).<br>4. **`-M sony-a6100` / `-M sony-a7m3` boot inputs & pipeline parity:** Registered in `sony_a6400.c`, but require body-specific captured boot partitions (`a7m3` hits `ERR_DMM 0xe0b00` / `0x637C6B6E` in `E0796`).<br>5. **`sony-a6700` AP+CP co-sim (`emulators/qemu-a6700/`, Windows/WSL `emmc-full.img`):** Blocked at AP `process_power_on` event `0x01000081` (`E9553`), missing CP VPH/VFXMIX (`0xF42A00A0`, INTIDs `0xC5`/`0xC6`, `F28`) + AIC plane ports, and unverified co-sim `a6700-cpjpeg.c` (`cp-jpeg=on`).<br>6. **`cxd90045_dfe.c` / `cxd90014_vph.c` fidelity limits:** `cxd90045_dfe.c` abstracts SLVS-EC framing/BOF latch; `cxd90014_vph.c` scans out planes without applying `0xF3445300` CCM / `0xF3445400` 1D LUT math to pixels. |
| **`HW-ONLY`** | **Physical Camera + User GO** | Cannot be proven in QEMU (real USB PHY/Windows PnP timing, physical eFuse/first-MiB bus behavior, real sensor Bayer noise/color, Wi-Fi suspend rail). |

---

## 1. Tier 1 Remaining Opens (`#vcdcodec`, `#spica`, `#dmm-ko`/`#idtdmm`, `#libmpr`)

**Claim-coverage ledger ([coverage.toml](map/coverage.toml)):** `2 delivered / 12 partial / 0 untouched / 0 blocked` (`14` outcomes).

### 1.1 Delivery Outcomes (`U-01`–`U-14`) & QEMU Dependencies

| ID | Area | Outcome | Verdict | Evidence | Exact Remaining Gap | QEMU Class | Exact QEMU Machine, Flags, Inputs & Model Dependencies |
| :--- | :--- | :--- | :---: | :--- | :--- | :---: | :--- |
| `U-01` | `#vcdcodec` | 10-bit/4:2:2/bitrate/VBV/GOP limits | `partial` | `E0815`, `E9566`, `E0862`, `E0868`, `E0873` | `E0868` & `E0873` decoded `0x80118c98`, `0xbf0751xx`, `C1C` `0x8019d490` CmdNum table, and `0x80099ac4 -> 0x80071c38/18f0` SPS/VUI framing; `+5` selector range & 10-bit `InputFormat` feeder (`VCD10`) remain open. | `QEMU-READY` (ARM) + `QEMU-MODEL-GAP` (VCD) | `-M sony-a6400,movie-codec-hle=on,codec-limits=on` logs `ENC_START` (`0xF4000000` op `0x1E`) parameters; **no MIPS32 VCD CPU** in QEMU (`cxd90045_imola.c` is ARM HLE), so codec-side HRD execution needs MIPS32 Unicorn or a VCD CPU co-sim. |
| `U-02` | `#vcdcodec` | `ILCE-6100` `3240×2160` abort root cause | `partial` | `E0850`, `E0862`, `E0868`, `E0873` | `E0868` & `E0873` proved `0x80118c98` enforces `stride >= align_up(width+xoff, 64)` (`err 0x3008` if `< 3264`) and `0x80099ac4` SPS/VUI framing does not clamp `1996x1332`/`3240x2160`; ARM caller-side stride on `ILCE-6100` remains open (`F03`). | `QEMU-MODEL-GAP` | `-M sony-a6100,movie-codec-hle=on` requires captured `ILCE-6100` boot dump (`E0707`) to trace ARM `enc_start_param` stride; a `vcd_firmware.bin`-internal abort will **not** fire under `cxd90045_imola.c` HLE. |
| `U-03` | `#vcdcodec` | Non-stub video encoding | `partial` | `E0853`, `E0862`, `E0868`, `E0873` | `E0868` & `E0873` closed `C1A`/`C1B`/`C1C` (`0x80000000` boot, `0x80004aec` ISR, `0x800dc78c` mailbox, `0x8019d490` CmdNum), `C2C` `2/2`, and SABIN v5 format; slice/macroblock encode loop & QEMU VCD execution remain open (`F04`). | `QEMU-MODEL-GAP` | `cxd90045_imola.c` emits filler-NAL H.264 HLE without running `vcd_firmware.bin`. Real non-stub encode verification requires MIPS32 Unicorn or adding MIPS32 VCD execution to QEMU. |
| `U-04` | `#spica` | 4K 3:2 Open Gate `YC_PIN` handoff | `partial` | `E0845`, `E0863`, `E0869` | `E0869` decoded all 3 `P2B` `YC_PIN` functions (`0x6369ffcc`/`6a9900`/`71483c`) & `NR_STL0`/`NR_STL1` `CLAMP`; hardware `YC_PIN` handshake & `ENC_WAIT_ENCODE` release remain open (`F03`). | `QEMU-READY` (ARM) + `QEMU-MODEL-GAP` (HW) | `qemu_tcg_trace` on `-M sony-a6400,movie-codec-hle=on` traces `VphUpdateYuvCall` (`0x6371483c`) today; hardware `YC_PIN` handshake itself is not modeled in `cxd90045_cam.c`. |
| `U-05` | `#spica` | 6K→4K oversampling taps | `partial` | `E0602:sabin`, `E0604`, `E0846`, `E0863`, `E0869` | `E0869` decoded `0x63d3d2c2`/`0x63d3d5da` copying `0x64351e44` (`+0x5ac` of `0x64351898`) into `[r4+0x5ac]`; DSP/DMA consumer remains unmodelled (`F01`). | `QEMU-READY` (watch) + `QEMU-MODEL-GAP` (DSP) | `-M sony-a6400,movie-codec-hle=on` + `qemu_tcg_trace` watchpoint on `0x64351e44` (`PA 0x04351e44`) reproduces reader `0x63d3d5da`; `cxd90045_cam.c` ignores tap tables. |
| `U-06` | `#spica` | Video sharpening/CCNR control | `partial` | `E0825:7rm4a`, `E0851`, `E0856`, `E0863` | `E0863` closed `spica:F02` (QEMU `IRQ 74`/`75` CCNR ISRs `0x637522d0`/`0x63752344`, live `0xf3850610` read); visual sharpening/NR output stays HLE (`F04`). | `QEMU-READY` (ISR) + `QEMU-MODEL-GAP` (NR) | `-M sony-a6400,movie-codec-hle=on` models `cxd90045-ccnr-0` (`0xF3850000`, GIC `IRQ 74`), verified via `tcg_trace` (`E0863`); visual NR/sharpening output is `ccnr_fill_output` test-pattern HLE only. |
| `U-07` | `#dmm-ko` | Larger Open Gate / 10-bit pools | `partial` | `E0146`–`E0148`, `E0847`, `E0852`, `E0866`, `E0870`–`E0872` | `E0866`, `E0870`–`E0872` mapped all `592` units (`97` `DECOMPILED`, `D2A` `20/20`) and measured QEMU `/proc/udm/dmm_extents` + `55` `dmm_units`; physical active Open Gate / 10-bit pool headroom stays open (`F03`). | `HW-VERIFY` | QEMU `/proc/udm/dmm_extents` + `dmm_units` already measured (`E0866`, `E0870`); final free-pool margin under real services needs physical camera `/proc/udm`. |
| `U-08` | `#dmm-ko` | RAM-app memory (`mods:F03`) | `partial` | `E0852`, `E0866`, `E0870`–`E0872` | `E0866`, `E0870`–`E0872` mapped all `592` units (`97` `DECOMPILED` incl. 19 userspace `.so` UIPC + `av-cam.bin`) and measured QEMU `/proc/udm/dmm_extents` + `dmm_units`; physical free-occupancy headroom stays open (`F03`). | `HW-VERIFY` | QEMU `/proc/udm/dmm_extents` + `dmm_units` already measured (`E0866`, `E0870`); final physical free-occupancy headroom needs read-only camera check. |
| `U-09` | `#dmm-ko` | Native UVC buffers | `partial` | `E0852`, `E0866`, `E0870`–`E0872` | `E0866`, `E0870`–`E0872` mapped all `592` Rule-0 units (`97` `DECOMPILED`) and measured QEMU `/proc/udm/dmm_extents` + `dmm_units`; physical camera Rule-0 headroom under active UVC streaming stays open (`F03`). | `HW-VERIFY` | QEMU Rule-0 `/proc/udm/dmm_extents` + `dmm_units` already measured (`E0866`, `E0870`); physical UVC streaming headroom & endpoint timing are `HW-ONLY`. |
| `U-10` | `#idtdmm` | `ERR_DMM 0xe0b00` on `sony-a7m3` | `delivered` | `E0796`, `E0864`, [E2781](evidence/2781-dmm-post-capture-handle-release.md) | 7M3 shutter-to-power-down runs saved a JPEG and paired 1,542/1,542 and 1,914/1,914 target allocations. | `QEMU-READY` | Complete for the specified QEMU firmware. |
| `U-11` | `#idtdmm` | `ERR_DMM 0xe0b00` on `sony-a7m3` & `sony-a7c` | `delivered` | `E0796`, `E0864`, [E2781](evidence/2781-dmm-post-capture-handle-release.md) | 7C paired 1,433/1,433 across a recorded shutter and power-off. Both 7M3 shutter trials also paired every target allocation. | `QEMU-READY` | Complete for the specified QEMU firmware. |
| `U-12` | `#idtdmm` | Open Gate pool sizing | `partial` | `E0852`, `E0864`, `E0866`, `E0870`, `E0872` | `E0866`, `E0870`, `E0872` mapped all `592` units, decoded `D2A` `20/20` parsers/closures, and measured live QEMU `/proc/udm/dmm_extents` + `dmm_units`; physical camera free-margin check under active Open Gate recording remains open (`F03`). | `HW-VERIFY` | QEMU `/proc/udm/dmm_extents` + `dmm_units` already measured (`E0866`, `E0870`); physical camera free-margin check needed to close. |
| `U-13` | `#libmpr` | Arbitrary-aspect MP4 muxing (`tkhd`/`stsd`) | `partial` | `E0795`, `E0803`, `E0813`, `E0814`, `E9568`, `E0854`, `E0865`, `E0867` | `E0867` traced `mp4libIf.cpp:916` (`+0x851758`) -> `+0x858256` -> `+0x87072c`; non-16:9 runtime patch verification remains open (`F02`). | `QEMU-READY` | `-M sony-a6400,movie-codec-hle=on,codec-limits=on` emits `C0001.MP4` (`1920x1080`, `E0865`); non-16:9 `tkhd` patch still needs QEMU/physical verification. |
| `U-14` | `#libmpr` | Cross-body encoder parameters | `partial` | `E9570`, `E0848`, `E0855`, `E0865`, `E0867` | `E0867` closed 5th body (`ZV-E10` 2.03 M2D/Gate-6 parity); remaining unstaged CXD90045 bodies (e.g. `ILCE-6100`) stay open (`F05`). | `QEMU-READY` (a6400) + `QEMU-NONE` (RE) | `-M sony-a6400,movie-codec-hle=on,codec-limits=on,codec-report=...` verifies bitrate ratio (`0.999936` in `E0865`); cross-body tables are `QEMU-NONE` (`signature_scanner` / Capstone). |

### 1.2 Tier 1 Shard-Map Depth Remaining (`QEMU-NONE`)

- **`#dmm-ko` / `#idtdmm` (`58.58%`, [IDTDMM_RESEARCH_MAP.md](IDTDMM_RESEARCH_MAP.md)):** `0 UNMAPPED` (`61` `SPEC_READY` = `D2A` `20/20` + `D2C` `4/4` + `37` live-QEMU `D2B`; `468` `DECOMPILED`; `95` `LOCATED` = `2` `D1A` + `6` cross-body-only `D2B` + `87` unattributed `0B` `D2B`; `E0866`, `E0870`–`E0872`, `E0876`, `E0878`, `E0883`, `E0884`, `E0886`).
- **`#vcdcodec` (`60.21%`, [VCDCODEC_RESEARCH_MAP.md](VCDCODEC_RESEARCH_MAP.md)):** `7/7` anchors, `12/12` questions, and `2,614/11,764` pure-DAG functions `SPEC_READY` via Unicorn 2.1.4 MIPS32LE; `58/58` SABIN sub-image headers (`BK4` `0x00bd` + `0x63a71be8` validator), `660` functions, and `711/1,499` CFG string consumers `DECOMPILED`; `6,419` functions and `788` strings `LOCATED` (`2,071` + `438` `UNMAPPED`; `E0862`, `E0868`, `E0873`, `E0877`, `E0879`, `E0881`, `E0886`, `E0887`).
- **`#libmpr` (`52.62%`, [LIBMPR_RESEARCH_MAP.md](LIBMPR_RESEARCH_MAP.md)):** `5/12` ABI, `549/3,020` exports, and `1,423/37,576` functions `SPEC_READY` (symbolic proof); `539` imports `DECOMPILED`, `47` `LOCATED`; `998/998` `[TAG]` `LOCATED`; `14,659` functions `DECOMPILED` (incl. `5,647` Unicorn object-replay) + `21,494` Capstone `LOCATED` (`0 UNMAPPED`; `E0865`, `E0867`, `E0875`, `E0882`, `E0885`, `E0886`).
- **`#spica` (`60.75%`, [SPICA_RESEARCH_MAP.md](SPICA_RESEARCH_MAP.md)):** `3` `SPEC_READY`, `62` `DECOMPILED`, `2` `LOCATED` (`0xf3011204`/`0xf3111204`), `0 UNMAPPED`, with `21` open hardware questions across `P1A`–`P9R` (`E0863`, `E0869`, `E0874`, `E0880`, `E0886`).

---

## 2. Tier 2 Remaining Opens (4 Streams)

### 2.1 Stream 2A — Binary RE Shard Sweeps (`QEMU-NONE`)

- **`cpapp-b.bin` (`ILCE-6700` CP, `41.31%` — `QEMU-NONE`, Windows/WSL host has binary):** [A6700_CP_RESEARCH_MAP.md](A6700_CP_RESEARCH_MAP.md) — `1,202` `LOCATED` regs (`~470` `PIPE` writers), `801` `LOCATED` fns, `260` `LOCATED` tasks (`84` trampoline tasks), `9` retry `LOCATED` items, Sonnet page-level escalation (`0xf3830000`, `0xf3850000`, `0xf3822000`, `0xf3832000`, `0xf3922000`, `0xf3932000`), `0xf3a50000` census gap, and `20` non-`CONTRACT` contracts.
- **`#libobj` (`libObj.so`, `39.90%` — `QEMU-NONE`):** [LIBOBJ_RESEARCH_MAP.md](LIBOBJ_RESEARCH_MAP.md) — `O2A` (`38.27%`), `O2F` (`42.77%`), `O2C` (`43.74%`), `O2D` (`46.06%`), `O9R` (`58,992` fns @ `20.19%`).
- **`#av-cam` `ILCE-7M3` 4.04 (`64.50%` — `QEMU-NONE`):** [avcam_progress.md](avcam-map-a7m3/avcam_progress.md) — `2C` (`32.24%`), `2F` (`36.31%`), `2D` (`41.79%`), `2B` (`43.82%`), `2E` (`45.23%`), `9R` (`56,683` fns @ `51.55%`).

### 2.2 Stream 2B — Track C Deep-Review Backlog (`QEMU-NONE`, `15` Areas)

From `knowledge_map todo`: `16` areas are at `100%` (`0` waiting); **`15` areas still have waiting records** (`2,747` slots, zero QEMU needed):

| Area | Reviewed / Total | Waiting | Volume | Area | Reviewed / Total | Waiting | Volume |
| :--- | :---: | :---: | :---: | :--- | :---: | :---: | :---: |
| `qemu-a6400` | `85 / 1,203` | `1,118` | `15,975 KiB` | `native-debugger` | `0 / 32` | `32` | `160 KiB` |
| `imaging-pipeline` | `0 / 783` | `783` | `11,006 KiB` | `a6400a-acquisition` | `0 / 22` | `22` | `284 KiB` |
| `qemu-a6700` | `65 / 314` | `249` | `3,299 KiB` | `storage-sd-backup` | `0 / 22` | `22` | `170 KiB` |
| `usb-composite` | `0 / 164` | `164` | `708 KiB` | `hardware-live` | `15 / 33` | `18` | `194 KiB` |
| `l3-userspace` | `14 / 169` | `155` | `1,810 KiB` | `wifi-and-remote` | `0 / 18` | `18` | `212 KiB` |
| `menu-touch-ui` | `0 / 65` | `65` | `416 KiB` | `spica` | `9 / 14` | `5` | `51 KiB` |
| `mods` | `0 / 61` | `61` | `651 KiB` | `dmm-idt` | `13 / 14` | `1` | `35 KiB` |
| `platform-multidevice` | `0 / 34` | `34` | `268 KiB` | | | | |

### 2.3 Stream 2C — Track D Offline Mod Builds & Cross-Body Ports

| Item | Build / Static RE | QEMU Dependency |
| :--- | :---: | :--- |
| `RearLcdColorCal.mod` (`imaging-pipeline:F04`) | `QEMU-NONE` | **`QEMU-READY`** to verify `0xF3445300` CCM & `0xF3445400` 1D LUT MMIO writes on `-M sony-a6400`; **`QEMU-MODEL-GAP`** in `cxd90014_vph.c` to render LUT/CCM color shifts on `rear_panel`. |
| `AspectGuides.mod`, `LiveColorPad.mod`, `MenuTouchFull` upgrades, `mlv2` universal ABI | `QEMU-NONE` | **`QEMU-READY`** on `-M sony-a6400` (`rear_panel.py` + `dmp_smaph.c` + `cxd90045_touch.c` + `cxd90014_vph.c`). |
| `CustomShutterSound.mod` | `QEMU-NONE` | **`QEMU-READY`** on `-M sony-a6400` with `AUDIO_IO=1` (`cxd90045_audio.c`) + virtual `sd0.img`. |
| `FilmRoll.mod` (`mods:F01`, `storage-sd-backup:F01`) | `QEMU-NONE` | **`QEMU-READY`** on `-M sony-a6400` virtual `mmca1` (`sd0.img`). |
| `ilce_6100` (`1/7` built), `ilce_6400a` ports, `ilce_7m3` remainder, `ilce_7c` 2.00 `menu_touch_full` | `QEMU-NONE` (compile + Unicorn) | `ilce_6400a`: **`QEMU-READY`** (`-M sony-a6400a`, `E0678`). `ilce_6100`: **`QEMU-MODEL-GAP`** (needs captured `a6100` boot dump). `ilce_7m3`: **`QEMU-READY`** (`-M sony-a7m3` for UI/menus). `ilce_7c` 2.00: awaits FW 2.00 user-space dump. |

### 2.4 Stream 2D — Track E Emulator & Co-Sim Bring-Up

- **`sony-a6700` AP+CP co-sim (`QEMU-MODEL-GAP`, [NEXT_SESSION.md](a6700-cp/NEXT_SESSION.md)):** Windows/WSL + `emmc-full.img`; unblock `E9553` `process_power_on` event `0x01000081` (`emulators/qemu-a6700/hw/arm/sony-a6700.c`) → CP `VPH`/`VFXMIX` (`0xF42A00A0`, INTIDs `0xC5`/`0xC6`, `F28`) + AIC plane ports (`sony-a6700-cp.c`) → `cp-jpeg=on` (`a6700-cpjpeg.c`) → Adam G8+ → replace PROBE stand-ins (`cp-seq-probe-zero-sync`, `cp-front-key`, `cp-front-media`, `cp-udate`, `ap-keys`) & decode CP `osdTrans 0x2002`.
- **`sony-a7c` QEMU (`QEMU-MODEL-GAP`, `qemu-a7c:F1`–`F2`):** `sony_a6400.c` (`-M sony-a7c`, FW 2.03 + MBR `sd0.img`); trace `S1` (`0x002`) input path (`FRONT(CA) port:6000-0`), fix ~80 s `Camera Error` (`F1`), test `Fn` + movie MP4 writes (`F2`).
- **`sony-a6400` (`QEMU-MODEL-GAP`, `qemu-a6400:F01`):** `cxd90045_imola.c` (extend `F01` to `AVCHD`), `cxd90045_cam.c`/`cxd90045_camcore.c` (`1/6` pre-`CamPig1` timing edge), `cxd90045_dfe.c` (couple `RdcW0` Bayer DRAM frames into `CamCore`/`IDT_CAM`).
- **`UnicornMachine` L2 & `InterpreterProbe` L3 (`QEMU-NONE`):** Replay `nflasha3` past `ObjMic` + multi-core (`l2-kernel-boot:F01`); feed `av-cam.bin`/`UPM`/`ObjPower` past `viewRootPowerSw.uxc` (`l3-userspace:F01`). (Optional `unicorn_oracle_plugin.c` MMIO capture only.)

---

## 3. Tier 3 Remaining Opens (`#uxcscn` — `8.52%`)

- [UXCSCN_RESEARCH_MAP.md](UXCSCN_RESEARCH_MAP.md): `240` objects (`228` `.uxc`/`.uxd` + `12` anchors) across `X1A`–`X9R` (`175 UNMAPPED`, `53 LOCATED`, `12 DECOMPILED`, `0 SPEC_READY`).
- **QEMU Dependencies:**
  - **`QEMU-NONE` (Primary):** Decoding the **`176` `UNMAPPED` `0x7e` scene/layout containers** (`X2A` `22`, `X2B` `16`, `X2C` `116`, `X9R` `21`) and their 64-byte header + tag/bytecode payload across bodies (`ILCE-6400`, `ILCE-7M3`, `ZV-1`) needs zero QEMU.
  - **`QEMU-READY` (Runtime Verification):** Confirming `libObj.so` (`LayoutGroupManager::open` `0x5c753c`) and `viewUnified2.so` (`0x7C35B4` rect tables) runtime scene binding runs today on `-M sony-a6400` (`rear_panel.py` + `qemu_tcg_trace`).

---

## 4. Tier 4 Remaining Opens (`#viewunified2`, `#def-output`, `#av-cam` `a6400`, & Physical Qualification)

| Workstream | Remaining Open | QEMU Class | QEMU Dependency Details |
| :--- | :--- | :---: | :--- |
| **`#viewunified2`** (`85.31%`) | `V9R` residue (`29,712` fns @ `67.68%`), runtime `.uxc` panel layout selection, `DECOMPILED` → `SPEC_READY` | `QEMU-NONE` / `QEMU-READY` | Static RE is `QEMU-NONE`; runtime `SPEC_READY` promotion runs today on `-M sony-a6400` (`PERIPHERALS=1`, `HDMI_CEC=1`, `TOUCHSCREEN=1`, `qemu_tcg_trace`). |
| **`#def-output`** (`96.07%`) | `3.93%` frontier: `8` `DECOMPILED` contracts, unattributed `0xfc0e1000`, `17` unresolved strings | `QEMU-MODEL-GAP` / `HW-ONLY` | `0xfc0e1000` writer watch can run via `tcg_trace` (`mem=0xfc0e1000:0xfc0e2000`), but `cxd90045_dfe.c` abstracts SLVS-EC timing/BOF latch; real sensor wire/BOF latch needs physical body. |
| **`#av-cam` `a6400`** (`96.07%`) | Residual items in `1C` (`79.48%`), `2B` (`83.93%`), `2A` (`84.44%`), `9R` (`88.77%`) | `QEMU-NONE` / `QEMU-READY` | Static `DECOMPILED` is `QEMU-NONE`; `SPEC_READY` traces run on `-M sony-a6400` + `qemu_tcg_trace`. |
| **Physical Qualification & User-GO Frontiers** | Mod hardware testing (`ilce_6400`/`7c_203`/`7m3`), `usb-ep0:F01` Run B26 → `F02` UVC `0x82`, `hardware-live:F01`–`F03`, `qemu-a6700:F26` (DWC3 `-110`), `imaging-pipeline:F01` (`OpenGate`/`RCRAW`), `WiFiSync` (`mods:F02`) | **`HW-ONLY`** | Cannot be replaced by QEMU (`cxd90045_dwc3.c` supports QEMU PC Remote PTP `E0818` & `cxd90045_bcm4339.c` models SDIO Wi-Fi, but real USB PHY PnP timing, first-MiB bus faults, real sensor Bayer RAW, and physical Wi-Fi suspend require physical camera + explicit user GO). |

---

## 5. Practical Execution Split (Grouped by QEMU Dependency)

| Category | Ready-to-Run Targets |
| :--- | :--- |
| **1. `QEMU-NONE` (Pure Offline)** | `#vcdcodec` `C1A`–`C2D` (`C2E` 12/12 done), `U-14` remaining CXD90045 bodies (`signature_scanner` / Capstone), `#uxcscn` `0x7e` scene bytecode decoder, `#libobj` `O2A`/`O2F`/`O2C`/`O2D`, `avcam-map-a7m3` `2C`/`2F`/`2D`, `cpapp-b.bin` `PIPE` writers (WSL), Track C deep-review (`spica` `5`, `dmm-idt` `1`, `mods` `61`, `menu-touch-ui` `65`, `imaging-pipeline` `783`), offline mod compiles/Unicorn checks (`AspectGuides`, `RearLcdColorCal`, `ilce_6100` ports). |
| **2. `QEMU-READY` Today (Zero QEMU C Edits)** | `U-13` non-16:9 `tkhd` patch verification on `-M sony-a6400`, `AspectGuides`/`LiveColorPad`/`CustomShutterSound`/`FilmRoll`/`ilce_6400a` QEMU UI/SD verification, `#uxcscn` & `#viewunified2` runtime rect/layout traces. |
| **3. `QEMU-MODEL-GAP` (QEMU Device/Board C Work)** | `sony-a6700` co-sim (`E9553` `0x01000081` → `VPH`/`VFXMIX` `F28` → `cp-jpeg`), `sony-a7c` `Camera Error` (`F1`) & `S1`/MP4 capture (`F2`), `sony-a6400` `AVCHD`/`CamPig1`/`RdcW0` (`qemu-a6400:F01`), `cxd90014_vph.c` CCM/LUT pixel output (`RearLcdColorCal`), `cxd90045_imola.c` vs MIPS32 VCD (`U-01`–`U-03`), `cxd90045_cam.c` DSP math (`U-05`/`U-06`). |
| **4. `HW-ONLY` (Physical Camera + Explicit User GO)** | Mod hardware qualification (`ilce_6400`/`7c_203`/`7m3`), `usb-ep0:F01` Run B26, `hardware-live:F01`–`F03`, `qemu-a6700:F26`, `WiFiSync` suspend/resume, live `OpenGate`/`RCRAW` clips, physical `/proc/udm/dmm_extents` headroom. |
