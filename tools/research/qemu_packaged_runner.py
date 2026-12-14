"""Headless QEMU runner for the packaged ``sony-a6400`` inputs (QM-1).

One parameterized entry point for later QEMU rounds. It boots the *packaged*
ILCE-6400 2.00 image set from ``emulators/qemu-a6400/data`` (never writing in
that directory), runs observer-free (no gdbstub, no TCG plugin), keeps the
established ``NFC_RFDET_IDLE=1`` convention on by default, and records a
receipt for every run: ``analysis.json``, ``serial.log``, ``driver.log`` and,
in capture mode, the SD export plus a per-file core-size/reopen check.

The ``--packaged`` preset fixes the inputs:

* data dir ``emulators/qemu-a6400/data`` (``--data-dir`` overrides it);
* ``A6400_PACKAGED_DATA_DIR``/``A6400_QEMU_DATA_DIR`` is set from the verified
  ``manifest.json`` as ``run.sh`` expects;
* the run directory is under ``--out-dir`` (``qemu-run``), and the packaged
  data directory is fingerprint-checked before and after the run.

Snapshot reuse (``docs/TCG_TRACE_WORKFLOW.md``): ``--savevm TAG
--snapshot-out PATH`` saves an HMP ``savevm`` once the guest is up and copies
the run's qcow2 out; ``--loadvm TAG --snapshot-overlay PATH`` resumes that
qcow2 and skips the cold boot.

Usage (packaged capture with a FilmPost auto-on mod)::

    python -m tools.research.qemu_packaged_runner \
        --packaged --mode capture \
        --out-dir artifacts/tests/qemu-cp42/pp8-ev0-run1 \
        --mod artifacts/tests/qemu-cp16/FilmPost_ilce6400_8257_auto.mod \
        --variant pp8-ev0 --settle 35 --polls 90 --poll-s 2.0

The receipt is evidence about this emulated boot only; it is not proof of
camera behaviour and does not turn an emulator observation into a firmware
contract.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

from project_paths import PROJECT_ROOT
from tools.research.inventory import digest
from tools.research.qemu_host import (
    DEFAULT_RTC_BASE,
    resolve_qemu_machine_dir,
    runtime_socket_base,
    validate_qemu_binary,
)
from tools.research.qemu_headless_receipt import (
    BSS_SCAN_PA,
    BSS_SCAN_SIZE,
    find_sequencer_in_ram,
    find_sequencer_table_va,
)
from tools.research.qemu_media import (
    SD_DRIVE,
    SD_NODE,
    create_sdhc_fat32_image,
    sd_image_file,
    verify_photo,
)
from tools.research.qemu_wbi_media_flows import (
    build_wbi_env,
    count_nonblack_pixels,
    export_sd_tree,
)

try:
    _EMU_A6400_DIR = resolve_qemu_machine_dir("a6400")
except FileNotFoundError:
    _EMU_A6400_DIR = PROJECT_ROOT / "emulators/qemu-a6400"
TOOLS_DIR = _EMU_A6400_DIR / "tools"
DATA_DIR = _EMU_A6400_DIR / "data"
DEFAULT_ULOGIO = PROJECT_ROOT / "artifacts/tests/ulogio-a6400-wbi.bin"
DEFAULT_LOADER = PROJECT_ROOT / "artifacts/tests/mlv2-fw200-build-1"
DEFAULT_QEMU_DIR = Path.home() / "sony-a6400-qemu-11.1.3"
SCHEMA = "qemu-packaged-run/v1"
#: Reference JPEG core sizes from E9246/E9278 (bytes from the DQT marker to EOI).
STOCK_CORE_BYTES = 620589
MOD_CORE_BYTES = 584455
#: The liveview marker run.sh prints when the packaged lens rail is up.
LIVEVIEW_MARKER = b"en144=0x1000233"
#: v1 mods do not emit dispatch markers, so a written fp_jpg is the dispatch receipt.

_REAR_PANEL = None
_MODDEV = None


def load_frontends():
    """Import the rear panel and mod tools without leaving sys.path mutated."""
    global _REAR_PANEL, _MODDEV
    if _MODDEV is None:
        if str(TOOLS_DIR) not in sys.path:
            sys.path.insert(0, str(TOOLS_DIR))
        import moddev  # noqa: PLC0415 - deliberate late import after sys.path setup

        _MODDEV = moddev
    if _REAR_PANEL is None:
        spec = importlib.util.spec_from_file_location("a6400_rear_panel", TOOLS_DIR / "rear_panel.py")
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load {TOOLS_DIR / 'rear_panel.py'}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _REAR_PANEL = mod
    return _REAR_PANEL, _MODDEV


def sha256_file(path: Path) -> str | None:
    try:
        return digest(path)
    except OSError:
        return None


def fingerprint_tree(root: Path) -> dict[str, dict[str, Any]]:
    """Recursive SHA-256 fingerprint of every regular file under ``root``.

    The earlier version recorded only the direct children's ``mtime_ns``/``size``
    yet the receipt reported a depth-2 whole-directory "unchanged" claim, which
    the packaged tree does not support (the files that matter, ``emmc.img`` and
    ``av-cam.bin``, sit at the top level but a nested write would have escaped
    the check).  Content digests are the only fingerprint that supports the
    claim.  Measured cost on the packaged tree (9 files, 2,173,560,643 B):
    1.1-1.3 s per call on the 2026-11-30 host.
    """
    out: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        stat = path.stat()
        out[path.relative_to(root).as_posix()] = {
            "size": stat.st_size,
            "sha256": sha256_file(path),
        }
    return out


def fingerprint_summary(tree: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Whole-tree digest plus the honest scope metadata recorded in the receipt."""
    tree_hash = hashlib.sha256()
    for name in sorted(tree):
        tree_hash.update(name.encode("utf-8") + b"\0")
        tree_hash.update(str(tree[name].get("sha256") or "").encode("utf-8") + b"\0")
    return {
        "algorithm": "sha256",
        "depth": "recursive",
        "files": len(tree),
        "bytes": sum(int(entry.get("size") or 0) for entry in tree.values()),
        "sha256": tree_hash.hexdigest(),
    }


def refuse_inside_data_dir(path: Path, data_dir: Path, label: str) -> Path:
    """Resolve a writable path and refuse one inside the packaged data dir.

    Every destination this runner or QEMU can write goes through here: the
    receipt directory, the ``savevm`` copy, the ``loadvm`` overlay and the SD
    image (the guest writes it in capture mode).
    """
    resolved = Path(path).resolve()
    if resolved == data_dir or data_dir in resolved.parents:
        raise SystemExit(f"refusing to write {label} inside the packaged data dir: {resolved}")
    return resolved


def resolve_output_paths(args: argparse.Namespace, data_dir: Path) -> dict[str, Path | None]:
    """Resolve every writable destination and refuse any inside ``data_dir``.

    The SD image is validated as a regular file first (``sd_image_file``), so a
    device node is rejected before anything can digest or open it.
    """
    paths: dict[str, Path | None] = {
        "out": refuse_inside_data_dir(args.out_dir, data_dir, "--out-dir"),
        "snapshot_out": None,
        "overlay": None,
        "sd": None,
    }
    if args.snapshot_out is not None:
        paths["snapshot_out"] = refuse_inside_data_dir(
            args.snapshot_out, data_dir, "--snapshot-out")
    if args.snapshot_overlay is not None:
        paths["overlay"] = refuse_inside_data_dir(
            args.snapshot_overlay, data_dir, "--snapshot-overlay")
    if args.sd_image is not None:
        try:
            sd = sd_image_file(args.sd_image)
        except ValueError as exc:
            raise SystemExit(str(exc))
        paths["sd"] = refuse_inside_data_dir(sd, data_dir, "--sd-image")
    return paths


def resolve_packaged_data_dir(data_dir: Path | None) -> Path:
    """Resolve and verify a packaged input directory (manifest.json required)."""
    resolved = (data_dir or DATA_DIR).resolve()
    manifest = resolved / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"packaged data dir has no manifest.json: {resolved}")
    return resolved


def jpeg_core_size(path: Path) -> dict[str, Any]:
    """Return the largest DQT..EOI span, i.e. the main image core.

    The camera's JPEG carries an Exif thumbnail (and, in the modded file, a second
    appended image), so the first DQT/last EOI are not the main image.  The main
    core is the widest DQT..EOI span; E9278 measured it as 584,455 B (mod) and
    620,589 B (stock) with DQT at 100,352 and EOI at 684,805.
    """
    data = path.read_bytes()
    dqts = [i for i in range(len(data) - 1) if data.startswith(b"\xff\xdb", i)]
    spans = []
    for dqt in dqts:
        sofs = [i for marker in (b"\xff\xc0", b"\xff\xc1", b"\xff\xc2")
                for i in [data.find(marker, dqt)] if i > 0]
        if not sofs:
            continue
        sof = min(sofs)
        sos = data.find(b"\xff\xda", sof)
        eoi = data.find(b"\xff\xd9", sos + 2) if sos > 0 else -1
        # A valid image keeps its SOF/SOS/EOI before the next image's DQT segment.
        nxt = next((d for d in dqts if d > sos), len(data))
        if 0 < dqt < sof < sos < eoi < nxt:
            spans.append((eoi + 2 - dqt, dqt, eoi))
    core, dqt, eoi = max(spans) if spans else (None, None, None)
    return {"file_bytes": len(data), "dqt_offset": dqt, "eoi_offset": eoi,
            "core_bytes": core, "dqt_offsets": dqts}


def fault_info(serial: Path, driver: Path) -> dict[str, Any]:
    """The fault block used by the QM-4 receipts (monitor/__bug/watchdog)."""
    raw = serial.read_bytes() if serial.exists() else b""
    mon = raw.find(b"Entering exception monitor")
    fault_ts = None
    bug = ""
    if mon >= 0:
        seg = raw[max(0, mon - 8000):mon]
        stamps = re.findall(rb"\[\s*(\d+)\.(\d+)\]", seg)
        if stamps:
            fault_ts = float(stamps[-1][0] + b"." + stamps[-1][1])
        for line in seg.splitlines():
            if b"__bug" in line or b"nfc_rsrc_event_" in line:
                bug = line.decode("latin1").strip()[:160]
                break
    text = driver.read_text(errors="replace") if driver.exists() else ""
    return {"monitor": mon >= 0, "monitor_offset": mon, "fault_ts": fault_ts,
            "bug_line": bug, "watchdog": "cxd4115-wdt" in text,
            "banners": raw.count(b"built-in shell (ash)")}


class PackagedSession:
    """One headless packaged boot (QMP + serial console + a disposable overlay)."""

    def __init__(self, out: Path, data_dir: Path, *, sd_image: Path | None = None,
                 loader: Path | None = None, mod: Path | None = None,
                 extra_mods: list[Path] | None = None,
                 norandmaps: bool = True, nfc_rfdet_idle: bool = True,
                 attach_sd: bool = True,
                 snapshot_overlay: Path | None = None, loadvm: str | None = None,
                 timeout_s: float = 600.0):
        self.out = out.resolve()
        self.data_dir = data_dir.resolve()
        if sd_image is not None:
            refuse_inside_data_dir(sd_image, self.data_dir, "--sd-image")
        self.sd = sd_image_file(sd_image) if sd_image is not None else None
        self.loader = loader
        self.mod = mod
        self.extra_mods = list(extra_mods) if extra_mods else []
        self.norandmaps = norandmaps
        self.nfc_rfdet_idle = nfc_rfdet_idle
        self.attach_sd = attach_sd
        if snapshot_overlay is not None:
            refuse_inside_data_dir(snapshot_overlay, self.data_dir, "--snapshot-overlay")
            snapshot_overlay = Path(snapshot_overlay).resolve()
        self.snapshot_overlay = snapshot_overlay
        self.loadvm = loadvm
        self.timeout_s = timeout_s
        self.proc: subprocess.Popen | None = None
        self.qmp = None
        self.console = None
        self.sock_dir: Path | None = None
        self.env: dict[str, str] = {}
        self.staged: dict[str, tuple[str, Path]] = {}
        self.table_va: int | None = None
        self.driver_log: Path | None = None

    def __enter__(self) -> "PackagedSession":
        rear_panel, moddev = load_frontends()
        self.out.mkdir(parents=True, exist_ok=True)
        sock_base = runtime_socket_base()
        sock_base.mkdir(parents=True, exist_ok=True)
        self.sock_dir = Path(tempfile.mkdtemp(prefix="a6400-packaged-", dir=str(sock_base)))
        qmp_sock = self.sock_dir / "qmp.sock"
        ser_sock = self.sock_dir / "serial.sock"
        sd = self.sd
        if self.attach_sd:
            if sd is None:
                sd = self.out / "sd_capture.img"
                if not sd.exists():
                    create_sdhc_fat32_image(sd, size_gib=4)
                self.sd = sd
        else:
            sd = None
        self.env = build_wbi_env(
            run_dir=self.out / "qemu-run",
            sd_image=sd or (self.out / "no-sd.img"),
            sd_sha256=digest(sd) if sd is not None else "0" * 64,
            qmp_sock=qmp_sock,
            ser_sock=ser_sock,
            ulogio=DEFAULT_ULOGIO if DEFAULT_ULOGIO.is_file() else None,
            data_dir=self.data_dir,
        )
        if sd is None:
            # A writable raw SD blockdev blocks savevm/loadvm ("does not support
            # snapshots"), so a boot-only snapshot run boots without the card.
            self.env.pop("SD_IMAGE", None)
            self.env.pop("SD_SHA256", None)
        # build_wbi_env sets NFC_RFDET_IDLE=1; --no-nfc-rfdet-idle must turn it off again.
        self.env["NFC_RFDET_IDLE"] = "1" if self.nfc_rfdet_idle else "0"
        if self.norandmaps:
            self.env["EXTRA"] = "norandmaps"
        if self.snapshot_overlay is not None:
            self.env["SNAPSHOT_OVERLAY"] = str(self.snapshot_overlay.resolve())
        if self.loadvm:
            self.env["LOADVM"] = self.loadvm
        self.staged = {}
        if self.loader is not None:
            stage = self.out / "stage"
            stage.mkdir(exist_ok=True)
            shutil.copy(self.loader / "mlv2_guard_arm", stage / "MLV2GRD.ELF")
            shutil.copy(self.loader / "mlv2.req", stage / "MLV2.REQ")
            extra = []
            if self.mod is not None:
                shutil.copy(self.mod, stage / "FILMPOST.MOD")
                extra.append((stage / "FILMPOST.MOD", "FILMPOST.MOD"))
                self.staged[f"/tmp_bt/mods/{self.mod.name}"] = ("FILMPOST.MOD", self.mod)
            self.env["SETTING_FILES"] = moddev.setting_files(
                stage / "MLV2GRD.ELF", stage / "MLV2.REQ", extra)
            self.staged[moddev.GUEST_GUARD] = (moddev.GUARD_NAME, stage / "MLV2GRD.ELF")
            self.staged[moddev.GUEST_REQ] = (moddev.REQ_NAME, stage / "MLV2.REQ")

        self.driver_log = self.out / "driver.log"
        log = open(self.driver_log, "wb")
        self._log = log
        self.proc = subprocess.Popen(
            ["bash", str(PROJECT_ROOT / "emulators/qemu-a6400/run.sh")],
            cwd=str(PROJECT_ROOT), env=self.env, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
        self.qmp = rear_panel.Qmp(qmp_sock, self.proc)
        self.qmp.socket.settimeout(60.0)
        self.console = moddev.Console(ser_sock, self.out / "serial.log", self.proc)
        if self.loadvm:
            # A resumed machine does not re-print the boot banner, so probe the shell.
            ready = self.console.wait_for(b"built-in shell (ash)", 20) >= 0
            for _ in range(30 if not ready else 0):
                out = self.console.run("echo resume-probe", 10)
                if out and "resume-probe" in out:
                    ready = True
                    break
                time.sleep(1)
            if not ready:
                raise RuntimeError("resumed guest shell did not answer")
        elif self.console.wait_for(b"built-in shell (ash)", self.timeout_s) < 0:
            raise RuntimeError("guest shell did not start")
        try:
            self.table_va, _ = find_sequencer_table_va(self.data_dir / "av-cam.bin")
        except (OSError, ValueError):
            self.table_va = None
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.qmp is not None:
                self.qmp.command("quit")
        except Exception:
            pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        try:
            self._log.close()
        except Exception:
            pass
        if self.sock_dir is not None:
            shutil.rmtree(self.sock_dir, ignore_errors=True)

    # --- guest helpers -------------------------------------------------------
    def sh(self, command: str, timeout: float = 60) -> str:
        out = self.console.run(command, timeout)
        if out is None:
            raise RuntimeError(f"guest shell did not answer: {command[:80]}")
        return out

    def read_maps(self) -> dict[str, Any]:
        """Record libmpr's live mapping (the 8257 hook base evidence)."""
        pid_out = self.sh("grep -l libmpr.so /proc/[0-9]*/maps")
        pid = None
        for token in (pid_out or "").replace("\n", " ").split():
            if token.startswith("/proc/") and token.endswith("/maps"):
                pid = token.split("/")[2]
                break
        result: dict[str, Any] = {"pid": pid}
        if pid is None:
            return result
        maps = self.sh(f"grep libmpr.so /proc/{pid}/maps")
        result["maps"] = maps
        for line in (maps or "").splitlines():
            parts = line.split()
            if len(parts) < 6 or "libmpr.so" not in parts[-1]:
                continue
            if parts[1] in ("r-xp", "rwxp"):
                start = int(parts[0].split("-")[0], 16)
                result.setdefault("segments", []).append({"line": line.strip(),
                                                          "start": f"0x{start:08x}"})
                if "libmpr_base" not in result:
                    result["libmpr_base"] = f"0x{start:08x}"
                    result["libmpr_line"] = line.strip()
        return result

    def last_ts(self) -> float | None:
        path = self.out / "serial.log"
        if not path.exists():
            return None
        stamps = re.findall(rb"\[\s*(\d+)\.(\d+)\]", path.read_bytes())
        if not stamps:
            return None
        return float(stamps[-1][0] + b"." + stamps[-1][1])

    def press(self, control: str, settle: float = 2.0) -> None:
        rear_panel, _ = load_frontends()
        rear_panel.press_control(self.qmp, control)
        if settle:
            time.sleep(settle)

    def screendump(self, tag: str) -> tuple[Path, int]:
        ppm = self.out / f"{tag}.ppm"
        self.qmp.command("screendump", filename=str(ppm), device="vph", head=0)
        return ppm, count_nonblack_pixels(ppm)

    def wait_liveview(self, timeout: float = 300.0) -> dict[str, Any]:
        """Serial-only readiness gate (no early QMP screendump: VPH can deadlock)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = self.driver_log.read_text(errors="replace") if self.driver_log.exists() else ""
            if "[AIF-LV]" in text and "en144=0x1000233" in text:
                break
            time.sleep(2)
        else:
            raise TimeoutError("no [AIF-LV] / en144=0x1000233 liveview line in driver.log")
        checkpoint = 0
        for _ in range(90):
            out = self.sh("grep -c SetContentTarget /proc/snsc_boot_time", 30)
            for line in reversed((out or "").splitlines()):
                if line.strip().isdigit():
                    checkpoint = int(line.strip())
                    break
            if checkpoint > 0:
                return {"liveview": True, "content_target": checkpoint}
            time.sleep(2)
        raise TimeoutError("SetContentTarget checkpoint not reached")

    def read_sequencer(self) -> dict | None:
        if self.table_va is None:
            return None
        dump = self.sock_dir / "bss.bin"
        self.qmp.command("pmemsave", val=BSS_SCAN_PA, size=BSS_SCAN_SIZE, filename=str(dump))
        return find_sequencer_in_ram(dump.read_bytes(), self.table_va)

    def save_snapshot(self, tag: str, dest: Path) -> dict[str, Any]:
        dest = refuse_inside_data_dir(dest, self.data_dir, "--snapshot-out")
        result = self.qmp.command("human-monitor-command", **{"command-line": f"savevm {tag}"})
        if isinstance(result, str) and "error" in result.lower():
            raise RuntimeError(f"savevm {tag} failed: {result.strip()}")
        overlay = self.out / "qemu-run" / "emmc-overlay.qcow2"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(overlay, dest)
        return {"tag": tag, "path": str(dest), "sha256": digest(dest),
                "size": dest.stat().st_size, "qmp": result}

    # --- mod staging ---------------------------------------------------------
    def load_mod(self, out: Path) -> dict[str, Any]:
        """Install MLV2 and open the MENU until the auto-on mod(s) are enabled."""
        rear_panel, moddev = load_frontends()
        if self.loader is None:
            raise RuntimeError("load_mod needs a loader build")
        mods = ([self.mod] if self.mod else []) + list(self.extra_mods)
        dev = moddev.ModDev(self.console, self.loader, mods,
                            nudge=lambda: rear_panel.press_control(self.qmp, "menu"),
                            staged=self.staged)
        dev.wait_menu(240)
        dev.install()
        result: dict[str, Any] = {"installed": True, "mods": [str(m) for m in mods],
                                  "events": list(dev.status.get("events", []))}

        def read(tag: str) -> str:
            text = self.sh("cat /tmp_bt/mods/mod_loader.log 2>/dev/null") or ""
            (out / f"mod_loader_{tag}.log").write_text(text)
            return text

        def mod_log(tag: str) -> str:
            text = self.sh("cat /tmp_bt/mods/film_post.log 2>/dev/null") or ""
            (out / f"film_post_{tag}.log").write_text(text)
            return text

        text = ""
        need = max(1, len(mods))
        for attempt in range(3):
            self.press("menu", settle=6)
            text = read(f"open{attempt + 1}")
            if text.count("auto_on") >= need or (need == 1 and "mod_on" in text):
                break
            self.press("menu", settle=3)
        result["loader_log"] = text
        result["core_load"] = "core_load" in text
        result["auto_on"] = "auto_on" in text
        result["mod_on"] = "mod_on" in text
        fp = mod_log("on")
        result["fp_on"] = "fp_on" in fp
        result["film_post_on_log"] = fp
        live_log = (self.sh("cat /tmp_bt/mods/film_sim_live.log 2>/dev/null") or "").strip()
        if live_log:
            frs_magic = (self.sh("dd if=/tmp_bt/mods/fuji_recipe_state.bin bs=1 count=4 2>/dev/null") or "").strip()
            ls_out = (self.sh("ls -l /tmp_bt/mods/fuji_recipe_state.bin 2>/dev/null") or "").strip()
            frs_bytes = 32 if re.search(r"\b32\b", ls_out) else 0
            result["live_picker"] = {
                "log": live_log,
                "frs_magic": frs_magic,
                "frs_bytes": frs_bytes,
                "frs_magic_ok": frs_magic == "FRC1" and frs_bytes == 32,
            }
        self.press("menu", settle=4)
        return result

    # --- capture -------------------------------------------------------------
    def insert_sd(self) -> bool:
        drives = [d for d in self.qmp.command("query-block") if d.get("device") == SD_DRIVE]
        if len(drives) != 1 or not drives[0].get("qdev"):
            raise RuntimeError(f"expected one {SD_DRIVE} drive, got {drives}")
        self.qmp.command("blockdev-insert-medium", id=drives[0]["qdev"],
                         **{"node-name": SD_NODE})
        return self.console.wait_for(b"MMCD_IOCTL_MOUNT] END", 30) >= 0

    def hold_shutter(self, half_s: float = 1.5, full_s: float = 1.5) -> None:
        def ev(qcode: str, down: bool) -> None:
            self.qmp.command("input-send-event", events=[
                {"type": "key", "data": {"key": {"type": "qcode", "data": qcode}, "down": down}}])

        ev("s", True)
        time.sleep(half_s)
        ev("spc", True)
        time.sleep(full_s)
        ev("spc", False)
        ev("s", False)

    def eject_sd(self) -> None:
        drives = [d for d in self.qmp.command("query-block") if d.get("device") == SD_DRIVE]
        self.qmp.command("blockdev-remove-medium", id=drives[0]["qdev"])
        time.sleep(1.0)


def capture(session: PackagedSession, out: Path, sd: Path, *, settle: float,
            polls: int, poll_s: float,
            post_fp_wait: float = 12.0,
            shutter_uptime: tuple[float, float] | None = None) -> dict[str, Any]:
    """QM-4-style capture: settle, shutter, poll the mod log, export, verify."""
    before = out / "export_before"
    after = out / "export_after"
    shutil.rmtree(before, ignore_errors=True)
    shutil.rmtree(after, ignore_errors=True)
    export_sd_tree(sd, before)
    # Keep the cp29 sequence: read the guest mapping before the insert. Besides the
    # receipt, the command time is part of the timing that lands the shutter in the
    # documented ~19-22 s mod-enabled capture window (E9238).
    maps = session.read_maps()
    t0 = time.monotonic()
    inserted = session.insert_sd()
    mount_ts = session.last_ts()
    pre_shutter_uptime = None
    if shutter_uptime is not None:
        # Fire inside the documented capture window instead of after a fixed wall sleep:
        # mod-enabled boots accept the release at ~19-22 s guest (E9238), and the boot
        # duration varies by ~2 s, so a fixed settle straddles the window.
        lo, hi = shutter_uptime
        deadline = time.monotonic() + 180.0
        while time.monotonic() < deadline:
            text = session.sh("cat /proc/uptime", 10).strip().split()
            try:
                pre_shutter_uptime = float(text[0])
            except (IndexError, ValueError):
                pre_shutter_uptime = None
            if pre_shutter_uptime is not None and pre_shutter_uptime >= lo:
                break
            time.sleep(0.5)
        else:
            raise TimeoutError(f"guest uptime never reached {lo} s before the shutter")
        if pre_shutter_uptime is not None and pre_shutter_uptime > hi:
            (out / "shutter-window-missed.txt").write_text(
                f"fired at {pre_shutter_uptime} s, above the {lo}-{hi} s window\n")
    else:
        time.sleep(settle)
    gate_s = round(time.monotonic() - t0, 2)
    session.hold_shutter()
    time.sleep(1.0)
    shutter_ts = session.last_ts()
    wall_shutter = round(time.monotonic() - t0, 2)
    fp = ""
    poll_rows = []
    uptime = ""
    serial_path = session.out / "serial.log"
    for idx in range(polls):
        time.sleep(poll_s)
        if serial_path.exists() and b"Entering exception monitor" in serial_path.read_bytes():
            poll_rows.append({"idx": idx, "wall": round(time.monotonic() - t0, 2),
                              "uptime": "", "text": "",
                              "note": "guest entered the exception monitor; polling stopped"})
            break
        try:
            text = session.console.run(
                "cat /proc/uptime 2>/dev/null; cat /tmp_bt/mods/film_post.log 2>/dev/null", 5) or ""
        except Exception:
            text = ""
        up = ""
        body = text
        if text:
            lines = text.splitlines()
            for k, line in enumerate(lines[:3]):
                if re.match(r"^\d+\.\d+\s+\d+\.\d+\s*$", line.strip()):
                    up = line.strip()
                    body = "\n".join(lines[k + 1:])
                    break
        poll_rows.append({"idx": idx, "wall": round(time.monotonic() - t0, 2),
                          "uptime": up, "text": body})
        if up and not uptime:
            uptime = up
        if body:
            fp = body
            (out / f"film_post_poll_{idx:02d}.log").write_text(up + "\n" + body + "\n")
            if "fp_jpg" in body:
                break
    (out / "polls.json").write_text(json.dumps(poll_rows, indent=1) + "\n")
    time.sleep(post_fp_wait if "fp_jpg" in fp else 2.0)
    try:
        session.eject_sd()
    except Exception as exc:  # the export below still records what landed
        (out / "eject-error.txt").write_text(str(exc))
    export_sd_tree(sd, after)
    try:
        photo = verify_photo(before, after)
    except ValueError as exc:
        photo = {"error": str(exc)}
    reopen = None
    if "path" in photo:
        exported = after / photo["path"]
        reopen = {"path": str(exported), "sha256": sha256_file(exported),
                  **jpeg_core_size(exported)}
        try:
            from PIL import Image

            with Image.open(exported, formats=("JPEG",)) as image:
                image.load()
                reopen["width"], reopen["height"] = image.size
            reopen["decoded"] = True
        except Exception as exc:
            reopen["decoded"] = False
            reopen["error"] = str(exc)
    fp_jpg = next((row for row in poll_rows if "fp_jpg" in row["text"]), None)
    mmaps = [int(m, 16) for m in re.findall(r"mm=([0-9a-f]{8})", fp)]
    return {
        "sd_inserted": inserted, "mount_ts": mount_ts, "shutter_ts": shutter_ts,
        "wall_shutter": wall_shutter, "gate_s": gate_s, "settle": settle,
        "pre_shutter_uptime": pre_shutter_uptime,
        "shutter_uptime_window": list(shutter_uptime) if shutter_uptime else None,
        "uptime_first": uptime, "polls": len(poll_rows), "photo": photo,
        "maps": maps, "reopen": reopen, "film_post_log": fp,
        "fp_jpg_lines": fp.count("fp_jpg #"),
        "fp_jpg_uptime": fp_jpg["uptime"] if fp_jpg else None,
        "fp_jpg_poll": fp_jpg["idx"] if fp_jpg else None,
        "total_mmap_max": max(mmaps) if mmaps else None,
        "total_mmap_limit_ok": bool(mmaps) and max(mmaps) <= 0x480000,
        "sd_sha256": digest(sd),
    }


def write_analysis(out: Path, analysis: dict[str, Any]) -> None:
    text = json.dumps(analysis, indent=2) + "\n"
    (out / "analysis.json").write_text(text)
    (out / "receipt.json").write_text(text)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="qemu_packaged_runner",
        description="Headless packaged sony-a6400 QEMU runner (QM-1)")
    ap.add_argument("--out-dir", "--report-dir", dest="out_dir", type=Path, required=True,
                    help="receipt directory (must not be inside the packaged data dir)")
    ap.add_argument("--packaged", action="store_true",
                    help="fix the packaged input preset (emulators/qemu-a6400/data)")
    ap.add_argument("--data-dir", "--inputs", dest="data_dir", type=Path, default=None,
                    help="use this packaged directory instead of --packaged's default")
    ap.add_argument("--mode", choices=("boot", "capture"), default="boot")
    ap.add_argument("--mod", type=Path, default=None, help="mod to stage and load")
    ap.add_argument("--extra-mod", dest="extra_mods", action="append", type=Path, default=[],
                    help="additional .mod to push/load alongside --mod (repeatable)")
    ap.add_argument("--loader", type=Path, default=None,
                    help="MLV2 build dir (default: the fw200 build when --mod is given)")
    ap.add_argument("--no-loader", action="store_true", help="do not stage MLV2")
    ap.add_argument("--sd-image", type=Path, default=None,
                    help="reuse this SD image instead of creating one under --out-dir")
    ap.add_argument("--norandmaps", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--nfc-rfdet-idle", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--settle", type=float, default=34.0)
    ap.add_argument("--shutter-uptime", metavar="MIN:MAX", default=None,
                    help="fire when /proc/uptime reaches MIN guest seconds (MOD:MAX only "
                         "records a missed window); overrides --settle")
    ap.add_argument("--polls", type=int, default=90,
                    help="poll count after the shutter (default 90; a 42 s encode is normal)")
    ap.add_argument("--poll-s", type=float, default=2.0)
    ap.add_argument("--post-fp-wait", type=float, default=12.0,
                    help="seconds to wait after fp_jpg appears before ejecting SD (default 12.0)")
    ap.add_argument("--variant", default=None, help="free label recorded in the receipt")
    ap.add_argument("--lut", type=Path, default=None,
                    help="host LUT artifact this run is labelled with (recorded by hash)")
    ap.add_argument("--savevm", metavar="TAG", default=None)
    ap.add_argument("--snapshot-out", type=Path, default=None,
                    help="copy the saved qcow2 here (default: <out>/snapshot-<TAG>.qcow2)")
    ap.add_argument("--loadvm", metavar="TAG", default=None)
    ap.add_argument("--snapshot-overlay", type=Path, default=None)
    ap.add_argument("--timeout", "--seconds", dest="timeout", type=float, default=600.0)
    ap.add_argument("--emulators-dir", type=Path, default=None)
    ap.add_argument("--qemu-dir", type=Path, default=None)
    ap.add_argument("--rtc-base", default=DEFAULT_RTC_BASE)
    ap.add_argument("--skip-abi-check", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = resolve_packaged_data_dir(args.data_dir)
    paths = resolve_output_paths(args, data_dir)
    out = paths["out"]
    snapshot_out = paths["snapshot_out"]
    snapshot_overlay = paths["overlay"]
    sd_image = paths["sd"]
    if args.loadvm and snapshot_overlay is None:
        raise SystemExit("--loadvm needs --snapshot-overlay")
    loader = None
    extra_mods = [p.resolve() for p in args.extra_mods]
    if not args.no_loader and (args.mod is not None or extra_mods or args.mode == "capture"):
        loader = (args.loader or DEFAULT_LOADER).resolve()
        if not (loader / "core.bin").is_file():
            raise SystemExit(f"MLV2 loader build is incomplete: {loader}")
    mod = args.mod.resolve() if args.mod is not None else None
    if mod is not None and not mod.is_file():
        raise SystemExit(f"mod not found: {mod}")
    for em in extra_mods:
        if not em.is_file():
            raise SystemExit(f"extra mod not found: {em}")
    if (mod is not None or extra_mods) and args.no_loader:
        raise SystemExit("--mod / --extra-mod needs the MLV2 loader (drop --no-loader)")
    shutter_uptime = None
    if args.shutter_uptime:
        try:
            lo_s, hi_s = args.shutter_uptime.split(":", 1)
            shutter_uptime = (float(lo_s), float(hi_s))
        except ValueError:
            raise SystemExit("--shutter-uptime is MIN:MAX guest seconds")
        if shutter_uptime[0] <= 0 or shutter_uptime[1] < shutter_uptime[0]:
            raise SystemExit("--shutter-uptime needs 0 < MIN <= MAX")

    out.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    data_before = fingerprint_tree(data_dir)
    qemu_dir = Path(getattr(args, "qemu_dir", None) or os.environ.get("A6400_QEMU_DIR", str(DEFAULT_QEMU_DIR)))
    qemu_bin = qemu_dir / "build" / "qemu-system-arm"
    if not getattr(args, "skip_abi_check", False) and qemu_bin.is_file():
        validate_qemu_binary(qemu_bin, expected_version_prefix="11.1.")
    analysis: dict[str, Any] = {
        "schema": SCHEMA, "started_at": started, "mode": args.mode,
        "variant": args.variant, "packaged": args.data_dir is None,
        "data_dir": str(data_dir), "data_dir_fingerprint": fingerprint_summary(data_before),
        "lut": {"path": str(args.lut.resolve()), "sha256": sha256_file(args.lut)} if args.lut else None,
        "qemu": {"binary": str(qemu_bin), "sha256": sha256_file(qemu_bin)},
        "machine": "sony-a6400",
        "env": {"NFC_RFDET_IDLE": "1" if args.nfc_rfdet_idle else "0",
                "norandmaps": args.norandmaps, "observer_free": True,
                "gdbstub": False, "tcg_plugin": False},
        "inputs": {
            "mod": {"path": str(mod), "sha256": sha256_file(mod)} if mod else None,
            "extra_mods": [{"path": str(em), "sha256": sha256_file(em)} for em in extra_mods],
            "loader": str(loader) if loader else None,
            "ulogio": {"path": str(DEFAULT_ULOGIO), "sha256": sha256_file(DEFAULT_ULOGIO)}
            if DEFAULT_ULOGIO.is_file() else None,
        },
    }
    if args.loadvm:
        analysis["snapshot"] = {"loadvm": args.loadvm,
                                "overlay": str(snapshot_overlay),
                                "overlay_sha256": sha256_file(snapshot_overlay)}
    rc = 0
    try:
        with PackagedSession(out, data_dir, sd_image=sd_image,
                             loader=loader, mod=mod, extra_mods=extra_mods,
                             norandmaps=args.norandmaps,
                             nfc_rfdet_idle=args.nfc_rfdet_idle,
                             attach_sd=(args.mode == "capture" or sd_image is not None),
                             snapshot_overlay=snapshot_overlay,
                             loadvm=args.loadvm, timeout_s=args.timeout) as session:
            analysis["run_dir"] = str(out / "qemu-run")
            analysis["serial"] = str(out / "serial.log")
            analysis["driver"] = str(session.driver_log)
            if args.loadvm:
                analysis["ui"] = {"liveview": None, "content_target": None,
                                  "mode": "resumed", "host_uptime": session.sh("cat /proc/uptime", 20)}
            else:
                analysis["ui"] = session.wait_liveview(args.timeout)
            analysis["guest_uptime"] = session.sh("cat /proc/uptime", 20).strip()
            analysis["sequencer"] = session.read_sequencer()
            if args.savevm:
                dest = snapshot_out or (out / f"snapshot-{args.savevm}.qcow2")
                analysis["snapshot"] = session.save_snapshot(args.savevm, dest)
            if mod is not None or extra_mods:
                analysis["loader"] = session.load_mod(out)
            if args.mode == "capture":
                analysis["capture"] = capture(session, out, session.sd, settle=args.settle,
                                              polls=args.polls, poll_s=args.poll_s,
                                              post_fp_wait=args.post_fp_wait,
                                              shutter_uptime=shutter_uptime)
    except Exception as exc:  # keep a receipt for failed runs
        analysis["error"] = f"{type(exc).__name__}: {exc}"
        rc = 1
    finally:
        data_after = fingerprint_tree(data_dir)
        analysis["data_dir_unchanged"] = data_before == data_after
        analysis["data_dir_fingerprint_after"] = fingerprint_summary(data_after)
        if data_before != data_after:
            analysis["data_dir_diff"] = {
                name: {"before": data_before.get(name), "after": data_after.get(name)}
                for name in sorted(set(data_before) | set(data_after))
                if data_before.get(name) != data_after.get(name)}
        analysis["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        cap = analysis.get("capture") or {}
        fault = fault_info(out / "serial.log", out / "driver.log")
        analysis["fault"] = fault
        capture_ok = bool(cap.get("photo") and "path" in (cap.get("photo") or {}))
        fault_clean = not fault.get("monitor") and not fault.get("watchdog")
        if rc:
            analysis["result"] = "error"
        elif args.mode == "boot":
            analysis["result"] = "pass"
        elif capture_ok and fault_clean:
            analysis["result"] = "pass"
        elif capture_ok:
            analysis["result"] = "capture-with-fault"
        else:
            analysis["result"] = "no-capture"
        if args.mode == "capture":
            analysis["comparison"] = {
                "stock_core_bytes": STOCK_CORE_BYTES, "mod_core_bytes": MOD_CORE_BYTES,
                "observed_core_bytes": ((cap.get("reopen") or {}).get("core_bytes")),
                "matches_mod_core": ((cap.get("reopen") or {}).get("core_bytes")) == MOD_CORE_BYTES,
                "matches_stock_core": ((cap.get("reopen") or {}).get("core_bytes")) == STOCK_CORE_BYTES}
        write_analysis(out, analysis)
    summary = {k: analysis.get(k) for k in
               ("schema", "mode", "variant", "result", "fault", "data_dir_unchanged")}
    if analysis.get("capture"):
        summary["capture"] = {k: analysis["capture"].get(k) for k in
                              ("shutter_ts", "fp_jpg_lines", "photo", "reopen")}
    print(json.dumps(summary, indent=1)[:4000], flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
