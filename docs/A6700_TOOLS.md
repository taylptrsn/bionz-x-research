# ILCE-6700 (`sony-a6700`) tool index

Every first-party tool used for the ILCE-6700 simulator and its reverse-engineering work. Each row
gives the purpose (from the module docstring or `--help`) and the module invocation.

Conventions:

- Run every command from the repository root. On macOS and Linux the interpreter is
  `venv/bin/python`; on Windows it is `.\venv\Scripts\python.exe`. Examples below use the macOS/Linux
  form.
- `python -m tools.research.<tool>` is the only supported form for `tools/research/` modules.
- Module-level labels: **CLI** has an argparse `--help`; **library** has no command-line interface
  (import it or read its docstring); **observer** perturbs a running guest and must not be used for a
  stop or idle claim (see the observer-free rule in `emulators/qemu-a6700/AGENTS.md`).
- Inputs and outputs live in git-ignored directories. No tool here requires a specific artifact path
  to be present in the repository; pass paths on the command line or use `a6700_env` to see what is
  configured.

## Run and gates

| Tool | Invocation | Purpose |
| --- | --- | --- |
| a6700_preflight | `venv/bin/python -m tools.research.a6700_preflight [--json]` | CLI. Read-only start-of-session checks: QEMU binary and whether the machine sources are newer, boot inputs, running QEMU processes, gdb ports, the project each Ghidra port serves, disk, Python, Java. Starts and changes nothing. |
| build_qemu.sh | `sh emulators/qemu-a6700/build_qemu.sh <qemu-11.1.4 tree> [<private dir>]` | Script. Installs the machine into a QEMU 11.1.4 (default since E9460; 10.0.0 frozen) tree and builds `qemu-system-aarch64`. With a private dir (one per agent) it clones the tree there and builds the clone; run the result with `QBIN=`. |
| a6700_env | `venv/bin/python -m tools.research.a6700_env [--json] [--write-config]` | CLI. ILCE-6700 environment readiness and pinning for the whole toolchain. `--write-config` writes configuration; read `--help` first. |
| a6700_run | `venv/bin/python -m tools.research.a6700_run <rundir> [--budget S] [--idle S] [--until EVENT,...] [--fault-on GATE,...] [--gates FILE] [--stop-on-uart TEXT] [--fail-on-uart TEXT] [--max-wall S] [--legacy]` | CLI. Single runner for the `sony-a6700` QEMU machine. Default mode: the in-machine run controller ends the run (verdicts `reached`/`idle`/`budget`/`fault`/`refused`/`guard`/`error`, exit codes 0/10/11/20/30/40/2, `summary.json` v2 `run_verdict`); `--legacy` restores the v1 host-time monitor (`--stall-after`, `--stall-kill`, exit 0). See SESSION_SETUP 3.0. SIGTERM stops its QEMU too (SIGKILL would orphan it). P4 snapshots (runctl mode only): `--snapshot-on EVENT [--snapshot-tag TAG] [--snapshot-dir DIR] [--load-snapshot PARENT]` ends the run at EVENT (a `--gates` name, `content-frame` or `uart-stop`), takes one `savevm` over QMP while paused there (no periodic HMP), quits QEMU, then writes the manifest; exit 50 = verdict fine but no snapshot written. `--runctl --load-snapshot TAG [--snapshot-dir DIR]` verifies the manifest first (refuses on any mismatch, QEMU is never started), starts QEMU with `-S -loadvm TAG`, sends `cont` over QMP; budget/idle count from the load point and `summary.json` gets `snapshot_loaded` (first `runctl-out` line, `load_guest_ns`/`load_icount`). Without `--runctl`, `--load-snapshot` stays the legacy HMP path. No `--cp-link`/`--qmp-external` with snapshots. **Auto start (E9396, owner order):** in runctl mode with neither `--load-snapshot` nor `--snapshot-on`, the runner picks the latest fresh ladder rung (`--ladder FILE`, default `tools/research/a6700_snapshot_ladder.toml`) whose identity matches and that lies before every `--until`/`--gates` target (ladder `event_order`, or `--from-rung RUNG`) and before the budget end; it clones the ladder overlay into the rundir (APFS clonefile / reflink) and loads it; the budget counts as an absolute end from guest 0. `--cold REASON` forces a cold boot (only when the boot itself is under test); without a rung the runner prints a NOTICE naming `a6700_snapshot_ladder build` and boots cold, and `--require-snapshot` turns that into a refusal. `summary.json` records `start` (`cold` / `snapshot:<tag>`), `start_reason` and `start_detail`. Co-sim (`--cp-link`/`--qmp-external`) records `cold (co-sim)`: the link harness owns pair snapshots (E9413). Savevm/loadvm on the AP needs a QEMU built with `emulators/qemu-a6700/patch_rr_resume.py` (TCG round-robin resume state in the stream; applied by `install_machine.sh`). |
| a6700_cp_run | `venv/bin/python -m tools.research.a6700_cp_run <rundir> [--budget S] [--idle S] [--until EVENT,...] [--fault-on GATE,...] [--gates FILE] [--max-wall S] [--no-icount] [--legacy] ...` | CLI. Runner for the ILCE-6700 co-processor machine (`sony-a6700-cp`). Same run-controller mode and verdict/exit codes as `a6700_run` (CP under `-icount shift=1,sleep=off`, no HMP sampler); `--gates` adds the PC-gate plugin for AArch32 CP gates (`abs`, `stop=fault`). `--legacy` restores v1 (HMP `stalled` sampler, exit 0); `--timeout` is the old name of `--max-wall`. |
| a6700_runctl_run | library: `tools/research/a6700_runctl_run.py` | Shared driver of the two runners: machine property strings, gate-file `stop=` tokens, QMP wait on `STOP`/exit, `runctl-verdict` read, per-build plugin lookup (`plugins/<build-id>/`). |
| a6700_snapshot_ladder | `venv/bin/python -m tools.research.a6700_snapshot_ladder [--ladder FILE] {list,status,build [--through RUNG] [--dry-run],run RUNG [-- runner args],drop RUNG,reset --yes}` | CLI (P4). Snapshot ladder of the AP: named rungs (default `tools/research/a6700_snapshot_ladder.toml`: `boot-uart` (UART "Brought up 4 CPUs"), `appfw-G1` (G1_frame_loop), `first-screen-G7b` (G7b_post_open); `[ladder] event_order` places run targets for the auto start; E9396) in ONE qcow2 overlay (`<snapshot_dir>/emmc.qcow2`, one tag per rung). `build` creates missing rungs event-driven (`a6700_run --runctl --snapshot-on EVENT --load-snapshot PARENT`), `list` shows state (`fresh`/`missing`/`blocked`/`stale`), vm-state size, overlay size and free disk, `run RUNG` starts a run from a fresh rung. A stale rung (QEMU binary hash, machine options, icount, input hashes, plugin build, rung definition, parent or qcow2 snapshot entry changed) is refused (exit 3), never rebuilt silently; `drop` removes a rung and its descendants, `reset --yes` deletes only the overlay and manifests. Refuses to build below `min_free_gib` (default 6). Unit tests with fakes: `tests/test_a6700_snapshot_ladder.py`. |
| a6700_snapshot | library: `tools/research/a6700_snapshot.py` | P4 snapshot manifests (`<snapshot-dir>/<tag>.manifest.json`, schema `a6700-snapshot-manifest` v1: tag, event, stop guest_ns/icount, identity = QEMU binary SHA-256, machine options, icount mode, input SHA-256s, generated kemco text hash, raw eMMC base size+mtime, plugin SHA-256; qcow2 pinned by its internal snapshot entry id/vm-state-size/date/vm-clock, not a file hash because the overlay is mutable), `verify_for_load` (refuses on any difference), `savevm_via_qmp`, the `on_final` hook of `a6700_runctl_run.drive`. Tests: `tests/test_a6700_snapshot.py`. |
| a6700_verdict | library: `tools/research/a6700_verdict.py` | Verdict names, exit codes, `summary.json` v2 writer, `runctl-out` JSONL reader, `same_result` repeatability check. |
| a6700_gates | `tools.research.a6700_gates` (import) | Library. Gate-progress watchdog for the boot chain; it has no argparse `--help`. Read the module docstring. |

## Static reverse engineering

| Tool | Invocation | Purpose |
| --- | --- | --- |
| a6700_address_map | `venv/bin/python -m tools.research.a6700_address_map {list,convert,check} ...` | CLI. The tool for address conversion: canonical ELF VA, file offset and Ghidra address translation. Convert with it; do not convert by hand. |
| a6700_strmap | `venv/bin/python -m tools.research.a6700_strmap {search,func,refs,programs,callers,callees,export} ...` | CLI. Read-only query of the A6700 string maps, including callers and vtable resolution. Start here for static questions. |
| a6700_calls | `venv/bin/python -m tools.research.a6700_calls {build,build-ghidra,summary,sample,sample-data} ...` | CLI. Direct call-graph sidecars for the strmaps, built offline with Capstone. |
| a6700_disasm | `venv/bin/python -m tools.research.a6700_disasm {disasm,xrefs} ...` | CLI. Read-only Capstone disassembly and direct-reference scan. `xrefs` uses the fast candidate-search engine by default and scans the whole binary (about 1-3 s); `--engine capstone` is the original slow sweep, `a6700_disasm_equiv` compares them. Unmapped addresses exit 2 with the reason. |
| a6700_string_index | `venv/bin/python -m tools.research.a6700_string_index {build,summary} ...` | CLI. Builds the Ghidra-sourced string-to-function strmap for the shared A6700 Ghidra projects. |
| a6700_dump_index | `venv/bin/python -m tools.research.a6700_dump_index {build,lookup} ...` | CLI. Address-to-decompile-dump index for the A6700 `.c` dumps. |
| a6700_ghidra_manifest | `venv/bin/python -m tools.research.a6700_ghidra_manifest [--port P] [--offline MANIFEST] [--stdout]` | CLI. Read-only manifest of the programs in the shared Ghidra MCP projects. |
| ghidra_mcp | `venv/bin/python -m tools.research.ghidra_mcp {env,command,start,stop,status,headless-import} ...` | CLI. Cross-platform launcher for the headless GhidraMCP servers. `status --all` shows which project each port 8089-8092 serves; `start --all` starts the missing shared ones; `--port` alone picks the registry project. |
| mcp_config | `venv/bin/python -m tools.research.mcp_config {show,write}` | CLI. Generates the device-local `.mcp.json` (one pinned Ghidra bridge per shared port, on every OS). |
| cp_image_index | `venv/bin/python -m tools.research.cp_image_index <image> --base 0x108000 query ...` | CLI. Raw byte-pattern scan of the flat CP image: strings, xrefs, callers, MMIO (heuristic). |
| cp_unit_config | `venv/bin/python -m tools.research.cp_unit_config {build,dump,check} ...` | CLI. CP unit-config record contract (`DmmCfg.bin`): builder, parser model and validator. |
| string_xref_index | `venv/bin/python -m tools.research.string_xref_index {build,query,summary} ...` | CLI. Legacy per-module string-to-function index for the AArch64 `usr_full` modules (ELF VA). |
| symbol_index | `venv/bin/python -m tools.research.symbol_index {build,lookup,callers,callees,symbolize,daemon,decompile} ...` | CLI. Tier-1 SQLite symbol index with a Tier-2 persistent headless Ghidra daemon. Shared with the other camera workstreams. |

## Runtime and QEMU

| Tool | Invocation | Purpose |
| --- | --- | --- |
| gdb_rsp | `venv/bin/python -m tools.research.gdb_rsp` | Library. Minimal GDB Remote Serial Protocol client for QEMU gdbstub probes. **Observer**: a connection pauses the guest. Use it for stop evidence only as a labelled observer. |
| qemu_hmp_regs | `venv/bin/python -m tools.research.qemu_hmp_regs` | Library. Parses QEMU human-monitor register and memory dumps. **Observer**: HMP sampling perturbs the run. |
| a6700_fbdump | `venv/bin/python -m tools.research.a6700_fbdump {convert,capture,list-presets} ...` | CLI. Framebuffer-to-PNG tool for the `sony-a6700` QEMU machine (stage-0 display output). |
| qemu_snapshot | `venv/bin/python -m tools.research.qemu_snapshot {create,resume,save-live,load-live} ...` | CLI. Snapshot creation and instant-resume helper. Its docstring describes the sony-a6400 workflow; check the module before using it for `sony-a6700`. |
| qemu_tcg_trace | `venv/bin/python -m tools.research.qemu_tcg_trace {build,run,symbolize} ...` | CLI. Builds, launches and symbolizes targeted QEMU TCG trace runs. **Observer**. Documented for sony-a6400. |
| warm.py | `venv/bin/python emulators/qemu-a6400/tools/warm.py {start,status,save,load,put,sh,lcd,press,stop}` | Script (not a `-m` module). Warm-guest test runner for the sony-a6400 mod-dev panel. Listed for completeness; it is not an A6700 entry point. |
| hwtimer_probe | not a repository module; lives in the git-ignored analysis tree | Hardware-timer probe script. **Untrusted for stop claims** (AGENTS.md section 1). Do not cite it as evidence of a stop or idle state. |

### Log volume (`log-level`)

Both machines take `log-level=summary|full` (default `summary`; runners pass it only with
`--log-level`, so older binaries are not refused). `summary` writes the first 64 lines per key of
the high-frequency diagnostics (CP `MMIO-TRACE` per op/addr/pc; AP `-d unimp` lines for
crypt-emmc, pbl-adc and gpe read/write per site), counts the rest and writes `a6700-log: summary
site=... total= shown= suppressed=` lines at exit. `full` reproduces the old output line for line.
Verdict and gate lines (UNMAPPED, refusals, UART markers, runctl events, PC-SAMPLE, OSPI-*, draw
and CMF lines) are never limited. Default runs already pass no `-d` flags (`--unimp`,
`--trace-int` are opt-in); the 280 MB f25 stderr logs came from `--mmio-trace` (3.28 M write
lines). Upstream `pl330-reg: exec pc` (10 M lines, 246 MB in prof-ap1) is not limited here: it
is only written under `--unimp`.

## CP link and device models

| Tool | Invocation | Purpose |
| --- | --- | --- |
| a6700_link | `venv/bin/python -m tools.research.a6700_link` | Library. Transport-agnostic AP to CP link protocol for the simulator. |
| a6700_link_harness | `venv/bin/python -m tools.research.a6700_link_harness <dir> [--side {ap,cp,both}] [--peer {fake,protocol}] [--ap-extra ARGS] [--cp-extra ARGS] [--dry-run] ...` | CLI. Repeatable host harness for the typed AP to CP socket link. `--ap-extra`/`--cp-extra` pass runner gates (`--stall-after`, `--stop-on-uart`, ...). E9413 pair snapshots (lockstep): `--pair-save TAG --snapshot-at-epoch N|--snapshot-on EVENT` saves AP+CP at the first quiescent boundary (rung `artifacts/a6700-boot/snapshots/cosim/TAG/`), `--load-pair TAG` or auto start from the latest matching rung (`--cold REASON`, `--require-snapshot`), `--stop-at-epoch X` ends at boundary X. |
| a6700_cosim.sh | `QBIN=<E9605+ binary> tools/research/a6700_cosim.sh NAME BUDGET_S [harness args]` | Canonical lockstep co-sim launcher (E9605). Hardware models are default on in the binary; it passes only the run inputs, the co-sim port counts and the stand-ins you add (`AP_STANDINS`, `CP_MORE`), with `LEGACY_RUNG_QEMU` for rungs saved before the flip (`A6700_REBIND_DROPPED_OPTS` / `A6700_REBIND_DROPPED_CP_ARGS`). Env: `A6700_PY`, `A6700_RUNS`, `A6700_PAIR_ROOT`, `GATES=1` + `A6700_GATE_PLUGIN`/`CP_GATES`/`AP_GATES`. |
| a6700_cosim_snapshot | `venv/bin/python -m tools.research.a6700_cosim_snapshot {list [--root DIR], compare COLD LOADED}` | CLI + library (E9413). Pair identity, quiescence proof, boundary saver, rung manifest/verify/select for the link harness; `compare` prints the identity table (icounts at the last epoch, trace digest after the rung, UART segments; exit 0 when identical). Tests: `tests/test_a6700_cosim_snapshot.py`. |
| a6700_cp_dmac | `venv/bin/python -m tools.research.a6700_cp_dmac` | Library. Fail-closed reference model of the CP-side PCIe DMAC (`0xF6780000`). |
| a6700_cp_backup_overlay | `venv/bin/python -m tools.research.a6700_cp_backup_overlay {make,check} ...` | CLI. Derived CP config-blob inputs for the CAM_INIT Backup overlay. |
| a6700_nor_image | `venv/bin/python -m tools.research.a6700_nor_image {build,check} ...` | CLI. Constructed NOR flash image for the CP OctalSPI model: lays the update package's NOR loader pformat members at their sector offsets over 0xFF fill, hash-checked, with a manifest (E9357). Input for `a6700_cp_run --cp-ospi-flash`. |
| a6700_jiritsu_dump | `venv/bin/python -m tools.research.a6700_jiritsu_dump --output-dir DIR --loader FILE --pmca-source DIR --confirm-helper-upload [--partitions ...] [--state]` | CLI, needs your own camera. Jiritsu RAM-chunk partition acquisition (CXD90057); `--state` reads no partition and saves a fixed list of read-only `/proc` and `/sys` text instead (interrupts, modules, mounts, `/proc/udm`, per-process maps and threads). Read `--help`, [A6700_DUMPING_GUIDE.md](A6700_DUMPING_GUIDE.md) (section 6 for `--state`) and the safety rules in `emulators/qemu-a6700/AGENTS.md` before any run. Power-cycle before every run; one launch per boot. Tests: `tests/test_a6700_jiritsu_dump.py`. |
| a6700_state_compare | `venv/bin/python -m tools.research.a6700_state_compare --live-state DIR/state [--sim-interrupts FILE] [--sim-modules FILE] [--sim-mounts FILE] [--sim-tasks FILE] [--out FILE]` | CLI, offline. Compares a `--state` snapshot with `/proc` text typed on an emulator console and writes a Markdown work list (per interrupt: fires on camera, emulator or both; trigger differences; set differences of modules, mounts, thread names). Inputs are your own captures; keep the report under `artifacts/`. First use: E9566 section 8. Tests: `tests/test_a6700_state_compare.py`. |

### Link harness: runctl mode (phase P3; the plan file was removed, see E9399, E9393 and `docs/a6700-cp/FINDINGS.md` section (e))

With `--side both` and `--timebase icount|lockstep` the harness ends the co-sim on guest events, not host deadlines
(`--legacy` or `--timebase host` keep v1 exactly: v1 runners, host deadlines, exit 0 pass / 1 fail).

- **QMP owner: the harness**, for both machines. Both runners get `--qmp-external` (runctl mode, `--qmp` is the harness's
  socket): they only launch QEMU, wait for the process exit, read the verdict from `runctl.jsonl`, write `summary.json` v2 and
  compress logs. A machine ended by the harness's QMP `quit` without its own verdict reports `peer-stop` (exit 0).
- On every QMP `STOP` the harness reads that machine's `runctl-verdict` before it counts an epoch. A non-final verdict is a
  boundary; a final one ends the co-sim at once: record machine, verdict, event and completed epochs, send QMP `quit` to both
  (no `cont`). A runctl stop mid-quantum is therefore never an epoch. Both final: the earlier guest event wins, ties go to `ap`.
- Flags: `--budget S`, `--idle S` (guest seconds, per machine; the first idle machine ends the co-sim), `--until A,B`,
  `--ap-until`, `--cp-until`, `--fault-on`, `--ap-fault-on`, `--cp-fault-on` (gate names need `--gates FILE` in
  `--ap-extra`/`--cp-extra`). `--qemu-timeout`, connect and peer deadlines are host guards (default 1800 s in runctl mode).
- Cross-machine `--until` names (from bridge counters, seen at the epoch boundary that drained the frame; `guest_ns` =
  epoch x quantum in lockstep, `null` in icount): `link-first-ap-publish` (first AP WRITE routed to the CP),
  `link-first-cp-publish` (first CP WRITE into the AP shadow), `link-first-cp-read-req` (first AP READ_REQ routed to the CP),
  `link-first-cp-reply-in-ap-bank` (first CP READ_RESP routed back to the AP). All first hits go to `cross_events` in `harness.json`.
- Exit code = verdict code: `reached` 0, `idle` 10, `budget` 11, `fault` 20, `refused` 30 (machine refusal or bridge route
  refusal), `guard` 40 (relay, connect or runner deadline), `error` 2. `harness.json` keeps every v1 field (`verdict` stays
  pass/fail) and adds `schema_version` 2, `runctl`, `run_verdict` (name, exit_code, source `ap|cp|bridge|harness`, event,
  epochs, machine_end, reason, ended_by) and `checks` (the unchanged `validate_both_run` content checks as their own block;
  they never change the exit code in runctl mode).

## Knowledge map

| Tool | Invocation | Purpose |
| --- | --- | --- |
| knowledge_map | `venv/bin/python -m tools.research.knowledge_map {build,check,query,todo} ...` | CLI. Subject-indexed summaries of evidence records. Run `query <term>` before reading records; run `build` and `check` after editing a map source. |

## Other QEMU tools in the repository

These modules use the `qemu_` prefix but target other machines (sony-a6400, ILCE-6100, CXD90045 USB and
UVC work) or are generic. Check each module's docstring before use for `sony-a6700`.

| Tool | Invocation | Purpose |
| --- | --- | --- |
| qemu_boot_inputs | `venv/bin/python -m tools.research.qemu_boot_inputs` | Prepares reproducible QEMU inputs from a declared, read-only sony-a6400 capture. |
| qemu_boot_inputs_17part | `venv/bin/python -m tools.research.qemu_boot_inputs_17part` | Prepares QEMU boot inputs from a 17-partition CXD90045 dump. |
| qemu_boot_inputs_a6100 | `venv/bin/python -m tools.research.qemu_boot_inputs_a6100` | Prepares QEMU boot inputs from a read-only ILCE-6100 partition dump. |
| qemu_boot_probe | `venv/bin/python -m tools.research.qemu_boot_probe` | Bounded Linux QEMU boot observation with serial receipts and QMP snapshots. |
| qemu_codec_report | `venv/bin/python -m tools.research.qemu_codec_report` | Reads the IMOLA codec-limits report and checks a clip against it. |
| qemu_debugger_adapter | `venv/bin/python -m tools.research.qemu_debugger_adapter` | Unix-socket adapter for the CXD90045 DWC3 model, used by the camera debugger. |
| qemu_dwc3_composite_check | `venv/bin/python -m tools.research.qemu_dwc3_composite_check` | Native qtest proof of the opt-in composite DWC3 endpoint contract. |
| qemu_dwc3_profile_check | `venv/bin/python -m tools.research.qemu_dwc3_profile_check` | Isolated DWC3 relink and native qtest; leaves the upstream build unchanged. |
| qemu_ep0_contract_check | `venv/bin/python -m tools.research.qemu_ep0_contract_check` | Native qtest of strict EP0 ownership, status ZLP, NRDY and explicit boundaries. |
| qemu_ep0_host | `venv/bin/python -m tools.research.qemu_ep0_host` | Bounded virtual-host control transfers; invents no device replies. |
| qemu_headless_receipt | `venv/bin/python -m tools.research.qemu_headless_receipt` | Headless QEMU runner wrapper with QMP screendump and MMIO receipts. |
| qemu_media | `venv/bin/python -m tools.research.qemu_media` | Uses a declared raw SD image and verifies offline playback or JPEG output. |
| qemu_mods_uvc_e2e | `venv/bin/python -m tools.research.qemu_mods_uvc_e2e` | End-to-end QEMU test for the USB streaming test triggered from the MODS tab. |
| qemu_packaged_inputs | `venv/bin/python -m tools.research.qemu_packaged_inputs` | Builds QEMU boot inputs for sony-a6400 from the public updater alone. |
| qemu_ptp_device_info | `venv/bin/python -m tools.research.qemu_ptp_device_info` | Verifies one read-only PTP exchange over QEMU's virtual host socket. |
| qemu_unicorn_map_audit | `venv/bin/python -m tools.research.qemu_unicorn_map_audit` | Audits memory-map and peripheral parity between the sony-a6400 QEMU machine and the Unicorn machine. |
| qemu_unicorn_oracle | `venv/bin/python -m tools.research.qemu_unicorn_oracle` | Parses QEMU TCG oracle traces, synthesizes MMIO contracts and runs Unicorn micro-replays. |
| qemu_usb_connections | `venv/bin/python -m tools.research.qemu_usb_connections` | Virtual-USB host drivers and validators for CXD90045 connection modes. |
| qemu_usb_host_probe | `venv/bin/python -m tools.research.qemu_usb_host_probe` | Bounded virtual-USB-host observation of the sony-a6400 DWC3 gadget model. |
| qemu_usb_service_replay | `venv/bin/python -m tools.research.qemu_usb_service_replay` | Runs the QEMU-only USB service stimulus through the guarded mod loader. |
| qemu_uvc_smoke | `venv/bin/python -m tools.research.qemu_uvc_smoke` | Offline QEMU UVC smoke test using captured firmware and the standalone UVC module. |
| qemu_wbi_media_flows | `venv/bin/python -m tools.research.qemu_wbi_media_flows` | Headless QEMU WBI playback, format, still-capture and movie-recording runner. |
| qemu_zve10_menu | `venv/bin/python -m tools.research.qemu_zve10_menu` | Adapted ZV-E10 menu experiment on the upstream sony-a6400 board. |

## Interactive panel (E9608, not evidence)

| Tool | Invocation | Purpose |
| --- | --- | --- |
| a6700_panel | `python3 emulators/qemu-a6700/tools/a6700_panel.py [--port 8643] [--runs DIR] [--pair-root DIR] [--qbin PATH] [--py PATH]` | Interactive. Browser panel (WSL, 127.0.0.1 only; open `http://localhost:8643` from Windows): the screen from the display-scanout tap files, co-sim start/stop/attach from the pair rungs or cold, and harness and UART log tails. |

- **Interactive only.** Its runs are ordinary `a6700_cosim.sh` co-sims; the screen is a read-only view of the tap
  files. No stop claim, rung or record comes from the panel. Observer-free evidence runs stay with `a6700_run` and
  `a6700_cosim.sh` (E9211).
- **Screen.** The tap (`display-scanout=on,scanout-dir=...`, E9271) updates per guest GPE draw, not per displayed frame.
  The view stops at `scanout-max-frames`. The panel reads the newest complete `surf*-c*-draw*.raw/.json` pair. It never
  opens QMP: QEMU serves one QMP client, and the harness owns the AP socket for its lockstep clock (E9608 test). So
  `screendump` is not used here.
- **Keys.** None live. The ILCE-6700 has no QMP key device. Hardware keys are the `ap-keys=<file>` schedule (E9448),
  read once at machine init. The panel's key buttons are disabled; a run can take an `ap_keys` file under the
  repository keys folder or the run root.
- **Starts.** A rung and the tap cannot be combined: the tap adds options that change the rung identity, so the harness
  refuses the rung (E9608). Use a cold start with the tap, or untick it for a rung.
- **Stops.** Stop sends SIGTERM to the harness runner whose argv names the run directory; the runner stops its QEMU.
  QEMU is never killed by name.
- Hermetic tests: `venv/bin/python -m unittest tests.test_a6700_panel -q`.
