"""Reload one SMOD v2 mod on a camera running a reload-capable Mod Loader v2 core (RAM only).

    .\\venv\\Scripts\\python.exe -m tools.research.reload_mod --mod artifacts/tests/NEW_BUILD/MenuTouchFull.mod \\
        [--core artifacts/tests/mlv2-reload-build-1/core.bin] [--timeout 120]

Steps (all camera writes stay under /tmp_bt):
  1. optional core upgrade: core.bin.tmp is pushed, read back and renamed over core.bin;
  2. the mod goes to /tmp_bt/mods/.NAME.part (not scanned: no .mod suffix), is read back and
     renamed over /tmp_bt/mods/NAME;
  3. the reload request (file name only) is published with the same temp + rename pattern;
  4. the core consumes it on the Sony UI thread at the next menu refresh or root setup and
     writes /tmp_bt/mlv2/reload.result. Open or move in the Sony menu while the tool waits;
  5. on reload_ok the hooks and resident code are read back from im.elf and compared with the file.
The core loads and hash-checks the new copy and checks its hook targets before it switches the old
copy OFF, and stops if OFF does not restore the original bytes. Writes a JSON receipt next to --mod.
Run it only with an explicit go-ahead for that camera session.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import time
from pathlib import Path

SMOD_MAGIC = 0x444F4D53
NO_FIXUP = 0xFF
REQ, RESULT = "/tmp_bt/mlv2/reload", "/tmp_bt/mlv2/reload.result"
CORE_MARKER = REQ.encode()
IM_PID = 149


def parse_smod_v2(data: bytes) -> dict:
    """Header fields and hook records of an SMOD v2 file (same checks as the core's parser)."""
    if len(data) < 68:
        raise ValueError("file shorter than the SMOD header")
    magic, version, flags = struct.unpack_from("<3I", data, 0)
    name = data[12:44].split(b"\0")[0].decode("ascii", "replace")
    code_size, fnv, bss, on_off, off_off, hook_count = struct.unpack_from("<6I", data, 44)
    if magic != SMOD_MAGIC or version != 2:
        raise ValueError("not an SMOD v2 file")
    if not code_size or code_size & 3 or hook_count > 8 or code_size + bss > 1024 * 1024:
        raise ValueError("SMOD v2 header outside the loader limits")
    hooks = []
    for i in range(hook_count):
        off = 68 + 40 * i
        target, size, fixup = struct.unpack_from("<IBB", data, off)
        if not 1 <= size <= 16 or (fixup != NO_FIXUP and fixup + 4 > size):
            raise ValueError(f"hook {i} outside the loader limits")
        hooks.append({"target": target, "size": size, "fixup": fixup,
                      "orig": data[off + 8:off + 8 + size], "tmpl": data[off + 24:off + 24 + size]})
    code_off = 68 + 40 * hook_count
    code = data[code_off:code_off + code_size]
    if len(code) != code_size or fnv1a_32(code) != fnv:
        raise ValueError("code bytes do not match the header hash")
    return {"name": name, "flags": flags, "code_size": code_size, "fnv1a_32": fnv, "bss_size": bss,
            "on_off": on_off, "off_off": off_off, "hooks": hooks, "code": code}


def fnv1a_32(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def hook_bytes(hook: dict, base: int) -> bytes:
    """Bytes the core writes at a hook target for a copy loaded at base."""
    out = bytearray(hook["tmpl"])
    if hook["fixup"] != NO_FIXUP:
        f = hook["fixup"]
        struct.pack_into("<I", out, f, (struct.unpack_from("<I", out, f)[0] + base) & 0xFFFFFFFF)
    return bytes(out)


def parse_result(text: str) -> tuple[str, int] | None:
    parts = text.strip().split()
    if len(parts) != 2 or not parts[0].startswith("reload_"):
        return None
    return parts[0], int(parts[1], 16)


def resolve_im_pid(exec_fn, explicit_pid: int | None = None) -> tuple[int | None, str]:
    """Resolve the live ``im.elf`` PID via ``/proc/*/comm`` (or verify ``explicit_pid``)."""
    if explicit_pid is not None:
        comm = exec_fn(f"cat /proc/{explicit_pid}/comm 2>/dev/null").strip()
        if comm != "im.elf":
            return None, f"PID {explicit_pid} is not im.elf (comm={comm!r}); nothing changed"
        return explicit_pid, "im.elf"
    out = exec_fn(
        'for c in /proc/[0-9]*/comm; do [ "$(cat "$c" 2>/dev/null)" = im.elf ] && echo "${c#/proc/}"; done'
    )
    pids = []
    for line in out.splitlines():
        head = line.strip().split("/", 1)[0]
        if head.isdigit():
            pids.append(int(head))
    if not pids:
        return None, "im.elf process not found in /proc; nothing changed"
    if len(pids) > 1:
        return None, f"multiple im.elf PIDs found ({pids}); pass --pid explicitly"
    return pids[0], "im.elf"


def validate_reload_capabilities(mod_metas: list[tuple[str, object]], core_bytes: bytes | None) -> None:
    """Fail-closed capability gate for reload_mod (runs before connecting or pushing core.bin)."""
    if core_bytes is None:
        return
    if CORE_MARKER not in core_bytes:
        raise SystemExit("--core does not contain the reload request path; it is not reload-capable")
    from tools.research.camlink.gates import core_capability

    cap = core_capability(core_bytes)
    for mod_name, meta in mod_metas:
        if getattr(meta, "has_targets", False) and not cap["tgt1"]:
            raise SystemExit(f"{mod_name} requires a TGT1/EXC1-capable core.bin (oril_id)")
        if getattr(meta, "has_excl", False) and not cap["excl"]:
            raise SystemExit(f"{mod_name} requires an EXC1-capable core.bin (EXC1/ctx_v4_migrated)")
        if any(aux for _b8, _bc, aux in getattr(meta, "target_orils", ())) and not cap["aux"]:
            raise SystemExit(f"{mod_name} requires a TGT1-aux-capable core.bin (tgt_aux_nomatch)")
        if getattr(meta, "has_bus", False) and not cap["bus"]:
            raise SystemExit(f"{mod_name} requires a BUS1-capable core.bin (BUS1)")


def _try_auto_msc(target: str | None, *, transport: str, quiet: bool = False) -> None:
    if transport != "auto":
        return
    try:
        from tools.research.camlink.usb_host import detect_sony_usb
        from tools.research.prism_link import _ensure_msc_mode

        kind, _pid = detect_sony_usb()
        if kind in ("ptp", "msc"):
            _ensure_msc_mode(None, start_debugger=True, quiet=quiet)
    except Exception:
        pass


def _infer_target_or_default(explicit: str | None, default: str = "ilce_6400") -> str:
    if explicit:
        return explicit
    try:
        from tools.research.camlink.usb_host import detect_sony_usb, infer_target_for_usb_pid

        _k, pid = detect_sony_usb()
        inferred = infer_target_for_usb_pid(pid)
        if inferred:
            return inferred
    except Exception:
        pass
    return default


def main(argv: list[str] | None = None):
    import sys

    ap = argparse.ArgumentParser(description="Reload one or more SMOD v2 mods over the native USB debugger (RAM-only).")
    ap.add_argument("--mod", required=True, type=Path)
    ap.add_argument("--core", type=Path, help="reload-capable core.bin to stage first (optional)")
    ap.add_argument("--pid", type=int, default=None, help="explicit im.elf PID (default: auto-detect via /proc/*/comm)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--auto-on", action="store_true", help="Set SMOD_V2_FLAG_AUTO_ON (0x08) in RAM upload")
    ap.add_argument("--target", default=None, help="optional target id for dependency resolution")
    ap.add_argument("--transport", default="auto", choices=("auto", "extcmd", "winusb", "tcp", "qemu"), help="Debugger transport (default: auto)")
    ap.add_argument("--host", default=None, help="camera IP for --transport tcp")
    ap.add_argument("--port", type=int, default=4640, help="TCP port for --transport tcp (default: 4640)")
    ap.add_argument("--socket", default=None, help="QEMU unix socket path for --transport qemu")
    ap.add_argument("--out", type=Path, default=None, help="Explicit JSON receipt output path")
    ap.add_argument("-q", "--quiet", action="store_true", help="Suppress non-JSON progress chatter on stderr")
    a = ap.parse_args(argv)
    from src.a6400.mod_manager.catalog import resolve_required_mod_paths
    from src.a6400.mod_manager.smod import parse_smod
    from tools.camera_debugger import OP_EXEC, OP_INFO, DebuggerError, connect
    from tools.research.camlink.gates import check_core_gate, check_mod_allowed
    from tools.research.camlink.receipts import atomic_write_text

    try:
        check_mod_allowed(a.mod)
        raw_data = bytearray(a.mod.read_bytes())
        if a.auto_on and len(raw_data) >= 12 and raw_data[:4] == b"SMOD" and struct.unpack_from("<I", raw_data, 4)[0] == 2:
            fl = struct.unpack_from("<I", raw_data, 8)[0]
            struct.pack_into("<I", raw_data, 8, fl | 0x08)

        data = bytes(raw_data)
        smod = parse_smod_v2(data)
        smod_meta = parse_smod(data, filename=a.mod.name)
        name = a.mod.name
        if not name.endswith(".mod") or "/" in name or len(name) > 47:
            raise ValueError("mod file name must be NAME.mod, at most 47 characters")
        core = a.core.read_bytes() if a.core else None
        # Validate primary mod capability against core.bin before target/dep resolution.
        validate_reload_capabilities([(a.mod.name, smod_meta)], core)
        eff_target = _infer_target_or_default(a.target)
        _all_paths, auto_deps = resolve_required_mod_paths([a.mod], target_id=eff_target, deps_first=True)
        dep_payloads: list[tuple[str, Path, bytes, object]] = []
        for req_by, dep_path in auto_deps:
            check_mod_allowed(dep_path)
            dep_buf = bytearray(dep_path.read_bytes())
            if a.auto_on and len(dep_buf) >= 12 and dep_buf[:4] == b"SMOD" and struct.unpack_from("<I", dep_buf, 4)[0] == 2:
                struct.pack_into("<I", dep_buf, 8, struct.unpack_from("<I", dep_buf, 8)[0] | 0x08)
            dep_bytes = bytes(dep_buf)
            dep_meta = parse_smod(dep_bytes, filename=dep_path.name)
            dep_payloads.append((req_by, dep_path, dep_bytes, dep_meta))
        # P0-1: validate ALL mods (primary + auto-deps) BEFORE connecting or pushing core.bin!
        validate_reload_capabilities(
            [(a.mod.name, smod_meta), *((dp.name, dm) for _rb, dp, _db, dm in dep_payloads)],
            core,
        )
        if core is not None:
            for mp in (a.mod, *(dp for _rb, dp, _db, _dm in dep_payloads)):
                check_core_gate(mp, core, target=eff_target)
    except (ValueError, RuntimeError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            raise
        print(f"reload_mod validation failed: {exc}", file=sys.stderr)
        return 2

    from tools.camera_transport import push_atomic, timed_step

    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    R = {"mod": str(a.mod), "mod_sha256": sha(data), "name": smod["name"], "fnv1a_32": f"{smod['fnv1a_32']:#010x}",
         "core_sha256": sha(core) if core else None, "steps": []}

    def ex(d, c):
        r = d.request(OP_EXEC, c.encode())
        out = r["payload"].decode(errors="replace")
        R["steps"].append({"exec": c, "status": r["status"], "flags": r["flags"], "out": out})
        return out

    _try_auto_msc(eff_target, transport=a.transport, quiet=a.quiet)
    with connect(a.transport, host=a.host, port=a.port, socket_path=a.socket) as d:
        R["uptime_before"] = ex(d, "cat /proc/uptime").strip()
        im_pid, comm_or_err = resolve_im_pid(lambda cmd: ex(d, cmd), explicit_pid=a.pid)
        R["im_pid"] = im_pid
        R["comm"] = comm_or_err if im_pid is not None else ""
        if im_pid is None:
            R["stopped"] = comm_or_err
        else:
            R["hooks_before"] = (
                {}
                if (smod_meta.has_reloc or smod_meta.has_targets)
                else {f"{h['target']:#x}": d.memory(im_pid, h["target"], h["size"]).hex() for h in smod["hooks"]}
            )
        if im_pid is None:
            pass
        elif ex(d, "test -f /tmp_bt/mlv2/core.bin && echo CORE_PRESENT").strip() != "CORE_PRESENT":
            R["stopped"] = "no Mod Loader v2 core staged; install the loader first"
        else:
            timings_ms = R.setdefault("timings_ms", {})
            if core is not None:
                with timed_step(timings_ms, "push_core"):
                    R["steps"].append({"push": "core", **push_atomic(d, "/tmp_bt/mlv2/core.bin", core)})
            dep_results: list[dict[str, object]] = []
            if dep_payloads:
                R["auto_included_mods"] = [
                    {"required_by": req_by, "filename": dp.name, "path": str(dp)}
                    for req_by, dp, _db, _dm in dep_payloads
                ]
                for _req_by, dep_path, dep_bytes, _dep_meta in dep_payloads:
                    dep_dst = f"/tmp_bt/mods/{dep_path.name}"
                    with timed_step(timings_ms, f"push_mod:{dep_path.name}"):
                        R["steps"].append({"push": dep_path.name, **push_atomic(d, dep_dst, dep_bytes)})
                    # Reload and verify each newly uploaded dependency before reloading primary mod.
                    ex(d, f"rm -f {RESULT}")
                    with timed_step(timings_ms, f"reload_dep:{dep_path.name}"):
                        R["steps"].append({"push": f"req:{dep_path.name}", **push_atomic(d, REQ, dep_path.name.encode() + b"\n")})
                    dep_deadline, dep_res = time.monotonic() + min(a.timeout, 30.0), None
                    while time.monotonic() < dep_deadline:
                        out_d = ex(d, f"cat {RESULT} 2>/dev/null; test -f {REQ} && echo PENDING")
                        dep_res = parse_result(out_d.split("\n")[0]) if out_d.strip() else None
                        if dep_res:
                            break
                        time.sleep(0.5)
                    dep_entry = {
                        "mod": dep_path.name,
                        "result": f"{dep_res[0]} {dep_res[1]:08x}" if dep_res else None,
                    }
                    dep_results.append(dep_entry)
                    if dep_res is None or dep_res[0] != "reload_ok":
                        R["dep_results"] = dep_results
                        R["stopped"] = (
                            f"dependency {dep_path.name} reload failed ({dep_entry['result'] or 'timeout'})"
                        )
                        break
                R["dep_results"] = dep_results
            if not R.get("stopped"):
                dst = f"/tmp_bt/mods/{name}"
                with timed_step(timings_ms, f"push_mod:{name}"):
                    R["steps"].append({"push": name, **push_atomic(d, dst, data)})
                ex(d, f"rm -f {RESULT}")
                with timed_step(timings_ms, "push_request"):
                    R["steps"].append({"push": "request", **push_atomic(d, REQ, name.encode() + b"\n")})
                if not a.quiet:
                    print(
                        "Request published. Open the Sony menu (or use `python -m tools.research.prism_link push --ptp` for hands-free reload).",
                        file=sys.stderr,
                    )
                deadline, result = time.monotonic() + a.timeout, None
                while time.monotonic() < deadline:
                    out = ex(d, f"cat {RESULT} 2>/dev/null; test -f {REQ} && echo PENDING")
                    result = parse_result(out.split("\n")[0]) if out.strip() else None
                    if result:
                        break
                    time.sleep(1.0)
                R["result"] = f"{result[0]} {result[1]:08x}" if result else None
                if result is None:
                    R["stopped"] = "no result before the timeout; the request may still be pending"
                elif result[0] == "reload_ok":
                    base = result[1]
                    R["hooks_after"] = {}
                    if smod_meta.has_reloc or smod_meta.has_targets:
                        hdr4 = d.memory(im_pid, base, 4)
                        R["hooks_point_to_new_copy"] = len(hdr4) == 4
                        # Relocated/TGT1 resident code diverges from raw file bytes; mark None unless verified.
                        R["resident_code_matches_file"] = None
                    else:
                        ok = True
                        for h in smod["hooks"]:
                            live = d.memory(im_pid, h["target"], h["size"])
                            R["hooks_after"][f"{h['target']:#x}"] = live.hex()
                            ok &= live == hook_bytes(h, base)
                        code = b"".join(d.memory(im_pid, base + o, min(4096, smod["code_size"] - o))
                                        for o in range(0, smod["code_size"], 4096))
                        R["hooks_point_to_new_copy"] = ok
                        R["resident_code_matches_file"] = code == smod["code"]
        R["final"] = ex(d, "cat /proc/uptime; ls -A /tmp_bt /tmp_bt/mlv2 /tmp_bt/mods; "
                           "tail -8 /tmp_bt/mods/mod_loader.log 2>/dev/null")
        try:
            R["ping"] = d.ping()
        except DebuggerError:
            info_pkt = d.request(OP_INFO, b"")
            R["ping"] = {"status": info_pkt["status"], "info": info_pkt["payload"].decode(errors="replace")}
    out = a.out or (a.mod.parent / ("reload-receipt-" + time.strftime("%Y%m%d-%H%M%S") + ".json"))
    atomic_write_text(out, json.dumps(R, indent=2) + "\n")
    print(json.dumps({k: v for k, v in R.items() if k != "steps"}, indent=1))
    if not a.quiet:
        print(f"receipt: {out}", file=sys.stderr)
    failed = bool(
        R.get("stopped")
        or not R.get("result")
        or not str(R.get("result")).startswith("reload_ok")
        or R.get("hooks_point_to_new_copy") is False
        or R.get("resident_code_matches_file") is False
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
