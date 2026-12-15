#!/usr/bin/env python3
"""Hands-free PC Remote shutter-speed sweep and .ARW linearity evaluator for EShutterSpeed.mod.

Reuses `tools.research.filmsim_auto_eval` (PC Remote 0x9207/0x9209 stepping, pipe
recovery, and S1+S2 still capture over 0xFFFFC001) and `tools.research.arw_linearity_check`
to verify real electronic shutter speeds (> 1/4000 s) without touching the camera.

Subcommands:
    run   --target ilce_7c_203 [--speeds 1/2000,1/4000,1/8000,1/16000] [--lock-mf] [--out-dir <dir>]
    probe --target ilce_7c_203 [--max-target 1/32000]
    score --dir <dir> [--json-out <json>]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import struct
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.research.arw_linearity_check import (
    _collect_inputs,
    _print_report,
    analyze_frame,
    analyze_series,
    load_raw_bayer,
    parse_arw_metadata,
)
from tools.research.filmsim_auto_eval import (
    SONY_PROP_COMPRESSION,
    SONY_PROP_EXPOSURE_MODE,
    SONY_PROP_FNUMBER,
    SONY_PROP_FOCUS_MODE,
    SONY_PROP_ISO,
    SONY_PROP_SHUTTER,
    _reopen_ptp_no_close,
    _set_prop_with_readback,
    _step_prop_to_target,
    capture_still_objects,
    parse_fnumber_spec,
    parse_shutter_spec,
    shutter_to_seconds,
    snapshot_camera_profile,
)

DEFAULT_SPEEDS: tuple[str, ...] = ("1/2000", "1/4000", "1/8000", "1/16000")


def shutter_log2_key(raw: int) -> float:
    """Monotonic log2(seconds) key for uniform EV-stop stepping in _step_prop_to_target."""
    return math.log2(max(shutter_to_seconds(raw), 1e-9))


def format_shutter_raw(raw: int) -> str:
    """Format Sony 0xD20D UINT32 ((num << 16) | den) as '1/8000' or '2s'."""
    num = (int(raw) >> 16) & 0xFFFF
    den = int(raw) & 0xFFFF
    if den == 0:
        return "Bulb"
    if num == 1 and den >= 2:
        return f"1/{den}"
    sec = num / den
    if sec < 1.0:
        return f"1/{round(1.0 / sec)}"
    if num % den == 0:
        return f"{num // den}s"
    return f"{sec:.2f}s"


def shutter_matches(actual_raw: int, target_raw: int, tol_ev: float = 0.08) -> bool:
    """Return True if actual 0xD20D value is within tol_ev stops of target_raw."""
    return abs(shutter_log2_key(actual_raw) - shutter_log2_key(target_raw)) <= tol_ev


def _open_pc_remote(target: str, backend: str) -> tuple[Any, Any, list[Any]]:
    from tools.research.ptp_cli import _open_ptp

    client, settings = _open_ptp(device_index=0, backend=backend, target=target)
    if client is None or settings is None:
        raise RuntimeError(f"Failed to open PC Remote PTP session (target={target}, backend={backend})")

    def _reopen(old_c: Any) -> tuple[Any, Any]:
        return _reopen_ptp_no_close(old_c, device_index=0, backend=backend, target=target)

    session_box: list[Any] = [client, settings, _reopen]
    return client, settings, session_box



def _step_prop_once_patient(
    client: Any,
    settings: Any,
    code: int,
    step_dir: int,
    *,
    wait_s: float = 2.5,
    session_box: list[Any] | None = None,
) -> int | None:
    c = session_box[0] if session_box else client
    st = session_box[1] if session_box else settings
    before = getattr(st, "properties", {}).get(code, {}).get("current")

    def _reopen_if_possible() -> bool:
        nonlocal c, st
        if session_box and len(session_box) >= 3 and callable(session_box[2]):
            c, st = session_box[2](c)
            session_box[0], session_box[1] = c, st
            return True
        return False

    for att in range(2):
        try:
            if hasattr(c, "drain_events"):
                c.drain_events()
            rc = c.drv.sendWriteCommand(0x9207, [code], struct.pack("<b", step_dir))
            break
        except Exception:
            if att == 0 and _reopen_if_possible():
                continue
            return before
    if rc != 0x2001:
        return before
    dl = time.monotonic() + wait_s
    while time.monotonic() < dl:
        time.sleep(0.10)
        try:
            if hasattr(c, "drain_events"):
                c.drain_events()
            if hasattr(st, "refresh"):
                st.refresh()
        except Exception:
            if not _reopen_if_possible():
                break
        cur = getattr(st, "properties", {}).get(code, {}).get("current")
        if cur is not None and cur != before:
            return int(cur)
    cur = getattr(st, "properties", {}).get(code, {}).get("current")
    return int(cur) if isinstance(cur, int) else before


def _step_prop_to_target_patient(
    client: Any,
    settings: Any,
    code: int,
    target_val: int,
    *,
    key_fn: Any = float,
    max_steps: int = 48,
    wait_s: float = 2.5,
    session_box: list[Any] | None = None,
) -> tuple[int | None, int]:
    """Patient 0x9207 stepper (wait_s=2.5, drain_events) for ILCE-7C ~1.2s readback latency."""
    st = session_box[1] if session_box else settings
    if st is None:
        return None, 0
    try:
        if hasattr(st, "refresh"):
            st.refresh()
    except Exception:
        if session_box and len(session_box) >= 3 and callable(session_box[2]):
            c_new, st_new = session_box[2](session_box[0])
            session_box[0], session_box[1] = c_new, st_new
            st = st_new
    desc = (getattr(st, "properties", {}) or {}).get(code)
    if not desc or desc.get("enabled") != 1:
        return desc.get("current") if desc else None, 0
    cur = desc.get("current")
    if not isinstance(cur, int) or cur == target_val:
        return cur, 0

    tgt_k = float(key_fn(target_val))
    cur_k = float(key_fn(cur))
    best_dist = abs(cur_k - tgt_k)
    if best_dist < 1e-6:
        return cur, 0

    if code in (SONY_PROP_ISO, SONY_PROP_FNUMBER):
        step_dir = 1 if tgt_k > cur_k else -1
    elif code == SONY_PROP_SHUTTER:
        step_dir = -1 if tgt_k > cur_k else 1
    else:
        return _step_prop_to_target(
            client, settings, code, target_val,
            key_fn=key_fn, max_steps=max_steps, session_box=session_box,
        )

    net_steps = 0
    for _ in range(max_steps):
        nxt = _step_prop_once_patient(client, settings, code, step_dir, wait_s=wait_s, session_box=session_box)
        if nxt is None or nxt == cur:
            break
        net_steps += step_dir
        nxt_dist = abs(float(key_fn(nxt)) - tgt_k)
        if nxt == target_val or nxt_dist < 1e-6:
            return nxt, net_steps
        if nxt_dist > best_dist and abs(net_steps) > 1:
            back = _step_prop_once_patient(client, settings, code, -step_dir, wait_s=wait_s, session_box=session_box)
            if back is not None and back != nxt:
                net_steps -= step_dir
                cur = back
            break
        cur = nxt
        best_dist = nxt_dist
    return cur, net_steps


def _restore_profile(
    client: Any,
    settings: Any,
    orig: dict[str, int],
    *,
    session_box: list[Any] | None = None,
    step_fn: Callable[..., tuple[int | None, int]] = _step_prop_to_target_patient,
) -> list[str]:
    warnings: list[str] = []
    if not orig:
        return warnings
    c = session_box[0] if session_box else client
    st = session_box[1] if session_box else settings

    if "shutter" in orig:
        try:
            cur_sh, _ = step_fn(
                c, st, SONY_PROP_SHUTTER, int(orig["shutter"]),
                key_fn=shutter_log2_key, max_steps=48, session_box=session_box,
            )
            if cur_sh is None or not shutter_matches(cur_sh, int(orig["shutter"])):
                warnings.append(f"Restore shutter -> {format_shutter_raw(orig['shutter'])} ended at {cur_sh}")
        except Exception as exc:
            warnings.append(f"Restore shutter failed: {exc}")

    if "iso" in orig:
        try:
            step_fn(
                c, st, SONY_PROP_ISO, int(orig["iso"]),
                key_fn=lambda v: 0.0 if v == 0xFFFFFF else float(v), max_steps=32, session_box=session_box,
            )
        except Exception as exc:
            warnings.append(f"Restore ISO failed: {exc}")

    if "fnumber" in orig:
        try:
            step_fn(
                c, st, SONY_PROP_FNUMBER, int(orig["fnumber"]),
                key_fn=float, max_steps=32, session_box=session_box,
            )
        except Exception as exc:
            warnings.append(f"Restore F-Number failed: {exc}")

    if "focus_mode" in orig:
        try:
            _set_prop_with_readback(c, st, SONY_PROP_FOCUS_MODE, int(orig["focus_mode"]), timeout_s=2.0)
        except Exception as exc:
            warnings.append(f"Restore FocusMode failed: {exc}")

    return warnings


def probe_shutter_ceiling(
    client: Any,
    settings: Any,
    *,
    max_target: str = "1/32000",
    session_box: list[Any] | None = None,
    step_fn: Callable[..., tuple[int | None, int]] = _step_prop_to_target_patient,
) -> dict[str, Any]:
    """Step 0xD20D toward max_target without shooting, report ceiling, and restore original."""
    if hasattr(settings, "refresh"):
        settings.refresh()
    orig = snapshot_camera_profile(settings)
    want_raw = parse_shutter_spec(max_target)
    try:
        actual_raw, net_steps = step_fn(
            client, settings, SONY_PROP_SHUTTER, want_raw,
            key_fn=shutter_log2_key, max_steps=48, session_box=session_box,
        )
        reached_label = format_shutter_raw(actual_raw) if isinstance(actual_raw, int) else "unknown"
        return {
            "target": max_target,
            "target_raw": want_raw,
            "actual": reached_label,
            "actual_raw": actual_raw,
            "reached": isinstance(actual_raw, int) and shutter_matches(actual_raw, want_raw),
            "net_steps": net_steps,
            "orig_shutter": format_shutter_raw(orig["shutter"]) if "shutter" in orig else None,
        }
    finally:
        _restore_profile(client, settings, {"shutter": orig["shutter"]} if "shutter" in orig else {},
                         session_box=session_box, step_fn=step_fn)


def run_sweep(
    client: Any,
    settings: Any,
    out_dir: Path,
    *,
    speeds: Sequence[str] = DEFAULT_SPEEDS,
    session_box: list[Any] | None = None,
    iso: int | None = None,
    aperture: str | None = None,
    lock_mf: bool = False,
    flicker_check: bool = True,
    flicker_tol_ev: float = 0.05,
    settle_s: float = 0.40,
    shoot_clamped: bool = False,
    ev_tol: float = 0.15,
    band_tol: float = 0.10,
    black_level: float | None = None,
    white_level: float | None = None,
    capture_fn: Callable[..., list[dict[str, Any]]] = capture_still_objects,
    step_fn: Callable[..., tuple[int | None, int]] = _step_prop_to_target_patient,
) -> dict[str, Any]:
    """Run hands-free PC Remote shutter sweep, pull .ARW files, and score linearity."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if hasattr(settings, "refresh"):
        settings.refresh()

    orig = snapshot_camera_profile(settings)
    props = getattr(settings, "properties", {}) or {}
    warnings: list[str] = []

    exp_mode = props.get(SONY_PROP_EXPOSURE_MODE, {}).get("current")
    if isinstance(exp_mode, int) and exp_mode not in (1, 4):
        warnings.append(f"ExposureProgramMode=0x{exp_mode:x} (recommended: M=1 or S=4 for shutter sweep)")

    comp = props.get(SONY_PROP_COMPRESSION, {}).get("current")
    if isinstance(comp, int) and comp in (2, 3, 4):
        warnings.append(f"CompressionSetting={comp} appears JPEG-only; enable RAW or RAW+JPEG for .ARW capture")

    sweep_rows: list[dict[str, Any]] = []
    captured_arws: list[Path] = []
    flicker_info: dict[str, Any] | None = None

    try:
        if iso is not None:
            step_fn(
                client, settings, SONY_PROP_ISO, int(iso),
                key_fn=lambda v: 0.0 if v == 0xFFFFFF else float(v), max_steps=32, session_box=session_box,
            )
        if aperture is not None:
            step_fn(
                client, settings, SONY_PROP_FNUMBER, parse_fnumber_spec(aperture),
                key_fn=float, max_steps=32, session_box=session_box,
            )
        if lock_mf:
            _set_prop_with_readback(client, settings, SONY_PROP_FOCUS_MODE, 1, timeout_s=2.0)

        # Optional 2-shot flicker sanity check at 1/4000 s (or first speed)
        if flicker_check and speeds:
            fl_spec = "1/4000" if "1/4000" in speeds else speeds[0]
            fl_raw = parse_shutter_spec(fl_spec)
            step_fn(
                client, settings, SONY_PROP_SHUTTER, fl_raw,
                key_fn=shutter_log2_key, max_steps=48, session_box=session_box,
            )
            time.sleep(settle_s)
            fl_dir = out_dir / "flicker"
            fl_dir.mkdir(parents=True, exist_ok=True)
            fl_arws: list[Path] = []
            for tag in ("flicker_a", "flicker_b"):
                objs = capture_fn(
                    client, settings, fl_dir, tag,
                    session_box=session_box, af_hold_s=0.15 if lock_mf else None,
                )
                for ob in objs:
                    p = fl_dir / ob["file"]
                    if p.suffix.lower() == ".arw" and p.exists():
                        fl_arws.append(p)
                        break
            if len(fl_arws) == 2:
                m_a = analyze_frame(parse_arw_metadata(fl_arws[0], black_level, white_level), load_raw_bayer(parse_arw_metadata(fl_arws[0], black_level, white_level)), band_tol=band_tol)
                m_b = analyze_frame(parse_arw_metadata(fl_arws[1], black_level, white_level), load_raw_bayer(parse_arw_metadata(fl_arws[1], black_level, white_level)), band_tol=band_tol)
                delta_ev = abs(math.log2(max(m_a.all_med, 1e-6) / max(m_b.all_med, 1e-6)))
                fl_ok = delta_ev <= flicker_tol_ev
                flicker_info = {
                    "speed": fl_spec,
                    "med_a": round(m_a.all_med, 2),
                    "med_b": round(m_b.all_med, 2),
                    "delta_ev": round(delta_ev, 4),
                    "ok": fl_ok,
                }
                if not fl_ok:
                    msg = f"FLICKER_WARNING: {fl_spec} back-to-back shots differed by {delta_ev:.3f} EV (> {flicker_tol_ev} EV)"
                    warnings.append(msg)
                    print(f"[flicker] {msg}", flush=True)
                else:
                    print(f"[flicker] {fl_spec} steady: delta={delta_ev:.3f} EV (PASS)", flush=True)

        for idx, spec in enumerate(speeds):
            want_raw = parse_shutter_spec(spec)
            actual_raw, net_steps = step_fn(
                client, settings, SONY_PROP_SHUTTER, want_raw,
                key_fn=shutter_log2_key, max_steps=48, session_box=session_box,
            )
            reached = isinstance(actual_raw, int) and shutter_matches(actual_raw, want_raw)
            actual_label = format_shutter_raw(actual_raw) if isinstance(actual_raw, int) else "unknown"
            row: dict[str, Any] = {
                "target": spec,
                "target_raw": want_raw,
                "actual": actual_label,
                "actual_raw": actual_raw,
                "reached": reached,
                "net_steps": net_steps,
                "arw_file": None,
            }
            if not reached and not shoot_clamped:
                print(f"[sweep] target {spec} not reached (camera capped at {actual_label}); skipping shot", flush=True)
                sweep_rows.append(row)
                continue

            time.sleep(settle_s)
            stem = f"{idx + 1:02d}_{spec.replace('/', '-')}"
            objs = capture_fn(
                client, settings, out_dir, stem,
                session_box=session_box, af_hold_s=0.15 if lock_mf else None,
            )
            for ob in objs:
                p = out_dir / ob["file"]
                if p.suffix.lower() == ".arw" and p.exists():
                    row["arw_file"] = p.name
                    captured_arws.append(p)
                    break
            sweep_rows.append(row)
    finally:
        warnings.extend(_restore_profile(client, settings, orig, session_box=session_box, step_fn=step_fn))

    arw_report: dict[str, Any] | None = None
    if captured_arws:
        arw_report = analyze_series(
            captured_arws,
            black_level=black_level,
            white_level=white_level,
            ev_tol=ev_tol,
            band_tol=band_tol,
        )
        _print_report(arw_report)

    all_reached = bool(sweep_rows) and all(r["reached"] for r in sweep_rows)
    overall_pass = all_reached and bool(arw_report and arw_report["all_passed"])

    receipt = {
        "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "speeds_requested": list(speeds),
        "sweep": sweep_rows,
        "flicker_check": flicker_info,
        "arw_report": arw_report,
        "warnings": warnings,
        "all_reached": all_reached,
        "overall_pass": overall_pass,
    }
    (out_dir / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")

    md_lines = [
        "# EShutterSpeed Automated Sweep Receipt",
        "",
        f"- **Overall:** `{'PASS' if overall_pass else 'FAIL'}` | **All speeds reached:** `{all_reached}`",
    ]
    if arw_report:
        md_lines.append(f"- **Verified max speed:** `{arw_report['verified_max_speed']}`")
    if flicker_info:
        md_lines.append(
            f"- **Flicker check ({flicker_info['speed']}):** `delta={flicker_info['delta_ev']:.4f} EV` "
            f"(`{'PASS' if flicker_info['ok'] else 'WARN'}`)"
        )
    md_lines.append("")
    md_lines.append("| Target | Actual | Reached | Steps | ARW File |")
    md_lines.append("| --- | --- | --- | ---: | --- |")
    for r in sweep_rows:
        md_lines.append(
            f"| {r['target']} | {r['actual']} | {'YES' if r['reached'] else 'NO'} | {r['net_steps']} | {r['arw_file'] or '-'} |"
        )
    if warnings:
        md_lines.append("")
        md_lines.append("## Warnings")
        for w in warnings:
            md_lines.append(f"- {w}")
    (out_dir / "report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8", newline="\n")
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hands-free PC Remote shutter sweep and .ARW linearity evaluator.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Sweep shutter speeds over PC Remote, pull .ARW files, and score linearity.")
    p_run.add_argument("--target", default="ilce_7c_203")
    p_run.add_argument("--backend", default="auto", choices=("auto", "libusb", "wpd"))
    p_run.add_argument("--speeds", default=",".join(DEFAULT_SPEEDS), help="Comma-separated shutter speeds")
    p_run.add_argument("--out-dir", type=Path, default=None)
    p_run.add_argument("--iso", type=int, default=None)
    p_run.add_argument("--aperture", default=None)
    p_run.add_argument("--lock-mf", action="store_true")
    p_run.add_argument("--no-flicker-check", action="store_true")
    p_run.add_argument("--settle-s", type=float, default=0.40)
    p_run.add_argument("--shoot-clamped", action="store_true")
    p_run.add_argument("--ev-tol", type=float, default=0.15)
    p_run.add_argument("--band-tol", type=float, default=0.10)
    p_run.add_argument("--black-level", type=float, default=None)
    p_run.add_argument("--white-level", type=float, default=None)

    p_probe = sub.add_parser("probe", help="Step 0xD20D toward max target without shooting and restore.")
    p_probe.add_argument("--target", default="ilce_7c_203")
    p_probe.add_argument("--backend", default="auto", choices=("auto", "libusb", "wpd"))
    p_probe.add_argument("--max-target", default="1/32000")

    p_score = sub.add_parser("score", help="Offline score an existing directory of .ARW files.")
    p_score.add_argument("--dir", required=True, type=Path)
    p_score.add_argument("--ev-tol", type=float, default=0.15)
    p_score.add_argument("--band-tol", type=float, default=0.10)
    p_score.add_argument("--black-level", type=float, default=None)
    p_score.add_argument("--white-level", type=float, default=None)
    p_score.add_argument("--json-out", type=Path, default=None)

    args = ap.parse_args(argv)

    if args.cmd == "score":
        files = _collect_inputs([str(args.dir)])
        if not files:
            print(f"No .ARW files found in {args.dir}", file=sys.stderr)
            return 2
        rep = analyze_series(
            files,
            black_level=args.black_level,
            white_level=args.white_level,
            ev_tol=args.ev_tol,
            band_tol=args.band_tol,
        )
        _print_report(rep)
        if args.json_out is not None:
            args.json_out.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8", newline="\n")
        return 0 if rep["all_passed"] else 1

    client, settings, session_box = _open_pc_remote(args.target, args.backend)
    try:
        if args.cmd == "probe":
            res = probe_shutter_ceiling(client, settings, max_target=args.max_target, session_box=session_box)
            print(json.dumps(res, indent=2))
            return 0 if res["reached"] else 1

        speeds = tuple(s.strip() for s in args.speeds.split(",") if s.strip())
        ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = args.out_dir or (ROOT / "artifacts" / "tests" / f"eshutter-auto-{ts}")
        receipt = run_sweep(
            client, settings, out_dir,
            speeds=speeds, session_box=session_box, iso=args.iso, aperture=args.aperture,
            lock_mf=args.lock_mf, flicker_check=not args.no_flicker_check,
            settle_s=args.settle_s, shoot_clamped=args.shoot_clamped,
            ev_tol=args.ev_tol, band_tol=args.band_tol,
            black_level=args.black_level, white_level=args.white_level,
        )
        print(f"Receipt: {out_dir / 'receipt.json'}")
        return 0 if receipt["overall_pass"] else 1
    finally:
        try:
            if hasattr(client, "close"):
                client.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
