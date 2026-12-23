# Agent Instructions — `AlphaPrism-dev/prism-research`

Standards pin: `AlphaPrism-dev/.github/standards v1`

## 1. Purpose and Multi-Repo Boundaries

`prism-research` is the **reverse-engineering, evidence, firmware-map, and research-tooling** repository for Sony BIONZ X (`CXD90045`) and BIONZ XR (`ILCE-6700`) cameras. Its goal is an evidence-backed environment where original or modified firmware produces behavior through verified CPU, OS, and hardware contracts—never host-written UI or fabricated camera decisions.

Following the 2026-12-09 `AlphaPrism-dev` split, do **not** commit downstream product or emulator code to `prism-research`. For cross-repo work, use [`AlphaPrism-dev/workspace`](https://github.com/AlphaPrism-dev/workspace) (independent sibling clones via `repos.lock`, no Git submodules) and land linked PRs in dependency order: `devices -> prism-loader -> prism-mods -> prism-manager/look-lab/website`.

| Repository | Owns |
| :--- | :--- |
| **`prism-research`** (this repo) | Reverse engineering, dated evidence (`docs/evidence/`), knowledge & binary maps (`docs/map/`, `docs/*-map/`), research tools (`tools/research/`), Unicorn contracts (`src/a6400/`) |
| [`emulators`](https://github.com/AlphaPrism-dev/emulators) | QEMU machine C sources, overlays, patches, TCG plugins (`emulators/qemu-*`) |
| [`prism-mods`](https://github.com/AlphaPrism-dev/prism-mods) | Official & community camera mods, manifests, automated release index |
| [`prism-loader`](https://github.com/AlphaPrism-dev/prism-loader) | SD ELF Loader, platform payloads, target hook tables, Mod Loader v2 SDK |
| [`devices`](https://github.com/AlphaPrism-dev/devices) | Content-addressed Sony firmware identity database, capabilities, support status |
| [`prism-manager`](https://github.com/AlphaPrism-dev/prism-manager) | Cross-platform Mod Manager desktop client, installer, shared core |
| [`look-lab`](https://github.com/AlphaPrism-dev/look-lab) | BIONZ Look Lab desktop/Android apps and LUT converter |
| [`website`](https://github.com/AlphaPrism-dev/website) | User guides, per-body support pages, mod catalogue |

> **Frozen pre-split paths:** `mods/`, `apps/`, `emulators/`, and `installer/` remain temporarily in `prism-research` for legacy test compatibility only. Do not add features or fixes there; route changes to the owning repository above.

## 2. Hardware Safety Boundaries

### Universal rules (all agents and contributors)
- **Default tests are hermetic:** Never access live USB cameras, invoke service-mode backup, install firmware, replace drivers, or modify a camera in routine tests.
- **No bulk `/dev/mem` scans (`E0314`, formerly `E0454`):** Multi-MiB physical scans and page-table/kernel sweeps drop USB and **reboot the camera**. Forbidden without explicit per-incident user go-ahead.
- **Guarded `/dev/mem` only (`E0647`):** External aborts on unmapped/guarded PAs trigger Sony's exception monitor warm reboot. Every camera `/dev/mem` read must pass `tools/devmem_policy.py` and use the single-page `SIGBUS`-guarded `tools/native_camera/ro_page.c` workflow (`O_RDONLY | O_SYNC`, 4 KiB `mmap`, <=256 B/call, never `read()` on `/dev/mem`, no DRAM writes).
- **No `/dev/stream` OSD reads (`E0297`, `E0298`):** Reading `/dev/stream` reboots the camera; use safe `im.elf` ptrace (`E0298`).
- **Storage boundaries (`E0222`):** `A:/dev/mmca` is SD (read-only for emulator inputs); `B:/dev/nflasha23` is internal flash and **strictly excluded**. Never concurrently write-mount SD or issue raw storage writes.

### Owner-only live-camera authorizations (not blanket contributor permission)
- **Read-only live probes (owner authorized 2026-11-10):** `tools/camera_debugger.py exec`, read-only `/proc`/`/sys`, process-memory reads, and policy-approved 4 KiB `/dev/mem` reads (`ro_page.c`). Keep receipts, remove only owned helpers under `/tmp_bt`, and verify `/proc/uptime` monotonic + `ping` OK.
- **SD diagnostic journal (`E0219`):** Unwritten; requires verified service ownership, non-overwrite creation, bounded write, flush/readback, and restart-survival evidence.

## 3. Fidelity and Evidence Invariants

- **English-only repository content:** All docs, evidence, code comments, docstrings, UI strings, and commit messages must be in English.
- **No proprietary binaries or raw dumps:** Never commit firmware, `.bin`/`.elf`/`.ko`/`.so`/`.img` files, backups, raw RAM captures, secrets, or bulk Ghidra/IDA decompiled C dumps. Decompiled analysis artifacts stay local/git-ignored; commit only addresses, register/struct layouts, and plain-English behavioral contracts.
- **Honest boundaries:** Separate observations, inferences, fixtures, and physical verification. Never fake zero/success replies, weaken guards, or fabricate UI/queues to advance execution. New hardware/emulator contracts must be opt-in and preserve default boundaries.
- **Observer-free control (`E9211`):** Any claim that execution stops/blocks requires an observer-free run without gdbstub/single-stepping (`tools.research.a6700_run`).
- **Claim discipline:** Delivery verdicts live in `docs/map/coverage.toml` (`python -m tools.research.claim_coverage --check`); "mapped" is not "delivered" ([`docs/map/CLAIM_DISCIPLINE.md`](docs/map/CLAIM_DISCIPLINE.md)).
- **Preserve inputs & receipts:** Never silently refresh hashes or rewrite failed experiments as successes. Keep upstream checkouts and `venv/` git state untouched.
- **No unrequested subagents:** Follow the user's current scope; do not spawn subagents unless explicitly requested or required by an applicable instruction.

## 4. Research Workflow and Verification

- **Structure & index first:** Read [`docs/CODE_STRUCTURE.md`](docs/CODE_STRUCTURE.md) and [`docs/INDEX.md`](docs/INDEX.md) before making changes, and update both when ready to commit and push.
- **Map first:** Before disassembling, grepping evidence, or probing hardware, run:
  1. `python -m tools.research.knowledge_map query <address|symbol|E-ID|term>` and read [`docs/map/README.md`](docs/map/README.md). Update `docs/map/sources/<area>.toml` and run `knowledge_map build` when evidence changes. New ids only from `knowledge_map next-ids`.
  2. Search tracked mass-research corpora (`docs/*-map*/`, `docs/phase2-deep/`) and local SQLite indexes (`artifacts/analysis/*-map*/*.sqlite`).
  3. Check [`docs/RELATED_REPOSITORIES.md`](docs/RELATED_REPOSITORIES.md) for upstream leads (treat as leads, not verified local contracts).
- **Module invocation:** Always run first-party tools as modules from the repo root (`python -m tools.research.<tool>`), using shared path helpers in `project_paths.py`.
- **Prism Link (`prism_link` & `prism_check`):** When available (live access authorized), prefer over ad-hoc Senser/`camera_debugger.py` ([`docs/PRISM_LINK_QUICKREF.md`](docs/PRISM_LINK_QUICKREF.md)): `shell --jsonl`/`doctor --json`/`batch`/`teardown`; verified `stage`/`push` (`--watch`, `reload.result` + `AUTO_ON`)/`uxc-push`/`mods`; `maps`/`peek`/`diff`/`watch --symbolicate`, `read`, `logs`, `phys-peek`, `events uxc`, `hud`, `shot --buf`/`liveview`/`composite`/`snapshot-bundle`; `key`/`wheel`, `props`/`prop-set`, `usb --apply [--debugger]`; `prism_check --compare`. Never run bare `debugger on` over Senser (`E2600008`).
- **Standard checks:**
  ```bash
  python -m tools.research.ci_check --summary
  python -m tools.research.knowledge_map check
  python -m tools.research.claim_coverage --check
  python -m unittest discover -s tests -q
  ```
- **Status dashboard sync:** Refresh `docs/images/research-status.svg` only on substantive milestones via `python -m tools.research.render_research_status --write` and verify with `--check`.

## 5. Current State, Subtree Rules, and References

- **Current technical status:** [`docs/CURRENT_STATE.md`](docs/CURRENT_STATE.md) · [`docs/INDEX.md`](docs/INDEX.md) · [`docs/ROADMAP.md`](docs/ROADMAP.md)
<!-- generated:a6700-checkpoint -->
- **ILCE-6700 AP/CP QEMU (`sony-a6700`, separate from L2):** `E9201–E1200001`. Frontier F29: The parked 0x0119 DevPanel entry is released only by a tag-2 walk, which runs only while the CP firmware flag [[fb+4]+0x30] is zero. That flag is zeroed by an owner mismatch whose source word is the MTG channel-2 counter 0xF5411484 (VFC2, VPH_PNL frames). The counter model that E9643 named is now the opt-in model cp-vph-pnl-frame (E9644, default off); in run e9644-m2 the AP leaves AWAIT<1>. Resolved for that blocker only; the input-15 wiring stays open (F29-H5). F26 needs go-ahead. Hub: [FINDINGS](docs/a6700-cp/FINDINGS.md); handoff [NEXT_SESSION](docs/a6700-cp/NEXT_SESSION.md). Machine code is in the `emulators` checkout (`AlphaPrism-dev/emulators`) per [the split](docs/A6700_SESSION_SETUP.md#0-repository-layout-split-of-2026-12-09); its rules: `emulators/qemu-a6700/AGENTS.md`.
<!-- /generated:a6700-checkpoint -->
- **Contributor & maintainer guides:** [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`docs/MAINTAINERS.md`](docs/MAINTAINERS.md) · [`docs/DEVELOPERS.md`](docs/DEVELOPERS.md)
- **Specialized workflows:** [`docs/A6700_SESSION_SETUP.md`](docs/A6700_SESSION_SETUP.md) (and `emulators/qemu-a6700/AGENTS.md` in `AlphaPrism-dev/emulators`) · [`docs/PRISM_LINK_QUICKREF.md`](docs/PRISM_LINK_QUICKREF.md) · [`docs/TCG_TRACE_WORKFLOW.md`](docs/TCG_TRACE_WORKFLOW.md) · [`docs/LIVE_CAMERA_EMULATOR_WORKFLOW.md`](docs/LIVE_CAMERA_EMULATOR_WORKFLOW.md) · [`docs/HOST_SWITCHING.md`](docs/HOST_SWITCHING.md) · [`docs/ADDING_A_BIONZX_CAMERA.md`](docs/ADDING_A_BIONZX_CAMERA.md)
- **Pylance MCP:** Pass the repo root URI from `pylanceWorkspaceRoots` as `workspaceRoot` ([`CONTRIBUTING.md#pylance-mcp`](CONTRIBUTING.md#pylance-mcp)).
- **Historical agent logs:** Preserved verbatim in [`docs/archives/agent-notes-2026-11-13-e0210-to-e0476.md`](docs/archives/agent-notes-2026-11-13-e0210-to-e0476.md) and [`docs/archives/agent-notes-2026-11-09.md`](docs/archives/agent-notes-2026-11-09.md).

## 6. Nested instruction files

Each adds to this file for its subtree; this file wins on conflict.
- [`docs/a6700-cp/AGENTS.md`](docs/a6700-cp/AGENTS.md): ILCE-6700 roles, loop and tools (probes are never evidence), session start.
- [`tools/AGENTS.md`](tools/AGENTS.md): tool code.
