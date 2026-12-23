"""Hermetic unit tests for tools.research.prism_check (no live USB)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.research.camlink.transport import SimulatedPtpWire
from tools.research.prism_check import (
    CheckSpec,
    EXPECTED_QEMU_DEVICE_DELTAS,
    RECEIPT_SCHEMA,
    compare_receipts,
    main as prism_check_main,
    run_suite,
)
from tools.research.prism_link import PtpLinkSession


class TestPrismCheck(unittest.TestCase):
    def test_sim_backend_suite_all_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sim.json"
            rc = prism_check_main(["--backend", "sim", "--suite", "all", "--out", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], RECEIPT_SCHEMA)
            self.assertEqual(data["summary"]["failed"], 0)
            self.assertEqual(data["summary"]["skipped"], 0)
            self.assertEqual(data["summary"]["passed"], data["summary"]["total"])
            self.assertEqual(data["summary"]["total"], 18)

    def test_debugger_fail_closed_rejects_unexpected_ok(self) -> None:
        from tools.research.prism_check import _chk_debugger_fail_closed

        wire = SimulatedPtpWire()
        wire.allow_dbg = True
        sess = PtpLinkSession(wire=wire)
        try:
            ok, detail = _chk_debugger_fail_closed(sess, {})
            self.assertFalse(ok)
            self.assertIn("fail-closed", detail)
            self.assertEqual(wire.debugger_state, 0)  # cleaned up
        finally:
            sess.close()

        # When debugd IS staged, qualified start->stop returns pass and leaves debugger=0
        wire2 = SimulatedPtpWire()
        wire2.allow_dbg = True
        sess2 = PtpLinkSession(wire=wire2)
        try:
            ok2, detail2 = _chk_debugger_fail_closed(sess2, {"debugd_staged": True})
            self.assertTrue(ok2)
            self.assertIn("qualified debugd on->off ok", detail2)
            self.assertEqual(wire2.debugger_state, 0)
        finally:
            sess2.close()

    def test_open_session_qemu_uses_from_socket(self) -> None:
        from unittest import mock
        from tools.research import prism_check

        fake_wire = SimulatedPtpWire()
        with mock.patch.object(prism_check.QemuSocketPtpWire, "from_socket", return_value=fake_wire) as m_from:
            sess = prism_check._open_session("qemu-a7c", qemu_socket=Path("/tmp/q.sock"), ptp_pid=None)
            m_from.assert_called_once_with(Path("/tmp/q.sock"))
            sess.close()

    def test_usb_switch_suite_refused_without_opt_in(self) -> None:
        rc = prism_check_main(["--backend", "usb", "--suite", "usb-switch"])
        self.assertEqual(rc, 2)

    def test_skipped_checks_never_counted_as_passed(self) -> None:
        sess = PtpLinkSession(wire=SimulatedPtpWire())
        try:
            checks = (
                CheckSpec("ok_one", ("core",), ("ptp",), "read-only", lambda _s, _c: (True, "ok")),
                CheckSpec("usb_sw", ("core",), ("ptp",), "usb-mode-switch", lambda _s, _c: (True, "sw")),
            )
            rec = run_suite(sess, backend="usb", suite="core", allow_usb_switch=False, checks=checks)
        finally:
            sess.close()
        self.assertEqual(rec["summary"], {"total": 2, "passed": 1, "failed": 0, "skipped": 1})

    def test_compare_allows_known_deltas_and_flags_unexpected(self) -> None:
        allow_name = next(iter(EXPECTED_QEMU_DEVICE_DELTAS))
        a = {
            "backend": "qemu-a7c",
            "checks": [
                {"name": "status_and_abi", "status": "pass"},
                {"name": allow_name, "status": "pass"},
            ],
        }
        b_ok = {
            "backend": "usb",
            "checks": [
                {"name": "status_and_abi", "status": "pass"},
                {"name": allow_name, "status": "fail"},
            ],
        }
        diff_ok = compare_receipts(a, b_ok)
        self.assertTrue(diff_ok["ok"])
        self.assertEqual(len(diff_ok["expected_deltas"]), 1)
        self.assertEqual(len(diff_ok["unexpected_deltas"]), 0)

        b_bad = {
            "backend": "usb",
            "checks": [
                {"name": "status_and_abi", "status": "fail"},
                {"name": allow_name, "status": "fail"},
            ],
        }
        diff_bad = compare_receipts(a, b_bad)
        self.assertFalse(diff_bad["ok"])
        self.assertEqual(diff_bad["unexpected_deltas"][0]["name"], "status_and_abi")

    def test_usb_roundtrip_restores_stock_on_error_and_usb_backend_locks(self) -> None:
        from contextlib import contextmanager
        from unittest import mock
        from tools.research import prism_check
        from tools.research.prism_check import _chk_usb_override_flag_roundtrip

        calls: list[str] = []

        class _BoomSess:
            def cmd(self, lines: list[str], wait_s: float = 1.0) -> str:
                calls.append(lines[0])
                if lines[0] == "usb msc":
                    return "1 OK usb_msc"
                if lines[0] == "status":
                    return "2 OK status"
                if calls.count("usb stock") == 1:
                    raise RuntimeError("transient PTP drop")
                return "3 OK usb_stock"

            def read_channel(self, _chan: int) -> bytes:
                return b'{"usb_mode": 2}'

        with self.assertRaisesRegex(RuntimeError, "transient PTP drop"):
            _chk_usb_override_flag_roundtrip(_BoomSess(), {})  # type: ignore[arg-type]
        self.assertEqual(calls, ["usb msc", "status", "usb stock", "usb stock"])

        locked = {"entered": False}

        @contextmanager
        def _fake_lock():
            locked["entered"] = True
            yield

        with (
            mock.patch("tools.research.camlink.usb_host.detect_sony_usb", return_value=("ptp", 0x0D2B)),
            mock.patch("tools.research.camlink.usb_host.host_lock", _fake_lock),
            mock.patch.object(prism_check, "_open_session", return_value=PtpLinkSession(wire=SimulatedPtpWire())),
        ):
            rc = prism_check_main(["--backend", "usb", "--suite", "core"])
        self.assertEqual(rc, 0)
        self.assertTrue(locked["entered"])

    def test_only_summary_and_receipt_on_stderr(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout

        buf_out = io.StringIO()
        buf_err = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "one.json"
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                rc = prism_check_main(["--backend", "sim", "--only", "status_and_abi", "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertIn("RECEIPT saved=", buf_err.getvalue())
            parsed = json.loads(buf_out.getvalue())
            self.assertEqual(parsed["summary"]["total"], 1)
            self.assertEqual(parsed["checks"][0]["name"], "status_and_abi")

        buf_sum = io.StringIO()
        with redirect_stdout(buf_sum):
            rc_s = prism_check_main(["--backend", "sim", "--only", "status_and_abi", "--summary"])
        self.assertEqual(rc_s, 0)
        self.assertIn("[PASS   ] status_and_abi", buf_sum.getvalue())
        self.assertEqual(prism_check_main(["--backend", "sim", "--only", "no_such_check"]), 2)

    def test_list_comma_only_standalone_mods_and_msc_refusal(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock

        buf_list = io.StringIO()
        with redirect_stdout(buf_list):
            self.assertEqual(prism_check_main(["--list"]), 0)
        self.assertIn("status_and_abi", buf_list.getvalue())

        buf_comma = io.StringIO()
        with redirect_stdout(buf_comma):
            self.assertEqual(prism_check_main(["--backend", "sim", "--only", "status_and_abi,mods_json"]), 0)
        comma_r = json.loads(buf_comma.getvalue())
        self.assertEqual(comma_r["suite"], "only:status_and_abi,mods_json")
        self.assertEqual(comma_r["summary"]["passed"], 2)

        buf_mods = io.StringIO()
        with redirect_stdout(buf_mods):
            self.assertEqual(prism_check_main(["--backend", "sim", "--only", "mods_json"]), 0)
        mods_r = json.loads(buf_mods.getvalue())
        self.assertEqual(mods_r["summary"]["passed"], 1)

        buf_err = io.StringIO()
        with (
            mock.patch("tools.research.camlink.usb_host.detect_sony_usb", return_value=("msc", 0x0D29)),
            redirect_stderr(buf_err),
        ):
            rc_msc = prism_check_main(["--backend", "usb", "--suite", "core"])
        self.assertEqual(rc_msc, 2)
        self.assertIn("--allow-usb-switch", buf_err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
