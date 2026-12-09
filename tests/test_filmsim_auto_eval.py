"""Offline tests for tools.research.filmsim_auto_eval (positive + negative + lockstep)."""
from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from tools.research.filmsim_auto_eval import (
    BackgroundParityRenderer,
    LOOK_SLOTS,
    PTP_CTRL_AWBL,
    PTP_CTRL_DOWN,
    PTP_CTRL_FEL,
    PTP_CTRL_RIGHT,
    PTP_CTRL_FOCUS_FAR,
    PTP_CTRL_FOCUS_NEAR,
    PTP_CTRL_S1,
    PTP_CTRL_UP,
    auto_lock_camera_controls,
    capture_still_objects,
    classify_exposure_dial,
    default_settle_s,
    parse_still_slots,
    preflight_camera_check,
    restore_camera_controls,
    restore_compression_setting,
    run_bionz_parity,
    run_keepalive,
    set_compression_jpeg_only,
    set_picture_profile,
    render_markdown_report,
    run_lockstep_capture,
    score_capture_set,
)


def _jpeg_bytes(rgb: tuple[int, int, int]) -> bytes:
    arr = np.full((64, 64, 3), rgb, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _write_rgb_patch(path: Path, rgb: tuple[int, int, int]) -> Path:
    path.write_bytes(_jpeg_bytes(rgb))
    return path


class _FakeDriver:
    def __init__(self, *, accept_scheme: str = "arrows"):
        self.accept_scheme = accept_scheme
        self.knocks = 0
        self.armed = False
        self.idx = 0
        self.calls: list[tuple[int, int, int]] = []

    def sendWriteCommand(self, op: int, params: list[int], payload: bytes) -> None:
        assert op == 0x9207 and len(payload) == 2, f"bad 0x9207 call: {op:#x} {payload!r}"
        code = params[0]
        val = struct.unpack("<H", payload)[0]
        self.calls.append((op, code, val))
        if self.accept_scheme == "arrows":
            if code == PTP_CTRL_UP and val == 1:
                self.knocks += 1
                if self.knocks >= 3:
                    self.armed = True
                    self.idx = 0
            elif self.armed and code == PTP_CTRL_RIGHT and val == 1:
                self.idx = (self.idx + 1) % len(LOOK_SLOTS)
            elif self.armed and code == PTP_CTRL_DOWN and val == 1:
                self.armed = False
                self.idx = 0
        elif self.accept_scheme in ("focus-awbl", "focus-step"):
            step_c = PTP_CTRL_AWBL if self.accept_scheme == "focus-awbl" else PTP_CTRL_FOCUS_FAR
            if code == PTP_CTRL_FOCUS_NEAR and val == 2:
                self.knocks += 1
                if self.knocks >= 3:
                    self.armed = True
                    self.idx = 0
            elif self.armed and code == step_c and val == 2:
                self.idx = (self.idx + 1) % len(LOOK_SLOTS)
            elif self.armed and code == PTP_CTRL_DOWN and val == 1:
                self.armed = False
                self.idx = 0
        elif self.accept_scheme == "fel-awbl":
            if code == PTP_CTRL_FEL and val == 2:
                self.knocks += 1
                if self.knocks >= 3:
                    self.armed = True
                    self.idx = 0
            elif self.armed and code == PTP_CTRL_AWBL and val == 2:
                self.idx = (self.idx + 1) % len(LOOK_SLOTS)
            elif self.armed and code == PTP_CTRL_DOWN and val == 1:
                self.armed = False
                self.idx = 0


class _FakeClient:
    SLOT_RGBS = [
        (120, 140, 110),  # 0 Stock
        (128, 128, 128),  # 1 Acros
        (135, 145, 118),  # 2 Astia
        (150, 120, 110),  # 3 Classic Chrome
        (145, 130, 105),  # 4 Classic Neg
        (126, 130, 122),  # 5 EBB
        (130, 125, 115),  # 6 ETERNA
        (180, 140, 80),   # 7 Gold 200
        (165, 135, 95),   # 8 Nostalgic Neg
        (155, 138, 112),  # 9 Portra 400
        (132, 136, 118),  # 10 Pro Negative
        (140, 148, 110),  # 11 Reala Ace
        (220, 60, 50),    # 12 Velvia
        (90, 120, 175),   # 13 Vision3 800T
    ]

    def __init__(self, *, accept_scheme: str = "arrows"):
        self.drv = _FakeDriver(accept_scheme=accept_scheme)

    def get_frame(self) -> tuple[int, int, int, bytes]:
        jpg = _jpeg_bytes(self.SLOT_RGBS[self.drv.idx])
        return (64, 64, len(jpg), jpg)


class _FakeSettings:
    def __init__(self, props: dict[int, dict[str, object]]):
        self.properties = props

    def refresh(self) -> None:
        pass


class TestFilmSimAutoEval(unittest.TestCase):
    def _build_synthetic_set(self, tmp: Path, *, acros_rgb=(128, 128, 128), restore_rgb=(120, 140, 110), velvia_rgb=(220, 60, 50), cc_rgb=(150, 120, 110)) -> dict[int, Path]:
        slots = {
            0: _write_rgb_patch(tmp / "00_stock.jpg", (120, 140, 110)),
            1: _write_rgb_patch(tmp / "01_acros.jpg", acros_rgb),
            3: _write_rgb_patch(tmp / "03_classic_chrome.jpg", cc_rgb),
            6: _write_rgb_patch(tmp / "06_eterna.jpg", (130, 125, 115)),
            7: _write_rgb_patch(tmp / "07_gold_200.jpg", (180, 140, 80)),
            12: _write_rgb_patch(tmp / "12_velvia.jpg", velvia_rgb),
            13: _write_rgb_patch(tmp / "13_vision3_800t.jpg", (90, 120, 175)),
            14: _write_rgb_patch(tmp / "14_stock_restore.jpg", restore_rgb),
        }
        return slots

    def test_positive_sweep_passes_all_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            slots = self._build_synthetic_set(Path(td))
            rep = score_capture_set(slots, mode="stills")
            self.assertTrue(rep["all_pass"], rep["checks"])

    def test_negative_non_neutral_acros_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            slots = self._build_synthetic_set(Path(td), acros_rgb=(190, 100, 90))
            rep = score_capture_set(slots, mode="movie-pp8")
            self.assertFalse(rep["all_pass"])
            failed = {c["id"] for c in rep["checks"] if not c["pass"]}
            self.assertIn("acros_neutrality", failed)

    def test_negative_failed_stock_restore_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            slots = self._build_synthetic_set(Path(td), restore_rgb=(210, 80, 60))
            rep = score_capture_set(slots, mode="stills")
            self.assertFalse(rep["all_pass"])
            failed = {c["id"] for c in rep["checks"] if not c["pass"]}
            self.assertIn("stock_restore", failed)

    def test_negative_swapped_velvia_ordering_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            slots = self._build_synthetic_set(
                Path(td),
                velvia_rgb=(135, 128, 122),
                cc_rgb=(230, 50, 40),
            )
            rep = score_capture_set(slots, mode="stills")
            self.assertFalse(rep["all_pass"])
            failed = {c["id"] for c in rep["checks"] if not c["pass"]}
            self.assertIn("velvia_gt_classic_chrome", failed)

    def test_preflight_blocks_auto_iso_unless_allowed(self) -> None:
        props = {0xD21E: {"current": 0xFFFFFF}, 0x5005: {"current": 2}}
        pf_block = preflight_camera_check(props, allow_auto_iso=False)
        self.assertFalse(pf_block["ok"])
        self.assertEqual(len(pf_block["errors"]), 1)
        self.assertEqual(len(pf_block["warnings"]), 1)

        pf_allow = preflight_camera_check(props, allow_auto_iso=True)
        self.assertTrue(pf_allow["ok"])
        self.assertEqual(len(pf_allow["warnings"]), 2)

        pf_manual = preflight_camera_check({0xD21E: {"current": 400}, 0x5005: {"current": 4}})
        self.assertTrue(pf_manual["ok"])
        self.assertEqual(pf_manual["warnings"], [])

    def test_lockstep_arrows_and_auto_fallback_to_fel_awbl(self) -> None:
        manual_settings = _FakeSettings({0xD21E: {"current": 800}, 0x5005: {"current": 4}})
        for accept in ("focus-awbl", "focus-step", "arrows", "fel-awbl"):
            with tempfile.TemporaryDirectory() as td:
                client = _FakeClient(accept_scheme=accept)
                mpath = run_lockstep_capture(
                    Path(td),
                    mode="movie-pp8",
                    settle_s=0.0,
                    trigger="auto",
                    client_override=client,
                    settings_override=manual_settings,
                )
                manifest = json.loads(mpath.read_text(encoding="utf-8"))
                self.assertEqual(manifest["trigger_scheme"], accept)
                self.assertEqual(len(manifest["frames"]), 15)
                self.assertFalse(client.drv.armed, "finally must disarm remote_ctrl")
                self.assertEqual(client.drv.idx, 0, "finally must leave Stock active")

                slots = {f["slot"]: Path(td) / f["file"] for f in manifest["frames"]}
                rep = score_capture_set(slots, mode="movie-pp8")
                self.assertTrue(rep["all_pass"], rep["checks"])
                md = render_markdown_report(rep, manifest)
                self.assertIn("`PASS` (6/6 invariants passed)", md)
                self.assertIn("`acros_neutrality`", md)

    def test_lockstep_fails_closed_when_camera_ignores_triggers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = _FakeClient(accept_scheme="none")
            with self.assertRaises(RuntimeError):
                run_lockstep_capture(
                    Path(td),
                    mode="stills",
                    settle_s=0.0,
                    trigger="auto",
                    client_override=client,
                    settings_override=_FakeSettings({0xD21E: {"current": 400}}),
                )


    def test_dark_pp8_velvia_vs_eterna_uses_chroma_per_luma(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Dark PP8 scene: ETERNA lifted shadows (L~12, C~9 -> C/L~0.75), Velvia crushed (L~8, C~7.5 -> C/L~0.94)
            slots = self._build_synthetic_set(tmp)
            slots[6] = _write_rgb_patch(tmp / "06_eterna.jpg", (45, 32, 22))
            slots[12] = _write_rgb_patch(tmp / "12_velvia.jpg", (38, 18, 12))
            rep = score_capture_set(slots, mode="movie-pp8")
            chk = {c["id"]: c for c in rep["checks"]}["velvia_gt_eterna"]
            self.assertTrue(chk["pass"], chk)
            self.assertIn("C*/L*", chk["observed"])

    def test_stage2_capture_still_objects_and_bionz_parity_offline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            slots = self._build_synthetic_set(tmp)
            arw = tmp / "00_stock.arw"
            arw.write_bytes(b"FAKEARW")

            # Fake still-object pull
            class _StillDrv:
                def __init__(self):
                    self.writes = []
                    self.reads = 0
                def sendWriteCommand(self, op, params, payload):
                    self.writes.append((op, params[0], struct.unpack("<H", payload)[0]))
                def sendReadCommand(self, op, params):
                    if op == 0x1008:
                        name = "DSC00001.ARW\x00".encode("utf-16-le")
                        return 0x2001, bytes(52) + bytes([len("DSC00001.ARW") + 1]) + name
                    if op == 0x1009:
                        self.reads += 1
                        return 0x2001, b"ARWBYTES"
                    return 0x2005, b""

            class _StillClient:
                drv = _StillDrv()

            pulled = capture_still_objects(_StillClient(), None, tmp, "01_acros")
            self.assertEqual(len(pulled), 1)
            self.assertEqual(pulled[0]["file"], "01_acros.arw")
            self.assertTrue((tmp / "01_acros.arw").is_file())

            # Fake bionz-cli runner writing synthetic compare receipts
            seen_cmds = []
            def _fake_cli(args):
                seen_cmds.append(args)
                if args[0] == "render":
                    out_p = Path(args[args.index("--output") + 1])
                    out_p.write_bytes(b"PNG")
                elif args[0] == "compare":
                    out_p = Path(args[args.index("--output") + 1])
                    out_p.write_text(json.dumps({"metrics": {"mean_de2000": 1.25, "p95_de2000": 2.4}}), encoding="utf-8")

            summary = run_bionz_parity(tmp, target="a7c_203", mode="photo", arw_override=arw, cli_runner=_fake_cli)
            self.assertEqual(summary["target"], "a7c_203")
            self.assertEqual(summary["slots_scored"], len(slots))
            self.assertAlmostEqual(summary["avg_mean_de2000"], 1.25)
            self.assertTrue((tmp / "parity_report.json").is_file())
            md = render_markdown_report(score_capture_set(slots, mode="stills"), parity=summary)
            self.assertIn("Stage 2 `bionz-cli` Model Parity", md)
            self.assertIn("1.250", md)

    def test_touchless_set_picture_profile_0xd23f(self) -> None:
        class _PPDrv:
            def __init__(self, st):
                self.st = st
                self.writes = []
            def sendWriteCommand(self, op, params, payload):
                self.writes.append((op, params[0], payload))
                if op == 0x9205 and params[0] == 0xD23F:
                    self.st.properties[0xD23F]["current"] = payload[0]
                    return 0x2001
                return 0x2005

        st = _FakeSettings({0xD23F: {"current": 8, "enabled": 1, "access": 1}})
        drv = _PPDrv(st)
        class _C:
            pass
        c = _C()
        c.drv = drv
        prev = set_picture_profile(c, st, 0, timeout_s=1.0)
        self.assertEqual(prev, 8)
        self.assertEqual(st.properties[0xD23F]["current"], 0)
        prev2 = set_picture_profile(c, st, 8, timeout_s=1.0)
        self.assertEqual(prev2, 0)
        self.assertEqual(st.properties[0xD23F]["current"], 8)

    def test_parse_still_slots_modes_and_bounds(self) -> None:
        self.assertEqual(parse_still_slots(None), {0, 1, 3, 12})
        self.assertEqual(parse_still_slots("sentinel"), {0, 1, 3, 12})
        self.assertEqual(parse_still_slots("stock"), {0})
        self.assertEqual(parse_still_slots("all"), set(range(14)))
        self.assertEqual(parse_still_slots("0, 1, 12"), {0, 1, 12})
        with self.assertRaises(ValueError):
            parse_still_slots("99")

    def test_default_settle_s_per_mode(self) -> None:
        self.assertAlmostEqual(default_settle_s("stills"), 0.30)
        self.assertAlmostEqual(default_settle_s("movie-ppoff"), 0.30)
        self.assertAlmostEqual(default_settle_s("movie-pp8"), 0.50)

    def test_preflight_mode_dial_validation(self) -> None:
        self.assertEqual(classify_exposure_dial(1), "stills")
        self.assertEqual(classify_exposure_dial(0x8050), "movie")
        self.assertIsNone(classify_exposure_dial(None))

        pf_ok = preflight_camera_check({0xD21E: {"current": 400}, 0x500E: {"current": 1}}, expected_mode="stills")
        self.assertTrue(pf_ok["ok"])
        self.assertEqual(pf_ok["dial_kind"], "stills")

        pf_bad = preflight_camera_check({0xD21E: {"current": 400}, 0x500E: {"current": 0x8050}}, expected_mode="stills")
        self.assertFalse(pf_bad["ok"])
        self.assertTrue(any("Mode dial mismatch" in e for e in pf_bad["errors"]))

        pf_bad2 = preflight_camera_check({0xD21E: {"current": 400}, 0x500E: {"current": 1}}, expected_mode="movie-pp8")
        self.assertFalse(pf_bad2["ok"])

    def test_auto_lock_and_restore_iso_wb_focus(self) -> None:
        class _LockSettings:
            def __init__(self, *, ignore_fm: bool = False):
                self.ignore_fm = ignore_fm
                self.properties = {
                    0xD21E: {"current": 0xFFFFFF, "enabled": 1, "access": 0, "datatype": 6, "values": [0xFFFFFF, 100, 200, 400, 800]},
                    0x5005: {"current": 2, "enabled": 1, "access": 1, "datatype": 4, "values": [2, 4, 6]},
                    0x500A: {"current": 0x8005, "enabled": 1, "access": 1, "datatype": 4, "values": [1, 2, 0x8005]},
                }
            def refresh(self):
                pass
            def apply(self, name, value):
                assert name == "iso"
                self.properties[0xD21E]["current"] = value

        class _LockDrv:
            def __init__(self, st):
                self.st = st
            def sendWriteCommand(self, op, params, payload):
                code = params[0]
                if op == 0x9205:
                    val = struct.unpack("<H", payload)[0]
                    if code == 0x500A and self.st.ignore_fm:
                        return 0x2001  # Camera returns OK without changing 0x8005
                    self.st.properties[code]["current"] = val
                    return 0x2001
                if op == 0x9207:
                    if code == 0x500A and self.st.ignore_fm:
                        return 0x2001
                    return 0x2005
                return 0x2005

        class _C:
            def __init__(self, drv):
                self.drv = drv

        st = _LockSettings(ignore_fm=False)
        c = _C(_LockDrv(st))
        lock = auto_lock_camera_controls(c, st)
        self.assertEqual(lock["applied"], {"iso": 400, "wb": 4, "focus_mode": 1})
        self.assertEqual(st.properties[0xD21E]["current"], 400)
        self.assertEqual(st.properties[0x5005]["current"], 4)
        self.assertEqual(st.properties[0x500A]["current"], 1)

        warns = restore_camera_controls(c, st, lock)
        self.assertEqual(warns, [])
        self.assertEqual(st.properties[0xD21E]["current"], 0xFFFFFF)
        self.assertEqual(st.properties[0x5005]["current"], 2)
        self.assertEqual(st.properties[0x500A]["current"], 0x8005)

        # Fail-soft when 0x500A ignores 0x9205/0x9207
        st_ign = _LockSettings(ignore_fm=True)
        c_ign = _C(_LockDrv(st_ign))
        lock_ign = auto_lock_camera_controls(c_ign, st_ign)
        self.assertNotIn("focus_mode", lock_ign["applied"])
        self.assertEqual(len(lock_ign["warnings"]), 1)

    def test_compression_switch_jpeg_only_and_restore(self) -> None:
        class _CompDrv:
            def __init__(self, st):
                self.st = st
            def sendWriteCommand(self, op, params, payload):
                if op == 0x9205 and params[0] == 0x5004:
                    self.st.properties[0x5004]["current"] = payload[0]
                    return 0x2001
                return 0x2005

        st = _FakeSettings({0x5004: {"current": 0x13, "enabled": 1, "datatype": 2, "values": [2, 3, 4, 0x13]}})
        class _C:
            pass
        c = _C()
        c.drv = _CompDrv(st)
        prev = set_compression_jpeg_only(c, st)
        self.assertEqual(prev, 0x13)
        self.assertEqual(st.properties[0x5004]["current"], 3)
        self.assertTrue(restore_compression_setting(c, st, prev))
        self.assertEqual(st.properties[0x5004]["current"], 0x13)

        # Fail-closed when no pure-JPEG enum is advertised
        st_none = _FakeSettings({0x5004: {"current": 0x13, "enabled": 1, "datatype": 2, "values": [0x10, 0x13]}})
        c.drv = _CompDrv(st_none)
        self.assertIsNone(set_compression_jpeg_only(c, st_none))

    def test_capture_still_adaptive_partial_chunk_and_mf_af_hold(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            payload_bytes = bytes((i % 251 for i in range(900_000)))

            class _PartialDrv:
                def __init__(self):
                    self.partial_wants = []
                    self.fail_once = True
                def sendWriteCommand(self, op, params, payload):
                    pass
                def sendReadCommand(self, op, params):
                    if op == 0x1008:
                        name = "DSC00002.ARW\x00".encode("utf-16-le")
                        return 0x2001, struct.pack("<II", 0, 0) + struct.pack("<I", len(payload_bytes)) + bytes(40) + bytes([len("DSC00002.ARW") + 1]) + name
                    if op == 0x101B:
                        _, off, want = params
                        self.partial_wants.append(want)
                        if self.fail_once and off > 0:
                            self.fail_once = False
                            raise RuntimeError("Simulated pipe error")
                        part = payload_bytes[off : off + want]
                        if off + len(part) >= len(payload_bytes):
                            mf_settings.properties[0xD215]["current"] = 0x0000
                        return 0x2001, part
                    return 0x2005, b""

            class _PartialClient:
                def __init__(self):
                    self.udev = object()
                    self.drv = _PartialDrv()
                    self.drains = 0
                def drain_events(self):
                    self.drains += 1

            c = _PartialClient()
            mf_settings = _FakeSettings({0xD215: {"current": 0x8001}, 0x500A: {"current": 1}})
            pulled = capture_still_objects(c, mf_settings, tmp, "00_stock", af_hold_s=0.0, partial_chunk_bytes=524288)
            self.assertEqual(len(pulled), 1)
            self.assertEqual((tmp / "00_stock.arw").read_bytes(), payload_bytes)
            # First partial request is 512 KiB; after simulated failure it steps down to 256 KiB
            self.assertEqual(c.drv.partial_wants[0], 524288)
            self.assertIn(262144, c.drv.partial_wants)
            self.assertLessEqual(c.drains, 9)

    def test_lockstep_s1_wake_and_slot0_before_acros(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            order_log: list[str] = []

            class _OrderClient(_FakeClient):
                def __init__(self):
                    super().__init__(accept_scheme="focus-awbl")
                    self.orig_send = self.drv.sendWriteCommand
                    self.drv.sendWriteCommand = self._wrapped_send
                def _wrapped_send(self, op, params, payload):
                    code = params[0]
                    val = struct.unpack("<H", payload)[0]
                    if code == PTP_CTRL_S1 and val == 2:
                        order_log.append("S1_PRESS")
                    elif code == PTP_CTRL_FOCUS_NEAR and val == 2:
                        order_log.append("KNOCK")
                    elif code == PTP_CTRL_AWBL and val == 2:
                        order_log.append("STEP")
                    return self.orig_send(op, params, payload)

            client = _OrderClient()
            # Track capture_still_objects calls via monkeypatch-style wrapper
            import tools.research.filmsim_auto_eval as mod
            orig_cap = mod.capture_still_objects
            def _fake_cap(c, st, out_d, stem, **kw):
                order_log.append(f"STILL_{stem}")
                (out_d / f"{stem}.arw").write_bytes(b"FAKEARW")
                return [{"file": f"{stem}.arw", "bytes": 7}]
            mod.capture_still_objects = _fake_cap
            try:
                mpath = run_lockstep_capture(
                    tmp,
                    mode="stills",
                    settle_s=0.0,
                    trigger="focus-awbl",
                    capture_stills=True,
                    still_slots={0},
                    wake_s1=True,
                    client_override=client,
                    settings_override=_FakeSettings({0xD21E: {"current": 400}, 0x5005: {"current": 4}}),
                )
            finally:
                mod.capture_still_objects = orig_cap

            self.assertEqual(order_log[0], "S1_PRESS")
            # Slot 0 still must be captured BEFORE the first STEP to Acros
            self.assertLess(order_log.index("STILL_00_stock"), order_log.index("STEP"))
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            self.assertEqual(manifest["frames"][0]["still_objects"][0]["file"], "00_stock.arw")

    def test_background_parity_renderer_reuses_prerendered_pngs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            slots = self._build_synthetic_set(tmp)
            arw = tmp / "00_stock.arw"
            arw.write_bytes(b"FAKEARW")
            render_calls = []
            compare_calls = []

            def _fake_cli(args):
                if args[0] == "render":
                    render_calls.append(args)
                    out_p = Path(args[args.index("--output") + 1])
                    out_p.write_bytes(b"PNG")
                elif args[0] == "compare":
                    compare_calls.append(args)
                    out_p = Path(args[args.index("--output") + 1])
                    out_p.write_text(json.dumps({"metrics": {"mean_de2000": 1.1, "p95_de2000": 2.0}}), encoding="utf-8")

            bg = BackgroundParityRenderer(tmp, target="a7c_203", mode="photo", cli_runner=_fake_cli)
            bg.start(arw)
            pre = bg.wait()
            self.assertGreaterEqual(len(pre), 6)
            prior_renders = len(render_calls)

            summary = run_bionz_parity(tmp, target="a7c_203", mode="photo", cli_runner=_fake_cli, pre_rendered=pre)
            # Only slot 14 (Stock_Restore, not pre-rendered in 0..13) should render; slots 0,1,3,6,7,12,13 reuse pre_rendered!
            self.assertEqual(len(render_calls) - prior_renders, 1)
            self.assertEqual(len(compare_calls), len(slots))
            self.assertAlmostEqual(summary["avg_mean_de2000"], 1.1)

    def test_keepalive_bounded_ticks(self) -> None:
        class _KaClient:
            def __init__(self):
                self.drv = _FakeDriver()
        class _KaSettings:
            def __init__(self):
                self.refreshes = 0
            def refresh(self):
                self.refreshes += 1

        c = _KaClient()
        st = _KaSettings()
        ticks = run_keepalive(interval_s=0.0, s1_nudge=True, max_ticks=2, client_override=c, settings_override=st)
        self.assertEqual(ticks, 2)
        self.assertEqual(st.refreshes, 2)
        s1_calls = [call for call in c.drv.calls if call[1] == PTP_CTRL_S1]
        self.assertEqual(len(s1_calls), 4)  # 2 ticks * (press + release)


    def test_movie_pp8_preserves_auto_wb_in_auto_lock(self) -> None:
        class _Pp8Settings:
            def __init__(self):
                self.properties = {
                    0xD21E: {"current": 0xFFFFFF, "enabled": 1, "access": 0, "datatype": 6, "values": [0xFFFFFF, 100, 400, 800]},
                    0x5005: {"current": 2, "enabled": 1, "access": 1, "datatype": 4, "values": [2, 4, 6]},
                    0x500A: {"current": 0x8005, "enabled": 1, "access": 1, "datatype": 4, "values": [1, 2, 0x8005]},
                }
            def refresh(self):
                pass
            def apply(self, name, value):
                assert name == "iso"
                self.properties[0xD21E]["current"] = value

        class _Pp8Drv:
            def __init__(self, st):
                self.st = st
            def sendWriteCommand(self, op, params, payload):
                code = params[0]
                if op == 0x9205:
                    self.st.properties[code]["current"] = struct.unpack("<H", payload)[0]
                    return 0x2001
                return 0x2005

        class _C:
            def __init__(self, drv):
                self.drv = drv

        st = _Pp8Settings()
        c = _C(_Pp8Drv(st))
        lock = auto_lock_camera_controls(c, st, lock_wb=False)
        self.assertEqual(lock["applied"], {"iso": 400, "focus_mode": 1})
        self.assertEqual(st.properties[0x5005]["current"], 2)  # Auto WB preserved
        self.assertEqual(st.properties[0xD21E]["current"], 400)
        self.assertEqual(st.properties[0x500A]["current"], 1)

    def test_wifi_push_mod_loopback_tcp(self) -> None:
        import gzip
        import socket
        import threading
        from tools.native_camera.mlv2.flash_a7c_fast import wifi_push_mod

        received = bytearray()
        ready = threading.Event()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def _accept():
            ready.set()
            conn, _ = srv.accept()
            with conn:
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    received.extend(chunk)
            srv.close()

        t = threading.Thread(target=_accept, daemon=True)
        t.start()
        ready.wait(timeout=2.0)

        with tempfile.TemporaryDirectory() as tmp:
            mod_path = Path(tmp) / "FilmSimulations.mod"
            raw_mod = b"SMOD" + struct.pack("<II", 2, 0) + (b"\xAA" * 256)
            mod_path.write_bytes(raw_mod)
            sent_name, sent_len, _ = wifi_push_mod(
                mod_path,
                f"127.0.0.1:{port}",
                auto_on=True,
                use_gzip=True,
                timeout_s=2.0,
            )

        t.join(timeout=2.0)
        self.assertEqual(sent_name, "FilmSimulations.mod.gz")
        nl = received.index(b"\n")
        self.assertEqual(received[:nl], b"FilmSimulations.mod.gz")
        gz_payload = bytes(received[nl + 1:])
        self.assertEqual(len(gz_payload), sent_len)
        decompressed = gzip.decompress(gz_payload)
        self.assertEqual(len(decompressed), len(raw_mod))
        self.assertEqual(decompressed[:4], b"SMOD")
        flags = struct.unpack_from("<I", decompressed, 8)[0]
        self.assertEqual(flags & 0x08, 0x08)


    def test_parse_exposure_and_wb_specs(self) -> None:
        from tools.research.filmsim_auto_eval import (
            SONY_WB_COLOR_TEMP,
            parse_fnumber_spec,
            parse_shutter_spec,
            parse_wb_spec,
            shutter_to_seconds,
        )
        sh = parse_shutter_spec("1/50")
        self.assertEqual(sh, (1 << 16) | 50)
        self.assertAlmostEqual(shutter_to_seconds(sh), 0.02, places=6)
        self.assertEqual(parse_shutter_spec("2s"), (2 << 16) | 1)
        self.assertEqual(parse_fnumber_spec("f/4.0"), 400)
        self.assertEqual(parse_fnumber_spec("1.8"), 180)
        self.assertEqual(parse_wb_spec("auto"), (2, None))
        self.assertEqual(parse_wb_spec("daylight"), (4, None))
        self.assertEqual(parse_wb_spec("4500K"), (SONY_WB_COLOR_TEMP, 4500))

    def test_apply_camera_profile_and_restore_stepped_and_direct(self) -> None:
        from tools.research.filmsim_auto_eval import (
            SONY_PROP_COLOR_TEMP,
            SONY_PROP_FNUMBER,
            SONY_PROP_ISO,
            SONY_PROP_SHUTTER,
            SONY_PROP_WB,
            SONY_WB_COLOR_TEMP,
            apply_camera_profile,
        )
        isos = [100, 200, 400, 800, 1600]
        fns = [180, 280, 400, 560]
        shs = [(1 << 16) | 30, (1 << 16) | 50, (1 << 16) | 60, (1 << 16) | 125, (1 << 16) | 250]

        class _SyncSettings:
            def __init__(self):
                self.properties = {
                    SONY_PROP_ISO: {"current": 400, "enabled": 1, "access": 0, "datatype": 6, "values": []},
                    SONY_PROP_FNUMBER: {"current": 180, "enabled": 1, "access": 0, "datatype": 4, "values": []},
                    SONY_PROP_SHUTTER: {"current": (1 << 16) | 250, "enabled": 1, "access": 0, "datatype": 6, "values": []},
                    SONY_PROP_WB: {"current": 2, "enabled": 1, "access": 1, "datatype": 4, "values": [2, 4, SONY_WB_COLOR_TEMP]},
                    SONY_PROP_COLOR_TEMP: {"current": 5500, "enabled": 0, "access": 1, "datatype": 4, "values": []},
                }
            def refresh(self):
                self.properties[SONY_PROP_COLOR_TEMP]["enabled"] = (
                    1 if self.properties[SONY_PROP_WB]["current"] == SONY_WB_COLOR_TEMP else 0
                )

        class _SyncDrv:
            def __init__(self, st):
                self.st = st
            def sendWriteCommand(self, op, params, payload):
                code = params[0]
                if op == 0x9207:
                    step = struct.unpack("<b", payload)[0]
                    seq = {SONY_PROP_ISO: isos, SONY_PROP_FNUMBER: fns, SONY_PROP_SHUTTER: shs}.get(code)
                    if seq is None:
                        return 0x2005
                    idx = seq.index(self.st.properties[code]["current"])
                    nxt = max(0, min(len(seq) - 1, idx + step))
                    self.st.properties[code]["current"] = seq[nxt]
                    return 0x2001
                if op == 0x9205:
                    val = struct.unpack("<H", payload)[0]
                    self.st.properties[code]["current"] = val
                    return 0x2001
                return 0x2005

        class _C:
            def __init__(self, drv):
                self.drv = drv

        st = _SyncSettings()
        c = _C(_SyncDrv(st))
        prof = {
            "iso": 800,
            "fnumber": 400,
            "shutter": (1 << 16) | 50,
            "wb": SONY_WB_COLOR_TEMP,
            "color_temp": 4200,
        }
        sync = apply_camera_profile(c, st, prof, timeout_s=0.5)
        self.assertEqual(sync["applied"], prof)
        self.assertEqual(st.properties[SONY_PROP_ISO]["current"], 800)
        self.assertEqual(st.properties[SONY_PROP_FNUMBER]["current"], 400)
        self.assertEqual(st.properties[SONY_PROP_SHUTTER]["current"], (1 << 16) | 50)
        self.assertEqual(st.properties[SONY_PROP_WB]["current"], SONY_WB_COLOR_TEMP)
        self.assertEqual(st.properties[SONY_PROP_COLOR_TEMP]["current"], 4200)

        warns = restore_camera_controls(c, st, sync)
        self.assertEqual(warns, [])
        self.assertEqual(st.properties[SONY_PROP_ISO]["current"], 400)
        self.assertEqual(st.properties[SONY_PROP_FNUMBER]["current"], 180)
        self.assertEqual(st.properties[SONY_PROP_SHUTTER]["current"], (1 << 16) | 250)
        self.assertEqual(st.properties[SONY_PROP_WB]["current"], 2)

    def test_auto_lock_wb_timeout_still_records_original_for_restore(self) -> None:
        class _SlowWbSettings:
            def __init__(self):
                self.properties = {
                    0xD21E: {"current": 800, "enabled": 1, "access": 0, "datatype": 6, "values": []},
                    0x5005: {"current": 2, "enabled": 1, "access": 1, "datatype": 4, "values": [2, 4]},
                    0x500A: {"current": 1, "enabled": 1, "access": 1, "datatype": 4, "values": [1, 2]},
                }
            def refresh(self):
                pass

        class _SlowWbDrv:
            def __init__(self):
                self.writes = []
            def sendWriteCommand(self, op, params, payload):
                self.writes.append((op, params[0], struct.unpack("<H", payload)[0]))
                return 0x2001  # accepted, but readback stays stale during timeout

        class _C:
            def __init__(self, drv):
                self.drv = drv

        st = _SlowWbSettings()
        drv = _SlowWbDrv()
        c = _C(drv)
        lock = auto_lock_camera_controls(c, st, lock_wb=True)
        self.assertEqual(lock["originals"].get("wb"), 2)
        self.assertTrue(any("WB -> 4" in w for w in lock["warnings"]))
        # Simulate WB=4 taking effect late, then verify restore_camera_controls sends WB -> 2
        st.properties[0x5005]["current"] = 4
        restore_camera_controls(c, st, lock)
        self.assertTrue(any(w == (0x9205, 0x5005, 2) for w in drv.writes))


    def test_multi_body_pid_and_flash_config_resolution(self) -> None:
        from tools.research.ptp_liveview_client import SonyLibusbPTPLiveView, resolve_pc_remote_pid
        from tools.native_camera.mlv2.flash_ram_fast import resolve_flash_config

        self.assertEqual(resolve_pc_remote_pid("a7c_203"), 0x0D2B)
        self.assertEqual(resolve_pc_remote_pid("a6400"), 0x0CAA)
        self.assertEqual(resolve_pc_remote_pid("ilce_7rm4a"), 0x0D9F)
        self.assertIsNone(resolve_pc_remote_pid("ilce_7m3"))

        self.assertIsNone(SonyLibusbPTPLiveView().pid)
        self.assertEqual(SonyLibusbPTPLiveView(target="a6400").pid, 0x0CAA)
        self.assertEqual(SonyLibusbPTPLiveView(pid=0x0D9F).pid, 0x0D9F)

        c_a7c = resolve_flash_config("a7c_203")
        self.assertEqual(c_a7c.msc_pid, 0x0D29)
        self.assertEqual(c_a7c.pc_remote_pid, 0x0D2B)
        self.assertTrue(c_a7c.default_mod.as_posix().endswith("mods/ilce_7c_203/FilmSimulations.mod"))

        c_a6400 = resolve_flash_config("a6400")
        self.assertEqual(c_a6400.msc_pid, 0x0CA8)
        self.assertEqual(c_a6400.pc_remote_pid, 0x0CAA)
        self.assertTrue(c_a6400.default_mod.as_posix().endswith("mods/film_sims/FilmSimulations.mod"))

        c_a7m3 = resolve_flash_config("ilce_7m3")
        self.assertEqual(c_a7m3.msc_pid, 0x0C02)
        self.assertIsNone(c_a7m3.pc_remote_pid)
        self.assertTrue(c_a7m3.default_mod.as_posix().endswith("mods/ilce_7m3/FilmSimulations.mod"))




    def test_a6400_pc_remote_switch_shell_cmd(self):
        from tools.research.a6400_pc_remote_switch import build_switch_shell_cmd

        cmd_a2 = build_switch_shell_cmd(mode="a2", delay_s=2)
        self.assertIn("install-a2", cmd_a2)
        self.assertIn("usb_pc_remote_discon", cmd_a2)
        self.assertIn("usb_pc_remote_reconn", cmd_a2)
        self.assertIn("restore-ev", cmd_a2)
        self.assertTrue(cmd_a2.endswith("&"))

        cmd_a1 = build_switch_shell_cmd(mode="a1")
        self.assertIn("install-a1", cmd_a1)
        self.assertNotIn("usb_pc_remote_discon", cmd_a1)
        with self.assertRaises(ValueError):
            build_switch_shell_cmd(mode="bad")


if __name__ == "__main__":
    unittest.main()
