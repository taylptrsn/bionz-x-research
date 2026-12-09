"""Offline unit tests for Phase 4 Jiritsu USB-chunk RAM installer, slim packager, and launcher hardening."""
from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from project_paths import PROJECT_ROOT
import contextlib
import io
import json
from unittest import mock
from tools.research import jiritsu_ram_install as jri
from tools.research.jiritsu_ram_install import (
    JIRITSU_GET_FILE,
    JIRITSU_GET_FILE2,
    JIRITSU_SET_FILE_PATH,
    _get_file2,
    build_preflight_plan,
    get_jiritsu_target,
    parse_launcher_receipt,
    plan_usb_chunks,
    poll_receipt_via_get_file2,
)
from tools.research.package_mlv2_sd import build_mlv2_sd_package

USB_LAUNCHER = PROJECT_ROOT / "tools/native_camera/mlv2/ram_launch_ilce7m3_usb.sh"


class JiritsuRamInstallTests(unittest.TestCase):
    def test_plan_usb_chunks_enforces_per_body_packet_caps(self):
        data = bytes((i * 17) & 0xFF for i in range(100_000))
        chunks = plan_usb_chunks(data, target_id="a7c_203")
        self.assertEqual(len(chunks), 7)
        self.assertEqual([c["name"] for c in chunks], [f"p{i:03d}" for i in range(7)])
        self.assertEqual(b"".join(c["data"] for c in chunks), data)
        with self.assertRaises(ValueError):
            plan_usb_chunks(data, target_id="ilce_7c_203", chunk_bytes=93_416)
        with self.assertRaises(ValueError):
            get_jiritsu_target("unknown_body")

    def test_parse_and_poll_receipt(self):
        self.assertEqual(parse_launcher_receipt("A7M3_RAM_USB_WAIT\n")["state"], "pending")
        self.assertEqual(parse_launcher_receipt("A7M3_RAM_INSTALLED\nA7M3_RAM_USB_DONE\n")["state"], "ok")
        err = parse_launcher_receipt("A7M3_RAM_LOW_MEM memfree_kib=4096\n")
        self.assertEqual(err["state"], "error")
        self.assertEqual(err["marker"], "A7M3_RAM_LOW_MEM")

        seq = [b"A7M3_RAM_READY im_pid=162\n", b"A7M3_RAM_INSTALLED\n", b"A7M3_RAM_USB_DONE\n"]
        idx = {"i": 0}
        now = {"t": 0.0}

        def fake_read(_path: str) -> bytes:
            val = seq[min(idx["i"], len(seq) - 1)]
            idx["i"] += 1
            return val

        def fake_sleep(dt: float) -> None:
            now["t"] += dt

        res = poll_receipt_via_get_file2(
            fake_read, timeout_s=5.0, poll_s=0.5, sleep_fn=fake_sleep, monotonic_fn=lambda: now["t"]
        )
        self.assertEqual(res["state"], "ok")
        self.assertEqual(res["attempts"], 3)

        now["t"] = 0.0
        res_to = poll_receipt_via_get_file2(
            lambda _p: b"A7M3_RAM_USB_WAIT\n", timeout_s=1.0, poll_s=0.5, sleep_fn=fake_sleep, monotonic_fn=lambda: now["t"]
        )
        self.assertEqual(res_to["state"], "timeout")

    def test_preflight_plan_warns_when_poll_receipt_unverified_on_a7c_203(self):
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / "MLV2.TAR"
            jit = Path(tmp) / "libJit.so"
            arc.write_bytes(b"T" * 70_000)
            jit.write_bytes(b"\x7fELF" + b"J" * 20_000)
            p1 = build_preflight_plan(target_id="ilce_7c_203", archive_path=arc, libjit_path=jit, poll_receipt=True)
            self.assertEqual(p1["chunk_count"], 5)
            self.assertEqual(p1["warnings"], [])
            p2 = build_preflight_plan(target_id="ilce_7m3", archive_path=arc, libjit_path=jit, poll_receipt=True)
            self.assertEqual(p2["warnings"], [])

    def test_slim_packager_and_submenutest_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "build"
            bdir.mkdir()
            (bdir / "mlv2_guard_arm").write_bytes(b"GUARD")
            (bdir / "mlv2.req").write_bytes(b"REQ")
            (bdir / "core.bin").write_bytes(b"CORE")
            one_mod = Path(tmp) / "MenuTouchFull.mod"
            one_mod.write_bytes(b"MOD1")
            bad_mod = Path(tmp) / "SubmenuTest.mod"
            bad_mod.write_bytes(b"BAD")

            r_slim = build_mlv2_sd_package(bdir, target="ilce_7c_203", slim=True)
            with tarfile.open(r_slim["tar_path"], "r") as tf:
                self.assertEqual(sorted(tf.getnames()), ["core.bin", "guard", "mlv2.req"])

            r_one = build_mlv2_sd_package(bdir, target="ilce_7c_203", slim=True, mods=[one_mod])
            with tarfile.open(r_one["tar_path"], "r") as tf:
                self.assertEqual(sorted(tf.getnames()), ["MenuTouchFull.mod", "core.bin", "guard", "mlv2.req"])

            with self.assertRaisesRegex(ValueError, "SubmenuTest.mod"):
                build_mlv2_sd_package(bdir, target="ilce_7c_203", slim=True, mods=[bad_mod])

    def test_usb_launcher_has_memfree_guard_incremental_chunk_delete_and_keeps_persistent_check(self):
        text = USB_LAUNCHER.read_text(encoding="ascii")
        self.assertIn("MemFree:", text)
        self.assertIn("Buffers:", text)
        self.assertIn("Cached:", text)
        self.assertIn("avail_kib=$((mem_free_kib + buffers_kib + cached_kib))", text)
        self.assertIn('"$avail_kib" -lt 8192', text)
        self.assertIn("A7M3_RAM_LOW_MEM", text)
        self.assertIn('"$bb" cat "$chunk" >> card.tar', text)
        self.assertIn('"$bb" rm -f "$chunk"', text)
        self.assertIn("A7M3_RAM_PERSISTENT_UNCHANGED", text)
        self.assertIn("A7M3_RAM_PERSISTENT_CHANGED", text)
        if shutil.which("sh"):
            subprocess.run(["sh", "-n", str(USB_LAUNCHER)], check=True)

    def test_a7m3_default_chunk_16000_and_get_file2_wire_args(self):
        self.assertEqual(get_jiritsu_target("ilce_7m3").default_chunk_bytes, 16000)
        calls: list[tuple[int, bytes, int]] = []

        def fake_cmd(_senser, code: int, body: bytes, *, cmd_mask: int = 0, slice_writes: bool = False) -> bytes:
            calls.append((code | cmd_mask, body, cmd_mask))
            return b"A7M3_RAM_USB_DONE\n"

        with mock.patch.object(jri, "_jiritsu_cmd", side_effect=fake_cmd):
            # ILCE-7M3 FW 4.04 (cmd_mask=0x4000): SET_FILE_PATH + GET_FILE2 with 3-byte arg 01 FF 00 (E0525)
            out_m3 = _get_file2(object(), "../../tmp_bt/mlv2/receipt", cmd_mask=0x4000)
            self.assertEqual(out_m3, b"A7M3_RAM_USB_DONE\n")
            self.assertEqual(
                calls,
                [
                    (JIRITSU_SET_FILE_PATH | 0x4000, b"\x00../../tmp_bt/mlv2/receipt\x00", 0x4000),
                    (JIRITSU_GET_FILE2 | 0x4000, b"\x00\xff\x00", 0x4000),
                ],
            )
            calls.clear()
            # ILCE-7C FW 2.03 (cmd_mask=0x0000): GET_FILE code 8 with /.. + abs path
            out_7c = _get_file2(object(), "/tmp_bt/mlv2/receipt", cmd_mask=0x0000)
            self.assertEqual(out_7c, b"A7M3_RAM_USB_DONE\n")
            self.assertEqual(
                calls,
                [(JIRITSU_GET_FILE, b"\x01\x00\x00/../tmp_bt/mlv2/receipt\x00", 0)],
            )

    def test_poll_receipt_strips_binary_preamble_and_fail_on_error(self):
        res = poll_receipt_via_get_file2(
            lambda _p: b"\x00\x00\x01\xffA7M3_RAM_USB_DONE\n",
            timeout_s=1.0,
            poll_s=0.1,
            sleep_fn=lambda _s: None,
            monotonic_fn=lambda: 0.0,
        )
        self.assertEqual(res["state"], "ok")

        with self.assertRaisesRegex(RuntimeError, "proto err"):
            poll_receipt_via_get_file2(
                lambda _p: (_ for _ in ()).throw(RuntimeError("proto err")),
                fail_on_error=True,
                sleep_fn=lambda _s: None,
                monotonic_fn=lambda: 0.0,
            )

    def test_main_returns_nonzero_when_launcher_receipt_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / "MLV2.TAR"
            jit = Path(tmp) / "libJit.so"
            out = Path(tmp) / "receipt.json"
            arc.write_bytes(b"T" * 1024)
            jit.write_bytes(b"\x7fELF" + b"J" * 1024)
            fake_stage2 = {
                "target_id": "ilce_7m3",
                "chunk_count": 1,
                "archive_bytes": 1024,
                "timings_s": {"stage2_total_s": 1.0},
                "get_file2_error": None,
                "receipt_status": {"state": "error", "marker": "A7M3_RAM_LOW_MEM", "line": "A7M3_RAM_LOW_MEM"},
                "receipt_text": "A7M3_RAM_LOW_MEM\n",
            }
            fake_proc = mock.Mock(returncode=0, stdout=json.dumps(fake_stage2), stderr=None)
            with (
                mock.patch.object(jri, "_run_stage1_enter_service", return_value=None),
                mock.patch.object(jri.subprocess, "run", return_value=fake_proc),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = jri.main([
                    "--target", "ilce_7m3",
                    "--archive", str(arc),
                    "--libjit", str(jit),
                    "--poll-receipt",
                    "--output", str(out),
                    "--run",
                ])
            self.assertEqual(rc, 2)
            self.assertTrue(out.is_file())
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(saved["execution"]["receipt_status"]["marker"], "A7M3_RAM_LOW_MEM")


if __name__ == "__main__":
    unittest.main()
