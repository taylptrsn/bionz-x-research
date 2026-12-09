"""Paths shared by preserved research tools; no device behavior lives here.

Besides the fixed repository roots this module is the single resolver for *host*
paths, so one checkout stays usable on macOS, Linux/WSL and Windows. See
``docs/HOST_SWITCHING.md`` for the cross-machine workflow; host state that must not
be synced lives under :data:`HOST_STATE_REL`.
"""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import platform as _platform
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parent
LEGACY_ARTIFACTS = PROJECT_ROOT / "artifacts" / "legacy"
REFERENCE_ASSETS = PROJECT_ROOT / "research" / "reference"
# Local capture configuration; docs/LAYOUT_MIGRATION.md records the pre-2026-11-28 location.
QEMU_INPUTS_CONFIG = Path("emulators") / "qemu-a6400" / "inputs.local.json"
LEGACY_QEMU_INPUTS_CONFIG = Path("qemu-a6400") / "inputs.local.json"

# Split-repository layout: checkout of AlphaPrism-dev/emulators (see emulators_location).
EMULATORS_ENV = "ALPHAPRISM_EMULATORS"
EMULATORS_REPO_NAME = "emulators"

# Per-host transient state (pids, sockets, run logs) that is excluded from Syncthing.
HOST_STATE_REL = Path("artifacts") / ".host-state"
_HOST_CONFIG_SCHEMA = 1
# Host-config keys and the environment variable that overrides each one.
_HOST_KEYS = ("tools_root", "venv", "ghidra_home", "ghidra_projects", "qemu_build", "emulators")
_HOST_ENV_KEYS = {
    "tools_root": "A6400_TOOLS_ROOT",
    "venv": "A6400_VENV",
    "ghidra_home": "GHIDRA_HOME",
    "ghidra_projects": "A6400_GHIDRA_PROJECTS",
    "qemu_build": "A6400_QEMU_BUILD",
    "emulators": EMULATORS_ENV,
}
# Sane per-platform defaults; a stored hostconfig.json or an environment variable wins.
_HOST_DEFAULTS = {
    "macos": {
        "ghidra_home": "/opt/homebrew/opt/ghidra/libexec",
        "ghidra_projects": "~/ghidra-projects",
        "qemu_build": "~/qemu-a6700-build",
        "tools_root": "~/a6400-rea-tools",
    },
    "linux": {
        "ghidra_home": "~/ghidra_12.2_PUBLIC",
        "ghidra_projects": "~/ghidra-projects",
        "qemu_build": "~/sony-a6400-qemu-11.1.3",
        "tools_root": "~/a6400-rea-tools",
    },
    "wsl": {
        "ghidra_home": "~/a6400-rea-tools/ghidra_12.2_PUBLIC",
        "ghidra_projects": "~/ghidra-projects",
        "qemu_build": "~/sony-a6400-qemu-11.1.3",
        "tools_root": "~/a6400-rea-tools",
    },
    "windows": {
        "ghidra_projects": "~/ghidra-projects",
    },
}


def emulators_location(root=PROJECT_ROOT, env=None):
    """Locate the per-machine emulator trees (``qemu-a6700``, ``qemu-a6400`` ...).

    The emulator code was extracted to ``AlphaPrism-dev/emulators`` on 2026-12-09; that
    repository keeps the ``emulators/<machine>`` prefix. Returns ``(directory, kind)``:

    - ``pinned``: the host config key ``emulators`` (``ALPHAPRISM_EMULATORS`` or the pinned
      ``hostconfig.json``) names a checkout of that repository. A value that does not hold
      ``emulators/`` is an error, never a silent fallback.
    - ``sibling``: a clone named ``emulators`` beside this checkout (workspace layout).
    - ``in-tree``: the ``emulators/`` directory of this checkout (pre-split layout).
    """
    root = Path(root)
    env = os.environ if env is None else env
    pinned = host_config(root, env)["emulators"]
    if pinned:
        directory = Path(pinned) / "emulators"
        if not directory.is_dir():
            raise FileNotFoundError(f"host config emulators={pinned} holds no emulators/ directory")
        return directory, "pinned"
    sibling = root.parent / EMULATORS_REPO_NAME
    if (sibling / ".git").exists() and (sibling / "emulators").is_dir():
        return sibling / "emulators", "sibling"
    return root / "emulators", "in-tree"


def emulator_dir(name, root=PROJECT_ROOT, env=None):
    """Source directory of one emulator, for example ``emulator_dir("qemu-a6700")``."""
    return emulators_location(root, env)[0] / name


def host_platform(env=None):
    """Return 'macos', 'windows', 'wsl' or 'linux' for the running host."""
    env = os.environ if env is None else env
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        if env.get("WSL_DISTRO_NAME"):
            return "wsl"
        try:
            if "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower():
                return "wsl"
        except OSError:
            pass
        return "linux"
    return sys.platform


def host_arch():
    """Normalised machine architecture: 'arm64', 'x64' or the raw name."""
    machine = (_platform.machine() or "").lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64"):
        return "x64"
    return machine or "unknown"


def host_state_dir(root=PROJECT_ROOT, platform=None):
    """Per-host transient state directory, created on demand and never synced."""
    path = Path(root) / HOST_STATE_REL / (platform or host_platform())
    path.mkdir(parents=True, exist_ok=True)
    return path


def host_config_path(root=PROJECT_ROOT, platform=None):
    """Per-platform host config; Windows-native and WSL never overwrite each other."""
    return Path(root) / HOST_STATE_REL / (platform or host_platform()) / "hostconfig.json"


def repo_python(root=PROJECT_ROOT, venv=""):
    """Interpreter to run the offline suite and first-party tools with.

    Prefers the repository virtual environment (``venv/`` unless ``venv`` names
    another directory, absolute or relative to ``root``); falls back to the
    running interpreter. The candidate order is host-neutral, so the same helper
    works on Windows (``Scripts/python.exe``) and POSIX (``bin/python``).
    """
    root = Path(root)
    venv_dir = Path(venv).expanduser() if venv else root / "venv"
    if not venv_dir.is_absolute():
        venv_dir = root / venv_dir
    for relative in ("Scripts/python.exe", "bin/python", "bin/python3"):
        candidate = venv_dir / relative
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def host_config(root=PROJECT_ROOT, env=None):
    """Resolve the host-specific tool paths for this checkout.

    Precedence is built-in per-platform defaults, then
    ``artifacts/.host-state/<platform>/hostconfig.json`` (written by ``scripts/bootstrap``),
    then environment variables. Returns a flat, string-valued mapping that also
    carries ``platform``, ``arch``, ``repo_root``, ``state_dir``, ``repo_python``
    and ``config_path`` so callers need only one lookup.
    """
    root = Path(root)
    env = os.environ if env is None else env
    host = host_platform(env)
    merged = dict(_HOST_DEFAULTS.get(host, {}))
    path = host_config_path(root, host)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema_version") != _HOST_CONFIG_SCHEMA:
            raise ValueError("Unsupported host config schema")
        merged.update({key: value for key, value in data.items()
                       if key in _HOST_KEYS and value})
    for key, variable in _HOST_ENV_KEYS.items():
        if env.get(variable):
            merged[key] = env[variable]
    resolved = {}
    for key in _HOST_KEYS:
        value = merged.get(key, "")
        resolved[key] = str(Path(value).expanduser()) if value else ""
    resolved.update({
        "schema_version": _HOST_CONFIG_SCHEMA,
        "platform": host,
        "arch": host_arch(),
        "repo_root": str(root),
        "state_dir": str(root / HOST_STATE_REL / host),
        "repo_python": str(repo_python(root, resolved.get("venv", ""))),
        "config_path": str(path),
    })
    return resolved


def a6400_dump_dir(root=PROJECT_ROOT):
    """Resolve the declared capture, retaining legacy paths on unconfigured clones."""
    root = Path(root)
    config_path = root / QEMU_INPUTS_CONFIG
    legacy_path = root / LEGACY_QEMU_INPUTS_CONFIG
    if not config_path.is_file() and legacy_path.is_file():
        print(f"warning: reading {legacy_path}; move it to {config_path} (docs/LAYOUT_MIGRATION.md)",
              file=sys.stderr)
        config_path = legacy_path
    if not config_path.is_file():
        return root / 'artifacts' / 'dumps' / 'a6400-nflasha-readonly'
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if config.get('schema_version') != 1 or config.get('target_id', 'ilce_6400') != 'ilce_6400':
        raise ValueError('Unsupported a6400 capture configuration')
    raw = config.get('dump_dir')
    if not isinstance(raw, str) or not raw:
        raise ValueError('Capture dump_dir must be an absolute directory')
    windows = PureWindowsPath(raw)
    if sys.platform.startswith('linux') and windows.drive:
        if not re.fullmatch(r'[A-Za-z]:', windows.drive) or not windows.root:
            raise ValueError('Capture path must be a rooted Windows drive path')
        directory = Path('/mnt') / windows.drive[0].lower() / Path(*windows.parts[1:])
    else:
        directory = Path(raw)
    if not directory.is_absolute():
        raise ValueError('Capture dump_dir must be an absolute directory')
    directory = directory.resolve(strict=True)
    if not directory.is_dir():
        raise ValueError('Capture dump_dir is not a directory')
    for filename, field, limit in (
            ('manifest.json', 'manifest_sha256', 16 * 1024 ** 2),
            ('SHA256SUMS.txt', 'checksums_sha256', 1024 ** 2)):
        expected = config.get(field)
        if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise ValueError(f'Missing or invalid capture integrity pin: {field}')
        path = directory / filename
        if path.stat().st_size > limit:
            raise ValueError(f'Capture metadata exceeds its read bound: {filename}')
        with path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != expected:
            raise ValueError(f'Capture SHA-256 mismatch: {filename}')
    return directory


def legacy_output(filename):
    LEGACY_ARTIFACTS.mkdir(parents=True, exist_ok=True)
    return str(LEGACY_ARTIFACTS / filename)
