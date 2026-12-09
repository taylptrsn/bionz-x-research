# ILCE-6700 AP/CP co-sim: next-session handoff (2026-12-09, consolidated through E9620)

**Read first:** [FINDINGS.md](FINDINGS.md) (the always-current hub: platform facts, opt-in table, milestone stop points,
corrections, tooling rules, ranked open questions, E-ID index) and [INVENTORY.md](INVENTORY.md) (hardware/module table with
emulator status). This file is only the handoff: where each track stops, what is pending, and the exact next steps.
Evidence labels: [O] observed, [I] inference, [A] assumption, [U] unknown. [README.md](README.md) indexes the older CP reports.

**Repository split (2026-12-09):** the machine sources, QEMU patches, plugins and panel now live in the sibling clone
`../emulators` (`AlphaPrism-dev/emulators`, same `emulators/qemu-a6700/` paths); this repository keeps runners, tests, records
and maps. Edit emulator code only there, and split spanning work into two linked pull requests:
[A6700_SESSION_SETUP.md section 0](../A6700_SESSION_SETUP.md#0-repository-layout-split-of-2026-12-09).

Strategy: two-process AP+CP co-sim with the critical path M0..M9 (FINDINGS section (c)). Progress metric: the M0 gate list and
the scanout draw count, not the ring head.

## Live camera data (E9566, 2026-12-06): start here for live-state work

Summary: [FINDINGS.md](FINDINGS.md) section "Live camera state"; map: `python -m tools.research.knowledge_map query E9566`
(entity `source.a6700-live-state`, claims C9123-C9128, frontier F04, hazard H27). The captures are the owner's own
and git-ignored (`artifacts/dumps/a6700-live-2026-12-06-state-3/state/`; state-2 is the earlier run without
app-process maps); another researcher captures their own body with `a6700_jiritsu_dump --state`
([A6700_DUMPING_GUIDE.md](../A6700_DUMPING_GUIDE.md) section 6). Compare with an emulator console capture:
`python -m tools.research.a6700_state_compare` (first result: E9566 section 8, leads L1-L5 in FINDINGS).
The next emulator run made for any question also types `cat /proc/interrupts /proc/modules /proc/mounts` and
`cat /proc/<im.elf pid>/task/*/stat` on its console so the comparison is like for like (no run for this alone).

## Owner rules for the next session

- Swarm agents: the orchestrator assigns slots (no QEMU concurrency limit on the Windows/WSL PC; keep to the assigned slots). Subagents are Sonnet 5.5 at medium effort (Haiku small, Opus hard).
- **Model assignment for the CP census (owner rule 2026-12-03, E9525/E9526):** Haiku handles register- and function-level census work and its verifiers; page-level contract synthesis (promoting a page to CONTRACT) needs a stronger model: in E9525 the Haiku page workers lost all 13 CONTRACT claims at verification (pages 4/16) and E9526 left page-level synthesis undone. Escalate a page only after two failed verifications (list in E9525 section 4).
- Never run the full test suite; focused test modules only.
- **No real camera access without a new owner go-ahead recorded here with date and wording.** Each go-ahead covers one
  run; power-cycle the camera before every run and never start a second run in the same boot (hazard H27).
  - Used, 2026-12-06 (given in German, English rendering): "One run of `a6700_jiritsu_dump --state` on the ILCE-6700
    authorised, without `--state-input-modes`. No further camera access." Run state-2 (E9566 section 6).
  - Used, 2026-12-06 (given in German, English rendering): "While the dump runs the gallery is shown with a photo; you
    may start the second run, then I will look again." Run state-3 (E9566 section 7).
  - Open after state-3: its helper-file cleanup is confirmed only by the pre-check of a further run (E9566 section 9).
    The tool's own cleanup check has never succeeded on this body; `cleanup.verified: false` and exit 1 are expected.
  - `--state-input-modes` (writes the `input.ko` print mode) needs its own go-ahead, and only after the timeout of the
    `liro_adc`/sub-micro synchronous requests is decoded or a hung query can no longer block the worker's stop file
    (E9566 section 4.1). A Backup read from process memory is a separate step with its own go-ahead; `im.elf` maps
    its large ranges from `/dev/mem`, so that path is not exempt from E0647 (C9126).
- Make as few emulator runs as possible (owner, 2026-12-02): they cost the most wall time. Answer
  from existing data first (earlier rundirs: `uart0.log`, runctl and gate logs, CP/AP logs;
  `artifacts/a6700-boot/analysis/notes/<E-ID>/`; evidence records; Ghidra; `cpmap_query`). When a
  run is unavoidable, put all gates and plugins into one run, load a snapshot or ladder rung instead
  of a cold boot, and reuse an existing observer-free control when it already covers the claim.
  Every record lists the runs it made and why each was needed.
- Forward from the last working snapshot (owner, 2026-12-02; used by E9551-E9553): no separate verify or control runs;
  every run is also the run for the next question. Load the latest frontier rung, run forward with
  all gates needed, and take rolling snapshots during the run (at milestone gate hits or every N G
  instructions); the last one before the new stall becomes the next rung. Plugin gates
  (`pc_gate_trace`, `loop_watch` report) are observer-free under E9211 (only gdbstub and
  single-stepping are not; E9516 measured gated and ungated runs byte-identical), so a gated run is
  the control. A rung is checked by the next run that loads it (its log up to the blocker must match
  the run that made it), never by an extra run. Pin each rung's identity (binary, overlays, opt-ins,
  icount); a change that acts before it invalidates it, and the next needed run rebuilds it.
  Definition and reuse: docs/A6700_SESSION_SETUP.md, `artifacts/a6700-boot/ladders/`.
- RAM is not a blocker: never limit or skip QEMU runs over memory.
- Minimum QEMU runs: static first, one run per question, no routine flag-off controls or second seeds; a rerun needs a
  one-line reason in its record.
- Builds: incremental in an existing private tree, then an immutable copy in `~/qemu-a6700-build/bins/<id>-<sha8>/` with its
  plugins in `artifacts/a6700-boot/plugins/<id>-<sha8>/` (FINDINGS (e)).
- AP-only runs start from a snapshot ladder (auto start; `--cold REASON` otherwise). Co-sim runs auto-start from a pair rung
  (E9413) after one cold `--pair-save` run per QEMU build (about 2.3 min; saves about 102 s per later run). Use
  `--stop-at-epoch` for bounded co-sim runs; `--cold REASON` needs a reason.
- GIC debug prints are off by default; set `A6700_GICDBG=1` in the run environment to get them (E9427).
- Long runs start detached with a wall cap above the need (lockstep co-sim with traffic: about 60 s wall per guest second).
  Stop with SIGTERM (never SIGKILL on a runner), verify with `ps`.
- Each parallel agent gets a reserved E-ID/claim range; only the consolidation agent writes status, FINDINGS and this file.
  Every agent that changes a device contract updates its INVENTORY row in the same change.

## Where each track stops (details and sources in FINDINGS (c))

| Track | Stop point | Run of record |
| --- | --- | --- |
| M0 AP-only (zero-sync stand-ins, **PROBE**) | **E9444 (`zs11-r1`, binary `bins/g24-05768c7b`, ladder `ap-g24`, opts `g24-opts.txt`): first firmware-rendered OSD content frame, draw #46 = shooting-screen OSD, 86 draws, 81 non-zero snapshots, 25 LDEC jobs.** PNG (git-ignored): `artifacts/a6700-boot/zs11-r1/scanout/surf0-c0045-draw0000000000000046-640x480-rgba4444.png`. Stand-in CP replies, blend byte order [A]: not a fidelity claim. Refused: texture format `0x21`, CME blend fills `0xB01` 1/3; async completion not modelled | E9444 `zs11-r1` |
| M0 AP-only input and UI (**PROBE**, stand-in CP replies) | **E9445 (`zs12-r1`):** OSD complete: 110 draws, 0 refused, decoded blend/glyphs, double-buffered OSD A/B (0x40F/0x40E), presented frame = NTSC dialog. **E9448-E9450:** AP hardware keys via opt-in `ap-keys` (ADC/GPIO levels, `input.ko`'s own scan); NTSC dialog dismissed, drive-mode menu navigated; opt-ins `cp-osd-bound`, GPE zoom sprite. **E9451/E9452 (`menu3-r1`, binary `g32-77d623be`, ladder `ap-g32`):** front-key service `0x90280132` (AP->CP sync query) with the `cp-front-key` stand-in, hash-pinned key-table overlay (`tools/research/a6700_backup_keys_overlay.py`), GPE texture wrap: main MENU opens, 7 pages navigated, MENU back, PLAY no-card screen; 1,766 draws, 0 refused | E9445, E9448-E9452 |
| CP key/dial scan (static, E9447) | The CP does not scan UI keys; it pulls only mode dial and drive mode (own PBL ADC) and the EV dial pair via AP queue `0x00410025`; UI keys are AP-side. Producer behind `0x90280132` still [U] | E9447 |
| **M0 co-sim past `init_hdmi` (E9516-E9553, [A] overlay + opt-in `cp-mtg-recv-tick`)** | **E9551 (`e9551-r2`, binary `bins/mtg-e9551-1853a081`):** ADF mode 2, the parked `0x032F`/`0x0304` frame drains, the CP replies, the AP leaves `init_hdmi` and reaches the first screen request, boot presenter, redraw, `drawFramebuffer` and an OSD present (640x480). **E9552:** the Icdt q=5 refusal is a side effect. **E9553 (OPEN): the AP UI main thread stalls in `scr0039_boot_controller::process_power_on` for type-3 event `0x01000081` (`process_event` hit 3 at plugin icount 569,238,642); `model_future::wait` 0 hits; the last blocking primitive is ungated.** Frontier rung `e9553-e29500` (saved by `bins/mtg-e9552-25e5b486`, about 70 M instructions before the stall [I], not yet loaded) | E9516-E9519, E9550-E9553 |
| **M0 co-sim past the capidtbl (E9507, E9513, [A] overlay)** | **E9513:** with map-B value `0x8_09000000` as map-A item `0x00FA006C`, capsrv `0xE5` passes `0x5816d2`, the op-1 reply reaches the AP, `mpr::Init` completes (capidtbl/memory/dbg), no CP exception in 60 s; **G2 not reached: AP in cold-boot step `0x323A450` (resolved by E9516: it is `init_hdmi`; see the next row)**. E9507 (stop with the old [A] value): NULL store at `0x5816d2`; `tsk_final` is the shutdown finalizer | E9465, E9507, E9513 |
| M0 co-sim (real CP, earlier) | G1 only, G2 never, 0 draws. All 55 AP request bodies reach the CP (E9424); **E9446 (M6f-M6i): the real CP answers request A (`+4 = 3`), request B and cmd 4 (`{4, 0}` x2)** after the [A] map-A overlay carries the touch-panel ids, blob `0x01250005` and the LENS_DATA area (`make-mapb --grow-block0`); the LIF server fault was fixed by those Backup items; no CP exception for 40 s; the AP still stops at G1 (G2 0 hits). Earlier: E9437-E9439 (OptionInstall/LIF never started; group-`0x29A` ids; adam-stub REFUSE at epoch 7238 in the Adam-only overlay) | E9437-E9439, E9446 `m6i-r1` |
| M5 link transport | Closed: pull + defer + bell-out + latch, head 35, 46 pulls, 0 Oops to 40 s | E9412 `m5e-r2` |
| M4/M8 CP ready (standalone) | **G2..G7 pass, stop at the G8 LoadFile wait** (`/system/adam_app.bin`, `0x62BE40`) with `--cp-dma330 --adam-stub` and the rebuilt Backup (map A, [A]); also under `-icount` with `--rr-slice-ns 1000000` | E9428 `adam-r8`, E9432 `icx-r1` |
| M1 time base | Lockstep skew 0, 13/15 identical; harness default still `host` | E9393 |

## Built but not yet run (pending receipts)

- **E9470 `cp-jpeg`** (binary `bins/jpeg-5d559c92`): built and qtest-verified, never run by firmware. **E9502/E9503 `cp-gpe=fifo|sync`** and the **E9465 pull split** are run (see FINDINGS (b)).
- **E9551 `cp-mtg-recv-tick`** (binary `bins/mtg-e9551-1853a081`): run (`e9551-r2`, derived mode); its PROBE property `cp-mtg-recv-period-ns` was never used. Rungs it wrote that carry the model state (`e9551-e36500`, `e9551-e37000`) have been **deleted** (E9553 section 5); the `e9553-*` rungs replace them. **E9552:** log-only refusal line (`bins/mtg-e9552-25e5b486`). **E9517:** AArch32 view patch and rolling pair rungs, run.
- **E9417 trio** `cp-link-defer-all`, `pciedma-irq-mask`, `pciedma-strict` (binary `bins/pdfix-e565efb7`, plugins
  `plugins/pdfix-e565efb7/`). Its savevm layout differs from older binaries (older AP snapshots do not load).
- **E9421 `ldec`** device (`a6700-ldec`, binary `ldec-61e908e6`), unrun; R5 plan steps 8-10 open.
- **E9427** `A6700_GICDBG` opt-in (binary `bins/gicq-603a7935`, unrun; the first run records the off-state line count).
- **E9424 pull flags** `cp-link-peer-pull` (CP) and `cp-link-serve-pull` (AP): run in `m6a-r1` (55/55). **E9426 probes**
  `cp-hdmi-probe-zero`, `cp-adf-probe-0329-zero`, `cp-adf-probe-0327-zero`: run once (PROBE stand-ins).
  **E9428/E9432** `cp-dma330`, `adam-stub` (+ `-status`, `-rdy-ns`), `cp-rr-slice-ns`: run standalone (`adam-r8`, `icx-r1`).
- **In flight (the shared C files and the harness are still being edited):** G14 memory card + playback and M6a co-sim to G2 with real CP replies (further Backup items, adam-stub post-LoadFile contract). Landed since E9444 (each run once): `ap-keys`, `cp-osd-bound`, `cp-front-key`, GPE zoom sprite and texture wrap (E9448-E9452); key overlay file `a6700_backup_keys_overlay.py`. A co-sim pair rung must be rebuilt with the final binary (one cold save run).
- **Landed since E9432 (opt-ins, all run once):** `cp-seq-probe-zero-sync` (E9429-E9440), `pl330-dmaend-flush` (E9441-E9443), `gpe-draw-spc` (E9444), `ldec` (E9443).
- **QEMU 11.1.4 (E9430, E9431):** verified: AP ladder (after one rebuild; a ladder build can be non-canonical, so confirm each with one cold run), plugin `--until`, CP config E; co-sim pair identical at epoch 6000 with a bounded CP icount +4 at epochs 5052/5053. **11.1.4 is the default `QBIN` since 2026-12-02 (E9460):** `bins/current` -> `bins/det-b69f3fc7` since the E9463 cut-over (was `bins/q11-a-990609c7`); trees `q11.1.4` (G14) and `q11.1.4b` (M6a), incremental only; 10.0.0 trees frozen. The `ap-boot` ladder is rebuilt on it; every co-sim pair rung must be rebuilt (one cold `--pair-save` per binary). Cold runs to G7 vary under host load on this binary, so prefer loaded runs and repeat before a stop claim. **E9463:** fixed by `patch_icount_det.py` (rr-thread warp; `bins/det-b69f3fc7` is now the default: cold == cold == loaded at G7 = 26,920,034,784 ns / 13,149,742,544, re-confirmed by one loaded run on the rebuilt `ap-boot` ladder); the next incremental builds of `q11.1.4`/`q11.1.4b` carry it; snapshot and pair identities now include the `-rtc` base, so rebuild ladders and pair rungs on a patched binary. The `ap-boot` ladder is rebuilt on it; all three rungs are fresh on it (`first-screen-G7b` 27,184,244,574 ns / 13,281,847,439, built once disk space returned).
- **E9413 landed** (co-sim pair snapshots, M7 done): rung `cosnap1` (epoch 5052) exists but belongs to binary `cosnap-b034b1a4`.

## Exact next steps (ranked, set 2026-12-03 after E9553)

**Late update 2026-12-09 (E9621-E9626, research notes only; E-records not yet written), read first.** The notes are git-ignored, under `artifacts/a6700-boot/analysis/notes/e9621..e9626/`. The next session should turn them into E-records.

- **E9622:** K = rec+0x24 is AP byte msg+0x0C. The AP always writes 0, so every panel mode parks. Panel mode 2 (F30) is therefore irrelevant to the hang. AWAIT<1> has no timeout.
- **E9623:** the release walker is reached only through a SystemCmdSysv execute that the sys-event fan-out delivers. The E9620 and E9622 walker-site claims are corrected.
- **E9624:** the fan-out sends to every key in one row of table `0x16E7294`, selected by event id through ROM `0xD02B98`. In the co-sim only event 5 (MTG RECV, INTID `0xFB`) fires, which feeds row 5.
- **E9625:** event 3 maps to row 3, which is empty. The E9624 claim "event 3 → row 0" is refuted, and the INT_NO_ZPD names of E9519/E9550 are void. DevPanel `0x90590819`/`0x9059081A` sit in **row 0**, fed by **sys-event 0** [O]. A DPLMONCD (INTID `0xF6`) model was designed but is not needed for this path.
- **Frontier (E9626, in progress, stopped at session end):** what raises sys-event 0.
  - Event 0 has no INTID handler. Its stub is reached through RAM objects built by `0x6A7FE0` (object `0x16E7074`, table `0x16E6FC4`).
  - Run `e9626-g1` reached epoch 60000. `e9626-g2` was stopped incomplete.
  - Resume from the notes in `notes/e9626/` if present. Otherwise restart the brief: decode `0x6A7FE0`, find the stub's invokers, and gate them from rung `e9590`.
- **Owner state at the live capture [A]:** monitor folded with the display facing out, no HDMI connected.

**Update 2026-12-09 (E9598-E9620).** The current boundary is the CP release of the `0x0119` reply. Map claims C9179-C9204 (C9176 and C9178 retracted); frontiers F29 and F30; hazards H28 and H29.

- **Frontier.** The AP waits in AWAIT<1> on the reply to command `0x0119` (E9617, E9582). The CP parks that reply in DevPanel pool entry `0x1239720` of subsystem `0x1239438` (E9620 section 2). Release needs the subsystem sweep `0x6D1504`, which runs only after the head walker has flagged the entry, which runs only when a second VDF message arrives on queue `0x90590819`. That message would be the VfxmixCb (VFXMIX object `+0x2C`) or the UpdYuv (`obj+0x88`) completion. Neither runs in any run, and their invoker is not located. **Research in progress as E9621 (not in this handoff).**
- **What the 12-08 handoff got wrong.** The kind-3 wait for the `0xF02E` record (E9596, E9597) is not supported: the release is the sweep and walker chain (E9620 section 4, item 3). The `0x0329` request is class 2004, not UpdateYuv (E9616). The VPH sync INTIDs `0xC5`/`0xC6` are event-router callbacks, not GIC lines (E9598). The forwarded `0xF02E` kind is 1; the DevPanel handler writes kind 2 (E9615).
- **What runs now (all opt-in or default as noted).** `cp-vph-sync` (E9598, commit `9ac696237`): the sync ISR runs from the first pulse. `cp-mtg-status` (default on, E9607, commit `324d6504b`): the VPH registration and its timer callbacks run from rung `e9594`, with 116 local-queue sends. Default-on hardware models (E9605, `f7efe1cba`). Deterministic resume for the listed windows (E9613, `93f497dbe`). GPIO key 17.18 defaults released (E9619, `e7dc2f07a`). The chain still stops before the callbacks (E9620).
- **Next steps (ranked; each run needs its own go-ahead).**
  1. Static, no run: decode the invoker of VfxmixCb (`obj+0x2C`) and of the UpdYuv callback (`obj+0x88`), and the predicates of `FUN_006BBBDE` (`vt+0x56C`, `thunk_FUN_00BA8A9C`). This is E9621.
  2. One log-only gate run with those invokers gated, from rung `e9590` (the E9611 to E9620 rung) with the `mtgst-e9607eq` binary (E9620 section 4, item 4: the ch1 binary lacks the VPH model). Observer-free control before any stop claim (E9211).
  3. The writer of panel-reverse mode 2 (`this+0x2EC`, E9618, frontier F30): bracket the first epoch where it reads 2 with a cold co-sim, rolling rungs and log-only gates on the candidate stores, then one data watchpoint from the rung before it. The physical monitor input is not identified (E9603); the owner's closed-monitor report is an assumption.
  4. The ring consumer of `0x008F013A` (E9610 section 7) is a lower-priority check; it is not on the `0x0119` release path as decoded.
  5. Do not add a host reply for the AWAIT<1> request (AGENTS section 4).
- **Rungs.** `e9590` (epoch 32900, pinned; the start of E9611 to E9620, with the E9612 rebind). `e9594` (epoch 34000, pinned; the VPH chain runs from it with `mtgst-e9607eq`, E9607). `e9605` (epoch 34000; HEAD binary `defon-e9605`; its ISR is absent because channel 2 is masked, E9609). `e9609-e34200` (pinned; E9609 section 3). `e9575-e32500` (pinned; E9618 and E9619). Rungs are caches; check the store GC rules (H28) and pin `A6700_EMMC` explicitly (H29) before each run.
- **Repository.** E9598-E9620 records, the map claims and this handoff are added in one commit. E9596 and E9597 carry superseded-by lines.

**Update 2026-12-08 (E9572-E9597), superseded in its frontier and next-step bullets by the 2026-12-09 update above.** The frontier moved from the E9553 stall to the `run_i` receive, then to AWAIT<1>, and from there to the cmd `0x0101` request that the AWAIT<1> child waits for. The CP-side chain of that request is decoded through E9597.

- **Result.** A forward run from `e9553-e29500` (E9572) shows that the E9567 queue-0 chain is not a permanent block: worker run #11 returns at icount 1,079 M and `sequence_boot::run` starts at 1,718 M. The E9567 "no CP reply" reading was a window artifact (claims C9139-C9140; C9131 is retracted). E9575 shows `run_i` passing R0 to R5 at about 106 M per CP round trip, then blocking in the DataflowInfra `connect_infra_pin` receive; the real CP writes that reply to ring channel 1 and the AP never pulls it (E9575, E9576). Two AP opt-ins address the transport side, `cp-link-bell-pulse` (E9577, first build) and `cp-link-bell-ch1-pin` (E9580), committed as `86c3b8886`. E9581 (both opt-ins, rung `e9575-e32500`): 0 holds, channel-1 reply delivered, `run_i` steps 2 to 8 M, and the stop moves to AWAIT<1> (E9581).
- **Result, E9587-E9597.** The consumer of queue `0x9059000E` is the VDF subsystem loop at `0x1FF234`; it never sends (E9587). The cmd `0x0101` executor forwards the request to queue `0x90590819` (no synchronous completion, unlike `0x0118`), and a second VDF loop instance (subsystem `0x1239438`) parks the reply in its pool (E9588). The drain of that pool never runs, because no second message reaches `0x90590819` (E9589). The flag-on run from the pinned rung `e9590` does not complete `0x0101` (DFCOMP stays at 41 to epoch 40000, E9590). The flag-off control does not reach AWAIT<1> in the same window (E9591; gated, not a gate-free run). The AP mode table is corrected, and no mode changes the CP routing (E9592). E9581, E9585 and E9588 do not diverge; the E9586 claim of no reply to request #168 is retracted (E9593). With the opt-ins on, the Icdt q=5 transfers reach CP DRAM without refusal (E9594), but they are not the direct blocker (E9595). The senders of `0x90590819` are the VDF UpdYuv and VfxmixCb callbacks, reached through VPH sync interrupts `0xC5` and `0xC6`, which the QEMU model never raises (E9596). A gated run from `e9590` shows that neither the two ISRs nor the callbacks run to epoch 34500 (E9597). Map claims C9159-C9178.
- **New open boundary.** The CP parks the `0x0101` completion in a deferred `0xF02E` record that waits for a kind-3 event from the VPH sync path (E9596 section 4). In E9597 the record's matcher has no hit and its kind dispatch has one. The VPH sync interrupts (INTIDs `0xC5` and `0xC6`, ISRs `0xBC7370` and `0xBC72AA`) and the UpdYuv and VfxmixCb callbacks do not run in the window, because the QEMU model raises no VPH sync interrupt and maps only the first VPH page as plain storage (E9596 section 5; E9597 section 2). This hardware-model gap is the current boundary. Two smaller questions stay open: the AP-side origin of mode 2 (the writer of `this+0x2ec` is not found, E9592 section 1), and the caller of the two local-queue sends of E9597 that do not pass through `0x6B0A96` (E9597 section 4). No host reply may be added for the AWAIT<1> request (AGENTS section 4).
- **Next steps (ranked, owner go-ahead per run).** (1) **E9598, in progress:** model the VPH sync path as an opt-in (INTIDs `0xC5` and `0xC6` raised from the VPH sync status, the first VPH page carrying its status bits, no reply written by hand). Then one gated run from `e9590` with `artifacts/a6700-boot/gates/e9596_cp_gates.txt`, to see whether the ISRs, the UpdYuv and VfxmixCb callbacks and the `0xF02E` matcher are reached. The working tree already holds uncommitted `cp-vph-sync` hunks in `emulators/qemu-a6700/hw/arm/sony-a6700-cp.c`, referenced as E9598 and E9599; they are not reviewed in these notes. (2) Identify the callers of `FUN_006B0AEE` other than `FUN_006B0A96` (E9597 section 4). (3) The writer of `this+0x2ec` (E9592 section 5, item 1). (4) A gate-free run of the flag-off window (E9591) before the claim that the AWAIT<1> stop needs the opt-ins is recorded as observed (E9211; E9585 section 4). Any stop claim needs one observer-free run first.
- **Frontier rungs.** `e9590` (epoch 32900, pinned; flag-on binary `bins/ch1-e9580-3387daa2`, SHA-256 `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9`) is saved before the 0x0119 build (about epoch 32,940 by the E9593 mapping). It is the start for the VPH work: E9597 launches from it with `artifacts/a6700-boot/analysis/notes/e9597/launch.sh`. `e9594` (epoch 34000, pinned; binary `bins/icdt-e9594-f81609a0`, SHA-256 `f81609a05e3c4c11040ca65a3f0d312a89c9044acc187ddd46f7d501b9a1ad1e`, with `cp-link-icdt-dma` and `cp-link-dram-write`) is the start for runs that need the Icdt data in CP DRAM; load it with `artifacts/a6700-boot/analysis/notes/e9594/launch.sh`. `e9575-e32500` stays pinned as the base of both. For that base, the rebind is `A6700_REBIND_QEMU=25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`, `A6700_REBIND_CP_ARGS=""` and `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on`. `~/a6700-store/cosim/PINNED` lists the three rungs.
- **Frontier rung of E9585 (superseded by E9590).** The earliest kept rung of E9585, `e9585-e33600`, lies after the AWAIT<1> entry (about epoch 32,937, E9585 section 3.4; claims C9153-C9154). The rung before the request that E9585 could not keep is now `e9590` at epoch 32900. The retention rules of the E9583 storage section still apply before each run.
- **Storage rules (E9583).** `A6700_PAIR_ROOT` (WSL `~/.profile`) points to `~/a6700-store/cosim`. Rungs are caches, and each run's launcher records how to rebuild them. `~/a6700-runs` and `~/a6700-store` are symlinks into an XFS reflink loop volume (`~/a6700-xfs`, sparse image with discard). Because of that, rung load and finalize run on the harness's reflink-or-copy path (the clone method is not logged; E9585 section 4): a 2.4 s resume and a 0.05 s finalize (E9585: 2.359 s and 0.054 s), against 72.5 s and 241.2 s for E9581, whose rungs were on the Windows-mounted checkout, not on ext4 (claim C9152). The run-disk defect is fixed (`9d3dab5e2`). Before each run: `python -m tools.research.a6700_store_gc --runs ~/a6700-runs --pair-root ~/a6700-store/cosim --apply --ensure-free 100 --free-path /mnt/c`. It keeps run disks of the newest 3 runs and the newest 2 rungs per family, plus `PINNED`.
- **Commits and caveats.** The opt-ins are committed (`86c3b8886`), as are the co-sim tooling (`7aa93240e`) and the GC and gate-thread tools (`0d9264959`). The frozen binaries still carry uncommitted E9553-E9566 hunks from the co-sim tree, so they are not reproducible from HEAD alone (E9580 section 6). The "uncommitted" statements of E9577 and E9580 are superseded by these commits.
- **Working tree (not reviewed here).** `emulators/qemu-a6700/hw/arm/sony-a6700-cp.c` has 398 uncommitted inserted lines, with `cp-vph-sync` hunks that cite E9598 and E9599. They are not part of the records E9587-E9597. The E9594 opt-ins are committed as `6e17e8836`. The records E9587-E9597, the E9586 correction and the map claims C9159-C9178 are uncommitted in this checkout.
- **Superseded.** The E9567 next step (gate the CP receiver for `0x92840747` to find why request #104 gets no reply) is superseded: the reply exists in the window (E9572 section 4), and the open question is now command `0x0119` (above).

State: with the E9513 [A] map-A value `0x8_09000000` for Backup item `0x00FA006C` and the opt-in `cp-mtg-recv-tick=on` (E9551), the AP leaves `init_hdmi`, reaches the first screen request and presents the OSD. Its UI main thread then stalls inside `scr0039_boot_controller::process_power_on` for type-3 event `0x01000081` (E9552, E9553); the Icdt q=5 refusal is a side effect and not on the critical path. Chain E9516 -> E9553 and the superseded intermediate hypotheses (router drop E9517, Backup item `0x5E028A` E9518, `INT_NO_ZPD_GENERAL` E9519): FINDINGS (c) and (d).

1. **Update 2026-12-06 (E9567), SUPERSEDED by the Update 2026-12-08 block above (its "no CP reply" conclusion is corrected by E9572):** the E9553 boundary was closed by six gated runs: the UI thread waits for the `sequence_boot` promise; `sequence_boot::run` never runs because it is queued behind a queue-0 sequence whose worker waits forever in `osal_rcv_msg_tmo(0x81cf61cf, -1)` inside `send_and_wait_cmp_i` (AP request #104 to `0x92840747`, no CP reply). Next run: gate the CP receiver for `0x92840747` and decode request #104 (E9567 section 6). The gate recipe below is superseded.
   **E9553 open boundary (the next run; one combined run, no separate verify):** load rung **`e9553-e29500`** (saved by `bins/mtg-e9552-25e5b486`; about 8.4 GB; about 70 M plugin instructions before the third `process_event` entry [I]; the loading run must show `D1` hit 3 at about 69 M plugin icount after the load, which is the check of that placement). Fallbacks: `e9553-e29250` (earlier), `e9518-e28500` (older; needs the E9551 rebind variables, see below). With the same binary and CP arguments as the saving run no rebind should be needed [I]; if the loader asks, use `A6700_REBIND_QEMU` / `A6700_REBIND_CP_ARGS` as in `artifacts/a6700-boot/analysis/notes/e9552/cosim_from_e9518.sh`. Launcher to copy: `artifacts/a6700-boot/analysis/notes/e9553/cosim.sh` (E9553 section 6: `GATES=1 .../cosim.sh <run> 120 --load-pair e9553-e29500 --stop-at-epoch 30500 --pair-save e9553b ...`). Gate in that run (E9553 section 4):
   - `process_power_on` entry (ELF `0x28d6aa8`, `regs=x0`, `tkey`), `FUN_01a0b00c`, and the returns of `FUN_0306f680` / `FUN_0306f630`, to learn the branch;
   - the model_api calls `FUN_02f3a648`, `FUN_02f3b3d8`, `FUN_02f3d9e8`, `FUN_02f3dcb0`, `FUN_02ec9378`, `FUN_01ace098`, `FUN_01ad7488` (last callee);
   - the libc wait entries (`pthread_cond_wait`, futex wrappers, `sem_wait`, `nanosleep`) by symbol-resolved signature in the libc/libstdc++ mappings, or the kernel futex entry with the PID (gate lines take at most 8 tokens; `max=` on `tkey regs deref deref2` lines is too many: E9553 r1);
   - bundle the CP research-map probe gates in the same run if they are wanted at all (`artifacts/a6700-boot/gates/cpmap_r5_probe_gates.txt`, not run; PCs only, `regs=` are placeholders);
   - take rolling rungs (`--pair-save TAG --pair-save-every 250 --pair-keep N`) so the last rung before the next stall is the next frontier.
   If the last callee is a model_api call that starts a sequence, decode the sequence and the future it waits on (E9420 method). Pass: the thread's last callee and the wait primitive with its address are known.
2. **Frame/pixels path (only when a run stops `UNMAPPED` on `0xF42A....`):** VPH/VFXMIX model (E9480/E9481, E9510, census E9522/E9523): opt-in, fail closed: first the IRQ/frame core (`+0x00A0/A4/A8` is the verified status core, E9522; the `+0x38` claim of E9510 is refuted), INTIDs `0xC5/0xC6` at the guest-programmed MTG period (the E9551 tick model is the precedent), then AIC plane ports; VFXMIX is a memory-to-memory producer upstream of VPH. Use the 128 strong pages of E9510 plus the census P0 items, not the raw lead scan.
3. **cp-jpeg into playback (E9464/E9470):** one co-sim playback decode with `cp-jpeg=on` (needs step 1 and a card); expected `tsk_jpeg` code 2 + AIF bit 4. Pixels reach the panel only through step 2.
4. **Adam G8+ in co-sim:** AP file service answers LoadFile `/system/adam_app.bin` (`0x80BD017A`), then G9..G17 (E9428; needs step 1).
5. **Icdt q=5 transfer (E9552, not on the critical path):** needs the CP `osdTrans 0x2002` consumer decoded (cpmap area `osdTrans`; contract questions in E9552 section 5) before any CP-DRAM write space or address translation is considered. Static work, Haiku census level.
6. **Replace the AP-only stand-ins with real CP replies** (`cp-seq-probe-zero-sync`, `cp-front-key`, `cp-front-media`, `cp-udate`, `ap-keys` stay PROBE until then). Per E9485 the five E9446 rows need no CP reply; the front-key producer is a sub-micro "vcom" frame; `0x92F00962` needs Adam event `0x13`. Retail value of item `0x00FA006C` stays [A] (E9513).
7. **CP census resume list** (`docs/A6700_CP_RESEARCH_MAP.md`, "Resume here"; E9526 section 4): second Haiku pass for ISP/VPH large pages and RES gaps, census denominator rebuild with the 31 gap registers (E9525), the 41-task needs-runtime batch, and the page-level escalation list (needs a stronger model, see the owner rule above).
8. M1: host-time input of the remaining lockstep divergences (E9393 section 7), then flip the harness default.

Rung state (E9553 section 5): kept `e9553-e29500` (pre-stall [I]) and `e9553-e29250`; `e9518-e28500` kept until a run has loaded `e9553-e29500`; deleted `e9551-e37000` (post-stall) and the other `e9553-*` rungs. Each kept rung is about 8.4 GB (AP overlay plus CP state): check free disk (about 6 GiB minimum for a ladder build) before saving more. `bins/current` still points to `wsl-def-63f23667` (not repointed); the E9551/E9552/E9553 results come from `bins/mtg-e9552-25e5b486` (lineage `aa32v-07a4879c` + `cp-mtg-recv-tick` + the log-only refusal line) with plugins `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/`.

Speed tooling (WSL, all identity-checked against the reference cold G7 = 26,920,034,784 ns / icount 13,149,742,544): keep the eMMC base image on ext4 (`A6700_EMMC`); `loop_watch` (`--loop-watch action=report` to find a spin and its polled addresses, `action=ff,stores=fixpoint,ram=<ranges>` to skip time-only loops, `action=stop` to end a run) and `spin_ff` for the eMMC wait loop (E9491, E9501, E9505); `cp-gpe=sync` removes the CP spin in co-sim (E9502/E9503). Check every new stop with `loop_watch report` before assuming an idle loop is real.

Host notes: **Windows + WSL (current):** Ghidra 12.2 + MCP on Windows; QEMU 11.1.4, plugins and all runners in WSL Debian with runs on ext4; default `bins/current` -> `wsl-def-63f23667` (cold G7 identity in 84.5 s, loaded 11.9 s; ladder `artifacts/a6700-boot/ladders/ap-boot-wsl.toml`, all rungs canonical). `install_machine.sh` applies `patch_rr_rcu_det.py`, `patch_sd_inserted_fast.py`, `patch_plugin_icount_ff.py` by default. **Mac host: rebuild the 11.1 trees and the ladders before switching** (a binary without `patch_rr_rcu_det` can land on the second cold trajectory, E9493/E9498; snapshot and pair identities are per binary).

Co-sim run rules: detached, `--max-wall` at least 3000 s (about 30-42 s wall per guest second on the WSL host, E9492), `--stop-at-epoch` for bounded runs; the binary must carry `cp-link-defer-all`, `pciedma-irq-mask`, `pciedma-strict`, the pull flags and the pull split (check with `strings`); the CP machine adds `cp-gpe=sync` and, for the E9551 frontier, `cp-mtg-recv-tick=on` (the rung `e9553-*` carries its timers, so it loads only with the option on). Co-sim runs from E9516 on use the E9516 configuration (`cp-gpe=sync`, the `-6cB` Backup overlay `a8736fb2...1056`).

## Other open frontiers (unchanged, one line each)

- F12 per-row opt-ins are frozen; `a6700_cosim_rowcheck` identities need `ap-send-trace` (cp-peer only) (E9364, E9365).
- F28: the last UART line follows `uipc_oom` (message-pool exhaustion [I]); revisit after the co-sim drains messages.
- F27 paused (SD-slot plan not applied). F26 (DWC3 M2) needs the owner's explicit go-ahead.
- Map claim C25 / frontier F07 ("pciedma.ko missing") are stale for `pciedma` (built in, R5); marked in the map.

## Repository state at consolidation

| Item | Value |
| --- | --- |
| Branch | `feat/a6700-tooling-crossplatform` (pushed to the `origin` fork only, never `upstream`); records E9393-E9553 and the research files are committed locally in logical commits (consolidation of 2026-12-03 is the last commit; pushed/opened as pull requests by the orchestrator); shared C files and the harness still being edited by M6a/G14 may be left uncommitted (see the ship report) |
| Map | `docs/map/sources/qemu-a6700.toml` claims through C9204 (E9598-E9620; C9176 and C9178 retracted by C9179 and C9202); superseded claims marked in place (FINDINGS (d)); one claim text with link-like markup broke the link check and was reworded |
| Full suite | not run this session (owner rule); focused modules per record |
| Device-local | `.mcp.json.bak-2026-12-01` (untracked backup, leave untracked) |

## Session hygiene

- Run `venv/bin/python -m tools.research.a6700_preflight` first; read `docs/A6700_SESSION_SETUP.md` sections 2.7 and 3 before
  Ghidra or QEMU work, and `docs/A6700_ADDRESS_MAP.md` for conversions (appFw Ghidra = ELF VA + `0x100000`; CP Ghidra = file
  offset + `0x108000`).
- Ghidra (`ghidra_mcp status --all`): 8089 `a6700-headless` (incl. `/cp/cpapp-b.bin`, `/pcie-if.ko`), 8090 `a6700-appfw-full`,
  8091 `a6700-cp`, 8092 loaders on demand; MCP servers `ghidra`, `ghidra-appfw`, `ghidra-cp`; read-only queries only.
- Preserve failed receipts. No camera, USB, SD or host `/dev/mem` access in simulator work.
- Older handoffs (E9336-E9362) were removed from this file; they are in the records and in git history.
