# Documentation Index

Central navigation map for the Sony BIONZ X (`CXD90045`) universal emulator and reverse-engineering platform.

For subject lookups (an address, symbol, device, or "is E0xxx still valid?") use the [knowledge map](map/README.md) first: `python -m tools.research.knowledge_map query <term>`. All evidence records are indexed across 21 subject areas; see the area table in the map README and [CODE_STRUCTURE.md](CODE_STRUCTURE.md) for the full agentic codebase & mass-research orientation map.

## 1. Architecture & Multi-Device Platform

| Document | Purpose |
| --- | --- |
| [CODE_STRUCTURE.md](CODE_STRUCTURE.md) | Agentic codebase & mass-research map: mandatory lookup sequence, 7 binary shard maps, tools, emulators, SMOD v2 wiring, hardware red lines, and CI guardrails |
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
| [CURRENT_STATE.md](CURRENT_STATE.md) | Active checkpoint across all four tracks (L2 Boot, L3 App/GUI, Track B UVC/PTP, Multi-Device) |
| [AVCAM_RESEARCH_MAP.md](AVCAM_RESEARCH_MAP.md) | `av-cam.bin` Phase 0 output: measured ORIL profile, ten domain shards, and the deep research required per area (`E0759`) |
| [DFEOUT_RESEARCH_MAP.md](DFEOUT_RESEARCH_MAP.md) | DFE output-path (formatter → Mwrap → RdcW0) static mass research: register-site census over `av-cam.bin`, nine domain shards, 21 research contracts and the per-area next phases |
| [A6700_CP_RESEARCH_MAP.md](A6700_CP_RESEARCH_MAP.md) | ILCE-6700 CP (`cpapp-b.bin`) static mass research: 13 domain shards over device pages, registers, accessor functions, INTIDs, tasks and 22 contracts with a fail-closed dashboard, verifier marks, simulator-priority classes and a ranked list of the next unmodelled stops (`E9510`, `E9520`) |
| [LIBMPR_RESEARCH_MAP.md](LIBMPR_RESEARCH_MAP.md) | `libmpr.so` static mass research: 10 domain shards, JSONL ledgers, and bounded ABI replay contracts |
| [LIBOBJ_RESEARCH_MAP.md](LIBOBJ_RESEARCH_MAP.md) | `libObj.so` static mass research: 10 domain shards, 67 JSONL ledgers, and `Obj*` IPC/state contracts |
| [VIEWUNIFIED2_RESEARCH_MAP.md](VIEWUNIFIED2_RESEARCH_MAP.md) | `viewUnified2.so` static mass research: 10 UI, menu, and widget domain shards |
| [avcam-map-a7m3/](avcam-map-a7m3/) | `ILCE-7M3` FW 4.04 `av-cam.bin` 11-shard cross-body static census and progress dashboards |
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
| [porting/PORT_NOTES_TEMPLATE.md](porting/PORT_NOTES_TEMPLATE.md) | Record to fill when porting a mod or kit to another body |
| [RELATED_REPOSITORIES.md](RELATED_REPOSITORIES.md) | Agent-facing catalog of related Sony research repositories, starting points, provenance rules and cross-model transfer limits |
| [Adapted ZV-E10 menu integration](ZVE10_ADAPTED_MENU.md) | Explicit upstream QEMU boot profile, checked inputs, native UART replay and VPH scanout checks |
| [External ZV-E10 menu receipt](evidence/external-zve10-menu/README.md) | Contributor-local adapted menu, English screenshots and boundaries; not an upstream stock-boot milestone |
| [ILCE-6000 ISP and look research](a6000/LOOK_MOD_ISP.md) | CXD90014 ISP gamma SRAM, register map, menu relabel and Picture Profile plan, with the [`mods/a6000/look/`](../mods/a6000/look/README.md) tools; not a CXD90045 claim |
| [External ILCE-6000 emulator receipt](evidence/external-a6000-emulator/README.md) | `sony-a6000` (CXD90014) machine, observations against the source build and boundaries; not an a6400 milestone |
| [LIVE_CAMERA_EMULATOR_WORKFLOW.md](LIVE_CAMERA_EMULATOR_WORKFLOW.md) | Safe read-only live camera observation and emulator handoff workflow |
| [NATIVE_USB_DEBUGGER.md](NATIVE_USB_DEBUGGER.md) | Native USB debugger protocol, per-body qualification and safety rules |
| [MOD_LOADER_V2_DESIGN.md](MOD_LOADER_V2_DESIGN.md) | Mod Loader v2 guard, `ML2Q` v2 ASLR relocations, `core.bin`, and `SMOD v2` runtime specification |
| [MOD_MANAGER_GUI.md](MOD_MANAGER_GUI.md) | Desktop/Web Mod Manager GUI, 1-click USB / SD-Boot install flows, and ledger restore |
| [ILCE7C_FAST_DEV.md](ILCE7C_FAST_DEV.md) | Fast build, flash, hot-reload, and hardware-test workflow for `ILCE-7C` FW 2.03 |
| [Local ILCE-6400A firmware-dump research](CURRENT_STATE.md#local-ilce-6400a-firmware-dump-research) | Verified local captures, artifact paths, and the remaining full-dump boundary |
| [A6400A Jiritsu packet mapping](evidence/0525-a6400a-jiritsu-senser-offline-packets.md) | Packaged service dispatch, Senser/OSAL layouts and reproducible offline packet fixtures; no USB backend |
| [A6400A DMM metadata and lifetime](evidence/0532-a6400a-dmm-metadata-bounds-and-lifetime.md) | Opt-in single-extent metadata, original share/access counters and bounded borrowed raw replies; memory-only sink, USB disabled |
| [REA_WORKFLOW.md](REA_WORKFLOW.md) | Connected REA/provider availability and Ghidra / WSL workflow (`tools.research.rea_wsl_batch`) |
| [QEMU workflow](../emulators/qemu-a6400/README.md) | Reproducible captured boot inputs (`ILCE-6400` and `ILCE-6400A` [E0678](evidence/0678-qemu-ilce-6400a-captured-firmware-boot.md)), native eMMC regression checks, and the later device-model records through the viewfinder console |
| [TOOLCHAIN.md](TOOLCHAIN.md) | Qualified current/legacy research tools, dependency pins, QEMU compatibility checks and rollback |
| [DEPENDENCY_WORKFLOW.md](DEPENDENCY_WORKFLOW.md) | Dependency and call-chain tracing workflow |
| [A6700_ADDRESS_MAP.md](A6700_ADDRESS_MAP.md) | Canonical table translating ELF virtual addresses, file offsets and Ghidra addresses for the ILCE-6700 artifacts; converter `tools.research.a6700_address_map`. |
| [A6700_DUMPING_GUIDE.md](A6700_DUMPING_GUIDE.md) | User how-to for an ILCE-6700 owner: why a full dump is needed, the step-by-step capture with the repo's tool, checking the result, placing files for the emulator, sharing without publishing firmware, FAQ and troubleshooting, with an evidence appendix |
| [A6700_SESSION_SETUP.md](A6700_SESSION_SETUP.md) | Start-of-session checklist for ILCE-6700 (`sony-a6700`) work: `a6700_preflight`, shared Ghidra MCP usage and address conventions, gdb-port and probe rules, where the current reports live |
| [A6700_TOOLS.md](A6700_TOOLS.md) | Reference for `a6700_*` and `cpmap_*` runners, snapshots, link harnesses, and disassembly tools |
| [A6700_SESSION_SETUP.md section 2.10](A6700_SESSION_SETUP.md#210-strmap-first-workflow) | ILCE-6700 strmap-first workflow: `python -m tools.research.a6700_strmap` for string and reference lookups (local-only SQLite, rebuild recipe per machine) |
| [ILCE-6700 findings hub](a6700-cp/FINDINGS.md) | **Start here for ILCE-6700 work.** Always-current summary: platform facts (AP / CP "Cetus" / Adam), every opt-in with status and `-M` string, M0..M9 stop points, corrections and retractions, tooling rules, ranked open questions, E-ID index |
| [ILCE-6700 inventory](a6700-cp/INVENTORY.md) | Maintained hardware/module table per side (AP, CP, Adam, aux MCU): base/IRQ, driver, emulator status (modelled / stub / probe opt-in / missing), opt-in properties, E-IDs, needed-for, next action |
| [ILCE-6700 milestones](a6700-cp/MILESTONES.md) | Dated, evidence-cited list of what the `sony-a6700` simulator has achieved (AP-only OSD/keys/MENU, M5 link, CP Adam gates, co-sim capsrv/`init_hdmi`/OSD present, determinism, Windows+WSL host), with the firmware-rendered images that exist |
| [ILCE-6700 next-session handoff](a6700-cp/NEXT_SESSION.md) | Current stop point per track, built-but-unrun items, exact next steps |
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

## 4. Evidence, Decisions & Archives

| Directory / File | Purpose |
| --- | --- |
| [evidence/](evidence/) | Dated, hash-pinned evidence records (`0001`–`9565+`; qualify shared IDs with a slug fragment such as `E0386:runb16`) |
| [Local a6400A E0667](evidence/0667-a6400a-debugger-abi-and-live-channel-boundary.md) | a6400A debugger ABI fixtures, live channel refusal and remaining bootstrap gates |
| [Local a6400A E0668](evidence/0668-a6400a-live-senser-entry-and-recovery.md) | Repeated authenticated Senser entry, working drivers and live file-read status 0x80/zero payload; no capture |
| [Local a6400A E0669](evidence/0669-a6400a-offline-senser-dispatch-and-native-read-gates.md) | Original missing-handler/terminal/adjustment gates, native extcmd declarations and unsafe getter cleanup; own 1.01 L3 prefix |
| [Local a6400A E0670](evidence/0670-a6400a-ghidra-reader-consumers-and-fixed-partition-candidate.md) | Ghidra/Unicorn read consumers, 256-byte scratch and fixed nflasha5 candidate; cleanup/host-transfer gates and own-image L3 progress |
| [Local a6400A E0671](evidence/0671-a6400a-fixed-reader-framing-and-completion-controls.md) | Bounded fixed-node framing and 60 MiB constructed replay; original completion/release and failed-delivery ownership; no live adapter or capture |
| [Local a6400A E0672](evidence/0672-a6400a-guarded-fixed-acquisition-and-supervised-gate.md) | Guarded 0336 client, real write counts, exact-capacity constructed disk capture, partial retention, one-shot recovery policy and supervised connection sequence |
| [Local a6400A E0673](evidence/0673-a6400a-first-actual-nflasha5-capture.md) | Actual 60 MiB nflasha5 capture, independent host hash, failed idle handoff, unacknowledged exit/recovery boundary and remaining-partition research |
| [Local a6400A E0674](evidence/0674-a6400a-readonly-msc-lun-capture-and-flash-boundary.md) | Actual read-only 2 MiB MSC LUN 1 capture, unverified nflasha23 backing, native postflight, unchanged guards and blocked remaining firmware scope |
| [Local a6400A E0675](evidence/0675-a6400a-expanded-bootstrap-review-and-full-dump-boundary.md) | Expanded-scope bootstrap investigation, fresh identity/postflight, existing capture integrity, Jiritsu internal-flash and MPR file-write effects; no new partition capture |
| [ILCE-6100 E9103](evidence/9103-a6100-mod-loader-port.md) & [E9104](evidence/9104-a6100-photonbin-6mp-port.md) | `ILCE-6100` 1.00 `Mod Loader v2` port and `PhotonBin 6MP` hardware verification (`_DSC5765.ARW`, `Force HCG`, `SMNU` `v4` `core.bin`, `/setting/mlv2_sd_boot.sh` SHA-256 pinning) |
| [decisions/](decisions/) | Architectural decision records (ADRs) |
| [archives/agent-notes-2026-11-13-e0210-to-e0476.md](archives/agent-notes-2026-11-13-e0210-to-e0476.md) | Complete verbatim archive of `AGENTS.md` experiment logs `E0210–E0476` |
| [archives/agent-notes-2026-11-09.md](archives/agent-notes-2026-11-09.md) | Earlier `AGENTS.md` historical notes (prior to 2026-11-09) |
| [archives/research-status-through-e0298.md](archives/research-status-through-e0298.md) | Archived README status narrative through `E0298` |
