"""Hermetic unit tests for tools.research.camlink (no live USB)."""
from __future__ import annotations

import struct
import time
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import SmodError, parse_smod
from tools.research.camlink.gates import (
    DENYLISTED_MODS,
    check_mod_allowed,
    core_capability,
    prepare_mod_bytes,
)
from tools.research.camlink.qemu_stage import (
    build_qemu_hot_upgrade_plan,
    build_qemu_stage_shell,
    resolve_qemu_stage_spec,
)
from tools.research.camlink.transport import (
    PTP_OC_GET_OBJECT,
    PTP_OC_SONY_GET_ALL_PROPS,
    PTP_RC_OK,
    QemuSocketPtpWire,
    ResilientPtpWire,
    SimulatedPtpWire,
)
from tools.research.camlink.usb_host import (
    SENSER_ENOSPC_STATUS,
    cleanup_senser_tmp_bt,
    close_senser_bounded,
    is_senser_enospc,
    resolve_body_usb_pids,
)
from tools.research.pack_mod import fnv1a_32
from tools.research.prism_link import (
    PL_CH_READ,
    PL_CH_STATUS,
    PTP_OP_CODE,
    PtpLinkSession,
    encode_ptp_cmd_write,
    encode_ptp_seek,
)


def _make_smod_v2(code_size: int, bss_size: int = 16) -> bytes:
    code = b"\x00" * code_size
    fnv = fnv1a_32(code)
    hdr = struct.pack(
        "<III32s6I",
        0x444F4D53,  # SMOD
        2,
        0,
        b"TestMod\x00".ljust(32, b"\x00"),
        code_size,
        fnv,
        bss_size,
        0,
        0,
        0,
    )
    return hdr + code


class TestCamlinkGates(unittest.TestCase):
    def test_core_capability_v1_v2_and_ui_dispatch(self) -> None:
        v1 = b"MLCR oril_id tgt_aux_nomatch EXC1 BUS1"
        c1 = core_capability(v1)
        self.assertTrue(c1["tgt1"] and c1["aux"] and c1["excl"] and c1["bus"])
        self.assertFalse(c1["bus_v2"])
        self.assertFalse(c1["ui_dispatch"])

        v2 = v1 + b" bus_upgrade"
        c2 = core_capability(v2)
        self.assertTrue(c2["bus_v2"])
        self.assertFalse(c2["ui_dispatch"])

        ui = v2 + bytes((0xF0, 0xB5, 0xC1, 0xB0, 0x04, 0x46, 0x00, 0xAF, 0x0D, 0x46, 0xA1, 0x64)) + struct.pack("<I", 0x150FFF01)
        c3 = core_capability(ui)
        self.assertTrue(c3["ui_dispatch"])

    def test_denylist_blocks_submenu_test(self) -> None:
        self.assertIn("SubmenuTest.mod", DENYLISTED_MODS)
        with self.assertRaises(ValueError):
            check_mod_allowed(Path("SubmenuTest.mod"))

    def test_parse_smod_require_align8_opt_in(self) -> None:
        unaligned = _make_smod_v2(code_size=12, bss_size=16)  # 12 % 8 == 4
        info_default = parse_smod(unaligned, filename="Legacy.mod")
        self.assertFalse(info_default.code_aligned_8)
        with self.assertRaises(SmodError):
            parse_smod(unaligned, filename="Legacy.mod", require_align8=True)

        aligned = _make_smod_v2(code_size=16, bss_size=16)
        info_ok = parse_smod(aligned, filename="Aligned.mod", require_align8=True)
        self.assertTrue(info_ok.code_aligned_8)


    def test_prepare_mod_bytes_refreshes_info_v2(self) -> None:
        import tempfile

        raw = _make_smod_v2(code_size=16, bss_size=16)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Fresh.mod"
            p.write_bytes(raw)
            out, info = prepare_mod_bytes(p, auto_on=True, strict_align8=True)
            self.assertTrue(info.auto_on)
            self.assertEqual(struct.unpack_from("<I", out, 8)[0] & 8, 8)


class TestCamlinkUsbHost(unittest.TestCase):
    def test_close_senser_bounded_times_out_cleanly(self) -> None:
        class _HangingSess:
            def close(self) -> None:
                time.sleep(2.0)

        t0 = time.monotonic()
        ok = close_senser_bounded(_HangingSess(), timeout_s=0.1)
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 0.8)

    def test_resolve_body_usb_pids(self) -> None:
        pids = resolve_body_usb_pids("ilce_7c")
        self.assertEqual(pids["msc"], 0x0D29)
        self.assertEqual(pids["pc_remote"], 0x0D2B)
        # Wrong alias a7rm3a must NOT resolve to ilce_7m3 (0x0C02)
        self.assertIsNone(resolve_body_usb_pids("a7rm3a")["msc"])

    def test_enospc_and_cleanup(self) -> None:
        self.assertTrue(is_senser_enospc(SENSER_ENOSPC_STATUS))
        self.assertTrue(is_senser_enospc("status=0x10000009"))
        self.assertFalse(is_senser_enospc("status=0x00000001"))

        deleted: list[str] = []

        class _Sess:
            def j_delete(self, p: str) -> int:
                deleted.append(p)
                return 0

        # Default include_chunks=False MUST preserve active p###/u### chunks
        removed = cleanup_senser_tmp_bt(_Sess())
        self.assertGreater(len(removed), 5)
        self.assertTrue(any("shot.ppm" in p for p in deleted))
        self.assertFalse(any("/p000" in p or "/u000" in p for p in deleted))

        deleted.clear()
        cleanup_senser_tmp_bt(_Sess(), include_chunks=True)
        self.assertTrue(any("/p000" in p for p in deleted))


class TestCamlinkTransport(unittest.TestCase):
    def test_simulated_ptp_wire_end_to_end(self) -> None:
        wire = SimulatedPtpWire()
        sess = PtpLinkSession(wire=wire)
        try:
            res = sess.cmd(["status"], wait_s=0.5)
            self.assertIn("OK", res)
            st = sess.read_channel(PL_CH_STATUS)
            self.assertIn(b"PLNK", st)
            # After EOF, 0x9209 self-disarms and returns stock property blob
            rc, stock = wire.send_read(0x9209, [])
            self.assertEqual(rc, PTP_RC_OK)
            self.assertFalse(stock.startswith(b"PLR0"))

            # PLU0 .mod upload + readback
            sess.upload_named_file("SimTest.mod", b"MODBYTES", is_uxc=False)
            self.assertIn("OK", sess.cmd(["read /tmp_bt/mods/SimTest.mod 0 64"], wait_s=0.5))
            self.assertEqual(sess.read_channel(PL_CH_READ), b"MODBYTES")

            # PLU0 .uxc upload + readback (Mod Loader v2 /tmp_bt/mods/uxc/)
            sess.upload_named_file("MENU_SIM.uxc", b"UXCBYTES", is_uxc=True)
            self.assertIn("OK", sess.cmd(["read /tmp_bt/mods/uxc/MENU_SIM.uxc 0 64"], wait_s=0.5))
            self.assertEqual(sess.read_channel(PL_CH_READ), b"UXCBYTES")

            # Liveview JPEG
            jpg = sess.get_liveview_jpeg()
            self.assertIsNotNone(jpg)
            self.assertEqual(jpg[:2], b"\xff\xd8")
        finally:
            sess.close()

    def test_resilient_wire_retries_reads_and_seek_only(self) -> None:
        calls: list[tuple[str, int]] = []

        class _FlakyWire:
            def __init__(self) -> None:
                self.read_n = 0
                self.write_n = 0

            def send_read(self, opcode: int, params: list[int]) -> tuple[int, bytes]:
                calls.append(("R", opcode))
                self.read_n += 1
                if self.read_n == 1:
                    raise OSError("transient read drop")
                return PTP_RC_OK, b"ok"

            def send_write(self, opcode: int, params: list[int], payload: bytes) -> int:
                calls.append(("W", opcode))
                self.write_n += 1
                if payload[:4] == b"PLS0" and self.write_n == 1:
                    raise OSError("transient seek drop")
                if payload[:4] == b"PLW0":
                    raise OSError("write drop must NOT retry")
                return PTP_RC_OK

            def close(self) -> None:
                pass

        rw = ResilientPtpWire(_FlakyWire(), max_ro_retries=2)
        rc, data = rw.send_read(PTP_OC_GET_OBJECT, [1])
        self.assertEqual((rc, data), (PTP_RC_OK, b"ok"))
        self.assertEqual(calls.count(("R", PTP_OC_GET_OBJECT)), 2)

        self.assertEqual(rw.send_write(0x9205, [PTP_OP_CODE], encode_ptp_seek(0, 0)), PTP_RC_OK)
        self.assertEqual(calls.count(("W", 0x9205)), 2)

        with self.assertRaises(OSError):
            rw.send_write(0x9205, [PTP_OP_CODE], encode_ptp_cmd_write(["status"]))
        self.assertEqual(calls.count(("W", 0x9205)), 3)  # single attempt only

        # Stateful 0x9209 (PLR0 stream) must NOT be blindly retried
        class _DropProps:
            def __init__(self) -> None:
                self.n = 0

            def send_read(self, _op: int, _params: list[int]) -> tuple[int, bytes]:
                self.n += 1
                raise OSError("mid-stream drop")

            def send_write(self, _op: int, _params: list[int], _data: bytes) -> int:
                return PTP_RC_OK

            def close(self) -> None:
                pass

        dp = _DropProps()
        rw_dp = ResilientPtpWire(dp, max_ro_retries=2)
        with self.assertRaises(OSError):
            rw_dp.send_read(PTP_OC_SONY_GET_ALL_PROPS, [])
        self.assertEqual(dp.n, 1)

    def test_qemu_socket_ptp_wire_rejects_path_and_roundtrips(self) -> None:
        with self.assertRaises(TypeError):
            QemuSocketPtpWire(Path("/tmp/fake.sock"))

        class _FakePtpSession:
            def __init__(self) -> None:
                self.closed = False

            def transact(self, op: int, params: tuple[int, ...], data: bytes | None) -> tuple[int, bytes]:
                if data is None:
                    return PTP_RC_OK, b"reply"
                return PTP_RC_OK, b""

            def close(self) -> None:
                self.closed = True

        fake = _FakePtpSession()
        wire = QemuSocketPtpWire(fake)
        self.assertEqual(wire.send_write(0x9205, [PTP_OP_CODE], b"PLS0"), PTP_RC_OK)
        self.assertEqual(wire.send_read(0x9209, []), (PTP_RC_OK, b"reply"))
        wire.close()
        self.assertTrue(fake.closed)

    def test_qemu_socket_from_socket_handshake_a7c_pid(self) -> None:
        import socket
        import tempfile
        import threading

        if not hasattr(socket, "AF_UNIX"):
            self.skipTest("AF_UNIX unavailable")

        # ILCE-7C PC Remote 054C:0D2B device descriptor + minimal Still Image (06/01/01) config
        dev_desc = struct.pack(
            "<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x054C, 0x0D2B, 0x0200, 1, 2, 3, 1
        )
        cfg_hdr = struct.pack("<BBHBBBBB", 9, 2, 9 + 9 + 7 + 7, 1, 1, 0, 0xC0, 0)
        iface = struct.pack("<BBBBBBBBB", 9, 4, 0, 0, 2, 6, 1, 1, 0)
        ep_out = struct.pack("<BBBBHB", 7, 5, 0x01, 2, 512, 0)
        ep_in = struct.pack("<BBBBHB", 7, 5, 0x81, 2, 512, 0)
        cfg_desc = cfg_hdr + iface + ep_out + ep_in

        seen_cmds: list[str] = []
        seen_lines: list[str] = []
        pending_ep1: list[bytes] = []
        pending_ep3: list[bytes] = []
        last_bulk_out: bytearray = bytearray()

        def _ptp_data(code: int, tid: int, payload: bytes) -> bytes:
            return struct.pack("<IHHI", 12 + len(payload), 2, code, tid) + payload

        def _ptp_resp(code: int, tid: int) -> bytes:
            return struct.pack("<IHHI", 12, 3, code, tid)

        def _queue_in3(blob: bytes) -> None:
            for off in range(0, len(blob), 512):
                pending_ep3.append(f"IN 3 {blob[off : off + 512].hex()}\n".encode("ascii"))

        with tempfile.TemporaryDirectory() as td:
            sock_path = Path(td) / "dwc3.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(1)

            def _serve() -> None:
                conn, _ = srv.accept()
                buf = b""
                cur_cmd: tuple[int, int] | None = None
                try:
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            raw_line, buf = buf.split(b"\n", 1)
                            line = raw_line.decode("ascii")
                            seen_cmds.append(line.split()[0])
                            seen_lines.append(line)
                            if line in ("CONN", "DISC", "RESET"):
                                pass
                            elif line.startswith("SETUP "):
                                setup_b = bytes.fromhex(line.split()[1])
                                req_type, req = setup_b[0], setup_b[1]
                                wval = struct.unpack_from("<H", setup_b, 2)[0]
                                wlen = struct.unpack_from("<H", setup_b, 6)[0]
                                conn.sendall(b"ACK 0 8\n")
                                self_in = (req_type & 0x80) != 0
                                if self_in:
                                    if req == 8:  # GET_CONFIGURATION
                                        self_payload = b"\x01"
                                    else:
                                        desc = dev_desc if (wval >> 8) == 1 else cfg_desc
                                        self_payload = desc[:wlen]
                                    pending_ep1.append(f"IN 1 {self_payload.hex()}\n".encode("ascii"))
                            elif line == "IN 1":
                                conn.sendall(pending_ep1.pop(0) if pending_ep1 else b"IN 1 \n")
                            elif line.startswith("OUT 0"):
                                parts = line.split()
                                plen = len(bytes.fromhex(parts[2])) if (len(parts) > 2 and parts[2] != "-") else 0
                                conn.sendall(f"ACK 0 {plen}\n".encode("ascii"))
                            elif line.startswith("OUT 2 "):
                                tok = line.split()[2]
                                if tok == "-":
                                    conn.sendall(b"ACK 2 0\n")
                                    if cur_cmd is not None:
                                        _op, tid = cur_cmd
                                        _queue_in3(_ptp_resp(PTP_RC_OK, tid))
                                        cur_cmd = None
                                        last_bulk_out.clear()
                                else:
                                    raw_out = bytes.fromhex(tok)
                                    conn.sendall(f"ACK 2 {len(raw_out)}\n".encode("ascii"))
                                    if len(raw_out) >= 12 and not last_bulk_out:
                                        ln, kind, op, tid = struct.unpack_from("<IHHI", raw_out, 0)
                                        if kind == 1:
                                            if op in (0x1001, 0x9202):
                                                # Multi-packet DATA (>512 B) followed by RESPONSE
                                                _queue_in3(_ptp_data(op, tid, b"\x55" * 600))
                                                _queue_in3(_ptp_resp(PTP_RC_OK, tid))
                                            elif op == 0x9209:
                                                _queue_in3(_ptp_data(op, tid, b"read-reply"))
                                                _queue_in3(_ptp_resp(PTP_RC_OK, tid))
                                            elif op == 0x9205:
                                                cur_cmd = (op, tid)
                                            else:
                                                _queue_in3(_ptp_resp(PTP_RC_OK, tid))
                                        elif kind == 2:
                                            last_bulk_out.extend(raw_out)
                                            if len(last_bulk_out) >= ln and len(raw_out) < 512:
                                                if cur_cmd is not None:
                                                    _queue_in3(_ptp_resp(PTP_RC_OK, cur_cmd[1]))
                                                    cur_cmd = None
                                                last_bulk_out.clear()
                                    else:
                                        last_bulk_out.extend(raw_out)
                                        if len(raw_out) < 512 and cur_cmd is not None:
                                            _queue_in3(_ptp_resp(PTP_RC_OK, cur_cmd[1]))
                                            cur_cmd = None
                                            last_bulk_out.clear()
                            elif line == "IN 3":
                                conn.sendall(pending_ep3.pop(0) if pending_ep3 else b"NAK 3\n")
                finally:
                    conn.close()
                    srv.close()

            th = threading.Thread(target=_serve, daemon=True)
            th.start()
            wire = QemuSocketPtpWire.from_socket(sock_path, timeout_s=5.0)
            try:
                self.assertIn("CONN", seen_cmds)
                self.assertIn("SETUP", seen_cmds)
                # Exact 512-byte boundary (12 B PTP header + 500 B payload) must send ZLP via OUT 2 -
                self.assertEqual(wire.send_write(0x9205, [PTP_OP_CODE], b"A" * 500), PTP_RC_OK)
                self.assertIn("OUT 2 -", seen_lines)
                self.assertEqual(wire.send_read(0x9209, []), (PTP_RC_OK, b"read-reply"))
            finally:
                wire.close()
            th.join(timeout=2.0)
            self.assertIn("DISC", seen_cmds)

    def test_dwc3_ptp_session_validation_and_disconnect_on_error(self) -> None:
        from tools.research.camlink.transport import _Dwc3PtpSession

        class _FakeHost:
            def __init__(self, in_pkts: list[bytes]) -> None:
                self.in_pkts = list(in_pkts)
                self.out_calls: list[tuple[int, bytes, int, bool]] = []

            def bulk_out(self, _ep: int, _data: bytes) -> None:
                pass

            def bulk_out_transfer(self, ep: int, data: bytes, max_packet: int = 512, send_zlp: bool = False) -> int:
                self.out_calls.append((ep, data, max_packet, send_zlp))
                return len(data)

            def bulk_in(self, _ep: int) -> bytes:
                return self.in_pkts.pop(0)

        # 1. Coalesced/oversized initial IN container must raise ValueError
        coalesced = struct.pack("<IHHI", 16, 2, 0x9209, 0) + b"1234" + struct.pack("<IHHI", 12, 3, PTP_RC_OK, 0)
        sess1 = _Dwc3PtpSession(_FakeHost([coalesced]), 2, 3)
        with self.assertRaisesRegex(ValueError, "longer than its header"):
            sess1.transact(0x9209)

        # 2. Mismatched DATA opcode must raise ValueError
        bad_op = struct.pack("<IHHI", 16, 2, 0x1001, 0) + b"1234"
        sess2 = _Dwc3PtpSession(_FakeHost([bad_op]), 2, 3)
        with self.assertRaisesRegex(ValueError, "DATA opcode mismatch"):
            sess2.transact(0x9209)

        # 3. Duplicate DATA container must raise ValueError
        d1 = struct.pack("<IHHI", 16, 2, 0x9209, 0) + b"1234"
        d2 = struct.pack("<IHHI", 16, 2, 0x9209, 0) + b"5678"
        sess3 = _Dwc3PtpSession(_FakeHost([d1, d2]), 2, 3)
        with self.assertRaisesRegex(ValueError, "Duplicate PTP DATA"):
            sess3.transact(0x9209)


class TestCamlinkQemuStage(unittest.TestCase):
    def test_stage_spec_and_shell_use_camera_faithful_limits(self) -> None:
        spec = resolve_qemu_stage_spec("ilce_7c")
        self.assertEqual(spec.tmp_bt_kib, 1024)
        self.assertEqual(spec.senser_upload_mode, 0o644)
        sh = build_qemu_stage_shell("ilce_7c", has_debugger=True)
        self.assertIn("size=1024k", sh)
        self.assertIn("remount,size=1024k", sh)
        self.assertIn("chmod 0644", sh)
        self.assertIn("chmod 700", sh)
        self.assertIn(" && ", sh)
        self.assertNotIn(" || true", sh)
        self.assertIn("if [ -f ", sh)

    def test_hot_upgrade_plan(self) -> None:
        plan = build_qemu_hot_upgrade_plan("ilce_7c")
        self.assertGreaterEqual(len(plan), 3)

    def test_infer_target_for_usb_pid_and_senser_detect(self) -> None:
        import sys
        from types import ModuleType
        from unittest import mock
        from tools.research.camlink.usb_host import detect_sony_usb, infer_target_for_usb_pid

        self.assertEqual(infer_target_for_usb_pid(0x0D29), "ilce_7c")
        self.assertEqual(infer_target_for_usb_pid(0x0D2B), "ilce_7c")
        self.assertEqual(infer_target_for_usb_pid(0x0CAA), "ilce_6400")
        self.assertEqual(infer_target_for_usb_pid(0x0C02), "ilce_7m3")
        self.assertEqual(infer_target_for_usb_pid(0x0F0F), "ilce_6400a")
        self.assertIsNone(infer_target_for_usb_pid(0x9999))
        self.assertIsNone(infer_target_for_usb_pid(None))

        fake_core = ModuleType("usb.core")
        fake_core.find = lambda idVendor=0, idProduct=0: object() if (idVendor == 0x054C and idProduct == 0x0336) else None  # type: ignore[attr-defined]
        fake_usb = ModuleType("usb")
        fake_usb.core = fake_core  # type: ignore[attr-defined]
        with mock.patch.dict(sys.modules, {"usb": fake_usb, "usb.core": fake_core}):
            self.assertEqual(detect_sony_usb(), ("senser", 0x0336))

    def test_atomic_write_bytes_mode_0644_posix(self) -> None:
        import os
        import stat
        import tempfile
        from pathlib import Path
        from tools.research.camlink.receipts import atomic_write_bytes

        if os.name == "nt":
            self.skipTest("POSIX file mode check")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "receipt.json"
            atomic_write_bytes(out, b'{"ok":true}\n')
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o644)

    def test_pmca_ptp_wire_drains_events_on_open_periodic_and_close(self) -> None:
        from tools.research.camlink.transport import PmcaPtpWire

        events: list[str] = []

        class _FakeDrv:
            def sendWriteCommand(self, op, params, data):
                events.append(f"w:{op:#x}")
                return 0x2001

            def sendReadCommand(self, op, params):
                events.append(f"r:{op:#x}")
                return 0x2001, b"ok"

        class _FakeClient:
            def __init__(self) -> None:
                self.drv = _FakeDrv()

            def drain_events(self, max_packets: int = 16) -> int:
                events.append(f"drain:{max_packets}")
                return 1

            def close(self) -> None:
                events.append("close")

        wire = PmcaPtpWire(_FakeClient())
        for _ in range(9):
            rc, _data = wire.send_read(0x9209, [])
            self.assertEqual(rc, 0x2001)
        wire.close()
        self.assertEqual(events[0], "drain:16")  # drained on open
        self.assertEqual(events.count("drain:16"), 3)  # open + op #8 + close
        self.assertLess(events.index("drain:16", 1), events.index("close"))
        self.assertEqual(events[-2:], ["drain:16", "close"])

        # Client without drain_events remains fully compatible
        class _NoDrainClient:
            def __init__(self) -> None:
                self.drv = _FakeDrv()

            def close(self) -> None:
                events.append("nodrain_close")

        wire2 = PmcaPtpWire(_NoDrainClient())
        self.assertEqual(wire2.drain_events(), 0)
        self.assertEqual(wire2.send_write(0x9205, [0xD2FE], b"x"), 0x2001)
        wire2.close()
        self.assertEqual(events[-1], "nodrain_close")


if __name__ == "__main__":
    unittest.main(verbosity=2)
