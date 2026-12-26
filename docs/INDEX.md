# Documentation Index

Central navigation map for the Sony BIONZ X (`CXD90045`) universal emulator and reverse-engineering platform.

For subject lookups (an address, symbol, device, or "is E0xxx still valid?") use the [knowledge map](map/README.md) first: `python -m tools.research.knowledge_map query <term>`. All evidence records are indexed across 31 areas; see the area table in the map README and [CODE_STRUCTURE.md](CODE_STRUCTURE.md) for the full agentic codebase & mass-research orientation map.

## 1. Architecture & Multi-Device Platform

| Document | Purpose |
| --- | --- |
| [CODE_STRUCTURE.md](CODE_STRUCTURE.md) | Agentic codebase & mass-research map: mandatory lookup sequence, 31 knowledge-map areas, 11 binary/subsystem shard maps, tools, emulators, SMOD v2 wiring, hardware red lines, and CI guardrails |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Layered system architecture (`targets/`, `machine/`, `devices/`, `execution/`, `images/`, `trace/`, `frontend/`) and L0–L3 emulation levels |
| [PLATFORM_MODEL.md](PLATFORM_MODEL.md) | Cross-model `CXD90045` evidence across 13 bodies and 9 kernels (`E0477–E0489`) |
| [ADDING_A_BIONZX_CAMERA.md](ADDING_A_BIONZX_CAMERA.md) | Step-by-step L0–L3 guide for adding support for a new camera body |
| [architecture/multi-device-abstraction.md](architecture/multi-device-abstraction.md) | How `TargetProfile`, `BootLayoutSpec`, and `kallsyms` drive `UnicornMachine` and `InterpreterProbe` without hardcoded `a6400` constants |
| [architecture/l2-kernel-boot-and-mmu.md](architecture/l2-kernel-boot-and-mmu.md) | L2 full-system kernel boot (`EXBL`, `ARM-CXD900X0`, `kemco`/ATAGS, `UC_TLB_VIRTUAL`, ARMv7 aborts, Thumb `ret_to_user`) |
| [architecture/l3-userspace-and-ipc.md](architecture/l3-userspace-and-ipc.md) | L3 user-space `im.elf` execution, OSAL/UIPC queues, `MWF::ObjMsg`, `--thread-timeslice`, and `stella HeapAllocator` findings |
| [architecture/hardware-and-partitions.md](architecture/hardware-and-partitions.md) | `nflasha` flash partition layout, GPES `SMAPH-S30` BAR `0xF1000000`, OSD A/B display, and DWC3 EP0 USB gadget notes |
| [FIRMWARE_BATCH_MAP.md](FIRMWARE_BATCH_MAP.md) | Cross-body firmware batch inventory and extraction mapping |
| [EMULATOR_ENHANCEMENT_GUIDE.md](EMULATOR_ENHANCEMENT_GUIDE.md) | Guide for adding opt-in guest/device contracts across Unicorn and QEMU |

## 2. Current Status & Workflows

| Document | Purpose |
| --- | --- |
| [CURRENT_STATE.md](CURRENT_STATE.md) | Dated checkpoints for L2 boot, L3 user space, physical UVC/PTP, QEMU and multi-device research |
| [AVCAM_RESEARCH_MAP.md](AVCAM_RESEARCH_MAP.md) | `av-cam.bin` Phase 0 output: measured ORIL profile, ten domain shards, and the deep research required per area (`E0759`) |
| [DFEOUT_RESEARCH_MAP.md](DFEOUT_RESEARCH_MAP.md) | DFE output-path (formatter → Mwrap → RdcW0) static mass research: register-site census over `av-cam.bin`, nine domain shards, 21 research contracts and the per-area next phases |
| [A6700_CP_RESEARCH_MAP.md](A6700_CP_RESEARCH_MAP.md) | ILCE-6700 CP (`cpapp-b.bin`) static mass research: 13 domain shards over device pages, registers, accessor functions, INTIDs, tasks and 22 contracts with a fail-closed dashboard, verifier marks, simulator-priority classes and a ranked list of the next unmodelled stops (`E9510`, `E9520`) |
| [VCDCODEC_RESEARCH_MAP.md](VCDCODEC_RESEARCH_MAP.md) | VCD codec CPU (IMOLA, MIPS32LE) & ZIMA SABIN mass research (`80.03%` raw / `91.12%` curated active, `45/58` SABIN `SPEC_READY`): shards over boot/runtime, exception/ISR, mailbox IPC, AVCE limits, VBB format, SPS/PPS/VUI, ZIMA PE VLIW replays (`E3600017`–`E3600021`), and physical `ILCE-7C` FW 2.03 bitstreams + Tier 2 49-file digest parity (`E3600022`, `E3600023`) |
| [SPICA_RESEARCH_MAP.md](SPICA_RESEARCH_MAP.md) | SPICA/CCNR imaging and display block static mass research: core and CCNR block shards, the dual-stripe split and the YC pin handoff, with a fail-closed dashboard |
| [IDTDMM_RESEARCH_MAP.md](IDTDMM_RESEARCH_MAP.md) | IDT_CAM and DMM pool static mass research: IDT header/directory, mode geometry and init boundary, DMM extent map, open-gate budgets and handle ABI, with a fail-closed dashboard |
| [LIBMPR_RESEARCH_MAP.md](LIBMPR_RESEARCH_MAP.md) | `libmpr.so` (`ILCE-6400` 2.00) static mass research: 10 domain shards (`M1A`–`M9R`), ELF ABI/imports/exports/tags/functions, with a fail-closed dashboard ([Trace XAVC, MCF and DCF chapter position handling](evidence/2300022-chapter-position-width-and-status.md)) |
| [LIBOBJ_RESEARCH_MAP.md](LIBOBJ_RESEARCH_MAP.md) | `libObj.so` (`ILCE-6400` 2.00) static mass research: 10 domain shards (`O1A`–`O9R`), `DefRootView`, `WidgetLayouter`, `InfMovieEncoder`, with a fail-closed dashboard |
| [UXCSCN_RESEARCH_MAP.md](UXCSCN_RESEARCH_MAP.md) | `.uxc` / `.uxd` UI scene & resource containers (`#uxcscn`): 7 domain shards (`X1A`–`X9R`) over 228 containers and 12 `libObj.so`/`viewUnified2.so` anchors, with a fail-closed dashboard |
| [UXC runtime loading & native widget contracts (E9905)](evidence/9905-uxc-runtime-loading-and-native-widget-contracts.md) | `ResourceManager::setDatabase` (`global.xdb`), `libra::getArchive` 8-slot LRU cache, cross-body `WidgetLayouter::getWidget` / `GEN_Panel` / `GEN_Label` contracts, `src/a6400/uxc_codec.py`, `tools/uxc_patcher.py`, `tools/research/uxc_overlay_probe.py`, and `tools/research/film_texture_dsp.py` |
| [VIEWUNIFIED2_RESEARCH_MAP.md](VIEWUNIFIED2_RESEARCH_MAP.md) | `viewUnified2.so` (`ILCE-6400` 2.00) static mass research: 10 domain shards (`V1A`–`V9R`), panel aspect, Movie REC, and external UI, with a fail-closed dashboard |
| [avcam-map-a7m3/](avcam-map-a7m3/) | `ILCE-7M3` FW 4.04 `av-cam.bin` 10-shard cross-body static census and progress dashboards |
| [mass_research_backlog.md](mass_research_backlog.md) | Tier 1–4 mass-research backlog, 12-row binary maturity dashboard, and per-shard backlog breakdown |
| [remaining_opens.md](remaining_opens.md) | Remaining open items across Tiers 1–4 (`U-01`–`U-14` coverage ledger + Streams 1–4) tagged by QEMU / hardware dependencies (`QEMU-NONE`, `QEMU-READY`, `QEMU-MODEL-GAP`, `HW-ONLY`) |
| [Tier-0 QEMU baseline & Tier-1 strict-bar recalibration (E0861, E0884–E0887)](evidence/0886-tier1-strict-bar-grade-recalibration.md) | macOS QEMU 11.1.3 snapshots & TCG plugin ([E0861](evidence/0861-macos-qemu-tier0-baseline-snapshots-tcg-trace-and-multibody-boot.md)), 4-body `dmm.ko` & `libmpr.so` Unicorn replays ([E0884](evidence/0884-dmm-4body-unicorn-budget-matrix-and-cross-body-consumer-census.md), [E0885](evidence/0885-libmpr-unicorn-object-replay-and-capstone-m9r-ledger.md)), MIPS32 `vcd_firmware.bin` replay ledger ([E0887](evidence/0887-vcdcodec-mips32-unicorn-replay-ledger-and-sabin-subimage-decode.md)), and strict-bar recalibration (`E0886`) |
| [ILCE-6700 AP queue-0 stall & snapshots (E9566, E9567)](evidence/9567-a6700-ap-ui-stall-is-a-queue-0-sequence-blocked-in-a-cp-request.md) | Co-sim `process_power_on` stall root cause (`sequence_boot` queued behind queue-0 `send_and_wait_cmp_i` waiting on CP reply; closes `E9553` boundary) and Setting Backup-generation check ([E9566](evidence/9566-a6700-live-state-snapshots-and-backup-generation-check.md)) |
| [DFEOUT_CALL_CONTEXT.md](DFEOUT_CALL_CONTEXT.md) | DFE output-path call-context and register-sequencing reference companion to `DFEOUT_RESEARCH_MAP.md` |
| [DEVELOPERS.md](DEVELOPERS.md) | Developer entry point: quick start, the two emulators, what does not work yet, and where to go next |
| [REPOSITORY.md](REPOSITORY.md) | Repository layout, module launch paths, and structural CI checks |
| [TESTING_STANDARD.md](TESTING_STANDARD.md) | Six-tier BIONZ Verification & Test Standard and stdlib-only `src/a6400/testing/` helpers |
| [HOST_SWITCHING.md](HOST_SWITCHING.md) | Cross-machine Git + Syncthing `.stignore` setup across Windows, WSL, and macOS |
| [CONTAINER_WORKFLOW.md](CONTAINER_WORKFLOW.md) | Pinned Linux RE container workflow (Ghidra 12.2, gdb, unblob) |
| [LAYOUT_MIGRATION.md](LAYOUT_MIGRATION.md) | 2026-11-28 move to `apps/`, `emulators/`, `research/`: old path to new path, local untracked files |
| [plans/](plans/) | Research and feature plans, including the [open-gate rounds](plans/open-gate/README.md); plans are not evidence |
| [evidence/notes/](evidence/notes/README.md) | Unnumbered dated notes with findings (motion sensor, L3 OSD progress, a6100 Picture Profiles, FW 2.00 builds, menu inventory), listed in the knowledge map |
| [STATUS_LABELS.md](STATUS_LABELS.md) | The three status labels for mods, kits and cameras, and the standard mod README header |
| [map/CLAIM_DISCIPLINE.md](map/CLAIM_DISCIPLINE.md) | What counts as delivering a backlog outcome: the [claim-coverage ledger](map/coverage.toml), its verdicts and gaps, and the `claim_coverage --check` gate that rejects a status claim the evidence does not support |
| [porting/PORT_NOTES_TEMPLATE.md](porting/PORT_NOTES_TEMPLATE.md) | Record to fill when porting a mod or kit to another body |
| [RELATED_REPOSITORIES.md](RELATED_REPOSITORIES.md) | Agent-facing catalog of related Sony research repositories, starting points, provenance rules and cross-model transfer limits |
| [Adapted ZV-E10 menu integration](ZVE10_ADAPTED_MENU.md) | Explicit upstream QEMU boot profile, checked inputs, native UART replay and VPH scanout checks |
| [External ZV-E10 menu receipt](evidence/external-zve10-menu/README.md) | Contributor-local adapted menu, English screenshots and boundaries; not an upstream stock-boot milestone |
| [ILCE-6000 ISP and look research](a6000/LOOK_MOD_ISP.md) | CXD90014 ISP gamma SRAM, register map, menu relabel and Picture Profile plan, with the [`mods/a6000/look/`](../mods/a6000/look/README.md) tools; not a CXD90045 claim |
| [External ILCE-6000 emulator receipt](evidence/external-a6000-emulator/README.md) | `sony-a6000` (CXD90014) machine, observations against the source build and boundaries; not an a6400 milestone |
| [LIVE_CAMERA_EMULATOR_WORKFLOW.md](LIVE_CAMERA_EMULATOR_WORKFLOW.md) | Safe read-only live camera observation and emulator handoff workflow |
| [NATIVE_USB_DEBUGGER.md](NATIVE_USB_DEBUGGER.md) | Native USB debugger protocol, per-body qualification and safety rules |
| [MOD_LOADER_V2_DESIGN.md](MOD_LOADER_V2_DESIGN.md) | Mod Loader v2 guard, `ML2Q` v2 ASLR relocations, `core.bin` (`CTX_VERSION 7` / `MlBusApi` `BUS1`), RAM-only `.uxc` bind-mounts, and `SMOD v2` runtime specification |
| [PRISM_LINK_QUICKREF.md](PRISM_LINK_QUICKREF.md) | One-page CLI cheat-sheet, global flags, grouped command table, exit codes, and error hints for `prism_link.py` and `prism_check.py` |
| [Prism Link backplane (E2600002–E2600008, E2600013–E2600014)](../mods/prism_link/README.md) | Promoted `SMOD v2` mod (`PrismLink.mod`, `32,672 B` `8b1f43ae...`, `48 KiB` budget, 7 `TGT1` entries / 8 hooks, `flags=0x140`, `PL_ENABLE_ML_CTRL=1`), bidirectional PC Remote (`0x9203`/`0x9205`/`0x9207`/`0x9209`), silent `ViewManager::dispatchEvent` `ui_drain` (`MLV2_BUS_CAP_UI_DISPATCH`), active front-buffer HUD (`osd_src=3`), live USB mode switch (`usb <mode> --apply [--debugger]`), MSC `prism_usb_debugd.elf` (`--wchan`/`--stuck`), report-only `prism_watchd.elf` freeze watchdog (`watchd`), `ui-ping`/`klog`/`tmonitor`/`flight`/`crash-guard`/`crash-bundle`/`trace` telemetry, touchless `a2` cold-boot `stage`, `PLU0` `.uxc`/`.uxd` upload, `tools/research/prism_link.py`, `tools/research/camlink/`, and `tools/research/prism_check.py`; **Verified on camera** for `ILCE-7C` FW 2.03 ([E2600003](evidence/2600003-prism-link-physical-a7c-203.md)–[E2600008](evidence/2600008-prism-link-audit-hardening-and-physical-a7c-verification.md), [E2600013](evidence/2600013-prism-link-phase1-phase2-freeze-hardening-a7c-203.md), [E2600014](evidence/2600014-prism-link-telemetry-slices1-4-and-crash-logging-a7c-203.md)), **Emulator only** for `ILCE-6400` `8.2.5.7` ([E2600002](evidence/2600002-prism-link-dev-backplane.md), [E2600004](evidence/2600004-prism-link-phase2-busv2-and-targets.md)), and [promotion plan](plans/prism-link-emulators-and-promotion.md) |
| [MOD_MANAGER_GUI.md](MOD_MANAGER_GUI.md) | Desktop/Web Mod Manager GUI, 1-click USB / SD-Boot install flows, and ledger restore |
| [ILCE7C_FAST_DEV.md](ILCE7C_FAST_DEV.md) | Fast build, flash, hot-reload, and hardware-test workflow for `ILCE-7C` FW 2.03 |
| [ILCE-7C automated FilmSimulations verification (E0888)](evidence/0888-ilce-7c-203-automated-filmsims-verification.md) | Physical `ILCE-7C` FW 2.03 single-cable `PC Remote` lockstep (`focus-awbl`), touchless `PP Off <-> PP8` suite, fail-closed view hardening, and Stage 2 `.ARW` parity tooling ([plan](plans/film-sims-automated-testing-plan.md)) |
| [Local ILCE-6400A firmware-dump research](CURRENT_STATE.md#local-ilce-6400a-firmware-dump-research) | Verified local captures, artifact paths, and the remaining full-dump boundary |
| [A6400A Jiritsu packet mapping](evidence/0525-a6400a-jiritsu-senser-offline-packets.md) | Packaged service dispatch, Senser/OSAL layouts and reproducible offline packet fixtures; no USB backend |
| [A6400A DMM metadata and lifetime](evidence/0532-a6400a-dmm-metadata-bounds-and-lifetime.md) | Opt-in single-extent metadata, original share/access counters and bounded borrowed raw replies; memory-only sink, USB disabled |
| [REA_WORKFLOW.md](REA_WORKFLOW.md) | Connected REA/provider availability and Ghidra / WSL workflow (`tools.research.rea_wsl_batch`) |
| [QEMU workflow](../emulators/qemu-a6400/README.md) | Reproducible captured boot inputs (`ILCE-6400` and `ILCE-6400A` [E0678](evidence/0678-qemu-ilce-6400a-captured-firmware-boot.md)), native eMMC regression checks, and the later device-model records through the viewfinder console |
| [TOOLCHAIN.md](TOOLCHAIN.md) | Qualified current/legacy research tools, dependency pins, QEMU compatibility checks and rollback |
| [DEPENDENCY_WORKFLOW.md](DEPENDENCY_WORKFLOW.md) | Dependency and call-chain tracing workflow |
| [A6700_ADDRESS_MAP.md](A6700_ADDRESS_MAP.md) | Canonical table translating ELF virtual addresses, file offsets and Ghidra addresses for the ILCE-6700 artifacts; converter `tools.research.a6700_address_map`. |
| [A6700_DUMPING_GUIDE.md](A6700_DUMPING_GUIDE.md) | User how-to for an ILCE-6700 owner: why a full dump is needed, the step-by-step capture with the repo's tool, checking the result, placing files for the emulator, sharing without publishing firmware, FAQ and troubleshooting, with an evidence appendix |
| [REPRODUCE_A6700.md](REPRODUCE_A6700.md) | Reproducing the ILCE-6700 environment from inputs alone: firmware 2.00 / dump (A), Sony GPL kernel source (B), host tools (C) with paths, sizes and SHA-256 (manifest `tools/research/a6700_inputs.toml`), and the one bootstrap command that runs every tool's `ensure_ready()` (`tools.research.a6700_setup`) |
| [A6700_SESSION_SETUP.md](A6700_SESSION_SETUP.md) | Start-of-session checklist for ILCE-6700 (`sony-a6700`) work: `a6700_preflight`, shared Ghidra MCP usage and address conventions, gdb-port and probe rules, where the current reports live |
| [A6700_TOOLS.md](A6700_TOOLS.md) | Reference for `a6700_*` and `cpmap_*` runners, snapshots, link harnesses, and disassembly tools |
| [A6700_SESSION_SETUP.md section 2.10](A6700_SESSION_SETUP.md#210-strmap-first-workflow) | ILCE-6700 strmap-first workflow: `python -m tools.research.a6700_strmap` for string and reference lookups (local-only SQLite, rebuild recipe per machine) |
| [ILCE-6700 findings hub](a6700-cp/FINDINGS.md) | **Start here for ILCE-6700 work.** Always-current summary: platform facts (AP / CP "Cetus" / Adam), every opt-in with status and `-M` string, M0..M9 stop points, corrections and retractions, tooling rules, ranked open questions, E-ID index |
| [ILCE-6700 inventory](a6700-cp/INVENTORY.md) | Maintained hardware/module table per side (AP, CP, Adam, aux MCU): base/IRQ, driver, emulator status (modelled / stub / probe opt-in / missing), opt-in properties, E-IDs, needed-for, next action |
| [ILCE-6700 milestones](a6700-cp/MILESTONES.md) | Dated, evidence-cited list of what the `sony-a6700` simulator has achieved (AP-only OSD/keys/MENU, M5 link, CP Adam gates, co-sim capsrv/`init_hdmi`/OSD present, determinism, Windows+WSL host), with the firmware-rendered images that exist |
| [ILCE-6700 next-session handoff](a6700-cp/NEXT_SESSION.md) | Current stop point per track, built-but-unrun items, exact next steps |
| [ILCE-7M3 next-session handoff](ILCE7M3_NEXT_SESSION.md) | 7M3 fw 4.04 RAM mod pack v7: pins, preset keys (C1 DOBLE / C4 LARGO), Color folder, QEMU recipe and limits, open camera tests, owner rules |
| [ILCE-6700 public sources survey](a6700-cp/PUBLIC_SOURCES_SURVEY.md) | Public chips, datasheets, GPL releases, SDKs; section 7: PCB SY-1131 photo findings |
| ILCE-6700 research notes | [R1](a6700-cp/research/R1-soc-and-cp-identity.md) SoC, CP and Adam identity; [R2](a6700-cp/research/R2-memory-and-flash.md) memory and flash (Micron decodes); [R3](a6700-cp/research/R3-aux-controllers.md) aux controllers; [R4](a6700-cp/research/R4-module-inventory.md) AP blocks and 120 modules; [R5](a6700-cp/research/R5-ldec-and-missing-modules.md) LDEC contract and the 9 "missing" modules |
| ILCE-6700 CP reports | [index](a6700-cp/README.md): loader stage, resource/unit-config, stream link, backup generation, wait map, AP link, loader exec, link protocol, CP DMAC, PL330, display/audio, link harness |
| [TCG_TRACE_WORKFLOW.md](TCG_TRACE_WORKFLOW.md) | Standard workflow: QEMU `savevm`/`loadvm` instant-resume, parameterized TCG tracing (`qemu_tcg_trace`), persistent SQLite/Ghidra symbol index (`symbol_index`), and 13-body signature scanner (`signature_scanner`) |
| [VALIDATION.md](VALIDATION.md) | Differential validation and fidelity rules |
| [GLES TGID completion and shared-memory boundary](evidence/0530-gles-tgid-completion-and-shared-memory-boundary.md) | Original completion/reset and recovery branches; guarded software-shared versus GPU mappings, repeated real-process stop and no claimed frame |
| [Unicorn L3 allocator, GLES init & Sugilite GPU](evidence/0657-unicorn-l3-allocator-gles-init-and-sugilite-gpu.md) | Thumb-2 stale-`ITSTATE` root cause (`1.50B` insns, `0` ownership errors without padding), `sugilite_open` 4-byte + `rm_rqueue_init` 128 KiB init, `24` Sugilite GPU/IRQ 76 jobs, and transparent `viewRootPowerSw.uxc` OSD A/B boundary |
| [Unicorn SIO and GPIO from the QEMU oracle](evidence/0677-unicorn-sio-gpio-oracle.md) | Channel-3 start/done and GPIO port-1 `0x32`, taken from a 64k-record QEMU MMIO capture |
| [Unicorn SYSV/VPH frame clock](evidence/0676-unicorn-sysv-vph-frame-clock.md) | Opt-in port of the QEMU engine-frame clock, panel vsync, and evsel `ext-vd` path that unblocked `ObjMic` on QEMU |

## 3. UVC / PTP & Feature Workstreams

| Document | Purpose |
| --- | --- |
| [UVC_PTP_STATUS.md](UVC_PTP_STATUS.md) | Detailed status of Track B UVC/PTP composite transport |
| [CONTRIBUTING_UVC_PTP.md](CONTRIBUTING_UVC_PTP.md) | Contributor guide for UVC/PTP work |
| [ARCHITECTURE_UVC_MONITOR.md](ARCHITECTURE_UVC_MONITOR.md) | UVC monitor architecture (hash-pinned by `E0348`) |
| [UVC_HANDOVER_PLAN.md](UVC_HANDOVER_PLAN.md) | UVC/PTP handover plan |
| [UVC_A5KU_DEV_GUIDE.md](UVC_A5KU_DEV_GUIDE.md) | A5KU DWC3/UVC composite development guide |
| [F8_REPEAT_PROBE_RUNBOOK.md](F8_REPEAT_PROBE_RUNBOOK.md) | Controlled repeat-probe runbook for UVC/USB validation |
| [OPEN_GATE_RESEARCH_HANDOFF.md](OPEN_GATE_RESEARCH_HANDOFF.md) | Open Gate sensor, DFE, and recording pipeline research handoff |
| [OpenGate v3 — ILCE-7C FW 2.03 Tier C 6K (E1300007)](evidence/1300007-ilce-7c-203-tierc-6k-opengate-physical.md) | Hardware-verified `mods/ilce_7c_203/OpenGate.mod` (`8,572 B` `9bb29377...`): NTSC 4K 24p `6000×4000` (`dy=+624`), PAL 4K 25p `6000×3920` (`dy=+528`), 4 proven `L0`/`L1`/`L2`/blanking invariants, live `TrsSgc`/`SGC2`, `rtmd` `0xe40a`, `tkhd 3840×2560`, and [mod README](../mods/opengate_v3/README.md) |
| [QEMU_OPENGATE_WORKFLOW.md](QEMU_OPENGATE_WORKFLOW.md) | Reproducible QEMU Open Gate replay and verification workflow |
| [CINEMAHUD_STOCK_PTP.md](CINEMAHUD_STOCK_PTP.md) | CinemaHUD stock PTP reference |
| [BIONZ_LOOK_LAB.md](BIONZ_LOOK_LAB.md) | Host Rust/`wgpu` Look Lab (`apps/isp-studio/`) and `.bzlook` / `SMOD v2` film-simulation workflow |
| [fuji_official_luts.md](fuji_official_luts.md) | Official Fujifilm LUT verification, 3-space ACES/`S-Log3` bridge, and Layers 1–4 `dynamic_eval`/`raw_visual_eval` suites |
| [Android SpektraFilm GPU roll architecture (E0688)](evidence/0688-android-gpu-spektrafilm-film-roll-architecture.md) | Candidate two-tier film simulation & 3-pass NDK Vulkan 36-exposure `.ARW` darkroom engine for `CinemaHUD Android` |
| [Mobile fotufilm-engine GPU roll architecture (E0689)](evidence/0689-fotufilm-engine-mobile-gpu-film-roll-architecture.md) | Apache-2.0 `DhaliwalX/fotufilm-engine` audit, Halide Metal/Vulkan bottlenecks, and `<350 MB` 36-exposure `.ARW` mobile GPU blueprint |
| [ISP_TRANSFORM_CATALOG.md](ISP_TRANSFORM_CATALOG.md) | Transform formats, control dependencies, evidence, and open verification for ARRI tuning |
| [ROADMAP.md](ROADMAP.md) | Long-term project roadmap |
| [WIFISYNC_MOD.md](WIFISYNC_MOD.md) | Camera-side WiFiSync mod design: 5 GHz AP, read-only Sony Fsys transfer, HTTP `:8765`, Smart Single-Best, power states, Phase 0–2 gates |
| [WIFISYNC_PORTING.md](WIFISYNC_PORTING.md) | Cross-body porting guide and verification checklist for WiFiSync |
| [CODEC_DESIGN.md](CODEC_DESIGN.md) | High-bit-depth Cortex-A5 codec architecture and constraints (`E0758`) |
| [A6400_VIDEO_QUALITY_GOALS.md](A6400_VIDEO_QUALITY_GOALS.md) | Video bitrate, noise reduction, log profile, and sensor-readout targets |
| [MOD_OPPORTUNITIES_CXD90045.md](MOD_OPPORTUNITIES_CXD90045.md) | Ranked `CXD90045` multi-body runtime mod opportunities and feasibility boundaries |
| [MAIN_MENU_TOUCH_PROTOTYPE.md](MAIN_MENU_TOUCH_PROTOTYPE.md) | Main-menu touch navigation prototype and `viewUnified2.so` hook design |
| [ILCE-7C FW 2.03 EShutterSpeed & Hybrid M+E (E2600001)](evidence/2600001-ilce-7c-203-eshutter-speed-and-hybrid-auto.md) | Hardware-verified `1/8000`–`1/25600 s` electronic shutter (`1/32000` excluded at `IMX410` floor), Mechanical/EFCS `1/4000 s` safety control, live `Hybrid M+E` switching, and release-combination coexistence (`EShutterSpeed` + `SilentShutterUnlock` + `FilmSimulations` + `MenuTouchFull`); retains rolling-shutter distortion & LED-banding physics warning |
| [ILCE-7C FW 2.03 Seven-Mod Effect Verification (E2600010)](evidence/2600010-ilce-7c-203-seven-mod-effect-verification.md) | Live Prism Link effect + exact `OFF` revert verification of `BitrateBoost`, `Cine422`, `MovieNR`, `SLog3Ext`, `SilentShutterUnlock`, `RearLcd60fps`, and `ModsTabLook` (follow-up to E0846), plus SD-card `.MP4` H.264 SPS receipts (`C0019`–`C0022`: `198.08 Mbps`, `High 10` 10-bit 4:2:0 `gop=12`, `High 4:2:2` 10-bit 4:2:2 All-Intra) |
| [ILCE-7C FW 2.03 Arrivederci, ModsUI & WiFiSync Physical Runs (E2600011)](evidence/2600011-ilce-7c-203-arrivederci-modsui-wifisync-physical.md) | Physical `Arrivederci.mod` (`gamma=w`/`on=0` restore, `color=u`), `ModsUI.mod` (`mod_on`/`mod_off` load/unload), and `WiFiSync.mod` (`shadow_same=0`, live Wi-Fi pin `7,5` in `0 ms`, `resolved=31`, fail-closed `unknown_dry_run_8.2.7.6`), plus `libJit.so a2` `cave=other` finding |
| [ILCE-7C FW 2.03 OpenGate v3 Endurance & 50p/60p HD Regression (E2600012)](evidence/2600012-ilce-7c-203-opengate-endurance-and-hd-50p-60p.md) | Physical ~60 s endurance clips for PAL 4K 25p (`C0024.MP4`, `dy=+528`, `59.04 s` / `1,476 f` @ `25.0 fps`, `tkhd 3840x2560`, `98.89 Mbps`) and NTSC 4K 24p (`C0026.MP4`, `dy=+624`, `58.058 s` / `1,392 f` @ `23.976 fps`, `tkhd 3840x2560`, `98.83 Mbps`) plus PAL HD 50p (`C0025.MP4`) & NTSC HD 60p (`C0027.MP4`) pass-through receipts (`stts` constant, zero reboots) |
| [ILCE-7C FW 2.03 Prism Link Phase 1 Compaction & Phase 2 Freeze Hardening (E2600013)](evidence/2600013-prism-link-phase1-phase2-freeze-hardening-a7c-203.md) | Physical `ILCE-7C` FW 2.03 verification of compacted `PrismLink.mod` (`30,600 B`, `9393201c...`), `ui-ping`, finite `/proc/klog` (`6,617 B`, `WARMBOOT`), live `/proc/tmonitor` (`89,831 B`), `boot_id`/`mem_avail_kb` `doctor`, 4 negative allowlist refusals, `prism_check usb core` (`9/9 PASS`), `prism_usb_debugd.elf` (`threads --wchan/--stuck`), and report-only `prism_watchd.elf` (`ui_hb 11->13`, `helper_hb 320->328`, `state=ok`, zero `SYS_reboot`) |
| [ILCE-7C FW 2.03 Prism Link Telemetry Slices 1–4 & Crash Logging (E2600014)](evidence/2600014-prism-link-telemetry-slices1-4-and-crash-logging-a7c-203.md) | Physical `ILCE-7C` FW 2.03 verification of Slices 1–4 (`PrismLink.mod` `32,672 B`, `16,480 B` headroom to `48 KiB` budget, `8b1f43ae...`): RAM-only lockfiles, `trace` (5/5 JSONL), 64-entry `flight` ring, opt-in `crash-guard on\|off`, `crash-bundle` FNV VA-to-mod symbolication, Level 1 char `1:11` `/tmp_bt/prism/kmsg` → `/proc/klog`, Level 2 `prism_watchd` 8-section freeze reports with SysRq `'w'` backtraces, Level 3 `WARMBOOT` persistence of `<2>PRISM_CRASH_WB2`, and wrapped 128 KiB ring `klog --prev-boot` fix |
| [ILCE-7C FW 2.03 FilmSim Modal Controls, FilmPost Check & MP4 Parity (E2600015)](evidence/2600015-ilce-7c-203-filmsim-modal-filmpost-mp4-parity.md) | Fixed 4 modal-control bugs in `film_sim_live_template.c`, added `TestModalControls` (`8/8` + `73` Unicorn PASS), rebuilt `FilmSimulations.mod` (`c83dcea9`) & `ALIGN(8)` `FilmPost.mod` (`43,764 B`), verified physical `ILCE-7C` modal soak + recorded `1080p60` MP4 color parity in `PP Off` (`Stock 21.92 / Acros 2.54 / Velvia 26.39`) and `PP8` (`Stock 7.32 / Acros 0.48 / Velvia 7.63`); `FilmPost` loaded cleanly with zero `fp_jpg`/`fp_enc` on PC-Only `6000×4000` capture |
| [ILCE-6100 FW 1.00 Mod Pack](../mods/ilce_6100/README.md) | Full 11-mod `SMOD v2` parity pack (`Arrivederci`, `Cine422`, `PhotonBin6MP`, [`PictureProfileUnlock`](../mods/pp_unlock/README.md)), `EXC1` mutual exclusion, and REA firmware-path Unicorn suites (`E9101`–`E9104`) |
| [ILCE-7M3 4.04 Colour Mods & Pack v4](../mods/ilce_7m3/color/README.md) | `FilmSims3D` & `RecipeLab` (`Color/` mutual exclusion), [`pack_v4`](../mods/ilce_7m3/pack_v4/README.md) `OFF`/`ON` labels & ERR 22 recovery, [`a7m3_ram_loader`](../apps/android/a7m3_ram_loader/README.md) Android USB-OTG loader, and WBI resume findings ([E0866](evidence/0866-ilce-7m3-404-slot2-card-reader-and-preload-loader-not-reached-after-resume.md), [E0867](evidence/0867-ilce-7m3-404-android-ram-loader-colour-folder-exclusion-and-film-sims-3d-err22.md)) |

## 4. Evidence, Decisions & Archives

| Directory / File | Purpose |
| --- | --- |
| [evidence/](evidence/) | Dated, hash-pinned evidence records (numbered IDs reach `E9890` at PR refresh; qualify shared IDs such as `E0386:runb16`, `E0866:a7m3`, `E0867:a7m3`) |
| [Local a6400A E0667](evidence/0667-a6400a-debugger-abi-and-live-channel-boundary.md) | a6400A debugger ABI fixtures, live channel refusal and remaining bootstrap gates |
| [Local a6400A E0668](evidence/0668-a6400a-live-senser-entry-and-recovery.md) | Repeated authenticated Senser entry, working drivers and live file-read status 0x80/zero payload; no capture |
| [Local a6400A E0669](evidence/0669-a6400a-offline-senser-dispatch-and-native-read-gates.md) | Original missing-handler/terminal/adjustment gates, native extcmd declarations and unsafe getter cleanup; own 1.01 L3 prefix |
| [Local a6400A E0670](evidence/0670-a6400a-ghidra-reader-consumers-and-fixed-partition-candidate.md) | Ghidra/Unicorn read consumers, 256-byte scratch and fixed nflasha5 candidate; cleanup/host-transfer gates and own-image L3 progress |
| [Local a6400A E0671](evidence/0671-a6400a-fixed-reader-framing-and-completion-controls.md) | Bounded fixed-node framing and 60 MiB constructed replay; original completion/release and failed-delivery ownership; no live adapter or capture |
| [Local a6400A E0672](evidence/0672-a6400a-guarded-fixed-acquisition-and-supervised-gate.md) | Guarded 0336 client, real write counts, exact-capacity constructed disk capture, partial retention, one-shot recovery policy and supervised connection sequence |
| [Local a6400A E0673](evidence/0673-a6400a-first-actual-nflasha5-capture.md) | Actual 60 MiB nflasha5 capture, independent host hash, failed idle handoff, unacknowledged exit/recovery boundary and remaining-partition research |
| [Local a6400A E0674](evidence/0674-a6400a-readonly-msc-lun-capture-and-flash-boundary.md) | Actual read-only 2 MiB MSC LUN 1 capture, unverified nflasha23 backing, native postflight, unchanged guards and blocked remaining firmware scope |
| [Local a6400A E0675](evidence/0675-a6400a-expanded-bootstrap-review-and-full-dump-boundary.md) | Expanded-scope bootstrap investigation, fresh identity/postflight, existing capture integrity, Jiritsu internal-flash and MPR file-write effects; no new partition capture |
| [ILCE-6100 E9101](evidence/9101-a6100-picture-profile-gate.md), [E9103](evidence/9103-a6100-mod-loader-port.md) & [E9104](evidence/9104-a6100-photonbin-6mp-port.md) | `ILCE-6100` 1.00 `Mod Loader v2` port, RAM-only [`PictureProfileUnlock`](../mods/pp_unlock/README.md) (`E9101`), 11-mod parity pack, and `PhotonBin 6MP` hardware verification (`_DSC5765.ARW`, `Force HCG`, `SMNU` `v4` `core.bin`, `/setting/mlv2_sd_boot.sh` SHA-256 pinning) |
| [decisions/](decisions/) | Architectural decision records (ADRs) |
| [archives/agent-notes-2026-11-13-e0210-to-e0476.md](archives/agent-notes-2026-11-13-e0210-to-e0476.md) | Complete verbatim archive of `AGENTS.md` experiment logs `E0210–E0476` |
| [archives/agent-notes-2026-11-09.md](archives/agent-notes-2026-11-09.md) | Earlier `AGENTS.md` historical notes (prior to 2026-11-09) |
| [archives/research-status-through-e0298.md](archives/research-status-through-e0298.md) | Archived README status narrative through `E0298` |
