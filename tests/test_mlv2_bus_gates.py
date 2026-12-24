"""Unit tests for Pillar 1B BUS1 capability gates and P1-4 excl_capable separation."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from src.a6400.mod_manager import camera_service, smod, tools_bundle
from tools.native_camera.mlv2 import flash_ram_fast
from tools.research import install_mlv2, reload_mod


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_smod_v2(
    name: str = "BusTest",
    *,
    flags: int = 0,
    excl_group: int = 0,
) -> bytes:
    """Build a minimal valid SMOD v2 binary with optional flags and EXC1 trailer."""
    code = b"\x70\x47\x00\xbf"  # bx lr; nop (4 bytes, 4-byte aligned)
    code_fnv = smod.fnv1a_32(code)
    raw_name = name.encode("ascii")[:31].ljust(32, b"\x00")
    hdr = struct.pack(
        "<III32s6I",
        smod.SMOD_MAGIC,
        2,
        flags,
        raw_name,
        len(code),
        code_fnv,
        0,  # bss_size
        0,  # on_off
        0,  # off_off
        0,  # hook_count
    )
    out = bytearray(hdr)
    out.extend(code)
    if flags & smod.SMOD_V2_FLAG_EXCL:
        body = struct.pack("<IB3x", smod.SMOD_EXCL_MAGIC, excl_group or 1)
        out.extend(body)
        out.extend(struct.pack("<I", smod.fnv1a_32(body)))
    return bytes(out)


def _make_mlv2_build_dir(root: Path, core_bytes: bytes) -> Path:
    """Create a valid minimal mlv2 build directory for validate_mlv2_build / install_mlv2."""
    bdir = root / "mlv2_build"
    bdir.mkdir(parents=True, exist_ok=True)
    # Build a minimal valid ML2Q request (header + 0 relocs + 1 entry)
    # Use the exact format expected by parse_mlv2_request in tools_bundle.py
    shim_addr = 0x05662500
    shim_len = 64
    req_hdr = struct.pack(
        "<9I",
        0x5132484D, 1, shim_addr, shim_len,
        shim_addr | 1, (shim_addr + 4) | 1, (shim_addr + 8) | 1,
        0, 0,
    )
    req_bytes = req_hdr + (b"\x00" * shim_len)
    guard_bytes = b"\x7fELF" + b"\x00" * 60
    (bdir / "core.bin").write_bytes(core_bytes)
    (bdir / "mlv2.req").write_bytes(req_bytes)
    (bdir / "mlv2_guard_arm").write_bytes(guard_bytes)
    build_json = {
        "target": "ilce_6400",
        "core": {"size": len(core_bytes), "sha256": _sha256(core_bytes)},
        "request": {"size": len(req_bytes), "sha256": _sha256(req_bytes)},
        "guard": {"size": len(guard_bytes), "sha256": _sha256(guard_bytes)},
    }
    (bdir / "build.json").write_text(json.dumps(build_json) + "\n", encoding="utf-8")
    return bdir


CORE_BUILD5 = b"MLCR_CORE_V5 " + reload_mod.CORE_MARKER
CORE_TGT1_ONLY = b"MLCR_CORE_TGT1 oril_id " + reload_mod.CORE_MARKER
CORE_BUILD6 = b"MLCR_CORE_V6 oril_id ctx_v4_migrated tgt_aux_nomatch " + reload_mod.CORE_MARKER
CORE_EXC1_ONLY = b"MLCR_CORE_EXC1 EXC1 " + reload_mod.CORE_MARKER
CORE_BUILD7_BUS1 = (
    b"MLCR_CORE_V7 oril_id ctx_v4_migrated EXC1 tgt_aux_nomatch BUS1 " + reload_mod.CORE_MARKER
)


class TestSmodBusFlag(unittest.TestCase):
    def test_smod_v2_flag_bus_parsed_and_serialized(self) -> None:
        self.assertEqual(smod.SMOD_V2_FLAG_BUS, 256)
        raw_plain = _make_smod_v2("PlainMod", flags=smod.SMOD_V2_FLAG_AUTO_ON)
        info_plain = smod.parse_smod(raw_plain, filename="PlainMod.mod")
        self.assertFalse(info_plain.has_bus)
        self.assertFalse(info_plain.to_dict()["has_bus"])

        raw_bus = _make_smod_v2("BusMod", flags=smod.SMOD_V2_FLAG_AUTO_ON | smod.SMOD_V2_FLAG_BUS)
        info_bus = smod.parse_smod(raw_bus, filename="BusMod.mod")
        self.assertTrue(info_bus.has_bus)
        self.assertTrue(info_bus.to_dict()["has_bus"])

        raw_bus_excl = _make_smod_v2(
            "BusExclMod",
            flags=smod.SMOD_V2_FLAG_BUS | smod.SMOD_V2_FLAG_EXCL,
            excl_group=2,
        )
        info_be = smod.parse_smod(raw_bus_excl, filename="BusExclMod.mod")
        self.assertTrue(info_be.has_bus)
        self.assertTrue(info_be.has_excl)
        self.assertEqual(info_be.excl_group, 2)


class TestToolsBundleAndCameraServiceGates(unittest.TestCase):
    def test_validate_mlv2_build_bus_and_excl_markers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b5 = tools_bundle.validate_mlv2_build(_make_mlv2_build_dir(root / "b5", CORE_BUILD5))
            self.assertFalse(b5["tgt1_capable"])
            self.assertFalse(b5["excl_capable"])
            self.assertFalse(b5["bus_capable"])

            t1 = tools_bundle.validate_mlv2_build(_make_mlv2_build_dir(root / "t1", CORE_TGT1_ONLY))
            self.assertTrue(t1["tgt1_capable"])
            self.assertFalse(t1["excl_capable"])  # P1-4: oril_id alone is NOT excl_capable
            self.assertFalse(t1["bus_capable"])

            ex = tools_bundle.validate_mlv2_build(_make_mlv2_build_dir(root / "ex", CORE_EXC1_ONLY))
            self.assertFalse(ex["tgt1_capable"])
            self.assertTrue(ex["excl_capable"])  # Distinct EXC1 marker works independently
            self.assertFalse(ex["bus_capable"])

            b6 = tools_bundle.validate_mlv2_build(_make_mlv2_build_dir(root / "b6", CORE_BUILD6))
            self.assertTrue(b6["tgt1_capable"])
            self.assertTrue(b6["excl_capable"])  # Backward-compatible build-6
            self.assertFalse(b6["bus_capable"])

            b7 = tools_bundle.validate_mlv2_build(_make_mlv2_build_dir(root / "b7", CORE_BUILD7_BUS1))
            self.assertTrue(b7["tgt1_capable"])
            self.assertTrue(b7["excl_capable"])
            self.assertTrue(b7["aux_capable"])
            self.assertTrue(b7["bus_capable"])

    def test_inspect_remote_core_bus_capability_and_outdated(self) -> None:
        local_b7 = {"available": True, "tgt1_capable": True, "aux_capable": True, "bus_capable": True}
        log_v6 = {"core_init_version": 6}

        r_none = camera_service.inspect_remote_core(None, local_b7, log_v6)
        self.assertIsNone(r_none["remote_core_bus_capable"])

        r_b6 = camera_service.inspect_remote_core(CORE_BUILD6, local_b7, log_v6)
        self.assertFalse(r_b6["remote_core_bus_capable"])
        self.assertTrue(r_b6["remote_core_outdated"])
        self.assertTrue(r_b6["needs_core_upgrade"])

        r_b7 = camera_service.inspect_remote_core(CORE_BUILD7_BUS1, local_b7, {"core_init_version": 7})
        self.assertTrue(r_b7["remote_core_bus_capable"])
        self.assertFalse(r_b7["remote_core_outdated"])
        self.assertIn("BUS1", str(r_b7["loader_label"]))


class TestInstallMlv2Gates(unittest.TestCase):
    def test_install_mlv2_refuses_bus_on_build6_and_excl_on_tgt1_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bus_mod = root / "BusMod.mod"
            bus_mod.write_bytes(_make_smod_v2("BusMod", flags=smod.SMOD_V2_FLAG_BUS))
            excl_mod = root / "ExclMod.mod"
            excl_mod.write_bytes(_make_smod_v2("ExclMod", flags=smod.SMOD_V2_FLAG_EXCL, excl_group=1))

            b5_dir = _make_mlv2_build_dir(root / "b5", CORE_BUILD5)
            with self.assertRaises((SystemExit, RuntimeError)) as cm5:
                install_mlv2.install_over_debugger(None, b5_dir, mods=[bus_mod])
            self.assertIn("BUS1", str(cm5.exception))

            b6_dir = _make_mlv2_build_dir(root / "b6", CORE_BUILD6)
            with self.assertRaises((SystemExit, RuntimeError)) as cm6:
                install_mlv2.install_over_debugger(None, b6_dir, mods=[bus_mod])
            self.assertIn("BUS1", str(cm6.exception))

            # P1-4: oril_id-only core must refuse EXC1 mod
            t1_dir = _make_mlv2_build_dir(root / "t1", CORE_TGT1_ONLY)
            with self.assertRaises((SystemExit, RuntimeError)) as cm_ex:
                install_mlv2.install_over_debugger(None, t1_dir, mods=[excl_mod])
            self.assertIn("EXC1", str(cm_ex.exception))

            # Build-7 BUS1 core passes all capability gates (stops only when touching mock dbg)
            b7_dir = _make_mlv2_build_dir(root / "b7", CORE_BUILD7_BUS1)

            class _StopDbg:
                def request(self, *_args, **_kwargs):
                    raise RuntimeError("GATE_PASSED_REACHED_DBG")

            with self.assertRaisesRegex(ValueError, "Malformed mlv2.req"):
                install_mlv2.install_over_debugger(_StopDbg(), b7_dir, mods=[bus_mod, excl_mod])


class TestFlashRamFastGates(unittest.TestCase):
    def test_flash_ram_fast_bus_and_excl_gates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bus_mod = root / "BusMod.mod"
            bus_mod.write_bytes(_make_smod_v2("BusMod", flags=smod.SMOD_V2_FLAG_BUS))
            excl_mod = root / "ExclMod.mod"
            excl_mod.write_bytes(_make_smod_v2("ExclMod", flags=smod.SMOD_V2_FLAG_EXCL, excl_group=3))

            self.assertEqual(
                flash_ram_fast.core_capability(None),
                {
                    "present": False,
                    "tgt1": False,
                    "aux": False,
                    "excl": False,
                    "bus": False,
                    "bus_v2": False,
                    "ui_dispatch": False,
                },
            )
            self.assertFalse(flash_ram_fast.core_capability(CORE_TGT1_ONLY)["excl"])
            self.assertTrue(flash_ram_fast.core_capability(CORE_EXC1_ONLY)["excl"])
            self.assertFalse(flash_ram_fast.core_capability(CORE_BUILD6)["bus"])
            self.assertTrue(flash_ram_fast.core_capability(CORE_BUILD7_BUS1)["bus"])

            self.assertTrue(flash_ram_fast._core_insufficient(bus_mod, CORE_BUILD5))
            self.assertTrue(flash_ram_fast._core_insufficient(bus_mod, CORE_BUILD6))
            self.assertFalse(flash_ram_fast._core_insufficient(bus_mod, CORE_BUILD7_BUS1))
            self.assertTrue(flash_ram_fast._core_insufficient(excl_mod, CORE_TGT1_ONLY))
            self.assertFalse(flash_ram_fast._core_insufficient(excl_mod, CORE_BUILD7_BUS1))

            with self.assertRaisesRegex(RuntimeError, "BUS1"):
                flash_ram_fast.check_core_gate(bus_mod, CORE_BUILD6)

            with self.assertRaisesRegex(RuntimeError, "EXC1"):
                flash_ram_fast.check_core_gate(excl_mod, CORE_TGT1_ONLY)

            # Upgrade core lacking BUS1 must be flagged as NOT capable
            bad_up = root / "bad_core.bin"
            bad_up.write_bytes(CORE_BUILD6)
            with self.assertRaisesRegex(RuntimeError, "NOT capable.*bus=False"):
                flash_ram_fast.check_core_gate(bus_mod, CORE_BUILD5, upgrade_core=bad_up)

            # Build-7 BUS1 core passes prepare_mod_payload cleanly
            name, payload = flash_ram_fast.prepare_mod_payload(
                bus_mod, auto_on=True, use_gzip=False, core_bytes=CORE_BUILD7_BUS1
            )
            self.assertEqual(name, "BusMod.mod")
            self.assertTrue(smod.parse_smod(payload, filename=name).has_bus)


class TestReloadModGates(unittest.TestCase):
    def test_validate_reload_capabilities_and_p0_1_pre_connect_order(self) -> None:
        bus_info = smod.parse_smod(_make_smod_v2("BusMod", flags=smod.SMOD_V2_FLAG_BUS), filename="BusMod.mod")
        excl_info = smod.parse_smod(
            _make_smod_v2("ExclMod", flags=smod.SMOD_V2_FLAG_EXCL, excl_group=1), filename="ExclMod.mod"
        )
        plain_info = smod.parse_smod(_make_smod_v2("PlainMod", flags=0), filename="PlainMod.mod")

        # Build-6 lacks BUS1 -> fail closed
        with self.assertRaises(SystemExit) as cm1:
            reload_mod.validate_reload_capabilities([("BusMod.mod", bus_info)], CORE_BUILD6)
        self.assertIn("BUS1", str(cm1.exception))

        # P1-4: oril_id-only lacks EXC1 -> fail closed
        with self.assertRaises(SystemExit) as cm2:
            reload_mod.validate_reload_capabilities([("ExclMod.mod", excl_info)], CORE_TGT1_ONLY)
        self.assertIn("EXC1", str(cm2.exception))

        # P0-1: auto-dep requiring BUS1 fails closed BEFORE connect/push
        with self.assertRaises(SystemExit) as cm3:
            reload_mod.validate_reload_capabilities(
                [("PlainMod.mod", plain_info), ("BusDep.mod", bus_info)], CORE_BUILD6
            )
        self.assertIn("BusDep.mod", str(cm3.exception))
        self.assertIn("BUS1", str(cm3.exception))

        # Build-7 BUS1 core allows all
        reload_mod.validate_reload_capabilities(
            [("PlainMod.mod", plain_info), ("BusMod.mod", bus_info), ("ExclMod.mod", excl_info)],
            CORE_BUILD7_BUS1,
        )

    def test_reload_mod_main_refuses_before_connecting_on_missing_bus1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bus_mod = root / "BusMod.mod"
            bus_mod.write_bytes(_make_smod_v2("BusMod", flags=smod.SMOD_V2_FLAG_BUS))
            core_b6 = root / "core.bin"
            core_b6.write_bytes(CORE_BUILD6)
            err = io.StringIO()
            with (
                mock.patch("sys.argv", ["reload_mod.py", "--mod", str(bus_mod), "--core", str(core_b6)]),
                mock.patch("tools.camera_debugger.connect") as mock_conn,
                contextlib.redirect_stderr(err),
            ):
                rc = reload_mod.main()
                self.assertEqual(rc, 2)
                self.assertIn("BUS1", err.getvalue())
                mock_conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
