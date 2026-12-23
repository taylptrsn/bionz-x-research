"""Offline unit tests for Phase 2 multi-body install_mlv2 and shim verification."""
from __future__ import annotations

import hashlib
import json
import shlex
import struct
import tempfile
import unittest
from pathlib import Path

from src.a6400.mod_manager.camera_service import TARGET_MLV2_LAYOUTS
from tools.camera_debugger import OP_EXEC, OP_INFO, OP_PS
from tools.camera_transport import (
    REQ_MAGIC_ML2Q,
    SimulatedTransportCamera,
    parse_mlv2_request,
    verify_live_v2_shim,
)
from tools.research.install_mlv2 import install_over_debugger, parse_im_biases


def _fnv1a(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def _make_mlv2_req(
    shim_addr: int = 0x05662800,
    entries: tuple[int, int, int] = (0x05662901, 0x05662941, 0x05662981),
    version: int = 2,
) -> tuple[bytes, bytes]:
    # 16-byte shim: word 0 = 0 (core_ptr slot), word 1 = testcmd literal, word 2 = view literal, word 3 = code
    shim = struct.pack("<4I", 0, 0x05662810, 0x155E6100, 0x4770BF00)
    hdr = struct.pack("<9I", REQ_MAGIC_ML2Q, version, shim_addr, len(shim), *entries, _fnv1a(shim), 1)
    v1 = struct.pack("<3I", 0, 0, 0)
    req = hdr + v1 + shim
    if version == 2:
        relocs = [4, 8 | (1 << 30)]  # off=4 -> testcmd_bias, off=8 -> view_bias
        req += struct.pack(f"<{1 + len(relocs)}I", len(relocs), *relocs)
    return req, shim


class _InstallSimCamera(SimulatedTransportCamera):
    def __init__(self, target_id: str, im_pid: int, view_base: int, testcmd_base: int, req_bytes: bytes):
        super().__init__(im_pid=im_pid, has_busybox_sha256=True)
        self.target_id = target_id
        self.view_base = view_base
        self.testcmd_base = testcmd_base
        self.req_bytes = req_bytes
        self.hook_state = "stock"
        self.guard_pushed = False
        self.maps_text = (
            f"{testcmd_base:08x}-{(testcmd_base + 0x3000):08x} r-xp 00000000 fc:0f 1 /usr/lib/libtestcmd.so\n"
            f"{view_base:08x}-{(view_base + 0x900000):08x} r-xp 00000000 fc:0f 2 /usr/lib/viewUnified2.so\n"
        )
        self.files[f"/proc/{im_pid}/maps"] = self.maps_text.encode("utf-8")

    def set_v2_live_memory(self, *, corrupt_shim: bool = False) -> None:
        spec = TARGET_MLV2_LAYOUTS[self.target_id]
        view_bias = self.view_base - int(spec["ref_view_base"])
        testcmd_bias = self.testcmd_base - int(spec["ref_testcmd_base"])
        parsed = parse_mlv2_request(self.req_bytes, testcmd_bias=testcmd_bias, view_bias=view_bias)
        assert parsed is not None
        entries = parsed["entries"]
        for idx, (_name, (addr, size)) in enumerate(spec["hooks"].items()):
            live_addr = (addr + view_bias) & 0xFFFFFFFF
            branch = (b"\xdf\xf8\x00\xf0" + struct.pack("<I", (entries[idx] + testcmd_bias) & 0xFFFFFFFF)).ljust(size, b"\x00")
            for i, b in enumerate(branch):
                self.mem[live_addr + i] = b
        shim_bytes = bytearray(parsed["relocated_shim"])
        # Simulate runtime non-zero core_ptr in slot word 0
        struct.pack_into("<I", shim_bytes, 0, 0x04010000)
        if corrupt_shim:
            shim_bytes[-1] ^= 0xFF
        for i, b in enumerate(shim_bytes):
            self.mem[(parsed["live_shim_addr"] + i) & 0xFFFFFFFF] = b
        self.hook_state = "v2"

    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0):
        if op == OP_EXEC:
            cmd = payload.decode("utf-8", "replace")
            if "/proc/[0-9]*/comm" in cmd:
                return {"payload": f"{self.im_pid}/comm\n".encode(), "status": 0, "flags": 0}
            if cmd == "cat /proc/uptime":
                return {"payload": f"{self.uptime:.2f} 10.00\n".encode(), "status": 0, "flags": 0}
            if cmd.startswith("mv -f ") and "/tmp_bt/mlv2_guard" in cmd:
                self.guard_pushed = True
            if "/tmp_bt/mlv2_guard check " in cmd:
                return {"payload": f"STATE hooks={self.hook_state} v1_build=-1 shim={'shim' if self.hook_state == 'v2' else 'zero'}\nGUARD_EXIT=0\n".encode(), "status": 0, "flags": 0}
            if "/tmp_bt/mlv2_guard install " in cmd:
                self.set_v2_live_memory()
                return {"payload": b"INSTALLED\nMLV2_RESULT=0 changed=1\nGUARD_EXIT=0\n", "status": 0, "flags": 0}
        return super().request(op, payload, arg0, arg1)


class InstallMlv2Phase2Tests(unittest.TestCase):
    def test_parse_mlv2_request_relocates_v2_and_refuses_biased_v1(self):
        req_v2, _ = _make_mlv2_req(version=2)
        parsed = parse_mlv2_request(req_v2, testcmd_bias=0x1000, view_bias=0x20000)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["live_shim_addr"], 0x05663800)
        w0, w1, w2, w3 = struct.unpack("<4I", parsed["relocated_shim"])
        self.assertEqual((w0, w1, w2, w3), (0, 0x05663810, 0x15606100, 0x4770BF00))

        req_v1, _ = _make_mlv2_req(version=1)
        self.assertIsNone(parse_mlv2_request(req_v1, testcmd_bias=0x1000, view_bias=0))
        self.assertIsNotNone(parse_mlv2_request(req_v1, testcmd_bias=0, view_bias=0))

    def test_install_a7c203_fresh_then_skip_guard_then_fallback_on_shim_mismatch(self):
        req_bytes, _ = _make_mlv2_req(version=2)
        core_bytes = b"MLCR" + b"\x02\x00\x00\x00" + b"\x11" * 64
        guard_bytes = b"\x7fELF" + b"\x22" * 64
        mod_bytes = b"SMOD" + b"\x33" * 32

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "build"
            bdir.mkdir()
            (bdir / "core.bin").write_bytes(core_bytes)
            (bdir / "mlv2.req").write_bytes(req_bytes)
            (bdir / "mlv2_guard_arm").write_bytes(guard_bytes)
            mod_file = Path(tmp) / "TestMod.mod"
            mod_file.write_bytes(mod_bytes)
            (bdir / "build.json").write_text(json.dumps({
                "target": "ilce_7c_203",
                "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                "request": {"sha256": hashlib.sha256(req_bytes).hexdigest()},
            }), encoding="utf-8")

            # Live E0846 biases on ILCE-7C FW 2.03 (im_pid=162)
            view_base = 0x155E6000 + 0x00CBA000
            testcmd_base = (0x05660000 - 0x01654000) & 0xFFFFFFFF
            cam = _InstallSimCamera("ilce_7c_203", 162, view_base, testcmd_base, req_bytes)

            # 1. Fresh install from stock: pushes guard + core + mod
            r1 = install_over_debugger(cam, bdir, mods=[mod_file])
            self.assertTrue(r1["installed"])
            self.assertTrue(r1["hooks_point_to_v2"])
            self.assertFalse(r1["guard_skipped"])
            self.assertTrue(cam.guard_pushed)
            self.assertEqual(r1["im_pid"], 162)
            self.assertEqual(r1["mods_unchanged"], [])

            # 2. Repeat sync when hooks + shim + core.bin + TestMod.mod all match -> skips guard, core, and mod!
            cam.guard_pushed = False
            r2 = install_over_debugger(cam, bdir, mods=[mod_file])
            self.assertTrue(r2["installed"])
            self.assertTrue(r2["guard_skipped"])
            self.assertTrue(r2["core_skipped"])
            self.assertTrue(r2["shim_verified"])
            self.assertFalse(cam.guard_pushed)
            self.assertEqual(r2["mods_unchanged"], ["TestMod.mod"])

            # 3. Corrupt live shim bytes while hooks still look like v2 -> MUST NOT skip guard!
            cam.set_v2_live_memory(corrupt_shim=True)
            cam.guard_pushed = False
            r3 = install_over_debugger(cam, bdir, mods=[mod_file])
            self.assertFalse(r3["shim_verified"])
            self.assertFalse(r3["guard_skipped"])
            self.assertTrue(cam.guard_pushed)

    def test_unknown_target_fails_closed(self):
        with self.assertRaises(ValueError):
            parse_im_biases("", "zv_e10_unverified")

    def test_refuses_submenutest_mod_and_malformed_request(self):
        req_bytes, _ = _make_mlv2_req(version=2)
        core_bytes = b"MLCR" + b"\x02\x00\x00\x00" + b"\x11" * 64
        guard_bytes = b"\x7fELF" + b"\x22" * 64
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "build"
            bdir.mkdir()
            (bdir / "core.bin").write_bytes(core_bytes)
            (bdir / "mlv2.req").write_bytes(req_bytes)
            (bdir / "mlv2_guard_arm").write_bytes(guard_bytes)
            (bdir / "build.json").write_text(json.dumps({
                "target": "ilce_6400",
                "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                "request": {"sha256": hashlib.sha256(req_bytes).hexdigest()},
            }), encoding="utf-8")
            bad_mod = Path(tmp) / "SubmenuTest.mod"
            bad_mod.write_bytes(b"SMOD" + b"\x00" * 32)
            cam = _InstallSimCamera("ilce_6400", 162, 0x155E6000, 0x05660000, req_bytes)
            with self.assertRaisesRegex(ValueError, "SubmenuTest.mod"):
                install_over_debugger(cam, bdir, mods=[bad_mod])
            self.assertEqual(cam.commands, [])

            # Truncated / malformed mlv2.req must raise ValueError cleanly (not struct.error)
            short_req = b"ML2Q" + b"\x00" * 8
            (bdir / "mlv2.req").write_bytes(short_req)
            (bdir / "build.json").write_text(json.dumps({
                "target": "ilce_6400",
                "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                "request": {"sha256": hashlib.sha256(short_req).hexdigest()},
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Malformed mlv2.req"):
                install_over_debugger(cam, bdir)

    def test_main_returns_nonzero_when_stopped(self) -> None:
        from contextlib import nullcontext
        from unittest import mock
        from tools.research import install_mlv2

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "build"
            bdir.mkdir()
            with (
                mock.patch("tools.camera_debugger.connect", return_value=nullcontext(object())),
                mock.patch.object(install_mlv2, "install_over_debugger", return_value={"stopped": "bad build"}),
            ):
                rc = install_mlv2.main(["--build", str(bdir), "--transport", "auto"])
            self.assertEqual(rc, 1)

            with (
                mock.patch("tools.camera_debugger.connect", return_value=nullcontext(object())),
                mock.patch.object(install_mlv2, "install_over_debugger", return_value={"stopped": "check only"}),
            ):
                rc_chk = install_mlv2.main(["--build", str(bdir), "--transport", "auto", "--check-only"])
            self.assertEqual(rc_chk, 0)


if __name__ == "__main__":
    unittest.main()
