"""Shared camera debugger transport helpers (Phase 1, flasher robustness plan).

Provides reusable, fail-closed primitives extracted from ``tools/kits/opengate_a6400.py``
and extended with whole-file atomic upload (``push_atomic``):

* ``ResilientDebugger``: reconnects once and retries read-only operations only;
  writes (``push``, mutating ``OP_EXEC``) are never retried blindly.
* ``remote_sha256``: ``busybox sha256sum`` -> ``sha256sum`` -> bounded ``read_all`` fallback.
* ``push_atomic``: writes to a sibling ``.<name>.part`` file, verifies SHA-256 (with fallback),
  atomically ``mv -f`` into place, and on any failure cleans up ``.part`` and restarts the
  whole file rather than retrying an appended chunk.
* ``probe_transport``, ``read_text``, ``tail``, ``read_uptime``, ``find_im_pid``,
  ``read_memory``, ``timed_step``, ``UptimeTracker``, ``capture_failure_context``,
  and ``SimulatedTransportCamera`` for offline tests.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import posixpath
import re
import shlex
import struct
import threading
import time
import uuid
from typing import Any, Callable, Iterator

from tools.camera_debugger import (
    DebuggerError,
    OP_DMESG,
    OP_EXEC,
    OP_INFO,
    OP_MEM,
    OP_PING,
    OP_PS,
    OP_READ,
    OP_RING_DUMP,
    OP_RING_INFO,
    OP_THREADS,
    OP_USB_STATE,
    ProtocolError,
    _validate_camera_path,
)

_READONLY_OPS = frozenset({
    OP_INFO,
    OP_READ,
    OP_MEM,
    OP_PS,
    OP_THREADS,
    OP_USB_STATE,
    OP_DMESG,
    OP_RING_DUMP,
    OP_RING_INFO,
    OP_PING,
})

ENOENT = errno.ENOENT
MAX_LOG_BYTES = 262144
READONLY_EXEC_PREFIXES = (
    "cat ",
    "test -f ",
    "busybox sha256sum ",
    "sha256sum ",
    "busybox tail ",
    "ls ",
)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class TransportError(RuntimeError):
    """Raised when a camera transport operation or preflight check fails."""


def _is_readonly_exec(command: str) -> bool:
    """True only when ``command`` matches an allowlisted read-only prefix with no shell chaining/redirection."""
    if not command.startswith(READONLY_EXEC_PREFIXES):
        return False
    cleaned = command.replace("2>/dev/null", "")
    return not any(tok in cleaned for tok in (";", "|", "&", ">", "<", "`", "$(", "\n", "\r"))

def exec_text(dbg: Any, command: str) -> str:
    """Run ``OP_EXEC`` and return UTF-8 decoded stdout/stderr payload."""
    return dbg.request(OP_EXEC, command.encode("utf-8"))["payload"].decode("utf-8", "replace")


def read_text_checked(dbg: Any, path: str, limit: int = MAX_LOG_BYTES) -> tuple[str | None, bool]:
    """Read a small camera file through ``OP_READ``; return ``(text, truncated)`` or ``(None, False)`` on ``ENOENT``."""
    try:
        data, truncated = dbg.read_all(path, limit=limit)
    except Exception as exc:
        if getattr(exc, "status", None) == -ENOENT:
            return None, False
        raise
    return data.decode("utf-8", "replace"), bool(truncated)


def read_text(dbg: Any, path: str, limit: int = MAX_LOG_BYTES) -> str | None:
    """Read a small camera file through ``OP_READ``; return ``None`` on ``ENOENT``."""
    text, truncated = read_text_checked(dbg, path, limit=limit)
    if text is None:
        return None
    return text + ("\n[truncated]" if truncated else "")


def tail(text: str | None, lines: int) -> list[str]:
    """Return the last ``lines`` non-empty lines of ``text``."""
    if lines <= 0:
        return []
    return (text or "").strip().splitlines()[-lines:]


def read_uptime(dbg: Any) -> float:
    """Read monotonic camera uptime in seconds from ``/proc/uptime``."""
    text = read_text(dbg, "/proc/uptime", 64) or ""
    parts = text.split()
    if not parts:
        raise TransportError("could not read /proc/uptime")
    return float(parts[0])


def find_im_pid(dbg: Any) -> int:
    """Resolve the single ``im.elf`` PID via ``OP_PS``."""
    listing = dbg.request(OP_PS)["payload"].decode("utf-8", "replace")
    pids = [
        int(p[0])
        for p in (line.strip().split(None, 1) for line in listing.splitlines())
        if len(p) == 2 and p[0].isdigit() and p[1].strip() == "im.elf"
    ]
    if len(pids) != 1:
        raise TransportError(f"expected exactly one im.elf process, found {pids}")
    return pids[0]


def remote_sha256_with_method(
    dbg: Any,
    path: str,
    size: int | None = None,
) -> tuple[str | None, str]:
    """Return ``(sha256_hex | None, method)`` for a camera file.

    Tries ``busybox sha256sum`` first (unlinked applet on BusyBox 1.13.4, E0757/E2763),
    then bare ``sha256sum``, then falls back to a bounded ``read_all`` hash.
    """
    quoted = shlex.quote(path)
    for method, command in (
        ("busybox_sha256sum", f"busybox sha256sum {quoted} 2>/dev/null"),
        ("sha256sum", f"sha256sum {quoted} 2>/dev/null"),
    ):
        try:
            out = exec_text(dbg, command).strip().split()
        except Exception:
            out = []
        if out and _SHA256_RE.fullmatch(out[0]):
            return out[0], method
    limit = (size + 1) if size is not None else 2 * 1024 * 1024
    try:
        data, truncated = dbg.read_all(path, limit=limit)
    except Exception as exc:
        if getattr(exc, "status", None) == -ENOENT:
            return None, "missing"
        raise
    if truncated:
        return None, "truncated"
    return hashlib.sha256(data).hexdigest(), "read_all"


def remote_sha256(dbg: Any, path: str, size: int | None = None) -> str | None:
    """Return SHA-256 hex digest of a camera file, or ``None`` if absent/truncated."""
    digest, _method = remote_sha256_with_method(dbg, path, size=size)
    return digest


def probe_transport(dbg: Any, *, require_mem: bool = True) -> dict[str, Any]:
    """Query ``OP_INFO`` and return transport metadata (``transport``, ``pid``, ``ops``)."""
    info = dbg.request(OP_INFO)["payload"].decode("utf-8", "replace")
    fields = dict(token.split("=", 1) for token in info.split() if "=" in token)
    transport = fields.get("transport", "unknown")
    ops = fields.get("ops")
    ops_list = ops.split(",") if ops else None
    result = {"transport": transport, "pid": fields.get("pid"), "ops": ops_list}
    if require_mem and transport == "tcp" and (ops_list is None or "mem" not in ops_list):
        raise TransportError(
            "the camera's tcp_debugd has no OP_MEM, so the hook and screen sites cannot be read. "
            "Start tcp-debugd-build-8 or later (custom_os/launcher/build_tcp_debugd_wsl.sh)"
        )
    return result


class ResilientDebugger:
    """Debugger proxy that reconnects once and repeats read-only requests after a dropped link.

    Writes (``push``, non-allowlisted ``OP_EXEC``) are never repeated automatically.
    """

    def __init__(self, opener: Callable[[], Any]):
        self._opener = opener
        self._cm: Any = None
        self.dbg: Any = None
        self.retries = 0
        self._lock = threading.RLock()
        self._open()

    def _open(self, attempts: int = 3) -> None:
        for attempt in range(attempts):
            cm = None
            try:
                cm = self._opener()
                dbg = cm.__enter__()
                self._cm = cm
                self.dbg = dbg
                return
            except OSError:
                if cm is not None:
                    with contextlib.suppress(Exception):
                        cm.__exit__(None, None, None)
                self._cm = None
                if attempt == attempts - 1:
                    raise
                self.retries += 1
                time.sleep(1.0 + attempt)
            except BaseException:
                if cm is not None:
                    with contextlib.suppress(Exception):
                        cm.__exit__(None, None, None)
                self._cm = None
                raise

    def close(self) -> None:
        with self._lock:
            if self._cm is not None:
                with contextlib.suppress(Exception):
                    self._cm.__exit__(None, None, None)
                self._cm = None

    def _retry(self, call: Callable[[], Any], retryable: bool) -> Any:
        with self._lock:
            try:
                return call()
            except OSError:
                if not retryable:
                    raise
                self.retries += 1
                self.close()
                time.sleep(0.5)
                self._open()
                return call()

    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0) -> dict[str, Any]:
        retryable = (op in _READONLY_OPS) or (op == OP_EXEC and _is_readonly_exec(payload.decode("utf-8", "replace")))
        return self._retry(lambda: self.dbg.request(op, payload, arg0, arg1), retryable)

    def read_all(self, path: str, limit: int = 2 * 1024 * 1024) -> tuple[bytes, bool]:
        return self._retry(lambda: self.dbg.read_all(path, limit), True)

    def memory(self, pid: int, address: int, size: int) -> bytes:
        return self._retry(lambda: self.dbg.memory(pid, address, size), True)

    def push(self, path: str, data: bytes) -> dict[str, Any]:
        with self._lock:
            if self._cm is None:
                self._open()
            return self.dbg.push(path, data)

    def ping(self) -> str:
        return self._retry(lambda: self.dbg.ping(), True)

    def dmesg(self) -> Any:
        return self._retry(lambda: self.dbg.dmesg(), True)

    def usb_state(self) -> str:
        return self._retry(lambda: self.dbg.usb_state(), True)

    def ring_info(self) -> str:
        return self._retry(lambda: self.dbg.ring_info(), True)

    def ring_dump(self, limit: int = 0x20000) -> Any:
        return self._retry(lambda: self.dbg.ring_dump(limit), True)

    def ring_capture(self) -> Any:
        return self._retry(lambda: self.dbg.ring_capture(), True)

    def recover(self) -> str:
        # Mutating recovery action: never retried automatically.
        with self._lock:
            if self._cm is None:
                self._open()
            return self.dbg.recover()


def read_memory(dbg: Any, pid: int, address: int, size: int, chunk: int = 4000) -> bytes:
    """Read ``size`` bytes of process memory in bounded chunks."""
    out = bytearray()
    while len(out) < size:
        n = min(chunk, size - len(out))
        piece = dbg.memory(pid, address + len(out), n)
        if not piece:
            raise TransportError(
                f"Short process-memory read for pid={pid} addr={address + len(out):#x}: got 0 bytes"
            )
        out.extend(piece)
    return bytes(out)


@contextlib.contextmanager
def timed_step(timings_ms: dict[str, float], step: str) -> Iterator[None]:
    """Record elapsed wall time in milliseconds under ``timings_ms[step]``."""
    start = time.perf_counter()
    try:
        yield
    finally:
        timings_ms[step] = round((time.perf_counter() - start) * 1000.0, 1)


class UptimeTracker:
    """Detect camera restarts by monotonic ``/proc/uptime`` comparison."""

    def __init__(self, initial: float | None = None):
        self.start = initial
        self.last = initial

    def sample(self, dbg: Any) -> tuple[float, bool]:
        current = read_uptime(dbg)
        if self.start is None:
            self.start = current
        restarted = self.last is not None and current < self.last
        self.last = current
        return current, restarted


def capture_failure_context(
    dbg: Any,
    *,
    loader_log: str = "/tmp_bt/mods/mod_loader.log",
    reload_result: str = "/tmp_bt/mlv2/reload.result",
) -> dict[str, Any]:
    """Collect non-blocking read-only diagnostic context (uptime, dmesg tail, loader log tail, reload result)."""
    ctx: dict[str, Any] = {}
    errors: dict[str, str] = {}
    try:
        ctx["uptime_s"] = read_uptime(dbg)
    except Exception as exc:
        errors["uptime"] = f"{type(exc).__name__}: {exc}"
    klog_lines: list[str] = []
    if hasattr(dbg, "dmesg"):
        try:
            res = dbg.dmesg()
            raw = res[0] if isinstance(res, tuple) else res
            txt = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
            klog_lines = tail(txt, 40)
        except Exception as exc:
            errors["dmesg"] = f"{type(exc).__name__}: {exc}"
    else:
        try:
            klog_lines = tail(exec_text(dbg, "dmesg"), 40)
        except Exception as exc:
            errors["dmesg"] = f"{type(exc).__name__}: {exc}"
    ctx["klog_tail"] = klog_lines
    try:
        txt_l, trunc_l = read_text_checked(dbg, loader_log, 32768)
        ctx["loader_log_tail"] = tail(txt_l, 20)
        if trunc_l:
            ctx["loader_log_truncated"] = True
    except Exception as exc:
        errors["loader_log"] = f"{type(exc).__name__}: {exc}"
    try:
        rr = read_text(dbg, reload_result, 256)
        if rr is not None:
            ctx["reload_result"] = rr.strip()
    except Exception as exc:
        errors["reload_result"] = f"{type(exc).__name__}: {exc}"
    if errors:
        ctx["errors"] = errors
    return ctx


def _part_path(path: str, unique: bool = False) -> str:
    _validate_camera_path(path)
    parent = posixpath.dirname(path)
    name = posixpath.basename(path)
    if not name:
        raise ValueError(f"Expected a file path, got {path!r}")
    suffix = f".{uuid.uuid4().hex}.part" if unique else ".part"
    return posixpath.join(parent, f".{name}{suffix}")


def push_atomic(
    dbg: Any,
    path: str,
    data: bytes,
    *,
    max_attempts: int = 2,
    check_uptime: bool = True,
    unique_part: bool = False,
) -> dict[str, Any]:
    """Atomically upload ``data`` to ``path`` via a sibling ``.<name>.part`` file.

    On any error during upload or hash verification, deletes ``.part`` and restarts
    the whole file (never re-sending an individual appended chunk). Verifies integrity
    via ``remote_sha256`` (``busybox sha256sum`` -> ``sha256sum`` -> ``read_all`` fallback)
    before atomic ``mv -f``.

    With ``unique_part``, each invocation stages to its own sibling file so
    concurrent uploads to the same destination cannot share staging bytes.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    part = _part_path(path, unique_part)
    expected_sha = hashlib.sha256(data).hexdigest()
    quoted_part = shlex.quote(part)
    quoted_dst = shlex.quote(path)

    uptime_before = read_uptime(dbg) if check_uptime else None
    last_exc: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            # Prefer raw chunk write when available so we verify once via remote_sha256
            # instead of doing a redundant full read_all inside Debugger.push().
            writer = getattr(dbg, "_write_chunks", None)
            if writer is None and getattr(dbg, "dbg", None) is not None:
                writer = getattr(dbg.dbg, "_write_chunks", None)
            if callable(writer):
                writer(part, data)
            else:
                dbg.push(part, data)

            if uptime_before is not None:
                uptime_now = read_uptime(dbg)
                if uptime_now < uptime_before:
                    with contextlib.suppress(Exception):
                        exec_text(dbg, f"rm -f {quoted_part}")
                    raise TransportError(
                        f"camera restarted during upload of {path} "
                        f"(uptime {uptime_before:.2f}s -> {uptime_now:.2f}s)"
                    )

            actual_sha, method = remote_sha256_with_method(dbg, part, size=len(data))
            if actual_sha != expected_sha:
                raise ProtocolError(
                    f"Upload hash mismatch for {path}: expected {expected_sha}, got {actual_sha} ({method})"
                )

            mv_res = dbg.request(OP_EXEC, f"mv -f {quoted_part} {quoted_dst}".encode("utf-8"))
            if mv_res.get("status") or mv_res.get("flags"):
                raise DebuggerError(mv_res.get("status") or -5, mv_res.get("payload", b""))

            return {
                "bytes": len(data),
                "sha256": expected_sha,
                "verified_by": method,
                "attempts": attempt,
                "readback_verified": True,
            }
        except TransportError:
            with contextlib.suppress(Exception):
                exec_text(dbg, f"rm -f {quoted_part}")
            raise
        except Exception as exc:
            last_exc = exc
            with contextlib.suppress(Exception):
                exec_text(dbg, f"rm -f {quoted_part}")
            if attempt >= max_attempts:
                raise
    assert last_exc is not None
    raise last_exc



REQ_MAGIC_ML2Q = 0x5132484D
SHIM_CAP_BYTES = 2048
MAX_SHIM_RELOCS = 256


def parse_mlv2_request(
    req_bytes: bytes,
    *,
    testcmd_bias: int = 0,
    view_bias: int = 0,
) -> dict[str, Any] | None:
    """Parse an ``ML2Q`` v1/v2 guard request and return relocated shim expectations.

    Returns ``None`` if ``req_bytes`` is malformed, or if a v1 request is used with
    non-zero ASLR bias (matching ``mlv2_guard.c`` fail-closed semantics).
    """
    if len(req_bytes) < 36:
        return None
    hdr = struct.unpack_from("<9I", req_bytes, 0)
    magic, version, shim_addr, shim_len = hdr[0], hdr[1], hdr[2], hdr[3]
    entries = (hdr[4], hdr[5], hdr[6])
    n_v1 = hdr[8]
    if magic != REQ_MAGIC_ML2Q or version not in (1, 2):
        return None
    if not shim_len or shim_len > SHIM_CAP_BYTES or (shim_len & 3) or not (1 <= n_v1 <= 4):
        return None
    if version == 1 and (testcmd_bias != 0 or view_bias != 0):
        return None
    shim_off = 36 + 12 * n_v1
    if len(req_bytes) < shim_off + shim_len:
        return None
    shim = bytearray(req_bytes[shim_off:shim_off + shim_len])
    if shim[:4] != b"\x00\x00\x00\x00":
        return None
    rel_off = shim_off + shim_len
    if version == 2:
        if len(req_bytes) < rel_off + 4:
            return None
        n_relocs = struct.unpack_from("<I", req_bytes, rel_off)[0]
        if n_relocs > MAX_SHIM_RELOCS or len(req_bytes) != rel_off + 4 + 4 * n_relocs:
            return None
        relocs = struct.unpack_from(f"<{n_relocs}I", req_bytes, rel_off + 4)
        for rel in relocs:
            off = rel & 0x3FFFFFFF
            kind = rel >> 30
            if off < 4 or off + 4 > shim_len or (off & 3) or kind > 1:
                return None
            bias = testcmd_bias if kind == 0 else view_bias
            word = (struct.unpack_from("<I", shim, off)[0] + bias) & 0xFFFFFFFF
            struct.pack_into("<I", shim, off, word)
    elif len(req_bytes) != rel_off:
        return None
    return {
        "version": version,
        "shim_addr": shim_addr,
        "live_shim_addr": (shim_addr + testcmd_bias) & 0xFFFFFFFF,
        "shim_len": shim_len,
        "entries": entries,
        "relocated_shim": bytes(shim),
    }


def verify_live_v2_shim(
    dbg: Any,
    im_pid: int,
    req_bytes: bytes,
    *,
    testcmd_bias: int = 0,
    view_bias: int = 0,
) -> dict[str, Any]:
    """Read live shim bytes from ``im.elf`` and verify ``live[4:] == expected[4:]``.

    Matches ``mlv2_guard.c`` line 531 (bytes 0..3 hold the runtime ``core_ptr`` slot).
    """
    parsed = parse_mlv2_request(req_bytes, testcmd_bias=testcmd_bias, view_bias=view_bias)
    if parsed is None:
        return {"matched": False, "reason": "invalid_or_unrelocatable_request"}
    try:
        live = read_memory(dbg, im_pid, parsed["live_shim_addr"], parsed["shim_len"])
    except Exception as exc:
        return {"matched": False, "reason": f"shim_read_failed: {exc}"}
    if len(live) != parsed["shim_len"]:
        return {"matched": False, "reason": "short_shim_read"}
    expected_tail = parsed["relocated_shim"][4:]
    live_tail = live[4:]
    expected_sha = hashlib.sha256(expected_tail).hexdigest()
    live_sha = hashlib.sha256(live_tail).hexdigest()
    return {
        "matched": live_tail == expected_tail,
        "live_shim_addr": hex(parsed["live_shim_addr"]),
        "shim_len": parsed["shim_len"],
        "expected_sha256": expected_sha,
        "live_sha256": live_sha,
    }


class SimulatedTransportCamera:
    """Minimal simulated camera debugger for offline transport unit tests."""

    def __init__(
        self,
        *,
        im_pid: int = 162,
        has_busybox_sha256: bool = True,
        has_bare_sha256: bool = False,
        transport: str = "usb",
        ops: str = "info,read,exec,mem,ps",
    ):
        self.im_pid = im_pid
        self.has_busybox_sha256 = has_busybox_sha256
        self.has_bare_sha256 = has_bare_sha256
        self.uptime = 120.0
        self.files: dict[str, bytes] = {}
        self.mem: dict[int, int] = {}
        self.commands: list[str] = []
        self.read_all_calls: list[str] = []
        self.info = f"protocol=2 pid=99 transport={transport}\nops={ops}\n"
        self.fail_next_exec_count = 0
        self.corrupt_next_sha = False
        self.restart_on_next_write = False

    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0) -> dict[str, Any]:
        if op == OP_PS:
            return {"payload": f"  1 init\n{self.im_pid} im.elf\n".encode(), "status": 0, "flags": 0}
        if op == OP_INFO:
            return {"payload": self.info.encode(), "status": 0, "flags": 0}
        command = payload.decode("utf-8", "replace")
        self.commands.append(command)
        self.uptime += 0.1
        if self.fail_next_exec_count > 0 and command.startswith("echo -ne "):
            self.fail_next_exec_count -= 1
            raise OSError("simulated lost USB reply during chunk write")

        out = ""
        if command.startswith("busybox sha256sum "):
            if self.has_busybox_sha256:
                path = shlex.split(command)[2]
                if path in self.files:
                    digest = "f" * 64 if self.corrupt_next_sha else hashlib.sha256(self.files[path]).hexdigest()
                    self.corrupt_next_sha = False
                    out = f"{digest}  {path}\n"
        elif command.startswith("sha256sum "):
            if self.has_bare_sha256:
                path = shlex.split(command)[1]
                if path in self.files:
                    digest = "f" * 64 if self.corrupt_next_sha else hashlib.sha256(self.files[path]).hexdigest()
                    self.corrupt_next_sha = False
                    out = f"{digest}  {path}\n"
        elif command.startswith("echo -ne "):
            # Parse `echo -ne '<escaped>' (>|>>) <path>`
            parts = shlex.split(command)
            escaped, redir, path = parts[2], parts[3], parts[4]
            raw = bytes(int(h, 16) for h in escaped.split("\\x")[1:]) if escaped else b""
            if self.restart_on_next_write:
                self.restart_on_next_write = False
                self.uptime = 2.0
            if redir == ">":
                self.files[path] = raw
            else:
                self.files[path] = self.files.get(path, b"") + raw
        elif command.startswith("mv -f "):
            parts = shlex.split(command)
            self.files[parts[3]] = self.files.pop(parts[2])
        elif command.startswith("rm -f "):
            for target in shlex.split(command)[2:]:
                self.files.pop(target, None)
        elif command.startswith(("busybox tail ", "busybox dmesg", "dmesg")):
            out = "sim dmesg line\n"
        return {"payload": out.encode("utf-8"), "status": 0, "flags": 0}

    def _write_chunks(self, path: str, data: bytes) -> None:
        quoted = shlex.quote(path)
        chunks = [data[i:i + 768] for i in range(0, len(data), 768)] or [b""]
        for index, chunk in enumerate(chunks):
            escaped = "".join(f"\\x{b:02x}" for b in chunk)
            cmd = "echo -ne " + shlex.quote(escaped) + (" > " if index == 0 else " >> ") + quoted
            res = self.request(OP_EXEC, cmd.encode("utf-8"))
            if res["status"] or res["flags"]:
                raise DebuggerError(res["status"] or -5, res["payload"])

    def push(self, path: str, data: bytes) -> dict[str, Any]:
        self._write_chunks(path, data)
        actual, truncated = self.read_all(path, max(1, len(data) + 1))
        if truncated or actual != data:
            raise ProtocolError("Upload read-back mismatch")
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "readback_verified": True}

    def read_all(self, path: str, limit: int = 2 * 1024 * 1024) -> tuple[bytes, bool]:
        self.read_all_calls.append(path)
        if path == "/proc/uptime":
            self.uptime += 0.1
            return f"{self.uptime:.2f} 10.00\n".encode(), False
        if path not in self.files:
            err = DebuggerError(-ENOENT, b"ENOENT")
            err.status = -ENOENT
            raise err
        data = self.files[path]
        return data[:limit], len(data) > limit

    def memory(self, pid: int, address: int, size: int) -> bytes:
        return bytes(self.mem.get(address + i, 0) for i in range(size))

    def ping(self) -> str:
        return "PONG"
