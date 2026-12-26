"""Cross-platform host USB hygiene, PID resolution, and Senser /tmp_bt cleanup helpers."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SONY_VID = 0x054C
SENSER_PID = 0x0336
SENSER_ENOSPC_STATUS = 0x10000009

# Fallback PID tuples merged with src/a6400/targets profiles so detection works even
# for bodies whose profiles do not yet record every USB mode PID.
FALLBACK_MSC_PIDS: tuple[int, ...] = (0x0D29, 0x0CA8, 0x0C02, 0x0F0F, 0x0D9D, 0x0C91, 0x0D98)
FALLBACK_PC_REMOTE_PIDS: tuple[int, ...] = (0x0D2B, 0x0CAA, 0x0D9F, 0x0C34, 0x0C93, 0x0D9A)

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _profile_pids_by_key(keys: tuple[str, ...]) -> list[int]:
    found: list[int] = []
    try:
        from src.a6400.targets import DEFAULT_REGISTRY

        for prof in DEFAULT_REGISTRY.list():
            if prof.usb is None:
                continue
            for k in keys:
                entry = prof.usb.pids.get(k)
                if entry is not None and entry.value not in found:
                    found.append(entry.value)
    except Exception:
        pass
    return found


def known_msc_pids() -> tuple[int, ...]:
    """Return deduplicated MSC USB PIDs from target profiles plus verified fallbacks."""
    out = list(FALLBACK_MSC_PIDS)
    for pid in _profile_pids_by_key(("mass_storage",)):
        if pid not in out:
            out.append(pid)
    return tuple(out)


def known_pc_remote_pids() -> tuple[int, ...]:
    """Return deduplicated PC Remote USB PIDs from target profiles plus verified fallbacks."""
    out = list(FALLBACK_PC_REMOTE_PIDS)
    for pid in _profile_pids_by_key(("pc_remote",)):
        if pid not in out:
            out.append(pid)
    return tuple(out)


def normalize_target_id(target_id: str) -> str:
    """Normalize common camera body aliases to canonical ``src.a6400.targets`` keys."""
    return {
        "a6400": "ilce_6400",
        "a6400_200": "ilce_6400",
        "a6400_8257": "ilce_6400",
        "ilce_6400_8257": "ilce_6400",
        "a6400a": "ilce_6400a",
        "a6100": "ilce_6100",
        "a7c": "ilce_7c",
        "a7c_203": "ilce_7c",
        "ilce_7c_203": "ilce_7c",
        "a7m3": "ilce_7m3",
        "a7m3_404": "ilce_7m3",
        "ilce_7m3_404": "ilce_7m3",
        "a7iii": "ilce_7m3",
        "a7rm4a": "ilce_7rm4a",
        "a7rm3a": "ilce_7rm3a",
        "zve10": "zv_e10",
        "zv-e10": "zv_e10",
    }.get(target_id.strip().lower().replace("-", "_"), target_id.strip().lower().replace("-", "_"))


_FALLBACK_PID_TO_TARGET: dict[int, str] = {
    0x0D29: "ilce_7c",
    0x0D2B: "ilce_7c",
    0x0CA8: "ilce_6400",
    0x0CAA: "ilce_6400",
    0x0C02: "ilce_7m3",
    0x0C34: "ilce_7m3",
    0x0D9D: "ilce_7rm4a",
    0x0D9F: "ilce_7rm4a",
    0x0C91: "ilce_6400a",
    0x0C93: "ilce_6400a",
    0x0D98: "ilce_7rm4a",
    0x0D9A: "ilce_7rm4a",
    0x0F0F: "ilce_6400a",
}


def infer_target_for_usb_pid(pid: int | None) -> str | None:
    """Infer canonical ``src.a6400.targets`` body id from a Sony MSC or PC Remote USB PID."""
    if pid is None:
        return None
    try:
        from src.a6400.targets import DEFAULT_REGISTRY

        for prof in DEFAULT_REGISTRY.list():
            if prof.usb is None:
                continue
            for key in ("mass_storage", "pc_remote"):
                entry = prof.usb.pids.get(key)
                if entry is not None and entry.value == pid:
                    return prof.target_id
    except Exception:
        pass
    return _FALLBACK_PID_TO_TARGET.get(pid)


def resolve_body_usb_pids(target_id: str | None = None) -> dict[str, int | None]:
    """Resolve ``msc`` and ``pc_remote`` USB PIDs for ``target_id`` from target profiles."""
    if not target_id:
        return {"msc": None, "pc_remote": None}
    norm = normalize_target_id(target_id)
    msc: int | None = None
    pc_remote: int | None = None
    try:
        from src.a6400.targets import get_profile

        prof = get_profile(norm)
        if prof.usb is not None:
            e_msc = prof.usb.pids.get("mass_storage")
            e_pc = prof.usb.pids.get("pc_remote")
            msc = e_msc.value if e_msc is not None else None
            pc_remote = e_pc.value if e_pc is not None else None
    except Exception:
        pass
    return {"msc": msc, "pc_remote": pc_remote}


@contextmanager
def host_lock(*args: Any, **kwargs: Any):
    """Cross-process host USB mutex delegating to ``tools.camera_debugger.host_lock``."""
    from tools.camera_debugger import host_lock as _host_lock

    with _host_lock(*args, **kwargs):
        yield


def detach_linux_kernel_driver(dev: Any, interfaces: tuple[int, ...] = (0,)) -> None:
    """Detach Linux kernel drivers from ``interfaces`` and surface permission errors clearly."""
    if sys.platform != "linux" or dev is None:
        return
    for intf in interfaces:
        try:
            if dev.is_kernel_driver_active(intf):
                dev.detach_kernel_driver(intf)
        except Exception as exc:
            if getattr(exc, "errno", None) == 13 or "access denied" in str(exc).lower():
                print(
                    f"Warning: permission denied detaching Linux driver on interface {intf} ({exc}); "
                    "add a udev rule for VID 054C or re-run with sudo.",
                    file=sys.stderr,
                )


def _is_sony_camera_disk_info(info_text: str) -> bool:
    """True only for Sony camera storage (never bare 'sony' vendor drives)."""
    low = info_text.lower()
    if "pmhome" in low:
        return True
    return any(tok in low for tok in ("sony dsc", "sony ilce", "sony zv-", "sony_cam", "ilce-", "dsc-zv", "zv-e10"))


def _find_sony_disks_macos(*, timeout_s: float = 15.0) -> list[str]:
    """Return ``/dev/diskN`` identifiers belonging to Sony camera media on macOS."""
    if sys.platform != "darwin":
        return []
    try:
        res = subprocess.run(
            ["diskutil", "list", "external"],
            capture_output=True, text=True, check=False, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        print(f"Warning: diskutil list external timed out after {timeout_s:.1f}s.", file=sys.stderr)
        return []
    if res.returncode != 0:
        return []
    current_disk: str | None = None
    candidates: dict[str, bool] = {}
    for line in res.stdout.splitlines():
        m = re.match(r"^(/dev/disk\d+)\s+\(external", line)
        if m:
            current_disk = m.group(1)
            candidates.setdefault(current_disk, False)
            continue
        if current_disk and "PMHOME" in line:
            candidates[current_disk] = True
    disks: list[str] = []
    for disk, is_pmhome in candidates.items():
        if is_pmhome:
            disks.append(disk)
            continue
        try:
            info = subprocess.run(
                ["diskutil", "info", disk],
                capture_output=True, text=True, check=False, timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            print(f"Warning: diskutil info {disk} timed out after {timeout_s:.1f}s.", file=sys.stderr)
            continue
        if info.returncode == 0 and _is_sony_camera_disk_info(info.stdout):
            disks.append(disk)
    return disks


def mount_sony_disks_macos(*, retries: int = 2, timeout_s: float = 15.0) -> list[str]:
    """Mount Sony camera external volumes on macOS after switching to USB Mass Storage.

    Restricts mounts to disks whose ``diskutil info`` identifies Sony camera media
    (or carry a ``PMHOME`` volume) so unrelated user external drives are never touched.
    Returns the list of ``/dev/diskN`` identifiers that mounted cleanly.
    """
    if sys.platform != "darwin":
        return []
    mounted: list[str] = []
    for attempt in range(retries + 1):
        disks = _find_sony_disks_macos(timeout_s=timeout_s)
        if not disks:
            if attempt < retries:
                time.sleep(0.6)
            continue
        for disk in disks:
            if disk in mounted:
                continue
            try:
                mres = subprocess.run(
                    ["diskutil", "mountDisk", disk],
                    capture_output=True, text=True, check=False, timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                print(f"Warning: diskutil mountDisk {disk} timed out after {timeout_s:.1f}s.", file=sys.stderr)
                continue
            if mres.returncode == 0:
                mounted.append(disk)
            else:
                msg = (mres.stdout or mres.stderr).strip()
                print(f"mountDisk {disk}: rc={mres.returncode} {msg}", file=sys.stderr)
        if mounted:
            break
        if attempt < retries:
            time.sleep(0.6)
    return mounted


def unmount_sony_disks_macos(*, retries: int = 1, timeout_s: float = 15.0) -> list[str]:
    """Unmount Sony camera external volumes on macOS so libusb can claim MSC/Senser.

    Restricts unmounts to disks whose ``diskutil info`` identifies Sony camera media
    (or carry a ``PMHOME`` volume) so unrelated user external drives are never touched.
    """
    if sys.platform != "darwin":
        return []
    disks = _find_sony_disks_macos(timeout_s=timeout_s)
    unmounted: list[str] = []
    for disk in disks:
        last_rc = -1
        last_msg = ""
        for attempt in range(retries + 1):
            try:
                u = subprocess.run(
                    ["diskutil", "unmountDisk", disk],
                    capture_output=True, text=True, check=False, timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                last_rc, last_msg = -1, f"timed out after {timeout_s:.1f}s"
                break
            last_rc = u.returncode
            last_msg = (u.stdout or u.stderr).strip()
            if last_rc == 0:
                unmounted.append(disk)
                break
            if attempt < retries:
                time.sleep(0.4)
        if last_rc != 0:
            try:
                uf = subprocess.run(
                    ["diskutil", "unmountDisk", "force", disk],
                    capture_output=True, text=True, check=False, timeout=timeout_s,
                )
                last_rc = uf.returncode
                last_msg = f"force: {(uf.stdout or uf.stderr).strip()}"
                if last_rc == 0:
                    unmounted.append(disk)
            except subprocess.TimeoutExpired:
                last_rc, last_msg = -1, f"force timed out after {timeout_s:.1f}s"
        print(f"unmountDisk {disk}: rc={last_rc} {last_msg}", file=sys.stderr)
    return unmounted


def reclaim_macos_ptp(*, timeout_s: float = 5.0) -> None:
    """Release macOS ``ptpcamerad`` / ``icdd`` exclusive claim on Sony PC Remote interfaces."""
    if sys.platform != "darwin":
        return
    try:
        res = subprocess.run(
            ["killall", "-9", "ptpcamerad", "icdd"],
            capture_output=True, text=True, check=False, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        print(f"Warning: killall ptpcamerad icdd timed out after {timeout_s:.1f}s.", file=sys.stderr)
        return
    err_txt = (res.stderr or "").strip()
    if "operation not permitted" in err_txt.lower():
        print(
            "Warning: permission denied stopping ptpcamerad/icdd; re-run with sudo if libusb claim fails.",
            file=sys.stderr,
        )
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        try:
            chk = subprocess.run(
                ["pgrep", "-x", "ptpcamerad"],
                capture_output=True, check=False, timeout=2.0,
            )
            if chk.returncode != 0:
                break
        except Exception:
            break
        time.sleep(0.1)
    time.sleep(0.2)


def close_senser_bounded(sess: Any, timeout_s: float = 2.0) -> bool:
    """Close a SenserSession in a daemon thread so macOS libusb never hangs process exit."""
    sys.stdout.flush()

    def _safe_close() -> None:
        try:
            sess.close()
        except Exception:
            pass

    t = threading.Thread(target=_safe_close, daemon=True)
    t.start()
    t.join(timeout=timeout_s)
    if t.is_alive():
        print(
            f"Warning: Senser session close timed out after {timeout_s:.1f}s; exiting anyway.",
            file=sys.stderr,
        )
        return False
    return True


_USB_WARNED_ONCE: set[str] = set()


def detect_sony_usb(
    *,
    prefer: tuple[str, ...] = ("ptp", "msc", "senser"),
    target_pids: tuple[int, ...] | set[int] | None = None,
) -> tuple[str | None, int | None]:
    """Detect connected Sony USB body; honors ``prefer`` order and optional ``target_pids`` filter."""
    try:
        import usb.core
    except ImportError as exc:
        if "import" not in _USB_WARNED_ONCE:
            _USB_WARNED_ONCE.add("import")
            print(f"Note: pyusb unavailable ({exc}); USB auto-detection skipped.", file=sys.stderr)
        return None, None
    except Exception as exc:
        if "usb_err" not in _USB_WARNED_ONCE:
            _USB_WARNED_ONCE.add("usb_err")
            print(f"Note: USB backend error ({type(exc).__name__}: {exc}).", file=sys.stderr)
        return None, None
    pid_filter = set(target_pids) if target_pids is not None else None
    try:
        for mode in prefer:
            if mode == "ptp":
                for pid in known_pc_remote_pids():
                    if pid_filter is not None and pid not in pid_filter:
                        continue
                    if usb.core.find(idVendor=SONY_VID, idProduct=pid) is not None:
                        return "ptp", pid
            elif mode == "msc":
                for pid in known_msc_pids():
                    if pid_filter is not None and pid not in pid_filter:
                        continue
                    if usb.core.find(idVendor=SONY_VID, idProduct=pid) is not None:
                        return "msc", pid
            elif mode == "senser":
                if pid_filter is not None and SENSER_PID not in pid_filter:
                    continue
                if usb.core.find(idVendor=SONY_VID, idProduct=SENSER_PID) is not None:
                    return "senser", SENSER_PID
    except Exception as exc:
        name = type(exc).__name__
        if name == "NoBackendError" and "nobackend" not in _USB_WARNED_ONCE:
            _USB_WARNED_ONCE.add("nobackend")
            print("Note: libusb backend unavailable (install libusb or run inside venv).", file=sys.stderr)
        return None, None
    return None, None


def wait_for_usb_mode(
    want_kind: str,
    timeout_s: float = 20.0,
    poll_s: float = 0.25,
    *,
    target_pids: tuple[int, ...] | set[int] | None = None,
) -> int | None:
    """Wait until a Sony USB device of kind ``'ptp'`` or ``'msc'`` enumerates."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        kind, pid = detect_sony_usb(prefer=(want_kind,), target_pids=target_pids)
        if kind == want_kind and pid is not None:
            return pid
        time.sleep(poll_s)
    return None


def is_usb_permission_error(exc: BaseException) -> bool:
    """True when a libusb/pyusb exception indicates insufficient privileges (Errno 13)."""
    if getattr(exc, "errno", None) == 13:
        return True
    low = str(exc).lower()
    return (
        "errno 13" in low
        or "access denied" in low
        or "insufficient permissions" in low
        or "operation not permitted" in low
    )


def usb_permission_hint() -> str:
    """Actionable privilege hint for the active host OS."""
    if sys.platform == "darwin":
        return "macOS denied USB access (Errno 13); re-run with sudo (e.g. `sudo venv/bin/python -m tools.research.prism_link ...`)."
    if sys.platform == "linux":
        return "Linux denied USB access (Errno 13); add a udev rule for VID 054C or re-run with sudo."
    return "USB access denied (Errno 13); bind WinUSB via Mod Manager or run elevated."


def is_senser_enospc(exc_or_status: object) -> bool:
    """Return True when a Jiritsu/Senser status or exception indicates 0x10000009 (/tmp_bt full)."""
    if isinstance(exc_or_status, int):
        return exc_or_status == SENSER_ENOSPC_STATUS
    return "0x10000009" in str(exc_or_status).lower()


def cleanup_senser_tmp_bt(
    sess: Any,
    *,
    include_chunks: bool = False,
    extra_paths: tuple[str, ...] = (),
) -> list[str]:
    """Best-effort delete of stale volatile temp/shot files to reclaim 1 MiB /tmp_bt space.

    ``include_chunks`` defaults to ``False`` so mid-transfer ``0x10000009`` recovery never
    deletes active ``p###`` / ``u###`` chunk prefixes of an in-flight upload.
    """
    candidates = [
        "/tmp/jiritsu/../../tmp_bt/prism/shot.ppm",
        "/tmp/jiritsu/../../tmp_bt/prism/shot.ppm.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/shot.bin",
        "/tmp/jiritsu/../../tmp_bt/prism/shot.bin.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/status.json.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/mods.json.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/events.txt.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/results.txt.tmp",
        "/tmp/jiritsu/../../tmp_bt/prism/maps.txt",
        "/tmp/jiritsu/../../tmp_bt/prism/read.bin",
        "/tmp/jiritsu/../../tmp_bt/prism/peek.bin",
        "/tmp/jiritsu/../../tmp_bt/prism/events.txt",
        "/tmp/jiritsu/../../tmp_bt/mods/uxc/PRISM_CHK.uxc",
        "/tmp/jiritsu/../../tmp_bt/mlv2/prism_autoboot.log",
        "/tmp/jiritsu/../../tmp_bt/mlv2/usb_switch.log",
        "/tmp/jiritsu/../../tmp_bt/ro_page",
        *extra_paths,
    ]
    if include_chunks:
        candidates.extend(f"/tmp/jiritsu/../../tmp_bt/mlv2/p{i:03d}" for i in range(64))
        candidates.extend(f"/tmp/jiritsu/../../tmp_bt/mlv2/u{i:03d}" for i in range(64))
    removed: list[str] = []
    for path in candidates:
        try:
            st = sess.j_delete(path)
            if st == 0:
                removed.append(path)
        except Exception:
            continue
    return removed


@contextmanager
def temporary_msc_winusb_swap(
    msc_pid: int | None = None,
    *,
    data_dir: Path | None = None,
    enabled: bool = True,
    broker_factory=None,
    usb_driver_mod=None,
    senser_present_fn=None,
):
    """Temporarily bind WinUSB to a USBSTOR Sony MSC device for Senser entry, then restore USBSTOR.

    No-op (zero UAC prompts) when ``enabled=False``, on non-Windows hosts, when ``054C:0336`` is
    already connected, or when the MSC device is already bound to WinUSB/libusbK.
    """
    state: dict[str, object] = {"swapped": [], "restored": []}
    if not enabled or (os.name != "nt" and usb_driver_mod is None):
        yield state
        return

    try:
        import usb.core  # type: ignore[import-not-found]
    except Exception:
        usb = None
    else:
        usb = sys.modules.get("usb")

    if usb_driver_mod is None:
        from src.a6400.mod_manager import driver_broker, usb_driver as ud
    else:
        from src.a6400.mod_manager import driver_broker

        ud = usb_driver_mod

    if senser_present_fn is not None:
        already_senser = senser_present_fn()
    else:
        senser_pids = tuple(getattr(ud, "SENSER_PIDS", (SENSER_PID, 0x02A9)))
        already_senser = usb is not None and any(
            usb.core.find(idVendor=SONY_VID, idProduct=sp) is not None for sp in senser_pids
        )
    if already_senser:
        state["reason"] = "senser_already_present"
        yield state
        return

    records = ud.scan_sony_usb()
    target_pids = {int(msc_pid)} if msc_pid is not None else set(known_msc_pids())
    swap_pids = sorted(
        {
            int(c["pid"])
            for c in (ud.classify_device(r) for r in records)
            if int(c["pid"]) in target_pids
            and c["role"] == "mass_storage"
            and c["needs_driver"]
            and c["eligible"]
        }
    )
    if not swap_pids:
        state["reason"] = "no_usbstor_msc"
        yield state
        return

    helper = ud.helper_status()
    if not helper.get("verified"):
        pids_str = ", ".join(f"054C:{p:04X}" for p in swap_pids)
        print(
            f"[driver-swap] {pids_str} is on Windows USBSTOR, and bundled_tools/libwdi/wdi-simple.exe "
            f"is unavailable ({helper.get('detail')}); skipping automatic swap. "
            "Install WinUSB via Mod Manager or bundle wdi-simple.exe.",
            file=sys.stderr,
        )
        state["error"] = helper.get("detail")
        yield state
        return

    if data_dir is not None:
        swap_data_dir = Path(data_dir)
    else:
        import tempfile

        base_dir = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
        swap_data_dir = base_dir / "bionzx" / "flash-driver-swap"
    swap_data_dir.mkdir(parents=True, exist_ok=True)
    broker = (broker_factory or driver_broker.BrokerClient)(swap_data_dir)
    bound: list[int] = []
    try:
        try:
            for pid in swap_pids:
                broker.call("bind", pid=pid)
                bound.append(pid)
                state["swapped"] = list(bound)
                print(
                    f"[driver-swap] Temporarily bound WinUSB to 054C:{pid:04X} "
                    "(will restore USBSTOR automatically)...",
                    file=sys.stderr,
                )
        except driver_broker.BrokerUnavailable as exc:
            for pid in bound:
                try:
                    broker.call("restore", pid=pid)
                    state["restored"] = [*state["restored"], pid]  # type: ignore[misc]
                except Exception as rest_exc:
                    state["restore_error"] = f"{type(rest_exc).__name__}: {rest_exc}"
            print(
                f"[driver-swap] Elevated driver broker unavailable ({exc}). "
                "Approve the UAC prompt or bind WinUSB manually via Mod Manager.",
                file=sys.stderr,
            )
            state["error"] = str(exc)
            yield state
            return
        except Exception:
            for pid in bound:
                try:
                    broker.call("restore", pid=pid)
                    state["restored"] = [*state["restored"], pid]  # type: ignore[misc]
                except Exception as rest_exc:
                    state["restore_error"] = f"{type(rest_exc).__name__}: {rest_exc}"
            raise

        try:
            yield state
        finally:
            for pid in bound:
                try:
                    broker.call("restore", pid=pid)
                    state["restored"] = [*state["restored"], pid]  # type: ignore[misc]
                    print(f"[driver-swap] Restored Windows USBSTOR driver on 054C:{pid:04X}.", file=sys.stderr)
                except Exception as rest_exc:
                    state["restore_error"] = f"{type(rest_exc).__name__}: {rest_exc}"
                    print(
                        f"[driver-swap] ERROR: failed to restore USBSTOR on 054C:{pid:04X}: {rest_exc}. "
                        "SD card may stay hidden until restored via Mod Manager or `pnputil /scan-devices`.",
                        file=sys.stderr,
                    )
    finally:
        broker.close()
