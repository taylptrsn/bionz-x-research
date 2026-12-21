# Mass Research Backlog & Execution Report (`bionz-x-research`)

> [!NOTE]
> **Snapshot baseline:** Pulled cleanly to **`a1565d99`** (`origin/main` = `main` = `feat/a7c-203-and-map-slices`; `upstream/main` at `76e5cd24`), including **E0841** (`ILCE-7C` 2.03 full mod parity), **E0842** (`a7m3_404` `pa_to_va_va` + `cc_buf_idx_pa`), **E0843** (`ILCE-7M3` 4.04 real-body `KEY_MENU_EVENT` + nav-key validation), and **E0844** (`ILCE-7C` 2.03 USB Senser boundary + `MenuTouchFull` key fix).

---

> **ILCE-7C 2.03 updates since the snapshot.** [E0846](evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md) superseded
> E0844 with a physical nine-mod RAM session. Separately, [E0892](evidence/0892-ilce-7c-203-self-timer-and-media-output.md) closed
> `qemu-a7c:F2` on virtual SD. The counts and work queues below retain the original baseline.

## 1. Executive Dashboard

| Metric | Current Count | Source |
| :--- | :---: | :--- |
| **Knowledge-Map Areas** | `31` areas (`389` entities, `3,047` active claims, `84` hazards) | [docs/map/README.md](map/README.md) |
| **Evidence Corpus** | `2,470` total (`2,287` cited, `372` deep-reviewed, **`2,098` waiting deep-review**) | `knowledge_map todo` |
| **Knowledge-Map Frontiers** | `86` total: **`70` non-done** (`70` non-done across 31 areas) | `knowledge_map` |
| **Binary RE Shard Maps** | `8` tracked maps (`6` BIONZ X `a6400` incl. `#uxcscn` + `1` `ILCE-7M3` `av-cam.bin` + `1` `ILCE-6700` CP, `79` domain shards total) | [docs/INDEX.md](INDEX.md) |
| **Mapped Camera Bodies** | `11` bodies (`6` in Mod Manager catalog; `13` official updaters profiled) | [src/a6400/mod_manager/catalog.py](../src/a6400/mod_manager/catalog.py) |
| **Active Design Plans** | `14` plan documents in `docs/plans/` | [docs/plans/](plans/) |

---

## 2. Track A — Mass Binary Reverse-Engineering Campaigns (Discord `mass research` + Shard Maps)

These campaigns are the **highest-volume offline, massively parallelizable work** in the repository (ideal for multi-worker/local-model/Ghidra-MCP sweeps with zero camera hardware needed).

### 2.1 Overall Binary Maturity & 10-Channel Discord Alignment

| Target / Discord Channel | Overall % | Shards | Biggest Remaining Backlog & Unlocks | Guide / Status |
| :--- | :---: | :---: | :--- | :--- |
| **`#vcdcodec`** (`/usr/codec/vcd_firmware.bin`, MIPS32LE) | **80.03% raw / 91.12% curated** | `9` | **Tier 1:** `E0815`–`E0887`, `E9566`, `E3600001`–`E3600023` (`7/7` anchors + `12/12` questions + `45/58` SABIN containers + `4,046/6,786` active fns + `1,509/1,533` active strings `SPEC_READY`; `13` SABINs `DECOMPILED` incl. `4` HW-JPEG `pe_cfg[14]` cap; physical `ILCE-7C` FW 2.03 JPEG/XAVC S bitstreams + `45/49` exact MD5 / `5/5` core SHA-256 parity in `E3600022`–`E3600023`). Unlocks remaining 10-bit/4:2:2/bitrate/VBV/GOP limits, Tier 3 active descriptors (`F01`/`F04`), `ILCE-6100` `3240×2160` (`F03`), and non-stub video encoding | [docs/vcdcodec-map/](vcdcodec-map/) |
| **`#spica`** (`SPICA`/`CCNR` `0xF3810000`/`0xF3850000`) | **97.61%** | `7` | **Tier 1:** `E0602`–`E0605`, `E0845`–`E0846`, `E0851`, `E0856`, `E0863`, `E0869`, `E0874`, `E0880`, `E0886`, `E9631`–`E9643` (`63` `SPEC_READY`, `4` `DECOMPILED` incl. 2 P2A pages held with mode words; residual questions per `E9643`). Unlocks **4K 3:2 Open Gate `YC_PIN` handoff**, 6K→4K oversampling taps, and video sharpening/CCNR control | [docs/spica-map/](spica-map/) |
| **`#dmm-ko`** (`dmm.ko`, `DmmConfig.bin` 592 units) | **58.58%** | `7` | **Tier 1:** `E0148`, `E0847`, `E0849`, `E0852`, `E0864`, `E0866`, `E0870`–`E0872`, `E0876`, `E0878`, `E0883`, `E0884`, `E0886` (`61` `SPEC_READY` incl. `D2A`/`D2C` + `37` live-QEMU `D2B`, `468` `DECOMPILED`, `95` `LOCATED`, `0 UNMAPPED`). Unlocks larger Open Gate / 10-bit pools, RAM-app memory (`mods:F03`), and native UVC buffers | [docs/idtdmm-map/](idtdmm-map/) |
| **`#idtdmm`** (`IDT_CAM ↔ DMM` pool/rule coupling) | **58.58%** | `7` | **Tier 1:** `E0847`, `E0852`, `E0864`, `E0866`, `E0870`–`E0872`, `E0876`, `E0878`, `E0883`, `E0884`, `E0886` (5-body consumer CFG, `D2A`/`D2C` `100% SPEC_READY`, `37` live-QEMU `D2B` `SPEC_READY`). Unlocks `ERR_DMM 0xe0b00` live-view/capture errors on **`sony-a7m3`** (`E0796`) and **`sony-a7c`**, plus Open Gate pool sizing | [docs/idtdmm-map/](idtdmm-map/) |
| **`#uxcscn`** (`.uxc` UI scene/screen containers) | **8.52%** | `7` | **Tier 3:** `228` `.uxc`/`.uxd` containers + `12` parser/layouter anchors (`E0857`); `176` `0x7e` scene payloads remain `UNMAPPED`. Unlocks auto-discovered touch rects across bodies (`MenuTouchFull`, `ModsUI`, `AspectGuides`, `LiveColorPad`) | [docs/uxcscn-map/](uxcscn-map/) |
| **`#libmpr`** (`libmpr.so`, `ILCE-6400` 2.00) | **52.62%** | `10` | **Tier 1:** `E0875`, `E0882`, `E0885`, `E0886` (`5/12` ABI, `549/3,020` exports, `1,423/37,576` fns `SPEC_READY` via symbolic proof; `14,659` `DECOMPILED` incl. `5,647` Unicorn replay; `21,494` Capstone `LOCATED` fns; `998` `LOCATED` `[TAG]`s; `0 UNMAPPED`) | [docs/libmpr-map/](libmpr-map/) |
| **`#libobj`** (`libObj.so`, `ILCE-6400` 2.00) | **39.90%** | `10` | **Tier 2:** `O9R` (`58,992` fns @ `20.19%`), `O1A` (`61.04%`), `O2B` (`60.00%`), `O2A` (`38.27%`) | [docs/libobj-map/](libobj-map/) |
| **`cpapp-b.bin`** (`ILCE-6700` CP, BIONZ XR) | **41.31%** | `13` | **Tier 2:** `1,202` `LOCATED` regs (~470 `PIPE` writers), `801` `LOCATED` fns, `260` `LOCATED` tasks, `2,591` unverified regs *(upstream PR `#1262` advances live-state snapshots)* | [docs/A6700_CP_RESEARCH_MAP.md](A6700_CP_RESEARCH_MAP.md) |
| **`#av-cam`** (`ILCE-7M3` FW 4.04 `av-cam.bin`) | **64.50%** | `10` | **Tier 2:** `57,567` fns (`S1C` `58.75%`, `S2A` `53.56%` via `E0859`), `759` tags, `177` MMIO pages *(not wired to Pages/Discord yet)* | [docs/avcam-map-a7m3/](avcam-map-a7m3/) |
| **`#viewunified2`** (`viewUnified2.so`, `ILCE-6400`) | **85.31%** | `10` | **Tier 4:** `V9R` (`29,712` fns @ `67.68%`), `V2F` (`66.49%`), `V2A` (`68.39%`), `V1A` (`69.66%`) | [docs/VIEWUNIFIED2_RESEARCH_MAP.md](VIEWUNIFIED2_RESEARCH_MAP.md) |
| **`#av-cam`** (`ILCE-6400` 2.00 `ORIL` RTOS) | **96.07%** | `10` | **Tier 2/4 (targeted):** `1C` DMM/DMA (`79.48%`), `2B` IMX284/P2S (`83.93%`), `2A` sequencer (`84.44%`), `9R` (`88.77%`) | [docs/AVCAM_RESEARCH_MAP.md](AVCAM_RESEARCH_MAP.md) |
| **`#def-output`** (DFE Output Path, `av-cam.bin`) | **96.07%** | `9` | **Tier 4:** `O1A` (`94.70%`), `O2D` (`96.82%`), `O9R` (`0.00%` residue) | [docs/DFEOUT_RESEARCH_MAP.md](DFEOUT_RESEARCH_MAP.md) |

> [!NOTE]
> **Active upstream PRs to coordinate around:** `#1267` (`research/libmpr-tag-data-tables`, E2756 `libmpr`/`libObj` `[TAG]` data tables), `#1263` (`ghidra_mcp` Windows tasklist decoding), and `#1262` (`ILCE-6700` live-state snapshots E9566 + `sequence_boot` queue-0 stall E9567).

### 2.2 Per-Shard Breakdown

<details>
<summary><strong>1. <code>libmpr.so</code> (30.91% overall — lowest-coverage BIONZ X library, high Open Gate / Movie impact)</strong></summary>

| Shard | Title | Maturity | Functions | Exports / Imports / Tags |
| :--- | :--- | :---: | :---: | :--- |
| `M1A` | ELF ABI, `.init_array`, OSAL/UIPC & logging | 42.30% | 168 | 171 / 61 / 4 |
| `M1B` | `MprIf`, `MprIfMcmd`, `FeaIf` & `FeaCore` API | 39.45% | 1,616 | 1,618 / 0 / 2 |
| `M1C` | Storage, WFS file access & DFB/CPR buffers | 33.71% | 120 | 124 / 178 / 3 |
| `M2A` | Sequence control, `AviMMgr` & `MMgr` state | 50.00% | 396 | 396 / 0 / 4 |
| `M2B` | XAVC S, MP4 muxer, `tkhd`/`stsd` & Open Gate | 47.56% | 10 | 11 / 3 / 13 |
| `M2C` | AVCHD, M2PS & MPEG-2 recording | 36.23% | 36 | 36 / 1 / 4 |
| `M2D` | `MprLib`, `MprLibCore` & encoder parameters | 28.88% | 45 | 45 / 11 / 27 |
| `M2E` | IFO metadata, `METAMGR`, chapters & XML | 39.76% | 170 | 170 / 5 / 4 |
| `M2F` | Playback, MON, dubbing & HDMI output | 41.74% | 167 | 169 / 0 / 3 |
| `M9R` | Residue: unclassified tags, exports, imports & functions | 14.62% | 34,848 | 280 / 327 / 934 |

</details>

<details>
<summary><strong>2. <code>libObj.so</code> (39.90% overall — <code>im.elf</code> controller/encoder/USB/UI bridge)</strong></summary>

| Shard | Title | Maturity | Functions | Exports / Imports / Tags |
| :--- | :--- | :---: | :---: | :--- |
| `O1A` | ELF ABI, `.init_array`, OSAL/UIPC & `DefRootView` | 61.04% | 22 | 22 / 95 / 10 |
| `O1B` | `ux`, `ViewBase`, `InputService` & Layout core | 60.38% | 407 | 409 / 0 / 13 |
| `O1C` | `GEN_*` widgets & `CmnViewMenuData` | 58.20% | 472 | 472 / 0 / 36 |
| `O2A` | `ModelCamera`, `M_MEDIA`, `M_REPAIR` & `InfBase` | 38.27% | 188 | 188 / 0 / 19 |
| `O2B` | `InfMovieEncoder`, `MprAcsr` & Movie/Open Gate | 60.00% | 14 | 14 / 442 / 9 |
| `O2C` | `ObjEffect`, `InfAVEFCT`, `InfDecoder` & Still | 43.74% | 21 | 21 / 0 / 61 |
| `O2D` | `ObjRenderer`, `ObjDisplay` & `HighlightManager` | 46.06% | 35 | 35 / 59 / 7 |
| `O2E` | `ObjSpeaker`, `AudioProcessor` & `ObjMixer` | 55.00% | 14 | 14 / 2 / 12 |
| `O2F` | USB, PTP, Network & External Interfaces | 42.77% | 48 | 48 / 74 / 18 |
| `O9R` | Residue: unclassified tags, exports, imports & functions | 20.19% | 58,992 | 630 / 1,247 / 1,363 |

</details>

<details>
<summary><strong>3. <code>ILCE-6700</code> CP Static Census (<code>cpapp-b.bin</code>, 41.31% overall — 13 domains)</strong></summary>

- **Global Denominators:** `3,151` registers (`46.83%`: `1,935` DECODED, `1,202` LOCATED, `14` RESIDUE; `2,591` unverified), `4,099` functions (`53.21%`: `3,293` DECODED, `801` LOCATED; `3,536` unverified), `175` pages (`43.29%`: `91` LOCATED, `74` DECODED, `10` CONTRACT), `194` INTIDs (`42.68%`), `280` tasks (`27.50%`: `260` LOCATED), `22` contracts (`28.86%`).
- **Queued Mass Batches (from [docs/A6700_CP_RESEARCH_MAP.md](A6700_CP_RESEARCH_MAP.md)):**
  - **Local-model / Unicorn-verified batches (`E9566+`):** ~**470 PIPE full-register writers** (`PIPE` is at `38.25%` with `1,003` LOCATED items).
  - **Page-level escalation (stronger model):** `0xf3830000`, `0xf3850000`, `0xf3822000`, `0xf3832000`, `0xf3922000`, `0xf3932000`, register `0xf3411304`.
  - **Haiku / Census gaps:** `0xf3a50000` (9 regs), `84` LOCATED trampoline tasks (`0x4b..0x73`, `0x7d..0xaa`), `107` LOCATED `f4808000` registers, `9` failed items back at `LOCATED` (`0x007942a8`, `0xf5410214`, `0x005897fc`, `0x00afe89a`, `0xf300c304`, `0xf811e700`, `0xf67800c4`, `0xf678000c`, `0xf3932204`), plus unverified Round-5 `DECODED` items.

| Domain | Maturity | Functions | Registers | Pages | INTIDs | Tasks |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `VPH` (VPH / VFXMIX / DPL display) | 59.36% | 2,310 | 897 | 31 | 14 | 0 |
| `JPG` (JPEG codec) | 60.68% | 1 | 36 | 16 | 5 | 0 |
| `GPE` (cpgpe / CGL) | 65.00% | 6 | 12 | 2 | 4 | 0 |
| `PIPE` (cp-pipe pipeline block) | 38.25% | 1,122 | 485 | 3 | 1 | 1 |
| `ISP` (ISP / imaging pipeline) | 34.44% | 55 | 168 | 24 | 30 | 0 |
| `SCU` (SCU, clock/reset & GIC) | 52.28% | 52 | 59 | 6 | 0 | 0 |
| `TMR` (Timers & watchdog) | 43.92% | 16 | 7 | 2 | 11 | 0 |
| `LINK` (Link, PCIe & DMAC) | 43.37% | 3 | 14 | 4 | 18 | 0 |
| `AIF` (AIF/AIC, TDL & DMA) | 43.62% | 159 | 944 | 52 | 29 | 0 |
| `STOR` (HS block, OSPI & Adam) | 50.32% | 245 | 339 | 15 | 0 | 0 |
| `PERI` (ADC, GPIO, SIO, UART, I2C, SSI) | 52.86% | 75 | 48 | 5 | 23 | 0 |
| `LDR` (Loader / mailbox RAM) | 75.00% | 6 | 17 | 1 | 0 | 0 |
| `RES` (Unattributed device pages) | 35.11% | 49 | 125 | 14 | 59 | 279 |

</details>

<details>
<summary><strong>4. <code>ILCE-7M3</code> <code>av-cam.bin</code> (FW 4.04, 64.50% overall — full-frame <code>IMX410</code> map)</strong></summary>

- **Image:** `av-cam.bin` SHA-256 `e1b0f84e...`, ORIL base `0x635c6000`, `322` commands at `0x1173ca0` ([docs/avcam-map-a7m3/avcam_progress.md](avcam-map-a7m3/avcam_progress.md)).
- **Weighted Metrics:** ABI & boot `74.12%` (`17`), commands `96.02%` (`322`), `[TAG]` subsystems `42.40%` (`759`), candidate functions `51.38%` (`57,567`), MMIO pages `62.03%` (`177`).

| Domain | Title | Maturity | Functions | Commands | Tags | MMIO |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `1A` | ORIL boot, RTOS kernel and task scheduler | 52.11% | 59 | 0 | 4 | 36 |
| `1B` | Linux-LIRO boundary, UIPC/ADF/SDF and command dispatcher | 68.48% | 209 | 322 | 11 | 0 |
| `1C` | DMM memory map, cache and DMA coherency | 58.75% | 8 | 0 | 3 | 5 |
| `2A` | Mode sequencer, camera state machine and diagnostics | 53.56% | 27 | 0 | 25 | 0 |
| `2B` | Sensor readout timing and P2S | 43.82% | 193 | 0 | 5 | 51 |
| `2C` | ISP, imaging pipeline and AE/AF/AWB front end | 32.24% | 161 | 0 | 30 | 19 |
| `2D` | Still/video encoders, RAW develop and AIF DMA | 41.79% | 100 | 0 | 17 | 3 |
| `2E` | Display, EVF/LCD, HDMI, CEC and audio | 45.23% | 52 | 0 | 10 | 26 |
| `2F` | Peripherals, sub-micro, E-mount lens and touch | 36.31% | 75 | 0 | 25 | 22 |
| `9R` | Residue: unclassified tags, pages and functions | 51.55% | 56,683 | 0 | 629 | 15 |

</details>

<details>
<summary><strong>5. <code>viewUnified2.so</code> (85.31%), <code>ILCE-6400</code> <code>av-cam.bin</code> (96.07%), & <code>dfeout</code> (96.07%)</strong></summary>

- **`viewUnified2.so` (`85.31%`):** High-leverage remaining domains are **`V2F`** (Network/BT/USB/HDMI, `66.49%`, `72` fns), **`V2A`** (Panel display patterns & 3:2/16:9 aspect, `68.39%`, `181` fns), **`V1A`** (`69.66%`, `177` fns), **`V2D`** (Focus/AF/Magnify, `69.76%`, `163` fns), **`V2E`** (Playback/Index/Rating, `69.91%`, `170` fns), and **`V9R`** (`67.68%`, `29,712` fns).
- **`av-cam.bin` (`96.07%`):** Remaining named shards are **`1C`** (DMM memory map, cache & DMA coherency, `79.48%`, `336` fns), **`2B`** (IMX284 sensor, readout timing & P2S, `83.93%`, `167` fns), **`2A`** (Mode sequencer & state machine, `84.44%`, `20` fns), and **`9R`** (`88.77%`, `56,782` fns).
- **`dfeout` (`96.07%`):** Almost complete (`O1A` `94.70%`, `O2D` `96.82%`, `O9R` `0.00%`).

</details>

---

## 3. Track B — All 44 Non-Done Knowledge-Map Frontiers

Across `60` total frontiers, `16` are `done` and **`44` remain active** (`32` open, `8` not-started, `3` blocked-on-user-go, `1` in-progress).

<details>
<summary><strong>Complete Table of 44 Non-Done Frontiers (Grouped by Area)</strong></summary>

| Area | Frontier | State | Title |
| :--- | :--- | :--- | :--- |
| `a6000-emulator` | `F01` | `open` | Synthetic NAND parity with a real body |
| `a6400a-acquisition` | `F01` | `open` | Remaining ILCE-6400A flash boundary |
| `bionz-xr` | `F01` | `open` | ILCE-6700 service-mode entry |
| `firmware-dumps` | `F01` | `open` | Acquisition provenance and a6100 partition roles |
| `firmware-dumps` | `F02` | `open` | ILCE-6700 second pass and nflasha23 |
| `firmware-dumps` | `F03` | `open` | Cleanup and camera state after the 2026-11-29 full run |
| `ghidra-a6700` | `F01` | `open` | Reconcile the program counts of the shared project |
| `ghidra-a6700` | `F02` | `open` | Confirm which cpapp-b.bin program each record used |
| `hardware-live` | `F01` | `blocked-on-user-go` | Reserved first MiB: what is at 0x000F8000 and what else may be read? |
| `hardware-live` | `F02` | `not-started` | Sigma lens capability through a passive mount-bus capture |
| `hardware-live` | `F03` | `not-started` | First GPU job from new code on a physical ILCE-6400 |
| `imaging-pipeline` | `F01` | `open` | From RCRAW enable to an actual RAW/high-bit-depth recording |
| `imaging-pipeline` | `F02` | `not-started` | Android Vulkan SpektraFilm darkroom prototype in CinemaHUD |
| `imaging-pipeline` | `F03` | `not-started` | Mobile fotufilm-engine Metal & batched-Vulkan 36-exposure ARW2 roll prototype |
| `imaging-pipeline` | `F04` | `open` | Derive ILCE-6400 VPH LCD calibration .data slots and observe in QEMU |
| `l2-kernel-boot` | `F01` | `open` | ObjMic replay and multi-core av-cam on UnicornMachine |
| `l3-userspace` | `F01` | `open` | Advance DefRootView past the transparent root view |
| `menu-touch-ui` | `F01` | `open` | Menu Touch Full child lookup: getSubItemByIndex (ILCE-6400A) vs getSubItemBySRNum (ILCE-6400) |
| `menu-touch-ui` | `F02` | `open` | ILCE-6400 dial direction, notches per event, mode dial and zoom ring ids |
| `menu-touch-ui` | `F03` | `not-started` | First camera read of the UI language, then optional reporting by WiFiSync |
| `mods` | `F01` | `not-started` | 36-exposure FilmRoll.mod counter and zero-scratch roll streaming |
| `mods` | `F02` | `open` | WiFiSync across the camera's power-save suspend |
| `mods` | `F03` | `open` | One RAM app contract across bodies and builds, with more memory per app |
| `platform-multidevice` | `F01` | `open` | Universal target selection |
| `qemu-a6400` | `F01` | `open` | Stock playback, still capture and remaining controls in QEMU |
| `qemu-a6700` | `F05` | `open` | Firmware wait after GPE init and the unmask |
| `qemu-a6700` | `F07` | `open` | Queue 0x86F PCIe transport and GPS allocations |
| `qemu-a6700` | `F12` | `open` | First content frame: the ring freezes at the ADF 0x016a reply after clear |
| `qemu-a6700` | `F14` | `open` | CP Backup generation: block 0 live/inconsistent, block 1 self-consistent |
| `qemu-a6700` | `F17` | `in-progress` | AP-CP link: first CP bank-A publish DONE; AP-side consumption and relay open |
| `qemu-a6700` | `F18` | `open` | CP after tsk_init: AIF/AIC port family mapped; CAMTDL touches remain |
| `qemu-a6700` | `F20` | `open` | Stage-1 display-scanout tap: per-draw log and runner summary added |
| `qemu-a6700` | `F23` | `open` | CP first-touch chain after 0xF34000A0: CamTdl, TdlAif, CAMTDL0/1/2 AIC ports |
| `qemu-a6700` | `F25` | `open` | CP CAM_INIT NULL store (tid 0x9a): item 0x6C fixed; abort moved to 0x00FA007B |
| `qemu-a6700` | `F26` | `blocked-on-user-go` | AP DWC3 port: PHY poll returns -110; gadget bind blocked on diagnostic go-ahead |
| `qemu-a6700` | `F27` | `open` | rm2 binding: root binding open; SD slot stand-in needs documented Backup record |
| `qemu-a6700` | `F28` | `open` | AP VFX completion: comp-count seed and done source unknown |
| `qemu-a7c` | `F1` | `open` | Source of the 'Camera Error' dialog after live view on sony-a7c |
| `qemu-a7c` | `F2` | `open` | Post-ch51 shooting-mode UI key handling, capture pipelines, and MLV2_TARGET_A7C_203 |
| `storage-sd-backup` | `F01` | `not-started` | Zero-scratch read-only DCIM/100MSDCF USTAR streaming from /dev/mmca1 |
| `usb-emulated` | `F01` | `open` | Stock USB startup inside the emulators |
| `usb-ep0` | `F01` | `blocked-on-user-go` | Run B26: does the status pre-arm remove the 5 s stall? |
| `usb-ep0` | `F02` | `not-started` | After EP0: sensor video into UVC streaming endpoint 0x82 |
| `wifi-and-remote` | `F01` | `open` | Send to Smartphone .ARW original availability and HTTP throughput |

</details>

---

## 4. Track C — Knowledge-Map Deep-Review Backlog (`2,098` Records Waiting)

From `./venv/bin/python -m tools.research.knowledge_map todo`, only `l2-kernel-boot` (`88/88`) and `usb-ep0` (`55/55`) are 100% deep-reviewed. Almost **85%** of evidence records await deep-review verification/consolidation:

| Area | Deep-Reviewed / Total | Waiting | Volume | Priority |
| :--- | :---: | :---: | :---: | :--- |
| `qemu-a6400` | `84 / 1,202` | `1,118` | `15,975 KiB` | High (largest corpus) |
| `imaging-pipeline` | `0 / 783` | `783` | `11,006 KiB` | High (0% reviewed) |
| `qemu-a6700` | `65 / 314` | `249` | `3,299 KiB` | High (active co-sim) |
| `usb-composite` | `0 / 164` | `164` | `708 KiB` | Medium |
| `l3-userspace` | `14 / 169` | `155` | `1,810 KiB` | Medium |
| `menu-touch-ui` | `0 / 65` | `65` | `416 KiB` | Medium |
| `mods` | `0 / 61` | `61` | `651 KiB` | High (tracks active mods) |
| `platform-multidevice` | `0 / 34` | `34` | `268 KiB` | Medium |
| `native-debugger` | `0 / 32` | `32` | `160 KiB` | Low |
| `a6400a-acquisition` | `0 / 22` | `22` | `284 KiB` | Low |
| `storage-sd-backup` | `0 / 22` | `22` | `170 KiB` | Low |
| `hardware-live` | `15 / 33` | `18` | `194 KiB` | Medium |
| `wifi-and-remote` | `0 / 18` | `18` | `212 KiB` | Medium |
| `ghidra-a6700` | `10 / 10` | `0` | `0 KiB` | Complete (`2026-12-07`) |
| `firmware-dumps` | `9 / 9` | `0` | `0 KiB` | Complete (`2026-12-07`) |
| `usb-emulated` | `48 / 48` | `0` | `0 KiB` | Complete (`2026-12-07`) |
| `qemu-a7c` | `8 / 8` | `0` | `0 KiB` | Complete (`2026-12-07`) |
| `a6000-emulator` | `2 / 2` | `0` | `0 KiB` | Complete (`2026-12-07`) |
| `bionz-xr` | `1 / 1` | `0` | `0 KiB` | Complete (`2026-12-07`) |

---

## 5. Track D — Multi-Body Mod Parity & New Mod Opportunities

### 5.1 Mod Manager Catalog Matrix (`6` Supported Targets)

| Target ID | Camera / FW | Built / Total | Verified | Device-Tested | Missing `.mod` Builds / Gaps |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `ilce_6400` | `ILCE-6400` 2.00 | **12 / 12** | `4` | `2` (`FilmSimulations`, `FilmPost`) | All built; hardware tests open for `Cine422`, `SilentShutterUnlock`, `OpenGate*`, `RearLcd60fps`, `WiFiSync`, `ModsUI` |
| `ilce_6400a` | `ILCE-6400A` 1.01 | **12 / 12** | `0` | `0` | Port `FilmSimulations.mod` (`LVM2`) + `Cine422` + `SilentShutterUnlock` + `ModsUI` |
| `ilce_7c_203` | `ILCE-7C` 2.03 | **13 / 13** | `0` | `0` | Built & Unicorn-verified; physical `ILCE-7C` 2.03 hardware tests open (`E0844` USB Senser boundary) |
| `ilce_7m3` | `ILCE-7M3` 4.04 | **12 / 12** | `0` | `0` | Built (`E0842`/`E0843` real-body MLv2 nav validated); `SilentShutterUnlock`, `ModsUI`, `HelloA7M3` + `FilmPost` Follow-mode capture open |
| `ilce_6100` | `ILCE-6100` 1.00 | **1 / 7** | `1` | `0` | `6` unbuilt on disk (`open_gate_32`, `open_gate_sensor`, `classic_chrome`, `film_texture`, `menu_touch_full`, `arrivederci`); needs `FilmSimulations` (`LVM2`) & `FilmPost` |
| `ilce_7c` | `ILCE-7C` 2.00 | **1 / 2** | `0` | `0` | `menu_touch_full` missing (`9` unverified sites; awaits FW 2.00 user-space dump) |

**Other Mapped Bodies (`5` additional bodies without full Mod Manager catalog yet):** `ILCE-6600` (1.10), `ILCE-7RM3A`, `ILCE-7RM4A` (1.13 — has QEMU `ModsTabLook`, `MenuTouchFull`, `RearLcd60fps`, `DcvSoft`), `ZV-E10` (2.02/2.03 — `MenuTouchFull` direct RAM + `ISO Min SS`), `DSC-RX100M7` (1.00 Phase B core), `ILCE-6000` (3.21 `CXD90014`).

### 5.2 Prioritized New Mod Candidates ([MOD_OPPORTUNITIES_CXD90045.md](MOD_OPPORTUNITIES_CXD90045.md))

1. **`RearLcdColorCal.mod` (P1, Frontier `imaging-pipeline:F04`):** 11-bit LCD-only VPH hardware calibration (`0xF3445300` 3×3 Q2.9 CCM + `0xF3445400` 3×33 11-bit 1D LUT; `D65`, `Apple P3`, `Outdoor Hi-Con`, `Low-Sat`) without affecting recorded JPG/RAW/MP4 or HDMI. Starting VMAs already mapped (`0x63A27374` / `0x63A27724` on `ILCE-6400`).
2. **`AspectGuides.mod` (P2):** Pure `im.elf` RGBA4444 framing masks (`2.39:1`, `2.35:1`, `16:9`, `4:3`, `1:1`, `9:16` + rule-of-thirds) using `GEN_CacheInsImg` / `WidgetBase::onAnimate` — pairs directly with `OpenGate32`.
3. **`CustomShutterSound.mod` (P3):** Clean-room `.WAV` → Sony `24 kHz` `F0` 32-byte block encoder using `ObjSystemSound` (`E8502`) from SD (`A:/...`).
4. **`LiveColorPad.mod` (P4):** Long-press `Fn`/`C1` floating 2D Color/Tone & WB Shift touch pad.
5. **`FilmRoll.mod` + Zero-Scratch SD Streaming (`mods:F01` / `storage-sd-backup:F01`):** 36-exposure roll counter + `/dev/mmca1` USTAR streaming.
6. **`MenuTouchFull` Upgrades (`menu-touch-ui:F01`..`F03`):** Fn 2×6 quick grid, Playback swipe/zoom/pan gestures, 180° flipped-LCD inversion, and `ILCE-6400` dial/zoom-ring IDs.
7. **`mlv2` Universal Cross-Body ABI (`mods:F03`):** Shared soft-float ELF ABI gate + larger per-app RAM budget.

---

## 6. Track E — Emulators & Hardware Modeling (QEMU + Unicorn)

- **`sony-a6700` AP+CP Co-Simulation (Windows/WSL host preferred; [NEXT_SESSION.md](a6700-cp/NEXT_SESSION.md)):**
  1. Unblock **`E9553` open boundary**: load rung `e9553-e29500`, trace `scr0039_boot_controller::process_power_on` (`0x28d6aa8`) + `model_api` callees + libc wait primitive on event `0x01000081`.
  2. **VPH / VFXMIX model (`F28` / `E9480`–`E9481`):** IRQ/frame core (`+0x00A0/A4/A8`, INTIDs `0xC5`/`0xC6`) + AIC plane ports so pixels reach the panel.
  3. **Playback (`cp-jpeg=on`, `E9464`/`E9470`):** First firmware-driven JPEG decode in co-sim once step 2 passes.
  4. **Adam G8+ (`E9428`):** Answer `LoadFile /system/adam_app.bin` (`0x80BD017A`) -> G9..G17.
  5. **Replace PROBE stand-ins** (`cp-seq-probe-zero-sync`, `cp-front-key`, `cp-front-media`, `cp-udate`, `ap-keys`), close **`F26`** (DWC3 PHY poll `-110`, gated on user GO), and decode CP `osdTrans 0x2002` (`E9552`).
- **`sony-a7c` QEMU (`qemu-a7c:F1`..`F2`):**
  - Isolate the `Camera Error` dialog (F1). F2 is verified on virtual SD for Fn, two-second RAW + JPEG and XAVC S movie output ([E0892](evidence/0892-ilce-7c-203-self-timer-and-media-output.md)).
- **`sony-a6400` (`qemu-a6400:F01`):**
  - Extend F01 to `AVCHD` and remaining controls, fix residual `1/6` pre-`CamPig1` timing edge, and couple `RdcW0` Bayer DRAM frames into live `CamCore`/`IDT_CAM` ISP runs.
- **`UnicornMachine` L2 & `InterpreterProbe` L3:**
  - Replay captured `nflasha3` past `ObjMic` wait + bring CPUs 1–3 online (`l2-kernel-boot:F01`).
  - Qualify external `av-cam.bin` / `UPM` / `ObjPower` producers to advance `DefRootView` past transparent `viewRootPowerSw.uxc` (`l3-userspace:F01`).

---

## 7. Track F — Imaging, Film Sims, Open Gate, WiFiSync, UVC/PTP & Companion Apps

- **Imaging & Film Sims (`docs/plans/film-sim-quality-plan.md`, `E0823`):**
  - Verify Movie `PP Off` ISP slot on `ILCE-6400` and measure baked-in `PP8` `.MP4` clip color/exposure parity vs Live View (`E0823`).
  - Finish `bionz-fit` / `bionz-gpu` tuning and Android/Mobile prototypes (`SpektraFilm` Vulkan `F02`, `fotufilm-engine` Metal/Vulkan 36-roll `F03`, and `gen_mods_catalog.py` French translation sync for `ModsUI`/`Cine422`/`SilentShutterUnlock`).
- **Open Gate 3:2 & `RCRAW` (`imaging-pipeline:F01`):**
  - Advance from `RCRAW` enable to actual high-bit-depth / RAW recording; supervised on-camera `OpenGate32` / `OpenGateSensor` MP4 clip test (`5.1K True 4K` → `Full-FOV 2K` → `6K Reg01 Full`).
- **WiFiSync (`mods:F02`, `wifi-and-remote:F01`):**
  - Solve camera power-save suspend / Wi-Fi resume (`E2760`) and verify physical 5 GHz HTTP throughput + `.ARW` transfer (`camera_transfer --transcript`).
- **Track B Physical UVC/PTP (`usb-ep0:F01`..`F02`):**
  - Supervised Run B26 (`E0476` EP0 status pre-arm fix, awaiting explicit user GO), then route sensor video into UVC EP `0x82`.

---

## 8. Recommended Mass-Execution Playbook (ROI Tiers & Parallel Streams)

| Priority | Stream / Channel | Hardware Needed? | Host Fit | Why Run This Next |
| :---: | :--- | :---: | :--- | :--- |
| **Tier 1 (#1)** | **`#vcdcodec` (`12.77%`)** — `/usr/codec/vcd_firmware.bin` (MIPS32LE) | None | Mac / WSL | Smallest greenfield binary; directly unlocks 10-bit/4:2:2/VBV/GOP limits, `ILCE-6100` `3240×2160` abort root cause, and non-stub movie encoding |
| **Tier 1 (#2)** | **`#spica` (`44.63%`)** — SPICA / CCNR (`0xF3810000`/`0xF3850000`) | None | Mac / WSL | Directly unblocks **4K 3:2 Open Gate `YC_PIN` handoff**, 6K→4K taps, and movie sharpening/CCNR control |
| **Tier 1 (#3)** | **`#dmm-ko` + `#idtdmm` (`29.26%`)** — `dmm.ko` + `IDT_CAM ↔ DMM` | None | Mac / WSL | Small `.ko` binary; unlocks Open Gate / 10-bit frame pools, `sony-a7m3` (`E0796`) / `sony-a7c` `ERR_DMM 0xe0b00`, UVC buffers, and larger mod RAM (`mods:F03`) |
| **Tier 1 (#4)** | **`#libmpr` (`30.91%`)** — `M2D`/`M1C`/`M2B`/`M2C` | None | Mac / WSL | Lowest-coverage active BIONZ X map; unlocks arbitrary-aspect MP4 muxing (`tkhd`/`stsd`) and cross-body encoder parameters |
| **Tier 2** | **`cpapp-b.bin` (`41.31%`)** + **`#libobj` (`37.94%` targeted `O2B`/`O2A`/`O2F`/`O1A`)** + **`avcam-map-a7m3` (`64.40%`)** | None | Mac / WSL | Pushes `ILCE-6700` CP census via ~470 `PIPE` writers, unlocks universal `im.elf` hooks, and advances full-frame `IMX410` mods |
| **Tier 2** | **Knowledge-Map Deep-Review Sweep** (`imaging-pipeline` `0/783`, `mods` `0/61`, `qemu-a6400` `84/1,202`) | None | Mac / WSL | Turns `2,098` unreviewed records into audited claims & catches stale attributions |
| **Tier 2** | **New Offline Mod Builds** (`RearLcdColorCal.mod`, `AspectGuides.mod`, `CustomShutterSound.mod`, `ilce_6100` ports) | None (Unicorn/QEMU) | Mac / WSL | High user-facing value; `ilce_6100` (`1/7`) and `RearLcdColorCal` (`F04`) have pinned starting addresses |
| **Tier 2** | **`sony-a6700` Co-Sim (`E9553` -> `VPH` -> `cp-jpeg`) & `sony-a7c` `S1` Capture** | None (QEMU) | Windows+WSL (`a6700`), Mac/WSL (`a7c`) | Moves both flagship QEMU machines to full interactive capture/playback |
| **Tier 3** | **`#uxcscn` (`0%`)** — `.uxc` UI scene/screen containers | None | Mac / WSL | Scaling multiplier: auto-discovers touch/widget rects across bodies without hardcoding coordinates |
| **Tier 4** | **`#viewunified2` (`85.31%` targeted)** & **`#def-output` (`96.07%`)** + **Physical Camera Qualification** | **Physical Body + User GO** | USB / SD | `#viewunified2`/`#def-output` are nearly complete; physical runs promote `Emulator only` / `Experimental` mods & Run B26 |
