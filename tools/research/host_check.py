"""Host environment report for seamless multi-machine work.

  python -m tools.research.host_check
  python -m tools.research.host_check --json
  python -m tools.research.host_check --write-config

Prints how the checkout resolves its per-host paths (interpreter, tool roots,
Ghidra, QEMU build, transient state) and whether heavy processes are running that
would make a machine hand-off unsafe. It starts, stops and modifies nothing except
``--write-config``, which pins the resolved paths to
``artifacts/.host-state/<platform>/hostconfig.json`` for this host only. The file is never
synced (see ``docs/HOST_SWITCHING.md``).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess

from project_paths import HOST_STATE_REL, PROJECT_ROOT, host_config, host_platform
from tools.research.qemu_host import (
    MAX_UNIX_SOCKET_PATH,
    resolve_emulators_root,
    resolve_qemu_machine_dir,
    runtime_socket_base,
    validate_qemu_binary,
)

GHIDRA_TCP_PORT = 8089
_QEMU_RE = re.compile(r"qemu-system-(aarch64|arm)")
_PINNED_KEYS = ("tools_root", "venv", "ghidra_home", "ghidra_projects", "qemu_build", "emulators")
# Shown wherever a bootstrap is the fix; Windows uses the .ps1 twin.
BOOTSTRAP_HINT = "scripts/bootstrap.ps1 (Windows) or scripts/bootstrap.sh (macOS/Linux)"
# Same "pid etime command" shape as ``ps -axo pid=,etime=,command=`` on POSIX.
_WINDOWS_PROCESS_LIST = (
    "Get-CimInstance Win32_Process | ForEach-Object { "
    "$t = if ($_.CreationDate) { (Get-Date) - $_.CreationDate } else { [TimeSpan]::Zero }; "
    "[string]$_.ProcessId + ' ' + ('{0}:{1:00}:{2:00}' -f [int]$t.TotalHours, $t.Minutes, $t.Seconds)"
    " + ' ' + [string]$_.CommandLine }"
)


def path_state(value: str, *, expect_dir: bool = False) -> str:
    """'set' when present, 'missing' when configured but absent, '-' when unset."""
    if not value:
        return "-"
    path = Path(value)
    exists = path.is_dir() if expect_dir else path.exists()
    return "set" if exists else "missing"


def tools_root_state(value: str, platform: str | None = None) -> str:
    """The REA tools root; the macOS host never runs REA, so it is not a failure there."""
    if (platform or host_platform()) == "macos":
        return "not required on this platform"
    return path_state(value, expect_dir=True)


def port_is_free(port: int, is_free=None) -> bool:
    """True when nothing is listening on ``port`` (loopback + wildcard binds)."""
    if is_free is not None:
        return is_free(port)
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0")):
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue
        try:
            sock.bind((host, port))
        except OSError:
            return False
        finally:
            sock.close()
    return True


def process_listing() -> str | None:
    """``pid etime command`` lines for every process, or None when this host cannot list them.

    POSIX uses ``ps``; Windows has no ``ps`` and uses PowerShell CIM. Read-only.
    """
    if os.name == "nt":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_PROCESS_LIST]
    else:
        argv = ["ps", "-axo", "pid=,etime=,command="]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def running_heavy_processes() -> dict:
    """Read-only snapshot of QEMU and Ghidra host processes.

    A list is None when the host cannot list processes; that is unknown, never idle.
    """
    text = process_listing()
    if text is None:
        return {"qemu": None, "ghidra": None}
    qemu, ghidra = [], []
    for line in text.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, command = int(parts[0]), parts[2]
        if _QEMU_RE.search(command):
            qemu.append(pid)
        elif "GhidraMCPHeadlessServer" in command:
            ghidra.append(pid)
    return {"qemu": qemu, "ghidra": ghidra}


def write_config(config: dict, destination: Path) -> Path:
    """Persist only the pin-able path keys, keeping the schema version."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema_version": config["schema_version"]}
    payload.update({key: config.get(key, "") for key in _PINNED_KEYS})
    destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return destination


def qemu_doctor(
    root: Path = PROJECT_ROOT,
    *,
    config: dict | None = None,
    runner=subprocess.run,
) -> dict[str, object]:
    """Inspect QEMU binaries, emulators checkout, TCG plugins, and AF_UNIX socket safety."""
    cfg = config if config is not None else host_config(root)
    issues: list[str] = []

    emu_root_str = ""
    machines: dict[str, bool] = {}
    try:
        emu_root = resolve_emulators_root(root=root)
        emu_root_str = str(emu_root)
        for m in ("a6400", "a7c", "a6700"):
            try:
                resolve_qemu_machine_dir(m, emulators_dir=emu_root, root=root)
                machines[m] = True
            except FileNotFoundError:
                machines[m] = False
                issues.append(f"missing qemu-{m} directory under {emu_root}")
    except FileNotFoundError as exc:
        issues.append(str(exc))
        for m in ("a6400", "a7c", "a6700"):
            machines[m] = False

    binaries: dict[str, dict[str, object]] = {}
    qemu_build_str = str(cfg.get("qemu_build") or "").strip()
    if qemu_build_str:
        qarm = Path(qemu_build_str) / "build" / "qemu-system-arm"
        if not qarm.is_file():
            qarm = Path(qemu_build_str) / "qemu-system-arm"
        if qarm.is_file():
            try:
                binaries["qemu-system-arm"] = validate_qemu_binary(
                    qarm, expected_version_prefix="11.1.", runner=runner
                )
            except Exception as exc:
                issues.append(f"qemu-system-arm check failed: {exc}")
                binaries["qemu-system-arm"] = {"path": str(qarm), "error": str(exc)}
        else:
            issues.append(f"qemu-system-arm not found under {qemu_build_str}")
    else:
        issues.append("qemu_build is unset")

    sock_base = runtime_socket_base()
    sock_sample = str(sock_base / "sony-qemu-XXXXXXXX" / "serial.sock")
    sock_ok = not str(sock_base).startswith("/mnt/") and len(sock_sample.encode("utf-8")) <= MAX_UNIX_SOCKET_PATH
    if not sock_ok:
        issues.append(f"unsafe runtime socket base: {sock_base}")

    return {
        "ok": not issues,
        "issues": issues,
        "emulators_root": emu_root_str,
        "machines": machines,
        "binaries": binaries,
        "socket_base": str(sock_base),
        "socket_ok": sock_ok,
    }


def collect(root=PROJECT_ROOT) -> dict:
    config = host_config(root)
    processes = running_heavy_processes()
    return {
        "config": config,
        "paths": {
            "repo_python": path_state(config["repo_python"]),
            "tools_root": tools_root_state(config["tools_root"]),
            "ghidra_home": path_state(config["ghidra_home"], expect_dir=True),
            "ghidra_projects": path_state(config["ghidra_projects"], expect_dir=True),
            "qemu_build": path_state(config["qemu_build"], expect_dir=True),
            "emulators": path_state(config["emulators"], expect_dir=True),
        },
        "processes": processes,
        "ghidra_port_free": port_is_free(GHIDRA_TCP_PORT),
        "qemu_doctor": qemu_doctor(root, config=config),
    }


def sync_safe(report: dict) -> bool:
    """A hand-off is safe only when processes were listed and no QEMU/Ghidra process runs."""
    procs = report["processes"]
    return procs["qemu"] == [] and procs["ghidra"] == []


def _listing(value) -> str:
    return "unknown (cannot list processes)" if value is None else (str(value) if value else "none")


def handoff_state(report: dict) -> str:
    procs = report["processes"]
    if procs["qemu"] or procs["ghidra"]:
        return "wait: stop QEMU/Ghidra first"
    if procs["qemu"] is None or procs["ghidra"] is None:
        return "UNKNOWN: cannot list processes here; check for QEMU/Ghidra by hand"
    return "SAFE"


def format_report(report: dict) -> str:
    config = report["config"]
    lines = [
        f"host        {config['platform']} / {config['arch']}",
        f"repo        {config['repo_root']}",
        f"interpreter {config['repo_python']}  [{report['paths']['repo_python']}]",
        f"state dir   {Path(config['state_dir']).relative_to(PROJECT_ROOT).as_posix()}",
    ]
    for key in ("tools_root", "ghidra_home", "ghidra_projects", "qemu_build", "emulators"):
        value = config.get(key) or "(unset)"
        lines.append(f"{key:<11} {value}  [{report['paths'][key]}]")
    procs = report["processes"]
    lines.append(f"qemu procs  {_listing(procs['qemu'])}")
    lines.append(f"ghidra      {_listing(procs['ghidra'])}")
    lines.append(f"port {GHIDRA_TCP_PORT}  {'free' if report['ghidra_port_free'] else 'in use'}")
    doctor = report.get("qemu_doctor") or {}
    doc_status = "OK" if doctor.get("ok") else f"ISSUES ({len(doctor.get('issues') or [])})"
    lines.append(f"qemu doctor {doc_status} (sock={doctor.get('socket_base', '?')})")
    lines.append(f"hand-off    {handoff_state(report)}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--write-config", action="store_true",
                        help="pin resolved paths to the host config file")
    parser.add_argument("--qemu-doctor", action="store_true",
                        help="print QEMU binary/emulators/socket diagnostics")
    parser.add_argument("--strict", action="store_true",
                        help="with --qemu-doctor, exit 1 if any diagnostic issue is found")
    args = parser.parse_args(argv)

    report = collect()
    if args.write_config:
        destination = write_config(report["config"], report["config"]["config_path"])
        print(f"wrote {destination}")
        return 0
    if args.qemu_doctor:
        doc = report["qemu_doctor"]
        print(json.dumps(doc, indent=2))
        return 1 if (args.strict and not doc["ok"]) else 0
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(format_report(report))
    print(f"\nhost state: {HOST_STATE_REL.as_posix()}/ (never synced)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
