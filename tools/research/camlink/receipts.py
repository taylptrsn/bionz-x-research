"""Unified JSON receipts, timing, uptime tracking, and failure-context helpers."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.camera_transport import UptimeTracker, capture_failure_context, timed_step


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Write ``data`` to ``path`` atomically via a sibling temp file + ``os.replace``.

    Raises a clear ``PermissionError`` with a ``chown``/elevation hint when a
    prior ``sudo`` / Administrator run left the directory or file unwritable.
    """
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if os.name != "nt":
                # mkstemp creates 0600 files; make receipts/state world-readable so
                # non-sudo callers (e.g. `prism_check --compare`) can read sudo outputs.
                os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, target)
        except Exception:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
    except PermissionError as exc:
        hint = (
            f"Permission denied writing {target}. If a prior sudo run created it, fix ownership "
            f"(e.g. `sudo chown $USER {target.parent} {target}`)."
            if os.name != "nt"
            else f"Permission denied writing {target}. Check ACLs or run in a user-writable directory."
        )
        raise PermissionError(hint) from exc
    return target


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> Path:
    """Write ``text`` atomically as UTF-8 bytes via :func:`atomic_write_bytes`."""
    return atomic_write_bytes(path, text.encode(encoding))


def write_receipt(path: Path, payload: dict[str, Any]) -> tuple[Path, str]:
    """Write ``payload`` as canonical UTF-8 JSON atomically and return ``(path, sha256_hex)``."""
    data = json.dumps(payload, indent=2) + "\n"
    raw = data.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    atomic_write_bytes(path, raw)
    return path, digest


__all__ = [
    "UptimeTracker",
    "atomic_write_bytes",
    "atomic_write_text",
    "capture_failure_context",
    "timed_step",
    "utc_now_iso",
    "write_receipt",
]
