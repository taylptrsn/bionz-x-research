"""Cross-host QEMU path, socket, ABI, and input-pinning helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from project_paths import PROJECT_ROOT, host_config

DEFAULT_RTC_BASE = "2026-01-01T00:00:00"
MAX_UNIX_SOCKET_PATH = 96

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_MACHO_MAGICS = (
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
)
_MACHINE_MARKERS = ("qemu-a6400", "qemu-a6700", "qemu-a7c", "qemu-a7rm3a")


def is_wsl_host() -> bool:
    """Return True when running inside WSL (Windows Subsystem for Linux)."""
    if os.name != "posix":
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "microsoft" in proc_ver.lower()


def _socket_path_fits(base: Path) -> bool:
    sample = str(base / "sony-qemu-XXXXXXXX" / "serial.sock")
    return len(sample.encode("utf-8")) <= MAX_UNIX_SOCKET_PATH


def runtime_socket_base(
    *,
    is_wsl: bool | None = None,
    platform_name: str | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """Choose a host-safe directory for runtime QEMU AF_UNIX sockets."""
    plat = platform_name if platform_name is not None else os.name
    env_map = env if env is not None else os.environ
    if plat == "nt":
        return Path(tempfile.gettempdir())

    wsl = is_wsl_host() if is_wsl is None else bool(is_wsl)
    if wsl:
        return Path("/tmp")

    tmpdir = env_map.get("TMPDIR", "").strip()
    if tmpdir:
        cand = Path(tmpdir)
        is_drvfs = str(cand).startswith("/mnt/")
        if not is_drvfs and _socket_path_fits(cand):
            return cand
    return Path("/tmp")


def make_runtime_socket_dir(prefix: str = "sony-qemu-") -> Path:
    """Create a temporary directory under the host-safe socket base."""
    base = runtime_socket_base()
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))


def _looks_like_emulators_root(candidate: Path) -> bool:
    if not candidate.is_dir():
        return False
    for name in _MACHINE_MARKERS:
        if (candidate / "emulators" / name).is_dir() or (candidate / name).is_dir():
            return True
    return False


def resolve_emulators_root(
    emulators_dir: Path | None = None,
    *,
    root: Path = PROJECT_ROOT,
) -> Path:
    """Resolve the sibling/nested `emulators` checkout fail-closed."""
    candidates: list[Path] = []
    if emulators_dir is not None:
        candidates.append(Path(emulators_dir))
    env_dir = os.environ.get("BIONZX_EMULATORS_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    try:
        cfg_emu = str(host_config(root).get("emulators") or "").strip()
    except Exception:
        cfg_emu = ""
    if cfg_emu:
        candidates.append(Path(cfg_emu))
    candidates.extend([root.parent / "emulators", root])

    for cand in candidates:
        if _looks_like_emulators_root(cand):
            return cand.resolve()

    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        "Could not locate AlphaPrism-dev/emulators checkout "
        f"(searched: {searched}). Clone AlphaPrism-dev/emulators beside the repo "
        "or set BIONZX_EMULATORS_DIR."
    )


def resolve_qemu_machine_dir(
    machine: str,
    *,
    emulators_dir: Path | None = None,
    root: Path = PROJECT_ROOT,
) -> Path:
    """Resolve `qemu-<machine>` directory across split or nested layouts."""
    name = f"qemu-{machine}"
    candidates: list[Path] = []
    if emulators_dir is not None:
        base = Path(emulators_dir)
        candidates.extend([base / name, base / "emulators" / name])
    else:
        try:
            emu_root = resolve_emulators_root(None, root=root)
            candidates.extend([emu_root / "emulators" / name, emu_root / name])
        except FileNotFoundError:
            candidates.extend(
                [
                    root.parent / "emulators" / "emulators" / name,
                    root.parent / "emulators" / name,
                    root / "emulators" / name,
                ]
            )

    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()

    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        f"Could not locate {name} directory (searched: {searched}). "
        "Ensure AlphaPrism-dev/emulators is cloned or pass --emulators-dir."
    )


def binary_magic_kind(path: Path) -> str:
    """Return 'elf', 'macho', 'pe', or 'unknown' based on header magic bytes."""
    try:
        with Path(path).open("rb") as fh:
            head = fh.read(4)
    except OSError:
        return "unknown"
    if head.startswith(b"\x7fELF"):
        return "elf"
    if head in _MACHO_MAGICS:
        return "macho"
    if head.startswith(b"MZ"):
        return "pe"
    return "unknown"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def validate_qemu_binary(
    qemu_bin: Path,
    *,
    expected_version_prefix: str | None = None,
    expected_machine: str | None = None,
    plugin_path: Path | None = None,
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    """Validate QEMU binary existence, version, machine support, and plugin ABI."""
    qpath = Path(qemu_bin)
    if not qpath.is_file():
        raise FileNotFoundError(f"QEMU binary not found: {qpath}")

    magic = binary_magic_kind(qpath)
    sha256 = _sha256_file(qpath)

    res = runner(
        [str(qpath), "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"QEMU --version failed for {qpath} (rc={res.returncode}): {res.stderr.strip()}"
        )
    first_line = (res.stdout or "").splitlines()[0] if (res.stdout or "").splitlines() else ""
    m = _VERSION_RE.search(first_line)
    version = m.group(1) if m else ""
    if expected_version_prefix and not version.startswith(expected_version_prefix):
        raise RuntimeError(
            f"QEMU version mismatch for {qpath}: got {version or first_line!r}, "
            f"expected prefix {expected_version_prefix!r}"
        )

    expected_machine_ok = True
    if expected_machine:
        mres = runner(
            [str(qpath), "-machine", "help"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if mres.returncode != 0:
            raise RuntimeError(
                f"QEMU -machine help failed for {qpath} (rc={mres.returncode})"
            )
        tokens = set(re.findall(r"[A-Za-z0-9_.-]+", mres.stdout or ""))
        if expected_machine not in tokens:
            raise RuntimeError(
                f"QEMU binary {qpath} does not list machine {expected_machine!r}"
            )

    plugin_ok = True
    if plugin_path is not None:
        ppath = Path(plugin_path)
        if not ppath.is_file():
            raise FileNotFoundError(f"QEMU TCG plugin not found: {ppath}")
        pmagic = binary_magic_kind(ppath)
        if magic != "unknown" and pmagic != "unknown" and pmagic != magic:
            raise RuntimeError(
                f"QEMU/plugin ABI mismatch: {qpath} is {magic}, {ppath} is {pmagic}"
            )

    return {
        "path": str(qpath),
        "sha256": sha256,
        "version": version,
        "magic": magic,
        "expected_machine_ok": expected_machine_ok,
        "plugin_ok": plugin_ok,
    }


def inputs_fingerprint(
    inputs_dir: Path,
    *,
    full_hash_max_bytes: int = 16 * 1024 * 1024,
) -> dict[str, Any]:
    """Compute a deterministic fingerprint of a QEMU inputs directory."""
    root = Path(inputs_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Inputs directory not found: {root}")

    entries: dict[str, dict[str, Any]] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = path.relative_to(root).as_posix()
        st = path.stat()
        item: dict[str, Any] = {"bytes": st.st_size}
        if st.st_size <= full_hash_max_bytes:
            item["sha256"] = _sha256_file(path)
        else:
            item["mtime_ns"] = st.st_mtime_ns
        entries[rel] = item

    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "file_count": len(entries),
        "digest": hashlib.sha256(canonical).hexdigest(),
        "files": entries,
    }
