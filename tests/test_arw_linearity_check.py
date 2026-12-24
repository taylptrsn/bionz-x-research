"""Unit tests for tools.research.arw_linearity_check using synthetic TIFF/ARW fixtures."""
from __future__ import annotations

import json
import pathlib
import struct
import tempfile
import unittest

try:
    import numpy as np
    from tools.research.arw_linearity_check import (
        TAG_BITS_PER_SAMPLE,
        TAG_BLACK_LEVEL,
        TAG_COMPRESSION,
        TAG_EXIF_IFD,
        TAG_EXPOSURE_TIME,
        TAG_F_NUMBER,
        TAG_HEIGHT,
        TAG_ISO,
        TAG_MODEL,
        TAG_SONY_CURVE,
        TAG_STRIP_BYTE_COUNTS,
        TAG_STRIP_OFFSETS,
        TAG_SUB_IFDS,
        TAG_WHITE_LEVEL,
        TAG_WIDTH,
        analyze_series,
        main,
    )
    HAVE_NUMPY = True
except ImportError:
    np = None  # type: ignore[assignment]
    HAVE_NUMPY = False


def _pack_ifd(entries: list[tuple[int, int, int, bytes]], data_start: int) -> tuple[bytes, bytes, list[tuple[int, int]]]:
    """Pack a little-endian TIFF IFD; returns (ifd_bytes, extra_data_bytes, patch_offsets)."""
    entries_sorted = sorted(entries, key=lambda e: e[0])
    ifd = bytearray(struct.pack("<H", len(entries_sorted)))
    extra = bytearray()
    cur_off = data_start + 2 + len(entries_sorted) * 12 + 4
    for tag, typ, cnt, payload in entries_sorted:
        if len(payload) <= 4:
            ifd += struct.pack("<HHI", tag, typ, cnt) + payload.ljust(4, b"\x00")
        else:
            ifd += struct.pack("<HHII", tag, typ, cnt, cur_off)
            extra += payload
            cur_off += len(payload)
    ifd += struct.pack("<I", 0)
    return bytes(ifd), bytes(extra), []


def _write_synthetic_arw(
    path: pathlib.Path,
    pixels: np.ndarray,
    exposure_den: int,
    f_num_10: int = 28,
    iso: int = 100,
    black_level: int = 512,
    white_level: int = 16383,
    compression: int = 1,
    bps: int = 16,
    sony_curve: tuple[int, int, int, int] | None = None,
) -> None:
    h, w = pixels.shape
    raw_bytes = pixels.astype("<u2").tobytes() if compression == 1 else pixels.astype(np.uint8).tobytes()

    # Fixed offsets: header(8) -> IFD0(8..256) -> ExifIFD(256..512) -> SubIFD(512..768) -> pixel data(1024..)
    exif_off = 256
    sub_off = 512
    pix_off = 1024

    ifd0_entries = [
        (TAG_MODEL, 2, 8, b"ILCE-7C\x00"),
        (TAG_SUB_IFDS, 4, 1, struct.pack("<I", sub_off)),
        (TAG_EXIF_IFD, 4, 1, struct.pack("<I", exif_off)),
    ]
    ifd0_b, ifd0_extra, _ = _pack_ifd(ifd0_entries, 8)

    exif_entries = [
        (TAG_EXPOSURE_TIME, 5, 1, struct.pack("<II", 1, exposure_den)),
        (TAG_F_NUMBER, 5, 1, struct.pack("<II", f_num_10, 10)),
        (TAG_ISO, 3, 1, struct.pack("<H", iso)),
    ]
    exif_b, exif_extra, _ = _pack_ifd(exif_entries, exif_off)

    sub_entries = [
        (TAG_WIDTH, 4, 1, struct.pack("<I", w)),
        (TAG_HEIGHT, 4, 1, struct.pack("<I", h)),
        (TAG_BITS_PER_SAMPLE, 3, 1, struct.pack("<H", bps)),
        (TAG_COMPRESSION, 3, 1, struct.pack("<H", compression)),
        (TAG_STRIP_OFFSETS, 4, 1, struct.pack("<I", pix_off)),
        (TAG_STRIP_BYTE_COUNTS, 4, 1, struct.pack("<I", len(raw_bytes))),
        (TAG_BLACK_LEVEL, 4, 1, struct.pack("<I", black_level)),
        (TAG_WHITE_LEVEL, 4, 1, struct.pack("<I", white_level)),
    ]
    if sony_curve is not None:
        sub_entries.append((TAG_SONY_CURVE, 3, 4, struct.pack("<4H", *sony_curve)))
    sub_b, sub_extra, _ = _pack_ifd(sub_entries, sub_off)

    buf = bytearray(pix_off + len(raw_bytes))
    buf[0:8] = struct.pack("<2sHI", b"II", 42, 8)
    buf[8 : 8 + len(ifd0_b)] = ifd0_b
    buf[8 + len(ifd0_b) : 8 + len(ifd0_b) + len(ifd0_extra)] = ifd0_extra
    buf[exif_off : exif_off + len(exif_b)] = exif_b
    buf[exif_off + len(exif_b) : exif_off + len(exif_b) + len(exif_extra)] = exif_extra
    buf[sub_off : sub_off + len(sub_b)] = sub_b
    buf[sub_off + len(sub_b) : sub_off + len(sub_b) + len(sub_extra)] = sub_extra
    buf[pix_off : pix_off + len(raw_bytes)] = raw_bytes
    path.write_bytes(bytes(buf))


def _encode_arw2_flat_image(width: int, height: int, val_11bit: int) -> np.ndarray:
    """Encode a constant 11-bit value into Sony ARW2 16-byte blocks."""
    assert width % 16 == 0
    # max_val=val_11bit, min_val=val_11bit, imax=0, imin=1, all 14 deltas = 0 -> lo_q = max | (min << 11) | (0 << 22) | (1 << 26)
    lo_q = (val_11bit & 0x7FF) | ((val_11bit & 0x7FF) << 11) | (0 << 22) | (1 << 26)
    blk = struct.pack("<QQ", lo_q, 0)
    n_blocks = height * (width // 16)
    return np.frombuffer(blk * n_blocks, dtype=np.uint8).reshape((height, width))


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed")
class TestArwLinearityCheck(unittest.TestCase):
    def test_linear_series_passes_to_1_16000(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            for idx, (den, sig) in enumerate([(2000, 4000), (4000, 2000), (8000, 1000), (16000, 500)]):
                img = np.full((64, 64), 512 + sig, dtype=np.uint16)
                _write_synthetic_arw(d / f"DSC0000{idx}.ARW", img, exposure_den=den)

            rep = analyze_series(list(d.glob("*.ARW")))
            self.assertTrue(rep["all_passed"])
            self.assertEqual(rep["verified_max_speed"], "1/16000")
            self.assertEqual(len(rep["steps"]), 3)
            for s in rep["steps"]:
                self.assertAlmostEqual(s["measured_ev"], 1.0, places=3)
                self.assertTrue(s["linear_ok"])

    def test_fake_exif_clamped_1_8000_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            for idx, (den, sig) in enumerate([(2000, 4000), (4000, 2000), (8000, 2000)]):
                img = np.full((64, 64), 512 + sig, dtype=np.uint16)
                _write_synthetic_arw(d / f"DSC0000{idx}.ARW", img, exposure_den=den)

            rep = analyze_series(list(d.glob("*.ARW")))
            self.assertFalse(rep["all_passed"])
            self.assertEqual(rep["verified_max_speed"], "1/4000")
            self.assertFalse(rep["steps"][1]["linear_ok"])

    def test_banding_gradient_fails_uniformity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            _write_synthetic_arw(d / "a.ARW", np.full((80, 64), 512 + 2000, dtype=np.uint16), exposure_den=4000)
            banded = np.full((80, 64), 512 + 1000, dtype=np.uint16)
            banded[48:, :] = 512 + 500  # 1.0 EV drop in bottom band
            _write_synthetic_arw(d / "b.ARW", banded, exposure_den=8000)

            rep = analyze_series(list(d.glob("*.ARW")))
            self.assertFalse(rep["all_passed"])
            self.assertEqual(rep["verified_max_speed"], "1/4000")
            self.assertFalse(rep["frames"][1]["uniform_ok"])

    def test_saturated_frame_fails_linearity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            _write_synthetic_arw(d / "a.ARW", np.full((64, 64), 16000, dtype=np.uint16), exposure_den=2000)
            _write_synthetic_arw(d / "b.ARW", np.full((64, 64), 8000, dtype=np.uint16), exposure_den=4000)

            rep = analyze_series(list(d.glob("*.ARW")))
            self.assertFalse(rep["all_passed"])
            self.assertTrue(rep["frames"][0]["saturated"])
            self.assertFalse(rep["steps"][0]["linear_ok"])

    def test_arw2_compressed_decoder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            # Identity-slope curve (4095, 4095, 4095, 4095) -> lut[i] = i; 11-bit val << 1 -> 12-bit
            # val_11bit = 1000 -> lin = 2000; val_11bit = 500 -> lin = 1000 (after black_level=200: 1800 -> 800)
            # Use black_level=0 for exact 2.0x ratio: 1000 -> 500
            for idx, (den, val11) in enumerate([(4000, 1000), (8000, 500)]):
                raw_blk = _encode_arw2_flat_image(64, 64, val11)
                _write_synthetic_arw(
                    d / f"arw2_{idx}.ARW",
                    raw_blk,
                    exposure_den=den,
                    black_level=0,
                    compression=32767,
                    bps=14,
                    sony_curve=(16380, 16380, 16380, 16380),
                )

            rep = analyze_series(list(d.glob("*.ARW")))
            self.assertTrue(rep["all_passed"])
            self.assertEqual(rep["verified_max_speed"], "1/8000")
            self.assertAlmostEqual(rep["steps"][0]["measured_ev"], 1.0, places=3)

    def test_cli_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            for idx, (den, sig) in enumerate([(4000, 2000), (8000, 1000)]):
                _write_synthetic_arw(d / f"s{idx}.ARW", np.full((64, 64), 512 + sig, dtype=np.uint16), exposure_den=den)
            out_json = d / "out.json"
            rc = main([str(d), "--json-out", str(out_json)])
            self.assertEqual(rc, 0)
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(loaded["all_passed"])
            self.assertEqual(loaded["verified_max_speed"], "1/8000")


if __name__ == "__main__":
    unittest.main()
