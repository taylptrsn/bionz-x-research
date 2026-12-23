"""Camera-faithful QEMU staging helper driven by per-body ``RuntimeFidelitySpec``.

Avoids the four QEMU-vs-silicon divergences documented in E2600005-E2600007:
  1. Mounts ``/tmp_bt`` at the body's real size (1024k on retail ILCE-7C / ILCE-6400, NOT 4096k).
  2. Copies staged binaries with ``chmod 0644`` (matching Senser uploads — NO ``chmod +x``).
  3. Provides :func:`build_qemu_hot_upgrade_plan` for ``v1 -> MENU -> v2 -> MENU`` hot-upgrades.
"""
from __future__ import annotations

from dataclasses import dataclass
import shlex
from typing import Any

from tools.research.camlink.usb_host import normalize_target_id

DEFAULT_TMP_BT_KIB = 1024
DEFAULT_SENSER_UPLOAD_MODE = 0o644


@dataclass(frozen=True)
class QemuStageSpec:
    target_id: str
    tmp_bt_kib: int = DEFAULT_TMP_BT_KIB
    senser_upload_mode: int = DEFAULT_SENSER_UPLOAD_MODE
    strict_align8: bool = True


def resolve_qemu_stage_spec(target_id: str) -> QemuStageSpec:
    """Resolve camera-faithful staging parameters from ``src/a6400/targets``."""
    norm = normalize_target_id(target_id)
    try:
        from src.a6400.targets import get_profile
    except ImportError:
        return QemuStageSpec(target_id=target_id)
    prof = get_profile(norm)
    rf = getattr(prof, "runtime_fidelity", None)
    if rf is not None:
        mode = DEFAULT_SENSER_UPLOAD_MODE if rf.senser_upload_mode is None else int(rf.senser_upload_mode)
        strict = True if rf.strict_align8 is None else bool(rf.strict_align8)
        return QemuStageSpec(
            target_id=target_id,
            tmp_bt_kib=int(rf.tmp_bt_kib),
            senser_upload_mode=mode,
            strict_align8=strict,
        )
    return QemuStageSpec(target_id=target_id)


def build_qemu_stage_shell(
    target_id: str,
    *,
    has_debugger: bool = False,
    core_src: str = "/setting/CORE.BIN",
    mod_src: str = "/setting/PRISM.MOD",
    guard_src: str = "/setting/MLV2GRD.ELF",
    req_src: str = "/setting/MLV2.REQ",
    dbg_src: str = "/setting/PLDBG.ELF",
) -> str:
    """Generate a guest shell command matching real-camera ``/tmp_bt`` size and ``0644`` mode.

    If ``/tmp_bt`` is already mounted, remounts it with ``size=<tmp_bt_kib>k`` so a larger
    default mount (e.g., 4096k) cannot hide ``ENOSPC`` bugs, and verifies the remounted size.
    Use :func:`build_qemu_hot_upgrade_plan` for ``v1 -> v2`` hot-upgrade tests.
    """
    spec = resolve_qemu_stage_spec(target_id)
    mode_oct = f"{spec.senser_upload_mode:04o}"
    q = shlex.quote
    cmds = [
        f"if grep -q ' /tmp_bt tmpfs rw' /proc/mounts; then mount -o remount,size={spec.tmp_bt_kib}k /tmp_bt; "
        f"else mount -t tmpfs -o size={spec.tmp_bt_kib}k tmpfs /tmp_bt; fi",
        f"grep -q ' /tmp_bt tmpfs .*size={spec.tmp_bt_kib}k' /proc/mounts",
        "mkdir -p /tmp_bt/mlv2 /tmp_bt/mods /tmp_bt/prism",
        f"cp {q(guard_src)} /tmp_bt/mlv2/mlv2_guard_arm && chmod 700 /tmp_bt/mlv2/mlv2_guard_arm",
        f"cp {q(req_src)} /tmp_bt/mlv2/mlv2.req && chmod {mode_oct} /tmp_bt/mlv2/mlv2.req",
        f"cp {q(core_src)} /tmp_bt/mlv2/core.bin && chmod {mode_oct} /tmp_bt/mlv2/core.bin",
        f"cp {q(mod_src)} /tmp_bt/mods/PrismLink.mod && chmod {mode_oct} /tmp_bt/mods/PrismLink.mod",
    ]
    if has_debugger:
        # Note: camera_debugger / PrismLink chmod(0755)s prism_usb_debugd.elf at launch;
        # staging keeps Senser's 0644 mode until launch.
        cmds.append(
            f"if [ -f {q(dbg_src)} ]; then cp {q(dbg_src)} /tmp_bt/prism_usb_debugd.elf && chmod {mode_oct} /tmp_bt/prism_usb_debugd.elf; fi"
        )
    return " && ".join(cmds)


def build_qemu_hot_upgrade_plan(
    target_id: str,
    *,
    prior_core_src: str = "/setting/CORE_V1.BIN",
    new_core_src: str = "/setting/CORE.BIN",
    prior_mod_src: str | None = None,
    new_mod_src: str | None = None,
    has_debugger: bool = False,
) -> list[dict[str, str]]:
    """Return ordered steps to exercise a real ``v1 -> v2`` ``core.bin`` (and optional ``.mod``) hot-upgrade in QEMU."""
    spec = resolve_qemu_stage_spec(target_id)
    mode_oct = f"{spec.senser_upload_mode:04o}"
    stage_kwargs: dict[str, Any] = {"has_debugger": has_debugger, "core_src": prior_core_src}
    if prior_mod_src is not None:
        stage_kwargs["mod_src"] = prior_mod_src
    upgrade_parts = [
        f"cp {shlex.quote(new_core_src)} /tmp_bt/mlv2/core.bin && chmod {mode_oct} /tmp_bt/mlv2/core.bin"
    ]
    if new_mod_src is not None:
        upgrade_parts.append(
            f"cp {shlex.quote(new_mod_src)} /tmp_bt/mods/PrismLink.mod && chmod {mode_oct} /tmp_bt/mods/PrismLink.mod"
        )
    return [
        {
            "step": "stage_prior",
            "shell": build_qemu_stage_shell(target_id, **stage_kwargs),
            "strict_align8": str(spec.strict_align8).lower(),
        },
        {"step": "activate_prior", "action": "pulse_menu"},
        {
            "step": "stage_new_core",
            "shell": " && ".join(upgrade_parts),
        },
        {"step": "activate_new_core", "action": "pulse_menu"},
        {
            "step": "verify_status_v2",
            "action": "check_status",
            "expect": "ver>=2",
        },
    ]
