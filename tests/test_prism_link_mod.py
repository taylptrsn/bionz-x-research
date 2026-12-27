"""Unit and Unicorn tests for Prism Link (Dev) (`PrismLink.mod` and `tools.research.prism_link`)."""
from __future__ import annotations

import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from typing import Any

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.smod import parse_smod
from tools.research.pack_mod_v2 import FLAG_AUTO_ON, FLAG_BUS, FLAG_SUBMENU, FLAG_TARGETS
from tools.research.prism_link import (
    _close_senser_bounded,
    check_warm_reboot,
    decode_plsh_rgba4444,
    encode_ptp_cmd_write,
    encode_ptp_pair,
    encode_ptp_seek,
    encode_ptp_upload_chunk,
    encode_rgba_png,
    format_diff,
    frame_cmd,
    parse_ptp_read_packet,
    senser_path,
)

MOD_PATHS = (
    PROJECT_ROOT / "mods" / "prism_link" / "PrismLink.mod",
    PROJECT_ROOT / "mods" / "ilce_7c_203" / "PrismLink.mod",
    PROJECT_ROOT / "mods" / "ilce_6400_8257" / "PrismLink.mod",
    PROJECT_ROOT / "mods" / "ilce_7m3" / "PrismLink.mod",
)
A7C_LIB = PROJECT_ROOT / "artifacts" / "ilce7c-203" / "libInfraRemote.so"
A64_LIB = (
    PROJECT_ROOT
    / "firmware"
    / "extracted_a6400"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha15_unpacked"
    / "lib"
    / "libInfraRemote.so"
)
A7M3_LIB = (
    PROJECT_ROOT
    / "firmware"
    / "extracted_a7m3_404"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha15_unpacked"
    / "lib"
    / "libInfraRemote.so"
)
ZVE10_LIB = (
    PROJECT_ROOT
    / "artifacts"
    / "tests"
    / "qemu-cp12"
    / "payload"
    / "extract"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha15_unpacked"
    / "lib"
    / "libInfraRemote.so"
)


class TestPrismLinkModPackaging(unittest.TestCase):
    def test_packaged_mod_copies_match_and_respect_constraints(self) -> None:
        blobs = [p.read_bytes() for p in MOD_PATHS]
        for b in blobs[1:]:
            self.assertEqual(blobs[0], b)
        raw = blobs[0]
        self.assertLess(len(raw), 49152)

        magic, ver, flags, name, csz, _fnv, bss, on_off, off_off, nh = struct.unpack_from("<III32s6I", raw)
        self.assertEqual(magic, 0x444F4D53)
        self.assertEqual(ver, 2)
        self.assertEqual(csz % 8, 0, "code_size must be 8-byte aligned for Cortex-A5 STRD")
        self.assertEqual(name.split(b"\0", 1)[0], b"Prism Link (Dev)")
        self.assertEqual(flags, FLAG_TARGETS | FLAG_BUS)
        self.assertEqual(flags & FLAG_AUTO_ON, 0)
        self.assertEqual(flags & FLAG_SUBMENU, 0)
        self.assertEqual(nh, 0)
        self.assertEqual(bss, 16384)
        self.assertTrue(on_off & 1 and on_off < csz)
        self.assertTrue(off_off & 1 and off_off < csz)

        info = parse_smod(raw, filename="PrismLink.mod")
        self.assertEqual(info.name, "Prism Link (Dev)")
        self.assertEqual(len(info.target_orils), 7)
        self.assertEqual(info.target_orils[0], (0x64588400, 0x000CA5C4, 0))
        self.assertEqual(info.target_orils[1], (0x644F1000, 0x000D0798, 0xFA005A12))
        self.assertEqual(info.target_orils[2], (0x644D3380, 0x000CEE64, 0))
        self.assertEqual(info.target_orils[3], (0x64696C80, 0x000BCC34, 0xFA0072F6))
        self.assertEqual(info.target_orils[4], (0x644F5B80, 0x000D079C, 0))
        self.assertEqual(info.target_orils[5], (0x645B1A00, 0x000C8B1C, 0))
        self.assertEqual(info.target_orils[6], (0x64560700, 0x000D7A20, 0xFA006288))

    def test_stock_bytes_match_local_libraries_when_present(self) -> None:
        raw = MOD_PATHS[0].read_bytes()
        csz = struct.unpack_from("<I", raw, 44)[0]
        _tmagic, tcount = struct.unpack_from("<IH", raw, 68 + csz)
        pos = 68 + csz + 16
        entries = []
        for _ in range(tcount):
            _b8, _bc, hc, pc, _ = struct.unpack_from("<IIBBH", raw, pos)
            pos += 12
            hooks = []
            for _ in range(hc):
                lib, loff, psz, fix, _, orig, _tmpl = struct.unpack_from("<24sIBBH16s16s", raw, pos)
                pos += 64
                hooks.append((lib.split(b"\0", 1)[0].decode(), loff, psz, fix, orig[:psz]))
            pos += pc * 32
            entries.append(hooks)

        expected_checks = (
            (0, [0x81AE68, 0x81AE70, 0x691D8C, 0x6930BE, 0x81AE78, 0x81AE80, 0x6AF990, 0x6B1FB8], A7C_LIB),
            (1, [0x11110, 0xD23E, 0xB522, 0xD28C, 0x11118, 0x11120, 0xFE46, 0xFC3C], A64_LIB),
            (3, [0x110EC, 0xD212, 0xB4FE, 0xD230, 0x110F4, 0x110FC, 0xFE22, 0xFC18], A7M3_LIB),
            (6, [0x81E394, 0x81E39C, 0x694794, 0x695ACE, 0x81E3A4, 0x81E3AC, 0x6B2378, 0x6B4A2C], ZVE10_LIB),
        )
        for idx, offs, lib_path in expected_checks:
            hooks = entries[idx]
            self.assertEqual([h[1] for h in hooks], offs)
            if lib_path.is_file():
                blob = lib_path.read_bytes()
                for lib, loff, psz, _fix, orig in hooks:
                    self.assertEqual(lib, "libInfraRemote.so")
                    self.assertEqual(orig, blob[loff : loff + psz], f"tgt={idx} off={loff:#x}")

    def test_bus1_core_gate_accepts_cinehud_and_prismlink(self) -> None:
        from tools.research.camlink.gates import check_core_gate, core_capability, prepare_mod_bytes

        # Hermetic BUS1 core payload: satisfies TGT1, aux, EXC1, and BUS1 v2 markers.
        core_bytes = b"oril_id\x00tgt_aux_nomatch\x00EXC1\x00BUS1\x00bus_upgrade\x00"
        caps = core_capability(core_bytes)
        self.assertTrue(caps["present"])
        self.assertTrue(caps["tgt1"])
        self.assertTrue(caps["aux"])
        self.assertTrue(caps["bus"])
        self.assertTrue(caps["bus_v2"])

        # CineHUD.mod: no trailer requirements, no AUTO_ON flag; strict ALIGN(8) passes.
        cinehud = PROJECT_ROOT / "mods" / "ilce_7c_203" / "CineHUD.mod"
        ch_bytes, ch_info = prepare_mod_bytes(cinehud, auto_on=False, strict_align8=True)
        self.assertEqual(ch_bytes, cinehud.read_bytes())
        self.assertTrue(ch_info.code_aligned_8)
        self.assertFalse(ch_info.auto_on)
        self.assertEqual(
            check_core_gate(cinehud, core_bytes, target="a7c_203", strict_align8=True),
            caps,
        )

        # PrismLink.mod: TGT1 + aux + BUS1 trailer requirements, AUTO_ON added at stage time.
        prismlink = PROJECT_ROOT / "mods" / "ilce_7c_203" / "PrismLink.mod"
        pl_bytes, pl_info = prepare_mod_bytes(prismlink, auto_on=True, strict_align8=True)
        self.assertGreater(len(pl_bytes), 68)
        self.assertTrue(pl_info.code_aligned_8)
        self.assertTrue(pl_info.auto_on)
        self.assertEqual(struct.unpack_from("<I", pl_bytes, 8)[0] & 8, 8)
        self.assertEqual(
            check_core_gate(prismlink, core_bytes, target="a7c_203", strict_align8=True),
            caps,
        )


class TestPrismLinkHostCliHelpers(unittest.TestCase):
    def setUp(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # Keep CLI tests 100% hermetic even when a physical Sony camera is plugged in.
        p = mock.patch.object(prism_link, "_detect_sony_usb", return_value=(None, None))
        p.start()
        self.addCleanup(p.stop)

    def test_encode_ptp_pair(self) -> None:
        self.assertEqual(encode_ptp_pair(0x0A, 0x43), ((0xD2FF, 0x43), (0xD2FE, 0x0A)))
        self.assertEqual(encode_ptp_pair(0x09, 0x01), ((0xD2FF, 0x01), (0xD2FE, 0x09)))
        self.assertEqual(encode_ptp_pair(0x07, 0x04), ((0xD2FF, 0x04), (0xD2FE, 0x07)))
        with self.assertRaises(ValueError):
            encode_ptp_pair(0x100, 0)
        with self.assertRaises(ValueError):
            encode_ptp_pair(1, -1)

    def test_frame_cmd(self) -> None:
        self.assertEqual(frame_cmd(["status"], seq=42), b"@42 status\n@end\n")
        self.assertEqual(frame_cmd(["@7 peek 0x1000 4", "maps"], seq=99), b"@7 peek 0x1000 4\nmaps\n@end\n")

    def test_warm_reboot_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            self.assertFalse(check_warm_reboot({"pid": 162, "uptime_ms": 1000, "body": "ilce_7c_203"}, sf))
            self.assertFalse(check_warm_reboot({"pid": 162, "uptime_ms": 2500, "body": "ilce_7c_203"}, sf))
            # Uptime dropped -> warm reboot!
            self.assertTrue(check_warm_reboot({"pid": 162, "uptime_ms": 500, "body": "ilce_7c_203"}, sf))
            # PID changed -> warm reboot!
            self.assertTrue(check_warm_reboot({"pid": 200, "uptime_ms": 900, "body": "ilce_7c_203"}, sf))
            saved = json.loads(sf.read_text(encoding="utf-8"))
            self.assertTrue(saved["warm_reboot"])

    def test_format_diff(self) -> None:
        a = struct.pack("<3I", 1, 2, 3)
        b = struct.pack("<3I", 1, 0x1234, 3)
        diffs = format_diff(a, b, 0x40001000)
        self.assertEqual(diffs, ["+0x0004 (0x40001004): 0x00000002 -> 0x00001234"])

    def test_plsh_rgba4444_and_ptp_wire_helpers(self) -> None:
        blob = struct.pack("<IIIIHH", 0x48534C50, 2, 1, 1, 0xF00F, 0x00F8)
        w, h, rgba = decode_plsh_rgba4444(blob)
        self.assertEqual((w, h), (2, 1))
        self.assertEqual(rgba, bytes([0xFF, 0x00, 0x00, 0xFF, 0x00, 0x00, 0xFF, 0x88]))
        png = encode_rgba_png(w, h, rgba)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(encode_ptp_seek(8, 128), struct.pack("<III", 0x30534C50, 8, 128))
        self.assertEqual(encode_ptp_cmd_write(["status"], seq=7), struct.pack("<I", 0x30574C50) + b"@7 status\n@end\n")
        pkt = struct.pack("<IIII", 0x30524C50, 4, 0, 4) + b"OK!\n"
        self.assertEqual(parse_ptp_read_packet(pkt), (4, 0, b"OK!\n"))
        up = encode_ptp_upload_chunk("Foo.mod", 0, b"XYZ", final=True)
        self.assertEqual(up, struct.pack("<III", 0x30554C50, 1, 0) + b"Foo.mod\x00XYZ")
        with self.assertRaises(ValueError):
            encode_ptp_upload_chunk("../bad.mod", 0, b"x")

    def test_senser_path(self) -> None:
        self.assertEqual(senser_path("/tmp_bt/prism/status.json"), "/tmp/jiritsu/../../tmp_bt/prism/status.json")
        self.assertEqual(senser_path("/tmp/jiritsu/../../tmp_bt/x"), "/tmp/jiritsu/../../tmp_bt/x")
        with self.assertRaises(ValueError):
            senser_path("/dev/mem")

    def test_close_senser_bounded(self) -> None:
        import threading

        class FastSess:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        fast = FastSess()
        self.assertTrue(_close_senser_bounded(fast, timeout_s=0.5))
        self.assertTrue(fast.closed)

        gate = threading.Event()

        class HungSess:
            def close(self) -> None:
                gate.wait(timeout=2.0)

        self.assertFalse(_close_senser_bounded(HungSess(), timeout_s=0.05))
        gate.set()

    def test_ptp_ui_cmd_silent_first_and_cli_parity(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # 1. Silent-first ui_cmd: if results.txt clears queued_ui quickly, NO pulse_menu!
        sess = prism_link.PtpLinkSession.__new__(prism_link.PtpLinkSession)
        sess.client = None
        pulses = []
        sess.pulse_menu = lambda hold_s=0.85: pulses.append(hold_s)
        sess.cmd = lambda lines, wait_s=1.0: "123 OK queued_ui\n"
        sess.read_channel = lambda chan: b"123 OK mods\n"
        self.assertEqual(sess.ui_cmd("mods", auto_menu=True, silent_wait_s=0.2), "123 OK mods\n")
        self.assertEqual(pulses, [])

        # 2. Fallback: if still queued_ui after silent_wait_s and auto_menu=True, pulse_menu runs!
        state = {"n": 0}
        def fake_read(chan):
            state["n"] += 1
            return b"123 OK queued_ui\n" if not pulses else b"123 OK mods\n"
        sess.read_channel = fake_read
        self.assertEqual(sess.ui_cmd("mods", auto_menu=True, silent_wait_s=0.08), "123 OK mods\n")
        self.assertEqual(len(pulses), 1)

        # 3. Full PC Remote CLI parity: maps, widget, emit, tap, gfx-off, dump, prepare-off, hud, debugger, reload, unload-all, usb
        cmds_seen = []

        class FakePtp:
            def __init__(self, pid=None):
                pass
            def close(self):
                pass
            def cmd(self, lines, wait_s=1.0):
                cmds_seen.append(("cmd", lines[0]))
                return "1 OK\n"
            def ui_cmd(self, line, auto_menu=True, wait_s=1.0, silent_wait_s=0.6):
                cmds_seen.append(("ui", line))
                return "1 OK\n"
            def read_channel(self, chan):
                if chan == prism_link.PL_CH_MAPS:
                    return b"0400c000-0400e000 r-xp /usr/lib/libtestcmd.so\n"
                if chan == prism_link.PL_CH_STATUS:
                    return json.dumps({"pid": 162, "uptime_ms": 1000}).encode()
                return b""

        with mock.patch.object(prism_link, "PtpLinkSession", FakePtp):
            for argv in (
                ["--ptp", "maps"],
                ["--ptp", "widget", "1", "2", "3"],
                ["--ptp", "emit", "0x15010102", "1", "0"],
                ["--ptp", "tap", "100", "200"],
                ["--ptp", "dump"],
                ["--ptp", "prepare-off"],
                ["--ptp", "hud", "full"],
                ["--ptp", "keypad", "on"],
                ["--ptp", "breadcrumbs", "off"],
                ["--ptp", "debugger", "off"],
                ["--ptp", "reload", "FilmSims.mod"],
                ["--ptp", "unload-all"],
                ["--ptp", "usb", "pcremote", "--apply", "--no-wait"],
                ["--ptp", "usb", "msc", "--apply", "--debugger", "--no-wait"],
            ):
                self.assertEqual(prism_link.main(argv), 0, argv)
        self.assertIn(("cmd", "maps"), cmds_seen)
        self.assertIn(("ui", "widget 1 2 3"), cmds_seen)
        self.assertIn(("ui", "emit 0x15010102 1 0"), cmds_seen)
        self.assertIn(("ui", "tap 100 200"), cmds_seen)
        self.assertIn(("cmd", "dump"), cmds_seen)
        self.assertIn(("ui", "prepare-off"), cmds_seen)
        self.assertIn(("cmd", "hud full"), cmds_seen)
        self.assertIn(("cmd", "keypad on"), cmds_seen)
        self.assertIn(("cmd", "breadcrumbs off"), cmds_seen)
        self.assertIn(("cmd", "debugger off"), cmds_seen)
        self.assertIn(("ui", "reload FilmSims.mod"), cmds_seen)
        self.assertIn(("ui", "unload-all"), cmds_seen)
        self.assertIn(("cmd", "usb pcremote apply"), cmds_seen)
        self.assertIn(("cmd", "usb msc apply dbg"), cmds_seen)

    def test_stage_touchless_cold_boot_and_warm_core_upgrade(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        def make_fake_senser(files: dict[str, bytes], writes: dict[str, bytes]):
            class FakeSenser:
                def j_write(self, path: str, data: bytes) -> None:
                    raw = bytes(data)
                    writes[path] = raw
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    files[norm] = raw
                    if norm == prism_link.PL_CMD:
                        txt_c = raw.decode("utf-8", errors="replace")
                        first = txt_c.splitlines()[0].strip() if txt_c.splitlines() else ""
                        seq_tok = first[1:].split()[0] if first.startswith("@") and first[1:].split() else "1"
                        if "reload " in txt_c:
                            files["/tmp_bt/mlv2/reload.result"] = f"reload_ok 0e5d1000\n".encode()
                        files[prism_link.PL_RESULTS] = f"{seq_tok} OK\n".encode()

                def j_read(self, path: str) -> tuple[int, bytes]:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    if norm in files:
                        return 0, files[norm]
                    return 0x10000006, b""

                def j_delete(self, path: str) -> int:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    files.pop(norm, None)
                    return 0

                def close(self) -> None:
                    pass

            return FakeSenser()

        def _minimal_smod_v2(name: bytes = b"TestMod") -> bytes:
            from src.a6400.mod_manager.smod import SMOD_MAGIC, fnv1a_32

            code = b"\x70\x47\x00\x00\x00\x00\x00\x00"
            hdr = struct.pack(
                "<III32s6I",
                SMOD_MAGIC,
                2,
                0,
                name.ljust(32, b"\x00"),
                len(code),
                fnv1a_32(code),
                0,
                0,
                0,
                0,
            )
            return hdr + code

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            core_p = td_p / "core.bin"
            mod_p = td_p / "PrismLink.mod"
            sw_p = td_p / "usb_pc_remote_arm"
            core_p.write_bytes(b"CORE_NEW")
            mod_p.write_bytes(_minimal_smod_v2(b"PrismLink"))
            sw_p.write_bytes(b"USB_SW_ARM")

            # 1. Cold boot with A7M3_RAM_WATCH_READY + usb_pc_remote_arm -> touchless a2 auto_boot!
            files1 = {"/tmp_bt/mlv2/receipt": b"A7M3_RAM_INSTALLED\nA7M3_RAM_WATCH_READY\n"}
            writes1: dict[str, bytes] = {}
            pulses1: list[float] = []

            class FakePtp1:
                def __init__(self, pid=None):
                    pass

                def close(self):
                    pass

                def cmd(self, lines, wait_s=1.0):
                    return "1 OK\n"

                def pulse_menu(self, hold_s=0.85):
                    pulses1.append(hold_s)

                def read_channel(self, chan):
                    if chan == prism_link.PL_CH_STATUS:
                        return json.dumps({"pid": 162, "uptime_ms": 2000, "bus_caps": 0x7F}).encode()
                    return b""

            with (
                mock.patch.object(prism_link, "_open_senser", return_value=make_fake_senser(files1, writes1)),
                mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
                mock.patch.object(prism_link, "PtpLinkSession", FakePtp1),
                mock.patch.object(prism_link.time, "sleep", return_value=None),
            ):
                rc = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                    "--usb-switch-bin", str(sw_p),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(writes1[prism_link.senser_path("/tmp_bt/mlv2/core.bin")], b"CORE_NEW")
            staged_mod = writes1[prism_link.senser_path("/tmp_bt/mods/PrismLink.mod")]
            self.assertEqual(struct.unpack_from("<I", staged_mod, 8)[0] & 8, 8)
            self.assertEqual(writes1[prism_link.senser_path("/tmp_bt/mlv2/usb_pc_remote_bin")], b"USB_SW_ARM")
            self.assertEqual(writes1[prism_link.senser_path("/tmp_bt/mlv2/usb_switch_req")], b"a2 2\n")
            self.assertEqual(pulses1, [])

            # 2. Cold boot with --manual-menu -> does NOT write usb_switch_req!
            files2 = {
                "/tmp_bt/mlv2/receipt": b"A7M3_RAM_WATCH_READY\n",
                prism_link.PL_STATUS: b"{}",  # bypass manual wait loop on first check? No, test cold boot wait!
            }
            files2_cold = {"/tmp_bt/mlv2/receipt": b"A7M3_RAM_WATCH_READY\n"}
            writes2: dict[str, bytes] = {}
            poll_n = {"n": 0}
            orig_read = prism_link._senser_read_bytes

            def fake_senser_read(sess, remote):
                if remote == prism_link.PL_STATUS:
                    poll_n["n"] += 1
                    if poll_n["n"] == 1:
                        return 0x10000006, b""
                    return 0, b"{}"
                return orig_read(sess, remote)

            with (
                mock.patch.object(prism_link, "_open_senser", return_value=make_fake_senser(files2_cold, writes2)),
                mock.patch.object(prism_link, "_senser_read_bytes", side_effect=fake_senser_read),
                mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
                mock.patch.object(prism_link, "PtpLinkSession", FakePtp1),
                mock.patch.object(prism_link.time, "sleep", return_value=None),
            ):
                rc = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                    "--usb-switch-bin", str(sw_p),
                    "--manual-menu",
                ])
            self.assertEqual(rc, 0)
            self.assertNotIn(prism_link.senser_path("/tmp_bt/mlv2/usb_switch_req"), writes2)

            # 3. Warm boot with changed core.bin -> pulses MENU once over PTP to activate upgraded core!
            files3 = {
                "/tmp_bt/mlv2/core.bin": b"CORE_OLD",
                prism_link.PL_STATUS: json.dumps({"pid": 162, "uptime_ms": 1000}).encode(),
            }
            writes3: dict[str, bytes] = {}
            pulses3: list[float] = []

            class FakePtp3(FakePtp1):
                def pulse_menu(self, hold_s=0.85):
                    pulses3.append(hold_s)

            with (
                mock.patch.object(prism_link, "_open_senser", return_value=make_fake_senser(files3, writes3)),
                mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
                mock.patch.object(prism_link, "PtpLinkSession", FakePtp3),
                mock.patch.object(prism_link.time, "sleep", return_value=None),
            ):
                rc = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(pulses3), 1)

            # 4. Cold boot without A7M3_RAM_WATCH_READY but with libJit.so -> touchless_jit_a2!
            jit_p = td_p / "libJit.so"
            jit_p.write_bytes(b"\x7fELFJIT")
            files4: dict[str, bytes] = {}
            writes4: dict[str, bytes] = {}
            jit_events: list[tuple[str, Any]] = []

            class FakeJitSenser:
                def j_write(self, path: str, data: bytes) -> None:
                    raw = bytes(data)
                    writes4[path] = raw
                    files4[path.replace("/tmp/jiritsu/../../", "/")] = raw

                def j_read(self, path: str) -> tuple[int, bytes]:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    if norm in files4:
                        return 0, files4[norm]
                    return 0x10000006, b""

                def j_set_path(self, path: str) -> None:
                    jit_events.append(("set_path", path))

                def jiritsu(self, cmd: int, payload: bytes) -> None:
                    jit_events.append(("jiritsu", (cmd, bytes(payload))))

                def j_delete(self, path: str) -> int:
                    jit_events.append(("delete", path))
                    files4.pop(path.replace("/tmp/jiritsu/../../", "/"), None)
                    return 0

                def close(self) -> None:
                    pass

            with (
                mock.patch.object(prism_link, "_open_senser", return_value=FakeJitSenser()),
                mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
                mock.patch.object(prism_link, "PtpLinkSession", FakePtp1),
                mock.patch.object(prism_link.time, "sleep", return_value=None),
            ):
                rc = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                    "--usb-switch-bin", str(sw_p),
                    "--autoboot-jit", str(jit_p),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(writes4[prism_link.senser_path("/tmp_bt/mlv2/usb_pc_remote_bin")], b"USB_SW_ARM")
            self.assertNotIn(prism_link.senser_path("/tmp_bt/mlv2/usb_switch_req"), writes4)
            self.assertIn(("set_path", "/tmp/jiritsu/libJit.so"), jit_events)
            self.assertIn(("jiritsu", (0x10, b"\x00\xff\x00\x7fELFJIT")), jit_events)
            self.assertIn(("delete", "/tmp/jiritsu/libJit.so"), jit_events)

            # 5. stage rejects corrupt non-SMOD input fail-closed
            bad_mod = td_p / "Bad.mod"
            bad_mod.write_bytes(b"CORRUPT_NOT_SMOD")
            with (
                mock.patch.object(prism_link, "_open_senser", return_value=make_fake_senser({}, {})),
                self.assertRaises(Exception),
            ):
                prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(bad_mod),
                ])

            # 6. stage touchless_jit_a2 surfaces PRISM_AUTOBOOT_ERR install-a2 instead of dropping into timeout
            files6: dict[str, bytes] = {}
            class FakeJitErrSenser:
                def __init__(self) -> None:
                    self._last_path = ""

                def j_write(self, path: str, data: bytes) -> None:
                    files6[path.replace("/tmp/jiritsu/../../", "/")] = bytes(data)

                def j_read(self, path: str) -> tuple[int, bytes]:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    if norm in files6:
                        return 0, files6[norm]
                    return 0x10000006, b""

                def j_set_path(self, path: str) -> None:
                    self._last_path = path.replace("/tmp/jiritsu/../../", "/")

                def jiritsu(self, cmd: int, _payload: bytes, check: bool = True) -> tuple[int, bytes]:
                    if cmd == 0x10 and self._last_path == "/tmp/jiritsu/libJit.so":
                        files6["/tmp_bt/mlv2/prism_autoboot.log"] = b"PRISM_AUTOBOOT_ERR install-a2 rc=-13\n"
                        return 0, b""
                    if cmd == 0x11:
                        if self._last_path in files6:
                            return 0, files6[self._last_path]
                        if check:
                            raise RuntimeError("missing")
                        return 0x10000006, b""
                    return 0, b""

                def j_delete(self, path: str) -> int:
                    files6.pop(path.replace("/tmp/jiritsu/../../", "/"), None)
                    return 0

                def close(self) -> None:
                    pass

            wait_mock = mock.Mock(return_value=None)
            err_buf = io.StringIO()
            with (
                mock.patch.object(prism_link, "_open_senser", return_value=FakeJitErrSenser()),
                mock.patch.object(prism_link, "_wait_for_usb_mode", wait_mock),
                mock.patch.object(prism_link.time, "sleep", return_value=None),
                contextlib.redirect_stderr(err_buf),
            ):
                rc6 = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                    "--usb-switch-bin", str(sw_p),
                    "--autoboot-jit", str(jit_p),
                ])
            self.assertEqual(rc6, 1)
            wait_mock.assert_not_called()
            self.assertIn("install-a2", err_buf.getvalue())
            self.assertIn("E2600008 #6", err_buf.getvalue())

            # 7. Senser `usb pcremote --apply` fails fast when status.json is missing
            cmd_mock = mock.Mock(return_value="1 OK")
            wait_u_mock = mock.Mock(return_value=None)
            err_u = io.StringIO()
            with (
                mock.patch.object(prism_link, "_open_senser", return_value=make_fake_senser({}, {})),
                mock.patch.object(prism_link, "_senser_cmd", cmd_mock),
                mock.patch.object(prism_link, "_wait_for_usb_mode", wait_u_mock),
                contextlib.redirect_stderr(err_u),
            ):
                rc7 = prism_link.main(["--msc-pid", "0x0D29", "usb", "pcremote", "--apply"])
            self.assertEqual(rc7, 1)
            cmd_mock.assert_not_called()
            wait_u_mock.assert_not_called()
            self.assertIn("status.json not present", err_u.getvalue())

    def test_pass3_cli_guards_lcc_bank_phys_peek_and_shot_buf(self) -> None:
        from tools.research import prism_link

        # 1. lcc-bank fails closed (exit 2) on missing or wrong-size file
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            self.assertEqual(prism_link.main(["lcc-bank", "127.0.0.1:49152", str(td_p / "missing.bin")]), 2)
            bad = td_p / "short.bin"
            bad.write_bytes(b"\x00" * 10)
            self.assertEqual(prism_link.main(["lcc-bank", "127.0.0.1:49152", str(bad)]), 2)

        # 2. check_phys_peek_policy rejects negative and >32-bit PAs
        ok_neg, lvl_neg, _ = prism_link.check_phys_peek_policy(-4, 4, go_ahead=True)
        self.assertFalse(ok_neg)
        self.assertEqual(lvl_neg, "FORBIDDEN")
        ok_hi, lvl_hi, _ = prism_link.check_phys_peek_policy(0x1_0000_0000, 4, go_ahead=True)
        self.assertFalse(ok_hi)
        self.assertEqual(lvl_hi, "FORBIDDEN")

        # 3. capture_shot_buf fails fast on non-OK command result
        from unittest import mock
        from tools.research.camlink.transport import SimulatedPtpWire

        sess = prism_link.PtpLinkSession(wire=SimulatedPtpWire())
        try:
            with mock.patch.object(sess, "cmd", return_value="1 ERR_BUSY shot_busy"):
                with self.assertRaisesRegex(RuntimeError, "shot buf failed"):
                    sess.capture_shot_buf(wait_s=0.5)
        finally:
            sess.close()

    def test_ensure_msc_mode_auto_switches_and_falls_back(self) -> None:
        from contextlib import nullcontext
        from unittest import mock
        from tools.research import prism_link

        # 1. Already MSC -> no switch
        with mock.patch.object(prism_link, "_detect_sony_usb", return_value=("msc", 0x0D29)):
            self.assertEqual(prism_link._ensure_msc_mode(0x0D29), 0x0D29)

        # 2. No camera detected -> unchanged (hermetic safe)
        with mock.patch.object(prism_link, "_detect_sony_usb", return_value=(None, None)):
            self.assertEqual(prism_link._ensure_msc_mode(0x0D29), 0x0D29)

        # 3. PC Remote -> uses PrismLink usb msc apply first
        sent: list[str] = []

        class _FakePtpSw:
            def __init__(self, pid: int | None = None) -> None:
                self.pid = pid

            def cmd(self, lines: list[str], wait_s: float = 1.0) -> str:
                sent.append(lines[0])
                return "1 OK usb_apply_started"

            def close(self) -> None:
                pass

        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=("ptp", 0x0D2B)),
            mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            mock.patch.object(prism_link, "PtpLinkSession", _FakePtpSw),
            mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D29),
        ):
            self.assertEqual(prism_link._ensure_msc_mode(None), 0x0D29)
        self.assertEqual(sent, ["usb msc apply"])

        # 4. PrismLink unavailable -> falls back to 0x9282 recover_to_msc
        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=("ptp", 0x0D2B)),
            mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            mock.patch.object(prism_link, "PtpLinkSession", side_effect=RuntimeError("no link")),
            mock.patch("tools.camera_debugger.recover_to_msc", return_value={"msc_present": True}) as m_rec,
            mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D29),
        ):
            self.assertEqual(prism_link._ensure_msc_mode(None), 0x0D29)
        m_rec.assert_called_once()

    def test_ensure_msc_dbg_ensure_ptp_push_reload_verify_and_ro_page_gate(self) -> None:
        from contextlib import nullcontext
        from unittest import mock
        from tools import ro_page
        from tools.research import prism_link
        from tools.research.camlink.transport import SimulatedPtpWire

        # 1. _ensure_msc_mode(..., start_debugger=True) sends `usb msc apply dbg`
        sent_dbg: list[str] = []

        class _FakePtpDbg:
            def __init__(self, pid: int | None = None) -> None:
                self.pid = pid

            def cmd(self, lines: list[str], wait_s: float = 1.0) -> str:
                sent_dbg.append(lines[0])
                return "1 OK usb_apply_started"

            def close(self) -> None:
                pass

        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=("ptp", 0x0D2B)),
            mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            mock.patch.object(prism_link, "PtpLinkSession", _FakePtpDbg),
            mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D29),
            mock.patch.object(prism_link, "_cl_unmount_sony_disks", return_value=[]),
            mock.patch.object(prism_link, "_wait_debugger_ping", return_value=True),
            mock.patch("time.sleep"),
        ):
            self.assertEqual(prism_link._ensure_msc_mode(None, start_debugger=True), 0x0D29)
        self.assertEqual(sent_dbg, ["usb msc apply dbg"])

        # 2. _ensure_ptp_mode() is no-op when no camera, switches via Senser when status.json exists
        with mock.patch.object(prism_link, "_detect_sony_usb", return_value=(None, None)):
            self.assertIsNone(prism_link._ensure_ptp_mode(None))

        senser_cmds: list[list[str]] = []
        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=("msc", 0x0D29)),
            mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            mock.patch.object(prism_link, "_temporary_msc_winusb_swap", return_value=nullcontext()),
            mock.patch.object(prism_link, "_open_senser", return_value=object()),
            mock.patch.object(prism_link, "_senser_read_bytes", return_value=(0, b"{}")),
            mock.patch.object(prism_link, "_senser_cmd", side_effect=lambda _s, lines, wait_s=0.4: senser_cmds.append(lines) or "OK"),
            mock.patch.object(prism_link, "_close_senser_bounded", return_value=True),
            mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
        ):
            self.assertEqual(prism_link._ensure_ptp_mode(None), 0x0D2B)
        self.assertEqual(senser_cmds, [["usb pcremote apply"]])

        # 3. push_mod() surfaces reload_err from /tmp_bt/mlv2/reload.result
        from src.a6400.mod_manager.smod import SMOD_MAGIC, fnv1a_32

        code = b"\x70\x47\x00\x00\x00\x00\x00\x00"
        hdr = struct.pack("<III32s6I", SMOD_MAGIC, 2, 0, b"OkMod".ljust(32, b"\x00"), len(code), fnv1a_32(code), 0, 0, 0, 0)
        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "OkMod.mod"
            mp.write_bytes(hdr + code)
            wire = SimulatedPtpWire()
            sess = prism_link.PtpLinkSession(wire=wire)
            try:
                res = sess.push_mod(mp, auto_on=False, auto_menu=False, resolve_deps=False, verify_readback=False)
                self.assertIn("reload_ok", res)

                orig_read_ch = sess.read_channel
                read_calls = {"n": 0}

                def _err_read_ch(chan: int) -> bytes:
                    if chan == prism_link.PL_CH_READ:
                        read_calls["n"] += 1
                        return b"" if read_calls["n"] == 1 else b"reload_err 00000001\n"
                    return orig_read_ch(chan)

                with mock.patch.object(sess, "read_channel", side_effect=_err_read_ch):
                    with self.assertRaisesRegex(RuntimeError, "reload_err"):
                        sess.push_mod(mp, auto_on=False, auto_menu=False, resolve_deps=False, verify_readback=False)
            finally:
                sess.close()

        # 4. ro_page.gate rejects negative and >32-bit physical addresses
        with self.assertRaises(PermissionError):
            ro_page.gate(-4, go_ahead=True)
        with self.assertRaises(PermissionError):
            ro_page.gate(0x1_0000_0000, go_ahead=True)

    def test_phase_ab_ux_helpers_keys_shell_batch_doctor_and_filters(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        from tools.research import prism_link
        from tools.research.camlink.transport import SimulatedPtpWire

        # 1. parse_cmd_reply (OK, ERR_* + hint, STALE_SEQ, TIMEOUT)
        self.assertEqual(prism_link.parse_cmd_reply("42 OK done\n", expected_seq=42), (True, "OK", None))
        ok, rc, hint = prism_link.parse_cmd_reply("42 ERR_RANGE peek_denied\n", expected_seq=42)
        self.assertFalse(ok)
        self.assertEqual(rc, "ERR_RANGE")
        self.assertIn("peek guard", hint or "")
        ok_s, rc_s, _ = prism_link.parse_cmd_reply("10 OK old\n", expected_seq=42)
        self.assertFalse(ok_s)
        self.assertEqual(rc_s, "STALE_SEQ")
        self.assertEqual(prism_link.parse_cmd_reply("")[:2], (False, "TIMEOUT"))

        # 2. PtpLinkSession context manager, key/wheel, read_channel(offset=...)
        wire = SimulatedPtpWire()
        with prism_link.PtpLinkSession(wire=wire) as s:
            self.assertEqual(s.press_key("menu"), 0x2001)
            self.assertEqual(s.turn_wheel("wheel", -2), 0x2001)
            with self.assertRaises(ValueError):
                s.turn_wheel("wheel", 200)
            st = s.get_status()
            self.assertEqual(st["magic"], "PLNK")
            tail = s.read_channel(prism_link.PL_CH_LOADER_LOG, offset=5)
            full = s.read_channel(prism_link.PL_CH_LOADER_LOG, offset=0)
            self.assertEqual(tail, full[5:])

        # 3. Formatting & filtering helpers
        words = prism_link.format_peek_words(b"\x01\x02\x03\x04\x05\x06\x07\x08", 0x0400C000)
        self.assertIn("0400c000: 04030201 08070605", words)
        ev_filt = prism_link._filter_text_lines("1 KEY 0x1 0x0\n2 UXC 0x2 0x1\n3 UXC 0x3 0x1", tail=1, kind="UXC")
        self.assertEqual(ev_filt, "3 UXC 0x3 0x1")

        # 4. CLI: status --brief, batch --json --fail-fast (strict exit 1), shell --jsonl, doctor --json
        orig_cls = prism_link.PtpLinkSession

        def _fake_open(pid=None, wire=None):
            return orig_cls(wire=SimulatedPtpWire())

        with (
            mock.patch.object(prism_link, "PtpLinkSession", side_effect=_fake_open),
            tempfile.TemporaryDirectory() as td_st,
        ):
            sf = str(Path(td_st) / "state.json")
            out = io.StringIO()
            with redirect_stdout(out):
                rc_st = prism_link.main(["--ptp", "--state-file", sf, "status", "--brief"])
            self.assertEqual(rc_st, 0)
            st_brief = json.loads(out.getvalue())
            self.assertIn("pid", st_brief)
            self.assertNotIn("cmds", st_brief)

            out_b = io.StringIO()
            with redirect_stdout(out_b):
                rc_b = prism_link.main(["--ptp", "--state-file", sf, "--json", "batch", "--fail-fast", "status", "bogus_cmd", "status"])
            self.assertEqual(rc_b, 1)
            b_obj = json.loads(out_b.getvalue())
            self.assertFalse(b_obj["ok"])
            self.assertEqual(len(b_obj["results"]), 2)

            out_sh = io.StringIO()
            with (
                mock.patch("sys.stdin", io.StringIO("status\nkey menu\nquit\n")),
                redirect_stdout(out_sh),
            ):
                rc_sh = prism_link.main(["--ptp", "--state-file", sf, "shell", "--jsonl"])
            self.assertEqual(rc_sh, 0)
            lines_sh = [json.loads(ln) for ln in out_sh.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(lines_sh), 2)
            self.assertTrue(all(r["ok"] for r in lines_sh))

            out_doc = io.StringIO()
            with redirect_stdout(out_doc):
                rc_doc = prism_link.main(["--ptp", "--state-file", sf, "--json", "doctor"])
            self.assertIn(rc_doc, (0, 1))
            doc_obj = json.loads(out_doc.getvalue())
            self.assertIn("tmp_bt_mounted", doc_obj)

    def test_uxc_upload_chunk_and_composite_and_phys_peek_policy(self) -> None:
        from tools.research import prism_link

        # PLU0 UXC encoding & validation
        pkt = prism_link.encode_ptp_upload_chunk("MENU_TEST.uxc", 0, b"ABCD", final=True, is_uxc=True)
        magic, flags, off = struct.unpack_from("<III", pkt, 0)
        self.assertEqual(magic, prism_link.PL_PTP_UP_MAGIC)
        self.assertEqual(flags, 3)  # final | is_uxc
        self.assertEqual(off, 0)
        self.assertTrue(pkt[12:].startswith(b"MENU_TEST.uxc\x00ABCD"))
        for bad in ("../bad.uxc", "foo/bar.uxc", "bad.txt"):
            with self.assertRaises(ValueError):
                prism_link.encode_ptp_upload_chunk(bad, 0, b"x", is_uxc=True)

        # alpha_composite_osd_over_liveview returns valid PNG bytes
        import io
        try:
            from PIL import Image
            buf = io.BytesIO()
            Image.new("RGB", (2, 2), (10, 20, 30)).save(buf, format="JPEG")
            lv_jpeg = buf.getvalue()
        except ImportError:
            lv_jpeg = b"\xff\xd8\xff\xd9"
        osd = struct.pack("<IIII", prism_link.PL_SHOT_RAW_MAGIC, 2, 2, 1) + struct.pack("<4H", 0xF00F, 0x0F0F, 0x00FF, 0x0000)
        png = prism_link.alpha_composite_osd_over_liveview(lv_jpeg, osd)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

        # check_phys_peek_policy enforces E0647 limits
        ok, lvl, _ = prism_link.check_phys_peek_policy(0xF2800000, 300)
        self.assertFalse(ok)
        self.assertEqual(lvl, "FORBIDDEN")
        ok2, lvl2, _ = prism_link.check_phys_peek_policy(0xF2800FF0, 32)
        self.assertFalse(ok2)
        self.assertEqual(lvl2, "FORBIDDEN")
        # Verified read-only page from devmem_policy (0xF2800000 CLKGEN)
        ok3, _lvl3, _ = prism_link.check_phys_peek_policy(0xF2800000, 16, go_ahead=True)
        self.assertTrue(ok3)

    def test_stage_skips_unchanged_and_teardown_cleans_all(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            core_p = td_p / "core.bin"
            core_p.write_bytes(b"CORE_SAME")
            mod_p = td_p / "PrismLink.mod"
            from tools.research.pack_mod import fnv1a_32
            tiny_code = b"\x00" * 8
            mod_bytes = struct.pack(
                "<III32s6I", 0x444F4D53, 2, 0, b"PrismLink\x00".ljust(32, b"\x00"),
                len(tiny_code), fnv1a_32(tiny_code), 16, 0, 0, 0,
            ) + tiny_code
            mod_p.write_bytes(mod_bytes)
            staged_bytes = bytearray(mod_bytes)
            struct.pack_into("<I", staged_bytes, 8, struct.unpack_from("<I", staged_bytes, 8)[0] | 8)
            files = {
                "/tmp_bt/mlv2/core.bin": b"CORE_SAME",
                "/tmp_bt/mods/PrismLink.mod": bytes(staged_bytes),
                prism_link.PL_STATUS: json.dumps({"pid": 162, "uptime_ms": 1000}).encode(),
            }
            writes: dict[str, bytes] = {}
            deletes: list[str] = []

            class _FakeSess:
                def j_write(self, path: str, data: bytes) -> None:
                    writes[path] = bytes(data)
                    files[path.replace("/tmp/jiritsu/../../", "/")] = bytes(data)

                def j_read(self, path: str) -> tuple[int, bytes]:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    if norm in files:
                        return 0, files[norm]
                    return 0x10000006, b""

                def j_delete(self, path: str) -> int:
                    deletes.append(path)
                    files.pop(path.replace("/tmp/jiritsu/../../", "/"), None)
                    return 0

                def close(self) -> None:
                    pass

            rec_p = td_p / "stage.json"
            with mock.patch.object(prism_link, "_open_senser", return_value=_FakeSess()):
                rc = prism_link.main([
                    "--msc-pid", "0x0D29",
                    "stage",
                    "--core", str(core_p),
                    "--mod", str(mod_p),
                    "--no-hop",
                    "--receipt", str(rec_p),
                ])
            self.assertEqual(rc, 0)
            self.assertNotIn(prism_link.senser_path("/tmp_bt/mlv2/core.bin"), writes)
            self.assertNotIn(prism_link.senser_path("/tmp_bt/mods/PrismLink.mod"), writes)
            rec = json.loads(rec_p.read_text(encoding="utf-8"))
            self.assertEqual(set(rec["skipped_unchanged"]), {"core.bin", "PrismLink.mod"})

            td_rec = td_p / "teardown.json"
            with (
                mock.patch.object(prism_link, "_open_senser", return_value=_FakeSess()),
                mock.patch.object(prism_link, "_senser_cmd", return_value="1 OK prepare_off"),
            ):
                rc2 = prism_link.main(["--msc-pid", "0x0D29", "teardown", "--receipt", str(td_rec)])
            self.assertEqual(rc2, 0)
            for expected in (
                prism_link.PL_SHOT,
                prism_link.PL_SHOT_RAW,
                "/tmp_bt/prism_usb_debugd.elf",
                "/tmp_bt/mlv2/usb_pc_remote_bin",
            ):
                self.assertIn(prism_link.senser_path(expected), deletes)

    def test_package_mlv2_sd_auto_boot_prism_flag_opt_in(self) -> None:
        from tools.research.package_mlv2_sd import build_mlv2_sd_package

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td)
            (bdir / "mlv2_guard_arm").write_bytes(b"\x7fELF")
            (bdir / "mlv2.req").write_bytes(b"REQ")
            (bdir / "core.bin").write_bytes(b"CORE")
            mod_p = bdir / "Tiny.mod"
            mod_p.write_bytes(b"SMOD\x02\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 56)

            for tgt in ("ilce_6400", "ilce_7c_203", "ilce_7m3", "ilce_7rm4a"):
                r_off = build_mlv2_sd_package(
                    bdir, target=tgt, mods=[mod_p], auto_boot_prism=False,
                    card_out=bdir / f"{tgt}_off.tar", script_out=bdir / f"{tgt}_off.sh",
                )
                sh_off = Path(str(r_off["script_path"])).read_text(encoding="ascii")
                self.assertNotIn("PRISM_AUTOBOOT", sh_off)

                r_on = build_mlv2_sd_package(
                    bdir, target=tgt, mods=[mod_p], auto_boot_prism=True,
                    card_out=bdir / f"{tgt}_on.tar", script_out=bdir / f"{tgt}_on.sh",
                )
                sh_on = Path(str(r_on["script_path"])).read_text(encoding="ascii")
                idx_block = sh_on.find("PRISM_AUTOBOOT")
                idx_while = sh_on.find('while [ "$("$bb" cat "/proc/$im_pid/comm"')
                self.assertGreater(idx_block, 0, tgt)
                self.assertGreater(idx_while, idx_block, tgt)  # Must run BEFORE infinite while loop!
                self.assertIn('"$bb" chmod 700', sh_on, tgt)

    def test_stage_blocks_tgt1_mod_on_old_core_and_lcc_cli(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # lcc-bypass off must fail closed (exit 2) rather than enabling bypass
        self.assertEqual(prism_link.main(["lcc-bypass", "192.168.122.1:49152", "off"]), 2)

        # stage must call check_core_gate even when core.bin lacks oril_id
        with tempfile.TemporaryDirectory() as td:
            old_core = Path(td) / "old_core.bin"
            old_core.write_bytes(b"NO_ORIL_ID_HERE")

            class _FakeSess:
                def j_read(self, _p: str) -> tuple[int, bytes]:
                    return 0x10000006, b""

                def close(self) -> None:
                    pass

            real_mod = PROJECT_ROOT / "mods" / "prism_link" / "PrismLink.mod"
            with mock.patch.object(prism_link, "_open_senser", return_value=_FakeSess()):
                with self.assertRaises(RuntimeError):
                    prism_link.main([
                        "--msc-pid", "0x0D29",
                        "stage",
                        "--core", str(old_core),
                        "--mod", str(real_mod),
                        "--no-hop",
                    ])

    def test_validate_safe_rel_filename_and_cli_safety_paths(self) -> None:
        from unittest import mock
        from tools.research import prism_link
        from tools.research.camlink.transport import SimulatedPtpWire

        for bad in (".log", ".uxc", "-bad.uxc", "a.log\nreload evil.mod\n.log", "../x.uxc", "a" * 40 + ".uxc"):
            with self.assertRaises(ValueError):
                prism_link.validate_safe_rel_filename(bad, suffixes=(".log", ".uxc"))
        self.assertEqual(prism_link.validate_safe_rel_filename("MENU_1.uxc", suffixes=(".uxc",)), "MENU_1.uxc")

        # PTP-only commands must refuse with exit 2 on MSC without opening Senser
        with mock.patch.object(prism_link, "_open_senser", side_effect=AssertionError("must not open Senser")):
            for cmd in ("liveview", "composite", "shoot", "pull-latest", "snapshot-bundle"):
                self.assertEqual(prism_link.main(["--msc-pid", "0x0D29", cmd]), 2)

        # logs --dmesg unpacks 3-tuple and does NOT open Senser or double-lock
        class _FakeDbg:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def dmesg(self):
                return (b"boot ok\n", 8, b"")

        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=(None, None)),
            mock.patch("tools.camera_debugger.connect", return_value=_FakeDbg()),
            mock.patch.object(prism_link, "_open_senser", side_effect=AssertionError("must not open Senser")),
        ):
            self.assertEqual(prism_link.main(["logs", "--dmesg"]), 0)

        # recover returns 0 only when msc_present is True
        with mock.patch("tools.camera_debugger.recover_to_msc", return_value={"msc_present": False}):
            self.assertEqual(prism_link.main(["recover"]), 1)
        with mock.patch("tools.camera_debugger.recover_to_msc", return_value={"msc_present": True}):
            self.assertEqual(prism_link.main(["recover"]), 0)

        # preflight fails closed on missing / low meminfo and succeeds on valid meminfo + /tmp_bt
        real_cls = prism_link.PtpLinkSession
        wire_low = SimulatedPtpWire()
        wire_low.files["/proc/meminfo"] = b"MemTotal: 1024 kB\n"
        wire_low.files["/proc/mounts"] = b"tmpfs /tmp_bt tmpfs rw 0 0\n"
        with tempfile.TemporaryDirectory() as td_pf:
            pf_state = str(Path(td_pf) / "state.json")
            with mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=wire_low)):
                self.assertEqual(prism_link.main(["--ptp", "--state-file", pf_state, "preflight"]), 1)

            wire_ok = SimulatedPtpWire()
            wire_ok.files["/proc/meminfo"] = b"MemTotal: 524288 kB\nMemFree: 120000 kB\n"
            wire_ok.files["/proc/mounts"] = b"tmpfs /tmp_bt tmpfs rw 0 0\n"
            with mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=wire_ok)):
                self.assertEqual(prism_link.main(["--ptp", "--state-file", pf_state, "preflight"]), 0)

    def test_rereview_global_flags_props_dbg_reload_teardown_and_dispatch(self) -> None:
        import io
        from contextlib import nullcontext, redirect_stdout
        from unittest import mock
        from tools.research import prism_link
        from tools.research.camlink.transport import SimulatedPtpWire

        real_cls = prism_link.PtpLinkSession
        with tempfile.TemporaryDirectory() as td:
            st_file = str(Path(td) / "state.json")
            fake_wire = SimulatedPtpWire()
            fake_wire.stock_props_blob = struct.pack("<II", 0, 0)
            fake_wire.files["/proc/meminfo"] = b"MemTotal: 524288 kB\nMemFree: 120000 kB\n"
            fake_wire.files["/proc/mounts"] = b"tmpfs /tmp_bt tmpfs rw 0 0\n"
            fake_wire.files["/proc/uptime"] = b"123.45 678.90\n"

            # 1. Global flags work both before and after subcommand
            for argv in (
                ["--ptp", "--json", "--state-file", st_file, "doctor"],
                ["doctor", "--ptp", "--json", "--state-file", st_file],
            ):
                buf = io.StringIO()
                with (
                    mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=fake_wire)),
                    mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
                    redirect_stdout(buf),
                ):
                    self.assertEqual(prism_link.main(argv), 0, argv)
                self.assertTrue(json.loads(buf.getvalue())["ok"])

            # 2. props (via SimulatedPtpWire stock_props_blob)
            buf_pr = io.StringIO()
            with (
                mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=fake_wire)),
                mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
                redirect_stdout(buf_pr),
            ):
                self.assertEqual(prism_link.main(["--ptp", "props"]), 0)
            self.assertIsInstance(json.loads(buf_pr.getvalue()), dict)

            # 3. usb-state and dbg-ping (mocked camera_debugger.connect)
            class _FakeDbg:
                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return None

                def ping(self):
                    return {"ok": True}

                def usb_state(self):
                    return {"mode": "msc"}

            for sub_cmd in ("dbg-ping", "usb-state"):
                buf_d = io.StringIO()
                with (
                    mock.patch.object(prism_link, "_ensure_msc_mode", return_value=0x0D29),
                    mock.patch("tools.camera_debugger.connect", return_value=_FakeDbg()),
                    redirect_stdout(buf_d),
                ):
                    self.assertEqual(prism_link.main([sub_cmd, "--json"]), 0, sub_cmd)
                self.assertIsInstance(json.loads(buf_d.getvalue()), dict)

            # 4. read --out saves bytes cleanly
            out_up = Path(td) / "uptime.txt"
            with (
                mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=fake_wire)),
                mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            ):
                self.assertEqual(prism_link.main(["--ptp", "read", "/proc/uptime", "0", "64", "--out", str(out_up)]), 0)
            self.assertEqual(out_up.read_bytes(), b"123.45 678.90\n")

            # 5. get_channel_size() seek-to-tail in logs --tail
            sess_sz = real_cls(wire=fake_wire)
            try:
                self.assertEqual(sess_sz.get_channel_size(prism_link.PL_CH_LOADER_LOG), len(fake_wire.files["/tmp_bt/mods/mod_loader.log"]))
                rec = prism_link._dispatch_session_line(sess_sz, "status")
                self.assertTrue(rec["ok"])
                self.assertEqual(rec["data"]["magic"], "PLNK")
            finally:
                sess_sz.close()

            # 6. reload SubmenuTest.mod enforces denylist
            with (
                mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: real_cls(wire=fake_wire)),
                mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            ):
                with self.assertRaises(ValueError):
                    prism_link.main(["--ptp", "reload", "SubmenuTest.mod"])

            # 7. Crash-resilient teardown when status.json read raises
            td_out = Path(td) / "teardown.json"
            wire_td = SimulatedPtpWire()
            wire_td.files.pop("/tmp_bt/prism/status.json", None)

            class _BrokenSess(real_cls):
                def read_channel(self, chan: int, *, offset: int = 0, max_bytes: int = 2 * 1024 * 1024) -> bytes:
                    if chan == prism_link.PL_CH_STATUS:
                        raise RuntimeError("boom")
                    return super().read_channel(chan, offset=offset, max_bytes=max_bytes)

            with (
                mock.patch.object(prism_link, "PtpLinkSession", lambda pid=None, wire=None: _BrokenSess(wire=wire_td)),
                mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            ):
                self.assertEqual(prism_link.main(["--ptp", "teardown", "--receipt", str(td_out)]), 1)
            td_json = json.loads(td_out.read_text(encoding="utf-8"))
            self.assertIn("error", td_json["pre"])
            self.assertIn("error", td_json["post"])
            self.assertIsNone(td_json["warm_reboot_detected"])

    def test_senser_debugger_on_refused_without_override(self) -> None:
        import contextlib
        import io
        from contextlib import nullcontext
        from unittest import mock
        from tools.research import prism_link

        class _FakeSenser:
            def close(self) -> None:
                pass

        buf = io.StringIO()
        with (
            mock.patch.object(prism_link, "_ensure_msc_mode", return_value=0x0D29),
            mock.patch.object(prism_link, "_open_senser", return_value=_FakeSenser()),
            mock.patch.object(prism_link, "_close_senser_bounded", return_value=True),
            mock.patch.object(prism_link, "_host_lock", return_value=nullcontext()),
            contextlib.redirect_stdout(buf),
        ):
            rc = prism_link.main(["--msc-pid", "0x0D29", "--json", "debugger", "on"])
        self.assertEqual(rc, 2)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "senser_debugger_contention")

    def test_wave3_helpers_phys_peek_chunked_logs_sweep_and_usb_host(self) -> None:
        import contextlib
        import io
        import subprocess
        import sys
        from unittest import mock
        from tools.research import prism_link
        from tools.research.camlink import gates, transport, usb_host

        # 1. Boot state classification
        self.assertEqual(prism_link.classify_boot_state(b"\x00" * 21900, False, b""), "LEGACY_CORE")
        self.assertEqual(prism_link.classify_boot_state(b"\x00" * 34000, True, b""), "POST_MENU_LOADED")
        self.assertEqual(prism_link.classify_boot_state(b"\x00" * 34000, False, b"oril_id 64588400"), "POST_MENU_LOADED")
        self.assertEqual(prism_link.classify_boot_state(b"\x00" * 34000, False, b""), "PRE_MENU_FRESH")

        # 2. props writable & diff + phys-ring decode + liveview burst
        decoded = {
            0x5007: {"enabled": 1, "access": 0},
            0x5001: {"enabled": 1, "access": 0x80},
            0x5005: {"enabled": 0, "access": 0},
        }
        self.assertEqual(list(prism_link.filter_props_writable(decoded).keys()), [0x5007])
        self.assertEqual(
            prism_link.diff_props({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}),
            {"b": {"before": 2, "after": 3}, "c": {"before": None, "after": 4}},
        )
        ring = prism_link.decode_phys_ring(b"SELG" + struct.pack("<III", 1, 2, 3), fmt="selg")
        self.assertEqual(ring["magic"], "SELG")
        self.assertEqual(len(ring["words"]), 4)
        burst = prism_link.analyze_liveview_burst([b"AAA", b"AAA", b"BBB"], elapsed_s=1.0, check_seams=False)
        self.assertEqual((burst["frames"], burst["unique_frames"]), (3, 2))

        # 3. SimulatedPtpWire phys-peek, truncate, and >64 KiB read_file_chunked
        wire = transport.SimulatedPtpWire()
        big_log = b"0123456789ABCDEF" * 5000  # 80,000 B (> 64 KiB)
        wire.files["/tmp_bt/mods/big.log"] = big_log
        with prism_link.PtpLinkSession(wire=wire) as sess:
            got_big, tot_big = sess.read_file_chunked("/tmp_bt/mods/big.log", chunk_size=32768)
            self.assertEqual(tot_big, len(big_log))
            self.assertEqual(got_big, big_log)

            self.assertIn("truncated", sess.truncate_log("/tmp_bt/mods/big.log"))
            self.assertEqual(wire.files["/tmp_bt/mods/big.log"], b"")
            with self.assertRaises(RuntimeError):
                sess.truncate_log("/tmp_bt/mods/evil.mod")

            raw_p = sess.phys_peek(0x10000000, 8, width=4)
            self.assertEqual(len(raw_p), 8)

            # _dispatch_session_line parity
            r_sl = prism_link._dispatch_session_line(sess, "sleep 0.0")
            self.assertTrue(r_sl["ok"])
            r_lv = prism_link._dispatch_session_line(sess, "liveview")
            self.assertTrue(r_lv["ok"])

            # run_sweep_plan checkpoint receipts + rollback
            with tempfile.TemporaryDirectory() as td:
                rep = prism_link.run_sweep_plan(
                    sess,
                    {"steps": [{"label": "s0", "cmd": "hud corner"}, {"label": "s1", "cmd": "sleep 0.0"}]},
                    out_dir=Path(td),
                )
                self.assertTrue(rep["ok"])
                self.assertTrue((Path(td) / "00_s0.json").is_file())
                self.assertTrue((Path(td) / "sweep_summary.json").is_file())
                self.assertEqual(wire.hud_mode, 0)  # rolled back

        # 4. --ptp phys-peek does NOT silently switch to MSC
        ens_msc = mock.Mock()
        real_ptp_cls = prism_link.PtpLinkSession
        buf = io.StringIO()
        with (
            mock.patch.object(prism_link, "_ensure_msc_mode", ens_msc),
            mock.patch.object(prism_link, "PtpLinkSession", side_effect=lambda **_kw: real_ptp_cls(wire=transport.SimulatedPtpWire())),
            mock.patch.object(prism_link, "check_phys_peek_policy", return_value=(True, "AUTO", "ok")),
            contextlib.redirect_stdout(buf),
        ):
            rc = prism_link.main(["--ptp", "--json", "phys-peek", "0x10000000", "8", "--width", "4"])
        self.assertEqual(rc, 0)
        ens_msc.assert_not_called()
        self.assertEqual(json.loads(buf.getvalue())["transport"], "ptp")

        # 5. gates.check_tmp_free_kb (256 KiB default reserve + 4 KiB tmpfs rounding) + usb_host
        with self.assertRaises(RuntimeError):
            gates.check_tmp_free_kb(64, 30000, reserve_kb=96)
        gates.check_tmp_free_kb(512, 30000, reserve_kb=96)
        with self.assertRaises(RuntimeError):
            gates.check_tmp_free_kb(287, 30000)  # 32 KiB (4K-rounded) + 256 KiB = 288 KiB
        gates.check_tmp_free_kb(288, 30000)
        gates.check_tmp_free_kb(256, 0)
        self.assertTrue(usb_host.is_usb_permission_error(OSError(13, "Access denied")))
        self.assertFalse(usb_host.is_usb_permission_error(OSError(5, "Input/output error")))

        if sys.platform == "darwin":
            def fake_run(cmd, **_kw):
                if cmd[:3] == ["diskutil", "list", "external"]:
                    return subprocess.CompletedProcess(cmd, 0, "/dev/disk9 (external, physical):\n   1: PMHOME\n", "")
                if cmd[:3] == ["diskutil", "unmountDisk", "/dev/disk9"]:
                    return subprocess.CompletedProcess(cmd, 1, "", "dissented by PID 423 (loginwindow)")
                if cmd[:4] == ["diskutil", "unmountDisk", "force", "/dev/disk9"]:
                    return subprocess.CompletedProcess(cmd, 0, "Forced unmount successful", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.object(usb_host.subprocess, "run", side_effect=fake_run):
                self.assertEqual(usb_host.unmount_sony_disks_macos(retries=0), ["/dev/disk9"])

            def fake_mount(cmd, **_kw):
                if cmd[:3] == ["diskutil", "list", "external"]:
                    return subprocess.CompletedProcess(cmd, 0, "/dev/disk4 (external, physical):\n   1: Untitled\n", "")
                if cmd[:2] == ["diskutil", "info"]:
                    return subprocess.CompletedProcess(cmd, 0, "Device / Media Name: Sony ILCE-7C Media\n", "")
                if cmd[:3] == ["diskutil", "mountDisk", "/dev/disk4"]:
                    return subprocess.CompletedProcess(cmd, 0, "Volume(s) mounted successfully", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch.object(usb_host.subprocess, "run", side_effect=fake_mount):
                self.assertEqual(usb_host.mount_sony_disks_macos(retries=0), ["/dev/disk4"])

    def test_key_seq_and_wait_reboot_helpers(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # 1. parse_key_seq valid + invalid specs
        self.assertEqual(
            prism_link.parse_key_seq("menu, right:2, wait:0.5, enter"),
            [("menu", 1, 0.0), ("right", 2, 0.0), ("wait", 1, 0.5), ("enter", 1, 0.0)],
        )
        with self.assertRaises(ValueError):
            prism_link.parse_key_seq("")
        with self.assertRaises(ValueError):
            prism_link.parse_key_seq("bogus_key")
        with self.assertRaises(ValueError):
            prism_link.parse_key_seq("right:0")

        # 2. key-seq CLI executes all steps in one PTP session
        pressed: list[tuple[str, int]] = []

        class FakeKeyPtp:
            def __init__(self, pid=None, wire=None):
                pass
            def close(self):
                pass
            def press_key(self, name, count=1, delay_s=0.15):
                pressed.append((name, count))
                return prism_link.PTP_RC_OK

        buf = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", FakeKeyPtp),
            mock.patch.object(prism_link.time, "sleep", lambda _s: None),
            contextlib.redirect_stdout(buf),
        ):
            rc = prism_link.main(["--ptp", "--json", "key-seq", "menu,right:2,wait:0.1,enter"])
        self.assertEqual(rc, 0)
        self.assertEqual(pressed, [("menu", 1), ("right", 2), ("enter", 1)])
        self.assertTrue(json.loads(buf.getvalue())["ok"])

        # 3. wait_for_usb_reconnect handles disconnect -> reconnect -> status probe
        seq = iter([
            ("ptp", 0x0D2B),
            (None, None),
            (None, None),
            ("ptp", 0x0D2B),
        ])
        now = [0.0]

        def fake_clock() -> float:
            return now[0]

        def fake_sleep(s: float) -> None:
            now[0] += s

        res = prism_link.wait_for_usb_reconnect(
            mode="ptp",
            expect_disconnect=True,
            timeout_s=10.0,
            poll_s=0.5,
            probe_status=True,
            detect_fn=lambda: next(seq),
            probe_status_fn=lambda pid: {"pid": 162, "uptime_ms": 12000, "mod_count": 14},
            sleep_fn=fake_sleep,
            clock_fn=fake_clock,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "ptp")
        self.assertEqual(res["pid"], "0x0d2b")
        self.assertTrue(res["disconnected"])
        self.assertEqual(res["status"]["uptime_ms"], 12000)

        # 4. wait_for_usb_reconnect timeout when disconnect never occurs
        now_t = [0.0]
        res_to = prism_link.wait_for_usb_reconnect(
            mode="ptp",
            expect_disconnect=True,
            timeout_s=1.0,
            poll_s=0.5,
            detect_fn=lambda: ("ptp", 0x0D2B),
            sleep_fn=lambda s: now_t.__setitem__(0, now_t[0] + s),
            clock_fn=lambda: now_t[0],
        )
        self.assertFalse(res_to["ok"])
        self.assertEqual(res_to["error"], "disconnect_timeout")

    def test_stage_pre_senser_core_check_and_msc_reload_deferral(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # 1. Missing core.bin fails BEFORE opening Senser (never drops camera into 054C:0336)
        open_senser = mock.Mock()
        with (
            mock.patch.object(prism_link, "_detect_sony_usb", return_value=("msc", 0x0D29)),
            mock.patch.object(prism_link, "_open_senser", open_senser),
        ):
            rc = prism_link.main(["stage", "--core", "/nonexistent/core.bin", "--no-auto-usb-switch"])
        self.assertEqual(rc, 2)
        open_senser.assert_not_called()

        # 2. Warm MSC stage with reload_timeout_stale defers reload until after PC Remote hop
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            core_p = td_p / "core.bin"
            mod_p = td_p / "PrismLink.mod"
            core_p.write_bytes(b"BUS1" + b"\x00" * 60)
            from src.a6400.mod_manager.smod import SMOD_MAGIC, fnv1a_32

            code = b"\x70\x47\x00\x00\x00\x00\x00\x00"
            hdr = struct.pack(
                "<III32s6I",
                SMOD_MAGIC, 2, 0, b"PrismLink".ljust(32, b"\x00"),
                len(code), fnv1a_32(code), 0, 0, 0, 0,
            )
            mod_p.write_bytes(hdr + code)

            files = {
                prism_link.PL_STATUS: json.dumps({"pid": 162, "uptime_ms": 5000, "bus_caps": 127}).encode(),
                "/tmp_bt/mlv2/core.bin": core_p.read_bytes(),
                "/tmp_bt/mods/PrismLink.mod": b"old_mod_bytes",
            }
            senser_cmds: list[str] = []

            class FakeSenserMsc:
                def j_write(self, path: str, data: bytes) -> None:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    files[norm] = bytes(data)
                    if norm == prism_link.PL_CMD:
                        txt = bytes(data).decode("utf-8", errors="replace")
                        senser_cmds.append(txt.strip())
                        seq_tok = txt.splitlines()[0].split()[0].lstrip("@")
                        files[prism_link.PL_RESULTS] = f"{seq_tok} OK\n".encode()

                def j_read(self, path: str) -> tuple[int, bytes]:
                    norm = path.replace("/tmp/jiritsu/../../", "/")
                    return (0, files[norm]) if norm in files else (0x10000006, b"")

                def j_delete(self, path: str) -> int:
                    files.pop(path.replace("/tmp/jiritsu/../../", "/"), None)
                    return 0

                def close(self) -> None:
                    pass

            ptp_ui_cmds: list[str] = []

            class FakePtpHop:
                def __init__(self, pid=None, wire=None):
                    pass
                def close(self):
                    pass
                def cmd(self, lines, wait_s=1.0):
                    return "1 OK\n"
                def ui_cmd(self, line, auto_menu=True, wait_s=1.0):
                    ptp_ui_cmds.append(line)
                    return "2 OK\n"
                def read_channel(self, chan):
                    return json.dumps({"pid": 162, "uptime_ms": 6000, "bus_caps": 127}).encode()

            with (
                mock.patch.object(prism_link, "_detect_sony_usb", return_value=("msc", 0x0D29)),
                mock.patch.object(prism_link, "_open_senser", return_value=FakeSenserMsc()),
                mock.patch.object(prism_link, "_poll_reload_result_senser", return_value=(False, "reload_timeout_stale (reload_scan 00000001)")),
                mock.patch.object(prism_link, "_wait_for_usb_mode", return_value=0x0D2B),
                mock.patch.object(prism_link, "PtpLinkSession", FakePtpHop),
                mock.patch.object(prism_link, "check_core_gate", lambda *_a, **_kw: None),
                mock.patch.object(prism_link, "check_warm_reboot", return_value=False),
            ):
                rc2 = prism_link.main([
                    "stage", "--core", str(core_p), "--mod", str(mod_p),
                    "--no-stage-debugger", "--no-auto-usb-switch",
                ])
            self.assertEqual(rc2, 0)
            self.assertTrue(any("usb pcremote apply" in c for c in senser_cmds))
            self.assertEqual(ptp_ui_cmds, ["reload PrismLink.mod"])

    def test_menu_goto_and_detect_sony_menu_state(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        def _make_menu_rgba(tab: int, page: int, total_pages: int, row: int | None) -> bytes:
            buf = bytearray(640 * 480 * 4)
            # Dark menu header at (30, 90)
            o_hdr = (90 * 640 + 30) * 4
            buf[o_hdr : o_hdr + 4] = bytes([10, 10, 10, 255])
            # Active tab highlight patch
            tab_xs = (45, 137, 228, 320, 411, 502, 594)
            tx = tab_xs[tab]
            for y in range(6, 18):
                for x in range(tx - 15, tx + 15):
                    o = (y * 640 + x) * 4
                    buf[o : o + 4] = bytes([110, 95, 85, 255])
            # Orange row highlight at x=22
            if row is not None:
                y0 = 127 + row * 50
                for y in range(y0, y0 + 30):
                    o = (y * 640 + 22) * 4
                    buf[o : o + 4] = bytes([200, 80, 10, 255])
            # Page indicator dots at y=450
            start_x = 320 - (total_pages * 18) // 2
            for p_i in range(1, total_pages + 1):
                x0 = start_x + (p_i - 1) * 18
                col = bytes([220, 90, 10, 255]) if p_i == page else bytes([120, 120, 120, 255])
                for x in range(x0, x0 + 10):
                    o = (450 * 640 + x) * 4
                    buf[o : o + 4] = col
            return bytes(buf)

        # 1. Verify classifier on Setup2 row 3, Playback2 row 0, MODS, and LiveView
        st_s2 = prism_link.detect_sony_menu_state(_make_menu_rgba(4, 2, 7, 3))
        self.assertEqual((st_s2["in_menu"], st_s2["tab_name"], st_s2["page"], st_s2["total_pages"], st_s2["row"]), (True, "setup", 2, 7, 3))
        st_pb = prism_link.detect_sony_menu_state(_make_menu_rgba(3, 2, 3, 0))
        self.assertEqual((st_pb["in_menu"], st_pb["tab_name"], st_pb["page"], st_pb["row"]), (True, "playback", 2, 0))
        st_mods = prism_link.detect_sony_menu_state(_make_menu_rgba(6, 1, 1, 0), on_mods_tab=1)
        self.assertEqual((st_mods["in_menu"], st_mods["tab_name"]), (True, "mods"))
        st_lv = prism_link.detect_sony_menu_state(bytes(640 * 480 * 4))
        self.assertFalse(st_lv["in_menu"])

        # 2. Verify PtpLinkSession.menu_goto homes from MODS -> Setup2 row 3 cleanly
        sess = object.__new__(prism_link.PtpLinkSession)
        nav_state = {"in_menu": False, "tab": 6, "page": 1, "total_pages": 1, "row": 0}
        keys_sent: list[str] = []

        def fake_status() -> dict[str, int]:
            return {"on_mods_tab": 1 if (nav_state["in_menu"] and nav_state["tab"] == 6) else 0}

        def fake_shot(wait_s: float = 2.0) -> bytes:
            if not nav_state["in_menu"]:
                return bytes(640 * 480 * 4)
            return _make_menu_rgba(nav_state["tab"], nav_state["page"], nav_state["total_pages"], nav_state["row"])

        def fake_press(name: str, count: int = 1, delay_s: float = 0.15) -> int:
            keys_sent.append(name)
            if name == "menu":
                nav_state["in_menu"] = not nav_state["in_menu"]
            elif name == "left":
                nav_state["tab"] = (nav_state["tab"] - 1) % 7
                nav_state["total_pages"] = 7 if nav_state["tab"] == 4 else 1
                nav_state["page"] = 1
                nav_state["row"] = 0
            elif name == "right":
                if nav_state["page"] < nav_state["total_pages"]:
                    nav_state["page"] += 1
                else:
                    nav_state["tab"] = (nav_state["tab"] + 1) % 7
                    nav_state["page"] = 1
            elif name == "down":
                nav_state["row"] = min(5, nav_state["row"] + 1)
            elif name == "up":
                nav_state["row"] = max(0, nav_state["row"] - 1)
            return prism_link.PTP_RC_OK

        sess.get_status = fake_status  # type: ignore[method-assign]
        sess.capture_shot_buf = fake_shot  # type: ignore[method-assign]
        sess.press_key = fake_press  # type: ignore[method-assign]

        with mock.patch.object(prism_link.time, "sleep", lambda _s: None):
            final = sess.menu_goto("setup", 2, row=3, delay_s=0.0)
        self.assertEqual((final["tab_name"], final["page"], final["row"]), ("setup", 2, 3))
        # Shortest wrap from MODS (6) -> Setup (4) is left x2, then right to page 2, then down x3
        self.assertEqual(keys_sent, ["menu", "left", "left", "right", "down", "down", "down"])

        # 3. ntsc-pal-swap succeeds on USB reconnect even when SD MLV2 awaits 1 MENU press
        class FakeSwapPtp:
            def __init__(self, pid=None, wire=None):
                pass
            def close(self):
                pass
            def _find_filmsim_mod_idx(self):
                return None
            def menu_goto(self, tab, page, row=None, delay_s=0.3):
                return {"in_menu": True, "tab": 4, "tab_name": "setup", "page": 2, "total_pages": 7, "row": 3}
            def press_key(self, name, count=1, delay_s=0.15):
                return prism_link.PTP_RC_OK
            def capture_shot_buf(self, wait_s=2.0):
                # Modal dialog (not Setup2)
                return bytes(640 * 480 * 4)

        wr_calls = iter([
            {"ok": True, "kind": "ptp", "pid": "0x0d2b", "disconnected": True, "elapsed_s": 11.2},
            {"ok": False, "kind": "ptp", "pid": "0x0d2b", "error": "status_probe_timeout"},
        ])
        buf_np = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", FakeSwapPtp),
            mock.patch.object(prism_link, "wait_for_usb_reconnect", side_effect=lambda **_kw: next(wr_calls)),
            mock.patch.object(prism_link.time, "sleep", lambda _s: None),
            contextlib.redirect_stdout(buf_np),
        ):
            rc_np = prism_link.main(["--ptp", "--json", "ntsc-pal-swap"])
        self.assertEqual(rc_np, 0)
        parsed_np = json.loads(buf_np.getvalue())
        self.assertTrue(parsed_np["ok"])
        self.assertFalse(parsed_np["prism_ready"])
        self.assertEqual(parsed_np["note"], "usb_reconnected_awaiting_menu")

    def test_ptp_client_tier0_retry_and_port_reset_gate(self) -> None:
        import sys
        from types import ModuleType
        from unittest import mock
        from tools.research import ptp_liveview_client as plc

        ops: list[str] = []
        state = {"open_fails": 1}

        class _FakeUdev:
            def ctrl_transfer(self, *args, **kwargs):
                ops.append(f"ctrl:{args[1]:#x}")

            def clear_halt(self, ep):
                ops.append(f"clear:{ep:#x}")

            def reset(self):
                ops.append("usb_reset")

            def read(self, ep, size, timeout=5):
                raise RuntimeError("empty")

            def get_active_configuration(self):
                return []

        class _FakeMtpDriver:
            epIn = {}
            epOut = {}

            def __init__(self, _backend):
                pass

            def sendCommand(self, op, params):
                ops.append(f"cmd:{op:#x}")
                if op == plc.PTP_OC_OpenSession and state["open_fails"] > 0:
                    state["open_fails"] -= 1
                    raise RuntimeError("transient OpenSession stall")
                return plc.PTP_RC_OK

            def sendReadCommand(self, op, params):
                ops.append(f"read:{op:#x}")
                return plc.PTP_RC_OK, b""

        fake_usb_core = ModuleType("usb.core")
        fake_usb_util = ModuleType("usb.util")
        fake_usb_util.dispose_resources = lambda _d: ops.append("dispose")  # type: ignore[attr-defined]
        fake_usb_util.claim_interface = lambda _d, _i: None  # type: ignore[attr-defined]
        fake_usb = ModuleType("usb")
        fake_usb.core = fake_usb_core  # type: ignore[attr-defined]
        fake_usb.util = fake_usb_util  # type: ignore[attr-defined]

        fake_pmca_gen = ModuleType("pmca.usb.driver.generic")
        fake_pmca_gen.MtpDriver = _FakeMtpDriver  # type: ignore[attr-defined]
        fake_pmca_libusb = ModuleType("pmca.usb.driver.generic.libusb")
        fake_pmca_libusb.UsbBackend = lambda dev: dev  # type: ignore[attr-defined]
        fake_tools_bundle = ModuleType("src.a6400.mod_manager.tools_bundle")
        fake_tools_bundle.configure_libusb_backend = lambda: None  # type: ignore[attr-defined]
        fake_usb_host = ModuleType("tools.research.camlink.usb_host")
        fake_usb_host.reclaim_macos_ptp = lambda: None  # type: ignore[attr-defined]

        fake_dev = _FakeUdev()
        mod_map = {
            "usb": fake_usb,
            "usb.core": fake_usb_core,
            "usb.util": fake_usb_util,
            "pmca.usb.driver.generic": fake_pmca_gen,
            "pmca.usb.driver.generic.libusb": fake_pmca_libusb,
            "src.a6400.mod_manager.tools_bundle": fake_tools_bundle,
            "tools.research.camlink.usb_host": fake_usb_host,
        }
        with (
            mock.patch.dict(sys.modules, mod_map),
            mock.patch.object(plc, "_find_libusb_pc_remote_devices", return_value=[fake_dev]),
            mock.patch.object(plc, "_detach_linux_kernel_driver", lambda _d: None),
            mock.patch.object(plc.time, "sleep", lambda _s: None),
        ):
            # (a) Single transient OpenSession error recovers via Tier-0 drain+retry (no 0x66, no usb_reset)
            cli = plc.SonyLibusbPTPLiveView(pid=0x0D2B)
            cli.connect(allow_port_reset=False)
            self.assertNotIn("ctrl:0x66", ops)
            self.assertNotIn("usb_reset", ops)
            cli.ep_intr = 0x83
            ops.clear()
            with mock.patch.object(cli, "drain_events", side_effect=lambda: (ops.append("drain_close"), 0)[1]):
                cli.close()
            self.assertEqual(ops[:2], ["drain_close", "cmd:0x1003"])

            # (b) allow_port_reset=False never calls udev.reset() even when Tier-1 fails
            ops.clear()
            state["open_fails"] = 99
            cli2 = plc.SonyLibusbPTPLiveView(pid=0x0D2B)
            with self.assertRaises(RuntimeError):
                cli2.connect(allow_port_reset=False)
            self.assertIn("ctrl:0x66", ops)
            self.assertNotIn("usb_reset", ops)

    def test_ptp_open_cooldown_and_default_no_port_reset(self) -> None:
        from unittest import mock
        from tools.research import filmsim_auto_eval as fse
        from tools.research import prism_link

        with tempfile.TemporaryDirectory() as td:
            cd_path = Path(td) / ".ptp_last_close"
            sleeps: list[float] = []
            reopen_kwargs: list[dict] = []

            def _fake_reopen(_old, **kw):
                reopen_kwargs.append(kw)
                return object(), None

            # Recent close triggers bounded cooldown sleep; stale close skips sleep.
            prism_link._record_ptp_close_ts(path=cd_path, now=100.0)
            with (
                mock.patch.object(prism_link.time, "time", return_value=100.15),
                mock.patch.object(prism_link.time, "sleep", side_effect=lambda s: sleeps.append(s)),
            ):
                rem = prism_link._wait_ptp_cooldown(cooldown_s=0.50, path=cd_path)
            self.assertAlmostEqual(rem, 0.35, places=3)
            self.assertEqual(len(sleeps), 1)

            sleeps.clear()
            with (
                mock.patch.object(prism_link.time, "time", return_value=102.0),
                mock.patch.object(prism_link.time, "sleep", side_effect=lambda s: sleeps.append(s)),
            ):
                self.assertEqual(prism_link._wait_ptp_cooldown(cooldown_s=0.50, path=cd_path), 0.0)
            self.assertEqual(sleeps, [])

            # _ptp_open_with_reclaim forwards allow_port_reset=False by default, True when env=1
            with (
                mock.patch.object(fse, "_reopen_ptp_no_close", side_effect=_fake_reopen),
                mock.patch.object(prism_link, "_wait_ptp_cooldown", return_value=0.0),
                mock.patch.object(prism_link, "_reclaim_macos_ptp", lambda: None),
                mock.patch.dict(prism_link.os.environ, {}, clear=False),
            ):
                prism_link.os.environ.pop("PRISM_PTP_ALLOW_PORT_RESET", None)
                prism_link._ptp_open_with_reclaim(pid=0x0D2B)
                prism_link.os.environ["PRISM_PTP_ALLOW_PORT_RESET"] = "1"
                prism_link._ptp_open_with_reclaim(pid=0x0D2B)
            self.assertEqual(reopen_kwargs[0]["allow_port_reset"], False)
            self.assertEqual(reopen_kwargs[1]["allow_port_reset"], True)

    def test_phase2_cli_klog_tmonitor_uiping_bootid_and_threads(self) -> None:
        import sys
        from unittest import mock
        from tools import camera_debugger
        from tools.research import prism_link

        # 1. check_warm_reboot tracks boot_id (same boot_id + monotonic uptime -> False; mismatch -> True)
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            self.assertFalse(prism_link.check_warm_reboot(
                {"body": "a7c_203", "pid": 162, "uptime_ms": 10000, "boot_id": "boot-aaa"}, sf
            ))
            self.assertFalse(prism_link.check_warm_reboot(
                {"body": "a7c_203", "pid": 162, "uptime_ms": 15000, "boot_id": "boot-aaa"}, sf
            ))
            self.assertTrue(prism_link.check_warm_reboot(
                {"body": "a7c_203", "pid": 162, "uptime_ms": 20000, "boot_id": "boot-bbb"}, sf
            ))

        # 2. _run_health_check prefers st["mem_avail_kb"] and surfaces Phase 2 fields
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            buf = io.StringIO()
            st = {
                "body": "a7c_203", "pid": 162, "uptime_ms": 5000, "bus_caps": 127,
                "boot_id": "boot-aaa", "mem_avail_kb": 42000,
                "ui_hb_seq": 7, "helper_hb_seq": 9, "suspending": False, "last_cmd": "status",
            }
            with contextlib.redirect_stdout(buf):
                rc = prism_link._run_health_check(
                    transport="ptp", st=st, mem_txt="MemFree: 100 kB\n",
                    mounts_txt="tmpfs /tmp_bt tmpfs rw 0 0\n",
                    state_file=sf, json_mode=True, quiet=True,
                    watchd_status="state=ok", freeze_report_present=True,
                )
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["avail_kib"], 42000)
            self.assertEqual(out["boot_id"], "boot-aaa")
            self.assertEqual(out["ui_hb_seq"], 7)
            self.assertEqual(out["watchd_status"], "state=ok")
            self.assertTrue(out["freeze_report_present"])

        # 3. _chunked_read_proc and _scan_klog_flags
        data_src = b"line1\nWARMBOOT start\nOops: bad\nline4\n" * 2000
        def _fake_read(_path: str, off: int, want: int) -> bytes:
            return data_src[off : off + want]
        got = prism_link._chunked_read_proc(_fake_read, "/proc/klog", chunk_size=16384)
        self.assertEqual(got, data_src)
        flags = prism_link._scan_klog_flags(got.decode())
        self.assertIn("WARMBOOT", flags)
        self.assertIn("Oops", flags)

        # 4. camera_debugger.py threads --wchan (arg1=1) and --stuck (arg1=2)
        seen_reqs: list[tuple[int, int, int]] = []
        class _FakeDbg:
            def __enter__(self): return self
            def __exit__(self, *_a): pass
            def request(self, op, arg0=0, arg1=0):
                seen_reqs.append((op, arg0, arg1))
                return {"payload": b"162 S 12 im.elf wchan0\n", "flags": 0}

        for argv, expect_arg1 in (
            (["camera_debugger.py", "threads", "162"], 0),
            (["camera_debugger.py", "threads", "162", "--wchan"], 1),
            (["camera_debugger.py", "threads", "162", "--stuck"], 2),
        ):
            with (
                mock.patch.object(camera_debugger, "connect", return_value=_FakeDbg()),
                mock.patch.object(sys, "argv", argv),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                camera_debugger.main()
            self.assertEqual(seen_reqs[-1], (camera_debugger.OP_THREADS, 162, expect_arg1))

    def test_watchd_cli_and_uppercase_mod_validation(self) -> None:
        from unittest import mock
        from src.a6400.mod_manager.smod import SmodError, validate_mod_filename
        from tools import camera_debugger
        from tools.research import prism_link

        # 1. Case-insensitive .mod / .MOD filename validation
        self.assertEqual(validate_mod_filename("PRISMLNK.MOD"), "PRISMLNK.MOD")
        self.assertEqual(validate_mod_filename("PrismLink.mod"), "PrismLink.mod")
        with self.assertRaises(SmodError):
            validate_mod_filename("PRISMLNK.Mod")
        with self.assertRaises(SmodError):
            validate_mod_filename("../PRISMLNK.MOD")

        # 2. _parse_hb_bin decodes 32 B PlHeartbeat
        hb_raw = struct.pack("<8I", prism_link.PL_HB_MAGIC, 1, 162, 404, 774, 11, 320, 5)
        hb = prism_link._parse_hb_bin(hb_raw)
        self.assertEqual((hb["pid"], hb["ui_tid"], hb["ui_hb_seq"], hb["helper_hb_seq"]), (162, 404, 11, 320))
        self.assertTrue(hb["ml_ctrl_en"])
        self.assertFalse(hb["suspending"])
        self.assertTrue(hb["live_view"])
        self.assertIsNone(prism_link._parse_hb_bin(b"short"))

        # 3. watchd start / stop via mocked camera_debugger
        exec_cmds: list[str] = []
        pushed: list[tuple[str, int]] = []

        class _FakeDbgW:
            def __enter__(self): return self
            def __exit__(self, *_a): pass
            def push(self, remote, data):
                pushed.append((remote, len(data)))
            def request(self, op, payload=b""):
                txt = payload.decode("ascii")
                exec_cmds.append(txt)
                out = b"PID=923\nSTATUS=state=ok\n" if "prism_watchd.elf" in txt else b"STOPPED\n"
                return {"status": 0, "payload": out}

        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "prism_watchd.elf"
            fake_bin.write_bytes(b"\x7fELF" + b"\x00" * 60)
            buf = io.StringIO()
            with (
                mock.patch.object(camera_debugger, "connect", return_value=_FakeDbgW()),
                contextlib.redirect_stdout(buf),
            ):
                rc_start = prism_link.main([
                    "--no-auto-usb-switch", "--json", "watchd", "start",
                    "--thresh", "20", "--bin", str(fake_bin), "--sysrq",
                ])
            self.assertEqual(rc_start, 0)
            self.assertEqual(pushed, [("/tmp_bt/prism_watchd.elf", 64)])
            self.assertIn("watchd.sysrq", exec_cmds[-1])
            self.assertIn("/tmp_bt/prism_watchd.elf 20", exec_cmds[-1])
            self.assertTrue(json.loads(buf.getvalue())["ok"])

            buf2 = io.StringIO()
            with (
                mock.patch.object(camera_debugger, "connect", return_value=_FakeDbgW()),
                contextlib.redirect_stdout(buf2),
            ):
                rc_stop = prism_link.main(["--no-auto-usb-switch", "--json", "watchd", "stop"])
            self.assertEqual(rc_stop, 0)
            self.assertTrue(json.loads(buf2.getvalue())["ok"])

            # Invalid threshold returns exit 2
            rc_bad = prism_link.main(["--no-auto-usb-switch", "watchd", "start", "--thresh", "2"])
            self.assertEqual(rc_bad, 2)

        # 4. watchd status & report over SimulatedPtpWire
        from tools.research.camlink import transport
        wire = transport.SimulatedPtpWire()
        wire.files["/tmp_bt/prism/watchd.pid"] = b"923\n"
        wire.files["/tmp_bt/prism/watchd.status"] = b"pid=923 im_pid=162 state=ok dumps=0\n"
        wire.files["/tmp_bt/prism/hb.bin"] = hb_raw
        wire.files["/tmp_bt/prism/freeze_report.txt"] = b"PRISM_FREEZE_REPORT v1\nreason=ui_stall\n"
        real_ptp_cls = prism_link.PtpLinkSession
        buf3 = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", side_effect=lambda **_kw: real_ptp_cls(wire=wire)),
            contextlib.redirect_stdout(buf3),
        ):
            rc_st = prism_link.main(["--ptp", "--json", "watchd", "status"])
        self.assertEqual(rc_st, 0)
        st_out = json.loads(buf3.getvalue())
        self.assertTrue(st_out["running"])
        self.assertEqual(st_out["watchd_pid"], 923)
        self.assertEqual(st_out["heartbeat"]["ui_hb_seq"], 11)
        self.assertTrue(st_out["freeze_report_present"])

        buf4 = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", side_effect=lambda **_kw: real_ptp_cls(wire=wire)),
            contextlib.redirect_stdout(buf4),
        ):
            rc_rep = prism_link.main(["--ptp", "--json", "watchd", "report"])
        self.assertEqual(rc_rep, 0)
        self.assertIn("PRISM_FREEZE_REPORT v1", json.loads(buf4.getvalue())["text"])

    def test_slice1_slice2_klog_split_crash_bundle_watchd_sd_and_trace(self) -> None:
        from unittest import mock
        from tools import camera_debugger
        from tools.research import prism_link
        from tools.research.camlink import transport

        # 1. Multi-boot klog segmentation & --prev-boot
        klog_multi = (
            "[    0.017174] WARMBOOT\n"
            "[    0.017356] klog: initialize logging buffer\n"
            "[    2.400000] external abort on non-linefetch (0x008)\n"
            "[    2.400100] pc : [<0400c120>] lr : [<0400c080>]\n"
            "[    2.400200] Entering exception monitor.\n"
            "[    0.017174] WARMBOOT\n"
            "[    0.017356] klog: keep logging buffer\n"
            "[    1.000000] healthy boot\n"
        )
        boots = prism_link._segment_klog_boots(klog_multi)
        self.assertEqual(len(boots), 2)
        self.assertIn("external abort", boots[0]["flags"])
        self.assertIn("Entering exception monitor", boots[0]["flags"])
        self.assertTrue(boots[0]["initialized_buffer"])
        self.assertTrue(boots[1]["kept_previous_buffer"])
        self.assertNotIn("external abort", boots[1]["flags"])

        buf_kb = io.StringIO()
        with contextlib.redirect_stdout(buf_kb):
            rc_kb = prism_link._emit_proc_dump(
                klog_multi.encode("utf-8"),
                source="/proc/klog",
                scan_flags=True,
                prev_boot=True,
                json_mode=True,
            )
        self.assertEqual(rc_kb, 0)
        kb_obj = json.loads(buf_kb.getvalue())
        self.assertEqual(kb_obj["boot_count"], 2)
        self.assertEqual(kb_obj["selected_boot"], 0)
        self.assertIn("external abort", kb_obj["text"])
        self.assertNotIn("healthy boot", kb_obj["text"])

        # 2. doctor attaches klog_boot_count/prev_boot_flags on warm reboot
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            prism_link.check_warm_reboot({"body": "a7c_203", "pid": 162, "uptime_ms": 1000, "boot_id": "b1"}, sf)
            buf_doc = io.StringIO()
            with contextlib.redirect_stdout(buf_doc):
                prism_link._run_health_check(
                    transport="ptp",
                    st={"body": "a7c_203", "pid": 162, "uptime_ms": 2000, "boot_id": "b2", "mem_avail_kb": 40000},
                    mem_txt="",
                    mounts_txt="tmpfs /tmp_bt tmpfs rw 0 0\n",
                    state_file=sf,
                    json_mode=True,
                    quiet=True,
                    klog_reader_fn=lambda: klog_multi.encode("utf-8"),
                )
            d_obj = json.loads(buf_doc.getvalue())
            self.assertTrue(d_obj["warm_reboot_detected"])
            self.assertEqual(d_obj["klog_boot_count"], 2)
            self.assertIn("external abort", d_obj["prev_boot_flags"])

        # 3. crash-bundle end-to-end over SimulatedPtpWire
        wire = transport.SimulatedPtpWire()
        wire.files["/proc/klog"] = klog_multi.encode("utf-8")
        wire.files["/proc/tmonitor"] = b"[1.0] sched task=im.elf\n"
        wire.files["/proc/osal/uipc"] = b"GMSGQ\n13A 5 0\n13B 0 0\n"
        wire.files["/proc/udm/dmm_log"] = b"S_MSG(0000cd62) test\n"
        wire.files["/proc/udm/dmm_info"] = b"info\n"
        wire.files["/proc/udm/dmm_rule"] = b"rule\n"
        wire.files["/proc/udm/dmm_units"] = b"units\n"
        wire.files["/tmp_bt/mods/mod_loader.log"] = b"mod_on 0f305000\n"
        wire.files["/tmp_bt/prism/freeze_report.txt"] = b"PRISM_FREEZE_REPORT v1\nat 0x0400c200\n"
        wire.files["/tmp_bt/prism/watchd.status"] = b"pid=923 state=stalled\n"
        wire.files["/tmp_bt/prism/hb.bin"] = struct.pack("<8I", 0x42484C50, 1, 162, 404, 774, 11, 20, 5)
        real_ptp_cls = prism_link.PtpLinkSession
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bundle"
            buf_cb = io.StringIO()
            with (
                mock.patch.object(prism_link, "PtpLinkSession", side_effect=lambda **_kw: real_ptp_cls(wire=wire)),
                contextlib.redirect_stdout(buf_cb),
            ):
                rc_cb = prism_link.main(["--ptp", "--json", "crash-bundle", "--out", str(out_dir)])
            self.assertEqual(rc_cb, 0)
            self.assertTrue((out_dir / "summary.json").is_file())
            self.assertTrue((out_dir / "manifest.json").is_file())
            self.assertTrue((out_dir / "hb.json").is_file())
            self.assertTrue((out_dir / "dmm_log.txt").is_file())
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["klog_boot_count"], 2)
            self.assertTrue(summary["freeze_report_present"])
            mapped = {item["va"]: item["map"] for item in summary["symbolicated_addrs"]}
            self.assertEqual(mapped.get("0x0400c120"), "libtestcmd.so+0x120")
            self.assertEqual(mapped.get("0x0400c200"), "libtestcmd.so+0x200")

        # 4. watchd start --sd and watchd stop cleanup
        exec_cmds: list[str] = []

        class _FakeDbgSD:
            def __enter__(self): return self
            def __exit__(self, *_a): pass
            def request(self, _op, payload=b""):
                cmd = payload.decode("utf-8", errors="replace")
                exec_cmds.append(cmd)
                if "kill -TERM" in cmd:
                    return {"status": 0, "payload": b"STOPPED\n"}
                return {"status": 0, "payload": b"PID=999\nSTATUS=state=ok\n"}

        with (
            mock.patch.object(camera_debugger, "connect", return_value=_FakeDbgSD()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc_ws = prism_link.main(["--no-auto-usb-switch", "--json", "watchd", "start", "--sd"])
        self.assertEqual(rc_ws, 0)
        self.assertIn("echo 1 > /tmp_bt/prism/watchd.sd", exec_cmds[-1])
        with (
            mock.patch.object(camera_debugger, "connect", return_value=_FakeDbgSD()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc_wt = prism_link.main(["--no-auto-usb-switch", "--json", "watchd", "stop"])
        self.assertEqual(rc_wt, 0)
        self.assertIn("/tmp_bt/prism/watchd.sd", exec_cmds[-1])
        self.assertIn("/tmp_bt/prism/watchd.lock", exec_cmds[-1])

        # 5. trace flight recorder (normal count + USB disconnect stop_reason)
        with tempfile.TemporaryDirectory() as td:
            tr_path = Path(td) / "trace.jsonl"
            buf_tr = io.StringIO()
            with (
                mock.patch.object(prism_link, "PtpLinkSession", side_effect=lambda **_kw: real_ptp_cls(wire=wire)),
                mock.patch.object(prism_link.time, "sleep", lambda _s: None),
                contextlib.redirect_stdout(buf_tr),
            ):
                rc_tr = prism_link.main([
                    "--ptp", "--json", "trace", "--count", "3", "--interval", "0.1",
                    "--events", "--proc-every", "2", "--out", str(tr_path),
                ])
            self.assertEqual(rc_tr, 0)
            tr_sum = json.loads(buf_tr.getvalue())
            self.assertEqual(tr_sum["samples"], 3)
            self.assertEqual(tr_sum["stop_reason"], "count_reached")
            rows = [json.loads(ln) for ln in tr_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["uipc_nonzero_q"], 1)
            self.assertEqual(rows[0]["dmm_log_tail"], "S_MSG(0000cd62) test")
            self.assertNotIn("uipc_nonzero_q", rows[1])
            self.assertEqual(rows[2]["uipc_nonzero_q"], 1)

        # USB error mid-trace stops cleanly with exit 1 and usb_error reason
        class _FailSess:
            calls = 0
            def get_status(self):
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError("USB disconnected")
                return {"pid": 162, "uptime_ms": 1000, "mem_avail_kb": 50000, "boot_id": "b1"}
        with tempfile.TemporaryDirectory() as td:
            tr2 = Path(td) / "trace2.jsonl"
            buf_tr2 = io.StringIO()
            with contextlib.redirect_stdout(buf_tr2):
                rc_tr2 = prism_link._run_ptp_trace(
                    _FailSess(), interval_s=0.1, count=5, out_path=tr2,
                    proc_every=0, json_mode=True, quiet=True, sleep_fn=lambda _s: None,
                )
            self.assertEqual(rc_tr2, 1)
            s2 = json.loads(buf_tr2.getvalue())
            self.assertEqual(s2["samples"], 1)
            self.assertTrue(s2["stop_reason"].startswith("usb_error:"))

    def test_slice3_flight_parser_cli_and_crash_bundle(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        sample = (
            "0 1000 162 3 0x0 0x1\n"
            "1 1010 404 1 0xf 0x2\n"
            "2 1012 404 2 0xf 0x0\n"
            "3 1020 162 5 0x15010012 0x0\n"
            "4 1025 162 6 0x100 0x0\n"
            "bad line skipped\n"
        )
        entries = prism_link.parse_flight_lines(sample)
        self.assertEqual(len(entries), 5)
        self.assertEqual([e["tag"] for e in entries], ["CMD", "UI_ENTER", "UI_EXIT", "POWER_OFF", "WAKE"])
        self.assertEqual(entries[1]["seq"], 1)
        self.assertEqual(entries[1]["tid"], 404)
        self.assertEqual(entries[3]["a"], "0x15010012")

        # PTP flight flush + --clear
        class _FakePtpFlight:
            def __init__(self, **_kw: Any) -> None:
                self.cmds: list[str] = []
            def __enter__(self) -> "_FakePtpFlight": return self
            def __exit__(self, *_a: Any) -> None: pass
            def close(self) -> None: pass
            def cmd(self, lines: list[str], wait_s: float = 1.0) -> str:
                self.cmds.extend(lines)
                return "1 OK flight 5\n" if lines == ["flight"] else "2 OK flight_cleared\n"
            def read_channel(self, chan: int) -> bytes:
                assert chan == prism_link.PL_CH_FLIGHT
                return sample.encode("utf-8")

        fake_ptp = _FakePtpFlight()
        buf = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", return_value=fake_ptp),
            contextlib.redirect_stdout(buf),
        ):
            rc = prism_link.main(["--ptp", "--json", "flight"])
        self.assertEqual(rc, 0)
        obj = json.loads(buf.getvalue())
        self.assertEqual(obj["count"], 5)
        self.assertEqual(obj["entries"][0]["tag"], "CMD")

        buf_clr = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", return_value=fake_ptp),
            contextlib.redirect_stdout(buf_clr),
        ):
            rc_clr = prism_link.main(["--ptp", "--json", "flight", "--clear"])
        self.assertEqual(rc_clr, 0)
        self.assertTrue(json.loads(buf_clr.getvalue())["ok"])
        self.assertEqual(fake_ptp.cmds, ["flight", "flight clear"])

        # Senser flight flush
        class _FakeSenser:
            def __enter__(self) -> "_FakeSenser": return self
            def __exit__(self, *_a: Any) -> None: pass
        buf_s = io.StringIO()
        with (
            mock.patch.object(prism_link, "_open_senser", return_value=_FakeSenser()),
            mock.patch.object(prism_link, "_senser_cmd", return_value="1 OK flight 5\n"),
            mock.patch.object(prism_link, "_senser_read_bytes", return_value=(0, sample.encode("utf-8"))),
            contextlib.redirect_stdout(buf_s),
        ):
            rc_s = prism_link.main(["--json", "flight"])
        self.assertEqual(rc_s, 0)
        self.assertEqual(json.loads(buf_s.getvalue())["count"], 5)

        # crash-bundle with "flight" advertised in status["cmds"] vs omitted
        with tempfile.TemporaryDirectory() as td:
            out_with = Path(td) / "with_flight"
            called = {"flight": 0}
            def _fl_cb() -> bytes:
                called["flight"] += 1
                return sample.encode("utf-8")
            rc_w = prism_link._collect_and_write_crash_bundle(
                read_bytes_fn=lambda _p: b"",
                get_status_fn=lambda: {"body": "ilce_7c_203", "cmds": ["status", "flight"]},
                get_maps_fn=lambda: b"",
                out_dir=out_with,
                transport="ptp",
                json_mode=False,
                flight_fn=_fl_cb,
            )
            self.assertEqual(rc_w, 0)
            self.assertEqual(called["flight"], 1)
            self.assertTrue((out_with / "flight.txt").is_file())
            sw = json.loads((out_with / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(sw["flight_entries"], 5)
            self.assertIn("flight.txt", sw["files_collected"])

            out_without = Path(td) / "without_flight"
            called2 = {"flight": 0}
            def _fl_cb2() -> bytes:
                called2["flight"] += 1
                return sample.encode("utf-8")
            rc_wo = prism_link._collect_and_write_crash_bundle(
                read_bytes_fn=lambda _p: b"",
                get_status_fn=lambda: {"body": "ilce_7c_203", "cmds": ["status"]},
                get_maps_fn=lambda: b"",
                out_dir=out_without,
                transport="ptp",
                json_mode=False,
                flight_fn=_fl_cb2,
            )
            self.assertEqual(rc_wo, 0)
            self.assertEqual(called2["flight"], 0)
            self.assertFalse((out_without / "flight.txt").exists())
            swo = json.loads((out_without / "summary.json").read_text(encoding="utf-8"))
            self.assertIsNone(swo["flight_entries"])
            self.assertNotIn("flight.txt", swo["files_missing"])

    def test_slice4_crash_guard_cli_and_mod_va_symbolication(self) -> None:
        from unittest import mock
        from tools.research import prism_link

        # 1. parse_mod_loader_log
        ml_log = (
            "fsys_drv 00000042\n"
            "oril_id 64588400\n"
            "mod_on 0d7cb000\n"
            "mod_fnv 96eab55b\n"
            "auto_on 0d7cb000\n"
            "mod_on 05897000\n"
            "mod_fnv 65d1f66b\n"
        )
        parsed = prism_link.parse_mod_loader_log(ml_log)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["base"], 0x0D7CB000)
        self.assertEqual(parsed[0]["fnv_hex"], "96eab55b")
        self.assertEqual(parsed[1]["base"], 0x05897000)
        self.assertEqual(parsed[1]["fnv_hex"], "65d1f66b")

        # 2. crash-guard on|off CLI over PTP & Senser
        class _FakePtpCG:
            def __init__(self, **_kw: Any) -> None:
                self.cmds: list[str] = []
            def __enter__(self) -> "_FakePtpCG": return self
            def __exit__(self, *_a: Any) -> None: pass
            def close(self) -> None: pass
            def cmd(self, lines: list[str], wait_s: float = 1.0) -> str:
                self.cmds.extend(lines)
                return "1 OK cg_on\n" if "on" in lines[0] else "2 OK cg_off\n"

        fake_ptp = _FakePtpCG()
        buf = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", return_value=fake_ptp),
            contextlib.redirect_stdout(buf),
        ):
            self.assertEqual(prism_link.main(["--ptp", "--json", "crash-guard", "on"]), 0)
            self.assertEqual(prism_link.main(["--ptp", "--json", "crash-guard", "off"]), 0)
        self.assertEqual(fake_ptp.cmds, ["crash-guard on", "crash-guard off"])

        class _FakeSenser:
            def __enter__(self) -> "_FakeSenser": return self
            def __exit__(self, *_a: Any) -> None: pass
        with (
            mock.patch.object(prism_link, "_open_senser", return_value=_FakeSenser()),
            mock.patch.object(prism_link, "_senser_cmd", return_value="1 OK cg_on\n") as m_sc,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(prism_link.main(["--json", "crash-guard", "on"]), 0)
        self.assertEqual(m_sc.call_args[0][1], ["crash-guard on"])

        # 3. crash-bundle resolves anonymous rwxp VA inside loaded mod from mod_loader.log + crash.txt
        pl_raw = (PROJECT_ROOT / "mods" / "prism_link" / "PrismLink.mod").read_bytes()
        pl_fnv = struct.unpack_from("<I", pl_raw, 48)[0]
        fake_ml_log = f"mod_on 0d7cb000\nmod_fnv {pl_fnv:08x}\n"
        fake_maps = "0d7cb000-0d7dc000 rwxp 00000000 00:00 0\n"
        fake_crash = (
            "<2>PRISM_CRASH sig=11 tid=404 pc=0xd7cb234 lr=0xd7cb120 "
            "sp=0xbeef0010 cpsr=0x60000030 addr=0xdeadbeef r0=0x1 r1=0x2 r2=0x3 r3=0x4 "
            "self=0xd7cb000 flt=5\n"
        )
        remote = {
            "/tmp_bt/mods/mod_loader.log": fake_ml_log.encode("utf-8"),
            "/tmp_bt/prism/crash.txt": fake_crash.encode("utf-8"),
        }
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "cb_s4"
            rc_cb = prism_link._collect_and_write_crash_bundle(
                read_bytes_fn=lambda p: remote.get(p, b""),
                get_status_fn=lambda: {"body": "ilce_7c_203", "cmds": ["status"]},
                get_maps_fn=lambda: fake_maps.encode("utf-8"),
                out_dir=out_dir,
                transport="ptp",
                json_mode=False,
            )
            self.assertEqual(rc_cb, 0)
            self.assertTrue((out_dir / "crash.txt").is_file())
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["crash_record_present"])
            self.assertEqual(len(summary["loaded_mods"]), 1)
            self.assertEqual(summary["loaded_mods"][0]["name"], "PrismLink.mod")
            resolved = {r["va"]: r["map"] for r in summary["symbolicated_addrs"]}
            self.assertEqual(resolved.get("0x0d7cb234"), f"PrismLink.mod+0x234 (fnv={pl_fnv:08x})")
            self.assertEqual(resolved.get("0x0d7cb120"), f"PrismLink.mod+0x120 (fnv={pl_fnv:08x})")

        # 4. Wrapped 128 KiB klog ring (prior boot's WARMBOOT header overwritten by ring wrap)
        wrapped_klog = (
            "[  690.331837] PRISM_CRASH_WB2 sig=11 tid=986 pc=0x20ed0 lr=0x206b0\n"
            "Entering exception monitor.\n"
            "[    0.757412] WARMBOOT\n"
            "[    0.757500] klog: keep logging buffer\n"
        )
        wboots = prism_link._segment_klog_boots(wrapped_klog)
        self.assertEqual(len(wboots), 2)
        self.assertTrue(wboots[0].get("wrapped_head"))
        self.assertEqual(wboots[0]["offset"], 0)
        self.assertIn("PRISM_CRASH", wboots[0]["flags"])
        self.assertIn("Entering exception monitor", wboots[0]["flags"])
        self.assertEqual(wboots[1]["index"], 1)
        self.assertEqual(wboots[1]["flags"], ["WARMBOOT"])
        self.assertTrue(wboots[1]["kept_previous_buffer"])

    def test_usb_wifi_active_and_dbg_no_msc_guards(self) -> None:
        import io
        from contextlib import redirect_stderr
        from unittest import mock
        from tools.research import prism_link

        # 1. Hints exist for both on-camera guard tokens
        self.assertIn("usb_wifi_active", prism_link.FIRMWARE_ERROR_HINTS)
        self.assertIn("dbg_no_msc", prism_link.FIRMWARE_ERROR_HINTS)

        # 2. On-camera binary embeds both guard tokens
        mod_bytes = (PROJECT_ROOT / "mods/ilce_7c_203/PrismLink.mod").read_bytes()
        self.assertIn(b"usb_wifi_active", mod_bytes)
        self.assertIn(b"dbg_no_msc", mod_bytes)

        # 3. Host-side usb msc --apply refuses when WiFiSync is ON (unless --force)
        class _FakePtpWifi:
            def __init__(self, pid=None, wire=None) -> None:
                self.cmds: list[str] = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ui_cmd(self, line: str, auto_menu: bool = False, wait_s: float = 1.0, silent_wait_s: float = 0.6) -> str:
                return "1 OK mods"

            def read_channel(self, ch: int) -> bytes:
                assert ch == prism_link.PL_CH_MODS
                return json.dumps({"mods": [{"idx": 15, "name": "WiFiSync", "on": True}]}).encode("utf-8")

            def cmd(self, lines: list[str], wait_s: float = 1.5) -> str:
                self.cmds.append(lines[0])
                return "1 OK usb_apply_started"

            def close(self) -> None:
                pass

        fake = _FakePtpWifi()
        err = io.StringIO()
        with (
            mock.patch.object(prism_link, "PtpLinkSession", return_value=fake),
            redirect_stderr(err),
        ):
            rc = prism_link.main(["--ptp", "usb", "msc", "--apply"])
        self.assertEqual(rc, 1)
        self.assertEqual(fake.cmds, [])
        self.assertIn("WiFiSync is ON", err.getvalue())


class TestRecordMovieClip(unittest.TestCase):
    def _make_fake_sess(self, d21d_seq: list[int | None]):
        idx = {"i": 0}
        writes: list[tuple[int, int]] = []
        sleeps: list[float] = []

        class _FakeSettings:
            def __init__(self) -> None:
                self.properties: dict[int, dict[str, Any]] = {}

            def refresh(self) -> dict[str, Any]:
                val = d21d_seq[min(idx["i"], len(d21d_seq) - 1)]
                idx["i"] += 1
                if val is None:
                    self.properties = {}
                else:
                    self.properties = {0xD21D: {"current": val}}
                return {}

        class _FakeSess:
            def _set_prop_u8(self, code: int, value: int) -> int:
                writes.append((code, value))
                return 0x2001

            def sony_settings(self) -> _FakeSettings:
                return _FakeSettings()

        return _FakeSess(), writes, sleeps

    def test_record_normal_0xd21d_stop(self) -> None:
        from tools.research.prism_link import record_movie_clip

        sess, writes, sleeps = self._make_fake_sess([0, 1, 0])
        res = record_movie_clip(sess, 2.0, hold_s=0.20, settle_s=2.5, sleep_fn=sleeps.append)
        self.assertTrue(res["ok"])
        self.assertTrue(res["stopped_verified"])
        self.assertEqual(res["rec_prop_0xd21d"]["stop_attempts"], 1)
        self.assertEqual(res["rec_prop_0xd21d"]["after"], 0)
        self.assertEqual(writes, [(0xD2C8, 2), (0xD2C8, 1), (0xD2C8, 2), (0xD2C8, 1)])
        self.assertIn(0.20, sleeps)
        self.assertIn(2.5, sleeps)

    def test_record_retries_dropped_stop_edge(self) -> None:
        from tools.research.prism_link import record_movie_clip

        # before=0, mid=1, 4 polls after stop #1 still 1, then stop #2 transitions to 0
        sess, writes, sleeps = self._make_fake_sess([0, 1, 1, 1, 1, 1, 0])
        res = record_movie_clip(sess, 1.0, hold_s=0.20, stop_retries=3, settle_s=0.0, sleep_fn=sleeps.append)
        self.assertTrue(res["ok"])
        self.assertTrue(res["stopped_verified"])
        self.assertEqual(res["rec_prop_0xd21d"]["stop_attempts"], 2)
        self.assertEqual(len(writes), 6)

    def test_record_fails_closed_when_stuck_recording(self) -> None:
        from tools.research.prism_link import record_movie_clip

        sess, writes, sleeps = self._make_fake_sess([0, 1])
        res = record_movie_clip(sess, 1.0, hold_s=0.20, stop_retries=3, settle_s=2.5, sleep_fn=sleeps.append)
        self.assertFalse(res["ok"])
        self.assertFalse(res["stopped_verified"])
        self.assertEqual(res["rec_prop_0xd21d"]["stop_attempts"], 3)
        self.assertEqual(res["rec_prop_0xd21d"]["after"], 1)
        self.assertEqual(len(writes), 8)
        self.assertNotIn(2.5, sleeps)


if __name__ == "__main__":
    unittest.main(verbosity=2)
