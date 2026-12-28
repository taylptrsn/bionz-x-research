"""Unit tests for tools.research.mp4_vui_patch and mp4_verify --check-vui."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.research.mp4_verify import parse_h264_sps, verify_mp4
from tools.research.mp4_vui_patch import patch_mp4_full_range_file, patch_sps_full_range

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_C0029 = ROOT / "artifacts" / "tests" / "a7c-mp4-parity-20261225" / "clips" / "C0029.MP4"
SAMPLE_C0035 = ROOT / "artifacts" / "tests" / "a7c-mp4-parity-20261225" / "clips" / "C0035.MP4"


def _minimal_sps_with_vui(full_range: int) -> bytes:
    """Construct a valid minimal Baseline H.264 SPS NAL with VUI video_full_range_flag."""
    bits: list[int] = []
    def put(v: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            bits.append((v >> i) & 1)
    def ue(v: int) -> None:
        val = v + 1
        blen = val.bit_length()
        for _ in range(blen - 1):
            bits.append(0)
        put(val, blen)

    put(66, 8)   # profile_idc = Baseline
    put(0, 8)    # constraint flags
    put(40, 8)   # level_idc = 4.0
    ue(0)        # sps_id
    ue(0)        # log2_max_frame_num_minus4
    ue(0)        # poc_type
    ue(0)        # log2_max_pic_order_cnt_lsb_minus4
    ue(1)        # max_num_ref_frames
    put(0, 1)    # gaps_in_frame_num
    ue(15)       # width_mbs-1
    ue(8)        # height_mbs-1
    put(1, 1)    # frame_mbs_only
    put(1, 1)    # direct_8x8_inference
    put(0, 1)    # frame_cropping
    put(1, 1)    # vui_parameters_present_flag
    put(0, 1)    # aspect_ratio_info_present_flag
    put(0, 1)    # overscan_info_present_flag
    put(1, 1)    # video_signal_type_present_flag
    put(5, 3)    # video_format = unspecified
    put(full_range, 1)
    put(1, 1)    # colour_description_present_flag
    put(1, 8)    # primaries = BT.709
    put(1, 8)    # transfer = BT.709
    put(1, 8)    # matrix = BT.709
    put(1, 1)    # rbsp stop bit
    while len(bits) % 8:
        bits.append(0)
    rbsp = bytes(int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8))
    return bytes([0x67]) + rbsp


class TestMp4VuiPatch(unittest.TestCase):
    def test_synthetic_sps_roundtrip_0_to_1_to_0(self):
        sps0 = _minimal_sps_with_vui(0)
        self.assertEqual(parse_h264_sps(sps0)["video_full_range_flag"], 0)
        sps1, old1, new1 = patch_sps_full_range(sps0, 1)
        self.assertEqual((old1, new1), (0, 1))
        self.assertEqual(len(sps1), len(sps0))
        self.assertEqual(parse_h264_sps(sps1)["video_full_range_flag"], 1)
        sps0b, old0, new0 = patch_sps_full_range(sps1, 0)
        self.assertEqual((old0, new0), (1, 0))
        self.assertEqual(sps0b, sps0)

    @unittest.skipUnless(SAMPLE_C0029.exists() and SAMPLE_C0035.exists(), "local A7C MP4 samples absent")
    def test_real_a7c_mp4_patch_copy_and_verify(self):
        self.assertEqual(verify_mp4(SAMPLE_C0029)["h264"]["video_full_range_flag"], 0)
        self.assertEqual(verify_mp4(SAMPLE_C0035)["h264"]["video_full_range_flag"], 1)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "C0029_fullrange.MP4"
            old_v, new_v = patch_mp4_full_range_file(SAMPLE_C0029, out, 1)
            self.assertEqual((old_v, new_v), (0, 1))
            self.assertEqual(out.stat().st_size, SAMPLE_C0029.stat().st_size)
            self.assertEqual(verify_mp4(out)["h264"]["video_full_range_flag"], 1)
            # Original untouched
            self.assertEqual(verify_mp4(SAMPLE_C0029)["h264"]["video_full_range_flag"], 0)


if __name__ == "__main__":
    unittest.main()
