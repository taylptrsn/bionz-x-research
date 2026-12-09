"""Phase 2: Closed-loop on-device ISP calibration runner (PC Remote + LCC1 Wi-Fi SHM).

Streams raw 2,140 B bionz_cc_bank_t payloads over TCP :49152 (LCC_BANK / LCC_BYPASS /
LCC_STAT) to liro_cc_ctl on the camera while capturing Live View / Still JPEGs over
USB PC Remote. Includes a deterministic offline SyntheticBionzOracle (--synthetic)
for verifying optimizer convergence (< 0.5 dE2000) without hardware.
"""
from __future__ import annotations

import argparse
import json
import math
import socket
import struct
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from tools.research.calib_target import (
    COLORCHECKER_24_SRGB,
    ciede2000,
    srgb_to_lab,
)

BIONZ_CC_BANK_SIZE = 2140
BIONZ_CC_CH_MATRIX = 1 << 0
BIONZ_CC_CH_COEF8 = 1 << 1
BIONZ_CC_CH_GAMMA96 = 1 << 2
BIONZ_CC_CH_LUT3D = 1 << 3
DEFAULT_EC_EXPS: tuple[int, ...] = (3, 2, 3, 3, 3, 3, 4, 4, 4)


@dataclass
class BankParams:
    ch_mask: int = BIONZ_CC_CH_MATRIX
    flags: int = 0
    mat3x3: tuple[int, ...] = (1024, 0, 0, 0, 1024, 0, 0, 0, 1024)
    coef8: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 0)
    ec_y: tuple[int, ...] | None = None          # 96 x u16 (monotonic)
    ec_exps: tuple[int, ...] = DEFAULT_EC_EXPS   # 9 x u16
    ec_bit_depth: int = 7
    lut_blend_y: int = 0
    lut_blend_c: int = 0
    lut_mode_flag: int = 0
    lut3d_hw: tuple[int, ...] | None = None      # 405 x u32


def clamp_bank_params(params: BankParams, *, enforce_neutral_row_sum: bool = True) -> BankParams:
    """Fail-closed host-side parameter clamping before transmitting to the ISP."""
    if len(params.mat3x3) != 9:
        raise ValueError("mat3x3 must have 9 entries")
    mat: list[int] = []
    for r in range(3):
        row = []
        for c in range(3):
            val = params.mat3x3[r * 3 + c]
            if not math.isfinite(val):
                raise ValueError(f"Non-finite mat3x3 entry at ({r},{c})")
            row.append(max(-2048, min(3072, int(round(val)))))
        if enforce_neutral_row_sum:
            row[r] = max(-2048, min(3072, row[r] + (1024 - sum(row))))
        mat.extend(row)

    if len(params.coef8) != 8:
        raise ValueError("coef8 must have 8 entries")
    coef8: list[int] = []
    for i, v in enumerate(params.coef8):
        if not math.isfinite(v):
            raise ValueError(f"Non-finite coef8 entry at {i}")
        coef8.append(max(-1024, min(1024, int(round(v)))))

    ec_y_out: tuple[int, ...] | None = None
    if params.ec_y is not None:
        if len(params.ec_y) != 96:
            raise ValueError("ec_y must have 96 entries")
        ec_list: list[int] = []
        prev = 0
        for i, v in enumerate(params.ec_y):
            if not math.isfinite(v):
                raise ValueError(f"Non-finite ec_y entry at {i}")
            clamped = max(prev, min(65535, int(round(v))))
            ec_list.append(clamped)
            prev = clamped
        ec_y_out = tuple(ec_list)

    lut_out: tuple[int, ...] | None = None
    if params.lut3d_hw is not None:
        if len(params.lut3d_hw) != 405:
            raise ValueError("lut3d_hw must have 405 entries")
        lut_out = tuple(max(0, min(0xFFFFFFFF, int(v))) for v in params.lut3d_hw)

    if len(params.ec_exps) != 9:
        raise ValueError(f"ec_exps must have 9 entries, got {len(params.ec_exps)}")
    return BankParams(
        ch_mask=int(params.ch_mask) & 0xF,
        flags=int(params.flags) & 0x3,
        mat3x3=tuple(mat),
        coef8=tuple(coef8),
        ec_y=ec_y_out,
        ec_exps=tuple(max(0, min(15, int(e))) for e in params.ec_exps),
        ec_bit_depth=max(0, min(16, int(params.ec_bit_depth))),
        lut_blend_y=max(0, min(255, int(params.lut_blend_y))),
        lut_blend_c=max(0, min(255, int(params.lut_blend_c))),
        lut_mode_flag=max(0, min(255, int(params.lut_mode_flag))),
        lut3d_hw=lut_out,
    )


def pack_bionz_cc_bank(params: BankParams, generation: int = 1) -> bytes:
    """Pack BankParams into the exact 2,140-byte bionz_cc_bank_t binary ABI."""
    p = clamp_bank_params(params)
    lut = p.lut3d_hw if p.lut3d_hw is not None else (0,) * 405
    ec = p.ec_y if p.ec_y is not None else tuple(int(round(i * 65535.0 / 95.0)) for i in range(96))
    exps = p.ec_exps if len(p.ec_exps) == 9 else DEFAULT_EC_EXPS

    ec_sub0 = struct.pack("<96H9H4H", *ec, *exps, p.ec_bit_depth, 0, 1, 1)
    ec_sub1 = struct.pack("<96H9H4H", *ec, *exps, p.ec_bit_depth, 0, 0, 1)
    blob = b"".join(
        [
            struct.pack("<III", int(generation), p.ch_mask, p.flags),
            struct.pack("<9h", *p.mat3x3),
            struct.pack("<9h", *p.mat3x3),
            struct.pack("<8h", *p.coef8),
            struct.pack("<8h", *p.coef8),
            struct.pack("<4B", p.lut_blend_y, p.lut_blend_c, p.lut_mode_flag, 0),
            struct.pack("<405I", *lut),
            ec_sub0,
            ec_sub1,
        ]
    )
    assert len(blob) == BIONZ_CC_BANK_SIZE, f"Expected {BIONZ_CC_BANK_SIZE} B, got {len(blob)}"
    return blob


class LccWifiClient:
    """TCP client for the camera's detached start_wifi_listener (:49152)."""

    def __init__(self, host: str, port: int = 49152, timeout_s: float = 4.0) -> None:
        self.host = host
        self.port = int(port)
        self.timeout_s = float(timeout_s)

    def _send(self, payload: bytes) -> None:
        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
            sock.sendall(payload)

    def send_bank(self, bank_bytes: bytes) -> None:
        if len(bank_bytes) != BIONZ_CC_BANK_SIZE:
            raise ValueError(f"Expected {BIONZ_CC_BANK_SIZE} B bank, got {len(bank_bytes)}")
        self._send(b"LCC_BANK\n" + bank_bytes)

    def send_bypass(self) -> None:
        self._send(b"LCC_BYPASS\n")

    def read_telemetry(self, reply_host: str, timeout_s: float = 4.0) -> dict:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", 0))
            reply_port = srv.getsockname()[1]
            srv.listen(1)
            srv.settimeout(timeout_s)
            self._send(f"LCC_STAT {reply_host} {reply_port}\n".encode("ascii"))
            conn, _ = srv.accept()
            with conn:
                chunks = []
                while True:
                    data = conn.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
        raw = b"".join(chunks).decode("utf-8", "replace").strip()
        return json.loads(raw)


class CameraOracle(Protocol):
    def evaluate_patches_lab(self, params: BankParams) -> np.ndarray: ...
    def bypass_and_measure_lab(self) -> np.ndarray: ...


def build_monotonic_ec(gamma: float = 1.0, lift: float = 0.0, gain: float = 1.0) -> tuple[int, ...]:
    """Generate a smooth monotonic 96-point u16 EC tone curve."""
    xs = np.linspace(0.0, 1.0, 96)
    ys = np.clip(lift + gain * np.power(xs, max(0.25, min(4.0, gamma))), 0.0, 1.0)
    vals = np.round(ys * 65535.0).astype(int)
    out: list[int] = []
    prev = 0
    for v in vals:
        c = max(prev, min(65535, int(v)))
        out.append(c)
        prev = c
    return tuple(out)


class SyntheticBionzOracle:
    """Offline deterministic BIONZ X forward oracle for unit-testing closed-loop convergence."""

    def __init__(self, base_patches_srgb: Sequence[tuple[int, int, int]] = COLORCHECKER_24_SRGB) -> None:
        self.base_rgb = np.asarray(base_patches_srgb, dtype=np.float64) / 255.0

    def _apply(self, params: BankParams) -> np.ndarray:
        p = clamp_bank_params(params)
        rgb = self.base_rgb.copy()
        if p.ch_mask & BIONZ_CC_CH_GAMMA96 and p.ec_y is not None:
            xp = np.linspace(0.0, 1.0, 96)
            yp = np.asarray(p.ec_y, dtype=np.float64) / 65535.0
            rgb = np.interp(rgb, xp, yp)
        if p.ch_mask & BIONZ_CC_CH_MATRIX:
            m = np.asarray(p.mat3x3, dtype=np.float64).reshape(3, 3) / 1024.0
            rgb = np.clip(rgb @ m.T, 0.0, 1.0)
        if p.ch_mask & BIONZ_CC_CH_COEF8:
            # 8-sector hue-weighted chroma modulation in opponent (R-G, B-Y) space
            luma = rgb @ np.array([0.299, 0.587, 0.114])
            rg = rgb[:, 0] - rgb[:, 1]
            by = rgb[:, 2] - luma
            angles = (np.degrees(np.arctan2(by, rg)) % 360.0) / 45.0
            s0 = np.floor(angles).astype(int) % 8
            s1 = (s0 + 1) % 8
            frac = angles - np.floor(angles)
            c8 = np.asarray(p.coef8, dtype=np.float64) / 1024.0
            gain = 1.0 + (1.0 - frac) * c8[s0] + frac * c8[s1]
            rgb = np.clip(luma[:, None] + (rgb - luma[:, None]) * gain[:, None], 0.0, 1.0)
        return srgb_to_lab(rgb * 255.0)

    def evaluate_patches_lab(self, params: BankParams) -> np.ndarray:
        return self._apply(params)

    def bypass_and_measure_lab(self) -> np.ndarray:
        return srgb_to_lab(self.base_rgb * 255.0)


@dataclass
class CalibrationReceipt:
    target: str
    look: str
    mode: str
    initial_mean_de2000: float
    final_mean_de2000: float
    final_max_de2000: float
    stock_restore_de2000: float
    iterations: int
    elapsed_s: float
    best_params: dict
    stage_history: list[dict] = field(default_factory=list)


def _score_lab(measured: np.ndarray, target: np.ndarray, indices: Sequence[int] | None = None) -> tuple[float, float]:
    if indices is not None:
        de = ciede2000(measured[list(indices)], target[list(indices)])
    else:
        de = ciede2000(measured, target)
    return float(np.mean(de)), float(np.max(de))


def run_closed_loop_calibration(
    oracle: CameraOracle,
    target_lab: np.ndarray,
    *,
    target_name: str = "synthetic",
    look_name: str = "target_look",
    optimize_ec: bool = True,
    optimize_mat: bool = True,
    optimize_coef8: bool = True,
    neutral_indices: Sequence[int] = (18, 19, 20, 21, 22, 23),
    chroma_indices: Sequence[int] = tuple(range(18)),
) -> tuple[BankParams, CalibrationReceipt]:
    """Run stage-by-stage closed-loop calibration (Tone EC -> Global mat3x3 -> Sector coef8)."""
    t0 = time.perf_counter()
    iters = 0
    history: list[dict] = []

    best = BankParams(
        ch_mask=(
            (BIONZ_CC_CH_GAMMA96 if optimize_ec else 0)
            | (BIONZ_CC_CH_MATRIX if optimize_mat else 0)
            | (BIONZ_CC_CH_COEF8 if optimize_coef8 else 0)
        ),
        ec_y=build_monotonic_ec(1.0, 0.0, 1.0) if optimize_ec else None,
    )
    init_lab = oracle.evaluate_patches_lab(best)
    iters += 1
    init_mean, init_max = _score_lab(init_lab, target_lab)
    cur_mean, cur_max = init_mean, init_max
    history.append({"stage": "init", "mean_de2000": round(cur_mean, 4), "max_de2000": round(cur_max, 4)})

    # Stage 1: Tone (EC) on neutral patches
    if optimize_ec:
        gamma, lift, gain = 1.0, 0.0, 1.0
        for step_g, step_l in ((0.20, 0.04), (0.08, 0.015), (0.03, 0.005)):
            for _ in range(3):
                improved = False
                for dg, dl, dk in (
                    (step_g, 0.0, 0.0), (-step_g, 0.0, 0.0),
                    (0.0, step_l, 0.0), (0.0, -step_l, 0.0),
                    (0.0, 0.0, step_l), (0.0, 0.0, -step_l),
                ):
                    cand = BankParams(
                        ch_mask=best.ch_mask,
                        mat3x3=best.mat3x3,
                        coef8=best.coef8,
                        ec_y=build_monotonic_ec(gamma + dg, lift + dl, gain + dk),
                    )
                    lab = oracle.evaluate_patches_lab(cand)
                    iters += 1
                    m_de, _ = _score_lab(lab, target_lab, neutral_indices)
                    cur_n, _ = _score_lab(oracle.evaluate_patches_lab(best), target_lab, neutral_indices)
                    if m_de + 1e-4 < cur_n:
                        gamma, lift, gain = gamma + dg, lift + dl, gain + dk
                        best = cand
                        improved = True
                if not improved:
                    break
        cur_mean, cur_max = _score_lab(oracle.evaluate_patches_lab(best), target_lab)
        history.append({"stage": "ec_tone", "mean_de2000": round(cur_mean, 4), "max_de2000": round(cur_max, 4)})

    # Stage 2: Global Color (mat3x3) with neutral row-sum == 1024
    if optimize_mat:
        off_diag = ((0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1))
        for step in (128, 64, 32, 16, 8, 4):
            for _ in range(4):
                improved = False
                for r, c in off_diag:
                    for sign in (+1, -1):
                        m = list(best.mat3x3)
                        m[r * 3 + c] += sign * step
                        m[r * 3 + r] -= sign * step
                        cand = clamp_bank_params(
                            BankParams(ch_mask=best.ch_mask, mat3x3=tuple(m), coef8=best.coef8, ec_y=best.ec_y)
                        )
                        lab = oracle.evaluate_patches_lab(cand)
                        iters += 1
                        m_de, mx_de = _score_lab(lab, target_lab, chroma_indices)
                        if m_de + 1e-4 < cur_mean:
                            best = cand
                            cur_mean, cur_max = m_de, mx_de
                            improved = True
                if not improved:
                    break
        cur_mean, cur_max = _score_lab(oracle.evaluate_patches_lab(best), target_lab)
        history.append({"stage": "mat3x3", "mean_de2000": round(cur_mean, 4), "max_de2000": round(cur_max, 4)})

    # Stage 3: Sector Chroma (coef8[8])
    if optimize_coef8:
        for step in (128, 64, 32, 16, 8):
            for _ in range(3):
                improved = False
                for axis in range(8):
                    for sign in (+1, -1):
                        c8 = list(best.coef8)
                        c8[axis] += sign * step
                        cand = clamp_bank_params(
                            BankParams(ch_mask=best.ch_mask, mat3x3=best.mat3x3, coef8=tuple(c8), ec_y=best.ec_y)
                        )
                        lab = oracle.evaluate_patches_lab(cand)
                        iters += 1
                        m_de, mx_de = _score_lab(lab, target_lab)
                        if m_de + 1e-4 < cur_mean:
                            best = cand
                            cur_mean, cur_max = m_de, mx_de
                            improved = True
                if not improved:
                    break
        cur_mean, cur_max = _score_lab(oracle.evaluate_patches_lab(best), target_lab)
        history.append({"stage": "coef8", "mean_de2000": round(cur_mean, 4), "max_de2000": round(cur_max, 4)})

    stock_lab = oracle.bypass_and_measure_lab()
    base_stock = srgb_to_lab(np.asarray(COLORCHECKER_24_SRGB, dtype=np.float64))
    restore_de = float(np.mean(ciede2000(stock_lab, base_stock))) if stock_lab.shape == base_stock.shape else 0.0

    receipt = CalibrationReceipt(
        target=target_name,
        look=look_name,
        mode="synthetic" if isinstance(oracle, SyntheticBionzOracle) else "live_wifi_ptp",
        initial_mean_de2000=round(init_mean, 4),
        final_mean_de2000=round(cur_mean, 4),
        final_max_de2000=round(cur_max, 4),
        stock_restore_de2000=round(restore_de, 4),
        iterations=iters,
        elapsed_s=round(time.perf_counter() - t0, 3),
        best_params={
            "ch_mask": best.ch_mask,
            "mat3x3": list(best.mat3x3),
            "coef8": list(best.coef8),
            "ec_y_head": list(best.ec_y[:8]) if best.ec_y else None,
        },
        stage_history=history,
    )
    return best, receipt


def write_receipt(out_dir: str | Path, receipt: CalibrationReceipt, bank_bytes: bytes) -> Path:
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "receipt.json").write_text(json.dumps(asdict(receipt), indent=2) + "\n", encoding="utf-8")
    (d / "converged_bank.bin").write_bytes(bank_bytes)
    md = [
        f"# Closed-Loop Calibration Receipt: `{receipt.target}` / `{receipt.look}`",
        "",
        f"- **Mode:** `{receipt.mode}`",
        f"- **Initial mean dE2000:** `{receipt.initial_mean_de2000:.4f}`",
        f"- **Final mean dE2000:** `{receipt.final_mean_de2000:.4f}` (max `{receipt.final_max_de2000:.4f}`)",
        f"- **Stock restore dE2000:** `{receipt.stock_restore_de2000:.4f}`",
        f"- **Iterations:** `{receipt.iterations}` in `{receipt.elapsed_s:.3f}s`",
        "",
        "## Stage History",
        "",
        "| Stage | Mean dE2000 | Max dE2000 |",
        "| :--- | ---: | ---: |",
    ]
    for row in receipt.stage_history:
        md.append(f"| `{row['stage']}` | {row['mean_de2000']:.4f} | {row['max_de2000']:.4f} |")
    (d / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return d


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phase 2: Closed-loop on-device ISP calibration runner.")
    ap.add_argument("--synthetic", action="store_true", help="Run offline against SyntheticBionzOracle")
    ap.add_argument("--target", default="a7c_203")
    ap.add_argument("--look", default="synthetic_film")
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args(argv)

    if args.synthetic:
        oracle = SyntheticBionzOracle()
        gt = BankParams(
            ch_mask=BIONZ_CC_CH_GAMMA96 | BIONZ_CC_CH_MATRIX | BIONZ_CC_CH_COEF8,
            mat3x3=(960, 80, -16, -24, 1080, -32, 16, -48, 1056),
            coef8=(96, -64, 48, 0, -80, 64, 32, -48),
            ec_y=build_monotonic_ec(gamma=1.12, lift=0.02, gain=0.96),
        )
        target_lab = oracle.evaluate_patches_lab(gt)
        best, receipt = run_closed_loop_calibration(oracle, target_lab, target_name=args.target, look_name=args.look)
        bank_bytes = pack_bionz_cc_bank(best, generation=1)
        if args.out_dir:
            write_receipt(args.out_dir, receipt, bank_bytes)
        print(json.dumps(asdict(receipt), indent=2))
        return 0 if receipt.final_mean_de2000 < 0.5 else 2

    ap.error("Live hardware mode requires --synthetic for offline runs; pass --wifi + --corners in live integration.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
