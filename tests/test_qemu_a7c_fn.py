"""Fail-closed controls for the A7C Fn replay. No QEMU or firmware required."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tools.research import qemu_a7c_fn as probe


class FnReplayTest(unittest.TestCase):
    def test_panel_uses_only_the_reported_scanlines(self):
        header = b"P6\n640 480\n255\n"
        stride = 640 * 3
        pixels = bytearray(stride * 480)
        pixels[190 * stride:350 * stride] = b"\x91" * (160 * stride)
        self.assertEqual(probe.panel_digest(header + pixels),
                         hashlib.sha256(b"\x91" * (160 * stride)).hexdigest())
        with self.assertRaises(ValueError):
            probe.panel_digest(header + pixels[:-1])

    def test_no_input_if_shooting_view_is_unknown(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            qmp = Mock()

            def screenshot(command, args):
                self.assertEqual(command, "screendump")
                Path(args["filename"]).write_bytes(b"P6\n640 480\n255\n" + bytes(640 * 480 * 3))

            qmp.request.side_effect = screenshot
            observations = []
            with self.assertRaisesRegex(ValueError, "starting view"):
                probe.replay(qmp, out, observations)
            self.assertFalse(observations[0]["matched"])
            self.assertTrue((out / "control.ppm").is_file())

    def test_releases_half_press_on_observation_timeout(self):
        qmp = Mock()
        with patch.object(probe, "observe", side_effect=[None, None, None, TimeoutError]):
            with self.assertRaises(TimeoutError):
                probe.replay(qmp, Path("."), [])
        edges = [args[1]["events"][0]["data"]["down"]
                 for args, _ in qmp.request.call_args_list if args[0] == "input-send-event"]
        self.assertEqual(edges, [True, False])
