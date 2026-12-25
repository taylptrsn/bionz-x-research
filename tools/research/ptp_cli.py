#!/usr/bin/env python3
"""One-shot CLI for Sony ILCE-6400 over USB PC Remote (Windows WPD / PTP).

Reuses SonyWpdPTPLiveView from ptp_liveview_client.py and SonySettings from
sony_ptp_controls.py without launching an HTTP server.

Subcommands:
    status              Print JSON camera telemetry (battery, shutter, aperture, iso, ev)
    snap --out <jpg>    Capture one liveview JPEG (0xFFFFC002, typically 1024x680)
    rec --seconds <n>   Start movie recording (0xD2C8), wait <n> seconds, stop recording
"""
from __future__ import annotations

import argparse
import contextlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.research.ptp_liveview_client import SonyLibusbPTPLiveView, SonyWpdPTPLiveView  # noqa: E402
from tools.research.sony_ptp_controls import SONY_PROP_MOVIE_REC, SonySettings  # noqa: E402


def collect_status(settings: SonySettings) -> dict:
    """Extract a concise JSON status dict from refreshed SonySettings."""
    snap = settings.snapshot()
    battery = settings.properties.get(0x5001)
    movie_rec = settings.properties.get(SONY_PROP_MOVIE_REC)
    return {
        "battery": battery["current"] if battery else None,
        "movie_rec_enabled": bool(movie_rec and movie_rec.get("enabled") == 1),
        "controls": {
            name: {"value": c["value"], "label": c["label"], "writable": c["writable"]}
            for name, c in snap.items()
        },
    }


def _connect_ptp_client(
    device_index: int = 0,
    device_id: str | None = None,
    backend: str = "auto",
    preserve_objects: bool = False,
    target: str | None = None,
    pid: int | None = None,
    allow_port_reset: bool = True,
) -> SonyWpdPTPLiveView | SonyLibusbPTPLiveView:
    if backend == "libusb":
        client = SonyLibusbPTPLiveView(pid=pid, target=target)
        with contextlib.redirect_stdout(sys.stderr):
            client.connect(
                device_index=device_index,
                device_id=device_id,
                preserve_objects=preserve_objects,
                allow_port_reset=allow_port_reset,
            )
        return client
    if backend == "wpd":
        client = SonyWpdPTPLiveView()
        with contextlib.redirect_stdout(sys.stderr):
            client.connect(device_index=device_index, device_id=device_id)
        return client
    try:
        client = SonyWpdPTPLiveView()
        with contextlib.redirect_stdout(sys.stderr):
            client.connect(device_index=device_index, device_id=device_id)
        return client
    except Exception:
        client = SonyLibusbPTPLiveView(pid=pid, target=target)
        with contextlib.redirect_stdout(sys.stderr):
            client.connect(
                device_index=device_index,
                device_id=device_id,
                preserve_objects=preserve_objects,
                allow_port_reset=allow_port_reset,
            )
        return client


def _dispose_ptp_no_close(client: SonyWpdPTPLiveView | SonyLibusbPTPLiveView | None) -> None:
    if client is None:
        return
    udev = getattr(client, "udev", None)
    if udev is not None:
        try:
            import usb.util
            usb.util.dispose_resources(udev)
        except Exception:
            pass
        client.udev = None
        client.drv = None
    else:
        _close_ptp(client)


def _open_ptp(
    device_index: int = 0,
    device_id: str | None = None,
    backend: str = "auto",
    preserve_objects: bool = False,
    target: str | None = None,
    pid: int | None = None,
    allow_port_reset: bool = True,
) -> tuple[SonyWpdPTPLiveView | SonyLibusbPTPLiveView, SonySettings]:
    client = _connect_ptp_client(
        device_index=device_index,
        device_id=device_id,
        backend=backend,
        preserve_objects=preserve_objects,
        target=target,
        pid=pid,
        allow_port_reset=allow_port_reset,
    )
    for attempt in range(2):
        try:
            time.sleep(0.5 if attempt == 0 else 0.35)
            if hasattr(client, "drain_events"):
                client.drain_events()
            settings = SonySettings(client.drv)
            settings.refresh()
            return client, settings
        except Exception:
            if attempt == 1:
                if preserve_objects:
                    _dispose_ptp_no_close(client)
                else:
                    _close_ptp(client)
                raise
            if preserve_objects:
                _dispose_ptp_no_close(client)
            else:
                _close_ptp(client)
            client = _connect_ptp_client(
                device_index=device_index,
                device_id=device_id,
                backend=backend,
                preserve_objects=preserve_objects,
                target=target,
                pid=pid,
                allow_port_reset=allow_port_reset,
            )
    raise RuntimeError("unreachable")


def _close_ptp(client: SonyWpdPTPLiveView | SonyLibusbPTPLiveView | None) -> None:
    if client is None:
        return
    is_libusb = getattr(client, "udev", None) is not None
    if hasattr(client, "close"):
        try:
            client.close()
        except Exception:
            pass
    if is_libusb:
        time.sleep(0.8)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-shot Sony PTP CLI (PC Remote mode)")
    parser.add_argument("--device-index", type=int, default=0)
    parser.add_argument("--device-id", type=str, default=None)
    parser.add_argument("--backend", choices=("auto", "wpd", "libusb"), default="auto")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Read battery and exposure controls as JSON")

    p_snap = sub.add_parser("snap", help="Capture one liveview JPEG frame")
    p_snap.add_argument("--out", type=Path, required=True, help="Output JPEG path")

    p_rec = sub.add_parser("rec", help="Start and stop movie recording via 0xD2C8")
    p_rec.add_argument("--seconds", type=float, default=3.0, help="Recording duration in seconds")
    p_rec.add_argument("--press-hold", type=float, default=0.15)

    args = parser.parse_args(argv)
    client: SonyWpdPTPLiveView | None = None
    try:
        client, settings = _open_ptp(args.device_index, args.device_id, backend=args.backend)
        if args.command == "status":
            print(json.dumps(collect_status(settings), indent=2))
            return 0
        if args.command == "snap":
            frame = client.get_frame()
            if not frame:
                raise RuntimeError("No liveview JPEG frame returned by camera")
            w, h, nbytes, jpeg_bytes = frame
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(jpeg_bytes)
            print(json.dumps({"out": str(args.out), "width": w, "height": h, "bytes": nbytes}))
            return 0
        if args.command == "rec":
            if args.seconds <= 0:
                raise ValueError("--seconds must be positive")
            settings.toggle_movie_rec(press_hold=args.press_hold)
            time.sleep(args.seconds)
            settings.toggle_movie_rec(press_hold=args.press_hold)
            print(json.dumps({"recorded_seconds": args.seconds, "status": "ok"}))
            return 0
    finally:
        _close_ptp(client)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
