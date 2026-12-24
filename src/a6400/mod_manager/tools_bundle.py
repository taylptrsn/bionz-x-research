"""Asset, toolchain, and PyInstaller-frozen environment resolver for the Mod Manager."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
from typing import Callable

from project_paths import PROJECT_ROOT
from src.a6400.targets.usb_debugger_compat import PAYLOAD_ASSETS, get_debugger_target
from tools.setup_usb_debugger import _download_bytes, ensure_payload_binaries, ensure_pmca_on_path

from .smod import parse_smod

RELOAD_MARKER = b"/tmp_bt/mlv2/reload"
# Official ILCE-6400 FW 2.00 and ILCE-6400A FW 1.01 libtestcmd.so end at 0x2790 (vs 0x275c in CE Linux 8.2.6.0).
# ILCE-6100 FW 1.00 libtestcmd.so ends at 0x2760 (E9103).
FW200_SAFE_MIN_SHIM_ADDR = 0x05662790
FW101_A6400A_SAFE_MIN_SHIM_ADDR = 0x05D76790
FW100_A6100_SAFE_MIN_SHIM_ADDR = 0x05662760
A6400_SHIM_RANGE = (0x05662000, 0x05663000)
A6400A_SHIM_RANGE = (0x05D76000, 0x05D77000)
SUPPORTED_MLV2_TARGETS: tuple[str, ...] = ("ilce_6400", "ilce_6400a", "ilce_6100", "ilce_7c", "ilce_7c_203", "ilce_7m3")

MLV2_RELEASE_REPO = "taylptrsn/bionz-x-research"
MLV2_RELEASE_TAG = "mlv2-layout-build-6"
MLV2_RELEASE_BASE_URL = f"https://github.com/{MLV2_RELEASE_REPO}/releases/download/{MLV2_RELEASE_TAG}"
MLV2_RELEASE_ASSETS: dict[str, dict[str, object]] = {
    "build.json": {
        "size": 1076,
        "sha256": "0d16874554b441c678d9b03746bc81eed930b7cae245fa99023197735371229d",
        "url": f"{MLV2_RELEASE_BASE_URL}/build.json",
    },
    "core.bin": {
        "size": 17136,
        "sha256": "74aad4b7d0985787a03516e34dc14995e11af82e0107cbbfca80af370aec8e73",
        "url": f"{MLV2_RELEASE_BASE_URL}/core.bin",
    },
    "mlv2.req": {
        "size": 1300,
        "sha256": "66b0df15b0ce1c05b3bbeed179cb8ffdd43a2b1d767adcc5c8c1951c5d92a304",
        "url": f"{MLV2_RELEASE_BASE_URL}/mlv2.req",
    },
    "mlv2_guard_arm": {
        "size": 620732,
        "sha256": "4242515525353ecd09412cc5ceed4bb341dd4d786878f649bd38be3f1e42723c",
        "url": f"{MLV2_RELEASE_BASE_URL}/mlv2_guard_arm",
    },
    "shim.bin": {
        "size": 1168,
        "sha256": "61b181ad899c211a16b619a49a794ef080fb8ad1a442881537624a1cdcf89a31",
        "url": f"{MLV2_RELEASE_BASE_URL}/shim.bin",
    },
}
ARRIVEDERCI_V5_RELEASE_REPO = "AlphaPrism-dev/prism-research"
ARRIVEDERCI_V5_RELEASE_TAG = "mlv2-layout-build-5"
ARRIVEDERCI_V5_ASSET: dict[str, object] = {
    "filename": "Arrivederci.mod",
    "version": "v5",
    "release_tag": ARRIVEDERCI_V5_RELEASE_TAG,
    "size": 129444,
    "sha256": "46c41981e7b37231a6cadb0d033f514c5b05a17ecb38c85f68d909d64a0b64b7",
    "url": f"https://github.com/{ARRIVEDERCI_V5_RELEASE_REPO}/releases/download/{ARRIVEDERCI_V5_RELEASE_TAG}/Arrivederci.mod",
}


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


class BundledAssetError(RuntimeError):
    """A file that the standalone build must ship is missing or fails its pinned hash."""

    def __init__(self, name: str, detail: str = "") -> None:
        message = f"Bundled {name} is missing or damaged. Reinstall the Mod Manager."
        if detail:
            message = f"{message} ({detail})"
        super().__init__(message)
        self.asset = name


def offline_only() -> bool:
    """Return True when the app must never download anything (the standalone frozen build).

    Every runtime asset ships inside the installer, so frozen builds verify bundled files
    and fail closed instead of fetching replacements from the network.
    """
    return is_frozen()


def bundle_root() -> Path:
    """Return the read-only resource root (PyInstaller ``_MEIPASS`` or repo root)."""
    if is_frozen():
        return Path(sys._MEIPASS).resolve()  # type: ignore[attr-defined]
    return PROJECT_ROOT


def repo_root(override: Path | None = None) -> Path:
    """Return the active workspace root (or bundle root when frozen)."""
    if override is not None:
        return Path(override).resolve()
    return bundle_root() if is_frozen() else PROJECT_ROOT


def user_data_dir(override: Path | None = None, *, root: Path | None = None) -> Path:
    """Return the writable directory for custom mods, settings, and install receipts."""
    if override is not None:
        path = Path(override)
    elif is_frozen():
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
            path = Path(base) / "BionzXModManager"
        elif sys.platform == "darwin":
            path = Path.home() / "Library" / "Application Support" / "BionzXModManager"
        else:
            base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
            path = Path(base) / "BionzXModManager"
    else:
        path = repo_root(root) / "artifacts" / "mod-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_settings(data_dir: Path) -> dict:
    """Load persisted manager settings without failing on corrupt JSON."""
    settings_path = Path(data_dir) / "settings.json"
    if not settings_path.is_file():
        return {}
    try:
        loaded = json.loads(settings_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def save_settings(data_dir: Path, updates: dict) -> dict:
    """Persist settings updates atomically."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    current = load_settings(data_dir)
    current.update(updates)
    settings_path = data_dir / "settings.json"
    tmp_path = data_dir / "settings.json.tmp"
    tmp_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, settings_path)
    return current


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_pmca_dir(
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
) -> Path | None:
    """Locate an existing ``Sony-PMCA-RE`` checkout or bundled ``pmca`` package."""
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    candidates: list[Path] = [
        b_root,
        b_root / "Sony-PMCA-RE",
        b_root / "bundled_tools" / "Sony-PMCA-RE",
        base_root / "Sony-PMCA-RE",
        base_root.parent / "Sony-PMCA-RE",
        base_root.parent / "Sony-PMCA-RE-master",
        base_root / ".cache" / "Sony-PMCA-RE",
    ]
    if data_dir is not None:
        candidates.append(Path(data_dir) / ".cache" / "Sony-PMCA-RE")
        candidates.append(Path(data_dir) / "cache" / "Sony-PMCA-RE")
    for candidate in candidates:
        if (candidate / "pmca" / "usb" / "sony.py").is_file() and (candidate / "config.py").is_file():
            resolved = candidate.resolve()
            if str(resolved) not in sys.path:
                sys.path.insert(0, str(resolved))
            return resolved
    return None


def ensure_pmca(
    root: Path | None = None,
    data_dir: Path | None = None,
    fetcher: Callable[[str], bytes] | None = None,
) -> Path:
    """Ensure ``pmca`` is on ``sys.path``, downloading ``Sony-PMCA-RE`` if absent."""
    install_pyusb_libusb_backend()
    existing = find_pmca_dir(root=root, data_dir=data_dir)
    if existing is not None:
        return existing
    if offline_only():
        raise BundledAssetError("Sony-PMCA-RE")
    target_root = Path(data_dir) if is_frozen() and data_dir is not None else repo_root(root)
    if fetcher is None:
        return ensure_pmca_on_path(root=target_root)
    return ensure_pmca_on_path(root=target_root, fetcher=fetcher)


_PYUSB_BACKEND_PATCHED = False


def install_pyusb_libusb_backend() -> bool:
    """Ensure ``usb.core.find()`` can resolve ``libusb_package`` or bundled ``libusb-1.0.dll``.

    PMCA's ``libusb.py`` calls ``usb.core.find(find_all=True, idVendor=vendor)`` without an
    explicit ``backend=`` argument, which fails with ``NoBackendError`` on Windows checkouts
    (and macOS without Homebrew ``libusb``) even when ``libusb_package`` is installed.
    """
    global _PYUSB_BACKEND_PATCHED
    if _PYUSB_BACKEND_PATCHED:
        return True
    try:
        import usb.backend.libusb1 as libusb1
    except Exception:
        return False

    orig_get_backend = getattr(libusb1, "get_backend", None)
    if not callable(orig_get_backend):
        return False

    def _get_backend_with_fallback(find_library: Any = None) -> Any:
        if find_library is not None:
            return orig_get_backend(find_library=find_library)
        backend = orig_get_backend()
        if backend is not None:
            return backend
        try:
            import libusb_package

            backend = libusb_package.get_libusb1_backend()
            if backend is not None:
                return backend
        except Exception:
            pass
        bundled_dll = bundle_root() / "libusb-1.0.dll"
        if bundled_dll.is_file():
            backend = orig_get_backend(find_library=lambda _name: str(bundled_dll))
            if backend is not None:
                return backend
        return None

    libusb1.get_backend = _get_backend_with_fallback  # type: ignore[assignment]
    _PYUSB_BACKEND_PATCHED = True
    return True


def configure_libusb_backend() -> dict[str, object]:
    """Check Python USB/crypto dependencies and register bundled libusb if available."""
    install_pyusb_libusb_backend()
    pyusb_ok = (
        importlib.util.find_spec("usb") is not None
        and importlib.util.find_spec("usb.core") is not None
    )
    crypto_ok = importlib.util.find_spec("Cryptodome") is not None
    elftools_ok = importlib.util.find_spec("elftools") is not None

    libusb_ok = False
    backend_source = None
    detail = None
    if pyusb_ok:
        try:
            import usb.backend.libusb1 as libusb1

            backend = None
            try:
                import libusb_package

                backend = libusb_package.get_libusb1_backend()
                if backend is not None:
                    backend_source = "libusb_package"
            except Exception:
                backend = None

            if backend is None:
                bundled_dll = bundle_root() / "libusb-1.0.dll"
                if bundled_dll.is_file():
                    backend = libusb1.get_backend(find_library=lambda _name: str(bundled_dll))
                    if backend is not None:
                        backend_source = str(bundled_dll)

            if backend is None:
                backend = libusb1.get_backend()
                if backend is not None:
                    backend_source = "system"

            if backend is not None and backend_source != "system":
                orig_get_backend = getattr(libusb1, "_bionzx_orig_get_backend", libusb1.get_backend)
                libusb1._bionzx_orig_get_backend = orig_get_backend  # type: ignore[attr-defined]

                def _patched_get_backend(find_library=None, _b=backend, _orig=orig_get_backend):
                    res = _orig(find_library=find_library)
                    return res if res is not None else _b

                libusb1.get_backend = _patched_get_backend

            libusb_ok = backend is not None
            if not libusb_ok:
                detail = "pyusb installed, but no libusb-1.0 backend library found"
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
    else:
        detail = "pyusb package not installed"

    missing = []
    if not pyusb_ok:
        missing.append("pyusb")
    if not libusb_ok and pyusb_ok:
        missing.append("libusb-1.0")
    if not crypto_ok:
        missing.append("pycryptodomex")
    if not elftools_ok:
        missing.append("pyelftools")

    pmca_deps: list[tuple[str, str]] = [
        ("axmlparserpy", "axmlparserpy"),
        ("tlslite", "tlslite-ng"),
        ("yaml", "PyYAML"),
        ("asn1crypto", "asn1crypto"),
        ("certifi", "certifi"),
    ]
    if os.name == "nt":
        pmca_deps.extend((("win32file", "pywin32"), ("comtypes", "comtypes")))
    def _mod_present(mod_name: str) -> bool:
        if mod_name in sys.modules:
            return True
        try:
            return importlib.util.find_spec(mod_name) is not None
        except ValueError:
            return False

    missing_pmca = [pkg for mod, pkg in pmca_deps if not _mod_present(mod)]
    missing.extend(missing_pmca)
    if missing_pmca and not detail:
        detail = "Missing PMCA runtime package(s): " + ", ".join(missing_pmca)
    elif not detail and missing:
        detail = "Missing: " + ", ".join(missing)

    pmca_deps_ok = not missing_pmca
    ready_detail = (
        "USB transport, Windows MSC/WPD & cryptography ready"
        if os.name == "nt"
        else "USB transport & cryptography ready"
    )
    return {
        "pyusb_ok": pyusb_ok,
        "libusb_ok": libusb_ok,
        "crypto_ok": crypto_ok,
        "elftools_ok": elftools_ok,
        "pmca_deps_ok": pmca_deps_ok,
        "backend_source": backend_source,
        "ready": bool(pyusb_ok and libusb_ok and crypto_ok and elftools_ok and pmca_deps_ok),
        "detail": detail or ready_detail,
    }


def is_official_mlv2_release(verified: dict[str, object]) -> bool:
    """Return True when verified Mod Loader v2 hashes match the pinned official release."""
    return (
        verified.get("core_sha256") == MLV2_RELEASE_ASSETS["core.bin"]["sha256"]
        and verified.get("request_sha256") == MLV2_RELEASE_ASSETS["mlv2.req"]["sha256"]
        and verified.get("guard_sha256") == MLV2_RELEASE_ASSETS["mlv2_guard_arm"]["sha256"]
    )


def validate_mlv2_build(build_dir: Path) -> dict[str, object]:
    """Strictly verify a Mod Loader v2 build directory against its ``build.json`` pins."""
    build_dir = Path(build_dir).resolve()
    required = ("build.json", "core.bin", "mlv2.req", "mlv2_guard_arm")
    missing = [name for name in required if not (build_dir / name).is_file()]
    if missing:
        raise ValueError(f"Missing Mod Loader v2 file(s): {', '.join(missing)}")

    info = json.loads((build_dir / "build.json").read_text(encoding="utf-8"))
    core_bytes = (build_dir / "core.bin").read_bytes()
    req_bytes = (build_dir / "mlv2.req").read_bytes()
    guard_bytes = (build_dir / "mlv2_guard_arm").read_bytes()

    core_sha = _sha256_bytes(core_bytes)
    req_sha = _sha256_bytes(req_bytes)
    guard_sha = _sha256_bytes(guard_bytes)

    expected_core = info.get("core", {}).get("sha256")
    expected_req = info.get("request", {}).get("sha256")
    if not expected_core or core_sha != expected_core:
        raise ValueError("core.bin SHA-256 does not match build.json")
    if not expected_req or req_sha != expected_req:
        raise ValueError("mlv2.req SHA-256 does not match build.json")
    if len(core_bytes) < 4 or core_bytes[:4] != b"MLCR":
        raise ValueError("core.bin does not start with MLCR magic")
    if len(req_bytes) < 36:
        raise ValueError("mlv2.req is truncated (< 36-byte ML2Q header)")

    req_magic, req_ver, shim_addr, shim_len = struct.unpack_from("<4I", req_bytes, 0)
    if req_magic != 0x5132484D or req_ver not in (1, 2):
        raise ValueError(f"mlv2.req has invalid ML2Q magic/version ({req_magic:#010x} v{req_ver})")
    if shim_len == 0 or shim_len > 2048:
        raise ValueError(f"mlv2.req has invalid shim length {shim_len}")
    entries = struct.unpack_from("<3I", req_bytes, 16)

    in_a6400a_range = A6400A_SHIM_RANGE[0] <= shim_addr < A6400A_SHIM_RANGE[1]
    in_a6400_range = A6400_SHIM_RANGE[0] <= shim_addr < A6400_SHIM_RANGE[1]
    if not (in_a6400a_range or in_a6400_range):
        raise ValueError(f"mlv2.req shim_addr {shim_addr:#010x} is outside supported cave ranges")
    if not all((e & 1) and shim_addr <= (e & ~1) < shim_addr + shim_len for e in entries):
        raise ValueError(f"mlv2.req entries {entries!r} are not valid Thumb addresses inside shim")

    declared_target = info.get("target")
    if isinstance(declared_target, str) and declared_target.strip():
        norm_target = declared_target.strip().lower().replace("-", "_")
        if norm_target == "a6100":
            norm_target = "ilce_6100"
        elif norm_target == "a7c":
            norm_target = "ilce_7c"
        elif norm_target == "a7c_203":
            norm_target = "ilce_7c_203"
        elif norm_target in ("a7m3", "a7iii"):
            norm_target = "ilce_7m3"
        if norm_target not in SUPPORTED_MLV2_TARGETS:
            raise ValueError(f"Unsupported MLv2 target in build.json: {declared_target!r}")
        if norm_target == "ilce_6400a" and not in_a6400a_range:
            raise ValueError(f"build.json declares ilce_6400a but shim_addr {shim_addr:#010x} is not in a6400A range")
        if norm_target in ("ilce_6400", "ilce_6100", "ilce_7c", "ilce_7c_203", "ilce_7m3") and not in_a6400_range:
            raise ValueError(f"build.json declares {norm_target} but shim_addr {shim_addr:#010x} is not in 0x05662000..0x05663000")
        target_id = norm_target
    elif in_a6400a_range:
        target_id = "ilce_6400a"
    elif info.get("request", {}).get("v1_builds") == ["none"]:
        target_id = "ilce_6100"
    else:
        target_id = "ilce_6400"
    result: dict[str, object] = {
        "available": True,
        "target_id": target_id,
        "path": str(build_dir),
        "core_sha256": core_sha,
        "request_sha256": req_sha,
        "guard_sha256": guard_sha,
        "shim_addr": shim_addr,
        "shim_addr_hex": f"{shim_addr:#010x}",
        "entries": [f"{addr:#010x}" for addr in entries],
        "entry_ints": list(entries),
        "reload_capable": RELOAD_MARKER in core_bytes,
        "tgt1_capable": b"oril_id" in core_bytes,
        "aux_capable": b"tgt_aux_nomatch" in core_bytes,
        "excl_capable": (b"EXC1" in core_bytes) or (b"oril_id" in core_bytes and b"ctx_v4_migrated" in core_bytes),
        "bus_capable": b"BUS1" in core_bytes,
        "ctx_v4_migration": b"ctx_v4_migrated" in core_bytes,
        "error": None,
    }
    official = is_official_mlv2_release(result)
    result["is_official_release"] = official
    result["release_tag"] = MLV2_RELEASE_TAG if official else None
    return result


def resolve_mlv2_build(
    override_dir: Path | str | None = None,
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Locate and verify the active Mod Loader v2 build (override -> saved -> bundled -> release -> artifacts)."""
    if target_id not in SUPPORTED_MLV2_TARGETS:
        raise ValueError(f"Unsupported Mod Loader v2 target_id: {target_id!r}")
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    candidates: list[tuple[str, Path]] = []

    if override_dir:
        candidates.append(("override", Path(override_dir)))
    if data_dir is not None:
        saved_key = "mlv2_dir" if target_id == "ilce_6400" else f"mlv2_dir_{target_id}"
        saved_dir = load_settings(data_dir).get(saved_key)
        if saved_dir:
            candidates.append(("saved", Path(saved_dir)))

    if target_id in ("ilce_6400a", "ilce_6100", "ilce_7c", "ilce_7c_203", "ilce_7m3"):
        candidates.append(("bundled", b_root / "bundled_tools" / f"mlv2_{target_id}"))
    else:
        candidates.append(("bundled", b_root / "bundled_tools" / "mlv2"))
        candidates.append(("release", base_root / ".cache" / MLV2_RELEASE_TAG))
        if data_dir is not None:
            candidates.append(("release", Path(data_dir) / "cache" / MLV2_RELEASE_TAG))

    tests_dir = base_root / "artifacts" / "tests"
    if tests_dir.is_dir():
        mlv2_dirs = sorted(
            (p for p in tests_dir.iterdir() if p.is_dir() and p.name.startswith("mlv2-")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for item in mlv2_dirs:
            candidates.append(("artifacts", item))

    first_explicit_error: str | None = None
    auto_valid: list[dict[str, object]] = []
    for source, candidate in candidates:
        if not candidate.is_dir():
            if source in ("override", "saved") and first_explicit_error is None:
                first_explicit_error = f"Configured MLv2 directory not found: {candidate}"
            continue
        try:
            verified = validate_mlv2_build(candidate)
            if verified.get("target_id") != target_id:
                if source in ("override", "saved") and first_explicit_error is None:
                    first_explicit_error = (
                        f"Configured MLv2 build ({candidate}) targets {verified.get('target_id')}, "
                        f"expected {target_id}"
                    )
                continue
            verified["source"] = source
            if source in ("override", "saved", "bundled"):
                return verified
            auto_valid.append(verified)
        except Exception as exc:
            if source in ("override", "saved") and first_explicit_error is None:
                first_explicit_error = f"Configured MLv2 build invalid ({candidate}): {exc}"

    safe_min = (
        FW101_A6400A_SAFE_MIN_SHIM_ADDR
        if target_id == "ilce_6400a"
        else (FW100_A6100_SAFE_MIN_SHIM_ADDR if target_id == "ilce_6100" else FW200_SAFE_MIN_SHIM_ADDR)
    )
    if auto_valid:
        ranked = sorted(
            auto_valid,
            key=lambda v: (
                int(v.get("shim_addr") or 0) >= safe_min,
                bool(v.get("bus_capable")),
                bool(v.get("tgt1_capable")),
                bool(v.get("ctx_v4_migration")),
            ),
            reverse=True,
        )
        return ranked[0]

    return {
        "available": False,
        "target_id": target_id,
        "path": None,
        "source": None,
        "core_sha256": None,
        "request_sha256": None,
        "guard_sha256": None,
        "shim_addr": None,
        "shim_addr_hex": None,
        "entries": [],
        "entry_ints": [],
        "reload_capable": False,
        "tgt1_capable": False,
        "aux_capable": False,
        "excl_capable": False,
        "bus_capable": False,
        "ctx_v4_migration": False,
        "is_official_release": False,
        "release_tag": None,
        "error": first_explicit_error
        or "No verified Mod Loader v2 build (core.bin, mlv2.req, mlv2_guard_arm, build.json) found.",
    }


def _atomic_write_verified(dest: Path, data: bytes, expected_size: int, expected_sha: str, label: str) -> None:
    if len(data) != expected_size or _sha256_bytes(data) != expected_sha:
        raise RuntimeError(
            f"{label} failed integrity verification "
            f"(got {len(data)} B / {_sha256_bytes(data)}, expected {expected_size} B / {expected_sha})"
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)


def ensure_mlv2_release(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    fetcher: Callable[[str], bytes] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, object]:
    """Download and SHA-256 verify the pinned official Mod Loader v2 release."""
    base_root = repo_root(root)
    d_dir = user_data_dir(data_dir, root=base_root)
    dest_dir = (d_dir / "cache" / MLV2_RELEASE_TAG) if is_frozen() else (base_root / ".cache" / MLV2_RELEASE_TAG)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dl = fetcher or _download_bytes

    for filename, meta in MLV2_RELEASE_ASSETS.items():
        expected_size = int(meta["size"])
        expected_sha = str(meta["sha256"])
        target = dest_dir / filename
        if target.is_file():
            existing = target.read_bytes()
            if len(existing) == expected_size and _sha256_bytes(existing) == expected_sha:
                continue
        if offline_only():
            raise BundledAssetError(f"Mod Loader v2 ({MLV2_RELEASE_TAG}/{filename})")
        if progress_cb:
            progress_cb(f"Downloading {MLV2_RELEASE_TAG}/{filename}...")
        raw = dl(str(meta["url"]))
        _atomic_write_verified(target, raw, expected_size, expected_sha, f"{MLV2_RELEASE_TAG}/{filename}")

    verified = validate_mlv2_build(dest_dir)
    verified["source"] = "release"
    return verified


def find_arrivederci_v5(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
) -> Path | None:
    """Locate a local SHA-256-verified Arrivederci v5 binary if present."""
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    expected_size = int(ARRIVEDERCI_V5_ASSET["size"])
    expected_sha = str(ARRIVEDERCI_V5_ASSET["sha256"])

    candidates: list[Path] = [
        b_root / "bundled_mods" / "Arrivederci.mod",
        base_root / ".cache" / "mods" / "Arrivederci.mod",
        base_root / "mods" / "arri_isp" / "arrivederci" / "Arrivederci.mod",
    ]
    if data_dir is not None:
        candidates.insert(1, Path(data_dir) / "cache" / "mods" / "Arrivederci.mod")

    for candidate in candidates:
        if not candidate.is_file():
            continue
        raw = candidate.read_bytes()
        if len(raw) == expected_size and _sha256_bytes(raw) == expected_sha:
            return candidate.resolve()
    return None


def ensure_arrivederci_v5(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    fetcher: Callable[[str], bytes] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """Ensure official Arrivederci v5 (.mod) exists locally and matches its pinned SHA-256."""
    base_root = repo_root(root)
    d_dir = user_data_dir(data_dir, root=base_root)
    existing = find_arrivederci_v5(root=base_root, data_dir=d_dir)
    if existing is not None:
        return existing
    if offline_only():
        raise BundledAssetError("Arrivederci v5 (Arrivederci.mod)")

    if progress_cb:
        progress_cb(f"Downloading {ARRIVEDERCI_V5_RELEASE_TAG}/Arrivederci.mod (v5)...")
    dl = fetcher or _download_bytes
    raw = dl(str(ARRIVEDERCI_V5_ASSET["url"]))
    expected_size = int(ARRIVEDERCI_V5_ASSET["size"])
    expected_sha = str(ARRIVEDERCI_V5_ASSET["sha256"])
    if len(raw) != expected_size or _sha256_bytes(raw) != expected_sha:
        raise RuntimeError(
            f"Arrivederci.mod v5 failed integrity check "
            f"(got {len(raw)} B / {_sha256_bytes(raw)}, expected {expected_size} B / {expected_sha})"
        )
    parse_smod(raw, filename="Arrivederci.mod")

    dest = (
        (d_dir / "cache" / "mods" / "Arrivederci.mod")
        if is_frozen()
        else (base_root / ".cache" / "mods" / "Arrivederci.mod")
    )
    _atomic_write_verified(dest, raw, expected_size, expected_sha, "Arrivederci.mod (v5)")
    return dest.resolve()


def debugger_payload_status(
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Check whether pinned USB debugger payloads are present and SHA-256 verified locally."""
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    search_roots: list[Path] = [base_root, b_root]
    if data_dir is not None:
        search_roots.append(Path(data_dir))
    try:
        spec = get_debugger_target(target_id)
    except KeyError:
        spec = get_debugger_target("ilce_6400")
    files_info: list[dict[str, object]] = []
    all_ready = True
    for rel in (spec.payload_daemon, spec.payload_launcher):
        meta = PAYLOAD_ASSETS.get(rel)
        if meta is None:
            found_path = next((r / rel for r in search_roots if (r / rel).is_file()), None)
            verified = found_path is not None
            if not verified:
                all_ready = False
            files_info.append(
                {
                    "name": Path(rel).name,
                    "rel": rel,
                    "present": found_path is not None,
                    "verified": verified,
                    "path": str(found_path) if found_path else None,
                    "sha256": None,
                    "error": None if verified else "missing",
                }
            )
            continue
        expected_sha = str(meta["sha256"])
        expected_size = int(meta["size"])
        found_path = None
        verified = False
        error = None
        for probe_root in search_roots:
            probe = probe_root / rel
            if probe.is_file():
                found_path = probe
                data = probe.read_bytes()
                if len(data) == expected_size and _sha256_bytes(data) == expected_sha:
                    verified = True
                else:
                    error = "SHA-256 mismatch"
                break
        if not verified:
            all_ready = False
        files_info.append(
            {
                "name": str(meta["filename"]),
                "rel": rel,
                "present": found_path is not None,
                "verified": verified,
                "path": str(found_path) if found_path else None,
                "sha256": expected_sha,
                "error": error,
            }
        )
    return {"ready": all_ready, "files": files_info}


def resolve_debugger_payload_root(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> Path:
    """Return the root containing verified debugger payloads, preferring writable ``data_dir`` if frozen."""
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    candidates = [base_root, b_root]
    if data_dir is not None:
        candidates.append(Path(data_dir))
    try:
        spec = get_debugger_target(target_id)
    except KeyError:
        spec = get_debugger_target("ilce_6400")
    for candidate in candidates:
        if all((candidate / rel).is_file() for rel in (spec.payload_daemon, spec.payload_launcher)):
            return candidate
    return Path(data_dir) if is_frozen() and data_dir is not None else base_root


def prepare_tools(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    fetcher: Callable[[str], bytes] | None = None,
    progress_cb: Callable[[str], None] | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Download/verify PMCA, USB debugger binaries, official MLv2 release, and Arrivederci v5."""
    base_root = repo_root(root)
    d_dir = user_data_dir(data_dir, root=base_root)
    if offline_only():
        return verify_bundled_tools(root=base_root, data_dir=d_dir, progress_cb=progress_cb, target_id=target_id)
    if progress_cb:
        progress_cb("Ensuring Sony-PMCA-RE is available...")
    ensure_pmca(root=base_root, data_dir=d_dir, fetcher=fetcher)

    try:
        spec = get_debugger_target(target_id)
    except KeyError:
        spec = get_debugger_target("ilce_6400")
    payload_root = resolve_debugger_payload_root(root=base_root, data_dir=d_dir, target_id=target_id)
    if spec.payload_daemon in PAYLOAD_ASSETS and spec.payload_launcher in PAYLOAD_ASSETS:
        if progress_cb:
            progress_cb("Verifying/downloading pinned USB debugger binaries...")
        if fetcher is None:
            ensure_payload_binaries(spec, root=payload_root)
        else:
            ensure_payload_binaries(spec, root=payload_root, fetcher=fetcher)

    if progress_cb:
        progress_cb(f"Ensuring official Mod Loader v2 ({MLV2_RELEASE_TAG})...")
    ensure_mlv2_release(root=base_root, data_dir=d_dir, fetcher=fetcher, progress_cb=progress_cb)

    if progress_cb:
        progress_cb(f"Ensuring official Arrivederci v5 ({ARRIVEDERCI_V5_RELEASE_TAG})...")
    ensure_arrivederci_v5(root=base_root, data_dir=d_dir, fetcher=fetcher, progress_cb=progress_cb)
    return get_toolchain_status(root=base_root, data_dir=d_dir, target_id=target_id)


def verify_bundled_tools(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Verify every bundled tool against its pinned hash without any network access.

    Raises ``BundledAssetError`` naming the first missing or damaged component.
    """
    if progress_cb:
        progress_cb("Verifying bundled tools (offline)...")
    status = get_toolchain_status(root=root, data_dir=data_dir, bundle_dir=bundle_dir, target_id=target_id)
    if not status["pmca"]["ready"]:
        raise BundledAssetError("Sony-PMCA-RE")
    payloads = status["debugger_payloads"]
    if not payloads["ready"]:
        bad = [f"{f['name']}: {f['error'] or 'missing'}" for f in payloads["files"] if not f["verified"]]
        raise BundledAssetError("USB debugger payloads", "; ".join(bad))
    if not status["mlv2"].get("available"):
        raise BundledAssetError(f"Mod Loader v2 ({MLV2_RELEASE_TAG})", str(status["mlv2"].get("error") or ""))
    if not status["arrivederci_v5"]["ready"]:
        raise BundledAssetError("Arrivederci v5 (Arrivederci.mod)")
    status["offline_only"] = True
    return status


def get_toolchain_status(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    mlv2_override: Path | str | None = None,
    bundle_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Collect a UI-ready status summary for every prerequisite component."""
    base_root = repo_root(root)
    d_dir = user_data_dir(data_dir, root=base_root)
    pmca_path = find_pmca_dir(root=base_root, data_dir=d_dir, bundle_dir=bundle_dir)
    usb_info = configure_libusb_backend()
    payloads = debugger_payload_status(root=base_root, data_dir=d_dir, bundle_dir=bundle_dir, target_id=target_id)
    mlv2 = resolve_mlv2_build(
        override_dir=mlv2_override,
        root=base_root,
        data_dir=d_dir,
        bundle_dir=bundle_dir,
        target_id=target_id,
    )
    v5_path = find_arrivederci_v5(root=base_root, data_dir=d_dir, bundle_dir=bundle_dir)
    return {
        "frozen": is_frozen(),
        "offline_only": offline_only(),
        "pmca": {
            "ready": pmca_path is not None,
            "path": str(pmca_path) if pmca_path else None,
        },
        "usb": usb_info,
        "debugger_payloads": payloads,
        "mlv2": mlv2,
        "arrivederci_v5": {
            "ready": v5_path is not None,
            "version": "v5",
            "release_tag": MLV2_RELEASE_TAG,
            "path": str(v5_path) if v5_path else None,
            "sha256": ARRIVEDERCI_V5_ASSET["sha256"],
        },
        "data_dir": str(d_dir),
    }
