"""Camera detection, install planning, 1-click deployment, and receipt engine."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import struct
import sys
import threading
import zipfile

_DNU_ROOT_LOCK = threading.Lock()
import time
from typing import Any, Callable, Iterator

from src.a6400.targets.usb_debugger_compat import (
    find_debugger_target_by_model,
    load_reference_usb_extcmd,
    verify_camera_debugger_compatibility,
)
from tools import camera_debugger as cd
from tools.camera_transport import push_atomic, remote_sha256, timed_step, verify_live_v2_shim
from tools.deploy_native_usb_debugger import read_preload_safe, upload_and_verify_debugger
from tools.research.jiritsu_ram_install import JIRITSU_RAM_TARGETS
from tools.research.package_mlv2_sd import build_mlv2_sd_package
from tools.research.reload_mod import IM_PID, REQ as RELOAD_REQ, RESULT as RELOAD_RESULT
from tools.research.reload_mod import hook_bytes, parse_result, parse_smod_v2
from tools.setup_usb_debugger import build_onboarding_bundle, detect_msc_camera

from . import driver_broker, sd_sync, usb_driver
from .catalog import RETIRED_MANAGED_MOD_FILENAMES
from .ledger import KIND_DEBUGGER, KIND_SD_BOOT, KIND_TWEAK, CameraLedger, b64, unb64
from .smod import parse_smod, validate_mod_filename
from .tools_bundle import (
    RELOAD_MARKER,
    configure_libusb_backend,
    ensure_pmca,
    repo_root,
    resolve_debugger_payload_root,
    user_data_dir,
    validate_mlv2_build,
)

REF_VIEW_BASE = 0x155E6000
REF_TESTCMD_BASE = 0x05660000
MLV2_HOOKS = {
    "set_root": (0x15B91654, 16),
    "refresh": (0x15B91A80, 16),
    "open_item": (0x15B92044, 12),
}
TARGET_MLV2_LAYOUTS: dict[str, dict[str, Any]] = {
    "ilce_6400": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": MLV2_HOOKS,
    },
    "ilce_6400a": {
        "ref_view_base": 0x12F46000,
        "ref_testcmd_base": 0x05D74000,
        "hooks": {
            "set_root": (0x134F58A4, 16),
            "refresh": (0x134F5CD0, 16),
            "open_item": (0x134F6294, 12),
        },
    },
    "ilce_6100": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": {
            "set_root": (0x15B92C0C, 16),
            "refresh": (0x15B93038, 16),
            "open_item": (0x15B935FC, 12),
        },
    },
    "ilce_7c": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": {
            "set_root": (0x15DE02E0, 16),
            "refresh": (0x15DE0718, 16),
            "open_item": (0x15DE0CDC, 12),
        },
    },
    "ilce_7c_203": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": {
            "set_root": (0x15DE6BC0, 16),
            "refresh": (0x15DE6FF8, 16),
            "open_item": (0x15DE75BC, 12),
        },
    },
    "ilce_7m3": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": {
            "set_root": (0x15B688CA, 16),
            "refresh": (0x15B68A20, 16),
            "open_item": (0x15B68FD0, 12),
        },
    },
    "ilce_7rm4a": {
        "ref_view_base": REF_VIEW_BASE,
        "ref_testcmd_base": REF_TESTCMD_BASE,
        "hooks": {
            "set_root": (REF_VIEW_BASE + 0x6E22E4, 16),
            "refresh": (REF_VIEW_BASE + 0x6E2728, 16),
            "open_item": (REF_VIEW_BASE + 0x6E2CEC, 12),
        },
    },
}
GUARD_REMOTE = "/tmp_bt/mlv2_guard"
REQ_REMOTE = "/tmp_bt/mlv2.req"
PRELOAD_REMOTE = "/etc/ld.so.preload"
SENSER_ABSENT_MARKER = "Senser file control error 130"
SD_BOOT_HOOK = "/setting/mlv2_sd_boot_hook.so"


def _resolve_jiritsu_libjit(root: Path, mlv2_dir: Path, target_id: str) -> Path | None:
    """Locate a built ``libJit.so`` RAM-launch payload for ``target_id``."""
    candidates = [
        mlv2_dir / "libJit.so",
        mlv2_dir / "companion" / "libJit.so",
        root / "artifacts" / "tests" / f"mlv2-{target_id}-ram" / "libJit.so",
    ]
    if target_id == "ilce_7m3":
        candidates.append(root / "artifacts" / "tests" / "mlv2-ilce7m3-ram-usb" / "libJit.so")
    elif target_id == "ilce_7c_203":
        candidates.append(root / "artifacts" / "tests" / "mlv2-a7c203-ram-usb" / "libJit.so")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _build_per_property_tweak_manager(backend: Any) -> tuple[dict[str, tuple[str, Any]], Any]:
    """Build a per-property PMCA tweak table over ``BackupPlatformDataInterface``.

    ``Sony-PMCA-RE``'s ``TweakInterface`` hardcodes ``BackupPatchDataInterface``, which issues
    ``SONY_ADJUST_BACKUP_PDT_READ`` ``(0x0603, 5)`` to transfer the entire ~1.17 MB ``Backup.bin``
    image over USB and stalls the Senser Bulk-IN pipe on ``ILCE-6400`` and related bodies.
    Per-property ``BackupPlatformDataInterface`` uses small inline AdjustControl packets instead
    (``readBackup`` ``0x0603/1``, ``writeBackup`` ``0x0603/2``, ``saveBackup`` ``0x0603/3``,
    ``getBackupPresetDataStatus`` ``0x0603/6``, ``setBackupId1`` ``0x0603/15``).
    """
    from collections import OrderedDict
    from pmca.platform.backup import BackupInterface, BackupPlatformDataInterface
    from pmca.platform.tweaks import (
        BooleanBackupTweak,
        LanguageTweak,
        RecLimit4kTweak,
        RecLimitTweak,
    )

    class _CachedPlatformDataInterface(BackupPlatformDataInterface):
        def __init__(self, be: Any) -> None:
            super().__init__(be)
            self._prop_cache: dict[int, bytes] = {}
            self._region_cache: str | None = None
            self.successful_reads = 0
            self.last_read_error: Exception | None = None

        def getRegion(self) -> str:
            if self._region_cache is None:
                raw_status = bytes(self.backend.getBackupStatus())
                if len(raw_status) <= 0x14:
                    raise RuntimeError(
                        f"Unexpected Senser backup status length ({len(raw_status)} bytes)"
                    )
                self._region_cache = raw_status[0x14:].split(b"\x00", 1)[0].decode("latin1")
            return self._region_cache

        def readProp(self, prop_id: int) -> bytes:
            key = int(prop_id)
            if key not in self._prop_cache:
                try:
                    raw = bytes(self.backend.readBackup(key))
                except Exception as exc:
                    self.last_read_error = exc
                    raise
                self.successful_reads += 1
                self._prop_cache[key] = raw
            return self._prop_cache[key]

        def writeProp(self, prop_id: int, data: bytes | bytearray) -> None:
            key = int(prop_id)
            payload = bytes(data)
            self.backend.writeBackup(key, payload)
            self._prop_cache[key] = payload

    data_iface = _CachedPlatformDataInterface(backend)
    backup = BackupInterface(data_iface)
    tweaks: dict[str, tuple[str, Any]] = OrderedDict(
        [
            ("recLimit", ("Disable video recording limit", RecLimitTweak(backup))),
            ("recLimit4k", ("Disable 4K video recording limit", RecLimit4kTweak(backup))),
            ("language", ("Unlock all languages", LanguageTweak(backup))),
            (
                "palNtscSelector",
                ("Enable PAL / NTSC selector & warning", BooleanBackupTweak(backup, "palNtscSelector")),
            ),
            (
                "usbAppInstaller",
                ("Enable USB app installer", BooleanBackupTweak(backup, "usbAppInstaller")),
            ),
        ]
    )
    return tweaks, data_iface


def _senser_file_absent(cam: Any, path: str) -> bool:
    """True when a Senser read reports the file as absent (error 130)."""
    try:
        cam.readFile(path)
    except Exception as exc:
        if SENSER_ABSENT_MARKER in str(exc):
            return True
        raise
    return False


def _remove_sd_boot(cam: Any, entries: list[dict[str, Any]]) -> dict[str, object]:
    """Drop only the SD-Boot line from the preload, then delete its files, verified by read-back."""
    preload, exists = read_preload_safe(cam)
    hook = SD_BOOT_HOOK.encode()
    if exists and hook in preload.split():
        kept = [line for line in preload.splitlines() if line.strip() != hook]
        desired = b"".join(line + b"\n" for line in kept)
        if not desired.strip() and not entries[0]["before"]["preload_existed"]:
            cam.deleteFile(PRELOAD_REMOTE)
            if not _senser_file_absent(cam, PRELOAD_REMOTE):
                raise RuntimeError("/etc/ld.so.preload still exists after delete")
        else:
            cam.writeFile(PRELOAD_REMOTE, desired)
            if cam.readFile(PRELOAD_REMOTE) != desired:
                raise RuntimeError("/etc/ld.so.preload read-back mismatch after removing the SD-Boot hook")
        preload, exists = read_preload_safe(cam)
    if exists and hook in preload:
        raise RuntimeError("/etc/ld.so.preload still names the SD-Boot hook; its files were left in place")
    removed = []
    for path in sorted({p for e in entries for p in e.get("remote_files") or []}):
        if not _senser_file_absent(cam, path):
            cam.deleteFile(path)
        if not _senser_file_absent(cam, path):
            raise RuntimeError(f"{path} still exists after delete")
        removed.append(path)
    return {"removed": removed}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unique_receipt_path(receipts_dir: Path, prefix: str) -> Path:
    receipts_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = receipts_dir / f"{prefix}-{stamp}.json"
    counter = 1
    while candidate.exists():
        candidate = receipts_dir / f"{prefix}-{stamp}-{counter}.json"
        counter += 1
    return candidate



_SUBBUILD_BY_VERSION_TXT: dict[str, tuple[str, str, str]] = {
    "38111_03.2019052701": ("8.2.5.7", "ILCE-6400 FW 2.00 · 8.2.5.7 (Retail)", "ilce_6400_8257"),
    "38111_06.2021081003": ("8.2.6.0", "ILCE-6400 FW 2.00 · 8.2.6.0", "ilce_6400"),
}

_SUBBUILD_BY_ORIL: dict[int, tuple[str, str, str]] = {
    0x644D3380: ("8.2.5.7", "ILCE-6400 FW 2.00 · 8.2.5.7 (Retail)", "ilce_6400_8257"),
    0x644F1000: ("8.2.6.0", "ILCE-6400 FW 2.00 · 8.2.6.0", "ilce_6400"),
    0x644F5B80: ("1.01", "ILCE-6400A FW 1.01", "ilce_6400a"),
    0x64588400: ("2.03", "ILCE-7C FW 2.03", "ilce_7c_203"),
    0x64696C80: ("4.04", "ILCE-7M3 FW 4.04", "ilce_7m3"),
    0x645B1A00: ("1.13", "ILCE-7RM4A FW 1.13", "ilce_7rm4a"),
    0x64560700: ("2.02", "ZV-E10 FW 2.02/2.03", "zv_e10"),
}


def classify_camera_subbuild(
    version_txt: str | None,
    oril_b8: int | None,
    oril_bc: int | None = None,
    *,
    model_name: str = "",
    target_id: str = "",
) -> dict[str, object]:
    """Identify the camera sub-build from /version.txt and/or ORIL_DATA_VA (0xB8)."""
    del oril_bc
    ver_clean = (version_txt or "").strip().splitlines()[0].strip() if (version_txt or "").strip() else ""
    oril_hex = f"{oril_b8:08x}" if oril_b8 is not None else None
    model_upper = (model_name or "").upper()
    is_a6100 = target_id == "ilce_6100" or "6100" in model_upper

    if ver_clean in _SUBBUILD_BY_VERSION_TXT:
        sub_id, label, resolved = _SUBBUILD_BY_VERSION_TXT[ver_clean]
        return {
            "subbuild_id": sub_id,
            "subbuild_label": label,
            "resolved_target_id": resolved,
            "version_txt": ver_clean or None,
            "oril_id_hex": oril_hex,
        }
    if oril_b8 == 0x644F1000 and is_a6100:
        return {
            "subbuild_id": "1.00",
            "subbuild_label": "ILCE-6100 FW 1.00",
            "resolved_target_id": "ilce_6100",
            "version_txt": ver_clean or None,
            "oril_id_hex": oril_hex,
        }
    if oril_b8 is not None and oril_b8 in _SUBBUILD_BY_ORIL:
        sub_id, label, resolved = _SUBBUILD_BY_ORIL[oril_b8]
        return {
            "subbuild_id": sub_id,
            "subbuild_label": label,
            "resolved_target_id": resolved,
            "version_txt": ver_clean or None,
            "oril_id_hex": oril_hex,
        }
    return {
        "subbuild_id": None,
        "subbuild_label": None,
        "resolved_target_id": target_id or None,
        "version_txt": ver_clean or None,
        "oril_id_hex": oril_hex,
    }


def parse_mod_loader_log_meta(log_text: str) -> dict[str, object]:
    """Extract core_init version, oril_id, and diagnostic error lines from mod_loader.log."""
    core_init: int | None = None
    oril_b8: int | None = None
    error_lines: list[str] = []
    for raw_line in (log_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        idx = 0
        if len(parts) >= 3 and len(parts[0]) == 8 and all(ch in "0123456789abcdefABCDEF" for ch in parts[0]):
            idx = 1
        key = parts[idx] if idx < len(parts) else ""
        val_tok = parts[idx + 1] if idx + 1 < len(parts) else ""
        if key == "core_init" and val_tok:
            try:
                core_init = int(val_tok, 16)
            except ValueError:
                pass
        elif key == "oril_id" and val_tok:
            try:
                oril_b8 = int(val_tok, 16)
            except ValueError:
                pass
        elif key in ("tgl_err", "oril_err", "tgt_nomatch", "tgt_nolib"):
            error_lines.append(line)
    return {
        "core_init_version": core_init,
        "oril_b8": oril_b8,
        "oril_id_hex": f"{oril_b8:08x}" if oril_b8 is not None else None,
        "error_lines": error_lines[-10:],
    }


def inspect_remote_core(
    core_bytes: bytes | None,
    local_mlv2_status: dict[str, object] | None,
    log_meta: dict[str, object],
) -> dict[str, object]:
    """Summarize live /tmp_bt/mlv2/core.bin capabilities and upgrade status."""
    core_init = log_meta.get("core_init_version")
    local_can_upgrade = bool(
        local_mlv2_status and local_mlv2_status.get("available") and local_mlv2_status.get("tgt1_capable")
    )
    local_aux = bool(local_mlv2_status and local_mlv2_status.get("aux_capable"))
    if core_bytes is None:
        outdated = bool(isinstance(core_init, int) and core_init < 6)
        return {
            "remote_core_sha256": None,
            "remote_core_bytes": 0,
            "remote_core_tgt1_capable": None,
            "remote_core_aux_capable": None,
            "remote_core_excl_capable": None,
            "remote_core_reload_capable": None,
            "remote_core_outdated": outdated,
            "needs_core_upgrade": bool(outdated and local_can_upgrade),
            "core_init_version": core_init,
            "loader_label": (
                f"MLv2 pre-TGT1 (CTX v{core_init})" if outdated else "Not staged"
            ),
        }

    tgt1_cap = b"oril_id" in core_bytes
    aux_cap = b"tgt_aux_nomatch" in core_bytes
    excl_cap = tgt1_cap and b"ctx_v4_migrated" in core_bytes
    reload_cap = RELOAD_MARKER in core_bytes
    outdated = ((not tgt1_cap) or (isinstance(core_init, int) and core_init < 6)
                or (local_aux and not aux_cap))
    if tgt1_cap and excl_cap and aux_cap:
        label = "MLv2 build-6+ (TGT1+aux)"
    elif tgt1_cap and excl_cap:
        label = "MLv2 build-6+ (TGT1)"
    elif tgt1_cap:
        label = "MLv2 (TGT1)"
    elif isinstance(core_init, int):
        label = f"MLv2 pre-TGT1 (CTX v{core_init} / build-5)"
    else:
        label = "MLv2 pre-TGT1 (update needed)"
    return {
        "remote_core_sha256": _sha256_bytes(core_bytes),
        "remote_core_bytes": len(core_bytes),
        "remote_core_tgt1_capable": tgt1_cap,
        "remote_core_aux_capable": aux_cap,
        "remote_core_excl_capable": excl_cap,
        "remote_core_reload_capable": reload_cap,
        "remote_core_outdated": outdated,
        "needs_core_upgrade": bool(outdated and local_can_upgrade),
        "core_init_version": core_init,
        "loader_label": label,
    }


class LiveCameraTransport:
    """Default hardware transport wrapping ``camera_debugger``, ``setup_usb_debugger``, and ``pmca``."""

    def __init__(self, root: Path, data_dir: Path):
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self._broker: driver_broker.BrokerClient | None = None
        self.last_driver_swap: dict[str, object] = {}

    def _get_broker(self) -> driver_broker.BrokerClient:
        if self._broker is None:
            self._broker = driver_broker.BrokerClient(self.data_dir)
            atexit.register(self.close)
        return self._broker

    def close(self) -> None:
        """Stop the elevated broker; it restores any mass-storage driver it still holds."""
        if self._broker is not None:
            self._broker.close()

    @contextmanager
    def _driver_swap(self) -> Iterator[None]:
        """Temporarily bind WinUSB for one Senser session, then give the MSC device back to Windows.

        Only runs on Windows with a verified bundled helper. When the broker cannot start
        (UAC declined, no helper), the session proceeds unchanged and ``run_senser`` falls back
        to the ``DriverMissing`` dialog.
        """
        if os.name != "nt" or not usb_driver.helper_status()["verified"]:
            yield
            return
        records = usb_driver.scan_sony_usb()
        msc_pids = sorted(
            {c["pid"] for c in (usb_driver.classify_device(r) for r in records)
             if c["role"] == "mass_storage" and c["needs_driver"] and c["eligible"]}
        )
        senser_ready = any(p.pid == 0x0336 for p in usb_driver.our_driver_packages()) or any(
            r.pid in usb_driver.SENSER_PIDS and r.service.lower() in usb_driver.LIBUSB_SERVICES for r in records
        )
        self.last_driver_swap = {"msc_pids": msc_pids, "senser_preinstalled": senser_ready}
        if not msc_pids and senser_ready:
            yield
            return
        bound: list[int] = []
        try:
            broker = self._get_broker()
            if not senser_ready:
                broker.call("bind", pid=0x0336)
            for pid in msc_pids:
                broker.call("bind", pid=pid)
                bound.append(pid)
        except driver_broker.BrokerUnavailable as exc:
            self.last_driver_swap["error"] = str(exc)
            yield
            return
        except Exception:
            for pid in bound:
                self._restore_quietly(pid)
            raise
        try:
            yield
        finally:
            for pid in bound:
                self._restore_quietly(pid)

    def _restore_quietly(self, pid: int) -> None:
        try:
            self._get_broker().call("restore", pid=pid)
            self.last_driver_swap.setdefault("restored", []).append(pid)  # type: ignore[union-attr]
        except Exception as exc:  # the startup check offers a manual restore
            self.last_driver_swap["restore_error"] = f"{type(exc).__name__}: {exc}"

    def switch_to_msc(self) -> list[dict[str, object]]:
        """Ask a camera in MTP/PC Remote mode to re-enumerate as mass storage (Sony PTP 0x9282)."""
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        attempts = cd.request_msc_switch()
        if any(a.get("sent") for a in attempts):
            cd.wait_for_msc(timeout=20)
        return attempts

    def restore_windows_drivers(self) -> object:
        """Remove every WinUSB package this app installed (one UAC prompt via the broker)."""
        return self._get_broker().call("restore_all")

    @contextmanager
    def debugger_session(self) -> Iterator[Any]:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        configure_libusb_backend()
        os.environ.setdefault(
            "BIONZX_DEBUGGER_LOCK_PATH",
            str(self.data_dir / "native-usb-debugger.host.lock"),
        )
        with cd.connect("auto") as dbg:
            yield dbg

    def detect_msc_identity(self) -> dict[str, str]:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        return detect_msc_camera()

    def run_senser(self, callback: Callable[[Any], None]) -> None:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        configure_libusb_backend()
        from pmca.commands.usb import senserShellCommand

        completed: dict[str, bool] = {"ran": False}

        def _tracked(cam: Any) -> None:
            completed["ran"] = True
            callback(cam)

        failure: Exception | None = None
        try:
            with self._driver_swap():
                senserShellCommand(driverName="libusb", complete=_tracked)
        except Exception as exc:
            if completed["ran"]:
                raise
            failure = exc
        if completed["ran"]:
            return
        # PMCA prints and returns (no exception) when the camera is not reachable through
        # libusb, so a session that never reached the callback is a failure, not success.
        blockers = usb_driver.blocking_devices(usb_driver.scan_sony_usb())
        detail = f"{type(failure).__name__}: {failure}" if failure else "Senser session did not complete"
        if blockers:
            raise usb_driver.DriverMissing(blockers, detail=detail) from failure
        raise RuntimeError(
            f"Senser USB operation failed ({detail}). Set the camera's USB Connection mode to "
            "'Auto' (not permanent Mass Storage), reconnect, and retry."
        ) from failure

    def run_jiritsu_ram_install(
        self,
        *,
        target_id: str,
        archive_path: Path,
        libjit_path: Path,
        output_path: Path,
        poll_receipt: bool = True,
    ) -> dict[str, object]:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        configure_libusb_backend()
        from tools.research import jiritsu_ram_install as jri

        argv = [
            "--target",
            target_id,
            "--archive",
            str(archive_path),
            "--libjit",
            str(libjit_path),
            "--output",
            str(output_path),
            "--run",
        ]
        if poll_receipt:
            argv.append("--poll-receipt")
        with self._driver_swap():
            rc = jri.main(argv)
        receipt: dict[str, object] = {}
        if output_path.is_file():
            receipt = json.loads(output_path.read_text(encoding="utf-8"))
        if rc != 0:
            err_marker = ((receipt.get("execution") or {}).get("receipt_status") or {}).get("marker")
            raise RuntimeError(
                f"Jiritsu RAM install failed for {target_id} (exit={rc}, marker={err_marker or 'unknown'})"
            )
        return receipt

    def query_tweaks(self, cam: Any) -> list[dict[str, object]]:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        from pmca.platform.backend.senser import SenserPlatformBackend

        backend = SenserPlatformBackend(cam)
        backend.start()
        try:
            tweaks, data_iface = _build_per_property_tweak_manager(backend)
            rows: list[dict[str, object]] = []
            for name, (desc, tweak) in tweaks.items():
                if tweak.available():
                    rows.append(
                        {
                            "id": str(name),
                            "description": str(desc),
                            "enabled": bool(tweak.enabled()),
                            "value": str(tweak.strValue()),
                            "available": True,
                        }
                    )
            if not rows and data_iface.successful_reads == 0 and data_iface.last_read_error is not None:
                raise RuntimeError(
                    f"PMCA backup property readout failed: {data_iface.last_read_error}"
                ) from data_iface.last_read_error
            return rows
        finally:
            stop = getattr(backend, "stop", None)
            if callable(stop):
                stop()

    def apply_tweaks(self, cam: Any, desired: dict[str, bool]) -> list[dict[str, object]]:
        ensure_pmca(root=self.root, data_dir=self.data_dir)
        from pmca.platform.backend.senser import SenserPlatformBackend

        backend = SenserPlatformBackend(cam)
        backend.start()
        try:
            tweaks, data_iface = _build_per_property_tweak_manager(backend)
            for tweak_id in desired:
                entry = tweaks.get(tweak_id)
                if entry is None or not entry[1].available():
                    if data_iface.successful_reads == 0 and data_iface.last_read_error is not None:
                        raise RuntimeError(
                            f"PMCA backup property readout failed: {data_iface.last_read_error}"
                        ) from data_iface.last_read_error
                    raise RuntimeError(f"PMCA tweak {tweak_id!r} is not available on this model/region")

            if desired:
                backend.setBackupProtection(False)
                try:
                    for tweak_id, target_enabled in desired.items():
                        tweaks[tweak_id][1].setEnabled(bool(target_enabled))
                    backend.syncBackup()
                finally:
                    backend.setBackupProtection(True)

            # Fresh uncached read-back straight from camera backup state to confirm persistence.
            verify_tweaks, _ = _build_per_property_tweak_manager(backend)
            readback: dict[str, dict[str, object]] = {}
            for tweak_id, target_enabled in desired.items():
                v_entry = verify_tweaks.get(tweak_id)
                if v_entry is None or not v_entry[1].available():
                    raise RuntimeError(
                        f"PMCA tweak {tweak_id!r} became unavailable during read-back verification"
                    )
                actual = bool(v_entry[1].enabled())
                if actual is not bool(target_enabled):
                    raise RuntimeError(
                        f"PMCA tweak {tweak_id!r} read-back mismatch: expected {bool(target_enabled)}, got {actual}"
                    )
                readback[tweak_id] = {
                    "enabled": actual,
                    "value": str(v_entry[1].strValue()),
                }
            return [
                {"id": k, "enabled": v["enabled"], "value": v["value"]}
                for k, v in readback.items()
            ]
        finally:
            stop = getattr(backend, "stop", None)
            if callable(stop):
                stop()


class CameraService:
    """High-level detection, planning, 1-click deployment, and receipt service."""

    def __init__(
        self,
        *,
        root: Path | None = None,
        data_dir: Path | None = None,
        transport: Any | None = None,
    ):
        self.root = repo_root(root)
        self.data_dir = user_data_dir(data_dir, root=self.root)
        self.transport = transport or LiveCameraTransport(self.root, self.data_dir)

    def _exec(self, dbg: Any, cmd: str, *, check: bool = False) -> str:
        res = dbg.request(cd.OP_EXEC, cmd.encode("utf-8"))
        out = res["payload"].decode("utf-8", errors="replace")
        if check and (res.get("status", 0) or res.get("flags", 0)):
            raise RuntimeError(
                f"Camera command failed (status={res.get('status')}, flags={res.get('flags')}): {cmd}: {out.strip()}"
            )
        return out

    def _probe_debugger_info(self, dbg: Any) -> str:
        """Query debugger info via OP_INFO (supported on both v1 and v2 daemons)."""
        return dbg.request(cd.OP_INFO)["payload"].decode("utf-8", errors="replace").strip()

    def _find_im_pid(self, dbg: Any) -> int:
        """Locate the single running ``im.elf`` PID dynamically (fail-closed if 0 or >1)."""
        ps_raw = dbg.request(cd.OP_PS)["payload"].decode("utf-8", errors="replace")
        pids: list[int] = []
        for line in ps_raw.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit() and parts[1].strip() == "im.elf":
                pids.append(int(parts[0]))
        if not pids:
            raise RuntimeError("No running 'im.elf' process found on camera; aborting safely.")
        if len(pids) > 1:
            raise RuntimeError(f"Multiple 'im.elf' processes found ({pids}); aborting safely.")
        pid = pids[0]
        comm = self._exec(dbg, f"cat /proc/{pid}/comm").strip()
        if comm != "im.elf":
            raise RuntimeError(f"PID {pid} is {comm!r}, expected 'im.elf'; aborting safely.")
        return pid

    def _read_im_layout(
        self,
        dbg: Any,
        im_pid: int,
        *,
        target_id: str = "ilce_6400",
    ) -> dict[str, int | None]:
        """Resolve ``viewUnified2.so`` and ``libtestcmd.so`` runtime bases from ``/proc/<pid>/maps``."""
        spec = TARGET_MLV2_LAYOUTS.get(target_id, TARGET_MLV2_LAYOUTS["ilce_6400"])
        ref_view = int(spec["ref_view_base"])
        ref_testcmd = int(spec["ref_testcmd_base"])
        maps_bytes, _ = dbg.read_all(f"/proc/{im_pid}/maps", limit=512 * 1024)
        view_base: int | None = None
        testcmd_base: int | None = None
        for line in maps_bytes.decode("utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) < 6 or parts[2] != "00000000":
                continue
            addr_text = parts[0].split("-", 1)[0]
            try:
                base = int(addr_text, 16)
            except ValueError:
                continue
            path = parts[5]
            if path.endswith("/viewUnified2.so") and view_base is None:
                view_base = base
            elif path.endswith("/libtestcmd.so") and testcmd_base is None:
                testcmd_base = base
        return {
            "im_pid": im_pid,
            "view_base": view_base,
            "testcmd_base": testcmd_base,
            "view_bias": (view_base - ref_view) if view_base is not None else None,
            "testcmd_bias": (testcmd_base - ref_testcmd) if testcmd_base is not None else None,
        }

    def _read_hooks(
        self,
        dbg: Any,
        im_pid: int = IM_PID,
        view_bias: int = 0,
        *,
        target_id: str = "ilce_6400",
    ) -> dict[str, str]:
        hooks = TARGET_MLV2_LAYOUTS.get(target_id, TARGET_MLV2_LAYOUTS["ilce_6400"])["hooks"]
        return {
            name: dbg.memory(im_pid, (addr + view_bias) & 0xFFFFFFFF, size).hex()
            for name, (addr, size) in hooks.items()
        }

    @staticmethod
    def _expected_v2_branches(entries: list[int], testcmd_bias: int = 0) -> list[bytes]:
        return [
            b"\xdf\xf8\x00\xf0" + struct.pack("<I", (e + testcmd_bias) & 0xFFFFFFFF)
            for e in entries
        ]

    def _inspect_debugger_state(self, dbg: Any, *, target_id: str = "ilce_6400") -> dict[str, object]:
        info = self._probe_debugger_info(dbg)
        uptime_parts = self._exec(dbg, "cat /proc/uptime").strip().split()
        uptime = uptime_parts[0] if uptime_parts else ""
        im_pid: int | None = None
        comm = ""
        view_bias: int | None = None
        testcmd_bias: int | None = None
        hooks: dict[str, str] = {}
        try:
            im_pid = self._find_im_pid(dbg)
            comm = "im.elf"
            if target_id in TARGET_MLV2_LAYOUTS:
                layout = self._read_im_layout(dbg, im_pid, target_id=target_id)
                view_bias = layout["view_bias"]
                testcmd_bias = layout["testcmd_bias"]
                if view_bias is not None:
                    hooks = self._read_hooks(dbg, im_pid, view_bias, target_id=target_id)
        except RuntimeError:
            pass
        core_present = (
            self._exec(dbg, "test -f /tmp_bt/mlv2/core.bin && echo YES").strip() == "YES"
        )
        raw_mods = self._exec(
            dbg, 'for f in /tmp_bt/mods/*.mod; do [ -f "$f" ] && echo "$f"; done'
        )
        staged_mods: list[dict[str, object]] = []
        for line in raw_mods.splitlines():
            remote_path = line.strip()
            if not remote_path.endswith(".mod"):
                continue
            fname = Path(remote_path).name
            try:
                blob, truncated = dbg.read_all(remote_path, limit=1024 * 1024)
                digest = None if truncated else _sha256_bytes(blob)
                size = len(blob)
            except Exception:
                digest = None
                size = None
            staged_mods.append(
                {
                    "filename": fname,
                    "remote_path": remote_path,
                    "bytes": size,
                    "sha256": digest,
                }
            )
        try:
            ver_blob, _ = dbg.read_all("/version.txt", limit=4096)
            version_txt = ver_blob.decode("utf-8", errors="replace").strip()
        except Exception:
            try:
                ver_blob, _ = dbg.read_all("/version.txt", limit=4096)
                version_txt = ver_blob.decode("utf-8", errors="replace").strip()
            except Exception:
                version_txt = self._exec(dbg, "cat /version.txt 2>/dev/null").strip()
        try:
            log_blob, _ = dbg.read_all("/tmp_bt/mods/mod_loader.log", limit=64 * 1024)
            log_lines = log_blob.decode("utf-8", errors="replace").splitlines()
            log_tail = "\n".join(log_lines[-60:]).strip()
        except Exception:
            log_tail = self._exec(
                dbg, "tail -n 60 /tmp_bt/mods/mod_loader.log 2>/dev/null"
            ).strip()
        remote_core_bytes: bytes | None = None
        if core_present:
            try:
                blob, truncated = dbg.read_all("/tmp_bt/mlv2/core.bin", limit=256 * 1024)
                if not truncated and blob:
                    remote_core_bytes = blob
            except Exception:
                remote_core_bytes = None
        caution_md5 = None
        if target_id == "ilce_6100":
            md5_out = self._exec(dbg, "md5sum /usr/lib/CautionConfig.so 2>/dev/null").strip().split()
            if md5_out and len(md5_out[0]) == 32:
                caution_md5 = md5_out[0].lower()
        return {
            "debugger_info": info,
            "uptime": uptime,
            "im_pid": im_pid,
            "im_comm": comm,
            "view_bias": view_bias,
            "testcmd_bias": testcmd_bias,
            "hooks": hooks,
            "core_present": core_present,
            "remote_core_bytes": remote_core_bytes,
            "version_txt": version_txt,
            "staged_mods": staged_mods,
            "log_tail": log_tail,
            "caution_md5": caution_md5,
        }

    def detect_camera(self, *, mlv2_status: dict[str, object] | None = None) -> dict[str, object]:
        """Passively detect connected camera state without forcing any USB mode switch."""
        target_id = str((mlv2_status or {}).get("target_id") or "ilce_6400")
        msc_identity: dict[str, str] | None = None
        msc_error: str | None = None
        try:
            msc_identity = self.transport.detect_msc_identity()
        except Exception as exc:
            msc_error = f"{type(exc).__name__}: {exc}"

        msc_model = (msc_identity or {}).get("model_name") or ""
        msc_fw = (msc_identity or {}).get("firmware_version") or ""
        msc_spec = find_debugger_target_by_model(msc_model, msc_fw or None) if msc_model else None
        if msc_spec is not None:
            inspect_target_id = msc_spec.target_id
        elif msc_model:
            inspect_target_id = "unknown"
        else:
            inspect_target_id = target_id

        dbg_details: dict[str, object] | None = None
        dbg_error: str | None = None
        try:
            with self.transport.debugger_session() as dbg:
                dbg_details = self._inspect_debugger_state(dbg, target_id=inspect_target_id)
        except Exception as exc:
            dbg_error = f"{type(exc).__name__}: {exc}"

        if dbg_details is not None:
            default_model = {
                "ilce_6400a": "ILCE-6400A",
                "ilce_6100": "ILCE-6100",
                "ilce_7c": "ILCE-7C",
                "ilce_7c_203": "ILCE-7C",
                "ilce_7m3": "ILCE-7M3",
            }.get(target_id, "ILCE-6400")
            model_name = msc_model or default_model
            model_code = (msc_identity or {}).get("model_code") or ""
            caution_md5 = dbg_details.get("caution_md5")
            firmware_version = msc_fw
            if not firmware_version and inspect_target_id == "ilce_6100" and caution_md5 == "a19110bd3d3dc7c45b4437a0cbba4839":
                firmware_version = "1.00"
            spec = msc_spec if msc_model else find_debugger_target_by_model(model_name, firmware_version or None)
            hook_state = "unknown"
            hooks = dbg_details.get("hooks", {})
            testcmd_bias = dbg_details.get("testcmd_bias")
            hook_defs = TARGET_MLV2_LAYOUTS.get(inspect_target_id, {}).get("hooks", {})
            if (
                mlv2_status
                and mlv2_status.get("available")
                and inspect_target_id == target_id
                and hook_defs
                and hooks
                and testcmd_bias is not None
            ):
                entries = mlv2_status.get("entry_ints") or []
                expect = self._expected_v2_branches(entries, int(testcmd_bias))
                if (
                    len(entries) == 3
                    and len(hook_defs) == len(expect) == 3
                    and set(hooks) == set(hook_defs)
                    and all(bytes.fromhex(hooks[k])[:8] == e for k, e in zip(hook_defs, expect))
                ):
                    hook_state = "v2"
            if hook_state == "unknown" and dbg_details.get("core_present"):
                hook_state = "v2_core_staged"
            log_meta = parse_mod_loader_log_meta(str(dbg_details.get("log_tail") or ""))
            core_info = inspect_remote_core(
                dbg_details.get("remote_core_bytes"),
                mlv2_status,
                log_meta,
            )
            subbuild = classify_camera_subbuild(
                str(dbg_details.get("version_txt") or ""),
                log_meta.get("oril_b8"),
                model_name=model_name,
                target_id=inspect_target_id,
            )
            return {
                "connected": True,
                "state": "debugger_ready",
                "transport": "native_debugger",
                "debugger_active": True,
                "model_name": model_name,
                "model_code": model_code,
                "firmware_version": firmware_version,
                "caution_md5": caution_md5,
                "qualification": spec.qualification if spec else "unknown",
                "bootstrap_mode": spec.bootstrap_mode if spec else "unknown",
                "mlv2_hook_state": hook_state,
                "staged_mods": dbg_details["staged_mods"],
                "uptime": dbg_details["uptime"],
                "im_pid": dbg_details["im_pid"],
                "im_comm": dbg_details["im_comm"],
                "debugger_info": dbg_details["debugger_info"],
                "log_tail": dbg_details["log_tail"],
                **subbuild,
                **core_info,
                "detail": "Native USB debugger active in normal Mass Storage mode.",
            }

        if msc_identity is not None:
            model_name = msc_identity.get("model_name") or "Unknown Sony Camera"
            firmware_version = msc_identity.get("firmware_version") or ""
            spec = find_debugger_target_by_model(model_name, firmware_version or None)
            if spec is not None and spec.bootstrap_mode == "sd_boot_only":
                return {
                    "connected": True,
                    "state": "msc_sd_boot",
                    "transport": "msc",
                    "debugger_active": False,
                    "model_name": model_name,
                    "model_code": msc_identity.get("model_code", ""),
                    "firmware_version": firmware_version,
                    "qualification": spec.qualification,
                    "bootstrap_mode": spec.bootstrap_mode,
                    "mlv2_hook_state": "none",
                    "staged_mods": [],
                    "detail": (
                        f"{model_name} detected in Mass Storage mode. 1-Click Install will write MLV2.TAR "
                        "to the SD card and install SD-Boot (/setting/mlv2_sd_boot.sh) via Senser."
                    ),
                }
            if spec is not None and spec.bootstrap_mode == "jiritsu_ram_only" and spec.target_id in JIRITSU_RAM_TARGETS:
                return {
                    "connected": True,
                    "state": "msc_jiritsu_ram",
                    "transport": "msc",
                    "debugger_active": False,
                    "model_name": model_name,
                    "model_code": msc_identity.get("model_code", ""),
                    "firmware_version": firmware_version,
                    "qualification": spec.qualification,
                    "bootstrap_mode": spec.bootstrap_mode,
                    "mlv2_hook_state": "none",
                    "staged_mods": [],
                    "detail": (
                        f"{model_name} detected in Mass Storage mode. 1-Click Install will package a slim "
                        "MLV2.TAR and RAM-launch Mod Loader v2 over Senser/Jiritsu (volatile; zero flash writes)."
                    ),
                }
            if spec is not None and spec.bootstrap_mode != "senser_ff01":
                return {
                    "connected": True,
                    "state": "msc_blocked",
                    "transport": "msc",
                    "debugger_active": False,
                    "model_name": model_name,
                    "model_code": msc_identity.get("model_code", ""),
                    "firmware_version": firmware_version,
                    "qualification": spec.qualification,
                    "bootstrap_mode": spec.bootstrap_mode,
                    "mlv2_hook_state": "none",
                    "staged_mods": [],
                    "detail": (
                        f"{spec.model_name} uses {spec.bootstrap_mode} and does not allow the "
                        "Senser FileControl debugger installer. Runtime mod deployment is blocked."
                    ),
                }
            if spec is not None:
                return {
                    "connected": True,
                    "state": "msc_verified",
                    "transport": "msc",
                    "debugger_active": False,
                    "model_name": model_name,
                    "model_code": msc_identity.get("model_code", ""),
                    "firmware_version": firmware_version,
                    "qualification": spec.qualification,
                    "bootstrap_mode": spec.bootstrap_mode,
                    "mlv2_hook_state": "none",
                    "staged_mods": [],
                    "detail": (
                        f"{model_name} detected in Mass Storage mode. 1-Click Install will bootstrap "
                        "the native USB debugger (once) and deploy Mod Loader v2."
                    ),
                }
            return {
                "connected": True,
                "state": "msc_unsupported",
                "transport": "msc",
                "debugger_active": False,
                "model_name": model_name,
                "model_code": msc_identity.get("model_code", ""),
                "firmware_version": firmware_version,
                "qualification": "unverified",
                "bootstrap_mode": "unknown",
                "mlv2_hook_state": "none",
                "staged_mods": [],
                "detail": (
                    f"{model_name} is not yet qualified for automatic debugger install. "
                    "Use Tools -> Collect Onboarding Bundle for a safe read-only dump."
                ),
            }

        return {
            "connected": False,
            "state": "offline",
            "transport": "none",
            "debugger_active": False,
            "model_name": None,
            "model_code": None,
            "firmware_version": None,
            "qualification": None,
            "bootstrap_mode": None,
            "mlv2_hook_state": "none",
            "staged_mods": [],
            "detail": msc_error or dbg_error or "No Sony camera detected. Connect via USB in Mass Storage mode.",
        }

    def read_live_tweaks(self) -> dict[str, object]:
        """Enter Senser once to read current PMCA tweak states without modifying anything."""
        identity = self.transport.detect_msc_identity()
        model_name = identity.get("model_name") or ""
        fw = identity.get("firmware_version") or None
        spec = find_debugger_target_by_model(model_name, fw)
        if spec is not None and spec.bootstrap_mode != "senser_ff01":
            raise RuntimeError(
                f"{spec.model_name} uses {spec.bootstrap_mode}; Senser tweak readout is blocked."
            )

        captured: dict[str, object] = {}

        def _on_senser(cam: Any) -> None:
            captured["tweaks"] = self.transport.query_tweaks(cam)

        self.transport.run_senser(_on_senser)
        return {
            "identity": identity,
            "tweaks": captured.get("tweaks", []),
        }

    def plan_install(
        self,
        selection: dict[str, Any],
        catalog: dict[str, object],
        camera: dict[str, object],
        mlv2_status: dict[str, object],
        *,
        known_tweaks: dict[str, bool] | None = None,
    ) -> dict[str, object]:
        """Compute an explicit, fail-closed diff and execution plan from user toggles."""
        runtime_sel: dict[str, bool] = {
            str(k): bool(v) for k, v in (selection.get("runtime_mods") or {}).items()
        }
        tweak_sel: dict[str, bool | None] = dict(selection.get("pmca_tweaks") or {})

        catalog_mods = {str(m["id"]): m for m in catalog.get("runtime_mods", [])}
        catalog_tweaks = {str(t["id"]): t for t in catalog.get("pmca_tweaks", [])}

        blocking_errors: list[str] = []
        warnings: list[str] = []
        confirmation_items: list[dict[str, str]] = []

        if not camera.get("connected"):
            blocking_errors.append("No Sony camera detected in USB Mass Storage mode.")
        elif camera.get("state") == "msc_blocked":
            blocking_errors.append(str(camera.get("detail") or "Target model blocked from Senser install."))
        elif camera.get("state") == "msc_unsupported":
            blocking_errors.append(
                f"{camera.get('model_name')} is not yet qualified for automated installation. "
                "Export a read-only Onboarding Bundle from Tools & Setup instead."
            )

        enabled_mods: list[dict[str, object]] = []
        exclusive_seen: dict[str, str] = {}
        for mod_id, is_on in runtime_sel.items():
            if not is_on:
                continue
            mod = catalog_mods.get(mod_id)
            if mod is None:
                blocking_errors.append(f"Unknown mod ID selected: {mod_id}")
                continue
            if not mod.get("available"):
                blocking_errors.append(str(mod.get("unavailable_reason") or f"{mod['title']} is unavailable"))
                continue
            group = mod.get("exclusive_group")
            if group:
                if group in exclusive_seen:
                    blocking_errors.append(
                        f"Mutually exclusive mods cannot both be ON: {exclusive_seen[str(group)]} and {mod['title']}"
                    )
                else:
                    exclusive_seen[str(group)] = str(mod["title"])
            enabled_mods.append(mod)
            if mod.get("warning"):
                warnings.append(f"{mod['title']}: {mod['warning']}")
                confirmation_items.append(
                    {"kind": "mod_warning", "title": str(mod["title"]), "message": str(mod["warning"])}
                )

        max_mods = int(catalog.get("max_active_runtime_mods", 12))
        if len(enabled_mods) > max_mods:
            blocking_errors.append(f"Too many runtime mods enabled ({len(enabled_mods)} > {max_mods}).")

        staged_by_name = {
            str(item["filename"]).lower(): item for item in camera.get("staged_mods", [])
        }
        managed_filenames = {str(m["filename"]).lower() for m in catalog_mods.values()} | {
            name.lower() for name in RETIRED_MANAGED_MOD_FILENAMES
        }

        mods_to_add: list[dict[str, object]] = []
        mods_to_update: list[dict[str, object]] = []
        mods_to_keep: list[dict[str, object]] = []
        for mod in enabled_mods:
            fname = str(mod["filename"])
            sha = (mod.get("smod") or {}).get("sha256")
            existing = staged_by_name.get(fname.lower())
            entry = {
                "id": mod["id"],
                "title": mod["title"],
                "filename": fname,
                "path": mod["path"],
                "sha256": sha,
            }
            if existing is None:
                mods_to_add.append(entry)
            elif existing.get("sha256") and existing.get("sha256") == sha:
                mods_to_keep.append(entry)
            else:
                mods_to_update.append(entry)

        enabled_lower = {str(m["filename"]).lower() for m in enabled_mods}
        mods_to_remove = [
            {"filename": item["filename"], "remote_path": item["remote_path"]}
            for fname_lower, item in staged_by_name.items()
            if fname_lower not in enabled_lower and fname_lower in managed_filenames
        ]

        tweak_changes: list[dict[str, object]] = []
        known_map = known_tweaks or {}
        for tweak_id, desired in tweak_sel.items():
            if desired is None or tweak_id not in catalog_tweaks:
                continue
            target_bool = bool(desired)
            if tweak_id in known_map and known_map[tweak_id] is target_bool:
                continue
            tweak_info = catalog_tweaks[tweak_id]
            tweak_changes.append(
                {
                    "id": tweak_id,
                    "title": tweak_info["title"],
                    "enabled": target_bool,
                    "previous": known_map.get(tweak_id),
                }
            )
            action_word = "ENABLE" if target_bool else "DISABLE"
            confirmation_items.append(
                {
                    "kind": "permanent_flash",
                    "title": f"PMCA Flash Tweak: {tweak_info['title']} -> {action_word}",
                    "message": "Writes directly to Sony backup flash via Senser backup properties.",
                }
            )

        if tweak_changes and camera.get("connected"):
            cam_bootstrap = str(camera.get("bootstrap_mode") or "senser_ff01")
            if cam_bootstrap not in ("senser_ff01", "senser"):
                blocking_errors.append(
                    f"PMCA Senser flash tweaks are blocked on {camera.get('model_name') or 'this camera'} "
                    f"(bootstrap_mode={cam_bootstrap!r}). Clear PMCA tweak changes to proceed."
                )

        wants_runtime_ops = bool(mods_to_add or mods_to_update or mods_to_remove or enabled_mods)
        hook_state = camera.get("mlv2_hook_state")
        is_sd_boot = camera.get("state") == "msc_sd_boot"
        is_jiritsu_ram = camera.get("state") == "msc_jiritsu_ram"
        needs_sd_boot_install = bool(is_sd_boot and wants_runtime_ops)
        needs_jiritsu_ram_install = bool(is_jiritsu_ram and wants_runtime_ops)
        needs_core_upgrade = bool(
            camera.get("needs_core_upgrade")
            and mlv2_status.get("available")
            and mlv2_status.get("tgt1_capable")
        )
        needs_runtime_sync = bool(
            (not is_sd_boot)
            and (not is_jiritsu_ram)
            and (
                mods_to_add
                or mods_to_update
                or mods_to_remove
                or needs_core_upgrade
                or (enabled_mods and hook_state != "v2")
            )
        )
        needs_debugger_bootstrap = bool(
            wants_runtime_ops
            and camera.get("connected")
            and not camera.get("debugger_active")
            and not is_sd_boot
            and not is_jiritsu_ram
        )

        if (
            camera.get("connected")
            and camera.get("state") not in ("msc_blocked", "msc_unsupported")
            and (wants_runtime_ops or needs_runtime_sync)
        ):
            cam_fw = str(camera.get("firmware_version") or "").strip()
            cam_spec = find_debugger_target_by_model(
                str(camera.get("model_name") or ""),
                cam_fw or None,
            )
            cat_target = str(catalog.get("target_id") or "ilce_6400")
            caution_md5 = camera.get("caution_md5")
            if (
                cam_spec is not None
                and cam_spec.target_id == "ilce_6100"
                and caution_md5
                and caution_md5 not in ("a19110bd3d3dc7c45b4437a0cbba4839", "a91f2f2871b5abf6d468cfa9661fc0f0")
            ):
                blocking_errors.append(
                    f"Connected ILCE-6100 /usr/lib/CautionConfig.so MD5 ({caution_md5}) does not match "
                    "qualified Ver.1.00 build (a19110bd...); refusing runtime mod deployment."
                )
            elif cam_spec is not None and cam_fw and cam_fw not in cam_spec.firmware_versions:
                blocking_errors.append(
                    f"Connected {cam_spec.model_name} firmware {cam_fw!r} is not in qualified "
                    f"firmware list {cam_spec.firmware_versions}; refusing runtime mod deployment."
                )
            elif cam_spec is not None and cam_spec.target_id != cat_target:
                if cam_spec.target_id in TARGET_MLV2_LAYOUTS:
                    blocking_errors.append(
                        f"Catalog target {cat_target!r} does not match connected camera {cam_spec.model_name} "
                        f"({cam_spec.target_id!r}). Switch target profile first."
                    )
                else:
                    blocking_errors.append(
                        f"Mod Loader v2 runtime mods are not qualified for {cam_spec.model_name} "
                        f"({cam_spec.target_id!r}); disable runtime mods to apply PMCA tweaks only."
                    )

        if needs_debugger_bootstrap:
            confirmation_items.append(
                {
                    "kind": "debugger_bootstrap",
                    "title": "One-Time Native USB Debugger Setup (/setting)",
                    "message": (
                        "Verifies usb_extcmd.ko & libusbcmd.so via Senser, writes debugger binaries to "
                        "/setting and /etc/ld.so.preload, then asks you to power-cycle the camera once."
                    ),
                }
            )

        # Every runtime mod switched OFF: the card package must go, or it keeps loading the old mods.
        sd_boot_remove_tar: str | None = None
        if is_sd_boot and runtime_sel and not any(runtime_sel.values()):
            cards = [d for d in sd_sync.list_sd_drives() if d.get("looks_like_sony_sd") and d.get("has_mlv2_tar")]
            if len(cards) == 1:
                sd_boot_remove_tar = str(Path(str(cards[0]["root"])) / "MLV2.TAR")
                confirmation_items.append(
                    {
                        "kind": "sd_boot_remove",
                        "title": f"Turn off SD-Boot mods (delete {sd_boot_remove_tar})",
                        "message": "Deletes MLV2.TAR from the SD card so no mods load after the next power-cycle.",
                    }
                )
            elif cards:
                blocking_errors.append("Several SD cards hold MLV2.TAR; leave only the camera's card connected.")

        sd_boot_drive_root: str | None = None
        if needs_sd_boot_install:
            if not mlv2_status.get("available"):
                blocking_errors.append(
                    str(
                        mlv2_status.get("error")
                        or "No verified Mod Loader v2 build (core.bin, mlv2.req, mlv2_guard_arm) available."
                    )
                )
            else:
                mlv2_target = str(mlv2_status.get("target_id") or "ilce_6400")
                cat_target = str(catalog.get("target_id") or "ilce_6400")
                if mlv2_target != cat_target:
                    blocking_errors.append(
                        f"Mod Loader v2 build target {mlv2_target!r} does not match catalog target {cat_target!r}."
                    )
                comp_dir = Path(str(mlv2_status["path"])) / "companion"
                if not ((comp_dir / "mlv2_sd_boot_hook.so").is_file() and (comp_dir / "mlv2_card_read.elf").is_file()):
                    blocking_errors.append(
                        f"SD-Boot companion binaries missing under {comp_dir}; rebuild Mod Loader v2."
                    )
            drives = sd_sync.list_sd_drives()
            sony_drives = [d for d in drives if d.get("looks_like_sony_sd")]
            chosen = sony_drives[0] if len(sony_drives) == 1 else None
            if chosen is None:
                blocking_errors.append(
                    "Exactly one Sony SD card drive is required (a card with DCIM, PRIVATE or AVF_INFO). "
                    "Connect the camera in Mass Storage mode and remove other camera cards."
                )
            else:
                sd_boot_drive_root = str(chosen["root"])
                confirmation_items.append(
                    {
                        "kind": "sd_boot_install",
                        "title": f"SD-Boot Setup ({sd_boot_drive_root}MLV2.TAR + /setting/mlv2_sd_boot*)",
                        "message": (
                            f"Writes MLV2.TAR to {sd_boot_drive_root} and installs mlv2_sd_boot_hook.so, "
                            "mlv2_card_read.elf, mlv2_sd_boot.sh, and /etc/ld.so.preload via Senser."
                        ),
                    }
                )

        jiritsu_libjit_path: Path | None = None
        if needs_jiritsu_ram_install:
            if not mlv2_status.get("available"):
                blocking_errors.append(
                    str(
                        mlv2_status.get("error")
                        or "No verified Mod Loader v2 build (core.bin, mlv2.req, mlv2_guard_arm) available."
                    )
                )
            else:
                mlv2_target = str(mlv2_status.get("target_id") or "ilce_6400")
                cat_target = str(catalog.get("target_id") or "ilce_6400")
                if mlv2_target != cat_target:
                    blocking_errors.append(
                        f"Mod Loader v2 build target {mlv2_target!r} does not match catalog target {cat_target!r}."
                    )
                jiritsu_libjit_path = _resolve_jiritsu_libjit(
                    self.root, Path(str(mlv2_status["path"])), cat_target
                )
                if jiritsu_libjit_path is None:
                    blocking_errors.append(
                        f"Jiritsu RAM launcher libJit.so not found for {cat_target!r}; "
                        f"build it under {Path(str(mlv2_status['path'])) / 'libJit.so'}."
                    )
                else:
                    confirmation_items.append(
                        {
                            "kind": "jiritsu_ram_install",
                            "title": f"RAM-Only Senser/Jiritsu Launch ({camera.get('model_name') or cat_target})",
                            "message": (
                                "Packages a slim MLV2.TAR with the selected mods and uploads into camera RAM "
                                "(/tmp_bt) over Senser/Jiritsu. Zero persistent flash writes; power-cycle clears it."
                            ),
                        }
                    )

        if needs_runtime_sync and not mlv2_status.get("available"):
            blocking_errors.append(
                str(
                    mlv2_status.get("error")
                    or "No verified Mod Loader v2 build (core.bin, mlv2.req, mlv2_guard_arm) available."
                )
            )
        elif needs_runtime_sync:
            mlv2_target = str(mlv2_status.get("target_id") or "ilce_6400")
            cat_target = str(catalog.get("target_id") or "ilce_6400")
            if mlv2_target != cat_target:
                blocking_errors.append(
                    f"Mod Loader v2 build target {mlv2_target!r} does not match catalog target {cat_target!r}."
                )

        has_changes = bool(
            tweak_changes
            or needs_debugger_bootstrap
            or needs_sd_boot_install
            or needs_jiritsu_ram_install
            or sd_boot_remove_tar
            or mods_to_add
            or mods_to_update
            or mods_to_remove
            or (enabled_mods and hook_state != "v2")
        )

        return {
            "has_changes": has_changes,
            "blocking_errors": blocking_errors,
            "warnings": warnings,
            "requires_confirmation": bool(confirmation_items),
            "confirmation_items": confirmation_items,
            "needs_debugger_bootstrap": needs_debugger_bootstrap,
            "needs_sd_boot_install": needs_sd_boot_install,
            "needs_jiritsu_ram_install": needs_jiritsu_ram_install,
            "jiritsu_libjit_path": str(jiritsu_libjit_path) if jiritsu_libjit_path is not None else None,
            "sd_boot_drive_root": sd_boot_drive_root,
            "sd_boot_remove_tar": sd_boot_remove_tar,
            "sd_boot_mods": [
                {
                    "id": mod["id"],
                    "title": mod["title"],
                    "filename": str(mod["filename"]),
                    "path": mod["path"],
                    "sha256": (mod.get("smod") or {}).get("sha256"),
                }
                for mod in enabled_mods
            ],
            "target_id": str(catalog.get("target_id") or "ilce_6400"),
            "needs_runtime_sync": needs_runtime_sync,
            "mods_to_add": mods_to_add,
            "mods_to_update": mods_to_update,
            "mods_to_keep": mods_to_keep,
            "mods_to_remove": mods_to_remove,
            "tweak_changes": tweak_changes,
            "camera_model": camera.get("model_name"),
            "camera_state": camera.get("state"),
            "camera_bootstrap_mode": camera.get("bootstrap_mode"),
        }

    def _wait_for_debugger_reconnect(
        self,
        *,
        step: str,
        prompt_message: str,
        emit: Callable[[str, str, str], None],
        wait_for_power_cycle_cb: Callable[[Callable[[], bool], threading.Event | None], bool] | None,
        cancel_event: threading.Event | None,
    ) -> None:
        emit(step, "waiting_power_cycle", prompt_message)
        probe_state: dict[str, object] = {"last_hint_ts": 0.0}

        def _probe_debugger() -> bool:
            try:
                with self.transport.debugger_session() as dbg:
                    # Probe OP_INFO instead of OP_PING because deployed usb-debugger-binaries-v1
                    # ships A6400_USB_DEBUG_V1 which does not implement OP_PING.
                    self._probe_debugger_info(dbg)
                return True
            except Exception as exc:
                now = time.monotonic()
                if now - float(probe_state["last_hint_ts"]) >= 12.0:
                    probe_state["last_hint_ts"] = now
                    err_text = str(exc)
                    if "Sense 0x5 0x20 0x0" in err_text or "InvalidCommandException" in type(exc).__name__:
                        emit(
                            step,
                            "waiting_power_cycle",
                            "Camera is in MSC mode, but debugger feature 0x23 is not registered yet. Enable Bluetooth (Airplane Mode OFF), unplug USB, power OFF for 3s, power ON, then replug.",
                        )
                return False

        if wait_for_power_cycle_cb is not None:
            reconnected = wait_for_power_cycle_cb(_probe_debugger, cancel_event)
        else:
            reconnected = self._default_wait_for_debugger(_probe_debugger, cancel_event)

        if not reconnected:
            raise RuntimeError("Cancelled or timed out waiting for camera power-cycle reconnect.")

    def _can_reach_debugger(self) -> bool:
        try:
            with self.transport.debugger_session() as dbg:
                self._probe_debugger_info(dbg)
            return True
        except Exception:
            return False

    def _bootstrap_debugger(
        self,
        *,
        emit: Callable[[str, str, str], None],
        wait_for_power_cycle_cb: Callable[[Callable[[], bool], threading.Event | None], bool] | None,
        cancel_event: threading.Event | None,
        ledger_group: str | None = None,
        identity: dict[str, str] | None = None,
        on_compatible_senser: Callable[[Any], None] | None = None,
    ) -> dict[str, object]:
        if identity is None:
            identity = self.transport.detect_msc_identity()
        model_name = identity.get("model_name") or ""
        fw = identity.get("firmware_version") or None
        spec = find_debugger_target_by_model(model_name, fw)
        if spec is not None and spec.bootstrap_mode != "senser_ff01":
            raise RuntimeError(f"{spec.model_name} does not use Senser FileControl.")

        payload_root = resolve_debugger_payload_root(root=self.root, data_dir=self.data_dir)
        outcome: dict[str, object] = {}

        def _on_senser(cam: Any) -> None:
            previous_preload, preload_existed = read_preload_safe(cam)
            actual_ko = cam.readFile("/usr/kmod/usb_extcmd.ko")
            actual_lib = cam.readFile("/usr/lib/libusbcmd.so")

            compat = None
            if spec is not None:
                _, ref_ko = load_reference_usb_extcmd(spec, self.root)
                compat = verify_camera_debugger_compatibility(spec, actual_ko, actual_lib, ref_ko)

            if spec is not None and compat is not None and compat["compatible"]:
                # Resolve payload directory dynamically because frozen builds read from _MEIPASS or data_dir.
                for rel in (spec.payload_daemon, spec.payload_launcher):
                    if not (payload_root / rel).is_file():
                        raise FileNotFoundError(
                            f"Debugger binary missing ({rel}). Run 'Prepare Tools' first."
                        )
                if on_compatible_senser is not None:
                    on_compatible_senser(cam)
                dest = self.data_dir / "bootstrap-manifests" / (
                    f"native-usb-debug-deploy-{spec.target_id}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
                )
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "ld.so.preload.before").write_bytes(previous_preload)
                (dest / "kmod__usb_extcmd.ko").write_bytes(actual_ko)
                (dest / "lib__libusbcmd.so").write_bytes(actual_lib)
                manifest = {
                    "target_id": spec.target_id,
                    "model_name": spec.model_name,
                    "qualification": spec.qualification,
                    "preload_existed_before": preload_existed,
                    "bootstrap_mode": "Senser",
                    "operating_transport": "native Sony USB external command",
                    "feature": 35,
                    "network_listeners": False,
                    "compatibility": compat,
                    "files": {},
                }
                old_root = None
                import tools.deploy_native_usb_debugger as dnu

                ledger = CameraLedger(self.data_dir, identity)
                ledger.ensure_snapshot(preload=previous_preload, preload_existed=preload_existed)
                with _DNU_ROOT_LOCK:
                    old_root = dnu.ROOT
                    dnu.ROOT = payload_root
                    try:
                        upload_and_verify_debugger(cam, spec, previous_preload, dest, manifest)
                    finally:
                        dnu.ROOT = old_root
                after_path = dest / "ld.so.preload.after"
                ledger.append(
                    KIND_DEBUGGER,
                    ledger_group or datetime.now().isoformat(timespec="seconds"),
                    {"preload_b64": b64(previous_preload), "preload_existed": preload_existed},
                    {"preload_b64": b64(after_path.read_bytes()) if after_path.is_file() else None},
                    remote_files=["/setting/a6400_usb_debugd.elf", "/setting/usb_debug_launcher.so"],
                    manifest_dir=str(dest),
                )
                outcome["branch"] = "supported"
                outcome["manifest_dir"] = str(dest)
                return

            bundle_path = build_onboarding_bundle(
                cam,
                identity,
                actual_ko,
                actual_lib,
                previous_preload,
                preload_existed,
                compat_result=compat,
                root=self.data_dir,
            )
            reason = (
                str(compat["reason"])
                if isinstance(compat, dict) and compat.get("reason")
                else "Camera model or firmware is not in the verified target registry."
            )
            outcome["branch"] = "onboarding"
            outcome["bundle_path"] = str(bundle_path)
            outcome["reason"] = reason
            outcome["compatibility"] = compat
            emit("bootstrap", "error", f"Compatibility check stopped: {reason}")

        emit("bootstrap", "running", "Inspecting camera ABI and usb_extcmd.ko via Senser...")
        self.transport.run_senser(_on_senser)

        if outcome.get("branch") == "onboarding":
            return outcome

        self._wait_for_debugger_reconnect(
            step="bootstrap",
            prompt_message=(
                "Debugger installed to /setting. Ensure Bluetooth is ON (Airplane Mode OFF), "
                "then power-cycle (OFF -> unplug USB -> wait 3s -> ON -> replug MSC)."
            ),
            emit=emit,
            wait_for_power_cycle_cb=wait_for_power_cycle_cb,
            cancel_event=cancel_event,
        )
        emit("bootstrap", "done", "Native USB debugger active after power-cycle.")
        return outcome

    def _default_wait_for_debugger(
        self,
        probe_fn: Callable[[], bool],
        cancel_event: threading.Event | None,
        timeout: float = 180.0,
    ) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return False
            if probe_fn():
                return True
            time.sleep(1.2)
        return False

    def _sync_mlv2_and_mods(
        self,
        plan: dict[str, object],
        mlv2_status: dict[str, object],
        emit: Callable[[str, str, str], None],
    ) -> dict[str, object]:
        build_dir = Path(str(mlv2_status["path"]))
        verified_mlv2 = validate_mlv2_build(build_dir)
        target_id = str(verified_mlv2.get("target_id") or "ilce_6400")
        hook_defs = TARGET_MLV2_LAYOUTS.get(target_id, TARGET_MLV2_LAYOUTS["ilce_6400"])["hooks"]
        core_bytes = (build_dir / "core.bin").read_bytes()
        req_bytes = (build_dir / "mlv2.req").read_bytes()
        guard_bytes = (build_dir / "mlv2_guard_arm").read_bytes()
        entries = verified_mlv2["entry_ints"]

        timings_ms: dict[str, float] = {}
        receipt: dict[str, object] = {
            "mlv2_build": str(build_dir),
            "target_id": target_id,
            "core_sha256": verified_mlv2["core_sha256"],
            "mods_pushed": [],
            "mods_unchanged": [],
            "mods_reloaded": [],
            "mods_removed": [],
            "guard_skipped": False,
            "core_skipped": False,
            "shim_verified": False,
            "timings_ms": timings_ms,
        }

        with self.transport.debugger_session() as dbg:
            receipt["uptime_before"] = self._exec(dbg, "cat /proc/uptime").strip()
            im_pid = self._find_im_pid(dbg)
            layout = self._read_im_layout(dbg, im_pid, target_id=target_id)
            if layout["view_bias"] is None or layout["testcmd_bias"] is None:
                raise RuntimeError(
                    f"Could not locate viewUnified2.so / libtestcmd.so in /proc/{im_pid}/maps; aborting safely."
                )
            view_bias = int(layout["view_bias"])
            testcmd_bias = int(layout["testcmd_bias"])
            receipt["im_pid"] = im_pid
            receipt["comm"] = "im.elf"
            receipt["view_base"] = hex(int(layout["view_base"]))
            receipt["testcmd_base"] = hex(int(layout["testcmd_base"]))
            receipt["view_bias"] = view_bias
            receipt["testcmd_bias"] = testcmd_bias

            receipt["hooks_before"] = self._read_hooks(dbg, im_pid, view_bias, target_id=target_id)
            writable_check = self._exec(
                dbg, "mkdir -p /tmp_bt/mlv2 /tmp_bt/mods 2>/dev/null && echo OK"
            )
            if "OK" not in writable_check:
                writable_check = self._exec(
                    dbg,
                    "mount -t tmpfs -o size=4096k tmpfs /tmp_bt 2>/dev/null && "
                    "mkdir -p /tmp_bt/mlv2 /tmp_bt/mods 2>/dev/null && echo OK",
                )
            if "OK" not in writable_check:
                raise RuntimeError(
                    "/tmp_bt is not writable on camera (enable Bluetooth / disable Airplane Mode and retry)."
                )

            expect_v2 = self._expected_v2_branches(entries, testcmd_bias)
            hooks_match_v2 = len(expect_v2) == len(hook_defs) and all(
                k in receipt["hooks_before"] and bytes.fromhex(str(receipt["hooks_before"][k]))[:8] == e
                for k, e in zip(hook_defs, expect_v2)
            )
            with timed_step(timings_ms, "preflight_v2_check"):
                shim_check = (
                    verify_live_v2_shim(
                        dbg, im_pid, req_bytes, testcmd_bias=testcmd_bias, view_bias=view_bias
                    )
                    if hooks_match_v2
                    else {"matched": False, "reason": "hooks_not_v2"}
                )
                core_sha = _sha256_bytes(core_bytes)
                remote_core_sha = remote_sha256(dbg, "/tmp_bt/mlv2/core.bin", size=len(core_bytes))
                core_matches = remote_core_sha == core_sha
            receipt["shim_verified"] = bool(shim_check.get("matched"))
            receipt["shim_check"] = shim_check

            if hooks_match_v2 and shim_check.get("matched") and core_matches:
                guard_op = "already"
                receipt["guard_skipped"] = True
                receipt["core_skipped"] = True
                receipt["guard_check_state"] = "STATE hooks=v2 shim=shim (verified_live)"
                receipt["guard_result"] = "already_v2"
                emit("mlv2_sync", "running", "Mod Loader v2 hooks, shim, and core.bin verified live; skipping guard push.")
            else:
                emit("mlv2_sync", "running", "Running mlv2_guard check against live firmware hooks...")
                with timed_step(timings_ms, "push_guard"):
                    push_atomic(dbg, GUARD_REMOTE, guard_bytes)
                    push_atomic(dbg, REQ_REMOTE, req_bytes)
                self._exec(dbg, f"chmod 700 {GUARD_REMOTE}", check=True)
                try:
                    with timed_step(timings_ms, "guard_check"):
                        check_out = self._exec(dbg, f"{GUARD_REMOTE} check {REQ_REMOTE}; echo GUARD_EXIT=$?")
                    state_line = next((ln for ln in check_out.splitlines() if ln.startswith("STATE ")), "")
                    receipt["guard_check_state"] = state_line

                    if "hooks=stock" in state_line:
                        guard_op = "install"
                    elif "hooks=v1" in state_line:
                        guard_op = "upgrade"
                    elif "hooks=v2" in state_line and "shim=shim" in state_line:
                        guard_op = "already"
                    else:
                        raise RuntimeError(
                            f"Refusing install: hook state is unrecognized ({state_line or check_out.strip()!r})."
                        )

                    receipt["core_upgraded"] = not core_matches
                    if core_matches:
                        receipt["core_skipped"] = True
                    else:
                        emit(
                            "mlv2_sync",
                            "running",
                            "Upgrading Mod Loader v2 core.bin atomically to TGT1-capable build...",
                        )
                        with timed_step(timings_ms, "push_core"):
                            push_atomic(dbg, "/tmp_bt/mlv2/core.bin", core_bytes)

                    if guard_op != "already":
                        emit("mlv2_sync", "running", f"Applying Mod Loader v2 hooks ({guard_op})...")
                        with timed_step(timings_ms, "guard_apply"):
                            op_out = self._exec(dbg, f"{GUARD_REMOTE} {guard_op} {REQ_REMOTE}; echo GUARD_EXIT=$?")
                        guard_res = next((ln for ln in op_out.splitlines() if ln.startswith("MLV2_RESULT")), "")
                        receipt["guard_result"] = guard_res
                        ok = "GUARD_EXIT=0" in op_out and ("INSTALLED" in op_out or "UPGRADED" in op_out)
                        if not ok:
                            raise RuntimeError(f"mlv2_guard {guard_op} failed: {op_out.strip()}")
                    else:
                        receipt["guard_result"] = "already_v2"
                finally:
                    # Delete ~678 KiB mlv2_guard + mlv2.req before staging .mod files into /tmp_bt.
                    self._exec(dbg, f"rm -f {GUARD_REMOTE} {REQ_REMOTE}")

            # Fail-closed compatibility gate: refuse to stage TGT1/EXC1 mods onto a core that lacks them.
            for item in [*plan["mods_to_add"], *plan["mods_to_update"]]:
                fname_gate = validate_mod_filename(str(item["filename"]))
                gate_info = parse_smod(Path(str(item["path"])).read_bytes(), filename=fname_gate)
                if gate_info.has_targets and not verified_mlv2.get("tgt1_capable"):
                    raise RuntimeError(
                        f"{fname_gate} requires a TGT1-capable Mod Loader v2 core (oril_id); "
                        "update Mod Loader v2 before installing this mod."
                    )
                if gate_info.has_excl and not verified_mlv2.get("excl_capable"):
                    raise RuntimeError(
                        f"{fname_gate} requires an EXC1-capable Mod Loader v2 core; "
                        "update Mod Loader v2 before installing this mod."
                    )
                if any(aux for _b8, _bc, aux in gate_info.target_orils) and not verified_mlv2.get("aux_capable"):
                    raise RuntimeError(
                        f"{fname_gate} requires a TGT1-aux-capable Mod Loader v2 core (tgt_aux_nomatch); "
                        "update Mod Loader v2 before installing this mod."
                    )

            # Push newly added mods (and updated mods when loader is not yet active or SMOD v1).
            to_push = list(plan["mods_to_add"])
            reload_queue: list[dict[str, object]] = []
            for item in plan["mods_to_update"]:
                fname_chk = validate_mod_filename(str(item["filename"]))
                chk_info = parse_smod(Path(str(item["path"])).read_bytes(), filename=fname_chk)
                if guard_op == "already" and verified_mlv2["reload_capable"] and chk_info.version == 2:
                    reload_queue.append(item)
                else:
                    to_push.append(item)

            for item in to_push:
                fname = validate_mod_filename(str(item["filename"]))
                mod_bytes = Path(str(item["path"])).read_bytes()
                mod_sha = _sha256_bytes(mod_bytes)
                dst = f"/tmp_bt/mods/{fname}"
                if remote_sha256(dbg, dst, size=len(mod_bytes)) == mod_sha:
                    receipt["mods_unchanged"].append(fname)
                    continue
                emit("mlv2_sync", "running", f"Pushing {fname} atomically with hash verification...")
                with timed_step(timings_ms, f"push_mod:{fname}"):
                    push_atomic(dbg, dst, mod_bytes)
                receipt["mods_pushed"].append({"filename": fname, "sha256": mod_sha})

            for item in plan["mods_to_remove"]:
                fname = validate_mod_filename(str(item["filename"]))
                dst = f"/tmp_bt/mods/{fname}"
                emit("mlv2_sync", "running", f"Removing toggled-OFF mod {fname} from /tmp_bt/mods/...")
                self._exec(dbg, f"rm -f {shlex.quote(dst)}", check=True)
                receipt["mods_removed"].append(fname)

            for item in reload_queue:
                fname = validate_mod_filename(str(item["filename"]))
                mod_bytes = Path(str(item["path"])).read_bytes()
                smod_info = parse_smod(mod_bytes, filename=fname)
                dst = f"/tmp_bt/mods/{fname}"
                emit("mlv2_sync", "running", f"Hot-reloading {fname} (open camera MENU now so Mod Loader v2 processes reload)...")
                with timed_step(timings_ms, f"reload_push:{fname}"):
                    push_atomic(dbg, dst, mod_bytes)
                    self._exec(dbg, f"rm -f {RELOAD_RESULT}", check=True)
                    push_atomic(dbg, RELOAD_REQ, fname.encode("ascii") + b"\n")

                deadline = time.monotonic() + 30.0
                result = None
                while time.monotonic() < deadline:
                    out = self._exec(dbg, f"cat {RELOAD_RESULT} 2>/dev/null; test -f {RELOAD_REQ} && echo PENDING")
                    result = parse_result(out.splitlines()[0]) if out.strip() else None
                    if result:
                        break
                    time.sleep(0.5)
                if result is None or result[0] not in ("reload_ok", "reload_scan"):
                    raise RuntimeError(f"Hot-reload failed or timed out for {fname}: {result}")
                if result[0] == "reload_scan":
                    # Mod is currently OFF in MENU -> Mods; updated binary is staged on disk for next scan.
                    receipt["mods_reloaded"].append({"filename": fname, "base": "staged_off"})
                    continue
                base = result[1]
                if base == 0:
                    raise RuntimeError(f"Hot-reload returned invalid base 0x0 for {fname}")
                if smod_info.has_reloc:
                    if len(dbg.memory(im_pid, base, 4)) != 4:
                        raise RuntimeError(f"Hot-reload could not read relocated code at {hex(base)} for {fname}")
                else:
                    smod_meta = parse_smod_v2(mod_bytes)
                    hooks_ok = all(
                        dbg.memory(im_pid, h["target"], h["size"]) == hook_bytes(h, base)
                        for h in smod_meta["hooks"]
                    )
                    if not hooks_ok:
                        raise RuntimeError(f"Hot-reload hook verification mismatch for {fname}")
                receipt["mods_reloaded"].append({"filename": fname, "base": hex(base)})

            receipt["hooks_after"] = self._read_hooks(dbg, im_pid, view_bias, target_id=target_id)
            expect = self._expected_v2_branches(entries, testcmd_bias)
            receipt["hooks_point_to_v2"] = all(
                bytes.fromhex(receipt["hooks_after"][k])[:8] == e
                for k, e in zip(hook_defs, expect)
            )
            if not receipt["hooks_point_to_v2"]:
                raise RuntimeError("Post-install hook verification failed: branches do not point to MLv2 shim.")
            receipt["uptime_after"] = self._exec(dbg, "cat /proc/uptime").strip()
            try:
                receipt["ping"] = dbg.ping()
            except cd.DebuggerError:
                # A6400_USB_DEBUG_V1 returns ENOSYS on OP_PING; verify transport via OP_INFO.
                receipt["ping"] = self._probe_debugger_info(dbg)
        return receipt

    def _execute_sd_boot_install(
        self,
        plan: dict[str, object],
        mlv2_status: dict[str, object],
        emit: Callable[[str, str, str], None],
        identity: dict[str, str],
    ) -> dict[str, object]:
        drive_root = Path(str(plan["sd_boot_drive_root"]))
        target_id = str(plan.get("target_id") or "ilce_6100")
        build_dir = Path(str(mlv2_status["path"]))
        desired_mods = list(plan.get("sd_boot_mods") or [])

        emit("sd_boot_tar", "running", f"Writing MLV2.TAR to {drive_root}...")
        pkg_receipt = sd_sync.export_sd_boot_package(
            drive_root,
            build_dir,
            desired_mods,
            target_id=target_id,
            data_dir=self.data_dir,
        )
        emit(
            "sd_boot_tar",
            "done",
            f"Wrote {pkg_receipt['tar_path']} ({pkg_receipt['tar_bytes']} B, SHA-256 {str(pkg_receipt['tar_sha256'])[:12]}...).",
        )

        comp_dir = build_dir / "companion"
        uploads = [
            ("/setting/mlv2_sd_boot_hook.so", (comp_dir / "mlv2_sd_boot_hook.so").read_bytes()),
            ("/setting/mlv2_card_read.elf", (comp_dir / "mlv2_card_read.elf").read_bytes()),
            ("/setting/mlv2_sd_boot.sh", Path(str(pkg_receipt["script_path"])).read_bytes()),
        ]
        for remote, blob in uploads:
            if len(blob) >= 32768:
                raise RuntimeError(f"SD-Boot payload {remote} exceeds 32 KiB Senser transfer bound ({len(blob)} B)")

        senser_files: dict[str, dict[str, object]] = {}
        group = str(plan.get("ledger_group") or datetime.now().isoformat(timespec="seconds"))

        def _on_senser(cam: Any) -> None:
            emit("sd_boot_senser", "running", "Installing SD-Boot hook & script into /setting via Senser...")
            previous_preload, preload_existed = read_preload_safe(cam)
            ledger = CameraLedger(self.data_dir, identity)
            ledger.ensure_snapshot(preload=previous_preload, preload_existed=preload_existed)
            # Recorded before the first write so that a partial install can be restored too.
            ledger.append(
                KIND_SD_BOOT,
                group,
                {"preload_b64": b64(previous_preload), "preload_existed": preload_existed},
                None,
                remote_files=[remote for remote, _ in uploads],
            )
            for remote, blob in uploads:
                cam.writeFile(remote, blob)
                if cam.readFile(remote) != blob:
                    raise RuntimeError(f"SD-Boot readback verification failed for {remote}")
                senser_files[remote] = {
                    "bytes": len(blob),
                    "sha256": _sha256_bytes(blob),
                    "readback_verified": True,
                }
            desired = previous_preload
            hook_line = SD_BOOT_HOOK.encode()
            if hook_line not in previous_preload.split():
                prefix = previous_preload.rstrip()
                desired = (prefix + b"\n" + hook_line + b"\n") if prefix else (hook_line + b"\n")
                cam.writeFile("/etc/ld.so.preload", desired)
                if cam.readFile("/etc/ld.so.preload") != desired:
                    raise RuntimeError("Preload read-back mismatch for SD-Boot hook")
            emit("sd_boot_senser", "done", "SD-Boot installed in /setting. Power-cycle the camera to load mods.")

        self.transport.run_senser(_on_senser)
        return {"sd_boot_tar": pkg_receipt, "senser_files": senser_files}

    def _execute_jiritsu_ram_install(
        self,
        plan: dict[str, object],
        mlv2_status: dict[str, object],
        emit: Callable[[str, str, str], None],
    ) -> dict[str, object]:
        target_id = str(plan.get("target_id") or mlv2_status.get("target_id") or "ilce_7m3")
        build_dir = Path(str(mlv2_status["path"]))
        libjit_path = Path(str(plan["jiritsu_libjit_path"]))
        mod_paths = [Path(str(m["path"])) for m in (plan.get("sd_boot_mods") or [])]

        stage_dir = self.data_dir / "staging" / f"jiritsu-{target_id}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        emit("jiritsu_package", "running", f"Packaging slim MLV2.TAR for {target_id} ({len(mod_paths)} mod(s))...")
        pkg = build_mlv2_sd_package(
            build_dir,
            target=target_id,
            card_out=stage_dir / "card",
            script_out=stage_dir / "companion",
            mods=mod_paths,
            slim=True,
        )
        tar_path = Path(str(pkg["tar_path"]))
        emit("jiritsu_package", "done", f"Packaged slim MLV2.TAR ({pkg['tar_bytes']} B).")

        out_receipt = _unique_receipt_path(self.data_dir / "receipts", f"jiritsu-ram-{target_id}")
        emit("jiritsu_ram", "running", f"Uploading slim MLV2.TAR over Senser/Jiritsu to {target_id} RAM...")
        exec_receipt = self.transport.run_jiritsu_ram_install(
            target_id=target_id,
            archive_path=tar_path,
            libjit_path=libjit_path,
            output_path=out_receipt,
            poll_receipt=True,
        )
        emit("jiritsu_ram", "done", "Mod Loader v2 RAM launch completed over Senser/Jiritsu.")
        return {
            "target_id": target_id,
            "package": pkg,
            "jiritsu_receipt_path": str(out_receipt),
            "jiritsu_receipt": exec_receipt,
        }

    def execute_install(
        self,
        plan: dict[str, object],
        catalog: dict[str, object],
        mlv2_status: dict[str, object],
        *,
        confirmed_permanent: bool = False,
        progress_cb: Callable[[dict[str, object]], None] | None = None,
        wait_for_power_cycle_cb: Callable[[Callable[[], bool], threading.Event | None], bool] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, object]:
        """Execute a validated install plan step-by-step and save a JSON receipt."""
        del catalog  # plan already references verified catalog paths & hashes
        if plan.get("blocking_errors"):
            raise RuntimeError("; ".join(str(e) for e in plan["blocking_errors"]))
        if plan.get("requires_confirmation") and not confirmed_permanent:
            raise RuntimeError("Explicit user confirmation is required before permanent writes or risky mods.")

        logs: list[str] = []

        def emit(step: str, status: str, message: str) -> None:
            logs.append(f"[{step}] {message}")
            if progress_cb:
                progress_cb({"step": step, "status": status, "message": message})

        receipt: dict[str, object] = {
            "operation": "one_click_install",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "camera_model": plan.get("camera_model"),
            "status": "started",
            "tweaks": None,
            "bootstrap": None,
            "mlv2_sync": None,
            "logs": logs,
        }

        emit("verify", "running", "Verifying local mod binaries and checksums...")
        for item in [*plan["mods_to_add"], *plan["mods_to_update"]]:
            mod_path = Path(str(item["path"]))
            data = mod_path.read_bytes()
            if _sha256_bytes(data) != item.get("sha256"):
                raise RuntimeError(f"SHA-256 mismatch on {item['filename']} before upload.")
        emit("verify", "done", "All selected mod binaries passed integrity checks.")

        tweak_changes = list(plan.get("tweak_changes") or [])
        needs_bootstrap = bool(plan.get("needs_debugger_bootstrap"))
        needs_sd_boot = bool(plan.get("needs_sd_boot_install"))
        if tweak_changes:
            cam_bootstrap = str(plan.get("camera_bootstrap_mode") or "senser_ff01")
            if cam_bootstrap not in ("senser_ff01", "senser"):
                raise RuntimeError(
                    f"Refusing Senser PMCA tweaks on camera with bootstrap_mode={cam_bootstrap!r}."
                )
        desired_map = {str(t["id"]): bool(t["enabled"]) for t in tweak_changes}
        tweak_result: dict[str, object] = {}
        msc_identity: dict[str, str] | None = None
        if tweak_changes or needs_bootstrap or needs_sd_boot:
            msc_identity = self.transport.detect_msc_identity()

        def _record_tweak_ledger() -> None:
            assert msc_identity is not None
            ledger = CameraLedger(self.data_dir, msc_identity)
            ledger.ensure_snapshot(tweaks=tweak_result.get("before"))
            receipt["tweaks"] = tweak_result["readback"]
            before_map = tweak_result.get("before") or {}
            for row in tweak_result["readback"]:
                tid = str(row["id"])
                if tid in before_map and before_map[tid] != bool(row["enabled"]):
                    ledger.append(
                        KIND_TWEAK,
                        str(receipt["timestamp"]),
                        before_map[tid],
                        bool(row["enabled"]),
                        tweak_id=tid,
                    )
            emit("tweaks", "done", "PMCA firmware tweaks applied and verified by read-back.")

        def _apply_senser(cam: Any) -> None:
            emit("tweaks", "running", f"Applying {len(desired_map)} PMCA tweak(s) via Senser...")
            before = {str(t["id"]): bool(t["enabled"]) for t in self.transport.query_tweaks(cam)}
            tweak_result["before"] = before
            tweak_result["readback"] = self.transport.apply_tweaks(cam, desired_map)
            _record_tweak_ledger()

        if tweak_changes and not needs_bootstrap:
            self.transport.run_senser(_apply_senser)

        if needs_bootstrap:
            # Share one Senser session when both tweaks and debugger bootstrap are planned:
            # exiting Senser suspends the camera's USB gadget until power-cycle/replug (E0084).
            boot_outcome = self._bootstrap_debugger(
                emit=emit,
                wait_for_power_cycle_cb=wait_for_power_cycle_cb,
                cancel_event=cancel_event,
                ledger_group=str(receipt["timestamp"]),
                identity=msc_identity,
                on_compatible_senser=_apply_senser if tweak_changes else None,
            )
            receipt["bootstrap"] = boot_outcome
            if boot_outcome.get("branch") == "onboarding":
                receipt["status"] = "onboarding_collected"
                out_path = _unique_receipt_path(self.data_dir / "receipts", "install-receipt")
                out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
                receipt["receipt_path"] = str(out_path)
                return receipt

        if plan.get("sd_boot_remove_tar"):
            tar = Path(str(plan["sd_boot_remove_tar"]))
            tar.unlink(missing_ok=True)
            emit("sd_boot_tar", "done", f"Deleted {tar}. Power-cycle the camera to run without mods.")

        if needs_sd_boot:
            assert msc_identity is not None
            receipt["sd_boot"] = self._execute_sd_boot_install(
                {**plan, "ledger_group": receipt["timestamp"]}, mlv2_status, emit, msc_identity
            )

        if plan.get("needs_jiritsu_ram_install"):
            receipt["jiritsu_ram"] = self._execute_jiritsu_ram_install(plan, mlv2_status, emit)

        if plan.get("needs_runtime_sync"):
            if tweak_changes and not needs_bootstrap and not self._can_reach_debugger():
                self._wait_for_debugger_reconnect(
                    step="mlv2_sync",
                    prompt_message=(
                        "PMCA tweaks saved. Power-cycle the camera (OFF -> unplug USB -> wait 3s -> "
                        "ON -> replug in Mass Storage mode) so runtime mods can sync."
                    ),
                    emit=emit,
                    wait_for_power_cycle_cb=wait_for_power_cycle_cb,
                    cancel_event=cancel_event,
                )
            emit("mlv2_sync", "running", "Syncing Mod Loader v2 and toggled runtime mods (RAM-only)...")
            receipt["mlv2_sync"] = self._sync_mlv2_and_mods(plan, mlv2_status, emit)
            emit("mlv2_sync", "done", "Mod Loader v2 and runtime mods synced and verified.")

        receipt["status"] = "success"
        out_path = _unique_receipt_path(self.data_dir / "receipts", "install-receipt")
        out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        receipt["receipt_path"] = str(out_path)
        emit("receipt", "done", f"Receipt saved to {out_path}")
        return receipt

    # ------------------------------------------------------------------
    # Reversal: ledger-driven "Restore to stock" / "Undo last install"
    # ------------------------------------------------------------------
    def get_ledger(self) -> dict[str, object]:
        identity = self.transport.detect_msc_identity()
        return CameraLedger(self.data_dir, identity).summary()

    def _write_restore_receipt(self, receipt: dict[str, object]) -> str:
        out_path = _unique_receipt_path(self.data_dir / "receipts", "restore-receipt")
        out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        receipt["receipt_path"] = str(out_path)
        return str(out_path)

    def restore_stock(
        self,
        *,
        last_group_only: bool = False,
        progress_cb: Callable[[dict[str, object]], None] | None = None,
    ) -> dict[str, object]:
        """Revert persistent camera changes recorded in the ledger, verified by read-back.

        Tweaks go back to the value they had before the app first changed them. The debugger is
        removed by restoring ``/etc/ld.so.preload`` (its exact pre-install bytes, or absent) before
        deleting its ``/setting`` payloads, so the launcher is never preloaded without its files.
        RAM-only runtime mods need no reversal: a power-cycle clears them.
        """

        def emit(step: str, status: str, message: str) -> None:
            if progress_cb:
                progress_cb({"step": step, "status": status, "message": message})

        identity = self.transport.detect_msc_identity()
        ledger = CameraLedger(self.data_dir, identity)
        group = ledger.last_group() if last_group_only else None
        entries = ledger.active(group=group)
        receipt: dict[str, object] = {
            "operation": "undo_last_install" if last_group_only else "restore_stock",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "camera": ledger.identity,
            "group": group,
            "status": "nothing_to_restore",
            "tweaks": None,
            "debugger": None,
        }
        if not entries:
            self._write_restore_receipt(receipt)
            return receipt

        # Earliest "before" per tweak wins: that is the state prior to any change by this app.
        tweak_target: dict[str, bool] = {}
        for e in entries:
            if e["kind"] == KIND_TWEAK and str(e["tweak_id"]) not in tweak_target:
                tweak_target[str(e["tweak_id"])] = bool(e["before"])
        debugger_entries = [e for e in entries if e["kind"] == KIND_DEBUGGER]
        sd_boot_entries = [e for e in entries if e["kind"] == KIND_SD_BOOT]
        result: dict[str, object] = {}

        def _on_senser(cam: Any) -> None:
            if tweak_target:
                emit("restore", "running", f"Restoring {len(tweak_target)} firmware tweak(s)...")
                result["tweaks"] = self.transport.apply_tweaks(cam, tweak_target)
            if debugger_entries:
                first = debugger_entries[0]
                before_bytes = unb64(first["before"]["preload_b64"])
                existed = bool(first["before"]["preload_existed"])
                emit("restore", "running", "Removing the USB debugger (restoring /etc/ld.so.preload first)...")
                if existed:
                    cam.writeFile(PRELOAD_REMOTE, before_bytes)
                    if cam.readFile(PRELOAD_REMOTE) != before_bytes:
                        raise RuntimeError("/etc/ld.so.preload read-back does not match the pre-install bytes")
                else:
                    cam.deleteFile(PRELOAD_REMOTE)
                    if not _senser_file_absent(cam, PRELOAD_REMOTE):
                        raise RuntimeError("/etc/ld.so.preload still exists after delete")
                removed = []
                for path in first.get("remote_files") or []:
                    if not _senser_file_absent(cam, path):
                        cam.deleteFile(path)
                    if not _senser_file_absent(cam, path):
                        raise RuntimeError(f"{path} still exists after delete")
                    removed.append(path)
                result["debugger"] = {"preload_restored": existed, "preload_deleted": not existed, "removed": removed}
            # After the debugger: its recorded preload may still name the SD-Boot hook.
            if sd_boot_entries:
                emit("restore", "running", "Removing SD-Boot (unhooking /etc/ld.so.preload first)...")
                result["sd_boot"] = _remove_sd_boot(cam, sd_boot_entries)

        emit("restore", "running", "Entering service mode to restore stock state...")
        self.transport.run_senser(_on_senser)
        receipt["tweaks"] = result.get("tweaks")
        receipt["debugger"] = result.get("debugger")
        receipt["sd_boot"] = result.get("sd_boot")
        receipt["status"] = "restored"
        out_path = self._write_restore_receipt(receipt)
        ledger.mark_reverted([int(e["id"]) for e in entries], out_path)
        emit("restore", "done", "Camera restored to its recorded stock state. Power-cycle it to finish.")
        return receipt

    def check_debugger_compatibility(
        self,
        progress_cb: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        """Run a strictly read-only Senser compatibility check (writes nothing to camera)."""
        if progress_cb:
            progress_cb("Reading camera identity in Mass Storage mode...")
        identity = self.transport.detect_msc_identity()
        model_name = identity.get("model_name") or ""
        fw = identity.get("firmware_version") or None
        spec = find_debugger_target_by_model(model_name, fw)
        if spec is None:
            return {
                "compatible": False,
                "identity": identity,
                "reason": f"{model_name or 'Unknown model'} is not registered in USB_DEBUGGER_TARGETS.",
            }
        if spec.bootstrap_mode != "senser_ff01":
            return {
                "compatible": False,
                "identity": identity,
                "reason": f"{spec.model_name} uses {spec.bootstrap_mode}; Senser FileControl does not apply.",
            }

        compat_out: dict[str, object] = {}

        def _on_senser(cam: Any) -> None:
            if progress_cb:
                progress_cb("Reading usb_extcmd.ko and libusbcmd.so (read-only)...")
            actual_ko = cam.readFile("/usr/kmod/usb_extcmd.ko")
            actual_lib = cam.readFile("/usr/lib/libusbcmd.so")
            _, ref_ko = load_reference_usb_extcmd(spec, self.root)
            compat_out.update(verify_camera_debugger_compatibility(spec, actual_ko, actual_lib, ref_ko))

        self.transport.run_senser(_on_senser)
        compat_out["identity"] = identity
        return compat_out

    def collect_onboarding_bundle(
        self,
        progress_cb: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        """Collect a read-only onboarding diagnostic zip for an unsupported camera body."""
        if progress_cb:
            progress_cb("Reading MSC camera identity...")
        identity = self.transport.detect_msc_identity()
        model_name = identity.get("model_name") or ""
        fw = identity.get("firmware_version") or None
        spec = find_debugger_target_by_model(model_name, fw)
        if spec is not None and spec.bootstrap_mode != "senser_ff01":
            raise RuntimeError(f"{spec.model_name} uses {spec.bootstrap_mode}; Senser probe skipped.")

        result: dict[str, object] = {}

        def _on_senser(cam: Any) -> None:
            if progress_cb:
                progress_cb("Reading kernel/libc metadata (read-only)...")
            previous_preload, preload_existed = read_preload_safe(cam)
            actual_ko = cam.readFile("/usr/kmod/usb_extcmd.ko")
            actual_lib = cam.readFile("/usr/lib/libusbcmd.so")
            compat = None
            if spec is not None:
                _, ref_ko = load_reference_usb_extcmd(spec, self.root)
                compat = verify_camera_debugger_compatibility(spec, actual_ko, actual_lib, ref_ko)
            bundle = build_onboarding_bundle(
                cam,
                identity,
                actual_ko,
                actual_lib,
                previous_preload,
                preload_existed,
                compat_result=compat,
                root=self.data_dir,
            )
            result["bundle_path"] = str(bundle)
            result["identity"] = identity

        self.transport.run_senser(_on_senser)
        return result

    def export_support_bundle(
        self,
        *,
        mlv2_status: dict[str, object] | None = None,
        output_dir: Path | None = None,
    ) -> dict[str, object]:
        """Collect a read-only diagnostic zip bundle (logs, /version.txt, core & mod hashes)."""
        bundle_root_dir = Path(output_dir) if output_dir is not None else (self.data_dir / "support-bundles")
        bundle_root_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        zip_path = bundle_root_dir / f"support-bundle-{stamp}.zip"

        log_paths = (
            "/tmp_bt/mods/mod_loader.log",
            "/tmp_bt/mods/film_sim_live.log",
            "/tmp_bt/mods/film_post.log",
            "/tmp_bt/mods/rear_lcd_60fps.log",
            "/tmp_bt/mods/dcv_soft.log",
        )
        manifest: dict[str, object] = {
            "schema": "bionzx-support-bundle/v1",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "logs": {},
            "staged_mods": [],
        }
        collected_files: dict[str, bytes] = {}

        with self.transport.debugger_session() as dbg:
            try:
                ver_blob, _ = dbg.read_all("/version.txt", limit=4096)
                version_txt = ver_blob.decode("utf-8", errors="replace").strip()
            except Exception:
                version_txt = self._exec(dbg, "cat /version.txt 2>/dev/null").strip()
            uptime_txt = self._exec(dbg, "cat /proc/uptime").strip()
            collected_files["version.txt"] = (version_txt + "\n").encode("utf-8") if version_txt else b""
            collected_files["uptime.txt"] = (uptime_txt + "\n").encode("utf-8") if uptime_txt else b""

            for rpath in log_paths:
                try:
                    data, truncated = dbg.read_all(rpath, limit=256 * 1024)
                except Exception:
                    data, truncated = b"", False
                name = Path(rpath).name
                if data:
                    collected_files[f"logs/{name}"] = data
                    manifest["logs"][name] = {"bytes": len(data), "truncated": truncated}

            core_bytes: bytes | None = None
            try:
                if self._exec(dbg, "test -f /tmp_bt/mlv2/core.bin && echo YES").strip() == "YES":
                    blob, truncated = dbg.read_all("/tmp_bt/mlv2/core.bin", limit=256 * 1024)
                    if not truncated and blob:
                        core_bytes = blob
            except Exception:
                core_bytes = None

            mod_loader_text = collected_files.get("logs/mod_loader.log", b"").decode("utf-8", errors="replace")
            log_meta = parse_mod_loader_log_meta(mod_loader_text)
            core_info = inspect_remote_core(core_bytes, mlv2_status, log_meta)
            subbuild = classify_camera_subbuild(version_txt, log_meta.get("oril_b8"))

            raw_mods = self._exec(dbg, 'for f in /tmp_bt/mods/*.mod; do [ -f "$f" ] && echo "$f"; done')
            staged_entries: list[dict[str, object]] = []
            for ln in raw_mods.splitlines():
                remote_path = ln.strip()
                if not remote_path.endswith(".mod"):
                    continue
                fname = Path(remote_path).name
                entry: dict[str, object] = {"filename": fname, "remote_path": remote_path}
                try:
                    mbytes, truncated = dbg.read_all(remote_path, limit=1024 * 1024)
                    entry["bytes"] = len(mbytes)
                    entry["truncated"] = truncated
                    if not truncated:
                        entry["sha256"] = _sha256_bytes(mbytes)
                        info = parse_smod(mbytes, filename=fname)
                        entry["smod"] = {
                            "version": info.version,
                            "flags": info.flags,
                            "hook_count": info.hook_count,
                            "has_targets": info.has_targets,
                            "has_reloc": info.has_reloc,
                            "has_submenu": info.has_submenu,
                            "has_excl": info.has_excl,
                            "targets_count": info.targets_count,
                        }
                except Exception as exc:
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                staged_entries.append(entry)

            manifest["staged_mods"] = staged_entries
            manifest["subbuild"] = subbuild
            manifest["core"] = core_info
            manifest["log_meta"] = log_meta
            manifest["summary"] = {
                "subbuild_id": subbuild.get("subbuild_id"),
                "subbuild_label": subbuild.get("subbuild_label"),
                "oril_id_hex": subbuild.get("oril_id_hex"),
                "loader_label": core_info.get("loader_label"),
                "needs_core_upgrade": core_info.get("needs_core_upgrade"),
                "staged_mod_count": len(staged_entries),
            }

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
            for arcname, payload in collected_files.items():
                if payload:
                    zf.writestr(arcname, payload)

        return {
            "status": "support_bundle_exported",
            "bundle_path": str(zip_path),
            "filename": zip_path.name,
            "summary": manifest["summary"],
        }

    def list_receipts(self, limit: int = 15) -> list[dict[str, object]]:
        """List recent install and SD sync receipts newest-first."""
        receipts_dir = self.data_dir / "receipts"
        if not receipts_dir.is_dir():
            return []
        files = sorted(receipts_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        items: list[dict[str, object]] = []
        for path in files[:limit]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                items.append(
                    {
                        "filename": path.name,
                        "path": str(path),
                        "operation": data.get("operation", "unknown"),
                        "timestamp": data.get("timestamp", ""),
                        "status": data.get("status", "ok"),
                        "camera_model": data.get("camera_model"),
                    }
                )
            except Exception:
                continue
        return items
