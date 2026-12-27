"""Unified SMOD validation, denylist, dependency, and core-capability gates."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from src.a6400.mod_manager.smod import (
    SMOD_V2_FLAG_AUTO_ON,
    SmodInfo,
    parse_smod,
    validate_mod_filename,
)

DENYLISTED_MODS: frozenset[str] = frozenset({"SubmenuTest.mod"})

# Verified 12-byte ViewManager::dispatchEvent prologues for MLV2_BUS_CAP_UI_DISPATCH per body family.
_UI_DISPATCH_ORIG_BYTES = bytes(
    (0xF0, 0xB5, 0xC1, 0xB0, 0x04, 0x46, 0x00, 0xAF, 0x0D, 0x46, 0xA1, 0x64)
)
_UI_DISPATCH_ORIG_TABLE: dict[str, bytes] = {
    "ilce_7c": _UI_DISPATCH_ORIG_BYTES,
    "ilce_6400": _UI_DISPATCH_ORIG_BYTES,
    "ilce_7m3": _UI_DISPATCH_ORIG_BYTES,
}
_UI_DRAIN_EVENT_LE = struct.pack("<I", 0x150FFF01)


def _mlv2_build_cmd(target: str) -> str:
    if sys.platform == "darwin":
        return f"bash tools/native_camera/mlv2/build_macos.sh <stage-dir> --target {target}"
    return f"bash tools/native_camera/mlv2/build_wsl.sh <stage-dir> --target {target}"


def core_capability(core_bytes: bytes | None) -> dict[str, bool]:
    """Capability markers baked into ``core.bin``.

    Distinguishes ``BUS1`` v1 from ``BUS1`` v2 (``bus_upgrade`` / ``bus_site_busy``)
    and detects ``MLV2_BUS_CAP_UI_DISPATCH`` (silent ``ui_drain``).
    """
    if not core_bytes:
        return {
            "present": False,
            "tgt1": False,
            "aux": False,
            "excl": False,
            "bus": False,
            "bus_v2": False,
            "ui_dispatch": False,
        }
    tgt1 = b"oril_id" in core_bytes
    bus = b"BUS1" in core_bytes
    bus_v2 = bus and (b"bus_upgrade" in core_bytes or b"bus_site_busy" in core_bytes)
    ui_dispatch = bus_v2 and (
        any(pat in core_bytes for pat in _UI_DISPATCH_ORIG_TABLE.values())
        and _UI_DRAIN_EVENT_LE in core_bytes
    )
    return {
        "present": True,
        "tgt1": tgt1,
        "aux": b"tgt_aux_nomatch" in core_bytes,
        "excl": (b"EXC1" in core_bytes) or (tgt1 and b"ctx_v4_migrated" in core_bytes),
        "bus": bus,
        "bus_v2": bus_v2,
        "ui_dispatch": ui_dispatch,
    }


def check_mod_allowed(mod_path: Path) -> None:
    """Refuse denylisted fixture mods (E0846) and invalid filenames."""
    name = mod_path.name
    if name in DENYLISTED_MODS:
        raise ValueError(
            f"Refusing to deploy {name} (triggers known NULL-deref crash on camera; E0846)"
        )
    validate_mod_filename(name)


def mod_requirements(mod_path: Path) -> dict[str, bool]:
    """Parse ``mod_path`` and return its loader trailer requirement flags."""
    info = parse_smod(mod_path.read_bytes(), filename=mod_path.name)
    return {
        "tgt1": info.has_targets,
        "excl": info.has_excl,
        "aux": any(aux != 0 for _b8, _bc, aux in info.target_orils),
        "bus": info.has_bus,
    }


def core_insufficient(
    mod_path: Path,
    core_bytes: bytes | None,
    *,
    require_bus_v2: bool = False,
) -> bool:
    """True if ``core_bytes`` lacks any capability required by ``mod_path``."""
    req = mod_requirements(mod_path)
    cap = core_capability(core_bytes)
    return (
        bool(req["tgt1"] and not cap["tgt1"])
        or bool(req["excl"] and not cap["excl"])
        or bool(req["aux"] and not cap["aux"])
        or bool(req["bus"] and not cap["bus"])
        or bool(require_bus_v2 and not cap["bus_v2"])
    )


def check_core_gate(
    mod_path: Path,
    core_bytes: bytes | None,
    *,
    target: str = "a7c_203",
    allow_old_core: bool = False,
    upgrade_core: Path | None = None,
    require_bus_v2: bool = False,
    require_ui_dispatch: bool = False,
    strict_align8: bool = False,
) -> dict[str, bool]:
    """Fail closed when the live/local core cannot load this mod's trailers."""
    check_mod_allowed(mod_path)
    info = parse_smod(mod_path.read_bytes(), filename=mod_path.name)
    req = {
        "tgt1": info.has_targets,
        "excl": info.has_excl,
        "aux": any(aux != 0 for _b8, _bc, aux in info.target_orils),
        "bus": info.has_bus,
    }
    if info.version == 2 and not info.code_aligned_8:
        msg = (
            f"{mod_path.name} has code_size={info.code_size} (not 8-byte aligned) "
            f"with bss_size={info.bss_size}: Cortex-A5 STRD alignment hazard (E2600006)"
        )
        if strict_align8:
            raise RuntimeError(msg)
        if info.bss_size > 0:
            print(f"WARNING: {msg}", file=sys.stderr)

    cap = core_capability(core_bytes)
    missing: list[str] = []
    if req["tgt1"] and not cap["tgt1"]:
        missing.append("TGT1 (oril_id)")
    if req["excl"] and not cap["excl"]:
        missing.append("EXC1 (EXC1/ctx_v4_migrated)")
    if req["aux"] and not cap["aux"]:
        missing.append("TGT1 aux (tgt_aux_nomatch)")
    if req["bus"] and not cap["bus"]:
        missing.append("BUS1 (BUS1)")
    if require_bus_v2 and not cap["bus_v2"]:
        missing.append("BUS1 v2 (bus_upgrade)")
    if require_ui_dispatch and not cap["ui_dispatch"]:
        missing.append("UI_DISPATCH (ui_drain)")
    if not missing:
        return cap

    need = " + ".join(missing)
    if allow_old_core:
        print(
            f"WARNING: pushing {mod_path.name} onto a core without {need} (--allow-old-core); "
            "TGT1/aux entries may be ignored or matched to the wrong target.",
            file=sys.stderr,
        )
        return cap

    stage_hint = (
        f"{_mlv2_build_cmd(target)} && "
        f"python -m tools.native_camera.mlv2.flash_ram_fast --target {target} --stage-dir <stage-dir>"
    )
    if upgrade_core is not None:
        up_cap = core_capability(Path(upgrade_core).read_bytes())
        up_ok = (
            (not req["tgt1"] or up_cap["tgt1"])
            and (not req["excl"] or up_cap["excl"])
            and (not req["aux"] or up_cap["aux"])
            and (not req["bus"] or up_cap["bus"])
            and (not require_bus_v2 or up_cap["bus_v2"])
            and (not require_ui_dispatch or up_cap["ui_dispatch"])
        )
        if up_ok:
            raise RuntimeError(
                f"{mod_path.name} requires a core with {need}; verified upgrade core {upgrade_core} "
                f"is capable -- re-run the push so it uploads via the watcher, or install it with "
                f"the base flash ({stage_hint})."
            )
        raise RuntimeError(
            f"{mod_path.name} requires a core with {need}; upgrade core {upgrade_core} is NOT capable "
            f"(tgt1={up_cap['tgt1']}, excl={up_cap['excl']}, aux={up_cap['aux']}, "
            f"bus={up_cap['bus']}, bus_v2={up_cap['bus_v2']}). "
            f"Rebuild mlv2 from current source first: {stage_hint}"
        )
    raise RuntimeError(
        f"{mod_path.name} requires a core with {need} (live core capability: {cap}); "
        f"refusing to push. Upgrade via base flash: {stage_hint} "
        "or pass --upgrade-core <core.bin> to verify a replacement core."
    )


def resolve_mod_dependencies(
    mod_paths: list[Path],
    *,
    target_id: str | None = None,
    deps_first: bool = True,
) -> tuple[list[Path], list[tuple[str, Path]]]:
    """Expand ``mod_paths`` with any required dependency mods from the catalog."""
    from src.a6400.mod_manager.catalog import resolve_required_mod_paths

    return resolve_required_mod_paths(list(mod_paths), target_id=target_id, deps_first=deps_first)


def prepare_mod_bytes(
    mod_path: Path,
    *,
    auto_on: bool = True,
    strict_align8: bool = False,
) -> tuple[bytes, SmodInfo]:
    """Validate a ``.mod`` (denylist, SMOD parser, optional ALIGN(8)) and optionally set AUTO_ON."""
    check_mod_allowed(mod_path)
    buf = bytearray(mod_path.read_bytes())
    info = parse_smod(bytes(buf), filename=mod_path.name, require_align8=strict_align8)
    if auto_on and info.version == 2 and len(buf) >= 12 and buf[:4] == b"SMOD":
        flags = struct.unpack_from("<I", buf, 8)[0]
        if (flags & SMOD_V2_FLAG_AUTO_ON) == 0:
            struct.pack_into("<I", buf, 8, flags | SMOD_V2_FLAG_AUTO_ON)
            info = parse_smod(bytes(buf), filename=mod_path.name, require_align8=strict_align8)
    return bytes(buf), info


def check_mod_preflight(
    mod_path: Path,
    *,
    strict_align8: bool = True,
    max_upload_bytes: int = 65536,
) -> SmodInfo:
    """Pre-flight validation for a ``.mod`` before uploading over Prism Link."""
    check_mod_allowed(mod_path)
    raw = mod_path.read_bytes()
    if len(raw) > max_upload_bytes:
        raise ValueError(
            f"{mod_path.name} is {len(raw)} B, exceeding {max_upload_bytes} B PLU0 upload limit"
        )
    return parse_smod(raw, filename=mod_path.name, require_align8=strict_align8)


def check_tmp_free_kb(
    tmp_free_kb: int | None,
    needed_bytes: int,
    *,
    reserve_kb: int = 256,
) -> None:
    """Fail fast before risking Senser ENOSPC (0x10000009) on 1 MiB /tmp_bt.

    Rounds ``needed_bytes`` up to Linux tmpfs 4 KiB page granularity.
    """
    if tmp_free_kb is None or tmp_free_kb <= 0:
        return
    file_kb = ((max(0, int(needed_bytes)) + 4095) // 4096) * 4
    need_kb = file_kb + reserve_kb
    if tmp_free_kb < need_kb:
        raise RuntimeError(
            f"/tmp_bt has {tmp_free_kb} KiB free, need ~{need_kb} KiB "
            "(including reserve). Run `prism_link truncate /tmp_bt/mods/mod_loader.log` "
            "or remove stale files in /tmp_bt/prism/ before retrying."
        )
