"""Shared host transport, safety gates, USB hygiene, and receipt core (Layer 1).

Self-contained package with zero dependency on research maps or QEMU overlays so
``prism_link.py``, ``flash_ram_fast.py``, ``install_mlv2.py``, and ``reload_mod.py``
share one canonical implementation and future extraction to ``prism-loader`` /
``prism-manager`` is a clean move.
"""
from __future__ import annotations

from tools.research.camlink.gates import (
    DENYLISTED_MODS,
    check_core_gate,
    check_mod_allowed,
    core_capability,
    core_insufficient,
    mod_requirements,
    prepare_mod_bytes,
    resolve_mod_dependencies,
)
from tools.research.camlink.qemu_stage import (
    QemuStageSpec,
    build_qemu_hot_upgrade_plan,
    build_qemu_stage_shell,
    resolve_qemu_stage_spec,
)
from tools.research.camlink.receipts import (
    UptimeTracker,
    capture_failure_context,
    timed_step,
    utc_now_iso,
    write_receipt,
)
from tools.research.camlink.transport import (
    PmcaPtpWire,
    PtpWireTransport,
    QemuSocketPtpWire,
    ResilientPtpWire,
    SimulatedPtpWire,
)
from tools.research.camlink.usb_host import (
    FALLBACK_MSC_PIDS,
    FALLBACK_PC_REMOTE_PIDS,
    SENSER_ENOSPC_STATUS,
    SONY_VID,
    cleanup_senser_tmp_bt,
    close_senser_bounded,
    detect_sony_usb,
    host_lock,
    infer_target_for_usb_pid,
    is_senser_enospc,
    known_msc_pids,
    known_pc_remote_pids,
    normalize_target_id,
    reclaim_macos_ptp,
    resolve_body_usb_pids,
    temporary_msc_winusb_swap,
    mount_sony_disks_macos,
    unmount_sony_disks_macos,
    wait_for_usb_mode,
)

__all__ = [
    "DENYLISTED_MODS",
    "FALLBACK_MSC_PIDS",
    "FALLBACK_PC_REMOTE_PIDS",
    "PmcaPtpWire",
    "PtpWireTransport",
    "QemuSocketPtpWire",
    "QemuStageSpec",
    "ResilientPtpWire",
    "SENSER_ENOSPC_STATUS",
    "SONY_VID",
    "SimulatedPtpWire",
    "UptimeTracker",
    "build_qemu_hot_upgrade_plan",
    "build_qemu_stage_shell",
    "capture_failure_context",
    "check_core_gate",
    "check_mod_allowed",
    "cleanup_senser_tmp_bt",
    "close_senser_bounded",
    "core_capability",
    "core_insufficient",
    "detect_sony_usb",
    "host_lock",
    "infer_target_for_usb_pid",
    "is_senser_enospc",
    "known_msc_pids",
    "known_pc_remote_pids",
    "mod_requirements",
    "normalize_target_id",
    "prepare_mod_bytes",
    "reclaim_macos_ptp",
    "resolve_body_usb_pids",
    "resolve_mod_dependencies",
    "resolve_qemu_stage_spec",
    "temporary_msc_winusb_swap",
    "timed_step",
    "mount_sony_disks_macos",
    "unmount_sony_disks_macos",
    "utc_now_iso",
    "wait_for_usb_mode",
    "write_receipt",
]
