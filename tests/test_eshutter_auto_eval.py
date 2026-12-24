"""Offline unit tests for tools.research.eshutter_auto_eval."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

try:
    import numpy as np
    from tests.test_arw_linearity_check import _write_synthetic_arw
    from tools.research.eshutter_auto_eval import (
        SONY_PROP_EXPOSURE_MODE,
        SONY_PROP_FOCUS_MODE,
        SONY_PROP_SHUTTER,
        format_shutter_raw,
        main,
        parse_shutter_spec,
        probe_shutter_ceiling,
        run_sweep,
        shutter_to_seconds,
    )
    HAVE_NUMPY = True
except ImportError:
    np = None  # type: ignore[assignment]
    HAVE_NUMPY = False
    SONY_PROP_EXPOSURE_MODE = 0x500E
    SONY_PROP_FOCUS_MODE = 0x500A
    SONY_PROP_SHUTTER = 0xD20D


class _FakeDriver:
    def sendWriteCommand(self, opcode: int, params: list[int], payload: bytes) -> int:
        return 0x2001


class _FakeClient:
    def __init__(self) -> None:
        self.drv = _FakeDriver()

    def close(self) -> None:
        pass


class _FakeSettings:
    def __init__(self, shutter_raw: int, supported: list[str], exp_mode: int = 1) -> None:
        self.supported = [parse_shutter_spec(s) for s in supported]
        self.idx = self.supported.index(shutter_raw)
        self.properties = {
            SONY_PROP_SHUTTER: {"current": shutter_raw, "enabled": 1},
            SONY_PROP_EXPOSURE_MODE: {"current": exp_mode, "enabled": 1},
            SONY_PROP_FOCUS_MODE: {"current": 1, "enabled": 1},
        }

    def refresh(self) -> None:
        self.properties[SONY_PROP_SHUTTER]["current"] = self.supported[self.idx]

    def step(self, step_dir: int) -> int:
        # Sony 0xD20D polarity: +1 -> faster (higher idx), -1 -> slower (lower idx)
        new_idx = max(0, min(len(self.supported) - 1, self.idx + step_dir))
        self.idx = new_idx
        self.refresh()
        return self.supported[self.idx]


def _make_step_fn(settings: _FakeSettings):
    def _step(client, st, code, target_val, *, key_fn=float, max_steps=48, session_box=None):
        cur = settings.properties[code]["current"]
        if cur == target_val:
            return cur, 0
        tgt_k = float(key_fn(target_val))
        cur_k = float(key_fn(cur))
        step_dir = -1 if tgt_k > cur_k else 1
        net = 0
        for _ in range(max_steps):
            nxt = settings.step(step_dir)
            if nxt == cur:
                break
            net += step_dir
            cur = nxt
            if abs(float(key_fn(cur)) - tgt_k) < 0.05:
                break
        return cur, net
    return _step


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed")
class TestEShutterAutoEval(unittest.TestCase):
    def test_full_hands_free_sweep_passes_to_1_16000(self) -> None:
        speeds = ["1/1000", "1/2000", "1/4000", "1/8000", "1/16000"]
        client = _FakeClient()
        st = _FakeSettings(parse_shutter_spec("1/1000"), speeds)

        def fake_capture(c, s, out_dir, stem, **kwargs):
            cur_raw = s.properties[SONY_PROP_SHUTTER]["current"]
            den = cur_raw & 0xFFFF
            sig = int(round(8000 * (1000 / den)))  # 1/2000->4000, 1/4000->2000, 1/8000->1000, 1/16000->500
            p = pathlib.Path(out_dir) / f"{stem}.ARW"
            _write_synthetic_arw(p, np.full((64, 64), 512 + sig, dtype=np.uint16), exposure_den=den)
            return [{"file": p.name, "bytes": p.stat().st_size}]

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp) / "run1"
            receipt = run_sweep(
                client, st, out_dir,
                speeds=("1/2000", "1/4000", "1/8000", "1/16000"),
                settle_s=0.0,
                capture_fn=fake_capture,
                step_fn=_make_step_fn(st),
            )
            self.assertTrue(receipt["overall_pass"])
            self.assertTrue(receipt["all_reached"])
            self.assertTrue(receipt["flicker_check"]["ok"])
            self.assertEqual(receipt["arw_report"]["verified_max_speed"], "1/16000")
            self.assertEqual(format_shutter_raw(st.properties[SONY_PROP_SHUTTER]["current"]), "1/1000")
            self.assertTrue((out_dir / "receipt.json").exists())
            self.assertTrue((out_dir / "report.md").exists())

    def test_camera_clamped_at_1_4000_stops_and_reports(self) -> None:
        client = _FakeClient()
        st = _FakeSettings(parse_shutter_spec("1/2000"), ["1/2000", "1/4000"])

        def fake_capture(c, s, out_dir, stem, **kwargs):
            cur_raw = s.properties[SONY_PROP_SHUTTER]["current"]
            den = cur_raw & 0xFFFF
            sig = int(round(4000 * (2000 / den)))
            p = pathlib.Path(out_dir) / f"{stem}.ARW"
            _write_synthetic_arw(p, np.full((64, 64), 512 + sig, dtype=np.uint16), exposure_den=den)
            return [{"file": p.name, "bytes": p.stat().st_size}]

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp) / "run_clamped"
            receipt = run_sweep(
                client, st, out_dir,
                speeds=("1/2000", "1/4000", "1/8000", "1/16000"),
                settle_s=0.0,
                capture_fn=fake_capture,
                step_fn=_make_step_fn(st),
            )
            self.assertFalse(receipt["overall_pass"])
            self.assertFalse(receipt["all_reached"])
            self.assertFalse(receipt["sweep"][2]["reached"])
            self.assertFalse(receipt["sweep"][3]["reached"])
            self.assertEqual(format_shutter_raw(st.properties[SONY_PROP_SHUTTER]["current"]), "1/2000")

    def test_flicker_check_detects_unstable_light(self) -> None:
        client = _FakeClient()
        st = _FakeSettings(parse_shutter_spec("1/4000"), ["1/4000", "1/8000"])
        fl_calls = [0]

        def fake_capture(c, s, out_dir, stem, **kwargs):
            cur_raw = s.properties[SONY_PROP_SHUTTER]["current"]
            den = cur_raw & 0xFFFF
            if stem.startswith("flicker_"):
                fl_calls[0] += 1
                sig = 2000 if fl_calls[0] == 1 else 1560  # ~0.36 EV jump
            else:
                sig = 2000 if den == 4000 else 1000
            p = pathlib.Path(out_dir) / f"{stem}.ARW"
            _write_synthetic_arw(p, np.full((64, 64), 512 + sig, dtype=np.uint16), exposure_den=den)
            return [{"file": p.name, "bytes": p.stat().st_size}]

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp) / "run_flicker"
            receipt = run_sweep(
                client, st, out_dir,
                speeds=("1/4000", "1/8000"),
                settle_s=0.0,
                capture_fn=fake_capture,
                step_fn=_make_step_fn(st),
            )
            self.assertFalse(receipt["flicker_check"]["ok"])
            self.assertTrue(any("FLICKER_WARNING" in w for w in receipt["warnings"]))

    def test_probe_shutter_ceiling_restores_original(self) -> None:
        client = _FakeClient()
        st = _FakeSettings(parse_shutter_spec("1/250"), ["1/250", "1/2000", "1/4000", "1/8000", "1/16000"])
        res = probe_shutter_ceiling(client, st, max_target="1/32000", step_fn=_make_step_fn(st))
        self.assertEqual(res["actual"], "1/16000")
        self.assertFalse(res["reached"])
        self.assertEqual(format_shutter_raw(st.properties[SONY_PROP_SHUTTER]["current"]), "1/250")

    def test_score_subcommand_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            for idx, (den, sig) in enumerate([(4000, 2000), (8000, 1000)]):
                _write_synthetic_arw(d / f"s{idx}.ARW", np.full((64, 64), 512 + sig, dtype=np.uint16), exposure_den=den)
            out_json = d / "score.json"
            rc = main(["score", "--dir", str(d), "--json-out", str(out_json)])
            self.assertEqual(rc, 0)
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(loaded["all_passed"])


if __name__ == "__main__":
    unittest.main()
