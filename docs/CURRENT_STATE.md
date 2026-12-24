# Current State

For the full documentation index see [docs/INDEX.md](INDEX.md). For the verified test count and latest evidence snapshot, see [README.md](../README.md) and [UVC/PTP Status](UVC_PTP_STATUS.md).

## Active Track Summary (as of 2026-12-01 / E9344)

| Track | Current Frontier | Latest Evidence | Next Step |
| --- | --- | --- | --- |
| **L2 Full-System Kernel Boot** (`UnicornMachine`) | Both `nflasha1` updater (`E0653`) and captured `nflasha3` main firmware (`E0656`) boot natively through `DMP_2D_Initialize : 0` and `/bin/ash`. With `--qemu-peripherals`, the QEMU SYSV/VPH/evsel frame clock (`E0676`) and the oracle-backed SIO channel-3 start/done path, GPIO port-1 input `0x32`, and ADC done/`0x3FF` results (`E0677`) are on the same machine | [E0677](evidence/0677-unicorn-sio-gpio-oracle.md), [E0676](evidence/0676-unicorn-sysv-vph-frame-clock.md), [E0656](evidence/0656-unicorn-main-firmware-boot.md) | Replay captured `nflasha3` and check whether `av-cam` passes the `ObjMic` wait; CPUs 1–3 are still offline, and no Unicorn GUI frame is claimed |
| **L3 User-Space (`im.elf`)** (`InterpreterProbe`) | Unmodified `im.elf` runs to `1.50B` instructions (`120` threads, `0` heap ownership errors, no `0x4C->0x50` padding) after fixing Unicorn 2.1.4 Thumb-2 stale-`ITSTATE` bugs; `/dev/dmpgles2` 128 KiB init (`sugilite_open` 4-byte zero + `rm_rqueue_init` 128 KiB `memset`), `62` `/dev/ldec` LZ77 DMA jobs, `24` Sugilite GPU jobs + `24` IRQ 76 completions, and double-buffered `640×480` RGBA4444 `viewRootPowerSw.uxc` OSD A/B presentation verified (`THREAD_INFRA1` complete) | [E0657](evidence/0657-unicorn-l3-allocator-gles-init-and-sugilite-gpu.md), [E0530](evidence/0530-gles-tgid-completion-and-shared-memory-boundary.md), [E0526](evidence/0526-stella-allocator-size-isolation-and-padding-trial.md), [l3-userspace-and-ipc.md](architecture/l3-userspace-and-ipc.md) | Qualify external `av-cam.bin` / sub-micro `UPM` (`0x920572`/`0x920021`) and `ObjPower` (`0x0059000E`) producers to advance `DefRootView` (`CheckerBootState`/`CheckerBootType`) past transparent `viewRootPowerSw.uxc` |
| **Track B Physical UVC/PTP** (`054C:0322`) | Run B25 (`E0468`) proved `S1` (camera arms EP0 OUT status in ≤16.4 ms; host's single Status OUT was NAK'd in `NRDY→arm` window). `E0476` status pre-arm fix built (`dcc2f64f…`), audited (`117/8/0`), Unicorn-verified (`8/8 PASS`) | [E0476](evidence/0476-status-prearm-fix-build-audit-unicorn.md), [UVC_PTP_STATUS.md](UVC_PTP_STATUS.md) | Awaiting explicit user GO for single supervised Run B26 |
| **QEMU `sony-a6400` machine** (`emulators/qemu-a6400/`) | Captured four-core boot and **Mod Loader v2 + 10-mod `SMOD v2` suite** on both `ILCE-6400` 2.00 and `ILCE-6400A` 1.01 ([E0678](evidence/0678-qemu-ilce-6400a-captured-firmware-boot.md)–[E0681](evidence/0681-ilce-6400a-standalone-sd-boot-and-exfat-reader.md)), 8-model virtual touchscreen & peripherals ([E0700](evidence/0700-qemu-touchscreen-peripherals-and-multimodel.md)), default-on DWC3/watchdog ([E0705](evidence/0705-qemu-dwc3-gadget-default-on-boot-score.md), [E0706](evidence/0706-qemu-watchdog-default-on-boot-score.md)), [E0715](evidence/0715-qemu-f01-playback-capture-uhs-mmio-and-kexec-prereqs.md), [E0757](evidence/0757-qemu-dfe-sgc0-syncseq-slvsec-rdcw0-pipeline.md) (opt-in `dfe-sensor=on` / `sysv-cold=on` 72 MHz `CXD90045` DFE Bayer pipeline), and **[E0786](evidence/0786-qemu-f01-packaged-fsys-media-flows.md)**: all 4 stock WBI media flows (`2a` playback `MAE=4.786`, `2b` `Setup5 -> Format`, `2c` still capture `6000x4000` + fresh-restart reopen `MAE=5.793`, `2d` `XAVC S` `C0001.MP4` + XMLs) verified offline on packaged `ILCE-6400` 2.00 inputs (`emulators/qemu-a6400/data/`, zero force probes); **[E0789](evidence/0789-qemu-f01-raw-jpeg-capture-and-shutter-determinism.md)** adds `RAW+JPEG` (`.ARW` 6048×4024 + `.JPG` 6000×4000) capture+reopen (`MAE=6.104`) | [E0789](evidence/0789-qemu-f01-raw-jpeg-capture-and-shutter-determinism.md), [E0786](evidence/0786-qemu-f01-packaged-fsys-media-flows.md), [E0757](evidence/0757-qemu-dfe-sgc0-syncseq-slvsec-rdcw0-pipeline.md), [E0715](evidence/0715-qemu-f01-playback-capture-uhs-mmio-and-kexec-prereqs.md), [E0706](evidence/0706-qemu-watchdog-default-on-boot-score.md), [E0705](evidence/0705-qemu-dwc3-gadget-default-on-boot-score.md), [E0700](evidence/0700-qemu-touchscreen-peripherals-and-multimodel.md), [E0681](evidence/0681-ilce-6400a-standalone-sd-boot-and-exfat-reader.md), [emulators/qemu-a6400/STATUS.md](../emulators/qemu-a6400/STATUS.md) | Extend F01 to remaining camera controls/modes (`AVCHD`), tighten the residual `1/6` pre-`CamPig1` still-capture timing edge, and couple `RdcW0` Bayer DRAM frames into live `CamCore`/`IDT_CAM` ISP runs |
| **Multi-Device Platform** (`CXD90045`) | 13 bodies / 9 kernels mapped (`E0477–E0489`); `TargetProfile` registry has `ilce_6400`, `ilce_6400a`, `zv_e10`, `ilce_6100`, `ilce_6600`, `ilce_7c`, `ilce_7m3`, `ilce_7rm4a`; read-only physical identities: `ILCE-6400A` 1.01 (`E0509`) and `ILCE-7RM4A` 1.13 (Mass Storage `054C:0D9D`, native `GetModelInfo`, `E0646`), plus host-only `ILCE-7M3` 4.04 (Mass Storage `054C:0C02`, read-only 2 MiB `PMBP` LUN 2, [E0789](evidence/0789-ilce-7m3-host-usb-identity-and-pmbp-lun.md); in-camera read-only Jiritsu RAM capture, partitions equal to the 4.04 updater, [E0811](evidence/0811-ilce-7m3-jiritsu-ram-route-and-read-only-partition-capture-on-the-camera.md)); `ILCE-6100` 1.00 `PhotonBin 6MP` + MLV2 SD-boot/SMNU hardware-verified ([E9104](evidence/9104-a6100-photonbin-6mp-port.md)); the emulator Mod Loader port is offline ([E9103](evidence/9103-a6100-mod-loader-port.md)) | [PLATFORM_MODEL.md](PLATFORM_MODEL.md), [ADDING_A_BIONZX_CAMERA.md](ADDING_A_BIONZX_CAMERA.md), [E9104](evidence/9104-a6100-photonbin-6mp-port.md) | Wire `TargetProfile` directly into `UnicornMachine` and `InterpreterProbe` for universal target selection |

Historical 2026-10-18 and 2026-11-06 checkpoints are preserved in [docs/archives/](archives/).

## ILCE-7C FW 2.03 OpenGate v3 Tier C 6K (2026-12-24 / E1300007)

[E1300007](evidence/1300007-ilce-7c-203-tierc-6k-opengate-physical.md) promotes
`OpenGate.mod` (`Open Gate (6K)`, `8,572 B`, `code_bytes=8,128`, `align8`,
SHA-256 `9bb29377701e5448c7b74253a0a7ba869d5cbcaa1aecf443a8ea15c00c6ff5d6`) to
[`mods/ilce_7c_203/OpenGate.mod`](../mods/ilce_7c_203/OpenGate.mod) with
physical `ILCE-7C` FW 2.03 (`IMX410`, `8.2.7.6`) verification over volatile
`/tmp_bt` (`prism_link --ptp`, monotonic `uptime_ms` `1215680 -> 1629260`, zero
warm reboots): NTSC 4K 24p `6000×4000` (`dy=+624`, `100.0%` full sensor,
`TrsSgc = 0x02d20fdc`), PAL 4K 25p `6000×3920` (`dy=+528`, `98.0%` full sensor,
`TrsSgc = 0x02d20f7c`, 30 s dwell + 100M recording), `SELG` `0/0/0/0/0/0`,
`rtmd` `0xe40a` `(5997,2848)` / `(5997,2916)`, `tkhd 3840×2560` 3:2 DAR, and
zero-`/dev/mem` DAR toggle. Compile-time `_verify_ilce7c_tier_c_invariants()`
enforces all 4 proven `L0`/`L1`/`L2`/blanking invariants (`mods/opengate_v3/README.md`,
`docs/OPEN_GATE_RESEARCH_HANDOFF.md`).

## Prism Link Promoted Full Mod (2026-12-23 / E2600008)

[`mods/prism_link/README.md`](../mods/prism_link/README.md) promotes `PrismLink.mod`
(`31,432 B`, `7395029dc7d47ea996f8f433a0f60adbb86df6092dfd3916a1414ddb7463439a`,
SMOD name `"Prism Link (Dev)"` retained for binary/test compatibility) from a
dev-only backplane to a full mod: **Verified on camera** on `ILCE-7C` FW 2.03
([E2600003](evidence/2600003-prism-link-physical-a7c-203.md)–[E2600008](evidence/2600008-prism-link-audit-hardening-and-physical-a7c-verification.md):
touchless `MSC <-> PC Remote`, `prism_check --backend usb --suite all` `18/18 PASS`,
bidirectional `0x9203`/`0x9205`/`0x9207`/`0x9209`, silent `ui_drain`, active HUD,
`prism_usb_debugd.elf`), **Emulator only** on `ILCE-6400` `8.2.5.7`
([E2600002](evidence/2600002-prism-link-dev-backplane.md),
[E2600004](evidence/2600004-prism-link-phase2-busv2-and-targets.md)), and
not run on a camera yet for remaining `TGT1` targets (`docs/PRISM_LINK_QUICKREF.md`).

## ILCE-6700 CP unit-config stream and INIT1 progress (2026-11-30 / E9218)

[E9218](evidence/9218-a6700-cp-unit-config-stream-and-init1-progress.md) corrects the
E9217 unit-config attribution. The CP resource maps are not unfilled loader data:
`BACKUP_INIT` writes map A (`0x019CA35C/360/364 = 0x04000000/0x04000100/0x04001432`) and
map B (`0x019CA368/36C/370 = 0x040E4000/0x040E4100/0x040E5432`) from the two BK4 blocks
of `Backup.bin`. For id `0xFA0182`, map A carries `0x4_110C4000` and map B carries
`0x8_09A08E00`; the shipped window table has no `0x4_...` segment, so the stock map still
returns -1. Under a **constructed** input (map-A payload at file `0x70364` replaced by
the map-B value, `DmmCfg.bin` preloaded at `0x09A08E00`, and plain scaffold windows at
`0xF1040000`/`0xF483-0xF4850000`/`0xF4930000`), run `cp-run-042/043` consumes the whole
`0xABC4`-byte `DmmCfg` stream, installs `[0x019D8070]=0x025B6A68`, and has no UNMAPPED
line; core 0 moves through `0x005E94F8/0x00602360/0x00602F68` instead of the exception
monitor. Controls with the stock map or without the payload leave the registry 0. The
stock loader selection and the ADC/stream-link device boundary are [F14](map/qemu-a6700.md).

[E9219](evidence/9219-a6700-cp-device-decode-and-backup-placement.md) decodes the pages
reached after that success: `0xF1040000` is `pbl_adc` channel 0 (not a DSP UART),
`0xF483-0xF4850000` are one 3-instance, 8-channel stream-link block and `0xF4930000` its
write-only control page. The `boot_init_dsp_drv_uart : BACKUP READ ERROR` is a BK4
group-`0x76` lookup whose `used_len` is 0 in the captured backup, independent of the
E9218 patch. The volume's own placement table declares `\DmmCfg.bin` at `0x09A08E00`
(file `0x14D3F8`), matching map B; map A's `0x4_110C4000` is inconsistent with that
table, the AArch64 loaders never touch `Backup.bin`, and cpapp installs both maps
unconditionally. Block 0 is a live write cycle but inconsistent with the manifest; block
1 is the self-consistent generation (group `0x76` populated, `0xFA0191`/`0xFA0183` match
the manifest). The stock failure is therefore a volume-generation mismatch, not a skipped
loader step. Runs `cp-run-047/048` reproduce E9218 with the corrected `cp-adc0` region
name; the volume parser/tests are in `tools/research/cp_volume.py`.

## ILCE-6700 CP loader-exec reaches cpapp (2026-11-30 / E9222)

[E9222](evidence/9222-a6700-cp-loader-exec-pcie-and-eret.md) adds the opt-in
`cp-loader-exec` mode: `loader_spi.bin` starts at `0xFE049000` in AArch64 EL3 with one
core and the declared record-table/BKSB fixtures. With the two plain PCIe controller
pages `0xF6400000`/`0xF6500000` and the opt-in `STBY/JUMP` handshake cell at
`0x00107F00`, the loader logs `LDR:PCIe matched`, `LD3:CM:wait com fin done` and
`LDR:ldr_jump_to_kernel addr=0x108000`; the mailbox becomes `0xFE0494F8`, QEMU records
`Exception return from AArch64 EL3 to AArch32 EL1 PC 0x108000`, and cpapp runs at
`PC 0x00607978`. The handshake constant is `0x504D554A` (`JUMP`), not `0x554A504D`;
the control without the cell stays at `LDR:PCIe unmatched`. cpapp is **entered, not
progressed**: its klog/boottime stay zero and it parks in the `wfe`/lock path at
`0x00607978`. The PCIe pages and handshake are declared `[A]`; one core only; secure
AArch32 EL1 and the GIC security split are unmodelled. The E9221 constructed path and
its `pbl_adc` entry-0x94 stop remain a separate frontier.

[E9223](evidence/9223-a6700-cp-loader-multicore-step-barrier.md) extends the loader-exec
mode to all four cores: the loader's own mailbox release parks cores 1..3 in
`0xFE0494C0` and releases them to `0x108000`. cpapp's four-core step barrier at
`0x607930` is satisfied (`steps 5,5,5,5`, stage `0x0D`, all mutexes `0xFF`, no
UNMAPPED), and with the constructed map-B Backup/DmmCfg input the run reaches
`[0x019D8070]=0x025B6A68`, `[0x019D8074]=0x09A08E00`/`0xABC4`, runs all 14 UIN init
routines and `USER_TSK_INIT2`'s `tsk_init` calls `0x0010..0x0094`. The stock-Backup
control leaves the registry/cfg zero. The frontier is now the same `pbl_adc`
entry-0x94 wait (`0xBD8FB8`/`0x571AEC`), and the AP-CP link is still unconnected.

## ILCE-6700 AP/CP co-sim state

<!-- generated:a6700-current -->
**Latest (E9636-E1200001, 2026-12-13; rendered from the records and the map by `tools.research.a6700_summaries`):** **F29 (resolved):** The parked 0x0119 DevPanel entry is released only by a tag-2 walk, which runs only while the CP firmware flag [[fb+4]+0x30] is zero. That flag is zeroed by an owner mismatch whose source word is the MTG channel-2 counter 0xF5411484 (VFC2, VPH_PNL frames). The counter model that E9643 named is now the opt-in model cp-vph-pnl-frame (E9644, default off); in run e9644-m2 the AP leaves AWAIT<1>. Resolved for that blocker only; the input-15 wiring stays open (F29-H5). Records: [E9636](evidence/9636-a6700-the-devpanel-release-flag-is-zeroed-only-by-the-readiness-init-and-the-owner-branch-which-fire-at-the-first-two-executes.md), [E9637](evidence/9637-a6700-the-devpanel-parks-the-0x0119-request-by-a-kind-table-with-no-device-state-and-release-needs-a-class-2-or-k3-record.md), [E9638](evidence/9638-a6700-the-class-3-accessor-is-rebuilt-per-mtg-tick-by-the-vdfdisplay-executor-and-devpanel-has-no-standing-counterpart.md), [E9639](evidence/9639-a6700-the-devpanel-readiness-word-has-only-its-init-writer-in-the-window-and-the-0x003e014d-ap-sends-do-not-dispatch-on-the-cp.md), [E9640](evidence/9640-a6700-the-54-ap-sends-with-qid-0x003e014d-take-the-ap-local-ioctl-route-and-never-reach-the-link-or-the-cp-disp-block.md), [E9641](evidence/9641-a6700-three-release-walk-sites-exist-and-without-the-input-15-stand-in-the-devpanel-walk-never-runs-so-the-flag-is-untested.md), [E9642](evidence/9642-a6700-the-kernel-uipc-route-keeps-the-ap-sends-with-qid-0x003e014d-local-and-the-forwarder-slot-is-never-taken.md), [E9643](evidence/9643-a6700-the-f29-wide-questions-settle-the-sysv-walks-the-815-count-and-the-retry-allocation-and-show-the-release-owner-counter-is-unmodelled.md), [E9644](evidence/9644-a6700-mtg-vfc2-counter-contract-and-the-opt-in-vph-pnl-frame-model-moves-the-ap-past-await1-in-run-e9644-m2.md), [E9645](evidence/9645-a6700-fenced-probes-forcing-the-devpanel-readiness-word-is-sufficient-for-the-release-but-not-for-a-reply-and-the-owner-word-as-well-lets-the-ap-leave-its-wait.md), [E9646](evidence/9646-a6700-f31-opening-with-cp-vph-pnl-frame-the-cosim-stops-at-the-first-large-icdt-osd-transfer-on-link-transport-capacity.md), [E9647](evidence/9647-a6700-f31-static-pass-h3-refuted-as-benign-h4-supported-stub-edges-are-1-to-1-with-cp-doorbell-toggles-h2-osdtrans-consumer-and-new-h7-doorbell-line-contract.md), [E9653](evidence/9653-a6700-the-osd-pin-sequencer-is-driven-by-a-statically-registered-cp-task-on-its-own-event-queue-0x90bf0274.md), [E9654](evidence/9654-a6700-factory-slot-1043-is-a-method-table-installer-not-a-create-function-and-0x5a542c-is-a-virtual-execute-wrapper.md), [E9655](evidence/9655-a6700-sendglobalmsg-broadcasts-to-queue-0x90bf0274-and-the-extfl-gp-event-source-selection-family-is-the-cp-input-wiring-mechanism.md), [E9656](evidence/9656-a6700-cp-intid-290-handler-and-the-interrupt-capture-table-show-no-software-toggle-detection-the-ap-doorbell-is-consumed-as-discrete-events.md), [E9657](evidence/9657-a6700-the-display-task-0x6701b4-coordinates-five-parallel-sub-state-machines-on-queue-0x90bf0274.md), [E9658](evidence/9658-a6700-the-extfl-config-messages-on-queue-0x90bf0274-are-not-consumed-by-the-display-task-the-extfl-wiring-consumer-is-unidentified.md), [E9659](evidence/9659-a6700-the-display-task-init-sets-the-osd-pin-sequencer-gate-from-the-ee-play-config-bit-and-the-boot-fact-type.md), [E9660](evidence/9660-a6700-the-cp-boot-type-is-an-adf-classification-1-coldboot-4-hotboot-8-snapshotboot-and-the-display-task-osd-pin-gate-opens-on-hotboot-snapshotboot.md), [E9661](evidence/9661-a6700-the-cosim-osd-pin-gate-is-open-and-the-sequencer-done-so-the-f31-h8-stall-is-the-unmodelled-per-frame-vdf-output-change-event.md), [E9663](evidence/9663-a6700-the-per-frame-output-change-producer-class-is-vdf-pinmemmgrcmdosdnotifyoutputinfo-the-ap-exclusion-is-partial-and-the-extfl-family-is-external-flash-menu-plumbing.md), [E9664](evidence/9664-a6700-the-f31-h8-anchor-holds-the-phase-2-reader-0x16b09e-is-reached-only-through-latch-0x016d25cc-and-fbchange-has-a-single-nonzero-writer-0x16bb36.md), [E9665](evidence/9665-a6700-routing-entry-10-is-registered-with-dest-0x928d0783-at-0x01242078-the-earlier-empty-entry-10-reading-used-0x01242110-and-a-second-0x1000-0x102-header-builder-exists-at-0x678a12.md), [E9666](evidence/9666-a6700-the-osd-notify-ring-at-0x026362e4-is-written-only-by-the-kind-7-handler-0x56727c-and-every-stored-rung-shows-write-equals-read-equals-0x180-so-all-notifies-predate-epoch-32500.md), [E9667](evidence/9667-a6700-the-gated-cold-co-sim-boot-e9718-g1-ran-the-kind-7-handler-7-times-six-in-the-cp-internal-osd-pin-connect-handshake-and-the-ring-push-needs-nonzero-sp-0x88-and-halfword-sp-0x90.md), [E9668](evidence/9668-a6700-the-vef-setpath-leg-is-idle-by-construction-pump-kind-2-flag-3-and-no-kind-1-rearm-or-f004-chain-in-the-15-s-window.md), [E9669](evidence/9669-a6700-the-0x00c00695-send-path-is-monitor-command-gated-and-0x024b8001-is-not-mtg-test-command-only.md), [E9670](evidence/9670-a6700-osd-pin-handshake-0x19d37c-is-terminal-at-f085-e81501-and-the-ap-side-exclusions-hold-with-bounded-scope.md), [E9671](evidence/9671-a6700-kind-7-ring-push-needs-infonum-and-a-pin-handle-and-pins-0x8410-0x8411-hold-zero-after-the-boot-initialize-burst.md), [E9737](evidence/9737-a6700-osd-pin-forward-chain-and-vef-nomem-path-no-pinsend-reaches-pinmemmgr-at-f085-e81501.md), [E9745](evidence/9745-a6700-ap-setpath-builder-is-the-power-off-sequence-and-the-cp-0xb1-path-never-runs-at-f085-e81501.md), [E9750](evidence/9750-a6700-cp-live-view-setpath-chain-is-not-entered-at-f085-e81501-no-request-reaches-the-bbcon-receive-queue.md), [E9755](evidence/9755-a6700-ap-live-view-vef-set-path-is-sent-by-sequence-mode-transition-which-never-runs-in-the-window-and-the-unmodelled-cp-registers-are-not-blockers.md), [E9767](evidence/9767-a6700-cp-camera-v-sync-missing-blocks-the-0x409d-reply-opt-in-cp-camv-sync-and-next-blocker-capcon-request-0x3003.md), [E9768](evidence/9768-a6700-cp-capcon-request-0x3003-fails-in-the-mode-sequencer-because-six-backup-items-are-absent-from-map-a-overlay-6cb-ms.md), [E9769](evidence/9769-a6700-cp-imagingmain-does-not-answer-mode-command-0x05-the-mtg-clock-change-is-never-scheduled-because-sys-event-class-7-intid-0xca-0xcd-never-fires.md), [E9770](evidence/9770-a6700-cp-mtg-reference-v-contract-opt-in-cp-mtg-ref-tick-class-7-reaches-its-subscribers-the-mtg-mailbox-stays-gated-by-the-sys-event-state-byte.md), [E9771](evidence/9771-a6700-sys-event-op-3-is-sent-by-av-cam-on-the-ap-from-its-camera-v-interrupt-intid-32-of-the-sysv-block-model-sysv-camv-irq-the-time-stamp-exchange-runs-next-stop-mode-sequencer-module-2.md), [E9772](evidence/9772-a6700-mode-sequencer-module-3-answers-command-0x23-only-when-the-lens-interface-is-idle-lens-gpio-backup-items-and-lens-detect-line-model-next-stop-lif-sub-state.md), [E9773](evidence/9773-a6700-lif-sub-state-writer-decoded-the-retry-driver-is-sys-event-code-2-through-the-indirect-dispatcher-0x504018-and-the-0xb-to-8-step-waits-for-the-ca-notify-flag-that-never-fires-in-cosim.md), [E9774](evidence/9774-a6700-the-lif-module-is-its-own-sys-event-producer-lif-init-posts-2-8-9-10-once-and-the-retry-chain-re-posts-code-2-into-self-queue-0x29.md), [E9775](evidence/9775-a6700-fd49-1-is-the-map-b-retail-value-and-the-ca-notify-producer-is-the-cp-board-daemon-0xbf17de-on-the-e9437-boot-chain-posting-via-0xbf2a46-to-queue-0x8f013a.md), [E9776](evidence/9776-a6700-local-qid-0x013a-is-the-busiest-queue-of-the-run-with-35886-telemetry-records-from-84-producers-but-board-event-post-never-fires-its-callers-are-board-ops-an-empty-mount-never-triggers.md), [E9777](evidence/9777-a6700-the-ca-notify-chain-is-fully-named-26b-to-0x928708a9-from-the-ca-task-board-word-diff-the-first-wake-of-0x901502c7-is-an-ap-command.md), [E9778](evidence/9778-a6700-the-ap-side-mount-ca-command-family-is-named-and-the-cp-command-router-to-the-ca-task-is-mapped-end-to-end.md), [E9779](evidence/9779-a6700-the-unit-2-router-record-table-is-decoded-both-sides-of-the-device-contract-match-register-by-register-input-15-arms-channel-select-u2-40-for-sys-event-0.md), [E9780](evidence/9780-a6700-the-ap-side-issuer-is-named-front-resource-mp-registers-six-0x82c4xxxx-command-handlers-in-av-cam-and-inframediadetectthreadrm-setrmdatap.md), [E9781](evidence/9781-a6700-the-cp-front-subcmd1-handler-is-decoded-the-rm-hold-set-writes-the-state-block-and-sets-event-slots-7-8-9-which-the-board.md), [E9782](evidence/9782-a6700-all-five-av-cam-front-relay-queues-land-in-the-cp-board-daemon-family-and-a-bounded-cold-gate-run-shows-the-cosim-ap-never-issues.md), [E9783](evidence/9783-a6700-the-front-media-stand-in-only-runs-in-cp-peer-lookahead-mode-and-the-real-cp-trigger-is-the-media-event-handler-0xbfabaa.md), [E9784](evidence/9784-a6700-the-board-event-dispatch-furniture-is-named-blob-0x11c6bd0-handler-table-0xe82270-transport-queue-0x92a2482f-and-copier-0xbf12ca.md), [E9785](evidence/9785-a6700-the-m0-sd-recipes-are-ap-only-the-cosim-ap-media-layer-does-reach-the-rm2-path-and-the-cosim-front-media-emitter-is-the-scoped-model-decision.md), [E9786](evidence/9786-a6700-queue-0x92a2482f-is-a-sync-board-state-query-mailbox-not-a-media-transport-and-the-e9784-tag-reading-is-corrected.md), [E9787](evidence/9787-a6700-the-board-dispatcher-is-named-monitor-task-0xbfc908-scans-inputs-and-dispatches-the-0xe82270-pair-table-the-front-media-handler-is-route-b-entry-6.md), [E9788](evidence/9788-a6700-the-slot-and-input-byte-contracts-are-decoded-route-guards-read-slot-bytes-1-3-and-the-arming-setter-plus-input-writer-stay-the-single-remaining-link.md), [E9789](evidence/9789-a6700-the-front-media-contract-fires-and-the-board-daemon-init-runs-but-the-monitor-task-is-never-scheduled-the-vtable-slot-1-creator-stays-the-single-link.md), [E9790](evidence/9790-a6700-the-board-monitor-is-service-1-of-a-receive-driven-daemon-state-machine-the-daemon-wakes-on-queue-0x902804b6-and-the-e9789-contract-armed-the-slot-bytes-but-not-the-wake.md), [E9791](evidence/9791-a6700-the-wake-plumbing-is-named-the-input-record-is-complete-and-the-daemon-wake-is-recorded-as-the-modelled-boundary-of-the-front-media-chain.md), [E9792](evidence/9792-a6700-the-input-state-writer-is-resolved-the-board-daemon-installs-the-arrays-from-firmware-templates-and-the-watch-stream-lives-in-watch-bin.md), [E9793](evidence/9793-a6700-the-vph-pnl-frame-contract-is-decided-i-strong-the-receipts-confirm-59-94-hz-frames-and-the-default-on-flip-is-anchored.md), [E9794](evidence/9794-a6700-the-camv-sync-27-mhz-clock-is-anchored-by-the-firmware-camera-v-record-33366-us-which-is-900900-clocks-over-27e6-and-the-54-mhz-reading-is-the-vph-pnl-recv-side.md), [E9795](evidence/9795-a6700-the-vph-line-input-16-contract-is-decoded-input-16-binds-record-0x16e7088-to-sys-event-1-on-armed-channel-5-and-the-model-stays-deferred.md), [E9796](evidence/9796-a6700-the-pbl-aic-port-name-table-is-located-258-debug-name-pointers-the-eight-vph-pins-are-g13-vph-r1-r3-r4-r5-r7-r8-r9-r10-and-the-router-input-numbering-is-separate.md), [E9797](evidence/9797-a6700-the-cp-vph-line-frame-model-is-implemented-default-on-and-the-e9797-c1-receipt-confirms-vfc3-counts-vph-line-frames-1-1-at-59-94-hz-and-unit-2-input-16-is-raised-per-frame.md), [E9798](evidence/9798-a6700-f29-h4-refuted-the-systemcmdpinrequestdisconnect-message-is-registered-at-load-time-but-never-constructed-or-sent-so-p3-cannot-release-the-parked-entry.md), [E9799](evidence/9799-a6700-the-cp-front-media-contract-tag-is-fixed-to-param-the-option-manifest-regenerates-and-the-tagfix-binary-reproduces-the-e9797-c1-receipts.md), [E9800](evidence/9800-a6700-every-ap-image-is-negative-for-the-display-update-request-qid-0x902804b7-and-av-cam-is-excluded-by-its-own-sibling-qid-constants.md), [E9801](evidence/9801-a6700-the-cp-side-dispatch-from-the-ap-command-queue-to-the-display-service-is-fully-wired-and-the-wake-delivery-to-0x902804b7-stays-the-single-open-link.md), [E9802](evidence/9802-a6700-the-delivery-mechanism-is-named-and-every-0x4B7-candidate-is-typed-decoded-as-a-non-sender-the-producer-is-proven-absent-from-every-repository-input.md), [E9803](evidence/9803-a6700-f29-h1-is-not-reached-the-owner-vtable-0xd32e50-is-never-constructed-in-any-shipped-cp-image.md), [E9804](evidence/9804-a6700-the-f31-h24-wake-probe-ran-the-poke-anchor-is-unreachable-and-the-display-service-chain-is-dormant-end-to-end.md), [E9805](evidence/9805-a6700-f31-h25-key-input-drives-ui-navigation-on-the-real-cp-but-no-ui-activity-ever-posts-the-display-wake-0x902804b7.md), [E9806](evidence/9806-a6700-f31-h25-playback-experiment-attempted-the-play-state-is-structurally-unreachable-in-co-sim-cp-front-key-requires-cp-peer-mutually-exclusive-with-cp-link.md), [E9807](evidence/9807-a6700-f31-h26-the-cp-key-state-producer-chain-is-fully-named-in-software-and-in-co-sim-the-daemon-wake-never-repeats.md), [E9808](evidence/9808-a6700-f31-h27-the-daemon-wake-repeat-source-is-the-sub-micro-vcom-frame-and-the-key-record-writers-are-named.md), [E9809](evidence/9809-a6700-the-display-wake-path-is-armed-one-ca-command-id-1-on-0x901502c7-calls-the-wake-slot-and-the-run-shows-240-dispatcher-hits-with-zero-id-1-messages.md), [E9810](evidence/9810-a6700-f31-h29-refuted-no-shipped-producer-sends-any-ca-id-0-to-4-into-cp-queue-0x901502c7-the-vcom-peer-frame-is-the-only-daemon-wake-producer.md), [E9811](evidence/9811-a6700-f31-h28-model-decision-not-implementable-both-daemon-wake-repeat-entry-paths-are-unfed-in-cpapp-and-the-vcom-responder-is-unnamed.md), [E9812](evidence/9812-a6700-f31-h30-answered-the-qid-0x13a-responder-is-cpapp-s-own-live-osal-sync-service-and-the-slot-1-receiver-is-proven-dead-in-this-firmware-generation.md), [E9813](evidence/9813-a6700-the-e9813-standin-wake-cmd-fires-and-raises-the-decoded-doorbell-line-but-the-cp-ring-scan-0xbd25ae-is-index-driven-and-does-not-consume-the-out-of-band-slot.md), [E9814](evidence/9814-a6700-the-cp-ring-scan-0xbd25ae-is-confirmed-on-the-receive-path-but-its-base-is-the-runtime-pointer-and-the-e9240-high-window-tail-is-a-distinct-index-set.md), [E9815](evidence/9815-a6700-the-tail-driven-standin-fix-delivers-the-wake-chain-through-display-info-msg-send-the-daemon-redispatch-stays-dead.md), [E9816](evidence/9816-a6700-the-standin-wake-was-delivered-to-the-daemon-all-chain-gates-fire-including-the-b6-post-and-the-table0-dispatch-e9815s-daemon-zero-was-a-gate-misplacement.md), [E9817](evidence/9817-a6700-the-second-standin-fire-was-injected-exactly-but-the-guest-never-consumed-it-the-high-head-word-stays-at-26-and-the-scan-is-pinned-to-head-plus-1.md), [E9818](evidence/9818-a6700-there-is-no-head-advance-on-the-cp-side-the-full-consumer-decode-finds-no-writer-of-the-scan-first-index-the-consumer-position-is-the-recv-index-acked-to-ap-page-low-tail.md), [E9819](evidence/9819-a6700-the-head-advance-mechanism-is-caught-live-the-consumption-helper-0xbd24f2-advances-head-mod-62-at-0xbd259c-both-fire-slots-were-consumed-but-only-the-first-posted.md), [E9820](evidence/9820-a6700-the-second-wake-is-firmware-one-shot-semantics-the-wake-slot-handler-0x731f68-advances-the-descriptor-index-ddb-2-to-3-at-0x731f7a-so-ca-id-1-is-unsupported-after-the-first-wake.md), [E9821](evidence/9821-a6700-the-display-wake-repeat-loop-is-a-cp-initiated-sio-transfer-whose-completion-callback-never-runs-the-stand-in-rewind-fired-too-early.md), [E9822](evidence/9822-a6700-the-740017-sio-service-handler-is-registered-by-a-static-init-function-and-runs-in-cosim-the-display-request-waits-on-an-sio-consumer-queue-that-has-no-receiver.md), [E9823](evidence/9823-a6700-the-cp-sio-driver-api-is-a-debug-command-table-with-no-boot-caller-the-outbound-display-wake-queue-has-no-production-drain-register-window-and-intids-named.md), [E9828](evidence/9828-a6700-the-cold-cosim-disambiguation-refutes-the-rendering-opts-the-no-opts-config-crashes-deterministically-at-link-bridge-boundary-29024-in-media-detection.md), [E9829](evidence/9829-a6700-the-e9590-resume-hang-is-attributable-to-binary-1075b4b1-not-the-rendering-opts-both-co-sim-paths-are-blocked-on-the-current-preset-native-build.md), [E9830](evidence/9830-a6700-the-rendering-opts-break-ap-guest-execution-on-the-co-sim-resume-path-refuting-the-content-draw-hypothesis.md), [E9831](evidence/9831-a6700-the-co-sim-resume-silence-is-a-launch-configuration-confound-not-binary-opts-or-barrier-the-env-file-recipe-executes-the-ap-today-e9829-and-e9830-corrected.md), [E9832](evidence/9832-a6700-the-co-sim-resume-gpe0-draws-are-window-limited-30-to-55-and-the-window-crashes-at-boundary-46307-on-the-same-3880-byte-stuck-frame-as-the-cold-path.md), [E9833](evidence/9833-a6700-the-3880-byte-stuck-frame-is-a-3840-byte-bulk-ap-to-cp-dram-copy-burst-whose-txq-backlog-outlives-the-boundary-poll-cap-on-both-co-sim-paths.md), [E9835](evidence/9835-a6700-the-shared-blocker-is-f142-both-stalled-binaries-predated-the-fix-and-the-layout-verified-f142-2c928aee-completes-the-whole-50000-window.md), [E9836](evidence/9836-a6700-the-co-sim-ui-responds-to-ap-keys-and-navigates-but-the-gpe-presentation-stops-at-41349-and-the-cp-display-executor-never-starts.md), [E9837](evidence/9837-a6700-the-one-token-control-gpe-draw-spc-on-moves-the-co-sim-draw-lever-52-to-1637-doorbells-and-1280-real-spc-draws-the-presentation-gap-was-the-config-gate.md), [E9838](evidence/9838-a6700-the-scanout-tap-measures-the-true-co-sim-draw-count-1452-accepted-draws-and-captures-the-pixel-content-the-passive-tap-jitters-epoch-counts-by-about-1.md), [E9839](evidence/9839-a6700-the-h25-executor-start-static-answers-the-successor-the-daemon-starts-at-boot-one-cycle-then-blocks-and-the-wake-is-blocked-upstream-by-h28-h31.md), [E9840](evidence/9840-a6700-the-cold-liveness-discriminator-confirms-the-e9839-correction-the-daemon-entry-hit-exactly-once-at-epoch-339-one-boot-message-at-331-and-the-monitor-never-dispatched.md), [E9841](evidence/9841-a6700-the-h31-2d-static-discriminator-names-the-registration-chain-a-service-init-walk-0x153354-with-sio-as-index-0x92-and-verifies-both-sio-driver-tables-dead.md), [E9842](evidence/9842-a6700-the-h31-timeout-handler-decode-classifies-the-display-wake-boundary-hard-one-shot-per-wake-event-no-internal-retry-all-paths-return-0xff.md), [E9843](evidence/9843-a6700-the-m9-ap-only-pixel-identity-reference-is-structurally-unavailable-stale-ap-ladder-def-binary-plus-reply-stand-ins-plus-a-different-snapshot-mechanism-than-the-co-sim-pair.md), [E9844](evidence/9844-a6700-the-h28-vcom-receiver-0x730bba-the-e9839-record-table-pattern-finds-no-constructor-its-vtable-has-none-and-its-base-zero-references-the-dead-receiver-verdict-stands.md), [E9845](evidence/9845-a6700-the-2d-missing-model-check-finds-no-autonomously-buildable-model-moves-the-metric-C13-owner-gated-A36-inert-downstream-of-H28-the-frontier-is-blocked-on-owner-decisions.md), [E9846](evidence/9846-a6700-the-gpe-draw-spc-default-on-promotion-moves-the-co-sim-draw-lever-without-the-token-1177-accepted-draws-and-1208-spc-draws.md), [E9847](evidence/9847-a6700-the-richer-ap-keys-schedule-nearly-doubles-the-co-sim-draw-census-2203-accepted-draws.md), [E9848](evidence/9848-a6700-the-cp-sio-register-window-model-cp-sio-window-is-built-default-off-and-confirmed-inert-firmware-never-touches-the-window.md), [E9849](evidence/9849-a6700-h31-sio-data-path-static-decode-register-map-accessor-families-and-reachability-decoded-functional-boundary-confirmed.md), [E9850](evidence/9850-a6700-the-co-sim-gate-track-makes-the-M0-gate-list-applicable-in-co-sim-replay-reaches-all-three-milestones-on-real-e9848-data.md), [E9851](evidence/9851-a6700-the-densified-ap-keys-schedule-45-pairs-at-2000-ms-raises-the-co-sim-draw-census-to-2961-accepted-draws-34-pct-over-e9847.md), [E9852](evidence/9852-a6700-the-1500-ms-densification-step-lifts-the-co-sim-draw-census-to-3788-accepted-draws-28-pct-over-e9851-with-a-flat-per-pair-yield.md), [E9853](evidence/9853-a6700-the-1000-ms-densification-step-lifts-the-co-sim-draw-census-to-4244-accepted-draws-12-pct-over-e9852-as-the-acceptance-rate-collapses-to-44-pct.md), [E9854](evidence/9854-a6700-clean-boundary-the-ap-keys-draw-lever-is-exhausted-density-at-its-floor-e9853-key-set-hardware-bounded-five-adc-keys-share-one-port-front-keys-need-cp-front-key.md), [E9855](evidence/9855-a6700-the-scanout-tap-twin-match-fix-reserves-slot-1-for-the-double-buffer-twin-correcting-the-e9853-census-artifact-re-run-accepts-5694-draws.md), [E9856](evidence/9856-a6700-the-700-ms-densification-step-lifts-the-co-sim-draw-census-to-10135-accepted-draws-78-pct-over-e9855-with-per-pair-yield-rising-the-256-event-cap-is-the-next-ceiling.md), [E9857](evidence/9857-a6700-the-ap-keys-cap-raise-256-to-1024-events-admits-the-500-ms-step-which-measures-9320-accepted-draws-guest-issuance-plateaus-and-the-density-ladder-is-exhausted-with-receipts.md), [E9858](evidence/9858-a6700-the-duration-probe-reaches-18634-accepted-draws-84-pct-over-the-peak-and-shows-the-issuance-plateau-is-phase-structured-the-density-duration-lever-is-exhausted-with-receipts.md), [E9859](evidence/9859-a6700-the-700-ms-reproducibility-re-run-measures-11676-accepted-15-pct-over-e9856-exposing-a-host-timing-error-bar-and-a-clean-boundary.md), [E9860](evidence/9860-a6700-the-duration-extension-is-guard-aborted-by-the-stderr-log-64-mib-host-cap-at-267-s-guest-with-sustained-high-draws-and-no-floor-exhaustion.md), [E9861](evidence/9861-a6700-the-clean-400k-re-run-completes-under-the-256-mib-log-cap-and-measures-51440-accepted-draws-176-pct-over-the-e9858-peak-with-no-floor-exhaustion.md), [E9862](evidence/9862-a6700-the-sio-semaphore-held-by-the-unfinished-boot-transfer-corrects-the-every-route-dead-peer-external-reading.md), [E9863](evidence/9863-a6700-vph-ext-window-storage-is-inert-the-cp-touches-101-vph-registers-and-the-frame-apply-loop-never-reruns-because-the-sync-chain-resets.md), [E9864](evidence/9864-a6700-cp-link-bell-line-one-bell-one-p17-4-edge-1-to-1-with-9649-edges-census-7940-accepted-unattributed-h7-stays-open.md), [E9865](evidence/9865-a6700-cp-sio-xfer-controller-model-from-firmware-and-the-sibling-a6400-sio-two-cold-runs-lost-to-model-bugs.md), [E9866](evidence/9866-a6700-vph-unit-2-timers-are-compare-values-and-sync-fires-per-frame-frame-apply-runs-2756-times.md), [E9867](evidence/9867-a6700-survey-of-the-sibling-simulators-and-the-sony-gpl-kernel-as-model-references-and-the-ranked-port-list.md), [E9868](evidence/9868-a6700-the-osd-post-gate-is-cp-internal-state-set-by-ap-display-commands-the-co-sim-ap-never-sends-corrects-e9863.md), [E9869](evidence/9869-a6700-architecture-facts-two-qemu-machines-are-the-base-and-split-problems-are-transport-level.md), [E9870](evidence/9870-a6700-sibling-derived-cp-ports-and-cold-run-sio-completes-then-bnb-dwnldreq-key-fa0009-aborts-the-cp.md), [E9871](evidence/9871-a6700-bnb-dwnldreq-key-fa0009-is-backup-map-a-block-a-all-ones-block-b-holds-the-bonobo-placement.md), [E9872](evidence/9872-a6700-backup-ms-lg-ring-and-bonobo-preload-remove-the-bnb-abort-display-id4-chain-runs-new-blocker-null-store-0x411fd2.md), [E9873](evidence/9873-a6700-bonobo-sio-peer-protocol-derived-from-the-cp-parser-cp-sio-peer-bonobo-removes-the-411fd2-assert-and-the-ap-reaches-rep-shooting.md), [E9875](evidence/9875-a6700-cp-sio-channel-1-is-the-glee-avio-driver-tx-only-channel-5-is-the-display-id-4-request-neither-reads-a-reply-that-stalls-or-retries.md), [E9876](evidence/9876-a6700-appfw-callers-of-the-display-commands-static-leads-vdf-set-panel-out-and-vdf-update-yuv.md), [E9877](evidence/9877-a6700-cp-link-pull-slots-removes-the-61-pciedmac-fails-the-ap-sends-the-display-setup-and-the-cp-rejects-set-osd-layout-because-the-out-select-word-is-5.md), [E9879](evidence/9879-a6700-cp-ap-panel-out-queues-behind-the-boot-panel-out-record-whose-tag-0x2d-never-occurs-so-execute-never-runs.md), [E9880](evidence/9880-a6700-cp-the-saturated-cp-after-epoch-30250-sets-the-run-time-and-the-boundary-sample-costs-four-qmp-commands-per-poll-timebase-boundary-fixes-the-latter.md), [E9881](evidence/9881-a6700-cp-vdf-pool-tag-0x2d-is-a-trigger-sent-by-the-two-child-sequencers-which-wait-on-tag-0x2f-panelevfinfracmdcomp.md), [E9882](evidence/9882-a6700-cp-the-panelevf-channel-completion-waited-for-a-status-bit-of-the-display-output-block-0xf1250000-that-plain-storage-hid-cp-disp-latch-lets-the-boot-panel-out-record-finish.md), [E9883](evidence/9883-a6700-cp-video-output-units-0xf1246000-7000-poll-a-ready-bit-cp-vout-ready-lets-the-first-osd-post-and-go-run.md), [E1200001](evidence/1200001-a6700-cp-isp-pipe-offline-workpack.md). Withdrawn claims: C9222 retracted (superseded by C9240); C9235 refuted; C9244 retracted (superseded by C9248); C9254 refuted; C9311 retracted (superseded by C9320); C9312 retracted (superseded by C9319). Full batch summary and next steps: [a6700-cp/FINDINGS.md](a6700-cp/FINDINGS.md).
<!-- /generated:a6700-current -->

**Earlier (E9513-E9553, 2026-12-03):** in co-sim with an [A] map-A Backup value (the camera's own map-B `0x8_09000000` for item `0x00FA006C`) the real CP capsrv and `mpr::Init` pass ([E9513](evidence/9513-a6700-backup-item-0xfa006c-is-the-cp-capidtbl-base-map-b-0x8-09000000-passes-capsrv-and-mpr-init.md)); the AP then blocked in `init_hdmi` because the CP ADF readiness callbacks wait for a SYS_EVENT class-5 tick (E9516-E9519); CP INTID `0xFB` is the MTG RECV sync tick ([E9550](evidence/9550-a6700-cp-intid-0xfb-is-mtg-recv-sync-not-zpd-general-class-5-tick-contract-proposal.md)), and the opt-in, default-off `cp-mtg-recv-tick` ([E9551](evidence/9551-a6700-cosim-mtg-recv-tick-model-unblocks-adf-mode-2-hdmi-parked-frame-drains-and-ap-leaves-init-hdmi-next-boundary-icdt-pcidma-q5-refused.md)) lets the AP leave `init_hdmi`, reach the first screen request and present the OSD. Open boundary: the AP UI thread stalls in `scr0039_boot_controller::process_power_on` for event `0x01000081` ([E9553](evidence/9553-a6700-cosim-ap-ui-thread-stall-is-the-process-event-std-function-handler-scr0039-boot-controller-process-power-on-for-type-3-event-0x01000081-not-model-future-wait-last-ungated-wait-open.md)); the Icdt q=5 refusal is a side effect (E9552). The CP static census stands at 40.90 % (E9520-E9526). Dated milestones with images: [a6700-cp/MILESTONES.md](a6700-cp/MILESTONES.md). The paragraphs below are the E9445-E9464 and E9444-era status; the "Newest" co-sim sentence there (AP hang at cold-boot step 0x1E) is superseded.

**Latest (E9445-E9464):** AP-only probe: firmware-rendered OSD (110 draws, 0 refused, [E9445](evidence/9445-a6700-m0-cycle12-decoded-blend-glyphs-presented-osd-buffer.md)), hardware-key input (opt-in `ap-keys`, `input.ko`'s own scan; E9448-E9450) and MENU navigation (front-key service `0x90280132`, key overlay, GPE texture wrap; [E9452](evidence/9452-a6700-m0-input-gpe-spc-texture-wrap-main-menu-navigated-across-pages-menu-back-and-play-no-card-screen.md)), all with stand-in CP replies. Co-sim: the real CP answers request A/B and cmd 4, the AP still stops at G1 ([E9446](evidence/9446-a6700-m6f-m6i-request-a-and-cmd-4-answered-by-the-real-cp-lif-needs-lens-data-area-and-blob-0x01250005.md)); the CP scans no UI keys ([E9447](evidence/9447-a6700-cp-key-dial-scan-contract.md)). Newest: the co-sim AP hangs in `mpr::Init` at cold-boot step 0x1E ([E9453](evidence/9453-a6700-m6j-m6k-ap-frame-loop-waits-in-model-future-for-sequence-cold-boot-before-g2.md)); AP-only playback hits the unmodelled CP hardware JPEG codec and video-plane mix ([E9464](evidence/9464-a6700-m0-playback-contract-cp-hardware-jpeg-codec-path-decision-co-sim-boundary.md)). Tracks: M6a co-sim to G2 (`mpr::capidtbl::Init`), then the codec model; QEMU 11.1.4 is the default. The paragraph below is the E9444-era status.

Hub: [a6700-cp/FINDINGS.md](a6700-cp/FINDINGS.md) (platform facts, opt-ins, milestone stop points, corrections, tooling rules); inventory: [a6700-cp/INVENTORY.md](a6700-cp/INVENTORY.md); handoff: [a6700-cp/NEXT_SESSION.md](a6700-cp/NEXT_SESSION.md). Status: the M5 link transport is closed ([E9412](evidence/9412-a6700-m5e-cp-link-bell-latch-implemented-combined-m5-m0-cosim-ap-consumes-cp-bells-to-head-35-no-oops-frame-loop-stalls-at-g1-real-cp.md): pull + defer + CP bell-out + latch, AP head 35, 0 Oops to 40 s); M0 is not reached: with the real CP the AP frame loop stops after G1 (E9412) because no AP request body reaches a CP service (the CP DMAC model aborts all 55 CP payload pulls; [E9422](evidence/9422-a6700-m6-cp-inbound-row-consumption-gap-cmd-0x300.md)), and with CP stand-ins it blocks in `scr0039_boot_controller::process_power_on` behind the sync row `0x0329` ([E9419](evidence/9419-a6700-m0-probe-ackall-run-i-passes-0165-sends-0150-process-power-on-never-returns-0329-sync-row-acked-without-reply-tpidr-el0-is-readable.md)); the CP stops at Adam gate G2 (state 5, [E9398](evidence/9398-a6700-cp-config-e-three-runs-no-abort-adam-initialize-stops-at-gate-g2-code-5.md)). One clear draw, no content frame in the co-sim. **First firmware-rendered OSD frame in an AP-only probe run ([E9444](evidence/9444-a6700-m0-cycle11-gpe-draw-spc-first-non-clear-osd-frame.md), run `zs11-r1`, draw #46):** the shooting-screen OSD ("NO CARD RAW H-X.FINE 26M 4:2:2", AF ON, MECH, icon column) is drawn by unmodified appFw/libgpe GPE sprite commands from 25 LDEC-decoded images. This is a PROBE result: the CP replies are zero-sync stand-ins (`cp-seq-probe-zero-sync`, E9429-E9440) and the blend byte order is [A]; it is not a fidelity claim. The real-CP co-sim still stops at G1 (M6: [E9437](evidence/9437-a6700-m6b-cp-option-install-and-lif-servers-never-start-backup-map-a-gates.md)-[E9439](evidence/9439-a6700-m6d-m6e-boot-phase-task-fatal-on-backup-group-0x29a-then-touch-panel-type-missing-from-map-a.md)). QEMU 11.1.4 cut-over verification ([E9431](evidence/9431-a6700-qemu-11.1.4-cut-over-verification-ladder-identity-until-stop-cp-and-cosim-pair.md)): items 1-3 pass, item 4 partial; the default switch is deferred.

## ILCE-6700 CP technical reports as numbered evidence (E9230-E9392)

Newest record (2026-12-02): [E9363](evidence/9363-a6700-cp-bell-latched-then-data-abort-and-exception-halt.md) (the INTID 290 bell is latched but not taken; a publish plus bell gives a NULL data abort on the CP; claim C997). F12: [E9362](evidence/9362-a6700-f12-head28-0x033f-system-sound-address-opt-in-head-29.md) (opt-in `cp-adf-svc033f` answers the head-28 row 0x033F; the AP ring head moves 28 -> 29; claim C994). Previous: [E9359](evidence/9359-a6700-cp-idle-producers-log-sink-and-link-attach.md) (the idle CP is paced by real timers and waits for AP input; the milestone text is queued to log channel 0x8F013A, not the UART; with the AP-role reference peer attached the CP sends only HELLO; claim C993). Before it: [E9358](evidence/9358-a6700-cp-store-loop-window-overrun-and-idle.md) (the CP store loop at 0x612980 is a real STRD memset whose span lies past the model DRAM that window row 1 claims; an opt-in `cp-dram-window` removes the overrun, and the boot then idles with no UART milestone; claim C992). Before it: [E9357](evidence/9357-a6700-cp-ospi-flash-stig-rdid-sweep.md) (opt-in `cp-ospi-flash` on a constructed NOR image from the update's pformat layout: RDSR and the 256-step RDID capture-delay sweep are answered, PHY-ready follows the enable, the boot passes CSPI_SetConfig and then stops in a store loop outside the OSPI block; `loader_spi.bin` reaches the driver, `loader_nor.bin` makes no device access; no run reads the flash data yet, claim C991). Before it: [E9356](evidence/9356-a6700-f12-head28-0x033f-system-sound-address-identity.md) (F12 head 28 row 0x033f is the system-sound address query, CP reply reads 8 bytes at a RAM address outside the image; static, no opt-in; E9354 `adf_get_func` guess superseded). Previous: [E9354](evidence/9354-a6700-f12-head28-0x033f-sender-and-trace-filter.md) (F12 head 28 row `0x92840747 len 8 cmd 0x033f`: the log-only filter `ap-send-trace-dst-w0` reaches its dump, but the AP sender is not identified at the send and the reply is data-returning, so no opt-in; head 27/28 controls unchanged, claim C988). Before it: [E9352](evidence/9352-a6700-f12-vdf-set-timecode-sender-trace-and-opt-in.md) (AP/CP, log-only opt-ins `ap-send-trace`/`ap-send-trace-dst` and opt-in `cp-vdf-timecode`, claim C986): the head-28 `0x9059000e len 52` row is appFw `vdf_srvc_set_timecode` from `model::sequence_boot::run_i`, which blocks for a reply; the CP handler's status is a constant 0. With the reply opt-in the head moves 27 -> 28 and stops on a refused `0x92840747` cmd `0x033f` row; the flag-off control stays at 27. Earlier: [E9351](evidence/9351-a6700-cp-ospi-config-model.md) (CP side, opt-in `cp-ospi-model`, claim C985): CONFIG bit 31 reads idle, so the `0xF1054000` idle wait passes; the boot then stalls on a readback wait on `+0x14` (8,953 reads, value 0). UART empty in both runs; the ADAM_BOOT anchor is not established. Earlier: [E9350](evidence/9350-a6700-cp-mmio-trace-catchall.md) (CP side, opt-in `mmio-trace` logging, claim C984): an observer-free run logs the catch-all accesses; the CP polls `0xF1054000` (8,953 reads, value 0) from 8.0 s to the end of the trace, and zero-clears `0x10384B00..0x10FFFFFC` for about 13 s. The poll's device and producer are not identified, and the boot-log anchor needs an HMP dump. No model. Earlier: [E9349](evidence/9349-a6700-pcie-link-gen3-opt-in.md) (AP side, opt-in `pcie-link-gen3`, claim C983): the `pcie_set_link` speed poll is decoded from the kernel, and the model removes its 104 per-boot speed errors; the boot still stops at `uipc_stat_kernel.txt Created.`, so the F28 boundary does not move. Earlier: [E9348](evidence/9348-a6700-svc92840747-cmd-0330-opt-in-head-28-boundary.md) (opt-in `cp-adf-svc0330`, claim C982, observer-free run pair): with the flag on, the head-27 `0x92840747` cmd `0x0330` row is acked and answered with the constant 12-byte reply, and the boot moves to head 28; the flag-off control stays at head 27. Head 28 (`dst 0x9059000e len 52`) is refused and not decoded. Earlier: [E9347](evidence/9347-a6700-f12-cmd-0330-set-volume-cp-handler-static.md) (static, no run, claim C981): the F12 `0x92840747` cmd `0x0330` SET_VOLUME CP handler replies with a 12-byte body whose status word is a constant 0 on every path, independent of the audio hardware call. An opt-in exact ACK is the next code step (no run yet). Earlier: [E9346](evidence/9346-a6700-f28-proc-osal-uipc-read-handler-static.md) (static, no run, claim C980): the `uipc_stat_kernel.txt Created.` line comes from the `uipc_dumper` kthread; its `/proc/osal/uipc` read handler has no device or register access, so no awaited register and no success-path UART line is named. Earlier: [E9345](evidence/9345-a6700-f28-uipc-stat-dump-after-created-static.md) (static, no run): the line after `uipc_stat_kernel.txt Created.` is the OSAL UIPC stat dump in `osal_uipc.ko` (claim C979); no device register is named yet. Earlier: [E9344](evidence/9344-a6700-f28-pcie-rtsta-w1c-opt-in.md) adds the F28 opt-in `pcie-rtsta-w1c` (default off; DBI 0x90 bit 16 write-1-to-clear, bit 17 read-only). The kernel's PME poll loop is gone and the boot moves one uart line past `[UDTR_MEDIA] end` to `uipc_stat_kernel.txt Created.` (guest 168.73 s), then stays flat for 40 s wall: a gate, not a fix. [E9343](evidence/9343-a6700-run-early-exit-gates.md) adds observer-free stop gates to `a6700_run` (`--stop-on-uart`, `--stall-after`, a verdict field); a 20 s stall window is too short because the boot pauses at least 20 s. [E9342](evidence/9342-a6700-caminit-observer-free-180-300.md) runs the F25 CAM_INIT preload configuration observer-free to 180 s and 300 s: the IDT TOP gate `0x17AF0D8` stays 1, the log is byte-identical to E9316, CAM_INIT completion is not observed, and the blocker after the `ADAM_BOOT` end is not located.

Newest F12 record: [E9341](evidence/9341-a6700-svc92840747-cmd-0330-cp-handler-ownership.md). The head-27 `0x92840747` cmd `0x0330` sender (`adf_set_volume`, verified in [E9339](evidence/9339-a6700-svc92840747-cmd-0330-set-volume-reply-contract.md)) feeds a CP-side ADF audio output path in `cpapp-b` (the `[ADF]SET_VOLUME` string at `0x1762e8`); its status path is not decoded and reaches audio hardware, so no reply or ACK is added and the boot stays at head 27.

Previous F12 record: [E9338](evidence/9338-a6700-svc909a-cmd-0127-send-only-ack.md). The 0x909A015A cmd 0x0127 row at head 56 is send-only and is acked as an opt-in ACK (`cp-adf-svc909a-0127`, default off); the boot then stops at a reply-required 0x92840747 cmd 0x0330 row on the second lap (head 27), refused and not acked.

The CP technical reports are numbered evidence records E9230-E9344 under
[docs/evidence/](evidence/): the loader stage, resource/unit-config, backup generation,
stream-link/ADC/PL330/AIF, wait map, DMAC, AP link, protocol and harness, loader exec
(E9230-E9244), then the AIF/CamCore/CamTdl/TdlAif/ZPD page chain, the CP link harness,
the AP ADF status rows, the imaging PID sets, the display scanout tap and the PCIe L0
decode, the VFX completion source, the RdcL0 group, the ADF rows ST5-ST7, the ASPM offset
fix, the rm2 binding mechanism, the first CP bank-A publish, the DWC3 M0/M1 probe, the
CAM_INIT NULL-store diagnosis (E9245-E9297), the counted `cp-rdcl0-groups` measurement at
`0xF3820158`, the `0x6C` overlay and the `0x7B` consumer contract, and the ADF service rows
`0x909C015B` `0x0101`, `0x909A015A` `0x0109` and `0x92840747` `0x0161` that carry the AP
display head to idx 30 (E9298-E9304), then the imaging PID sets, the BK4 item `0x7B`
IDT block chain and the `sabin/idt_cam.bin` preload at `0x09139000` that opens the IDT
TOP gate (E9305-E9315), and the observer-free run of that preload configuration to 90 s
(E9316). An earlier newest record was
[E9322](evidence/9322-a6700-img-4023-sender-and-opt-in.md) (the 0x4023 sender and the
cp-adf-img4023 opt-in; E9320 is the previous step), and
[E9323](evidence/9323-a6700-4037-4023-sequence-rows.md) (exact pairs for the head-43 0x4037 and
head-44 0x4023 sequence rows; the boot runs to head 47), and
[E9326](evidence/9326-a6700-4037-head47-pair-c-and-head49-boundary.md) (the head-47 0x4037 exact pair;
the boot runs to head 49, where a pid 0x4084 row on 0x90030001 is refused until its sender is
decoded), and [E9328](evidence/9328-a6700-4084-exact-pairs-and-head-51-boundary.md) (the 0x4084
AE-lock sender is send-only; exact pairs at heads 49 and 50; the boot stops at head 51 on a pid 0x40fb
row), and [E9332](evidence/9332-a6700-40fb-and-4084-pairs-c-d-head-54-boundary.md) (exact pair for the
head-51 0x40fb row; 0x4084 pairs C and D at heads 52 and 53; the boot stops at head 54 on a second 0x40fb
row, w1 0x8000001a), and [E9333](evidence/9333-a6700-40fb-pair-e-head-55-iris-drive-boundary.md) (exact pair E for the head-54 0x40fb row, w1 0x8000001a; the boot stops at head 55 on a pid 0x4028 iris-drive row, w1 0x8000001b, refused and not acked), and [E9336](evidence/9336-a6700-iris-drive-pair-b-head-56-cp-seq-boundary.md) (the iris-drive row is send-only; exact pair B, w1 0x8000001b, is acked under cp-adf-img4028; the boot stops at head 56 on a 0x909A015A cp-seq row, refused and not decoded). The navigation index remains
[docs/a6700-cp/README.md](a6700-cp/README.md); the AP and CP addresses are converted with
[docs/A6700_ADDRESS_MAP.md](A6700_ADDRESS_MAP.md). The numbered run receipts E9218-E9229 stay
separate; this move does not change any claim or test result.

## ILCE-6700 CP pbl_adc wait and PL330 frontier (2026-11-30 / E9224)

[E9224](evidence/9224-a6700-cp-adc-wait.md) resolves the entry-0x94 plateau: the
`pbl_adc_open(0)` retry loop issues a 1-unit OSAL relative delay to queue `0x00910041`
and blocks in the CP's own PBL-timer service; the compare-match interrupt was never
delivered. The opt-in `cp-timer-irq=on` supplies the image's INTIDs 413..416, the loop
takes its 999-unit timeout at `0x571C4C`, `0x0094` returns `-6`, and the boottime ring
records `0x0095`, `0x0096` and `tsk_init end`; the default-off control stays at
`0x0094`. The new first UNMAPPED is `0xF1056000` (PL330/DMA330) at PC `0x00BD9C8A`,
inside the `0x0096` handler `0x572E18` (`0xF1056000 + ch<<12`). The failed INTID-445
attempt stays as a superseded boundary.

## ILCE-6700 AP-side cp-link loopback (2026-11-30 / E9225)

[E9225](evidence/9225-a6700-cp-link-ap-loopback.md) implements the AP side of the typed
link: `cp-link=<chardev>` in `sony-a6700`, an `A6700LinkOps` backend with the local
`cp-peer` and a chardev endpoint, atomic three-part bank-A `WRITE`, `READ_REQ/RESP`,
`BELL` and fail-closed inbound validation. Run `run-cp-link-5` sends 27 publishes
(slots 0..26); the first is the 112-byte frame (slot/tail/flag) with descriptor
`PA 0x4081FF8C0, len 0x60, dst 0x92A208FC, status 1`; the peer acks, the AP applies the
LOW ack and the BELL raises P17.4/INTID 92. `bad_writes=0`, no DMA failure, `cp-peer`
control identical; an out-of-range write returns `ERROR 1` and writes nothing. The
builder reports 3468 tests OK. `READ_REQ/RESP` and the CP-side endpoint remain open.

## ILCE-6700 CP AIF/AIC port frontier (2026-11-30 / E9228)

[E9228](evidence/9228-a6700-cp-f3411008-family.md) identifies the first post-`tsk_init`
stop `0xF3411008` as AIF/AIC port 16's `+0x8` field register (setter `0x00B4486E`, RMW,
no status/DMA) on cpu 2, reached from `FUN_00760B70` → `0x00760C98` → `FUN_0076F654` →
the port table `0x00D345D8`. The opt-in `cp-aif-window=on` maps exactly `0xF3411000` as
plain storage; after the pass `+0x8 = 0x00111100` (ports 16/30/32/6), the boottime ring is
byte-identical to E9227 (87 records through `tsk_init end`), and the fail-closed stop
moves to `0xF3511008` at the same PC. `0xF3480000` is a separate 64 KiB line/timing-like
group; `docs/evidence/9237-a6700-cp-display-audio.md` lists the AIF/AIC port network and that group.
The default no-timer path is not reproducible on this host (cp-run-122 enters the
exception monitor between `0x0030` and `0x0094` with no UNMAPPED); all timer-IRQ runs are
stable.

## ILCE-6700 co-sim link harness and bank-B pull (2026-11-30 / E9229)

[E9229](evidence/9229-a6700-link-harness-and-read-request.md) adds the deterministic
co-sim harness (`tools/research/a6700_link_harness.py`) for the AP machine and its
`cp-link` chardev. `run-ap-fake-1` and `run-ap-protocol-1` drive the C endpoint with the
reference `a6700_link.Peer`: 27 frames are sequence-validated, the first publish is
byte-identical to the golden 112-byte `WRITE`, the ack is applied and `BELL` raises
P17.4. The bank-B path completes end-to-end (`READ_REQ` id 1 space 2 PA `0x600000000`
len 8 → `READ_RESP` id 1 status 0 → AP DRAM `0x4081fd140` len 8; bank B done bit 0;
`reads_served 1`), closing E9225 §8.1/§8.2. The `cp-stub=off` control fails closed,
kills its peer and removes the socket. The CP-side endpoint is still absent, so
`--side cp|both` exits 2; visible UI therefore remains open.

## av-cam.bin Phase 0 index and research map (2026-11-28 / E0759)

[E0759](evidence/0759-avcam-phase0-index-shards-and-research-map.md) implements
Phase 0 of the av-cam research plan: a flat `ORIL` scanner and SQLite map
(`tools/research/avcam_image.py`, `avcam_indexer.py`), a ten-domain shard set
(`avcam_domains.py`, `avcam_shards.py`), a fail-closed progress dashboard
(`avcam_dashboard.py`), a pointer-flow string xref pass (`avcam_xrefs.py`) and a
validated Ghidra raw import (`avcam_ghidra.py`,
`tools/research/ghidra/AvcamOrilImport.java`). On `90d515cf...` it measures
58,144 candidate functions, 301,722 call edges, 21,046 strings, 748 tags, 1,220
MMIO pages and the 285 records at `0x645773c8`, resolves 10,837 function→string
references over 7,625 strings (511/748 tags), and writes
`artifacts/analysis/avcam-map/`. The Ghidra 12.1.4 receipt imports the flat image
as `ARM:LE:32:v7` at `0x635c6000` with the eight measured blocks, creates 512
bounded functions, decompiles 16 entry addresses and completes the existing
`BoundedThumbProcedures` queries. The dashboard reads **0.00 %** because every
item is `UNMAPPED`: Phase 0 filled denominators, not evidence.
[docs/AVCAM_RESEARCH_MAP.md](AVCAM_RESEARCH_MAP.md) is the map of the deep
research still required per area (1A–1C, 2A–2F, 9R); no area is decompiled and
no camera was accessed.

## WiFiSync camera-side mod (2026-11-24 / E0698)

[E0698](evidence/0698-wifisync-camera-side-mod.md) implements the camera half of
the 5 GHz background-transfer plan as a RAM-only `SMOD v2` mod
([`mods/wifisync/`](../mods/wifisync/README.md), [design](WIFISYNC_MOD.md)):
a `ConPutWriteStill` interposition, a single worker thread serving
HTTP `:8765` (`/status`, `/events`, `/manifest`, `/file` with Range, `/ack`),
Smart Single-Best (RAW+JPG sends only `.ARW`), read-only Sony `Fsys` reads
behind size/FNV/prologue identity checks, and an AP script
(`bcmdhd` + `wpa_supplicant` AP mode + `dhcpd` at `192.168.122.1/24`) with
`low`/`deep` standby. Verified offline: 72 core assertions on x86-64 and on
Cortex-A5 Thumb (93 Unicorn checks including packaging), 62 end-to-end TCP
checks with SHA-256/Range/CRC, and 22 Phase 0 firmware contracts. No camera was
accessed; the physical 5 GHz AP, on-camera WFS reads and `iperf` gate remain
open.

The earlier no-peripheral captured-profile [E0527](evidence/0527-qemu-task43-initialization-flag-wait.md)
decodes Task 43's first display wait as flag 10, mask 3, pattern zero, not the
later `0x3373` loop. Its unasserted IRQs and dormant Task 65 remain bounded
observations; they do not replace the later QEMU device-model and rear-panel
results above.

## CXD90045 MISCREG/eFuse & A6400A Jiritsu Chunk Planner (2026-11-19 / E0643)

[E0643](evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md)
confirms neither `DGU5` (`nflashaB0`) nor the `ILCE-6400` (`8.2.6.0`) /
`ILCE-6400A` (`8.2.7.6`) kernels verify kernel signatures, verifies live
`ILCE-6400` `MISCREG`/`eFuse` MMIO (`0xF2915000=0x00000500`,
`0xF2915010=0x0c01002b`) via a bounded single-page `/dev/mem` read, documents
synchronous `dlopen("/tmp/jiritsu/libJit.so", RTLD_LAZY)` at `0x5D08` in
`ILCE-6400A` 1.01 `libJiritsu.so`, and adds `--mode plan-chunk-dump` to
`tools/research/a6400a_jiritsu_bootstrap.py` for single-slot `<= 512 KiB` RAM
partition dumps (allowing `/dev/nflashaB0`/`B1` while rejecting `/dev/nflasha23`).

## CamCore register model (2026-11-19 / E0637)

Merged pull request #42 maps `cxd90045-camcore` over `0xF3010000` (64 KiB,
priority -500) in the default machine. The posted score keeps step 26 and
lowers distinct unmodelled addresses from 2,322 to 1,310. It was not re-run
here. The opt-in live-view CamPig window still covers this block when that
pipeline is enabled. See
[E0637](evidence/0637-camcore-f301-contributor-boot-score.md).

## Contributor emulator scores (2026-11-19 / E0614–E0618)

Comments on merged pull requests #35, #37, #38, #39 and #40 are recorded as
[E0614](evidence/0614-f280-clock-readback-contributor-boot-score.md) through
[E0618](evidence/0618-f388-readback-contributor-boot-score.md). They are the
contributor's quiet-host boot scores, not a local re-run. Reported final
state stays step 26 of 43, step `0x8004`, module bit 2 `0x0323`/`0x0320`.
Read-back windows `0xF2800000`, `0xF3500000` and `0xF3880000` reduce
unmodelled pairs. `TB_JMP_CACHE_BITS` 14 and the v11 per-block SD insertion
check are speed claims on that same state. No physical camera check is
claimed. The later [opt-in lens rail reply](evidence/0591-qemu-a6400-first-live-view-frame.md#captured-step-26-sub-micro-lens-rail-acknowledgement)
is a different replay, not part of those scores.

## USB delivery update (2026-11-18)

2026-11-19 [E0655](evidence/0655-qemu-first-view-ptp-and-native-dwc3-reset.md)
shows that early native cable delivery passes the sampled FirstView checks.
A stock Play press separately clears the observed `NeutrOn` flag and restores
`ModelCamera` readiness, but original I-InputMain still suppresses USB with
reason `0x11`. Native bulk OUT fixtures and a Sony PTP data/response validator
are separate from stock USB proof.
The Unicorn E305 replay enters the live-bound DWC3 reset and stops before
the PL310 sync write; complete startup, SETCONFIG, and teardown remain open.

2026-11-19 [E0654](evidence/0654-usb-stock-attach-and-fusb-start-guard.md)
observes the original `ModelCamera` `NeutrOn` store followed by a false
readiness result. With the stock `P` display, VBUS reaches the original jack
handler but neither starts the DWC3 gadget nor returns a DEVICE descriptor.
In Unicorn, the opt-in original FUSB `SET_MODE` leaf runs, and E305 stops
at the bound `dwc3_gadget_otg_probe`. No Sony data transfer, process-owned
SETCONFIG lifecycle, or streaming is established.

2026-11-19 [E0619](evidence/0619-native-usb-release-model-camera-readiness.md)
reaches the enclosing still-recording USB-release paths. Binding group 1
receives valid not-ready replies from `ModelCamera` (`0x0B`), while
`ModelStillRec` (`0x0F`) is ready. Paired none/bars traces match the exact
native byte load; a separate writer trace records original stores `1,0,1,0`.
The last clear returns to `libObj+0x4AA0A4`. Next is that caller's original
state dependency; no missing hardware response or connection to the separate
step-26 wait is established. No production emulator code changed.

2026-11-19 [E0613](evidence/0613-original-usb-key-inhibit-owner-and-release-boundary.md)
identifies the original application-delivery gate. Startup code queries alias
`@M001` parameter `0x100=1` and natively inhibits USB physical key `0x07000001`
(`0 -> 1`). I-InputMain matches the live `0x15040010` subscription but suppresses
it with reason `0x11`. The original clear helper and six discovered direct
call sites are unobserved in paired bounded replays. Next is authentic
still-recording initialization/release, not an injected USB event or ready flag.
No hardware model changed; 56 receipt checks pass.

2026-11-19 [E0612](evidence/0612-captured-usb-receive-and-ready-gate.md)
uses captured-code probes: original USB attach/detach messages reach Linux
I-InputRecv on `0x007A0020`, resolve key index `0x19D`, pass its suspend check,
and reach I-InputMain on `0x007A804C`. Sampled ROOT `0x102=2` and ready-checker
return `1` qualify a ready observation, not a stock USB flow. No application
USB event/ActionOpenUSB is observed. Next is I-InputMain subscription filtering
and callback delivery; neither a mandatory ORIL return hop nor missing ROOT
readiness is established as the blocker. No hardware model changed.

2026-11-19 [E0611](evidence/0611-qemu-usb-input-chain-identity-boundary.md)
starts the USB attach-chain plan. Two offline boots reach the original P
display after center and observe attach/duplicate-attach/detach edges, with
and without the bars source. Captured BK4 USB Connection is `04`. Saved
filesystem qualification finds different captured libObj/viewUnified2 code
from the packaged probe inputs; historical zero hit counts do not locate
the gate. Resolve captured entries and ORIL delivery before implementing a
missing hardware contract. Phase 1 remains incomplete.

[E0598](evidence/0598-qemu-token-driven-ep0-configuration.md) adds optional
host-driven EP0 ownership, status ZLPs and NRDY/NAK retries. Two final runs
of original firmware complete DEVICE/address/configuration exchanges and
GET_CONFIGURATION=1, with UDC configured. The original bus-power/HID function
is not UVC; non-EP0 data, chains, packetization and video remain unqualified.
The legacy descriptor replay and 44 profile checks remain unchanged; 33
native EP0 boundary checks pass.

[E0597](evidence/0597-qemu-original-gadget-start-and-device-descriptor.md)
traces E0596's CUsbSvc state 7 to E305's native -EBUSY, caused by the
unimplemented F0200024 bit-0 guard. Two physical read-only MSC samples
qualify an opt-in connected-state snapshot. Original create then returns 0,
service reaches state 3, created=1, and the driver arms its ring and RUN;
GET_DESCRIPTOR returns the original bus-power DEVICE descriptor 054C:096F.
At that checkpoint control status/address/configuration were unqualified;
E0598 adds the bounded virtual sequence, while UVC remains unqualified.
The actual captured kernel is pinned separately from earlier packaged static
leads; matching addresses do not establish matching kernel bytes.

[E0596](evidence/0596-qemu-original-usb-service-startup.md) exercises original
USB configure/start commands inside QEMU's captured process, through an
explicit identity-checked diagnostic mod. UsbControl reaches FSM 7 with
configured/started masks 4/4 and the kernel logs transfer to Gadget. The
sampled bus-power registry created byte is 0; DWC3 has no event ring/RUN or
descriptor reply. The E0594 separate-open boundary is passed through the
original service; actual class/gadgetcore activation remains unqualified.

[E0595](evidence/0595-dwc3-physical-hardware-parameter-profile.md) adds a
physical-camera-backed, opt-in QEMU DWC3 GHWPARAMS profile. Two MSC read-only
samples agree; 20 native qtest reads preserve the historical default and
verify the new values. This qualifies identity registers, not the encoded
capabilities or transfers. The E0594 exclusive-open/original-service startup
boundary remains open.

[E0534](evidence/0534-original-process-usb-gadget-registration-and-otg-boundary.md)
regenerates original `im.elf` state and uses its libc heap, pthread state and
queues for configure/start commands. Original actions reach FSM
`1 -> 5 -> 6 -> 7` and create/link a bus-power gadget registration record.
`created=0`: original `createGadget` stops at unqualified OTG `SET_MODE`
`0x4001E30C`, mode 2. No hardware reply or SETCONFIG event is supplied.
Configure-stage heap ownership balances; the pending start retains its owners.
The boundary checkpoint retries the unanswered ioctl rather than skipping it.
Next for this separate Unicorn path: native OTG/class/gadgetcore startup contracts, then original event
production, delivery and full teardown. End-to-end configuration remains open;
[E0524](evidence/0524-original-local-osal-setconfig-route.md) is still the separate
isolated SETCONFIG delivery proof.

## A6400A service-packet update (2026-11-17)

[E0532](evidence/0532-a6400a-dmm-metadata-bounds-and-lifetime.md) extends
[E0525](evidence/0525-a6400a-jiritsu-senser-offline-packets.md) with an explicit
`--dmm-fixtures` policy: original 24-byte metadata exchanges, separate share/open
counter controls, bounded borrowed-buffer lifetime and eight repeatable packets
to a memory-only sink. Raw lengths 0, 1 and 4096 serialize exactly; failed
metadata/release completions cannot authorize sending. The physical fixture
address stays unmapped. Default replay retains all seven earlier packets and
stops before DMM metadata. Authentic allocation, multi-extent replies and full
owner teardown remain unsupported. No authentication, filesystem service, USB
command or physical compatibility is claimed; the profile remains `reference`.

## GPU completion update (2026-11-17)

[E0530](evidence/0530-gles-tgid-completion-and-shared-memory-boundary.md) verifies
the original same-TGID completion/reset and fast-flag rules, with selective
modeled cross-FD wake and no user-stack context guessing. The 128 KiB
`dmpgles2` mapping is software-shared memory, not the 16 KiB GPU BAR; bit 24
selects caller recovery, not event presence. Historical assumed engine
completions are not qualified GPU work.

Opt-in `--gles-device kernel-bound-tgid` preserves unknown shared bytes and
unsupported MMIO as explicit stops. Two original-process replays stop at
146,135,735 instructions, `libObj+0x72BF96`, on the first shared-memory read.
OSD A/B remain unmapped; no firmware-produced display frame is claimed.
Next: establish real shared backing/initialization, then functional GPU
operations, IRQ and guest-driven presentation without assumed success.

## Local ILCE-6400A firmware-dump research

The links below refer to the local a6400A E0667–E0675 evidence series
(2026-11-14 to 2026-11-16), not the upstream menu records with those IDs.
Each entry records the state at the time, including limits later superseded.

**E0643 native reader — all 17 allowed partitions (2026-11-21):** the
[complete allowed-partition follow-up](evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md#8-read-only-cache-reclamation-atomic-ipc-and-all-17-allowed-partitions)
uses read-only `POSIX_FADV_DONTNEED` on packaged boot/asset files (`MemFree`
`8,500 -> 24,660 KiB`, ending at `25,432 KiB`), `POSIX_FADV_RANDOM` on raw
sources, and atomic `rename(output.tmp, output)` to capture and SHA-256 verify
all **17 allowed nonzero `nflasha*` partitions (`1,354,694,656` bytes:
`nflashaB0`, `B1`, `1..7`, `10..13`, `15..18`)** without lowering the 8,192-KiB
guard (`nflasha5` matches E0673 bit-for-bit). Private `tmpfs` unmount/rmdir,
owned-file cleanup, `USBSTOR` restoration, owner battery-removal recovery, and
native postflight pass. Excluded `nflasha23` and whole-device `nflasha` remain
unacquired, and mounted partitions (including `nflasha6`) are non-atomic live
snapshots rather than a factory-pristine full backup.

**E0643 safe RAM qualification:** the
[diagnostic/private-probe follow-up](evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md#6-safe-ram-workspace-qualification)
identifies `/tmp_network` and `/tmp_bt` on nflasha7/ext2, then physically proves
an exclusive 2-MiB private tmpfs with nodev/nosuid/noexec. Native binding checks,
unmount and owned-directory removal pass. Data tests stop before creation:
free memory remains below the unchanged 8-MiB floor even after a bounded wait.
Owned helper cleanup, USBSTOR restoration and final post-battery native
responsiveness pass. Next: qualify memory headroom/transfer footprint, not
lower the guard or claim 512-KiB transfers. No new partition bytes acquired.

**E0643 supervised worker follow-up:** the
[bounded temporary-worker implementation](evidence/0643-cxd90045-miscreg-efuse-and-a6400a-jiritsu-chunk-planner.md#5-supervised-ilce-6400a-temporary-worker-follow-up)
uses USB file pulls of one reusable 512-KiB RAM slot. Three startup attempts
obtain no raw partition bytes. Actual nonce-tagged output identifies
overlapping rootfs/ext2 mounts; their active backing is not qualified. The
last ready exchange times out. Hash-matched helper/log files were removed in
a cleanup-only session, followed by verified USBSTOR restoration and native
responsiveness after owner battery removal. Next: resolve mount backing or
review a bounded private RAM mount, not weaken guards or repeat the loader.

**E0675 expanded-scope review:** [Bootstrap review and full-dump boundary](evidence/0675-a6400a-expanded-bootstrap-review-and-full-dump-boundary.md)
confirms current native identity/postflight and re-verifies existing captures,
but obtains no additional partition bytes. The owner now permits broader
qualification; host permissions and E0674's former scope are not the blocker.
Ghidra confirms internal-flash effects before the examined Jiritsu library load
and actual Fsys writes in MPR's read-named path. No speculative loader, driver
change or mode entry is attempted. A general reader or verified temporary
bootstrap, live inventory and complete firmware capture remain unqualified.

**E0674 read-only normal-mode capture:** [MSC LUN capture and flash boundary](evidence/0674-a6400a-readonly-msc-lun-capture-and-flash-boundary.md)
saves 2,097,152 genuine LUN 1 bytes through unchanged USBSTOR, SHA-256
`824fb2144bca8fb3dfabffeb9e132408604bae37296b209df5e590be07db2027`,
with independent host agreement. The matching-size `nflasha23` backing is
unattested; retain the neutral `msc-lun1.bin` name. Native postflight responds,
but the one debugger-channel IN returns 05/20/00 and no data. nflasha5 is
skipped. Other raw partitions/full firmware remain blocked under the owner's
existing-read-only/no-upload/no-mode-change scope. No old Senser cleanup or
live `/proc` state is inferred.

**E0673 physical capture:** [First actual nflasha5 dump](evidence/0673-a6400a-first-actual-nflasha5-capture.md)
records 62,914,560 real camera bytes, SHA-256
`d131b73f9c4610bdc3f549a65e94d70c11cc92d3071b878d65ef46a8fe13b3b6`,
with streaming and independent host readback agreement. One initial handoff
stops on unexpected 0994 before sending a data request; immediate entry/read
after owner restart succeeds. STOP remains unacknowledged and recovery is
not inferred from normal WinUSB enumeration or the screen message. Remaining
partitions still need a genuine general reader or reviewed temporary helper.

**E0672 guarded acquisition update:** [Live-client qualification and supervised gate](evidence/0672-a6400a-guarded-fixed-acquisition-and-supervised-gate.md)
adds a separately opt-in 0336 adapter/client without weakening the old FF01
guards. It retains actual write counts, exact-capacity disk/hash verification,
partial bytes, one-shot ownership and bounded cooperative draining. An
incomplete transfer defers unqualified STOP and requires owner recovery.
Next is a supervised fresh normal-mode identity check and fixed-nflasha5
attempt, not a claim that every partition or actual cleanup is qualified.

**E0671 offline update:** [Fixed-reader framing and completion controls](evidence/0671-a6400a-fixed-reader-framing-and-completion-controls.md)
adds a bounded fixed-command parser and exact 60 MiB constructed replay of
original framing, with short-I/O, cancellation/drain and deadline controls.
Original mapped-response extraction arms mode-10 completion before streaming;
the destructor reaches the actual release callback under declared OSAL/libc
fixtures. Failed completion delivery leaves the mapping/descriptor active.
No live adapter, forced pthread unwind or acknowledged USB STOP is qualified.
Keep the camera disconnected; no raw capture or general partition reader exists.

**E0670 offline update:** [Ghidra reader consumers](evidence/0670-a6400a-ghidra-reader-consumers-and-fixed-partition-candidate.md)
identifies local RAM_READ as a 256-byte scratch read, distinguishes Jiritsu's
stat-size contract, and finds a level-3 fallback to a fixed `/dev/nflasha5`
read-only callback. Capacity and explicit cleanup pass constructed original-code
controls, but mapping failure retains stale fields and host/cancel teardown is
unqualified. Keep the camera disconnected. The own-image loader reaches guarded
preload-file access after 3,109 instructions; no preload is supplied.

**E0669 offline update:** [Senser dispatch and native read gates](evidence/0669-a6400a-offline-senser-dispatch-and-native-read-gates.md)
reproduces the generic missing-handler `0x80` decision and server-generated
version 3. FF01/FF03 are absent from all stock levels; TERM_MODE is excluded,
but selected RAM_READ requests pass admission before unqualified routing.
Native feature 7 can perform configuration deletion/backup writes before a
getter. No camera access or installer is used. The own 1.01 loader stops at
`brk(0)` after 1,183 original instructions with zero syscall replies.
Profile selection alone does not retarget the older L2/L3 CLI image sources.

**E0668 update:** [Live Senser entry and recovery](evidence/0668-a6400a-live-senser-entry-and-recovery.md)
now verifies both WinUSB bindings and repeated live authentication at the
original port. The bounded file request returns `0xFF01` / sequence 1 /
version 3 / status `0x80`, with zero payload. No inventory or dump is accepted.
Host observations confirm normal `054C:0F0F` after unacknowledged STOP controls;
the earlier owner restart/USBSTOR recovery remains historical.
Original package controls corroborate absent file/memory APIs and terminal
refusal. No stock CXD90045/ILCE-6400A updater-shell image is available.
The remaining gate is a body-qualified execution or alternative reader route.

[E0667](evidence/0667-a6400a-debugger-abi-and-live-channel-boundary.md) passes
bounded original debugger ioctl, registration-field and list-deletion fixtures.
The approved normal Mass Storage observer verifies ILCE-6400A but feature `0x23`
returns `05/20/00` with no data. The camera remains a reference target with no
qualified root debugger or physical dump access. Next: review a body-specific
nonpersistent entry and payload/live-module/cleanup contracts, not the original
installer. The current-host full suite is green on HEAD `a478ed92` (PR #935):
4399 tests, OK, skipped=500 (log `artifacts/a6700-boot/analysis/full-suite-pr935-head.log`);
no missing input or guard was weakened. REA 6.9.0 is connected for portable inspection; Ghidra is unconfigured.
