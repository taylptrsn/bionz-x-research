"""Phase 0: Reference target & patch extraction harness for closed-loop ISP calibration.

Provides:
  - Mode A: Physical ColorChecker (24-patch Classic or arbitrary rows x cols)
    extraction from 4-corner JSON via exact 2D projective homography, sampling
    the inner 50% of each patch to avoid border bleed and specular edges.
  - Mode B: Calibrated monitor patch-grid generator (neutral gray ramp, 8-axis
    hue wheel, digital ColorChecker 24, or 3D RGB lattice) with exact corner
    metadata.
  - Repeatability pre-check: verifies 3+ consecutive Stock frames stay within
    <= 0.3 dE2000 before starting an optimization loop.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw

COLORCHECKER_24_NAMES: tuple[str, ...] = (
    "dark_skin", "light_skin", "blue_sky", "foliage", "blue_flower", "bluish_green",
    "orange", "purplish_blue", "moderate_red", "purple", "yellow_green", "orange_yellow",
    "blue", "green", "red", "yellow", "magenta", "cyan",
    "white_9.5", "neutral_8", "neutral_6.5", "neutral_5", "neutral_3.5", "black_2",
)

# Standard BabelColor D65 sRGB (0..255) reference patches for ColorChecker Classic 24.
COLORCHECKER_24_SRGB: tuple[tuple[int, int, int], ...] = (
    (115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170),
    (214, 126, 44), (80, 91, 166), (193, 90, 99), (94, 60, 108), (157, 188, 64), (224, 163, 46),
    (56, 61, 150), (70, 148, 73), (175, 54, 60), (231, 199, 31), (187, 86, 149), (8, 133, 161),
    (243, 243, 242), (200, 200, 200), (160, 160, 160), (122, 122, 121), (85, 85, 85), (52, 52, 52),
)


@dataclass(frozen=True)
class PatchMeasurement:
    index: int
    row: int
    col: int
    name: str
    rgb: tuple[float, float, float]
    lab: tuple[float, float, float]
    chroma: float
    noise_lab_std: float
    sample_count: int


def srgb_to_linear(rgb_01: np.ndarray) -> np.ndarray:
    arr = np.clip(np.asarray(rgb_01, dtype=np.float64), 0.0, 1.0)
    return np.where(arr <= 0.04045, arr / 12.92, np.power((arr + 0.055) / 1.055, 2.4))


def srgb_to_lab(rgb_255: np.ndarray) -> np.ndarray:
    """Convert sRGB (0..255, shape (..., 3)) to CIE L*a*b* (D65)."""
    lin = srgb_to_linear(np.asarray(rgb_255, dtype=np.float64) / 255.0)
    # sRGB D65 -> XYZ
    m = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ],
        dtype=np.float64,
    )
    xyz = lin @ m.T
    # D65 reference white
    ref = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)
    t = xyz / ref
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    f = np.where(t > eps, np.cbrt(t), (kappa * t + 16.0) / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def ciede2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """Vectorized CIEDE2000 color difference (Sharma et al. 2005)."""
    l1 = np.asarray(lab1, dtype=np.float64)
    l2 = np.asarray(lab2, dtype=np.float64)
    L1, a1, b1 = l1[..., 0], l1[..., 1], l1[..., 2]
    L2, a2, b2 = l2[..., 0], l2[..., 1], l2[..., 2]

    C1 = np.hypot(a1, b1)
    C2 = np.hypot(a2, b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = np.power(C_bar, 7.0)
    G = 0.5 * (1.0 - np.sqrt(C_bar7 / (C_bar7 + 25.0**7)))

    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = np.hypot(a1p, b1)
    C2p = np.hypot(a2p, b2)

    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0

    dLp = L2 - L1
    dCp = C2p - C1p

    Cprod = C1p * C2p
    dh = h2p - h1p
    dhp = np.where(
        Cprod == 0.0,
        0.0,
        np.where(np.abs(dh) <= 180.0, dh, np.where(dh > 180.0, dh - 360.0, dh + 360.0)),
    )
    dHp = 2.0 * np.sqrt(np.maximum(Cprod, 0.0)) * np.sin(np.radians(0.5 * dhp))

    L_barp = 0.5 * (L1 + L2)
    C_barp = 0.5 * (C1p + C2p)
    hsum = h1p + h2p
    h_barp = np.where(
        Cprod == 0.0,
        hsum,
        np.where(
            np.abs(h1p - h2p) <= 180.0,
            0.5 * hsum,
            np.where(hsum < 360.0, 0.5 * (hsum + 360.0), 0.5 * (hsum - 360.0)),
        ),
    )

    T = (
        1.0
        - 0.17 * np.cos(np.radians(h_barp - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * h_barp))
        + 0.32 * np.cos(np.radians(3.0 * h_barp + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * h_barp - 63.0))
    )
    d_theta = 30.0 * np.exp(-np.square((h_barp - 275.0) / 25.0))
    C_barp7 = np.power(C_barp, 7.0)
    RC = 2.0 * np.sqrt(C_barp7 / (C_barp7 + 25.0**7))
    L50_sq = np.square(L_barp - 50.0)
    SL = 1.0 + (0.015 * L50_sq) / np.sqrt(20.0 + L50_sq)
    SC = 1.0 + 0.045 * C_barp
    SH = 1.0 + 0.015 * C_barp * T
    RT = -np.sin(np.radians(2.0 * d_theta)) * RC

    term_L = dLp / SL
    term_C = dCp / SC
    term_H = dHp / SH
    return np.sqrt(np.maximum(term_L**2 + term_C**2 + term_H**2 + RT * term_C * term_H, 0.0))


def compute_homography(
    src_pts: Sequence[Sequence[float]],
    dst_pts: Sequence[Sequence[float]],
) -> np.ndarray:
    """Compute 3x3 projective homography mapping 4 src_pts -> 4 dst_pts."""
    if len(src_pts) != 4 or len(dst_pts) != 4:
        raise ValueError("Homography requires exactly 4 point pairs")
    A = np.zeros((8, 8), dtype=np.float64)
    b = np.zeros(8, dtype=np.float64)
    for i in range(4):
        x, y = float(src_pts[i][0]), float(src_pts[i][1])
        u, v = float(dst_pts[i][0]), float(dst_pts[i][1])
        A[2 * i] = [x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y]
        b[2 * i] = u
        A[2 * i + 1] = [0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y]
        b[2 * i + 1] = v
    h = np.linalg.solve(A, b)
    return np.array([[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1.0]], dtype=np.float64)


def load_corners(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "corners" not in data or len(data["corners"]) != 4:
        raise ValueError(f"Invalid corners JSON in {path}: expected 4 corners")
    data.setdefault("rows", 4)
    data.setdefault("cols", 6)
    return data


def save_corners(
    path: str | Path,
    corners: Sequence[Sequence[float]],
    rows: int = 4,
    cols: int = 6,
    names: Sequence[str] | None = None,
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload: dict = {
        "corners": [[float(x), float(y)] for x, y in corners],
        "rows": int(rows),
        "cols": int(cols),
    }
    if names is not None:
        payload["names"] = list(names)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out


def extract_patches(
    img_rgb: np.ndarray,
    corners: Sequence[Sequence[float]],
    rows: int = 4,
    cols: int = 6,
    inner_frac: float = 0.50,
    samples_per_axis: int = 12,
    names: Sequence[str] | None = None,
) -> list[PatchMeasurement]:
    """Extract inner-50% patch statistics from an RGB image using 4-corner homography."""
    arr = np.asarray(img_rgb, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"Expected HxWx3 RGB array, got shape {arr.shape}")
    h_img, w_img, _ = arr.shape
    unit_sq = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    H = compute_homography(unit_sq, corners)

    margin = 0.5 * (1.0 - float(inner_frac))
    grid = np.linspace(margin, 1.0 - margin, int(samples_per_axis))
    du, dv = np.meshgrid(grid, grid)
    du = du.ravel()
    dv = dv.ravel()

    results: list[PatchMeasurement] = []
    idx = 0
    for r in range(int(rows)):
        for c in range(int(cols)):
            u = (c + du) / float(cols)
            v = (r + dv) / float(rows)
            pts = np.stack([u, v, np.ones_like(u)], axis=0)
            proj = H @ pts
            px = np.round(proj[0] / proj[2]).astype(np.int64)
            py = np.round(proj[1] / proj[2]).astype(np.int64)
            px = np.clip(px, 0, w_img - 1)
            py = np.clip(py, 0, h_img - 1)
            rgb_samples = arr[py, px]
            lab_samples = srgb_to_lab(rgb_samples)

            mean_rgb = tuple(float(x) for x in rgb_samples.mean(axis=0))
            mean_lab = tuple(float(x) for x in lab_samples.mean(axis=0))
            chroma = float(math.hypot(mean_lab[1], mean_lab[2]))
            noise_std = float(np.sqrt(np.mean(np.sum(np.square(lab_samples - np.array(mean_lab)), axis=1))))

            if names and idx < len(names):
                pname = str(names[idx])
            elif rows == 4 and cols == 6 and idx < len(COLORCHECKER_24_NAMES):
                pname = COLORCHECKER_24_NAMES[idx]
            else:
                pname = f"patch_{r}_{c}"

            results.append(
                PatchMeasurement(
                    index=idx,
                    row=r,
                    col=c,
                    name=pname,
                    rgb=mean_rgb,
                    lab=mean_lab,
                    chroma=chroma,
                    noise_lab_std=noise_std,
                    sample_count=int(rgb_samples.shape[0]),
                )
            )
            idx += 1
    return results


def check_repeatability(
    frames_rgb: Sequence[np.ndarray],
    corners: Sequence[Sequence[float]],
    rows: int = 4,
    cols: int = 6,
    max_de2000: float = 0.30,
) -> tuple[bool, float, list[float]]:
    """Fail-closed repeatability pre-check across 3+ consecutive Stock frames."""
    if len(frames_rgb) < 2:
        raise ValueError("Repeatability check requires at least 2 frames (recommended: 3)")
    labs = [
        np.array([p.lab for p in extract_patches(f, corners, rows=rows, cols=cols)], dtype=np.float64)
        for f in frames_rgb
    ]
    n_patches = labs[0].shape[0]
    per_patch_max = np.zeros(n_patches, dtype=np.float64)
    for i in range(len(labs)):
        for j in range(i + 1, len(labs)):
            de = ciede2000(labs[i], labs[j])
            per_patch_max = np.maximum(per_patch_max, de)
    overall_max = float(np.max(per_patch_max)) if n_patches else 0.0
    return (overall_max <= float(max_de2000), overall_max, [float(x) for x in per_patch_max])


def build_monitor_preset(preset: str) -> tuple[list[tuple[int, int, int]], int, int, list[str]]:
    """Return (patches_rgb, rows, cols, names) for a calibrated monitor patch grid."""
    key = preset.strip().lower()
    if key == "colorchecker24":
        return list(COLORCHECKER_24_SRGB), 4, 6, list(COLORCHECKER_24_NAMES)
    if key == "gray_ramp":
        vals = np.round(np.linspace(16, 245, 24)).astype(int)
        patches = [(int(v), int(v), int(v)) for v in vals]
        names = [f"gray_{i:02d}_{v}" for i, v in enumerate(vals)]
        return patches, 4, 6, names
    if key == "hue_wheel_8":
        # 8 hue sectors (0..315 deg) x 3 saturation rings (0.35, 0.65, 0.95) = 24 patches
        patches: list[tuple[int, int, int]] = []
        names: list[str] = []
        for s_idx, sat in enumerate((0.35, 0.65, 0.95)):
            for h_idx in range(8):
                hue = (h_idx * 45.0) / 360.0
                # HSV with V=0.85
                v = 0.85
                c = v * sat
                x = c * (1.0 - abs(((hue * 6.0) % 2.0) - 1.0))
                m = v - c
                sector = int(hue * 6.0) % 6
                if sector == 0:
                    r, g, b = c, x, 0.0
                elif sector == 1:
                    r, g, b = x, c, 0.0
                elif sector == 2:
                    r, g, b = 0.0, c, x
                elif sector == 3:
                    r, g, b = 0.0, x, c
                elif sector == 4:
                    r, g, b = x, 0.0, c
                else:
                    r, g, b = c, 0.0, x
                patches.append(
                    (
                        int(round((r + m) * 255.0)),
                        int(round((g + m) * 255.0)),
                        int(round((b + m) * 255.0)),
                    )
                )
                names.append(f"hue_{h_idx * 45:03d}_sat_{int(sat * 100)}")
        return patches, 3, 8, names
    if key == "lattice_3d":
        levels = (32, 128, 224)
        patches = [(r, g, b) for r in levels for g in levels for b in levels]
        names = [f"rgb_{r}_{g}_{b}" for r, g, b in patches]
        return patches, 3, 9, names
    raise ValueError(f"Unknown monitor preset: {preset!r}")


def generate_patch_grid_image(
    patches_rgb: Sequence[tuple[int, int, int]],
    rows: int,
    cols: int,
    width: int = 1920,
    height: int = 1080,
    margin_px: int = 80,
    gap_px: int = 12,
    names: Sequence[str] | None = None,
) -> tuple[Image.Image, dict]:
    """Generate a dark-surround monitor calibration grid PNG + exact corners dict."""
    img = Image.new("RGB", (int(width), int(height)), (18, 18, 18))
    draw = ImageDraw.Draw(img)
    x0, y0 = int(margin_px), int(margin_px)
    x1, y1 = int(width) - int(margin_px), int(height) - int(margin_px)
    cell_w = (x1 - x0) / float(cols)
    cell_h = (y1 - y0) / float(rows)
    half_gap = gap_px / 2.0

    for idx, rgb in enumerate(patches_rgb[: rows * cols]):
        r, c = divmod(idx, cols)
        px0 = int(round(x0 + c * cell_w + half_gap))
        py0 = int(round(y0 + r * cell_h + half_gap))
        px1 = int(round(x0 + (c + 1) * cell_w - half_gap))
        py1 = int(round(y0 + (r + 1) * cell_h - half_gap))
        draw.rectangle([px0, py0, px1, py1], fill=tuple(int(v) for v in rgb))

    # Draw subtle white corner L-fiducials outside the chart bounding box
    fid = 24
    for cx, cy, dx, dy in (
        (x0 - 8, y0 - 8, -fid, -fid),
        (x1 + 8, y0 - 8, fid, -fid),
        (x1 + 8, y1 + 8, fid, fid),
        (x0 - 8, y1 + 8, -fid, fid),
    ):
        draw.line([(cx, cy), (cx + dx, cy)], fill=(230, 230, 230), width=3)
        draw.line([(cx, cy), (cx, cy + dy)], fill=(230, 230, 230), width=3)

    corners_meta = {
        "corners": [[float(x0), float(y0)], [float(x1), float(y0)], [float(x1), float(y1)], [float(x0), float(y1)]],
        "rows": int(rows),
        "cols": int(cols),
        "names": list(names) if names is not None else [f"patch_{i}" for i in range(rows * cols)],
    }
    return img, corners_meta


def _load_rgb(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float64)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phase 0 reference target & patch extraction harness.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate-grid", help="Generate a calibrated monitor patch-grid PNG + corners JSON.")
    p_gen.add_argument("--preset", default="hue_wheel_8", choices=("colorchecker24", "gray_ramp", "hue_wheel_8", "lattice_3d"))
    p_gen.add_argument("--width", type=int, default=1920)
    p_gen.add_argument("--height", type=int, default=1080)
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--corners-out", required=True)

    p_ext = sub.add_parser("extract", help="Extract inner-50% patch Lab stats from an image.")
    p_ext.add_argument("--image", required=True)
    p_ext.add_argument("--corners", required=True)
    p_ext.add_argument("--inner-frac", type=float, default=0.50)
    p_ext.add_argument("--out", default="")

    p_rep = sub.add_parser("check-repeat", help="Verify 3+ Stock frames stay within <= max_de dE2000.")
    p_rep.add_argument("--images", nargs="+", required=True)
    p_rep.add_argument("--corners", required=True)
    p_rep.add_argument("--max-de", type=float, default=0.30)

    args = ap.parse_args(argv)

    if args.cmd == "generate-grid":
        patches, rows, cols, names = build_monitor_preset(args.preset)
        img, meta = generate_patch_grid_image(patches, rows, cols, width=args.width, height=args.height, names=names)
        out_img = Path(args.out)
        out_img.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_img)
        save_corners(args.corners_out, meta["corners"], rows=rows, cols=cols, names=names)
        print(json.dumps({"image": str(out_img), "corners": str(args.corners_out), "rows": rows, "cols": cols}))
        return 0

    if args.cmd == "extract":
        meta = load_corners(args.corners)
        res = extract_patches(
            _load_rgb(args.image),
            meta["corners"],
            rows=meta["rows"],
            cols=meta["cols"],
            inner_frac=args.inner_frac,
            names=meta.get("names"),
        )
        payload = {"image": args.image, "patches": [asdict(p) for p in res]}
        txt = json.dumps(payload, indent=2)
        if args.out:
            Path(args.out).write_text(txt + "\n", encoding="utf-8")
        else:
            print(txt)
        return 0

    if args.cmd == "check-repeat":
        meta = load_corners(args.corners)
        frames = [_load_rgb(p) for p in args.images]
        ok, max_de, per_patch = check_repeatability(
            frames, meta["corners"], rows=meta["rows"], cols=meta["cols"], max_de2000=args.max_de
        )
        print(json.dumps({"ok": ok, "max_de2000": round(max_de, 4), "threshold": args.max_de, "n_frames": len(frames)}))
        return 0 if ok else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
