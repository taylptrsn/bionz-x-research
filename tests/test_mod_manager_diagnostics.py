"""Unit tests for Mod Manager sub-build classification, core upgrade checks, and support bundles."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from src.a6400.mod_manager.camera_service import (
    CameraService,
    classify_camera_subbuild,
    inspect_remote_core,
    parse_mod_loader_log_meta,
)
from src.a6400.mod_manager.catalog import build_catalog
from src.a6400.mod_manager.tools_bundle import validate_mlv2_build
from tests.test_mod_manager import _FakeDebugger, _FakeTransport, _create_fake_mlv2_dir


class TestSubbuildAndLogClassification(unittest.TestCase):
    def test_classify_all_known_subbuilds_and_a6100_disambiguation(self):
        c_8257 = classify_camera_subbuild("38111_03.2019052701", None)
        self.assertEqual(c_8257["subbuild_id"], "8.2.5.7")
        self.assertEqual(c_8257["resolved_target_id"], "ilce_6400_8257")

        c_8260 = classify_camera_subbuild("38111_06.2021081003", 0x644F1000)
        self.assertEqual(c_8260["subbuild_id"], "8.2.6.0")
        self.assertEqual(c_8260["resolved_target_id"], "ilce_6400")
        self.assertEqual(c_8260["oril_id_hex"], "644f1000")

        c_a6100 = classify_camera_subbuild(None, 0x644F1000, model_name="ILCE-6100", target_id="ilce_6100")
        self.assertEqual(c_a6100["subbuild_id"], "1.00")
        self.assertEqual(c_a6100["resolved_target_id"], "ilce_6100")

        c_a7m3 = classify_camera_subbuild(None, 0x64696C80)
        self.assertEqual(c_a7m3["subbuild_id"], "4.04")
        self.assertEqual(c_a7m3["resolved_target_id"], "ilce_7m3")

    def test_parse_mod_loader_log_meta_build5_vs_build6(self):
        b5 = parse_mod_loader_log_meta(
            "core_init 00000004\ntab_icon_tab6 00000000\ncore_load edb08afb\nmod_on 11460000\n"
        )
        self.assertEqual(b5["core_init_version"], 4)
        self.assertIsNone(b5["oril_b8"])

        b6 = parse_mod_loader_log_meta(
            "00237582 core_init 00000006\n00237582 oril_id 644d3380\n00237590 tgl_err 00000002\n"
        )
        self.assertEqual(b6["core_init_version"], 6)
        self.assertEqual(b6["oril_b8"], 0x644D3380)
        self.assertEqual(b6["oril_id_hex"], "644d3380")
        self.assertEqual(b6["error_lines"], ["00237590 tgl_err 00000002"])

    def test_inspect_remote_core_detects_pre_tgt1_upgrade(self):
        local_ok = {"available": True, "tgt1_capable": True}
        old_core = b"\x00" * 64 + b"reload_ok"
        meta = {"core_init_version": 4}
        info = inspect_remote_core(old_core, local_ok, meta)
        self.assertFalse(info["remote_core_tgt1_capable"])
        self.assertTrue(info["remote_core_outdated"])
        self.assertTrue(info["needs_core_upgrade"])
        self.assertIn("build-5", str(info["loader_label"]))


class TestSupportBundleAndUpgradePlan(unittest.TestCase):
    def test_detect_camera_flags_old_core_and_plan_install_schedules_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlv2_dir = tmp_path / "mlv2"
            meta = _create_fake_mlv2_dir(mlv2_dir, reload_capable=True)
            import hashlib
            core_v6 = b"MLCR\x00/tmp_bt/mlv2/reload\x00oril_id\x00ctx_v4_migrated\x00tgt_aux_nomatch\x00" + b"\x00" * 256
            (mlv2_dir / "core.bin").write_bytes(core_v6)
            bjson = json.loads((mlv2_dir / "build.json").read_text(encoding="utf-8"))
            bjson["core"]["sha256"] = hashlib.sha256(core_v6).hexdigest()
            (mlv2_dir / "build.json").write_text(json.dumps(bjson), encoding="utf-8")
            mlv2_status = validate_mlv2_build(mlv2_dir)
            self.assertTrue(mlv2_status["tgt1_capable"])

            dbg = _FakeDebugger(hook_state="v2", mlv2_entries=meta["entries"])
            dbg.files["/version.txt"] = b"38111_03.2019052701\n"
            dbg.files["/tmp_bt/mlv2/core.bin"] = b"old-build5-core\x00reload_ok\x00"
            dbg.files["/tmp_bt/mods/mod_loader.log"] = b"core_init 00000004\ncore_load edb08afb\n"
            dbg.files["/tmp_bt/mods/film_sim_live.log"] = b"oril_mismatch 00000000\n"

            transport = _FakeTransport(
                msc_identity={"model_name": "ILCE-6400", "firmware_version": "2.00", "model_code": "ILCE-6400"},
                debugger=dbg,
            )
            svc = CameraService(root=Path.cwd(), data_dir=tmp_path / "data", transport=transport)
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["subbuild_id"], "8.2.5.7")
            self.assertFalse(cam["remote_core_tgt1_capable"])
            self.assertTrue(cam["needs_core_upgrade"])

            cat = build_catalog(root=Path.cwd(), target_id="ilce_6400")
            plan = svc.plan_install({"runtime_mods": {}, "pmca_tweaks": {}}, cat, cam, mlv2_status)
            self.assertTrue(plan["needs_runtime_sync"])

            bundle_res = svc.export_support_bundle(mlv2_status=mlv2_status)
            self.assertEqual(bundle_res["status"], "support_bundle_exported")
            zpath = Path(str(bundle_res["bundle_path"]))
            self.assertTrue(zpath.is_file())
            with zipfile.ZipFile(zpath, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("version.txt", names)
                self.assertIn("logs/mod_loader.log", names)
                self.assertIn("logs/film_sim_live.log", names)
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(manifest["summary"]["subbuild_id"], "8.2.5.7")
                self.assertTrue(manifest["summary"]["needs_core_upgrade"])


if __name__ == "__main__":
    unittest.main()
