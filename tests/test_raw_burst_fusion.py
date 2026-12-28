"""Unit tests with synthetic positive controls for tools.research.raw_burst_fusion."""
from __future__ import annotations

import math
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.research.raw_burst_fusion import (
    apply_flat_field_cfa,
    demosaic_preview_srgb,
    detect_defect_pixels_from_dark,
    estimate_shift_fft,
    evaluate_cfa_metrics,
    fuse_bracket_cfa,
    fuse_burst_cfa,
    merge_bayer_rggb,
    normalize_flat_field_cfa,
    repair_defect_pixels_cfa,
    split_bayer_rggb,
    validate_dark_frame,
    write_linear_rgb16_tiff,
)


def _make_textured_cfa(h: int = 256, w: int = 256, base: float = 0.2) -> np.ndarray:
    yy, xx = np.meshgrid(np.linspace(0, 1, h // 2), np.linspace(0, 1, w // 2), indexing="ij")
    # Non-periodic multi-scale Gaussian spots so phase correlation has a unique peak.
    tex = np.zeros_like(xx, dtype=np.float32)
    for cy, cx, s, amp in [
        (0.28, 0.31, 0.04, 0.25),
        (0.42, 0.67, 0.03, 0.30),
        (0.18, 0.55, 0.05, 0.20),
        (0.36, 0.44, 0.025, 0.35),
        (0.24, 0.72, 0.035, 0.22),
    ]:
        tex += amp * np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / (2.0 * s * s))
    plane = (base + tex).astype(np.float32)
    return merge_bayer_rggb(plane, plane, plane, plane)


class TestRawBurstFusion(unittest.TestCase):
    def test_split_merge_roundtrip(self):
        rng = np.random.default_rng(0)
        cfa = rng.random((64, 96), dtype=np.float32)
        r, g1, g2, b = split_bayer_rggb(cfa)
        self.assertTrue(np.array_equal(merge_bayer_rggb(r, g1, g2, b), cfa))

    def test_static_burst_sqrt_n_snr_gain(self):
        rng = np.random.default_rng(42)
        clean = np.full((128, 128), 0.15, dtype=np.float32)
        sigma = 0.02
        frames = [clean + rng.normal(0.0, sigma, clean.shape).astype(np.float32) for _ in range(8)]

        m1 = evaluate_cfa_metrics(frames[0])
        merged4, st4 = fuse_burst_cfa(frames[:4], tile_size=16, motion_sigma=5.0)
        m4 = evaluate_cfa_metrics(merged4)
        merged8, st8 = fuse_burst_cfa(frames, tile_size=16, motion_sigma=5.0)
        m8 = evaluate_cfa_metrics(merged8)

        # Ideal reduction factors: sqrt(4)=2.0x, sqrt(8)=2.828x.
        ratio4 = m1["flat_std_med"] / m4["flat_std_med"]
        ratio8 = m1["flat_std_med"] / m8["flat_std_med"]
        self.assertGreater(ratio4, 1.75)
        self.assertLess(ratio4, 2.30)
        self.assertGreater(ratio8, 2.40)
        self.assertLess(ratio8, 3.30)
        self.assertAlmostEqual(st4["mean_rejected_frac"], 0.0, places=3)
        self.assertAlmostEqual(st8["mean_rejected_frac"], 0.0, places=3)

    def test_shifted_burst_alignment_recovers_exact_shift(self):
        rng = np.random.default_rng(7)
        clean = _make_textured_cfa(256, 256, base=0.25)
        dy_true, dx_true = 4, -6  # Bayer cells (8, -12 px)
        shifted = np.roll(clean, shift=(dy_true * 2, dx_true * 2), axis=(0, 1))
        frames = [
            clean + rng.normal(0.0, 0.008, clean.shape).astype(np.float32),
            shifted + rng.normal(0.0, 0.008, clean.shape).astype(np.float32),
        ]
        # Verify FFT estimator directly on clean half-res luma.
        _, g1a, g2a, _ = split_bayer_rggb(clean)
        _, g1b, g2b, _ = split_bayer_rggb(shifted)
        dy_est, dx_est = estimate_shift_fft(0.5 * (g1a + g2a), 0.5 * (g1b + g2b))
        self.assertEqual((dy_est, dx_est), (-dy_true, -dx_true))

        merged, stats = fuse_burst_cfa(frames, tile_size=16, motion_sigma=5.0)
        self.assertEqual(stats["shifts_bayer_cells"][1], [-dy_true, -dx_true])
        err_single = float(np.mean(np.abs(frames[0][32:-32, 32:-32] - clean[32:-32, 32:-32])))
        err_merged = float(np.mean(np.abs(merged[32:-32, 32:-32] - clean[32:-32, 32:-32])))
        self.assertLess(err_merged, err_single * 0.85)

    def test_motion_rejection_prevents_ghosting(self):
        rng = np.random.default_rng(99)
        base = np.full((128, 128), 0.2, dtype=np.float32)
        f0 = base + rng.normal(0.0, 0.005, base.shape).astype(np.float32)
        f1 = base + rng.normal(0.0, 0.005, base.shape).astype(np.float32)
        # Insert a bright moving object in frame 1 (offset block).
        f1[32:64, 32:64] += 0.50

        merged, stats = fuse_burst_cfa([f0, f1], tile_size=16, motion_sigma=3.5)
        self.assertGreater(stats["mean_rejected_frac"], 0.0)
        # The moving-object region must match reference frame 0 closely (no bright ghost).
        self.assertLess(float(np.mean(merged[32:64, 32:64])), 0.25)

    def test_exposure_bracket_recovers_highlights_and_shadows(self):
        rng = np.random.default_rng(123)
        scene = np.full((64, 64), 0.02, dtype=np.float32)
        scene[:, 32:] = 2.0  # clips at 0 EV, unclipped at -2 EV
        evs = [-2.0, 0.0, 2.0]
        frames = []
        for ev in evs:
            gain = 2.0 ** ev
            noisy = scene * gain + rng.normal(0.0, 0.005, scene.shape).astype(np.float32)
            frames.append(np.clip(noisy, 0.0, 1.0))

        merged, stats = fuse_bracket_cfa(frames, evs, sat_threshold=0.96)
        self.assertEqual(stats["n_frames"], 3)
        # Highlight side recovered accurately from -2 EV frame (~2.0).
        self.assertAlmostEqual(float(np.mean(merged[:, 32:])), 2.0, delta=0.05)
        # Shadow side much cleaner than single 0 EV frame.
        std_0ev = float(np.std(frames[1][:, :32]))
        std_merged = float(np.std(merged[:, :32]))
        self.assertLess(std_merged, std_0ev * 0.4)

    def test_low_contrast_flat_burst_falls_back_to_zero_shift(self):
        rng = np.random.default_rng(17)
        base = np.full((128, 128), 0.006, dtype=np.float32)
        f0 = base + rng.normal(0.0, 0.0005, base.shape).astype(np.float32)
        f1 = base + rng.normal(0.0, 0.0005, base.shape).astype(np.float32)
        merged, stats = fuse_burst_cfa([f0, f1], tile_size=16, motion_sigma=3.5, min_shift_conf=6.0)
        self.assertEqual(stats["shifts_bayer_cells"], [[0, 0], [0, 0]])
        self.assertLess(stats["mean_rejected_frac"], 0.05)
        self.assertEqual(merged.shape, base.shape)

    def test_static_mode_skips_alignment(self):
        rng = np.random.default_rng(23)
        clean = _make_textured_cfa(128, 128, base=0.2)
        f0 = clean + rng.normal(0.0, 0.01, clean.shape).astype(np.float32)
        f1 = np.roll(clean, shift=(8, 8), axis=(0, 1))
        _, stats = fuse_burst_cfa([f0, f1], tile_size=16, align=False)
        self.assertFalse(stats["align"])
        self.assertEqual(stats["shifts_bayer_cells"], [[0, 0], [0, 0]])

    def test_demosaic_preview_srgb_shape_and_dtype(self):
        cfa = _make_textured_cfa(64, 96, base=0.2)
        rgb = demosaic_preview_srgb(cfa)
        self.assertEqual(rgb.shape, (32, 48, 3))
        self.assertEqual(rgb.dtype, np.uint8)

    def test_uncapped_dark_frame_raises_value_error(self):
        signal = np.full((64, 64), 0.30, dtype=np.float32)
        uncapped = np.full((64, 64), 0.28, dtype=np.float32)
        good_dark = np.full((64, 64), 0.001, dtype=np.float32)
        validate_dark_frame(good_dark, signal)
        with self.assertRaises(ValueError):
            validate_dark_frame(uncapped, signal)

    def test_export_linear_rgb16_tiff_roundtrip(self):
        r = np.full((8, 12), 0.25, dtype=np.float32)
        g1 = np.full((8, 12), 0.50, dtype=np.float32)
        g2 = np.full((8, 12), 0.50, dtype=np.float32)
        b = np.full((8, 12), 0.10, dtype=np.float32)
        cfa = merge_bayer_rggb(r, g1, g2, b)
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "out.tiff"
            write_linear_rgb16_tiff(out_path, cfa, wb=(2.0, 1.0, 1.5))
            blob = out_path.read_bytes()
            magic, ver, ifd_off = struct.unpack_from("<2sHI", blob, 0)
            self.assertEqual(magic, b"II")
            self.assertEqual(ver, 42)
            self.assertEqual(ifd_off, 8)
            n_entries = struct.unpack_from("<H", blob, ifd_off)[0]
            self.assertEqual(n_entries, 10)
            tags = {}
            for i in range(n_entries):
                tag, typ, cnt, val = struct.unpack_from("<HHII", blob, ifd_off + 2 + i * 12)
                tags[tag] = (typ, cnt, val)
            self.assertEqual(tags[256][2], 12)
            self.assertEqual(tags[257][2], 8)
            bps = struct.unpack_from("<HHH", blob, tags[258][2])
            self.assertEqual(bps, (16, 16, 16))
            pixel_off, pixel_bytes = tags[273][2], tags[279][2]
            self.assertEqual(pixel_bytes, 12 * 8 * 6)
            arr = np.frombuffer(blob[pixel_off:pixel_off + pixel_bytes], dtype="<u2").reshape(8, 12, 3)
            self.assertAlmostEqual(int(arr[0, 0, 0]), int(0.50 * 65535.0 + 0.5), delta=1)
            self.assertAlmostEqual(int(arr[0, 0, 1]), int(0.50 * 65535.0 + 0.5), delta=1)
            self.assertAlmostEqual(int(arr[0, 0, 2]), int(0.15 * 65535.0 + 0.5), delta=1)

    def test_flat_field_corrects_vignetting(self):
        yy, xx = np.mgrid[0:64, 0:64].astype(np.float32)
        dy = (yy - 31.5) / 31.5
        dx = (xx - 31.5) / 31.5
        vig = np.maximum(1.0 - 0.35 * (dx * dx + dy * dy) * 0.5, 0.5)
        flat = 0.5 * vig
        sig = 0.2 * vig
        gain, gmin, gmax = normalize_flat_field_cfa(flat)
        self.assertLess(gmin, 0.9)
        self.assertGreater(gmax, 1.05)
        corr = apply_flat_field_cfa(sig, gain)
        self.assertLess(float(corr.max() - corr.min()), float(sig.max() - sig.min()) * 0.05)

    def test_defect_repair_removes_hot_pixels(self):
        rng = np.random.default_rng(99)
        dark = (0.001 + rng.normal(0.0, 0.0002, (32, 32))).astype(np.float32)
        sig = np.full((32, 32), 0.10, dtype=np.float32)
        hot = [(6, 6), (15, 21), (24, 10)]
        for y, x in hot:
            dark[y, x] = 0.25
            sig[y, x] = 0.95
        mask = detect_defect_pixels_from_dark(dark, sigma_thresh=8.0)
        for y, x in hot:
            self.assertTrue(bool(mask[y, x]))
        repaired, count = repair_defect_pixels_cfa(sig, mask)
        self.assertGreaterEqual(count, len(hot))
        for y, x in hot:
            self.assertAlmostEqual(float(repaired[y, x]), 0.10, places=4)

    def test_defect_detection_ignores_quantized_one_adu_noise(self):
        one_adu = np.float32(1.0 / 15871.0)
        dark = np.zeros((32, 32), dtype=np.float32)
        dark.flat[::17] = one_adu  # <25% nonzero -> MAD == 0
        dark[10, 12] = np.float32(20.0 * one_adu)
        mask = detect_defect_pixels_from_dark(dark, sigma_thresh=8.0)
        self.assertEqual(int(np.count_nonzero(mask)), 1)
        self.assertTrue(bool(mask[10, 12]))


if __name__ == "__main__":
    unittest.main()
