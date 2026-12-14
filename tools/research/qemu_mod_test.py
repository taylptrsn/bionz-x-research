"""Warm-snapshot QEMU end-to-end mod verification harness.

Stages a Mod Loader v2 build and one or more `.mod` files into a running
`qemu-a6400` / `qemu-a6700` guest resumed from a `savevm` snapshot, captures
the rendered OSD via QMP `screendump`, collects `/tmp_bt/mods/*.log`, and
writes a machine-readable `mod-test-report.json`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import posixpath
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.smod import parse_smod
from src.a6400.mod_manager.tools_bundle import validate_mlv2_build
from tools.research.qemu_boot_probe import Qmp
from tools.research.qemu_snapshot import check_manifest, default_qemu_dir, hmp

FAIL_LOG_TOKENS = (
    "tgl_err",
    "oril_mismatch",
    "oril_err",
    "tgt_nomatch",
    "tgt_nolib",
    "vm_blk",
)
_FAIL_TOKEN_RE = re.compile(
    r"\b(" + "|".join(re.escape(tok) for tok in FAIL_LOG_TOKENS) + r")\b"
)


def resolve_emulator_run_script(
    machine: str,
    emulators_dir: Path | None = None,
) -> Path:
    """Resolve `qemu-<machine>/run.sh` fail-closed across standard layouts."""
    candidates: list[Path] = []
    if emulators_dir is not None:
        base = Path(emulators_dir)
        candidates.extend(
            [
                base / f"qemu-{machine}" / "run.sh",
                base / "emulators" / f"qemu-{machine}" / "run.sh",
            ]
        )
    env_dir = os.environ.get("BIONZX_EMULATORS_DIR")
    if env_dir:
        ebase = Path(env_dir)
        candidates.extend(
            [
                ebase / f"qemu-{machine}" / "run.sh",
                ebase / "emulators" / f"qemu-{machine}" / "run.sh",
            ]
        )
    candidates.extend(
        [
            PROJECT_ROOT.parent / "emulators" / "emulators" / f"qemu-{machine}" / "run.sh",
            PROJECT_ROOT.parent / "emulators" / f"qemu-{machine}" / "run.sh",
            PROJECT_ROOT / "emulators" / f"qemu-{machine}" / "run.sh",
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        f"Could not locate qemu-{machine}/run.sh (searched: {searched})"
    )


def preflight_mod_inputs(
    mod_paths: list[Path],
    loader_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate `.mod` headers and optional mlv2 loader capabilities fail-closed."""
    if not mod_paths:
        raise ValueError("At least one --mod path is required")

    parsed_mods: list[dict[str, Any]] = []
    expect_tgt1 = False
    expect_excl = False
    expect_aux = False
    for mod_path in mod_paths:
        path = Path(mod_path)
        if not path.is_file():
            raise FileNotFoundError(f"Missing .mod file: {path}")
        info = parse_smod(path.read_bytes(), filename=path.name)
        expect_tgt1 = expect_tgt1 or bool(info.has_targets)
        expect_excl = expect_excl or bool(info.has_excl)
        expect_aux = expect_aux or any(aux for _b8, _bc, aux in info.target_orils)
        parsed_mods.append(
            {
                "path": str(path),
                "name": info.name,
                "version": info.version,
                "has_targets": bool(info.has_targets),
                "has_excl": bool(info.has_excl),
                "sha256": info.sha256,
            }
        )

    loader_info: dict[str, Any] | None = None
    if loader_dir is not None:
        loader_info = validate_mlv2_build(Path(loader_dir))
        if not loader_info.get("available"):
            raise ValueError(
                f"Invalid mlv2 loader build at {loader_dir}: "
                f"{loader_info.get('error', 'unavailable')}"
            )
        if expect_tgt1 and not loader_info.get("tgt1_capable"):
            raise ValueError(
                f"Refusing TGT1 .mod with non-TGT1-capable loader at {loader_dir}"
            )
        if expect_excl and not loader_info.get("excl_capable"):
            raise ValueError(
                f"Refusing EXC1 .mod with non-EXC1-capable loader at {loader_dir}"
            )
        if expect_aux and not loader_info.get("aux_capable"):
            raise ValueError(
                f"Refusing TGT1-aux .mod with non-aux-capable loader at {loader_dir} (tgt_aux_nomatch)"
            )

    return {
        "mods": parsed_mods,
        "expect_tgt1": expect_tgt1,
        "expect_excl": expect_excl,
        "expect_aux": expect_aux,
        "loader": loader_info,
    }


def _read_ppm_tokens(data: bytes) -> tuple[int, int, int, bytes]:
    """Parse a binary P6 PPM buffer into (width, height, maxval, rgb_bytes)."""
    tokens: list[bytes] = []
    pos = 0
    length = len(data)
    while len(tokens) < 4:
        while pos < length and data[pos] in b" \t\r\n":
            pos += 1
        if pos < length and data[pos] == ord("#"):
            while pos < length and data[pos] != ord("\n"):
                pos += 1
            continue
        start = pos
        while pos < length and data[pos] not in b" \t\r\n#":
            pos += 1
        if start == pos:
            break
        tokens.append(data[start:pos])

    if len(tokens) != 4 or tokens[0] != b"P6":
        raise ValueError("Expected binary P6 PPM image")
    width = int(tokens[1])
    height = int(tokens[2])
    maxval = int(tokens[3])
    if width <= 0 or height <= 0 or maxval <= 0 or maxval > 255:
        raise ValueError(f"Unsupported PPM dimensions/maxval: {width}x{height}@{maxval}")
    if pos < length and data[pos] in b" \t\r\n":
        pos += 1
    expected_len = width * height * 3
    rgb = data[pos : pos + expected_len]
    if len(rgb) != expected_len:
        raise ValueError(
            f"Truncated PPM pixel payload: expected {expected_len} bytes, got {len(rgb)}"
        )
    return width, height, maxval, rgb


def _write_png_rgb_stdlib(png_path: Path, width: int, height: int, rgb: bytes) -> None:
    """Encode raw 8-bit RGB scanlines into a valid PNG without external deps."""
    stride = width * 3
    raw = bytearray()
    for row in range(height):
        raw.append(0)
        start = row * stride
        raw.extend(rgb[start : start + stride])
    compressed = zlib.compress(bytes(raw), level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", compressed)
        + _chunk(b"IEND", b"")
    )
    png_path.parent.mkdir(parents=True, exist_ok=True)
    png_path.write_bytes(png_bytes)


def ppm_to_png(ppm_path: Path, png_path: Path) -> dict[str, Any]:
    """Convert a QEMU `screendump` P6 PPM to PNG and return frame metrics."""
    ppm_bytes = Path(ppm_path).read_bytes()
    width, height, _, rgb = _read_ppm_tokens(ppm_bytes)
    nonblack_pixels = sum(
        1 for idx in range(0, len(rgb), 3) if rgb[idx] or rgb[idx + 1] or rgb[idx + 2]
    )

    out_path = Path(png_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image  # type: ignore[import-not-found]

        img = Image.frombytes("RGB", (width, height), rgb)
        img.save(out_path, format="PNG")
    except ImportError:
        _write_png_rgb_stdlib(out_path, width, height, rgb)

    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    return {
        "width": width,
        "height": height,
        "nonblack_pixels": nonblack_pixels,
        "sha256": digest,
        "path": str(out_path),
    }


def evaluate_mod_logs(
    mod_loader_log: str,
    mod_logs: dict[str, str] | None = None,
    *,
    expect_tgt1: bool = False,
) -> dict[str, Any]:
    """Check `mod_loader.log` and per-mod logs against fail-closed invariants."""
    errors: list[dict[str, str]] = []
    sources: dict[str, str] = {"mod_loader.log": mod_loader_log}
    if mod_logs:
        sources.update(mod_logs)

    for source_name, content in sources.items():
        for line in content.splitlines():
            match = _FAIL_TOKEN_RE.search(line)
            if match:
                errors.append(
                    {
                        "source": source_name,
                        "token": match.group(1),
                        "line": line.strip(),
                    }
                )

    missing: list[str] = []
    for required in ("core_init", "mod_on"):
        if required not in mod_loader_log:
            missing.append(required)
    if expect_tgt1 and "oril_id" not in mod_loader_log:
        missing.append("oril_id")

    return {
        "passed": (not errors and not missing),
        "errors": errors,
        "missing": missing,
        "expect_tgt1": expect_tgt1,
    }


def _serial_exec(
    serial_sock: Path,
    command: str,
    deadline: float,
) -> tuple[int, str]:
    """Execute one shell command over a Unix serial socket and capture output."""
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(1.0)
    while time.monotonic() < deadline:
        try:
            sock.connect(str(serial_sock))
            break
        except OSError:
            time.sleep(0.1)
    else:
        sock.close()
        raise TimeoutError(f"Timed out waiting for serial socket {serial_sock}")

    marker = "__QEMU_MOD_STATUS__"
    payload = f"{command}; printf '\\n{marker}:%d\\n' $?\n".encode("utf-8")
    buf = bytearray()
    try:
        sock.sendall(payload)
        pattern = re.compile(rf"{marker}:(\d+)\r?\n")
        while time.monotonic() < deadline:
            try:
                chunk = sock.recv(4096)
                if chunk:
                    buf.extend(chunk)
            except TimeoutError:
                pass
            text = buf.decode("utf-8", errors="replace")
            match = pattern.search(text)
            if match:
                rc = int(match.group(1))
                return rc, text[: match.start()]
        raise TimeoutError(f"Timed out waiting for serial command completion: {command}")
    finally:
        sock.close()


def stage_file_over_serial(
    serial_sock: Path,
    local_path: Path,
    remote_path: str,
    deadline: float,
    *,
    chunk_size: int = 768,
) -> None:
    """Stage a local binary file onto the guest over the serial console."""
    data = Path(local_path).read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    remote_dir = posixpath.dirname(remote_path) or "/"
    tmp_b64 = f"{remote_path}.b64"

    rc, out = _serial_exec(
        serial_sock,
        f"mkdir -p {remote_dir} && : > {tmp_b64}",
        deadline,
    )
    if rc != 0:
        raise RuntimeError(f"Failed creating staging target {remote_path}: {out}")

    for offset in range(0, len(encoded), chunk_size):
        piece = encoded[offset : offset + chunk_size]
        rc, out = _serial_exec(
            serial_sock,
            f"printf '%s' '{piece}' >> {tmp_b64}",
            deadline,
        )
        if rc != 0:
            raise RuntimeError(f"Failed writing b64 chunk for {remote_path}: {out}")

    rc, out = _serial_exec(
        serial_sock,
        f"base64 -d {tmp_b64} > {remote_path} && rm -f {tmp_b64}",
        deadline,
    )
    if rc != 0:
        raise RuntimeError(f"Failed decoding staged file {remote_path}: {out}")


def set_usb_vbus(qmp: Qmp, enabled: bool) -> None:
    """Toggle simulated USB VBUS on the QEMU machine via HMP."""
    hmp(qmp, f"sony_usb_vbus {1 if enabled else 0}")


def _connect_qmp(qmp_sock: Path, proc: subprocess.Popen[bytes], deadline: float) -> Qmp:
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"QEMU exited early with code {proc.returncode}")
        try:
            return Qmp(qmp_sock, deadline)
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for QMP socket {qmp_sock}")


def run_mod_test(
    *,
    body: str,
    bundle_dir: Path,
    mod_paths: list[Path],
    report_dir: Path,
    loader_dir: Path | None = None,
    tag: str | None = None,
    usb_vbus: bool = False,
    toggle_keys: list[str] | None = None,
    emulators_dir: Path | None = None,
    seconds: float = 10.0,
    skip_hash_check: bool = False,
) -> dict[str, Any]:
    """Run an end-to-end warm-snapshot mod verification pass in QEMU."""
    preflight = preflight_mod_inputs(mod_paths, loader_dir=loader_dir)
    manifest, qcow_path, resolved_tag = check_manifest(
        Path(bundle_dir),
        tag=tag,
        skip_hash_check=skip_hash_check,
    )
    run_script = resolve_emulator_run_script(body, emulators_dir=emulators_dir)

    report_root = Path(report_dir)
    report_root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(seconds, 5.0) + 60.0

    with tempfile.TemporaryDirectory(prefix="qemu_mod_test_") as tmp_str:
        tmp_dir = Path(tmp_str)
        qmp_sock = tmp_dir / "qmp.sock"
        serial_sock = tmp_dir / "serial.sock"
        overlay_src = Path(bundle_dir) / "emmc-overlay.qcow2"
        overlay_copy = tmp_dir / "emmc-overlay.qcow2"
        if overlay_src.is_file():
            shutil.copy2(overlay_src, overlay_copy)
        else:
            shutil.copy2(qcow_path, overlay_copy)

        env = os.environ.copy()
        env.update(
            {
                "QEMU_QMP_SOCK": str(qmp_sock),
                "QEMU_SERIAL_SOCK": str(serial_sock),
                "QEMU_SNAPSHOT_QCOW2": str(overlay_copy),
                "QEMU_LOADVM_TAG": resolved_tag,
            }
        )
        proc = subprocess.Popen(
            ["bash", str(run_script)],
            cwd=str(run_script.parent),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        qmp: Qmp | None = None
        try:
            qmp = _connect_qmp(qmp_sock, proc, deadline)
            hmp(qmp, f"loadvm {resolved_tag}")
            if usb_vbus:
                set_usb_vbus(qmp, True)

            if loader_dir is not None:
                for name in ("core.bin", "shim.bin", "mlv2.req"):
                    src = Path(loader_dir) / name
                    if src.is_file():
                        stage_file_over_serial(
                            serial_sock, src, f"/tmp_bt/mlv2/{name}", deadline
                        )

            for mod_path in mod_paths:
                p = Path(mod_path)
                stage_file_over_serial(
                    serial_sock, p, f"/tmp_bt/mods/{p.name}", deadline
                )

            for key in toggle_keys or []:
                hmp(qmp, f"sendkey {key}")

            if seconds > 0:
                time.sleep(seconds)

            ppm_path = tmp_dir / "osd.ppm"
            png_path = report_root / "osd.png"
            hmp(qmp, f"screendump {ppm_path}")
            osd_metrics = ppm_to_png(ppm_path, png_path)

            _, mod_loader_log = _serial_exec(
                serial_sock,
                "cat /tmp_bt/mods/mod_loader.log 2>/dev/null || true",
                deadline,
            )
            _, film_sim_log = _serial_exec(
                serial_sock,
                "cat /tmp_bt/mods/film_sim_live.log 2>/dev/null || true",
                deadline,
            )
            mod_logs: dict[str, str] = {}
            if film_sim_log.strip():
                mod_logs["film_sim_live.log"] = film_sim_log

            verdict = evaluate_mod_logs(
                mod_loader_log,
                mod_logs,
                expect_tgt1=bool(preflight["expect_tgt1"]),
            )
            report = {
                "body": body,
                "tag": resolved_tag,
                "bundle_dir": str(bundle_dir),
                "manifest_schema": manifest.get("schema_version"),
                "usb_vbus": usb_vbus,
                "preflight": preflight,
                "osd": osd_metrics,
                "verdict": verdict,
                "mod_loader_log": mod_loader_log,
                "mod_logs": mod_logs,
            }
            (report_root / "mod-test-report.json").write_text(
                json.dumps(report, indent=2) + "\n",
                encoding="utf-8",
            )
            return report
        finally:
            if qmp is not None:
                try:
                    qmp.quit(proc, timeout=5)
                finally:
                    qmp.close()
            elif proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Warm-snapshot QEMU end-to-end mod verification harness."
    )
    parser.add_argument("--body", default="a6400")
    parser.add_argument("--bundle-dir", type=Path, default=None)
    parser.add_argument("--mod", dest="mods", action="append", type=Path, required=True)
    parser.add_argument("--loader", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--tag", default=None)
    parser.add_argument("--usb-vbus", type=int, choices=(0, 1), default=0)
    parser.add_argument("--toggle-keys", default="")
    parser.add_argument("--emulators-dir", type=Path, default=None)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--skip-hash-check", action="store_true")
    args = parser.parse_args(argv)

    bundle_dir = args.bundle_dir or (default_qemu_dir() / "snapshots" / f"{args.body}-warm")
    report_dir = args.report_dir or (
        PROJECT_ROOT / "artifacts" / "qemu-mod-test" / args.body
    )
    keys = [k.strip() for k in args.toggle_keys.split(",") if k.strip()]
    report = run_mod_test(
        body=args.body,
        bundle_dir=bundle_dir,
        mod_paths=args.mods,
        report_dir=report_dir,
        loader_dir=args.loader,
        tag=args.tag,
        usb_vbus=bool(args.usb_vbus),
        toggle_keys=keys,
        emulators_dir=args.emulators_dir,
        seconds=args.seconds,
        skip_hash_check=args.skip_hash_check,
    )
    print(json.dumps(report["verdict"], indent=2))
    return 0 if report["verdict"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
