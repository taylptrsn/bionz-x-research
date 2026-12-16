"""Host manager for Sony ILCE-7C FW 2.03 (a7c_203) post-WBI-resume Fsys SD auto-boot.

Manages the E0866-hardened /setting/mlv2/ companion + /etc/ld.so.preload hook triggered
by /usr/bin/bsa_server after WBI resume, loading *.MOD files from the UHS-II SD card
(<drv>:/MODS/) via Sony libInfraFsys.so inside core.bin.

Default mode is --check (read-only manifest & USB preflight).
Hardware write modes (--install, --update, --uninstall) require explicit operator invocation.

Usage:
  python -m tools.research.a7c203_wbi_autoboot --bundle-dir <dir> --check
  python -m tools.research.a7c203_wbi_autoboot --bundle-dir <dir> --install
  python -m tools.research.a7c203_wbi_autoboot --bundle-dir <dir> --update
  python -m tools.research.a7c203_wbi_autoboot --bundle-dir <dir> --uninstall
  python -m tools.research.a7c203_wbi_autoboot --bundle-dir <dir> --read-logs
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
from pathlib import Path
import struct
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
MLV2_DIR = REPO_ROOT / "tools" / "native_camera" / "mlv2"

SONY_VID = 0x054C
PID_A7C_MSC = 0x0D29
PID_SERVICE = 0x0336

JIRITSU_CATEGORY = 0x1001
JIRITSU_MOUNT = 0x4002
JIRITSU_SET_FILE = 0x4007
JIRITSU_GET_FILE = 0x4008
JIRITSU_FILE_DELETE = 0x4009
JIRITSU_SET_FILE_PATH = 0x400F
JIRITSU_SET_FILE2 = 0x4010

EXPECTED_VERSION = b"39119_08.2026013101"
CHUNK_SIZE = 32 * 1024


class JiritsuStatus(RuntimeError):
    def __init__(self, code: int, status: int):
        self.code = code
        self.status = status
        super().__init__(f"Jiritsu {code:#06x} failed: status={status:#010x}")


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def load_usb_stack():
    pmca_dir = REPO_ROOT / "research" / "zve10"
    if (pmca_dir / "pmca").is_dir() and str(pmca_dir) not in sys.path:
        sys.path.insert(0, str(pmca_dir))
    import libusb_package  # noqa: PLC0415
    import usb.backend.libusb1 as libusb1  # noqa: PLC0415
    import usb.core  # noqa: PLC0415
    import usb.util  # noqa: PLC0415
    from pmca.usb.driver.generic import GenericUsbDriver  # noqa: PLC0415
    from pmca.usb.driver.generic.libusb import UsbBackend  # noqa: PLC0415
    from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice  # noqa: PLC0415

    backend = libusb1.get_backend(find_library=libusb_package.find_library)
    return {
        "backend": backend,
        "usb_core": usb.core,
        "usb_util": usb.util,
        "GenericUsbDriver": GenericUsbDriver,
        "UsbBackend": UsbBackend,
        "SonySenserAuthDevice": SonySenserAuthDevice,
        "SonySenserDevice": SonySenserDevice,
    }


def scan_sony_pids(stack) -> dict[int, object]:
    devs = stack["usb_core"].find(find_all=True, idVendor=SONY_VID, backend=stack["backend"])
    return {int(d.idProduct): d for d in devs}


def _claim0(stack, dev, events: list[dict]) -> None:
    try:
        dev.set_configuration()
    except Exception as exc:  # noqa: BLE001
        events.append({"t": _utc_now(), "event": f"set_configuration: {exc!r}"})
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except Exception:  # noqa: BLE001
        pass
    stack["usb_util"].claim_interface(dev, 0)


def jiritsu_cmd(senser, code: int, body: bytes, events: list[dict]) -> bytes:
    pkt = struct.pack("<HH", JIRITSU_CATEGORY, code) + body
    res, data = senser.sendSenserPacket(0x40, pkt)
    data = bytes(data)
    if res != 0 or len(data) < 4:
        raise RuntimeError(f"Senser envelope error {code:#06x}: res={res!r} len={len(data)}")
    status = struct.unpack_from("<I", data)[0]
    events.append({"t": _utc_now(), "code": f"{code:#06x}", "req_bytes": len(body), "status": f"{status:#010x}"})
    if status != 0:
        raise JiritsuStatus(code, status)
    return data[4:]


def get_file(senser, remote_path: str, events: list[dict]) -> bytes:
    return jiritsu_cmd(senser, JIRITSU_GET_FILE, b"\x01\x00\x00/.." + remote_path.encode("ascii") + b"\x00", events)


def put_file2(senser, remote_path: str, data: bytes, events: list[dict]) -> None:
    jiritsu_cmd(senser, JIRITSU_SET_FILE_PATH, b"\x00" + remote_path.encode("ascii") + b"\x00", events)
    jiritsu_cmd(senser, JIRITSU_SET_FILE2, b"\x00\xff\x00" + data, events)


@contextlib.contextmanager
def maybe_driver_swap(use_swap: bool, data_dir: Path):
    if not use_swap:
        yield
        return
    tx = None
    try:
        src_dir = REPO_ROOT / "src"
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from a6400.mod_manager.camera_service import LiveCameraTransport  # noqa: PLC0415

        tx = LiveCameraTransport(REPO_ROOT, data_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"NOTE: automatic _driver_swap() unavailable ({exc})", flush=True)
    if tx is None:
        yield
        return
    try:
        with tx._driver_swap():  # noqa: SLF001
            yield
    finally:
        tx.close()


def load_bundle(bundle_dir: Path) -> tuple[dict, dict[str, bytes]]:
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("target") != "ilce_7c_203":
        raise ValueError(f"Unsupported bundle target: {manifest.get('target')!r}")
    blobs: dict[str, bytes] = {}
    for key, info in manifest["files"].items():
        data = (bundle_dir / info["name"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if len(data) != info["bytes"] or sha != info["sha256"]:
            raise ValueError(f"{key} digest mismatch in {bundle_dir}")
        blobs[key] = data
        print(f"  {key:8s} OK: {len(data):>6,d} B  {sha[:16]}...", flush=True)
    return manifest, blobs


@contextlib.contextmanager
def open_senser(stack, events: list[dict]):
    pids = scan_sony_pids(stack)
    if PID_A7C_MSC not in pids and PID_SERVICE not in pids:
        found = ", ".join(f"054C:{pid:04X}" for pid in sorted(pids)) or "none"
        raise RuntimeError(f"Expected ILCE-7C MSC (054C:0D29) or Senser (054C:0336), found: {found}")
    if PID_SERVICE not in pids:
        ms_dev = pids[PID_A7C_MSC]
        _claim0(stack, ms_dev, events)
        ms_auth = stack["SonySenserAuthDevice"](stack["GenericUsbDriver"](stack["UsbBackend"](ms_dev)))
        ms_auth.start()
        ms_auth.authenticate()
        ms_auth.stop()
        stack["usb_util"].dispose_resources(ms_dev)
        print("Entered Senser; waiting for 054C:0336...", flush=True)
        for _ in range(60):
            time.sleep(0.5)
            if PID_SERVICE in scan_sony_pids(stack):
                break
        else:
            raise RuntimeError("Camera did not re-enumerate as service mode 054C:0336.")
        time.sleep(1.5)

    svc_dev = scan_sony_pids(stack)[PID_SERVICE]
    _claim0(stack, svc_dev, events)
    svc_auth = stack["SonySenserAuthDevice"](stack["GenericUsbDriver"](stack["UsbBackend"](svc_dev)))
    svc_auth.start()
    svc_auth.authenticate()
    senser = stack["SonySenserDevice"](svc_auth.driver)
    try:
        yield senser
    finally:
        try:
            svc_auth.stop()
        finally:
            stack["usb_util"].dispose_resources(svc_dev)


def run_mode(mode: str, bundle_dir: Path, manifest: dict, blobs: dict[str, bytes], use_swap: bool) -> int:
    stack = load_usb_stack()
    events: list[dict] = []
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_bytes = b""
    preload_readback = b""

    try:
        with maybe_driver_swap(use_swap, bundle_dir), open_senser(stack, events) as senser:
            if mode == "read_logs":
                for remote in (
                    "/etc/ld.so.preload",
                    "/etc/mlv2_fails",
                    "/tmp_bt/bsa_s_pid",
                    "/tmp_bt/mlv2/sd-hook-ran",
                    "/tmp_bt/mlv2/receipt",
                    "/tmp_bt/mods/mod_loader.log",
                ):
                    try:
                        data = get_file(senser, remote, events)
                        print(f"=== {remote} ({len(data)} B) ===\n{data.decode('utf-8', errors='replace')}", flush=True)
                    except JiritsuStatus as exc:
                        print(f"=== {remote}: {exc} ===", flush=True)
                return 0

            ver = get_file(senser, "/version.txt", events).strip()
            print(f"Live /version.txt = {ver!r}", flush=True)
            if ver != EXPECTED_VERSION:
                raise RuntimeError(f"Refusing: /version.txt {ver!r} != {EXPECTED_VERSION!r}")

            mounted = False
            uploaded_jit = False
            try:
                jiritsu_cmd(senser, JIRITSU_MOUNT, b"\x00\x00", events)
                mounted = True

                files_meta = manifest["files"]
                if mode == "install":
                    m_env = (
                        f"HOOK_SHA={files_meta['hook']['sha256']}\n"
                        f"BOOT_SHA={files_meta['boot']['sha256']}\n"
                        f"TAR_SHA={files_meta['tar']['sha256']}\n"
                    ).encode("ascii")
                    put_file2(senser, "/tmp/jiritsu/pa_stage/pa_hook.so", blobs["hook"], events)
                    put_file2(senser, "/tmp/jiritsu/pa_stage/pa_boot.sh", blobs["boot"], events)
                    put_file2(senser, "/tmp/jiritsu/pa_stage/pa_manifest.env", m_env, events)
                    tar_data = blobs["tar"]
                    for i in range((len(tar_data) + CHUNK_SIZE - 1) // CHUNK_SIZE):
                        put_file2(senser, f"/tmp/jiritsu/pa_stage/pa_p{i:03d}", tar_data[i * CHUNK_SIZE : (i + 1) * CHUNK_SIZE], events)
                    worker = (MLV2_DIR / "install_a7c203_wbi_autoboot.sh").read_bytes()
                    report_remote = "/tmp_network/pa_install_report.txt"
                elif mode == "update":
                    m_env = (
                        f"BOOT_SHA={files_meta['boot']['sha256']}\n"
                        f"TAR_SHA={files_meta['tar']['sha256']}\n"
                    ).encode("ascii")
                    put_file2(senser, "/tmp/jiritsu/pa_stage/pa_boot.sh", blobs["boot"], events)
                    put_file2(senser, "/tmp/jiritsu/pa_stage/pa_manifest.env", m_env, events)
                    tar_data = blobs["tar"]
                    for i in range((len(tar_data) + CHUNK_SIZE - 1) // CHUNK_SIZE):
                        put_file2(senser, f"/tmp/jiritsu/pa_stage/pa_p{i:03d}", tar_data[i * CHUNK_SIZE : (i + 1) * CHUNK_SIZE], events)
                    worker = (MLV2_DIR / "update_a7c203_wbi_autoboot.sh").read_bytes()
                    report_remote = "/tmp_network/pb_update_report.txt"
                else:
                    worker = (MLV2_DIR / "uninstall_a7c203_wbi_autoboot.sh").read_bytes()
                    report_remote = "/tmp_network/pa_uninstall_report.txt"

                put_file2(senser, "/tmp/jiritsu/pa_stage/pa_run.sh", worker, events)
                uploaded_jit = True
                jiritsu_cmd(senser, JIRITSU_SET_FILE, b"\x00\x02\x00" + blobs["exec_jit"], events)
                jiritsu_cmd(senser, JIRITSU_FILE_DELETE, b"\x00\x02\x00", events)
                uploaded_jit = False

                deadline = time.monotonic() + 40.0
                while time.monotonic() < deadline:
                    try:
                        report_bytes = get_file(senser, report_remote, events)
                        if report_bytes:
                            break
                    except JiritsuStatus:
                        pass
                    time.sleep(0.5)
                else:
                    raise TimeoutError(f"Timed out waiting for {report_remote}")

                if mode == "install":
                    preload_readback = get_file(senser, "/etc/ld.so.preload", events)
            finally:
                if uploaded_jit:
                    try:
                        jiritsu_cmd(senser, JIRITSU_FILE_DELETE, b"\x00\x02\x00", events)
                    except Exception:  # noqa: BLE001
                        pass
                if mounted:
                    try:
                        jiritsu_cmd(senser, JIRITSU_MOUNT, b"\x00\x01", events)
                    except Exception:  # noqa: BLE001
                        pass
    finally:
        (bundle_dir / f"{mode}_events_{ts}.json").write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")

    rep_path = bundle_dir / f"{mode}_report_{ts}.txt"
    rep_path.write_bytes(report_bytes)
    print(f"\n=== {mode.upper()} REPORT ({rep_path}) ===\n{report_bytes.decode('utf-8', errors='replace')}", flush=True)
    if mode == "install":
        print(f"Independent /etc/ld.so.preload readback: {preload_readback!r}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--bundle-dir", type=Path, required=True, help="Output dir from build_a7c203_wbi_autoboot_wsl.sh")
    p.add_argument("--check", action="store_true", help="Verify bundle digests and USB only (default)")
    p.add_argument("--install", action="store_true", help="Install companion to /setting/mlv2 and /etc/ld.so.preload")
    p.add_argument("--update", action="store_true", help="Atomically update /setting/mlv2/boot.sh and MLV2.TAR only")
    p.add_argument("--uninstall", action="store_true", help="Run 2-pass fail-safe uninstaller")
    p.add_argument("--read-logs", action="store_true", help="Read /tmp_bt/mlv2/receipt and mod_loader.log (read-only)")
    p.add_argument("--no-driver-swap", action="store_true", help="Skip automatic Windows USBSTOR<->WinUSB swap")
    args = p.parse_args(argv)

    manifest, blobs = load_bundle(args.bundle_dir)
    stack = load_usb_stack()
    pids = scan_sony_pids(stack)
    print("USB 054C devices:", [f"054C:{pid:04X}" for pid in sorted(pids)] or "none", flush=True)

    for flag, mode in (
        (args.install, "install"),
        (args.update, "update"),
        (args.uninstall, "uninstall"),
        (args.read_logs, "read_logs"),
    ):
        if flag:
            return run_mode(mode, args.bundle_dir, manifest, blobs, not args.no_driver_swap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
