# ILCE-6700 (`sony-a6700`) session setup

Start-of-session checklist for work on the ILCE-6700 QEMU machine and its Ghidra project.
It covers environment checks, the shared Ghidra MCP server, probe conventions, where the
current state lives, and how parallel agents divide the work. Research results belong in
evidence records and the [qemu-a6700 map page](map/qemu-a6700.md), not here.
Every tool and its invocation: [A6700_TOOLS.md](A6700_TOOLS.md).

## 0. Repository layout (split of 2026-12-09)

The organisation split the former single repository into sibling repositories
([AlphaPrism-dev/workspace](https://github.com/AlphaPrism-dev/workspace) lists them in `repos.lock`;
no Git submodules). For ILCE-6700 work two of them matter:

| Repository | Owns | ILCE-6700 content |
| --- | --- | --- |
| [`AlphaPrism-dev/emulators`](https://github.com/AlphaPrism-dev/emulators) | QEMU machines, overlays, patches, plugins | `emulators/qemu-a6700/` (machine and CP sources, `patch_*.py`, `install_machine.sh`, `build_qemu.sh`, `tools/` plugins and panel, its `AGENTS.md`) |
| [`AlphaPrism-dev/prism-research`](https://github.com/AlphaPrism-dev/prism-research) (this repository) | reverse engineering, evidence, maps, research tools | `tools/research/a6700_*`, `tests/test_a6700_*`, `docs/a6700-cp/`, `docs/A6700_*.md`, `docs/evidence/`, `docs/map/`, the git-ignored `artifacts/a6700-boot/` |

The extraction kept the history and the `emulators/<machine>` prefix, so every
`emulators/qemu-a6700/...` path in an evidence record or map claim is still valid: read it relative to
the emulators checkout. The other split repositories (`prism-loader`, `prism-mods`, `devices`,
`prism-manager`, `look-lab`, `website`) hold no ILCE-6700 simulator code.

**Checkout.** Use the workspace layout on every host that builds or runs QEMU (WSL sees the same
folders under `/mnt/c`):

```text
AlphaPrism/                  # git clone https://github.com/AlphaPrism-dev/workspace.git AlphaPrism
  emulators/                 # git clone https://github.com/AlphaPrism-dev/emulators.git
  prism-research/            # this repository: a clone, or a link to an existing checkout
```

`workspace/bootstrap` creates it; `-LinkLocalResearch <existing checkout>` links an existing
checkout (Windows: directory junction) so its `venv/`, `artifacts/` and Syncthing folder stay where
they are.

**How the two sides find each other.** Nothing is copied between the repositories.

- Research side: `project_paths.emulators_location()` returns the emulator trees. Order: the host
  config key `emulators` (`ALPHAPRISM_EMULATORS`, or pinned in
  `artifacts/.host-state/<platform>/hostconfig.json`; a wrong value is an error), then a sibling
  clone `../emulators`, then the pre-split `emulators/` directory of this checkout. A linked
  checkout resolves to its real path, where no sibling exists, so pin the key there:
  `"emulators": "<path of the emulators checkout>"` (Windows and WSL each have their own file).
  Tests and `a6700_preflight` use the resolver; the preflight row `emulator sources` names the copy
  in use and warns when the pre-split copy is used or differs from the checkout.
- Emulator side: `build_qemu.sh` (plugin output) and `tools/a6700_panel.py` need the research
  checkout for `artifacts/` and `tools/research/`. Order: `PRISM_RESEARCH_ROOT`, the checkout that
  contains the emulator directory (pre-split), then a sibling named `prism-research` or
  `bionz-x-research`. No match is an error.

**Keeping the boundary.** While upstream `prism-research` still tracks `emulators/`, its
`emulators/qemu-a6700/` is a frozen pre-split copy that nothing builds or tests once the emulators
checkout is found. Hide it from the working tree so it cannot be edited or read by mistake; the
index keeps tracking it, so merges from upstream are unaffected:

```sh
git sparse-checkout init --no-cone
echo '/*' > .git/info/sparse-checkout
echo '!/emulators/qemu-a6700/' >> .git/info/sparse-checkout
git sparse-checkout reapply            # undo: git sparse-checkout disable
```

After that a tool that finds no emulators checkout fails on the missing path instead of silently
using old sources. Do not commit emulator code to this repository, and do not commit decompiled
output, firmware-derived data or evidence records to the emulators repository.

**Where a change goes.**

| Change | Repository |
| --- | --- |
| Machine model, device window, opt-in or default-on property, QEMU core patch, TCG plugin, panel | `emulators` |
| Runner, gate, snapshot ladder, analysis tool, hermetic test | `prism-research` |
| Evidence record, map claim, FINDINGS, INVENTORY, handoff | `prism-research` |

A change that spans both (for example a new machine property plus its runner option, test and
record) is two commits and two linked pull requests. Merge order: `emulators` first, then
`prism-research`, whose record cites the emulators commit that carries the code. Build identity is
unchanged: a run is a receipt for the QEMU binary it names, and `qemu binary vs sources` in the
preflight compares that binary with the sources of the copy in use.

**Tests.** A test that needs only the emulator directory (patch scripts on synthetic QEMU files,
source-contract checks, the panel) lives in the emulators repository under
`emulators/qemu-a6700/tests/` (`python -m unittest discover -s emulators/qemu-a6700/tests`). A test
that needs the research tools stays in `tests/` here. The few that compare research tables or
runners with the machine sources (`test_a6700_default_on`, `test_a6700_mtg_status`,
`test_a6700_vph_sync`, the window-coverage case of `test_cpmap_domains`) read them through the
resolver and skip when only the frozen pre-split copy is available, so run this suite in the
workspace layout after an emulator change and before either pull request. Decompiled output and raw
evidence never go to the emulators repository.

## 1. Checklist

1. Run the read-only preflight from the repository root:

   ```sh
   venv/bin/python -m tools.research.a6700_preflight          # --json for a machine-readable copy
   ```

   It prints a PASS/WARN/FAIL table and exits 1 on any FAIL. It checks the QEMU binary
   (`QBIN`) and whether `sony-a6700*.c` changed after it was built, the eMMC base and
   `Backup.bin` selected by `A6700_EMMC` / `A6700_BACKUP`, the other boot inputs, running
   `qemu-system-aarch64` processes (pid, elapsed time, run directory, gdb port, HMP/serial
   sockets), gdb ports 1234-1240, which project each Ghidra port 8089-8092 serves, free disk,
   the Python interpreter and modules, Java, and the newest analysis reports. Host RAM is not
   checked: it is never a reason to skip or limit a run. It starts, stops and modifies nothing.
   Ports are tested by a local bind, never a connect: opening a QEMU gdbstub connection
   pauses that guest.
2. A running QEMU in the table belongs to someone until shown otherwise. Kill a QEMU only
   if your own session started it. If an orphan blocks you, report its pid and run
   directory to the session owner instead.
3. Read the map first: `venv/bin/python -m tools.research.knowledge_map query <term>` and
   [map/qemu-a6700.md](map/qemu-a6700.md), then the newest handoff and reports (section 4).
4. Check the Ghidra MCP server state (section 2) before planning static work.
5. Changing the machine? Build your own QEMU tree, never the shared one (two `ninja` runs in
   one build directory corrupt it, and installing your sources overwrites another agent's):

   ```sh
   sh emulators/qemu-a6700/build_qemu.sh ~/qemu-a6700-build/qemu-11.1.4 ~/qemu-a6700-build/<id>
   QBIN=~/qemu-a6700-build/<id>/qemu-11.1.4/build/qemu-system-aarch64 venv/bin/python -m tools.research.a6700_run ...
   ```

   The first call clones the source tree (copy-on-write on APFS, no `build/`), installs the
   repository's machine sources into the clone and builds it; later calls rebuild
   incrementally. The script prints the `QBIN` to use.

The repository `venv/` exists on the macOS checkout (Homebrew Python 3.15.2, unicorn 2.1.4,
capstone 5.0.9, pyelftools); the preflight reports the interpreter it ran under. `capstone`
is needed by several disassembly helpers; a WARN for it is expected in any interpreter that
lacks it. Bare Homebrew `python3` (3.15.2) lacks `unicorn`, `capstone` and `pyelftools`, so
test modules that import them fail under it. Agents run focused modules only
(`venv/bin/python -m unittest discover -s tests -p 'test_a6700_*.py' -q`), never the full suite.

## 2. Ghidra MCP

Three shared headless GhidraMCP 7.1.0 servers run, one project each; a fourth is started on
demand. The table is `A6700_SERVERS` in `tools/research/ghidra_mcp.py`, the single source the
preflight, `a6700_env`, the manifest, the strmap builder and the MCP client config read.

| Port | Project (`~/ghidra-projects/`) | Programs | MCP server (Claude Code tool prefix) |
| --- | --- | --- | --- |
| 8089 | `a6700-headless.gpr` | 147: `/cp/cpapp-b.bin`, `im.elf`, kernel, 120 `.ko`, libraries | `ghidra` (`mcp__ghidra__*`) |
| 8090 | `a6700-appfw-full.gpr` | `/appFw.so`, fully analysed | `ghidra-appfw` (`mcp__ghidra-appfw__*`) |
| 8091 | `a6700-cp.gpr` | `/cpapp-b.bin` | `ghidra-cp` (`mcp__ghidra-cp__*`) |
| 8092 | `a6700-cp-loader.gpr` | AArch64 loaders (section 2.7), on demand | none; use HTTP |

```sh
venv/bin/python -m tools.research.ghidra_mcp status --all     # which project each port serves
venv/bin/python -m tools.research.ghidra_mcp start --all      # start the missing shared servers
venv/bin/python -m tools.research.ghidra_mcp start --port 8092  # a registry port picks its project
venv/bin/python -m tools.research.ghidra_mcp stop --port 8090   # only a server this host started
```

Pid and log files live in `artifacts/.host-state/<platform>/` (never synced). Each server also
listens on a unix socket `$TMPDIR/ghidra-mcp-$USER/ghidra-<pid>.sock`. Do not start a second
server against the same project; it is locked by the running one. Never stop a server other
agents are using.

### 2.1 Calling it

`venv/bin/python -m tools.research.mcp_config write` generates `.mcp.json` (device-local) with
one stdio bridge per shared port, each pinned by `GHIDRA_MCP_URL`, `GHIDRA_MCP_PIN_URL=1` and
`GHIDRA_MCP_PROJECT`. A pinned bridge never follows socket discovery to another instance, so
nobody needs `connect_instance`, which re-points every agent that shares the bridge; never call
it. In Claude Code the tools are deferred: load them with ToolSearch (for example
`select:mcp__ghidra-cp__list_open_programs` or the query `+ghidra-cp decompile`; tools of an
unloaded group appear after `load_tool_group`, section 2.2). In a Code Mode
harness (Codex) call them inside `execute` and discover them with `search`:

```js
const r = await search({ query: "decompile function", namespace: "ghidra" });
const p = await tools.ghidra.list_open_programs();
```

When more than one program is open, pass `program=` on every call; omitting it is an error.
Useful entry points: `list_instances`, `list_open_programs`, `list_project_files({folder:"/"})`,
`open_program`, `analysis_status`, `search_tools`, `check_tools`.

### 2.2 Tool groups

Only `function`, `listing` and `program` load by default. Load the others you need before
calling their tools:

```js
await tools.ghidra.list_tool_groups();
for (const g of ["xref", "symbol", "analysis", "datatype", "comment"])
  await tools.ghidra.load_tool_group({ group: g });
```

Available groups: `analysis`, `comment`, `datatype`, `decompile-tree`, `documentation`,
`emulation`, `function`, `getter`, `headless`, `listing`, `malware`, `program`, `project`,
`server`, `symbol`, `utility`, `xref`. Loading is server-wide, so another agent may already
have loaded them; `check_tools` tells you whether a tool is callable now.

### 2.3 Address conventions

| Program | Ghidra image base | Ghidra address |
| --- | --- | --- |
| `.so` / `.ko` (from `artifacts/a6700-boot/analysis/usr_full/`) | `0x100000` | ELF VA + `0x100000` |
| `im.elf` | `0x400000` | ELF VA (linked at `0x400000`) |
| `vmlinux.bin` | `0x0` | raw image offset; only ksymtab symbols are named |
| `vmlinux-kallsyms.elf` | `0xffffff8008080000` | kernel virtual address (matches `/proc/kallsyms`) |

Convert before comparing with `objdump`, gdb, guest `/proc/<pid>/maps` or report addresses,
and state which convention an address uses in every record. The canonical table, per-program
slides and drift check are in [A6700_ADDRESS_MAP.md](A6700_ADDRESS_MAP.md).

### 2.4 Programs and analysis state (2026-11-29)

The 2026-11-29 audit recorded 144 programs in the project; section 2.6 records 135 for the
shared server on the same date. The two counts are not reconciled, so re-count with the MCP
before quoting either. The named programs include `im.elf`, `bootin.elf`, `sen.elf`, `ulogio.elf`,
`vmlinux.bin`, `vmlinux-kallsyms.elf`, both `av-cam-a6700*.elf`, the standalone CP image
`/cp/cpapp-b.bin` (section 2.7), the libraries `appFw.so`,
`AdjChkConfig.so`, `libObj.so`, `libgpe.so`, `libIMDB.so`, `libmpr.so`, `libosal_uipc.so`,
and all 120 kernel modules from `usr_full/kmod`. Most other `/usr/lib` libraries are
**not** imported; check `list_project_files` before assuming one is missing from the
firmware.

Known analysis gaps (details and workarounds in section 2.6):

- `/appFw.so` (89 MB) is not auto-analysed in the shared project: about 1,948 functions.
  Use the fully analysed copy in `a6700-appfw-full.gpr`, or create the function at the
  address and cross-check callers with `llvm-objdump`.
- `vmlinux.bin` is a raw image with only ksymtab symbols; use `/vmlinux-kallsyms.elf`.

Do not run full auto-analysis of large programs (`appFw.so`, `vmlinux.bin`,
`av-cam*.elf`) in the shared instance: it blocks every other agent for a long time and
competes for the 4 GiB heap. Analyse a bounded address range, or use a separate project
(for example `~/ghidra-projects/a6700-appfw-full.gpr`) agreed with the session owner.

### 2.5 Importing a binary

Import from the extracted tree, not from `/tmp` copies, so the source path stays
stable:

```js
await tools.ghidra.import_file({
  file_path: "<repo>/artifacts/a6700-boot/analysis/usr_full/lib/<name>.so",  // absolute path
});
```

Keep the `0x100000` base for `.so`/`.ko` so addresses match the other programs. Check the
file was not already imported, and import only what your task needs.

### 2.6 Ghidra tooling status

Audited 2026-11-29 (GhidraMCP 7.1.0, Ghidra via Homebrew).

| Item | State | Use |
| --- | --- | --- |
| Shared server | `ghidra_mcp`, `-Xmx4g`, TCP 8089 + unix socket, project `a6700-headless` (147 programs in the 2026-12-01 manifest, section 2.9) | All agents; never restart it while others work |
| Tool groups | only `function`, `listing`, `program` load at server start | Load `xref`, `analysis`, `datatype`, `symbol`, `comment` first (section 2.2) |
| `/appFw.so` (shared) | not analysed, ~1,948 functions | Bounded work only; never `reanalyze` here (~29 min in the shared heap) |
| `~/ghidra-projects/a6700-appfw-full.gpr` | `/appFw.so` fully analysed: 93,477 functions, 469,560 symbols | Open it in a **second** server (below) for appFw xrefs/decompiles |
| `/vmlinux-kallsyms.elf` | ELF rebuilt by `vmlinux-to-elf` from `vmlinux.bin` (kernel `4.9.337-scel+`, base `0xffffff8008080000`): 41,265 kallsyms symbols, not auto-analysed | Use instead of `/vmlinux.bin` for kernel names; source and listing in `artifacts/a6700-boot/analysis/vmlinux-kallsyms.{elf,txt}` |
| Kernel modules | all 120 `usr_full/kmod/*.ko` imported and analysed (`compass.ko` is a 2 KiB stub with 0 functions) | Base `0x100000`; `.text` usually starts a little above the base (e.g. `dmm.ko` `.text` = `0x100028`) |
| Userland | `bootin.elf`, `sen.elf`, `ulogio.elf`, `AdjChkConfig.so` analysed; `libmpr.so` imported without analysis | Import other `/usr/lib` files on demand (section 2.5) |
| `/im.elf` | imported from a `/private/tmp` copy | Hash-check it against `usr_full/bin/im.elf` before citing; re-import from `usr_full` if they differ |

**The fully analysed appFw (8090).** Use the `ghidra-appfw` MCP server or plain HTTP. If it
is down, `ghidra_mcp start --port 8090` starts it with its registry project, program and 5 GiB
heap (log/pid in `artifacts/.host-state/<platform>/ghidra-mcp-8090.{log,pid}`):

```sh
curl -s http://127.0.0.1:8090/get_metadata        # function_count 93,477
curl -s 'http://127.0.0.1:8090/force_decompile?address=0x35c0a18'
curl -s 'http://127.0.0.1:8090/get_xrefs_to?address=0x35c0b6c'
curl -s 'http://127.0.0.1:8090/get_functions?function=0x35c0b6c'
```

Addresses in that server are appFw ELF VA + `0x100000` (for example the frame-loop setup
`0x190c144` is `0x1a0c144`, and `0x35c0a18` is the sync helper `0x34c0a18`). Never stop a
server by pattern (`pkill -f GhidraMCPHeadlessServer` matches all of them); use
`ghidra_mcp stop --port <port>`, and only for a server nobody else is using.

**Other host tools.** Run `bash scripts/bootstrap.sh` (macOS/Linux) or
`scripts/bootstrap.ps1` (Windows) once per device: it creates the repository `venv/`,
installs `requirements-tools.txt` and pins the host paths (see
[HOST_SWITCHING.md](HOST_SWITCHING.md)). `python -m tools.research.host_check` prints the
resolved interpreter and tool roots. The QEMU build venv
(`~/qemu-a6700-build/venv` on the reference host) has unicorn 2.1.4 and pyelftools. Its
capstone reports `capstone.__version__` 5.0.7, but pip metadata for capstone is 5.0.9 in both
this venv and `./venv`, matching the repository pin (`pyproject.toml`, `requirements.txt`).
So the 5.0.7 value is the binding's attribute, not a version drift. `vmlinux-to-elf` lives in its own venv under
`artifacts/tools/vmlinux-to-elf-venv`. `llvm-objdump`/`llvm-nm`/`llvm-readelf` are in
`/opt/homebrew/opt/llvm/bin` (not on `PATH`); `dtc` and `lldb` are available; there is no
`aarch64-linux-gnu-objdump` and no gdb, so use `tools/research/gdb_rsp.py` for the gdbstub.

### 2.7 CP firmware (`cpapp-b.bin`) and the swarm

The standalone CP image is imported in the shared project as `/cp/cpapp-b.bin`
(17,892,024 B, `ARM:LE:32:v7`, image base `0x00108000`, 48,731 functions, 179,263 symbols).
The image is flat ARM32 with a Thumb-2 body; **Ghidra address = file offset + `0x108000` =
runtime VA**, so the evidence and the QEMU guest use the same numbers as Ghidra.

Query it over plain HTTP on the shared server; this does not move the bridge's global
instance and is safe for parallel workers:

```sh
P='program=/cp/cpapp-b.bin'
curl -s "http://127.0.0.1:8089/get_metadata?$P"
curl -s "http://127.0.0.1:8089/get_functions?$P&function=0xC00FA8"
curl -s "http://127.0.0.1:8089/get_xrefs_to?$P&address=0x019D8070"
curl -s "http://127.0.0.1:8089/get_function_call_graph?$P&function=0xC00FA8&depth=2"
curl -s "http://127.0.0.1:8089/search_strings?$P&query=dmm_module"
```

Rules for the shared CP program:

- Read-only by default. Do not run program-wide auto-analysis, do not call
  `disassemble_bytes` on a Thumb range (E9217 records one such call at
  `0xC01B80..0xC01BE3` that put ARM instructions into Thumb code), and do not close a
  program another worker opened.
- `function=0x...` must be a real function entry. For an interior address use
  `get_xrefs_to`/`get_xrefs_from`, or disassemble the bytes with `capstone` (the QEMU build
  venv has 5.0.7).
- For byte-level strings, references and direct callers, use
  `venv/bin/python -m tools.research.cp_image_index artifacts/a6700-boot/cp-fw/cpapp-b.bin
  --base 0x108000 query ...` (strings/xref/callers/mmio). It is a raw pattern scan and
  labels every function as heuristic.
- The E9217 entry points are listed below; add a row only with a new evidence receipt.

| Address | Role in E9217 | Used by |
| --- | --- | --- |
| `0x00BFFA2E` | builds the `0x022A32E0` tables, calls the parser, loops over `0x50` records | `INIT1` |
| `0x00C00FA8` | unit-config parser: `0x50` blocks + `0x14` records via `GetConfigData` | `FUN_00BFFA2E` |
| `0x00591F04` | `dmm_module_GetConfigData`: resource id -> 64-bit address -> window map -> copy | parser thunk |
| `0x00BCCEDA` | 24-bit resource-id lookup (type 8), returns the two words of the entry | `GetConfigData` |
| `0x00CD0960` | four 8-word window records (segments `0x5`, `0x8`, `0xFE000000`, `0xFE800000`) | `GetConfigData` |
| `0x00C02BEE` | installs the device-registry table; writer of `0x019D8070` at `+0x76` | after a successful parse |
| `0x00C02C6E` | reads the installed registry (`ldr r0,[0x019D8070]`) | `INIT1` |
| `0x00C01540` | OSAL queue request `0x8F0139`/`0x8F013A` in the same init path | `INIT1` |

`DmmCfg.bin` in the same directory is the matching stream, not just a look-alike: it has a
`0x50` block, eleven `0x14` records, a `-1` terminator at file `0x12C`, a sentinel `0x50`
block at `0x140`, then the second table. `venv/bin/python -m tools.research.cp_unit_config check
artifacts/a6700-boot/cp-fw/DmmCfg.bin` validates the whole stream (E9218). The stock loader's
placement at `0x09A08E00` and its choice of the map-B record are still open (F14).

**AArch64 loader project.** The skipped loader stage is AArch64, not ARM. A separate
project holds the three raw AArch64 images imported with `AARCH64:LE:64:v8A` (not the ARM
language):

| Project | Program | Ghidra base | Functions |
| --- | --- | --- | ---: |
| `~/ghidra-projects/a6700-cp-loader.gpr` | `/loader_spi.bin` | `0x0` (file offset) | 156 |
| `~/ghidra-projects/a6700-cp-loader.gpr` | `/mini_ldr.bin` | `0x0` (file offset) | 83 |
| `~/ghidra-projects/a6700-cp-loader.gpr` | `/DGU.bin_` | `0x0` (file offset; runtime base `0xFE040800`) | 33 |

It is served on `http://127.0.0.1:8092` by
`python -m tools.research.ghidra_mcp start --port 8092 --project
~/ghidra-projects/a6700-cp-loader.gpr --program loader_spi.bin`; pass
`program=/mini_ldr.bin` or `program=/DGU.bin_` on a call to switch. `MIS.bin` is a data
container (`MIS_HEAD`), not code, and is not imported. If you create another raw import,
use `-processor AARCH64:LE:64:v8A -loader BinaryLoader`; never import these files as
`ARM:LE:32:*`.

### 2.8 Host notes: macOS, Linux and Windows

**macOS (Homebrew).** Checked 2026-12-01 on this checkout. The paths are the Homebrew defaults in
[HOST_SWITCHING.md](HOST_SWITCHING.md).

- **Ghidra:** Homebrew `ghidra` 12.2 (`/opt/homebrew/opt/ghidra` links to
  `Cellar/ghidra/12.2`); `GHIDRA_HOME` is `/opt/homebrew/opt/ghidra/libexec`. Ghidra 12.2
  declares `application.java.min=25`.
- **analyzeHeadless:** `/opt/homebrew/opt/ghidra/libexec/support/analyzeHeadless`. It is not
  on `PATH`; call it by full path.
- **Java:** the system `java` is OpenJDK 17.0.21 and is too old. The launcher takes the newest
  Homebrew JDK first (`/opt/homebrew/opt/openjdk`, 27.0.1 on 2026-12-01), which satisfies the
  minimum. The minimum is read from `<ghidra_home>/Ghidra/application.properties`
  (`application.java.min=25` for Ghidra 12.2). To pin another JDK, set `A6400_GHIDRA_MCP_JAVA`;
  Homebrew `openjdk@25` also works.
- **Processor:** import Ghidra programs for the A6700 Linux AArch64 binaries with
  `AARCH64:LE:64:v8A` (generic ARMv8.5-A). Not `AARCH64:LE:64:AppleSilicon`, which adds Apple AMX
  extensions and the Apple compiler spec. This is the default of `headless-import` (E9318).
- **Headless import:** `ghidra_mcp headless-import --run` was verified on a copied library
  (E9318): it creates the project directory, refuses a duplicate program name unless
  `--overwrite` is given, and returns 1 on `Import failed` even though analyzeHeadless exits 0.
- **LLVM:** `llvm-objdump`, `llvm-nm` and `llvm-readelf` are in `/opt/homebrew/opt/llvm/bin`
  (not on `PATH`).
- **gdb:** not installed. Use `tools/research/gdb_rsp.py` for the QEMU gdbstub.
- **Not used for A6700:** REA and `tools.research.rea_wsl_batch` (dropped), and the
  `symbol_index` Tier-2 daemon (Linux/WSL paths, a6400 bodies). Use the Ghidra servers, the
  strmaps and `a6700_disasm` (section 2.10) instead.
- **Ghidra jar output:** no `buildGhidraJar` target exists in the working tree (searched
  2026-12-01). An uncommitted `.gitignore` entry describes `/ghidra.jar` as build output copied
  to the repository root; no tool in the tree writes it. The MCP jar builds to
  `artifacts/tools/ghidra-mcp/src/target/GhidraMCP-7.1.0.jar`. Keep build output out of the
  repository root.

**Linux (native, no WSL).** `bash scripts/bootstrap.sh` creates `venv/` and pins the defaults
from `project_paths` (`~/ghidra_12.2_PUBLIC`, `~/sony-a6400-qemu-11.1.3`). Ghidra 12.2 declares
`application.java.min=25`: install a full JDK 25 (for example the `openjdk-25-jdk` package) and
set `JAVA_HOME`. The launcher tries `A6400_GHIDRA_MCP_JAVA`, `JAVA_HOME`, `JAVA`, `java` on
`PATH`, then the newest JDK under `/usr/lib/jvm`. `host_check` and `a6700_preflight` list
processes with `ps` (install procps if it is missing). `analyzeHeadless` is
`<ghidra_home>/support/analyzeHeadless`.

**Windows (native, PowerShell).** Run `scripts\bootstrap.ps1`; the interpreter is
`venv\Scripts\python.exe`. Windows has no default `GHIDRA_HOME`, so set it to the Ghidra folder
(the launcher calls `support\analyzeHeadless.bat`). Java comes from `JAVA_HOME`, or from a JDK
under `%ProgramFiles%\Java`, `Eclipse Adoptium` or `Microsoft` as a fallback. `ghidra_mcp stop`
terminates the process without a graceful shutdown; liveness uses `tasklist` and process
listing uses PowerShell CIM.

**Windows + WSL split (checked 2026-12-02, [E9478](evidence/9478-a6700-windows-wsl-host-bring-up-cross-host-cold-boot-identity.md)).** Ghidra and the MCP servers run Windows-native. The QEMU build and all a6700 runners run in WSL, with `A6400_VENV` and `A6400_QEMU_BUILD` exported in `~/.profile`. Ladder and pair rungs are per binary and shared through Syncthing, so on a second host create host-suffixed ladders (for example `ap-boot-winwsl`) instead of rebuilding the shared ones. A cold G7 run on the WSL-built binary matched the macOS identity (E9478).

### 2.9 Ghidra program manifest

`python -m tools.research.a6700_ghidra_manifest` lists every program on the running shared
servers (8089 `a6700-headless`, 8090 `a6700-appfw-full`, 8091 `a6700-cp`) by project and folder.
It writes a new file to `artifacts/a6700-boot/analysis/ghidra-manifest/<UTC timestamp>.json`
and never overwrites one. It calls three read-only endpoints (`get_project_info`,
`list_open_programs`, `list_project_files`) and never `get_metadata`, which opens a program on
first use. Language and image base appear only for programs already open; every other program
gets null metadata and `needs_open: true`. Each row also says whether a strmap exists for the program
under `artifacts/a6700-boot/analysis/strmap/`, matched by the project and path in the strmap's meta
(`match: "meta"`) or, for older files without meta, by bare name (`match: "name"`). Each row also
carries an `analysis` record: the live `function_count` when the program is open, the state a strmap
recorded at build time when it is closed, and `unknown` otherwise (the manifest never opens a program).

Strmaps for the shared programs are built by `python -m tools.research.a6700_string_index build --port
<8089|8090|8091> --program <path>` (E9319): `ghidra__<project>__<path>.sqlite` with defined strings,
function starts and Ghidra references, read through GET endpoints under a change-token guard, with the
program's identity and input SHA-256 in `meta`. A closed program is opened with analysis off only
with `--open`, and it is closed with `save=false` only when this tool opened it; `--analyze` runs
auto-analysis only on such a copy. `python -m tools.research.a6700_dump_index build` indexes the
`cp-f382/ghidra` decompile dumps by address and records which strmaps start a function there.

Options: `--stdout` prints the JSON, `--port` overrides the servers, and `--offline <manifest>`
rebuilds from the saved `raw` listings with no network. With no server answering it exits 2 and
writes nothing; a server that answers with an error or is missing is recorded as such and the
exit code is 1. The 2026-12-01 run reported 147 files on `a6700-headless` and walked 147 (143 in
the root, one in each of `/cp`, `/e9301-cortex`, `/e9308-thumb`, `/e9309-thumb`). The 144 and 135
figures in sections 2.4 and 2.6 are 2026-11-29 numbers that this listing does not reproduce.

### 2.10 Strmap-first workflow

The strmaps (SQLite string-to-function maps under `artifacts/a6700-boot/analysis/strmap/`) answer
string and reference questions in milliseconds without a Ghidra server. Use them first for
string lookups and sender hunting; use Ghidra for decompiles and renames.

**The SQLite files are local-only.** `artifacts/` is gitignored, so a checkout has no strmaps
until they are rebuilt on that machine. Only the builders and this query tool are tracked. Rebuild
per machine with the recipe below; never copy the `.sqlite` files between hosts as evidence.

| Question | Use | Why |
| --- | --- | --- |
| Which programs contain this string, and which functions reference it? | `a6700_strmap search` | Indexed string table and refs, every hit labelled by program identity |
| What strings does this function reference? | `a6700_strmap func` | Reads `refs` by function start; no server call |
| Which functions reference the string at this address? | `a6700_strmap refs` | Reverse lookup, same tables |
| What is the decompile of this function? | Ghidra MCP `decompile` on the program's port | Only Ghidra decompiles |
| Who calls this function, or what does it call (BL/B, depth N)? | `a6700_strmap callers` / `callees` | Reads the call-graph side-car next to the strmap (section 2.10 below); each hit has a disasm command |
| What is at this file or Ghidra address? | `a6700_disasm disasm` (`--arch arm` for `/cp/cpapp-b.bin`, which is ARM code with some Thumb functions mixed in; `--arch thumb` only for the `/e9309-thumb/` copy; `arm64` for AppFw) | Byte-level, read-only; the ARM/Thumb mode per function must come from Ghidra |

Query (run from the repository root; `venv/bin/python` on macOS and Linux, `venv\Scripts\python.exe`
on Windows):

```sh
venv/bin/python -m tools.research.a6700_strmap programs                     # identities, counts, warnings
venv/bin/python -m tools.research.a6700_strmap search "CamCore: Spinlock end ERROR" --limit 10
venv/bin/python -m tools.research.a6700_strmap search "^dmm_module_" --regex --program a6700-cp:/cpapp-b.bin
venv/bin/python -m tools.research.a6700_strmap func FUN_00264530 --program a6700-cp:/cpapp-b.bin
venv/bin/python -m tools.research.a6700_strmap refs 0x2645f4 --program a6700-cp:/cpapp-b.bin
venv/bin/python -m tools.research.a6700_strmap export --json "Sugilite" > hits.json   # for agents
venv/bin/python -m tools.research.a6700_strmap callers FUN_036015a4 --program a6700-appfw-full:/appFw.so --depth 3
venv/bin/python -m tools.research.a6700_strmap callees FUN_03599144 --program a6700-appfw-full:/appFw.so --compact
```

**Call graph (`callers` / `callees`).** The strmap stores function starts and string references only.
A call graph is a side-car `<strmap>.calls.sqlite` next to each `ghidra__*.sqlite` (`tools.research.a6700_calls`,
local-only like the strmaps). The strmap is never rewritten; a strmap without a side-car still answers its
string queries and `callers`/`callees` say `no call graph in this strmap, rebuild or use a6700_disasm xrefs`.
A side-car is refused when its recorded strmap build time differs from the strmap (rebuild it).

- `callers <name|0xstart>`: every direct call (`bl`, `blx imm`, and for the Ghidra method also
  computed refs) whose target is the function, with the caller, the site, the placement in Ghidra and
  file-offset space, a runnable `a6700_disasm disasm` command at the site, and the number of indirect
  sites in the program.
- `callees <name|0xstart>`: the same edges from the function's side, with the callee name and whether the
  target is a function start.
- `--depth N` (1 to 5, default 1) walks breadth-first, `--limit` (default 60) bounds the edges, `--compact`
  prints one line per edge. Without `--program`, every strmap with a side-car that has the name answers.

Methods (recorded in each side-car's `meta`, `method_source`):

| Program | Method | Rows (this machine) | Check against Ghidra bodies (200 seeded functions, seed 1) |
| --- | --- | --- | --- |
| `a6700-appfw-full:/appFw.so` (AArch64) | `capstone` offline linear sweep of the executable sections; caller = nearest preceding start in the section | 1,139,043 `call`, 181,628 `branch`, 27,077 indirect sites; 44.6 s; 0 undecodable steps | 0 Ghidra call sites to starts missing; 162 attributed sites that Ghidra's body does not own (attribution limit) |
| `a6700-headless:/cp/cpapp-b.bin` (ARM image, mixed ARM and Thumb) | `ghidra-xrefs`: batched read-only `get_xrefs_to` on every function start | 211,750 edges (`call`, `branch`, `data`); 12.0 s; 27,518 references with no containing function | 0 missing; 39 attributed sites Ghidra's body does not own |

The CP image cannot be swept offline: its function starts mix 4-byte ARM and 2-byte Thumb code, so one
Capstone mode gives 0 of 20 functions agreeing with Ghidra (a failed first attempt, not kept). Rebuild the
side-cars with the builders below; the sweep needs the image bytes (`--binary`, SHA-256 checked against the
strmap), the Ghidra method needs the program open on its port (`build-ghidra` never opens programs).

```sh
venv/bin/python -m tools.research.a6700_calls build --strmap artifacts/a6700-boot/analysis/strmap/ghidra__a6700-appfw-full__appFw.so.sqlite --binary artifacts/a6700-boot/analysis/usr_full/lib/appFw.so --arch arm64
venv/bin/python -m tools.research.a6700_calls build-ghidra --strmap artifacts/a6700-boot/analysis/strmap/ghidra__a6700-headless__cp__cpapp-b.bin.sqlite --port 8089 --program /cp/cpapp-b.bin
venv/bin/python -m tools.research.a6700_calls summary --strmap <strmap>          # counts, method, limits
venv/bin/python -m tools.research.a6700_calls sample --strmap <strmap> --port 8090 --program /appFw.so --n 200 --seed 1
```

Add `--replace` to rebuild a side-car (the builders refuse to overwrite one; the strmap is never touched).
`sample` compares a seeded random set of functions with Ghidra's `disassemble_function` bodies, counting
only Ghidra call sites before the next start (the side-car's own attribution rule).

**Data references and vtables (ELF strmaps, E9335).** `build` on an ELF also reads `.rela.dyn` (offline,
no decoding) and adds two tables: `relocs` (every `R_AARCH64_RELATIVE` and `ABS64` slot, with the target
or the imported symbol) and `vtables` (address point, typeinfo, class name, entry count). A relocated
pointer to a function start is a `data-ref` edge in `calls` (caller NULL, mnemonic `R_AARCH64_RELATIVE`).
`callers` prints such a hit as `via pointer table slot 0x...` with the table (`vtable of <class>` or
`pointer run`), its index and the neighbours within six slots, with names and imports. A Ghidra CP side-car
has no relocation table; its `data` edges are unchanged.

- `sample-data --strmap <strmap> --port 8090 --program /appFw.so --n 100 --seed 1 --extra 0x3548814 --extra 0x354d984`:
  compares data-ref slots with Ghidra `DATA` xrefs (read-only GET) on a sample plus the extras.
- Rebuild appFw (E9335, 31 s): `build --strmap <appFw strmap> --binary artifacts/firmware/a6700-2.00/rootfs15/lib/appFw.so --arch arm64 --replace`
  (the SHA-256 must equal the strmap's; the rootfs copy and `artifacts/a6700-boot/analysis/usr_full/lib/appFw.so` share it).
- Limits: ADRP+ADD address computations are not data-ref edges (Ghidra `get_xrefs_to` still shows them, e.g.
  a constructor storing a vptr); a vtable run stops at a data pointer, a typeinfo vptr or a gap (a pure-virtual
  import is kept as an entry); typeinfo detection needs a `_ZTVN10__cxxabiv1*` vptr and a printable name.

**Sender-hunting with the call graph (string to function to callers to disasm).**
1. `a6700_strmap search "<text>" --program <label>` gives the string, and `a6700_strmap refs 0x<string>` the
   function that references it.
2. `a6700_strmap callers FUN_<function> --program <label> --depth 3 --compact` walks up the callers. Each
   hit prints its `disasm:` command; run it to see the call site and the argument setup.
3. At each caller, `a6700_strmap callees FUN_<caller> --program <label> --compact` shows the sibling calls
   that build the message.
4. If `callers` returns nothing, do not conclude there is no caller (H24). Query Ghidra
   `get_xrefs_to <start>` on the program's port: a `DATA` reference is a pointer-table entry (a dispatch
   table), which no direct-call graph can show.

Worked example (appFw, `callers --depth 3`; agrees with the F12 records E9327 and E9328):
`FUN_036015a4` (0x4084 sender) <- `FUN_03599144` (site 0x359916c) <- `FUN_03548814` (site 0x3548834) and
`FUN_0358f2e8` (site 0x358f300) <- `FUN_0358f30c` (site 0x358f454). `FUN_0360151c` (0x40fb sender) <-
`FUN_03599184` (site 0x35991ac) <- `FUN_0354d984` (site 0x354d9a0). `FUN_03548814` and `FUN_0354d984` have no
direct caller: Ghidra's only reference to each is a `DATA` reference (0x4f3d770 and 0x4f3e670, function-pointer
tables), so the walk ends there by design.

Limits of the call graph: indirect calls (`blr`, `br`, `blx reg`, `bx` other than `lr`, `tbb`/`tbh`) and
function pointers (vtables, dispatch tables, literal-pool or ADRP+ADD addresses taken as data) are not edges;
the Capstone method attributes a site to the nearest preceding start, which can be wrong at a body boundary
Ghidra drew differently; the Ghidra method records only edges whose target is a function start and does not
enumerate indirect sites; conditional branches are not edges. Zero edges is not proof of no call (H24).

Add `--compact` (before or after the subcommand) for one line per hit. Every hit names its program
by label (`<project>:<program path>` for Ghidra strmaps, `legacy:<input path>` for the older
`string_xref_index` files), prints where the address sits in Ghidra, file-offset and ELF-VA space when
`a6700_address_map` has the program for the same project and image base or the same executable bytes,
and gives one runnable `a6700_disasm` command at the referencing function. A bare name that matches
more than one strmap (the three `cpapp-b.bin` copies, or `appFw.so` in Ghidra and legacy form) is
refused with the list of labels; pass the full label. The tool opens every file read-only and writes
nothing. A missing strmap directory exits 2 and prints the rebuild pointer.

Limits: a zero-reference string is not proof of no reference (H24). A Ghidra strmap stores the
function starts Ghidra reported, so a function that Ghidra did not create is absent. The legacy
`string_xref_index` files are ELF-VA only and do not record a project. The address map is applied
by identity (same project and base, or same bytes), never by name alone.

**Sender-hunting recipe (immediate-to-function).** Use it when a value written by a caller, such as a
`movw`/`movs` immediate, is the only handle.

1. Byte-scan the executable for the immediate encoding. The scan is an operator step and is not part
   of the strmap tools; record each match as a file offset.
2. Convert each offset to Ghidra space: `venv/bin/python -m tools.research.a6700_address_map convert
   --program cpapp-b.bin --from file-offset --value 0x<offset>`.
3. Disassemble around it: `venv/bin/python -m tools.research.a6700_disasm disasm
   artifacts/a6700-boot/cp-fw/cpapp-b.bin --space ghidra --arch arm --addr 0x<ghidra> --count 16` (a Thumb function needs `--arch thumb`; check its mode in Ghidra first).
4. Name the containing function and the strings it references: `a6700_strmap func 0x<function start>
   --program a6700-cp:/cpapp-b.bin`. Use `search` for the strings you already know.
5. Find the callers with `a6700_strmap callers FUN_<start> --program <label> --depth 3 --compact`. It
   reads the call-graph side-car (below). If the answer is zero edges, check Ghidra `get_xrefs_to` on the
   function start for `DATA` references: a function reached only through a pointer table has no direct
   caller in any call graph (see the worked example below).

**Rebuild all strmaps on this machine.** Do this only with the shared servers running and after
coordinating with other agents (section 5). The Ghidra builder never overwrites a file; it refuses.
The legacy builder replaces its own outputs.

```sh
venv/bin/python -m tools.research.ghidra_mcp start --all                    # shared servers 8089/8090/8091
venv/bin/python -m tools.research.a6700_ghidra_manifest --stdout             # list the programs (writes nothing)
# one build per program, read-only GETs; --open only for a closed program (analysis off):
venv/bin/python -m tools.research.a6700_string_index build --port 8089 --program /cp/cpapp-b.bin
venv/bin/python -m tools.research.a6700_string_index build --port 8091 --program /cpapp-b.bin
venv/bin/python -m tools.research.a6700_string_index build --port 8090 --program /appFw.so
venv/bin/python -m tools.research.a6700_string_index summary
# legacy string_xref_index strmaps for the usr_full modules (no project; ELF VA):
venv/bin/python -m tools.research.string_xref_index build --root artifacts/a6700-boot/analysis/usr_full \
    --out artifacts/a6700-boot/analysis/strmap
venv/bin/python -m tools.research.a6700_strmap programs                     # verify: identities and warnings
```

Use the manifest's program list for the full set; the 8089 headless project holds about 147 files,
most of them kernel modules. `--analyze` is for a raw copy this tool opened and is never used on a
program another agent has analysed. The dump index (`a6700_dump_index build`) reads the strmaps, so
rebuild it after them.

## 3. Probe conventions

### 3.0 Run controller mode (default; acceptance E9399, snapshots E9396, rules in `docs/a6700-cp/FINDINGS.md` section (e))

The former run-termination plan file was removed by the owner after implementation. Its phases are now documented by
[E9399](evidence/9399-a6700-runctl-p0-p2-acceptance-determinism-and-plugin-icount-fix.md) (P0-P2 acceptance),
[E9396](evidence/9396-a6700-ap-savevm-loadvm-identity-snapshot-ladder-and-auto-start.md) (P4 snapshots, implementation log in
its section 9), [E9393](evidence/9393-a6700-m1-lockstep-boundary-overshoot-idle-warp-and-lost-wakeup-stall.md) (P3 lockstep
boundary) and [FINDINGS.md section (e)](a6700-cp/FINDINGS.md#e-tooling-and-process-rules-in-force).

`a6700_run` and `a6700_cp_run` end a run on a guest-time event decided inside QEMU
(`hw/arm/a6700-runctl.h`), not on host time. The runner passes `runctl=on,...`, always opens QMP
(reads of `runctl-verdict` only, never HMP sampling), waits on the QMP `STOP` event or the process
exit, resolves the verdict (`tools/research/a6700_verdict.py`), writes `summary.json` v2 and ends
QEMU (QMP `quit`, then the process tree). The process exit code is the verdict code.

| Verdict | Exit | Meaning |
|---|---|---|
| `reached` | 0 | a `--until` target event fired (PC gate, `content-frame`, `uart-stop`, ...) |
| `idle` | 10 | all vCPUs idle in WFI, no progress event, under the instruction threshold for `--idle` guest s |
| `budget` | 11 | `--budget` guest s used up (WFE/busy-poll spins end here, with `hot_pcs`) |
| `fault` | 20 | a `--fault-on`/`stop=fault` gate or `--fail-on-uart` marker fired |
| `refused` | 30 | the model refused an access (CP `cp-unmapped`, `ospi-refuse`) |
| `guard` | 40 | host guard (`--max-wall`, log cap): an invalid run, never a guest result |
| `error` | 2 | tool or QEMU failure, or QEMU exited without a verdict |

Flags (both runners): `--budget GUEST_S`, `--idle GUEST_S` (machine default 5, 0 = off),
`--idle-max-insns N` (default 50M per window, tuning value), `--until EVENT[,EVENT]` (repeatable),
`--fault-on GATE[,GATE]`, `--gates FILE` (= `--pc-gates`; a gate named in `--until` gets
`stop=target`, one in `--fault-on` gets `stop=fault`, written to `<rundir>/gates.effective.txt`;
`stop=` tokens already in the file also work, and `stop=target` gate names are added to the
controller's `until` list automatically), `--pc-gate-plugin PATH`, `--stop-on-uart TEXT` /
`--fail-on-uart TEXT` (literal text matched by the in-machine UART tee, `.` is literal, regex syntax is
refused; `uart-stop` is added to the until list). `--max-wall`/`--timeout` is only the host guard
(runctl default: AP 1800 s, CP 600 s; legacy: 120 s / 20 s). The CP runs under `-icount
shift=1,sleep=off` by default (`--no-icount` opts out). `--legacy` restores v1 exactly (host-time monitor,
`--stall-after`, `--stall-kill`, CP HMP stalled sampler, exit code 0); `--stall-after`, `--stall-kill`,
`--hmp-sample`, `--dump-klog` and `--snapshot-at/--load-snapshot` are refused in runctl mode. `--qmp`,
`--cp-link`, `--timebase-quantum-ns`, and the snapshot flags imply `--legacy` (the link harness owns
QMP; harness integration is P3) unless `--runctl` forces the controller.

`summary.json` v2 keeps every v1 key (`verdict` now holds the v2 name in runctl mode, `exit_status`,
`verdict_reason`) and adds `schema_version`, `mode` (`runctl`|`legacy`), `run_verdict`
(`name`, `exit_code`, `event {name, kind, guest_ns, icount, vcpu, pc}`, `end_guest_ns`, `wait_pcs`,
`hot_pcs`), `runctl` (events, idle windows) and `runctl_config`; with `--gates` the `pc_gates` block
records the plugin path and SHA-256. Repeatability is judged on verdict name, event name, `guest_ns`
and `icount` (`a6700_verdict.same_result`). Plugins are built per QEMU build:
`build_qemu.sh` writes `artifacts/a6700-boot/plugins/<build-id>/` (the private dir name, or `shared`)
and the runners look next to the build of `QBIN`. Example:

```
QBIN=~/qemu-a6700-build/rc3/qemu-10.0.0/build/qemu-system-aarch64 \
  venv/bin/python -m tools.research.a6700_cp_run <new-rundir> --idle 5 --budget 120 ...   # exit 10 on idle
```

### 3.1 Early-exit gates for `a6700_run` (legacy mode, `--legacy`)

Do not give a QEMU run a large timeout as its end condition. In `--legacy` mode `a6700_run` ends at
a host-time gate (superseded by 3.0; `stall`/`head-freeze` are never a stop claim) and
records the verdict as `verdict` and `verdict_reason` in `summary.json` and `summary.txt`:

| Flag | Verdict | Meaning |
|---|---|---|
| `--stop-on-uart REGEX` | `success-marker` | a matching `uart0.log` line ends the run |
| `--fail-on-uart REGEX` | `fail-marker` | repeatable; a matching line ends the run (no default patterns) |
| `--stall-after S` | `stall` | no new uart bytes for S seconds (off by default) |
| `--stall-kill` | `head-freeze` | a gate-table milestone missed its guest-time deadline |
| `--max-wall S` | `max-wall` | backstop, default 120 s (`--timeout` is the old name) |
| (log size) | `log-cap` | `uart0.log` or `run.out` above 64 MiB |
| (QEMU exits) | `exited` | QEMU stopped on its own; the status is in the reason |

The gates read only `uart0.log`, `run.out` and the process state, so they are observer-free.
QEMU's process tree is terminated (TERM, then KILL after 5 s). Use a gate and a small
`--max-wall` in place of a large `--timeout`. Example:

```
python -m tools.research.a6700_run <new-rundir> --machine-opts ... \
  --stop-on-uart '<success regex>' --fail-on-uart 'Kernel panic|Oops:' --stall-after 120 --max-wall 300
```

The stall window must match the phase. On the E9334 configuration, `--stall-after 20` stopped at
guest t=15.44 s (20.2 s wall with no bytes, `e9343-stall-gate-01`). The same configuration with
`--stall-after 120` ran on to `[UDTR_MEDIA] end` (454 lines) and then stopped 120 s later
(`e9343-stall-gate-02`). Use 120 s or more for kernel boots and treat 20-30 s as too short.

- **Observer-free first (E9211).** A claim that execution stops or blocks at a point
  needs one run without gdbstub or single-stepping, made with
  `venv/bin/python -m tools.research.a6700_run <new-rundir> --machine-opts ...`, before it is
  recorded. gdb probes perturb the guest. `artifacts/a6700-boot/analysis/hwtimer_probe.py`
  is untrusted for stop claims; use `tools/research/gdb_rsp.py`.
- **gdb only on a free port.** Do not hardcode `-s` or port 1234; an orphaned QEMU keeps the
  port busy and the next probe fails with "Address already in use". Use:

  ```python
  from tools.research.a6700_preflight import free_gdb_port, gdb_args
  from tools.research.gdb_rsp import Rsp
  port = free_gdb_port()
  cmd += gdb_args(port) + ["-S"]          # -gdb tcp:127.0.0.1:<port>
  rsp = Rsp.connect("127.0.0.1", port)
  ```

  If QEMU still reports the port in use (race with another agent), treat the start as
  failed and pick again; do not connect to a port you did not open.
- **New run directory per probe**, with a fresh qcow2 overlay on the raw eMMC base. Never
  boot the base image or reuse an overlay. `a6700_run` enforces both; ad-hoc scripts must
  do the same (`a6700_run.make_overlay_cmd`, `a6700_run.build_qemu_cmd`).
- **Always kill your own QEMU in `finally`.** Start it with `a6700_run._detach_kwargs()` and
  end it with `a6700_run.terminate_tree(proc)` (TERM, then KILL; `taskkill /T` on Windows);
  never kill by name or by pattern. Stop a runner (`a6700_run`, `a6700_cp_run`) with SIGTERM,
  not SIGKILL: QEMU sits in its own process group, and only a TERMed runner stops it.
- Keep a hard wall timeout, record the exact command, QEMU SHA-256 and machine options
  (`a6700_run` writes `summary.json`), and preserve failed runs.
- Delete logs above 50 MB unless needed (`a6700_run` does this unless `--keep-big-logs`).
- **Event-driven, not sleep-driven.** The idle guest uses only a few percent of host CPU,
  so fixed waits waste time. Trigger on a UART marker, a breakpoint hit, or host-side
  quiescence of the QEMU process, never on a guessed duration.
- **Guest reads that are not safe** (observed 2026-11-29, `run-dmm-state-*`):
  - `cat /proc/osal/minfo` oopses the guest kernel in `vpool_dump` [osal_uipc]; never read it.
  - `/proc/udm/dmm_global_que` dequeues and frees a pending message when read; never
    read it. Do not write `/proc/udm/dmm_log`. `dmm_local_que`, `dmm_timer`, `dmm_units`,
    `dmm_info` and `dmm_log` (read) are safe.
  - Guest `/tmp` writes (vfat on `nflasha10`) did not reach the overlay; return data
    over the console, not through guest files.
- **Drain every console socket you open.** A driver that connects to the `-chardev socket`
  console and only `sendall()`s (reading `uart0.log` instead) freezes the whole machine
  after 8,192 bytes of guest output: the macOS AF_UNIX receive buffer
  (`net.local.stream.recvspace`) fills, and QEMU's `qemu_chr_fe_write_all` retries
  `EAGAIN` with `g_usleep(100)` on the vCPU thread while holding the main lock
  (`uart-wedge.md`, 3/3 reproduced; a draining client ran 600 commands / 4.9 MB without a
  wedge). This is a probe bug, not a PL011 model bug. Start a drain thread right after
  `connect()`:

  ```python
  threading.Thread(target=lambda s: [None for _ in iter(lambda: s.recv(65536), b"")],
                   args=(sock,), daemon=True).start()
  ```

  `a6700_run` uses `-serial file:` and cannot hit this buffer limit; note that one ad-hoc
  `-serial file:` boot (`run-appfw-stopdump-2`) stalled at ~5.4 s guest time with an
  idle vCPU polling in `emmc.ko`, which is not yet explained. Earlier conclusions that blamed the
  guest console, the uipc table lock or "output after ~50 s" for a stall
  (`run-dmm-state-1/-3`, `uipc-dump-stall.md`) are superseded by this cause.
- **gdb single-stepping** over frequently hit breakpoints starved eMMC interrupts until
  `va_emmc_reset` panicked (`run-dmm-bp-3`). Prefer one stop with memory reads over many
  step-over breakpoints. `run-dmm-bp-2` (gdbstub, stop at 2,972 bytes, ~100 % CPU) is a
  separate, unreproduced event.
- **Do not drive the CP-ready line (GPIO P17.4) before pcie-if registers INTID 92**
  (about 4.59 s): the guest reboots at ~4.7 s and `-no-reboot` ends QEMU. The
  `cp-stub=on` handshake windows therefore start at 5.05 s.
- **Do not sample that early window with the QEMU monitor** (`stop` + `xp` at guest
  ~4.5 s also ends the run, independent of the stub).
- A shell client must keep the *connected* socket from a successful `connect()`; keeping a
  failed `socket()` object and sending on it gives `ENOTCONN`.

## 4. Where the current state lives

Tracked:

- Evidence records from `E9200` on in [evidence/](evidence/) and the
  [qemu-a6700 map page](map/qemu-a6700.md).
- The CP contracts and handoff live in [a6700-cp/README.md](a6700-cp/README.md) and
  [a6700-cp/NEXT_SESSION.md](a6700-cp/NEXT_SESSION.md).
- [emulators/qemu-a6700/README.md](../emulators/qemu-a6700/README.md): machine build and
  device-model options.

Git-ignored (local only, under `artifacts/a6700-boot/analysis/`; the preflight lists the
newest five):

| Report | Subject |
| --- | --- |
| `HANDOFF-2026-11-29.md` | latest session handoff: current GUI gate and next boundary |
| `HANDOFF-2026-11-28-final.md` | previous session handoff |
| `../notes/a6700-live-partition-recapture-handoff.md` | live partition recapture procedure (firmware capture only) |
| `appfw-gui-gate.md` | why no frame commit reaches GPE queue `0x80820884` |
| `appfw-personality-gate.md` | `cho` selects `AdjChkConfig`, not `AppConfig` |
| `appfw-uxengine-init.md` | UxEngine initialization and the origin of the first draw |
| `waitgraph-6190.md` | which task waits on which UIPC queue |
| `stock-boot-unmodelled-survey.md` | unmodelled accesses, kernel messages and waits in the stock boot |
| `display-output-path.md` | where GPE pixels land and how to see them |
| `gpe-draw-contract-verify.md` | GPE/CMF draw contract against `libObj`/`libgpe` |
| `uipc-dump-stall.md` | a full `/proc/osal/uipc` dump can stall the guest |
| `mttcg.md` | MTTCG speed experiment and its guest crash |
| `a6700-power-micro.md` | power/sub-micro link and WBI2 frames |
| `hwtimer-irq-model.md` | `a6700_run` command shape (section 4) and the hwtimer model |
| `dmm-61003c-server.md` | DMM manager `memmgr` on `0x61003C`: dispatch, defer and reply rules |
| `appfw-post-dmm-gates.md` | ordered AppConfig gates from the DMM allocator to `drawFramebuffer` |
| `cp-producer-survey.md` | CP ("CETUS") link: pcie-if rings, doorbells, missing handshake |

These reports are working notes. When one becomes a conclusion that later work depends on,
summarise it into a tracked evidence record or the map in the same change, with the input
identities and the exact command, and cite the report path as provenance. A conclusion
that exists only in a git-ignored file does not survive a fresh checkout.

## 5. Parallel agents

- **One QEMU-owning agent per gdb port**, and one per run directory. Agents that only
  read logs or run Ghidra do not start QEMU. Each agent that changes the machine builds in
  its own tree (checklist step 5).
- **File ownership per agent.** The session owner assigns files; an agent edits only
  its own. Shared runners (`tools/research/a6700_run.py`, `tools/research/gdb_rsp.py`),
  `emulators/` and the a6700 model sources change only through their owner; other
  agents propose diffs.
- The Ghidra server is shared: no project-wide re-analysis, no closing programs another
  agent opened, and no renames or retypes without the owner's agreement. Prefer
  read-only queries.
- Each agent reports its run directories, pids it started and stopped, and new reports, so
  the owner can update the tracked docs.

### 5.1 Agent rules moved from `emulators/qemu-a6700/AGENTS.md` (full text; the AGENTS file links here)

These rules apply exactly as written; the AGENTS file keeps a one-line pointer to each.

- **Spin detector (`loop_watch`, E9501):** `--loop-watch [SPEC]` on `a6700_run` and `a6700_cp_run` (co-sim: pass it with
  `--ap-extra`/`--cp-extra`) loads the opt-in plugin `libloop_watch.so` from `plugins/<build-id>/`. It counts instructions per
  translation block with inline operations and, every `w` instructions of a vCPU (default 50M), checks whether the `k` (8)
  busiest blocks hold `cover` % (80) of the window; consecutive such windows are one spin episode. Report:
  `<rundir>/loop_watch.log` (`SPIN` with block PCs and exec counts, registers for AArch64 vCPUs, `LEAVE` with duration,
  `SUMMARY`) and a `loop_watch` block (plugin SHA-256, args, report lines) in `summary.json`. SPEC is comma separated
  `key=value`: `w`, `k`, `cover`, `allow=PC:PC` (known loops, hex, counted but not reported), `max`, `action=report|stop`
  (`stop` ends the run as a runctl `fault` event `loop_watch` after `stop_after` windows), `mem=N` (last N distinct load
  addresses of the loop, costs one TB-cache flush per new episode) and `regs=on|off`. Default off; it never writes guest state.
  Resolution of start and end is one window; AArch32 (CP) vCPUs report cpsr only, their x registers are stale (E9495). Example:
  `--loop-watch w=20M,mem=16,allow=0xffffff8000558488`.
  **Exact skip (`action=ff`, E9505):** skips whole iterations of a reported loop out of the current `-icount` slice, only
  when proven at run time: the iterations stay in one slice and in the armed block set, use no refused instruction class,
  touch only RAM inside `ram=lo-hi:...` (required, VA hex) or load from `mmio=page:...` (time-stable pages, none by
  default), show equal registers across an iteration and, with `stores=fixpoint`, the same (kind, va, size, value) access
  list twice (`stores=none`, the default, refuses any store), with no exit pending. DMA into `ram=` is not visible to the
  plugin: name DMA-free ranges only. Other keys: `ffset` (max set blocks, 32), `skiplog`; `max` defaults to 256. The
  log adds `FF` (one line per skip: id, vcpu, guest ns before/after, units, unit, read set, rule), `FFSET`, `FFREAD`,
  `FFREFUSE` (with the failed condition) and `FFSUM`; `summary.json` counts them. Needs `patch_plugin_icount_ff.py`
  (`qemu_plugin_icount_ff` + `qemu_plugin_icount_slice`). AP reference: `action=ff,stores=fixpoint,ram=ffffff8000000000-ffffff8009000000`.
- **Lockstep co-sim snapshots (E9413):** lockstep co-sims (`a6700_link_harness --timebase lockstep`) start from the latest
  matching pair rung (auto). Save one pair rung per QEMU build with `--pair-save TAG --snapshot-on link-first-ap-publish`,
  end runs with `--stop-at-epoch X`, and check identity with
  `python -m tools.research.a6700_cosim_snapshot compare COLD LOADED`.
  **Resume exactness (E9613):** a rung saved by a binary with `patch_rr_cursor.py` carries the round-robin cursor and the
  vCPU exit flags; with `patch_plugin_vcpu_index.py` the plugin `vcpu=` label is the executing vCPU. Only such rungs resume
  to the uninterrupted run's gate stream (name, pc, vcpu, icount); older rungs and older logs with `vcpu=` are not comparable.
  The binary's TB stream was compared with the plugin label fixed, the round-robin schedule traced, the cursor restored: evidence
  in the E9613 notes (git-ignored artifacts).
- **Frontier rungs (E9517, opt-in):** a co-sim that stalls at an unknown point leaves its last pre-stall state as a rung if it saves
  rolling pair rungs: `--pair-save TAG --snapshot-at-epoch N --pair-save-every E --pair-keep K` saves `TAG-e<epoch>` every `E` epochs
  and writes rungs for the newest `K` (default 2); with `--load-pair` the first save must be after the loaded epoch. The newest rung
  before the stall is the frontier rung; the next run loads it (`--load-pair TAG-e<epoch> --stop-at-epoch X`) and carries the gates for
  the next question, and the log up to the blocker must match the run that saved it (that check is the rung's verification). Identity
  pins: QEMU sha256, quantum, RTC base, AP/CP runner arguments and input hashes; gates, `--pc-gate-plugin` and the AP plugin/gate-list
  identity are ignored (log-only observers), a different plugin *build* is still refused by the AP snapshot layer. A rung is invalid
  after any binary, option, input or Backup-overlay change; rebuild it then. Choose the first save **well before** the suspected
  event: plugin icounts run ahead of the machine icount under `-icount` (E9517: rung `e9517hdmi` was saved after the event it was meant
  to precede), so pick epochs from harness/bridge logs (request numbers, `bridge ap->cp` lines), not from plugin icounts. Rungs are
  large (about 1.7 GB each with the eMMC overlay): delete superseded ones. CP registers in gates: `regs=r0,...,r15,aa32_cpsr` need a
  binary with `patch_gdb_aa32_view.py` (`bins/aa32v-07a4879c` and later); `x0..x30`/`sp`/`pc` log `stale(aa32)` for CP vCPUs.
- **Tree layout (E9460):** `q11.1.4` is G14's tree (AP-only probe) and `q11.1.4b` is M6a's (co-sim). Both are rebuilt
  incrementally only (rerun `sh emulators/qemu-a6700/build_qemu.sh ~/qemu-a6700-build/qemu-11.1.4 ~/qemu-a6700-build/q11.1.4[b]`);
  a new tree is a full build and needs a reason in the record. 10.0.0 trees are frozen (reproducing records before E9460).
  Freeze each new binary as `bins/<id>-<sha8>/` with its plugins in `artifacts/a6700-boot/plugins/<id>-<sha8>/`.
- **Deterministic cold boots (E9463):** binaries carrying `patch_icount_det.py` (default from `det-b69f3fc7` on) give
  identical cold and loaded runs; a mismatch there is a finding. The runners pin `-rtc base=2026-01-01T00:00:00,clock=vm`
  (`--rtc-base`), and the RTC base is part of every AP snapshot and pair identity (older rungs refuse). Rebuild ladders after
  any binary change. Binaries without `patch_rr_rcu_det.py` (E9498; first in `e9498-rcudet-cc372390`) still take a second
  cold trajectory when the RCU thread's force kick lands in the first round-robin slice (E9493); with it, a cold-run
  mismatch is a finding there too.
- **Non-canonical ladder check (E9431):** a ladder build can be non-canonical. After each `a6700_snapshot_ladder build`,
  confirm the `boot-uart` icount is 145,058,138 (`a6700_snapshot_ladder status`).
- **Minimum runs and detached runs:** one run per question, no routine repeats or controls. Start runs detached
  (`nohup ... &`) with `--max-wall S` as the backstop, stop them with SIGTERM, and verify with `ps` afterwards.
- **Sockets and logs:** macOS limits AF_UNIX paths to about 104 bytes, so use short run-directory names (`a6700_run` puts
  `hmp.sock` in the run directory with HMP). A console socket must be drained from `connect()`; a send-only client wedges the
  guest after 8,192 bytes of output (setup section 3); prefer `-serial file:`. Logs stay bounded (`a6700_run` deletes logs above
  50 MB unless `--keep-big-logs`); keep about 6 GiB free (`df -h`; the ladder refuses to build below `min_free_gib`).
- **Gdb:** single-stepping over hot breakpoints starves eMMC interrupts; prefer one stop plus reads.
- **Ghidra ports:** 8089 `a6700-headless` (147 programs incl. `/cp/cpapp-b.bin`, base `0x108000`), 8090 `a6700-appfw-full`
  (`/appFw.so`), 8091 `a6700-cp` (`/cpapp-b.bin`), 8092 loaders (on demand). MCP servers `ghidra`, `ghidra-appfw`,
  `ghidra-cp` (pinned one per port; load via ToolSearch `+ghidra`); never `connect_instance`. `ghidra_mcp status --all`
  shows what serves where.
- **Hardware waits: emulate the device (full rule, AGENTS section 9):**
  - When the guest blocks on a hardware device (a register poll, an interrupt that never arrives, a status bit that stays
    clear), the goal is a device model, not a documented stall. Decode the driver that polls or waits, then model the
    register behaviour that driver expects.
  - Model as a register-level QEMU device driven by the decoded driver code: the register offsets, reset values and status
    transitions it reads and writes. Cite the driver address.
  - Sensor and lens cannot exist in the emulator. Back them with a host-side source (a host webcam or test-image feed).
    Displays use the standard QEMU display output.
  - Every device model is opt-in, default off, fail-closed, and labelled [O], [I] or [A]. The default boot keeps its earlier
    head as the regression control.
  - No canned replies for reply-required rows, and no fabricated status. The model derives each reply from the decoded driver
    contract; if it cannot, it refuses and stops.
  - A software wait (mutex, user-process reply, timed sleep) is not a device wait. Record it as such and keep it out of
    device-model scope unless a device is named.
