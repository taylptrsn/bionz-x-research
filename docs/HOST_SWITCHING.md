# Host switching: one checkout across macOS, Windows and WSL

Goal: sit down at any of your machines, pull the exact state you left on the other
one, and keep working on the ILCE-6700 (`sony-a6700`) research environment without
re-provisioning anything by hand. The setup separates three layers that must never
be mixed:

1. **Source and history** — Git only. Everything Git tracks (source, docs, tests,
   evidence records) and `.git/` itself moves by `git push` / `git pull`, never by
   Syncthing.
2. **Research data** — [Syncthing](https://syncthing.net/) moves only what Git ignores:
   the multi-GB `artifacts/` inputs and run outputs and the other git-ignored data roots
   listed in `.stignore`.
3. **Toolchains** — *not* synced. Virtual environments and QEMU/Ghidra builds are
   OS- and architecture-specific; every device reproduces them with one command
   (`scripts/bootstrap`), guided by `tools/toolchain.json` and `docs/TOOLCHAIN.md`.

Rule of thumb: **`artifacts/` syncs; source, `.git`, `venv/` and `.mcp.json` do not.**
Why: with `.git` and the tracked tree in Syncthing, two active devices overwrote each
other's `.git/index`, and a commit picked up stale staged versions (2026-12-02).

## 1. One command per device

```bash
bash scripts/bootstrap.sh          # macOS / Linux
```

```powershell
.\scripts\bootstrap.ps1            # Windows (PowerShell)
```

The bootstrap creates the repository `venv/`, installs `requirements-tools.txt`,
pins the resolved host paths to `artifacts/.host-state/<platform>/hostconfig.json` (never
synced) and prints the a6700 readiness table. It is safe to re-run.

Then verify the whole a6700 toolchain and start the static work:

```bash
python -m tools.research.a6700_env          # readiness table (PASS/WARN/FAIL)
python -m tools.research.a6700_preflight    # live host/QEMU/Ghidra state
python -m tools.research.ghidra_mcp start --all      # shared servers 8089/8090/8091
```

`python -m tools.research.host_check` reports the resolved host environment and
whether it is currently safe to hand the checkout to another machine.

## 2. What syncs and what stays device-local

| Item | Syncs? | Why / how |
| --- | --- | --- |
| `src/`, `tools/`, `docs/`, `tests/`, `mods/`, `emulators/` (Git-tracked) | **no** (Git) | commit and push; pull on the other device |
| `.git/` | **no** (Git) | a synced index stages the other device's stale file versions |
| `artifacts/` inputs and run outputs | yes | proprietary captures and results; too large for Git |
| `research/reference/`, `firmware/`, `dumps/`, `backups/`, `emulators/qemu-a6400/data/` | yes | git-ignored data |
| `artifacts/.host-state/` | **no** | per-host pids, sockets, run logs, host config (`.stignore`) |
| `venv/`, `.venv*/` | **no** | OS/arch-specific; rebuild with `scripts/bootstrap` |
| `__pycache__/`, `.pytest_cache/` | **no** | caches |
| `.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json` | **no** | generated per host by `tools.research.mcp_config`; see section 5 |
| `emulators/qemu-a6400/inputs.local.json` | **no** | absolute capture path per device |
| `~/.qemu-a6700-build`, `~/ghidra-projects` | **no** (own folder) | see section 4 |

`.stignore` at the checkout root encodes these rules as a whitelist (include the data
roots, then `*`). Syncthing deliberately does **not** sync `.stignore` itself, so the
file is tracked in Git and must be present on each device (a normal pull provides it).
A git-ignored data directory that is not on the whitelist stays device-local until it
is added there.

## 3. Syncthing folder settings

Add the checkout root as a single Syncthing folder shared between the devices, with:

- **Folder type:** Send & Receive.
- **Advanced → Ignore Permissions:** enabled (`ignorePerms=true`). File modes and
  executable bits are not meaningful on Windows and would otherwise cause endless
  rescans.
- **Rescan interval:** the default is fine; use "Rescan" after a large capture.

Git is the only transport for tracked files and history: commit and push on the device
you leave, pull on the device you start. Uncommitted edits do not travel; commit them
(a WIP commit on the work branch is fine) or they stay on that device. The earlier
"synced history" mode (`.git` in Syncthing) is retired.

Set the line-ending behaviour once per device so a shared worktree does
not churn (`.gitattributes` already pins `*.sh`, `*.py`, `*.json`, `*.md`, `*.toml`,
`*.yml` to LF):

```bash
git config core.fileMode false
git config core.autocrlf false
```

## 4. Device-local tool roots

`project_paths.host_config()` resolves these from per-platform defaults, then
`artifacts/.host-state/<platform>/hostconfig.json`, then environment variables (highest
priority). Pin your real paths once with `scripts/bootstrap` or
`python -m tools.research.host_check --write-config`.

| Key | Environment variable | Default (macOS) | Default (WSL/Linux) |
| --- | --- | --- | --- |
| `tools_root` | `A6400_TOOLS_ROOT` | `~/a6400-rea-tools` | `~/a6400-rea-tools` |
| `ghidra_home` | `GHIDRA_HOME` | `/opt/homebrew/opt/ghidra/libexec` | `~/ghidra_12.2_PUBLIC` |
| `ghidra_projects` | `A6400_GHIDRA_PROJECTS` | `~/ghidra-projects` | `~/ghidra-projects` |
| `qemu_build` | `A6400_QEMU_BUILD` | `~/qemu-a6700-build` | `~/sony-a6400-qemu-11.1.3` |
| `venv` | `A6400_VENV` | `<repo>/venv` | `<repo>/venv` |
| `QBIN` (direct) | `QBIN` | `~/qemu-a6700-build/qemu-10.0.0/build/qemu-system-aarch64` | same |
| `A6700_EMMC` | `A6700_EMMC` | `artifacts/a6700-boot/emmc-full.img` | same |
| `A6700_BACKUP` | `A6700_BACKUP` | `artifacts/a6700-boot/run/fat/Backup.bin` | same |

The QEMU a6700 build and the Ghidra projects are large and contain platform binaries
or a memory-mapped project database. Keep them in a **separate** Syncthing folder (or
rebuild them per device); do not try to merge them through the checkout. The Ghidra
projects are portable **only between the same Ghidra version** (12.2 here), and only
while no headless server has them open.

The A6700 Ghidra projects (`~/ghidra-projects`, about 4.8 GB: `a6700-headless`,
`a6700-appfw-full`, `a6700-cp`, `a6700-cp-loader`) therefore have their own Syncthing
folder, id `bionzx-ghidra`, label "BIONZ-X Ghidra projects", type send/receive, shared with
the desktop only. Its `.stignore` (inside the folder, not tracked in Git) lists `*.lock`,
`*.lock~`, `**/*.lock`, `**/~*` and `.DS_Store`. **One host at a time:** never have a
project open on both machines. Before the folder syncs (and before opening a project on
the other host), run `python -m tools.research.ghidra_mcp stop --all` on the machine you
are leaving, wait for **Up to Date**, and only then start the servers on the other machine.
The folder is created paused on the Mac; resume it only while no Ghidra process is running.

## 5. Ghidra MCP

The former `artifacts/tools/ghidra-mcp/run-headless*.sh` scripts hard-coded macOS
paths. Use the cross-platform launcher instead:

```bash
python -m tools.research.ghidra_mcp env                 # resolve Ghidra/Java/jar/project
python -m tools.research.ghidra_mcp start --all       # 8089 headless, 8090 appFw, 8091 CP
python -m tools.research.ghidra_mcp start --port 8092  # a registry port picks its project
python -m tools.research.ghidra_mcp status --all
python -m tools.research.ghidra_mcp stop   --port 8089
```

The pid and log files live in `artifacts/.host-state/<platform>/`, so a hand-off never
carries a stale pid.

### MCP client config is generated, not synced

The MCP bridge executable path is host-specific (`A6400_GHIDRA_MCP_BRIDGE`, then `PATH`,
then `~/.local/bin`), so the per-harness config files cannot be a synced
byte-identical copy. The recipe lives in Git and a generator writes the right file for
the current host:

```bash
python -m tools.research.mcp_config show            # resolved mcpServers JSON
python -m tools.research.mcp_config show --format codex
python -m tools.research.mcp_config write            # .mcp.json, .cursor/, .vscode/
```

`scripts/bootstrap` runs `write` after provisioning. `write` produces all three
harness files:

| Harness | File | Top-level key |
| --- | --- | --- |
| Claude Code / Copilot workspace | `.mcp.json` | `mcpServers` |
| Cursor | `.cursor/mcp.json` | `mcpServers` |
| VS Code Copilot | `.vscode/mcp.json` | `servers` |

Codex (`~/.codex/config.toml`) and other harnesses read the same server table:
`python -m tools.research.mcp_config show --format codex` prints a ready-to-paste TOML
snippet. Every OS serves `ghidra` (8089), `ghidra-appfw` (8090) and `ghidra-cp` (8091) through
the local HTTP bridge, each pinned to its port and project. The generated files are ignored
by Git and Syncthing — regenerate them per device with `scripts/bootstrap`, do not copy
the absolute Mac/Windows paths across.

## 6. Hand-off checklist

Before leaving a machine:

1. Stop QEMU and the Ghidra MCP server (they write into the tree).
2. `python -m tools.research.host_check` — the last line must read `hand-off SAFE`.
3. Commit and push (`git add -A && git commit && git push`); this is the only way
   source changes reach the other device. Emulator code lives in a sibling clone of
   `AlphaPrism-dev/emulators` since the 2026-12-09 split
   ([layout](A6700_SESSION_SETUP.md#0-repository-layout-split-of-2026-12-09)): commit and push
   that clone too, and `git pull` both on the other machine. Syncthing carries neither.
4. Wait until Syncthing shows **Up to Date** on the device you are leaving (data only).

On the other machine, `git pull`, wait for **Up to Date**, then read the current state in
`docs/CURRENT_STATE.md` / `docs/INDEX.md` and start the Ghidra MCP server.

## 7. Troubleshooting

- **`*.sync-conflict-*` files appear** — two devices changed the same file between
  syncs. The most common cause on a fresh pair is **CRLF vs LF**: a Windows checkout
  created with `core.autocrlf=true` holds CRLF text, Syncthing sees every such file as
  different and copies both versions. Fix it once, on both devices:

  ```bash
  git config core.autocrlf false
  git config core.fileMode false
  git checkout --force -- .      # rewrite the working tree to the index bytes
  ```

  Then delete the `.sync-conflict-*` duplicates (compare with
  `git diff --ignore-cr-at-eol` first: line-ending-only conflicts show no content
  difference) and let Syncthing settle. Do this **before** the first large sync: an
  unnormalised Windows tree turns a 20 GB hand-off into a conflict storm.
- **Git says "index.lock exists"** — a device was mid-`git` during a hand-off. Remove
  `.git/index.lock` only after confirming no `git` process is running.
- **`a6700_env` reports a missing boot input** — that input is proprietary and not in
  Git. Transfer it through the Syncthing folder or recapture it; the check never
  fabricates one.
- **`ghidra_mcp env` cannot find Java** — set `JAVA_HOME` or `A6400_GHIDRA_MCP_JAVA`
  to a JDK at least as new as the Ghidra install's `application.java.min` (25 for 12.2), then re-run `scripts/bootstrap`.
- **Windows drives the WSL toolchain** — run `scripts/bootstrap.ps1` inside Windows and
  the repository commands through WSL where the Linux tool roots live; `project_paths`
  detects `WSL_DISTRO_NAME`.
