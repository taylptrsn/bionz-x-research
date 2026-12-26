"""Offline unit tests for the BIONZ X Mod Manager engine, SD sync, and WebView2/HTTP bridge."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.camera_service import (
    MLV2_HOOKS,
    REF_TESTCMD_BASE,
    REF_VIEW_BASE,
    TARGET_MLV2_LAYOUTS,
    CameraService,
)
from src.a6400.mod_manager.catalog import (
    MAX_ACTIVE_RUNTIME_MODS,
    build_catalog,
    import_custom_mod_bytes,
    remove_custom_mod,
)
from src.a6400.mod_manager.sd_sync import execute_sd_sync, list_sd_drives, plan_sd_sync
from src.a6400.mod_manager.smod import (
    SMOD_MAGIC,
    SMOD_V2_NO_FIXUP,
    SmodError,
    fnv1a_32,
    parse_smod,
    validate_mod_filename,
)
from src.a6400.mod_manager import tools_bundle
from src.a6400.mod_manager.tools_bundle import (
    ensure_arrivederci_v5,
    ensure_mlv2_release,
    find_pmca_dir,
    resolve_mlv2_build,
    validate_mlv2_build,
)
from tools.mod_manager_gui import ModManagerApi, create_web_server


def _make_smod_v2(
    name: str = "Test Mod",
    code: bytes = b"\x70\x47\x00\xbf",
    hooks: list[tuple[int, bytes, bytes]] | None = None,
    flags: int = 0,
) -> bytes:
    hooks = hooks or []
    hdr = struct.pack(
        "<III32s6I",
        SMOD_MAGIC,
        2,
        flags,
        name.encode("ascii")[:31],
        len(code),
        fnv1a_32(code),
        0,
        0,
        0,
        len(hooks),
    )
    blob = bytearray(hdr)
    for target, orig, tmpl in hooks:
        blob += struct.pack(
            "<IBB2x16s16s",
            target,
            len(orig),
            SMOD_V2_NO_FIXUP,
            orig.ljust(16, b"\x00"),
            tmpl.ljust(16, b"\x00"),
        )
    return bytes(blob) + code


def _create_fake_mlv2_dir(
    path: Path,
    *,
    reload_capable: bool = True,
    tgt1_capable: bool = True,
    corrupt: bool = False,
) -> dict[str, object]:
    path.mkdir(parents=True, exist_ok=True)
    core = b"MLCR" + (b"/tmp_bt/mlv2/reload\x00" if reload_capable else b"\x00" * 24)
    if tgt1_capable:
        core += b"oril_id\x00ctx_v4_migrated\x00tgt_aux_nomatch\x00"
    entries = (0x05662A19, 0x05662A69, 0x05662A79)
    req = struct.pack("<4I3I2I", 0x5132484D, 2, 0x05662760, 912, *entries, 0x12345678, 0)
    guard = b"GUARDARM"
    (path / "core.bin").write_bytes(core)
    (path / "mlv2.req").write_bytes(req)
    (path / "mlv2_guard_arm").write_bytes(guard)
    core_sha = hashlib.sha256(core).hexdigest()
    req_sha = hashlib.sha256(req).hexdigest()
    if corrupt:
        core_sha = "0" * 64
    build_json = {
        "core": {"sha256": core_sha},
        "request": {"sha256": req_sha},
    }
    (path / "build.json").write_text(json.dumps(build_json), encoding="utf-8")
    return {"entries": entries, "core_sha": core_sha, "req_sha": req_sha}


class _FakeDebugger:
    def __init__(
        self,
        *,
        hook_state: str = "stock",
        comm: str = "im.elf",
        im_pid: int = 149,
        view_base: int = REF_VIEW_BASE,
        testcmd_base: int = REF_TESTCMD_BASE,
        target_id: str = "ilce_6400",
        extra_procs: list[tuple[int, str]] | None = None,
        mlv2_entries=(0x05662A19, 0x05662A69, 0x05662A79),
        supports_ping: bool = True,
    ):
        self.files: dict[str, bytes] = {}
        self.comm = comm
        self.im_pid = im_pid
        self.view_base = view_base
        self.testcmd_base = testcmd_base
        self.target_id = target_id
        self.procs: list[tuple[int, str]] = list(extra_procs or []) + [(im_pid, comm)]
        self.hook_state = hook_state
        self.mlv2_entries = mlv2_entries
        self.supports_ping = supports_ping
        self.commands: list[str] = []

    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0) -> dict[str, object]:
        del arg0, arg1
        if op == 1:  # OP_INFO
            return {"status": 0, "flags": 0, "payload": b"pid=1793 uid=0 proto=2"}
        if op == 3:  # OP_EXEC
            cmd = payload.decode("utf-8", errors="replace")
            self.commands.append(cmd)
            out = self._run_cmd(cmd)
            return {"status": 0, "flags": 0, "payload": out.encode("utf-8")}
        if op == 6:  # OP_PS
            ps_text = "".join(f"{pid} {name}\n" for pid, name in self.procs)
            return {"status": 0, "flags": 0, "payload": ps_text.encode("utf-8")}
        raise AssertionError(f"Unexpected debugger op {op}")

    def _run_cmd(self, cmd: str) -> str:
        if cmd == "cat /proc/uptime":
            return "123.45 120.00\n"
        if cmd.startswith("cat /proc/") and "/comm" in cmd:
            pid_str = cmd.split("/proc/", 1)[1].split("/comm", 1)[0]
            if pid_str.isdigit():
                pid = int(pid_str)
                for p, name in self.procs:
                    if p == pid:
                        return f"{name}\n"
            return ""
        if cmd.startswith("test -f /tmp_bt/mlv2/core.bin"):
            return "YES\n" if "/tmp_bt/mlv2/core.bin" in self.files else ""
        if cmd.startswith("for f in /tmp_bt/mods/*.mod"):
            return "\n".join(sorted(k for k in self.files if k.startswith("/tmp_bt/mods/") and k.endswith(".mod")))
        if cmd.startswith("mv -f "):
            parts = cmd.split()
            src, dst = parts[2].strip("'"), parts[3].strip("'")
            self.files[dst] = self.files.pop(src, b"")
            if dst == "/tmp_bt/mlv2/reload":
                fname = self.files[dst].decode("ascii", errors="replace").strip()
                self.files["/tmp_bt/mlv2/reload.result"] = b"reload_ok 040d0000\n"
                del fname
            return ""
        if cmd.startswith("rm -f "):
            for target in cmd.split()[2:]:
                self.files.pop(target.strip("'"), None)
            return ""
        if " check " in cmd:
            return f"STATE hooks={self.hook_state} shim={'shim' if self.hook_state == 'v2' else 'zero'}\nGUARD_EXIT=0\n"
        if " install " in cmd:
            if self.hook_state != "stock":
                return "MLV2_RESULT=-1\nGUARD_EXIT=1\n"
            self.hook_state = "v2"
            return "MLV2_RESULT=0 changed=1 INSTALLED\nGUARD_EXIT=0\n"
        if " upgrade " in cmd:
            if self.hook_state != "v1":
                return "MLV2_RESULT=-1\nGUARD_EXIT=1\n"
            self.hook_state = "v2"
            return "MLV2_RESULT=0 changed=1 UPGRADED\nGUARD_EXIT=0\n"
        if cmd.startswith("mkdir -p /tmp_bt/mlv2 /tmp_bt/mods"):
            return "OK\n"
        if cmd.startswith("cat /tmp_bt/mlv2/reload.result"):
            res = self.files.get("/tmp_bt/mlv2/reload.result", b"").decode("utf-8", errors="replace")
            return res
        return ""

    def memory(self, pid: int, address: int, size: int) -> bytes:
        del pid
        spec = TARGET_MLV2_LAYOUTS[self.target_id]
        view_bias = self.view_base - int(spec["ref_view_base"])
        testcmd_bias = self.testcmd_base - int(spec["ref_testcmd_base"])
        for idx, (_name, (hook_addr, hook_size)) in enumerate(spec["hooks"].items()):
            reloc_hook = (hook_addr + view_bias) & 0xFFFFFFFF
            if address == reloc_hook:
                if self.hook_state == "v2":
                    entry = (self.mlv2_entries[idx] + testcmd_bias) & 0xFFFFFFFF
                    return (b"\xdf\xf8\x00\xf0" + struct.pack("<I", entry)).ljust(hook_size, b"\x00")
                if self.hook_state == "v1":
                    return b"\x01\x02\x03\x04".ljust(hook_size, b"\x00")
                if self.hook_state == "unknown":
                    return b"\xde\xad\xbe\xef".ljust(hook_size, b"\x00")
                return b"\x00" * hook_size
        return b"\x00" * size

    def push(self, path: str, data: bytes) -> dict[str, object]:
        self.files[path] = data
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "readback_verified": True}

    def read_all(self, path: str, limit: int = 2 * 1024 * 1024) -> tuple[bytes, bool]:
        del limit
        if path == f"/proc/{self.im_pid}/maps":
            maps_text = (
                f"{self.testcmd_base:08x}-{(self.testcmd_base + 0x3000):08x} r-xp 00000000 fc:0f 22470 /usr/lib/libtestcmd.so\n"
                f"{self.view_base:08x}-{(self.view_base + 0x8ac000):08x} r-xp 00000000 fc:0f 14273 /usr/lib/viewUnified2.so\n"
            )
            return maps_text.encode("utf-8"), False
        if path == "/proc/uptime":
            return b"120.00 10.00\n", False
        return self.files.get(path, b""), False

    def ping(self) -> str:
        if not self.supports_ping:
            from tools.camera_debugger import DebuggerError

            raise DebuggerError(-38, b"ENOSYS")
        return "PONG"


class _FakeTransport:
    def __init__(
        self,
        *,
        debugger: _FakeDebugger | None = None,
        msc_identity: dict[str, str] | None = None,
        tweaks: dict[str, bool] | None = None,
    ):
        self.debugger = debugger
        self.msc_identity = msc_identity
        self.tweaks = dict(
            tweaks
            or {
                "recLimit": False,
                "recLimit4k": False,
                "language": False,
                "palNtscSelector": False,
            }
        )
        self.senser_calls = 0
        self.applied_tweaks: dict[str, bool] = {}

    def debugger_session(self):
        class _Ctx:
            def __init__(self, dbg):
                self.dbg = dbg

            def __enter__(self):
                if self.dbg is None:
                    raise RuntimeError("Debugger unreachable")
                return self.dbg

            def __exit__(self, *_args):
                return False

        return _Ctx(self.debugger)

    def detect_msc_identity(self) -> dict[str, str]:
        if self.msc_identity is None:
            raise RuntimeError("No Sony camera found in Mass Storage mode")
        return dict(self.msc_identity)

    def run_senser(self, callback):
        self.senser_calls += 1
        minimal_arm_elf = struct.pack(
            "<16sHHIIIIIHHHHHH",
            b"\x7fELF\x01\x01\x01" + b"\x00" * 9,
            1, 40, 1, 0, 0, 0, 0, 52, 0, 0, 40, 0, 0,
        )
        fake_cam = mock.MagicMock()
        fake_cam.readFile.side_effect = (
            lambda p: b"PRELOAD" if p == "/etc/ld.so.preload" else minimal_arm_elf
        )
        callback(fake_cam)

    def query_tweaks(self, cam):
        del cam
        return [
            {"id": k, "description": k, "enabled": v, "value": "1" if v else "0", "available": True}
            for k, v in self.tweaks.items()
        ]

    def apply_tweaks(self, cam, desired: dict[str, bool]):
        del cam
        self.tweaks.update(desired)
        self.applied_tweaks.update(desired)
        return [{"id": k, "enabled": bool(v), "value": "1" if v else "0"} for k, v in desired.items()]


class TestSmodParser(unittest.TestCase):
    def test_parses_all_shipped_mods(self):
        shipped = [
            PROJECT_ROOT / "mods/menu_touch_full/MenuTouchFull.mod",
            PROJECT_ROOT / "mods/arri_isp/arrivederci/Arrivederci.mod",
            PROJECT_ROOT / "mods/rear_lcd_60fps/RearLcd60fps.mod",
            PROJECT_ROOT / "mods/ilce_6400a/PhotonBin6MP.mod",
            PROJECT_ROOT / "mods/ilce_6400a/RearLcd60fps.mod",
            PROJECT_ROOT / "mods/wifisync/WiFiSync.mod",
        ]
        for path in shipped:
            info = parse_smod(path.read_bytes(), filename=path.name)
            self.assertIn(info.version, (1, 2))
            self.assertGreater(info.code_size, 0)
            self.assertEqual(len(info.sha256), 64)

    def test_validates_submenu_trailer_and_rejects_corrupt_smnu(self):
        pb = (PROJECT_ROOT / "mods/ilce_6400a/PhotonBin6MP.mod").read_bytes()
        info = parse_smod(pb, filename="PhotonBin6MP.mod")
        self.assertEqual(info.name, "PhotonBin 6MP")
        self.assertTrue(info.flags & 0x20)

        corrupt_tail = bytearray(pb)
        corrupt_tail[-1] ^= 0xFF
        with self.assertRaises(SmodError):
            parse_smod(bytes(corrupt_tail), filename="PhotonBin6MP.mod")

        action_collision = bytearray(pb)
        flags = struct.unpack_from("<I", action_collision, 8)[0] | 0x10
        struct.pack_into("<I", action_collision, 8, flags)
        with self.assertRaises(SmodError):
            parse_smod(bytes(action_collision), filename="PhotonBin6MP.mod")

    def test_rejects_corrupt_and_unsafe_inputs(self):
        good = _make_smod_v2("Good Mod")
        self.assertEqual(parse_smod(good, filename="GoodMod.mod").name, "Good Mod")

        with self.assertRaises(SmodError):
            parse_smod(b"BAD!" + good[4:])
        with self.assertRaises(SmodError):
            parse_smod(good[:-1] + bytes([good[-1] ^ 0xFF]))
        self.assertEqual(validate_mod_filename("PRISMLNK.MOD"), "PRISMLNK.MOD")
        with self.assertRaises(SmodError):
            validate_mod_filename("../evil.mod")
        with self.assertRaises(SmodError):
            validate_mod_filename(".hidden.mod")
        with self.assertRaises(SmodError):
            validate_mod_filename("A" * 45 + ".mod")


class TestCatalog(unittest.TestCase):
    def test_builtin_catalog_and_custom_import_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            cat = build_catalog(root=PROJECT_ROOT, data_dir=data_dir)
            mods_by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertTrue(mods_by_id["menu_touch_full"]["available"])
            self.assertTrue(mods_by_id["arrivederci"]["available"])
            self.assertEqual(mods_by_id["arrivederci"]["status"], "verified")
            self.assertEqual(mods_by_id["arrivederci"]["release_version"], "live-v3")
            self.assertIsNone(mods_by_id["arrivederci"]["update_available"])
            self.assertIn("Backup.bin", mods_by_id["arrivederci"]["warning"])
            self.assertTrue(mods_by_id["open_gate_v3"]["available"])
            self.assertEqual(mods_by_id["open_gate_v3"]["status"], "verified")
            self.assertEqual(mods_by_id["open_gate_v3"]["filename"], "OpenGate.mod")
            self.assertEqual(mods_by_id["open_gate_v3"]["exclusive_group"], "open_gate")
            self.assertEqual(mods_by_id["open_gate_sensor"]["exclusive_group"], "open_gate")
            self.assertEqual(mods_by_id["open_gate_32"]["exclusive_group"], "open_gate")
            self.assertEqual(len(cat["pmca_tweaks"]), 4)

            cat_6400a = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_6400a")
            mods_6400a = {m["id"]: m for m in cat_6400a["runtime_mods"]}
            self.assertTrue(mods_6400a["photon_bin_6mp"]["available"])

            custom_bytes = _make_smod_v2("Custom Overlay")
            added = import_custom_mod_bytes("CustomOverlay.mod", custom_bytes, data_dir)
            self.assertEqual(added["id"], "custom:CustomOverlay.mod")

            cat2 = build_catalog(root=PROJECT_ROOT, data_dir=data_dir)
            self.assertIn("custom:CustomOverlay.mod", {m["id"] for m in cat2["runtime_mods"]})

            with self.assertRaises(SmodError):
                import_custom_mod_bytes("MenuTouchFull.mod", custom_bytes, data_dir)

            self.assertTrue(remove_custom_mod("custom:CustomOverlay.mod", data_dir))
            self.assertFalse(remove_custom_mod("custom:CustomOverlay.mod", data_dir))


class TestToolsBundle(unittest.TestCase):
    def test_validate_and_resolve_mlv2_and_frozen_pmca(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            good_dir = tmp_path / "artifacts" / "tests" / "mlv2-good"
            bad_dir = tmp_path / "artifacts" / "tests" / "mlv2-bad"
            _create_fake_mlv2_dir(good_dir)
            _create_fake_mlv2_dir(bad_dir, corrupt=True)

            verified = validate_mlv2_build(good_dir)
            self.assertTrue(verified["reload_capable"])
            self.assertEqual(len(verified["entry_ints"]), 3)

            with self.assertRaises(ValueError):
                validate_mlv2_build(bad_dir)

            resolved = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data")
            self.assertTrue(resolved["available"])
            self.assertEqual(Path(resolved["path"]), good_dir.resolve())

            bundle_dir = tmp_path / "meipass"
            (bundle_dir / "pmca" / "usb").mkdir(parents=True)
            (bundle_dir / "pmca" / "usb" / "sony.py").write_text("# stub\n", encoding="utf-8")
            # Incomplete PMCA tree missing root config.py must be rejected.
            self.assertIsNone(find_pmca_dir(root=tmp_path, bundle_dir=bundle_dir))
            (bundle_dir / "config.py").write_text("githubAppListUser = 'ma1co'\n", encoding="utf-8")
            self.assertEqual(find_pmca_dir(root=tmp_path, bundle_dir=bundle_dir), bundle_dir.resolve())

    def test_ensure_pmca_on_path_extracts_config_pmca_and_certs(self):
        import io
        import zipfile
        from tools.setup_usb_debugger import ensure_pmca_on_path

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Sony-PMCA-RE-master/config.py", "githubAppListUser = 'ma1co'\n")
            zf.writestr("Sony-PMCA-RE-master/pmca/__init__.py", "")
            zf.writestr("Sony-PMCA-RE-master/pmca/usb/sony.py", "# stub\n")
            zf.writestr("Sony-PMCA-RE-master/certs/localtest.me.pem", "CERT")
        archive = buf.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp) / "repo"
            fake_root.mkdir()
            with mock.patch("tools.setup_usb_debugger.sys.path", []):
                extracted = ensure_pmca_on_path(root=fake_root, fetcher=lambda _url: archive)
            self.assertTrue((extracted / "config.py").is_file())
            self.assertTrue((extracted / "pmca" / "usb" / "sony.py").is_file())
            self.assertTrue((extracted / "certs" / "localtest.me.pem").is_file())

    def test_ensure_mlv2_release_and_arrivederci_v5_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stage_dir = tmp_path / "stage"
            _create_fake_mlv2_dir(stage_dir)
            (stage_dir / "shim.bin").write_bytes(b"SHIM")
            fake_files = {
                name: (stage_dir / name).read_bytes()
                for name in ("build.json", "core.bin", "mlv2.req", "mlv2_guard_arm", "shim.bin")
            }
            fake_release_assets = {
                name: {
                    "size": len(blob),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "url": f"https://example.invalid/{name}",
                }
                for name, blob in fake_files.items()
            }
            arri_blob = _make_smod_v2("Arrivederci")
            fake_v5_asset = {
                "filename": "Arrivederci.mod",
                "version": "v5",
                "release_tag": tools_bundle.MLV2_RELEASE_TAG,
                "size": len(arri_blob),
                "sha256": hashlib.sha256(arri_blob).hexdigest(),
                "url": "https://example.invalid/Arrivederci.mod",
            }
            url_map = {meta["url"]: fake_files[name] for name, meta in fake_release_assets.items()}
            url_map[fake_v5_asset["url"]] = arri_blob

            with mock.patch.dict(tools_bundle.MLV2_RELEASE_ASSETS, fake_release_assets, clear=True), \
                 mock.patch.dict(tools_bundle.ARRIVEDERCI_V5_ASSET, fake_v5_asset, clear=True):
                mlv2 = ensure_mlv2_release(
                    root=tmp_path,
                    data_dir=tmp_path / "data",
                    fetcher=lambda url: url_map[url],
                )
                self.assertTrue(mlv2["available"])
                self.assertTrue(mlv2["is_official_release"])
                self.assertEqual(mlv2["release_tag"], tools_bundle.MLV2_RELEASE_TAG)

                # Local cache release takes priority over older artifacts builds.
                resolved = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data")
                self.assertEqual(resolved["source"], "release")

                v5_path = ensure_arrivederci_v5(
                    root=tmp_path,
                    data_dir=tmp_path / "data",
                    fetcher=lambda url: url_map[url],
                )
                self.assertTrue(v5_path.is_file())
                cat = build_catalog(root=tmp_path, data_dir=tmp_path / "data")
                arri_entry = next(m for m in cat["runtime_mods"] if m["id"] == "arrivederci")
                self.assertEqual(arri_entry["release_version"], "v5")
                self.assertEqual(arri_entry["status"], "verified")

                # Tampered download must fail closed.
                with self.assertRaises(RuntimeError):
                    ensure_mlv2_release(
                        root=tmp_path / "tamper",
                        data_dir=tmp_path / "tamper_data",
                        fetcher=lambda _url: b"CORRUPT",
                    )
                with self.assertRaises(RuntimeError):
                    ensure_arrivederci_v5(
                        root=tmp_path / "tamper",
                        data_dir=tmp_path / "tamper_data",
                        fetcher=lambda _url: b"CORRUPT",
                    )

    def test_resolve_mlv2_build_prefers_fw200_safe_shim_over_older_release_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            old_rel = tmp_path / ".cache" / tools_bundle.MLV2_RELEASE_TAG
            _create_fake_mlv2_dir(old_rel)
            rel_verified = validate_mlv2_build(old_rel)
            self.assertEqual(rel_verified["shim_addr"], 0x05662760)

            safe_art = tmp_path / "artifacts" / "tests" / "mlv2-cave2800"
            _create_fake_mlv2_dir(safe_art)
            # Rewrite mlv2.req + build.json in safe_art with shim_addr = 0x05662800
            entries = (0x05662B15, 0x05662B65, 0x05662B75)
            req = struct.pack("<4I3I2I", 0x5132484D, 2, 0x05662800, 1028, *entries, 0x12345678, 0)
            (safe_art / "mlv2.req").write_bytes(req)
            info = json.loads((safe_art / "build.json").read_text(encoding="utf-8"))
            info["request"]["sha256"] = hashlib.sha256(req).hexdigest()
            (safe_art / "build.json").write_text(json.dumps(info), encoding="utf-8")

            resolved = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data")
            self.assertTrue(resolved["available"])
            self.assertEqual(resolved["source"], "artifacts")
            self.assertEqual(resolved["shim_addr"], 0x05662800)


class TestCameraService(unittest.TestCase):
    def test_debugger_ready_install_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)

            dbg = _FakeDebugger(hook_state="stock", mlv2_entries=meta["entries"])
            dbg.files["/tmp_bt/mods/OpenGateSensor.mod"] = b"OLD_STAGED"
            transport = _FakeTransport(
                debugger=dbg,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "data", transport=transport)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)

            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "debugger_ready")

            plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True, "open_gate_sensor": False}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )
            self.assertEqual([m["filename"] for m in plan["mods_to_add"]], ["MenuTouchFull.mod"])
            self.assertEqual([m["filename"] for m in plan["mods_to_remove"]], ["OpenGateSensor.mod"])
            self.assertEqual(transport.senser_calls, 0)

            receipt = svc.execute_install(plan, cat, mlv2_status, confirmed_permanent=False)
            self.assertEqual(receipt["status"], "success")
            self.assertIn("/tmp_bt/mods/MenuTouchFull.mod", dbg.files)
            self.assertNotIn("/tmp_bt/mods/OpenGateSensor.mod", dbg.files)
            self.assertEqual(dbg.hook_state, "v2")
            self.assertEqual(transport.senser_calls, 0)
            self.assertTrue(Path(receipt["receipt_path"]).is_file())

    def test_a6400a_blocked_and_unknown_model_onboarding(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)
            mlv2_dir = tmp_path / "mlv2"
            _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)

            blocked_svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(msc_identity={"model_name": "ILCE-6400A", "model_code": "2", "firmware_version": "1.01"}),
            )
            cam_a = blocked_svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam_a["state"], "msc_blocked")
            plan_a = blocked_svc.plan_install({"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}}, cat, cam_a, mlv2_status)
            self.assertTrue(plan_a["blocking_errors"])

            unk_svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(msc_identity={"model_name": "ILCE-9M2", "model_code": "9", "firmware_version": "3.00"}),
            )
            cam_u = unk_svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam_u["state"], "msc_unsupported")
            bundle_res = unk_svc.collect_onboarding_bundle()
            self.assertTrue(Path(bundle_res["bundle_path"]).is_file())

    def test_fresh_msc_bootstrap_and_pmca_tweaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)

            dbg = _FakeDebugger(hook_state="stock", mlv2_entries=meta["entries"])
            transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "data", transport=transport)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)

            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "msc_verified")

            plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {"recLimit": True}},
                cat,
                cam,
                mlv2_status,
                known_tweaks={"recLimit": False},
            )
            self.assertTrue(plan["requires_confirmation"])
            self.assertTrue(plan["needs_debugger_bootstrap"])

            with self.assertRaises(RuntimeError):
                svc.execute_install(plan, cat, mlv2_status, confirmed_permanent=False)

            # Simulate supported driver compat + upload + power-cycle bringing debugger online.
            payload_dir = tmp_path / "payloads"
            for rel in ("devcrashday_a6400/a6400_usb_debugd.elf", "devcrashday_a6400/hook/usb_debug_launcher.so"):
                p = payload_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"ELF")

            def _after_power_cycle(probe_fn, _cancel):
                transport.debugger = dbg
                return probe_fn()

            with mock.patch("src.a6400.mod_manager.camera_service.resolve_debugger_payload_root", return_value=payload_dir), \
                 mock.patch("src.a6400.mod_manager.camera_service.verify_camera_debugger_compatibility", return_value={"compatible": True}), \
                 mock.patch("src.a6400.mod_manager.camera_service.upload_and_verify_debugger"):
                receipt = svc.execute_install(
                    plan,
                    cat,
                    mlv2_status,
                    confirmed_permanent=True,
                    wait_for_power_cycle_cb=_after_power_cycle,
                )

            self.assertEqual(receipt["status"], "success")
            self.assertTrue(transport.applied_tweaks["recLimit"])
            self.assertIn("/tmp_bt/mods/MenuTouchFull.mod", dbg.files)

    def test_fail_closed_wrong_pid_and_exclusive_open_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)

            dbg = _FakeDebugger(hook_state="unknown", comm="ash", mlv2_entries=meta["entries"])
            svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg,
                    msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
                ),
            )
            cam = svc.detect_camera(mlv2_status=mlv2_status)

            excl_plan = svc.plan_install(
                {"runtime_mods": {"open_gate_sensor": True, "open_gate_32": True}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )
            self.assertTrue(any("Mutually exclusive" in e for e in excl_plan["blocking_errors"]))

            ok_plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )
            with self.assertRaises(RuntimeError):
                svc.execute_install(ok_plan, cat, mlv2_status, confirmed_permanent=False)
            self.assertEqual(len(dbg.files), 0)

            too_many = {f"m{i}": True for i in range(MAX_ACTIVE_RUNTIME_MODS + 1)}
            cap_plan = svc.plan_install({"runtime_mods": too_many, "pmca_tweaks": {}}, cat, cam, mlv2_status)
            self.assertTrue(cap_plan["blocking_errors"])

    def test_bootstrap_onboarding_includes_reason_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)
            transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "data", transport=transport)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )
            payload_dir = tmp_path / "payloads"
            for rel in ("devcrashday_a6400/a6400_usb_debugd.elf", "devcrashday_a6400/hook/usb_debug_launcher.so"):
                p = payload_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"ELF")

            events: list[dict[str, object]] = []
            with mock.patch("src.a6400.mod_manager.camera_service.resolve_debugger_payload_root", return_value=payload_dir), \
                 mock.patch(
                     "src.a6400.mod_manager.camera_service.verify_camera_debugger_compatibility",
                     return_value={"compatible": False, "reason": "libusbcmd.so mismatch (fake test)"},
                 ):
                receipt = svc.execute_install(
                    plan,
                    cat,
                    mlv2_status,
                    confirmed_permanent=True,
                    progress_cb=events.append,
                )

            self.assertEqual(receipt["status"], "onboarding_collected")
            self.assertEqual(receipt["bootstrap"]["reason"], "libusbcmd.so mismatch (fake test)")
            self.assertTrue(Path(receipt["bootstrap"]["bundle_path"]).is_file())
            self.assertTrue(any(e["step"] == "bootstrap" and e["status"] == "error" for e in events))

    def test_v1_debugger_without_ping_and_sense_hint_complete_bootstrap_and_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)

            dbg_v1 = _FakeDebugger(hook_state="stock", mlv2_entries=meta["entries"], supports_ping=False)
            transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )

            class _SenseErr(Exception):
                pass

            probe_calls = {"n": 0}

            def _flaky_session():
                probe_calls["n"] += 1
                if probe_calls["n"] == 1:
                    raise _SenseErr("Mass storage error: Sense 0x5 0x20 0x0")
                transport.debugger = dbg_v1
                return _FakeTransport.debugger_session(transport)

            svc = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "data", transport=transport)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )

            payload_dir = tmp_path / "payloads"
            for rel in ("devcrashday_a6400/a6400_usb_debugd.elf", "devcrashday_a6400/hook/usb_debug_launcher.so"):
                p = payload_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"ELF")

            events: list[dict[str, object]] = []

            def _wait_two_polls(probe_fn, _cancel):
                self.assertFalse(probe_fn())  # 1st poll gets Sense 0x5 0x20 0x0 -> logs hint
                self.assertTrue(probe_fn())   # 2nd poll sees v1 OP_INFO without OP_PING
                return True

            with mock.patch("src.a6400.mod_manager.camera_service.resolve_debugger_payload_root", return_value=payload_dir), \
                 mock.patch("src.a6400.mod_manager.camera_service.verify_camera_debugger_compatibility", return_value={"compatible": True}), \
                 mock.patch("src.a6400.mod_manager.camera_service.upload_and_verify_debugger"), \
                 mock.patch.object(transport, "debugger_session", side_effect=_flaky_session):
                receipt = svc.execute_install(
                    plan,
                    cat,
                    mlv2_status,
                    confirmed_permanent=True,
                    progress_cb=events.append,
                    wait_for_power_cycle_cb=_wait_two_polls,
                )

            self.assertEqual(receipt["status"], "success")
            self.assertIn("pid=1793", receipt["mlv2_sync"]["ping"])
            self.assertTrue(
                any("Enable Bluetooth (Airplane Mode OFF)" in str(e["message"]) for e in events)
            )

    def test_relocated_im_pid_and_library_bases_sync_and_detect(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)

            dbg = _FakeDebugger(
                hook_state="stock",
                im_pid=152,
                view_base=0x15585000,
                testcmd_base=0x07E18000,
                extra_procs=[(149, "uipc_proxy_1")],
                mlv2_entries=meta["entries"],
                supports_ping=False,
            )
            svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg,
                    msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
                ),
            )
            cam_before = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam_before["state"], "debugger_ready")
            self.assertEqual(cam_before["im_pid"], 152)
            self.assertEqual(cam_before["im_comm"], "im.elf")

            plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat,
                cam_before,
                mlv2_status,
            )
            receipt = svc.execute_install(plan, cat, mlv2_status, confirmed_permanent=True)
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(receipt["mlv2_sync"]["im_pid"], 152)
            self.assertTrue(receipt["mlv2_sync"]["hooks_point_to_v2"])

            cam_after = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam_after["mlv2_hook_state"], "v2")

            # Fail closed on 0 or >1 im.elf processes
            dbg.procs = [(149, "uipc_proxy_1")]
            with self.assertRaises(RuntimeError):
                svc._find_im_pid(dbg)
            dbg.procs = [(152, "im.elf"), (252, "im.elf")]
            with self.assertRaises(RuntimeError):
                svc._find_im_pid(dbg)


class TestCameraDebuggerPush(unittest.TestCase):
    def test_push_uses_busybox_echo_ne_across_all_byte_values_and_chunks(self):
        import re
        import shlex
        from tools.camera_debugger import Debugger, FRAME_SIZE, HEADER, MAX_DATA, OP_EXEC, OP_READ, encode

        fs: dict[str, bytes] = {}
        seen_cmds: list[str] = []

        def fake_exchange(req_frame: bytes) -> bytes:
            _magic, _ver, op, req_id, _st, length, _fl, arg0, arg1 = HEADER.unpack_from(req_frame)
            payload = req_frame[HEADER.size : HEADER.size + length]
            reply = b""
            if op == OP_EXEC:
                cmd = payload.decode("utf-8")
                seen_cmds.append(cmd)
                self.assertNotIn("printf", cmd)
                self.assertLessEqual(len(payload), MAX_DATA)
                parts = shlex.split(cmd)
                self.assertEqual(parts[:2], ["echo", "-ne"])
                escaped, redir, dst = parts[2], parts[3], parts[4]
                raw = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), escaped).encode("latin1")
                if redir == ">":
                    fs[dst] = raw
                elif redir == ">>":
                    fs[dst] = fs.get(dst, b"") + raw
                else:
                    raise AssertionError(f"Unexpected redirect {redir}")
            elif op == OP_READ:
                path = payload.decode("utf-8")
                reply = fs.get(path, b"")[arg0 : arg0 + arg1]
            return (HEADER.pack(0x44343641, 1, op, req_id, 0, len(reply), 0, 0, 0) + reply).ljust(FRAME_SIZE, b"\0")

        dbg = Debugger(fake_exchange)
        for sample in (b"", bytes(range(256)), bytes(range(256)) * 5 + b"\x00\xffXYZ"):
            seen_cmds.clear()
            res = dbg.push("/tmp_bt/test_push.bin", sample)
            self.assertTrue(res["readback_verified"])
            self.assertEqual(fs["/tmp_bt/test_push.bin"], sample)
            self.assertGreaterEqual(len(seen_cmds), 1)


class TestSdSync(unittest.TestCase):
    def test_sd_sync_adds_verifies_removes_and_preserves_dcim(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sd_root = tmp_path / "SD_E"
            (sd_root / "DCIM" / "100MSDCF").mkdir(parents=True)
            (sd_root / "DCIM" / "100MSDCF" / "DSC00001.JPG").write_bytes(b"PHOTO")
            (sd_root / "mods").mkdir()
            (sd_root / "mods" / "Arrivederci.mod").write_bytes(b"OLD")

            drives = list_sd_drives(
                drive_provider=lambda: [
                    {"root": str(sd_root), "letter": "E", "label": "SONY", "fs_type": "FAT32", "total_mb": 32000, "free_mb": 16000}
                ]
            )
            self.assertTrue(drives[0]["looks_like_sony_sd"])

            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)
            mtf = next(m for m in cat["runtime_mods"] if m["id"] == "menu_touch_full")
            plan = plan_sd_sync(sd_root, [mtf], {m["filename"] for m in cat["runtime_mods"]})
            self.assertEqual(len(plan["to_add"]), 1)
            self.assertEqual(len(plan["to_remove"]), 1)

            receipt = execute_sd_sync(sd_root, plan, data_dir=tmp_path / "data")
            self.assertTrue((sd_root / "mods" / "MenuTouchFull.mod").is_file())
            self.assertFalse((sd_root / "mods" / "Arrivederci.mod").exists())
            self.assertTrue((sd_root / "mods" / "SHA256SUMS.txt").is_file())
            self.assertEqual((sd_root / "DCIM" / "100MSDCF" / "DSC00001.JPG").read_bytes(), b"PHOTO")
            self.assertTrue(Path(receipt["receipt_path"]).is_file())


class TestGuiBridgeAndWebServer(unittest.TestCase):
    def test_api_bridge_and_authenticated_web_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(),
            )
            api = ModManagerApi(root=PROJECT_ROOT, data_dir=tmp_path / "data", service=svc, drive_provider=lambda: [])
            init = api.get_initial_state()
            self.assertIn("catalog", init)
            self.assertIn("toolchain", init)

            b64 = base64.b64encode(_make_smod_v2("Bridge Mod")).decode("ascii")
            imported = api.import_custom_mod_bytes("BridgeMod.mod", b64)
            self.assertEqual(imported["added"]["filename"], "BridgeMod.mod")

            server, token = create_web_server(api)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                html = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
                self.assertIn(token, html)

                bad_req = urllib.request.Request(f"http://127.0.0.1:{port}/api/get_initial_state", data=b"{}", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_req)
                self.assertEqual(ctx.exception.code, 403)

                good_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/get_initial_state",
                    data=b"{}",
                    method="POST",
                    headers={"X-ModManager-Token": token, "Content-Type": "application/json"},
                )
                resp = json.loads(urllib.request.urlopen(good_req).read().decode("utf-8"))
                self.assertTrue(resp["ok"])
                self.assertIn("runtime_mods", resp["data"]["catalog"])

                # F6: reject mismatched Host on GET/POST and cross-site Origin / Sec-Fetch-Site on POST
                bad_host_get = urllib.request.Request(
                    f"http://127.0.0.1:{port}/",
                    headers={"Host": "evil.example:80"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_host_get)
                self.assertEqual(ctx.exception.code, 403)

                bad_origin_post = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/get_initial_state",
                    data=b"{}",
                    method="POST",
                    headers={
                        "X-ModManager-Token": token,
                        "Origin": "http://evil.example",
                        "Content-Type": "application/json",
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_origin_post)
                self.assertEqual(ctx.exception.code, 403)

                bad_fetch_post = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/get_initial_state",
                    data=b"{}",
                    method="POST",
                    headers={
                        "X-ModManager-Token": token,
                        "Sec-Fetch-Site": "cross-site",
                        "Content-Type": "application/json",
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_fetch_post)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()

    def test_camera_service_exec_check_and_partial_hooks_fail_closed(self):
        from unittest import mock
        from src.a6400.mod_manager.camera_service import CameraService

        svc = CameraService(root=PROJECT_ROOT)
        fake_dbg = mock.MagicMock()
        fake_dbg.request.return_value = {"status": 1, "flags": 0, "payload": b"mv: read-only"}
        self.assertEqual(svc._exec(fake_dbg, "echo hi"), "mv: read-only")
        with self.assertRaisesRegex(RuntimeError, "Camera command failed"):
            svc._exec(fake_dbg, "mv -f a b", check=True)

        # F9: partial hooks dict (2 of 3 hooks) must NOT be classified as v2
        import contextlib
        from src.a6400.mod_manager.camera_service import TARGET_MLV2_LAYOUTS
        entries = (0x01000000, 0x01000100, 0x01000200)
        expect = svc._expected_v2_branches(list(entries), 0)
        hook_keys = list(TARGET_MLV2_LAYOUTS["ilce_6400"]["hooks"].keys())
        partial_hooks = {k: e.hex() for k, e in zip(hook_keys[:2], expect[:2])}
        with mock.patch.object(
            svc.transport,
            "detect_msc_identity",
            return_value={"model_name": "ILCE-6400", "model_code": "0032858730", "firmware_version": "2.00"},
        ), mock.patch.object(
            svc.transport,
            "debugger_session",
            side_effect=lambda: contextlib.nullcontext(fake_dbg),
        ), mock.patch.object(
            svc,
            "_inspect_debugger_state",
            return_value={
                "hooks": partial_hooks,
                "testcmd_bias": 0,
                "core_present": False,
                "staged_mods": [],
                "debugger_info": "pid=1 proto=2",
                "uptime": "10.0",
                "im_pid": 123,
                "im_comm": "im.elf",
                "view_bias": 0,
                "log_tail": "",
            },
        ):
            status = svc.detect_camera(
                mlv2_status={"available": True, "target_id": "ilce_6400", "entry_ints": list(entries)}
            )
            self.assertEqual(status["mlv2_hook_state"], "unknown")


def _create_fake_mlv2_a6400a_dir(path: Path) -> dict[str, object]:
    path.mkdir(parents=True, exist_ok=True)
    core = b"MLCR/tmp_bt/mlv2/reload\x00A6400A" + b"oril_id\x00ctx_v4_migrated\x00tgt_aux_nomatch\x00"
    entries = (0x05D76B15, 0x05D76B65, 0x05D76B75)
    req = struct.pack("<4I3I2I", 0x5132484D, 2, 0x05D76800, 1028, *entries, 0x707BBA7F, 0)
    (path / "core.bin").write_bytes(core)
    (path / "mlv2.req").write_bytes(req)
    (path / "mlv2_guard_arm").write_bytes(b"GUARDARM_A6400A")
    core_sha = hashlib.sha256(core).hexdigest()
    req_sha = hashlib.sha256(req).hexdigest()
    (path / "build.json").write_text(
        json.dumps({"target": "ilce_6400a", "core": {"sha256": core_sha}, "request": {"sha256": req_sha}}),
        encoding="utf-8",
    )
    return {"entries": entries, "core_sha": core_sha, "req_sha": req_sha}


class TestIlce6400aSupport(unittest.TestCase):
    def test_parses_all_nine_ilce_6400a_shipped_mods_and_catalog(self):
        a6400a_dir = PROJECT_ROOT / "mods" / "ilce_6400a"
        mod_files = sorted(a6400a_dir.glob("*.mod"), key=lambda p: p.name)
        self.assertEqual(
            [p.name for p in mod_files],
            [
                "Arrivederci.mod",
                "MenuTouchFull.mod",
                "ModsTabLook.mod",
                "OpenGate32.mod",
                "OpenGateSensor.mod",
                "OpenGate_5400_Test.mod",
                "PhotonBin6MP.mod",
                "RCRAW_Enable_Test.mod",
                "RCRAW_W2_Probe.mod",
                "RearLcd60fps.mod",
                "UsbStreamingTest.mod",
            ],
        )
        parsed = {p.name: parse_smod(p.read_bytes(), filename=p.name) for p in mod_files}
        for info in parsed.values():
            self.assertEqual(info.version, 2)
            self.assertGreater(info.code_size, 0)
        self.assertEqual(parsed["MenuTouchFull.mod"].hook_count, 2)
        self.assertEqual(parsed["ModsTabLook.mod"].hook_count, 1)
        self.assertTrue(parsed["ModsTabLook.mod"].auto_on)
        self.assertEqual(parsed["PhotonBin6MP.mod"].hook_count, 1)
        self.assertEqual(parsed["RearLcd60fps.mod"].hook_count, 1)
        self.assertTrue(parsed["RearLcd60fps.mod"].has_reloc)
        self.assertTrue(parsed["PhotonBin6MP.mod"].flags & 0x20)
        self.assertTrue(parsed["UsbStreamingTest.mod"].flags & 0x10)

        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp) / "data", target_id="ilce_6400a")
            self.assertEqual(cat["target_id"], "ilce_6400a")
            self.assertEqual(cat["target_model"], "ILCE-6400A")
            self.assertEqual(cat["firmware_version"], "1.01")
            mods_by_id = {m["id"]: m for m in cat["runtime_mods"]}
            for mod_id in (
                "mods_tab_look",
                "menu_touch_full",
                "rear_lcd_60fps",
                "arrivederci",
                "open_gate_sensor",
                "open_gate_32",
                "wifisync",
                "open_gate_5400_test",
                "photon_bin_6mp",
                "rcraw_enable_test",
                "rcraw_w2_probe",
                "usb_streaming_test",
            ):
                self.assertTrue(mods_by_id[mod_id]["available"], mod_id)
                self.assertTrue(str(mods_by_id[mod_id]["path"]).endswith(mods_by_id[mod_id]["filename"]))

    def test_mlv2_target_isolation_between_ilce_6400_and_ilce_6400a(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_6400 = tmp_path / "artifacts" / "tests" / "mlv2-6400"
            dir_6400a = tmp_path / "artifacts" / "tests" / "mlv2-6400a"
            _create_fake_mlv2_dir(dir_6400)
            # Rewrite dir_6400 to safe 0x05662800 cave
            req_6400 = struct.pack(
                "<4I3I2I", 0x5132484D, 2, 0x05662800, 1028, 0x05662B15, 0x05662B65, 0x05662B75, 0x12345678, 0
            )
            (dir_6400 / "mlv2.req").write_bytes(req_6400)
            bj = json.loads((dir_6400 / "build.json").read_text(encoding="utf-8"))
            bj["request"]["sha256"] = hashlib.sha256(req_6400).hexdigest()
            (dir_6400 / "build.json").write_text(json.dumps(bj), encoding="utf-8")

            # Create 6400a build AFTER 6400 build so it has >= mtime
            _create_fake_mlv2_a6400a_dir(dir_6400a)

            res_6400 = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data", target_id="ilce_6400")
            self.assertTrue(res_6400["available"])
            self.assertEqual(res_6400["target_id"], "ilce_6400")
            self.assertEqual(res_6400["shim_addr"], 0x05662800)

            res_6400a = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data", target_id="ilce_6400a")
            self.assertTrue(res_6400a["available"])
            self.assertEqual(res_6400a["target_id"], "ilce_6400a")
            self.assertEqual(res_6400a["shim_addr"], 0x05D76800)

    def test_a6400a_debugger_install_cross_target_guard_and_api_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_6400 = tmp_path / "mlv2_6400"
            dir_6400a = tmp_path / "mlv2_6400a"
            _create_fake_mlv2_dir(dir_6400)
            meta_a = _create_fake_mlv2_a6400a_dir(dir_6400a)
            mlv2_6400 = validate_mlv2_build(dir_6400)
            mlv2_6400a = validate_mlv2_build(dir_6400a)

            dbg_a = _FakeDebugger(
                hook_state="stock",
                im_pid=151,
                view_base=0x1355B000,
                testcmd_base=0x081C3000,
                target_id="ilce_6400a",
                mlv2_entries=meta_a["entries"],
            )
            svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg_a,
                    msc_identity={"model_name": "ILCE-6400A", "model_code": "2", "firmware_version": "1.01"},
                ),
            )
            cat_a = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6400a")
            cam_a = svc.detect_camera(mlv2_status=mlv2_6400a)
            self.assertEqual(cam_a["state"], "debugger_ready")
            self.assertEqual(cam_a["model_name"], "ILCE-6400A")

            # Cross-target MLv2 build must be rejected fail-closed.
            bad_plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat_a,
                cam_a,
                mlv2_6400,
            )
            self.assertTrue(any("does not match catalog target" in e for e in bad_plan["blocking_errors"]))

            good_plan = svc.plan_install(
                {"runtime_mods": {"mods_tab_look": True, "open_gate_32": True}, "pmca_tweaks": {}},
                cat_a,
                cam_a,
                mlv2_6400a,
            )
            self.assertFalse(good_plan["blocking_errors"])
            receipt = svc.execute_install(good_plan, cat_a, mlv2_6400a, confirmed_permanent=True)
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(receipt["mlv2_sync"]["target_id"], "ilce_6400a")
            self.assertTrue(receipt["mlv2_sync"]["hooks_point_to_v2"])
            self.assertIn("/tmp_bt/mods/ModsTabLook.mod", dbg_a.files)
            self.assertIn("/tmp_bt/mods/OpenGate32.mod", dbg_a.files)

            cam_after = svc.detect_camera(mlv2_status=mlv2_6400a)
            self.assertEqual(cam_after["mlv2_hook_state"], "v2")

            api = ModManagerApi(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                service=svc,
                drive_provider=lambda: [],
            )
            switched = api.set_target_profile("ilce_6400a")
            self.assertEqual(switched["target_id"], "ilce_6400a")
            self.assertEqual(switched["catalog"]["target_model"], "ILCE-6400A")

    def test_other_devices_preserve_pmca_tweaks_and_block_unqualified_runtime_mods(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_6400 = tmp_path / "mlv2_6400"
            dir_6400a = tmp_path / "mlv2_6400a"
            _create_fake_mlv2_dir(dir_6400)
            _create_fake_mlv2_a6400a_dir(dir_6400a)
            mlv2_6400 = validate_mlv2_build(dir_6400)
            mlv2_6400a = validate_mlv2_build(dir_6400a)
            cat_6400 = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6400")
            cat_6400a = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6400a")

            # ZV-E10 with active debugger: must not read ILCE-6400/ILCE-6400A hook addresses,
            # must allow PMCA tweaks alone, and must block runtime mods cleanly.
            dbg_zve10 = _FakeDebugger(hook_state="stock")
            dbg_zve10.memory = mock.Mock(side_effect=AssertionError("must not read MLv2 hooks on ZV-E10"))  # type: ignore[method-assign]
            svc_zve10 = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg_zve10,
                    msc_identity={"model_name": "ZV-E10", "model_code": "4", "firmware_version": "2.02"},
                ),
            )
            cam_zve10 = svc_zve10.detect_camera(mlv2_status=mlv2_6400)
            self.assertEqual(cam_zve10["state"], "debugger_ready")
            self.assertEqual(cam_zve10["mlv2_hook_state"], "unknown")

            tweak_plan = svc_zve10.plan_install(
                {"runtime_mods": {}, "pmca_tweaks": {"recLimit": True}},
                cat_6400,
                cam_zve10,
                mlv2_6400,
                known_tweaks={"recLimit": False},
            )
            self.assertFalse(tweak_plan["blocking_errors"])
            self.assertEqual(len(tweak_plan["tweak_changes"]), 1)

            mod_plan_zve10 = svc_zve10.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat_6400,
                cam_zve10,
                mlv2_6400,
            )
            self.assertTrue(any("not qualified for ZV-E10" in e for e in mod_plan_zve10["blocking_errors"]))

            # ILCE-7C in MSC mode: PMCA tweaks succeed, runtime mods block cleanly.
            svc_7c = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=None,
                    msc_identity={"model_name": "ILCE-7C", "model_code": "3", "firmware_version": "2.00"},
                ),
            )
            cam_7c = svc_7c.detect_camera(mlv2_status=mlv2_6400)
            self.assertEqual(cam_7c["state"], "msc_verified")
            plan_7c_tweaks = svc_7c.plan_install(
                {"runtime_mods": {}, "pmca_tweaks": {"language": True}},
                cat_6400,
                cam_7c,
                mlv2_6400,
            )
            self.assertFalse(plan_7c_tweaks["blocking_errors"])

            # ILCE-6400 scanned while UI profile is ilce_6400a: reads ILCE-6400 hooks (not 6400A),
            # allows PMCA tweaks alone, and blocks cross-target runtime mods.
            dbg_6400 = _FakeDebugger(hook_state="v2", target_id="ilce_6400")
            svc_6400 = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg_6400,
                    msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
                ),
            )
            cam_6400_under_a = svc_6400.detect_camera(mlv2_status=mlv2_6400a)
            self.assertEqual(cam_6400_under_a["model_name"], "ILCE-6400")
            self.assertEqual(cam_6400_under_a["mlv2_hook_state"], "unknown")
            tweak_only_cross = svc_6400.plan_install(
                {"runtime_mods": {}, "pmca_tweaks": {"recLimit": True}},
                cat_6400a,
                cam_6400_under_a,
                mlv2_6400a,
            )
            self.assertFalse(tweak_only_cross["blocking_errors"])
            cross_mod_plan = svc_6400.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat_6400a,
                cam_6400_under_a,
                mlv2_6400a,
            )
            self.assertTrue(any("Switch target profile first" in e for e in cross_mod_plan["blocking_errors"]))


class TestRearLcd60fpsMod(unittest.TestCase):
    def test_catalog_and_unicorn_suites_for_ilce6400_and_ilce6400a(self):
        from mods.rear_lcd_60fps.test_mod_v2_unicorn import ORIG_BACKUP_READ_14B, run_suite

        mod_6400 = (PROJECT_ROOT / "mods" / "rear_lcd_60fps" / "RearLcd60fps.mod").read_bytes()
        mod_6400a = (PROJECT_ROOT / "mods" / "ilce_6400a" / "RearLcd60fps.mod").read_bytes()

        info_6400 = parse_smod(mod_6400, filename="RearLcd60fps.mod")
        info_6400a = parse_smod(mod_6400a, filename="RearLcd60fps.mod")
        self.assertEqual(info_6400.name, "Rear LCD 60fps")
        self.assertEqual(info_6400a.name, "Rear LCD 60fps")
        self.assertEqual(info_6400.bss_size, 36)
        self.assertTrue(info_6400.has_targets)
        self.assertEqual(info_6400.hook_count, 0)
        self.assertEqual(info_6400a.bss_size, 32)
        self.assertEqual(info_6400a.hooks[0]["target"], "0x0405c204")
        self.assertEqual(info_6400a.hooks[0]["orig_hex"], ORIG_BACKUP_READ_14B.hex())

        libb_a = (
            PROJECT_ROOT
            / "firmware/extracted_a6400a_v101/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libbackup.so"
        )
        if libb_a.is_file():
            self.assertEqual(libb_a.read_bytes()[0x1204 : 0x1204 + 14], ORIG_BACKUP_READ_14B)

        with tempfile.TemporaryDirectory() as tmp:
            cat_6400 = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp) / "d1", target_id="ilce_6400")
            m6400 = next(m for m in cat_6400["runtime_mods"] if m["id"] == "rear_lcd_60fps")
            self.assertTrue(m6400["available"])
            self.assertTrue(str(m6400["path"]).endswith("RearLcd60fps.mod"))

        run_suite(mod_6400, "ilce_6400", bias_backup=0, bias_view=0)
        run_suite(mod_6400, "ilce_6400", bias_backup=0x00300000, bias_view=-0x00400000)
        run_suite(mod_6400a, "ilce_6400a", bias_backup=0, bias_view=0)
        run_suite(mod_6400a, "ilce_6400a", bias_backup=0x00300000, bias_view=-0x00400000)


class TestWiFiSyncMod(unittest.TestCase):
    """WiFiSync ships like the other mods: a committed package, listed on both catalog targets."""

    def test_one_package_listed_on_both_targets(self):
        path = PROJECT_ROOT / "mods" / "wifisync" / "WiFiSync.mod"
        info = parse_smod(path.read_bytes(), filename="WiFiSync.mod")
        self.assertEqual(info.version, 2)
        self.assertEqual(info.name, "WiFiSync")
        self.assertEqual(info.hook_count, 0)  # the mod writes its capture hook itself at ON
        self.assertTrue(info.has_reloc)

        with tempfile.TemporaryDirectory() as tmp:
            for target_id in ("ilce_6400", "ilce_6400a"):
                cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp) / target_id, target_id=target_id)
                mod = next(m for m in cat["runtime_mods"] if m["id"] == "wifisync")
                self.assertTrue(mod["available"], target_id)
                self.assertEqual(Path(mod["path"]).name, "WiFiSync.mod")
                self.assertEqual(mod["smod"]["name"], "WiFiSync")
                self.assertEqual(mod["persistence"], "ram_only")
                # Run on one camera without a verification record: "usable", off by default,
                # so not in Guided Setup's Recommended preset (app.js presetMods() takes
                # status "verified" with default_enabled).
                self.assertEqual(mod["status"], "usable")
                self.assertFalse(mod["default_enabled"])
                self.assertTrue(mod["requires_ack"])
                self.assertIn("before power-off", mod["warning"])

            with self.assertRaises(SmodError):
                import_custom_mod_bytes("WiFiSync.mod", path.read_bytes(), Path(tmp) / "custom")


def _install_fake_pmca_modules() -> dict[str, object]:
    """Construct an offline stand-in matching Sony-PMCA-RE's platform backup/tweak classes."""
    import abc
    from collections import OrderedDict
    import types

    pmca_mod = types.ModuleType("pmca")
    plat_mod = types.ModuleType("pmca.platform")
    be_pkg = types.ModuleType("pmca.platform.backend")
    senser_mod = types.ModuleType("pmca.platform.backend.senser")
    backup_mod = types.ModuleType("pmca.platform.backup")
    tweaks_mod = types.ModuleType("pmca.platform.tweaks")

    class SenserPlatformBackend:
        def __init__(self, dev):
            self.dev = dev

        def start(self):
            self.dev.readHasp()

        def readBackup(self, prop_id):
            return self.dev.readBackup(prop_id)

        def writeBackup(self, prop_id, data):
            self.dev.writeBackup(prop_id, data)

        def syncBackup(self):
            self.dev.saveBackup(0)

        def getBackupStatus(self):
            return self.dev.getBackupPresetDataStatus()

        def getBackupData(self):
            return self.dev.getBackupPresetData(True)

        def setBackupData(self, data):
            self.dev.setBackupPresetData(2, data)

        def setBackupProtection(self, enable):
            self.dev.setBackupId1(enable)

    class BackupProp:
        def __init__(self, data_iface, prop_id, size):
            self.dataInterface = data_iface
            self.id = prop_id
            self.size = size

        def read(self):
            data = self.dataInterface.readProp(self.id)
            if len(data) != self.size:
                raise Exception("Wrong size")
            return data

        def write(self, data):
            if len(data) != self.size:
                raise Exception("Wrong size")
            self.dataInterface.writeProp(self.id, data)

    class CompoundBackupProp:
        def __init__(self, data_iface, props):
            self._props = [BackupProp(data_iface, pid, sz) for pid, sz in props]
            self.size = sum(sz for _, sz in props)

        def read(self):
            return b"".join(p.read() for p in self._props)

        def write(self, data):
            if len(data) != self.size:
                raise Exception("Wrong size")
            for p in self._props:
                p.write(data[: p.size])
                data = data[p.size :]

    class BackupPlatformDataInterface:
        def __init__(self, backend):
            self.backend = backend

        def getRegion(self):
            return self.backend.getBackupStatus()[0x14:].decode("latin1").rstrip("\0")

        def readProp(self, prop_id):
            return self.backend.readBackup(prop_id)

        def writeProp(self, prop_id, data):
            return self.backend.writeBackup(prop_id, data)

    class BackupInterface:
        UC2_LANGS = [1, 0, 1, 0, 1, 1, 0, 1, 1] + [0] * 26

        def __init__(self, data_iface):
            self.dataInterface = data_iface
            self._props = OrderedDict(
                [
                    ("recLimit", CompoundBackupProp(data_iface, [(0x003C0373 + i, 1) for i in range(3)])),
                    ("recLimit4k", BackupProp(data_iface, 0x003C04B6, 2)),
                    ("palNtscSelector", BackupProp(data_iface, 0x01070148, 1)),
                    ("language", CompoundBackupProp(data_iface, [(0x010D008F + i, 1) for i in range(35)])),
                    ("usbAppInstaller", BackupProp(data_iface, 0x01640001, 1)),
                ]
            )

        def readProp(self, name):
            return self._props[name].read()

        def writeProp(self, name, data):
            return self._props[name].write(data)

        def getRegion(self):
            return self.dataInterface.getRegion()

        def getDefaultLanguages(self, region):
            return {"ALLLANG": [1] * 35, "UC2": list(self.UC2_LANGS)}[region]

    class BackupTweak(abc.ABC):
        def __init__(self, backup, name, check_value):
            self._backup = backup
            self._name = name
            self._checkValue = check_value

        def read(self):
            return self._backup.readProp(self._name)

        def available(self):
            try:
                data = self.read()
                return (data in [self.onValue(), self.offValue()]) if self._checkValue else True
            except Exception:
                return False

        def enabled(self):
            return self.read() == self.onValue()

        def setEnabled(self, enabled):
            self._backup.writeProp(self._name, self.onValue() if enabled else self.offValue())

        def strValue(self):
            return "Enabled" if self.enabled() else "Disabled"

        @abc.abstractmethod
        def offValue(self):
            pass

        @abc.abstractmethod
        def onValue(self):
            pass

    class BooleanBackupTweak(BackupTweak):
        def __init__(self, backup, name):
            super().__init__(backup, name, True)

        def offValue(self):
            return b"\x00"

        def onValue(self):
            return b"\x01"

    class RecLimitTweak(BackupTweak):
        def __init__(self, backup):
            super().__init__(backup, "recLimit", False)

        def offValue(self):
            return bytearray([0, 29, 50])

        def onValue(self):
            return bytearray([13, 1, 0])

        def strValue(self):
            h, m, s = bytearray(self.read())
            return f"{h}h {m:02d}m {s:02d}s"

    class RecLimit4kTweak(BackupTweak):
        def __init__(self, backup):
            super().__init__(backup, "recLimit4k", False)

        def offValue(self):
            return struct.pack("<H", 300)

        def onValue(self):
            return struct.pack("<H", 0x7FFF)

        def strValue(self):
            limit = struct.unpack("<H", self.read())[0]
            return f"{limit}s"

    class LanguageTweak(BackupTweak):
        BACKUP_LANG_ENABLED = 1
        BACKUP_LANG_DISABLED = 2

        def __init__(self, backup):
            super().__init__(backup, "language", False)

        def available(self):
            try:
                _ = self.read()
                for v in bytearray(self.read()):
                    if v not in (self.BACKUP_LANG_ENABLED, self.BACKUP_LANG_DISABLED):
                        return False
                self.offValue()
                return True
            except Exception:
                return False

        def _getLangs(self, region):
            return bytearray(
                self.BACKUP_LANG_ENABLED if flag else self.BACKUP_LANG_DISABLED
                for flag in self._backup.getDefaultLanguages(region)
            )

        def offValue(self):
            region = self._backup.getRegion()
            return self._getLangs(region[region.index("_") + 1 :])

        def onValue(self):
            return self._getLangs("ALLLANG")

        def strValue(self):
            val = bytearray(self.read())
            return f"{sum(1 for x in val if x == self.BACKUP_LANG_ENABLED)} / {len(val)} languages activated"

    class TweakInterface:
        def __init__(self, backend):
            # Reproduces Sony-PMCA-RE's exact failure mode when BACKUP_PDT_READ stalls.
            try:
                backend.getBackupData()
            except Exception:
                self.backupPatch = None
                return
            raise AssertionError("TweakInterface must never be used")

    senser_mod.SenserPlatformBackend = SenserPlatformBackend
    backup_mod.BackupPlatformDataInterface = BackupPlatformDataInterface
    backup_mod.BackupInterface = BackupInterface
    tweaks_mod.BooleanBackupTweak = BooleanBackupTweak
    tweaks_mod.LanguageTweak = LanguageTweak
    tweaks_mod.RecLimit4kTweak = RecLimit4kTweak
    tweaks_mod.RecLimitTweak = RecLimitTweak
    tweaks_mod.TweakInterface = TweakInterface
    return {
        "pmca": pmca_mod,
        "pmca.platform": plat_mod,
        "pmca.platform.backend": be_pkg,
        "pmca.platform.backend.senser": senser_mod,
        "pmca.platform.backup": backup_mod,
        "pmca.platform.tweaks": tweaks_mod,
    }


class _FakeIlce6400SenserCam:
    """Simulates ILCE-6400 backup.ko Senser behavior, including PDT_READ pipe stall & ID1 lock."""

    def __init__(self, *, region: str = "CX62600_UC2"):
        self.region = region
        self.id1_locked = True
        self.hasp_reads = 0
        self.save_calls = 0
        self.id1_history: list[bool] = []
        self.read_counts: dict[int, int] = {}
        uc2_langs = [1, 0, 1, 0, 1, 1, 0, 1, 1] + [0] * 26
        # (value_bytes, protected_attr_bit0)
        self.ram: dict[int, tuple[bytes, bool]] = {
            0x003C0373: (b"\x00", False),
            0x003C0374: (b"\x1d", False),
            0x003C0375: (b"\x32", False),
            # ILCE-6400 0x003c04b6 is a 1-byte property (0x0c), not the 2-byte legacy recLimit4k.
            0x003C04B6: (b"\x0c", False),
            0x01070148: (b"\x00", True),
            0x01640001: (b"\x01", False),
        }
        for idx, enabled in enumerate(uc2_langs):
            self.ram[0x010D008F + idx] = (bytes([1 if enabled else 2]), True)
        self.flash: dict[int, bytes] = {k: v[0] for k, v in self.ram.items()}

    def readHasp(self) -> bytes:
        self.hasp_reads += 1
        return b"\x00"

    def getBackupPresetData(self, _from_memory: bool) -> bytes:
        raise IOError("[Errno 32] Pipe error on SONY_ADJUST_BACKUP_PDT_READ")

    def setBackupPresetData(self, _mode: int, _data: bytes) -> None:
        raise AssertionError("setBackupPresetData must never be called")

    def getBackupPresetDataStatus(self) -> bytes:
        return b"\x00" * 0x14 + self.region.encode("latin1").ljust(0x20, b"\x00")

    def setBackupId1(self, enable: bool) -> int:
        self.id1_locked = bool(enable)
        self.id1_history.append(self.id1_locked)
        return 0

    def readBackup(self, prop_id: int) -> bytes:
        key = int(prop_id)
        self.read_counts[key] = self.read_counts.get(key, 0) + 1
        if key not in self.ram:
            raise RuntimeError("Senser adjust control error 129")
        return self.ram[key][0]

    def writeBackup(self, prop_id: int, data: bytes) -> None:
        key = int(prop_id)
        if not isinstance(data, bytes):
            raise TypeError(f"writeBackup expected immutable bytes, got {type(data).__name__}")
        if key not in self.ram:
            raise RuntimeError("Senser adjust control error 129")
        cur_val, protected = self.ram[key]
        if len(data) != len(cur_val):
            raise RuntimeError("Senser adjust control error 129")
        if protected and self.id1_locked:
            raise RuntimeError("Senser adjust control error 129")
        self.ram[key] = (data, protected)

    def saveBackup(self, subsystem: int) -> None:
        if subsystem != 0:
            raise AssertionError(f"Expected full saveBackup(0), got {subsystem}")
        self.save_calls += 1
        self.flash = {k: v[0] for k, v in self.ram.items()}


class TestPerPropertyPmcaTweaks(unittest.TestCase):
    def test_live_transport_queries_applies_and_reverts_tweaks_without_pdt_read(self):
        from src.a6400.mod_manager.camera_service import LiveCameraTransport

        fake_mods = _install_fake_pmca_modules()
        cam = _FakeIlce6400SenserCam()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict("sys.modules", fake_mods), \
             mock.patch("src.a6400.mod_manager.camera_service.ensure_pmca", return_value=Path(tmp)):
            transport = LiveCameraTransport(PROJECT_ROOT, Path(tmp))

            queried = {row["id"]: row for row in transport.query_tweaks(cam)}
            # 1-byte 0x003c04b6 on ILCE-6400 is cleanly excluded; PDT_READ was never called.
            self.assertEqual(set(queried), {"recLimit", "language", "palNtscSelector", "usbAppInstaller"})
            self.assertFalse(queried["recLimit"]["enabled"])
            self.assertFalse(queried["language"]["enabled"])
            self.assertFalse(queried["palNtscSelector"]["enabled"])
            # Per-instance cache avoids redundant 35-byte language re-reads during query.
            self.assertEqual(cam.read_counts[0x010D008F], 1)

            applied = transport.apply_tweaks(
                cam,
                {"recLimit": True, "language": True, "palNtscSelector": True},
            )
            by_id = {r["id"]: r for r in applied}
            self.assertTrue(by_id["recLimit"]["enabled"])
            self.assertEqual(by_id["recLimit"]["value"], "13h 01m 00s")
            self.assertTrue(by_id["language"]["enabled"])
            self.assertEqual(by_id["language"]["value"], "35 / 35 languages activated")
            self.assertTrue(by_id["palNtscSelector"]["enabled"])
            self.assertEqual(cam.id1_history, [False, True])
            self.assertEqual(cam.save_calls, 1)
            self.assertTrue(cam.id1_locked)
            self.assertEqual(cam.flash[0x01070148], b"\x01")
            self.assertTrue(all(cam.flash[0x010D008F + i] == b"\x01" for i in range(35)))

            # Revert back to stock UC2 defaults via apply_tweaks.
            reverted = transport.apply_tweaks(
                cam,
                {"recLimit": False, "language": False, "palNtscSelector": False},
            )
            self.assertTrue(all(not r["enabled"] for r in reverted))
            self.assertEqual(cam.flash[0x01070148], b"\x00")
            self.assertEqual(sum(1 for i in range(35) if cam.flash[0x010D008F + i] == b"\x01"), 6)
            self.assertTrue(cam.id1_locked)

            # Requesting unavailable recLimit4k fails closed without unlocking or saving.
            saves_before = cam.save_calls
            with self.assertRaisesRegex(RuntimeError, "recLimit4k.*not available"):
                transport.apply_tweaks(cam, {"recLimit4k": True})
            self.assertEqual(cam.save_calls, saves_before)
            self.assertTrue(cam.id1_locked)

            # Mid-write failure still re-locks ID1 protection and skips saveBackup.
            with mock.patch.object(cam, "writeBackup", side_effect=RuntimeError("Injected write failure")):
                with self.assertRaisesRegex(RuntimeError, "Injected write failure"):
                    transport.apply_tweaks(cam, {"palNtscSelector": True})
            self.assertEqual(cam.save_calls, saves_before)
            self.assertTrue(cam.id1_locked)

            # Complete readout failure surfaces the underlying error instead of returning [].
            with mock.patch.object(cam, "readBackup", side_effect=IOError("USB disconnected")):
                with self.assertRaisesRegex(RuntimeError, "USB disconnected"):
                    transport.query_tweaks(cam)

    def test_combined_tweaks_bootstrap_single_senser_and_post_senser_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            for mod in cat["runtime_mods"]:
                if mod["id"].startswith("open_gate_"):
                    fake_mod = tmp_path / mod["filename"]
                    fake_mod.write_bytes(_make_smod_v2(mod["title"]))
                    mod["available"] = True
                    mod["path"] = str(fake_mod)

            payload_dir = tmp_path / "payloads"
            for rel in ("devcrashday_a6400/a6400_usb_debugd.elf", "devcrashday_a6400/hook/usb_debug_launcher.so"):
                p = payload_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"ELF")

            # 1) Onboarding abort with tweaks + bootstrap must write ZERO tweaks to camera.
            onboarding_transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc_onb = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "d_onb", transport=onboarding_transport)
            cam_onb = svc_onb.detect_camera(mlv2_status=mlv2_status)
            plan_onb = svc_onb.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {"recLimit": True}},
                cat,
                cam_onb,
                mlv2_status,
            )
            with mock.patch("src.a6400.mod_manager.camera_service.resolve_debugger_payload_root", return_value=payload_dir), \
                 mock.patch(
                     "src.a6400.mod_manager.camera_service.verify_camera_debugger_compatibility",
                     return_value={"compatible": False, "reason": "ABI mismatch"},
                 ):
                res_onb = svc_onb.execute_install(plan_onb, cat, mlv2_status, confirmed_permanent=True)
            self.assertEqual(res_onb["status"], "onboarding_collected")
            self.assertEqual(onboarding_transport.senser_calls, 1)
            self.assertEqual(onboarding_transport.applied_tweaks, {})

            # 2) Supported tweaks + bootstrap shares ONE Senser session (senser_calls == 1).
            dbg = _FakeDebugger(hook_state="stock", mlv2_entries=meta["entries"])
            boot_transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc_boot = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "d_boot", transport=boot_transport)
            cam_boot = svc_boot.detect_camera(mlv2_status=mlv2_status)
            plan_boot = svc_boot.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {"recLimit": True}},
                cat,
                cam_boot,
                mlv2_status,
            )
            with mock.patch("src.a6400.mod_manager.camera_service.resolve_debugger_payload_root", return_value=payload_dir), \
                 mock.patch("src.a6400.mod_manager.camera_service.verify_camera_debugger_compatibility", return_value={"compatible": True}), \
                 mock.patch("src.a6400.mod_manager.camera_service.upload_and_verify_debugger"):
                res_boot = svc_boot.execute_install(
                    plan_boot,
                    cat,
                    mlv2_status,
                    confirmed_permanent=True,
                    wait_for_power_cycle_cb=lambda probe_fn, _c: setattr(boot_transport, "debugger", dbg) or probe_fn(),
                )
            self.assertEqual(res_boot["status"], "success")
            self.assertEqual(boot_transport.senser_calls, 1)
            self.assertEqual(boot_transport.applied_tweaks, {"recLimit": True})

            # 3) Already-bootstrapped camera (Discord user flow): Senser suspends USB, then
            # mlv2_sync waits for reconnect before syncing runtime mods.
            dbg_ready = _FakeDebugger(hook_state="stock", mlv2_entries=meta["entries"])
            ready_transport = _FakeTransport(
                debugger=dbg_ready,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            orig_run_senser = ready_transport.run_senser

            def _senser_suspends_usb(cb):
                orig_run_senser(cb)
                ready_transport.debugger = None  # StopSenser disconnects USB until replug/power-cycle

            ready_transport.run_senser = _senser_suspends_usb  # type: ignore[method-assign]
            svc_ready = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "d_ready", transport=ready_transport)
            cam_ready = svc_ready.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam_ready["state"], "debugger_ready")
            plan_ready = svc_ready.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {"language": True}},
                cat,
                cam_ready,
                mlv2_status,
            )
            self.assertFalse(plan_ready["needs_debugger_bootstrap"])
            events: list[dict[str, object]] = []

            def _replug_msc(probe_fn, _cancel):
                self.assertFalse(probe_fn())
                ready_transport.debugger = dbg_ready
                return probe_fn()

            res_ready = svc_ready.execute_install(
                plan_ready,
                cat,
                mlv2_status,
                confirmed_permanent=True,
                progress_cb=events.append,
                wait_for_power_cycle_cb=_replug_msc,
            )
            self.assertEqual(res_ready["status"], "success")
            self.assertEqual(ready_transport.applied_tweaks, {"language": True})
            self.assertIn("/tmp_bt/mods/MenuTouchFull.mod", dbg_ready.files)
            self.assertTrue(any(e["step"] == "mlv2_sync" and e["status"] == "waiting_power_cycle" for e in events))
def _create_fake_mlv2_a6100_dir(path: Path, *, legacy_build_json: bool = False) -> dict[str, object]:
    path.mkdir(parents=True, exist_ok=True)
    core = b"MLCR/tmp_bt/mlv2/reload\x00A6100"
    entries = (0x05662B15, 0x05662B65, 0x05662B75)
    req = struct.pack("<4I3I2I", 0x5132484D, 2, 0x05662800, 1008, *entries, 0x6100ABCD, 1)
    req += struct.pack("<3I", 0, 0, 0)
    (path / "core.bin").write_bytes(core)
    (path / "mlv2.req").write_bytes(req)
    (path / "mlv2_guard_arm").write_bytes(b"GUARDARM_A6100")
    core_sha = hashlib.sha256(core).hexdigest()
    req_sha = hashlib.sha256(req).hexdigest()
    build_json: dict[str, object] = {
        "core": {"sha256": core_sha},
        "request": {"sha256": req_sha, "v1_builds": ["none"]},
    }
    if not legacy_build_json:
        build_json["target"] = "ilce_6100"
    (path / "build.json").write_text(json.dumps(build_json), encoding="utf-8")
    return {"entries": entries, "core_sha": core_sha, "req_sha": req_sha}


class TestIlce6100Support(unittest.TestCase):
    def test_parses_ilce_6100_shipped_mods_and_catalog(self):
        a6100_dir = PROJECT_ROOT / "mods" / "ilce_6100"
        mod_files = sorted(a6100_dir.glob("*.mod"), key=lambda p: p.name)
        self.assertEqual(
            [p.name for p in mod_files],
            [
                "Arrivederci.mod",
                "BitrateBoost.mod",
                "Cine422.mod",
                "DcvSoft.mod",
                "MenuTouchFull.mod",
                "ModsTabLook.mod",
                "PhotonBin6MP.mod",
                "PictureProfileUnlock.mod",
                "RearLcd60fps.mod",
                "SLog3Ext.mod",
                "SilentShutterUnlock.mod",
            ],
        )
        pb = a6100_dir / "PhotonBin6MP.mod"
        info = parse_smod(pb.read_bytes(), filename=pb.name)
        self.assertEqual(info.version, 2)
        self.assertGreater(info.code_size, 0)
        self.assertEqual(info.hook_count, 1)
        self.assertTrue(info.flags & 0x20)

        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp) / "data", target_id="ilce_6100")
            self.assertEqual(cat["target_id"], "ilce_6100")
            self.assertEqual(cat["target_model"], "ILCE-6100")
            self.assertEqual(cat["firmware_version"], "1.00")
            mods_by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertTrue(mods_by_id["photon_bin_6mp"]["available"])
            self.assertTrue(mods_by_id["photon_bin_6mp"]["default_enabled"])
            self.assertTrue(str(mods_by_id["photon_bin_6mp"]["path"]).endswith("PhotonBin6MP.mod"))
            for ported_id in ("menu_touch_full", "arrivederci"):
                self.assertTrue(mods_by_id[ported_id]["available"])
            # No a6100 Open Gate binary ships until one is tested on hardware.
            for og_id in ("open_gate_32", "open_gate_sensor"):
                self.assertFalse(mods_by_id[og_id]["available"])

    def test_mlv2_target_isolation_for_ilce_6100(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_6400 = tmp_path / "artifacts" / "tests" / "mlv2-6400"
            dir_6400a = tmp_path / "artifacts" / "tests" / "mlv2-6400a"
            dir_6100 = tmp_path / "artifacts" / "tests" / "mlv2-a6100-build"
            _create_fake_mlv2_dir(dir_6400)
            req_6400 = struct.pack(
                "<4I3I2I", 0x5132484D, 2, 0x05662800, 1028, 0x05662B15, 0x05662B65, 0x05662B75, 0x12345678, 0
            )
            (dir_6400 / "mlv2.req").write_bytes(req_6400)
            bj = json.loads((dir_6400 / "build.json").read_text(encoding="utf-8"))
            bj["request"]["sha256"] = hashlib.sha256(req_6400).hexdigest()
            (dir_6400 / "build.json").write_text(json.dumps(bj), encoding="utf-8")

            _create_fake_mlv2_a6400a_dir(dir_6400a)
            _create_fake_mlv2_a6100_dir(dir_6100, legacy_build_json=True)

            res_6400 = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data", target_id="ilce_6400")
            self.assertTrue(res_6400["available"])
            self.assertEqual(res_6400["target_id"], "ilce_6400")

            res_6100 = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data", target_id="ilce_6100")
            self.assertTrue(res_6100["available"])
            self.assertEqual(res_6100["target_id"], "ilce_6100")
            self.assertEqual(res_6100["shim_addr"], 0x05662800)

            res_6400a = resolve_mlv2_build(root=tmp_path, data_dir=tmp_path / "data", target_id="ilce_6400a")
            self.assertTrue(res_6400a["available"])
            self.assertEqual(res_6400a["target_id"], "ilce_6400a")

    def test_ilce_6100_msc_blocked_debugger_install_and_api_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_6400 = tmp_path / "mlv2_6400"
            dir_6100 = tmp_path / "mlv2_6100"
            _create_fake_mlv2_dir(dir_6400)
            meta_6100 = _create_fake_mlv2_a6100_dir(dir_6100)
            mlv2_6400 = validate_mlv2_build(dir_6400)
            mlv2_6100 = validate_mlv2_build(dir_6100)
            self.assertEqual(mlv2_6100["target_id"], "ilce_6100")

            cat_6100 = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6100")

            # In MSC mode without active debugger, Senser bootstrap is blocked fail-closed.
            svc_msc = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=None,
                    msc_identity={"model_name": "ILCE-6100", "model_code": "4", "firmware_version": "1.00"},
                ),
            )
            cam_msc = svc_msc.detect_camera(mlv2_status=mlv2_6100)
            self.assertEqual(cam_msc["state"], "msc_sd_boot")
            self.assertEqual(cam_msc["bootstrap_mode"], "sd_boot_only")
            # Without SD card / companion binaries, SD-boot plan blocks fail-closed.
            with mock.patch("src.a6400.mod_manager.sd_sync.list_sd_drives", return_value=[]):
                msc_plan = svc_msc.plan_install(
                    {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                    cat_6100,
                    cam_msc,
                    mlv2_6100,
                )
            self.assertTrue(msc_plan["blocking_errors"])
            self.assertTrue(msc_plan["needs_sd_boot_install"])
            self.assertFalse(msc_plan["needs_debugger_bootstrap"])

            # With SD card + companion binaries + Senser, SD-boot install writes MLV2.TAR and /setting/*.
            comp_dir = dir_6100 / "companion"
            comp_dir.mkdir(parents=True, exist_ok=True)
            (comp_dir / "mlv2_sd_boot_hook.so").write_bytes(b"HOOK_ELF")
            (comp_dir / "mlv2_card_read.elf").write_bytes(b"READ_ELF")
            sd_root = tmp_path / "sd_card"
            (sd_root / "DCIM").mkdir(parents=True)
            class _FakeSdBootCam:
                def __init__(self) -> None:
                    self.files: dict[str, bytes] = {"/etc/ld.so.preload": b""}

                def readFile(self, path: str) -> bytes:
                    return self.files[path]

                def writeFile(self, path: str, data: bytes) -> None:
                    self.files[path] = data

                def deleteFile(self, path: str) -> None:
                    del self.files[path]

            class _FakeSdBootCamAbsent(_FakeSdBootCam):
                def readFile(self, path: str) -> bytes:
                    if path not in self.files:
                        raise RuntimeError("Senser file control error 130")
                    return self.files[path]

            fake_cam = _FakeSdBootCamAbsent()
            sd_transport = _FakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-6100", "model_code": "4", "firmware_version": "1.00"},
            )
            sd_transport.run_senser = lambda cb: cb(fake_cam)  # type: ignore[method-assign]
            svc_sd = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=sd_transport,
            )
            with mock.patch(
                "src.a6400.mod_manager.sd_sync.list_sd_drives",
                return_value=[{"root": str(sd_root), "looks_like_sony_sd": True}],
            ):
                sd_plan = svc_sd.plan_install(
                    {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                    cat_6100,
                    cam_msc,
                    mlv2_6100,
                )
            self.assertFalse(sd_plan["blocking_errors"])
            self.assertTrue(sd_plan["needs_sd_boot_install"])
            sd_res = svc_sd.execute_install(sd_plan, cat_6100, mlv2_6100, confirmed_permanent=True)
            self.assertEqual(sd_res["status"], "success")
            self.assertTrue((sd_root / "MLV2.TAR").is_file())
            self.assertIn(b"/setting/mlv2_sd_boot_hook.so", fake_cam.files["/etc/ld.so.preload"])
            self.assertIn("/setting/mlv2_sd_boot.sh", fake_cam.files)

            # All mods OFF deletes the card package.
            with mock.patch(
                "src.a6400.mod_manager.sd_sync.list_sd_drives",
                return_value=[{"root": str(sd_root), "looks_like_sony_sd": True, "has_mlv2_tar": True}],
            ):
                off_plan = svc_sd.plan_install(
                    {"runtime_mods": {"photon_bin_6mp": False}, "pmca_tweaks": {}},
                    cat_6100,
                    cam_msc,
                    mlv2_6100,
                )
            self.assertTrue(off_plan["has_changes"])
            svc_sd.execute_install(off_plan, cat_6100, mlv2_6100, confirmed_permanent=True)
            self.assertFalse((sd_root / "MLV2.TAR").exists())

            # A lone removable drive without Sony folders is never written.
            with mock.patch(
                "src.a6400.mod_manager.sd_sync.list_sd_drives",
                return_value=[{"root": str(sd_root), "looks_like_sony_sd": False}],
            ):
                other_plan = svc_sd.plan_install(
                    {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                    cat_6100,
                    cam_msc,
                    mlv2_6100,
                )
            self.assertTrue(other_plan["blocking_errors"])

            # Restore removes the hook line and every SD-Boot file.
            restored = svc_sd.restore_stock()
            self.assertEqual(restored["status"], "restored")
            self.assertNotIn(b"mlv2_sd_boot_hook", fake_cam.files.get("/etc/ld.so.preload", b""))
            self.assertFalse([f for f in fake_cam.files if f.startswith("/setting/")])

            # When a native debugger session is active (e.g. SD-boot / QEMU), install succeeds.
            dbg_6100 = _FakeDebugger(
                hook_state="stock",
                im_pid=144,
                view_base=0x136A2000,
                testcmd_base=0x04CE0000,
                target_id="ilce_6100",
                mlv2_entries=meta_6100["entries"],
            )
            svc_dbg = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg_6100,
                    msc_identity={"model_name": "ILCE-6100", "model_code": "4", "firmware_version": "1.00"},
                ),
            )
            cam_dbg = svc_dbg.detect_camera(mlv2_status=mlv2_6100)
            self.assertEqual(cam_dbg["state"], "debugger_ready")
            self.assertEqual(cam_dbg["model_name"], "ILCE-6100")

            bad_plan = svc_dbg.plan_install(
                {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                cat_6100,
                cam_dbg,
                mlv2_6400,
            )
            self.assertTrue(any("does not match catalog target" in e for e in bad_plan["blocking_errors"]))

            good_plan = svc_dbg.plan_install(
                {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                cat_6100,
                cam_dbg,
                mlv2_6100,
            )
            self.assertFalse(good_plan["blocking_errors"])
            receipt = svc_dbg.execute_install(good_plan, cat_6100, mlv2_6100, confirmed_permanent=True)
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(receipt["mlv2_sync"]["target_id"], "ilce_6100")
            self.assertTrue(receipt["mlv2_sync"]["hooks_point_to_v2"])
            self.assertIn("/tmp_bt/mods/PhotonBin6MP.mod", dbg_6100.files)

            cam_after = svc_dbg.detect_camera(mlv2_status=mlv2_6100)
            self.assertEqual(cam_after["mlv2_hook_state"], "v2")

            # Red-team: ILCE-6100 reporting FW 1.01 (e.g. ILCE-6100A) must be rejected fail-closed.
            svc_wrong_fw = CameraService(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                transport=_FakeTransport(
                    debugger=dbg_6100,
                    msc_identity={"model_name": "ILCE-6100", "model_code": "4", "firmware_version": "1.01"},
                ),
            )
            cam_wrong_fw = svc_wrong_fw.detect_camera(mlv2_status=mlv2_6100)
            wrong_fw_plan = svc_wrong_fw.plan_install(
                {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                cat_6100,
                cam_wrong_fw,
                mlv2_6100,
            )
            self.assertTrue(any("not in qualified firmware list" in e for e in wrong_fw_plan["blocking_errors"]))

            api = ModManagerApi(
                root=PROJECT_ROOT,
                data_dir=tmp_path / "data",
                service=svc_dbg,
                drive_provider=lambda: [],
            )
            switched = api.set_target_profile("ilce_6100")
            self.assertEqual(switched["target_id"], "ilce_6100")
            self.assertEqual(switched["catalog"]["target_model"], "ILCE-6100")
            folder_res = api.set_mlv2_folder(str(dir_6100))
            self.assertEqual(folder_res["toolchain"]["mlv2"]["target_id"], "ilce_6100")

            # Red-team: set_mlv2_folder rejects a wrong-target MLv2 folder while ilce_6100 is active.
            with self.assertRaises(ValueError):
                api.set_mlv2_folder(str(dir_6400))

            # Red-team: Senser-only methods must refuse sd_boot_only on ILCE-6100.
            with self.assertRaises(RuntimeError):
                svc_msc.read_live_tweaks()
            compat_res = svc_msc.check_debugger_compatibility()
            self.assertFalse(compat_res["compatible"])
            self.assertIn("sd_boot_only", str(compat_res["reason"]))
            with self.assertRaises(RuntimeError):
                svc_msc.collect_onboarding_bundle()

            # Red-team: ILCE-6100 in debugger_ready mode while UI profile is ilce_6400 must fail closed.
            cat_6400 = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6400")
            cam_6100_under_6400 = svc_dbg.detect_camera(mlv2_status=mlv2_6400)
            self.assertEqual(cam_6100_under_6400["mlv2_hook_state"], "v2_core_staged")
            cross_profile_plan = svc_dbg.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat_6400,
                cam_6100_under_6400,
                mlv2_6400,
            )
            self.assertTrue(any("Switch target profile first" in e for e in cross_profile_plan["blocking_errors"]))

            # Red-team: build.json with target="a6100" normalizes to "ilce_6100".
            dir_a6100_alias = tmp_path / "mlv2_a6100_alias"
            _create_fake_mlv2_a6100_dir(dir_a6100_alias)
            bj_alias = json.loads((dir_a6100_alias / "build.json").read_text(encoding="utf-8"))
            bj_alias["target"] = "a6100"
            (dir_a6100_alias / "build.json").write_text(json.dumps(bj_alias), encoding="utf-8")
            self.assertEqual(validate_mlv2_build(dir_a6100_alias)["target_id"], "ilce_6100")

    def test_ilce_6100_sd_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sd_root = tmp_path / "sd"
            (sd_root / "DCIM").mkdir(parents=True)
            cat_6100 = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data", target_id="ilce_6100")
            photon = next(m for m in cat_6100["runtime_mods"] if m["id"] == "photon_bin_6mp")
            managed = {str(m["filename"]) for m in cat_6100["runtime_mods"]}
            plan = plan_sd_sync(sd_root, [photon], managed)
            result = execute_sd_sync(sd_root, plan, data_dir=tmp_path / "data")
            self.assertEqual(len(result["copied"]), 1)
            self.assertTrue((sd_root / "mods" / "PhotonBin6MP.mod").is_file())
            self.assertTrue((sd_root / "mods" / "SHA256SUMS.txt").is_file())

    def test_linux_and_macos_removable_drive_detection(self):
        from src.a6400.mod_manager.sd_sync import (
            _detect_linux_removable_drives,
            _detect_macos_removable_drives,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Linux: /proc/mounts + /sys/block fixture
            sd_mnt = tmp_path / "media" / "user" / "SONY_SD"
            fixed_mnt = tmp_path / "mnt" / "fixed"
            sd_mnt.mkdir(parents=True)
            fixed_mnt.mkdir(parents=True)

            sys_block = tmp_path / "sys_block"
            (sys_block / "sdb").mkdir(parents=True)
            (sys_block / "sdb" / "removable").write_text("1\n", encoding="ascii")
            (sys_block / "nvme0n1").mkdir(parents=True)
            (sys_block / "nvme0n1" / "removable").write_text("0\n", encoding="ascii")

            mounts = tmp_path / "proc_mounts"
            mounts.write_text(
                f"/dev/nvme0n1p1 / ext4 rw 0 0\n"
                f"/dev/nvme0n1p2 {fixed_mnt} ext4 rw 0 0\n"
                f"/dev/loop0 /snap/core squashfs ro 0 0\n"
                f"/dev/sdb1 {sd_mnt} vfat rw 0 0\n",
                encoding="utf-8",
            )
            linux_drives = _detect_linux_removable_drives(mounts_path=mounts, sys_block_root=sys_block)
            self.assertEqual(len(linux_drives), 1)
            self.assertEqual(linux_drives[0]["root"], str(sd_mnt))
            self.assertEqual(linux_drives[0]["fs_type"], "vfat")

            # Linux: internal mmcblk0p1 SD card reader (removable=0, device/type=SD) included,
            # while soldered eMMC (type=MMC) and external USB ext4 backup disk are excluded!
            mmc_sd_mnt = tmp_path / "media" / "user" / "INTERNAL_SD"
            emmc_mnt = tmp_path / "media" / "user" / "EMMC_BOOT"
            usb_ext4_mnt = tmp_path / "mnt" / "usb_backup"
            mmc_sd_mnt.mkdir(parents=True)
            emmc_mnt.mkdir(parents=True)
            usb_ext4_mnt.mkdir(parents=True)

            (sys_block / "mmcblk0" / "device").mkdir(parents=True)
            (sys_block / "mmcblk0" / "removable").write_text("0\n", encoding="ascii")
            (sys_block / "mmcblk0" / "device" / "type").write_text("SD\n", encoding="ascii")

            (sys_block / "mmcblk1" / "device").mkdir(parents=True)
            (sys_block / "mmcblk1" / "removable").write_text("0\n", encoding="ascii")
            (sys_block / "mmcblk1" / "device" / "type").write_text("MMC\n", encoding="ascii")

            (sys_block / "sdc").mkdir(parents=True)
            (sys_block / "sdc" / "removable").write_text("1\n", encoding="ascii")

            mounts.write_text(
                f"/dev/nvme0n1p1 / ext4 rw 0 0\n"
                f"/dev/nvme0n1p2 {fixed_mnt} ext4 rw 0 0\n"
                f"/dev/sdc1 {usb_ext4_mnt} ext4 rw 0 0\n"
                f"/dev/mmcblk1p1 {emmc_mnt} vfat rw 0 0\n"
                f"/dev/mmcblk0p1 {mmc_sd_mnt} exfat rw 0 0\n"
                f"/dev/sdb1 {sd_mnt} vfat rw 0 0\n",
                encoding="utf-8",
            )
            linux_drives2 = _detect_linux_removable_drives(mounts_path=mounts, sys_block_root=sys_block)
            self.assertEqual([d["root"] for d in linux_drives2], [str(mmc_sd_mnt), str(sd_mnt)])

            # macOS: /Volumes + diskutil info fixture (exclude APFS Time Machine SSD and Disk Image .dmg)
            volumes = tmp_path / "Volumes"
            mac_hd = volumes / "Macintosh HD"
            sony_vol = volumes / "ILCE6100_SD"
            tm_ssd = volumes / "TimeMachine_4TB"
            dmg_vol = volumes / "Installer_DMG"
            for v in (mac_hd, sony_vol, tm_ssd, dmg_vol):
                v.mkdir(parents=True)

            def fake_diskutil(vol: Path) -> dict[str, object]:
                if vol.name == "Macintosh HD":
                    return {"Internal": True, "RemovableMedia": False, "Ejectable": False, "VolumeName": "Macintosh HD", "FilesystemType": "apfs"}
                if vol.name == "TimeMachine_4TB":
                    return {"Internal": False, "BusProtocol": "USB", "VolumeName": "TimeMachine", "FilesystemType": "apfs", "FilesystemName": "APFS"}
                if vol.name == "Installer_DMG":
                    return {"Internal": False, "Ejectable": True, "BusProtocol": "Disk Image", "VolumeName": "Installer", "FilesystemType": "msdos", "FilesystemName": "MS-DOS FAT32"}
                return {"Internal": False, "RemovableMedia": True, "Ejectable": True, "BusProtocol": "Secure Digital", "VolumeName": "SONY_SD", "FilesystemType": "exfat", "FilesystemName": "ExFAT"}

            mac_drives = _detect_macos_removable_drives(
                volumes_root=volumes,
                diskutil_info_fn=fake_diskutil,
                check_root_dev=False,
            )
            self.assertEqual(len(mac_drives), 1)
            self.assertEqual(mac_drives[0]["root"], str(sony_vol))
            self.assertEqual(mac_drives[0]["label"], "SONY_SD")
            self.assertEqual(mac_drives[0]["fs_type"], "ExFAT")

    def test_red_team_deep_guards_and_sd_boot_tar_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            dir_6100 = tmp_path / "mlv2_6100"
            meta_6100 = _create_fake_mlv2_a6100_dir(dir_6100)
            mlv2_6100 = validate_mlv2_build(dir_6100)

            # 1. Craft MLv2 build with invalid shim_addr 0xDEADBEEF -> rejected by validate_mlv2_build
            bad_mlv2 = tmp_path / "mlv2_bad_shim"
            _create_fake_mlv2_a6100_dir(bad_mlv2)
            bad_req = struct.pack(
                "<4I3I2I", 0x5132484D, 2, 0xDEADBEEF, 1008, 0xDEADBF01, 0xDEADBF11, 0xDEADBF21, 0x1111, 0
            )
            (bad_mlv2 / "mlv2.req").write_bytes(bad_req)
            bj = json.loads((bad_mlv2 / "build.json").read_text(encoding="utf-8"))
            bj["request"]["sha256"] = hashlib.sha256(bad_req).hexdigest()
            (bad_mlv2 / "build.json").write_text(json.dumps(bj), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_mlv2_build(bad_mlv2)

            # 2. Target-scoped custom mods & ClassicChrome.mod allowed on ilce_6400 and as unbuilt builtin on ilce_6100
            cc_bytes = _make_smod_v2("Classic Chrome")
            added_6400 = import_custom_mod_bytes("ClassicChrome.mod", cc_bytes, data_dir, target_id="ilce_6400", root=tmp_path)
            self.assertEqual(added_6400["id"], "custom:ClassicChrome.mod")
            cat_6100_before = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_6100")
            self.assertFalse(any(m["id"] == "custom:ClassicChrome.mod" for m in cat_6100_before["runtime_mods"]))

            added_6100_builtin = import_custom_mod_bytes("ClassicChrome.mod", cc_bytes, data_dir, target_id="ilce_6100", root=tmp_path)
            self.assertEqual(added_6100_builtin["id"], "classic_chrome")
            cat_6100 = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_6100")
            cc_mod = next(m for m in cat_6100["runtime_mods"] if m["id"] == "classic_chrome")
            self.assertTrue(cc_mod["available"])

            # 3. PMCA Senser flash tweaks blocked on debugger_ready ILCE-6100 + CautionConfig MD5 check
            dbg_6100 = _FakeDebugger(
                hook_state="v2",
                im_pid=144,
                view_base=0x136A2000,
                testcmd_base=0x04CE0000,
                target_id="ilce_6100",
                mlv2_entries=meta_6100["entries"],
            )
            dbg_6100.files["/tmp_bt/mlv2/core.bin"] = (dir_6100 / "core.bin").read_bytes()
            dbg_6100.files["/tmp_bt/mods/ClassicChrome.mod"] = b"OLD_VERSION"
            svc = CameraService(
                root=PROJECT_ROOT,
                data_dir=data_dir,
                transport=_FakeTransport(
                    debugger=dbg_6100,
                    msc_identity={"model_name": "ILCE-6100", "model_code": "4", "firmware_version": ""},
                ),
            )
            cam_dbg = svc.detect_camera(mlv2_status=mlv2_6100)
            tweak_plan = svc.plan_install(
                {"runtime_mods": {}, "pmca_tweaks": {"language": True}},
                cat_6100,
                cam_dbg,
                mlv2_6100,
            )
            self.assertTrue(any("PMCA Senser flash tweaks are blocked" in e for e in tweak_plan["blocking_errors"]))

            cam_bad_md5 = {**cam_dbg, "caution_md5": "00000000000000000000000000000000"}
            bad_md5_plan = svc.plan_install(
                {"runtime_mods": {"photon_bin_6mp": True}, "pmca_tweaks": {}},
                cat_6100,
                cam_bad_md5,
                mlv2_6100,
            )
            self.assertTrue(any("CautionConfig.so MD5" in e for e in bad_md5_plan["blocking_errors"]))

            # 4. Hot-reload handles reload_scan cleanly when updated SMOD v2 mod is currently OFF
            orig_run = dbg_6100._run_cmd

            def _scan_run(cmd: str) -> str:
                out = orig_run(cmd)
                if cmd.startswith("mv -f ") and "/tmp_bt/mlv2/reload" in cmd:
                    dbg_6100.files["/tmp_bt/mlv2/reload.result"] = b"reload_scan 00000001\n"
                return out

            dbg_6100._run_cmd = _scan_run  # type: ignore[method-assign]
            upd_plan = svc.plan_install(
                {"runtime_mods": {"classic_chrome": True}, "pmca_tweaks": {}},
                cat_6100,
                cam_dbg,
                mlv2_6100,
            )
            self.assertFalse(upd_plan["blocking_errors"])
            upd_receipt = svc.execute_install(upd_plan, cat_6100, mlv2_6100, confirmed_permanent=True)
            self.assertEqual(upd_receipt["mlv2_sync"]["mods_reloaded"][0]["base"], "staged_off")

            # 5. Export SD-Boot MLV2.TAR + mlv2_sd_boot.sh via ModManagerApi
            sd_root = tmp_path / "sd_card"
            (sd_root / "DCIM").mkdir(parents=True)
            api = ModManagerApi(
                root=PROJECT_ROOT,
                data_dir=data_dir,
                service=svc,
                drive_provider=lambda: [
                    {"root": str(sd_root), "letter": "SD", "label": "SONY", "fs_type": "exfat", "total_mb": 64000, "free_mb": 60000}
                ],
            )
            api.set_target_profile("ilce_6100")
            api.set_mlv2_folder(str(dir_6100))
            tar_res = api.export_sd_boot_tar(str(sd_root), {"photon_bin_6mp": True, "classic_chrome": True})
            self.assertTrue((sd_root / "MLV2.TAR").is_file())
            self.assertIn("PhotonBin6MP.mod", tar_res["receipt"]["members"])
            self.assertIn("ClassicChrome.mod", tar_res["receipt"]["members"])
            sh_text = Path(tar_res["receipt"]["script_path"]).read_text(encoding="ascii")
            self.assertIn(f"set -- {tar_res['receipt']['tar_sha256']}", sh_text)


class TestFujiModsAndCrossPlatformFixes(unittest.TestCase):
    def test_fuji_mods_present_and_verified_in_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_6400")
            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            for mod_id, fname, expected_status in (
                ("film_simulations", "FilmSimulations.mod", "verified"),
                ("film_post", "FilmPost.mod", "verified"),
            ):
                self.assertIn(mod_id, by_id)
                entry = by_id[mod_id]
                self.assertEqual(entry["filename"], fname)
                self.assertTrue(entry["available"], f"{mod_id} should be available on disk")
                self.assertTrue(entry["requires_ack"])
                self.assertEqual(entry["status"], expected_status)
                self.assertTrue(entry["flagship"])
                self.assertTrue(entry["device_tested"])
                self.assertEqual(entry["author"], "taylptrsn")
            self.assertIn("cine422", by_id)
            self.assertEqual(by_id["cine422"]["filename"], "Cine422.mod")
            self.assertTrue(by_id["cine422"]["available"])
            self.assertEqual(by_id["cine422"]["smod"]["version"], 2)
            self.assertTrue(by_id["cine422"]["smod"]["flags"] & 32)
            self.assertIn("silent_shutter_unlock", by_id)
            self.assertEqual(by_id["silent_shutter_unlock"]["filename"], "SilentShutterUnlock.mod")
            self.assertTrue(by_id["silent_shutter_unlock"]["available"])
            self.assertEqual(by_id["silent_shutter_unlock"]["smod"]["version"], 2)
            self.assertEqual(by_id["silent_shutter_unlock"]["smod"]["hook_count"], 1)
            self.assertTrue(by_id["silent_shutter_unlock"]["smod"]["flags"] & 4)

    def test_webview_runtime_allows_non_windows_native_backend(self) -> None:
        from src.a6400.mod_manager import webview_runtime

        with mock.patch.object(webview_runtime.sys, "platform", "darwin"), \
                tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(webview_runtime.desktop_runtime_available(base=Path(tmp)))
            fake_wv = mock.Mock()
            fake_wv.settings = {}
            prep = webview_runtime.prepare_webview(fake_wv, Path(tmp), base=Path(tmp))
            self.assertNotIn("gui", prep["start_kwargs"])

    def test_install_pyusb_libusb_backend_falls_back_to_libusb_package(self) -> None:
        import types

        from src.a6400.mod_manager import tools_bundle

        fake_libusb1 = types.SimpleNamespace(get_backend=lambda find_library=None: None)
        fake_backend = types.SimpleNamespace(__path__=[], libusb1=fake_libusb1)
        fake_pkg = types.SimpleNamespace(get_libusb1_backend=lambda: "pkg-backend")
        modules = {
            "usb": types.SimpleNamespace(__path__=[], backend=fake_backend),
            "usb.backend": fake_backend,
            "usb.backend.libusb1": fake_libusb1,
            "libusb_package": fake_pkg,
        }
        with mock.patch.dict("sys.modules", modules), \
                mock.patch.object(tools_bundle, "_PYUSB_BACKEND_PATCHED", False):
            self.assertTrue(tools_bundle.install_pyusb_libusb_backend())
            self.assertEqual(fake_libusb1.get_backend(), "pkg-backend")

    def test_retired_movie_film_sims_removed_on_usb_and_sd_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir)
            mlv2_status = validate_mlv2_build(mlv2_dir)

            dbg = _FakeDebugger(hook_state="v2", mlv2_entries=meta["entries"])
            dbg.files["/tmp_bt/mods/MovieFilmSims.mod"] = b"OLD_RETIRED"
            dbg.files["/tmp_bt/mods/UserCustom.mod"] = b"KEEP_USER_MOD"
            transport = _FakeTransport(
                debugger=dbg,
                msc_identity={"model_name": "ILCE-6400", "model_code": "1", "firmware_version": "2.00"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=tmp_path / "data", transport=transport)
            cat = build_catalog(root=PROJECT_ROOT, data_dir=tmp_path / "data")
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "debugger_ready")

            usb_plan = svc.plan_install(
                {"runtime_mods": {"menu_touch_full": True}, "pmca_tweaks": {}},
                cat,
                cam,
                mlv2_status,
            )
            self.assertEqual([m["filename"] for m in usb_plan["mods_to_remove"]], ["MovieFilmSims.mod"])

            sd_root = tmp_path / "sd"
            (sd_root / "DCIM").mkdir(parents=True)
            (sd_root / "mods").mkdir(parents=True)
            (sd_root / "mods" / "MovieFilmSims.mod").write_bytes(b"OLD_RETIRED")
            (sd_root / "mods" / "UserCustom.mod").write_bytes(b"KEEP_USER_MOD")
            mtf = next(m for m in cat["runtime_mods"] if m["id"] == "menu_touch_full")
            sd_plan = plan_sd_sync(sd_root, [mtf], {m["filename"] for m in cat["runtime_mods"]})
            self.assertEqual([m["filename"] for m in sd_plan["to_remove"]], ["MovieFilmSims.mod"])

    def test_mod_manager_ui_and_spec_flagship_support(self) -> None:
        app_js = (PROJECT_ROOT / "tools" / "mod_manager_ui" / "app.js").read_text(encoding="utf-8")
        for needle in (
            "const orderedMods = [",
            "pill-flagship",
            "Device Tested",
            "by ${esc(mod.author)}",
            "fuji_flagship:",
            "ram:",
            "ram_rec:",
        ):
            self.assertIn(needle, app_js)

        spec = (PROJECT_ROOT / "tools" / "mod_manager.spec").read_text(encoding="utf-8")
        for needle in (
            "FilmSimulations.mod",
            "FilmPost.mod",
            "ilce_6400_8257",
            "ilce_7c_203",
            "ilce_7m3",
        ):
            self.assertIn(needle, spec)
        self.assertNotIn("MovieFilmSims.mod", spec)


class TestIlce7cTargets(unittest.TestCase):
    def test_ilce_7c_and_ilce_7c_203_catalogs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat_200 = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_7c")
            self.assertEqual(cat_200["target_model"], "ILCE-7C")
            self.assertEqual(cat_200["firmware_version"], "2.00")
            self.assertFalse(cat_200["pmca_supported"])
            by_id_200 = {m["id"]: m for m in cat_200["runtime_mods"]}
            self.assertTrue(by_id_200["focus_bracket"]["available"])
            self.assertFalse(by_id_200["menu_touch_full"]["available"])

            cat_203 = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_7c_203")
            self.assertEqual(cat_203["target_model"], "ILCE-7C")
            self.assertEqual(cat_203["firmware_version"], "2.03")
            self.assertFalse(cat_203["pmca_supported"])
            by_id_203 = {m["id"]: m for m in cat_203["runtime_mods"]}
            for mod_id in (
                "film_simulations",
                "film_post",
                "slog3_ext",
                "bitrate_boost",
                "menu_touch_full",
                "mods_tab_look",
                "arrivederci",
                "rear_lcd_60fps",
                "mods_ui",
                "movie_nr",
                "cine422",
                "silent_shutter_unlock",
                "wifisync",
            ):
                self.assertTrue(by_id_203[mod_id]["available"], f"a7c_203 {mod_id} should be available")
                self.assertEqual(by_id_203[mod_id]["smod"]["version"], 2, mod_id)
            self.assertTrue(by_id_203["menu_touch_full"]["smod"]["has_targets"])
            self.assertEqual(by_id_203["menu_touch_full"]["smod"]["hook_count"], 0)
            self.assertTrue(by_id_203["rear_lcd_60fps"]["smod"]["has_targets"])
            self.assertTrue(by_id_203["mods_tab_look"]["default_enabled"])
            for fuji_id in ("film_simulations", "film_post"):
                self.assertTrue(by_id_203[fuji_id]["flagship"])
                self.assertEqual(by_id_203[fuji_id]["author"], "taylptrsn")
            self.assertTrue(by_id_203["film_simulations"]["device_tested"])
            self.assertFalse(by_id_203["film_post"]["device_tested"])
            self.assertIn("6K Tier C", by_id_203["open_gate"]["target_note"])
            self.assertTrue(by_id_203["cine422"]["device_tested"])
            self.assertTrue(by_id_203["arrivederci"]["device_tested"])
            self.assertIn("B6/B8", by_id_203["arrivederci"]["target_note"])
            self.assertIn("E2600016", by_id_203["wifisync"]["target_note"])
            self.assertIn("E2600017", by_id_203["wifisync"]["target_note"])
            self.assertTrue(by_id_203["wifisync"]["device_tested"])
            self.assertEqual(by_id_203["wifisync"]["status"], "experimental")
            self.assertIn("E2600017", by_id_203["cine422"]["target_note"])
            self.assertEqual(by_id_203["rear_lcd_60fps"]["status"], "verified")
            self.assertTrue(by_id_203["rear_lcd_60fps"]["device_tested"])
            self.assertIn("E2600018", by_id_203["rear_lcd_60fps"]["target_note"])
            self.assertEqual(by_id_203["mods_ui"]["status"], "verified")
            self.assertTrue(by_id_203["mods_ui"]["device_tested"])
            self.assertIn("E2600018", by_id_203["mods_ui"]["target_note"])

    def test_validate_and_resolve_mlv2_build_for_a7c_targets(self) -> None:
        for tid in ("ilce_7c", "ilce_7c_203"):
            with tempfile.TemporaryDirectory() as tmp:
                bdir = Path(tmp) / f"mlv2_{tid}"
                _create_fake_mlv2_dir(bdir)
                info = json.loads((bdir / "build.json").read_text(encoding="utf-8"))
                info["target"] = "a7c" if tid == "ilce_7c" else "a7c_203"
                (bdir / "build.json").write_text(json.dumps(info), encoding="utf-8")

                verified = validate_mlv2_build(bdir)
                self.assertEqual(verified["target_id"], tid)

                res = resolve_mlv2_build(override_dir=bdir, target_id=tid)
                self.assertTrue(res["available"])
                self.assertEqual(res["target_id"], tid)

                other_tid = "ilce_7c_203" if tid == "ilce_7c" else "ilce_7c"
                mismatch = resolve_mlv2_build(override_dir=bdir, root=Path(tmp), target_id=other_tid)
                self.assertFalse(mismatch["available"])

    def test_camera_service_detects_ilce_7c_203_as_sd_boot_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            dbg = _FakeDebugger(target_id="ilce_7c_203", hook_state="v2")
            transport = _FakeTransport(
                debugger=dbg,
                msc_identity={"model_name": "ILCE-7C", "firmware_version": "2.03", "model_code": "ILCE-7C"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=data_dir, transport=transport)
            cam = svc.detect_camera(
                mlv2_status={
                    "target_id": "ilce_7c_203",
                    "available": True,
                    "entry_ints": [0x05662A19, 0x05662A69, 0x05662A79],
                }
            )
            self.assertEqual(cam["model_name"], "ILCE-7C")
            self.assertEqual(cam["firmware_version"], "2.03")
            self.assertEqual(cam["qualification"], "reference")
            self.assertEqual(cam["bootstrap_mode"], "sd_boot_only")
            self.assertEqual(cam["mlv2_hook_state"], "v2")


class TestIlce7m3Target(unittest.TestCase):
    def test_ilce_7m3_catalog_and_built_mods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_7m3")
            self.assertEqual(cat["target_model"], "ILCE-7M3")
            self.assertEqual(cat["firmware_version"], "4.04")
            self.assertFalse(cat["pmca_supported"])
            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertEqual(
                set(by_id),
                {
                    "film_simulations",
                    "film_post",
                    "slog3_ext",
                    "bitrate_boost",
                    "menu_touch_full",
                    "mods_tab_look",
                    "arrivederci",
                    "rear_lcd_60fps",
                    "hello_a7m3",
                    "movie_nr",
                    "cine422",
                    "wifisync",
                    "silent_shutter_unlock",
                },
            )
            for mod_id, entry in by_id.items():
                self.assertTrue(entry["available"], f"{mod_id} should be available")
                self.assertEqual(entry["smod"]["version"], 2, mod_id)
            self.assertTrue(by_id["menu_touch_full"]["smod"]["has_targets"])
            self.assertEqual(by_id["menu_touch_full"]["smod"]["hook_count"], 0)
            self.assertTrue(by_id["rear_lcd_60fps"]["smod"]["has_targets"])
            self.assertTrue(by_id["mods_tab_look"]["default_enabled"])
            for fuji_id in ("film_simulations", "film_post"):
                self.assertTrue(by_id[fuji_id]["flagship"])
                self.assertFalse(by_id[fuji_id]["device_tested"])
                self.assertEqual(by_id[fuji_id]["author"], "taylptrsn")

    def test_validate_and_resolve_mlv2_build_for_a7m3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "mlv2_ilce_7m3"
            _create_fake_mlv2_dir(bdir)
            info = json.loads((bdir / "build.json").read_text(encoding="utf-8"))
            info["target"] = "ilce_7m3"
            (bdir / "build.json").write_text(json.dumps(info), encoding="utf-8")

            verified = validate_mlv2_build(bdir)
            self.assertEqual(verified["target_id"], "ilce_7m3")

            res = resolve_mlv2_build(
                override_dir=bdir, root=Path(tmp), data_dir=Path(tmp), bundle_dir=Path(tmp), target_id="ilce_7m3"
            )
            self.assertTrue(res["available"])
            self.assertEqual(res["target_id"], "ilce_7m3")

            mismatch = resolve_mlv2_build(
                override_dir=bdir, root=Path(tmp), data_dir=Path(tmp), bundle_dir=Path(tmp), target_id="ilce_6400"
            )
            self.assertFalse(mismatch["available"])

    def test_camera_service_detects_ilce_7m3_as_jiritsu_ram_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            dbg = _FakeDebugger(target_id="ilce_7m3", hook_state="v2")
            transport = _FakeTransport(
                debugger=dbg,
                msc_identity={"model_name": "ILCE-7M3", "firmware_version": "4.04", "model_code": "ILCE-7M3"},
            )
            svc = CameraService(root=PROJECT_ROOT, data_dir=data_dir, transport=transport)
            cam = svc.detect_camera(
                mlv2_status={
                    "target_id": "ilce_7m3",
                    "available": True,
                    "entry_ints": [0x05662A19, 0x05662A69, 0x05662A79],
                }
            )
            self.assertEqual(cam["model_name"], "ILCE-7M3")
            self.assertEqual(cam["firmware_version"], "4.04")
            self.assertEqual(cam["qualification"], "reference")
            self.assertEqual(cam["bootstrap_mode"], "jiritsu_ram_only")
            self.assertEqual(cam["mlv2_hook_state"], "v2")

    def test_camera_service_ilce_7m3_msc_jiritsu_ram_plan_and_execute(self) -> None:
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            bdir = tmp_path / "mlv2_ilce_7m3"
            bdir.mkdir(parents=True)
            core_b = b"MLCR" + b"\x02\x00\x00\x00" + b"\x11" * 32
            req_b = b"ML2Q" + b"\x02\x00\x00\x00" + b"\x22" * 64
            guard_b = b"\x7fELF" + b"\x33" * 32
            (bdir / "core.bin").write_bytes(core_b)
            (bdir / "mlv2.req").write_bytes(req_b)
            (bdir / "mlv2_guard_arm").write_bytes(guard_b)
            (bdir / "build.json").write_text(
                json.dumps(
                    {
                        "target": "ilce_7m3",
                        "core": {"sha256": hashlib.sha256(core_b).hexdigest()},
                        "request": {"sha256": hashlib.sha256(req_b).hexdigest()},
                    }
                ),
                encoding="utf-8",
            )

            called: list[dict[str, object]] = []

            class _JiritsuFakeTransport(_FakeTransport):
                def run_jiritsu_ram_install(
                    self,
                    *,
                    target_id: str,
                    archive_path: Path,
                    libjit_path: Path,
                    output_path: Path,
                    poll_receipt: bool = True,
                ) -> dict[str, object]:
                    called.append(
                        {
                            "target_id": target_id,
                            "archive_path": archive_path,
                            "libjit_path": libjit_path,
                            "poll_receipt": poll_receipt,
                        }
                    )
                    out = {"execution": {"receipt_status": {"state": "ok", "marker": "A7M3_RAM_USB_DONE"}}}
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    output_path.write_text(json.dumps(out), encoding="utf-8")
                    return out

            transport = _JiritsuFakeTransport(
                debugger=None,
                msc_identity={"model_name": "ILCE-7M3", "firmware_version": "4.04", "model_code": "ILCE-7M3"},
            )
            svc = CameraService(root=tmp_path, data_dir=data_dir, transport=transport)
            mlv2_status = {"target_id": "ilce_7m3", "available": True, "path": str(bdir)}
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "msc_jiritsu_ram")
            self.assertEqual(cam["bootstrap_mode"], "jiritsu_ram_only")

            cat = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_7m3")
            avail_mod = next(m for m in cat["runtime_mods"] if m.get("available"))
            sel = {"runtime_mods": {avail_mod["id"]: True}, "pmca_tweaks": {}}

            # Missing libJit.so must block cleanly
            plan_missing = svc.plan_install(sel, cat, cam, mlv2_status)
            self.assertTrue(any("libJit.so" in str(e) for e in plan_missing["blocking_errors"]))

            # With libJit.so present, plan succeeds and execute packages slim MLV2.TAR + runs Jiritsu
            libjit = bdir / "libJit.so"
            libjit.write_bytes(b"\x7fELF" + b"J" * 1024)
            plan_ok = svc.plan_install(sel, cat, cam, mlv2_status)
            self.assertEqual(plan_ok["blocking_errors"], [])
            self.assertTrue(plan_ok["needs_jiritsu_ram_install"])
            self.assertFalse(plan_ok["needs_debugger_bootstrap"])
            self.assertFalse(plan_ok["needs_runtime_sync"])
            self.assertTrue(any(c["kind"] == "jiritsu_ram_install" for c in plan_ok["confirmation_items"]))

            receipt = svc.execute_install(plan_ok, cat, mlv2_status, confirmed_permanent=True)
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(len(called), 1)
            self.assertEqual(called[0]["target_id"], "ilce_7m3")
            self.assertTrue(called[0]["poll_receipt"])
            expected_members = ["core.bin", "guard", "mlv2.req", str(avail_mod["filename"])]
            if avail_mod["id"] == "film_simulations":
                expected_members.append("MenuTouchFull.mod")
            with tarfile.open(called[0]["archive_path"], "r") as tf:
                self.assertEqual(
                    sorted(tf.getnames()),
                    sorted(expected_members),
                )


if __name__ == "__main__":
    unittest.main()


class TestAuditP0P1Fixes(unittest.TestCase):
    def test_smod_validates_tgt1_and_exc1_trailers(self) -> None:
        from src.a6400.mod_manager.smod import SmodError, fnv1a_32, parse_smod

        fp_path = PROJECT_ROOT / "mods" / "film_sims" / "film_post_mod" / "FilmPost.mod"
        info = parse_smod(fp_path.read_bytes(), filename="FilmPost.mod")
        self.assertTrue(info.has_targets)
        self.assertEqual(info.hook_count, 0)

        # Corrupt last byte (TGT1 FNV) -> must fail closed
        bad_fp = bytearray(fp_path.read_bytes())
        bad_fp[-1] ^= 0xFF
        with self.assertRaises(SmodError):
            parse_smod(bytes(bad_fp), filename="FilmPost.mod")

        # Minimal SMOD v2 with EXC1 trailer (group=3)
        code = b"\x70\x47\x00\xbf"
        hdr = struct.pack(
            "<III32s6I",
            0x444F4D53,
            2,
            128,
            b"ExclTest".ljust(32, b"\x00"),
            len(code),
            fnv1a_32(code),
            16,
            0,
            0,
            0,
        )
        ex_body = struct.pack("<IB3x", 0x31435845, 3)
        mod_bytes = hdr + code + ex_body + struct.pack("<I", fnv1a_32(ex_body))
        ex_info = parse_smod(mod_bytes, filename="ExclTest.mod")
        self.assertTrue(ex_info.has_excl)
        self.assertEqual(ex_info.excl_group, 3)

        bad_ex = bytearray(mod_bytes)
        bad_ex[-1] ^= 0x01
        with self.assertRaises(SmodError):
            parse_smod(bytes(bad_ex), filename="ExclTest.mod")

    def test_resolve_mlv2_build_prefers_tgt1_capable_artifacts_over_stale_cache(self) -> None:
        from src.a6400.mod_manager import tools_bundle

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / ".cache" / tools_bundle.MLV2_RELEASE_TAG
            art_dir = root / "artifacts" / "tests" / "mlv2-layout-build-6"
            for d, core_bytes in (
                (cache_dir, b"MLCR" + b"\x00" * 64),
                (art_dir, b"MLCR" + b"oril_id\x00ctx_v4_migrated\x00tgt_aux_nomatch\x00" + b"\x00" * 40),
            ):
                d.mkdir(parents=True)
                req = struct.pack("<4I3I", 0x5132484D, 2, 0x05662800, 1024, 0x05662801, 0x05662805, 0x05662809) + b"\x00" * 8
                (d / "core.bin").write_bytes(core_bytes)
                (d / "mlv2.req").write_bytes(req)
                (d / "mlv2_guard_arm").write_bytes(b"\x7fELF" + b"\x00" * 32)
                (d / "build.json").write_text(
                    json.dumps(
                        {
                            "target": "ilce_6400",
                            "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                            "request": {"sha256": hashlib.sha256(req).hexdigest()},
                        }
                    ),
                    encoding="utf-8",
                )
            resolved = tools_bundle.resolve_mlv2_build(root=root, data_dir=root / "data", target_id="ilce_6400")
            self.assertTrue(resolved["available"])
            self.assertTrue(resolved["tgt1_capable"])
            self.assertTrue(resolved["ctx_v4_migration"])
            self.assertEqual(resolved["source"], "artifacts")

    def test_a6400_catalog_has_smod_v2_mtf_mtl_and_universal_filmpost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_6400")
            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertTrue(by_id["mods_tab_look"]["available"])
            self.assertEqual(by_id["menu_touch_full"]["smod"]["version"], 2)
            self.assertTrue(by_id["menu_touch_full"]["smod"]["has_targets"])
            self.assertTrue(by_id["film_post"]["smod"]["has_targets"])

    def test_frozen_bundled_mods_prefers_target_scoped_over_flat(self) -> None:
        from src.a6400.mod_manager.catalog import BuiltinModSpec, _resolve_mod_candidate
        with tempfile.TemporaryDirectory() as tmp:
            b_root = Path(tmp) / "bundle"
            (b_root / "bundled_mods" / "ilce_6400_8257").mkdir(parents=True)
            flat = b_root / "bundled_mods" / "MenuTouchFull.mod"
            scoped = b_root / "bundled_mods" / "ilce_6400_8257" / "MenuTouchFull.mod"
            flat.write_bytes((PROJECT_ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod").read_bytes())
            scoped.write_bytes((PROJECT_ROOT / "mods" / "ilce_6400_8257" / "MenuTouchFull.mod").read_bytes())
            spec = BuiltinModSpec(
                id="menu_touch_full",
                title="MTF",
                filename="MenuTouchFull.mod",
                summary="s",
                details="d",
                status="verified",
                target_note="n",
                candidate_paths=("bundled_mods/MenuTouchFull.mod",),
            )
            picked = _resolve_mod_candidate(spec, b_root, b_root, target_id="ilce_6400_8257")
            self.assertEqual(picked, scoped.resolve())

    def test_flash_ram_fast_refuses_tgt1_mod_on_old_core(self) -> None:
        from tools.native_camera.mlv2.flash_ram_fast import prepare_mod_payload
        fs_mod = PROJECT_ROOT / "mods" / "film_sims" / "FilmSimulations.mod"
        with self.assertRaises(RuntimeError):
            prepare_mod_payload(fs_mod, auto_on=False, use_gzip=False, core_bytes=b"old_core_without_tgt1")
        name, payload = prepare_mod_payload(
            fs_mod, auto_on=False, use_gzip=False, core_bytes=b"oril_id tgt_aux_nomatch BUS1"
        )
        self.assertEqual(name, "FilmSimulations.mod")
        self.assertGreater(len(payload), 0)

    def test_reload_mod_cli_tgt1_gate_before_camera_connect(self) -> None:
        import contextlib
        import io
        import sys
        from tools.research import reload_mod
        with tempfile.TemporaryDirectory() as tmp:
            old_core = Path(tmp) / "core.bin"
            old_core.write_bytes(b"MLV2" + reload_mod.CORE_MARKER)
            fs_mod = PROJECT_ROOT / "mods" / "film_sims" / "FilmSimulations.mod"
            err = io.StringIO()
            with mock.patch.object(sys, "argv", ["reload_mod.py", "--mod", str(fs_mod), "--core", str(old_core)]):
                with contextlib.redirect_stderr(err):
                    rc = reload_mod.main()
            self.assertEqual(rc, 2)
            self.assertIn("TGT1/EXC1-capable", err.getvalue())


class TestFilmSimRequiresTouchRule(unittest.TestCase):
    def test_film_simulations_requires_menu_touch_full_in_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for target_id in ("ilce_6400", "ilce_7c_203", "ilce_7m3"):
                cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id=target_id)
                by_id = {m["id"]: m for m in cat["runtime_mods"]}
                self.assertEqual(by_id["film_simulations"]["requires_mods"], ["menu_touch_full"])
                self.assertTrue(by_id["menu_touch_full"]["available"])

    def test_expand_runtime_selection_enforces_required_deps_and_fails_closed(self) -> None:
        from src.a6400.mod_manager.catalog import expand_runtime_selection

        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_6400")
            res = expand_runtime_selection({"film_simulations": True, "menu_touch_full": False}, cat)
            self.assertEqual(res["blocking_errors"], [])
            self.assertTrue(res["selection"]["menu_touch_full"])
            self.assertEqual(res["auto_added"], ["menu_touch_full"])
            self.assertEqual(res["required_by"], {"menu_touch_full": ["film_simulations"]})

            res2 = expand_runtime_selection({"film_simulations": True, "menu_touch_full": True}, cat)
            self.assertEqual(res2["blocking_errors"], [])
            self.assertEqual(res2["auto_added"], [])

            broken_cat = {
                **cat,
                "runtime_mods": [
                    {**m, "available": False, "unavailable_reason": "Missing MenuTouchFull.mod"}
                    if m["id"] == "menu_touch_full"
                    else m
                    for m in cat["runtime_mods"]
                ],
            }
            res_fail = expand_runtime_selection({"film_simulations": True}, broken_cat)
            self.assertTrue(any("Menu Touch Full" in e for e in res_fail["blocking_errors"]))

    def test_plan_install_forces_menu_touch_full_for_film_simulations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            bdir = tmp_path / "mlv2"
            bdir.mkdir()
            (bdir / "core.bin").write_bytes(b"COREoril_id")
            (bdir / "mlv2.req").write_bytes(b"REQ")
            (bdir / "mlv2_guard_arm").write_bytes(b"GUARD")

            # Debugger-ready ILCE-6400: even with menu_touch_full=False, it must be added and not removed.
            cat_6400 = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_6400")
            mtf_6400 = next(m for m in cat_6400["runtime_mods"] if m["id"] == "menu_touch_full")
            cam_6400 = {
                "connected": True,
                "state": "debugger_ready",
                "model_name": "ILCE-6400",
                "firmware_version": "2.00",
                "bootstrap_mode": "senser_ff01",
                "debugger_active": True,
                "mlv2_hook_state": "v2",
                "staged_mods": [
                    {
                        "filename": "MenuTouchFull.mod",
                        "remote_path": "/tmp_bt/mods/MenuTouchFull.mod",
                        "sha256": mtf_6400["smod"]["sha256"],
                    }
                ],
            }
            svc = CameraService(root=tmp_path, data_dir=data_dir, transport=_FakeTransport())
            mlv2_6400 = {"target_id": "ilce_6400", "available": True, "path": str(bdir)}
            plan_6400 = svc.plan_install(
                {"runtime_mods": {"film_simulations": True, "menu_touch_full": False}, "pmca_tweaks": {}},
                cat_6400,
                cam_6400,
                mlv2_6400,
            )
            self.assertEqual(plan_6400["blocking_errors"], [])
            self.assertEqual([m["filename"] for m in plan_6400["mods_to_add"]], ["FilmSimulations.mod"])
            self.assertEqual([m["filename"] for m in plan_6400["mods_to_keep"]], ["MenuTouchFull.mod"])
            self.assertEqual(plan_6400["mods_to_remove"], [])
            self.assertEqual([m["id"] for m in plan_6400["auto_included_mods"]], ["menu_touch_full"])

            # SD-Boot ILCE-7C 2.03
            cat_203 = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_7c_203")
            sd_root = tmp_path / "sd"
            (sd_root / "DCIM").mkdir(parents=True)
            comp = bdir / "companion"
            comp.mkdir(exist_ok=True)
            (comp / "mlv2_sd_boot_hook.so").write_bytes(b"HOOK")
            (comp / "mlv2_card_read.elf").write_bytes(b"READ")
            (comp / "mlv2_sd_boot.sh").write_text("#!/bin/sh\n", encoding="ascii")
            cam_203 = {
                "connected": True,
                "state": "msc_sd_boot",
                "model_name": "ILCE-7C",
                "firmware_version": "2.03",
                "bootstrap_mode": "sd_boot_only",
                "debugger_active": False,
                "staged_mods": [],
            }
            mlv2_203 = {"target_id": "ilce_7c_203", "available": True, "path": str(bdir)}
            with mock.patch(
                "src.a6400.mod_manager.camera_service.sd_sync.list_sd_drives",
                return_value=[{"root": str(sd_root), "looks_like_sony_sd": True}],
            ):
                plan_203 = svc.plan_install(
                    {"runtime_mods": {"film_simulations": True, "menu_touch_full": False}, "pmca_tweaks": {}},
                    cat_203,
                    cam_203,
                    mlv2_203,
                )
            self.assertEqual(plan_203["blocking_errors"], [])
            self.assertEqual(
                sorted(m["filename"] for m in plan_203["sd_boot_mods"]),
                ["FilmSimulations.mod", "MenuTouchFull.mod"],
            )

            # Jiritsu RAM ILCE-7M3
            cat_7m3 = build_catalog(root=PROJECT_ROOT, data_dir=data_dir, target_id="ilce_7m3")
            (bdir / "libJit.so").write_bytes(b"\x7fELF" + b"J" * 256)
            cam_7m3 = {
                "connected": True,
                "state": "msc_jiritsu_ram",
                "model_name": "ILCE-7M3",
                "firmware_version": "4.04",
                "bootstrap_mode": "jiritsu_ram_only",
                "debugger_active": False,
                "staged_mods": [],
            }
            mlv2_7m3 = {"target_id": "ilce_7m3", "available": True, "path": str(bdir)}
            plan_7m3 = svc.plan_install(
                {"runtime_mods": {"film_simulations": True, "menu_touch_full": False}, "pmca_tweaks": {}},
                cat_7m3,
                cam_7m3,
                mlv2_7m3,
            )
            self.assertEqual(plan_7m3["blocking_errors"], [])
            self.assertEqual(
                sorted(m["filename"] for m in plan_7m3["sd_boot_mods"]),
                ["FilmSimulations.mod", "MenuTouchFull.mod"],
            )

    def test_sd_sync_and_sd_boot_tar_force_menu_touch_full_for_film_simulations(self) -> None:
        from tools.mod_manager_gui import ModManagerApi

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            sd_root = tmp_path / "sd"
            (sd_root / "DCIM").mkdir(parents=True)
            bdir = tmp_path / "mlv2"
            _create_fake_mlv2_dir(bdir)
            comp = bdir / "companion"
            comp.mkdir(parents=True)
            (comp / "mlv2_guard_compact.elf").write_bytes(b"GUARD")
            (comp / "mlv2_sd_boot_hook.so").write_bytes(b"HOOK")
            (comp / "mlv2_card_read.elf").write_bytes(b"READ")

            api = ModManagerApi(root=PROJECT_ROOT, data_dir=data_dir)
            api.set_mlv2_folder(str(bdir))
            prev = api.preview_sd_sync(str(sd_root), {"film_simulations": True, "menu_touch_full": False})
            self.assertEqual(
                sorted(i["filename"] for i in prev["plan"]["to_add"]),
                ["FilmSimulations.mod", "MenuTouchFull.mod"],
            )

            exported = api.export_sd_boot_tar(str(sd_root), {"film_simulations": True, "menu_touch_full": False})
            self.assertIn("FilmSimulations.mod", exported["receipt"]["members"])
            self.assertIn("MenuTouchFull.mod", exported["receipt"]["members"])

    def test_cli_flashers_and_packager_force_menu_touch_full_for_film_simulations(self) -> None:
        from src.a6400.mod_manager.catalog import resolve_required_mod_paths
        from tools.native_camera.mlv2.flash_ram_fast import resolve_push_mod_list
        from tools.research.install_mlv2 import install_over_debugger
        from tools.research.package_mlv2_sd import build_mlv2_sd_package

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bdir = tmp_path / "mlv2"
            bdir.mkdir()
            (bdir / "core.bin").write_bytes(b"COREoril_id")
            (bdir / "mlv2.req").write_bytes(b"REQ")
            (bdir / "mlv2_guard_arm").write_bytes(b"GUARD")

            for target_id, fs_rel in (
                ("ilce_6400", "mods/film_sims/FilmSimulations.mod"),
                ("ilce_7c_203", "mods/ilce_7c_203/FilmSimulations.mod"),
                ("ilce_7m3", "mods/ilce_7m3/FilmSimulations.mod"),
            ):
                pkg = build_mlv2_sd_package(
                    bdir,
                    target=target_id,
                    slim=True,
                    mods=[PROJECT_ROOT / fs_rel],
                    card_out=tmp_path / f"{target_id}.tar",
                    script_out=tmp_path / f"{target_id}.sh",
                )
                self.assertIn("FilmSimulations.mod", pkg["members"])
                self.assertIn("MenuTouchFull.mod", pkg["members"])

            for cli_target, fs_rel in (
                ("ilce_6400", "mods/film_sims/FilmSimulations.mod"),
                ("a7c_203", "mods/ilce_7c_203/FilmSimulations.mod"),
                ("ilce_7m3", "mods/ilce_7m3/FilmSimulations.mod"),
            ):
                ordered = resolve_push_mod_list(PROJECT_ROOT / fs_rel, cli_target)
                self.assertEqual([p.name for p in ordered], ["MenuTouchFull.mod", "FilmSimulations.mod"])

            with self.assertRaises(ValueError):
                resolve_required_mod_paths(
                    [PROJECT_ROOT / "mods" / "film_sims" / "FilmSimulations.mod"],
                    target_id="ilce_7c",
                )

            # Verify install_over_debugger auto-includes MenuTouchFull.mod for FilmSimulations.mod
            from tests.test_install_mlv2 import _InstallSimCamera, _make_mlv2_req
            from src.a6400.mod_manager.camera_service import TARGET_MLV2_LAYOUTS

            req_bytes, _ = _make_mlv2_req(version=2)
            core_bytes = b"MLCRoril_idBUS1" + b"\x00" * 16
            guard_bytes = b"GUARD"
            (bdir / "core.bin").write_bytes(core_bytes)
            (bdir / "mlv2.req").write_bytes(req_bytes)
            (bdir / "mlv2_guard_arm").write_bytes(guard_bytes)
            (bdir / "build.json").write_text(
                json.dumps(
                    {
                        "target": "ilce_7c_203",
                        "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                        "request": {"sha256": hashlib.sha256(req_bytes).hexdigest()},
                    }
                ),
                encoding="utf-8",
            )
            spec = TARGET_MLV2_LAYOUTS["ilce_7c_203"]
            cam = _InstallSimCamera(
                target_id="ilce_7c_203",
                im_pid=162,
                view_base=int(spec["ref_view_base"]),
                testcmd_base=int(spec["ref_testcmd_base"]),
                req_bytes=req_bytes,
            )
            r = install_over_debugger(
                cam,
                bdir,
                target_id="ilce_7c_203",
                mods=[PROJECT_ROOT / "mods" / "ilce_7c_203" / "FilmSimulations.mod"],
            )
            self.assertIn("FilmSimulations.mod", r["mods"])
            self.assertIn("MenuTouchFull.mod", r["mods"])
            self.assertEqual(r["auto_included_mods"][0]["filename"], "MenuTouchFull.mod")

    def test_mod_manager_ui_dependency_lock_hooks(self) -> None:
        app_js = (PROJECT_ROOT / "tools" / "mod_manager_ui" / "app.js").read_text(encoding="utf-8")
        styles_css = (PROJECT_ROOT / "tools" / "mod_manager_ui" / "styles.css").read_text(encoding="utf-8")
        for token in (
            "enforceRuntimeDependencies",
            "getRequiredByEnabled",
            "expandModsWithDeps",
            "is-dep-locked",
            "pill-dep-locked",
            "auto_included_mods",
        ):
            self.assertIn(token, app_js)
        self.assertIn(".pill-dep-locked", styles_css)
        self.assertIn(".mod-dep-note", styles_css)


class TestIlce7c203EShutterSpeedRelease(unittest.TestCase):
    def test_eshutter_speed_registered_in_a7c_203_catalog_with_physics_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = build_catalog(root=PROJECT_ROOT, data_dir=Path(tmp), target_id="ilce_7c_203")
            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertIn("eshutter_speed", by_id)
            es = by_id["eshutter_speed"]
            self.assertEqual(es["filename"], "EShutterSpeed.mod")
            self.assertEqual(es["status"], "verified")
            self.assertTrue(es["device_tested"])
            self.assertTrue(es["available"])
            self.assertEqual(es["smod"]["version"], 2)
            self.assertEqual(es["smod"]["hook_count"], 0)
            warn = es["warning"].lower()
            self.assertIn("rolling-shutter", warn)
            self.assertIn("banding", warn)
            self.assertIn("1/32000", warn)

    def test_a7c_203_release_combination_coexistence_no_hook_or_excl_conflicts(self) -> None:
        from src.a6400.mod_manager.smod import parse_smod

        combo = (
            "EShutterSpeed.mod",
            "SilentShutterUnlock.mod",
            "FilmSimulations.mod",
            "MenuTouchFull.mod",
        )
        seen_hooks: dict[int, str] = {}
        seen_excl: dict[int, str] = {}
        for fname in combo:
            path = PROJECT_ROOT / "mods" / "ilce_7c_203" / fname
            self.assertTrue(path.is_file(), f"Missing release mod {path}")
            meta = parse_smod(path.read_bytes())
            self.assertEqual(meta.version, 2, fname)
            excl = int(meta.excl_group or 0)
            if excl:
                self.assertNotIn(excl, seen_excl, f"EXC1 collision between {fname} and {seen_excl.get(excl)}")
                seen_excl[excl] = fname
            for hk in meta.hooks:
                addr = int(hk["target"], 16)
                self.assertNotIn(
                    addr,
                    seen_hooks,
                    f"Hook collision at {hex(addr)} between {fname} and {seen_hooks.get(addr)}",
                )
                seen_hooks[addr] = fname
        # EShutterSpeed installs zero im.elf hooks (av-cam.bin cave only).
        es_meta = parse_smod((PROJECT_ROOT / "mods" / "ilce_7c_203" / "EShutterSpeed.mod").read_bytes())
        self.assertEqual(es_meta.hook_count, 0)
        self.assertEqual(es_meta.excl_group, 0)
