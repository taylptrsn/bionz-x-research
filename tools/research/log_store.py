"""Verified gzip compression for large run-directory text logs, with transparent readers.

  python -m tools.research.log_store compress artifacts/a6700-boot/f25-* [--min-bytes N] [--dry-run]
  python -m tools.research.log_store verify   artifacts/a6700-boot/f25-*

A log ``X`` becomes ``X.gz`` (plain gzip: ``zcat``, ``rg -z``, ``gzip -dc`` all work).  The original is
deleted only after the ``.gz`` was written, streamed back and found to have the identical SHA-256 and size,
fsynced and atomically renamed.  The directory gets a sidecar ``compressed.json`` that keeps the ORIGINAL
SHA-256/size next to the ``.gz`` ones, so a receipt hash stays provable after compression (no hash is
refreshed; the original hash is carried over verbatim).

Readers use ``open_log(path)`` / ``read_log_text(path)``: ``path`` if it exists, else ``path.gz``.

Safety rules of ``compress_file`` (nothing is compressed while it could still be written):
  * only text-log suffixes (``.log .out .err .txt .jsonl .trace``); never firmware, images, snapshots, ``.bin``;
  * refuses a file open by any process (``lsof``, or ``/proc/*/fd`` on Linux; skipped with a warning on Windows)
    and a file modified within ``min_age_s`` (default 10 minutes);
  * refuses if the file changes while it is being compressed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Iterable, Iterator

TOOL_VERSION = "log_store/1"
SIDECAR = "compressed.json"
DEFAULT_MIN_BYTES = 8 * 1024 * 1024
DEFAULT_MIN_AGE_S = 10 * 60
COMPRESSIBLE_SUFFIXES = (".log", ".out", ".err", ".txt", ".jsonl", ".trace")
# Path segments the backfill never descends into (inputs, firmware work areas, maps).
DENY_SEGMENTS = ("usr_full", "appfw-work", "strmap", "firmware", "dumps", "snapshots", "venv", ".git")
CHUNK = 1024 * 1024


class CompressRefused(Exception):
    """A safety rule forbids compressing this file (reason in the message)."""


# --------------------------------------------------------------------------- readers
def resolve_log(path: str | os.PathLike) -> Path | None:
    """``path`` if it exists, else ``path.gz`` if that exists, else None."""
    p = Path(path)
    if p.exists():
        return p
    gz = p.with_name(p.name + ".gz")
    return gz if gz.exists() else None


def log_exists(path: str | os.PathLike) -> bool:
    return resolve_log(path) is not None


def open_log(path: str | os.PathLike, mode: str = "rt", encoding: str | None = None,
             errors: str | None = None) -> IO:
    """Open a log for reading, plain or ``.gz``.  Raises FileNotFoundError if neither exists."""
    if any(c in mode for c in "wax+"):
        raise ValueError("open_log is read-only")
    p = Path(path)
    for cand in (p, p.with_name(p.name + ".gz")):
        try:
            if cand.suffix == ".gz":
                return gzip.open(cand, mode if "t" in mode or "b" in mode else mode + "t",
                                 encoding=None if "b" in mode else encoding,
                                 errors=None if "b" in mode else errors)
            return open(cand, mode, encoding=None if "b" in mode else encoding,
                        errors=None if "b" in mode else errors)
        except FileNotFoundError:
            continue
    raise FileNotFoundError(f"{p} (nor {p.name}.gz)")


def read_log_text(path: str | os.PathLike, errors: str = "replace") -> str:
    with open_log(path, "rt", errors=errors) as fh:
        return fh.read()


def read_log_bytes(path: str | os.PathLike) -> bytes:
    with open_log(path, "rb") as fh:
        return fh.read()


def tail_log_bytes(path: str | os.PathLike, n: int) -> bytes:
    """Last ``n`` bytes of the (decompressed) log; a .gz is streamed, a plain file is seeked."""
    p = resolve_log(path)
    if p is None:
        raise FileNotFoundError(str(path))
    if p.suffix != ".gz":
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - n))
            return f.read()
    tail = b""
    with gzip.open(p, "rb") as f:
        while chunk := f.read(CHUNK):
            tail = (tail + chunk)[-n:]
    return tail


def iter_log_lines(path: str | os.PathLike, errors: str = "replace") -> Iterator[str]:
    with open_log(path, "rt", errors=errors) as fh:
        yield from fh


# --------------------------------------------------------------------------- hashing
def _sha256_file(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _sha256_gz(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with gzip.open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


# --------------------------------------------------------------------------- open-file check
def _open_by_process_windows(path: Path) -> list[int] | None:
    """Detect open handles on Windows via Restart Manager, with CreateFileW fallback."""
    import ctypes
    from ctypes import wintypes

    target = str(Path(path).resolve())

    # 1. Try Windows Restart Manager (rstrtmgr.dll) for exact holder PIDs.
    try:
        rstrtmgr = ctypes.WinDLL("rstrtmgr", use_last_error=True)

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class _RM_UNIQUE_PROCESS(ctypes.Structure):
            _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", _FILETIME)]

        class _RM_PROCESS_INFO(ctypes.Structure):
            _fields_ = [
                ("Process", _RM_UNIQUE_PROCESS),
                ("strAppName", wintypes.WCHAR * 256),
                ("strServiceShortName", wintypes.WCHAR * 64),
                ("ApplicationType", wintypes.DWORD),
                ("AppStatus", wintypes.ULONG),
                ("TSSessionId", wintypes.DWORD),
                ("bRestartable", wintypes.BOOL),
            ]

        session_handle = wintypes.DWORD(0)
        session_key = ctypes.create_unicode_buffer(64)
        if rstrtmgr.RmStartSession(ctypes.byref(session_handle), 0, session_key) == 0:
            try:
                res_arr = (wintypes.LPCWSTR * 1)(target)
                if rstrtmgr.RmRegisterResources(session_handle, 1, res_arr, 0, None, 0, None) == 0:
                    needed = wintypes.UINT(0)
                    count = wintypes.UINT(0)
                    reasons = wintypes.DWORD(0)
                    err = rstrtmgr.RmGetList(
                        session_handle, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons)
                    )
                    if err == 0 and needed.value == 0:
                        pass  # Fall through to CreateFileW check for non-RM handles
                    elif err == 234 and needed.value > 0:  # ERROR_MORE_DATA
                        buf = (_RM_PROCESS_INFO * needed.value)()
                        count.value = needed.value
                        err2 = rstrtmgr.RmGetList(
                            session_handle, ctypes.byref(needed), ctypes.byref(count), buf, ctypes.byref(reasons)
                        )
                        if err2 == 0 and count.value > 0:
                            return sorted({int(buf[i].Process.dwProcessId) for i in range(count.value)})
            finally:
                rstrtmgr.RmEndSession(session_handle)
    except OSError:
        pass

    # 2. Fallback: CreateFileW with dwShareMode=0 detects exclusive lock / active writer.
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        handle = kernel32.CreateFileW(
            target,
            0x80000000,  # GENERIC_READ
            0,           # dwShareMode=0 (exclusive probe)
            None,
            3,           # OPEN_EXISTING
            0x00000080,  # FILE_ATTRIBUTE_NORMAL
            None,
        )
        invalid_handle = wintypes.HANDLE(-1).value
        if handle == invalid_handle:
            last_err = ctypes.get_last_error()
            if last_err == 32:  # ERROR_SHARING_VIOLATION
                return [-1]
            return None
        kernel32.CloseHandle(handle)
        return []
    except OSError:
        return None


def open_by_process(path: Path) -> list[int] | None:
    """PIDs that hold ``path`` open; [] if none; None if the check cannot run on this host."""
    if os.name == "nt":
        return _open_by_process_windows(path)
    if shutil.which("lsof"):
        r = subprocess.run(["lsof", "-t", "--", str(path)], capture_output=True, text=True)
        return [int(x) for x in r.stdout.split() if x.isdigit()]
    proc = Path("/proc")
    if proc.is_dir():
        target, pids = os.path.realpath(path), []
        for d in proc.iterdir():
            if not d.name.isdigit():
                continue
            try:
                for fd in (d / "fd").iterdir():
                    if os.path.realpath(fd) == target:
                        pids.append(int(d.name))
                        break
            except OSError:
                continue
        return pids
    return None


# --------------------------------------------------------------------------- sidecar
def sidecar_path(directory: Path) -> Path:
    return Path(directory) / SIDECAR


def read_sidecar(directory: Path) -> dict:
    try:
        return json.loads(sidecar_path(directory).read_text())
    except (OSError, ValueError):
        return {}


def _write_sidecar(directory: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".compressed.", suffix=".tmp", dir=directory)
    try:
        os.fchmod(fd, 0o644) if hasattr(os, "fchmod") else None
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, sidecar_path(directory))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- compression
@dataclass
class CompressResult:
    path: str
    original_bytes: int
    gz_bytes: int
    original_sha256: str
    gz_sha256: str

    @property
    def ratio(self) -> float:
        return self.original_bytes / self.gz_bytes if self.gz_bytes else 0.0


def _fsync_dir(directory: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_compressible(path: Path, min_bytes: int, min_age_s: float, now: float | None = None) -> None:
    """Raise CompressRefused unless ``path`` may be compressed.  Pure policy; no writes."""
    now = time.time() if now is None else now
    if path.is_symlink() or not path.is_file():
        raise CompressRefused("not a regular file")
    if path.suffix not in COMPRESSIBLE_SUFFIXES:
        raise CompressRefused(f"suffix {path.suffix or '(none)'} is not a text-log suffix")
    if any(seg in DENY_SEGMENTS for seg in path.resolve().parts):
        raise CompressRefused("protected path segment")
    st = path.stat()
    if st.st_size < min_bytes:
        raise CompressRefused(f"{st.st_size} bytes < min {min_bytes}")
    if now - st.st_mtime < min_age_s:
        raise CompressRefused(f"modified {now - st.st_mtime:.0f} s ago (< {min_age_s:.0f} s)")
    if path.with_name(path.name + ".gz").exists():
        raise CompressRefused(f"{path.name}.gz already exists")
    holders = open_by_process(path)
    if holders is None:
        warnings.warn(f"cannot check whether {path} is open on this host; relying on the age rule")
    elif holders:
        raise CompressRefused(f"open by pid {holders}")


def compress_file(path: str | os.PathLike, min_bytes: int = DEFAULT_MIN_BYTES,
                  min_age_s: float = DEFAULT_MIN_AGE_S, level: int = 6) -> CompressResult:
    """Compress ``path`` to ``path.gz`` (verified) and delete the original.  Raises CompressRefused."""
    path = Path(path)
    check_compressible(path, min_bytes, min_age_s)
    before = path.stat()
    gz = path.with_name(path.name + ".gz")
    tmp = path.with_name(f".{path.name}.gz.tmp{os.getpid()}")
    try:
        h = hashlib.sha256()
        n = 0
        with open(path, "rb") as src, open(tmp, "wb") as raw:
            # mtime=0 and no embedded name: the .gz is a pure function of the content.
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=level, mtime=0) as out:
                while chunk := src.read(CHUNK):
                    h.update(chunk)
                    n += len(chunk)
                    out.write(chunk)
            raw.flush()
            os.fsync(raw.fileno())
        orig_sha = h.hexdigest()
        back_sha, back_n = _sha256_gz(tmp)
        if (back_sha, back_n) != (orig_sha, n):
            raise RuntimeError(f"verification failed for {path}: read-back {back_sha}/{back_n} != {orig_sha}/{n}")
        after = path.stat()
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns) or after.st_size != n:
            raise CompressRefused("file changed while it was compressed")
        gz_sha, gz_n = _sha256_file(tmp)
        os.replace(tmp, gz)
        _fsync_dir(path.parent)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    side = read_sidecar(path.parent)
    side[path.name] = {"original_sha256": orig_sha, "original_bytes": n, "gz_sha256": gz_sha,
                       "gz_bytes": gz_n, "compressed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                       "tool_version": TOOL_VERSION}
    _write_sidecar(path.parent, side)   # the sidecar exists before the original is removed
    path.unlink()
    return CompressResult(str(path), n, gz_n, orig_sha, gz_sha)


def verify_dir(directory: str | os.PathLike) -> list[tuple[str, bool, str]]:
    """Re-check every sidecar entry: the .gz bytes, then the decompressed SHA-256 and size."""
    directory = Path(directory)
    out = []
    for name, e in sorted(read_sidecar(directory).items()):
        gz = directory / (name + ".gz")
        if not gz.exists():
            out.append((name, False, "gz missing" + (" (original present)" if (directory / name).exists() else "")))
            continue
        gsha, gn = _sha256_file(gz)
        if (gsha, gn) != (e["gz_sha256"], e["gz_bytes"]):
            out.append((name, False, "gz hash/size differs from sidecar"))
            continue
        try:
            osha, on = _sha256_gz(gz)
        except (OSError, EOFError) as exc:
            out.append((name, False, f"gz unreadable: {exc}"))
            continue
        ok = (osha, on) == (e["original_sha256"], e["original_bytes"])
        out.append((name, ok, "ok" if ok else "decompressed content differs from original hash"))
    return out


# --------------------------------------------------------------------------- runner / backfill helpers
RUN_LOG_GLOBS = ("*.log", "*.out", "*.err", "*.txt", "*.jsonl")


def run_dir_candidates(rundir: Path) -> list[Path]:
    """Text logs of one run directory: its top level plus ``scanout/`` (draw logs)."""
    rundir = Path(rundir)
    found: list[Path] = []
    for base in (rundir, rundir / "scanout"):
        if base.is_dir():
            for pat in RUN_LOG_GLOBS:
                found.extend(sorted(p for p in base.glob(pat) if p.is_file()))
    return found


def compress_run_logs(rundir: str | os.PathLike, min_bytes: int = DEFAULT_MIN_BYTES,
                      min_age_s: float = 0.0) -> dict:
    """End-of-run hook: compress the run's large logs; never raises.

    Call only after the QEMU process tree has exited (``min_age_s`` defaults to 0 because the logs
    were just written; the open-file check still protects against a live writer).  Returns
    {"compressed": {name: {...}}, "skipped": {name: reason}} for summary.json (``compressed_logs``).
    """
    result: dict = {"compressed": {}, "skipped": {}, "tool_version": TOOL_VERSION,
                    "min_bytes": min_bytes}
    for f in run_dir_candidates(Path(rundir)):
        try:
            r = compress_file(f, min_bytes=min_bytes, min_age_s=min_age_s)
        except CompressRefused as exc:
            if f.stat().st_size >= min_bytes:   # small files are not worth a line
                result["skipped"][f.name] = str(exc)
        except Exception as exc:   # noqa: BLE001 - a compression failure must not fail the run
            result["skipped"][f.name] = f"error: {exc}"
        else:
            result["compressed"][f.name] = {"original_bytes": r.original_bytes, "gz_bytes": r.gz_bytes,
                                            "original_sha256": r.original_sha256}
    return result


def add_compressed_logs_to_summary(rundir: Path, info: dict) -> None:
    """Merge ``compressed_logs`` into <rundir>/summary.json (atomic rewrite); ignore a missing file."""
    path = Path(rundir) / "summary.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    data["compressed_logs"] = info
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, path)


def finish_run_logs(rundir: Path, enabled: bool = True) -> dict | None:
    """Compress a finished run's logs and record ``compressed_logs`` in summary.json."""
    if not enabled:
        return None
    info = compress_run_logs(rundir)
    add_compressed_logs_to_summary(rundir, info)
    return info


def finish_run(rundir: Path, summary: dict, no_compress: bool = False) -> dict:
    """Runner end-of-run hook: compress logs, record ``compressed_logs`` in summary.json and ``summary``."""
    info = finish_run_logs(rundir, not no_compress)
    if info is not None:
        summary["compressed_logs"] = info
    return summary


def iter_candidates(paths: Iterable[Path]) -> Iterator[Path]:
    """Files named or found recursively under dirs, skipping protected path segments."""
    for root in paths:
        root = Path(root)
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in DENY_SEGMENTS)
            for fn in sorted(filenames):
                if fn.endswith(COMPRESSIBLE_SUFFIXES):
                    yield Path(dirpath) / fn


def newest_mtime(directory: Path) -> float:
    """Newest mtime among the directory itself and its direct entries (an active run keeps touching them)."""
    m = directory.stat().st_mtime
    for e in directory.iterdir():
        try:
            m = max(m, e.lstat().st_mtime)
        except OSError:
            pass
    return m


def _fmt(n: int) -> str:
    return f"{n / 1048576:,.1f} MiB"


def cmd_compress(args) -> int:
    now = time.time()
    rows, freed, skipped = [], 0, []
    dir_ok: dict[Path, bool] = {}
    for f in iter_candidates(args.paths):
        if not f.is_file() or f.stat().st_size < args.min_bytes:
            continue
        if args.skip_recent_hours:
            d = f.parent
            if d not in dir_ok:
                dir_ok[d] = now - newest_mtime(d) >= args.skip_recent_hours * 3600
            if not dir_ok[d]:
                skipped.append((f, f"directory modified within {args.skip_recent_hours:g} h"))
                continue
        if any(x in str(f) for x in args.exclude):
            skipped.append((f, "excluded"))
            continue
        try:
            if args.dry_run:
                check_compressible(f, args.min_bytes, args.min_age_minutes * 60)
                rows.append((f, f.stat().st_size, None))
            else:
                r = compress_file(f, args.min_bytes, args.min_age_minutes * 60)
                rows.append((f, r.original_bytes, r.gz_bytes))
                freed += r.original_bytes - r.gz_bytes
        except CompressRefused as exc:
            skipped.append((f, str(exc)))
    print(f"{'file':<80} {'before':>12} {'after':>12} {'ratio':>7}")
    for f, before, after in rows:
        print(f"{str(f)[-80:]:<80} {_fmt(before):>12} "
              f"{(_fmt(after) if after is not None else '(dry run)'):>12} "
              f"{(f'{before / after:.1f}x' if after else '-'):>7}")
    for f, why in skipped:
        print(f"SKIP {f}: {why}")
    print(f"{len(rows)} file(s) {'would be ' if args.dry_run else ''}compressed, "
          f"{len(skipped)} skipped, freed {freed:,} bytes ({_fmt(freed)})")
    return 0


def cmd_verify(args) -> int:
    dirs = set()
    for root in args.paths:
        root = Path(root)
        if root.is_file():
            dirs.add(root.parent)
        else:
            dirs.update(Path(dp) for dp, _, fns in os.walk(root) if SIDECAR in fns)
    bad = 0
    for d in sorted(dirs):
        for name, ok, why in verify_dir(d):
            print(f"{'OK  ' if ok else 'FAIL'} {d / name}: {why}")
            bad += not ok
    print(f"{bad} failure(s)")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compress", help="compress large text logs under files/dirs (recursive)")
    c.add_argument("paths", nargs="+", type=Path)
    c.add_argument("--min-bytes", type=int, default=DEFAULT_MIN_BYTES)
    c.add_argument("--min-age-minutes", type=float, default=DEFAULT_MIN_AGE_S / 60)
    c.add_argument("--skip-recent-hours", type=float, default=0.0, metavar="H",
                   help="skip every directory whose newest entry is younger than H hours")
    c.add_argument("--exclude", action="append", default=[], metavar="SUBSTR",
                   help="skip paths containing SUBSTR (repeatable)")
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(fn=cmd_compress)
    v = sub.add_parser("verify", help="re-check every compressed.json entry")
    v.add_argument("paths", nargs="+", type=Path)
    v.set_defaults(fn=cmd_verify)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
