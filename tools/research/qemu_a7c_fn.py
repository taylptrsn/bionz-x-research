"""Replay the ILCE-7C 2.03 Fn menu and shutter half-press on a running local QEMU.

Start RECIPE=ilce_7c with the stock English shooting screen, P mode and bars
as in E0889. The Fn selection must start on Drive Mode. Supply a local QMP
UNIX socket and a new output directory on the same filesystem as QEMU.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

from tools.research.inventory import digest
from tools.research.qemu_boot_probe import Qmp

KERNEL_SHA = "01d7229106f96142ef28c2096994f1b7b2fb6c93cfb69e6d8629c7426aeee7fe"
# Use the Fn title, selected upper row and left shooting HUD on scanlines [190, 350).
# The lower YUV strip and exposure meters can change with no input.
PANEL = {
    "shooting": "f7174f103cea6f4dec6a9cdbec418fde6e7b7ab7451c5c7cf288e53adce84651",
    "drive-mode": "b9530f371ffce2b6e29dd6e5023dbd039b8e33a8f048b12ea070c03c54caaec6",
    "focus-mode": "d8e28d76469425b8494e38081bd98cd58bf5b425988a860d819659438aa25e8d",
}


def panel_digest(frame):
    header = b"P6\n640 480\n255\n"
    if not frame.startswith(header) or len(frame) != len(header) + 640 * 480 * 3:
        raise ValueError("expected a complete 640x480 QEMU P6 screendump")
    stride = 640 * 3
    return hashlib.sha256(frame[len(header) + 190 * stride:len(header) + 350 * stride]).hexdigest()


def observe(qmp, out, observations, step, expected, *, control=False):
    """Retain the last frame of each step, including a failed observation."""
    path = out / (step + ".ppm")
    start = time.monotonic()
    result = {"step": step, "expected": expected, "matched": False, "samples": 0}
    observations.append(result)
    while time.monotonic() - start < 12:
        qmp.request("screendump", {"device": "vph", "head": 0, "filename": str(path)})
        frame = path.read_bytes()
        result.update(samples=result["samples"] + 1, elapsed_s=round(time.monotonic() - start, 3),
                      panel_sha256=panel_digest(frame), frame_sha256=hashlib.sha256(frame).hexdigest())
        match = result["panel_sha256"] == PANEL[expected]
        if control and not match:
            raise ValueError(f"{step}: panel changed without input or the starting view is unsupported")
        if match and (not control or time.monotonic() - start >= 1):
            result["matched"] = True
            return
        time.sleep(0.25)
    raise TimeoutError(f"{step}: {expected} panel did not appear within 12 seconds")


def replay(qmp, out, observations):
    def tap(code):
        qmp.request("send-key", {"keys": [{"type": "qcode", "data": code}], "hold-time": 180})

    def half_press(down):
        qmp.request("input-send-event", {"events": [
            {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": "s"}}}
        ]})

    observe(qmp, out, observations, "control", "shooting", control=True)
    tap("f")
    observe(qmp, out, observations, "fn", "drive-mode")
    tap("right")
    observe(qmp, out, observations, "right", "focus-mode")
    try:
        half_press(True)
        observe(qmp, out, observations, "half-down", "shooting")
    finally:
        half_press(False)
    observe(qmp, out, observations, "half-up", "shooting", control=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qmp", required=True, type=Path)
    parser.add_argument("--inputs", required=True, type=Path, help="directory of packaged boot inputs")
    parser.add_argument("--out", required=True, type=Path, help="new evidence directory")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.is_relative_to(args.inputs.resolve()):
        parser.error("--out must be outside the packaged inputs")
    out.mkdir(parents=True, exist_ok=False)
    receipt = {"passed": False, "observations": []}
    qmp = None
    try:
        qmp = Qmp(args.qmp, time.monotonic() + 85)
        model = qmp.request("qom-get", {"path": "/machine", "property": "camera-model"})
        kernel = (args.inputs / "nflasha3-Image").resolve()
        loaded = qmp.request("qom-get", {"path": "/machine", "property": "kernel"})
        if model != "ilce_7c" or loaded != str(kernel) or digest(kernel) != KERNEL_SHA:
            raise ValueError("expected sony-a7c with the packaged ILCE-7C 2.03 kernel")
        receipt.update(model=model, kernel_sha256=KERNEL_SHA)
        replay(qmp, out, receipt["observations"])
        receipt["passed"] = True
    except (OSError, RuntimeError, ValueError) as error:
        receipt["error"] = str(error)
        print(error, file=sys.stderr)
    finally:
        if qmp is not None:
            qmp.close()
        (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
