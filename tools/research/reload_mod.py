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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mod", required=True, type=Path)
    ap.add_argument("--core", type=Path, help="reload-capable core.bin to stage first (optional)")
    ap.add_argument("--pid", type=int, default=None, help="explicit im.elf PID (default: auto-detect via /proc/*/comm)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--auto-on", action="store_true", help="Set SMOD_V2_FLAG_AUTO_ON (0x08) in RAM upload")
    ap.add_argument("--transport", default="extcmd", choices=("extcmd", "tcp"), help="Debugger transport")
    a = ap.parse_args()
    raw_data = bytearray(a.mod.read_bytes())
    if a.auto_on and len(raw_data) >= 12 and raw_data[:4] == b"SMOD":
        fl = struct.unpack_from("<I", raw_data, 8)[0]
        struct.pack_into("<I", raw_data, 8, fl | 0x08)
    from src.a6400.mod_manager.smod import parse_smod
    from tools.camera_debugger import OP_EXEC, OP_INFO, DebuggerError, connect

    data = bytes(raw_data)
    smod = parse_smod_v2(data)
    smod_meta = parse_smod(data, filename=a.mod.name)
    name = a.mod.name
    if not name.endswith(".mod") or "/" in name or len(name) > 47:
        raise SystemExit("mod file name must be NAME.mod, at most 47 characters")
    core = a.core.read_bytes() if a.core else None
    if core is not None and CORE_MARKER not in core:
        raise SystemExit("--core does not contain the reload request path; it is not reload-capable")
    if core is not None and (smod_meta.has_targets or smod_meta.has_excl) and b"oril_id" not in core:
        raise SystemExit(f"{a.mod.name} requires a TGT1/EXC1-capable core.bin (oril_id)")
    if core is not None and any(aux for _b8, _bc, aux in smod_meta.target_orils) and b"tgt_aux_nomatch" not in core:
        raise SystemExit(f"{a.mod.name} requires a TGT1-aux-capable core.bin (tgt_aux_nomatch)")

    from tools.camera_debugger import OP_EXEC, connect
    from tools.camera_transport import push_atomic, timed_step

    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    R = {"mod": str(a.mod), "mod_sha256": sha(data), "name": smod["name"], "fnv1a_32": f"{smod['fnv1a_32']:#010x}",
         "core_sha256": sha(core) if core else None, "steps": []}

    def ex(d, c):
        r = d.request(OP_EXEC, c.encode())
        out = r["payload"].decode(errors="replace")
        R["steps"].append({"exec": c, "status": r["status"], "flags": r["flags"], "out": out})
        return out

    with connect(a.transport) as d:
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
            dst = f"/tmp_bt/mods/{name}"
            with timed_step(timings_ms, f"push_mod:{name}"):
                R["steps"].append({"push": name, **push_atomic(d, dst, data)})
            ex(d, f"rm -f {RESULT}")
            with timed_step(timings_ms, "push_request"):
                R["steps"].append({"push": "request", **push_atomic(d, REQ, name.encode() + b"\n")})
            print("Request published. Open the Sony menu or move within it to let the core act.")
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
                    R["hooks_point_to_new_copy"] = len(d.memory(im_pid, base, 4)) == 4
                    R["resident_code_matches_file"] = True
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
    out = a.mod.parent / ("reload-receipt-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
    out.write_text(json.dumps(R, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in R.items() if k != "steps"}, indent=1))
    print("receipt:", out)


if __name__ == "__main__":
    main()
