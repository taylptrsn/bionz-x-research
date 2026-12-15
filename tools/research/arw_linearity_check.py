#!/usr/bin/env python3
"""Offline Sony .ARW linear RAW brightness and vertical band-uniformity analyzer.

Verifies that fast electronic shutter speeds (> 1/4000 s) produce true physical
exposure halving (~1.00 EV per stop) and uniform top-to-bottom illumination
rather than EXIF-only spoofing or rolling-shutter banding.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import pathlib
import struct
import sys
from typing import Iterable

import numpy as np

# TIFF / EXIF tag IDs
TAG_WIDTH = 0x0100
TAG_HEIGHT = 0x0101
TAG_BITS_PER_SAMPLE = 0x0102
TAG_COMPRESSION = 0x0103
TAG_MODEL = 0x0110
TAG_STRIP_OFFSETS = 0x0111
TAG_STRIP_BYTE_COUNTS = 0x0117
TAG_SUB_IFDS = 0x014A
TAG_EXIF_IFD = 0x8769
TAG_EXPOSURE_TIME = 0x829A
TAG_F_NUMBER = 0x829D
TAG_ISO = 0x8827
TAG_DATE_TIME_ORIG = 0x9003
TAG_SONY_CURVE = 0x7010
TAG_BLACK_LEVEL = 0xC61A
TAG_WHITE_LEVEL = 0xC61D
TAG_DNG_PRIVATE_DATA = 0xC634

# TIFF type sizes in bytes
_TYPE_SIZES = {
    1: 1,   # BYTE
    2: 1,   # ASCII
    3: 2,   # SHORT
    4: 4,   # LONG
    5: 8,   # RATIONAL
    6: 1,   # SBYTE
    7: 1,   # UNDEFINED
    8: 2,   # SSHORT
    9: 4,   # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
}

# IMX410 Mode 33 predicted step counts: floor(Tv_q8 / 4530), 17.6953 us/step
_IMX410_M33_STEPS = {
    2000: 27,
    4000: 13,
    8000: 6,
    16000: 3,
}


@dataclasses.dataclass(frozen=True)
class ArwMetadata:
    path: pathlib.Path
    endian: str
    model: str
    exposure_num: int
    exposure_den: int
    exposure_sec: float
    f_number: float
    iso: int
    date_time: str
    width: int
    height: int
    bits_per_sample: int
    compression: int
    strip_offsets: tuple[int, ...]
    strip_byte_counts: tuple[int, ...]
    black_level: float
    white_level: float
    sony_curve: tuple[int, int, int, int] | None

    @property
    def speed_label(self) -> str:
        if self.exposure_num <= 0 or self.exposure_den <= 0:
            return "unknown"
        if self.exposure_num == 1 and self.exposure_den >= 2:
            return f"1/{self.exposure_den}"
        if self.exposure_sec > 0 and self.exposure_sec < 1.0:
            return f"1/{round(1.0 / self.exposure_sec)}"
        return f"{self.exposure_sec:.3f}s"


@dataclasses.dataclass(frozen=True)
class FrameMetrics:
    meta: ArwMetadata
    ch00: float
    ch01: float
    ch10: float
    ch11: float
    g_med: float
    all_med: float
    p99_raw: float
    band_top: float
    band_center: float
    band_bottom: float
    band_spread_ev: float
    uniform_ok: bool
    saturated: bool
    near_black: bool


@dataclasses.dataclass(frozen=True)
class StepCheck:
    prev_speed: str
    cur_speed: str
    expected_ev: float
    measured_ev: float
    residual_ev: float
    imx410_m33_predicted_ev: float | None
    linear_ok: bool
    note: str


def _read_ifd(raw: bytes, offset: int, endian: str) -> tuple[dict[int, tuple[int, int, bytes]], int]:
    if offset <= 0 or offset + 2 > len(raw):
        return {}, 0
    count = struct.unpack_from(f"{endian}H", raw, offset)[0]
    entries: dict[int, tuple[int, int, bytes]] = {}
    pos = offset + 2
    for _ in range(count):
        if pos + 12 > len(raw):
            break
        tag, typ, cnt = struct.unpack_from(f"{endian}HHI", raw, pos)
        val_raw = raw[pos + 8 : pos + 12]
        elem_sz = _TYPE_SIZES.get(typ, 1)
        total_sz = elem_sz * cnt
        if total_sz <= 4:
            payload = val_raw[:total_sz]
        else:
            val_off = struct.unpack_from(f"{endian}I", val_raw, 0)[0]
            payload = raw[val_off : val_off + total_sz]
        entries[tag] = (typ, cnt, payload)
        pos += 12
    next_ifd = struct.unpack_from(f"{endian}I", raw, pos)[0] if pos + 4 <= len(raw) else 0
    return entries, next_ifd


def _unpack_ints(entry: tuple[int, int, bytes] | None, endian: str) -> list[int]:
    if entry is None:
        return []
    typ, cnt, payload = entry
    fmt_char = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}.get(typ)
    if fmt_char is None:
        return []
    sz = _TYPE_SIZES[typ]
    n = min(cnt, len(payload) // sz)
    return list(struct.unpack_from(f"{endian}{n}{fmt_char}", payload, 0))


def _unpack_rationals(entry: tuple[int, int, bytes] | None, endian: str) -> list[tuple[int, int]]:
    if entry is None:
        return []
    typ, cnt, payload = entry
    if typ not in (5, 10):
        return []
    fmt = "II" if typ == 5 else "ii"
    n = min(cnt, len(payload) // 8)
    out = []
    for i in range(n):
        out.append(struct.unpack_from(f"{endian}{fmt}", payload, i * 8))
    return out


def _unpack_ascii(entry: tuple[int, int, bytes] | None) -> str:
    if entry is None:
        return ""
    return entry[2].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _collect_all_ifds(raw: bytes, first_ifd: int, endian: str) -> list[dict[int, tuple[int, int, bytes]]]:
    ifds: list[dict[int, tuple[int, int, bytes]]] = []
    seen: set[int] = set()
    queue = [first_ifd]
    while queue:
        off = queue.pop(0)
        if off <= 0 or off in seen:
            continue
        seen.add(off)
        entries, next_off = _read_ifd(raw, off, endian)
        if not entries:
            continue
        ifds.append(entries)
        if next_off > 0:
            queue.append(next_off)
        for ptr_tag in (TAG_SUB_IFDS, TAG_EXIF_IFD):
            if ptr_tag in entries:
                for sub_off in _unpack_ints(entries[ptr_tag], endian):
                    if sub_off > 0:
                        queue.append(sub_off)
    return ifds


def parse_arw_metadata(
    path: pathlib.Path,
    black_level_override: float | None = None,
    white_level_override: float | None = None,
) -> ArwMetadata:
    raw = path.read_bytes()
    if len(raw) < 16:
        raise ValueError(f"{path}: file too small to be TIFF/ARW")
    magic = raw[:4]
    if magic == b"II\x2a\x00":
        endian = "<"
    elif magic == b"MM\x00\x2a":
        endian = ">"
    else:
        raise ValueError(f"{path}: invalid TIFF header {magic!r}")

    first_ifd = struct.unpack_from(f"{endian}I", raw, 4)[0]
    ifds = _collect_all_ifds(raw, first_ifd, endian)
    if not ifds:
        raise ValueError(f"{path}: no valid IFDs found")

    merged: dict[int, tuple[int, int, bytes]] = {}
    for ifd in ifds:
        for k, v in ifd.items():
            merged.setdefault(k, v)

    model = _unpack_ascii(merged.get(TAG_MODEL)) or "unknown"
    date_time = _unpack_ascii(merged.get(TAG_DATE_TIME_ORIG))
    exp_rats = _unpack_rationals(merged.get(TAG_EXPOSURE_TIME), endian)
    if exp_rats and exp_rats[0][1] > 0:
        exp_num, exp_den = exp_rats[0]
        exp_sec = exp_num / exp_den
    else:
        exp_num, exp_den, exp_sec = 0, 1, 0.0

    f_rats = _unpack_rationals(merged.get(TAG_F_NUMBER), endian)
    f_num = (f_rats[0][0] / f_rats[0][1]) if (f_rats and f_rats[0][1] > 0) else 0.0
    iso_vals = _unpack_ints(merged.get(TAG_ISO), endian)
    iso = iso_vals[0] if iso_vals else 0

    raw_ifd: dict[int, tuple[int, int, bytes]] | None = None
    best_pixels = -1
    for ifd in ifds:
        w = (_unpack_ints(ifd.get(TAG_WIDTH), endian) or [0])[0]
        h = (_unpack_ints(ifd.get(TAG_HEIGHT), endian) or [0])[0]
        comp = (_unpack_ints(ifd.get(TAG_COMPRESSION), endian) or [0])[0]
        if w > 0 and h > 0 and comp in (1, 32767) and TAG_STRIP_OFFSETS in ifd:
            if w * h > best_pixels:
                best_pixels = w * h
                raw_ifd = ifd
    if raw_ifd is None:
        raise ValueError(f"{path}: no RAW IFD (Compression 1 or 32767) found")

    width = _unpack_ints(raw_ifd[TAG_WIDTH], endian)[0]
    height = _unpack_ints(raw_ifd[TAG_HEIGHT], endian)[0]
    bps = (_unpack_ints(raw_ifd.get(TAG_BITS_PER_SAMPLE), endian) or [16])[0]
    comp = _unpack_ints(raw_ifd[TAG_COMPRESSION], endian)[0]
    offsets = tuple(_unpack_ints(raw_ifd[TAG_STRIP_OFFSETS], endian))
    counts = tuple(_unpack_ints(raw_ifd.get(TAG_STRIP_BYTE_COUNTS), endian))
    if not counts:
        counts = (len(raw) - offsets[0],)

    bl_vals = _unpack_ints(raw_ifd.get(TAG_BLACK_LEVEL), endian) or _unpack_ints(merged.get(TAG_BLACK_LEVEL), endian)
    black_level = float(black_level_override) if black_level_override is not None else (
        float(sum(bl_vals) / len(bl_vals)) if bl_vals else 512.0
    )

    wl_vals = _unpack_ints(raw_ifd.get(TAG_WHITE_LEVEL), endian) or _unpack_ints(merged.get(TAG_WHITE_LEVEL), endian)
    white_level = float(white_level_override) if white_level_override is not None else (
        float(wl_vals[0]) if wl_vals else (4095.0 if bps == 12 else 16383.0)
    )

    sc_vals = _unpack_ints(raw_ifd.get(TAG_SONY_CURVE), endian) or _unpack_ints(merged.get(TAG_SONY_CURVE), endian)
    sony_curve = (sc_vals[0], sc_vals[1], sc_vals[2], sc_vals[3]) if len(sc_vals) >= 4 else None

    return ArwMetadata(
        path=path,
        endian=endian,
        model=model,
        exposure_num=exp_num,
        exposure_den=exp_den,
        exposure_sec=exp_sec,
        f_number=f_num,
        iso=iso,
        date_time=date_time,
        width=width,
        height=height,
        bits_per_sample=bps,
        compression=comp,
        strip_offsets=offsets,
        strip_byte_counts=counts,
        black_level=black_level,
        white_level=white_level,
        sony_curve=sony_curve,
    )


def _build_sony_arw2_lut(curve_pts: tuple[int, int, int, int] | None) -> np.ndarray:
    """Build 12-bit -> 14-bit piecewise-linear Sony ARW2 tone-curve LUT."""
    if curve_pts is None:
        # Default identity scaling (12-bit << 2 -> 14-bit)
        return (np.arange(4096, dtype=np.uint16) << 2)
    c0, c1, c2, c3 = curve_pts
    # Standard Sony ARW2 4-segment curve: knots at 12-bit indices or delta slopes
    # When curve_pts are monotonically increasing <= 16383 (e.g. DNG/TIFF tag 0x7010),
    # Sony stores [v0, v1, v2, v3] at knot positions [0..4095] or raw 12-bit breakpoints.
    pts = [0, int(c0), int(c1), int(c2), int(c3), 4095]
    steps = [1, 1, 2, 4, 8]
    lut = np.zeros(4096, dtype=np.uint16)
    val = 0
    idx = 0
    for seg_end, step in zip(pts[1:], steps):
        seg_end = min(max(seg_end, idx), 4095)
        while idx <= seg_end and idx < 4096:
            lut[idx] = min(val, 16383)
            val += step
            idx += 1
    while idx < 4096:
        lut[idx] = min(val, 16383)
        val += 8
        idx += 1
    return lut


def _decode_arw2_compressed(buf: bytes, width: int, height: int, sony_curve: tuple[int, int, int, int] | None) -> np.ndarray:
    """Decode Sony ARW 2.x (Compression=32767) 16-pixel blocks using NumPy."""
    if width % 16 != 0:
        raise ValueError(f"ARW2 width {width} is not a multiple of 16")
    expected_bytes = width * height
    if len(buf) < expected_bytes:
        raise ValueError(f"ARW2 buffer truncated: {len(buf)} < {expected_bytes}")

    blocks = np.frombuffer(buf[:expected_bytes], dtype=np.uint8).reshape((height * (width // 16), 16))
    # Header is 30 bits packed LSB-first in bytes 0..3:
    #   [10:0]  max_val (11-bit)
    #   [21:11] min_val (11-bit)
    #   [25:22] imax    (4-bit)
    #   [29:26] imin    (4-bit)
    # Followed by 14 x 7-bit deltas across bits [30..127].
    b = blocks.astype(np.uint64)
    lo_q = (
        b[:, 0]
        | (b[:, 1] << 8)
        | (b[:, 2] << 16)
        | (b[:, 3] << 24)
        | (b[:, 4] << 32)
        | (b[:, 5] << 40)
        | (b[:, 6] << 48)
        | (b[:, 7] << 56)
    )
    hi_q = (
        b[:, 8]
        | (b[:, 9] << 8)
        | (b[:, 10] << 16)
        | (b[:, 11] << 24)
        | (b[:, 12] << 32)
        | (b[:, 13] << 40)
        | (b[:, 14] << 48)
        | (b[:, 15] << 56)
    )

    max_val = (lo_q & 0x7FF).astype(np.int32)
    min_val = ((lo_q >> 11) & 0x7FF).astype(np.int32)
    imax = ((lo_q >> 22) & 0xF).astype(np.int32)
    imin = ((lo_q >> 26) & 0xF).astype(np.int32)

    diff = max_val - min_val
    sh = np.zeros(blocks.shape[0], dtype=np.int32)
    for k in range(1, 5):
        sh = np.where((diff << 0) > (128 << (k - 1)), k, sh)

    # Extract 14 7-bit deltas from bits 30..127
    deltas = np.empty((blocks.shape[0], 14), dtype=np.int32)
    for d in range(14):
        bit_pos = 30 + d * 7
        if bit_pos + 7 <= 64:
            deltas[:, d] = ((lo_q >> bit_pos) & 0x7F).astype(np.int32)
        elif bit_pos >= 64:
            deltas[:, d] = ((hi_q >> (bit_pos - 64)) & 0x7F).astype(np.int32)
        else:
            low_bits = 64 - bit_pos
            part_lo = lo_q >> bit_pos
            part_hi = (hi_q & ((1 << (7 - low_bits)) - 1)) << low_bits
            deltas[:, d] = (part_lo | part_hi).astype(np.int32)

    pixels = np.empty((blocks.shape[0], 16), dtype=np.int32)
    row_idx = np.arange(blocks.shape[0])
    d_col = 0
    for p in range(16):
        is_max = imax == p
        is_min = imin == p
        # Standard ARW2 packs deltas for slots != imax and != imin in slot order
        # Vectorized selection via cumulative count of non-extremum slots:
        slot_mask = (~is_max) & (~is_min)
        # Fallback simple per-row indexing is avoided by shifting delta index per row:
        if d_col < 14:
            pass
    # Build delta column map per block (16 slots, 2 extremum slots skipped)
    slot_indices = np.broadcast_to(np.arange(16, dtype=np.int32), (blocks.shape[0], 16))
    is_ext = (slot_indices == imax[:, None]) | (slot_indices == imin[:, None])
    delta_idx = np.cumsum(~is_ext, axis=1) - 1
    delta_idx = np.clip(delta_idx, 0, 13)
    gathered = deltas[row_idx[:, None], delta_idx]
    pixels = np.clip(min_val[:, None] + (gathered << sh[:, None]), 0, 2047)
    pixels[row_idx, imax] = max_val
    pixels[row_idx, imin] = min_val

    lut = _build_sony_arw2_lut(sony_curve)
    # ARW2 11-bit values map into 12-bit LUT index << 1
    linear = lut[np.clip(pixels << 1, 0, 4095)]
    return linear.reshape((height, width))


def load_raw_bayer(meta: ArwMetadata) -> np.ndarray:
    raw = meta.path.read_bytes()
    chunks = [raw[off : off + cnt] for off, cnt in zip(meta.strip_offsets, meta.strip_byte_counts)]
    payload = b"".join(chunks)

    if meta.compression == 1 and meta.bits_per_sample in (12, 14, 16):
        arr = np.frombuffer(payload[: meta.width * meta.height * 2], dtype=f"{meta.endian}u2")
        return arr.reshape((meta.height, meta.width))

    if meta.compression == 32767 and meta.bits_per_sample == 8:
        return _decode_arw2_compressed(payload, meta.width, meta.height, meta.sony_curve)

    try:
        import rawpy
        with rawpy.imread(str(meta.path)) as rp:
            return np.array(rp.raw_image_visible, copy=True)
    except ImportError as exc:
        raise ValueError(
            f"{meta.path}: unsupported compression={meta.compression} bps={meta.bits_per_sample} "
            "(install rawpy for fallback decoding)"
        ) from exc


def _even_slice(start_frac: float, end_frac: float, limit: int) -> slice:
    lo = int(limit * start_frac) & ~1
    hi = int(limit * end_frac) & ~1
    return slice(max(0, lo), min(limit, max(lo + 2, hi)))


def analyze_frame(
    meta: ArwMetadata,
    bayer: np.ndarray,
    band_tol: float = 0.10,
) -> FrameMetrics:
    xs = _even_slice(0.20, 0.80, meta.width)
    ys = _even_slice(0.20, 0.80, meta.height)
    crop = bayer[ys, xs].astype(np.float64)
    p99_raw = float(np.percentile(crop, 99))
    lin = np.maximum(crop - meta.black_level, 0.0)

    ch00 = float(np.median(lin[0::2, 0::2]))
    ch01 = float(np.median(lin[0::2, 1::2]))
    ch10 = float(np.median(lin[1::2, 0::2]))
    ch11 = float(np.median(lin[1::2, 1::2]))
    g_med = 0.5 * (ch01 + ch10)
    all_med = float(np.median(lin))

    band_top = float(np.median(np.maximum(bayer[_even_slice(0.15, 0.35, meta.height), xs].astype(np.float64) - meta.black_level, 0.0)))
    band_center = float(np.median(np.maximum(bayer[_even_slice(0.40, 0.60, meta.height), xs].astype(np.float64) - meta.black_level, 0.0)))
    band_bottom = float(np.median(np.maximum(bayer[_even_slice(0.65, 0.85, meta.height), xs].astype(np.float64) - meta.black_level, 0.0)))

    bmin = max(min(band_top, band_center, band_bottom), 1e-6)
    bmax = max(band_top, band_center, band_bottom)
    band_spread_ev = math.log2(bmax / bmin) if bmax > 0 else 0.0

    return FrameMetrics(
        meta=meta,
        ch00=ch00,
        ch01=ch01,
        ch10=ch10,
        ch11=ch11,
        g_med=g_med,
        all_med=all_med,
        p99_raw=p99_raw,
        band_top=band_top,
        band_center=band_center,
        band_bottom=band_bottom,
        band_spread_ev=band_spread_ev,
        uniform_ok=(band_spread_ev <= band_tol),
        saturated=(p99_raw >= 0.95 * meta.white_level),
        near_black=(all_med < 20.0),
    )


def _imx410_predicted_ev(prev_den: int, cur_den: int) -> float | None:
    s0 = _IMX410_M33_STEPS.get(prev_den)
    s1 = _IMX410_M33_STEPS.get(cur_den)
    if s0 and s1:
        return math.log2(s0 / s1)
    return None


def analyze_series(
    paths: Iterable[pathlib.Path],
    black_level: float | None = None,
    white_level: float | None = None,
    ev_tol: float = 0.15,
    band_tol: float = 0.10,
) -> dict:
    frames: list[FrameMetrics] = []
    for p in sorted(paths):
        meta = parse_arw_metadata(p, black_level_override=black_level, white_level_override=white_level)
        bayer = load_raw_bayer(meta)
        frames.append(analyze_frame(meta, bayer, band_tol=band_tol))

    if not frames:
        raise ValueError("No .ARW files provided")

    frames.sort(key=lambda f: f.meta.exposure_sec, reverse=True)

    warnings: list[str] = []
    f_nums = {round(f.meta.f_number, 2) for f in frames if f.meta.f_number > 0}
    isos = {f.meta.iso for f in frames if f.meta.iso > 0}
    if len(f_nums) > 1:
        warnings.append(f"Aperture changed across series: {sorted(f_nums)}")
    if len(isos) > 1:
        warnings.append(f"ISO changed across series: {sorted(isos)}")

    steps: list[StepCheck] = []
    verified_max = frames[0].meta.speed_label if frames[0].uniform_ok and not frames[0].saturated else None
    chain_ok = verified_max is not None

    for prev, cur in zip(frames, frames[1:]):
        if prev.meta.exposure_sec <= 0 or cur.meta.exposure_sec <= 0:
            steps.append(StepCheck(prev.meta.speed_label, cur.meta.speed_label, 0.0, 0.0, 0.0, None, False, "Missing exposure metadata"))
            chain_ok = False
            continue
        expected_ev = math.log2(prev.meta.exposure_sec / cur.meta.exposure_sec)
        measured_ev = math.log2(max(prev.all_med, 1e-6) / max(cur.all_med, 1e-6))
        residual_ev = measured_ev - expected_ev
        pred_ev = _imx410_predicted_ev(prev.meta.exposure_den, cur.meta.exposure_den)
        notes = []
        if prev.saturated or cur.saturated:
            notes.append("saturated")
        if cur.near_black:
            notes.append("near_black")
        if not cur.uniform_ok:
            notes.append(f"band_spread={cur.band_spread_ev:.3f}EV")
        linear_ok = (abs(residual_ev) <= ev_tol) and not prev.saturated and not cur.saturated and not cur.near_black
        steps.append(
            StepCheck(
                prev_speed=prev.meta.speed_label,
                cur_speed=cur.meta.speed_label,
                expected_ev=expected_ev,
                measured_ev=measured_ev,
                residual_ev=residual_ev,
                imx410_m33_predicted_ev=pred_ev,
                linear_ok=linear_ok,
                note=", ".join(notes) if notes else "ok",
            )
        )
        if chain_ok and linear_ok and cur.uniform_ok:
            verified_max = cur.meta.speed_label
        else:
            chain_ok = False

    all_passed = all(f.uniform_ok and not f.saturated and not f.near_black for f in frames) and all(s.linear_ok for s in steps)

    return {
        "frames": [
            {
                "file": str(f.meta.path.name),
                "model": f.meta.model,
                "speed": f.meta.speed_label,
                "f_number": f.meta.f_number,
                "iso": f.meta.iso,
                "all_med": round(f.all_med, 2),
                "g_med": round(f.g_med, 2),
                "band_top": round(f.band_top, 2),
                "band_center": round(f.band_center, 2),
                "band_bottom": round(f.band_bottom, 2),
                "band_spread_ev": round(f.band_spread_ev, 4),
                "uniform_ok": f.uniform_ok,
                "saturated": f.saturated,
                "near_black": f.near_black,
            }
            for f in frames
        ],
        "steps": [dataclasses.asdict(s) for s in steps],
        "warnings": warnings,
        "verified_max_speed": verified_max,
        "all_passed": all_passed,
    }


def _collect_inputs(inputs: list[str]) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for raw_arg in inputs:
        p = pathlib.Path(raw_arg)
        if p.is_dir():
            files.extend(sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() == ".arw"))
        elif p.is_file():
            files.append(p)
    return files


def _print_report(report: dict) -> None:
    print("| File | Speed | Linear Med | Top / Ctr / Bot | Spread (EV) | Uniform |")
    print("| --- | --- | ---: | --- | ---: | --- |")
    for f in report["frames"]:
        bands = f"{f['band_top']:.1f} / {f['band_center']:.1f} / {f['band_bottom']:.1f}"
        flags = []
        if f["saturated"]:
            flags.append("SAT")
        if f["near_black"]:
            flags.append("DARK")
        status = "PASS" if (f["uniform_ok"] and not flags) else ("FAIL(" + ",".join(flags or ["BAND"]) + ")")
        print(f"| {f['file']} | {f['speed']} | {f['all_med']:.1f} | {bands} | {f['band_spread_ev']:.3f} | {status} |")

    if report["steps"]:
        print("\n| Step | Expected EV | Measured EV | Residual | IMX410 M33 Pred | Status |")
        print("| --- | ---: | ---: | ---: | ---: | --- |")
        for s in report["steps"]:
            pred = f"{s['imx410_m33_predicted_ev']:+.3f}" if s["imx410_m33_predicted_ev"] is not None else "-"
            st = "PASS" if s["linear_ok"] else f"FAIL ({s['note']})"
            print(f"| {s['prev_speed']} -> {s['cur_speed']} | {s['expected_ev']:+.3f} | {s['measured_ev']:+.3f} | {s['residual_ev']:+.3f} | {pred} | {st} |")

    for w in report["warnings"]:
        print(f"\nWARNING: {w}")
    print(f"\nVerified max speed: {report['verified_max_speed']} | Overall: {'PASS' if report['all_passed'] else 'FAIL'}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Sony .ARW linear exposure halving and vertical uniformity.")
    ap.add_argument("inputs", nargs="+", help=".ARW files or directories containing .ARW files")
    ap.add_argument("--black-level", type=float, default=None, help="Override black level (default: tag 0xC61A or 512)")
    ap.add_argument("--white-level", type=float, default=None, help="Override white level (default: tag 0xC61D or 16383)")
    ap.add_argument("--ev-tol", type=float, default=0.15, help="Max allowed |measured - expected| EV residual (default: 0.15)")
    ap.add_argument("--band-tol", type=float, default=0.10, help="Max allowed top/center/bottom spread in EV (default: 0.10)")
    ap.add_argument("--json-out", type=pathlib.Path, default=None, help="Optional JSON report path")
    args = ap.parse_args(argv)

    files = _collect_inputs(args.inputs)
    if not files:
        print("No .ARW files found in inputs.", file=sys.stderr)
        return 2

    report = analyze_series(
        files,
        black_level=args.black_level,
        white_level=args.white_level,
        ev_tol=args.ev_tol,
        band_tol=args.band_tol,
    )
    _print_report(report)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
