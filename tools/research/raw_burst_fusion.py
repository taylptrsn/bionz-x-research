"""Host-side linear-Bayer Multi-Frame RAW Burst & Exposure-Bracket Fusion prototype.

Author / contributor: taylptrsn

Reuses ``tools.research.arw_linearity_check`` (zero ``rawpy``/``scipy`` dependency;
requires only stdlib + NumPy + Pillow for optional sRGB previews). Operates on
linearized Bayer CFA planes BEFORE demosaicing while strictly preserving RGGB phase.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from tools.research.arw_linearity_check import load_raw_bayer, parse_arw_metadata


@dataclass(frozen=True)
class LinearCfaFrame:
    """Normalized float32 linear Bayer CFA plane in ``[0, 1]`` (unclipped for headroom)."""

    cfa: np.ndarray
    black_level: float
    white_level: float
    width: int
    height: int
    iso: int | None = None
    exposure_sec: float | None = None
    path: Path | None = None


def load_linear_cfa(path: Path) -> LinearCfaFrame:
    """Load a Sony ``.ARW`` into a black-subtracted, white-normalized float32 Bayer plane."""
    meta = parse_arw_metadata(path)
    raw = load_raw_bayer(meta).astype(np.float32)
    denom = max(1.0, float(meta.white_level - meta.black_level))
    lin = (raw - float(meta.black_level)) / denom
    # Ensure even dimensions for 2x2 RGGB Bayer planes.
    h = lin.shape[0] & ~1
    w = lin.shape[1] & ~1
    return LinearCfaFrame(
        cfa=lin[:h, :w],
        black_level=float(meta.black_level),
        white_level=float(meta.white_level),
        width=w,
        height=h,
        iso=meta.iso,
        exposure_sec=meta.exposure_sec,
        path=path,
    )


def split_bayer_rggb(cfa: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Split an even-sized Bayer CFA plane into ``(R, G1, G2, B)`` half-resolution planes."""
    h = cfa.shape[0] & ~1
    w = cfa.shape[1] & ~1
    sub = cfa[:h, :w]
    return sub[0::2, 0::2], sub[0::2, 1::2], sub[1::2, 0::2], sub[1::2, 1::2]


def merge_bayer_rggb(
    r: np.ndarray, g1: np.ndarray, g2: np.ndarray, b: np.ndarray
) -> np.ndarray:
    """Reassemble ``(R, G1, G2, B)`` half-resolution planes into a full Bayer CFA plane."""
    h, w = r.shape
    out = np.empty((h * 2, w * 2), dtype=r.dtype)
    out[0::2, 0::2] = r
    out[0::2, 1::2] = g1
    out[1::2, 0::2] = g2
    out[1::2, 1::2] = b
    return out


def _half_res_luma(cfa: np.ndarray) -> np.ndarray:
    _, g1, g2, _ = split_bayer_rggb(cfa)
    return (0.5 * (g1 + g2)).astype(np.float32)


def estimate_shift_fft_with_conf(
    ref_luma: np.ndarray, mov_luma: np.ndarray, *, max_shift: int = 32
) -> tuple[int, int, float]:
    """Estimate integer Bayer-cell shift ``(dy, dx)`` and peak-to-sidelobe ratio (PSR).

    Uses regularized FFT phase correlation on a mean-centered Hanning-windowed crop.
    """
    h, w = ref_luma.shape
    ch = min(h, 512)
    cw = min(w, 512)
    y0 = (h - ch) // 2
    x0 = (w - cw) // 2
    a = ref_luma[y0 : y0 + ch, x0 : x0 + cw].astype(np.float32)
    b = mov_luma[y0 : y0 + ch, x0 : x0 + cw].astype(np.float32)
    win = np.outer(np.hanning(ch), np.hanning(cw)).astype(np.float32)
    a = (a - float(np.mean(a))) * win
    b = (b - float(np.mean(b))) * win

    fa = np.fft.rfft2(a)
    fb = np.fft.rfft2(b)
    cross = fa * np.conj(fb)
    mag = np.abs(cross)
    # Regularized phase correlation suppresses high-frequency shot-noise spikes.
    denom = mag + 0.05 * float(np.max(mag)) + 1e-8
    corr = np.fft.irfft2(cross / denom, s=(ch, cw))

    ms_y = min(max_shift, ch // 2 - 1)
    ms_x = min(max_shift, cw // 2 - 1)
    ys = np.concatenate([np.arange(0, ms_y + 1), np.arange(ch - ms_y, ch)])
    xs = np.concatenate([np.arange(0, ms_x + 1), np.arange(cw - ms_x, cw)])
    sub = corr[np.ix_(ys, xs)]
    iy, ix = np.unravel_index(int(np.argmax(sub)), sub.shape)
    peak = float(sub[iy, ix])
    med = float(np.median(sub))
    mad_std = float(np.median(np.abs(sub - med))) * 1.4826
    psr = (peak - med) / (mad_std + 1e-8)

    dy = int(ys[iy])
    dx = int(xs[ix])
    if dy > ch // 2:
        dy -= ch
    if dx > cw // 2:
        dx -= cw
    return dy, dx, psr


def estimate_shift_fft(
    ref_luma: np.ndarray,
    mov_luma: np.ndarray,
    *,
    max_shift: int = 32,
    min_shift_conf: float = 0.0,
) -> tuple[int, int]:
    """Estimate integer Bayer-cell shift ``(dy, dx)``; returns ``(0, 0)`` if PSR < ``min_shift_conf``."""
    dy, dx, psr = estimate_shift_fft_with_conf(ref_luma, mov_luma, max_shift=max_shift)
    if min_shift_conf > 0.0 and psr < min_shift_conf:
        return 0, 0
    return dy, dx


def _shift_cfa_phase_safe(cfa: np.ndarray, dy_cell: int, dx_cell: int) -> np.ndarray:
    """Shift a Bayer CFA plane by ``(2*dy_cell, 2*dx_cell)`` with edge-replicate padding."""
    if dy_cell == 0 and dx_cell == 0:
        return cfa
    sy = dy_cell * 2
    sx = dx_cell * 2
    h, w = cfa.shape
    out = np.empty_like(cfa)
    src_y = np.clip(np.arange(h) - sy, 0, h - 1)
    src_x = np.clip(np.arange(w) - sx, 0, w - 1)
    out[:] = cfa[src_y[:, None], src_x[None, :]]
    return out


def _estimate_noise_sigma(diff_cfa: np.ndarray, tile_size: int) -> float:
    """Estimate robust per-frame difference noise sigma from median tile MAD."""
    h = (diff_cfa.shape[0] // tile_size) * tile_size
    w = (diff_cfa.shape[1] // tile_size) * tile_size
    if h == 0 or w == 0:
        return float(np.median(np.abs(diff_cfa)) * 1.4826) + 1e-6
    tiles = (
        diff_cfa[:h, :w]
        .reshape(h // tile_size, tile_size, w // tile_size, tile_size)
        .transpose(0, 2, 1, 3)
    )
    tile_mad = np.median(np.abs(tiles), axis=(2, 3)) * 1.4826
    # Use lower quartile so localized moving objects do not inflate the noise estimate.
    return float(np.percentile(tile_mad, 25)) + 1e-6


def fuse_burst_cfa(
    frames: Sequence[np.ndarray],
    *,
    tile_size: int = 32,
    motion_sigma: float = 3.5,
    max_shift: int = 32,
    align: bool = True,
    min_shift_conf: float = 6.0,
    dark_frame: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Align and robustly merge same-exposure linear Bayer CFA frames.

    Motion/outlier regions whose tile RMS difference exceeds ``motion_sigma * sigma``
    smoothly fall back to the reference frame (frame 0) to prevent ghosting.
    When ``align=False`` (tripod/static mode), frames are merged at ``(0, 0)``.
    When ``align=True`` and peak-to-sidelobe ratio < ``min_shift_conf``, the frame
    falls back to ``(0, 0)`` to avoid spurious offsets on low-key/flat scenes.
    """
    if not frames:
        raise ValueError("frames must be non-empty")
    ts = max(4, tile_size & ~1)
    ref = np.asarray(frames[0], dtype=np.float32)
    if dark_frame is not None:
        dk = np.asarray(dark_frame, dtype=np.float32)[: ref.shape[0], : ref.shape[1]]
        ref = ref - dk

    h, w = ref.shape
    ref_luma = _half_res_luma(ref) if align else None
    accum = ref.copy()
    wsum = np.ones((h, w), dtype=np.float32)

    shifts: list[list[int]] = [[0, 0]]
    shift_confs: list[float] = [0.0]
    rejected_fracs: list[float] = [0.0]
    noise_sigmas: list[float] = [0.0]

    th = h // ts
    tw = w // ts
    hh = th * ts
    ww = tw * ts

    for i in range(1, len(frames)):
        mov = np.asarray(frames[i], dtype=np.float32)
        if dark_frame is not None:
            mov = mov - dk
        if align and ref_luma is not None:
            mov_luma = _half_res_luma(mov)
            dy, dx, psr = estimate_shift_fft_with_conf(ref_luma, mov_luma, max_shift=max_shift)
            if psr < min_shift_conf:
                dy, dx = 0, 0
        else:
            dy, dx, psr = 0, 0, 0.0
        aligned = _shift_cfa_phase_safe(mov, dy, dx)
        diff = aligned - ref
        sigma = _estimate_noise_sigma(diff, ts)
        thr = float(motion_sigma) * sigma

        # Compute smooth tile weights in [0, 1] (0 = reject / keep reference).
        wt = np.ones((h, w), dtype=np.float32)
        if th > 0 and tw > 0:
            tdiff = (
                diff[:hh, :ww]
                .reshape(th, ts, tw, ts)
                .transpose(0, 2, 1, 3)
            )
            trms = np.sqrt(np.mean(tdiff * tdiff, axis=(2, 3)))
            # Hard reject strong motion tiles; smooth roll-off above 0.7 * thr.
            lo = 0.7 * thr
            tw_tile = np.clip((thr - trms) / max(thr - lo, 1e-6), 0.0, 1.0)
            # Zero-out tiles where mean shift alone exceeds threshold.
            tw_tile = np.where(trms > thr, 0.0, tw_tile).astype(np.float32)
            wt[:hh, :ww] = np.repeat(np.repeat(tw_tile, ts, axis=0), ts, axis=1)
            rej = float(np.mean(tw_tile < 0.5))
        else:
            rej = 0.0

        accum += aligned * wt
        wsum += wt
        shifts.append([dy, dx])
        shift_confs.append(round(float(psr), 3))
        rejected_fracs.append(round(rej, 5))
        noise_sigmas.append(round(sigma, 6))

    merged = (accum / np.maximum(wsum, 1e-6)).astype(np.float32)
    stats = {
        "n_frames": len(frames),
        "align": bool(align),
        "min_shift_conf": float(min_shift_conf),
        "tile_size": ts,
        "motion_sigma": float(motion_sigma),
        "shifts_bayer_cells": shifts,
        "shift_confs_psr": shift_confs,
        "rejected_tile_fracs": rejected_fracs,
        "mean_rejected_frac": round(float(np.mean(rejected_fracs[1:])) if len(frames) > 1 else 0.0, 5),
        "pair_noise_sigmas": noise_sigmas,
        "dark_subtracted": dark_frame is not None,
    }
    return merged, stats


def fuse_bracket_cfa(
    frames: Sequence[np.ndarray],
    ev_offsets: Sequence[float],
    *,
    sat_threshold: float = 0.96,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Linear-light exposure-bracket fusion normalized to 0 EV.

    Each frame ``i`` was captured at ``ev_offsets[i]`` EV relative to the base
    exposure (e.g. ``[-2.0, 0.0, +2.0]``). Pixels above ``sat_threshold`` are
    excluded so shorter exposures cleanly recover clipped highlights, while
    unclipped longer exposures dominate shadows with higher SNR weight (``gain^2``).
    """
    if len(frames) != len(ev_offsets) or not frames:
        raise ValueError("frames and ev_offsets must be non-empty and same length")

    ref_shape = frames[0].shape
    accum = np.zeros(ref_shape, dtype=np.float32)
    wsum = np.zeros(ref_shape, dtype=np.float32)

    for fr, ev in zip(frames, ev_offsets):
        arr = np.asarray(fr, dtype=np.float32)
        gain = float(2.0 ** ev)
        # Scale into 0 EV linear light.
        lin = arr / gain
        valid = (arr < sat_threshold).astype(np.float32)
        # Variance of normalized frame scales as 1 / gain^2 -> inverse-variance weight = gain^2.
        w = valid * (gain * gain)
        accum += lin * w
        wsum += w

    # Where every frame clipped, fall back to the shortest exposure frame.
    shortest_idx = int(np.argmin(ev_offsets))
    shortest = np.asarray(frames[shortest_idx], dtype=np.float32) / float(2.0 ** ev_offsets[shortest_idx])
    merged = np.where(wsum > 0.0, accum / np.maximum(wsum, 1e-8), shortest).astype(np.float32)
    return merged, {
        "n_frames": len(frames),
        "ev_offsets": [float(e) for e in ev_offsets],
        "sat_threshold": float(sat_threshold),
        "all_clipped_frac": round(float(np.mean(wsum == 0.0)), 6),
    }


def evaluate_cfa_metrics(
    cfa: np.ndarray, ref_cfa: np.ndarray | None = None, *, block: int = 16
) -> dict[str, Any]:
    """Compute linear-light CFA quality metrics on the green-average half-res plane."""
    y = _half_res_luma(cfa)
    h = (y.shape[0] // block) * block
    w = (y.shape[1] // block) * block
    yb = y[:h, :w].reshape(h // block, block, w // block, block).transpose(0, 2, 1, 3)
    bmean = np.mean(yb, axis=(2, 3))
    bstd = np.std(yb, axis=(2, 3))

    # Flat patches = lowest 10% std blocks (or all blocks on a uniform synthetic frame).
    thr = float(np.percentile(bstd, 10))
    fmask = bstd <= thr
    flat_std = float(np.median(bstd[fmask]))
    flat_mean = float(np.median(bmean[fmask]))
    snr_db = float(20.0 * math.log10(max(flat_mean, 1e-7) / max(flat_std, 1e-7))) if flat_mean > 0 else 0.0

    # Shadow noise (blocks with mean in (0, 0.05]).
    smask = (bmean > 0.0) & (bmean <= 0.05)
    shadow_std = float(np.median(bstd[smask])) if np.any(smask) else flat_std

    lap = -4.0 * y[1:-1, 1:-1] + y[:-2, 1:-1] + y[2:, 1:-1] + y[1:-1, :-2] + y[1:-1, 2:]
    out: dict[str, Any] = {
        "mean": round(float(np.mean(y)), 6),
        "std": round(float(np.std(y)), 6),
        "flat_std_med": round(flat_std, 7),
        "flat_mean_med": round(flat_mean, 6),
        "flat_snr_db": round(snr_db, 3),
        "shadow_std_med": round(shadow_std, 7),
        "clip_hi_pct": round(float(np.mean(cfa >= 0.99) * 100.0), 4),
        "lap_var": round(float(np.var(lap)), 8),
    }
    if ref_cfa is not None:
        ref_y = _half_res_luma(ref_cfa)
        out["mad_vs_ref"] = round(float(np.mean(np.abs(y - ref_y))), 6)
    return out


def demosaic_preview_srgb(
    cfa: np.ndarray, *, wb: tuple[float, float, float] = (2.0, 1.0, 1.5), gain: float | None = None
) -> np.ndarray:
    """Fast half-resolution RGGB -> sRGB ``uint8`` preview (bilinear-free, phase-exact)."""
    r, g1, g2, b = split_bayer_rggb(cfa)
    g = 0.5 * (g1 + g2)
    rgb = np.stack([r * wb[0], g * wb[1], b * wb[2]], axis=-1)
    rgb = np.maximum(rgb, 0.0)
    if gain is None:
        p99 = float(np.percentile(rgb, 99.5))
        gain = (0.85 / p99) if p99 > 1e-4 else 1.0
    lin = np.clip(rgb * gain, 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)
    return np.clip(srgb * 255.0 + 0.5, 0, 255).astype(np.uint8)


def normalize_flat_field_cfa(
    flat_cfa: np.ndarray,
    *,
    min_gain: float = 0.25,
    max_gain: float = 4.0,
) -> tuple[np.ndarray, float, float]:
    """Normalize a flat-field Bayer CFA frame per phase median, clamped to ``[min_gain, max_gain]``."""
    ff = np.asarray(flat_cfa, dtype=np.float32)
    gain = np.ones_like(ff, dtype=np.float32)
    for py in (0, 1):
        for px in (0, 1):
            ch = ff[py::2, px::2]
            pos = ch[np.isfinite(ch) & (ch > 0.0)]
            med = float(np.median(pos)) if pos.size else 1.0
            gain[py::2, px::2] = np.clip(ch / max(med, 1e-6), min_gain, max_gain)
    return gain, float(np.min(gain)), float(np.max(gain))


def apply_flat_field_cfa(cfa: np.ndarray, flat_gain: np.ndarray) -> np.ndarray:
    """Divide a linear Bayer CFA frame by a normalized flat-field gain map."""
    return np.asarray(cfa, dtype=np.float32) / np.maximum(np.asarray(flat_gain, dtype=np.float32), 1e-6)


def detect_defect_pixels_from_dark(
    dark_cfa: np.ndarray,
    *,
    sigma_thresh: float = 8.0,
    min_abs_dev: float = 3.0 / 15871.0,
) -> np.ndarray:
    """Return a boolean mask of hot/stuck outlier pixels detected per Bayer phase.

    Enforces a physical 14-bit ADU floor (default ~3 ADU) so quantized dark frames
    where ``MAD == 0`` never falsely flag 1-2 ADU read noise as defects.
    """
    dk = np.asarray(dark_cfa, dtype=np.float32)
    mask = np.zeros(dk.shape, dtype=bool)
    for py in (0, 1):
        for px in (0, 1):
            ch = dk[py::2, px::2]
            med = float(np.median(ch))
            mad = max(float(np.median(np.abs(ch - med))) * 1.4826, 1e-6)
            thr = max(float(sigma_thresh) * mad, float(min_abs_dev))
            mask[py::2, px::2] = np.abs(ch - med) > thr
    return mask


def repair_defect_pixels_cfa(cfa: np.ndarray, defect_mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Replace defect pixels with the median of their 8 same-phase Bayer neighbors."""
    out = np.asarray(cfa, dtype=np.float32).copy()
    ys, xs = np.nonzero(defect_mask)
    if ys.size == 0:
        return out, 0
    h, w = out.shape
    src = out.copy()
    for y, x in zip(ys.tolist(), xs.tolist()):
        nb = []
        for dy in (-2, 0, 2):
            for dx in (-2, 0, 2):
                if dy == 0 and dx == 0:
                    continue
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w:
                    nb.append(src[ny, nx])
        if nb:
            out[y, x] = float(np.median(nb))
    return out, int(ys.size)


def validate_dark_frame(
    dark_cfa: np.ndarray,
    signal_cfa: np.ndarray,
    *,
    max_mean_ratio: float = 0.25,
) -> None:
    """Raise ``ValueError`` if ``dark_cfa`` appears uncapped/illuminated."""
    dark_mean = float(np.mean(dark_cfa))
    dark_med = float(np.median(dark_cfa))
    sig_mean = float(np.mean(signal_cfa))
    if sig_mean > 1e-4 and dark_mean >= max_mean_ratio * sig_mean:
        raise ValueError(
            f"Dark frame looks uncapped/illuminated: dark_mean={dark_mean:.6f} "
            f"(median={dark_med:.6f}) vs signal_mean={sig_mean:.6f} "
            f"(ratio={dark_mean / sig_mean:.3f} >= {max_mean_ratio:.2f}). "
            f"Use a capped optical dark frame or pass --force-dark."
        )


def write_linear_rgb16_tiff(
    path: Path,
    cfa: np.ndarray,
    *,
    wb: tuple[float, float, float] = (2.0, 1.0, 1.5),
) -> None:
    """Write an uncompressed 16-bit little-endian linear RGB baseline TIFF.

    Operates on the phase-exact half-resolution RGGB plane from ``split_bayer_rggb``.
    Values are multiplied by ``wb``, clamped to ``[0.0, 1.0]``, and scaled to ``uint16``.
    """
    r, g1, g2, b = split_bayer_rggb(cfa)
    g = 0.5 * (g1 + g2)
    rgb = np.stack([r * wb[0], g * wb[1], b * wb[2]], axis=-1)
    rgb16 = np.clip(rgb * 65535.0 + 0.5, 0.0, 65535.0).astype("<u2")
    h, w, _ = rgb16.shape
    payload = rgb16.tobytes()

    num_entries = 10
    ifd_offset = 8
    bps_offset = ifd_offset + 2 + num_entries * 12 + 4
    pixel_offset = bps_offset + 6

    def _entry(tag: int, typ: int, count: int, val: int) -> bytes:
        return struct.pack("<HHII", tag, typ, count, val)

    entries = [
        _entry(256, 4, 1, w),             # ImageWidth (LONG)
        _entry(257, 4, 1, h),             # ImageLength (LONG)
        _entry(258, 3, 3, bps_offset),    # BitsPerSample (SHORT x3)
        _entry(259, 3, 1, 1),             # Compression (uncompressed)
        _entry(262, 3, 1, 2),             # PhotometricInterpretation (RGB)
        _entry(273, 4, 1, pixel_offset),  # StripOffsets (LONG)
        _entry(277, 3, 1, 3),             # SamplesPerPixel (SHORT)
        _entry(278, 4, 1, h),             # RowsPerStrip (LONG)
        _entry(279, 4, 1, len(payload)),  # StripByteCounts (LONG)
        _entry(284, 3, 1, 1),             # PlanarConfiguration (chunky)
    ]
    header = struct.pack("<2sHI", b"II", 42, ifd_offset)
    ifd = struct.pack("<H", num_entries) + b"".join(entries) + struct.pack("<I", 0)
    bps = struct.pack("<HHH", 16, 16, 16)
    path.write_bytes(header + ifd + bps + payload)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Multi-frame linear Bayer RAW burst fusion evaluator")
    ap.add_argument("--inputs", nargs="+", type=Path, required=True, help="Input .ARW files (frame 0 = reference)")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory for JSON report and previews")
    ap.add_argument("--dark", type=Path, default=None, help="Optional dark frame .ARW")
    ap.add_argument("--flat", type=Path, default=None, help="Optional flat-field calibration frame .ARW")
    ap.add_argument("--defect-sigma", type=float, default=8.0, help="MAD sigma threshold for dark-frame defect detection")
    ap.add_argument("--no-defect-repair", action="store_true", help="Disable automatic defect-pixel repair")
    ap.add_argument("--force-dark", action="store_true", help="Bypass uncapped-dark sanity check")
    ap.add_argument("--tile-size", type=int, default=32)
    ap.add_argument("--motion-sigma", type=float, default=3.5)
    ap.add_argument("--static", action="store_true", help="Disable FFT alignment (tripod mode)")
    ap.add_argument("--min-shift-conf", type=float, default=6.0, help="Min PSR to accept non-zero FFT shift")
    ap.add_argument("--bracket", action="store_true", help="Run linear-light exposure-bracket fusion using EXIF exposure_sec")
    ap.add_argument("--subsets", nargs="*", type=int, default=[1, 4, 8], help="Frame counts to evaluate")
    ap.add_argument("--preview", action="store_true", help="Write half-res sRGB PNG previews")
    ap.add_argument("--export-tiff", action="store_true", help="Write half-res 16-bit linear RGB TIFF")
    args = ap.parse_args(argv)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    loaded = [load_linear_cfa(p) for p in args.inputs]
    dark = load_linear_cfa(args.dark).cfa if args.dark else None
    cfas = [f.cfa for f in loaded]
    if dark is not None and not args.force_dark:
        validate_dark_frame(dark, cfas[0])
    defect_count = 0
    if dark is not None and not args.no_defect_repair:
        dmask = detect_defect_pixels_from_dark(dark, sigma_thresh=args.defect_sigma)
        defect_count = int(np.count_nonzero(dmask))
        if defect_count > 0:
            cfas = [repair_defect_pixels_cfa(c, dmask)[0] for c in cfas]
    flat_info: dict[str, Any] = {"applied": False}
    if args.flat is not None:
        ff = load_linear_cfa(args.flat).cfa
        if dark is not None:
            ff = np.maximum(ff - dark, 0.0)
        fgain, gmin, gmax = normalize_flat_field_cfa(ff)
        cfas = [apply_flat_field_cfa(c, fgain) for c in cfas]
        flat_info = {"applied": True, "gain_min": gmin, "gain_max": gmax}

    report: dict[str, Any] = {
        "inputs": [str(p) for p in args.inputs],
        "shape": [loaded[0].height, loaded[0].width],
        "iso": loaded[0].iso,
        "exposure_sec": loaded[0].exposure_sec,
        "black_level": loaded[0].black_level,
        "white_level": loaded[0].white_level,
        "mode": "bracket" if args.bracket else ("static" if args.static else "burst"),
        "calibration": {
            "dark_subtracted": dark is not None,
            "defect_count": defect_count,
            "defect_sigma": args.defect_sigma,
            "flat_field": flat_info,
        },
        "runs": {},
    }

    if args.bracket:
        exps = [float(f.exposure_sec or 0.0) for f in loaded]
        if any(e <= 0.0 for e in exps):
            raise ValueError("--bracket requires positive EXIF exposure_sec on every input")
        base_exp = float(np.median(exps))
        ev_offsets = [round(math.log2(e / base_exp), 4) for e in exps]
        if dark is not None:
            cfas_in = [c - dark for c in cfas]
        else:
            cfas_in = cfas
        merged, bstats = fuse_bracket_cfa(cfas_in, ev_offsets)
        report["base_exposure_sec"] = base_exp
        report["runs"]["bracket"] = {
            "stats": bstats,
            "metrics": evaluate_cfa_metrics(merged),
        }
        for i, (f, ev) in enumerate(zip(loaded, ev_offsets)):
            report["runs"][f"single_{i}_ev{ev:+.2f}"] = {
                "exposure_sec": f.exposure_sec,
                "metrics": evaluate_cfa_metrics(cfas_in[i]),
            }
        if args.preview:
            from PIL import Image

            rgb = demosaic_preview_srgb(merged)
            Image.fromarray(rgb).save(args.out_dir / "preview_bracket.png")
        if args.export_tiff:
            write_linear_rgb16_tiff(args.out_dir / "merged_bracket_lin16.tiff", merged)
    else:
        ref_gain: float | None = None
        for n in args.subsets:
            if n < 1 or n > len(cfas):
                continue
            if n == 1:
                merged = cfas[0] - dark if dark is not None else cfas[0]
                stats: dict[str, Any] = {"n_frames": 1}
            else:
                merged, stats = fuse_burst_cfa(
                    cfas[:n],
                    tile_size=args.tile_size,
                    motion_sigma=args.motion_sigma,
                    align=not args.static,
                    min_shift_conf=args.min_shift_conf,
                    dark_frame=dark,
                )
            metrics = evaluate_cfa_metrics(merged, ref_cfa=cfas[0] if n > 1 else None)
            report["runs"][f"n{n}"] = {"stats": stats, "metrics": metrics}
            if args.preview:
                from PIL import Image

                if ref_gain is None:
                    _, g1, g2, _ = split_bayer_rggb(merged)
                    p99 = float(np.percentile(np.maximum(0.5 * (g1 + g2), 0.0), 99.5))
                    ref_gain = (0.75 / p99) if p99 > 1e-4 else 1.0
                rgb = demosaic_preview_srgb(merged, gain=ref_gain)
                Image.fromarray(rgb).save(args.out_dir / f"preview_n{n}.png")
            if args.export_tiff:
                write_linear_rgb16_tiff(args.out_dir / f"merged_n{n}_lin16.tiff", merged)

    out_json = args.out_dir / "fusion_report.json"
    out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
