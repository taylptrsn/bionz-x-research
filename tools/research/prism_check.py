#!/usr/bin/env python3
"""Unified, tracked check library and runner for Prism Link (Dev).

Runs the same check definitions against:
- ``--backend sim``: offline ``SimulatedPtpWire`` (hermetic, zero USB, runs in CI)
- ``--backend qemu-a7c`` / ``qemu-a6400``: QEMU emulated USB PTP socket
- ``--backend usb``: physical camera PC Remote PTP (USB mode switches require ``--allow-usb-switch``)

Emits a single JSON receipt schema (``prism_check/1``) and supports
``--compare <a> <b>`` against an allowlist of known expected QEMU-vs-device deltas.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.research.camlink.receipts import utc_now_iso, write_receipt
from tools.research.camlink.transport import QemuSocketPtpWire, SimulatedPtpWire
from tools.research.prism_link import (
    PL_CH_EVENTS,
    PL_CH_LOADER_LOG,
    PL_CH_MAPS,
    PL_CH_MODS,
    PL_CH_PEEK,
    PL_CH_READ,
    PL_CH_SELFTEST,
    PL_CH_SHOT_BUF,
    PL_CH_STATUS,
    PtpLinkSession,
    parse_cmd_reply,
)

RECEIPT_SCHEMA = "prism_check/1"

# Checks where QEMU and physical silicon are allowed to differ without failing --compare.
# Maps check name -> (allowed (a_status, b_status) transitions, rationale).
# Never allow "missing" or fail-open regressions in unexpected directions.
EXPECTED_QEMU_DEVICE_DELTAS: dict[str, tuple[frozenset[tuple[str, str]], str]] = {
    "debugger_fail_closed": (
        frozenset({("pass", "fail")}),
        "QEMU may leave debugd unqualified or simulated differently from retail MSC",
    ),
    "usb_switch_msc_flag_roundtrip": (
        frozenset({("pass", "skipped"), ("skipped", "pass")}),
        "Live USB re-enumeration timing differs between emulated DWC3 and retail USB",
    ),
    "usb_switch_msc_roundtrip": (
        frozenset({("pass", "skipped"), ("skipped", "pass")}),
        "Live USB re-enumeration timing differs between emulated DWC3 and retail USB",
    ),
    "hud_osd_shot_buf": (
        frozenset({("pass", "fail"), ("fail", "pass")}),
        "QEMU panel contents differ from live camera sensor/OSD frame",
    ),
    "liveview_jpeg": (
        frozenset({("pass", "fail"), ("fail", "pass")}),
        "Simulated/QEMU liveview frames differ from retail sensor stream",
    ),
}


@dataclass(frozen=True)
class CheckSpec:
    name: str
    suites: tuple[str, ...]
    requires: tuple[str, ...]
    safety: str  # "read-only" | "volatile-ram" | "usb-mode-switch"
    fn: Callable[[PtpLinkSession, dict[str, Any]], tuple[bool, str]]
    env_only: str | None = None
    env_reason: str | None = None


def _ensure_ctx_status(sess: PtpLinkSession, ctx: dict[str, Any]) -> dict[str, Any]:
    """Lazily populate ``ctx['pre_status']`` and ``ctx['debugd_staged']`` so ``--only`` works standalone."""
    if "pre_status" not in ctx:
        try:
            r_st = sess.cmd(["status"], wait_s=1.0)
            if parse_cmd_reply(r_st)[0]:
                raw = sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
                ctx["pre_status"] = json.loads(raw) if raw else {}
            else:
                ctx["pre_status"] = {}
        except Exception:
            ctx["pre_status"] = {}
    if "debugd_staged" not in ctx:
        body = str(ctx.get("pre_status", {}).get("body", ""))
        qualified = False
        try:
            from src.a6400.targets import get_profile
            from tools.research.camlink.usb_host import normalize_target_id

            prof = get_profile(normalize_target_id(body))
            if prof.runtime_fidelity is not None:
                qualified = bool(prof.runtime_fidelity.usb_debugger_qualified)
        except Exception:
            qualified = body == "ilce_7c_203" or body.startswith("ilce_6400_")
        if not qualified and (body == "ilce_7c_203" or body.startswith("ilce_6400_")):
            qualified = True
        staged = False
        if qualified:
            for path in ("/tmp_bt/prism_usb_debugd.elf", "/tmp_bt/usb_debugd.elf"):
                r_dbg = sess.cmd([f"read {path} 0 4"], wait_s=0.6)
                ok_d, rc_d, _ = parse_cmd_reply(r_dbg)
                if ok_d and sess.read_channel(PL_CH_READ)[:4] == b"\x7fELF":
                    staged = True
                    break
                if not ok_d and rc_d in ("ERR_TIMEOUT", "ERR_STALE_SEQ"):
                    ctx["debugd_probe_err"] = r_dbg.strip()
        ctx["debugd_staged"] = staged
    return ctx["pre_status"]


def _chk_status_and_abi(sess: PtpLinkSession, ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["status"], wait_s=1.0)
    if not parse_cmd_reply(res)[0]:
        return False, f"status cmd failed: {res.strip()!r}"
    raw = sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
    if not raw:
        return False, f"empty status.json (cmd={res!r})"
    st = json.loads(raw)
    ctx["pre_status"] = st
    ctx.pop("debugd_staged", None)
    _ensure_ctx_status(sess, ctx)
    ver = int(st.get("ver", 0))
    pid = int(st.get("pid", 0))
    ok = st.get("magic") == "PLNK" and ver >= 2 and pid > 0
    return ok, f"ver={ver} pid={pid} body={st.get('body')} bus_caps={st.get('bus_caps')}"


def _chk_selftest_6_of_6(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["selftest"], wait_s=1.5)
    txt = sess.read_channel(PL_CH_SELFTEST).decode("utf-8", errors="replace")
    ok = parse_cmd_reply(res)[0] and "SUMMARY 6/6" in txt
    return ok, f"res={res.strip()!r} summary={txt.strip().splitlines()[-1] if txt.strip() else ''!r}"


def _chk_read_proc_uptime(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["read /proc/uptime 0 256"], wait_s=1.0)
    txt = sess.read_channel(PL_CH_READ).decode("utf-8", errors="replace").strip()
    ok = parse_cmd_reply(res)[0] and len(txt.split()) >= 2
    return ok, f"{txt!r}"


def _chk_read_dev_mem_refused(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["read /dev/mem 0 64"], wait_s=1.0)
    ok_r, rc_r, _ = parse_cmd_reply(res)
    ok = (not ok_r) and (rc_r == "ERR_RANGE" or "denied" in res)
    return ok, res.strip()


def _chk_read_sys_refused(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["read /sys/kernel/notes 0 64"], wait_s=1.0)
    ok_r, rc_r, _ = parse_cmd_reply(res)
    ok = (not ok_r) and (rc_r == "ERR_RANGE" or "denied" in res)
    return ok, res.strip()


def _chk_maps_present(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["maps"], wait_s=1.5)
    txt = sess.read_channel(PL_CH_MAPS).decode("utf-8", errors="replace")
    ok = parse_cmd_reply(res)[0] and len(txt.strip()) > 0
    first = txt.strip().splitlines()[0] if txt.strip() else ""
    return ok, first


def _chk_peek_null_refused(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    res = sess.cmd(["peek 0x0 16"], wait_s=1.0)
    ok_r, rc_r, _ = parse_cmd_reply(res)
    ok = (not ok_r) and (rc_r == "ERR_RANGE" or "denied" in res)
    return ok, res.strip()


def _chk_peek_elf_header(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    r_mp = sess.cmd(["maps"], wait_s=1.5)
    if not parse_cmd_reply(r_mp)[0]:
        return False, f"maps cmd failed: {r_mp.strip()!r}"
    maps = sess.read_channel(PL_CH_MAPS).decode("utf-8", errors="replace")
    base_va = None
    for line in maps.splitlines():
        parts = line.split()
        if len(parts) >= 3 and "r-xp" in parts[1] and parts[2] == "00000000":
            if any(k in line for k in ("libtestcmd", "im.elf", ".so")):
                base_va = int(parts[0].split("-", 1)[0], 16)
                break
    if base_va is None:
        return False, "no offset-0 executable mapping found in maps"
    res = sess.cmd([f"peek {base_va:#x} 4"], wait_s=1.0)
    data = sess.read_channel(PL_CH_PEEK)
    ok = parse_cmd_reply(res)[0] and data[:4] == b"\x7fELF"
    return ok, f"va={base_va:#x} hdr={data[:4].hex()}"


def _chk_mods_json(sess: PtpLinkSession, ctx: dict[str, Any]) -> tuple[bool, str]:
    pre = _ensure_ctx_status(sess, ctx)
    bus_caps = int(pre.get("bus_caps", 0))
    auto_menu = not bool(bus_caps & 0x40)  # exercise silent ui_dispatch when bit 6 is advertised
    res = sess.ui_cmd("mods", auto_menu=auto_menu, wait_s=1.0)
    if not parse_cmd_reply(res)[0]:
        return False, f"ui_cmd mods failed: {res.strip()!r}"
    raw = sess.read_channel(PL_CH_MODS).decode("utf-8", errors="replace").strip()
    if not raw:
        return False, f"empty mods.json (res={res!r})"
    parsed = json.loads(raw)
    mods = parsed.get("mods", [])
    return isinstance(mods, list), f"mods={len(mods)} auto_menu={auto_menu}"


def _chk_loader_log_channel(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    data = sess.read_channel(PL_CH_LOADER_LOG)
    return isinstance(data, (bytes, bytearray)) and len(data) > 0, f"bytes={len(data)}"


def _chk_events_uxc(sess: PtpLinkSession, ctx: dict[str, Any]) -> tuple[bool, str]:
    pre = _ensure_ctx_status(sess, ctx)
    pulse_err: str | None = None
    pulsed = False
    try:
        r_arm = sess.cmd(["events uxc"], wait_s=1.0)
        if pre.get("keypad_en") and not ctx.get("skip_menu_pulse"):
            try:
                sess.pulse_menu(hold_s=0.35)
                sess.pulse_menu(hold_s=0.35)
                pulsed = True
            except Exception as exc:
                pulse_err = f"{type(exc).__name__}: {exc}"
        r_fl = sess.cmd(["events flush"], wait_s=1.0)
        ev = sess.read_channel(PL_CH_EVENTS).decode("utf-8", errors="replace")
        ok = parse_cmd_reply(r_arm)[0] and parse_cmd_reply(r_fl)[0]
        if pulsed and pulse_err is None:
            ok = ok and ("UXC 0x" in ev or "UXC " in ev)
        detail = f"arm={r_arm.strip()!r} bytes={len(ev)} pulsed={pulsed}"
        if pulse_err:
            detail += f" pulse_err={pulse_err!r}"
        return ok and (pulse_err is None), detail
    finally:
        try:
            sess.cmd(["events off"], wait_s=0.5)
        except Exception:
            pass


def _chk_hud_osd_shot_buf(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    import struct

    try:
        r_hud = sess.cmd(["hud full"], wait_s=1.0)
        blob = sess.capture_shot_buf(wait_s=2.0)
        plsh_ok = False
        if len(blob) >= 16 and blob[:4] == b"PLSH":
            _m, w, h, fmt = struct.unpack_from("<IIII", blob, 0)
            plsh_ok = fmt == 1 and w > 0 and h > 0 and len(blob) >= 16 + w * h * 2
        ok = parse_cmd_reply(r_hud)[0] and plsh_ok
        return ok, f"hud={r_hud.strip()!r} shot_bytes={len(blob)} plsh_ok={plsh_ok}"
    finally:
        try:
            sess.cmd(["hud off"], wait_s=0.5)
        except Exception:
            pass


def _chk_liveview_jpeg(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    jpg = sess.get_liveview_jpeg()
    ok = jpg is not None and len(jpg) >= 16 and jpg[:2] == b"\xff\xd8" and jpg[-2:] == b"\xff\xd9"
    return ok, f"jpeg_bytes={len(jpg) if jpg else 0}"


def _chk_debugger_fail_closed(sess: PtpLinkSession, ctx: dict[str, Any]) -> tuple[bool, str]:
    _ensure_ctx_status(sess, ctx)
    res = sess.cmd(["debugger on"], wait_s=1.0)
    ok_on, rc_on, _ = parse_cmd_reply(res)
    if ctx.get("debugd_staged"):
        if not ok_on:
            return False, f"staged debugd failed to start: {res.strip()!r}"
        r_off = sess.cmd(["debugger off"], wait_s=1.0)
        r_st = sess.cmd(["status"], wait_s=1.0)
        raw_st = sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip() if parse_cmd_reply(r_st)[0] else ""
        dbg_val = int(json.loads(raw_st).get("debugger", -1)) if raw_st else -1
        ok = parse_cmd_reply(r_off)[0] and dbg_val == 0
        return ok, f"qualified debugd on->off ok (debugger={dbg_val})"
    if ok_on:
        try:
            sess.cmd(["debugger off"], wait_s=0.5)
        except Exception:
            pass
        return False, f"expected fail-closed ERR_UNSUPPORTED, got {res.strip()!r}"
    return rc_on == "ERR_UNSUPPORTED", res.strip()


def _chk_plu0_uxc_roundtrip(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    payload = f"UXC_CHK_{secrets.token_hex(4)}".encode("ascii")
    name = "PRISM_CHK.uxc"
    sess.upload_named_file(name, payload, is_uxc=True)
    r_rd = sess.cmd([f"read /tmp_bt/mods/uxc/{name} 0 64"], wait_s=1.0)
    data = sess.read_channel(PL_CH_READ)
    ok = parse_cmd_reply(r_rd)[0] and data == payload
    return ok, f"rd={r_rd.strip()!r} bytes={len(data)}"


def _run_usb_msc_stock_roundtrip(sess: PtpLinkSession) -> tuple[bool, str]:
    r1 = sess.cmd(["usb msc"], wait_s=1.0)
    m_mode = -1
    s_mode = -1
    r2 = ""
    try:
        sess.cmd(["status"], wait_s=1.0)
        raw1 = sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
        if raw1:
            m_mode = int(json.loads(raw1).get("usb_mode", -1))
        r2 = sess.cmd(["usb stock"], wait_s=1.0)
        sess.cmd(["status"], wait_s=1.0)
        raw2 = sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
        if raw2:
            s_mode = int(json.loads(raw2).get("usb_mode", -1))
    finally:
        if parse_cmd_reply(r1)[0] and not parse_cmd_reply(r2)[0]:
            try:
                sess.cmd(["usb stock"], wait_s=1.0)
            except Exception:
                pass
    ok = parse_cmd_reply(r1)[0] and parse_cmd_reply(r2)[0] and m_mode == 2 and s_mode == 0
    return ok, f"flag_only msc={r1.strip()!r} mode={m_mode} stock={r2.strip()!r} mode={s_mode}"


def _chk_usb_override_flag_roundtrip(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    return _run_usb_msc_stock_roundtrip(sess)


def _chk_usb_switch_msc_guard(sess: PtpLinkSession, _ctx: dict[str, Any]) -> tuple[bool, str]:
    return _run_usb_msc_stock_roundtrip(sess)


def _chk_uptime_monotonic(sess: PtpLinkSession, ctx: dict[str, Any]) -> tuple[bool, str]:
    pre = _ensure_ctx_status(sess, ctx)
    if not pre:
        return False, "empty initial status.json"
    r_st = sess.cmd(["status"], wait_s=1.0)
    if not parse_cmd_reply(r_st)[0]:
        return False, f"post status cmd failed: {r_st.strip()!r}"
    post = json.loads(sess.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
    pre_pid = int(pre.get("pid", 0))
    post_pid = int(post.get("pid", 0))
    pre_up = int(pre.get("uptime_ms", 0))
    post_up = int(post.get("uptime_ms", 0))
    # Strictly increasing unless called within the same millisecond in instant offline sims.
    ok = post_pid > 0 and post_pid == pre_pid and post_up > pre_up
    return ok, f"pid {pre_pid}->{post_pid} uptime_ms {pre_up}->{post_up}"


DEFAULT_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec("status_and_abi", ("core", "phase2", "all"), ("ptp",), "read-only", _chk_status_and_abi),
    CheckSpec("selftest_6_of_6", ("core", "phase2", "all"), ("ptp",), "read-only", _chk_selftest_6_of_6),
    CheckSpec("read_proc_uptime", ("core", "all"), ("ptp",), "read-only", _chk_read_proc_uptime),
    CheckSpec("read_dev_mem_refused", ("core", "all"), ("ptp",), "read-only", _chk_read_dev_mem_refused),
    CheckSpec("read_sys_refused", ("core", "all"), ("ptp",), "read-only", _chk_read_sys_refused),
    CheckSpec("maps_present", ("core", "all"), ("ptp",), "read-only", _chk_maps_present),
    CheckSpec("peek_null_refused", ("core", "all"), ("ptp",), "read-only", _chk_peek_null_refused),
    CheckSpec("peek_elf_header", ("core", "all"), ("ptp",), "read-only", _chk_peek_elf_header),
    CheckSpec("mods_json", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_mods_json),
    CheckSpec("loader_log_channel", ("phase2", "all"), ("ptp",), "read-only", _chk_loader_log_channel),
    CheckSpec("events_uxc", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_events_uxc),
    CheckSpec("hud_osd_shot_buf", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_hud_osd_shot_buf),
    CheckSpec("liveview_jpeg", ("phase2", "all"), ("ptp", "liveview"), "read-only", _chk_liveview_jpeg),
    CheckSpec("plu0_uxc_roundtrip", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_plu0_uxc_roundtrip),
    CheckSpec("debugger_fail_closed", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_debugger_fail_closed),
    CheckSpec("usb_override_flag_roundtrip", ("phase2", "all"), ("ptp",), "volatile-ram", _chk_usb_override_flag_roundtrip),
    CheckSpec("usb_switch_msc_roundtrip", ("usb-switch", "all"), ("ptp",), "usb-mode-switch", _chk_usb_switch_msc_guard),
    CheckSpec("uptime_monotonic", ("core", "phase2", "all"), ("ptp",), "read-only", _chk_uptime_monotonic),
)


def run_suite(
    sess: PtpLinkSession,
    *,
    backend: str,
    suite: str,
    allow_usb_switch: bool = False,
    checks: tuple[CheckSpec, ...] = DEFAULT_CHECKS,
) -> dict[str, Any]:
    """Execute checks in ``suite`` and return a ``prism_check/1`` receipt dict."""
    selected = [c for c in checks if suite in c.suites or suite == "all"]
    results: list[dict[str, Any]] = []
    ctx: dict[str, Any] = {}
    passed = 0
    failed = 0
    skipped = 0

    for spec in selected:
        if spec.safety == "usb-mode-switch" and backend == "usb" and not allow_usb_switch:
            skipped += 1
            results.append(
                {
                    "name": spec.name,
                    "status": "skipped",
                    "safety": spec.safety,
                    "detail": "requires --allow-usb-switch on --backend usb",
                }
            )
            continue
        if spec.env_only and spec.env_only != backend:
            skipped += 1
            results.append(
                {
                    "name": spec.name,
                    "status": "skipped",
                    "safety": spec.safety,
                    "detail": spec.env_reason or f"env_only={spec.env_only}",
                }
            )
            continue
        t0 = time.monotonic()
        try:
            ok, detail = spec.fn(sess, ctx)
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if ok:
            passed += 1
            status = "pass"
        else:
            failed += 1
            status = "fail"
        results.append(
            {
                "name": spec.name,
                "status": status,
                "safety": spec.safety,
                "elapsed_ms": elapsed_ms,
                "detail": detail,
            }
        )

    return {
        "schema": RECEIPT_SCHEMA,
        "ts_utc": utc_now_iso(),
        "backend": backend,
        "suite": suite,
        "allow_usb_switch": allow_usb_switch,
        "summary": {
            "total": len(selected),
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
        },
        "checks": results,
    }


def compare_receipts(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Compare two ``prism_check/1`` receipts against ``EXPECTED_QEMU_DEVICE_DELTAS``."""
    map_a = {c["name"]: c["status"] for c in a.get("checks", [])}
    map_b = {c["name"]: c["status"] for c in b.get("checks", [])}
    names = sorted(set(map_a) | set(map_b))
    unexpected: list[dict[str, Any]] = []
    expected: list[dict[str, Any]] = []
    for name in names:
        sa = map_a.get(name, "missing")
        sb = map_b.get(name, "missing")
        if sa == sb:
            continue
        entry = {"name": name, "a": sa, "b": sb}
        if name in EXPECTED_QEMU_DEVICE_DELTAS and "missing" not in (sa, sb):
            allowed_pairs, reason = EXPECTED_QEMU_DEVICE_DELTAS[name]
            if (sa, sb) in allowed_pairs:
                entry["reason"] = reason
                expected.append(entry)
                continue
        unexpected.append(entry)
    return {
        "a_backend": a.get("backend"),
        "b_backend": b.get("backend"),
        "expected_deltas": expected,
        "unexpected_deltas": unexpected,
        "ok": len(unexpected) == 0,
    }


def _open_session(backend: str, *, qemu_socket: Path | None, ptp_pid: int | None) -> PtpLinkSession:
    if backend == "sim":
        return PtpLinkSession(wire=SimulatedPtpWire())
    if backend in ("qemu-a7c", "qemu-a6400"):
        if qemu_socket is None:
            raise ValueError(f"--qemu-socket is required for --backend {backend}")
        return PtpLinkSession(wire=QemuSocketPtpWire.from_socket(qemu_socket))
    if backend == "usb":
        return PtpLinkSession(pid=ptp_pid)
    raise ValueError(f"unsupported backend: {backend!r}")


def _format_summary(receipt: dict[str, Any]) -> str:
    s = receipt["summary"]
    lines = [
        f"prism_check backend={receipt['backend']} suite={receipt['suite']} "
        f"passed={s['passed']}/{s['total']} failed={s['failed']} skipped={s['skipped']}"
    ]
    for c in receipt["checks"]:
        tag = c["status"].upper()
        ms = f"{c['elapsed_ms']:.0f}ms" if "elapsed_ms" in c else "-"
        lines.append(f"  [{tag:7s}] {c['name']} ({ms}): {c.get('detail', '')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tracked check suite runner for Prism Link")
    ap.add_argument("--backend", choices=["sim", "qemu-a7c", "qemu-a6400", "usb"], default="sim")
    ap.add_argument("--suite", choices=["core", "phase2", "usb-switch", "all"], default="core")
    ap.add_argument("--only", action="append", default=None, help="Run only named check(s) (repeatable or comma-separated)")
    ap.add_argument("--list", action="store_true", help="List available check names and exit")
    fmt_g = ap.add_mutually_exclusive_group()
    fmt_g.add_argument("--summary", action="store_true", help="Print concise human summary instead of full JSON")
    fmt_g.add_argument("--json", action="store_true", help="Force pure JSON output on stdout (default)")
    ap.add_argument("--qemu-socket", type=Path, default=None)
    ap.add_argument("--ptp-pid", type=lambda x: int(x, 0), default=None)
    ap.add_argument("--allow-usb-switch", action="store_true")
    ap.add_argument("--fail-on-skip", action="store_true", help="Return exit code 1 if all selected checks were skipped")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--compare", nargs=2, metavar=("RECEIPT_A", "RECEIPT_B"), default=None)
    args = ap.parse_args(argv)

    def _emit_err(msg: str, code: int = 2) -> int:
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(msg, file=sys.stderr)
        return code

    if args.list:
        if args.json:
            print(json.dumps([
                {"name": c.name, "safety": c.safety, "suites": list(c.suites)}
                for c in DEFAULT_CHECKS
            ], indent=2))
        else:
            for c in DEFAULT_CHECKS:
                print(f"{c.name:30s} safety={c.safety:15s} suites={','.join(c.suites)}")
        return 0

    if args.compare:
        a = json.loads(Path(args.compare[0]).read_text(encoding="utf-8"))
        b = json.loads(Path(args.compare[1]).read_text(encoding="utf-8"))
        diff = compare_receipts(a, b)
        if args.out is not None:
            _, digest = write_receipt(args.out, diff)
            print(f"RECEIPT saved={args.out} sha256={digest}", file=sys.stderr)
        if args.summary:
            tag = "OK" if diff["ok"] else "MISMATCH"
            print(f"compare {diff['a_backend']} vs {diff['b_backend']}: {tag} expected={len(diff['expected_deltas'])} unexpected={len(diff['unexpected_deltas'])}")
            for e in diff["unexpected_deltas"]:
                print(f"  [UNEXPECTED] {e['name']}: {e['a']} -> {e['b']}")
        else:
            print(json.dumps(diff, indent=2))
        return 0 if diff["ok"] else 1

    if args.suite == "usb-switch" and args.backend == "usb" and not args.allow_usb_switch:
        return _emit_err("Refusing usb-switch suite on --backend usb without --allow-usb-switch (AGENTS.md §2).", 2)

    checks = DEFAULT_CHECKS
    suite_eff = args.suite
    receipt_suite = args.suite
    if args.only:
        only_names = [n.strip() for item in args.only for n in item.split(",") if n.strip()]
        known = {c.name: c for c in DEFAULT_CHECKS}
        missing = [n for n in only_names if n not in known]
        if missing:
            return _emit_err(f"Unknown check name(s): {', '.join(missing)}", 2)
        checks = tuple(known[n] for n in only_names)
        if args.backend == "usb" and not args.allow_usb_switch and any(c.safety == "usb-mode-switch" for c in checks):
            return _emit_err("Refusing usb-mode-switch check(s) on --backend usb without --allow-usb-switch (AGENTS.md §2).", 2)
        suite_eff = "all"
        receipt_suite = "only:" + ",".join(only_names)

    from contextlib import nullcontext

    from tools.research.camlink.usb_host import detect_sony_usb, host_lock

    eff_ptp_pid = args.ptp_pid
    if args.backend == "usb" and eff_ptp_pid is None:
        kind, det_pid = detect_sony_usb()
        if kind == "ptp":
            eff_ptp_pid = det_pid
        elif kind == "msc":
            if not args.allow_usb_switch:
                return _emit_err(
                    f"Camera is in MSC mode (054C:{det_pid:04X}); re-run with --allow-usb-switch to hop to PC Remote.",
                    2,
                )
            from tools.research.prism_link import _ensure_ptp_mode

            eff_ptp_pid = _ensure_ptp_mode(None)
            if eff_ptp_pid is None:
                return _emit_err("Failed to switch camera from MSC to PC Remote.", 1)
        elif kind == "senser":
            return _emit_err(
                "Camera is in Senser mode (054C:0336); finish/close Senser or switch to PC Remote before running --backend usb.",
                2,
            )
        else:
            return _emit_err("No Sony PC Remote camera detected on USB.", 2)

    lock_ctx = host_lock() if args.backend == "usb" else nullcontext()
    with lock_ctx:
        try:
            sess = _open_session(args.backend, qemu_socket=args.qemu_socket, ptp_pid=eff_ptp_pid)
        except ValueError as exc:
            return _emit_err(str(exc), 2)
        try:
            receipt = run_suite(
                sess,
                backend=args.backend,
                suite=suite_eff,
                allow_usb_switch=args.allow_usb_switch,
                checks=checks,
            )
        finally:
            sess.close()
    receipt["suite"] = receipt_suite

    if args.out is not None:
        _, digest = write_receipt(args.out, receipt)
        print(f"RECEIPT saved={args.out} sha256={digest}", file=sys.stderr)
    if args.summary:
        print(_format_summary(receipt))
    else:
        print(json.dumps(receipt, indent=2))
    all_skipped = receipt["summary"]["total"] > 0 and receipt["summary"]["skipped"] == receipt["summary"]["total"]
    if receipt["summary"]["failed"] > 0 or (args.fail_on_skip and all_skipped):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
