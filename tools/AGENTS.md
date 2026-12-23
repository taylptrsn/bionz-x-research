# Tools: agent rules

Applies under `tools/` (`tools/research/`, `tools/native/` and the other tool folders). Adds to
the repository root `AGENTS.md`, which wins on conflict.

## Where code lives (repository split of 2026-12-09)

- QEMU machine code, QEMU patches and TCG plugins (C) go in the `emulators` checkout under
  `emulators/qemu-a6700/`, never here. This repository holds the research CLIs, the Rust readers,
  the tests and the docs.
- Find the emulator tree only through `project_paths.emulators_location()`. The emulator side
  finds this checkout through `PRISM_RESEARCH_ROOT` or the sibling lookup. Never hard-code a path.
- A change that touches both repositories is committed per repository, and the commit messages
  reference each other.
- Firmware input identities (file names, versions, SHA-256) are read from one manifest. The
  `devices` repository is meant to own them; a change there is its own cross-repo PR, merged
  first.

## Language

- **Rust first (owner rule).** Every **new standalone tool** is written in Rust under
  `tools/native/<name>/`, not only tools with a hot path. **Default (owner rule, 2026-12-10, F-210):
  Rust-only.** (Existing Python USB/research CLIs such as `prism_link.py`, `prism_check.py`,
  `camera_debugger.py`, and `flash_ram_fast.py` are maintained in Python per the rule below.) The tool is the crate alone: a documented build line (`cargo build --release`),
  in-crate unit tests (`cargo test`), no Python wrapper and no pure-Python fallback. A thin Python
  CLI in `tools/research/` with a fallback exists only for older tools that already have one
  (and where hermetic Python tests depend on it).
- **Python is the alternative.** Use it only where Rust does not fit:
  - orchestration and QMP or harness glue;
  - drivers for Python-only libraries such as angr, or for Ghidra scripting;
  - small extensions of existing Python CLIs.
- **Justify Python.** A new tool that stays in Python states the reason in one line of its
  docstring.

## Reproducible setup

Another developer must be able to rebuild everything from the documented inputs alone.

- Each tool sets itself up on first use, through a callable `ensure_ready()`. It builds its Rust
  binary, its plugin, its caches and its maps.
- When an input is missing, the tool stops with one exact message: which input, where it goes,
  and the command that creates it. It never silently falls back to a machine-specific path.
- Inputs resolve through `project_paths` and environment settings. Tracked files contain no
  machine-local absolute paths and no usernames.
- Each tool's docs section has an "Inputs and setup" block.

## Scope of `a6700_refs`

`a6700_refs` is the fast pre-filter and gate checker. Do not grow it into a second data-flow
engine. Typed static questions go to the derived Ghidra project and the annotation ledger;
observed data flow goes to `a6700_trace` (`who-wrote`, `slice`).

## Tests and checks

- Add tests only where real logic could regress. Tests are hermetic: they use constructed
  fixtures under `artifacts/tests/` or `tests/`, never real firmware.
- No benchmark campaigns: at most one before/after number, plus a check that the Rust and
  fallback outputs are equal.
- Run only the test files you touched. Do not run the full suite unless it is necessary.
- Never weaken a fidelity guard to make a tool pass. Stand-ins and diagnostics stay opt-in.

## After a change

- Document new `a6700_*` flags in `docs/A6700_SESSION_SETUP.md`, and Prism Link / flasher CLI flags in `docs/PRISM_LINK_QUICKREF.md`.
- When a change fixes friction entries, delete them from `docs/a6700-cp/DEV_FRICTION.md` and
  name their ids in the commit message.
