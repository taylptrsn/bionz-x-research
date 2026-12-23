#!/usr/bin/env python3
"""Policy-gated single-page /dev/mem reader (host wrapper for ro_page.c).

Enforces tools/devmem_policy.py BEFORE anything touches the camera:
  ALLOWED   -> proceeds
  GO        -> requires --go-ahead <reason> (the explicit per-address approval)
  FORBIDDEN -> always refused, even with --go-ahead

Flow mirrors the AGENTS.md safe-read procedure: optionally build the static
SIGBUS-guarded ro_page, push it over the USB/TCP debugger to /tmp_bt/ro_page,
read <=256 B from one page-aligned 4 KiB page, remove the helper, and verify
/proc/uptime is monotonic with a debugger ping. Bulk /dev/mem scans stay
forbidden on every path (E0314); this tool never uses read() on /dev/mem.

Usage (repository root):
    python -m tools.ro_page 0x035C6000 0xB8 8 [--go-ahead "reason"] [--build]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import camera_debugger as cd  # noqa: E402
from tools.devmem_policy import PAGE, Verdict, classify  # noqa: E402

RO_PAGE_SRC = ROOT / "tools" / "native_camera" / "ro_page.c"
RO_PAGE_BIN = ROOT / "artifacts" / "hardware" / "ro_page"
REMOTE_PATH = "/tmp_bt/ro_page"


def gate(pa: int, go_ahead: bool = False) -> Verdict:
    """Policy gate for one page-aligned /dev/mem read with a SIGBUS-catching reader."""
    if pa < 0 or pa > 0xFFFFFFFF:
        raise PermissionError(f"FORBIDDEN PA {pa:#x}: out of 32-bit range")
    v = classify(pa, PAGE, method="mmap", catching=True)
    if v.level == "ALLOWED" or (v.level == "GO" and go_ahead):
        return v
    hint = "" if v.level == "FORBIDDEN" else " (pass --go-ahead '<reason>' to acknowledge)"
    raise PermissionError(f"{v.level} PA 0x{pa:08x}: {v.reason}{hint}")


def ensure_binary(build: bool = False) -> Path:
    if build or not RO_PAGE_BIN.is_file():
        gcc = shutil.which("arm-linux-gnueabi-gcc")
        if not gcc:
            raise SystemExit(
                "arm-linux-gnueabi-gcc not found: run inside WSL/Ubuntu with "
                "gcc-arm-linux-gnueabi installed, or place a prebuilt static ro_page "
                f"at {RO_PAGE_BIN}")
        RO_PAGE_BIN.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([gcc, "-O2", "-Wall", "-Wextra", "-Werror", "-static",
                        str(RO_PAGE_SRC), "-o", str(RO_PAGE_BIN)], check=True)
    return RO_PAGE_BIN


def _uptime(dbg) -> int:
    text = dbg.read("/proc/uptime").decode(errors="replace").split()
    return int(float(text[0])) if text else 0


def _exec(dbg, cmd: str) -> str:
    result = dbg.request(cd.OP_EXEC, cmd.encode())
    if result["status"] != 0:
        raise RuntimeError(f"camera command failed ({result['status']}): {cmd}")
    return result["payload"].decode(errors="replace")


def read_page(pa: int, off: int, length: int, *, go_ahead: bool = False,
              transport: str = "auto", host: str | None = None, port: int = 4640,
              socket_path: str | None = None, build: bool = False) -> bytes:
    """Read `length` bytes at page PA + off through the policy gate (see module docstring)."""
    verdict = gate(pa, go_ahead)
    if pa % PAGE or not (0 < length <= 256) or off < 0 or off + length > PAGE:
        raise ValueError("ro_page reads 1..256 B inside one page-aligned 4 KiB page")
    print(f"devmem_policy: {verdict.level} PA 0x{pa:08x} - {verdict.reason}", file=sys.stderr)
    data = ensure_binary(build).read_bytes()
    with cd.connect(transport, host=host, port=port, socket_path=socket_path) as dbg:
        before = _uptime(dbg)
        result: bytes | None = None
        try:
            dbg.push(REMOTE_PATH, data)
            hexout = _exec(dbg, f"chmod 700 {REMOTE_PATH} && {REMOTE_PATH} {pa:#x} {off:#x} {length}")
            result = bytes.fromhex(hexout.strip())
            if len(result) != length:
                raise RuntimeError(f"ro_page returned {len(result)} of {length} bytes")
        finally:
            try:
                _exec(dbg, f"rm -f {REMOTE_PATH}")
            except Exception:
                pass
        after = _uptime(dbg)
        dbg.ping()
        if after < before:
            print(f"WARNING: /proc/uptime went backwards ({before} -> {after}); "
                  "the camera may have warm-rebooted during the read", file=sys.stderr)
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pa", type=lambda x: int(x, 0), help="page-aligned physical address, e.g. 0x035C6000")
    ap.add_argument("off", type=lambda x: int(x, 0), nargs="?", default=0, help="offset in page (default 0)")
    ap.add_argument("length", type=lambda x: int(x, 0), nargs="?", default=8, help="bytes to read, 1..256 (default 8)")
    ap.add_argument("--go-ahead", default="", metavar="REASON",
                    help="explicit per-address go-ahead for GO-classified pages")
    ap.add_argument("--build", action="store_true", help="rebuild the static ro_page binary")
    ap.add_argument("--transport", choices=("auto", "extcmd", "winusb", "tcp", "qemu"), default="auto")
    ap.add_argument("--host", default=None, help="camera IP/hostname for TCP transport")
    ap.add_argument("--port", type=int, default=4640)
    ap.add_argument("--socket", default=None, help="QEMU DWC3 unix socket path")
    args = ap.parse_args(argv)
    try:
        data = read_page(args.pa, args.off, args.length, go_ahead=bool(args.go_ahead),
                         transport=args.transport, host=args.host, port=args.port,
                         socket_path=args.socket, build=args.build)
    except PermissionError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(data.hex())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
