"""Offline unit tests for tools.research.qemu_mod_test."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from project_paths import PROJECT_ROOT
from tools.research import qemu_mod_test


class _FakeQmp:
    def __init__(self) -> None:
        self.hmp_commands: list[str] = []
        self.closed = False

    def request(self, command: str, arguments: dict | None = None) -> dict:
        if command == "human-monitor-command":
            cmd_line = (arguments or {}).get("command-line", "")
            self.hmp_commands.append(cmd_line)
            if cmd_line.startswith("screendump "):
                ppm_path = Path(cmd_line.split(" ", 1)[1].strip())
                # 2x2 P6 PPM with 1 non-black pixel
                header = b"P6\n2 2\n255\n"
                pixels = bytes([0, 0, 0, 255, 128, 0, 0, 0, 0, 0, 0, 0])
                ppm_path.write_bytes(header + pixels)
        return {}

    def quit(self, proc: object, timeout: float = 10) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    returncode = None

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        return None

    def wait(self, timeout: float = 5) -> int:
        return 0


class TestQemuModTest(unittest.TestCase):
    def test_preflight_refuses_tgt1_mod_with_pre_tgt1_loader(self) -> None:
        mtf = PROJECT_ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod"
        self.assertTrue(mtf.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            loader_dir = Path(tmp)
            with mock.patch.object(
                qemu_mod_test,
                "validate_mlv2_build",
                return_value={
                    "available": True,
                    "tgt1_capable": False,
                    "excl_capable": False,
                },
            ):
                with self.assertRaises(ValueError):
                    qemu_mod_test.preflight_mod_inputs([mtf], loader_dir=loader_dir)

    def test_preflight_accepts_tgt1_mod_with_capable_loader(self) -> None:
        mtf = PROJECT_ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod"
        with tempfile.TemporaryDirectory() as tmp:
            loader_dir = Path(tmp)
            with mock.patch.object(
                qemu_mod_test,
                "validate_mlv2_build",
                return_value={
                    "available": True,
                    "tgt1_capable": True,
                    "excl_capable": True,
                    "aux_capable": True,
                },
            ):
                res = qemu_mod_test.preflight_mod_inputs([mtf], loader_dir=loader_dir)
                self.assertTrue(res["expect_tgt1"])

    def test_evaluate_mod_logs_fail_closed(self) -> None:
        bad = qemu_mod_test.evaluate_mod_logs(
            "core_init 00000006\noril_id 644d3380\ntgl_err 00000002\n",
            expect_tgt1=True,
        )
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["errors"][0]["token"], "tgl_err")

        missing_oril = qemu_mod_test.evaluate_mod_logs(
            "core_init 00000006\nmod_on 11460000\n",
            expect_tgt1=True,
        )
        self.assertFalse(missing_oril["passed"])
        self.assertIn("oril_id", missing_oril["missing"])

        good = qemu_mod_test.evaluate_mod_logs(
            "core_init 00000006\noril_id 644d3380\nmod_on 11460000\n",
            {"film_sim_live.log": "00010000 live_auto 00000001\n"},
            expect_tgt1=True,
        )
        self.assertTrue(good["passed"])

    def test_ppm_to_png_stdlib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ppm = Path(tmp) / "frame.ppm"
            png = Path(tmp) / "frame.png"
            ppm.write_bytes(b"P6\n2 2\n255\n" + bytes([0, 0, 0, 10, 20, 30, 0, 0, 0, 1, 2, 3]))
            info = qemu_mod_test.ppm_to_png(ppm, png)
            self.assertEqual(info["width"], 2)
            self.assertEqual(info["height"], 2)
            self.assertEqual(info["nonblack_pixels"], 2)
            self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            # Verify IHDR width/height
            w, h = struct.unpack(">II", png.read_bytes()[16:24])
            self.assertEqual((w, h), (2, 2))

    def test_resolve_emulator_run_script_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict("os.environ", {"BIONZX_EMULATORS_DIR": ""}):
                with self.assertRaises(FileNotFoundError):
                    qemu_mod_test.resolve_emulator_run_script(
                        "nonexistent_body", emulators_dir=Path(tmp)
                    )

    def test_run_mod_test_mocked_e2e(self) -> None:
        mtf = PROJECT_ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            emu_dir = root / "emulators" / "qemu-a6400"
            emu_dir.mkdir(parents=True)
            (emu_dir / "run.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

            bundle_dir = root / "bundle"
            bundle_dir.mkdir()
            qcow = bundle_dir / "snapshot.qcow2"
            qcow.write_bytes(b"fake-qcow2")
            (bundle_dir / "emmc-overlay.qcow2").write_bytes(b"fake-overlay")
            (bundle_dir / "snapshot-manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "tag": "warm_boot",
                        "snapshot_qcow2": "snapshot.qcow2",
                    }
                ),
                encoding="utf-8",
            )

            report_dir = root / "report"
            fake_qmp = _FakeQmp()
            fake_proc = _FakeProc()

            def _fake_serial(sock: Path, cmd: str, deadline: float) -> tuple[int, str]:
                if "mod_loader.log" in cmd:
                    return 0, "core_init 00000006\noril_id 644f1000\nmod_on 0e88d000\n"
                return 0, ""

            with (
                mock.patch.object(qemu_mod_test.subprocess, "Popen", return_value=fake_proc),
                mock.patch.object(qemu_mod_test, "_connect_qmp", return_value=fake_qmp),
                mock.patch.object(qemu_mod_test, "stage_file_over_serial"),
                mock.patch.object(qemu_mod_test, "_serial_exec", side_effect=_fake_serial),
            ):
                report = qemu_mod_test.run_mod_test(
                    body="a6400",
                    bundle_dir=bundle_dir,
                    mod_paths=[mtf],
                    report_dir=report_dir,
                    emulators_dir=root / "emulators",
                    usb_vbus=True,
                    toggle_keys=["f1"],
                    seconds=0.0,
                    skip_hash_check=True,
                )

            self.assertTrue(report["verdict"]["passed"])
            self.assertTrue((report_dir / "mod-test-report.json").is_file())
            self.assertTrue((report_dir / "osd.png").is_file())
            self.assertIn("loadvm warm_boot", fake_qmp.hmp_commands)
            self.assertIn("sony_usb_vbus 1", fake_qmp.hmp_commands)
            self.assertIn("sendkey f1", fake_qmp.hmp_commands)


if __name__ == "__main__":
    unittest.main()
