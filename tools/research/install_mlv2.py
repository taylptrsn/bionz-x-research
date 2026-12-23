"""Install Mod Loader v2 (RAM-only) on a running camera over the native USB debugger.

    python -m tools.research.install_mlv2 --build artifacts/tests/mlv2-build-4 \
        [--target ilce_6400] [--mod path/to/Mod.mod] [--check-only]

Supports every body in ``TARGET_MLV2_LAYOUTS`` (auto-detects ``im.elf`` PID via
``/proc/*/comm`` and computes live ``viewUnified2.so`` / ``libtestcmd.so`` ASLR biases
from ``/proc/<pid>/maps``). Skips pushing the 678 KiB ``mlv2_guard_arm`` and ``core.bin``
when hooks, live shim bytes, and on-camera ``core.bin`` SHA-256 all match the build.
All uploads use ``push_atomic`` and stay under ``/tmp_bt`` (RAM-only).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import time
from pathlib import Path
from typing import Any

from src.a6400.mod_manager.camera_service import TARGET_MLV2_LAYOUTS
from src.a6400.mod_manager.catalog import resolve_required_mod_paths
from tools.camera_transport import (
    parse_mlv2_request,
    push_atomic,
    remote_sha256,
    timed_step,
    verify_live_v2_shim,
)
from tools.research.reload_mod import resolve_im_pid

HOOKS = TARGET_MLV2_LAYOUTS["ilce_6400"]["hooks"]
GUARD, REQ = "/tmp_bt/mlv2_guard", "/tmp_bt/mlv2.req"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def parse_im_biases(maps_text: str, target_id: str) -> dict[str, int | None]:
    """Compute live ``view_bias`` and ``testcmd_bias`` from ``/proc/<pid>/maps``."""
    if target_id not in TARGET_MLV2_LAYOUTS:
        raise ValueError(f"Unsupported mlv2 target {target_id!r}; known: {sorted(TARGET_MLV2_LAYOUTS)}")
    spec = TARGET_MLV2_LAYOUTS[target_id]
    view_base: int | None = None
    testcmd_base: int | None = None
    for line in maps_text.splitlines():
        parts = line.split()
        if len(parts) < 6 or parts[2] != "00000000":
            continue
        start = int(parts[0].split("-", 1)[0], 16)
        path = parts[-1]
        if path.endswith("/viewUnified2.so") and view_base is None:
            view_base = start
        elif path.endswith("/libtestcmd.so") and testcmd_base is None:
            testcmd_base = start
    return {
        "view_base": view_base,
        "testcmd_base": testcmd_base,
        "view_bias": (view_base - int(spec["ref_view_base"])) if view_base is not None else None,
        "testcmd_bias": (testcmd_base - int(spec["ref_testcmd_base"])) if testcmd_base is not None else None,
    }


def read_target_hooks(dbg: Any, im_pid: int, target_id: str, view_bias: int) -> dict[str, str]:
    hook_defs = TARGET_MLV2_LAYOUTS[target_id]["hooks"]
    return {
        name: dbg.memory(im_pid, (addr + view_bias) & 0xFFFFFFFF, size).hex()
        for name, (addr, size) in hook_defs.items()
    }


def install_over_debugger(
    dbg: Any,
    build_dir: Path,
    *,
    target_id: str | None = None,
    mods: list[Path] | None = None,
    check_only: bool = False,
    explicit_pid: int | None = None,
) -> dict[str, Any]:
    """Run the multi-body RAM-only ``mlv2`` install/sync flow over ``dbg``."""
    info = json.loads((build_dir / "build.json").read_text(encoding="utf-8"))
    inferred_target: str | None = None
    if target_id is None and not info.get("target"):
        try:
            from tools.research.camlink.usb_host import detect_sony_usb, infer_target_for_usb_pid

            _k, _pid = detect_sony_usb()
            inferred_target = infer_target_for_usb_pid(_pid)
        except Exception:
            inferred_target = None
    resolved_target = target_id or str(info.get("target") or inferred_target or "ilce_6400")
    if resolved_target not in TARGET_MLV2_LAYOUTS:
        raise ValueError(
            f"Unsupported mlv2 target {resolved_target!r}; known: {sorted(TARGET_MLV2_LAYOUTS)}"
        )
    core = (build_dir / "core.bin").read_bytes()
    req = (build_dir / "mlv2.req").read_bytes()
    guard = (build_dir / "mlv2_guard_arm").read_bytes()
    from tools.research.camlink.gates import check_core_gate, check_mod_allowed

    for m in (mods or []):
        check_mod_allowed(m)
    auto_deps: list[tuple[str, Path]] = []
    if mods:
        mods, auto_deps = resolve_required_mod_paths(list(mods), target_id=resolved_target)
    for m in (mods or []):
        check_mod_allowed(m)
        m_bytes = m.read_bytes()
        if len(m_bytes) >= 68 and m_bytes[:4] == b"SMOD":
            check_core_gate(m, core, target=resolved_target)
    if sha(core) != info["core"]["sha256"] or sha(req) != info["request"]["sha256"]:
        raise ValueError("build.json does not match core.bin / mlv2.req")

    parsed_req = parse_mlv2_request(req)
    if parsed_req is None:
        raise ValueError(f"Malformed mlv2.req ({len(req)} B); failed ML2Q header/reloc validation")
    entries = parsed_req["entries"]
    timings_ms: dict[str, float] = {}
    R: dict[str, Any] = {
        "build": str(build_dir),
        "target_id": resolved_target,
        "core_sha256": sha(core),
        "request_sha256": sha(req),
        "guard_sha256": sha(guard),
        "mods": {},
        "mods_unchanged": [],
        "auto_included_mods": [
            {"required_by": req_by, "filename": p.name, "path": str(p)} for req_by, p in auto_deps
        ],
        "guard_skipped": False,
        "core_skipped": False,
        "shim_verified": False,
        "timings_ms": timings_ms,
        "steps": [],
    }

    from tools.camera_debugger import OP_EXEC

    def ex(c: str) -> str:
        r = dbg.request(OP_EXEC, c.encode("utf-8"))
        out = r["payload"].decode(errors="replace")
        R["steps"].append({"exec": c, "status": r["status"], "flags": r["flags"], "out": out})
        return out

    R["uptime_before"] = ex("cat /proc/uptime").strip()
    im_pid, comm_or_err = resolve_im_pid(ex, explicit_pid=explicit_pid)
    R["im_pid"] = im_pid
    R["comm"] = comm_or_err if im_pid is not None else ""
    if im_pid is None:
        R["stopped"] = comm_or_err
        return R

    maps_bytes, _ = dbg.read_all(f"/proc/{im_pid}/maps", limit=512 * 1024)
    biases = parse_im_biases(maps_bytes.decode("utf-8", errors="replace"), resolved_target)
    if biases["view_bias"] is None or biases["testcmd_bias"] is None:
        R["stopped"] = f"could not locate viewUnified2.so / libtestcmd.so in /proc/{im_pid}/maps"
        return R
    view_bias = int(biases["view_bias"])
    testcmd_bias = int(biases["testcmd_bias"])
    R["view_bias"] = view_bias
    R["testcmd_bias"] = testcmd_bias
    R["hooks_before"] = read_target_hooks(dbg, im_pid, resolved_target, view_bias)

    hook_defs = TARGET_MLV2_LAYOUTS[resolved_target]["hooks"]
    expect = [b"\xdf\xf8\x00\xf0" + struct.pack("<I", (e + testcmd_bias) & 0xFFFFFFFF) for e in entries]
    hooks_match_v2 = len(expect) == len(hook_defs) and all(k in R["hooks_before"] and bytes.fromhex(R["hooks_before"][k])[:8] == e for k, e in zip(hook_defs, expect))

    with timed_step(timings_ms, "preflight_v2_check"):
        shim_check = (
            verify_live_v2_shim(dbg, im_pid, req, testcmd_bias=testcmd_bias, view_bias=view_bias)
            if hooks_match_v2
            else {"matched": False, "reason": "hooks_not_v2"}
        )
        remote_core = remote_sha256(dbg, "/tmp_bt/mlv2/core.bin", size=len(core))
        core_matches = remote_core == sha(core)
    R["shim_verified"] = bool(shim_check.get("matched"))
    R["shim_check"] = shim_check

    if check_only:
        R["state"] = (
            "STATE hooks=v2 shim=shim (verified_live)"
            if (hooks_match_v2 and shim_check.get("matched") and core_matches)
            else "STATE check_only (read_only)"
        )
        R["stopped"] = "check only"
        return R

    ex("mkdir -p /tmp_bt/mlv2 /tmp_bt/mods")

    if hooks_match_v2 and shim_check.get("matched") and core_matches:
        op = "already"
        R["guard_skipped"] = True
        R["core_skipped"] = True
        R["state"] = "STATE hooks=v2 shim=shim (verified_live)"
        R["installed"] = True
    else:
        with timed_step(timings_ms, "push_guard"):
            R["steps"].append({"push": "guard", **push_atomic(dbg, GUARD, guard)})
            R["steps"].append({"push": "request", **push_atomic(dbg, REQ, req)})
        ex(f"chmod 700 {GUARD}")
        try:
            out = ex(f"{GUARD} check {REQ}; echo GUARD_EXIT=$?")
            state = next((ln for ln in out.splitlines() if ln.startswith("STATE ")), "")
            R["state"] = state
            op = "install" if "hooks=stock" in state else "upgrade" if "hooks=v1" in state else None
            if "hooks=v2" in state and "shim=shim" in state:
                op = "already"
            if check_only or op is None:
                R["stopped"] = "check only" if check_only else "hook state not stock/v1/v2; nothing changed"
                return R
            if core_matches:
                R["core_skipped"] = True
            else:
                with timed_step(timings_ms, "push_core"):
                    R["steps"].append({"push": "core", **push_atomic(dbg, "/tmp_bt/mlv2/core.bin", core)})
            if op != "already":
                with timed_step(timings_ms, "guard_apply"):
                    out = ex(f"{GUARD} {op} {REQ}; echo GUARD_EXIT=$?")
                R["guard_result"] = next((ln for ln in out.splitlines() if ln.startswith("MLV2_RESULT")), "")
                R["installed"] = "GUARD_EXIT=0" in out and ("INSTALLED" in out or "UPGRADED" in out)
            else:
                R["installed"] = True
        finally:
            ex(f"rm -f {GUARD} {REQ}")

    for m in (mods or []):
        data = m.read_bytes()
        m_sha = sha(data)
        dst = f"/tmp_bt/mods/{m.name}"
        if remote_sha256(dbg, dst, size=len(data)) == m_sha:
            R["mods_unchanged"].append(m.name)
            R["mods"][m.name] = m_sha
            continue
        with timed_step(timings_ms, f"push_mod:{m.name}"):
            R["steps"].append({"push": m.name, **push_atomic(dbg, dst, data)})
        R["mods"][m.name] = m_sha

    R["hooks_after"] = read_target_hooks(dbg, im_pid, resolved_target, view_bias)
    R["hooks_point_to_v2"] = all(bytes.fromhex(R["hooks_after"][k])[:8] == e for k, e in zip(hook_defs, expect))
    R["final"] = ex("cat /proc/uptime; ls -A /tmp_bt /tmp_bt/mlv2 /tmp_bt/mods; tail -5 /tmp_bt/mods/mod_loader.log 2>/dev/null")
    try:
        R["ping"] = dbg.ping()
    except Exception:
        from tools.camera_debugger import OP_INFO
        R["ping"] = dbg.request(OP_INFO)["payload"].decode("utf-8", "replace").strip()
    return R


def main(argv: list[str] | None = None) -> int:
    import sys

    ap = argparse.ArgumentParser(description="Install or verify Mod Loader v2 (RAM-only) over the native USB debugger.")
    ap.add_argument("--build", required=True, type=Path)
    ap.add_argument("--target", default=None, help="target id (default: from build.json, USB PID, or ilce_6400)")
    ap.add_argument("--pid", type=int, default=None, help="explicit im.elf PID (default: auto-detect)")
    ap.add_argument("--mod", action="append", type=Path, default=[])
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument(
        "--transport",
        choices=("auto", "extcmd", "winusb", "tcp", "qemu"),
        default="auto",
        help="debugger transport (default: auto)",
    )
    ap.add_argument("--host", default=None, help="camera IP for --transport tcp")
    ap.add_argument("--port", type=int, default=4640, help="TCP port for --transport tcp (default: 4640)")
    ap.add_argument("--socket", default=None, help="QEMU unix socket path for --transport qemu")
    ap.add_argument("--out", type=Path, default=None, help="Explicit JSON receipt output path")
    ap.add_argument("-q", "--quiet", action="store_true", help="Suppress non-JSON progress chatter on stderr")
    a = ap.parse_args(argv)

    from tools.camera_debugger import connect
    from tools.research.camlink.receipts import atomic_write_text

    if a.transport == "auto":
        try:
            from tools.research.camlink.usb_host import detect_sony_usb
            from tools.research.prism_link import _ensure_msc_mode

            kind, _pid = detect_sony_usb()
            if kind in ("ptp", "msc"):
                _ensure_msc_mode(None, start_debugger=True, quiet=a.quiet)
        except Exception:
            pass

    try:
        with connect(a.transport, host=a.host, port=a.port, socket_path=a.socket) as d:
            R = install_over_debugger(
                d, a.build, target_id=a.target, mods=a.mod, check_only=a.check_only, explicit_pid=a.pid
            )
    except (ValueError, RuntimeError) as exc:
        print(f"install_mlv2 validation/gate failed: {exc}", file=sys.stderr)
        return 2
    out = a.out or (a.build / ("install-receipt-" + time.strftime("%Y%m%d-%H%M%S") + ".json"))
    atomic_write_text(out, json.dumps(R, indent=2) + "\n")
    print(json.dumps({k: v for k, v in R.items() if k != "steps"}, indent=1))
    if not a.quiet:
        print(f"receipt: {out}", file=sys.stderr)
    stopped = R.get("stopped")
    if a.check_only and stopped == "check only":
        stopped = None
    failed = bool(
        stopped
        or (not a.check_only and (R.get("installed") is False or R.get("hooks_point_to_v2") is False))
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
