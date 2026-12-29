#!/usr/bin/env python3
"""Automated capture, PC Remote lockstep runner, and colorimetric scorer for FilmSimulations.mod.

Reuses `tools.research.ptp_cli` (`054C:0D2B` PC Remote PTP over WPD or libusbK)
to step Stock + 13 Film Simulations + final Stock restore, score reference-free
colorimetric invariants, and emit JSON + Markdown receipts.

Subcommands:
    run     --mode stills|movie-ppoff|movie-pp8 [--out-dir <dir>] [--settle-s 1.3] [--trigger auto|arrows|fel-awbl]
    capture --out-dir <dir> [--period-s 3.0] [--delay-s 0.0] [--mode stills|movie-ppoff|movie-pp8]
    score   --dir <dir> [--mode stills|movie-ppoff|movie-pp8] [--out <json>]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import io
import json
import shlex
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LOOK_SLOTS: tuple[str, ...] = (
    "Stock",
    "Acros",
    "Astia",
    "Classic Chrome",
    "Classic Neg",
    "Eterna Bleach Bypass",
    "ETERNA",
    "Gold 200",
    "Nostalgic Neg",
    "Portra 400",
    "Pro Negative",
    "Reala Ace",
    "Velvia",
    "Vision3 800T",
)

# Stock Sony PTP SetControlDeviceB (0x9207) codes matching FilmSimulations.mod PC Remote lockstep.
# Always sent with a 2-byte UINT16 payload (E0820).
PTP_CTRL_FEL = 0xD2C9    # KEY_REMOTE_FEL  (press=2, release=1) -> knock / Stock reset
PTP_CTRL_UP = 0xD2CD     # KEY_REMOTE_UP   (val=1)              -> knock / Stock reset
PTP_CTRL_DOWN = 0xD2CE   # KEY_REMOTE_DOWN (val=1)              -> disarm + Stock restore
PTP_CTRL_LEFT = 0xD2CF   # KEY_REMOTE_LEFT (val=1)              -> step previous look
PTP_CTRL_S1 = 0xD2C1          # KEY_REMOTE_S1   (press=2, release=1) -> half shutter
PTP_CTRL_S2 = 0xD2C2          # KEY_REMOTE_S2   (press=2, release=1) -> full shutter
PTP_CTRL_RIGHT = 0xD2D0       # KEY_REMOTE_RIGHT (val=1)             -> step next look
PTP_CTRL_FOCUS_NEAR = 0xD2D7  # KEY_REMOTE_STEP_FOCUS_NEAR (2/1)     -> popup-free knock / Stock reset
PTP_CTRL_FOCUS_FAR = 0xD2D8   # KEY_REMOTE_STEP_FOCUS_FAR  (2/1)     -> popup-free step +1
PTP_CTRL_AWBL = 0xD2D9        # KEY_REMOTE_AWBL (press=2, release=1) -> popup-free step +1
PTP_OC_GET_OBJECT_INFO = 0x1008
PTP_OC_GET_OBJECT = 0x1009
PTP_OC_GET_PARTIAL_OBJECT = 0x101B
SONY_HANDLE_STILL = 0xFFFFC001
SONY_PROP_COMPRESSION = 0x5004      # UINT8/UINT16 CompressionSetting (0x13=RAW+JPEG, 2/3/4=JPEG)
SONY_PROP_WB = 0x5005               # UINT16 WhiteBalance (2=Auto, 4=Daylight, 0x8012=ColorTemp)
SONY_PROP_FNUMBER = 0x5007          # UINT16 F-Number * 100 (e.g. 400 = f/4.0)
SONY_PROP_FOCUS_MODE = 0x500A       # UINT16 FocusMode (1=MF)
SONY_PROP_EXPOSURE_MODE = 0x500E    # UINT16 ExposureProgramMode (1..7/0x8000..0x804F=Stills, 0x8050..=Movie)
SONY_PROP_SHUTTER = 0xD20D          # UINT32 ShutterSpeed ((num << 16) | den, e.g. 0x00010032 = 1/50 s)
SONY_PROP_COLOR_TEMP = 0xD20F       # UINT16 ColorTemp in Kelvin (enabled when WB=0x8012)
SONY_PROP_OBJECT_IN_MEMORY = 0xD215
SONY_PROP_ISO = 0xD21E              # UINT32 ISO (0xFFFFFF=Auto)
SONY_PROP_PICTURE_PROFILE = 0xD23F  # UINT8: 0 = PP Off, 1..10 = PP1..PP10
SONY_WB_COLOR_TEMP = 0x8012

DEFAULT_SETTLE_S_BY_MODE: dict[str, float] = {
    "stills": 0.30,
    "movie-ppoff": 0.30,
    "movie-pp8": 0.50,
}


def default_settle_s(mode: str) -> float:
    """Return recommended lockstep settle duration (s) for a camera mode."""
    return DEFAULT_SETTLE_S_BY_MODE.get(mode, 0.30)


def classify_exposure_dial(exp_mode: int | None) -> str | None:
    """Classify 0x500E ExposureProgramMode as 'stills', 'movie', or None."""
    if exp_mode is None:
        return None
    if 0x8050 <= exp_mode <= 0x805F:
        return "movie"
    if (1 <= exp_mode <= 7) or (0x8000 <= exp_mode <= 0x804F):
        return "stills"
    return None


def _pack_prop_value(datatype: int, value: int) -> bytes:
    from tools.research.sony_ptp_controls import FORMATS
    fmt = FORMATS.get(datatype, "B" if datatype == 2 else "H")
    return struct.pack("<" + fmt, value)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _srgb_to_lab(rgb_u8: np.ndarray) -> np.ndarray:
    """Convert uint8 RGB image (H, W, 3) to CIE Lab (D65)."""
    x = rgb_u8.astype(np.float64) / 255.0
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    Y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    Z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def _f(t: np.ndarray) -> np.ndarray:
        return np.where(t > 0.008856, np.cbrt(np.maximum(t, 0.0)), 7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(X), _f(Y), _f(Z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_lab = 200.0 * (fy - fz)
    return np.stack([L, a, b_lab], axis=-1)


def _mean_de76(lab_a: np.ndarray, lab_b: np.ndarray) -> float:
    diff = lab_a - lab_b
    return float(np.mean(np.sqrt(np.sum(diff * diff, axis=-1))))


def image_color_metrics(img_path: Path, roi: tuple[float, float, float, float] | None = None) -> dict[str, Any]:
    """Compute luma, Lab chroma, R/B ratio, and SHA-256 for an 8-bit image."""
    raw = img_path.read_bytes()
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    arr = np.asarray(img, dtype=np.uint8)
    if roi is not None:
        h, w, _ = arr.shape
        x0, y0, x1, y1 = roi
        arr = arr[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    if max(arr.shape[:2]) > 512:
        step = max(1, max(arr.shape[:2]) // 512)
        arr_s = arr[::step, ::step]
    else:
        arr_s = arr
    lab = _srgb_to_lab(arr_s)
    chroma = np.sqrt(lab[..., 1] ** 2 + lab[..., 2] ** 2)
    rgb_f = arr_s.astype(np.float64)
    mean_r = float(rgb_f[..., 0].mean())
    mean_g = float(rgb_f[..., 1].mean())
    mean_b = float(rgb_f[..., 2].mean())
    return {
        "file": img_path.name,
        "sha256": _sha256_bytes(raw),
        "width": img.width,
        "height": img.height,
        "mean_L": round(float(lab[..., 0].mean()), 3),
        "mean_chroma": round(float(chroma.mean()), 3),
        "chroma_per_luma": round(float(chroma.mean()) / max(float(lab[..., 0].mean()), 1.0), 4),
        "p95_chroma": round(float(np.percentile(chroma, 95)), 3),
        "rb_ratio": round(mean_r / max(mean_b, 1e-6), 4),
        "mean_rgb": [round(mean_r, 2), round(mean_g, 2), round(mean_b, 2)],
        "_lab": lab,
    }


def score_capture_set(
    frames_by_slot: dict[int, Path],
    *,
    mode: str = "stills",
    roi: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Score captured slot images (0..13 + optional 14=final Stock restore)."""
    if 0 not in frames_by_slot:
        raise ValueError("Slot 0 (Stock baseline) is required")

    metrics: dict[int, dict[str, Any]] = {}
    labs: dict[int, np.ndarray] = {}
    for slot in sorted(frames_by_slot):
        m = image_color_metrics(frames_by_slot[slot], roi=roi)
        labs[slot] = m.pop("_lab")
        m["slot"] = slot
        m["look"] = LOOK_SLOTS[slot] if slot < len(LOOK_SLOTS) else "Stock_Restore"
        metrics[slot] = m

    stock_lab = labs[0]
    for slot, m in metrics.items():
        m["de76_vs_stock"] = round(_mean_de76(labs[slot], stock_lab), 3)

    checks: list[dict[str, Any]] = []

    if 1 in metrics:
        acros_max_chroma = 2.0
        acros_chroma = metrics[1]["mean_chroma"]
        checks.append({
            "id": "acros_neutrality",
            "pass": acros_chroma <= acros_max_chroma,
            "observed": acros_chroma,
            "limit": f"<= {acros_max_chroma}",
        })

    if 14 in metrics:
        restore_de = metrics[14]["de76_vs_stock"]
        checks.append({
            "id": "stock_restore",
            "pass": restore_de <= 2.2,
            "observed": restore_de,
            "limit": "<= 2.2 dE76",
        })

    if 12 in metrics and 3 in metrics:
        v_c, cc_c = metrics[12]["mean_chroma"], metrics[3]["mean_chroma"]
        checks.append({
            "id": "velvia_gt_classic_chrome",
            "pass": v_c > cc_c,
            "observed": f"{v_c} > {cc_c}",
            "limit": "Velvia > Classic Chrome",
        })
    if 12 in metrics and 6 in metrics:
        v_c, et_c = metrics[12]["mean_chroma"], metrics[6]["mean_chroma"]
        if mode == "movie-pp8" and metrics[12]["mean_L"] < 12.0:
            v_n, et_n = metrics[12]["chroma_per_luma"], metrics[6]["chroma_per_luma"]
            checks.append({
                "id": "velvia_gt_eterna",
                "pass": v_n > et_n,
                "observed": f"{v_n} > {et_n} (C*/L*)",
                "limit": "Velvia C*/L* > ETERNA C*/L* (dark PP8)",
            })
        else:
            checks.append({
                "id": "velvia_gt_eterna",
                "pass": v_c > et_c,
                "observed": f"{v_c} > {et_c}",
                "limit": "Velvia > ETERNA",
            })

    if 7 in metrics and 13 in metrics:
        g_rb, v3_rb = metrics[7]["rb_ratio"], metrics[13]["rb_ratio"]
        checks.append({
            "id": "warm_gt_cool_rb",
            "pass": g_rb > v3_rb,
            "observed": f"{g_rb} > {v3_rb}",
            "limit": "Gold 200 R/B > Vision3 800T R/B",
        })

    min_de = min((metrics[s]["de76_vs_stock"] for s in range(1, 14) if s in metrics), default=0.0)
    if any(s in metrics for s in range(1, 14)):
        checks.append({
            "id": "all_looks_distinct_from_stock",
            "pass": min_de >= 1.5,
            "observed": min_de,
            "limit": ">= 1.5 dE76",
        })

    all_pass = bool(checks) and all(c["pass"] for c in checks)
    return {
        "mode": mode,
        "all_pass": all_pass,
        "checks": checks,
        "slots": [metrics[s] for s in sorted(metrics)],
    }


def _quick_jpeg_lab(jpeg_bytes: bytes) -> np.ndarray:
    arr = np.asarray(Image.open(io.BytesIO(jpeg_bytes)).convert("RGB"), dtype=np.uint8)
    if max(arr.shape[:2]) > 256:
        step = max(1, max(arr.shape[:2]) // 256)
        arr = arr[::step, ::step]
    return _srgb_to_lab(arr)


def _quick_jpeg_stats(jpeg_bytes: bytes) -> tuple[float, float]:
    lab = _quick_jpeg_lab(jpeg_bytes)
    luma = float(lab[..., 0].mean())
    chroma = float(np.sqrt(lab[..., 1] ** 2 + lab[..., 2] ** 2).mean())
    return luma, chroma


def preflight_camera_check(
    props: dict[int, dict[str, Any]],
    *,
    allow_auto_iso: bool = False,
    expected_mode: str | None = None,
) -> dict[str, Any]:
    """Validate camera exposure/WB lock and mode dial from 0x9209 descriptors."""
    warnings: list[str] = []
    errors: list[str] = []

    iso_val = props.get(SONY_PROP_ISO, {}).get("current")
    wb_val = props.get(SONY_PROP_WB, {}).get("current")
    exp_val = props.get(SONY_PROP_EXPOSURE_MODE, {}).get("current")
    batt_val = props.get(0x5001, {}).get("current")
    shutter_val = props.get(0xD20D, {}).get("current")
    fnum_val = props.get(0x5007, {}).get("current")
    dial_kind = classify_exposure_dial(exp_val)

    iso_auto = iso_val == 0xFFFFFF
    wb_auto = wb_val == 2

    if iso_auto:
        msg = "ISO is set to Auto (0xFFFFFF); auto-exposure shifts L* mid-sweep. Set fixed ISO or pass --allow-auto-iso."
        if allow_auto_iso:
            warnings.append(msg)
        else:
            errors.append(msg)
    if wb_auto:
        warnings.append("White Balance is Auto (0x5005=2); lock WB (e.g. 5500K / Daylight) for tightest Stock restore.")
    if expected_mode == "stills" and dial_kind == "movie":
        errors.append(f"Mode dial mismatch: --mode stills requested but 0x500E=0x{exp_val:04x} (Movie).")
    elif expected_mode in ("movie-ppoff", "movie-pp8") and dial_kind == "stills":
        errors.append(f"Mode dial mismatch: --mode {expected_mode} requested but 0x500E=0x{exp_val:04x} (Stills).")

    return {
        "ok": len(errors) == 0,
        "iso": "Auto" if iso_auto else iso_val,
        "white_balance": wb_val,
        "exposure_mode": exp_val,
        "dial_kind": dial_kind,
        "shutter": shutter_val,
        "aperture": fnum_val,
        "battery": batt_val,
        "warnings": warnings,
        "errors": errors,
    }


def wait_for_pc_remote_pnp(
    *,
    timeout_s: float = 30.0,
    post_attach_settle_s: float = 5.0,
    pid: int | None = None,
    target: str | None = None,
) -> bool:
    """Wait passively via OS USB enumeration (Windows PnP / macOS ioreg / Linux sysfs) for Sony PC Remote."""
    if timeout_s <= 0:
        return True
    from tools.research.ptp_liveview_client import KNOWN_PC_REMOTE_PIDS, resolve_pc_remote_pid

    resolved = pid if pid is not None else resolve_pc_remote_pid(target)
    pids = (resolved,) if resolved is not None else KNOWN_PC_REMOTE_PIDS
    pid_hexes = tuple(f"{x:04X}" for x in pids)

    def _is_ok() -> bool:
        if sys.platform == "win32":
            pat = "|".join(f"VID_054C&PID_{h}" for h in pid_hexes)
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Get-PnpDevice | Where-Object {{ $_.InstanceId -match '{pat}' -and $_.Status -eq 'OK' }} | Select-Object -First 1 -ExpandProperty Status",
            ]
            try:
                out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=5).decode(errors="ignore").strip()
                return out == "OK"
            except Exception:
                return False
        if sys.platform == "darwin":
            try:
                out = subprocess.check_output(["ioreg", "-p", "IOUSB", "-l", "-w", "0"], stderr=subprocess.DEVNULL, timeout=5).decode(errors="ignore")
                if '"idVendor" = 1356' not in out:
                    return False
                return any(f'"idProduct" = {x}' in out for x in pids)
            except Exception:
                return False
        if sys.platform.startswith("linux"):
            sys_usb = Path("/sys/bus/usb/devices")
            if sys_usb.is_dir():
                for dev_dir in sys_usb.iterdir():
                    try:
                        vid_s = (dev_dir / "idVendor").read_text().strip().lower()
                        pid_s = (dev_dir / "idProduct").read_text().strip().upper()
                        if vid_s == "054c" and pid_s in pid_hexes:
                            return True
                    except Exception:
                        pass
            return False
        return True

    if _is_ok():
        return True

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        time.sleep(0.5)
        if _is_ok():
            if post_attach_settle_s > 0:
                time.sleep(post_attach_settle_s)
            return True
    return False


def _send_ctrl_b(client: Any, code: int, value: int) -> None:
    """Send a 2-byte Sony SetControlDeviceB (0x9207) command (E0820 payload safety) with clear_halt retry."""
    if hasattr(client, "drain_events"):
        client.drain_events()
    payload = struct.pack("<H", value & 0xFFFF)
    for attempt in range(3):
        try:
            client.drv.sendWriteCommand(0x9207, [code], payload)
            return
        except Exception:
            if attempt == 2:
                raise
            udev = getattr(client, "udev", None)
            drv = getattr(client, "drv", None)
            if udev is not None and drv is not None:
                eps = []
                for attr in ("epIn", "epOut"):
                    val = getattr(drv, attr, None)
                    if isinstance(val, dict):
                        eps.extend(val.values())
                    elif val is not None:
                        eps.extend(val)
                for ep in eps:
                    addr = getattr(ep, "bEndpointAddress", ep)
                    try:
                        udev.clear_halt(addr)
                    except Exception:
                        pass
            time.sleep(0.15)


def _refresh_settings_safe(client: Any, settings: Any, *, retries: int = 3) -> None:
    """Drain Interrupt-IN events and call settings.refresh() with clear_halt retry on libusb pipe stalls."""
    if settings is None or not hasattr(settings, "refresh"):
        return
    for attempt in range(retries):
        if client is not None and hasattr(client, "drain_events"):
            try:
                client.drain_events()
            except Exception:
                pass
        try:
            settings.refresh()
            return
        except Exception:
            if attempt == retries - 1:
                raise
            udev = getattr(client, "udev", None)
            drv = getattr(client, "drv", None)
            if udev is not None and drv is not None:
                eps = []
                for attr in ("epIn", "epOut"):
                    val = getattr(drv, attr, None)
                    if isinstance(val, dict):
                        eps.extend(val.values())
                    elif val is not None:
                        eps.extend(val)
                for ep in eps:
                    addr = getattr(ep, "bEndpointAddress", ep)
                    try:
                        udev.clear_halt(addr)
                    except Exception:
                        pass
            time.sleep(0.20)


def _pulse_ctrl(client: Any, code: int, *, two_phase: bool, pause_s: float = 0.04) -> None:
    if two_phase:
        _send_ctrl_b(client, code, 2)
        time.sleep(pause_s)
        _send_ctrl_b(client, code, 1)
    else:
        _send_ctrl_b(client, code, 1)


def _grab_live_frame(client: Any, *, retries: int = 3, delay_s: float = 0.2) -> tuple[int, int, int, bytes]:
    for attempt in range(retries):
        try:
            frame = client.get_frame(retries=2, retry_delay=0.1)
        except TypeError:
            frame = client.get_frame()
        if frame:
            return frame
        last = getattr(client, "last_response", None)
        print(f"  [grab retry {attempt+1}/{retries}] last_response={last}", flush=True)
        time.sleep(delay_s)
    raise RuntimeError(f"No liveview frame returned from PC Remote (last_response={getattr(client, 'last_response', None)})")



def _read_ptp_object_chunked(drv: Any, handle: int, *, chunk_bytes: int = 262144, timeout_ms: int = 10000) -> tuple[int, bytes]:
    """Read a large PTP GetObject (0x1009) payload (e.g. 25 MB .ARW) in 256 KiB chunks with 10 s timeout."""
    backend = getattr(drv, "backend", None)
    ep_in = getattr(drv, "epIn", None)
    if not (hasattr(drv, "_writeInitialCommand") and hasattr(drv, "_readResponse") and backend is not None and ep_in):
        return drv.sendReadCommand(PTP_OC_GET_OBJECT, [handle])
    ep = ep_in[0] if isinstance(ep_in, (dict, list, tuple)) else ep_in
    drv._writeInitialCommand(PTP_OC_GET_OBJECT, [handle])
    first = b""
    for _ in range(32):
        first = backend.read(ep, getattr(drv, "MAX_PKG_LEN", 512), timeout=timeout_ms)
        if first:
            break
    if len(first) < 12:
        raise RuntimeError(f"Short PTP Data header ({len(first)} B)")
    total_size, ptype, _code, _tx = struct.unpack("<IHHI", first[:12])
    if ptype != getattr(drv, "TYPE_DATA", 2):
        raise RuntimeError(f"Unexpected PTP packet type 0x{ptype:x} in GetObject")
    chunks = [first]
    got = len(first)
    while got < total_size:
        want = min(chunk_bytes, total_size - got)
        part = backend.read(ep, want, timeout=timeout_ms)
        if not part:
            raise RuntimeError(f"Truncated PTP object read ({got}/{total_size} B)")
        chunks.append(part)
        got += len(part)
    raw = b"".join(chunks)
    rc = drv._readResponse()
    return rc, raw[12:total_size]


def _parse_ptp_object_filename(obj_info: bytes) -> str:
    """Extract UTF-16LE filename from a PTP ObjectInfo dataset (offset 52)."""
    if len(obj_info) <= 53:
        return "capture.bin"
    nchars = obj_info[52]
    if nchars <= 0 or 53 + nchars * 2 > len(obj_info):
        return "capture.bin"
    return obj_info[53 : 53 + nchars * 2].decode("utf-16-le", errors="ignore").rstrip("\x00") or "capture.bin"


def _reopen_ptp_no_close(
    old_client: Any,
    *,
    device_index: int = 0,
    device_id: str | None = None,
    backend: str = "libusb",
    pid: int | None = None,
    target: str | None = None,
    allow_port_reset: bool = True,
) -> tuple[Any, Any]:
    """Reset stalled PTP USB pipes via class request 0x66 WITHOUT CloseSession (preserves 0xFFFFC001)."""
    if old_client is not None and getattr(old_client, "udev", None) is not None:
        udev = old_client.udev
        try:
            udev.ctrl_transfer(0x21, 0x66, 0, 0, None, timeout=1000)
        except Exception:
            pass
        for ep in (0x81, 0x02, 0x83):
            try:
                udev.clear_halt(ep)
            except Exception:
                pass
        for _ in range(32):
            try:
                udev.read(0x81, 65536, timeout=30)
            except Exception:
                break
        try:
            import usb.util
            usb.util.dispose_resources(udev)
        except Exception:
            pass
        old_client.drv = None
        old_client.udev = None
    from tools.research.ptp_cli import _open_ptp
    preserve = old_client is not None
    for attempt in range(5):
        try:
            time.sleep(0.35)
            return _open_ptp(
                device_index=device_index,
                device_id=device_id,
                backend=backend,
                preserve_objects=preserve,
                target=target,
                pid=pid,
                allow_port_reset=allow_port_reset,
            )
        except Exception:
            if attempt == 4:
                raise
            try:
                import usb.core, usb.util
                from tools.research.ptp_liveview_client import _find_libusb_pc_remote_devices, resolve_pc_remote_pid
                eff_pid = pid if pid is not None else getattr(old_client, "pid", None) or resolve_pc_remote_pid(target)
                found_devs = _find_libusb_pc_remote_devices(usb.core, 0x054C, eff_pid)
                d = found_devs[device_index] if 0 <= device_index < len(found_devs) else None
                if d is not None:
                    try:
                        usb.util.claim_interface(d, 0)
                        d.ctrl_transfer(0x21, 0x66, 0, 0, None, timeout=1000)
                        for ep in (0x81, 0x02, 0x83):
                            try: d.clear_halt(ep)
                            except Exception: pass
                    finally:
                        usb.util.dispose_resources(d)
            except Exception:
                pass
            time.sleep(0.45)
    raise RuntimeError("Failed to reopen PC Remote PTP session")


def capture_still_objects(
    client: Any,
    settings: Any,
    out_dir: Path,
    stem: str,
    *,
    timeout_s: float = 20.0,
    session_box: list[Any] | None = None,
    af_hold_s: float | None = None,
    partial_chunk_bytes: int = 65536,
) -> list[dict[str, Any]]:
    """Trigger S1+S2 over PC Remote and pull queued still object(s) (.ARW/.JPG) from 0xFFFFC001.

    On real libusbK hardware (udev present), pulls objects via GetPartialObject (0x101B) starting at
    512 KiB chunks with throttled Interrupt-IN draining and adaptive step-down to 64 KiB + PTP 0x66 resume.
    """
    saved: list[dict[str, Any]] = []
    reopen_fn = session_box[2] if (session_box and len(session_box) >= 3) else None

    def _cur() -> tuple[Any, Any]:
        if session_box and len(session_box) >= 2:
            return session_box[0], session_box[1]
        return client, settings

    def _recover() -> tuple[Any, Any]:
        c, st = _cur()
        if reopen_fn is not None:
            c2, st2 = reopen_fn(c)
            session_box[0], session_box[1] = c2, st2
            return c2, st2
        udev = getattr(c, "udev", None)
        drv = getattr(c, "drv", None)
        if udev is not None and drv is not None:
            for attr in ("epIn", "epOut"):
                vals = getattr(drv, attr, ())
                for ep in (vals.values() if isinstance(vals, dict) else vals):
                    try:
                        udev.clear_halt(getattr(ep, "bEndpointAddress", ep))
                    except Exception:
                        pass
        time.sleep(0.25)
        return c, st

    eff_af_hold_s = af_hold_s
    if eff_af_hold_s is None:
        focus_cur = getattr(settings, "properties", {}).get(SONY_PROP_FOCUS_MODE, {}).get("current") if settings is not None else None
        eff_af_hold_s = 0.15 if focus_cur == 1 else 0.85

    def _fire_shutter(hold_s: float) -> None:
        c2, st2 = _cur()
        s1_rel_slp = 0.35 if hold_s <= 0.2 else 0.70
        for code, val, slp in (
            (PTP_CTRL_S2, 1, 0.10),
            (PTP_CTRL_S1, 1, 0.15),
            (PTP_CTRL_S1, 2, max(0.35, hold_s)),
            (PTP_CTRL_S2, 2, 0.55),
            (PTP_CTRL_S2, 1, 0.20),
            (PTP_CTRL_S1, 1, s1_rel_slp),
        ):
            for att in range(3):
                try:
                    _send_ctrl_b(c2, code, val)
                    break
                except Exception:
                    if att == 2:
                        raise
                    c2, st2 = _recover()
            time.sleep(slp)

    _fire_shutter(eff_af_hold_s)
    refired = False

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        c, st = _cur()
        if hasattr(c, "drain_events"):
            c.drain_events()
        try:
            if st is not None and hasattr(st, "refresh"):
                st.refresh()
                props = getattr(st, "properties", {}) or {}
                in_mem = props.get(SONY_PROP_OBJECT_IN_MEMORY, {}).get("current", 0) or 0
            else:
                in_mem = 0x8001
        except Exception:
            c, st = _recover()
            continue
        if (in_mem & 0x8000) == 0:
            if saved:
                break
            if not refired and (time.monotonic() - t0) > 4.0:
                refired = True
                print(f"    [still] no 0x8001 after 4s (0xD215=0x{in_mem:04x}); retrying S1+S2 with 1.4s AF hold...", flush=True)
                _fire_shutter(1.40)
                continue
            time.sleep(0.30)
            continue

        info = b""
        rc_i = 0
        for att in range(3):
            try:
                if hasattr(c, "drain_events"):
                    c.drain_events()
                rc_i, info = c.drv.sendReadCommand(PTP_OC_GET_OBJECT_INFO, [SONY_HANDLE_STILL])
                break
            except Exception:
                if att == 2:
                    raise
                c, st = _recover()
        if rc_i != 0x2001 or not info:
            time.sleep(0.2)
            continue

        fname = _parse_ptp_object_filename(info)
        ext = Path(fname).suffix.lower() or ".bin"
        obj_size = struct.unpack_from("<I", info, 8)[0] if len(info) >= 12 else 0
        use_partial = getattr(c, "udev", None) is not None and obj_size > 0

        if use_partial:
            buf = bytearray()
            offset = 0
            chunk = max(65536, int(partial_chunk_bytes))
            n_chunks = 0
            retries = 0
            t_dl = time.monotonic()
            while offset < obj_size:
                want = min(chunk, obj_size - offset)
                try:
                    if (n_chunks % 2) == 0 and hasattr(c, "drain_events"):
                        c.drain_events()
                    rc_p, part = c.drv.sendReadCommand(PTP_OC_GET_PARTIAL_OBJECT, [SONY_HANDLE_STILL, offset, want])
                    if rc_p == 0x2009:
                        time.sleep(0.25)
                        rc_p, part = c.drv.sendReadCommand(PTP_OC_GET_PARTIAL_OBJECT, [SONY_HANDLE_STILL, offset, want])
                        if rc_p == 0x2009:
                            raise LookupError("OBJECT_DROPPED_0x2009")
                    if rc_p != 0x2001 or not part:
                        raise RuntimeError(f"GetPartialObject rc=0x{rc_p:04x} len={len(part)}")
                    buf.extend(part)
                    offset += len(part)
                    n_chunks += 1
                except LookupError:
                    buf = bytearray()
                    break
                except Exception:
                    retries += 1
                    if retries > 25:
                        raise
                    if chunk > 65536:
                        chunk = max(65536, chunk // 2)
                    c, st = _recover()
            if not buf:
                if not refired:
                    refired = True
                    print(f"    [still] 0xFFFFC001 cleared mid-transfer ({fname}); re-firing S1+S2 once...", flush=True)
                    _fire_shutter(0.85)
                    t0 = time.monotonic()
                    continue
                raise RuntimeError(f"GetPartialObject lost 0xFFFFC001 (0x2009) for {fname}")
            blob = bytes(buf)
            dl_s = time.monotonic() - t_dl
            target = out_dir / (f"{stem}.full{ext}" if ext == ".jpg" else f"{stem}{ext}")
            target.write_bytes(blob)
            print(f"    [still] {target.name} ({len(blob):,} B, {dl_s:.1f}s, retries={retries}, camera={fname})", flush=True)
        else:
            rc_o, blob = _read_ptp_object_chunked(c.drv, SONY_HANDLE_STILL)
            if rc_o != 0x2001 or not blob:
                raise RuntimeError(f"GetObject(0xFFFFC001) failed for {fname}: rc=0x{rc_o:04x}")
            target = out_dir / (f"{stem}.full{ext}" if ext == ".jpg" else f"{stem}{ext}")
            target.write_bytes(blob)
            print(f"    [still] {target.name} ({len(blob):,} B, camera={fname})", flush=True)

        saved.append({
            "camera_name": fname,
            "file": target.name,
            "bytes": len(blob),
            "sha256": _sha256_bytes(blob),
        })
        if st is None:
            break
    if not saved:
        raise RuntimeError(f"Timed out waiting for still object 0xFFFFC001 after shutter ({stem})")
    return saved


def _to_wsl_path(p: Path) -> str:
    s = str(p.resolve())
    if len(s) >= 2 and s[1] == ":":
        drive = s[0].lower()
        rest = s[2:].replace("\\", "/")
        return f"/mnt/{drive}{rest}"
    return s.replace("\\", "/")


def _find_preset_for_look(presets_dir: Path, look: str) -> Path | None:
    norm = look.lower().replace(" ", "_").replace("-", "_")
    for p in sorted(presets_dir.glob("*.bzlook")):
        stem = p.stem.lower().replace(" ", "_").replace("-", "_")
        if stem == norm or stem.endswith("_" + norm) or norm in stem:
            return p
    return None


def _native_bionz_cli() -> Path | None:
    cand = ROOT / "apps/isp-studio/target/release" / ("bionz-cli.exe" if sys.platform == "win32" else "bionz-cli")
    return cand if cand.is_file() else None


def _run_bionz_cli(args: list[str], *, wsl_distro: str = "Ubuntu-24.04") -> None:
    native = _native_bionz_cli()
    if native is not None:
        cmd = [str(native), *args]
    elif sys.platform == "win32":
        cli_wsl = _to_wsl_path(ROOT / "apps/isp-studio/target/release/bionz-cli")
        cmd = [
            "wsl", "-d", wsl_distro, "--", "env",
            "WGPU_BACKEND=vulkan",
            "VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json",
            cli_wsl, *args,
        ]
    else:
        cmd = [str(ROOT / "apps/isp-studio/target/release/bionz-cli"), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"bionz-cli failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")


def _run_bionz_batch(
    cmds: list[list[str]],
    *,
    wsl_distro: str = "Ubuntu-24.04",
    max_workers: int = 4,
) -> None:
    if not cmds:
        return
    if _native_bionz_cli() is not None or sys.platform != "win32":
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as pool:
            futs = [pool.submit(_run_bionz_cli, c, wsl_distro=wsl_distro) for c in cmds]
            for fut in futs:
                fut.result()
        return
    _run_bionz_batch_wsl(cmds, wsl_distro=wsl_distro, max_workers=max_workers)


def _run_bionz_batch_wsl(
    cmds: list[list[str]],
    *,
    wsl_distro: str = "Ubuntu-24.04",
    max_workers: int = 4,
) -> None:
    if not cmds:
        return
    cli_wsl = _to_wsl_path(ROOT / "apps/isp-studio/target/release/bionz-cli")
    lines = [" ".join(shlex.quote(tok) for tok in [cli_wsl, *c]) for c in cmds]
    payload = "\n".join(lines) + "\n"
    bash_cmd = (
        "export WGPU_BACKEND=vulkan VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json; "
        f"xargs -P {max(1, int(max_workers))} -d '\\n' -I {{}} bash -c '{{}}'"
    )
    workers = max(1, int(max_workers))
    batch_timeout = max(120, 45 * ((len(cmds) + workers - 1) // workers))
    try:
        proc = subprocess.run(
            ["wsl", "-d", wsl_distro, "--", "bash", "-lc", bash_cmd],
            input=payload.encode("utf-8"),
            capture_output=True,
            timeout=batch_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"bionz-cli batch timed out after {batch_timeout}s ({len(cmds)} commands)") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"bionz-cli batch failed ({proc.returncode}): {err or out}")


def _build_render_args(
    slot: int,
    look: str,
    arw_path: Path,
    emu_png: Path,
    *,
    target: str,
    mode: str,
    presets_root: Path,
    fmt_path: Any,
) -> list[str] | None:
    render_args = ["render", "--target", target, "--mode", mode, "--output", fmt_path(emu_png)]
    if slot in (0, len(LOOK_SLOTS)):
        any_preset = next(iter(sorted(presets_root.glob("*.bzlook"))), None)
        if any_preset is None:
            raise RuntimeError(f"No .bzlook presets found in {presets_root}")
        render_args += ["--preset", fmt_path(any_preset), "--stock"]
    else:
        preset_path = _find_preset_for_look(presets_root, look)
        if preset_path is None:
            return None
        render_args += ["--preset", fmt_path(preset_path)]
    render_args.append(fmt_path(arw_path))
    return render_args


class BackgroundParityRenderer:
    """Pre-renders Stage 2 reference PNGs in the background as soon as 00_stock.arw lands."""

    def __init__(
        self,
        out_dir: Path,
        *,
        target: str = "a7c_203",
        mode: str = "photo",
        presets_dir: Path | None = None,
        wsl_distro: str = "Ubuntu-24.04",
        max_workers: int = 4,
        cli_runner: Any = None,
    ) -> None:
        self.out_dir = out_dir
        self.target = target
        self.mode = mode
        self.presets_root = presets_dir or (ROOT / "mods/film_sims/presets")
        self.wsl_distro = wsl_distro
        self.max_workers = max(1, int(max_workers))
        self.cli_runner = cli_runner
        self._thread: threading.Thread | None = None
        self._results: dict[int, tuple[Path, Path, str]] = {}
        self._error: Exception | None = None

    def start(self, arw_path: Path) -> None:
        if self._thread is not None or not arw_path.is_file():
            return
        self._thread = threading.Thread(
            target=self._run,
            args=(arw_path,),
            name="filmsim-parity-bg",
            daemon=True,
        )
        self._thread.start()

    def _run(self, arw_path: Path) -> None:
        try:
            parity_dir = self.out_dir / "parity"
            parity_dir.mkdir(parents=True, exist_ok=True)
            use_wsl = sys.platform == "win32" and self.cli_runner is None and _native_bionz_cli() is None
            fmt_path = _to_wsl_path if use_wsl else (lambda x: str(x.resolve()))
            runner = self.cli_runner or (lambda a: _run_bionz_cli(a, wsl_distro=self.wsl_distro))

            # Probe target once on slot 0 so any a7c_203 -> a6400 fallback is shared across all slots.
            used_target = self.target
            slot0_png = parity_dir / "00_stock_emulated.png"
            args0 = _build_render_args(
                0,
                LOOK_SLOTS[0],
                arw_path,
                slot0_png,
                target=used_target,
                mode=self.mode,
                presets_root=self.presets_root,
                fmt_path=fmt_path,
            )
            if args0 is not None:
                try:
                    runner(args0)
                except RuntimeError as exc:
                    if f"no {used_target} table" in str(exc) and used_target != "a6400":
                        used_target = "a6400"
                        runner(["a6400" if a == self.target else a for a in args0])
                    else:
                        raise
                self._results[0] = (arw_path, slot0_png, used_target)

            batch: list[tuple[int, Path, list[str]]] = []
            for slot in range(1, len(LOOK_SLOTS)):
                look = LOOK_SLOTS[slot]
                stem = f"{slot:02d}_{look.lower().replace(' ', '_')}"
                emu_png = parity_dir / f"{stem}_emulated.png"
                r_args = _build_render_args(
                    slot,
                    look,
                    arw_path,
                    emu_png,
                    target=used_target,
                    mode=self.mode,
                    presets_root=self.presets_root,
                    fmt_path=fmt_path,
                )
                if r_args is not None:
                    batch.append((slot, emu_png, r_args))

            if use_wsl and len(batch) > 1:
                _run_bionz_batch([b[2] for b in batch], wsl_distro=self.wsl_distro, max_workers=self.max_workers)
            elif self.cli_runner is None and len(batch) > 1:
                with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                    list(pool.map(runner, [b[2] for b in batch]))
            else:
                for _, _, r_args in batch:
                    runner(r_args)

            for slot, emu_png, _ in batch:
                if emu_png.is_file():
                    self._results[slot] = (arw_path, emu_png, used_target)
        except Exception as exc:
            self._error = exc

    def wait(self, timeout_s: float = 180.0) -> dict[int, tuple[Path, Path, str]]:
        if self._thread is not None:
            self._thread.join(timeout=timeout_s)
            if self._thread.is_alive():
                raise TimeoutError(f"Background parity render still running after {timeout_s:.0f}s")
        if self._error is not None:
            print(f"[parity-bg WARNING] Background render fell back to foreground: {self._error}", flush=True)
            return {}
        return dict(self._results)


def run_bionz_parity(
    run_dir: Path,
    *,
    target: str = "a7c_203",
    mode: str = "photo",
    arw_override: Path | None = None,
    presets_dir: Path | None = None,
    wsl_distro: str = "Ubuntu-24.04",
    cli_runner: Any = None,
    max_workers: int = 4,
    pre_rendered: dict[int, tuple[Path, Path, str]] | None = None,
) -> dict[str, Any]:
    """Stage 2: render captured ARW(s) via bionz-cli and compare against camera JPEGs in ΔE00."""
    presets_root = presets_dir or (ROOT / "mods/film_sims/presets")
    runner = cli_runner or (lambda a: _run_bionz_cli(a, wsl_distro=wsl_distro))
    slots = _discover_slot_files(run_dir)
    if not slots:
        raise ValueError(f"No slot JPEG files found in {run_dir}")

    parity_dir = run_dir / "parity"
    parity_dir.mkdir(parents=True, exist_ok=True)
    use_wsl = sys.platform == "win32" and cli_runner is None and _native_bionz_cli() is None
    fmt_path = _to_wsl_path if use_wsl else (lambda x: str(x.resolve()))
    workers = max(1, int(max_workers))

    jobs: list[dict[str, Any]] = []
    stock_arw = run_dir / "00_stock.arw"
    for slot in sorted(slots):
        cam_jpg = slots[slot]
        look = LOOK_SLOTS[slot] if slot < len(LOOK_SLOTS) else "Stock_Restore"
        stem = cam_jpg.stem
        full_jpg = run_dir / f"{stem}.full.jpg"
        ref_jpg = full_jpg if full_jpg.is_file() else cam_jpg
        slot_arw = run_dir / f"{stem}.arw"
        arw_path = slot_arw if slot_arw.is_file() else (arw_override or (stock_arw if stock_arw.is_file() else None))
        if arw_path is None or not arw_path.is_file():
            continue

        emu_png = parity_dir / f"{stem}_emulated.png"
        receipt_json = parity_dir / f"{stem}_compare.json"
        pre_hit = (pre_rendered or {}).get(slot)
        used_target = target
        need_render = True
        if pre_hit is not None:
            pre_arw, pre_png, pre_target = pre_hit
            if pre_arw.resolve() == arw_path.resolve() and pre_png.is_file():
                emu_png = pre_png
                used_target = pre_target
                need_render = False
        r_args = None
        if need_render:
            r_args = _build_render_args(
                slot,
                look,
                arw_path,
                emu_png,
                target=target,
                mode=mode,
                presets_root=presets_root,
                fmt_path=fmt_path,
            )
            if r_args is None:
                continue
        jobs.append({
            "slot": slot,
            "look": look,
            "stem": stem,
            "ref_jpg": ref_jpg,
            "arw_path": arw_path,
            "emu_png": emu_png,
            "receipt_json": receipt_json,
            "render_args": r_args,
            "used_target": used_target,
        })

    if not jobs:
        raise RuntimeError(f"No matching .ARW inputs found for {run_dir} (pass --arw <file.arw> or capture with --capture-stills)")

    to_render = [j for j in jobs if j["render_args"] is not None]
    if to_render:
        # Probe first render if target != a6400 so fallback to a6400 is discovered once before batching.
        first = to_render[0]
        try:
            runner(first["render_args"])
        except RuntimeError as exc:
            if f"no {target} table" in str(exc) and target != "a6400":
                first["used_target"] = "a6400"
                runner(["a6400" if a == target else a for a in first["render_args"]])
                for j in to_render[1:]:
                    j["used_target"] = "a6400"
                    j["render_args"] = ["a6400" if a == target else a for a in j["render_args"]]
            else:
                raise
        rem = to_render[1:]
        if use_wsl and len(rem) > 1:
            _run_bionz_batch([j["render_args"] for j in rem], wsl_distro=wsl_distro, max_workers=workers)
        elif cli_runner is None and len(rem) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(runner, [j["render_args"] for j in rem]))
        else:
            for j in rem:
                runner(j["render_args"])

    def _prepare_cmp(j: dict[str, Any]) -> list[str]:
        ref_jpg = j["ref_jpg"]
        emu_png = j["emu_png"]
        cmp_ref = ref_jpg
        if emu_png.is_file() and ref_jpg.is_file():
            try:
                with Image.open(ref_jpg) as im_ref, Image.open(emu_png) as im_emu:
                    if im_ref.size != im_emu.size:
                        resized = parity_dir / f"{j['stem']}_ref_resized.png"
                        im_ref.resize(im_emu.size, Image.Resampling.LANCZOS).save(resized)
                        cmp_ref = resized
            except Exception:
                pass
        return ["compare", "--output", fmt_path(j["receipt_json"]), fmt_path(cmp_ref), fmt_path(emu_png)]

    if len(jobs) > 1 and cli_runner is None:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            cmp_cmds = list(pool.map(_prepare_cmp, jobs))
    else:
        cmp_cmds = [_prepare_cmp(j) for j in jobs]

    if use_wsl and len(cmp_cmds) > 1:
        _run_bionz_batch(cmp_cmds, wsl_distro=wsl_distro, max_workers=workers)
    elif cli_runner is None and len(cmp_cmds) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(runner, cmp_cmds))
    else:
        for cmd in cmp_cmds:
            runner(cmd)

    results: list[dict[str, Any]] = []
    for j in jobs:
        rec = json.loads(j["receipt_json"].read_text(encoding="utf-8"))
        metrics_rec = rec.get("metrics", rec)
        results.append({
            "slot": j["slot"],
            "look": j["look"],
            "render_target": j["used_target"],
            "arw": j["arw_path"].name,
            "camera_jpg": j["ref_jpg"].name,
            "emulated_png": j["emu_png"].name,
            "receipt": j["receipt_json"].name,
            "mean_de2000": metrics_rec.get("mean_de2000"),
            "p95_de2000": metrics_rec.get("p95_de2000"),
        })

    mean_vals = [r["mean_de2000"] for r in results if isinstance(r.get("mean_de2000"), (int, float))]
    summary = {
        "target": target,
        "mode": mode,
        "slots_scored": len(results),
        "avg_mean_de2000": round(sum(mean_vals) / len(mean_vals), 3) if mean_vals else None,
        "max_mean_de2000": round(max(mean_vals), 3) if mean_vals else None,
        "slots": results,
    }
    (run_dir / "parity_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def set_picture_profile(
    client: Any,
    settings: Any,
    target_pp: int,
    *,
    timeout_s: float = 3.0,
) -> int:
    """Switch Picture Profile (0=PP Off, 8=PP8) touchlessly via Sony 0x9205 0xD23F.

    Returns the previous Picture Profile value so callers can restore it cleanly.
    """
    _refresh_settings_safe(client, settings)
    props = getattr(settings, "properties", {}) or {}
    desc = props.get(SONY_PROP_PICTURE_PROFILE)
    if desc is None:
        raise RuntimeError("Picture Profile property (0xD23F) not advertised in 0x9209")
    prev_pp = int(desc.get("current", 0))
    if prev_pp == target_pp:
        return prev_pp
    if desc.get("enabled") != 1:
        raise RuntimeError(f"Picture Profile (0xD23F) is not writable in current mode (enabled={desc.get('enabled')})")
    if hasattr(client, "drain_events"):
        try:
            client.drain_events()
        except Exception:
            pass
    rc = -1
    for _pp_att in range(3):
        try:
            rc = client.drv.sendWriteCommand(0x9205, [SONY_PROP_PICTURE_PROFILE], struct.pack("<B", target_pp & 0xFF))
            break
        except Exception:
            if _pp_att == 2:
                raise
            udev = getattr(client, "udev", None)
            drv = getattr(client, "drv", None)
            if udev is not None and drv is not None:
                for attr in ("epIn", "epOut"):
                    val = getattr(drv, attr, None)
                    for ep in (val.values() if isinstance(val, dict) else (val or ())):
                        try:
                            udev.clear_halt(getattr(ep, "bEndpointAddress", ep))
                        except Exception:
                            pass
            time.sleep(0.25)
            _refresh_settings_safe(client, settings)
            if getattr(settings, "properties", {}).get(SONY_PROP_PICTURE_PROFILE, {}).get("current") == target_pp:
                time.sleep(0.5)
                return prev_pp
    if rc != 0x2001:
        raise RuntimeError(f"Camera rejected 0x9205 Picture Profile={target_pp}: rc=0x{rc:04x}")
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(0.25)
        _refresh_settings_safe(client, settings)
        cur = getattr(settings, "properties", {}).get(SONY_PROP_PICTURE_PROFILE, {}).get("current")
        if cur == target_pp:
            time.sleep(0.5)  # let Sony ISP pipeline reconfigure S-Log3 / STD
            return prev_pp
    cur = getattr(settings, "properties", {}).get(SONY_PROP_PICTURE_PROFILE, {}).get("current")
    raise RuntimeError(f"Picture Profile (0xD23F) stayed at {cur} after requesting {target_pp} (dismiss any on-camera dialog/menu)")

def _set_prop_with_readback(
    client: Any,
    settings: Any,
    code: int,
    target_val: int,
    *,
    timeout_s: float = 2.0,
    allow_step: bool = False,
) -> bool:
    props = getattr(settings, "properties", {}) or {}
    desc = props.get(code)
    if desc is None or desc.get("enabled") != 1:
        return False
    cur = desc.get("current")
    if cur == target_val:
        return True
    dtype = int(desc.get("datatype", 4))
    try:
        rc = client.drv.sendWriteCommand(0x9205, [code], _pack_prop_value(dtype, target_val))
    except Exception:
        rc = -1
    if rc == 0x2001:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if hasattr(settings, "refresh"):
                settings.refresh()
            cur = getattr(settings, "properties", {}).get(code, {}).get("current")
            if cur == target_val:
                return True
            time.sleep(0.08 if timeout_s <= 0.6 else 0.15)
    if allow_step:
        values = list(desc.get("values") or [])
        cur = getattr(settings, "properties", {}).get(code, {}).get("current")
        if cur in values and target_val in values:
            for _ in range(len(values)):
                if cur == target_val:
                    return True
                direction = 1 if values.index(target_val) > values.index(cur) else -1
                try:
                    rc_s = client.drv.sendWriteCommand(0x9207, [code], struct.pack("<b", direction))
                except Exception:
                    break
                if rc_s != 0x2001:
                    break
                time.sleep(0.08)
                if hasattr(settings, "refresh"):
                    settings.refresh()
                nxt = getattr(settings, "properties", {}).get(code, {}).get("current")
                if nxt == cur:
                    break
                cur = nxt
            return cur == target_val
    return False


def auto_lock_camera_controls(
    client: Any,
    settings: Any,
    *,
    target_iso: int | None = None,
    lock_wb: bool = True,
) -> dict[str, Any]:
    """Lock Auto ISO, Auto WB, and FocusMode (to MF) before sweeping, saving originals."""
    state: dict[str, Any] = {"originals": {}, "applied": {}, "warnings": []}
    if settings is None:
        return state
    if not getattr(settings, "properties", None) and hasattr(settings, "refresh"):
        settings.refresh()
    props = getattr(settings, "properties", {}) or {}

    # 1. ISO (0xD21E)
    iso_desc = props.get(SONY_PROP_ISO)
    if iso_desc and iso_desc.get("current") == 0xFFFFFF and iso_desc.get("enabled") == 1:
        values = [int(v) for v in (iso_desc.get("values") or []) if int(v) != 0xFFFFFF and int(v) > 0]
        chosen = None
        if target_iso is not None and (not values or target_iso in values):
            chosen = target_iso
        elif values:
            all_vals = [int(v) for v in (iso_desc.get("values") or [])]
            if 400 in values and (iso_desc.get("access", 0) != 0 or (0xFFFFFF in all_vals and abs(all_vals.index(400) - all_vals.index(0xFFFFFF)) <= 8)):
                chosen = 400
            else:
                chosen = next((v for v in values if v >= 200), values[0])
        if chosen is not None and values:
            ok = False
            try:
                if hasattr(settings, "apply"):
                    settings.apply("iso", chosen)
                    ok = True
                else:
                    ok = _set_prop_with_readback(client, settings, SONY_PROP_ISO, chosen, timeout_s=2.0, allow_step=True)
            except Exception as exc:
                state["warnings"].append(f"Auto-lock ISO -> {chosen} failed: {exc}")
            if ok:
                state["originals"]["iso"] = 0xFFFFFF
                state["applied"]["iso"] = chosen
                print(f"[auto-lock] ISO: Auto -> {chosen}", flush=True)
        elif not values:
            # Some Sony bodies (e.g. ILCE-7C) advertise 0xD21E with form=0 (empty values[]) and step via 0x9207.
            cur_iso = 0xFFFFFF
            steps_taken = 0
            for step_dir in (1, -1):
                if cur_iso != 0xFFFFFF:
                    break
                want_iso = target_iso or 800
                for _ in range(16):
                    try:
                        rc_i = client.drv.sendWriteCommand(0x9207, [SONY_PROP_ISO], struct.pack("<b", step_dir))
                    except Exception:
                        break
                    if rc_i != 0x2001:
                        break
                    nxt_iso = cur_iso
                    step_dl = time.monotonic() + 1.0
                    while time.monotonic() < step_dl:
                        time.sleep(0.12)
                        if hasattr(settings, "refresh"):
                            settings.refresh()
                        cand_iso = getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("current")
                        if cand_iso is not None and cand_iso != cur_iso:
                            nxt_iso = cand_iso
                            break
                    if nxt_iso is None or nxt_iso == cur_iso:
                        break
                    cur_iso = int(nxt_iso)
                    steps_taken += step_dir
                    if cur_iso != 0xFFFFFF and cur_iso >= want_iso:
                        break
                if cur_iso != 0xFFFFFF:
                    break
            if cur_iso != 0xFFFFFF:
                state["originals"]["iso"] = 0xFFFFFF
                state["iso_steps"] = steps_taken
                state["applied"]["iso"] = cur_iso
                print(f"[auto-lock] ISO: Auto -> {cur_iso} (via {steps_taken:+d} step(s))", flush=True)
            else:
                state["warnings"].append("Auto-lock ISO: 0xD21E stayed Auto after 0x9207 stepping")

    # 2. White Balance (0x5005)
    wb_desc = props.get(SONY_PROP_WB)
    if lock_wb and wb_desc and wb_desc.get("current") == 2 and wb_desc.get("enabled") == 1:
        wb_vals = [int(v) for v in (wb_desc.get("values") or [])]
        target_wb = 4 if (not wb_vals or 4 in wb_vals) else next((v for v in wb_vals if v != 2), None)
        if target_wb is not None:
            if _set_prop_with_readback(client, settings, SONY_PROP_WB, target_wb, timeout_s=2.0):
                state["originals"]["wb"] = 2
                state["applied"]["wb"] = target_wb
                print(f"[auto-lock] White Balance: Auto (2) -> {target_wb}", flush=True)
            else:
                # Record original WB anyway so restore_camera_controls() still restores Auto WB (2)
                # if the camera accepted 0x9205 asynchronously after readback timed out.
                state["originals"]["wb"] = 2
                state["warnings"].append(f"Auto-lock WB -> {target_wb} did not confirm on readback")

    # 3. FocusMode (0x500A) -> MF (1)
    fm_desc = props.get(SONY_PROP_FOCUS_MODE)
    if fm_desc and fm_desc.get("current") != 1 and fm_desc.get("enabled") == 1:
        orig_fm = int(fm_desc["current"])
        fm_vals = [int(v) for v in (fm_desc.get("values") or [])]
        if not fm_vals or 1 in fm_vals:
            if _set_prop_with_readback(client, settings, SONY_PROP_FOCUS_MODE, 1, timeout_s=0.6, allow_step=True):
                state["originals"]["focus_mode"] = orig_fm
                state["applied"]["focus_mode"] = 1
                print(f"[auto-lock] FocusMode: 0x{orig_fm:x} -> MF (1)", flush=True)
            else:
                state["warnings"].append(f"Auto-lock FocusMode -> MF (1) stayed at 0x{orig_fm:x} (body AF switch/readback ignored)")

    return state


def restore_camera_controls(
    client: Any,
    settings: Any,
    lock_state: dict[str, Any] | None,
) -> list[str]:
    """Restore exact camera settings snapshotted by auto_lock_camera_controls()."""
    warnings: list[str] = []
    if not lock_state or settings is None:
        return warnings
    orig = lock_state.get("originals") or {}
    if "focus_mode" in orig:
        try:
            _set_prop_with_readback(client, settings, SONY_PROP_FOCUS_MODE, int(orig["focus_mode"]), timeout_s=1.0, allow_step=True)
        except Exception as exc:
            warnings.append(f"Restore FocusMode failed: {exc}")
    if "wb" in orig:
        try:
            _set_prop_with_readback(client, settings, SONY_PROP_WB, int(orig["wb"]), timeout_s=2.0)
        except Exception as exc:
            warnings.append(f"Restore WB failed: {exc}")
    if "iso" in orig:
        try:
            iso_steps = lock_state.get("iso_steps")
            if iso_steps:
                back_dir = -1 if iso_steps > 0 else 1
                for _ in range(abs(int(iso_steps)) + 2):
                    if hasattr(settings, "refresh"):
                        settings.refresh()
                    if getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("current") == 0xFFFFFF:
                        break
                    before_r = getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("current")
                    rc_r = client.drv.sendWriteCommand(0x9207, [SONY_PROP_ISO], struct.pack("<b", back_dir))
                    if rc_r != 0x2001:
                        break
                    r_dl = time.monotonic() + 1.0
                    while time.monotonic() < r_dl:
                        time.sleep(0.12)
                        if hasattr(settings, "refresh"):
                            settings.refresh()
                        if getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("current") != before_r:
                            break
            elif hasattr(settings, "apply") and (getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("values")):
                settings.apply("iso", int(orig["iso"]))
            elif getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("values"):
                _set_prop_with_readback(client, settings, SONY_PROP_ISO, int(orig["iso"]), timeout_s=2.0, allow_step=True)
            else:
                _step_prop_to_target(
                    client, settings, SONY_PROP_ISO, int(orig["iso"]),
                    key_fn=lambda v: 0.0 if v == 0xFFFFFF else float(v), max_steps=32,
                )
        except Exception as exc:
            warnings.append(f"Restore ISO failed: {exc}")
    if "color_temp" in orig:
        try:
            _set_prop_with_readback(client, settings, SONY_PROP_COLOR_TEMP, int(orig["color_temp"]), timeout_s=1.5)
        except Exception as exc:
            warnings.append(f"Restore ColorTemp failed: {exc}")
    if "shutter" in orig:
        try:
            _step_prop_to_target(
                client, settings, SONY_PROP_SHUTTER, int(orig["shutter"]),
                key_fn=shutter_to_seconds, max_steps=32,
            )
        except Exception as exc:
            warnings.append(f"Restore Shutter failed: {exc}")
    if "fnumber" in orig:
        try:
            _step_prop_to_target(
                client, settings, SONY_PROP_FNUMBER, int(orig["fnumber"]),
                key_fn=float, max_steps=32,
            )
        except Exception as exc:
            warnings.append(f"Restore F-Number failed: {exc}")
    return warnings


def shutter_to_seconds(raw: int) -> float:
    """Decode Sony PTP 0xD20D shutter speed ((num << 16) | den) to seconds."""
    num = (int(raw) >> 16) & 0xFFFF
    den = int(raw) & 0xFFFF
    if den == 0:
        return float(num)
    return float(num) / float(den)


def parse_shutter_spec(spec: str) -> int:
    """Parse shutter spec ('1/50', '0.5', '2', '0x10032') into Sony 0xD20D UINT32."""
    s = spec.strip().lower().rstrip("s").strip()
    if s.startswith("0x"):
        return int(s, 16)
    if "/" in s:
        a, b = s.split("/", 1)
        num, den = int(a.strip()), int(b.strip())
        if num <= 0 or den <= 0:
            raise ValueError(f"Invalid shutter fraction: {spec!r}")
        return ((num & 0xFFFF) << 16) | (den & 0xFFFF)
    val = float(s)
    if val <= 0:
        raise ValueError(f"Shutter speed must be positive: {spec!r}")
    if val >= 1.0:
        num = int(round(val * 10))
        if num % 10 == 0:
            return ((num // 10) << 16) | 1
        return (num << 16) | 10
    den = max(1, int(round(1.0 / val)))
    return (1 << 16) | (den & 0xFFFF)


def parse_fnumber_spec(spec: str) -> int:
    """Parse aperture spec ('4.0', 'f/2.8', 'F1.8') into Sony 0x5007 UINT16 (f * 100)."""
    s = spec.strip().lower()
    if s.startswith("f/"):
        s = s[2:]
    elif s.startswith("f"):
        s = s[1:]
    val = float(s.strip())
    if val <= 0 or val > 64.0:
        raise ValueError(f"Invalid F-number: {spec!r}")
    return int(round(val * 100.0))


def parse_wb_spec(spec: str) -> tuple[int, int | None]:
    """Parse WB spec ('auto', 'daylight', 'cloudy', '5500K', '0x8012') -> (wb_code, kelvin)."""
    s = spec.strip().lower()
    named = {
        "auto": 2,
        "awb": 2,
        "daylight": 4,
        "fluorescent": 3,
        "cloudy": 6,
        "incandescent": 0x8010,
        "tungsten": 0x8010,
        "shade": 0x8011,
        "flash": 7,
    }
    if s in named:
        return named[s], None
    if s.endswith("k") and s[:-1].isdigit():
        kelvin = int(s[:-1])
        if not (2500 <= kelvin <= 9900):
            raise ValueError(f"Color temperature out of range (2500K..9900K): {spec!r}")
        return SONY_WB_COLOR_TEMP, kelvin
    code = int(s, 0)
    return code, None


def snapshot_camera_profile(settings: Any) -> dict[str, int]:
    """Snapshot current writable exposure/WB/focus properties from SonySettings."""
    out: dict[str, int] = {}
    if settings is None:
        return out
    if not getattr(settings, "properties", None) and hasattr(settings, "refresh"):
        settings.refresh()
    props = getattr(settings, "properties", {}) or {}
    iso_v = props.get(SONY_PROP_ISO, {}).get("current")
    if isinstance(iso_v, int) and iso_v > 0 and iso_v != 0xFFFFFF:
        out["iso"] = iso_v
    fn_v = props.get(SONY_PROP_FNUMBER, {}).get("current")
    if isinstance(fn_v, int) and fn_v > 0:
        out["fnumber"] = fn_v
    sh_v = props.get(SONY_PROP_SHUTTER, {}).get("current")
    if isinstance(sh_v, int) and sh_v > 0:
        out["shutter"] = sh_v
    wb_v = props.get(SONY_PROP_WB, {}).get("current")
    if isinstance(wb_v, int):
        out["wb"] = wb_v
        if wb_v == SONY_WB_COLOR_TEMP:
            ct_v = props.get(SONY_PROP_COLOR_TEMP, {}).get("current")
            if isinstance(ct_v, int) and 2500 <= ct_v <= 9900:
                out["color_temp"] = ct_v
    fm_v = props.get(SONY_PROP_FOCUS_MODE, {}).get("current")
    if isinstance(fm_v, int):
        out["focus_mode"] = fm_v
    return out


def _step_prop_once(
    client: Any,
    settings: Any,
    code: int,
    step_dir: int,
    *,
    wait_s: float = 1.2,
    session_box: list[Any] | None = None,
) -> int | None:
    c = session_box[0] if session_box else client
    st = session_box[1] if session_box else settings
    before = getattr(st, "properties", {}).get(code, {}).get("current")

    def _reopen_if_possible() -> bool:
        nonlocal c, st
        if session_box and len(session_box) >= 3 and callable(session_box[2]):
            c, st = session_box[2](c)
            session_box[0], session_box[1] = c, st
            return True
        return False

    for att in range(2):
        try:
            rc = c.drv.sendWriteCommand(0x9207, [code], struct.pack("<b", step_dir))
            break
        except Exception:
            if att == 0 and _reopen_if_possible():
                continue
            return before
    if rc != 0x2001:
        return before
    dl = time.monotonic() + wait_s
    while time.monotonic() < dl:
        time.sleep(0.10)
        try:
            if hasattr(st, "refresh"):
                st.refresh()
        except Exception:
            if not _reopen_if_possible():
                break
        cur = getattr(st, "properties", {}).get(code, {}).get("current")
        if cur is not None and cur != before:
            return int(cur)
    cur = getattr(st, "properties", {}).get(code, {}).get("current")
    return int(cur) if isinstance(cur, int) else before


def _step_prop_to_target(
    client: Any,
    settings: Any,
    code: int,
    target_val: int,
    *,
    key_fn: Any = float,
    max_steps: int = 32,
    session_box: list[Any] | None = None,
) -> tuple[int | None, int]:
    """Step a Sony 0x9207 property toward target_val (self-calibrating direction, form=0 safe)."""
    st = session_box[1] if session_box else settings
    if st is None:
        return None, 0
    try:
        if hasattr(st, "refresh"):
            st.refresh()
    except Exception:
        if session_box and len(session_box) >= 3 and callable(session_box[2]):
            c_new, st_new = session_box[2](session_box[0])
            session_box[0], session_box[1] = c_new, st_new
            st = st_new
    desc = (getattr(st, "properties", {}) or {}).get(code)
    if not desc or desc.get("enabled") != 1:
        return desc.get("current") if desc else None, 0
    cur = desc.get("current")
    if not isinstance(cur, int) or cur == target_val:
        return cur, 0

    tgt_k = float(key_fn(target_val))
    cur_k = float(key_fn(cur))
    best_dist = abs(cur_k - tgt_k)
    if best_dist < 1e-6:
        return cur, 0

    # Use known Sony 0x9207 step polarity when available (avoids extra USB probe calls):
    # ISO (0xD21E) & F-Number (0x5007): +1 increases value; Shutter (0xD20D): -1 increases seconds (slower).
    net_steps = 0
    if code in (SONY_PROP_ISO, SONY_PROP_FNUMBER):
        step_dir = 1 if tgt_k > cur_k else -1
    elif code == SONY_PROP_SHUTTER:
        step_dir = -1 if tgt_k > cur_k else 1
    else:
        nxt = _step_prop_once(client, settings, code, 1, session_box=session_box)
        if nxt is not None and nxt != cur:
            net_steps += 1
            nxt_dist = abs(float(key_fn(nxt)) - tgt_k)
            if nxt == target_val or nxt_dist < 1e-6:
                return nxt, net_steps
            step_dir = 1 if nxt_dist < best_dist else -1
            cur = nxt
            best_dist = min(best_dist, nxt_dist)
        else:
            step_dir = -1

    for _ in range(max_steps):
        nxt = _step_prop_once(client, settings, code, step_dir, session_box=session_box)
        if nxt is None or nxt == cur:
            break
        net_steps += step_dir
        nxt_dist = abs(float(key_fn(nxt)) - tgt_k)
        if nxt == target_val or nxt_dist < 1e-6:
            return nxt, net_steps
        if nxt_dist > best_dist and abs(net_steps) > 1:
            # Overshot by one step: step back once to stay on the closest supported value.
            back = _step_prop_once(client, settings, code, -step_dir, session_box=session_box)
            if back is not None and back != nxt:
                net_steps -= step_dir
                cur = back
            break
        cur = nxt
        best_dist = nxt_dist
    return cur, net_steps


def apply_camera_profile(
    client: Any,
    settings: Any,
    profile: dict[str, int],
    *,
    timeout_s: float = 2.0,
    session_box: list[Any] | None = None,
) -> dict[str, Any]:
    """Apply explicit exposure/WB/focus profile over USB, saving originals for restore."""
    state: dict[str, Any] = {"originals": {}, "applied": {}, "warnings": []}
    if not profile or settings is None:
        return state
    def _cur_cs() -> tuple[Any, Any]:
        return (session_box[0], session_box[1]) if session_box else (client, settings)
    c, st = _cur_cs()
    _refresh_settings_safe(c, st)
    props = getattr(st, "properties", {}) or {}

    if "iso" in profile and profile["iso"] is not None:
        iso_desc = props.get(SONY_PROP_ISO)
        want_iso = int(profile["iso"])
        if iso_desc and iso_desc.get("enabled") == 1 and iso_desc.get("current") != want_iso:
            orig_iso = int(iso_desc["current"])
            final_iso, _ = _step_prop_to_target(
                c, st, SONY_PROP_ISO, want_iso,
                key_fn=lambda v: 0.0 if v == 0xFFFFFF else float(v), max_steps=32, session_box=session_box,
            )
            c, st = _cur_cs()
            if final_iso is not None and final_iso != orig_iso:
                state["originals"]["iso"] = orig_iso
                state["applied"]["iso"] = final_iso
                print(f"[sync] ISO: {orig_iso} -> {final_iso} (target {want_iso})", flush=True)
            else:
                state["warnings"].append(f"Sync ISO -> {want_iso} stayed at {orig_iso}")

    if "fnumber" in profile and profile["fnumber"] is not None:
        c, st = _cur_cs()
        fn_desc = (getattr(st, "properties", {}) or {}).get(SONY_PROP_FNUMBER)
        want_fn = int(profile["fnumber"])
        if fn_desc and fn_desc.get("enabled") == 1 and fn_desc.get("current") != want_fn:
            orig_fn = int(fn_desc["current"])
            final_fn, _ = _step_prop_to_target(
                c, st, SONY_PROP_FNUMBER, want_fn, key_fn=float, max_steps=32, session_box=session_box,
            )
            c, st = _cur_cs()
            if final_fn is not None and final_fn != orig_fn:
                state["originals"]["fnumber"] = orig_fn
                state["applied"]["fnumber"] = final_fn
                print(f"[sync] F-Number: f/{orig_fn/100:.1f} -> f/{final_fn/100:.1f}", flush=True)
            else:
                state["warnings"].append(f"Sync F-Number -> f/{want_fn/100:.1f} stayed at f/{orig_fn/100:.1f}")

    if "shutter" in profile and profile["shutter"] is not None:
        c, st = _cur_cs()
        sh_desc = (getattr(st, "properties", {}) or {}).get(SONY_PROP_SHUTTER)
        want_sh = int(profile["shutter"])
        if sh_desc and sh_desc.get("enabled") == 1 and sh_desc.get("current") != want_sh:
            orig_sh = int(sh_desc["current"])
            final_sh, _ = _step_prop_to_target(
                c, st, SONY_PROP_SHUTTER, want_sh,
                key_fn=shutter_to_seconds, max_steps=32, session_box=session_box,
            )
            c, st = _cur_cs()
            if final_sh is not None and final_sh != orig_sh:
                state["originals"]["shutter"] = orig_sh
                state["applied"]["shutter"] = final_sh
                print(
                    f"[sync] Shutter: {shutter_to_seconds(orig_sh):.4g}s -> {shutter_to_seconds(final_sh):.4g}s",
                    flush=True,
                )
            else:
                state["warnings"].append(f"Sync Shutter -> 0x{want_sh:x} stayed at 0x{orig_sh:x}")

    if "wb" in profile and profile["wb"] is not None:
        wb_desc = (getattr(settings, "properties", {}) or {}).get(SONY_PROP_WB)
        want_wb = int(profile["wb"])
        if wb_desc and wb_desc.get("enabled") == 1 and wb_desc.get("current") != want_wb:
            orig_wb = int(wb_desc["current"])
            ok = _set_prop_with_readback(client, settings, SONY_PROP_WB, want_wb, timeout_s=timeout_s)
            state["originals"]["wb"] = orig_wb
            if ok:
                state["applied"]["wb"] = want_wb
                print(f"[sync] White Balance: {orig_wb} -> {want_wb}", flush=True)
            else:
                state["warnings"].append(f"Sync WB -> {want_wb} did not confirm on readback")

    if "color_temp" in profile and profile["color_temp"] is not None:
        if hasattr(settings, "refresh"):
            settings.refresh()
        ct_desc = (getattr(settings, "properties", {}) or {}).get(SONY_PROP_COLOR_TEMP)
        want_ct = int(profile["color_temp"])
        if ct_desc and ct_desc.get("enabled") == 1 and ct_desc.get("current") != want_ct:
            orig_ct = int(ct_desc["current"])
            if _set_prop_with_readback(client, settings, SONY_PROP_COLOR_TEMP, want_ct, timeout_s=timeout_s):
                state["originals"]["color_temp"] = orig_ct
                state["applied"]["color_temp"] = want_ct
                print(f"[sync] ColorTemp: {orig_ct}K -> {want_ct}K", flush=True)
            else:
                state["warnings"].append(f"Sync ColorTemp -> {want_ct}K did not confirm on readback")

    if "focus_mode" in profile and profile["focus_mode"] is not None:
        fm_desc = (getattr(settings, "properties", {}) or {}).get(SONY_PROP_FOCUS_MODE)
        want_fm = int(profile["focus_mode"])
        if fm_desc and fm_desc.get("enabled") == 1 and fm_desc.get("current") != want_fm:
            orig_fm = int(fm_desc["current"])
            if _set_prop_with_readback(client, settings, SONY_PROP_FOCUS_MODE, want_fm, timeout_s=0.6, allow_step=True):
                state["originals"]["focus_mode"] = orig_fm
                state["applied"]["focus_mode"] = want_fm
                print(f"[sync] FocusMode: 0x{orig_fm:x} -> 0x{want_fm:x}", flush=True)
            else:
                state["warnings"].append(f"Sync FocusMode -> 0x{want_fm:x} stayed at 0x{orig_fm:x}")

    return state


def auto_expose_liveview(
    client: Any,
    settings: Any,
    *,
    target_luma: float = 42.0,
    luma_tol: float = 8.0,
    min_iso: int = 800,
    max_steps: int = 16,
    settle_s: float = 0.35,
) -> dict[str, int]:
    """Adjust Shutter (and ISO >= min_iso if needed) over USB until Stock live-view L* is in range."""
    _refresh_settings_safe(client, settings)
    props = getattr(settings, "properties", {}) or {}
    cur_iso = props.get(SONY_PROP_ISO, {}).get("current")
    if isinstance(cur_iso, int) and (cur_iso == 0xFFFFFF or cur_iso < min_iso):
        _step_prop_to_target(
            client, settings, SONY_PROP_ISO, min_iso,
            key_fn=lambda v: 0.0 if v == 0xFFFFFF else float(v), max_steps=16,
        )
        if settle_s > 0:
            time.sleep(settle_s)

    try:
        _pulse_ctrl(client, PTP_CTRL_S1, two_phase=True)
        if settle_s > 0:
            time.sleep(0.30)
    except Exception:
        pass
    _, _, _, jpg = _grab_live_frame(client)
    luma, _ = _quick_jpeg_stats(jpg)
    if abs(luma - target_luma) <= luma_tol:
        print(f"[auto-expose] L*={luma:.1f} already within {target_luma:.0f}±{luma_tol:.0f}", flush=True)
        return snapshot_camera_profile(settings)

    # Determine shutter direction from exact shutter_to_seconds() physics (not noisy liveview L*).
    prev_sh = getattr(settings, "properties", {}).get(SONY_PROP_SHUTTER, {}).get("current")
    nxt_sh = _step_prop_once(client, settings, SONY_PROP_SHUTTER, -1)
    if isinstance(prev_sh, int) and isinstance(nxt_sh, int) and nxt_sh != prev_sh:
        brighter_dir = -1 if shutter_to_seconds(nxt_sh) > shutter_to_seconds(prev_sh) else 1
    else:
        nxt_sh2 = _step_prop_once(client, settings, SONY_PROP_SHUTTER, 1)
        if isinstance(prev_sh, int) and isinstance(nxt_sh2, int) and nxt_sh2 != prev_sh:
            brighter_dir = 1 if shutter_to_seconds(nxt_sh2) > shutter_to_seconds(prev_sh) else -1
        else:
            brighter_dir = -1

    if settle_s > 0:
        time.sleep(settle_s)
    _, _, _, jpg = _grab_live_frame(client)
    luma, _ = _quick_jpeg_stats(jpg)

    for _ in range(max_steps):
        if abs(luma - target_luma) <= luma_tol:
            break
        want_brighter = luma < target_luma
        step_dir = brighter_dir if want_brighter else -brighter_dir
        before_sh = getattr(settings, "properties", {}).get(SONY_PROP_SHUTTER, {}).get("current")
        # Keep shutter <= 1/30 s so Movie 24p/30p can match the exact same shutter speed.
        at_movie_floor = want_brighter and isinstance(before_sh, int) and shutter_to_seconds(before_sh) >= (1.0 / 30.5)
        moved = False
        if not at_movie_floor:
            after_sh = _step_prop_once(client, settings, SONY_PROP_SHUTTER, step_dir)
            moved = (after_sh != before_sh)
        if not moved:
            # Shutter hit its limit or 1/30s Movie floor; step ISO instead (respecting min_iso).
            before_iso = getattr(settings, "properties", {}).get(SONY_PROP_ISO, {}).get("current")
            if not want_brighter and isinstance(before_iso, int) and before_iso <= min_iso:
                break
            after_iso = _step_prop_once(client, settings, SONY_PROP_ISO, 1 if want_brighter else -1)
            if after_iso == before_iso:
                break
        if settle_s > 0:
            time.sleep(settle_s)
        _, _, _, jpg_n = _grab_live_frame(client)
        luma, _ = _quick_jpeg_stats(jpg_n)

    prof = snapshot_camera_profile(settings)
    sh_s = f"{shutter_to_seconds(prof['shutter']):.4g}s" if "shutter" in prof else "?"
    print(f"[auto-expose] Converged L*={luma:.1f} -> ISO={prof.get('iso')} Shutter={sh_s} F={prof.get('fnumber')}", flush=True)
    return prof


def set_compression_jpeg_only(
    client: Any,
    settings: Any,
    *,
    timeout_s: float = 2.5,
) -> int | None:
    """Switch 0x5004 CompressionSetting from RAW+JPEG to pure JPEG after slot 0, fail-closed."""
    if settings is None:
        return None
    if hasattr(settings, "refresh"):
        settings.refresh()
    desc = getattr(settings, "properties", {}).get(SONY_PROP_COMPRESSION)
    if desc is None or desc.get("enabled") != 1:
        return None
    cur = int(desc.get("current", 0))
    if cur in (2, 3, 4):
        return None
    values = [int(v) for v in (desc.get("values") or [])]
    target = next((cand for cand in (3, 4, 2) if cand in values), None)
    if target is None:
        return None
    if _set_prop_with_readback(client, settings, SONY_PROP_COMPRESSION, target, timeout_s=timeout_s):
        print(f"[still] Compression (0x5004): 0x{cur:x} -> {target} (JPEG-only for remaining sentinels)", flush=True)
        return cur
    return None


def restore_compression_setting(
    client: Any,
    settings: Any,
    prev_val: int,
    *,
    timeout_s: float = 2.5,
) -> bool:
    """Restore 0x5004 CompressionSetting back to its original value."""
    if settings is None:
        return False
    return _set_prop_with_readback(client, settings, SONY_PROP_COMPRESSION, int(prev_val), timeout_s=timeout_s)


DEFAULT_SENTINEL_SLOTS = (0, 1, 3, 12)  # Stock, Acros, Classic Chrome, Velvia


def parse_still_slots(spec: str | None) -> set[int]:
    """Parse --still-slots spec: 'sentinel' (0,1,3,12), 'stock' (0), 'all' (0..13), or CSV indices."""
    if not spec or spec.strip().lower() == "sentinel":
        return set(DEFAULT_SENTINEL_SLOTS)
    low = spec.strip().lower()
    if low == "stock":
        return {0}
    if low == "all":
        return set(range(len(LOOK_SLOTS)))
    out: set[int] = set()
    for part in low.split(","):
        part = part.strip()
        if not part:
            continue
        idx = int(part)
        if 0 <= idx < len(LOOK_SLOTS):
            out.add(idx)
        else:
            raise ValueError(f"Still slot {idx} out of range 0..{len(LOOK_SLOTS)-1}")
    return out


def run_lockstep_capture(
    out_dir: Path,
    *,
    mode: str = "stills",
    settle_s: float | None = None,
    trigger: str = "auto",
    allow_auto_iso: bool = False,
    auto_lock: bool = True,
    lock_wb: bool | None = None,
    target_profile: dict[str, int] | None = None,
    auto_expose: bool = False,
    wake_s1: bool = True,
    switch_jpeg_after_slot0: bool = True,
    capture_stills: bool = False,
    still_slots: set[int] | None = None,
    target_pp: int | None = None,
    target: str = "a7c_203",
    parity_bg_target: str | None = None,
    parity_out: dict[int, tuple[Path, Path, str]] | None = None,
    cli_runner: Any = None,
    backend: str = "auto",
    device_index: int = 0,
    device_id: str | None = None,
    wait_pnp_s: float = 30.0,
    client_override: Any = None,
    settings_override: Any = None,
) -> Path:
    """Capture 15 frames in deterministic PC Remote lockstep (zero Mass Storage switches)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    owns_client = client_override is None
    if owns_client:
        if wait_pnp_s > 0 and not wait_for_pc_remote_pnp(timeout_s=wait_pnp_s, target=target):
            raise RuntimeError(f"Sony PC Remote ({target}) did not reach Status=OK in USB enumeration.")
        from tools.research.ptp_cli import _close_ptp, collect_status
        client, settings = _reopen_ptp_no_close(None, device_index=device_index, device_id=device_id, backend=backend, target=target)
    else:
        client = client_override
        settings = settings_override
        collect_status = None

    armed_scheme: str | None = None
    lock_state: dict[str, Any] | None = None
    prev_compression: int | None = None
    bg_renderer: BackgroundParityRenderer | None = None
    try:
        props: dict[int, dict[str, Any]] = {}
        status: dict[str, Any] = {}
        if settings is not None:
            if not getattr(settings, "properties", None) and hasattr(settings, "refresh"):
                settings.refresh()
            props = getattr(settings, "properties", {}) or {}
            if mode == "auto":
                dial = classify_exposure_dial(props.get(SONY_PROP_EXPOSURE_MODE, {}).get("current"))
                if dial == "movie":
                    pp_cur = props.get(SONY_PROP_PICTURE_PROFILE, {}).get("current")
                    mode = "movie-pp8" if pp_cur == 8 else "movie-ppoff"
                else:
                    mode = "stills"
                print(f"[auto-mode] Resolved mode -> {mode}", flush=True)
            if target_profile:
                sb_sync = (
                    [client, settings, lambda c: _reopen_ptp_no_close(c, device_index=device_index, device_id=device_id, backend=backend, target=target)]
                    if owns_client else None
                )
                sync_state = apply_camera_profile(client, settings, target_profile, session_box=sb_sync)
                if sb_sync is not None:
                    client, settings = sb_sync[0], sb_sync[1]
                for w in sync_state.get("warnings", []):
                    print(f"[sync WARNING] {w}", flush=True)
                lock_state = sync_state
                props = getattr(settings, "properties", {}) or {}
            if auto_expose:
                auto_expose_liveview(client, settings, min_iso=800)
                props = getattr(settings, "properties", {}) or {}
            if auto_lock:
                wb_already_synced = bool(target_profile and "wb" in target_profile)
                eff_lock_wb = False if wb_already_synced else ((mode != "movie-pp8") if lock_wb is None else bool(lock_wb))
                try:
                    al_state = auto_lock_camera_controls(client, settings, lock_wb=eff_lock_wb)
                except Exception:
                    if not owns_client:
                        raise
                    client, settings = _reopen_ptp_no_close(
                        client, device_index=device_index, device_id=device_id, backend=backend, target=target
                    )
                    al_state = auto_lock_camera_controls(client, settings, lock_wb=eff_lock_wb)
                for w in al_state.get("warnings", []):
                    print(f"[auto-lock WARNING] {w}", flush=True)
                if lock_state is None:
                    lock_state = al_state
                else:
                    for k, v in al_state.get("originals", {}).items():
                        lock_state["originals"].setdefault(k, v)
                    lock_state["applied"].update(al_state.get("applied", {}))
                    if "iso_steps" in al_state and "iso_steps" not in lock_state:
                        lock_state["iso_steps"] = al_state["iso_steps"]
                props = getattr(settings, "properties", {}) or {}
            if collect_status is not None:
                status = collect_status(settings)
        elif mode == "auto":
            mode = "stills"

        eff_settle_s = default_settle_s(mode) if settle_s is None else float(settle_s)
        pf = preflight_camera_check(props, allow_auto_iso=allow_auto_iso, expected_mode=mode)
        for w in pf["warnings"]:
            print(f"[preflight WARNING] {w}")
        if not pf["ok"]:
            raise RuntimeError("Pre-flight check failed: " + "; ".join(pf["errors"]))
        if target_pp is not None:
            if SONY_PROP_PICTURE_PROFILE in props:
                prev_pp = set_picture_profile(client, settings, target_pp)
                print(f"[pp] Picture Profile: {prev_pp} -> {target_pp}", flush=True)
            elif target_pp != 0:
                raise RuntimeError("Picture Profile property (0xD23F) not advertised in 0x9209")
            else:
                print("[pp] 0xD23F not advertised in 0x9209; continuing in current PP Off state", flush=True)

        if trigger == "auto":
            if target.lower() in ("a6400", "ilce_6400", "a6400_8257", "a7m3", "ilce_7m3", "a7m3_404"):
                schemes = ["arrows", "focus-awbl", "focus-step", "fel-awbl"]
            else:
                schemes = ["focus-awbl", "focus-step", "arrows", "fel-awbl"]
        else:
            schemes = [trigger]
        t_start = time.monotonic()
        manifest_frames: list[dict[str, Any]] = []

        def _save_slot(slot: int, frame: tuple[int, int, int, bytes]) -> None:
            w, h, nbytes, jpeg_bytes = frame
            look = LOOK_SLOTS[slot] if slot < len(LOOK_SLOTS) else "Stock_Restore"
            stem = f"{slot:02d}_{look.lower().replace(' ', '_')}"
            fpath = out_dir / f"{stem}.jpg"
            fpath.write_bytes(jpeg_bytes)
            luma, chroma = _quick_jpeg_stats(jpeg_bytes)
            print(f"  [{slot:02d}/14] {look:21s} {nbytes:6d} B  L={luma:5.2f} C={chroma:5.2f}", flush=True)
            manifest_frames.append({
                "slot": slot,
                "look": look,
                "file": fpath.name,
                "width": w,
                "height": h,
                "bytes": nbytes,
                "sha256": _sha256_bytes(jpeg_bytes),
                "t_rel_s": round(time.monotonic() - t_start, 3),
            })

        def _scheme_codes(scheme: str) -> tuple[int, int, bool]:
            if scheme == "focus-awbl":
                return PTP_CTRL_FOCUS_NEAR, PTP_CTRL_AWBL, True
            if scheme == "focus-step":
                return PTP_CTRL_FOCUS_NEAR, PTP_CTRL_FOCUS_FAR, True
            if scheme == "fel-awbl":
                return PTP_CTRL_FEL, PTP_CTRL_AWBL, True
            return PTP_CTRL_UP, PTP_CTRL_RIGHT, False

        session_box = (
            [client, settings, lambda c: _reopen_ptp_no_close(c, device_index=device_index, device_id=device_id, backend=backend, target=target)]
            if owns_client
            else [client, settings]
        )

        def _pulse_safe(code: int, *, two_phase: bool) -> None:
            nonlocal client, settings
            for att in range(3):
                try:
                    _pulse_ctrl(session_box[0], code, two_phase=two_phase)
                    return
                except Exception:
                    if att == 2 or len(session_box) < 3:
                        raise
                    session_box[0], session_box[1] = session_box[2](session_box[0])
                    client, settings = session_box[0], session_box[1]

        def _grab_safe() -> tuple[int, int, int, bytes]:
            nonlocal client, settings
            for att in range(3):
                try:
                    return _grab_live_frame(session_box[0])
                except Exception:
                    if att == 2 or len(session_box) < 3:
                        raise
                    session_box[0], session_box[1] = session_box[2](session_box[0])
                    client, settings = session_box[0], session_box[1]
            raise RuntimeError("No liveview frame after reconnect")

        if wake_s1:
            _pulse_safe(PTP_CTRL_S1, two_phase=True)
            if eff_settle_s > 0:
                time.sleep(0.35)

        active_still_slots = (
            set(still_slots) if still_slots is not None else set(DEFAULT_SENTINEL_SLOTS)
        ) if capture_stills else set()
        if capture_stills:
            print(
                f"[still] Capturing full-res stills for slots {sorted(active_still_slots)} "
                "(tip: enable Silent Shooting / electronic shutter for zero mechanical shutter wear).",
                flush=True,
            )

        slot0_stills: list[dict[str, Any]] | None = None

        def _arm_and_probe(scheme: str) -> tuple[tuple[int, int, int, bytes], tuple[int, int, int, bytes], bool]:
            nonlocal armed_scheme, slot0_stills, prev_compression, bg_renderer, client, settings
            knock_code, step_code, two_phase = _scheme_codes(scheme)
            for _ in range(3):
                _pulse_safe(knock_code, two_phase=two_phase)
                time.sleep(0.10)
            armed_scheme = scheme
            time.sleep(eff_settle_s)
            stock_frame = _grab_safe()
            stock_lab = _quick_jpeg_lab(stock_frame[3])
            stock_c = float(np.sqrt(stock_lab[..., 1] ** 2 + stock_lab[..., 2] ** 2).mean())

            # Capture Stock (slot 0) full-res still BEFORE stepping to Acros to eliminate duplicate reset+step delay.
            if 0 in active_still_slots and slot0_stills is None:
                slot0_stills = capture_still_objects(
                    session_box[0], session_box[1], out_dir, "00_stock", session_box=session_box
                )
                client, settings = session_box[0], session_box[1]
                stock_arw = out_dir / "00_stock.arw"
                if parity_bg_target and stock_arw.is_file() and bg_renderer is None:
                    p_mode = "photo" if mode == "stills" else "movie"
                    bg_renderer = BackgroundParityRenderer(
                        out_dir, target=parity_bg_target, mode=p_mode, cli_runner=cli_runner
                    )
                    bg_renderer.start(stock_arw)
                if switch_jpeg_after_slot0 and len(active_still_slots) > 1:
                    prev_compression = set_compression_jpeg_only(session_box[0], session_box[1])

            _pulse_safe(step_code, two_phase=two_phase)
            time.sleep(eff_settle_s)
            acros_frame = _grab_safe()
            acros_lab = _quick_jpeg_lab(acros_frame[3])
            acros_c = float(np.sqrt(acros_lab[..., 1] ** 2 + acros_lab[..., 2] ** 2).mean())
            de = _mean_de76(acros_lab, stock_lab)
            engaged = (acros_c <= 2.5 and stock_c > acros_c + 1.0) or (acros_c < stock_c * 0.55) or (stock_c < 2.0 and de >= 2.5)
            return stock_frame, acros_frame, engaged

        active_scheme: str | None = None
        stock_frame = None
        acros_frame = None
        for sch in schemes:
            sf, af, ok = _arm_and_probe(sch)
            if ok:
                active_scheme = sch
                stock_frame, acros_frame = sf, af
                break

        if active_scheme is None or stock_frame is None or acros_frame is None:
            raise RuntimeError(
                "PC Remote lockstep did not engage Acros (slot 1) on scheme(s) "
                f"{schemes}. Confirm FilmSimulations.mod with PC Remote lockstep is loaded and Live View is active."
            )

        _save_slot(0, stock_frame)
        if slot0_stills is not None:
            manifest_frames[-1]["still_objects"] = slot0_stills
        _save_slot(1, acros_frame)
        if 1 in active_still_slots:
            manifest_frames[-1]["still_objects"] = capture_still_objects(
                session_box[0], session_box[1], out_dir, "01_acros", session_box=session_box
            )
            client, settings = session_box[0], session_box[1]
        _knock_code, step_code, two_phase = _scheme_codes(active_scheme)
        for slot in range(2, len(LOOK_SLOTS) + 1):
            _pulse_safe(step_code, two_phase=two_phase)
            time.sleep(eff_settle_s)
            frame = _grab_safe()
            _save_slot(slot, frame)
            if slot in active_still_slots:
                look_s = LOOK_SLOTS[slot]
                stem_s = f"{slot:02d}_{look_s.lower().replace(' ', '_')}"
                manifest_frames[-1]["still_objects"] = capture_still_objects(
                    session_box[0], session_box[1], out_dir, stem_s, session_box=session_box
                )
                client, settings = session_box[0], session_box[1]

        manifest = {
            "mode": mode,
            "protocol": "pc_remote_lockstep",
            "trigger_scheme": active_scheme,
            "settle_s": eff_settle_s,
            "auto_lock": lock_state.get("applied") if lock_state else {},
            "preflight": pf,
            "status": status,
            "frames": manifest_frames,
        }
        mpath = out_dir / "capture_manifest.json"
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if bg_renderer is not None and parity_out is not None:
            parity_out.update(bg_renderer.wait())
        return mpath
    finally:
        if armed_scheme is not None:
            try:
                if armed_scheme == "arrows":
                    _pulse_ctrl(client, PTP_CTRL_DOWN, two_phase=False)
                else:
                    k_code = PTP_CTRL_FEL if armed_scheme == "fel-awbl" else PTP_CTRL_FOCUS_NEAR
                    _pulse_ctrl(client, k_code, two_phase=True)
                    _pulse_ctrl(client, PTP_CTRL_DOWN, two_phase=False)
            except Exception:
                pass
        if prev_compression is not None:
            try:
                time.sleep(0.25)
                restore_compression_setting(client, settings, prev_compression, timeout_s=4.0)
            except Exception as exc:
                print(f"[still WARNING] Failed to restore 0x5004 compression: {exc}", flush=True)
        if lock_state:
            for w in restore_camera_controls(client, settings, lock_state):
                print(f"[auto-lock WARNING] {w}", flush=True)
        if bg_renderer is not None and parity_out is None:
            try:
                bg_renderer.wait()
            except Exception:
                pass
        if owns_client:
            from tools.research.ptp_cli import _close_ptp
            _close_ptp(client)


def render_markdown_report(
    report: dict[str, Any],
    manifest: dict[str, Any] | None = None,
    parity: dict[str, Any] | None = None,
) -> str:
    """Format a compact Markdown report for a scored FilmSimulations.mod run."""
    verdict = "PASS" if report.get("all_pass") else "FAIL"
    n_pass = sum(1 for c in report.get("checks", []) if c["pass"])
    n_tot = len(report.get("checks", []))
    lines = [
        f"# FilmSimulations Automated Evaluation ({report.get('mode', 'unknown')})",
        "",
        f"- **Verdict:** `{verdict}` ({n_pass}/{n_tot} invariants passed)",
    ]
    if manifest:
        lines.append(f"- **Protocol:** `{manifest.get('protocol', 'f1_timer')}` (trigger=`{manifest.get('trigger_scheme', 'timer')}`, settle=`{manifest.get('settle_s', manifest.get('period_s'))} s`)")
        pf = manifest.get("preflight")
        if pf:
            lines.append(f"- **Camera pre-flight:** ISO=`{pf.get('iso')}`, WB=`{pf.get('white_balance')}`, Battery=`{pf.get('battery')}`")
    lines += [
        "",
        "## Invariants",
        "",
        "| Check | Pass | Observed | Limit |",
        "| :--- | :---: | :--- | :--- |",
    ]
    for c in report.get("checks", []):
        mark = "PASS" if c["pass"] else "FAIL"
        lines.append(f"| `{c['id']}` | **{mark}** | `{c['observed']}` | `{c['limit']}` |")
    lines += [
        "",
        "## Per-Look Metrics",
        "",
        "| Slot | Look | L* | Chroma | R/B | dE76 vs Stock | SHA-256 (12) |",
        "| :---: | :--- | ---: | ---: | ---: | ---: | :--- |",
    ]
    for s in report.get("slots", []):
        lines.append(
            f"| {s['slot']:02d} | {s['look']} | {s['mean_L']:.3f} | {s['mean_chroma']:.3f} | "
            f"{s['rb_ratio']:.4f} | {s['de76_vs_stock']:.3f} | `{s['sha256'][:12]}` |"
        )
    if parity and parity.get("slots"):
        lines += [
            "",
            f"## Stage 2 `bionz-cli` Model Parity (`{parity.get('target')}`, avg mean ΔE00 = `{parity.get('avg_mean_de2000')}`)",
            "",
            "| Slot | Look | ARW | Camera JPG | mean ΔE00 | p95 ΔE00 |",
            "| :---: | :--- | :--- | :--- | ---: | ---: |",
        ]
        for r in parity["slots"]:
            md0 = f"{r['mean_de2000']:.3f}" if isinstance(r.get("mean_de2000"), (int, float)) else "n/a"
            p95 = f"{r['p95_de2000']:.3f}" if isinstance(r.get("p95_de2000"), (int, float)) else "n/a"
            lines.append(f"| {r['slot']:02d} | {r['look']} | `{r['arw']}` | `{r['camera_jpg']}` | {md0} | {p95} |")
    lines.append("")
    return "\n".join(lines)


def run_capture(
    out_dir: Path,
    *,
    period_s: float = 3.0,
    delay_s: float = 0.0,
    sync_acros: bool = True,
    sync_timeout_s: float = 40.0,
    backend: str = "auto",
    device_index: int = 0,
    device_id: str | None = None,
    mode: str = "stills",
) -> Path:
    """Capture 15 frames (Stock, 1..13, Stock_Restore) synchronized to F1 timed cycle."""
    from tools.research.ptp_cli import _close_ptp, _open_ptp, collect_status

    out_dir.mkdir(parents=True, exist_ok=True)
    client, settings = _open_ptp(device_index=device_index, device_id=device_id, backend=backend)
    try:
        status = collect_status(settings)
        if delay_s > 0:
            time.sleep(delay_s)
        manifest_frames = []
        settle_s = max(1.1, period_s * 0.5)

        def _save_slot(slot: int, frame: tuple[int, int, int, bytes], t_ref: float) -> None:
            w, h, nbytes, jpeg_bytes = frame
            look = LOOK_SLOTS[slot] if slot < len(LOOK_SLOTS) else "Stock_Restore"
            stem = f"{slot:02d}_{look.lower().replace(' ', '_')}"
            fpath = out_dir / f"{stem}.jpg"
            fpath.write_bytes(jpeg_bytes)
            manifest_frames.append({
                "slot": slot,
                "look": look,
                "file": fpath.name,
                "width": w,
                "height": h,
                "bytes": nbytes,
                "sha256": _sha256_bytes(jpeg_bytes),
                "t_rel_s": round(time.monotonic() - t_ref, 3),
            })

        if sync_acros:
            t_poll_start = time.monotonic()
            last_stock_frame = None
            stock_chroma = None
            acros_frame = None
            t_acros_edge = None
            while time.monotonic() - t_poll_start < sync_timeout_s:
                frame = client.get_frame()
                if not frame:
                    time.sleep(0.2)
                    continue
                luma, chroma = _quick_jpeg_stats(frame[3])
                if luma < 8.0:
                    time.sleep(0.2)
                    continue
                if stock_chroma is None or stock_chroma < 5.0:
                    if chroma >= 5.0:
                        stock_chroma = chroma
                        last_stock_frame = frame
                elif chroma <= 2.5 or chroma < stock_chroma * 0.35:
                    t_acros_edge = time.monotonic()
                    time.sleep(1.0)
                    acros_frame = client.get_frame() or frame
                    break
                else:
                    last_stock_frame = frame
                    stock_chroma = max(stock_chroma, chroma)
                time.sleep(0.25)
            if t_acros_edge is None or last_stock_frame is None or acros_frame is None:
                raise RuntimeError("Timed out waiting for Acros (slot 1) sync transition")
            _save_slot(0, last_stock_frame, t_acros_edge)
            _save_slot(1, acros_frame, t_acros_edge)
            start_slot = 2
            t_anchor = t_acros_edge - period_s
        else:
            start_slot = 0
            t_anchor = time.monotonic()

        for slot in range(start_slot, len(LOOK_SLOTS) + 1):
            target_t = t_anchor + slot * period_s + settle_s
            wait = target_t - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            frame = client.get_frame()
            if not frame:
                raise RuntimeError(f"No liveview frame at slot {slot}")
            _save_slot(slot, frame, t_anchor)
        manifest = {
            "mode": mode,
            "protocol": "f1_timer",
            "period_s": period_s,
            "delay_s": delay_s,
            "status": status,
            "frames": manifest_frames,
        }
        mpath = out_dir / "capture_manifest.json"
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return mpath
    finally:
        _close_ptp(client)


def run_keepalive(
    *,
    interval_s: float = 45.0,
    s1_nudge: bool = True,
    max_ticks: int = 0,
    backend: str = "auto",
    device_index: int = 0,
    device_id: str | None = None,
    client_override: Any = None,
    settings_override: Any = None,
) -> int:
    """Periodically refresh 0x9209 and optionally nudge S1 so Sony Power Save stays awake."""
    owns_client = client_override is None
    if owns_client:
        from tools.research.ptp_cli import _close_ptp, _open_ptp
        client, settings = _open_ptp(device_index=device_index, device_id=device_id, backend=backend)
    else:
        client, settings = client_override, settings_override
    ticks = 0
    try:
        while max_ticks <= 0 or ticks < max_ticks:
            if settings is not None and hasattr(settings, "refresh"):
                settings.refresh()
            if s1_nudge:
                _pulse_ctrl(client, PTP_CTRL_S1, two_phase=True)
            ticks += 1
            print(f"[keepalive] tick={ticks} (s1_nudge={s1_nudge})", flush=True)
            if max_ticks > 0 and ticks >= max_ticks:
                break
            time.sleep(max(0.0, float(interval_s)))
    except KeyboardInterrupt:
        pass
    finally:
        if owns_client:
            _close_ptp(client)
    return ticks


def _discover_slot_files(cap_dir: Path) -> dict[int, Path]:
    slots: dict[int, Path] = {}
    for p in sorted(cap_dir.glob("*.jpg")):
        prefix = p.name.split("_", 1)[0]
        if prefix.isdigit():
            slots[int(prefix)] = p
    return slots


def _default_run_dir(mode: str) -> Path:
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    return ROOT / "artifacts" / "tests" / f"filmsim_{mode.replace('-', '_')}_{stamp}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="One-command PC Remote lockstep capture + colorimetric score + report")
    p_run.add_argument("--mode", choices=("auto", "stills", "movie-ppoff", "movie-pp8"), default="stills")
    p_run.add_argument("--out-dir", type=Path, default=None)
    p_run.add_argument("--settle-s", type=float, default=None, help="Override lockstep settle time in seconds (default: 0.30s Stills/PP Off, 0.50s PP8)")
    p_run.add_argument("--trigger", choices=("auto", "focus-awbl", "focus-step", "arrows", "fel-awbl"), default="auto")
    p_run.add_argument("--allow-auto-iso", action="store_true")
    p_run.add_argument("--auto-lock", dest="auto_lock", action="store_true", default=True, help="Auto-lock and restore ISO/WB/FocusMode (default: on)")
    p_run.add_argument("--no-auto-lock", dest="auto_lock", action="store_false", help="Disable automatic ISO/WB/FocusMode lock and restore")
    p_run.add_argument("--iso", type=int, default=None, help="Explicit ISO to set over USB (e.g. 800)")
    p_run.add_argument("--shutter", type=str, default=None, help="Explicit shutter speed to set over USB (e.g. 1/50, 0.5)")
    p_run.add_argument("--fnumber", type=str, default=None, help="Explicit aperture to set over USB (e.g. 4.0, f/2.8)")
    p_run.add_argument("--wb", type=str, default=None, help="Explicit White Balance over USB (auto, daylight, cloudy, 5500K, or code)")
    p_run.add_argument("--auto-expose", action="store_true", help="Auto-step shutter/ISO on Stock live view until L* is ~42±8")
    p_run.add_argument("--no-wake-s1", action="store_true", help="Skip S1 pre-nudge before arming")
    p_run.add_argument("--keep-raw-all-slots", action="store_true", help="Keep RAW+JPEG on non-stock sentinel slots instead of switching 0x5004 to JPEG-only")
    p_run.add_argument("--capture-stills", action="store_true", help="Also fire S1+S2 and pull full-res .ARW/.JPG (default: sentinel slots 0,1,3,12)")
    p_run.add_argument("--still-slots", default="sentinel", help="Which slots capture full-res stills with --capture-stills: sentinel (0,1,3,12), stock (0), all (0..13), or CSV e.g. 0,1,3,12")
    p_run.add_argument("--parity", action="store_true", help="Run Stage 2 bionz-cli render+compare ΔE00 parity after capture")
    p_run.add_argument("--arw", type=Path, default=None, help="Static-scene reference .ARW for Stage 2 --parity")
    p_run.add_argument("--target", default="a7c_203", help="bionz-cli target profile for Stage 2 --parity")
    p_run.add_argument("--set-pp", choices=("off", "pp8"), default=None, help="Touchlessly set Picture Profile via 0x9205 0xD23F before sweeping")
    p_run.add_argument("--wait-pnp-s", type=float, default=30.0)
    p_run.add_argument("--backend", choices=("auto", "wpd", "libusb"), default="auto")
    p_run.add_argument("--device-index", type=int, default=0)
    p_run.add_argument("--device-id", type=str, default=None)

    p_suite = sub.add_parser("suite", help="Touchless Movie PP Off + Movie PP8 (or --all-modes) back-to-back suite over PC Remote")
    p_suite.add_argument("--out-dir", type=Path, default=None)
    p_suite.add_argument("--settle-s", type=float, default=None)
    p_suite.add_argument("--trigger", choices=("auto", "focus-awbl", "focus-step", "arrows", "fel-awbl"), default="auto")
    p_suite.add_argument("--allow-auto-iso", action="store_true")
    p_suite.add_argument("--auto-lock", dest="auto_lock", action="store_true", default=True)
    p_suite.add_argument("--no-auto-lock", dest="auto_lock", action="store_false")
    p_suite.add_argument("--sync-exposure", dest="sync_exposure", action="store_true", default=True, help="Sync identical ISO/Shutter/F-Number/WB across all suite modes (default: on)")
    p_suite.add_argument("--no-sync-exposure", dest="sync_exposure", action="store_false", help="Do not sync exposure/WB across suite modes")
    p_suite.add_argument("--iso", type=int, default=None, help="Explicit ISO to enforce across suite modes (e.g. 800)")
    p_suite.add_argument("--shutter", type=str, default=None, help="Explicit shutter speed across suite modes (e.g. 1/50)")
    p_suite.add_argument("--fnumber", type=str, default=None, help="Explicit aperture across suite modes (e.g. 4.0)")
    p_suite.add_argument("--wb", type=str, default=None, help="Explicit White Balance across suite modes (auto, daylight, 5500K)")
    p_suite.add_argument("--auto-expose", action="store_true", help="Auto-step shutter/ISO once on Stock live view and lock across all suite modes")
    p_suite.add_argument("--all-modes", action="store_true", help="Run Stills parity first (if on Stills), wait passively for dial turn to Movie, then run PP Off + PP8")
    p_suite.add_argument("--dial-timeout-s", type=float, default=120.0, help="Seconds to wait for physical Stills -> Movie dial turn with --all-modes")
    p_suite.add_argument("--capture-stills", action="store_true")
    p_suite.add_argument("--still-slots", default="sentinel")
    p_suite.add_argument("--parity", action="store_true")
    p_suite.add_argument("--target", default="a7c_203")
    p_suite.add_argument("--wait-pnp-s", type=float, default=30.0)
    p_suite.add_argument("--backend", choices=("auto", "wpd", "libusb"), default="auto")
    p_suite.add_argument("--device-index", type=int, default=0)
    p_suite.add_argument("--device-id", type=str, default=None)

    p_cap = sub.add_parser("capture", help="Legacy F1 timer-synced sweep over PC Remote PTP")
    p_cap.add_argument("--out-dir", type=Path, required=True)
    p_cap.add_argument("--period-s", type=float, default=3.0)
    p_cap.add_argument("--delay-s", type=float, default=0.0)
    p_cap.add_argument("--backend", choices=("auto", "wpd", "libusb"), default="auto")
    p_cap.add_argument("--device-index", type=int, default=0)
    p_cap.add_argument("--device-id", type=str, default=None)
    p_cap.add_argument("--mode", choices=("stills", "movie-ppoff", "movie-pp8"), default="stills")

    p_score = sub.add_parser("score", help="Score captured slot images")
    p_score.add_argument("--dir", type=Path, required=True)
    p_score.add_argument("--mode", choices=("stills", "movie-ppoff", "movie-pp8"), default="stills")
    p_score.add_argument("--out", type=Path, default=None)

    p_par = sub.add_parser("parity", help="Stage 2: score captured run against bionz-cli render/compare in ΔE00")
    p_par.add_argument("--dir", type=Path, required=True)
    p_par.add_argument("--target", default="a7c_203")
    p_par.add_argument("--mode", choices=("photo", "movie"), default="photo")
    p_par.add_argument("--arw", type=Path, default=None, help="Optional single static-scene .ARW when per-slot .ARW files are absent")

    p_ka = sub.add_parser("keepalive", help="Keep PC Remote session awake and prevent Sony Power Save from wiping /tmp_bt")
    p_ka.add_argument("--interval", type=float, default=45.0)
    p_ka.add_argument("--s1-nudge", dest="s1_nudge", action="store_true", default=True)
    p_ka.add_argument("--no-s1-nudge", dest="s1_nudge", action="store_false")
    p_ka.add_argument("--max-ticks", type=int, default=0)
    p_ka.add_argument("--backend", choices=("auto", "wpd", "libusb"), default="auto")
    p_ka.add_argument("--device-index", type=int, default=0)
    p_ka.add_argument("--device-id", type=str, default=None)

    args = ap.parse_args(argv)

    def _cli_profile(ns: argparse.Namespace) -> dict[str, int]:
        prof: dict[str, int] = {}
        if getattr(ns, "iso", None) is not None:
            prof["iso"] = int(ns.iso)
        if getattr(ns, "fnumber", None):
            prof["fnumber"] = parse_fnumber_spec(ns.fnumber)
        if getattr(ns, "shutter", None):
            prof["shutter"] = parse_shutter_spec(ns.shutter)
        if getattr(ns, "wb", None):
            wb_code, kelvin = parse_wb_spec(ns.wb)
            prof["wb"] = wb_code
            if kelvin is not None:
                prof["color_temp"] = kelvin
        return prof

    if args.cmd == "run":
        out_dir = args.out_dir or _default_run_dir(args.mode)
        pre_rendered: dict[int, tuple[Path, Path, str]] = {}
        cli_prof = _cli_profile(args)
        mpath = run_lockstep_capture(
            out_dir,
            mode=args.mode,
            settle_s=args.settle_s,
            trigger=args.trigger,
            allow_auto_iso=args.allow_auto_iso,
            auto_lock=args.auto_lock,
            target_profile=cli_prof or None,
            auto_expose=args.auto_expose,
            wake_s1=not args.no_wake_s1,
            switch_jpeg_after_slot0=not args.keep_raw_all_slots,
            capture_stills=args.capture_stills,
            still_slots=parse_still_slots(args.still_slots) if args.capture_stills else None,
            target_pp=(0 if args.set_pp == "off" else 8 if args.set_pp == "pp8" else None),
            target=args.target,
            parity_bg_target=(args.target if (args.parity and args.capture_stills) else None),
            parity_out=pre_rendered if (args.parity and args.capture_stills) else None,
            backend=args.backend,
            device_index=args.device_index,
            device_id=args.device_id,
            wait_pnp_s=args.wait_pnp_s,
        )
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        eff_mode = manifest.get("mode", args.mode)
        slots = _discover_slot_files(out_dir)
        report = score_capture_set(slots, mode=eff_mode)
        parity = None
        if args.parity:
            p_mode = "photo" if eff_mode == "stills" else "movie"
            parity = run_bionz_parity(
                out_dir,
                target=args.target,
                mode=p_mode,
                arw_override=args.arw,
                pre_rendered=pre_rendered or None,
            )
        json_out = out_dir / "eval_report.json"
        md_out = out_dir / "report.md"
        json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        md_out.write_text(render_markdown_report(report, manifest, parity=parity), encoding="utf-8")
        n_pass = sum(1 for c in report["checks"] if c["pass"])
        print(f"Run complete: {out_dir}")
        print(f"Trigger: {manifest['trigger_scheme']} | Verdict: {'PASS' if report['all_pass'] else 'FAIL'} ({n_pass}/{len(report['checks'])})")
        for c in report["checks"]:
            print(f"  [{'PASS' if c['pass'] else 'FAIL'}] {c['id']}: {c['observed']} (limit {c['limit']})")
        print(f"Report: {md_out}")
        return 0 if report["all_pass"] else 2

    if args.cmd == "capture":
        mpath = run_capture(
            args.out_dir,
            period_s=args.period_s,
            delay_s=args.delay_s,
            backend=args.backend,
            device_index=args.device_index,
            device_id=args.device_id,
            mode=args.mode,
        )
        print(f"Captured manifest: {mpath}")
        return 0

    if args.cmd == "score":
        slots = _discover_slot_files(args.dir)
        report = score_capture_set(slots, mode=args.mode)
        out_path = args.out or (args.dir / "eval_report.json")
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({"all_pass": report["all_pass"], "checks": report["checks"], "out": str(out_path)}, indent=2))
        return 0 if report["all_pass"] else 2
    if args.cmd == "suite":
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        base_dir = args.out_dir or (ROOT / "artifacts" / "tests" / f"filmsim_suite_{stamp}")
        all_ok = True
        shared_profile: dict[str, int] = _cli_profile(args)
        s0 = None
        if args.sync_exposure or args.auto_expose or args.all_modes:
            from tools.research.ptp_cli import _close_ptp, _open_ptp
            c0, s0 = _reopen_ptp_no_close(None, device_index=args.device_index, device_id=args.device_id, backend=args.backend, target=args.target)
            sb0 = [c0, s0, lambda c: _reopen_ptp_no_close(c, device_index=args.device_index, device_id=args.device_id, backend=args.backend, target=args.target)]
            try:
                dial = classify_exposure_dial(sb0[1].properties.get(SONY_PROP_EXPOSURE_MODE, {}).get("current"))
                if shared_profile:
                    apply_camera_profile(sb0[0], sb0[1], shared_profile, session_box=sb0)
                if args.auto_expose:
                    ae_prof = auto_expose_liveview(sb0[0], sb0[1], min_iso=800)
                    for k, v in ae_prof.items():
                        shared_profile.setdefault(k, v)
                if args.sync_exposure:
                    snap = snapshot_camera_profile(sb0[1])
                    for k, v in snap.items():
                        shared_profile.setdefault(k, v)
                    print(f"[suite] Synced cross-mode profile: {shared_profile}", flush=True)
            finally:
                if sb0[0] is not None:
                    _close_ptp(sb0[0])
        else:
            dial = None
        if args.all_modes:
            from tools.research.ptp_cli import _close_ptp, _open_ptp
            if dial == "stills":
                stills_dir = base_dir / "stills"
                print("\n=== Suite: stills (PP=0) ===", flush=True)
                pre_s: dict[int, tuple[Path, Path, str]] = {}
                mpath_s = run_lockstep_capture(
                    stills_dir,
                    mode="stills",
                    settle_s=args.settle_s,
                    trigger=args.trigger,
                    allow_auto_iso=args.allow_auto_iso,
                    auto_lock=args.auto_lock,
                    target_profile=shared_profile or None,
                    target_pp=0,
                    capture_stills=args.capture_stills,
                    still_slots=parse_still_slots(args.still_slots) if args.capture_stills else None,
                    parity_bg_target=(args.target if (args.parity and args.capture_stills) else None),
                    parity_out=pre_s if (args.parity and args.capture_stills) else None,
                    backend=args.backend,
                    device_index=args.device_index,
                    device_id=args.device_id,
                    wait_pnp_s=args.wait_pnp_s,
                    target=args.target,
                )
                man_s = json.loads(mpath_s.read_text(encoding="utf-8"))
                rep_s = score_capture_set(_discover_slot_files(stills_dir), mode="stills")
                par_s = (
                    run_bionz_parity(stills_dir, target=args.target, mode="photo", pre_rendered=pre_s or None)
                    if args.parity else None
                )
                (stills_dir / "eval_report.json").write_text(json.dumps(rep_s, indent=2), encoding="utf-8")
                (stills_dir / "report.md").write_text(render_markdown_report(rep_s, man_s, parity=par_s), encoding="utf-8")
                n_p = sum(1 for c in rep_s["checks"] if c["pass"])
                print(f"  -> stills: {'PASS' if rep_s['all_pass'] else 'FAIL'} ({n_p}/{len(rep_s['checks'])}) | {stills_dir / 'report.md'}", flush=True)
                all_ok = all_ok and rep_s["all_pass"]
                print(f"\n[suite] Turn camera mode dial to Movie within {args.dial_timeout_s:.0f}s to continue with Movie PP Off + PP8...", flush=True)
                t_dial = time.monotonic() + args.dial_timeout_s
                switched = False
                while time.monotonic() < t_dial:
                    try:
                        cw, sw = _open_ptp(device_index=args.device_index, device_id=args.device_id, backend=args.backend)
                        try:
                            if classify_exposure_dial(sw.properties.get(SONY_PROP_EXPOSURE_MODE, {}).get("current")) == "movie":
                                switched = True
                                break
                        finally:
                            _close_ptp(cw)
                    except Exception:
                        pass
                    time.sleep(1.0)
                if not switched:
                    raise RuntimeError(f"Timed out waiting {args.dial_timeout_s:.0f}s for Movie dial position (0x500E)")

        has_pp_ptp = (SONY_PROP_PICTURE_PROFILE in (getattr(s0, "properties", {}) or {})) if s0 is not None else (not args.target.lower().startswith("a6400"))
        suite_modes = (("movie-ppoff", 0), ("movie-pp8", 8)) if has_pp_ptp else (("movie-ppoff", None),)
        if not has_pp_ptp:
            print("[suite] 0xD23F not advertised over PTP on this body; running movie-ppoff only.", flush=True)
        for sub_mode, pp_val in suite_modes:
            sub_dir = base_dir / sub_mode.replace("-", "_")
            print(f"\n=== Suite: {sub_mode} (PP={pp_val}) ===", flush=True)
            mpath = run_lockstep_capture(
                sub_dir,
                mode=sub_mode,
                settle_s=args.settle_s,
                trigger=args.trigger,
                allow_auto_iso=args.allow_auto_iso,
                auto_lock=args.auto_lock,
                target_profile=shared_profile or None,
                target_pp=pp_val,
                target=args.target,
                backend=args.backend,
                device_index=args.device_index,
                device_id=args.device_id,
                wait_pnp_s=args.wait_pnp_s,
            )
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            report = score_capture_set(_discover_slot_files(sub_dir), mode=sub_mode)
            (sub_dir / "eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            (sub_dir / "report.md").write_text(render_markdown_report(report, manifest), encoding="utf-8")
            n_pass = sum(1 for c in report["checks"] if c["pass"])
            print(f"  -> {sub_mode}: {'PASS' if report['all_pass'] else 'FAIL'} ({n_pass}/{len(report['checks'])}) | {sub_dir / 'report.md'}", flush=True)
            all_ok = all_ok and report["all_pass"]
        return 0 if all_ok else 2

    if args.cmd == "keepalive":
        run_keepalive(
            interval_s=args.interval,
            s1_nudge=args.s1_nudge,
            max_ticks=args.max_ticks,
            backend=args.backend,
            device_index=args.device_index,
            device_id=args.device_id,
        )
        return 0

    if args.cmd == "parity":
        parity = run_bionz_parity(args.dir, target=args.target, mode=args.mode, arw_override=args.arw)
        print(json.dumps({
            "target": parity["target"],
            "slots_scored": parity["slots_scored"],
            "avg_mean_de2000": parity["avg_mean_de2000"],
            "max_mean_de2000": parity["max_mean_de2000"],
            "out": str(args.dir / "parity_report.json"),
        }, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
