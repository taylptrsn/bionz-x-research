"""Read-only start-of-session checks for ILCE-6700 (sony-a6700) QEMU and Ghidra work.

  python -m tools.research.a6700_preflight [--json]

Prints a PASS/WARN/FAIL table and exits 1 if any check FAILs.  Host RAM is not checked:
it is never a reason to skip, shorten or memory-limit a run.  Nothing is started, stopped
or modified: running QEMU processes are only listed (never killed), ports are tested with a
local bind (never a connect, because opening a QEMU gdbstub connection pauses that guest),
and the Ghidra MCP check is a plain socket connect without the MCP protocol.

Probes that need a gdbstub import :func:`free_gdb_port` instead of hardcoding ``-s``:

    from tools.research.a6700_preflight import free_gdb_port, gdb_args
    port = free_gdb_port()
    cmd += gdb_args(port) + ["-S"]
"""
from __future__ import annotations

import argparse
import errno
import json
import importlib.util
import os
import re
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from project_paths import PROJECT_ROOT, emulator_dir, emulators_location, host_config, host_platform
from tools.research import a6700_run as run
from tools.research.ghidra_mcp import (A6700_SERVERS, JAVA_FALLBACK_MIN, ghidra_java_min,
                                       installed_jdks, instance_info, resolve_java)
from tools.research.host_check import BOOTSTRAP_HINT, process_listing

GDB_PORTS = range(1234, 1241)
GIB = 1024 ** 3
DISK_WARN, DISK_FAIL = 20 * GIB, 4 * GIB
ANALYSIS = run.BOOT / "analysis"
HANDOFF = PROJECT_ROOT / "docs" / "a6700-cp" / "NEXT_SESSION.md"
MACHINE_NAMES = ("sony-a6700.c", "sony-a6700-cp.c")
IN_TREE_EMULATOR = PROJECT_ROOT / "emulators" / "qemu-a6700"
MACHINE_SOURCES = tuple(emulator_dir("qemu-a6700") / "hw" / "arm" / name for name in MACHINE_NAMES)
STATUS_ORDER = ("PASS", "WARN", "FAIL")
ANALYSIS_MODULES = ("unicorn", "capstone", "elftools")
JAVA_MIN = JAVA_FALLBACK_MIN  # used only if the Ghidra install declares no application.java.min


@dataclass
class Check:
    name: str
    status: str
    detail: str


# ---- pure helpers (unit-tested) ------------------------------------------------------------

def free_gdb_port(ports: Iterable[int] = GDB_PORTS,
                  is_free: Callable[[int], bool] | None = None) -> int:
    """First port in ``ports`` that nothing listens on; RuntimeError if none.

    There is a window between this check and QEMU's own bind; a probe must still treat
    QEMU's "Address already in use" as a failed start, not retry on the same port.
    """
    test = is_free or port_is_free
    for port in ports:
        if test(port):
            return port
    raise RuntimeError(f"no free gdb port in {list(ports)}; list QEMU owners with a6700_preflight")


def gdb_args(port: int) -> list[str]:
    """QEMU gdbstub arguments bound to loopback only (replaces ``-s``)."""
    return ["-gdb", f"tcp:127.0.0.1:{port}"]


def parse_qemu_ps(text: str) -> list[dict]:
    """Parse ``ps -axo pid=,etime=,command=`` output into qemu-system-aarch64 entries."""
    procs = []
    for line in text.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or "qemu-system-aarch64" not in parts[2].split(None, 1)[0]:
            continue
        pid, etime, command = parts
        argv = command.split()
        drive = next((m.group(1) for a in argv
                      if (m := re.search(r"(?:^|,)file=([^,]+\.qcow2)(?:,|$)", a))), None)
        gdb = None
        if "-s" in argv:
            gdb = 1234
        for i, a in enumerate(argv[:-1]):
            if a == "-gdb" and (m := re.search(r":(\d+)$", argv[i + 1])):
                gdb = int(m.group(1))
        sockets = [m.group(1) for a in argv if (m := re.search(r"(?:unix:|path=)([^,]+)", a))]
        procs.append({"pid": int(pid), "etime": etime, "drive": drive,
                      "rundir": Path(drive).parent.as_posix() if drive else None,
                      "gdb_port": gdb, "sockets": sockets, "waits_for_gdb": "-S" in argv})
    return procs


def format_table(checks: list[Check]) -> str:
    """Fixed-width table; multi-line details are indented under their row."""
    width = max([len(c.name) for c in checks] + [5])
    out = [f"{'check':<{width}}  status  detail", f"{'-' * width}  ------  {'-' * 40}"]
    for c in checks:
        first, *rest = c.detail.splitlines() or [""]
        out.append(f"{c.name:<{width}}  {c.status:<6}  {first}")
        out += [f"{'':<{width}}  {'':<6}  {r}" for r in rest]
    return "\n".join(out)


def overall(checks: list[Check]) -> str:
    return max((c.status for c in checks), key=STATUS_ORDER.index, default="PASS")


def human(n: int) -> str:
    return f"{n / GIB:.1f} GiB" if n >= GIB else f"{n / 1024 ** 2:.0f} MiB"


def rel(path: str | Path, root: Path = PROJECT_ROOT) -> str:
    """Path relative to the repository root when inside it, else unchanged."""
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return str(path)


def missing_modules(names: Iterable[str] = ANALYSIS_MODULES,
                    importer: Callable[[str], object] | None = None) -> list[str]:
    """Names the running interpreter cannot import (a broken native wheel counts as missing)."""
    load = importer or importlib.import_module
    missing = []
    for name in names:
        try:
            load(name)
        except (ImportError, OSError):
            missing.append(name)
    return missing


def venv_python(venv_dir: Path) -> Path:
    """Interpreter inside a virtual environment, in this host's layout (Scripts/ on Windows)."""
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def analysis_python(exists: Callable[[Path], bool] | None = None) -> str:
    """Interpreter to re-run this check with: the QEMU build venv, else the repo venv, else ''."""
    test = exists or Path.is_file
    for candidate in (venv_python(Path.home() / "qemu-a6700-build" / "venv"),
                      venv_python(PROJECT_ROOT / "venv")):
        if test(candidate):
            return str(candidate)
    return ""


def jdk_install_hint(platform: str = "", minimum: int = JAVA_MIN) -> str:
    """How to obtain a JDK of at least ``minimum`` on this host platform."""
    platform = platform or host_platform()
    if platform == "macos":
        return f"brew install openjdk@{minimum}"
    if platform == "windows":
        return f"install a JDK {minimum}+ (Eclipse Temurin or Microsoft OpenJDK) and set JAVA_HOME"
    return f"install a JDK {minimum}+ (e.g. apt install openjdk-{minimum}-jdk) and set JAVA_HOME"


def parse_java_major(text: str) -> int | None:
    """Feature release from ``java -version`` output: 'version "17.0.21"' -> 17, '1.8.0_292' -> 8."""
    m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
    if not m:
        return None
    if m.group(1) == "1" and m.group(2):
        return int(m.group(2))
    return int(m.group(1))


def java_status(ghidra_major: int | None, newer_jdk: str | None, minimum: int = JAVA_MIN) -> str:
    """WARN for an unknown or too-old Ghidra JDK unless a newer JDK can be used."""
    if ghidra_major is not None and ghidra_major >= minimum:
        return "PASS"
    if ghidra_major is not None and newer_jdk:
        return "PASS"  # below the minimum but a newer JDK exists; the detail names it
    return "WARN"


# ---- live, read-only probes ------------------------------------------------------------------

def port_is_free(port: int) -> bool:
    """True if loopback, IPv4 wildcard and IPv6 wildcard binds all succeed (no SO_REUSEADDR)."""
    # 10013/10048 are the Winsock WSAEACCES/WSAEADDRINUSE codes that Windows puts in errno.
    busy = {errno.EADDRINUSE, errno.EACCES, 10013, 10048}
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"),
                         (socket.AF_INET6, "::")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue  # family unavailable on this host
        try:
            s.bind((host, port))
        except OSError as e:
            if e.errno in busy:
                return False
        finally:
            s.close()
    return True


def check_file(name: str, path: Path, fail: bool = True) -> Check:
    if path.is_file():
        return Check(name, "PASS", f"{rel(path)} ({path.stat().st_size:,} bytes)")
    return Check(name, "FAIL" if fail else "WARN", f"missing: {rel(path)}")


def stale_sources(binary: Path, sources: Iterable[Path] = MACHINE_SOURCES) -> list[Path]:
    """Machine sources modified after ``binary`` was built (mtime comparison)."""
    try:
        built = binary.stat().st_mtime
    except OSError:
        return []
    return [s for s in sources if s.is_file() and s.stat().st_mtime > built]


def check_binary_age(binary: Path) -> Check:
    newer = stale_sources(binary)
    if not newer:
        return Check("qemu binary vs sources", "PASS", "built after the machine sources")
    names = ", ".join(s.name for s in newer)
    return Check("qemu binary vs sources", "WARN",
                 f"{names} changed after this binary was built; a run against it is not a\n"
                 "receipt for the new code: build your own tree (emulators/qemu-a6700/build_qemu.sh\n"
                 "<src> <private-dir>) and pass QBIN, or confirm with strings <binary> | rg <flag>")


def check_emulator_sources(location=None, in_tree: Path = IN_TREE_EMULATOR) -> Check:
    """Which copy of the machine sources the tools read (split layout: AlphaPrism-dev/emulators)."""
    name = "emulator sources"
    directory, kind = location or emulators_location()
    machine = directory / "qemu-a6700"
    if not (machine / "hw" / "arm" / MACHINE_NAMES[0]).is_file():
        return Check(name, "FAIL", f"no sony-a6700 machine sources under {machine}")
    if kind == "in-tree":
        return Check(name, "WARN",
                     f"{rel(machine)} (pre-split copy); emulator changes land in AlphaPrism-dev/emulators:\n"
                     "clone it beside this checkout (docs/A6700_SESSION_SETUP.md, repository layout)")
    stale = [n for n in MACHINE_NAMES
             if (in_tree / "hw" / "arm" / n).is_file()
             and (in_tree / "hw" / "arm" / n).read_bytes() != (machine / "hw" / "arm" / n).read_bytes()]
    if stale:
        return Check(name, "WARN",
                     f"{machine} ({kind}); the pre-split copy {rel(in_tree)} differs "
                     f"({', '.join(stale)}):\n"
                     "it is not built or tested, edit only the emulators checkout")
    return Check(name, "PASS", f"{machine} ({kind})")


def check_inputs() -> list[Check]:
    emmc_src = "A6700_EMMC" if "A6700_EMMC" in os.environ else "default"
    bk_src = "A6700_BACKUP" if "A6700_BACKUP" in os.environ else "default"
    checks = [check_emulator_sources(), check_file("qemu binary", run.QBIN), check_binary_age(run.QBIN),
              check_file(f"eMMC base ({emmc_src})", run.EMMC_BASE),
              check_file(f"Backup.bin ({bk_src})", run.BACKUP)]
    checks += [check_file(f"input {p.name}", p) for p in
               (run.KERNEL, run.DTB, run.INITRD, run.AVCAM, run.KEMCO)]
    if shutil.which("qemu-img") is None:
        checks.append(Check("qemu-img", "FAIL", "not on PATH (a6700_run creates overlays with it)"))
    return checks


def check_qemu_processes() -> list[Check]:
    text = process_listing()
    if text is None:
        return [Check("running QEMU", "WARN", "process listing unavailable on this host")]
    procs = parse_qemu_ps(text)
    if not procs:
        return [Check("running QEMU", "PASS", "none")]
    lines = []
    for p in procs:
        gdb = f" gdb={p['gdb_port']}{' (-S)' if p['waits_for_gdb'] else ''}" if p["gdb_port"] else ""
        lines.append(f"pid {p['pid']} up {p['etime']}{gdb} run={rel(p['rundir']) if p['rundir'] else '?'}")
        for s in p["sockets"]:
            lines.append(f"  socket {rel(s)} ({'present' if Path(s).exists() else 'absent'})")
    lines.append("report only: kill a QEMU only if your own session started it")
    return [Check(f"running QEMU ({len(procs)})", "WARN", "\n".join(lines))]


def check_ports() -> list[Check]:
    busy = [p for p in GDB_PORTS if not port_is_free(p)]
    free = [p for p in GDB_PORTS if p not in busy]
    detail = f"busy: {busy or 'none'}; free: {free or 'none'}"
    if not free:
        return [Check("gdb ports 1234-1240", "FAIL", detail)]
    return [Check("gdb ports 1234-1240", "WARN" if busy else "PASS",
                  detail + f"; free_gdb_port() -> {free[0]}")]


def _instance_info_fast(port: int) -> dict | None:
    """``instance_info`` with a 0.5 s connect probe first.

    A loopback port nobody listens on takes the full 2 s urlopen timeout on Windows. A listening
    server completes the TCP handshake in the kernel even while busy, so 0.5 s is ample and a closed
    port is reported in 0.5 s instead of 2 s. The reply itself keeps the normal timeout.
    """
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
    except OSError:
        return None
    return instance_info(port)


def check_ghidra(info=None) -> list[Check]:
    """Each registry server: listening, and serving the project the registry names."""
    query = info or _instance_info_fast
    lines, status = [], "PASS"
    # A closed loopback port can take ~2 s to refuse on Windows, so probe all servers at once;
    # pool.map keeps the registry order.
    with ThreadPoolExecutor(max_workers=max(1, len(A6700_SERVERS))) as pool:
        replies = list(pool.map(lambda srv: query(srv.port), A6700_SERVERS))
    for srv, data in zip(A6700_SERVERS, replies):
        served = (data or {}).get("project")
        if data is None:
            state = "not listening" if srv.shared else "off (on demand)"
            status = "WARN" if srv.shared else status
        elif served != srv.name:
            state, status = f"serves {served!r}, expected {srv.name!r}", "WARN"
        else:
            state = f"{served} (pid {data.get('pid', '?')})"
        lines.append(f"{srv.port}  {state}")
    if status != "PASS":
        lines.append("start: python -m tools.research.ghidra_mcp start --all "
                     "(docs/A6700_SESSION_SETUP.md section 2)")
    return [Check("Ghidra MCP servers", status, "\n".join(lines))]


def check_resources() -> list[Check]:
    free = shutil.disk_usage(PROJECT_ROOT).free
    disk = Check("disk free (repo volume)", "PASS", human(free))
    if free < DISK_FAIL:
        disk.status = "FAIL"
    elif free < DISK_WARN:
        disk.status = "WARN"
    return [disk]


def check_python() -> list[Check]:
    venvs = [p for p in (PROJECT_ROOT / ".venv" / "bin" / "python",
                         PROJECT_ROOT / "venv" / "bin" / "python",
                         PROJECT_ROOT / "venv" / "Scripts" / "python.exe") if p.exists()]
    exe = Check("python", "PASS" if venvs else "WARN",
                f"{sys.executable} ({sys.version.split()[0]})"
                + ("" if venvs else f"; no repo .venv/venv on this host; run {BOOTSTRAP_HINT}"))
    checks = [exe]
    for mod, label, required in (("capstone", "capstone", True), ("usb", "pyusb (optional)", False)):
        found = importlib.util.find_spec(mod) is not None
        status = "PASS" if found or not required else "WARN"
        checks.append(Check(f"module {label}", status, "importable" if found else "not installed"))
    return checks


def java_major(launcher: str) -> int | None:
    """Feature release of a Java launcher; ``java -version`` writes to stderr."""
    try:
        out = subprocess.run([launcher, "-version"], capture_output=True, text=True,
                             timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_java_major(out.stderr + out.stdout)


def check_java() -> Check:
    path_java = shutil.which("java")
    path_major = java_major(path_java) if path_java else None
    config = host_config(PROJECT_ROOT)
    minimum = ghidra_java_min(config.get("ghidra_home"))
    launcher = resolve_java(config)
    ghidra_major = java_major(launcher) if launcher else None
    newer = None
    if ghidra_major is None or ghidra_major < minimum:
        newer = next((path for path in installed_jdks()
                      if (java_major(path) or 0) >= minimum), None)
    lines = [f"PATH java: {path_major or 'unknown'} ({path_java or 'not on PATH'})",
             f"Ghidra JDK: {launcher or 'none found'} (java {ghidra_major or 'unknown'})"]
    status = java_status(ghidra_major, newer, minimum)
    if status == "WARN":
        lines.append(f"Ghidra needs JDK >= {minimum} (application.java.min): "
                     f"{jdk_install_hint(minimum=minimum)}, or set A6400_GHIDRA_MCP_JAVA")
    elif ghidra_major is not None and ghidra_major < minimum:
        lines.append(f"newer installed JDK available: {newer} (set A6400_GHIDRA_MCP_JAVA to use it)")
    return Check("java", status, "\n".join(lines))


def check_analysis_imports() -> list[Check]:
    name = "python modules (unicorn, capstone, elftools)"
    missing = missing_modules()
    if not missing:
        return [Check(name, "PASS", "importable")]
    fallback = analysis_python()
    rerun = f"{fallback} -m tools.research.a6700_preflight" if fallback else BOOTSTRAP_HINT
    return [Check(name, "WARN", f"not importable by {sys.executable}: {', '.join(missing)}\n"
                                f"fallback: {rerun}")]


def check_reports() -> list[Check]:
    reports = sorted(ANALYSIS.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not reports:
        return [Check("analysis reports", "WARN", f"none under {rel(ANALYSIS)} (git-ignored; not cloned)")]
    newest = "\n".join(p.name for p in reports[:5])
    return [Check(f"analysis reports ({len(reports)})", "PASS", f"newest under {rel(ANALYSIS)}:\n{newest}"),
            check_file("frontier (NEXT_SESSION)", HANDOFF, fail=False)]


def collect() -> list[Check]:
    # The three slow checks only wait on a subprocess or a socket; start them first and join in the
    # original order so the report is unchanged.
    with ThreadPoolExecutor(max_workers=3) as pool:
        processes = pool.submit(check_qemu_processes)
        ghidra = pool.submit(check_ghidra)
        java = pool.submit(check_java)
        return (check_inputs() + processes.result() + check_ports() + ghidra.result()
                + check_resources() + check_python() + check_analysis_imports() + [java.result()]
                + check_reports())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.research.a6700_preflight",
        description="Read-only start-of-session checks for sony-a6700 QEMU and Ghidra work: "
                    "QEMU binary and its age, boot inputs, running QEMU processes, gdb ports, "
                    "the Ghidra MCP servers, disk, Python and Java. Starts and stops nothing.")
    parser.add_argument("--json", action="store_true", help="print the checks as JSON")
    args = parser.parse_args(argv)
    checks = collect()
    if args.json:
        print(json.dumps({"overall": overall(checks),
                          "checks": [c.__dict__ for c in checks]}, indent=2))
        return 1 if overall(checks) == "FAIL" else 0
    print(format_table(checks))
    result = overall(checks)
    print(f"\noverall: {result}")
    return 1 if result == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
