"""Unit tests for cross-host QEMU hardening, E9463 pinning, qemu_doctor, and Windows log_store."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.research import host_check, log_store, qemu_host, qemu_packaged_runner, qemu_snapshot


class _ProcOut:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestQemuHost(unittest.TestCase):
    def test_runtime_socket_base_wsl_never_uses_mnt(self) -> None:
        base = qemu_host.runtime_socket_base(
            is_wsl=True,
            platform_name="posix",
            env={"TMPDIR": "/mnt/c/Users/test/AppData/Local/Temp"},
        )
        self.assertEqual(base, Path("/tmp"))

    def test_runtime_socket_base_macos_respects_length_limit(self) -> None:
        short = qemu_host.runtime_socket_base(
            is_wsl=False,
            platform_name="posix",
            env={"TMPDIR": "/tmp"},
        )
        self.assertEqual(short, Path("/tmp"))

        too_long = "/var/folders/" + ("a" * 80)
        fallback = qemu_host.runtime_socket_base(
            is_wsl=False,
            platform_name="posix",
            env={"TMPDIR": too_long},
        )
        self.assertEqual(fallback, Path("/tmp"))

    def test_resolve_emulators_and_machine_dir_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict("os.environ", {"BIONZX_EMULATORS_DIR": ""}):
                with self.assertRaises(FileNotFoundError):
                    qemu_host.resolve_emulators_root(emulators_dir=root / "missing", root=root)

            emu = root / "emulators"
            (emu / "emulators" / "qemu-a6400").mkdir(parents=True)
            resolved = qemu_host.resolve_emulators_root(emulators_dir=emu, root=root)
            self.assertEqual(resolved, emu.resolve())
            mdir = qemu_host.resolve_qemu_machine_dir("a6400", emulators_dir=emu, root=root)
            self.assertEqual(mdir, (emu / "emulators" / "qemu-a6400").resolve())

    def test_validate_qemu_binary_version_machine_and_plugin_abi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qbin = Path(tmp) / "qemu-system-arm"
            qbin.write_bytes(b"\x7fELF" + b"\x00" * 60)
            plugin = Path(tmp) / "libtcg_trace.so"
            plugin.write_bytes(b"\x7fELF" + b"\x00" * 60)
            bad_plugin = Path(tmp) / "libtcg_trace.dylib"
            bad_plugin.write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 60)

            def _runner(argv, **kwargs):
                if "--version" in argv:
                    return _ProcOut(0, "QEMU emulator version 11.1.4\n")
                if "-machine" in argv:
                    return _ProcOut(0, "Supported machines are:\nsony-a6400  Sony ILCE-6400\n")
                return _ProcOut(1, "", "unexpected")

            info = qemu_host.validate_qemu_binary(
                qbin,
                expected_version_prefix="11.1.",
                expected_machine="sony-a6400",
                plugin_path=plugin,
                runner=_runner,
            )
            self.assertEqual(info["version"], "11.1.4")
            self.assertEqual(info["magic"], "elf")

            with self.assertRaises(RuntimeError):
                qemu_host.validate_qemu_binary(
                    qbin, expected_version_prefix="12.0.", runner=_runner
                )
            with self.assertRaises(RuntimeError):
                qemu_host.validate_qemu_binary(
                    qbin, expected_machine="sony-missing", runner=_runner
                )
            with self.assertRaises(RuntimeError):
                qemu_host.validate_qemu_binary(
                    qbin, plugin_path=bad_plugin, runner=_runner
                )

    def test_inputs_fingerprint_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a.bin").write_bytes(b"hello")
            (d / "sub").mkdir()
            (d / "sub" / "b.bin").write_bytes(b"world")
            fp1 = qemu_host.inputs_fingerprint(d)
            fp2 = qemu_host.inputs_fingerprint(d)
            self.assertEqual(fp1["digest"], fp2["digest"])
            self.assertEqual(fp1["file_count"], 2)


class TestSnapshotPinningAndUnifiedCli(unittest.TestCase):
    def test_build_env_includes_rtc_base(self) -> None:
        env = qemu_snapshot._build_env(
            inputs=None,
            run_dir=Path("/tmp/run"),
            qmp_sock=Path("/tmp/qmp.sock"),
            serial_sock=Path("/tmp/serial.sock"),
            machine_env={},
        )
        self.assertIn(f"-rtc base={qemu_host.DEFAULT_RTC_BASE},clock=vm", env["QEMU_EXTRA"])

    def test_check_manifest_pinning_refuses_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            qcow = bdir / "snapshot.qcow2"
            qcow.write_bytes(b"qcow-data")
            sha = qemu_snapshot.sha256_file(qcow)
            manifest = {
                "schema_version": 1,
                "tag": "ready",
                "snapshot_qcow2": "snapshot.qcow2",
                "snapshot_qcow2_sha256": sha,
                "qemu_binary_sha256": "aaaa",
                "rtc_base": qemu_host.DEFAULT_RTC_BASE,
                "inputs_fingerprint": {"digest": "bbbb"},
            }
            (bdir / "snapshot-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            qemu_snapshot.check_manifest(
                bdir,
                expected_qemu_sha256="aaaa",
                expected_rtc_base=qemu_host.DEFAULT_RTC_BASE,
                expected_inputs_digest="bbbb",
            )
            with self.assertRaises(ValueError):
                qemu_snapshot.check_manifest(bdir, expected_qemu_sha256="cccc")
            with self.assertRaises(ValueError):
                qemu_snapshot.check_manifest(bdir, expected_rtc_base="2025-01-01T00:00:00")
            with self.assertRaises(ValueError):
                qemu_snapshot.check_manifest(bdir, expected_inputs_digest="dddd")

    def test_packaged_runner_cli_aliases(self) -> None:
        args = qemu_packaged_runner.build_parser().parse_args(
            [
                "--packaged",
                "--inputs",
                "in_dir",
                "--report-dir",
                "out_dir",
                "--seconds",
                "42",
                "--skip-abi-check",
            ]
        )
        self.assertEqual(args.data_dir, Path("in_dir"))
        self.assertEqual(args.out_dir, Path("out_dir"))
        self.assertEqual(args.timeout, 42.0)
        self.assertTrue(args.skip_abi_check)


class TestHostCheckDoctorAndWindowsLogStore(unittest.TestCase):
    def test_qemu_doctor_reports_structure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = host_check.qemu_doctor(config={"qemu_build": tmp, "emulators": ""})
            self.assertFalse(doc["ok"])
            self.assertTrue(doc["issues"])
            self.assertIn("socket_base", doc)

    @unittest.skipUnless(os.name == "nt", "Windows Restart Manager / CreateFileW check")
    def test_windows_open_by_process_detects_unlocked_vs_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "sample.log"
            f.write_text("hello\n", encoding="utf-8")
            self.assertEqual(log_store.open_by_process(f), [])
            # Hold an open handle in a child Python process without FILE_SHARE_DELETE/WRITE
            proc = subprocess.Popen(
                [
                    "python",
                    "-c",
                    f"import time; fh=open(r'{f}', 'a'); time.sleep(5)",
                ]
            )
            try:
                # Give child a moment to open the file
                import time
                time.sleep(0.5)
                holders = log_store.open_by_process(f)
                self.assertIsNotNone(holders)
                self.assertTrue(len(holders) >= 1)
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
