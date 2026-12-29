#!/usr/bin/env python3
"""Host CLI for Prism Link (Dev) (`PrismLink.mod`).

Drives the in-camera developer/agent backplane over Senser (`j_write`/`j_read` to
volatile `/tmp_bt/prism/`) or PC Remote PTP `0x9207` (`0xD2FF` 8-bit arg latch +
`0xD2FE` 8-bit op), reusing `flash_ram_fast.SenserSession` and
`filmsim_auto_eval._reopen_ptp_no_close`.

Tracks `(pid, uptime_ms)` across invocations in a small local state file and flags
`WARM_REBOOT_DETECTED` immediately if PID changes or uptime decreases.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import struct
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.research.camlink.gates import (
    check_core_gate,
    check_mod_allowed,
    check_mod_preflight,
    check_tmp_free_kb,
    mod_requirements,
    prepare_mod_bytes,
    resolve_mod_dependencies,
)
from tools.research.camlink.receipts import (
    atomic_write_bytes,
    atomic_write_text,
    timed_step,
    utc_now_iso,
    write_receipt,
)
from tools.research.camlink.transport import (
    PTP_OC_GET_OBJECT,
    PTP_OC_GET_OBJECT_HANDLES,
    PTP_OC_GET_OBJECT_INFO,
    PTP_OC_GET_STORAGE_IDS,
    PTP_RC_OK,
    SONY_HANDLE_LIVEVIEW,
    PmcaPtpWire,
    PtpWireTransport,
    QemuSocketPtpWire,
    ResilientPtpWire,
    SimulatedPtpWire,
)
from tools.research.camlink.usb_host import (
    SONY_VID as _CL_SONY_VID,
    cleanup_senser_tmp_bt as _cleanup_senser_tmp_bt,
    close_senser_bounded as _close_senser_bounded,
    detect_sony_usb as _detect_sony_usb,
    host_lock as _host_lock,
    infer_target_for_usb_pid,
    is_usb_permission_error as _is_usb_permission_error,
    known_msc_pids,
    known_pc_remote_pids,
    reclaim_macos_ptp as _reclaim_macos_ptp,
    resolve_body_usb_pids,
    temporary_msc_winusb_swap as _temporary_msc_winusb_swap,
    mount_sony_disks_macos as _cl_mount_sony_disks,
    unmount_sony_disks_macos as _cl_unmount_sony_disks,
    usb_permission_hint as _usb_permission_hint,
    wait_for_usb_mode as _wait_for_usb_mode,
)

PL_DIR = "/tmp_bt/prism"
PL_CMD = f"{PL_DIR}/cmd"
PL_STATUS = f"{PL_DIR}/status.json"
PL_RESULTS = f"{PL_DIR}/results.txt"
PL_SELFTEST = f"{PL_DIR}/selftest.txt"
PL_EVENTS = f"{PL_DIR}/events.txt"
PL_MAPS = f"{PL_DIR}/maps.txt"
PL_PEEK = f"{PL_DIR}/peek.bin"
PL_READ = f"{PL_DIR}/read.bin"
PL_MODS_JSON = f"{PL_DIR}/mods.json"
PL_SHOT = f"{PL_DIR}/shot.ppm"
PL_SHOT_RAW = f"{PL_DIR}/shot.bin"
PL_FLIGHT = f"{PL_DIR}/flight.txt"
PL_CRASH = f"{PL_DIR}/crash.txt"

FLIGHT_TAG_NAMES: dict[int, str] = {
    1: "UI_ENTER",
    2: "UI_EXIT",
    3: "CMD",
    4: "USB_STEP",
    5: "POWER_OFF",
    6: "WAKE",
    7: "SHOT",
    8: "RELOAD",
    9: "DBG",
}


def parse_flight_lines(text: str) -> list[dict[str, Any]]:
    """Parse PrismLink.mod flight.txt rows (`<seq> <ts_ms> <tid> <kind> 0x<a> 0x<b>`)."""
    out: list[dict[str, Any]] = []
    for raw in text.splitlines():
        toks = raw.strip().split()
        if len(toks) != 6:
            continue
        try:
            seq = int(toks[0], 10)
            ts_ms = int(toks[1], 10)
            tid = int(toks[2], 10)
            kind = int(toks[3], 10)
            a = int(toks[4], 16)
            b = int(toks[5], 16)
        except ValueError:
            continue
        out.append({
            "seq": seq,
            "ts_ms": ts_ms,
            "tid": tid,
            "kind": kind,
            "tag": FLIGHT_TAG_NAMES.get(kind, f"UNK_{kind}"),
            "a": f"0x{a:x}",
            "b": f"0x{b:x}",
        })
    return out

PTP_ARG_CODE = 0xD2FF
PTP_OP_CODE = 0xD2FE
PTP_MENU_CODE = 0xD2F1
SONY_PROP_MOVIE_REC = 0xD2C8
SONY_PROP_RECORDING_STATE = 0xD21D


def _read_rec_state_0xd21d(sess: Any) -> int | None:
    """Read Sony SDIO ``0xD21D`` (recording state) if advertised, else ``None``."""
    try:
        ss = sess.sony_settings()
        ss.refresh()
        prop = ss.properties.get(SONY_PROP_RECORDING_STATE)
        if isinstance(prop, dict) and "current" in prop:
            return int(prop["current"])
    except Exception:
        return None
    return None


def record_movie_clip(
    sess: Any,
    duration_s: float,
    *,
    hold_s: float = 0.20,
    stop_retries: int = 3,
    settle_s: float = 2.5,
    sleep_fn: Any = time.sleep,
) -> dict[str, Any]:
    """Start/stop Movie recording via ``0xD2C8`` with hold delay and ``0xD21D`` stop check.

    Fails closed (``ok=False``) if the camera advertises ``0xD21D`` and it stays non-zero
    after ``stop_retries`` stop attempts.
    """
    rec_before = _read_rec_state_0xd21d(sess)
    rc1 = int(sess._set_prop_u8(SONY_PROP_MOVIE_REC, 2))
    if hold_s > 0:
        sleep_fn(hold_s)
    rc2 = int(sess._set_prop_u8(SONY_PROP_MOVIE_REC, 1))
    sleep_fn(max(0.2, float(duration_s)))

    # Refresh before stopping so we know if 0xD21D is advertised.
    rec_mid = _read_rec_state_0xd21d(sess)
    stop_attempts = 0
    stop_rcs: list[int] = []
    rec_after: int | None = rec_mid
    max_attempts = max(1, int(stop_retries))
    for _ in range(max_attempts):
        stop_attempts += 1
        rc3 = int(sess._set_prop_u8(SONY_PROP_MOVIE_REC, 2))
        if hold_s > 0:
            sleep_fn(hold_s)
        rc4 = int(sess._set_prop_u8(SONY_PROP_MOVIE_REC, 1))
        stop_rcs = [rc3, rc4]
        if rec_mid is None and rec_before is None:
            rec_after = _read_rec_state_0xd21d(sess)
            if rec_after is None or rec_after == 0:
                break
        else:
            for _poll in range(4):
                sleep_fn(0.5)
                rec_after = _read_rec_state_0xd21d(sess)
                if rec_after is None or rec_after == 0:
                    break
            if rec_after is None or rec_after == 0:
                break

    ptp_ok = all(r == PTP_RC_OK for r in (rc1, rc2, *stop_rcs))
    stopped_verified: bool | None = None if rec_after is None else (rec_after == 0)
    ok_rec = ptp_ok and (stopped_verified is not False)
    if ok_rec and settle_s > 0:
        sleep_fn(settle_s)  # let Mpr finalize clip DB before subsequent USB switch (E2600017)
    return {
        "ok": ok_rec,
        "duration_s": duration_s,
        "start": [f"{rc1:#x}", f"{rc2:#x}"],
        "stop": [f"{r:#x}" for r in stop_rcs],
        "stopped_verified": stopped_verified,
        "rec_prop_0xd21d": {
            "before": rec_before,
            "mid": rec_mid,
            "after": rec_after,
            "stop_attempts": stop_attempts,
        },
    }

# Verified 0x9207 virtual keypad & dial codes (mods/prism_link/prism_link_hooks.S:588-601).
PTP_KEYS: dict[str, int] = {
    "menu": 0xD2F1,
    "fn": 0xD2F2,
    "c1": 0xD2F3,
    "c2": 0xD2F4,
    "delete": 0xD2F4,
    "enter": 0xD2F5,
    "playback": 0xD2F6,
    "up": 0xD2F7,
    "down": 0xD2F8,
    "left": 0xD2F9,
    "right": 0xD2FA,
    "disp": 0xD2FB,
}
PTP_WHEELS: dict[str, int] = {
    "wheel": 0xD2FC,
    "dial": 0xD2FD,
}

FIRMWARE_ERROR_HINTS: dict[str, str] = {
    "ev_thread_mismatch": "UI command needs the UI thread; enable ui_dispatch core or pulse MENU.",
    "ui_q_full": "UI command queue is full; wait a moment or pulse MENU to drain queued items.",
    "peek_efault": "Virtual address is unmapped or unreadable; inspect `prism_link maps` first.",
    "peek_denied": "Address range is blocked by Prism Link peek guard (e.g. NULL/low page).",
    "read_denied": "Path is outside the Prism Link read allowlist (/proc/*, /tmp_bt/*).",
    "read_open": "Remote file could not be opened (missing or permission denied).",
    "dbg_unqualified": "prism_usb_debugd is unqualified on this body/firmware.",
    "dbg_no_bin": "Stage prism_usb_debugd.elf with `prism_link stage` or `debugger on --bin`.",
    "shot_no_osd": "No OSD framebuffer mapping discovered; try entering Live View.",
    "shot_busy": "Previous OSD shot is still pending; wait briefly and retry.",
    "shot_mmap": "Failed to mmap OSD framebuffer.",
    "usb_teardown_timeout": "Previous USB gadget driver did not unload in time; aborted reconnect to prevent im.elf freeze (E2600017).",
    "bad_sub": "Submenu index out of range; inspect `prism_link mods` for valid items.",
    "usb_unsupported": "USB override is not supported on this body/firmware.",
    "usb_wifi_active": "Wi-Fi (bcmdhd / WiFiSync) is active; disable WiFiSync before switching USB to MSC to avoid CUsbSvc::unregisterGadget crash (E2600016).",
    "dbg_no_msc": "usbg_storage did not bind within timeout; refused to launch prism_usb_debugd.elf against an unbound USB gadget (E2600016).",
    "unknown_cmd": "Command not recognized by PrismLink.mod; inspect `status.cmds`.",
    "ml_ctrl_disabled": "Mod-control commands require ML_CTRL support in core.bin / PrismLink build.",
    "mod_not_found": "Mod name or index not found; inspect `prism_link mods`.",
    "self_protected": "Prism Link refuses to unload or disable itself via mod-off/unload-all.",
    "no_sd": "No SD card mounted at /mnt/sd; insert an SD card for dump/SD shot.",
    "peek_len": "Requested peek length is invalid or exceeds the on-camera buffer limit.",
    "widget_miss": "No UI widget matched (grp, lay, wid); ensure the target screen is visible.",
}

_SEQ_COUNTER = itertools.count((int(time.time() * 1000) & 0x3FFFFFFE) | 1, 2)


def _next_seq() -> int:
    """Return a strictly increasing positive 31-bit odd command sequence number."""
    return (next(_SEQ_COUNTER) & 0x7FFFFFFE) | 1


def _fmt_ptp_rc(rc: int) -> str:
    """Format a PTP response code with its human name when known."""
    try:
        from tools.research.ptp_liveview_client import decode_response_code

        resp = decode_response_code(int(rc))
        if resp.name:
            return f"{int(rc):#x} ({resp.name})"
    except Exception:
        pass
    return f"{int(rc):#x}"


class _WireDriverAdapter:
    """Thin adapter exposing ``sendReadCommand``/``sendWriteCommand`` over a ``PtpWireTransport``."""

    def __init__(self, wire: PtpWireTransport) -> None:
        self._wire = wire

    def sendReadCommand(self, op: int, params: list[int]) -> tuple[int, bytes]:
        return self._wire.send_read(op, params)

    def sendWriteCommand(self, op: int, params: list[int], data: bytes) -> int:
        return int(self._wire.send_write(op, params, data))


def _load_symbol_context(maps_text: str, body: str | None = None) -> tuple[Any, list[tuple[int, int, str]]] | None:
    """Open local symbol_index SQLite DB and extract executable ``(base, end, filename)`` mappings."""
    try:
        from tools.research import symbol_index

        db_path = symbol_index.default_db_path()
        if not db_path.is_file():
            return None
        ranges: list[tuple[int, int, str]] = []
        for line in maps_text.splitlines():
            parts = line.split()
            if len(parts) < 6 or "x" not in parts[1]:
                continue
            addr_s, _, _ = parts[0].partition("-")
            end_s = parts[0].partition("-")[2]
            if not addr_s or not end_s:
                continue
            path_s = parts[5]
            off_val = int(parts[2], 16)
            base_va = int(addr_s, 16) - off_val
            end_va = int(end_s, 16)
            ranges.append((base_va, end_va, Path(path_s).name))
        if not ranges:
            return None
        conn = symbol_index.open_db(db_path)
        return conn, ranges
    except Exception:
        return None


def _symbolize_va(ctx: tuple[Any, list[tuple[int, int, str]]] | None, va: int, *, body: str | None = None) -> str | None:
    if ctx is None:
        return None
    conn, ranges = ctx
    try:
        from tools.research import symbol_index

        for base_va, end_va, fname in ranges:
            if base_va <= va < end_va:
                return symbol_index.symbolize_offset(conn, fname, va - base_va, body=body)
    except Exception:
        return None
    return None


def parse_cmd_reply(reply: str, *, expected_seq: int | None = None) -> tuple[bool, str, str | None]:
    """Parse a `results.txt` line into ``(ok, code, hint)`` with stale-seq & ERR_* detection."""
    line = (reply or "").strip()
    if not line:
        return False, "TIMEOUT", "No reply in results.txt; verify PrismLink helper thread is running."
    parts = line.split()
    idx = 0
    if parts[0].isdigit():
        seq_got = int(parts[0])
        if expected_seq is not None and seq_got != expected_seq:
            return False, "STALE_SEQ", f"Timed out waiting for seq {expected_seq} (got stale seq {seq_got})."
        idx = 1
    if idx >= len(parts):
        return False, "MALFORMED", f"Incomplete reply: {line!r}"
    rc = parts[idx]
    detail = " ".join(parts[idx + 1 :]) if idx + 1 < len(parts) else ""
    if rc == "OK":
        return True, "OK", None
    if rc.startswith("ERR_"):
        hint = FIRMWARE_ERROR_HINTS.get(detail.split()[0] if detail else "", None)
        return False, rc, hint or detail or rc
    return False, rc, detail or None


def format_peek_words(data: bytes, base_va: int) -> str:
    """Format bytes as 32-bit little-endian words with virtual addresses."""
    lines: list[str] = []
    for off in range(0, len(data), 16):
        chunk = data[off : off + 16]
        words = [
            f"{int.from_bytes(chunk[i : i + 4], 'little'):08x}"
            for i in range(0, len(chunk), 4)
            if i + 4 <= len(chunk)
        ]
        rem = chunk[len(words) * 4 :]
        if rem:
            words.append(rem.hex())
        lines.append(f"{base_va + off:08x}: " + " ".join(words))
    return "\n".join(lines)


def format_peek_hexdump(data: bytes, base_va: int) -> str:
    """Format bytes as classic address + hex + ASCII hexdump."""
    lines: list[str] = []
    for off in range(0, len(data), 16):
        chunk = data[off : off + 16]
        hx = " ".join(f"{b:02x}" for b in chunk).ljust(47)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base_va + off:08x}: {hx}  |{asc}|")
    return "\n".join(lines)


def _format_status_brief(st: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "body", "ver", "pid", "uptime_ms", "bus_caps", "usb_mode",
        "debugger", "hud_mode", "mod_count", "fps_x10", "rss_kb", "threads", "last_rc",
        "boot_id", "ui_hb_seq", "helper_hb_seq", "suspending", "last_cmd", "mem_avail_kb",
    )
    return {k: st.get(k) for k in keys if k in st}


def _filter_text_lines(
    text: str,
    *,
    tail: int | None = None,
    grep: str | None = None,
    kind: str | None = None,
) -> str:
    lines = text.splitlines()
    if kind:
        kw = kind.upper()
        lines = [ln for ln in lines if f" {kw} " in ln or ln.startswith(f"{kw} ")]
    if grep:
        pat = re.compile(grep, re.IGNORECASE)
        lines = [ln for ln in lines if pat.search(ln)]
    if tail is not None and tail >= 0:
        lines = lines[-tail:] if tail > 0 else []
    return "\n".join(lines)


def _symbolicate_lines(
    maps_text: str,
    vas: list[int],
    *,
    body: str | None = None,
) -> dict[int, str]:
    """Resolve a list of virtual addresses against local ``symbol_index`` using ``maps_text``."""
    out: dict[int, str] = {}
    if not maps_text or not vas:
        return out
    sctx = _load_symbol_context(maps_text, body=body)
    if sctx is None:
        return out
    try:
        for va in vas:
            sym = _symbolize_va(sctx, va, body=body)
            if sym:
                out[va] = sym
    finally:
        try:
            sctx[0].close()
        except Exception:
            pass
    return out


def _annotate_diff_lines(diffs: list[str], maps_text: str, *, body: str | None = None) -> list[str]:
    vas: list[int] = []
    for dline in diffs:
        m_va = re.search(r"\((0x[0-9a-fA-F]+)\)", dline)
        if m_va:
            vas.append(int(m_va.group(1), 16))
    sym_map = _symbolicate_lines(maps_text, vas, body=body)
    if not sym_map:
        return diffs
    out: list[str] = []
    for dline in diffs:
        m_va = re.search(r"\((0x[0-9a-fA-F]+)\)", dline)
        sym = sym_map.get(int(m_va.group(1), 16)) if m_va else None
        out.append(f"{dline}  [{sym}]" if sym else dline)
    return out


def _senser_write_verified(
    sess: Any,
    remote: str,
    data: bytes,
    label: str,
    *,
    cleanup_on_fail: bool = True,
) -> str:
    """Write ``data`` over Senser, verify SHA-256 readback, and unlink partial/corrupt dest on failure."""
    want_sha = hashlib.sha256(data).hexdigest()
    rp = senser_path(remote)
    try:
        sess.j_write(rp, data)
        st_rb, rb = _senser_read_bytes(sess, remote)
    except Exception:
        if cleanup_on_fail:
            try:
                sess.j_delete(rp)
            except Exception:
                pass
        raise
    if st_rb != 0 or hashlib.sha256(rb).hexdigest() != want_sha:
        if cleanup_on_fail:
            try:
                sess.j_delete(rp)
            except Exception:
                pass
        got = hashlib.sha256(rb).hexdigest()[:12] if rb else "empty"
        raise RuntimeError(
            f"{label} readback mismatch (status=0x{st_rb:08x}, got={got}, want={want_sha[:12]})"
        )
    return want_sha


def _poll_reload_result_senser(sess: Any, mod_names: list[str], *, wait_s: float = 3.0) -> tuple[bool, str]:
    """Poll ``/tmp_bt/mlv2/reload.result`` over Senser until written or timeout."""
    deadline = time.monotonic() + max(0.5, wait_s)
    last_txt = ""
    while time.monotonic() < deadline:
        try:
            st_rr, raw_rr = _senser_read_bytes(sess, "/tmp_bt/mlv2/reload.result")
            if st_rr == 0 and raw_rr.strip():
                last_txt = raw_rr.decode("utf-8", errors="replace").strip()
                if "reload_err" in last_txt:
                    return False, last_txt
                if "reload_ok" in last_txt:
                    return True, last_txt
        except Exception:
            pass
        time.sleep(0.15)
    target_desc = ",".join(mod_names) if mod_names else "mod"
    if last_txt:
        return False, f"reload_timeout_stale ({last_txt})"
    return False, f"reload_timeout waiting for /tmp_bt/mlv2/reload.result ({target_desc})"


def _compare_reboot(pre: dict[str, Any], post: dict[str, Any]) -> bool | None:
    """Compare two status dicts for a warm reboot; returns None when unreadable."""
    pre_pid = int(pre.get("pid", 0) or 0)
    post_pid = int(post.get("pid", 0) or 0)
    if post_pid <= 0 or "error" in post:
        return None
    if pre_pid <= 0 or "error" in pre:
        return False
    pre_body = str(pre.get("body") or "")
    post_body = str(post.get("body") or "")
    if pre_body and post_body and pre_body != post_body:
        return False
    return post_pid != pre_pid or int(post.get("uptime_ms", 0) or 0) < int(pre.get("uptime_ms", 0) or 0)


def _run_health_check(
    *,
    transport: str,
    st: dict[str, Any],
    mem_txt: str,
    mounts_txt: str,
    state_file: Path,
    full: bool = False,
    pid_label: str | None = None,
    pid_value: int | None = None,
    json_mode: bool = False,
    quiet: bool = False,
    doctor_mode: bool = True,
    watchd_status: str | None = None,
    freeze_report_present: bool | None = None,
    klog_boots: list[dict[str, Any]] | None = None,
    klog_reader_fn: Any = None,
) -> int:
    """Shared doctor/preflight evaluation across PTP and Senser transports."""
    from tools.camera_telemetry import LOW_MEM_FLOOR_KIB, parse_meminfo

    rebooted = check_warm_reboot(st, state_file)
    if rebooted and not quiet:
        print("WARM_REBOOT_DETECTED", file=sys.stderr)
    if klog_boots is None and rebooted and klog_reader_fn is not None:
        try:
            kraw = klog_reader_fn()
            if kraw:
                klog_boots = _segment_klog_boots(kraw.decode("utf-8", errors="replace"))
        except Exception:
            pass
    st_mem_avail = st.get("mem_avail_kb")
    if isinstance(st_mem_avail, int) and st_mem_avail > 0:
        avail_kib: int | None = st_mem_avail
    else:
        avail_kib = parse_meminfo(mem_txt).get("avail_kib")
    tmp_bt_ok = " /tmp_bt tmpfs " in mounts_txt
    mem_ok = avail_kib is not None and int(avail_kib) >= LOW_MEM_FLOOR_KIB
    ok = mem_ok and tmp_bt_ok and not rebooted
    obj: dict[str, Any] = {
        "ok": ok,
        "transport": transport,
        "warm_reboot_detected": rebooted,
        "avail_kib": avail_kib,
        "floor_kib": LOW_MEM_FLOOR_KIB,
        "tmp_bt_mounted": tmp_bt_ok,
        "status": st if (full or not doctor_mode) else _format_status_brief(st),
    }
    for k in ("boot_id", "ui_hb_seq", "helper_hb_seq", "suspending", "last_cmd"):
        if k in st:
            obj[k] = st.get(k)
    if watchd_status is not None:
        obj["watchd_status"] = watchd_status
    if freeze_report_present is not None:
        obj["freeze_report_present"] = freeze_report_present
    if klog_boots is not None:
        all_flags: list[str] = []
        for b_info in klog_boots:
            for fl in b_info.get("flags") or ():
                if fl not in all_flags:
                    all_flags.append(fl)
        obj["klog_boot_count"] = len(klog_boots)
        obj["klog_flags"] = all_flags
        if len(klog_boots) >= 2:
            obj["prev_boot_flags"] = list(klog_boots[-2].get("flags") or ())
    if pid_label is not None:
        obj[pid_label] = f"{pid_value:#06x}" if pid_value is not None else None
    if json_mode or not doctor_mode:
        print(json.dumps(obj, indent=2))
    else:
        b = obj["status"]
        extra = ""
        if "boot_id" in obj:
            extra += f" boot_id={obj['boot_id']}"
        if "ui_hb_seq" in obj or "helper_hb_seq" in obj:
            extra += f" hb={obj.get('ui_hb_seq', '-')}/{obj.get('helper_hb_seq', '-')}"
        if freeze_report_present:
            extra += " freeze_report=PRESENT"
        print(
            f"DOCTOR {'OK' if ok else 'WARN'} transport={transport} "
            f"pid={b.get('pid')} uptime_ms={b.get('uptime_ms')} bus_caps={b.get('bus_caps')} "
            f"avail_kib={avail_kib}/{LOW_MEM_FLOOR_KIB} tmp_bt={tmp_bt_ok} reboot={rebooted}{extra}"
        )
    return 0 if ok else 1


KLOG_MARKERS = (
    "WARMBOOT",
    "PRISM_CRASH",
    "Entering exception monitor",
    "Oops",
    "BUG",
    "SysRq",
    "external abort",
    "Unable to handle kernel",
)
_KLOG_BOOT_START_RE = re.compile(r"(?m)^\[[ 0-9.]+\] WARMBOOT\b")


def _scan_klog_flags(text: str) -> list[str]:
    """Return matched crash/reboot markers from kernel klog text."""
    return [m for m in KLOG_MARKERS if m in text]


def _segment_klog_boots(text: str) -> list[dict[str, Any]]:
    """Split finite /proc/klog text into per-boot WARMBOOT segments."""
    matches = list(_KLOG_BOOT_START_RE.finditer(text))
    if not matches:
        if not text:
            return []
        return [{
            "index": 0,
            "offset": 0,
            "end": len(text),
            "bytes": len(text),
            "flags": _scan_klog_flags(text),
            "kept_previous_buffer": "klog: keep logging buffer" in text,
            "initialized_buffer": "klog: initialize logging buffer" in text,
        }]
    boots: list[dict[str, Any]] = []
    if matches[0].start() > 0:
        lead = text[: matches[0].start()]
        if lead.strip():
            boots.append({
                "index": 0,
                "offset": 0,
                "end": matches[0].start(),
                "bytes": matches[0].start(),
                "flags": _scan_klog_flags(lead),
                "kept_previous_buffer": "klog: keep logging buffer" in lead,
                "initialized_buffer": "klog: initialize logging buffer" in lead,
                "wrapped_head": True,
            })
    for idx, match in enumerate(matches):
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        seg = text[match.start() : seg_end]
        boots.append({
            "index": len(boots),
            "offset": match.start(),
            "end": seg_end,
            "bytes": seg_end - match.start(),
            "flags": _scan_klog_flags(seg),
            "kept_previous_buffer": "klog: keep logging buffer" in seg,
            "initialized_buffer": "klog: initialize logging buffer" in seg,
        })
    return boots


def _chunked_read_proc(
    read_chunk_fn: Any,
    path: str,
    *,
    chunk_size: int = 65536,
    max_bytes: int = 262144,
) -> bytes:
    """Read a finite /proc file in bounded chunks until EOF or ``max_bytes``."""
    out = bytearray()
    off = 0
    while off < max_bytes:
        want = min(chunk_size, max_bytes - off)
        chunk = read_chunk_fn(path, off, want)
        if not chunk:
            break
        out.extend(chunk)
        off += len(chunk)
        if len(chunk) < want:
            break
    return bytes(out)


PL_HB_MAGIC = 0x42484C50  # "PLHB"
PL_HB_STRUCT = struct.Struct("<8I")


def _parse_hb_bin(data: bytes) -> dict[str, Any] | None:
    """Decode a 32-byte ``PlHeartbeat`` record from ``/tmp_bt/prism/hb.bin``."""
    if len(data) < PL_HB_STRUCT.size:
        return None
    magic, ver, pid, ui_tid, helper_tid, ui_hb, hl_hb, flags = PL_HB_STRUCT.unpack_from(data, 0)
    if magic != PL_HB_MAGIC or ver != 1:
        return None
    return {
        "version": ver,
        "pid": pid,
        "ui_tid": ui_tid,
        "helper_tid": helper_tid,
        "ui_hb_seq": ui_hb,
        "helper_hb_seq": hl_hb,
        "flags": flags,
        "ml_ctrl_en": bool(flags & 1),
        "suspending": bool(flags & 2),
        "live_view": bool(flags & 4),
    }


def _emit_watchd_status(
    *,
    transport: str,
    pid_txt: str | None,
    status_txt: str | None,
    hb_raw: bytes | None,
    freeze_present: bool,
    json_mode: bool = False,
) -> int:
    pid_val: int | None = None
    if pid_txt:
        try:
            pid_val = int(pid_txt.strip().split()[0])
        except Exception:
            pid_val = None
    hb = _parse_hb_bin(hb_raw) if hb_raw else None
    running = pid_val is not None and pid_val > 0
    obj: dict[str, Any] = {
        "ok": True,
        "transport": transport,
        "running": running,
        "watchd_pid": pid_val,
        "watchd_status": status_txt.strip() if status_txt else None,
        "heartbeat": hb,
        "freeze_report_present": freeze_present,
    }
    if json_mode:
        print(json.dumps(obj, indent=2))
    else:
        print(
            f"WATCHD running={running} pid={pid_val} freeze_report={freeze_present} "
            f"status={obj['watchd_status'] or '(none)'}"
        )
    return 0


def _emit_proc_dump(
    data: bytes,
    *,
    source: str,
    tail: int | None = None,
    out_path: Path | None = None,
    scan_flags: bool = False,
    prev_boot: bool = False,
    json_mode: bool = False,
) -> int:
    full_text = data.decode("utf-8", errors="replace")
    boots = _segment_klog_boots(full_text) if scan_flags else []
    selected_boot: int | None = None
    text = full_text
    if prev_boot and len(boots) >= 2:
        seg = boots[-2]
        text = full_text[seg["offset"] : seg["end"]]
        selected_boot = seg["index"]
    flags = _scan_klog_flags(text) if scan_flags else []
    if tail is not None and tail > 0:
        lines = text.splitlines()
        text = "\n".join(lines[-tail:]) + ("\n" if lines else "")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    if json_mode:
        obj: dict[str, Any] = {
            "ok": True,
            "source": source,
            "bytes": len(data),
            "out": str(out_path) if out_path is not None else None,
        }
        if scan_flags:
            obj["flags"] = flags
            obj["boot_count"] = len(boots)
            obj["boots"] = boots
            if selected_boot is not None:
                obj["selected_boot"] = selected_boot
        if out_path is None:
            obj["text"] = text
        print(json.dumps(obj, indent=2))
    else:
        if out_path is not None:
            suffix = f" flags={','.join(flags)}" if flags else ""
            print(f"WROTE {out_path} ({len(data)} bytes from {source}){suffix}")
        else:
            if flags:
                print(f"KLOG_FLAGS: {','.join(flags)}", file=sys.stderr)
            print(text, end="" if text.endswith("\n") or not text else "\n")
    return 0


_CRASH_VA_PATTERNS = (
    re.compile(r"\b(?:pc|lr)\s*:\s*\[<([0-9a-fA-F]{6,8})>\]"),
    re.compile(r"\[<([0-9a-fA-F]{6,8})>\]"),
    re.compile(r"\bat\s+0x([0-9a-fA-F]{6,8})\b"),
    re.compile(r"\b(?:pc|lr|addr)=0x([0-9a-fA-F]{6,8})\b"),
)


def parse_mod_loader_log(text: str) -> list[dict[str, Any]]:
    """Parse ``mod_on <base>`` + ``mod_fnv <fnv1a_32>`` pairs from ``mod_loader.log``."""
    out: list[dict[str, Any]] = []
    cur_base: int | None = None
    for raw in text.splitlines():
        parts = raw.strip().split()
        if len(parts) != 2:
            continue
        key, val = parts
        try:
            num = int(val, 16)
        except ValueError:
            continue
        if key == "mod_on":
            cur_base = num
            out.append({"base": num, "base_hex": f"{num:#010x}", "fnv": None, "fnv_hex": None})
        elif key == "mod_fnv" and cur_base is not None and out:
            out[-1]["fnv"] = num
            out[-1]["fnv_hex"] = f"{num:08x}"
            cur_base = None
    return out


def build_local_mod_fnv_index(mods_root: Path | None = None) -> dict[int, dict[str, Any]]:
    """Index local SMOD v2 ``.mod`` files by ``fnv1a_32`` of their code bytes."""
    root = mods_root if mods_root is not None else (ROOT / "mods")
    idx: dict[int, dict[str, Any]] = {}
    if not root.is_dir():
        return idx
    for p in sorted(root.rglob("*.mod")):
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if len(raw) < 68 or raw[:4] != b"SMOD":
            continue
        _magic, ver, _flags, _name, csz, fnv, bss = struct.unpack_from("<III32sIII", raw, 0)
        if ver != 2:
            continue
        idx.setdefault(fnv, {
            "name": p.name,
            "path": str(p),
            "code_size": csz,
            "bss_size": bss,
            "fnv_hex": f"{fnv:08x}",
        })
    return idx


def _parse_rwx_maps_ranges(maps_text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for line in maps_text.splitlines():
        parts = line.split()
        if len(parts) < 2 or "rwx" not in parts[1]:
            continue
        addr_s, _, end_s = parts[0].partition("-")
        try:
            ranges.append((int(addr_s, 16), int(end_s, 16)))
        except ValueError:
            continue
    return ranges


def _extract_crash_vas(text: str, *, limit: int = 32) -> list[int]:
    """Extract unique candidate 32-bit VAs from klog/freeze text."""
    seen: set[int] = set()
    out: list[int] = []
    for pat in _CRASH_VA_PATTERNS:
        for m in pat.finditer(text):
            va = int(m.group(1), 16)
            if va == 0 or va in seen:
                continue
            seen.add(va)
            out.append(va)
            if len(out) >= limit:
                return out
    return out


def _resolve_va_maps(maps_text: str, va: int) -> str | None:
    """Resolve a VA against ``/proc/self/maps`` executable segments into ``module+0xoff``."""
    for line in maps_text.splitlines():
        parts = line.split()
        if len(parts) < 6 or "x" not in parts[1]:
            continue
        addr_s, _, end_s = parts[0].partition("-")
        try:
            start_va = int(addr_s, 16)
            end_va = int(end_s, 16)
            off_val = int(parts[2], 16)
        except ValueError:
            continue
        if start_va <= va < end_va:
            base_va = start_va - off_val
            return f"{Path(parts[5]).name}+{va - base_va:#x}"
    return None


def _count_uipc_nonzero_queues(uipc_txt: str) -> int:
    """Count GMSGQ/LMSGQ rows whose pending message count is > 0."""
    in_msgq = False
    cnt = 0
    for line in uipc_txt.splitlines():
        if "GMSGQ" in line or "LMSGQ" in line:
            in_msgq = True
            continue
        if not line.strip() or line.startswith(("===", "[")):
            in_msgq = False
            continue
        if "M=" in line and "M=0 " not in line and not line.rstrip().endswith("M=0"):
            cnt += 1
            continue
        if in_msgq:
            toks = line.split()
            if len(toks) >= 2 and toks[1].isdigit() and int(toks[1]) > 0:
                cnt += 1
    return cnt


def _collect_and_write_crash_bundle(
    *,
    read_bytes_fn: Any,
    get_status_fn: Any,
    get_maps_fn: Any,
    out_dir: Path,
    transport: str,
    json_mode: bool = False,
    flight_fn: Any = None,
) -> int:
    """Collect a bounded post-mortem crash/freeze bundle with klog boot splitting and VA resolution."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files_collected: list[str] = []
    files_missing: list[str] = []
    manifest_files: dict[str, dict[str, Any]] = {}

    def _save(name: str, data: bytes) -> None:
        atomic_write_bytes(out_dir / name, data)
        files_collected.append(name)
        manifest_files[name] = {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    st: dict[str, Any] = {}
    try:
        st = get_status_fn() or {}
        _save("status.json", (json.dumps(st, indent=2) + "\n").encode("utf-8"))
    except Exception:
        files_missing.append("status.json")

    maps_txt = ""
    try:
        mb = get_maps_fn()
        if mb:
            maps_txt = mb.decode("utf-8", errors="replace")
            _save("maps.txt", mb)
        else:
            files_missing.append("maps.txt")
    except Exception:
        files_missing.append("maps.txt")

    targets = (
        ("mod_loader.log", "/tmp_bt/mods/mod_loader.log"),
        ("klog.txt", "/proc/klog"),
        ("tmonitor.txt", "/proc/tmonitor"),
        ("uipc.txt", "/proc/osal/uipc"),
        ("dmm_info.txt", "/proc/udm/dmm_info"),
        ("dmm_rule.txt", "/proc/udm/dmm_rule"),
        ("dmm_units.txt", "/proc/udm/dmm_units"),
        ("dmm_log.txt", "/proc/udm/dmm_log"),
        ("meminfo.txt", "/proc/meminfo"),
        ("mounts.txt", "/proc/mounts"),
        ("watchd_status.txt", "/tmp_bt/prism/watchd.status"),
        ("freeze_report.txt", "/tmp_bt/prism/freeze_report.txt"),
        ("crash.txt", PL_CRASH),
    )
    texts: dict[str, str] = {}
    for local_name, remote_path in targets:
        try:
            blob = read_bytes_fn(remote_path)
        except Exception:
            blob = b""
        if blob:
            _save(local_name, blob)
            texts[local_name] = blob.decode("utf-8", errors="replace")
        else:
            files_missing.append(local_name)

    hb_decoded: dict[str, Any] | None = None
    try:
        hb_raw = read_bytes_fn("/tmp_bt/prism/hb.bin")
        if hb_raw:
            _save("hb.bin", hb_raw)
            hb_decoded = _parse_hb_bin(hb_raw)
            if hb_decoded is not None:
                _save("hb.json", (json.dumps(hb_decoded, indent=2) + "\n").encode("utf-8"))
        else:
            files_missing.append("hb.bin")
    except Exception:
        files_missing.append("hb.bin")

    flight_entries: int | None = None
    cmds_avail = st.get("cmds") if isinstance(st.get("cmds"), list) else []
    if "flight" in cmds_avail:
        try:
            fl_raw = (flight_fn() if flight_fn is not None else read_bytes_fn(PL_FLIGHT)) or b""
        except Exception:
            fl_raw = b""
        if fl_raw:
            _save("flight.txt", fl_raw)
            flight_entries = len(parse_flight_lines(fl_raw.decode("utf-8", errors="replace")))
        else:
            files_missing.append("flight.txt")

    klog_txt = texts.get("klog.txt", "")
    klog_boots = _segment_klog_boots(klog_txt) if klog_txt else []
    klog_flags = _scan_klog_flags(klog_txt) if klog_txt else []
    loaded_mods: list[dict[str, Any]] = []
    rwx_ranges = _parse_rwx_maps_ranges(maps_txt) if maps_txt else []
    fnv_idx = build_local_mod_fnv_index() if texts.get("mod_loader.log") else {}
    if texts.get("mod_loader.log"):
        for entry in parse_mod_loader_log(texts["mod_loader.log"]):
            base_va = entry["base"]
            end_va = None
            for lo, hi in rwx_ranges:
                if lo <= base_va < hi:
                    end_va = hi
                    break
            meta = fnv_idx.get(entry["fnv"]) if entry["fnv"] is not None else None
            if end_va is None and meta is not None:
                end_va = base_va + meta["code_size"] + meta["bss_size"]
            loaded_mods.append({
                "base": entry["base_hex"],
                "end": f"{end_va:#010x}" if end_va is not None else None,
                "base_int": base_va,
                "end_int": end_va,
                "fnv": entry["fnv_hex"],
                "name": meta["name"] if meta is not None else None,
            })
    scan_src = "\n".join(filter(None, (klog_txt, texts.get("freeze_report.txt", ""), texts.get("crash.txt", ""))))
    vas = _extract_crash_vas(scan_src)
    sym_ctx = _load_symbol_context(maps_txt, body=str(st.get("body") or "") or None) if maps_txt and vas else None
    sym_results: list[dict[str, Any]] = []
    try:
        for va in vas:
            mod_off: str | None = None
            for lm in loaded_mods:
                b_i, e_i = lm["base_int"], lm["end_int"]
                if b_i is not None and e_i is not None and b_i <= va < e_i:
                    nm = lm["name"] or f"mod_{lm['fnv'] or 'unk'}"
                    mod_off = f"{nm}+{va - b_i:#x} (fnv={lm['fnv'] or 'unknown'})"
                    break
            if mod_off is None and maps_txt:
                mod_off = _resolve_va_maps(maps_txt, va)
            sym = _symbolize_va(sym_ctx, va, body=str(st.get("body") or "") or None)
            if mod_off is not None or sym is not None:
                sym_results.append({
                    "va": f"{va:#010x}",
                    "map": mod_off,
                    "symbol": sym,
                })
    finally:
        if sym_ctx is not None:
            try:
                sym_ctx[0].close()
            except Exception:
                pass
    loaded_mods_pub = [
        {"base": m["base"], "end": m["end"], "fnv": m["fnv"], "name": m["name"]}
        for m in loaded_mods
    ]

    summary = {
        "schema": "prism_crash_bundle/1",
        "ts_utc": utc_now_iso(),
        "transport": transport,
        "boot_id": st.get("boot_id"),
        "status": _format_status_brief(st) if st else None,
        "heartbeat": hb_decoded,
        "klog_boot_count": len(klog_boots),
        "klog_boots": klog_boots,
        "klog_flags": klog_flags,
        "freeze_report_present": "freeze_report.txt" in texts,
        "crash_record_present": "crash.txt" in texts,
        "flight_entries": flight_entries,
        "loaded_mods": loaded_mods_pub,
        "symbolicated_addrs": sym_results,
        "files_collected": files_collected,
        "files_missing": files_missing,
    }
    atomic_write_text(out_dir / "summary.json", json.dumps(summary, indent=2) + "\n")
    manifest = {
        "schema": "prism_crash_bundle_manifest/1",
        "ts_utc": summary["ts_utc"],
        "transport": transport,
        "files": manifest_files,
    }
    atomic_write_text(out_dir / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    if json_mode:
        print(json.dumps({"ok": True, "out_dir": str(out_dir), "summary": summary}, indent=2))
    else:
        print(
            f"CRASH_BUNDLE {out_dir} files={len(files_collected)} missing={len(files_missing)} "
            f"klog_boots={len(klog_boots)} flags={','.join(klog_flags) or 'none'} "
            f"syms={len(sym_results)}"
        )
    return 0


def _run_ptp_trace(
    sess_p: PtpLinkSession,
    *,
    interval_s: float = 0.5,
    duration_s: float | None = None,
    count: int | None = None,
    out_path: Path | None = None,
    collect_events: bool = False,
    proc_every: int = 10,
    json_mode: bool = False,
    quiet: bool = False,
    sleep_fn: Any = time.sleep,
    clock_fn: Any = time.monotonic,
) -> int:
    """Continuous host-side flight recorder over one persistent PTP session."""
    interval_s = max(0.1, float(interval_s))
    t0 = clock_fn()
    prev_boot: str | None = None
    prev_pid: int | None = None
    prev_up: int | None = None
    prev_ui_hb: int | None = None
    prev_hl_hb: int | None = None
    min_mem_avail: int | None = None
    warm_reboot = False
    stop_reason = "count_reached"
    samples = 0
    last_events: list[str] = []
    fh = None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fh = out_path.open("a", encoding="utf-8", buffering=1)
    try:
        while True:
            if count is not None and samples >= count:
                stop_reason = "count_reached"
                break
            if duration_s is not None and (clock_fn() - t0) >= duration_s:
                stop_reason = "duration_reached"
                break
            ts_rel = round(clock_fn() - t0, 3)
            try:
                st = sess_p.get_status()
            except Exception as exc:
                stop_reason = f"usb_error: {type(exc).__name__}: {exc}"
                break
            boot_id = str(st.get("boot_id") or "") or None
            pid = st.get("pid")
            up = st.get("uptime_ms")
            ui_hb = st.get("ui_hb_seq")
            hl_hb = st.get("helper_hb_seq")
            mem_avail = st.get("mem_avail_kb")
            if isinstance(mem_avail, int) and mem_avail > 0:
                min_mem_avail = mem_avail if min_mem_avail is None else min(min_mem_avail, mem_avail)
            if (prev_boot and boot_id and boot_id != prev_boot) or (
                prev_pid is not None and pid is not None and pid != prev_pid
            ) or (
                prev_up is not None and isinstance(up, int) and up < prev_up
            ):
                warm_reboot = True
            ui_delta = (ui_hb - prev_ui_hb) if (isinstance(ui_hb, int) and isinstance(prev_ui_hb, int)) else None
            hl_delta = (hl_hb - prev_hl_hb) if (isinstance(hl_hb, int) and isinstance(prev_hl_hb, int)) else None
            prev_boot, prev_pid = boot_id or prev_boot, pid if isinstance(pid, int) else prev_pid
            prev_up = up if isinstance(up, int) else prev_up
            prev_ui_hb = ui_hb if isinstance(ui_hb, int) else prev_ui_hb
            prev_hl_hb = hl_hb if isinstance(hl_hb, int) else prev_hl_hb

            rec: dict[str, Any] = {
                "seq": samples,
                "ts_utc": utc_now_iso(),
                "t_s": ts_rel,
                "pid": pid,
                "boot_id": boot_id,
                "uptime_ms": up,
                "ui_hb_seq": ui_hb,
                "ui_hb_delta": ui_delta,
                "helper_hb_seq": hl_hb,
                "helper_hb_delta": hl_delta,
                "suspending": st.get("suspending"),
                "mem_avail_kb": mem_avail,
                "rss_kb": st.get("rss_kb"),
                "threads": st.get("threads"),
                "fps_x10": st.get("fps_x10"),
                "last_cmd": st.get("last_cmd"),
                "usb_hits": st.get("usb_hits"),
                "ptp_io_hits": st.get("ptp_io_hits"),
                "warm_reboot": warm_reboot,
            }
            if collect_events:
                try:
                    ev_rep = sess_p.cmd(["events flush"], wait_s=0.8)
                    if parse_cmd_reply(ev_rep)[0]:
                        ev_txt = sess_p.read_channel(PL_CH_EVENTS).decode("utf-8", errors="replace")
                        ev_lines = [ln for ln in ev_txt.splitlines() if ln.strip()]
                        rec["events"] = ev_lines
                        if ev_lines:
                            last_events = ev_lines[-10:]
                except Exception:
                    pass
            if proc_every > 0 and (samples % proc_every == 0):
                try:
                    dm = sess_p.read_file("/proc/udm/dmm_log", 0, 4096).decode("utf-8", errors="replace")
                    dm_lines = [ln for ln in dm.splitlines() if ln.strip()]
                    if dm_lines:
                        rec["dmm_log_tail"] = dm_lines[-1]
                except Exception:
                    pass
                try:
                    ui = sess_p.read_file("/proc/osal/uipc", 0, 16384).decode("utf-8", errors="replace")
                    rec["uipc_nonzero_q"] = _count_uipc_nonzero_queues(ui)
                except Exception:
                    pass

            if fh is not None:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
            if not quiet and not json_mode:
                print(
                    f"[{ts_rel:6.2f}s] hb={ui_hb}/{hl_hb} mem={mem_avail}kB "
                    f"rss={st.get('rss_kb')}kB thr={st.get('threads')} cmd={st.get('last_cmd')}",
                    file=sys.stderr,
                )
            samples += 1
            if (count is not None and samples >= count) or (
                duration_s is not None and (clock_fn() - t0) >= duration_s
            ):
                stop_reason = "count_reached" if (count is not None and samples >= count) else "duration_reached"
                break
            sleep_fn(interval_s)
    except KeyboardInterrupt:
        stop_reason = "interrupted"
    finally:
        if fh is not None:
            fh.close()
    summary = {
        "ok": not stop_reason.startswith("usb_error:") and not warm_reboot,
        "samples": samples,
        "elapsed_s": round(clock_fn() - t0, 3),
        "stop_reason": stop_reason,
        "min_mem_avail_kb": min_mem_avail,
        "warm_reboot_detected": warm_reboot,
        "out": str(out_path) if out_path is not None else None,
        "last_events": last_events,
    }
    if json_mode:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"TRACE_DONE samples={samples} elapsed_s={summary['elapsed_s']} "
            f"reason={stop_reason} min_mem_avail_kb={min_mem_avail} reboot={warm_reboot}"
        )
    return 0 if summary["ok"] else 1


def _collect_watch_paths(mod_abs: Path, src_dir: Path, build_dir: Path) -> list[Path]:
    """Build watch path list from ``src_dir``, ``targets.json`` sources, and local ``#include`` headers."""
    paths: list[Path] = [src_dir]
    seen_files: set[Path] = set()
    tj = build_dir / "targets.json"
    if tj.is_file():
        paths.append(tj)
        try:
            spec = json.loads(tj.read_text(encoding="utf-8"))
            for src in spec.get("sources") or ():
                cand = (build_dir / str(src)).resolve()
                if not cand.exists():
                    cand = (ROOT / str(src)).resolve()
                if cand.exists() and cand not in paths:
                    paths.append(cand)
            for dep in spec.get("watch_deps") or ():
                cand = (build_dir / str(dep)).resolve()
                if not cand.exists():
                    cand = (ROOT / str(dep)).resolve()
                if cand.exists() and cand not in paths:
                    paths.append(cand)
        except Exception:
            pass
    # Scan local #include "..." dependencies recursively (bounded).
    queue: list[Path] = []
    for p in list(paths):
        if p.is_file() and p.suffix in (".c", ".h", ".S", ".s"):
            queue.append(p)
        elif p.is_dir():
            for child in p.rglob("*"):
                if child.is_file() and child.suffix in (".c", ".h", ".S", ".s"):
                    queue.append(child)
    inc_re = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.MULTILINE)
    search_dirs = [build_dir, src_dir, ROOT / "tools" / "native_camera" / "mlv2", ROOT / "tools" / "native_camera"]
    while queue and len(seen_files) < 256:
        cur = queue.pop()
        if cur in seen_files:
            continue
        seen_files.add(cur)
        try:
            txt = cur.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for inc in inc_re.findall(txt):
            for base in (cur.parent, *search_dirs):
                hdr = (base / inc).resolve()
                if hdr.is_file():
                    if hdr not in paths:
                        paths.append(hdr)
                    if hdr not in seen_files:
                        queue.append(hdr)
                    break
    return paths


def _check_watch_mod_file_match(build_dir: Path, mod_abs: Path) -> None:
    """Fail fast when ``targets.json`` builds a different ``mod_file`` than requested."""
    tj = build_dir / "targets.json"
    if not tj.is_file():
        return
    try:
        spec = json.loads(tj.read_text(encoding="utf-8"))
    except Exception:
        return
    mod_file = spec.get("mod_file")
    if mod_file and str(mod_file) != mod_abs.name:
        raise RuntimeError(
            f"targets.json mod_file={mod_file!r} does not match requested {mod_abs.name!r}; "
            "pass the matching output .mod path."
        )


def _emit_binary_or_save(
    payload: bytes,
    out_path: Path | None,
    label: str,
    *,
    json_mode: bool = False,
) -> int:
    if out_path is not None:
        atomic_write_bytes(out_path, payload)
        if json_mode:
            print(json.dumps({"ok": True, "saved": str(out_path), "bytes": len(payload), "format": label}))
        else:
            print(f"SAVED {out_path} ({len(payload)} B, {label})")
        return 0
    if sys.stdout.isatty():
        if label == "bytes":
            try:
                text = payload.decode("utf-8")
            except UnicodeDecodeError:
                pass
            else:
                print(text, end="" if text.endswith("\n") else "\n")
                return 0
        print(
            f"Refusing to write raw binary ({label}, {len(payload)} B) to a TTY; pass --out <file> or redirect stdout.",
            file=sys.stderr,
        )
        return 2
    sys.stdout.buffer.write(payload)
    return 0


def _emit_reply_or_err(reply: str, *, json_mode: bool = False, quiet: bool = False, payload: Any = None) -> int:
    ok, rc, hint = parse_cmd_reply(reply)
    if json_mode:
        obj: dict[str, Any] = {"ok": ok, "rc": rc, "reply": reply.strip()}
        if hint:
            obj["hint"] = hint
        if payload is not None:
            obj["data"] = payload
        print(json.dumps(obj, indent=2))
    else:
        if not quiet or not ok:
            target_stream = sys.stdout if ok else sys.stderr
            print(reply.strip(), file=target_stream)
            if not ok and hint:
                print(f"HINT: {hint}", file=sys.stderr)
    return 0 if ok else 1

PL_SHOT_RAW_MAGIC = 0x48534C50  # "PLSH"
PL_PTP_RD_MAGIC = 0x30524C50    # "PLR0"
PL_PTP_SEEK_MAGIC = 0x30534C50  # "PLS0"
PL_PTP_WR_MAGIC = 0x30574C50    # "PLW0"
PL_PTP_UP_MAGIC = 0x30554C50    # "PLU0"

PL_CH_STATUS = 0
PL_CH_RESULTS = 1
PL_CH_MODS = 2
PL_CH_EVENTS = 3
PL_CH_MAPS = 4
PL_CH_PEEK = 5
PL_CH_READ = 6
PL_CH_SELFTEST = 7
PL_CH_SHOT_BUF = 8
PL_CH_LOADER_LOG = 9
PL_CH_FLIGHT = 12

SONY_VID = _CL_SONY_VID
PC_REMOTE_PIDS = known_pc_remote_pids()
MSC_PIDS = known_msc_pids()

DEFAULT_STATE_FILE = ROOT / "artifacts" / "tests" / "prism-link-session" / "last_state.json"

PTP_OPS: dict[str, tuple[int, int]] = {
    "status": (0x01, 0),
    "selftest": (0x02, 0),
    "reload": (0x03, 0),
    "unload-all": (0x04, 0),
    "dump": (0x05, 0),
    "hud-off": (0x06, 0),
    "hud-corner": (0x06, 1),
    "hud-full": (0x06, 2),
    "events-off": (0x07, 0),
    "events-keys": (0x07, 1),
    "events-touch": (0x07, 2),
    "events-uxc": (0x07, 4),
    "events-all": (0x07, 7),
    "events-flush": (0x08, 0),
    "shot": (0x09, 0),
    "shot-sd": (0x09, 0),
    "shot-ram": (0x09, 1),
    "shot-ram-half": (0x09, 2),
    "mods": (0x0A, 0),
    "usb-stock": (0x0B, 0),
    "usb-pcremote": (0x0B, 1),
    "usb-msc": (0x0B, 2),
    "usb-stock-apply": (0x0B, 0x80),
    "usb-pcremote-apply": (0x0B, 0x81),
    "usb-msc-apply": (0x0B, 0x82),
    "keypad-off": (0x0C, 0),
    "keypad-on": (0x0C, 1),
    "debugger-off": (0x0D, 0),
    "debugger-on": (0x0D, 1),
    "breadcrumbs-off": (0x0E, 0),
    "breadcrumbs-on": (0x0E, 1),
    "prepare-off": (0x0F, 0),
}


def encode_ptp_pair(op: int, arg: int = 0) -> tuple[tuple[int, int], tuple[int, int]]:
    """Return `(code, uint8_val)` sequence: latch `0xD2FF`, then execute `0xD2FE`."""
    if not (0 <= op <= 0xFF and 0 <= arg <= 0xFF):
        raise ValueError(f"op={op:#x} arg={arg:#x} must fit in uint8")
    return ((PTP_ARG_CODE, arg), (PTP_OP_CODE, op))


def encode_ptp_seek(chan: int, offset: int = 0) -> bytes:
    """Build a 12-byte `PLS0` Data-Out payload for PTP `0x9205(0xD2FE)`."""
    return struct.pack("<III", PL_PTP_SEEK_MAGIC, chan & 0xFFFFFFFF, offset & 0xFFFFFFFF)


def encode_ptp_cmd_write(lines: list[str], seq: int | None = None) -> bytes:
    """Build a `PLW0` Data-Out payload writing an `@end`-framed command to `/tmp_bt/prism/cmd`."""
    return struct.pack("<I", PL_PTP_WR_MAGIC) + frame_cmd(lines, seq=seq)


def encode_ptp_upload_chunk(
    name: str,
    offset: int,
    chunk: bytes,
    *,
    final: bool = False,
    is_uxc: bool = False,
) -> bytes:
    """Build a `PLU0` Data-Out payload uploading a `.mod` or `.uxc`/`.uxd` chunk."""
    suffixes = (".uxc", ".uxd") if is_uxc else (".mod",)
    validate_safe_rel_filename(name, suffixes=suffixes)
    name_b = name.encode("ascii") + b"\x00"
    flags = (1 if final else 0) | (2 if is_uxc else 0)
    return struct.pack("<III", PL_PTP_UP_MAGIC, flags, offset & 0xFFFFFFFF) + name_b + chunk


def parse_ptp_read_packet(blob: bytes) -> tuple[int, int, bytes]:
    """Parse a `PLR0` Data-In packet from PTP `0x9203(0xD2FE)` -> `(total_len, offset, chunk)`."""
    if len(blob) < 16:
        raise ValueError(f"short PLR0 packet: {len(blob)} B")
    magic, total_len, offset, chunk_len = struct.unpack_from("<IIII", blob, 0)
    if magic != PL_PTP_RD_MAGIC:
        raise ValueError(f"bad PLR0 magic: {magic:#x}")
    if 16 + chunk_len > len(blob):
        raise ValueError(f"truncated PLR0 payload: need {16 + chunk_len}, got {len(blob)}")
    return total_len, offset, blob[16 : 16 + chunk_len]


def decode_plsh_rgba4444(blob: bytes) -> tuple[int, int, bytes]:
    """Decode a `PLSH` RGBA4444 blob into `(width, height, rgba8888_bytes)`."""
    from tools.camera_telemetry import decode_rgba4444_to_rgba8888

    if len(blob) < 16:
        raise ValueError(f"short PLSH header: {len(blob)} B")
    magic, width, height, fmt = struct.unpack_from("<IIII", blob, 0)
    if magic != PL_SHOT_RAW_MAGIC or fmt != 1:
        raise ValueError(f"unsupported PLSH header: magic={magic:#x} fmt={fmt}")
    need = width * height * 2
    if len(blob) < 16 + need:
        raise ValueError(f"truncated PLSH pixels: need {16 + need}, got {len(blob)}")
    return width, height, decode_rgba4444_to_rgba8888(blob[16 : 16 + need], width, height)


def encode_rgba_png(width: int, height: int, rgba: bytes) -> bytes:
    """Encode RGBA8888 bytes to PNG via shared stdlib encoder in ``tools.camera_telemetry``."""
    from tools.camera_telemetry import encode_rgba_png_stdlib

    return encode_rgba_png_stdlib(width, height, rgba)


def save_shot_output(data: bytes, out_path: Path | None, *, raw_ppm: bool = False) -> tuple[bytes, str]:
    """Convert `PLSH` RGBA4444 to transparent PNG by default (or pass through PPM)."""
    if len(data) >= 16 and struct.unpack_from("<I", data, 0)[0] == PL_SHOT_RAW_MAGIC:
        w, h, rgba = decode_plsh_rgba4444(data)
        if raw_ppm:
            rgb = bytearray(w * h * 3)
            for i in range(w * h):
                rgb[i * 3 : i * 3 + 3] = rgba[i * 4 : i * 4 + 3]
            payload = f"P6\n{w} {h}\n255\n".encode("ascii") + bytes(rgb)
            fmt = f"ppm {w}x{h}"
        else:
            payload = encode_rgba_png(w, h, rgba)
            fmt = f"png {w}x{h}"
    else:
        payload = data
        fmt = "raw"
    if out_path is not None:
        atomic_write_bytes(out_path, payload)
    return payload, fmt


def frame_cmd(lines: list[str], seq: int | None = None) -> bytes:
    """Build an atomic `/tmp_bt/prism/cmd` payload ending with `@end`."""
    out: list[str] = []
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if seq is not None and i == 0 and not s.startswith("@"):
            out.append(f"@{seq} {s}")
        else:
            out.append(s)
    out.append("@end")
    return ("\n".join(out) + "\n").encode("ascii")


def check_warm_reboot(status: dict[str, Any], state_file: Path = DEFAULT_STATE_FILE) -> bool:
    """Compare `(boot_id, body, pid, uptime_ms)` against prior call and atomically update state file.

    Returns True if a warm reboot was detected (boot_id changed, or same body/boot with
    PID changed or uptime went backward).
    """
    pid = int(status.get("pid", 0))
    uptime_ms = int(status.get("uptime_ms", 0))
    body = str(status.get("body") or "")
    boot_id = str(status.get("boot_id") or "").strip()
    prev: dict[str, Any] | None = None
    if state_file.is_file():
        try:
            prev = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev = None
    rebooted = False
    if prev:
        prev_boot_id = str(prev.get("boot_id") or "").strip()
        if boot_id and prev_boot_id and boot_id != prev_boot_id:
            rebooted = True
        elif pid > 0 and int(prev.get("pid", 0)) > 0:
            prev_body = str(prev.get("body") or "")
            if not (prev_body and body and prev_body != body):
                if pid != int(prev["pid"]) or uptime_ms < int(prev.get("uptime_ms", 0)):
                    rebooted = True
    try:
        atomic_write_text(
            state_file,
            json.dumps(
                {
                    "pid": pid,
                    "uptime_ms": uptime_ms,
                    "body": status.get("body"),
                    "boot_id": status.get("boot_id"),
                    "ts_utc": utc_now_iso(),
                    "warm_reboot": rebooted,
                },
                indent=2,
            )
            + "\n",
        )
    except OSError as exc:
        print(f"Warning: could not update warm-reboot state file {state_file}: {exc}", file=sys.stderr)
    return rebooted


def format_diff(before: bytes, after: bytes, base_va: int) -> list[str]:
    """Summarize changed 32-bit words (or trailing bytes) between two peek buffers."""
    n = min(len(before), len(after))
    lines: list[str] = []
    pos = 0
    while pos + 4 <= n:
        w0 = struct.unpack_from("<I", before, pos)[0]
        w1 = struct.unpack_from("<I", after, pos)[0]
        if w0 != w1:
            lines.append(f"+0x{pos:04x} (0x{base_va + pos:08x}): 0x{w0:08x} -> 0x{w1:08x}")
        pos += 4
    while pos < n:
        if before[pos] != after[pos]:
            lines.append(f"+0x{pos:04x} (0x{base_va + pos:08x}): 0x{before[pos]:02x} -> 0x{after[pos]:02x}")
        pos += 1
    if len(before) != len(after):
        lines.append(f"len changed: {len(before)} -> {len(after)}")
    return lines


def senser_path(guest_path: str) -> str:
    """Convert a guest `/tmp_bt/...` path to the Jiritsu `SET_FILE_PATH` traversal form."""
    if guest_path.startswith("/tmp/jiritsu/"):
        return guest_path
    if guest_path.startswith("/tmp_bt/"):
        return "/tmp/jiritsu/../.." + guest_path
    raise ValueError(f"unsupported Senser guest path: {guest_path!r}")


def _unmount_sony_disks() -> None:
    _cl_unmount_sony_disks()


def _open_senser(msc_pid: int | None):
    # flash_ram_fast.enter_senser_child() already runs unmount_sony_disks_macos();
    # avoid doing a redundant double diskutil unmount pass on macOS.
    from tools.native_camera.mlv2.flash_ram_fast import SenserSession

    try:
        return SenserSession(msc_pid=msc_pid)
    except Exception as exc:
        if _is_usb_permission_error(exc):
            raise PermissionError(f"{_usb_permission_hint()} ({exc})") from exc
        raise


def _senser_read_bytes(sess: Any, remote: str) -> tuple[int, bytes]:
    st, data = sess.j_read(senser_path(remote))
    return st, bytes(data)


def _senser_read_text(sess: Any, remote: str) -> str:
    st, data = _senser_read_bytes(sess, remote)
    if st != 0:
        raise RuntimeError(f"j_read({remote}) status=0x{st:08x}")
    return data.decode("utf-8", errors="replace")


def _senser_cmd(sess: Any, lines: list[str], wait_s: float = 0.8) -> str:
    seq = _next_seq()
    sess.j_write(senser_path(PL_CMD), frame_cmd(lines, seq=seq))
    deadline = time.monotonic() + max(0.2, wait_s)
    prefix = f"{seq} "
    last = ""
    while True:
        time.sleep(min(0.15, max(0.05, wait_s / 4.0)))
        try:
            last = _senser_read_text(sess, PL_RESULTS)
        except Exception:
            last = ""
        if last.startswith(prefix):
            return last
        if time.monotonic() >= deadline:
            if not last.strip():
                return f"{seq} ERR_TIMEOUT no_reply"
            return f"{seq} ERR_STALE_SEQ got={last.strip().splitlines()[0]}"


def _wait_debugger_ping(timeout_s: float = 8.0, *, host: str | None = None, port: int = 4640, socket_path: str | None = None) -> bool:
    """Poll ``camera_debugger.connect(...).ping()`` until debugd responds or timeout elapses."""
    from tools import camera_debugger

    deadline = time.monotonic() + max(0.5, timeout_s)
    while time.monotonic() < deadline:
        try:
            kwargs: dict[str, Any] = {}
            if host:
                kwargs["host"] = host
                kwargs["port"] = port
            if socket_path:
                kwargs["socket_path"] = socket_path
            with camera_debugger.connect(**kwargs) as dbg:
                dbg.ping()
                return True
        except Exception:
            time.sleep(0.5)
    return False


def _ensure_msc_mode(
    msc_pid: int | None,
    *,
    wait_s: float = 20.0,
    start_debugger: bool = False,
    quiet: bool = False,
    dbg_host: str | None = None,
    dbg_port: int = 4640,
    dbg_socket: str | None = None,
) -> int | None:
    """Touchlessly switch a camera from PC Remote (PTP) to MSC when a Senser-only command needs it.

    When ``start_debugger=True`` and the camera is already in MSC, pings debugd first and starts it
    via Senser if unreachable. Returns the MSC PID to use (unchanged when offline/hermetic).
    """
    kind, det_pid = _detect_sony_usb()
    if kind != "ptp" or det_pid is None:
        eff_msc = det_pid if (kind == "msc" and det_pid is not None) else msc_pid
        if start_debugger and kind == "msc" and eff_msc is not None:
            if not _wait_debugger_ping(timeout_s=1.5, host=dbg_host, port=dbg_port, socket_path=dbg_socket):
                if not quiet:
                    print("Debugger not responding in MSC mode; attempting Senser debugger on...", file=sys.stderr, flush=True)
                sess_d: Any = None
                try:
                    with _host_lock(), _temporary_msc_winusb_swap(eff_msc):
                        sess_d = _open_senser(eff_msc)
                        dbg_bin = _default_debugger_bin()
                        if dbg_bin is not None:
                            dbg_bytes = dbg_bin.read_bytes()
                            dbg_sha = hashlib.sha256(dbg_bytes).hexdigest()
                            st_e, raw_e = _senser_read_bytes(sess_d, "/tmp_bt/prism_usb_debugd.elf")
                            if st_e != 0 or hashlib.sha256(raw_e).hexdigest() != dbg_sha:
                                sess_d.j_write(senser_path("/tmp_bt/prism_usb_debugd.elf"), dbg_bytes)
                        _senser_cmd(sess_d, ["debugger on"], wait_s=1.5)
                except Exception as exc:
                    if not quiet:
                        print(f"Note: auto-starting debugd over Senser failed ({exc}).", file=sys.stderr, flush=True)
                finally:
                    if sess_d is not None:
                        _close_senser_bounded(sess_d)
                if sys.platform == "darwin":
                    _cl_unmount_sony_disks()
                _wait_debugger_ping(timeout_s=8.0, host=dbg_host, port=dbg_port, socket_path=dbg_socket)
        return eff_msc
    if not quiet:
        print(f"Auto-switching camera from PC Remote ({det_pid:#06x}) to MSC...", file=sys.stderr, flush=True)
    cmd_txt = "usb msc apply dbg" if start_debugger else "usb msc apply"
    # 1. Preferred: Prism Link RAM-only usb msc apply [dbg] (zero-Senser, fast, verified on a7C FW 2.03).
    try:
        with _host_lock():
            sess_sw = PtpLinkSession(pid=det_pid)
            try:
                res = sess_sw.cmd([cmd_txt], wait_s=1.5)
            finally:
                sess_sw.close()
            if parse_cmd_reply(res)[0]:
                found = _wait_for_usb_mode("msc", timeout_s=wait_s)
                if found is not None:
                    if start_debugger:
                        if sys.platform == "darwin":
                            _cl_unmount_sony_disks()
                        time.sleep(1.5)
                        dbg_ok = _wait_debugger_ping(timeout_s=8.0, host=dbg_host, port=dbg_port, socket_path=dbg_socket)
                        dbg_note = " debugger=armed" if dbg_ok else " debugger=unverified"
                        if not dbg_ok and not quiet:
                            print("Warning: debugd did not respond to ping after switching to MSC.", file=sys.stderr, flush=True)
                    else:
                        dbg_note = ""
                    if not quiet:
                        print(f"AUTO_SWITCHED_TO_MSC pid={found:#06x} via=prism_link{dbg_note}", file=sys.stderr, flush=True)
                    return found
    except Exception as exc:
        if not quiet:
            print(f"Note: Prism Link {cmd_txt!r} unavailable ({exc}); falling back to PTP 0x9282 recover.", file=sys.stderr, flush=True)
    # 2. Fallback: stock PTP 0x9282 SonyReqReconnect (camera_debugger acquires host_lock internally).
    from tools.camera_debugger import recover_to_msc

    if sys.platform == "darwin":
        _reclaim_macos_ptp()
    res_rec = recover_to_msc(timeout=max(10, int(wait_s)), transport="auto")
    short_wait = 5.0 if (isinstance(res_rec, dict) and res_rec.get("msc_present")) else max(5.0, wait_s)
    found = _wait_for_usb_mode("msc", timeout_s=short_wait)
    if found is not None:
        if not quiet:
            print(f"AUTO_SWITCHED_TO_MSC pid={found:#06x} via=0x9282", file=sys.stderr, flush=True)
        return found
    return msc_pid


def _ensure_ptp_mode(ptp_pid: int | None, *, wait_s: float = 20.0, quiet: bool = False) -> int | None:
    """Touchlessly switch a camera from MSC to PC Remote (PTP) if Prism Link is already live in RAM.

    Returns the PC Remote PID to use, or ``ptp_pid`` unchanged when no camera is detected, the
    camera is already in PC Remote, or Prism Link is not yet staged in ``/tmp_bt/prism/status.json``.
    """
    kind, det_pid = _detect_sony_usb()
    if kind == "ptp" and det_pid is not None:
        return det_pid
    if kind != "msc" or det_pid is None:
        return ptp_pid
    if not quiet:
        print(f"Auto-switching camera from MSC ({det_pid:#06x}) to PC Remote...", file=sys.stderr, flush=True)
    sess_m: Any = None
    switched_sent = False
    try:
        with _host_lock():
            with _temporary_msc_winusb_swap(det_pid):
                sess_m = _open_senser(det_pid)
                st_ok, raw_st = _senser_read_bytes(sess_m, PL_STATUS)
                if st_ok != 0 or not raw_st:
                    if not quiet:
                        print("Note: Prism Link status.json not present; run `prism_link stage` first.", file=sys.stderr, flush=True)
                    return ptp_pid
                try:
                    rep_sw = _senser_cmd(sess_m, ["usb pcremote apply"], wait_s=1.5)
                    ok_sw, rc_sw, hint_sw = parse_cmd_reply(rep_sw)
                    if not ok_sw and rc_sw.startswith("ERR_") and rc_sw not in ("ERR_TIMEOUT", "ERR_STALE_SEQ"):
                        if not quiet:
                            print(f"Note: MSC -> PC Remote refused ({rep_sw.strip()}: {hint_sw}).", file=sys.stderr, flush=True)
                        return ptp_pid
                    switched_sent = True
                except Exception as exc:
                    switched_sent = True
                    if not quiet:
                        print(f"Note: Senser reply interrupted during USB switch ({exc}).", file=sys.stderr)
                _close_senser_bounded(sess_m)
                sess_m = None
            # Temporary Windows MSC WinUSB swap is now released before waiting for PC Remote.
            if not switched_sent:
                return ptp_pid
            found = _wait_for_usb_mode("ptp", timeout_s=wait_s)
            if found is not None:
                time.sleep(0.35)
                if not quiet:
                    print(f"AUTO_SWITCHED_TO_PTP pid={found:#06x} via=prism_link", file=sys.stderr, flush=True)
                return found
    except Exception as exc:
        if not quiet:
            print(f"Note: MSC -> PC Remote auto-switch failed ({exc}).", file=sys.stderr, flush=True)
    finally:
        if sess_m is not None:
            _close_senser_bounded(sess_m)
    return ptp_pid


def _default_debugger_bin() -> Path | None:
    p = ROOT / "artifacts" / "native" / "prism-usb-debugd" / "prism_usb_debugd.elf"
    return p if p.is_file() else None


def _default_target_for_msc_pid(msc_pid: int | None) -> str:
    if msc_pid is None:
        return "a7c_203"
    inferred = infer_target_for_usb_pid(msc_pid)
    if inferred == "ilce_7c":
        return "a7c_203"
    return inferred or "a7c_203"


def _clean_watch_intermediates(mod_dir: Path) -> None:
    """Remove build_mod intermediates from an in-place watch build (keep the .mod)."""
    for pattern in ("*.o", "*.elf", "*.dis", "*.sym", "pack.json", "targets.generated.json"):
        for stale in mod_dir.glob(pattern):
            try:
                stale.unlink()
            except OSError:
                pass


def _default_core_for_msc_pid(msc_pid: int | None) -> Path | None:
    if msc_pid is None:
        return None
    base = ROOT / "artifacts" / "tests" / "prism-link-phase2"
    mapping = {
        resolve_body_usb_pids("ilce_7c").get("msc"): base / "mlv2-a7c203" / "core.bin",
        resolve_body_usb_pids("ilce_6400").get("msc"): base / "mlv2-a6400" / "core.bin",
        resolve_body_usb_pids("ilce_7m3").get("msc"): base / "mlv2-a7m3" / "core.bin",
    }
    p = mapping.get(msc_pid)
    if p is not None and p.is_file():
        return p
    return None


def _default_usb_switch_bin(msc_pid: int | None) -> Path | None:
    if msc_pid is None:
        return None
    base = ROOT / "artifacts" / "tests"
    mapping = {
        resolve_body_usb_pids("ilce_7c").get("msc"): base / "usb_pc_remote_a7c_203" / "usb_pc_remote_arm",
        resolve_body_usb_pids("ilce_6400").get("msc"): base / "usb_pc_remote_a6400" / "usb_pc_remote_arm",
        resolve_body_usb_pids("ilce_7m3").get("msc"): base / "usb_pc_remote_ilce_7m3" / "usb_pc_remote_arm",
    }
    p = mapping.get(msc_pid)
    if p is not None and p.is_file():
        return p
    return None


def _default_autoboot_jit() -> Path | None:
    p = ROOT / "artifacts" / "native" / "prism-autoboot" / "libJit.so"
    return p if p.is_file() else None


def _default_guard_pair(msc_pid: int | None) -> tuple[Path, Path] | None:
    if msc_pid not in (None, resolve_body_usb_pids("ilce_7c").get("msc")):
        return None
    guard = ROOT / "artifacts" / "tests" / "prism-link-probe" / "mlv2-a7c203" / "mlv2_guard_arm"
    req_p2 = ROOT / "artifacts" / "tests" / "prism-link-phase2" / "mlv2-a7c203" / "mlv2.req"
    req_p1 = ROOT / "artifacts" / "tests" / "prism-link-probe" / "mlv2-a7c203" / "mlv2.req"
    req = req_p2 if req_p2.is_file() else req_p1
    if guard.is_file() and req.is_file():
        return (guard, req)
    return None


def _ptp_cooldown_path(path: Path | None = None) -> Path:
    return path if path is not None else (DEFAULT_STATE_FILE.parent / ".ptp_last_close")


def _record_ptp_close_ts(path: Path | None = None, now: float | None = None) -> None:
    p = _ptp_cooldown_path(path)
    ts = time.time() if now is None else float(now)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{ts:.6f}\n", encoding="utf-8")
    except Exception:
        pass


def _wait_ptp_cooldown(cooldown_s: float | None = None, path: Path | None = None) -> float:
    if cooldown_s is None:
        raw = os.environ.get("PRISM_PTP_COOLDOWN_S", "0.50")
        try:
            cooldown_s = float(raw)
        except ValueError:
            cooldown_s = 0.50
    if cooldown_s <= 0.0:
        return 0.0
    p = _ptp_cooldown_path(path)
    try:
        last_ts = float(p.read_text(encoding="utf-8").strip())
    except Exception:
        return 0.0
    rem = cooldown_s - (time.time() - last_ts)
    if 0.0 < rem <= cooldown_s:
        time.sleep(rem)
        return rem
    return 0.0


def _ptp_open_with_reclaim(pid: int | None = None):
    from tools.research.filmsim_auto_eval import _reopen_ptp_no_close

    _wait_ptp_cooldown()
    allow_port_reset = os.environ.get("PRISM_PTP_ALLOW_PORT_RESET") == "1"
    if sys.platform == "darwin":
        _reclaim_macos_ptp()
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            client, _ = _reopen_ptp_no_close(None, pid=pid, allow_port_reset=allow_port_reset)
            return client
        except Exception as exc:
            last_exc = exc
            ctx = getattr(exc, "__context__", None)
            err_hit = (
                _is_usb_permission_error(exc)
                or (ctx is not None and _is_usb_permission_error(ctx))
                or type(exc).__name__ == "GenericUsbException"
            )
            if attempt == 0 and sys.platform == "darwin" and err_hit:
                _reclaim_macos_ptp()
                continue
            if _is_usb_permission_error(exc) or (ctx is not None and _is_usb_permission_error(ctx)):
                raise PermissionError(f"{_usb_permission_hint()} ({exc})") from exc
            raise
    assert last_exc is not None
    raise last_exc


def alpha_composite_osd_over_liveview(lv_jpeg: bytes, osd_plsh: bytes) -> bytes:
    """Composite a 640x480 PLSH RGBA4444 OSD buffer over a live-view JPEG and return PNG bytes."""
    import io

    w_osd, h_osd, rgba_osd = decode_plsh_rgba4444(osd_plsh)
    try:
        from PIL import Image

        base = Image.open(io.BytesIO(lv_jpeg)).convert("RGBA")
        overlay = Image.frombytes("RGBA", (w_osd, h_osd), rgba_osd)
        if overlay.size != base.size:
            overlay = overlay.resize(base.size, Image.Resampling.NEAREST)
        comp = Image.alpha_composite(base, overlay)
        buf = io.BytesIO()
        comp.save(buf, format="PNG")
        return buf.getvalue()
    except ImportError:
        # Pure-stdlib fallback when Pillow is unavailable: return transparent OSD PNG directly.
        return encode_rgba_png(w_osd, h_osd, rgba_osd)


def check_phys_peek_policy(pa: int, length: int, *, go_ahead: bool = False) -> tuple[bool, str, str]:
    """Validate a physical /dev/mem read against ``tools.devmem_policy`` (E0647)."""
    from tools.devmem_policy import PAGE, classify

    if pa < 0 or pa > 0xFFFFFFFF:
        return False, "FORBIDDEN", f"physical address {pa:#x} out of 32-bit range"
    if length <= 0 or length > 256:
        return False, "FORBIDDEN", f"length {length} out of bounds (must be 1..256 B per E0647)"
    page_pa = pa & ~0xFFF
    if (pa & 0xFFF) + length > PAGE:
        return False, "FORBIDDEN", "range crosses a 4 KiB page boundary (single-page reads only)"
    v = classify(page_pa, PAGE, method="mmap", catching=True)
    if v.level == "FORBIDDEN":
        return False, v.level, v.reason
    if v.level == "GO" and not go_ahead:
        return False, v.level, f"GO page requires --go-ahead: {v.reason}"
    return True, v.level, v.reason


_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


def validate_safe_rel_filename(name: str, *, suffixes: tuple[str, ...], max_len: int = 39) -> str:
    if (
        not name
        or len(name) < 5
        or len(name) > max_len
        or ".." in name
        or not _SAFE_NAME_RE.match(name)
        or not name.endswith(suffixes)
    ):
        raise ValueError(
            f"invalid filename {name!r}; expected safe name (<= {max_len} chars, no dotfiles/newlines) ending in {suffixes}"
        )
    return name


_PLU0_MAX_BYTES = 65536
_PTP_ONLY_COMMANDS = frozenset({
    "liveview", "composite", "shoot", "pull-latest", "snapshot-bundle",
    "key", "key-seq", "menu-goto", "ntsc-pal-swap", "wheel", "shell", "props", "prop-set",
    "trace",
})
SONY_MENU_TABS: tuple[str, ...] = ("cam1", "cam2", "network", "playback", "setup", "mymenu", "mods")


def detect_sony_menu_state(
    blob: bytes,
    *,
    width: int = 640,
    height: int = 480,
    on_mods_tab: int = 0,
) -> dict[str, Any]:
    """Classify the active Sony 640x480 menu `(tab, page, row)` from a `PLSH` or raw RGBA8888 frame.

    Uses fixed Sony OSD geometry verified on ILCE-7C FW 2.03 (zero OCR / Pillow dependency):
    - Top tab bar: 7 equally spaced tab headers across 640 px (`y = 6..18`), active tab has high luminance.
    - Row highlight: orange bar along `x = 22`, `y = 120..425` (`row = (y_mid - 125) // 50`, `0..5`).
    - Page dots: 11 px opaque squares along `y = 450` (`x = 140..500`, 18 px pitch); the orange dot is active.
    """
    if len(blob) >= 16 and struct.unpack_from("<I", blob, 0)[0] == PL_SHOT_RAW_MAGIC:
        width, height, rgba = decode_plsh_rgba4444(blob)
    else:
        rgba = blob
    if width != 640 or height != 480 or len(rgba) < width * height * 4:
        return {"in_menu": False, "tab": None, "tab_name": None, "page": None, "total_pages": 0, "row": None}

    def _px(x: int, y: int) -> tuple[int, int, int, int]:
        o = (y * 640 + x) * 4
        return rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]

    # Menu header bar at (30, 90) is opaque dark/black; LiveView is transparent.
    hr, hg, hb, ha = _px(30, 90)
    header_dark = ha > 200 and hr < 45 and hg < 45 and hb < 45

    # Active orange row highlight at x = 22, y = 120..425.
    orange_ys = [
        y for y in range(120, 426)
        if (lambda p: p[3] > 200 and p[0] > 140 and p[1] < 115 and p[2] < 45)(_px(22, y))
    ]
    row: int | None = None
    if len(orange_ys) >= 10:
        y_mid = (orange_ys[0] + orange_ys[-1]) // 2
        row = max(0, min(5, (y_mid - 125) // 50))

    # Page indicator dots along y = 450, x = 150..470 (clear of bottom-right help/MENU icons).
    dots: list[tuple[int, bool]] = []
    in_run = False
    run_start = 0
    run_orange = 0
    for x in range(150, 471):
        r, g, b, a = _px(x, 450)
        is_dot = a > 200 and (r > 70 or g > 70 or b > 70)
        if is_dot:
            if not in_run:
                in_run = True
                run_start = x
                run_orange = 0
            if r > 150 and b < 55:
                run_orange += 1
        elif in_run:
            if x - run_start >= 5:
                dots.append(((run_start + x - 1) // 2, run_orange >= 3))
            in_run = False
    if in_run and (471 - run_start) >= 5:
        dots.append(((run_start + 470) // 2, run_orange >= 3))

    page: int | None = None
    for idx, (_cx, is_org) in enumerate(dots, start=1):
        if is_org:
            page = idx
            break

    in_menu = bool(header_dark and (row is not None or bool(dots) or on_mods_tab))
    if not in_menu:
        return {"in_menu": False, "tab": None, "tab_name": None, "page": None, "total_pages": 0, "row": None}

    if on_mods_tab:
        tab = 6
    else:
        tab_xs = (45, 137, 228, 320, 411, 502, 594)
        scores: list[int] = []
        for tx in tab_xs:
            tot = 0
            for y in range(6, 18):
                for x in range(tx - 15, tx + 15):
                    r, g, b, a = _px(x, y)
                    tot += (r + g + b) // 3 if a > 128 else 0
            scores.append(tot // (12 * 30))
        tab = max(range(len(scores)), key=lambda i: scores[i])
        if scores[tab] < 50:
            tab = 6 if (row is not None and not dots) else tab

    return {
        "in_menu": True,
        "tab": tab,
        "tab_name": SONY_MENU_TABS[tab] if 0 <= tab < len(SONY_MENU_TABS) else None,
        "page": page,
        "total_pages": len(dots),
        "row": row,
    }


def parse_key_seq(spec: str) -> list[tuple[str, int, float]]:
    """Parse a comma/whitespace-separated virtual key macro into ``(action, count, wait_s)`` steps.

    Supports ``<key>``, ``<key>:<count>``, and ``wait:<seconds>`` (or ``sleep:<seconds>``).
    """
    raw_tokens = [tok.strip().lower() for tok in spec.replace(",", " ").split() if tok.strip()]
    if not raw_tokens:
        raise ValueError("key-seq specification must contain at least one token")
    steps: list[tuple[str, int, float]] = []
    for tok in raw_tokens:
        if ":" in tok:
            name, arg = tok.split(":", 1)
            if name in ("wait", "sleep"):
                secs = float(arg)
                if secs < 0.0:
                    raise ValueError(f"negative wait duration in {tok!r}")
                steps.append(("wait", 1, secs))
                continue
            if name not in PTP_KEYS:
                raise ValueError(f"unknown key {name!r}; expected one of {sorted(PTP_KEYS)}")
            cnt = int(arg)
            if cnt < 1:
                raise ValueError(f"key count must be >= 1 in {tok!r}")
            steps.append((name, cnt, 0.0))
        else:
            if tok not in PTP_KEYS:
                raise ValueError(f"unknown key {tok!r}; expected one of {sorted(PTP_KEYS)}")
            steps.append((tok, 1, 0.0))
    return steps


def wait_for_usb_reconnect(
    *,
    mode: str = "any",
    expect_disconnect: bool = False,
    timeout_s: float = 45.0,
    poll_s: float = 0.5,
    probe_status: bool = True,
    detect_fn: Any = None,
    probe_status_fn: Any = None,
    sleep_fn: Any = None,
    clock_fn: Any = None,
) -> dict[str, Any]:
    """Wait for a Sony camera to disconnect (optional), re-enumerate on USB, and answer Prism Link."""
    detect = detect_fn or _detect_sony_usb
    sleep = sleep_fn or time.sleep
    clock = clock_fn or time.monotonic
    t0 = clock()
    deadline = t0 + max(0.5, float(timeout_s))
    interval = max(0.05, float(poll_s))
    disconnected = not expect_disconnect

    if expect_disconnect:
        while clock() < deadline:
            kind, pid = detect()
            if kind is None and pid is None:
                disconnected = True
                break
            sleep(interval)
        if not disconnected:
            return {
                "ok": False,
                "error": "disconnect_timeout",
                "disconnected": False,
                "elapsed_s": round(clock() - t0, 3),
            }

    found_kind: str | None = None
    found_pid: int | None = None
    while clock() < deadline:
        kind, pid = detect()
        if pid is not None and (
            (mode == "any" and kind in ("ptp", "msc")) or (mode == kind)
        ):
            found_kind = kind
            found_pid = pid
            break
        sleep(interval)

    if found_kind is None or found_pid is None:
        return {
            "ok": False,
            "error": "reconnect_timeout",
            "mode": mode,
            "disconnected": disconnected,
            "elapsed_s": round(clock() - t0, 3),
        }

    result: dict[str, Any] = {
        "ok": True,
        "kind": found_kind,
        "pid": f"{found_pid:#06x}",
        "disconnected": disconnected,
        "elapsed_s": round(clock() - t0, 3),
    }

    if found_kind == "ptp" and probe_status:
        def _default_probe(p_id: int) -> dict[str, Any]:
            with _host_lock():
                sess_w = PtpLinkSession(pid=p_id)
                try:
                    return sess_w.get_status()
                finally:
                    sess_w.close()

        probe = probe_status_fn or _default_probe
        last_err = ""
        while clock() < deadline:
            try:
                st = probe(found_pid)
                if isinstance(st, dict) and st.get("pid") is not None:
                    result["status"] = st
                    result["elapsed_s"] = round(clock() - t0, 3)
                    return result
            except Exception as exc:
                last_err = str(exc)
            sleep(interval)
        result["ok"] = False
        result["error"] = f"status_probe_timeout: {last_err}" if last_err else "status_probe_timeout"
        result["elapsed_s"] = round(clock() - t0, 3)
    return result
_UI_VERBS = frozenset({
    "mods", "mod-on", "mod-off", "mod-set", "reload",
    "unload-all", "prepare-off", "ui-ping", "widget", "emit", "tap",
})
_CHAN_BY_CMD: dict[str, tuple[int, str]] = {
    "status": (PL_CH_STATUS, "json"),
    "selftest": (PL_CH_SELFTEST, "text"),
    "mods": (PL_CH_MODS, "json"),
    "maps": (PL_CH_MAPS, "text"),
    "events": (PL_CH_EVENTS, "text"),
    "peek": (PL_CH_PEEK, "hex"),
    "read": (PL_CH_READ, "text"),
    "flight": (PL_CH_FLIGHT, "text"),
}


def _dispatch_senser_line(sess: Any, ln: str, *, wait_s: float = 1.5) -> dict[str, Any]:
    """Execute one command line over Senser with matching channel fetch."""
    t0 = time.monotonic()
    toks = ln.split()
    verb = toks[0] if toks else ""
    brief = verb == "status" and "--brief" in toks[1:]
    wire_ln = "status" if brief else ln
    data_out: Any = None
    try:
        rep_s = _senser_cmd(sess, [wire_ln], wait_s=wait_s).strip()
        ok_s, rc_s, hint_s = parse_cmd_reply(rep_s)
        if ok_s and verb in _CHAN_BY_CMD:
            if verb == "events" and (len(toks) < 2 or toks[1] != "flush"):
                pass
            else:
                chan_path = {
                    PL_CH_STATUS: PL_STATUS,
                    PL_CH_SELFTEST: PL_SELFTEST,
                    PL_CH_MODS: PL_MODS_JSON,
                    PL_CH_MAPS: PL_MAPS,
                    PL_CH_EVENTS: PL_EVENTS,
                    PL_CH_PEEK: PL_PEEK,
                    PL_CH_READ: PL_READ,
                    PL_CH_FLIGHT: PL_FLIGHT,
                }.get(_CHAN_BY_CMD[verb][0])
                kind = _CHAN_BY_CMD[verb][1]
                if chan_path:
                    st_r, raw = _senser_read_bytes(sess, chan_path)
                    if st_r == 0:
                        if kind == "json":
                            txt = raw.decode("utf-8", errors="replace").strip()
                            parsed = json.loads(txt) if txt else None
                            data_out = _format_status_brief(parsed) if (brief and isinstance(parsed, dict)) else parsed
                        elif kind == "hex":
                            data_out = raw.hex()
                        else:
                            data_out = raw.decode("utf-8", errors="replace")
                    else:
                        ok_s, rc_s, hint_s = False, f"SENSER_0x{st_r:08x}", f"j_read({chan_path}) failed"
    except (ValueError, RuntimeError) as exc:
        ok_s, rc_s, hint_s, rep_s = False, type(exc).__name__, str(exc), f"ERR {exc}"
    ms_s = round((time.monotonic() - t0) * 1000.0, 2)
    rec: dict[str, Any] = {"cmd": ln, "ok": ok_s, "rc": rc_s, "reply": rep_s, "elapsed_ms": ms_s}
    if hint_s:
        rec["hint"] = hint_s
    if data_out is not None:
        rec["data"] = data_out
    return rec


def _parse_read_got_total(reply: str) -> tuple[int, int] | None:
    """Parse ``<seq> OK read <got>/<total>`` (returns None if legacy reply)."""
    m = re.search(r"\bread\s+(\d+)/(\d+)\b", reply)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def classify_boot_state(
    core_bytes: bytes | None,
    has_status: bool,
    loader_log: bytes | str = b"",
) -> str:
    """Classify camera boot state before staging: LEGACY_CORE, POST_MENU_LOADED, or PRE_MENU_FRESH."""
    if core_bytes is not None and len(core_bytes) == 21900:
        return "LEGACY_CORE"
    if has_status:
        return "POST_MENU_LOADED"
    log_txt = loader_log.decode("utf-8", errors="replace") if isinstance(loader_log, (bytes, bytearray)) else str(loader_log)
    if "oril_id" in log_txt or "mod_on" in log_txt:
        return "POST_MENU_LOADED"
    return "PRE_MENU_FRESH"


def filter_props_writable(decoded: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Filter Sony 0x9209 property descriptors to currently writable entries."""
    out: dict[int, dict[str, Any]] = {}
    for code, desc in decoded.items():
        if int(desc.get("enabled", 0)) == 1 and not (int(desc.get("access", 0)) & 0x80):
            out[code] = desc
    return out


def diff_props(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compute property changes between two JSON property snapshots."""
    changes: dict[str, dict[str, Any]] = {}
    for k in sorted(set(before.keys()) | set(after.keys())):
        bv = before.get(k)
        av = after.get(k)
        if bv != av:
            changes[k] = {"before": bv, "after": av}
    return changes


def decode_phys_ring(data: bytes, fmt: str = "u32") -> dict[str, Any]:
    """Decode a bounded physical ring/register dump (<=256 B) as u32 words or SELG header."""
    words = [
        struct.unpack_from("<I", data, off)[0]
        for off in range(0, len(data) - (len(data) % 4), 4)
    ]
    out: dict[str, Any] = {
        "fmt": fmt,
        "len": len(data),
        "words": [f"0x{w:08x}" for w in words],
    }
    if fmt == "selg" and len(data) >= 16:
        out["magic"] = data[:4].decode("ascii", errors="replace")
        out["header"] = [f"0x{w:08x}" for w in words[:4]]
        out["entries"] = [f"0x{w:08x}" for w in words[4:]]
    return out


def analyze_liveview_burst(frames: list[bytes], *, elapsed_s: float = 0.0, check_seams: bool = False) -> dict[str, Any]:
    """Analyze a burst of live-view JPEG frames for cadence, uniqueness, MAE, and optional seams."""
    hashes = [hashlib.sha256(f).hexdigest() for f in frames]
    unique = len(set(hashes))
    report: dict[str, Any] = {
        "frames": len(frames),
        "unique_frames": unique,
        "elapsed_s": round(elapsed_s, 3),
        "unique_fps": round(unique / elapsed_s, 2) if elapsed_s > 0 else 0.0,
    }
    if not frames:
        return report
    try:
        import io
        from PIL import Image

        imgs = []
        for f in frames:
            try:
                imgs.append(Image.open(io.BytesIO(f)).convert("RGB"))
            except Exception:
                return report
        if len(imgs) >= 2:
            maes: list[float] = []
            for a, b in zip(imgs[:-1], imgs[1:]):
                if a.size != b.size:
                    continue
                pa = a.resize((160, 120)).tobytes()
                pb = b.resize((160, 120)).tobytes()
                maes.append(sum(abs(x - y) for x, y in zip(pa, pb)) / float(len(pa)))
            if maes:
                report["mean_mae"] = round(sum(maes) / len(maes), 2)
                report["max_mae"] = round(max(maes), 2)
        if check_seams:
            im = imgs[-1].resize((160, 120))
            w, h = im.size
            px = im.load()
            mid_x = w // 2
            seam_diff = sum(
                abs(px[mid_x - 1, y][c] - px[mid_x, y][c]) for y in range(h) for c in range(3)
            ) / float(h * 3)
            top_rgb = [
                sum(px[x, y][c] for x in range(w) for y in range(h * 3 // 4)) / float(w * (h * 3 // 4))
                for c in range(3)
            ]
            bot_rgb = [
                sum(px[x, y][c] for x in range(w) for y in range(h * 3 // 4, h)) / float(w * (h - h * 3 // 4))
                for c in range(3)
            ]
            bot_shift = sum(abs(top_rgb[c] - bot_rgb[c]) for c in range(3)) / 3.0
            report["seam_mid_x_diff"] = round(seam_diff, 2)
            report["bottom_band_shift"] = round(bot_shift, 2)
            report["seam_warning"] = seam_diff > 28.0 or bot_shift > 35.0
    except ImportError:
        if check_seams:
            report["seam_warning"] = None
            report["seam_note"] = "Pillow not installed; skipped pixel seam analysis."
    return report


def run_sweep_plan(
    sess_p: PtpLinkSession,
    plan: dict[str, Any],
    *,
    out_dir: Path | None = None,
    state_file: Path | None = None,
    auto_menu: bool = True,
) -> dict[str, Any]:
    """Execute a declarative sweep plan over one persistent session with checkpoints and rollback."""
    steps = list(plan.get("steps") or [])
    baseline = sess_p.get_status()
    base_pid = baseline.get("pid")
    base_up = baseline.get("uptime_ms")
    base_hud = int(baseline.get("hud_mode", 0))
    base_mods: list[dict[str, Any]] = []
    try:
        r_m = sess_p.ui_cmd("mods", auto_menu=auto_menu, wait_s=1.0)
        if parse_cmd_reply(r_m)[0]:
            txt_m = sess_p.read_channel(PL_CH_MODS).decode("utf-8", errors="replace").strip()
            if txt_m:
                base_mods = list(json.loads(txt_m).get("mods", []))
    except Exception:
        base_mods = []
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    receipts: list[dict[str, Any]] = []
    aborted = False
    abort_reason = ""
    try:
        for idx, step in enumerate(steps):
            st_now = sess_p.get_status()
            if (base_pid is not None and st_now.get("pid") != base_pid) or (
                base_up is not None and st_now.get("uptime_ms") is not None and st_now["uptime_ms"] < base_up
            ):
                aborted = True
                abort_reason = "warm_reboot_detected"
                break
            base_up = st_now.get("uptime_ms", base_up)
            if state_file is not None:
                check_warm_reboot(st_now, state_file)
            label = str(step.get("label") or f"step_{idx:02d}")
            action = str(step.get("cmd") or step.get("action") or "")
            t0 = time.monotonic()
            rec: dict[str, Any] = {"index": idx, "label": label, "action": action, "ts_utc": utc_now_iso()}
            try:
                if action == "sleep":
                    time.sleep(float(step.get("seconds", 0.5)))
                    rec["ok"] = True
                elif action == "liveview":
                    jpg = sess_p.get_liveview_jpeg_retry(
                        wait_s=float(step.get("wait_s", 2.0)),
                        retry=int(step.get("retry", 2)),
                    )
                    rec["ok"] = jpg is not None
                    if jpg is not None and out_dir is not None:
                        p = out_dir / f"{idx:02d}_{label}.jpg"
                        atomic_write_bytes(p, jpg)
                        rec["saved"] = str(p)
                        rec["sha256"] = hashlib.sha256(jpg).hexdigest()
                elif action == "shot":
                    buf = sess_p.capture_shot_buf(wait_s=float(step.get("wait_s", 2.0)))
                    rec["ok"] = bool(buf)
                    rec["bytes"] = len(buf)
                elif action == "phys-peek":
                    pa = int(str(step["pa"]), 0)
                    ln = int(step.get("len", 4))
                    w = int(step.get("width", 4))
                    ok_p, lvl, rsn = check_phys_peek_policy(pa, ln, go_ahead=bool(step.get("go_ahead", False)))
                    if not ok_p:
                        raise PermissionError(f"policy_denied({lvl}): {rsn}")
                    blob = sess_p.phys_peek(pa, ln, width=w)
                    rec["ok"] = True
                    rec["hex"] = blob.hex()
                else:
                    res = _dispatch_session_line(sess_p, action, auto_menu=auto_menu, wait_s=float(step.get("wait_s", 1.5)))
                    rec.update(res)
            except Exception as exc:
                rec["ok"] = False
                rec["error"] = f"{type(exc).__name__}: {exc}"
            rec["elapsed_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
            receipts.append(rec)
            if out_dir is not None:
                write_receipt(out_dir / f"{idx:02d}_{label}.json", rec)
            if not rec.get("ok") and step.get("fail_fast"):
                aborted = True
                abort_reason = f"step_{idx}_failed"
                break
    finally:
        # Guaranteed rollback of HUD and baseline mod submenu/enabled states.
        try:
            sess_p.cmd([f"hud {['off', 'corner', 'full'][min(2, max(0, base_hud))]}"], wait_s=1.0)
        except Exception:
            pass
        for bm in base_mods:
            nm = str(bm.get("name", "")).strip()
            if not nm or nm == "Prism Link (Dev)":
                continue
            try:
                sess_p.ui_cmd(f"mod-{'on' if bm.get('on') else 'off'} {nm}", auto_menu=auto_menu, wait_s=1.0)
                for si, sv in enumerate(bm.get("subs", [])):
                    sess_p.ui_cmd(f"mod-set {nm} {si} {sv}", auto_menu=auto_menu, wait_s=1.0)
            except Exception:
                pass
    summary = {
        "ok": (not aborted) and all(r.get("ok") for r in receipts),
        "aborted": aborted,
        "abort_reason": abort_reason,
        "steps_run": len(receipts),
        "steps_total": len(steps),
        "receipts": receipts,
    }
    if out_dir is not None:
        write_receipt(out_dir / "sweep_summary.json", summary)
    return summary


def _dispatch_session_line(
    sess_p: PtpLinkSession,
    ln: str,
    *,
    auto_menu: bool = True,
    wait_s: float = 1.5,
) -> dict[str, Any]:
    """Execute one command line over a persistent ``PtpLinkSession`` with channel fetch."""
    t0 = time.monotonic()
    toks = ln.split()
    verb = toks[0] if toks else ""
    brief = verb == "status" and "--brief" in toks[1:]
    wire_ln = "status" if brief else ln
    data_out: Any = None
    try:
        if verb == "sleep":
            dur = float(toks[1]) if len(toks) > 1 else 0.5
            time.sleep(max(0.0, dur))
            ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"slept {dur:.3f}s"
        elif verb == "liveview":
            jpg = sess_p.get_liveview_jpeg_retry(wait_s=wait_s, retry=2)
            if jpg is None:
                ok_s, rc_s, hint_s, rep_s = False, "ERR_NO_FRAME", "No live-view JPEG frame returned.", "ERR no_frame"
            else:
                out_p = Path(toks[toks.index("--out") + 1]) if "--out" in toks and toks.index("--out") + 1 < len(toks) else None
                if out_p is not None:
                    atomic_write_bytes(out_p, jpg)
                ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"liveview {len(jpg)} B"
                data_out = {"bytes": len(jpg), "sha256": hashlib.sha256(jpg).hexdigest(), "saved": str(out_p) if out_p else None}
        elif verb == "props":
            ss = sess_p.sony_settings()
            snap = ss.refresh()
            ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"props {len(snap)}"
            data_out = snap
        elif verb == "prop-set":
            if len(toks) < 3:
                raise ValueError("prop-set requires <name> <value>")
            ss = sess_p.sony_settings()
            ss.apply(toks[1], int(toks[2], 0))
            ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"prop-set {toks[1]}={toks[2]}"
        elif verb == "push":
            if len(toks) < 2:
                raise ValueError("push requires <mod_path>")
            res_p = sess_p.push_mod(Path(toks[1]), auto_menu=auto_menu)
            ok_s, rc_s, hint_s = parse_cmd_reply(res_p)
            rep_s = res_p.strip()
        elif verb == "shot" and "--buf" in toks[1:]:
            buf = sess_p.capture_shot_buf(wait_s=wait_s)
            out_p = Path(toks[toks.index("--out") + 1]) if "--out" in toks and toks.index("--out") + 1 < len(toks) else None
            if out_p is not None:
                atomic_write_bytes(out_p, buf)
            ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"shot_buf {len(buf)} B"
            data_out = {"bytes": len(buf), "saved": str(out_p) if out_p else None}
        elif verb == "phys-peek":
            if len(toks) < 3:
                raise ValueError("phys-peek requires <pa_hex> <len> [width]")
            pa_s = int(toks[1], 0)
            ln_s = int(toks[2], 0)
            w_s = int(toks[3], 0) if len(toks) > 3 else 4
            ok_pol, lvl, rsn = check_phys_peek_policy(pa_s, ln_s, go_ahead=("--go-ahead" in toks))
            if not ok_pol:
                raise PermissionError(f"PHYS_PEEK_DENIED level={lvl}: {rsn}")
            blob = sess_p.phys_peek(pa_s, ln_s, width=w_s)
            ok_s, rc_s, hint_s, rep_s = True, "OK", None, f"phys_peek {len(blob)}"
            data_out = blob.hex()
        elif verb == "key":
            if len(toks) < 2:
                raise ValueError(f"key requires a button name ({', '.join(sorted(PTP_KEYS))})")
            rc_k = sess_p.press_key(toks[1], count=int(toks[2]) if len(toks) > 2 else 1)
            ok_s, rc_s, hint_s, rep_s = rc_k == PTP_RC_OK, _fmt_ptp_rc(rc_k), None, f"rc={_fmt_ptp_rc(rc_k)}"
        elif verb == "wheel":
            if len(toks) < 3:
                raise ValueError(f"wheel requires <wheel|dial> <steps> ({', '.join(sorted(PTP_WHEELS))})")
            rc_w = sess_p.turn_wheel(toks[1], int(toks[2]))
            ok_s, rc_s, hint_s, rep_s = rc_w == PTP_RC_OK, _fmt_ptp_rc(rc_w), None, f"rc={_fmt_ptp_rc(rc_w)}"
        else:
            if verb in _UI_VERBS:
                rep_s = sess_p.ui_cmd(wire_ln, auto_menu=auto_menu, wait_s=wait_s).strip()
            else:
                rep_s = sess_p.cmd([wire_ln], wait_s=wait_s).strip()
            ok_s, rc_s, hint_s = parse_cmd_reply(rep_s)
            if ok_s and verb in _CHAN_BY_CMD:
                if verb == "events" and (len(toks) < 2 or toks[1] != "flush"):
                    pass
                else:
                    chan, kind = _CHAN_BY_CMD[verb]
                    raw = sess_p.read_channel(chan)
                    if verb == "read" and "--out" in toks and toks.index("--out") + 1 < len(toks):
                        atomic_write_bytes(Path(toks[toks.index("--out") + 1]), raw)
                    if kind == "json":
                        txt = raw.decode("utf-8", errors="replace").strip()
                        parsed = json.loads(txt) if txt else None
                        data_out = _format_status_brief(parsed) if (brief and isinstance(parsed, dict)) else parsed
                    elif kind == "hex":
                        data_out = raw.hex()
                    else:
                        data_out = raw.decode("utf-8", errors="replace")
    except (ValueError, RuntimeError, PermissionError) as exc:
        ok_s, rc_s, hint_s, rep_s = False, type(exc).__name__, str(exc), f"ERR {exc}"
    ms_s = round((time.monotonic() - t0) * 1000.0, 2)
    rec: dict[str, Any] = {"cmd": ln, "ok": ok_s, "rc": rc_s, "reply": rep_s, "elapsed_ms": ms_s}
    if hint_s:
        rec["hint"] = hint_s
    if data_out is not None:
        rec["data"] = data_out
    return rec


class PtpLinkSession:
    """Persistent bidirectional PC Remote session using Sony PTP 0x9205/0x9207/0x9209 on 0xD2FE.

    Accepts an injectable ``wire`` (``PtpWireTransport``) for QEMU unix-socket or offline
    ``SimulatedPtpWire`` execution, or an already-open ``client`` object.
    """

    def __init__(
        self,
        pid: int | None = None,
        *,
        wire: PtpWireTransport | None = None,
        client: Any = None,
    ) -> None:
        self._closed = False
        if wire is not None:
            self.client = None
            if isinstance(wire, (SimulatedPtpWire, ResilientPtpWire)):
                self.wire: PtpWireTransport = wire
            else:
                self.wire = ResilientPtpWire(wire)
        elif client is not None:
            self.client = client
            self.wire = ResilientPtpWire(PmcaPtpWire(client))
        else:
            def _open_wire() -> PtpWireTransport:
                client = _ptp_open_with_reclaim(pid=pid)
                self.client = client
                return PmcaPtpWire(client)

            self.client = None
            self.wire = ResilientPtpWire(_open_wire)

    def __enter__(self) -> PtpLinkSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self, timeout_s: float = 2.0) -> None:
        if self._closed:
            return
        self._closed = True
        import threading

        def _safe_close() -> None:
            drain = getattr(self.wire, "drain_events", None)
            if callable(drain):
                try:
                    drain()
                except Exception:
                    pass
            try:
                self.wire.close()
            except Exception:
                pass
            if self.client is not None:
                _record_ptp_close_ts()

        t = threading.Thread(target=_safe_close, daemon=True)
        t.start()
        t.join(timeout=timeout_s)

    def _set_ctrl_u16(self, code: int, value: int) -> int:
        """Send a 2-byte Sony SetControlDeviceB (0x9207) UINT16 LE payload (E0820)."""
        return int(self.wire.send_write(0x9207, [code], struct.pack("<H", value & 0xFFFF)))

    def wait_liveview_ready(self, *, timeout_s: float = 4.0) -> bool:
        """Poll Sony 0xD221 (LiveViewStatus) until == 1 after SDIO_Connect."""
        from tools.research.sony_ptp_controls import parse_properties

        dl = time.monotonic() + max(0.1, float(timeout_s))
        while time.monotonic() < dl:
            rc, blob = self.wire.send_read(0x9209, [])
            if rc == PTP_RC_OK and blob:
                props = parse_properties(blob)
                if props.get(0xD221, {}).get("current") == 1:
                    return True
            time.sleep(0.10)
        return False

    def shoot_still(
        self,
        *,
        s1_hold_s: float = 0.35,
        s2_hold_s: float = 0.55,
        wait_lv_s: float = 4.0,
    ) -> dict[str, int]:
        """Fire a deterministic rising-edge Sony PC Remote S1/S2 shutter release.

        Pre-releases S2=1, S1=1 first because Sony ILCE-7C FW 2.03 leaves
        0xD2C1/0xD2C2 reporting 2 (DOWN) across sessions; jumping straight to
        2->2 produces no rising edge and leaves 0xD215 stuck at 0x0.
        """
        if wait_lv_s > 0:
            self.wait_liveview_ready(timeout_s=wait_lv_s)
        rc_pre_s2 = self._set_ctrl_u16(0xD2C2, 1)
        time.sleep(0.10)
        rc_pre_s1 = self._set_ctrl_u16(0xD2C1, 1)
        time.sleep(0.15)
        rc_s1_dn = self._set_ctrl_u16(0xD2C1, 2)
        time.sleep(max(0.10, float(s1_hold_s)))
        rc_s2_dn = self._set_ctrl_u16(0xD2C2, 2)
        time.sleep(max(0.15, float(s2_hold_s)))
        rc_s2_up = self._set_ctrl_u16(0xD2C2, 1)
        time.sleep(0.15)
        rc_s1_up = self._set_ctrl_u16(0xD2C1, 1)
        return {
            "pre_s2_up": rc_pre_s2,
            "pre_s1_up": rc_pre_s1,
            "s1_down": rc_s1_dn,
            "s2_down": rc_s2_dn,
            "s2_up": rc_s2_up,
            "s1_up": rc_s1_up,
        }

    def shoot_and_pull(
        self,
        out_path: Path | None = None,
        *,
        timeout_s: float = 6.0,
        s1_hold_s: float = 0.35,
        s2_hold_s: float = 0.55,
        max_attempts: int = 2,
    ) -> tuple[str, bytes]:
        """Fire S1/S2 cleanly, wait for 0xD215 & 0x8000, and pull 0xFFFFC001.

        Empirical ILCE-7C FW 2.03 finding (E2600045): the first S1->S2 pulse
        after a fresh SDIO_Connect wakes the camera's S1/S2 state machine without
        populating 0xD215; retrying a second pulse fires reliably (~2.3 s/shot).
        """
        from tools.research.sony_ptp_controls import parse_properties

        for _ in range(2):
            _, blob = self.wire.send_read(0x9209, [])
            props = parse_properties(blob) if blob else {}
            if not ((props.get(0xD215, {}).get("current") or 0) & 0x8000):
                break
            self.wire.send_read(0x1009, [0xFFFFC001])
            time.sleep(0.15)

        self.wait_liveview_ready(timeout_s=4.0)
        for attempt in range(max(1, int(max_attempts))):
            self.shoot_still(s1_hold_s=s1_hold_s, s2_hold_s=s2_hold_s, wait_lv_s=0.0)
            dl = time.monotonic() + (max(2.0, float(timeout_s)) if attempt == max_attempts - 1 else 2.5)
            while time.monotonic() < dl:
                _, blob = self.wire.send_read(0x9209, [])
                props = parse_properties(blob) if blob else {}
                if (props.get(0xD215, {}).get("current") or 0) & 0x8000:
                    _, info = self.wire.send_read(0x1008, [0xFFFFC001])
                    nlen = info[52] if len(info) > 53 else 0
                    name = info[53 : 53 + nlen * 2].decode("utf-16-le", "ignore").rstrip("\x00")
                    rc_o, data = self.wire.send_read(0x1009, [0xFFFFC001])
                    if rc_o == PTP_RC_OK and data:
                        if out_path is not None:
                            out_path.write_bytes(data)
                        return name, data
                time.sleep(0.12)
        raise TimeoutError("Timed out waiting for Sony PC Remote 0xD215 / 0xFFFFC001")

    def _set_prop_u8(self, code: int, value: int) -> int:
        payload = struct.pack("<H", value & 0xFFFF)
        return int(self.wire.send_write(0x9207, [code], payload))

    def _write_d2fe(self, payload: bytes) -> int:
        return int(self.wire.send_write(0x9205, [PTP_OP_CODE], payload))

    def _read_d2fe(self) -> bytes:
        rc, data = self.wire.send_read(0x9209, [])
        if int(rc) != PTP_RC_OK:
            raise RuntimeError(f"PTP 0x9209 rc={_fmt_ptp_rc(int(rc))}")
        return bytes(data or b"")

    def sony_settings(self):
        """Return a ``SonySettings`` helper bound to this session's PTP wire."""
        from tools.research.sony_ptp_controls import SonySettings

        return SonySettings(_WireDriverAdapter(self.wire))

    def get_channel_size(self, chan: int) -> int:
        """Probe channel byte length via ``PLS0`` seek to ``0x7FFFFFFF`` (auto-disarms)."""
        rc = self._write_d2fe(encode_ptp_seek(chan, 0x7FFFFFFF))
        if rc != PTP_RC_OK:
            raise RuntimeError(f"PTP seek-size chan={chan} rc={_fmt_ptp_rc(rc)}")
        tot, _off, _chunk = parse_ptp_read_packet(self._read_d2fe())
        return int(tot)

    def get_object(self, handle: int) -> tuple[int, bytes]:
        return self.wire.send_read(PTP_OC_GET_OBJECT, [handle])

    def get_liveview_jpeg(self) -> bytes | None:
        from tools.research.ptp_liveview_client import parse_jpeg

        rc, data = self.get_object(SONY_HANDLE_LIVEVIEW)
        if int(rc) != PTP_RC_OK or not data:
            return None
        parsed = parse_jpeg(data)
        if parsed is None:
            return None
        return parsed[3]

    def list_still_objects(self) -> list[tuple[int, str, int]]:
        rc_s, s_data = self.wire.send_read(PTP_OC_GET_STORAGE_IDS, [])
        if int(rc_s) != PTP_RC_OK or len(s_data) < 4:
            return []
        scnt = struct.unpack_from("<I", s_data, 0)[0]
        if scnt == 0 or len(s_data) < 4 + 4 * scnt:
            return []
        sids = list(struct.unpack_from("<" + "I" * scnt, s_data, 4))
        out: list[tuple[int, str, int]] = []
        for sid in sids:
            rc_h, h_data = self.wire.send_read(PTP_OC_GET_OBJECT_HANDLES, [sid, 0, 0])
            if int(rc_h) != PTP_RC_OK or len(h_data) < 4:
                continue
            hcnt = struct.unpack_from("<I", h_data, 0)[0]
            if len(h_data) < 4 + 4 * hcnt:
                continue
            for handle in struct.unpack_from("<" + "I" * hcnt, h_data, 4):
                rc_i, i_data = self.wire.send_read(PTP_OC_GET_OBJECT_INFO, [handle])
                if int(rc_i) != PTP_RC_OK or len(i_data) < 53:
                    continue
                sz = struct.unpack_from("<I", i_data, 8)[0]
                nchars = i_data[52]
                raw_name = i_data[53 : 53 + nchars * 2]
                name = raw_name.decode("utf-16-le", errors="replace").rstrip("\x00")
                out.append((handle, name, sz))
        return out

    def read_channel(self, chan: int, *, offset: int = 0, max_bytes: int = 2 * 1024 * 1024) -> bytes:
        rc = self._write_d2fe(encode_ptp_seek(chan, offset))
        if rc != 0x2001:
            raise RuntimeError(f"PTP seek chan={chan} off={offset} rc={_fmt_ptp_rc(rc)}")
        out = bytearray()
        total_len: int | None = None
        completed = False
        try:
            while len(out) < max_bytes:
                pkt = self._read_d2fe()
                tot, off, chunk = parse_ptp_read_packet(pkt)
                total_len = tot
                if off == offset and len(out) > 0:
                    out.clear()
                out.extend(chunk)
                if not chunk or (total_len is not None and offset + len(out) >= total_len):
                    completed = True
                    break
        finally:
            if not completed:
                try:
                    self._write_d2fe(encode_ptp_seek(0xFFFFFFFF, 0))
                except Exception:
                    pass
        return bytes(out)

    def press_key(self, name: str, *, count: int = 1, delay_s: float = 0.15) -> int:
        """Send one or more virtual keypad button presses (`0xD2F1..0xD2FB`)."""
        key_l = name.lower()
        if key_l not in PTP_KEYS:
            raise ValueError(f"Unknown key {name!r}; expected one of {sorted(PTP_KEYS)}")
        code = PTP_KEYS[key_l]
        last_rc = PTP_RC_OK
        for i in range(max(1, count)):
            last_rc = self._set_prop_u8(code, 1)
            if last_rc != PTP_RC_OK:
                return last_rc
            if i + 1 < count and delay_s > 0:
                time.sleep(delay_s)
        return last_rc

    def turn_wheel(self, which: str, steps: int) -> int:
        """Turn control wheel/dial (`0xD2FC`/`0xD2FD`) by signed byte detents (-128..127)."""
        w_l = which.lower()
        if w_l not in PTP_WHEELS:
            raise ValueError(f"Unknown dial {which!r}; expected one of {sorted(PTP_WHEELS)}")
        if not (-128 <= steps <= 127):
            raise ValueError(f"Wheel steps {steps} out of signed-byte range (-128..127)")
        return self._set_prop_u8(PTP_WHEELS[w_l], steps & 0xFF)

    def get_status(self) -> dict[str, Any]:
        """Refresh and parse ``status.json``."""
        res = self.cmd(["status"], wait_s=1.0)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"status failed ({rc}): {hint or res.strip()}")
        raw = self.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
        if not raw:
            raise RuntimeError("status.json is empty")
        return json.loads(raw)

    def get_maps(self) -> str:
        """Refresh and return ``/proc/self/maps`` text."""
        res = self.cmd(["maps"], wait_s=1.5)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"maps failed ({rc}): {hint or res.strip()}")
        return self.read_channel(PL_CH_MAPS).decode("utf-8", errors="replace")

    def peek(self, va: int, length: int) -> bytes:
        """Read virtual memory bytes from ``im.elf`` with strict reply verification."""
        res = self.cmd([f"peek {va:#x} {length}"], wait_s=1.0)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"peek failed ({rc}): {hint or res.strip()}")
        return self.read_channel(PL_CH_PEEK)

    def read_file(self, path: str, offset: int = 0, length: int = 65536) -> bytes:
        """Read an allowlisted remote file into memory with strict reply verification."""
        res = self.cmd([f"read {path} {offset} {length}"], wait_s=1.0)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"read failed ({rc}): {hint or res.strip()}")
        return self.read_channel(PL_CH_READ)

    def read_file_chunked(
        self,
        path: str,
        *,
        offset: int = 0,
        max_bytes: int | None = None,
        chunk_size: int = 65536,
    ) -> tuple[bytes, int]:
        """Read an allowlisted file across multiple 64 KiB chunks using ``read <got>/<total>``."""
        buf = bytearray()
        cur = max(0, offset)
        total = cur
        while True:
            want = chunk_size
            if max_bytes is not None:
                rem = max_bytes - len(buf)
                if rem <= 0:
                    break
                want = min(want, rem)
            res = self.cmd([f"read {path} {cur} {want}"], wait_s=1.5)
            ok, rc, hint = parse_cmd_reply(res)
            if not ok:
                raise RuntimeError(f"read failed ({rc}): {hint or res.strip()}")
            chunk = self.read_channel(PL_CH_READ)
            gt = _parse_read_got_total(res)
            if gt is not None:
                _got, total = gt
            else:
                total = cur + len(chunk)
            if not chunk:
                break
            buf.extend(chunk)
            cur += len(chunk)
            if cur >= total or len(chunk) < want:
                break
        return bytes(buf), total

    def phys_peek(self, pa: int, length: int, *, width: int = 4) -> bytes:
        """E0647-safe PC-Remote-native physical read (single 4 KiB page, <=256 B)."""
        res = self.cmd([f"phys-peek {pa:#x} {length} {width}"], wait_s=2.0)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"phys-peek failed ({rc}): {hint or res.strip()}")
        return self.read_channel(PL_CH_READ)

    def truncate_log(self, path: str) -> str:
        """Truncate an allowlisted flat ``/tmp_bt/{mods,prism}/*.log`` file."""
        res = self.cmd([f"truncate {path}"], wait_s=1.0)
        ok, rc, hint = parse_cmd_reply(res)
        if not ok:
            raise RuntimeError(f"truncate failed ({rc}): {hint or res.strip()}")
        return res

    def get_liveview_jpeg_retry(self, *, wait_s: float = 0.0, retry: int = 0) -> bytes | None:
        """Fetch a live-view JPEG with optional backoff retries after mode/mod transitions."""
        attempts = max(1, int(retry) + 1)
        deadline = time.monotonic() + max(0.0, float(wait_s))
        for i in range(attempts):
            jpg = self.get_liveview_jpeg()
            if jpg is not None:
                return jpg
            if i + 1 < attempts and (wait_s <= 0.0 or time.monotonic() < deadline):
                time.sleep(min(0.4, max(0.1, wait_s / max(1, attempts))))
        return None

    def cmd(self, lines: list[str], *, wait_s: float = 2.0) -> str:
        seq = _next_seq()
        rc = self._write_d2fe(encode_ptp_cmd_write(lines, seq=seq))
        if rc != 0x2001:
            raise RuntimeError(f"PTP cmd write rc={_fmt_ptp_rc(rc)}")
        deadline = time.monotonic() + wait_s
        last = ""
        prefix = f"{seq} "
        while True:
            time.sleep(0.06)
            try:
                last = self.read_channel(PL_CH_RESULTS).decode("utf-8", errors="replace")
            except Exception:
                last = ""
            if last.startswith(prefix):
                return last
            if time.monotonic() >= deadline:
                if not last.strip():
                    return f"{seq} ERR_TIMEOUT no_reply"
                return f"{seq} ERR_STALE_SEQ got={last.strip().splitlines()[0]}"

    def pulse_menu(self, hold_s: float = 0.85) -> None:
        self._set_prop_u8(PTP_MENU_CODE, 1)
        time.sleep(hold_s)
        self._set_prop_u8(PTP_MENU_CODE, 1)
        time.sleep(0.35)

    def _find_filmsim_mod_idx(self) -> int | None:
        """Return the loaded mod index of Film Simulations if currently ON, else None."""
        try:
            rep = self.ui_cmd("mods", auto_menu=False, wait_s=1.0, silent_wait_s=0.6)
            if not parse_cmd_reply(rep)[0]:
                return None
            mods_obj = json.loads(self.read_channel(PL_CH_MODS).decode("utf-8", errors="replace"))
            for m in mods_obj.get("mods") or []:
                name = str(m.get("name", "")).lower()
                if "film sim" in name and m.get("on"):
                    return int(m["idx"])
        except Exception:
            return None
        return None

    def menu_goto(
        self,
        tab: str | int,
        page: int,
        *,
        row: int | None = None,
        delay_s: float = 0.30,
        max_steps: int = 24,
    ) -> dict[str, Any]:
        """Deterministically home Sony's menu via `shot --buf` and navigate to `(tab, page, row)`."""
        if isinstance(tab, int):
            target_tab = tab
        else:
            t_low = tab.strip().lower()
            if t_low not in SONY_MENU_TABS:
                raise ValueError(f"unknown menu tab {tab!r}; expected one of {SONY_MENU_TABS}")
            target_tab = SONY_MENU_TABS.index(t_low)
        if page < 1:
            raise ValueError("page must be >= 1")
        if row is not None and not (0 <= row <= 5):
            raise ValueError("row must be in 0..5")

        def _snap_state() -> dict[str, Any]:
            st_cur = self.get_status()
            blob = self.capture_shot_buf(wait_s=2.0)
            return detect_sony_menu_state(blob, on_mods_tab=int(st_cur.get("on_mods_tab", 0)))

        state = _snap_state()
        if not state["in_menu"]:
            self.press_key("menu")
            time.sleep(0.65)
            state = _snap_state()
            if not state["in_menu"]:
                raise RuntimeError("failed to open Sony MENU (ensure Film Simulations is OFF or dial allows MENU)")

        for _ in range(max_steps):
            if not state["in_menu"]:
                self.press_key("menu")
                time.sleep(0.65)
                state = _snap_state()
                continue
            cur_tab = state["tab"]
            cur_page = state["page"]
            cur_row = state["row"]
            if cur_tab != target_tab:
                fwd = (target_tab - (cur_tab or 0)) % len(SONY_MENU_TABS)
                direction = "right" if fwd <= 3 else "left"
                self.press_key(direction)
                time.sleep(delay_s)
                state = _snap_state()
                continue
            if cur_page is not None and cur_page != page:
                direction = "right" if cur_page < page else "left"
                self.press_key(direction)
                time.sleep(delay_s)
                state = _snap_state()
                continue
            if row is None or cur_row == row:
                return state
            if cur_row is None:
                self.press_key("down")
            else:
                self.press_key("down" if cur_row < row else "up")
            time.sleep(delay_s)
            state = _snap_state()

        raise RuntimeError(
            f"menu_goto({SONY_MENU_TABS[target_tab]}, page={page}, row={row}) did not converge; last={state}"
        )

    def ui_cmd(self, line: str, *, auto_menu: bool = True, wait_s: float = 1.0, silent_wait_s: float = 0.6) -> str:
        """Send a UI-thread command, waiting briefly for silent ui_dispatch drain before Menu fallback."""
        res = self.cmd([line], wait_s=wait_s)
        if "queued_ui" not in res:
            return res
        seq_tok = res.strip().split()[0] if res.strip() else ""
        seq_prefix = f"{seq_tok} " if seq_tok.isdigit() else ""
        deadline = time.monotonic() + silent_wait_s
        while time.monotonic() < deadline:
            time.sleep(0.06)
            try:
                cur = self.read_channel(PL_CH_RESULTS).decode("utf-8", errors="replace")
            except Exception:
                cur = ""
            if cur and (not seq_prefix or cur.startswith(seq_prefix)) and "queued_ui" not in cur:
                return cur
        if not auto_menu:
            return f"{seq_tok} ERR_UI_QUEUED {line}" if seq_prefix else res
        self.pulse_menu()
        deadline = time.monotonic() + 1.5
        cur = res
        while time.monotonic() < deadline:
            try:
                cur = self.read_channel(PL_CH_RESULTS).decode("utf-8", errors="replace")
            except Exception:
                cur = ""
            if cur and (not seq_prefix or cur.startswith(seq_prefix)) and "queued_ui" not in cur:
                return cur
            time.sleep(0.1)
        if "queued_ui" in cur:
            return f"{seq_tok} ERR_UI_QUEUED {line}" if seq_prefix else cur
        return cur

    def upload_named_file(
        self,
        name: str,
        raw: bytes,
        *,
        is_uxc: bool = False,
        chunk_sz: int = 1536,
    ) -> None:
        if len(raw) > _PLU0_MAX_BYTES:
            raise ValueError(
                f"PLU0 payload {name!r} is {len(raw)} B, exceeding on-camera {_PLU0_MAX_BYTES} B limit"
            )
        total = len(raw)
        off = 0
        while off < total or (off == 0 and total == 0):
            chunk = bytes(raw[off : off + chunk_sz])
            final = (off + len(chunk)) >= total
            rc = self._write_d2fe(
                encode_ptp_upload_chunk(name, off, chunk, final=final, is_uxc=is_uxc)
            )
            if rc != PTP_RC_OK:
                raise RuntimeError(
                    f"PTP upload {name} failed at offset {off}/{total} (rc={_fmt_ptp_rc(rc)}); "
                    "re-run upload to overwrite the staged .tmp file from offset 0."
                )
            off += len(chunk)
            if total == 0:
                break

    def capture_shot_buf(self, *, wait_s: float = 2.0) -> bytes:
        """Trigger zero-tmpfs ``shot buf``, poll ``status.json['shot_ready']``, and return PLSH bytes."""
        r_shot = self.cmd(["shot buf"], wait_s=wait_s)
        ok, rc, hint = parse_cmd_reply(r_shot)
        if not ok:
            raise RuntimeError(f"shot buf failed ({rc}): {hint or r_shot.strip()}")
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            raw_st = self.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
            if raw_st:
                st = json.loads(raw_st)
                if st.get("shot_ready"):
                    data = self.read_channel(PL_CH_SHOT_BUF)
                    if data:
                        return data
            time.sleep(0.08)
        raise RuntimeError(f"Timed out after {wait_s:.1f}s waiting for shot_ready / PL_CH_SHOT_BUF")

    def push_mod(
        self,
        mod_path: Path,
        *,
        auto_on: bool = True,
        auto_menu: bool = True,
        chunk_sz: int = 1536,
        verify_readback: bool = True,
        strict_align8: bool = False,
        target: str | None = None,
        resolve_deps: bool = True,
        allow_old_core: bool = False,
        core_bytes: bytes | None = None,
        if_changed: bool = False,
        unload_first: bool = False,
        no_reload: bool = False,
    ) -> str:
        check_mod_preflight(mod_path, strict_align8=strict_align8)
        if resolve_deps:
            all_paths, _auto_deps = resolve_mod_dependencies([mod_path], target_id=target, deps_first=True)
        else:
            all_paths = [mod_path]
        live_bus_caps: int | None = None
        last_res = ""
        for p in all_paths:
            if core_bytes is not None:
                check_core_gate(p, core_bytes, target=target or "a7c_203", allow_old_core=allow_old_core)
            elif not allow_old_core:
                reqs = mod_requirements(p)
                if reqs.get("bus"):
                    if live_bus_caps is None:
                        self.cmd(["status"], wait_s=1.0)
                        raw_st = self.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
                        if raw_st:
                            st_obj = json.loads(raw_st)
                            live_bus_caps = int(st_obj.get("bus_caps", 0))
                            check_tmp_free_kb(st_obj.get("tmp_free_kb"), p.stat().st_size)
                    if live_bus_caps == 0:
                        raise RuntimeError(
                            f"{p.name} requires BUS1 support, but live status reports bus_caps=0 "
                            "(pass --allow-old-core to override or --core <path> to check locally)"
                        )
            mod_bytes, _info = prepare_mod_bytes(p, auto_on=auto_on, strict_align8=strict_align8)
            want_sha = hashlib.sha256(mod_bytes).hexdigest()
            if if_changed:
                try:
                    existing, _tot = self.read_file_chunked(f"/tmp_bt/mods/{p.name}", max_bytes=_PLU0_MAX_BYTES)
                    if existing and hashlib.sha256(existing).hexdigest() == want_sha:
                        last_res = f"0 OK unchanged {p.name}"
                        continue
                except Exception:
                    pass
            if unload_first:
                try:
                    self.ui_cmd(f"mod-off {p.name}", auto_menu=auto_menu, wait_s=1.0)
                except Exception:
                    pass
            self.upload_named_file(p.name, mod_bytes, is_uxc=False, chunk_sz=chunk_sz)
            if verify_readback:
                r_res = self.cmd([f"read /tmp_bt/mods/{p.name} 0 {_PLU0_MAX_BYTES}"], wait_s=1.0)
                if not parse_cmd_reply(r_res)[0]:
                    raise RuntimeError(f"PLU0 readback command failed for {p.name}: {r_res.strip()!r}")
                rb = self.read_channel(PL_CH_READ)
                if not rb or hashlib.sha256(rb).hexdigest() != want_sha:
                    got = hashlib.sha256(rb).hexdigest()[:12] if rb else "empty"
                    raise RuntimeError(
                        f"PLU0 readback SHA-256 mismatch for {p.name} (got {got}, want {want_sha[:12]}); "
                        f"re-run `prism_link push {p}` (or remove /tmp_bt/mods/{p.name} over Senser) before reloading."
                    )
            if no_reload:
                last_res = f"0 OK uploaded_no_reload {p.name}"
                continue
            # Snapshot pre-reload result so unchanged stale reload.result isn't mistaken for a fresh pass.
            pre_rr = ""
            try:
                pre_cmd = self.cmd(["read /tmp_bt/mlv2/reload.result 0 512"], wait_s=0.5)
                if parse_cmd_reply(pre_cmd)[0]:
                    pre_rr = self.read_channel(PL_CH_READ).decode("utf-8", errors="replace").strip()
            except Exception:
                pre_rr = ""
            last_res = self.ui_cmd(f"reload {p.name}", auto_menu=auto_menu, wait_s=1.5, silent_wait_s=0.8)
            ok_rl, rc_rl, hint_rl = parse_cmd_reply(last_res)
            if not ok_rl:
                raise RuntimeError(f"reload command failed for {p.name} ({rc_rl}): {hint_rl or last_res.strip()}")
            deadline = time.monotonic() + 3.0
            confirmed = False
            saw_stale = False
            while time.monotonic() < deadline:
                rr_cmd = self.cmd(["read /tmp_bt/mlv2/reload.result 0 512"], wait_s=0.6)
                if parse_cmd_reply(rr_cmd)[0]:
                    rr_txt = self.read_channel(PL_CH_READ).decode("utf-8", errors="replace").strip()
                    if rr_txt and rr_txt == pre_rr:
                        saw_stale = True
                    elif rr_txt:
                        if "reload_err" in rr_txt:
                            raise RuntimeError(f"On-camera reload failed for {p.name}: {rr_txt}")
                        if "reload_ok" in rr_txt:
                            last_res = f"{last_res.strip()} ({rr_txt})"
                            confirmed = True
                            break
                time.sleep(0.15)
            if not confirmed:
                # Newly staged mods trigger scan_mods() + AUTO_ON without writing reload.result;
                # verify whether the mod is now present in live mods.json before failing.
                want_mod_name = ""
                try:
                    from src.a6400.mod_manager.smod import parse_smod

                    want_mod_name = str(parse_smod(p.read_bytes()).name or "").strip()
                except Exception:
                    want_mod_name = ""
                if want_mod_name:
                    try:
                        r_mc = self.ui_cmd("mods", auto_menu=auto_menu)
                        if parse_cmd_reply(r_mc)[0]:
                            time.sleep(0.25)
                            mj = json.loads(self.read_channel(PL_CH_MODS).decode("utf-8", errors="replace"))
                            if any(str(m.get("name", "")).strip() == want_mod_name for m in mj.get("mods", [])):
                                last_res = f"{last_res.strip()} (loaded:{want_mod_name})"
                                confirmed = True
                    except Exception:
                        pass
            if not confirmed:
                detail = f"unchanged ({pre_rr!r})" if saw_stale else "missing/unwritten"
                raise RuntimeError(
                    f"Timed out waiting for fresh /tmp_bt/mlv2/reload.result for {p.name}: {detail}"
                )
        return last_res


def _noop_ctx():
    from contextlib import nullcontext

    return nullcontext()


def _cmd_selftest_unicorn() -> int:
    import subprocess

    proc = subprocess.run(
        [sys.executable, str(ROOT / "mods" / "prism_link" / "test_prism_link_unicorn.py"), "-v"],
        cwd=str(ROOT),
    )
    return proc.returncode


def _run_ptp_watch_loop(
    args: Any,
    *,
    ptp_pid: int | None,
    auto_menu: bool,
    core_bytes_p: bytes | None,
) -> int:
    """Single canonical watch loop for PC Remote / QEMU push --watch."""
    import subprocess
    from tools.native_camera.mlv2.flash_ram_fast import snapshot_paths

    mod_abs = args.mod_path.resolve()
    out_dir = mod_abs.parent
    src_dir = (args.watch_src or out_dir).resolve()
    build_dir = src_dir if (src_dir / "targets.json").is_file() else out_dir
    watch_paths = _collect_watch_paths(mod_abs, src_dir, build_dir)
    eff_target = args.watch_target or infer_target_for_usb_pid(ptp_pid)
    last_snap: dict[str, tuple[int, int]] = {}
    cycle = 0
    had_failure = False
    while True:
        cur_snap = snapshot_paths(watch_paths)
        if cycle == 0 or cur_snap != last_snap:
            if cycle > 0:
                time.sleep(min(max(0.2, args.watch_interval), 0.5))
                cur_snap = snapshot_paths(watch_paths)
            cycle += 1
            cycle_ok = False
            cycle_res = ""
            timings: dict[str, float] = {}
            try:
                if not args.no_build and (build_dir / "targets.json").is_file():
                    _check_watch_mod_file_match(build_dir, mod_abs)
                    try:
                        rel_build = build_dir.relative_to(ROOT.resolve()).as_posix()
                        rel_out = out_dir.relative_to(ROOT.resolve()).as_posix()
                        build_arg, out_arg = rel_build, rel_out
                    except ValueError:
                        if sys.platform == "win32":
                            raise RuntimeError(
                                "--watch on Windows rebuilds via WSL and needs mod paths inside the repository"
                            ) from None
                        build_arg, out_arg = str(build_dir), str(out_dir)
                    bcmd = [
                        sys.executable, "-m", "tools.build_mod",
                        build_arg, "--out", out_arg,
                    ]
                    if eff_target:
                        bcmd.extend(["--target", eff_target])
                    if args.watch_skip_tests:
                        bcmd.append("--skip-tests")
                    try:
                        proc = subprocess.run(bcmd, cwd=str(ROOT), check=False)
                        if proc.returncode != 0:
                            raise RuntimeError(f"build_mod exited {proc.returncode}")
                    finally:
                        _clean_watch_intermediates(out_dir)
                cycle_lock = _host_lock() if args.qemu_socket is None else _noop_ctx()
                with cycle_lock:
                    w_obj = QemuSocketPtpWire.from_socket(args.qemu_socket) if args.qemu_socket is not None else None
                    sess_w = PtpLinkSession(pid=ptp_pid, wire=w_obj) if w_obj is not None else PtpLinkSession(pid=ptp_pid)
                    try:
                        with timed_step(timings, f"watch_push_{cycle}"):
                            cycle_res = sess_w.push_mod(
                                mod_abs,
                                auto_on=not args.no_auto_on,
                                auto_menu=auto_menu,
                                strict_align8=args.strict_align8,
                                target=eff_target,
                                allow_old_core=args.allow_old_core,
                                core_bytes=core_bytes_p,
                            )
                        cycle_ok, rc_c, hint_c = parse_cmd_reply(cycle_res)
                        if not cycle_ok:
                            tail_txt = ""
                            try:
                                raw_l = sess_w.read_channel(PL_CH_LOADER_LOG)
                                tail_txt = _filter_text_lines(raw_l.decode("utf-8", errors="replace"), tail=10)
                            except Exception:
                                pass
                            msg = f"[{cycle}] WATCH_ERR ({rc_c}): {hint_c or cycle_res.strip()}"
                            print(msg, file=sys.stderr)
                            if tail_txt:
                                print(tail_txt, file=sys.stderr)
                        else:
                            print(f"[{cycle}] {cycle_res.strip()} ({timings.get(f'watch_push_{cycle}', 0.0)} ms)")
                            if args.shot_out is not None:
                                save_shot_output(sess_w.capture_shot_buf(wait_s=2.0), args.shot_out)
                    except Exception:
                        try:
                            raw_l = sess_w.read_channel(PL_CH_LOADER_LOG)
                            tail_txt = _filter_text_lines(raw_l.decode("utf-8", errors="replace"), tail=10)
                            if tail_txt:
                                print(tail_txt, file=sys.stderr)
                        except Exception:
                            pass
                        raise
                    finally:
                        sess_w.close()
            except Exception as exc:
                cycle_ok = False
                cycle_res = f"ERR {exc}"
                print(f"[{cycle}] WATCH_ERR: {exc}", file=sys.stderr)
            if not cycle_ok:
                had_failure = True
            if args.receipt is not None:
                rec_path = (
                    args.receipt
                    if args.watch_cycles == 1
                    else args.receipt.with_name(f"{args.receipt.stem}-cycle{cycle}{args.receipt.suffix}")
                )
                write_receipt(
                    rec_path,
                    {
                        "ts_utc": utc_now_iso(),
                        "transport": "qemu" if args.qemu_socket is not None else "ptp",
                        "cycle": cycle,
                        "ok": cycle_ok,
                        "mod": str(mod_abs),
                        "target": eff_target,
                        "result": cycle_res.strip(),
                        "elapsed_ms": timings.get(f"watch_push_{cycle}", 0.0),
                    },
                )
            watch_paths = _collect_watch_paths(mod_abs, src_dir, build_dir)
            last_snap = snapshot_paths(watch_paths)
            if args.watch_cycles and cycle >= args.watch_cycles:
                return 1 if had_failure else 0
        time.sleep(max(0.2, args.watch_interval))


def main(argv: list[str] | None = None) -> int:
    global_parent = argparse.ArgumentParser(add_help=False)
    global_parent.add_argument("--msc-pid", type=lambda x: int(x, 0), default=argparse.SUPPRESS, help="USB MSC PID for Senser")
    global_parent.add_argument("--ptp", action="store_true", default=argparse.SUPPRESS, help="Use PC Remote PTP 0x9203/0x9205/0x9207/0x9209")
    global_parent.add_argument("--ptp-pid", type=lambda x: int(x, 0), default=argparse.SUPPRESS, help="USB PC Remote PID")
    global_parent.add_argument("--qemu-socket", type=Path, default=argparse.SUPPRESS, help="QEMU DWC3 AF_UNIX socket for PC Remote PTP parity")
    global_parent.add_argument("--no-auto-menu", action="store_true", default=argparse.SUPPRESS, help="Do not auto-pulse MENU (0xD2F1) for UI commands over PTP")
    global_parent.add_argument("--no-auto-usb-switch", action="store_true", default=argparse.SUPPRESS, help="Disable automatic USB mode switching (PC Remote <-> MSC)")
    global_parent.add_argument("--allow-usb-switch", action="store_true", default=argparse.SUPPRESS, help="Explicitly permit switching PC Remote <-> MSC when required (e.g. phys-peek)")
    global_parent.add_argument("--no-driver-swap", action="store_true", default=argparse.SUPPRESS, help="Disable Windows USBSTOR->WinUSB swap for Senser operations")
    global_parent.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit pure structured JSON on stdout")
    global_parent.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS, help="Suppress non-essential status lines on stderr")
    global_parent.add_argument("--reset-state", action="store_true", default=argparse.SUPPRESS, help="Clear saved warm-reboot tracker state before running")
    global_parent.add_argument("--state-file", type=Path, default=argparse.SUPPRESS, help="Warm-reboot state file path")
    global_parent.add_argument("--dbg-host", default=argparse.SUPPRESS, help="Camera IP for TCP debugd transport")
    global_parent.add_argument("--dbg-port", type=int, default=argparse.SUPPRESS, help="TCP port for debugd transport (default: 4640)")
    global_parent.add_argument("--dbg-socket", default=argparse.SUPPRESS, help="QEMU unix socket path for debugd transport")

    _GLOBAL_DEFAULTS: dict[str, Any] = {
        "msc_pid": None,
        "ptp": False,
        "ptp_pid": None,
        "qemu_socket": None,
        "no_auto_menu": False,
        "no_auto_usb_switch": False,
        "allow_usb_switch": False,
        "no_driver_swap": False,
        "json": False,
        "quiet": False,
        "reset_state": False,
        "state_file": DEFAULT_STATE_FILE,
        "dbg_host": None,
        "dbg_port": 4640,
        "dbg_socket": None,
    }
    ap = argparse.ArgumentParser(description="Host CLI for Prism Link (Dev)", parents=[global_parent])
    sub = ap.add_subparsers(dest="command", required=True)

    def _add_sub(name: str, **kw: Any):
        return sub.add_parser(name, parents=[global_parent], **kw)

    p_doc = _add_sub("doctor", help="Combined status, preflight, USB mode, and warm-reboot check")
    p_doc.add_argument("--full", action="store_true", help="Include all 43 status.json fields")
    p_status = _add_sub("status", help="Read PrismLink status.json and check for warm reboots")
    p_status.add_argument("--brief", action="store_true", help="Show compact 13-field health summary")
    p_cmd = _add_sub("cmd", help="Send a raw text command to /tmp_bt/prism/cmd")
    p_cmd.add_argument("text", nargs="+")
    _add_sub("mods", help="List loaded mods via mods.json")
    p_en = _add_sub("enable", help="Enable a loaded mod by name or index")
    p_en.add_argument("mod")
    p_dis = _add_sub("disable", help="Disable a loaded mod by name or index")
    p_dis.add_argument("mod")
    p_set = _add_sub("set", help="Set a mod submenu item value")
    p_set.add_argument("mod")
    p_set.add_argument("sub_idx", type=int)
    p_set.add_argument("val", type=int)
    p_key = _add_sub("key", help="Press a virtual camera button over PTP 0x9207 (0xD2F1..0xD2FB)")
    p_key.add_argument("name", choices=sorted(PTP_KEYS))
    p_key.add_argument("--count", type=int, default=1)
    p_key.add_argument("--delay", type=float, default=0.15)
    p_kseq = _add_sub("key-seq", help="Press a sequence of virtual camera keys in one PTP session (e.g. 'menu,right:2,down,enter')")
    p_kseq.add_argument("spec", help="Comma/space-separated tokens: <key>, <key>:<count>, or wait:<seconds>")
    p_kseq.add_argument("--delay", type=float, default=0.25, help="Delay between keypresses in seconds (default: 0.25)")
    p_kseq.add_argument("--shot-after", type=Path, default=None, help="Capture OSD shot (--buf) to this path after the sequence")
    p_mg = _add_sub("menu-goto", help="Deterministically home Sony MENU via shot --buf and navigate to <tab> <page> [--row N]")
    p_mg.add_argument("tab", choices=SONY_MENU_TABS, help="Target top-level menu tab")
    p_mg.add_argument("page", type=int, help="1-indexed page number within the tab (e.g. 2 for Setup2)")
    p_mg.add_argument("--row", type=int, default=None, help="0-indexed row to highlight (0..5)")
    p_mg.add_argument("--enter", action="store_true", help="Press Enter once the target row is verified")
    p_mg.add_argument("--delay", type=float, default=0.30, help="Delay between navigation steps in seconds")
    p_mg.add_argument("--keep-filmsim", action="store_true", help="Do not temporarily disable Film Simulations before opening MENU")
    p_mg.add_argument("--shot-after", type=Path, default=None, help="Save final OSD screenshot to this path")
    p_np = _add_sub("ntsc-pal-swap", help="Touchlessly home to Setup2 -> NTSC/PAL Selector, confirm reboot, and wait for reconnect")
    p_np.add_argument("--no-wait-reboot", action="store_true", help="Return immediately after confirming reboot without waiting for USB reconnect")
    p_np.add_argument("--require-prism", action="store_true", help="Fail if Prism Link does not answer status after USB re-enumeration (default: succeed on USB reconnect)")
    p_np.add_argument("--timeout-s", type=float, default=45.0, help="USB reconnect timeout in seconds (default: 45)")
    p_np.add_argument("--delay", type=float, default=0.30, help="Delay between menu navigation steps in seconds")
    p_wr = _add_sub("wait-reboot", help="Wait for camera USB disconnect (optional), re-enumeration, and Prism Link readiness")
    p_wr.add_argument("--mode", choices=("any", "ptp", "msc"), default="any", help="Expected USB mode after reconnect (default: any)")
    p_wr.add_argument("--expect-disconnect", action="store_true", help="Wait for USB disconnect first before polling for reconnect")
    p_wr.add_argument("--timeout-s", type=float, default=45.0, help="Total wait timeout in seconds (default: 45)")
    p_wr.add_argument("--poll-s", type=float, default=0.5, help="USB poll interval in seconds (default: 0.5)")
    p_wr.add_argument("--no-probe-status", action="store_true", help="Return as soon as USB enumerates without probing Prism Link status")
    p_whl = _add_sub("wheel", help="Turn virtual wheel/dial over PTP 0x9207 (0xD2FC..0xD2FD)")
    p_whl.add_argument("which", choices=sorted(PTP_WHEELS))
    p_whl.add_argument("steps", type=int, help="Signed byte detents (-128..127)")
    p_sh = _add_sub("shell", help="Persistent PTP REPL / JSONL stdio session (one USB handshake; supports key/wheel, status --brief)")
    p_sh.add_argument("--jsonl", action="store_true", help="Read lines from stdin and emit one JSON object per line")
    p_sh.add_argument("--wait-s", type=float, default=1.5, help="Per-command reply wait seconds (default: 1.5)")
    p_props = _add_sub("props", help="Read Sony PC Remote camera properties via 0x9209")
    p_props.add_argument("--all", action="store_true", dest="all_props", help="Include all decoded descriptors")
    p_props.add_argument("--writable", action="store_true", help="Filter to currently writable descriptors")
    p_props.add_argument("--diff", type=Path, default=None, dest="diff_file", help="Diff against a saved JSON snapshot")
    p_props.add_argument("--save", type=Path, default=None, dest="save_file", help="Save snapshot JSON to path")
    p_wdc = _add_sub("wait-dial-cycle", help="Poll 0x500E until physical mode dial leaves and returns to initial mode")
    p_wdc.add_argument("--timeout-s", type=float, default=30.0)
    p_pset = _add_sub("prop-set", help="Set a Sony PC Remote camera property by name and integer value")
    p_pset.add_argument("name")
    p_pset.add_argument("value", type=lambda x: int(x, 0))
    _add_sub("usb-state", help="Query camera USB state via debugd")
    _add_sub("dbg-ping", help="Ping prism_usb_debugd / camera_debugger")
    p_push = _add_sub("push", help="Upload and reload a .mod (with deps and reload.result verification)")
    p_push.add_argument("mod_path", type=Path)
    p_push.add_argument("--no-auto-on", action="store_true", help="Do not set SMOD_V2_FLAG_AUTO_ON")
    p_push.add_argument("--core", type=Path, default=None, help="Local core.bin to capability-check before pushing")
    p_push.add_argument("--target", dest="watch_target", default=None, help="Target id for build/dep resolution")
    p_push.add_argument("--allow-old-core", action="store_true", help="Downgrade core capability gate to a warning")
    p_push.add_argument("--strict-align8", action="store_true", help="Require SMOD code_size to be 8-byte aligned")
    p_push.add_argument("--if-changed", action="store_true", help="Skip upload if remote SHA-256 already matches")
    p_push.add_argument("--unload-first", action="store_true", help="Disable sibling mod before overwriting and reloading")
    p_push.add_argument("--no-reload", action="store_true", help="Upload and verify readback without reloading")
    p_push.add_argument("--wifi", default=None, help="Push mod via Wi-Fi TCP listener (<ip>[:<port>])")
    p_push.add_argument("--watch", action="store_true", help="Watch source directory, rebuild with build_mod.py, and push")
    p_push.add_argument("--watch-src", type=Path, default=None, help="Directory to watch (default: mod parent)")
    p_push.add_argument("--watch-target", dest="watch_target", default=None, help="Alias for --target")
    p_push.add_argument("--watch-interval", type=float, default=1.0, help="Watch poll interval seconds")
    p_push.add_argument("--watch-cycles", type=int, default=0, help="0 = infinite")
    p_push.add_argument("--no-build", action="store_true", help="Skip build_mod.py in watch mode")
    p_push.add_argument("--watch-skip-tests", action="store_true", help="Pass --skip-tests to build_mod.py")
    p_push.add_argument("--shot-out", type=Path, default=None, help="Capture OSD shot after each watch push")
    p_push.add_argument("--receipt", type=Path, default=None, help="Write JSON push receipt")
    p_peek = _add_sub("peek", help="Read virtual memory bytes from im.elf")
    p_peek.add_argument("va")
    p_peek.add_argument("length", type=int)
    p_peek.add_argument("--fmt", choices=["hex", "words", "hexdump"], default="hex", help="Output format")
    p_peek.add_argument("--symbolicate", action="store_true", help="Annotate VA with symbol_index (lib!sym+0xoff)")
    p_peek.add_argument("--out", type=Path, default=None, help="Write raw bytes to file")
    p_diff = _add_sub("diff", help="Diff two snapshots of im.elf virtual memory")
    p_diff.add_argument("va")
    p_diff.add_argument("length", type=int)
    p_diff.add_argument("--wait", type=float, default=2.0, help="Seconds between reads")
    p_diff.add_argument("--symbolicate", action="store_true", help="Annotate changed VAs with symbol_index")
    p_watch = _add_sub("watch", help="Repeatedly poll and diff im.elf virtual memory")
    p_watch.add_argument("va")
    p_watch.add_argument("length", type=int)
    p_watch.add_argument("--interval", type=float, default=1.0, help="Seconds between polls")
    p_watch.add_argument("--count", type=int, default=5, help="Number of polls")
    p_watch.add_argument("--symbolicate", action="store_true", help="Annotate changed VAs with symbol_index")
    p_read = _add_sub("read", help="Read an allowlisted file (/proc/*, /tmp_bt/*)")
    p_read.add_argument("path")
    p_read.add_argument("offset", type=int, nargs="?", default=0)
    p_read.add_argument("length", type=int, nargs="?", default=65536)
    p_read.add_argument("--out", type=Path, default=None, help="Write read bytes to file")
    _add_sub("ui-ping", help="Queue a silent UI-thread heartbeat ping (PL_UI_PING)")
    p_fl = _add_sub("flight", help="Flush or clear the in-RAM 64-entry PrismLink flight-recorder ring")
    p_fl.add_argument("--clear", action="store_true", help="Clear the flight ring instead of flushing")
    p_cg = _add_sub("crash-guard", help="Enable or disable opt-in SA_SIGINFO|SA_ONSTACK crash recorder (default off)")
    p_cg.add_argument("state", choices=["on", "off"])
    p_klog = _add_sub("klog", help="Read /proc/klog in 64 KiB chunks and scan reboot/crash markers")
    p_klog.add_argument("--tail", type=int, default=None, help="Show only the last N lines")
    p_klog.add_argument("--prev-boot", action="store_true", help="Emit only the prior WARMBOOT segment when >=2 boots exist")
    p_klog.add_argument("--out", type=Path, default=None, help="Write /proc/klog dump to file")
    p_tmon = _add_sub("tmonitor", help="Read /proc/tmonitor trace ring in 64 KiB chunks")
    p_tmon.add_argument("--tail", type=int, default=None, help="Show only the last N lines")
    p_tmon.add_argument("--out", type=Path, default=None, help="Write /proc/tmonitor dump to file")
    p_wd = _add_sub("watchd", help="Manage or inspect the report-only prism_watchd freeze watchdog")
    p_wd.add_argument("action", choices=["start", "status", "stop", "report"])
    p_wd.add_argument("--thresh", type=int, default=15, help="Stall threshold seconds (5..300) for start")
    p_wd.add_argument("--bin", dest="watchd_bin", type=Path, default=None, help="Optional local prism_watchd.elf to stage before start")
    p_wd.add_argument("--sysrq", action="store_true", help="Enable opt-in /tmp_bt/prism/watchd.sysrq ('w' dump + klog tail) on start")
    p_wd.add_argument("--sd", action="store_true", help="Enable opt-in /tmp_bt/prism/watchd.sd mirroring to /dev/mmca* prism_diag/")
    p_wd.add_argument("--out", type=Path, default=None, help="Write freeze_report.txt to local file (report)")
    p_cb = _add_sub("crash-bundle", help="Collect bounded post-mortem crash/freeze bundle with klog boot split and VA resolution")
    p_cb.add_argument("--out", type=Path, required=True, help="Output directory for bundle files, summary.json, and manifest.json")
    p_tr = _add_sub("trace", help="Stream live telemetry/events JSONL over one persistent PC Remote PTP session")
    p_tr.add_argument("--interval", type=float, default=0.5, help="Poll interval seconds (min 0.1, default 0.5)")
    p_tr.add_argument("--duration", type=float, default=None, help="Stop after N seconds")
    p_tr.add_argument("--count", type=int, default=None, help="Stop after N samples")
    p_tr.add_argument("--out", type=Path, default=None, help="Append JSONL samples to file (flushed every sample)")
    p_tr.add_argument("--events", action="store_true", help="Flush events ring on each sample")
    p_tr.add_argument("--proc-every", type=int, default=10, help="Sample dmm_log tail & uipc pending count every N samples (0 disables)")
    p_wgt = _add_sub("widget", help="Inspect a UI widget object by (grp, lay, wid)")
    p_wgt.add_argument("grp", type=int)
    p_wgt.add_argument("lay", type=int)
    p_wgt.add_argument("wid", type=int)
    p_emit = _add_sub("emit", help="Emit a UI event onto the camera event queue")
    p_emit.add_argument("event_hex")
    p_emit.add_argument("type", type=int, nargs="?", default=0)
    p_emit.add_argument("flag", type=int, nargs="?", default=0)
    p_tap = _add_sub("tap", help="Inject a touch down/up tap at (x, y)")
    p_tap.add_argument("x", type=int)
    p_tap.add_argument("y", type=int)
    p_ev = _add_sub("events", help="Capture or flush UI/key/touch/UXC events ring")
    p_ev.add_argument("action", choices=["off", "keys", "touch", "uxc", "all", "flush"])
    p_ev.add_argument("--tail", type=int, default=None, help="Keep only last N event lines on flush")
    p_ev.add_argument("--kind", default=None, help="Filter event kind on flush (KEY, TCH, UXC)")
    p_shot = _add_sub("shot", help="Capture OSD framebuffer (zero-tmpfs --buf over PTP or RAM/SD)")
    p_shot.add_argument("--ram", action="store_true", help="Capture via volatile RAM file")
    p_shot.add_argument("--half", action="store_true", help="2x2 decimated 320x240 PPM (~225 KiB, fits in 1 MiB /tmp_bt)")
    p_shot.add_argument("--buf", action="store_true", help="Zero-tmpfs RAM capture streamed via PTP 0x9209")
    p_shot.add_argument("--ppm", action="store_true", help="Emit P6 PPM instead of transparent RGBA PNG")
    p_shot.add_argument("--out", type=Path, default=None, help="Save image to file")
    p_batch = _add_sub("batch", help="Run multiple commands over one persistent session")
    p_batch.add_argument("commands", nargs="*")
    p_batch.add_argument("--stdin", action="store_true", help="Read one command per line from stdin")
    p_batch.add_argument("--fail-fast", action="store_true", help="Stop on first non-OK command")
    p_batch.add_argument("--wait-s", type=float, default=1.5, help="Per-command reply wait seconds (default: 1.5)")
    _add_sub("dump", help="Write diagnostic dump to SD card prism_diag/")
    _add_sub("prepare-off", help="Safely disable other mods and debugger before teardown")
    p_maps = _add_sub("maps", help="Read /proc/self/maps with optional filtering and summary")
    p_maps.add_argument("--filter", dest="maps_filter", default=None, help="Regex filter on mapping lines")
    p_maps.add_argument("--summary", action="store_true", help="Print compact summary of tracked libraries & OSD")
    p_maps.add_argument("--out", type=Path, default=None, help="Write raw maps text to file")
    p_usb = _add_sub("usb", help="Switch or override USB mode (stock, pcremote, msc)")
    p_usb.add_argument("mode", choices=["stock", "pcremote", "msc"])
    p_usb.add_argument("--apply", action="store_true", help="Trigger synthetic USB disconnect/reconnect to apply mode")
    p_usb.add_argument("--debugger", action="store_true", help="Start prism_usb_debugd.elf automatically after switching to MSC")
    p_usb.add_argument("--wait-s", type=float, default=20.0, help="Seconds to wait for USB re-enumeration")
    p_usb.add_argument("--no-wait", action="store_true", help="Do not wait for USB re-enumeration")
    p_usb.add_argument("--force", action="store_true", help="Bypass host-side WiFiSync active guard before switching USB to MSC")
    p_usb.add_argument("--receipt", type=Path, default=None, help="Write JSON switch receipt")
    p_hud = _add_sub("hud", help="Set on-screen telemetry HUD mode")
    p_hud.add_argument("mode", choices=["off", "corner", "full"])
    p_dbg = _add_sub("debugger", help="Start or stop prism_usb_debugd.elf (MSC mode)")
    p_dbg.add_argument("action", choices=["on", "off"])
    p_dbg.add_argument("--bin", type=Path, default=None, help="Stage prism_usb_debugd.elf over Senser before launching")
    p_dbg.add_argument(
        "--allow-senser-debugger",
        action="store_true",
        help="Override the safety guard against launching debugd while Senser (054C:0336) holds /dev/usb/usb_extcmd",
    )
    p_kp = _add_sub("keypad", help="Enable or disable virtual PTP keypad interception")
    p_kp.add_argument("action", choices=["on", "off"])
    p_bc = _add_sub("breadcrumbs", help="Enable or disable diagnostic breadcrumb logging")
    p_bc.add_argument("action", choices=["on", "off"])
    p_rl = _add_sub("reload", help="Reload one or all mods in /tmp_bt/mods/")
    p_rl.add_argument("mod", nargs="?", default="all")
    _add_sub("unload-all", help="Disable all other loaded mods in RAM")
    p_stage = _add_sub("stage", help="Stage core.bin + PrismLink.mod over Senser and optionally hop to PC Remote")
    p_stage.add_argument("--core", type=Path, default=None, help="Path to core.bin (auto-detected per body)")
    p_stage.add_argument("--mod", type=Path, default=ROOT / "mods" / "prism_link" / "PrismLink.mod", help="Path to PrismLink.mod")
    p_stage.add_argument("--extra-mod", type=Path, action="append", default=[], help="Additional .mod file to stage in the same Senser session (repeatable)")
    p_reb = _add_sub("rebootstrap", help="Alias for staging core + PrismLink.mod (+ optional --extra-mod) and hopping to PC Remote")
    p_reb.add_argument("--core", type=Path, default=None)
    p_reb.add_argument("--mod", type=Path, default=ROOT / "mods" / "prism_link" / "PrismLink.mod")
    p_reb.add_argument("--extra-mod", type=Path, action="append", default=[])
    p_reb.add_argument("--target", default=None)
    p_reb.add_argument("--allow-old-core", action="store_true")
    p_reb.add_argument("--strict-align8", action="store_true")
    p_reb.add_argument("--stage-debugger", type=Path, default=None)
    p_reb.add_argument("--no-stage-debugger", action="store_true")
    p_reb.add_argument("--usb-switch-bin", type=Path, default=None)
    p_reb.add_argument("--autoboot-jit", type=Path, default=None)
    p_reb.add_argument("--manual-menu", action="store_true")
    p_reb.add_argument("--no-hop", action="store_true")
    p_reb.add_argument("--wait-s", type=float, default=25.0)
    p_reb.add_argument("--receipt", type=Path, default=None)
    p_stage.add_argument("--target", default=None, help="Target id for core gate remediation messages")
    p_stage.add_argument("--allow-old-core", action="store_true", help="Downgrade core capability gate to a warning")
    p_stage.add_argument("--strict-align8", action="store_true", help="Require SMOD code_size to be 8-byte aligned")
    p_stage.add_argument("--stage-debugger", type=Path, default=None, help="Path to prism_usb_debugd.elf to stage")
    p_stage.add_argument("--no-stage-debugger", action="store_true", help="Do not auto-stage default prism_usb_debugd.elf")
    p_stage.add_argument("--usb-switch-bin", type=Path, default=None, help="Path to usb_pc_remote_arm for touchless cold-boot a2 auto_boot")
    p_stage.add_argument("--autoboot-jit", type=Path, default=None, help="Path to volatile prism-autoboot libJit.so for touchless cold-boot without ram_launch watcher")
    p_stage.add_argument("--manual-menu", action="store_true", help="Wait for manual MENU press instead of touchless a2 auto_boot on cold boot")
    p_stage.add_argument("--no-hop", action="store_true", help="Stay in MSC after staging instead of switching to PC Remote")
    p_stage.add_argument("--wait-s", type=float, default=25.0, help="Seconds to wait for PC Remote enumeration")
    p_stage.add_argument("--receipt", type=Path, default=None, help="Write JSON stage receipt")
    p_td = _add_sub("teardown", help="Cleanly disable Prism Link, remove volatile /tmp_bt files, and write receipt")
    p_td.add_argument("--receipt", type=Path, default=None, help="Write JSON teardown receipt")
    p_st = _add_sub("selftest", help="Run Prism Link self-test (unicorn, qemu, or live)")
    p_st.add_argument("--mode", choices=["unicorn", "qemu", "live"], default="unicorn")
    p_logs = _add_sub("logs", help="Read mod_loader.log, a mod log, or dmesg")
    p_logs_g = p_logs.add_mutually_exclusive_group()
    p_logs_g.add_argument("--loader", action="store_true", help="Read /tmp_bt/mods/mod_loader.log (channel 9)")
    p_logs_g.add_argument("--mod", dest="mod_log", default=None, help="Read /tmp_bt/mods/<file>")
    p_logs_g.add_argument("--dmesg", action="store_true", help="Read kernel dmesg via prism_usb_debugd")
    p_logs.add_argument("--tail", type=int, default=None, help="Keep only last N lines")
    p_logs.add_argument("--offset", type=int, default=0, help="Start byte offset for chunked reads")
    p_logs.add_argument("--since-bookmark", type=Path, default=None, help="Read bytes after saved offset bookmark file and update it")
    p_logs.add_argument("--grep", default=None, help="Case-insensitive regex filter")
    p_trunc = _add_sub("truncate", help="Truncate an allowlisted flat /tmp_bt/{mods,prism}/*.log file")
    p_trunc.add_argument("path")
    _add_sub("recover", help="Send PTP 0x9282 SonyReqReconnect to force camera back to MSC")
    p_lv = _add_sub("liveview", help="Fetch a PC Remote live-view JPEG frame")
    p_lv.add_argument("--out", type=Path, default=None)
    p_lv.add_argument("--wait-s", type=float, default=0.0, help="Retry window in seconds if no frame arrives yet")
    p_lv.add_argument("--retry", type=int, default=0, help="Number of retries on empty live-view response")
    p_lv.add_argument("--burst", type=int, default=1, help="Capture N consecutive frames and report cadence/MAE")
    p_lv.add_argument("--interval-ms", type=int, default=0, help="Delay between burst frames in ms")
    p_lv.add_argument("--out-dir", type=Path, default=None, help="Directory to save burst frames")
    p_lv.add_argument("--check-seams", action="store_true", help="Run seam/bottom-band color-shift heuristic on last frame")
    p_rec = _add_sub("record", help="Start/stop Movie recording via 0xD2C8 for --duration seconds")
    p_rec.add_argument("--duration", type=float, default=2.0)
    p_rec.add_argument("--pull-latest", type=Path, default=None, dest="pull_latest_dir")
    p_comp = _add_sub("composite", help="Composite 640x480 OSD shot --buf over PC Remote live-view JPEG")
    p_comp.add_argument("--out", type=Path, default=None)
    p_shoot = _add_sub("shoot", help="Trigger shutter S1/S2 over PC Remote PTP")
    p_shoot.add_argument("--wait-s", type=float, default=0.5)
    p_snap = _add_sub("snapshot-bundle", help="Capture SHA-256-pinned live-to-emulator receipt bundle")
    p_snap.add_argument("--out", type=Path, default=None)
    _add_sub("preflight", help="Check /tmp_bt free space, RAM floor, and target readiness")
    p_pull = _add_sub("pull-latest", help="Pull latest still/video object over PC Remote PTP")
    p_pull.add_argument("--out", type=Path, default=None)
    p_pp = _add_sub("phys-peek", help="Policy-gated single-page /dev/mem read (E0647, <=256 B)")
    p_pp.add_argument("pa")
    p_pp.add_argument("length", type=int)
    p_pp.add_argument("--width", type=int, choices=[1, 2, 4], default=4)
    p_pp.add_argument("--go-ahead", action="store_true")
    p_pd = _add_sub("phys-diff", help="Diff two policy-gated single-page physical reads")
    p_pd.add_argument("pa")
    p_pd.add_argument("length", type=int)
    p_pd.add_argument("--width", type=int, choices=[1, 2, 4], default=4)
    p_pd.add_argument("--wait", type=float, default=1.0)
    p_pd.add_argument("--baseline", type=Path, default=None)
    p_pd.add_argument("--go-ahead", action="store_true")
    p_pw = _add_sub("phys-watch", help="Poll a policy-gated single-page physical range and print changed words")
    p_pw.add_argument("pa")
    p_pw.add_argument("length", type=int)
    p_pw.add_argument("--width", type=int, choices=[1, 2, 4], default=4)
    p_pw.add_argument("--interval-ms", type=int, default=250)
    p_pw.add_argument("--count", type=int, default=5)
    p_pw.add_argument("--go-ahead", action="store_true")
    p_rd = _add_sub("reg-dump", help="Read a JSON profile of policy-gated single-page physical registers")
    p_rd.add_argument("--profile", type=Path, required=True)
    p_rd.add_argument("--go-ahead", action="store_true")
    p_pr = _add_sub("phys-ring", help="Read and decode a bounded physical ring/SELG descriptor (<=256 B)")
    p_pr.add_argument("pa")
    p_pr.add_argument("length", type=int)
    p_pr.add_argument("--format", choices=["u32", "selg"], default="u32")
    p_pr.add_argument("--go-ahead", action="store_true")
    p_swp = _add_sub("sweep", help="Run a declarative sweep plan JSON over one persistent session with rollback")
    p_swp.add_argument("plan", type=Path)
    p_swp.add_argument("--out-dir", type=Path, default=None)
    p_uxc = _add_sub("uxc-push", help="Upload a .uxc/.uxd file to /tmp_bt/mods/uxc/ via PLU0 or Senser")
    p_uxc.add_argument("uxc_path", type=Path)
    p_lb = _add_sub("lcc-bank", help="Upload a binary LCC bank file via Wi-Fi TCP listener")
    p_lb.add_argument("wifi", help="<ip>[:<port>]")
    p_lb.add_argument("bank", help="Path to 2,140-byte binary LCC bank file")
    p_lbp = _add_sub("lcc-bypass", help="Send LCC_BYPASS command via Wi-Fi TCP listener")
    p_lbp.add_argument("wifi", help="<ip>[:<port>]")
    p_lbp.add_argument("mode", choices=["0", "1", "on", "off"])
    p_ls = _add_sub("lcc-stat", help="Send LCC_STAT command via Wi-Fi TCP listener")
    p_ls.add_argument("wifi", help="<ip>[:<port>]")

    args = ap.parse_args(argv)
    for _k, _v in _GLOBAL_DEFAULTS.items():
        if not hasattr(args, _k):
            setattr(args, _k, _v)

    if args.reset_state and args.state_file.exists():
        try:
            args.state_file.unlink()
        except PermissionError as exc:
            print(
                f"Cannot remove state file {args.state_file}: {exc}. "
                f"Run with sudo or fix ownership: sudo chown $USER {args.state_file}",
                file=sys.stderr,
            )
            return 2

    if args.command == "rebootstrap":
        args.command = "stage"
    if args.command == "selftest" and args.mode == "unicorn":
        return _cmd_selftest_unicorn()
    if args.command == "selftest" and args.mode == "qemu":
        print("Use the QEMU harness under artifacts/tests/prism-link-qemu/ for mode=qemu.", file=sys.stderr)
        return 2
    dbg_kwargs: dict[str, Any] = {}
    if args.dbg_host:
        dbg_kwargs["host"] = args.dbg_host
        dbg_kwargs["port"] = args.dbg_port
    if args.dbg_socket:
        dbg_kwargs["socket_path"] = args.dbg_socket

    if args.command == "phys-peek" and not args.ptp and args.qemu_socket is None and args.ptp_pid is None:
        pa = int(args.pa, 0)
        ok, level, reason = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
        if not ok:
            if args.json:
                print(json.dumps({"ok": False, "error": "policy_denied", "level": level, "pa": f"{pa:#x}", "len": args.length, "reason": reason}, indent=2))
            else:
                print(f"PHYS_PEEK_DENIED level={level} pa={pa:#x} len={args.length}: {reason}", file=sys.stderr)
            return 2
        if not args.no_auto_usb_switch:
            _ensure_msc_mode(
                args.msc_pid, start_debugger=True, quiet=args.quiet,
                dbg_host=args.dbg_host, dbg_port=args.dbg_port, dbg_socket=args.dbg_socket,
            )
        from tools.ro_page import read_page

        page_pa = pa & ~0xFFF
        off = pa & 0xFFF
        rp_transport = "qemu" if args.dbg_socket else ("tcp" if args.dbg_host else "auto")
        try:
            data = read_page(page_pa, off, args.length, go_ahead=args.go_ahead, transport=rp_transport, **dbg_kwargs)
        except PermissionError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": "policy_denied", "level": level, "pa": f"{pa:#x}", "len": args.length, "reason": str(exc)}, indent=2))
            else:
                print(f"PHYS_PEEK_DENIED level={level} pa={pa:#x} len={args.length}: {exc}", file=sys.stderr)
            return 2
        except (Exception, SystemExit) as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": "phys_peek_failed", "level": level, "pa": f"{pa:#x}", "len": args.length, "reason": str(exc)}, indent=2))
            else:
                print(f"PHYS_PEEK_FAILED level={level} pa={pa:#x} len={args.length}: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"ok": True, "pa": f"{pa:#x}", "len": len(data), "level": level, "hex": data.hex()}, indent=2))
        else:
            print(data.hex())
        return 0
    if args.command == "phys-peek" and args.ptp and args.allow_usb_switch:
        # Explicit opt-in to drop PC Remote and read via MSC/ro_page.
        pa = int(args.pa, 0)
        ok, level, reason = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
        if not ok:
            print(f"PHYS_PEEK_DENIED level={level} pa={pa:#x} len={args.length}: {reason}", file=sys.stderr)
            return 2
        _ensure_msc_mode(
            args.msc_pid, start_debugger=True, quiet=args.quiet,
            dbg_host=args.dbg_host, dbg_port=args.dbg_port, dbg_socket=args.dbg_socket,
        )
        from tools.ro_page import read_page

        data = read_page(pa & ~0xFFF, pa & 0xFFF, args.length, go_ahead=args.go_ahead, transport="auto", **dbg_kwargs)
        print(json.dumps({"ok": True, "pa": f"{pa:#x}", "len": len(data), "level": level, "hex": data.hex()}, indent=2) if args.json else data.hex())
        return 0
    if args.command == "logs" and args.dmesg:
        # Dispatch before opening SenserSession (which drops MSC/extcmd debugger access).
        # Do NOT wrap in _host_lock(): camera_debugger.connect() acquires host_lock() internally.
        if not args.no_auto_usb_switch:
            _ensure_msc_mode(
                args.msc_pid, start_debugger=True, quiet=args.quiet,
                dbg_host=args.dbg_host, dbg_port=args.dbg_port, dbg_socket=args.dbg_socket,
            )
        from tools import camera_debugger

        with camera_debugger.connect(**dbg_kwargs) as dbg:
            dm_res = dbg.dmesg()
        raw_dm = dm_res[0] if isinstance(dm_res, tuple) else dm_res
        txt_dm = raw_dm.decode("utf-8", errors="replace") if isinstance(raw_dm, (bytes, bytearray)) else str(raw_dm)
        if args.tail is not None or args.grep:
            txt_dm = _filter_text_lines(txt_dm, tail=args.tail, grep=args.grep)
        if args.json:
            print(json.dumps({"ok": True, "source": "dmesg", "text": txt_dm}, indent=2))
        else:
            print(txt_dm)
        return 0
    if args.command == "watchd" and args.action in ("start", "stop"):
        if args.action == "start" and not (5 <= args.thresh <= 300):
            print("watchd --thresh must be between 5 and 300 seconds.", file=sys.stderr)
            return 2
        if args.action == "start" and args.watchd_bin is not None and not args.watchd_bin.is_file():
            print(f"watchd binary not found: {args.watchd_bin}", file=sys.stderr)
            return 2
        if not args.no_auto_usb_switch:
            _ensure_msc_mode(
                args.msc_pid, start_debugger=True, quiet=args.quiet,
                dbg_host=args.dbg_host, dbg_port=args.dbg_port, dbg_socket=args.dbg_socket,
            )
        from tools import camera_debugger

        try:
            with camera_debugger.connect(**dbg_kwargs) as dbg:
                if args.action == "start":
                    if args.watchd_bin is not None:
                        dbg.push("/tmp_bt/prism_watchd.elf", args.watchd_bin.read_bytes())
                    sysrq_cmd = "echo 1 > /tmp_bt/prism/watchd.sysrq; " if args.sysrq else "rm -f /tmp_bt/prism/watchd.sysrq; "
                    sd_cmd = "echo 1 > /tmp_bt/prism/watchd.sd; " if args.sd else "rm -f /tmp_bt/prism/watchd.sd; "
                    launch = (
                        f"chmod 755 /tmp_bt/prism_watchd.elf && {sysrq_cmd}{sd_cmd}"
                        f"/tmp_bt/prism_watchd.elf {int(args.thresh)} </dev/null >/dev/null 2>&1 & "
                        "sleep 2; echo PID=$(cat /tmp_bt/prism/watchd.pid 2>/dev/null); "
                        "echo STATUS=$(cat /tmp_bt/prism/watchd.status 2>/dev/null)"
                    )
                    res = dbg.request(camera_debugger.OP_EXEC, launch.encode("ascii"))
                    txt = res["payload"].decode("utf-8", errors="replace").strip()
                    ok_w = res["status"] == 0 and "PID=" in txt
                    if args.json:
                        print(json.dumps({
                            "ok": ok_w,
                            "action": "start",
                            "thresh_s": args.thresh,
                            "sysrq": bool(args.sysrq),
                            "sd": bool(args.sd),
                            "output": txt,
                        }, indent=2))
                    else:
                        print(txt)
                    return 0 if ok_w else 1
                else:
                    stop_cmd = (
                        'PID=$(cat /tmp_bt/prism/watchd.pid 2>/dev/null); '
                        '[ -n "$PID" ] && kill -TERM "$PID" 2>/dev/null; '
                        'sleep 2; rm -f /tmp_bt/prism/watchd.sysrq /tmp_bt/prism/watchd.sd /tmp_bt/prism/watchd.lock; '
                        'if [ -f /tmp_bt/prism/watchd.pid ]; then echo STILL_RUNNING; else echo STOPPED; fi'
                    )
                    res = dbg.request(camera_debugger.OP_EXEC, stop_cmd.encode("ascii"))
                    txt = res["payload"].decode("utf-8", errors="replace").strip()
                    ok_s = "STOPPED" in txt
                    if args.json:
                        print(json.dumps({"ok": ok_s, "action": "stop", "output": txt}, indent=2))
                    else:
                        print(txt)
                    return 0 if ok_s else 1
        except Exception as exc:
            if args.json:
                print(json.dumps({"ok": False, "action": args.action, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
            else:
                print(f"WATCHD_{args.action.upper()}_FAILED: {exc}", file=sys.stderr)
            return 1
    if args.command in ("usb-state", "dbg-ping"):
        if not args.no_auto_usb_switch:
            _ensure_msc_mode(
                args.msc_pid, start_debugger=True, quiet=args.quiet,
                dbg_host=args.dbg_host, dbg_port=args.dbg_port, dbg_socket=args.dbg_socket,
            )
        from tools import camera_debugger

        try:
            with camera_debugger.connect(**dbg_kwargs) as dbg:
                if args.command == "dbg-ping":
                    info = dbg.ping()
                    if args.json:
                        print(json.dumps({"ok": True, "ping": info}, indent=2))
                    else:
                        print(info)
                else:
                    st_u = dbg.usb_state()
                    print(json.dumps(st_u, indent=2))
            return 0
        except Exception as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
            else:
                print(f"{args.command.upper()}_FAILED: {exc}", file=sys.stderr)
            return 1
    if args.command in ("lcc-bank", "lcc-bypass", "lcc-stat"):
        import socket

        host_s, _, port_s = args.wifi.partition(":")
        port = int(port_s) if port_s else 49152
        if args.command == "lcc-bank":
            bank_path = Path(str(args.bank))
            if not bank_path.is_file():
                print(
                    f"LCC_BANK_ERROR: file not found: {bank_path} "
                    "(liro_cc_ctl write-bank requires an exact 2,140-byte bionz_cc_bank_t file).",
                    file=sys.stderr,
                )
                return 2
            body = bank_path.read_bytes()
            if len(body) != 2140:
                print(
                    f"LCC_BANK_ERROR: invalid bank size {len(body)} B for {bank_path} "
                    "(expected exact 2,140 bytes).",
                    file=sys.stderr,
                )
                return 2
            with socket.create_connection((host_s, port), timeout=5.0) as sock:
                sock.sendall(b"LCC_BANK\n" + body)
            print(f"LCC_BANK_SENT host={host_s}:{port} bytes={len(body)}")
            return 0
        if args.command == "lcc-bypass":
            if args.mode in ("0", "off"):
                print(
                    "lcc-bypass off is not supported by the on-camera listener; "
                    "restore a saved bank with `lcc-bank <wifi> <bank.bin>`.",
                    file=sys.stderr,
                )
                return 2
            with socket.create_connection((host_s, port), timeout=5.0) as sock:
                sock.sendall(b"LCC_BYPASS\n")
            print(f"LCC_BYPASS_SENT host={host_s}:{port}")
            return 0
        # LCC_STAT uses a reverse TCP callback: camera connects back to `<local_ip> <ephemeral_port>`.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("", 0))
            srv.listen(1)
            srv.settimeout(5.0)
            cb_port = srv.getsockname()[1]
            with socket.create_connection((host_s, port), timeout=5.0) as sock:
                local_ip = sock.getsockname()[0]
                sock.sendall(f"LCC_STAT {local_ip} {cb_port}\n".encode("ascii"))
            try:
                conn, _ = srv.accept()
                with conn:
                    conn.settimeout(5.0)
                    chunks: list[bytes] = []
                    while True:
                        part = conn.recv(65536)
                        if not part:
                            break
                        chunks.append(part)
                    reply = b"".join(chunks).decode("utf-8", errors="replace").strip()
            except OSError as exc:
                print(f"LCC_STAT_TIMEOUT waiting for callback on {local_ip}:{cb_port}: {exc}", file=sys.stderr)
                return 1
        print(reply)
        return 0
    if args.command == "push" and args.wifi:
        if args.watch:
            print("Use flash_ram_fast --watch --wifi for Wi-Fi watch loops.", file=sys.stderr)
            return 2
        from tools.native_camera.mlv2.flash_ram_fast import wifi_push_mod

        check_mod_allowed(args.mod_path)
        all_paths, _auto_deps = resolve_mod_dependencies([args.mod_path], target_id=args.watch_target, deps_first=True)
        core_bytes = args.core.read_bytes() if args.core else None
        for p in all_paths:
            prepare_mod_bytes(p, auto_on=not args.no_auto_on, strict_align8=args.strict_align8)
            mod_name, nbytes, elapsed = wifi_push_mod(
                p,
                args.wifi,
                auto_on=not args.no_auto_on,
                core_bytes=core_bytes,
                allow_old_core=args.allow_old_core,
                target=args.watch_target or "a7c_203",
            )
            print(f"WIFI_PUSHED name={mod_name!r} bytes={nbytes} elapsed_s={elapsed:.3f}")
        return 0
    if args.command == "recover":
        # 1. Preferred when camera is in PC Remote with Prism Link live: RAM-only usb msc apply.
        kind_r, pid_r = _detect_sony_usb()
        if kind_r == "ptp" and pid_r is not None:
            try:
                with _host_lock():
                    sess_rec = PtpLinkSession(pid=pid_r)
                    try:
                        res_r = sess_rec.cmd(["usb msc apply"], wait_s=1.5)
                    finally:
                        sess_rec.close()
                if parse_cmd_reply(res_r)[0]:
                    found_r = _wait_for_usb_mode("msc", timeout_s=20.0)
                    if found_r is not None:
                        if args.json:
                            print(json.dumps({"ok": True, "via": "prism_link", "pid": f"{found_r:#06x}"}, indent=2))
                        else:
                            print(f"RECOVER_PRISM_LINK pid={found_r:#06x}")
                        return 0
            except Exception as exc:
                if not args.quiet:
                    print(f"Note: Prism Link usb msc apply unavailable ({exc}); falling back to 0x9282.", file=sys.stderr)
        from tools.camera_debugger import recover_to_msc

        # Do NOT wrap in _host_lock(): recover_to_msc() acquires host_lock() internally.
        if sys.platform == "darwin":
            _reclaim_macos_ptp()
        res_rec = recover_to_msc(timeout=30, transport="auto")
        ok_rec = bool(res_rec.get("msc_present")) if isinstance(res_rec, dict) else bool(res_rec)
        if args.json:
            print(json.dumps({"ok": ok_rec, "via": "0x9282", "result": res_rec}, indent=2, default=str))
        else:
            print(f"RECOVER_0x9282 result={res_rec!r}")
        return 0 if ok_rec else 1
    if args.command == "wait-reboot":
        res_wr = wait_for_usb_reconnect(
            mode=args.mode,
            expect_disconnect=args.expect_disconnect,
            timeout_s=args.timeout_s,
            poll_s=args.poll_s,
            probe_status=not args.no_probe_status,
        )
        if args.json:
            print(json.dumps(res_wr, indent=2))
        elif res_wr.get("ok"):
            st_wr = res_wr.get("status") or {}
            extra = f" uptime_ms={st_wr.get('uptime_ms')} mods={st_wr.get('mod_count')}" if st_wr else ""
            print(f"RECONNECTED kind={res_wr.get('kind')} pid={res_wr.get('pid')} elapsed_s={res_wr.get('elapsed_s')}{extra}")
        else:
            print(f"WAIT_REBOOT_FAILED error={res_wr.get('error')} elapsed_s={res_wr.get('elapsed_s')}", file=sys.stderr)
        return 0 if res_wr.get("ok") else 1

    use_ptp = args.ptp or (args.qemu_socket is not None)
    ptp_pid = args.ptp_pid
    msc_pid = args.msc_pid
    if args.command == "stage" and args.qemu_socket is None:
        # stage is always a Senser/MSC operation; ignore --ptp and auto-switch from PC Remote.
        use_ptp = False
        if not args.no_auto_usb_switch:
            msc_pid = _ensure_msc_mode(msc_pid, wait_s=args.wait_s, quiet=args.quiet)
    elif args.command == "debugger" and args.bin is not None and args.qemu_socket is None:
        # debugger --bin stages over Senser/MSC; ignore --ptp and auto-switch from PC Remote.
        use_ptp = False
        if not args.no_auto_usb_switch:
            msc_pid = _ensure_msc_mode(msc_pid, quiet=args.quiet)
    elif not use_ptp and args.command == "teardown" and not args.no_auto_usb_switch:
        msc_pid = _ensure_msc_mode(msc_pid, quiet=args.quiet)
    if not use_ptp and msc_pid is None and ptp_pid is None:
        kind, det_pid = _detect_sony_usb()
        if kind == "ptp":
            use_ptp = True
            ptp_pid = det_pid
        elif kind == "msc":
            msc_pid = det_pid
    elif ptp_pid is not None and args.command != "stage" and not (args.command == "debugger" and args.bin is not None):
        use_ptp = True
    # Single-transition MSC -> PC Remote auto-switch for PTP-only commands (never loops back).
    if (
        not use_ptp
        and not args.no_auto_usb_switch
        and args.qemu_socket is None
        and (
            args.command in _PTP_ONLY_COMMANDS
            or (args.command == "push" and args.watch)
            or (args.command == "shot" and args.buf)
        )
    ):
        switched = _ensure_ptp_mode(ptp_pid, quiet=args.quiet)
        if switched is not None:
            use_ptp = True
            ptp_pid = switched

    if use_ptp and args.command == "push" and args.watch:
        core_bytes_p = args.core.read_bytes() if args.core else None
        return _run_ptp_watch_loop(
            args,
            ptp_pid=ptp_pid,
            auto_menu=not args.no_auto_menu,
            core_bytes_p=core_bytes_p,
        )

    if use_ptp:
        lock_ctx = _host_lock() if args.qemu_socket is None else _noop_ctx()
        with lock_ctx:
            wire_obj = QemuSocketPtpWire.from_socket(args.qemu_socket) if args.qemu_socket is not None else None
            sess_p = PtpLinkSession(pid=ptp_pid, wire=wire_obj) if wire_obj is not None else PtpLinkSession(pid=ptp_pid)
            auto_menu = not args.no_auto_menu
            try:
                if args.command == "status":
                    st = sess_p.get_status()
                    rebooted = check_warm_reboot(st, args.state_file)
                    if rebooted and not args.quiet:
                        print("WARM_REBOOT_DETECTED", file=sys.stderr)
                    out_obj = _format_status_brief(st) if args.brief else st
                    print(json.dumps(out_obj, indent=2))
                    return 1 if rebooted else 0
                if args.command == "doctor":
                    st = sess_p.get_status()
                    mem_txt = sess_p.read_file("/proc/meminfo", 0, 4096).decode("utf-8", errors="replace")
                    mounts_txt = sess_p.read_file("/proc/mounts", 0, 4096).decode("utf-8", errors="replace")
                    watchd_status: str | None = None
                    freeze_present = False
                    try:
                        ws = sess_p.read_file("/tmp_bt/prism/watchd.status", 0, 512).decode("utf-8", errors="replace").strip()
                        if ws:
                            watchd_status = ws
                    except Exception:
                        pass
                    try:
                        fr = sess_p.read_file("/tmp_bt/prism/freeze_report.txt", 0, 64)
                        freeze_present = len(fr) > 0
                    except Exception:
                        pass
                    return _run_health_check(
                        transport="qemu" if args.qemu_socket is not None else "ptp",
                        st=st,
                        mem_txt=mem_txt,
                        mounts_txt=mounts_txt,
                        state_file=args.state_file,
                        full=args.full,
                        pid_label="ptp_pid",
                        pid_value=ptp_pid,
                        json_mode=args.json,
                        quiet=args.quiet,
                        doctor_mode=True,
                        watchd_status=watchd_status,
                        freeze_report_present=freeze_present,
                        klog_reader_fn=lambda: _chunked_read_proc(sess_p.read_file, "/proc/klog"),
                    )
                if args.command == "key":
                    rc = sess_p.press_key(args.name, count=args.count, delay_s=args.delay)
                    ok = rc == PTP_RC_OK
                    if args.json:
                        print(json.dumps({"ok": ok, "key": args.name, "code": f"{PTP_KEYS[args.name]:#x}", "count": args.count, "rc": f"{rc:#x}"}))
                    elif not args.quiet or not ok:
                        print(f"KEY {args.name} ({PTP_KEYS[args.name]:#x}) x{args.count} -> rc={rc:#x}", file=(sys.stdout if ok else sys.stderr))
                    return 0 if ok else 1
                if args.command == "key-seq":
                    try:
                        steps = parse_key_seq(args.spec)
                    except ValueError as exc:
                        print(f"key-seq error: {exc}", file=sys.stderr)
                        return 2
                    ran: list[dict[str, Any]] = []
                    for act, cnt, w_s in steps:
                        if act == "wait":
                            time.sleep(w_s)
                            ran.append({"action": "wait", "seconds": w_s, "ok": True})
                            continue
                        rc = sess_p.press_key(act, count=cnt, delay_s=args.delay)
                        ok_s = rc == PTP_RC_OK
                        ran.append({"action": act, "count": cnt, "rc": f"{rc:#x}", "ok": ok_s})
                        if not ok_s:
                            if args.json:
                                print(json.dumps({"ok": False, "steps": ran}, indent=2))
                            else:
                                print(f"KEY_SEQ_FAILED at {act} x{cnt} rc={rc:#x}", file=sys.stderr)
                            return 1
                        time.sleep(args.delay)
                    shot_info: dict[str, Any] | None = None
                    if args.shot_after is not None:
                        time.sleep(0.25)
                        data = sess_p.capture_shot_buf(wait_s=2.0)
                        payload, fmt = save_shot_output(data, args.shot_after, raw_ppm=False)
                        shot_info = {"saved": str(args.shot_after), "bytes": len(payload), "format": fmt}
                    if args.json:
                        out_ks: dict[str, Any] = {"ok": True, "steps": ran}
                        if shot_info is not None:
                            out_ks["shot"] = shot_info
                        print(json.dumps(out_ks, indent=2))
                    elif not args.quiet:
                        extra = f" shot={shot_info['saved']} ({shot_info['bytes']} B)" if shot_info else ""
                        print(f"KEY_SEQ_OK steps={len(ran)}{extra}")
                    return 0
                if args.command == "menu-goto":
                    fs_idx = None if args.keep_filmsim else sess_p._find_filmsim_mod_idx()
                    if fs_idx is not None:
                        sess_p.ui_cmd(f"mod-off {fs_idx}", auto_menu=False, wait_s=1.5)
                    try:
                        state_mg = sess_p.menu_goto(args.tab, args.page, row=args.row, delay_s=args.delay)
                        if args.enter:
                            sess_p.press_key("enter")
                            time.sleep(0.6)
                        shot_info_mg: dict[str, Any] | None = None
                        if args.shot_after is not None:
                            data_mg = sess_p.capture_shot_buf(wait_s=2.0)
                            payload_mg, fmt_mg = save_shot_output(data_mg, args.shot_after, raw_ppm=False)
                            shot_info_mg = {"saved": str(args.shot_after), "bytes": len(payload_mg), "format": fmt_mg}
                    finally:
                        if fs_idx is not None and not args.enter:
                            try:
                                sess_p.ui_cmd(f"mod-on {fs_idx}", auto_menu=False, wait_s=1.5)
                            except Exception:
                                pass
                    if args.json:
                        out_mg: dict[str, Any] = {"ok": True, "state": state_mg}
                        if shot_info_mg is not None:
                            out_mg["shot"] = shot_info_mg
                        print(json.dumps(out_mg, indent=2))
                    elif not args.quiet:
                        print(f"MENU_GOTO_OK tab={state_mg['tab_name']} page={state_mg['page']}/{state_mg['total_pages']} row={state_mg['row']}")
                    return 0
                if args.command == "ntsc-pal-swap":
                    fs_idx = sess_p._find_filmsim_mod_idx()
                    if fs_idx is not None:
                        sess_p.ui_cmd(f"mod-off {fs_idx}", auto_menu=False, wait_s=1.5)
                    state_np = sess_p.menu_goto("setup", 2, row=3, delay_s=args.delay)
                    sess_p.press_key("enter")
                    time.sleep(0.8)
                    # Confirm dialog opened (Setup2 menu row/dots replaced by modal prompt)
                    dlg_blob = sess_p.capture_shot_buf(wait_s=2.0)
                    dlg_st = detect_sony_menu_state(dlg_blob)
                    if dlg_st["in_menu"] and dlg_st["tab_name"] == "setup" and dlg_st["page"] == 2:
                        raise RuntimeError("NTSC/PAL Selector dialog did not open; aborting before confirm")
                    sess_p.press_key("up")
                    time.sleep(0.3)
                    sess_p.press_key("enter")
                    if args.no_wait_reboot:
                        if args.json:
                            print(json.dumps({"ok": True, "triggered": True, "from_state": state_np}, indent=2))
                        else:
                            print("NTSC_PAL_SWAP_TRIGGERED")
                        return 0
                    sess_p.close()
                    res_np = wait_for_usb_reconnect(
                        mode="ptp",
                        expect_disconnect=True,
                        timeout_s=args.timeout_s,
                        probe_status=args.require_prism,
                    )
                    prism_ready = bool(res_np.get("status"))
                    note_np: str | None = None
                    if res_np.get("ok") and not args.require_prism and res_np.get("kind") == "ptp":
                        # Quick opportunistic status check (2.5s); succeed cleanly if SD MLV2 awaits 1 MENU press.
                        quick_st = wait_for_usb_reconnect(
                            mode="ptp",
                            expect_disconnect=False,
                            timeout_s=2.5,
                            probe_status=True,
                        )
                        if quick_st.get("ok") and quick_st.get("status"):
                            res_np["status"] = quick_st["status"]
                            prism_ready = True
                        else:
                            note_np = "usb_reconnected_awaiting_menu"
                    ok_np = bool(res_np.get("ok"))
                    if args.json:
                        out_np: dict[str, Any] = {"ok": ok_np, "prism_ready": prism_ready, "reconnect": res_np}
                        if note_np:
                            out_np["note"] = note_np
                        print(json.dumps(out_np, indent=2))
                    elif ok_np:
                        extra_np = f" note={note_np}" if note_np else ""
                        print(f"NTSC_PAL_SWAP_OK pid={res_np.get('pid')} prism_ready={prism_ready} elapsed_s={res_np.get('elapsed_s')}{extra_np}")
                    else:
                        print(f"NTSC_PAL_SWAP_RECONNECT_FAILED error={res_np.get('error')}", file=sys.stderr)
                    return 0 if ok_np else 1
                if args.command == "wheel":
                    rc = sess_p.turn_wheel(args.which, args.steps)
                    ok = rc == PTP_RC_OK
                    if args.json:
                        print(json.dumps({"ok": ok, "which": args.which, "steps": args.steps, "rc": f"{rc:#x}"}))
                    elif not args.quiet or not ok:
                        print(f"WHEEL {args.which} ({args.steps:+d}) -> rc={rc:#x}", file=(sys.stdout if ok else sys.stderr))
                    return 0 if ok else 1
                if args.command == "props":
                    ss = sess_p.sony_settings()
                    snap = ss.refresh()
                    if args.save_file is not None:
                        atomic_write_text(args.save_file, json.dumps(snap, indent=2) + "\n")
                    if args.diff_file is not None:
                        before = json.loads(args.diff_file.read_text(encoding="utf-8"))
                        print(json.dumps(diff_props(before, snap), indent=2))
                    elif args.all_props or args.writable:
                        if args.writable:
                            raw_props = filter_props_writable(ss.properties)
                            print(json.dumps({f"{k:#06x}": v for k, v in raw_props.items()}, indent=2, default=str))
                        else:
                            props_map = ss.decoded_properties()
                            decoded = {f"{k:#06x}": v.__dict__ if hasattr(v, "__dict__") else v for k, v in props_map.items()}
                            print(json.dumps(decoded, indent=2, default=str))
                    else:
                        print(json.dumps(snap, indent=2))
                    return 0
                if args.command == "wait-dial-cycle":
                    ss = sess_p.sony_settings()
                    ss.refresh()
                    init_mode = ss.properties.get(0x500E, {}).get("current")
                    deadline = time.monotonic() + max(1.0, float(args.timeout_s))
                    left = False
                    while time.monotonic() < deadline:
                        time.sleep(0.25)
                        ss.refresh()
                        cur_mode = ss.properties.get(0x500E, {}).get("current")
                        if not left and cur_mode != init_mode:
                            left = True
                        elif left and cur_mode == init_mode:
                            print(json.dumps({"ok": True, "mode": init_mode}) if args.json else f"DIAL_CYCLE_OK mode={init_mode}")
                            return 0
                    print(json.dumps({"ok": False, "error": "timeout", "initial_mode": init_mode, "left": left}) if args.json else "Timed out waiting for dial cycle.", file=(sys.stdout if args.json else sys.stderr))
                    return 1
                if args.command == "phys-peek":
                    pa = int(args.pa, 0)
                    ok_p, level_p, reason_p = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
                    if not ok_p:
                        if args.json:
                            print(json.dumps({"ok": False, "error": "policy_denied", "level": level_p, "pa": f"{pa:#x}", "len": args.length, "reason": reason_p}, indent=2))
                        else:
                            print(f"PHYS_PEEK_DENIED level={level_p} pa={pa:#x} len={args.length}: {reason_p}", file=sys.stderr)
                        return 2
                    data_p = sess_p.phys_peek(pa, args.length, width=args.width)
                    if args.json:
                        print(json.dumps({"ok": True, "transport": "ptp", "pa": f"{pa:#x}", "len": len(data_p), "width": args.width, "level": level_p, "hex": data_p.hex()}, indent=2))
                    else:
                        print(data_p.hex())
                    return 0
                if args.command == "phys-diff":
                    pa = int(args.pa, 0)
                    ok_p, level_p, reason_p = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
                    if not ok_p:
                        print(f"PHYS_PEEK_DENIED level={level_p}: {reason_p}", file=sys.stderr)
                        return 2
                    if args.baseline is not None:
                        base_b = bytes.fromhex(json.loads(args.baseline.read_text(encoding="utf-8"))["hex"])
                    else:
                        base_b = sess_p.phys_peek(pa, args.length, width=args.width)
                        time.sleep(max(0.0, args.wait))
                    cur_b = sess_p.phys_peek(pa, args.length, width=args.width)
                    diffs = [
                        {"off": f"+{i:#x}", "pa": f"{pa + i:#x}", "before": f"{base_b[i]:02x}", "after": f"{cur_b[i]:02x}"}
                        for i in range(min(len(base_b), len(cur_b)))
                        if base_b[i] != cur_b[i]
                    ]
                    print(json.dumps({"ok": True, "pa": f"{pa:#x}", "changed": len(diffs), "diffs": diffs}, indent=2))
                    return 0
                if args.command == "phys-watch":
                    pa = int(args.pa, 0)
                    ok_p, level_p, reason_p = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
                    if not ok_p:
                        print(f"PHYS_PEEK_DENIED level={level_p}: {reason_p}", file=sys.stderr)
                        return 2
                    prev_b: bytes | None = None
                    events_w: list[dict[str, Any]] = []
                    for i in range(max(1, args.count)):
                        cur_b = sess_p.phys_peek(pa, args.length, width=args.width)
                        if prev_b is not None and cur_b != prev_b:
                            ch = [
                                {"off": f"+{o:#x}", "before": f"{prev_b[o]:02x}", "after": f"{cur_b[o]:02x}"}
                                for o in range(min(len(prev_b), len(cur_b))) if prev_b[o] != cur_b[o]
                            ]
                            ev_w = {"poll": i, "ts_utc": utc_now_iso(), "changes": ch}
                            events_w.append(ev_w)
                            if not args.json:
                                print(json.dumps(ev_w), flush=True)
                        prev_b = cur_b
                        if i + 1 < args.count:
                            time.sleep(max(0.05, args.interval_ms / 1000.0))
                    if args.json:
                        print(json.dumps({"ok": True, "pa": f"{pa:#x}", "polls": args.count, "events": events_w}, indent=2))
                    return 0
                if args.command == "reg-dump":
                    prof = json.loads(args.profile.read_text(encoding="utf-8"))
                    entries_r = list(prof.get("registers", prof) if isinstance(prof, dict) else prof)
                    out_r: list[dict[str, Any]] = []
                    for ent in entries_r:
                        pa_r = int(str(ent["pa"]), 0)
                        ln_r = int(ent.get("len", 4))
                        w_r = int(ent.get("width", 4))
                        ok_r, lvl_r, rsn_r = check_phys_peek_policy(pa_r, ln_r, go_ahead=args.go_ahead)
                        if not ok_r:
                            out_r.append({"name": ent.get("name", f"{pa_r:#x}"), "pa": f"{pa_r:#x}", "ok": False, "error": f"policy_denied({lvl_r}): {rsn_r}"})
                            continue
                        b_r = sess_p.phys_peek(pa_r, ln_r, width=w_r)
                        out_r.append({"name": ent.get("name", f"{pa_r:#x}"), "pa": f"{pa_r:#x}", "ok": True, "hex": b_r.hex()})
                    print(json.dumps({"ok": all(e["ok"] for e in out_r), "registers": out_r}, indent=2))
                    return 0 if all(e["ok"] for e in out_r) else 2
                if args.command == "phys-ring":
                    pa = int(args.pa, 0)
                    ok_p, level_p, reason_p = check_phys_peek_policy(pa, args.length, go_ahead=args.go_ahead)
                    if not ok_p:
                        print(f"PHYS_PEEK_DENIED level={level_p}: {reason_p}", file=sys.stderr)
                        return 2
                    blob_r = sess_p.phys_peek(pa, args.length, width=4)
                    print(json.dumps({"ok": True, "pa": f"{pa:#x}", **decode_phys_ring(blob_r, args.format)}, indent=2))
                    return 0
                if args.command == "truncate":
                    return _emit_reply_or_err(sess_p.truncate_log(args.path), json_mode=args.json, quiet=args.quiet)
                if args.command == "sweep":
                    plan_obj = json.loads(args.plan.read_text(encoding="utf-8"))
                    rep_sw = run_sweep_plan(sess_p, plan_obj, out_dir=args.out_dir, state_file=args.state_file, auto_menu=auto_menu)
                    print(json.dumps(rep_sw, indent=2))
                    return 0 if rep_sw["ok"] else 1
                if args.command == "record":
                    rec_out = record_movie_clip(sess_p, args.duration)
                    ok_rec = bool(rec_out["ok"])
                    if ok_rec and args.pull_latest_dir is not None:
                        objs_r = sess_p.list_still_objects()
                        if objs_r:
                            h_r, nm_r, _sz_r = objs_r[-1]
                            rc_o, blob_o = sess_p.get_object(h_r)
                            if int(rc_o) == PTP_RC_OK and blob_o:
                                p_o = args.pull_latest_dir / (nm_r or f"clip_{h_r:08x}.mp4")
                                atomic_write_bytes(p_o, blob_o)
                                rec_out["saved"] = str(p_o)
                    print(json.dumps(rec_out, indent=2) if args.json else f"RECORD ok={ok_rec} duration={args.duration}s stop_attempts={rec_out['rec_prop_0xd21d']['stop_attempts']} d21d={rec_out['rec_prop_0xd21d']['after']}")
                    return 0 if ok_rec else 1
                if args.command == "prop-set":
                    ss = sess_p.sony_settings()
                    ss.apply(args.name, args.value)
                    print(json.dumps({"ok": True, "name": args.name, "value": args.value}) if args.json else f"PROP_SET {args.name}={args.value}")
                    return 0
                if args.command == "shell":
                    jsonl_mode = bool(args.jsonl or args.json)
                    had_err = False
                    while True:
                        try:
                            raw_ln = sys.stdin.readline()
                        except KeyboardInterrupt:
                            break
                        if not raw_ln:
                            break
                        ln = raw_ln.strip()
                        if not ln or ln.startswith("#"):
                            continue
                        if ln in ("quit", "exit"):
                            break
                        rec_s = _dispatch_session_line(sess_p, ln, auto_menu=auto_menu, wait_s=args.wait_s)
                        if not rec_s["ok"]:
                            had_err = True
                        if jsonl_mode:
                            print(json.dumps(rec_s), flush=True)
                        else:
                            tag = "OK" if rec_s["ok"] else "ERR"
                            stream = sys.stdout if rec_s["ok"] else sys.stderr
                            print(f"{tag} ({rec_s['elapsed_ms']:.0f}ms) {rec_s['reply']}", file=stream, flush=True)
                            if "data" in rec_s:
                                d = rec_s["data"]
                                print(json.dumps(d) if isinstance(d, (dict, list)) else str(d), flush=True)
                            if not rec_s["ok"] and rec_s.get("hint"):
                                print(f"HINT: {rec_s['hint']}", file=sys.stderr, flush=True)
                    return 1 if had_err else 0
                if args.command == "cmd":
                    return _emit_reply_or_err(sess_p.cmd([" ".join(args.text)]), json_mode=args.json, quiet=args.quiet)
                if args.command == "batch":
                    cmds = list(args.commands or [])
                    if args.stdin:
                        cmds.extend(ln.strip() for ln in sys.stdin if ln.strip() and not ln.strip().startswith("#"))
                    results_b: list[dict[str, Any]] = []
                    all_ok = True
                    for line in cmds:
                        rec_b = _dispatch_session_line(sess_p, line, auto_menu=auto_menu, wait_s=args.wait_s)
                        results_b.append(rec_b)
                        if not rec_b["ok"]:
                            all_ok = False
                        if not args.json:
                            print(f">>> {line}")
                            print(rec_b["reply"], file=(sys.stdout if rec_b["ok"] else sys.stderr))
                            if "data" in rec_b:
                                d = rec_b["data"]
                                print(json.dumps(d) if isinstance(d, (dict, list)) else str(d))
                            if not rec_b["ok"] and rec_b.get("hint"):
                                print(f"HINT: {rec_b['hint']}", file=sys.stderr)
                        if not rec_b["ok"] and args.fail_fast:
                            break
                    if args.json:
                        print(json.dumps({"ok": all_ok, "results": results_b}, indent=2))
                    return 0 if all_ok else 1
                if args.command == "mods":
                    res = sess_p.ui_cmd("mods", auto_menu=auto_menu, wait_s=1.0)
                    ok_m, rc_m, hint_m = parse_cmd_reply(res)
                    if not ok_m:
                        return _emit_reply_or_err(res, json_mode=args.json, quiet=args.quiet)
                    if not args.quiet:
                        print(res.strip(), file=sys.stderr)
                    txt = ""
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        txt = sess_p.read_channel(PL_CH_MODS).decode("utf-8", errors="replace").strip()
                        if txt:
                            break
                        time.sleep(0.1)
                    if not txt:
                        if args.json:
                            print(json.dumps({"ok": False, "rc": rc_m, "error": "mods.json empty"}, indent=2))
                        return 1
                    print(txt)
                    return 0
                if args.command in ("enable", "disable", "set"):
                    c = (
                        f"mod-on {args.mod}"
                        if args.command == "enable"
                        else (f"mod-off {args.mod}" if args.command == "disable" else f"mod-set {args.mod} {args.sub_idx} {args.val}")
                    )
                    return _emit_reply_or_err(sess_p.ui_cmd(c, auto_menu=auto_menu, wait_s=1.0), json_mode=args.json, quiet=args.quiet)
                if args.command == "push":
                    core_bytes_p = args.core.read_bytes() if args.core else None
                    eff_target = args.watch_target or infer_target_for_usb_pid(ptp_pid)
                    try:
                        st_pre_p = sess_p.get_status()
                        if check_warm_reboot(st_pre_p, args.state_file) and not args.quiet:
                            print("WARM_REBOOT_DETECTED", file=sys.stderr)
                    except Exception:
                        pass
                    timings_p: dict[str, float] = {}
                    with timed_step(timings_p, "push"):
                        res = sess_p.push_mod(
                            args.mod_path,
                            auto_on=not args.no_auto_on,
                            auto_menu=auto_menu,
                            strict_align8=args.strict_align8,
                            target=eff_target,
                            allow_old_core=args.allow_old_core,
                            core_bytes=core_bytes_p,
                            if_changed=args.if_changed,
                            unload_first=args.unload_first,
                            no_reload=args.no_reload,
                        )
                    rec_dig: str | None = None
                    if args.receipt is not None:
                        _, rec_dig = write_receipt(
                            args.receipt,
                            {
                                "ts_utc": utc_now_iso(),
                                "transport": "ptp",
                                "mod": str(args.mod_path),
                                "target": eff_target,
                                "result": res.strip(),
                                "elapsed_ms": timings_p.get("push", 0.0),
                            },
                        )
                    if args.json:
                        obj_p: dict[str, Any] = {
                            "ok": parse_cmd_reply(res)[0],
                            "transport": "ptp",
                            "mod": str(args.mod_path),
                            "reply": res.strip(),
                            "elapsed_ms": timings_p.get("push", 0.0),
                        }
                        if rec_dig is not None:
                            obj_p["receipt"] = str(args.receipt)
                            obj_p["receipt_sha256"] = rec_dig
                        print(json.dumps(obj_p, indent=2))
                    else:
                        print(res)
                        if rec_dig is not None:
                            print(f"RECEIPT sha256={rec_dig} saved={args.receipt}")
                    return 0 if parse_cmd_reply(res)[0] else 1
                if args.command == "uxc-push":
                    safe_name = validate_safe_rel_filename(args.uxc_path.name, suffixes=(".uxc", ".uxd"))
                    raw_uxc = args.uxc_path.read_bytes()
                    want_sha = hashlib.sha256(raw_uxc).hexdigest()
                    sess_p.upload_named_file(safe_name, raw_uxc, is_uxc=True)
                    r_res = sess_p.cmd([f"read /tmp_bt/mods/uxc/{safe_name} 0 {_PLU0_MAX_BYTES}"], wait_s=1.0)
                    if not parse_cmd_reply(r_res)[0]:
                        if args.json:
                            print(json.dumps({"ok": False, "error": "readback_cmd_failed", "name": safe_name, "reply": r_res.strip()}, indent=2))
                        else:
                            print(f"uxc-push readback failed for {safe_name}: {r_res.strip()!r}", file=sys.stderr)
                        return 1
                    rb = sess_p.read_channel(PL_CH_READ)
                    if not rb or hashlib.sha256(rb).hexdigest() != want_sha:
                        msg_u = (
                            f"uxc-push readback SHA-256 mismatch for {safe_name}; "
                            f"re-run `prism_link uxc-push {args.uxc_path}` (or delete /tmp_bt/mods/uxc/{safe_name} over Senser)."
                        )
                        if args.json:
                            print(json.dumps({"ok": False, "error": "sha256_mismatch", "name": safe_name, "hint": msg_u}, indent=2))
                        else:
                            print(msg_u, file=sys.stderr)
                        return 1
                    if args.json:
                        print(json.dumps({"ok": True, "name": safe_name, "bytes": len(raw_uxc), "sha256": want_sha}, indent=2))
                    else:
                        print(f"UXC_PUSHED name={safe_name} bytes={len(raw_uxc)} sha256={want_sha}")
                    return 0
                if args.command == "logs":
                    bm_off = 0
                    if args.since_bookmark is not None and args.since_bookmark.is_file():
                        try:
                            bm_off = int(args.since_bookmark.read_text(encoding="utf-8").strip() or "0")
                        except ValueError:
                            bm_off = 0
                    start_off = max(int(args.offset or 0), bm_off)
                    if args.mod_log:
                        safe_log = validate_safe_rel_filename(args.mod_log, suffixes=(".log", ".txt", ".json"))
                        try:
                            raw_log, total_sz = sess_p.read_file_chunked(
                                f"/tmp_bt/mods/{safe_log}",
                                offset=start_off,
                            )
                        except RuntimeError as exc:
                            print(str(exc), file=sys.stderr)
                            return 1
                    else:
                        seek_off = start_off
                        if args.tail is not None and not args.grep and start_off == 0:
                            try:
                                total_sz = sess_p.get_channel_size(PL_CH_LOADER_LOG)
                                seek_off = max(0, total_sz - max(4096, args.tail * 256))
                            except Exception:
                                total_sz = 0
                        else:
                            total_sz = 0
                        raw_log = sess_p.read_channel(PL_CH_LOADER_LOG, offset=seek_off)
                        if total_sz == 0:
                            total_sz = seek_off + len(raw_log)
                    if args.since_bookmark is not None:
                        atomic_write_text(args.since_bookmark, f"{max(start_off, total_sz)}\n")
                    if args.json:
                        txt_out = (
                            _filter_text_lines(raw_log.decode("utf-8", errors="replace"), tail=args.tail, grep=args.grep)
                            if (args.tail is not None or args.grep)
                            else raw_log.decode("utf-8", errors="replace")
                        )
                        print(json.dumps({"ok": True, "source": args.mod_log or "mod_loader.log", "offset": start_off, "total": total_sz, "text": txt_out}, indent=2))
                    elif args.tail is not None or args.grep:
                        txt_log = _filter_text_lines(
                            raw_log.decode("utf-8", errors="replace"), tail=args.tail, grep=args.grep
                        )
                        print(txt_log)
                    else:
                        sys.stdout.buffer.write(raw_log)
                    return 0
                if args.command == "liveview":
                    if args.burst and args.burst > 1:
                        frames: list[bytes] = []
                        t0_b = time.monotonic()
                        for bi in range(args.burst):
                            jpg_b = sess_p.get_liveview_jpeg_retry(wait_s=args.wait_s, retry=args.retry)
                            if jpg_b is not None:
                                frames.append(jpg_b)
                                if args.out_dir is not None:
                                    atomic_write_bytes(args.out_dir / f"frame_{bi:03d}.jpg", jpg_b)
                            if bi + 1 < args.burst and args.interval_ms > 0:
                                time.sleep(args.interval_ms / 1000.0)
                        rep_lv = analyze_liveview_burst(frames, elapsed_s=time.monotonic() - t0_b, check_seams=args.check_seams)
                        print(json.dumps({"ok": bool(frames), **rep_lv}, indent=2))
                        return 0 if frames else 1
                    jpeg = sess_p.get_liveview_jpeg_retry(wait_s=args.wait_s, retry=args.retry)
                    if jpeg is None:
                        print("No live-view JPEG frame returned.", file=sys.stderr)
                        return 1
                    if args.check_seams:
                        rep_lv = analyze_liveview_burst([jpeg], check_seams=True)
                        if args.out is not None:
                            atomic_write_bytes(args.out, jpeg)
                        print(json.dumps({"ok": True, "bytes": len(jpeg), "saved": str(args.out) if args.out else None, **rep_lv}, indent=2))
                        return 0
                    return _emit_binary_or_save(jpeg, args.out, "jpeg", json_mode=args.json)
                if args.command == "composite":
                    jpeg = sess_p.get_liveview_jpeg()
                    if jpeg is None:
                        print("No live-view JPEG frame returned.", file=sys.stderr)
                        return 1
                    osd = sess_p.capture_shot_buf(wait_s=2.0)
                    png = alpha_composite_osd_over_liveview(jpeg, osd)
                    return _emit_binary_or_save(png, args.out, "composite_png", json_mode=args.json)
                if args.command == "shoot":
                    rcs = sess_p.shoot_still(s2_hold_s=max(0.25, args.wait_s))
                    ok_sh = all(r == PTP_RC_OK for r in rcs.values())
                    if args.json:
                        print(json.dumps({"ok": ok_sh, **{k: f"{v:#x}" for k, v in rcs.items()}}, indent=2))
                    else:
                        print("SHOOT " + " ".join(f"{k}={v:#x}" for k, v in rcs.items()))
                    return 0 if ok_sh else 1
                if args.command == "pull-latest":
                    from tools.research.filmsim_auto_eval import _parse_ptp_object_filename, _read_ptp_object_chunked

                    objs = sess_p.list_still_objects()
                    if not objs:
                        if args.json:
                            print(json.dumps({"ok": False, "error": "no_objects"}, indent=2))
                        else:
                            print("No storage objects found over PC Remote PTP.", file=sys.stderr)
                        return 1
                    handle, name, sz = objs[-1]
                    if not name:
                        rc_i, i_data = sess_p.wire.send_read(PTP_OC_GET_OBJECT_INFO, [handle])
                        if int(rc_i) == PTP_RC_OK and i_data:
                            name = _parse_ptp_object_filename(i_data)
                    if sess_p.client is not None:
                        rc_o, blob = _read_ptp_object_chunked(sess_p.client, handle)
                    else:
                        rc_o, blob = sess_p.get_object(handle)
                    if int(rc_o) != PTP_RC_OK or not blob:
                        if args.json:
                            print(json.dumps({"ok": False, "error": "get_object_failed", "handle": f"{handle:#x}", "rc": _fmt_ptp_rc(int(rc_o))}, indent=2))
                        else:
                            print(f"GetObject({handle:#x} {name}) failed rc={_fmt_ptp_rc(int(rc_o))}", file=sys.stderr)
                        return 1
                    default_dir = ROOT / "artifacts" / "tests" / "prism-link-session"
                    out_p = args.out or (default_dir / (name or f"object_{handle:08x}.bin"))
                    atomic_write_bytes(out_p, blob)
                    digest_o = hashlib.sha256(blob).hexdigest()
                    if args.json:
                        print(json.dumps({"ok": True, "handle": f"{handle:#x}", "name": name, "bytes": len(blob), "expected": sz, "sha256": digest_o, "saved": str(out_p)}, indent=2))
                    else:
                        print(f"PULLED handle={handle:#x} name={name} bytes={len(blob)} expected={sz} sha256={digest_o} saved={out_p}")
                    return 0
                if args.command == "preflight":
                    st = sess_p.get_status()
                    mem_txt = sess_p.read_file("/proc/meminfo", 0, 4096).decode("utf-8", errors="replace")
                    mounts_txt = sess_p.read_file("/proc/mounts", 0, 4096).decode("utf-8", errors="replace")
                    return _run_health_check(
                        transport="qemu" if args.qemu_socket is not None else "ptp",
                        st=st,
                        mem_txt=mem_txt,
                        mounts_txt=mounts_txt,
                        state_file=args.state_file,
                        full=True,
                        pid_label="ptp_pid",
                        pid_value=ptp_pid,
                        json_mode=args.json,
                        quiet=args.quiet,
                        doctor_mode=False,
                    )
                if args.command == "snapshot-bundle":
                    out_dir = args.out or (ROOT / "artifacts" / "tests" / "prism-link-session" / f"bundle-{int(time.time())}")
                    out_dir.mkdir(parents=True, exist_ok=True)
                    hashes: dict[str, str] = {}
                    errors_sb: dict[str, str] = {}
                    r_st = sess_p.cmd(["status"], wait_s=1.0)
                    if parse_cmd_reply(r_st)[0]:
                        st_b = sess_p.read_channel(PL_CH_STATUS)
                        atomic_write_bytes(out_dir / "status.json", st_b)
                        hashes["status.json"] = hashlib.sha256(st_b).hexdigest()
                        try:
                            if check_warm_reboot(json.loads(st_b.decode("utf-8", errors="replace")), args.state_file) and not args.quiet:
                                print("WARM_REBOOT_DETECTED", file=sys.stderr)
                        except Exception:
                            pass
                    else:
                        errors_sb["status.json"] = r_st.strip()
                    r_mp = sess_p.cmd(["maps"], wait_s=1.5)
                    if parse_cmd_reply(r_mp)[0]:
                        mp_b = sess_p.read_channel(PL_CH_MAPS)
                        atomic_write_bytes(out_dir / "maps.txt", mp_b)
                        hashes["maps.txt"] = hashlib.sha256(mp_b).hexdigest()
                    else:
                        errors_sb["maps.txt"] = r_mp.strip()
                    r_md = sess_p.ui_cmd("mods", auto_menu=auto_menu, wait_s=1.0)
                    if parse_cmd_reply(r_md)[0]:
                        md_b = sess_p.read_channel(PL_CH_MODS)
                        atomic_write_bytes(out_dir / "mods.json", md_b)
                        hashes["mods.json"] = hashlib.sha256(md_b).hexdigest()
                    else:
                        errors_sb["mods.json"] = r_md.strip()
                    try:
                        sh_b = sess_p.capture_shot_buf(wait_s=2.0)
                    except RuntimeError as exc:
                        sh_b = b""
                        errors_sb["osd.bin"] = str(exc)
                    if sh_b:
                        atomic_write_bytes(out_dir / "osd.bin", sh_b)
                        hashes["osd.bin"] = hashlib.sha256(sh_b).hexdigest()
                    lv = sess_p.get_liveview_jpeg()
                    if lv:
                        atomic_write_bytes(out_dir / "liveview.jpg", lv)
                        hashes["liveview.jpg"] = hashlib.sha256(lv).hexdigest()
                    for proc_name, fname in (("/proc/uptime", "uptime.txt"), ("/proc/udm/dmm_units", "dmm_units.txt"), ("/proc/udm/dmm_extents", "dmm_extents.txt")):
                        r = sess_p.cmd([f"read {proc_name} 0 65536"], wait_s=1.0)
                        if parse_cmd_reply(r)[0]:
                            pb = sess_p.read_channel(PL_CH_READ)
                            atomic_write_bytes(out_dir / fname, pb)
                            hashes[fname] = hashlib.sha256(pb).hexdigest()
                        else:
                            errors_sb[fname] = r.strip()
                    manifest_p, m_sha = write_receipt(
                        out_dir / "manifest.json",
                        {"ts_utc": utc_now_iso(), "transport": "ptp", "files": hashes, "errors": errors_sb},
                    )
                    if args.json:
                        print(json.dumps({"ok": "status.json" in hashes, "dir": str(out_dir), "files": hashes, "errors": errors_sb, "manifest_sha256": m_sha}, indent=2))
                    else:
                        print(f"BUNDLE_SAVED dir={out_dir} files={len(hashes)} manifest_sha256={m_sha}")
                    return 0 if "status.json" in hashes else 1
                if args.command == "maps":
                    rep_mp = sess_p.cmd(["maps"], wait_s=1.5)
                    ok_mp, _rc_mp, hint_mp = parse_cmd_reply(rep_mp)
                    if not ok_mp:
                        return _emit_reply_or_err(rep_mp, json_mode=args.json, quiet=args.quiet)
                    if not args.quiet:
                        print(rep_mp.strip(), file=sys.stderr)
                    data = sess_p.read_channel(PL_CH_MAPS)
                    if args.out:
                        return _emit_binary_or_save(data, args.out, "maps", json_mode=args.json)
                    txt_mp = data.decode("utf-8", errors="replace")
                    if args.summary:
                        from tools.camera_telemetry import parse_im_maps

                        parsed_mp = parse_im_maps(txt_mp)
                        print(json.dumps(parsed_mp, indent=2))
                    elif args.json:
                        print(json.dumps({"ok": True, "text": _filter_text_lines(txt_mp, grep=args.maps_filter)}, indent=2))
                    else:
                        print(_filter_text_lines(txt_mp, grep=args.maps_filter))
                    return 0
                if args.command == "peek":
                    va_p = int(args.va, 0)
                    rep_pk = sess_p.cmd([f"peek {va_p:#x} {args.length}"])
                    ok_pk, _rc_pk, hint_pk = parse_cmd_reply(rep_pk)
                    if not ok_pk:
                        return _emit_reply_or_err(rep_pk, json_mode=args.json, quiet=args.quiet)
                    if not args.quiet:
                        print(rep_pk.strip(), file=sys.stderr)
                    data = sess_p.read_channel(PL_CH_PEEK)
                    sym_val: str | None = None
                    if args.symbolicate:
                        try:
                            maps_txt = sess_p.get_maps()
                            body_hint = infer_target_for_usb_pid(ptp_pid)
                            sym_val = _symbolicate_lines(maps_txt, [va_p], body=body_hint).get(va_p)
                            if sym_val and not args.json:
                                print(f"# {va_p:#010x} -> {sym_val}")
                        except Exception:
                            pass
                    if args.out:
                        return _emit_binary_or_save(data, args.out, "bytes", json_mode=args.json)
                    if args.json:
                        obj_pk: dict[str, Any] = {"ok": True, "va": f"{va_p:#x}", "length": len(data), "hex": data.hex()}
                        if sym_val:
                            obj_pk["symbol"] = sym_val
                        print(json.dumps(obj_pk, indent=2))
                    elif args.fmt == "words":
                        print(format_peek_words(data, va_p))
                    elif args.fmt == "hexdump":
                        print(format_peek_hexdump(data, va_p))
                    else:
                        print(data.hex())
                    return 0
                if args.command == "diff":
                    va = int(args.va, 0)
                    before = sess_p.peek(va, args.length)
                    time.sleep(args.wait)
                    after = sess_p.peek(va, args.length)
                    diffs = format_diff(before, after, va)
                    if args.symbolicate and diffs:
                        try:
                            body_hint = infer_target_for_usb_pid(ptp_pid)
                            diffs = _annotate_diff_lines(diffs, sess_p.get_maps(), body=body_hint)
                        except Exception:
                            pass
                    if args.json:
                        print(json.dumps({"ok": True, "va": f"{va:#x}", "length": args.length, "diffs": diffs}, indent=2))
                    else:
                        print("\n".join(diffs) if diffs else "NO_CHANGES")
                    return 0
                if args.command == "watch":
                    va = int(args.va, 0)
                    prev = sess_p.peek(va, args.length)
                    samples_w: list[dict[str, Any]] = []
                    maps_cache = ""
                    body_hint = infer_target_for_usb_pid(ptp_pid)
                    for idx in range(args.count):
                        time.sleep(args.interval)
                        cur = sess_p.peek(va, args.length)
                        diffs = format_diff(prev, cur, va)
                        if getattr(args, "symbolicate", False) and diffs:
                            if not maps_cache:
                                try:
                                    maps_cache = sess_p.get_maps()
                                except Exception:
                                    pass
                            diffs = _annotate_diff_lines(diffs, maps_cache, body=body_hint)
                        if args.json:
                            samples_w.append({"step": idx + 1, "diffs": diffs})
                        else:
                            print(f"[{idx + 1}/{args.count}] " + ("; ".join(diffs) if diffs else "NO_CHANGES"))
                        prev = cur
                    if args.json:
                        print(json.dumps({"ok": True, "va": f"{va:#x}", "length": args.length, "samples": samples_w}, indent=2))
                    return 0
                if args.command == "read":
                    rep_rd = sess_p.cmd([f"read {args.path} {args.offset} {args.length}"])
                    ok_rd, _rc_rd, hint_rd = parse_cmd_reply(rep_rd)
                    if not args.quiet or not ok_rd:
                        print(rep_rd.strip(), file=sys.stderr)
                        if not ok_rd and hint_rd:
                            print(f"HINT: {hint_rd}", file=sys.stderr)
                    if not ok_rd:
                        return 1
                    return _emit_binary_or_save(sess_p.read_channel(PL_CH_READ), args.out, "bytes", json_mode=args.json)
                if args.command == "ui-ping":
                    return _emit_reply_or_err(sess_p.ui_cmd("ui-ping", auto_menu=auto_menu, wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                if args.command == "crash-guard":
                    return _emit_reply_or_err(sess_p.cmd([f"crash-guard {args.state}"], wait_s=1.0), json_mode=args.json, quiet=args.quiet)
                if args.command == "flight":
                    if args.clear:
                        return _emit_reply_or_err(sess_p.cmd(["flight clear"], wait_s=1.0), json_mode=args.json, quiet=args.quiet)
                    rep_fl = sess_p.cmd(["flight"], wait_s=1.0)
                    ok_fl, rc_fl, hint_fl = parse_cmd_reply(rep_fl)
                    if not ok_fl:
                        return _emit_reply_or_err(rep_fl, json_mode=args.json, quiet=args.quiet)
                    txt_fl = sess_p.read_channel(PL_CH_FLIGHT).decode("utf-8", errors="replace")
                    if args.json:
                        entries = parse_flight_lines(txt_fl)
                        print(json.dumps({
                            "ok": True,
                            "rc": rc_fl,
                            "reply": rep_fl.strip(),
                            "count": len(entries),
                            "entries": entries,
                            "text": txt_fl,
                        }, indent=2))
                    else:
                        if not args.quiet:
                            print(rep_fl.strip(), file=sys.stderr)
                            if hint_fl:
                                print(f"HINT: {hint_fl}", file=sys.stderr)
                        print(txt_fl, end="" if txt_fl.endswith("\n") else "\n")
                    return 0
                if args.command in ("klog", "tmonitor"):
                    src = "/proc/klog" if args.command == "klog" else "/proc/tmonitor"
                    blob = _chunked_read_proc(sess_p.read_file, src)
                    return _emit_proc_dump(
                        blob,
                        source=src,
                        tail=args.tail,
                        out_path=args.out,
                        scan_flags=(args.command == "klog"),
                        prev_boot=(args.command == "klog" and args.prev_boot),
                        json_mode=args.json,
                    )
                if args.command == "crash-bundle":
                    def _ptp_maps() -> bytes:
                        rep_m = sess_p.cmd(["maps"], wait_s=1.5)
                        if parse_cmd_reply(rep_m)[0]:
                            return sess_p.read_channel(PL_CH_MAPS)
                        return _chunked_read_proc(sess_p.read_file, "/proc/self/maps")
                    def _ptp_flight() -> bytes:
                        rep_f = sess_p.cmd(["flight"], wait_s=1.0)
                        if parse_cmd_reply(rep_f)[0]:
                            return sess_p.read_channel(PL_CH_FLIGHT)
                        return b""
                    return _collect_and_write_crash_bundle(
                        read_bytes_fn=lambda p: _chunked_read_proc(sess_p.read_file, p),
                        get_status_fn=sess_p.get_status,
                        get_maps_fn=_ptp_maps,
                        out_dir=args.out,
                        transport="qemu" if args.qemu_socket is not None else "ptp",
                        json_mode=args.json,
                        flight_fn=_ptp_flight,
                    )
                if args.command == "trace":
                    return _run_ptp_trace(
                        sess_p,
                        interval_s=args.interval,
                        duration_s=args.duration,
                        count=args.count,
                        out_path=args.out,
                        collect_events=args.events,
                        proc_every=args.proc_every,
                        json_mode=args.json,
                        quiet=args.quiet,
                    )
                if args.command == "watchd":
                    if args.action == "report":
                        blob = _chunked_read_proc(sess_p.read_file, "/tmp_bt/prism/freeze_report.txt")
                        return _emit_proc_dump(
                            blob,
                            source="/tmp_bt/prism/freeze_report.txt",
                            out_path=args.out,
                            json_mode=args.json,
                        )
                    def _ptp_try_read(path: str, n: int) -> bytes | None:
                        try:
                            return sess_p.read_file(path, 0, n)
                        except Exception:
                            return None
                    pid_b = _ptp_try_read("/tmp_bt/prism/watchd.pid", 64)
                    st_b = _ptp_try_read("/tmp_bt/prism/watchd.status", 512)
                    hb_b = _ptp_try_read("/tmp_bt/prism/hb.bin", 64)
                    fr_b = _ptp_try_read("/tmp_bt/prism/freeze_report.txt", 64)
                    return _emit_watchd_status(
                        transport="qemu" if args.qemu_socket is not None else "ptp",
                        pid_txt=pid_b.decode("utf-8", errors="replace") if pid_b else None,
                        status_txt=st_b.decode("utf-8", errors="replace") if st_b else None,
                        hb_raw=hb_b,
                        freeze_present=bool(fr_b),
                        json_mode=args.json,
                    )
                if args.command == "widget":
                    return _emit_reply_or_err(sess_p.ui_cmd(f"widget {args.grp} {args.lay} {args.wid}", auto_menu=auto_menu), json_mode=args.json, quiet=args.quiet)
                if args.command == "emit":
                    return _emit_reply_or_err(sess_p.ui_cmd(f"emit {args.event_hex} {args.type} {args.flag}", auto_menu=auto_menu), json_mode=args.json, quiet=args.quiet)
                if args.command == "tap":
                    return _emit_reply_or_err(sess_p.ui_cmd(f"tap {args.x} {args.y}", auto_menu=auto_menu), json_mode=args.json, quiet=args.quiet)
                if args.command == "dump":
                    return _emit_reply_or_err(sess_p.cmd(["dump"], wait_s=3.0), json_mode=args.json, quiet=args.quiet)
                if args.command == "prepare-off":
                    return _emit_reply_or_err(sess_p.ui_cmd("prepare-off", auto_menu=auto_menu, wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                if args.command == "reload":
                    if args.mod != "all":
                        check_mod_allowed(Path(args.mod))
                    line = "reload" if args.mod == "all" else f"reload {args.mod}"
                    return _emit_reply_or_err(sess_p.ui_cmd(line, auto_menu=auto_menu, wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                if args.command == "unload-all":
                    return _emit_reply_or_err(sess_p.ui_cmd("unload-all", auto_menu=auto_menu, wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                if args.command == "hud":
                    return _emit_reply_or_err(sess_p.cmd([f"hud {args.mode}"]), json_mode=args.json, quiet=args.quiet)
                if args.command == "keypad":
                    return _emit_reply_or_err(sess_p.cmd([f"keypad {args.action}"]), json_mode=args.json, quiet=args.quiet)
                if args.command == "breadcrumbs":
                    return _emit_reply_or_err(sess_p.cmd([f"breadcrumbs {args.action}"]), json_mode=args.json, quiet=args.quiet)
                if args.command == "debugger":
                    if args.bin is not None:
                        print("Note: --bin staging is only supported over Senser (MSC mode).", file=sys.stderr)
                        return 2
                    return _emit_reply_or_err(sess_p.cmd([f"debugger {args.action}"]), json_mode=args.json, quiet=args.quiet)
                if args.command == "events":
                    rep_ev = sess_p.cmd([f"events {args.action}"])
                    ok_ev, _rc_ev, hint_ev = parse_cmd_reply(rep_ev)
                    if args.action == "flush":
                        if not ok_ev:
                            return _emit_reply_or_err(rep_ev, json_mode=args.json, quiet=args.quiet)
                        if not args.quiet:
                            print(rep_ev.strip(), file=sys.stderr)
                        ev_txt = sess_p.read_channel(PL_CH_EVENTS).decode("utf-8", errors="replace")
                        filt_ev = _filter_text_lines(ev_txt, tail=args.tail, kind=args.kind)
                        if args.json:
                            print(json.dumps({"ok": True, "events": filt_ev.splitlines()}, indent=2))
                        else:
                            print(filt_ev)
                        return 0
                    return _emit_reply_or_err(rep_ev, json_mode=args.json, quiet=args.quiet)
                if args.command == "usb":
                    want_dbg = bool(args.apply and args.debugger and args.mode == "msc")
                    if args.apply and args.mode == "msc" and not args.force:
                        rep_wm = sess_p.ui_cmd("mods", auto_menu=False, wait_s=1.0, silent_wait_s=0.6)
                        if parse_cmd_reply(rep_wm)[0]:
                            try:
                                mods_info = json.loads(
                                    sess_p.read_channel(PL_CH_MODS).decode("utf-8", errors="replace")
                                )
                            except Exception:
                                mods_info = {}
                            mod_rows = mods_info.get("mods", []) if isinstance(mods_info, dict) else []
                            if any(
                                str(m.get("name", "")).lower() == "wifisync" and bool(m.get("on"))
                                for m in mod_rows
                                if isinstance(m, dict)
                            ):
                                msg_wf = (
                                    "WiFiSync is ON; disable WiFiSync before switching USB to MSC "
                                    "to avoid CUsbSvc::unregisterGadget crash (E2600016). "
                                    "Pass --force to override."
                                )
                                if args.json:
                                    print(json.dumps({"ok": False, "error": "usb_wifi_active", "detail": msg_wf}, indent=2))
                                else:
                                    print(f"Error: {msg_wf}", file=sys.stderr)
                                return 1
                    line = f"usb {args.mode} apply dbg" if want_dbg else (f"usb {args.mode} apply" if args.apply else f"usb {args.mode}")
                    rep_u = ""
                    interrupted = False
                    if args.apply:
                        try:
                            rep_u = sess_p.cmd([line], wait_s=1.5)
                        except Exception as exc:
                            interrupted = True
                            if not args.quiet:
                                print(f"Note: PTP reply interrupted during USB switch ({exc}).", file=sys.stderr)
                        if not interrupted:
                            ok_u, _rc_u, _hint_u = parse_cmd_reply(rep_u)
                            if not ok_u:
                                return _emit_reply_or_err(rep_u, json_mode=args.json, quiet=args.quiet)
                            if not args.quiet:
                                print(rep_u.strip(), file=sys.stderr if args.json else sys.stdout)
                    else:
                        return _emit_reply_or_err(sess_p.cmd([line], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                    if args.apply and not args.no_wait:
                        sess_p.close()
                        want = "ptp" if args.mode == "pcremote" else ("msc" if args.mode == "msc" else None)
                        if want is not None:
                            found = _wait_for_usb_mode(want, timeout_s=args.wait_s)
                            if found is None:
                                if args.json:
                                    print(json.dumps({"ok": False, "error": "usb_enum_timeout", "want": want}, indent=2))
                                else:
                                    print(f"Timed out waiting for {want} USB enumeration.", file=sys.stderr)
                                return 1
                            dbg_ok: bool | None = None
                            mounted_disks: list[str] | None = None
                            if want_dbg:
                                if sys.platform == "darwin":
                                    _cl_unmount_sony_disks()
                                time.sleep(1.5)
                                dbg_ok = _wait_debugger_ping(timeout_s=8.0, host=args.dbg_host, port=args.dbg_port, socket_path=args.dbg_socket)
                            elif want == "msc" and sys.platform == "darwin":
                                mounted_disks = _cl_mount_sony_disks()
                            if args.receipt is not None:
                                write_receipt(
                                    args.receipt,
                                    {
                                        "ts_utc": utc_now_iso(),
                                        "transport": "ptp",
                                        "mode": args.mode,
                                        "debugger": want_dbg,
                                        "debugger_verified": dbg_ok,
                                        "mounted_disks": mounted_disks,
                                        "pid": f"{found:#06x}",
                                    },
                                )
                            if args.json:
                                payload_u: dict[str, Any] = {"ok": True if (dbg_ok is not False) else False, "kind": want, "pid": f"{found:#06x}", "debugger": dbg_ok}
                                if mounted_disks is not None:
                                    payload_u["mounted_disks"] = mounted_disks
                                print(json.dumps(payload_u, indent=2))
                            elif want_dbg:
                                print(f"USB_MODE_SWITCHED kind={want} pid={found:#06x} debugger={'armed' if dbg_ok else 'unverified'}")
                            else:
                                print(f"USB_MODE_SWITCHED kind={want} pid={found:#06x}")
                            return 0 if (dbg_ok is not False) else 1
                    elif args.json:
                        print(json.dumps({"ok": True, "reply": rep_u.strip(), "interrupted": interrupted}, indent=2))
                    return 0
                if args.command == "teardown":
                    pre: dict[str, Any] = {}
                    post: dict[str, Any] = {}
                    res = ""
                    try:
                        r_pre = sess_p.cmd(["status"], wait_s=1.0)
                        if parse_cmd_reply(r_pre)[0]:
                            pre = json.loads(sess_p.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
                        else:
                            pre = {"error": r_pre.strip()}
                    except Exception as exc:
                        pre = {"error": f"{type(exc).__name__}: {exc}"}
                    try:
                        res = sess_p.ui_cmd("prepare-off", auto_menu=auto_menu, wait_s=1.5)
                    except Exception as exc:
                        res = f"ERR_PREPARE_OFF {type(exc).__name__}: {exc}"
                    try:
                        r_post = sess_p.cmd(["status"], wait_s=1.0)
                        if parse_cmd_reply(r_post)[0]:
                            post = json.loads(sess_p.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
                        else:
                            post = {"error": r_post.strip()}
                    except Exception as exc:
                        post = {"error": f"{type(exc).__name__}: {exc}"}
                    rebooted = _compare_reboot(pre, post)
                    out_path = args.receipt or (ROOT / "artifacts" / "tests" / "prism-link-session" / f"teardown-{int(time.time())}.json")
                    _, digest = write_receipt(
                        out_path,
                        {
                            "ts_utc": utc_now_iso(),
                            "transport": "ptp",
                            "tmp_bt_cleanup": "n/a_over_ptp",
                            "pre": pre,
                            "post": post,
                            "prepare_off_result": res.strip(),
                            "warm_reboot_detected": rebooted,
                        },
                    )
                    ok_td = rebooted is False
                    if args.json:
                        print(json.dumps({"ok": ok_td, "sha256": digest, "warm_reboot": rebooted, "saved": str(out_path)}, indent=2))
                    else:
                        print(f"TEARDOWN_DONE sha256={digest} warm_reboot={rebooted} saved={out_path}")
                    return 0 if ok_td else 1
                if args.command == "shot":
                    if (args.half or args.ram) and not args.buf:
                        print(
                            "shot --half/--ram write files to /tmp_bt and require Senser (MSC); "
                            "over PC Remote use `shot --buf` (zero-tmpfs RGBA PNG).",
                            file=sys.stderr,
                        )
                        return 2
                    data = sess_p.capture_shot_buf(wait_s=2.0)
                    payload, fmt = save_shot_output(data, args.out, raw_ppm=args.ppm)
                    if args.out is not None:
                        if args.json:
                            print(json.dumps({"ok": True, "saved": str(args.out), "bytes": len(payload), "format": fmt}))
                        else:
                            print(f"SAVED {args.out} ({len(payload)} B, {fmt})")
                        return 0
                    return _emit_binary_or_save(payload, None, fmt, json_mode=args.json)
                if args.command == "selftest":
                    rep_st = sess_p.cmd(["selftest"], wait_s=1.5)
                    ok_st, rc_st, hint_st = parse_cmd_reply(rep_st)
                    if not ok_st:
                        return _emit_reply_or_err(rep_st, json_mode=args.json, quiet=args.quiet)
                    if not args.quiet:
                        print(rep_st.strip(), file=sys.stderr)
                    st_txt = sess_p.read_channel(PL_CH_SELFTEST).decode("utf-8", errors="replace")
                    if args.json:
                        print(json.dumps({"ok": True, "rc": rc_st, "text": st_txt}, indent=2))
                    else:
                        print(st_txt)
                    return 0
                print(f"Command {args.command!r} is not mapped over PTP.", file=sys.stderr)
                return 2
            finally:
                sess_p.close()

    if args.command in _PTP_ONLY_COMMANDS:
        print(f"Command {args.command!r} requires PC Remote PTP (--ptp or --qemu-socket).", file=sys.stderr)
        return 2
    if args.command == "push" and args.watch:
        print("Use --ptp or flash_ram_fast --watch for watch loops.", file=sys.stderr)
        return 2
    if args.command == "stage":
        pre_core_path = args.core or _default_core_for_msc_pid(msc_pid)
        if pre_core_path is None or not pre_core_path.is_file():
            body_name = _default_target_for_msc_pid(msc_pid)
            print(
                f"Missing core.bin for {body_name}; pass --core <path> "
                f"(build via `tools/native_camera/mlv2/build_macos.sh` or `build_wsl.sh`).",
                file=sys.stderr,
            )
            return 2

    with _host_lock(), _temporary_msc_winusb_swap(msc_pid, enabled=not args.no_driver_swap):
        sess = _open_senser(msc_pid)
        try:
            if args.command == "status":
                rep_st = _senser_cmd(sess, ["status"])
                ok_st, _rc_st, hint_st = parse_cmd_reply(rep_st)
                if not ok_st:
                    return _emit_reply_or_err(rep_st, json_mode=args.json, quiet=args.quiet)
                txt = _senser_read_text(sess, PL_STATUS)
                st = json.loads(txt)
                rebooted = check_warm_reboot(st, args.state_file)
                if rebooted and not args.quiet:
                    print("WARM_REBOOT_DETECTED", file=sys.stderr)
                out_obj = _format_status_brief(st) if args.brief else st
                print(json.dumps(out_obj, indent=2))
                return 1 if rebooted else 0
            if args.command == "cmd":
                return _emit_reply_or_err(_senser_cmd(sess, [" ".join(args.text)]), json_mode=args.json, quiet=args.quiet)
            if args.command == "mods":
                rep_m = _senser_cmd(sess, ["mods"])
                ok_m, rc_m, hint_m = parse_cmd_reply(rep_m)
                if not ok_m:
                    return _emit_reply_or_err(rep_m, json_mode=args.json, quiet=args.quiet)
                if not args.quiet:
                    print(rep_m.strip(), file=sys.stderr)
                st, data = _senser_read_bytes(sess, PL_MODS_JSON)
                if st == 0 and data:
                    print(data.decode("utf-8", errors="replace"))
                    return 0
                if args.json:
                    print(json.dumps({"ok": False, "rc": rc_m, "error": f"mods.json read status=0x{st:08x}"}, indent=2))
                return 1
            if args.command == "enable":
                return _emit_reply_or_err(_senser_cmd(sess, [f"mod-on {args.mod}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "disable":
                return _emit_reply_or_err(_senser_cmd(sess, [f"mod-off {args.mod}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "set":
                return _emit_reply_or_err(_senser_cmd(sess, [f"mod-set {args.mod} {args.sub_idx} {args.val}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "push":
                check_mod_allowed(args.mod_path)
                try:
                    st_pre_s, raw_pre_s = _senser_read_bytes(sess, PL_STATUS)
                    if st_pre_s == 0 and raw_pre_s:
                        if check_warm_reboot(json.loads(raw_pre_s.decode("utf-8", errors="replace")), args.state_file) and not args.quiet:
                            print("WARM_REBOOT_DETECTED", file=sys.stderr)
                except Exception:
                    pass
                live_core: bytes | None = args.core.read_bytes() if args.core else None
                if live_core is None:
                    try:
                        st_lc, raw_lc = _senser_read_bytes(sess, "/tmp_bt/mlv2/core.bin")
                        if st_lc == 0 and raw_lc:
                            live_core = raw_lc
                    except Exception:
                        live_core = None
                push_target = args.watch_target or _default_target_for_msc_pid(msc_pid)
                all_paths, _auto_deps = resolve_mod_dependencies([args.mod_path], target_id=args.watch_target, deps_first=True)
                reload_cmds: list[str] = []
                mod_names: list[str] = []
                last_sha = ""
                for p in all_paths:
                    if live_core is not None:
                        check_core_gate(p, live_core, target=push_target, allow_old_core=args.allow_old_core)
                    mod_bytes, _info = prepare_mod_bytes(p, auto_on=not args.no_auto_on, strict_align8=args.strict_align8)
                    dst = f"/tmp_bt/mods/{p.name}"
                    try:
                        last_sha = _senser_write_verified(sess, dst, mod_bytes, p.name)
                    except RuntimeError as exc:
                        if args.json:
                            print(json.dumps({"ok": False, "error": "readback_mismatch", "mod": p.name, "detail": str(exc)}, indent=2))
                        else:
                            print(f"push failed: {exc}", file=sys.stderr)
                        return 1
                    reload_cmds.append(f"reload {p.name}")
                    mod_names.append(p.name)
                try:
                    sess.j_delete(senser_path("/tmp_bt/mlv2/reload.result"))
                except Exception:
                    pass
                res = _senser_cmd(sess, reload_cmds, wait_s=1.5)
                ok_push, _rc_p, hint_p = parse_cmd_reply(res)
                if not ok_push:
                    return _emit_reply_or_err(res, json_mode=args.json, quiet=args.quiet)
                if not args.quiet and not args.json:
                    print(res.strip(), file=sys.stderr)
                rr_ok, rr_txt = _poll_reload_result_senser(sess, mod_names, wait_s=3.0)
                if not rr_ok:
                    if args.json:
                        print(json.dumps({"ok": False, "error": "reload_failed", "mod": str(args.mod_path), "reload_result": rr_txt, "reply": res.strip()}, indent=2))
                    else:
                        print(f"On-camera reload failed: {rr_txt}", file=sys.stderr)
                    return 1
                if args.receipt is not None:
                    write_receipt(
                        args.receipt,
                        {
                            "ts_utc": utc_now_iso(),
                            "transport": "senser",
                            "mod": str(args.mod_path),
                            "sha256": last_sha,
                            "result": res.strip(),
                            "reload_result": rr_txt,
                        },
                    )
                if args.json:
                    print(json.dumps({"ok": True, "mod": str(args.mod_path), "sha256": last_sha, "reply": res.strip(), "reload_result": rr_txt}, indent=2))
                return 0
            if args.command == "uxc-push":
                safe_name = validate_safe_rel_filename(args.uxc_path.name, suffixes=(".uxc", ".uxd"))
                raw_uxc = args.uxc_path.read_bytes()
                dst = f"/tmp_bt/mods/uxc/{safe_name}"
                try:
                    want_sha = _senser_write_verified(sess, dst, raw_uxc, safe_name)
                except RuntimeError as exc:
                    if args.json:
                        print(json.dumps({"ok": False, "error": "readback_mismatch", "name": safe_name, "detail": str(exc)}, indent=2))
                    else:
                        print(f"uxc-push failed: {exc}", file=sys.stderr)
                    return 1
                if args.json:
                    print(json.dumps({"ok": True, "name": safe_name, "bytes": len(raw_uxc), "sha256": want_sha}, indent=2))
                else:
                    print(f"UXC_PUSHED name={safe_name} bytes={len(raw_uxc)} sha256={want_sha}")
                return 0
            if args.command == "logs":
                if args.mod_log:
                    safe_log = validate_safe_rel_filename(args.mod_log, suffixes=(".log", ".txt", ".json"))
                    txt_sl = _senser_read_text(sess, f"/tmp_bt/mods/{safe_log}")
                else:
                    txt_sl = _senser_read_text(sess, "/tmp_bt/mods/mod_loader.log")
                if args.tail is not None or args.grep:
                    txt_sl = _filter_text_lines(txt_sl, tail=args.tail, grep=args.grep)
                if args.json:
                    print(json.dumps({"ok": True, "source": args.mod_log or "mod_loader.log", "text": txt_sl}, indent=2))
                else:
                    print(txt_sl)
                return 0
            if args.command in ("doctor", "preflight"):
                rep_s = _senser_cmd(sess, ["status"], wait_s=0.8)
                if not parse_cmd_reply(rep_s)[0]:
                    return _emit_reply_or_err(rep_s, json_mode=args.json, quiet=args.quiet)
                st = json.loads(_senser_read_text(sess, PL_STATUS))
                rep_mem = _senser_cmd(sess, ["read /proc/meminfo 0 4096"], wait_s=1.0)
                if not parse_cmd_reply(rep_mem)[0]:
                    return _emit_reply_or_err(rep_mem, json_mode=args.json, quiet=args.quiet)
                mem_txt = _senser_read_text(sess, PL_READ)
                rep_mnt = _senser_cmd(sess, ["read /proc/mounts 0 4096"], wait_s=1.0)
                if not parse_cmd_reply(rep_mnt)[0]:
                    return _emit_reply_or_err(rep_mnt, json_mode=args.json, quiet=args.quiet)
                mounts_txt = _senser_read_text(sess, PL_READ)
                watchd_status_s: str | None = None
                freeze_present_s = False
                rep_ws = _senser_cmd(sess, ["read /tmp_bt/prism/watchd.status 0 512"], wait_s=0.8)
                if parse_cmd_reply(rep_ws)[0]:
                    ws = _senser_read_text(sess, PL_READ).strip()
                    if ws:
                        watchd_status_s = ws
                rep_fr = _senser_cmd(sess, ["read /tmp_bt/prism/freeze_report.txt 0 64"], wait_s=0.8)
                if parse_cmd_reply(rep_fr)[0]:
                    st_fr, fr_b = _senser_read_bytes(sess, PL_READ)
                    freeze_present_s = (st_fr == 0 and len(fr_b) > 0)
                return _run_health_check(
                    transport="senser",
                    st=st,
                    mem_txt=mem_txt,
                    mounts_txt=mounts_txt,
                    state_file=args.state_file,
                    full=getattr(args, "full", True),
                    pid_label="msc_pid",
                    pid_value=msc_pid,
                    json_mode=args.json,
                    quiet=args.quiet,
                    doctor_mode=(args.command == "doctor"),
                    watchd_status=watchd_status_s,
                    freeze_report_present=freeze_present_s,
                    klog_reader_fn=lambda: _chunked_read_proc(
                        lambda p, off, want: (
                            _senser_read_bytes(sess, PL_READ)[1]
                            if parse_cmd_reply(_senser_cmd(sess, [f"read {p} {off} {want}"], wait_s=1.5))[0]
                            else b""
                        ),
                        "/proc/klog",
                    ),
                )
            if args.command == "peek":
                va_p = int(args.va, 0)
                rep_pk = _senser_cmd(sess, [f"peek {va_p:#x} {args.length}"])
                ok_pk, _rc_pk, hint_pk = parse_cmd_reply(rep_pk)
                if not ok_pk:
                    return _emit_reply_or_err(rep_pk, json_mode=args.json, quiet=args.quiet)
                if not args.quiet:
                    print(rep_pk.strip(), file=sys.stderr)
                st, data = _senser_read_bytes(sess, PL_PEEK)
                if st != 0:
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"peek read failed: 0x{st:08x}"}, indent=2))
                    else:
                        print(f"peek read failed: 0x{st:08x}", file=sys.stderr)
                    return 1
                sym_val_s: str | None = None
                if args.symbolicate:
                    try:
                        rep_ms = _senser_cmd(sess, ["maps"], wait_s=1.5)
                        if parse_cmd_reply(rep_ms)[0]:
                            st_ms, raw_ms = _senser_read_bytes(sess, PL_MAPS)
                            if st_ms == 0:
                                body_s = infer_target_for_usb_pid(msc_pid)
                                sym_val_s = _symbolicate_lines(raw_ms.decode("utf-8", errors="replace"), [va_p], body=body_s).get(va_p)
                                if sym_val_s and not args.json:
                                    print(f"# {va_p:#010x} -> {sym_val_s}")
                    except Exception:
                        pass
                if args.out:
                    return _emit_binary_or_save(data, args.out, "bytes", json_mode=args.json)
                if args.json:
                    obj_pks: dict[str, Any] = {"ok": True, "va": f"{va_p:#x}", "length": len(data), "hex": data.hex()}
                    if sym_val_s:
                        obj_pks["symbol"] = sym_val_s
                    print(json.dumps(obj_pks, indent=2))
                elif args.fmt == "words":
                    print(format_peek_words(data, va_p))
                elif args.fmt == "hexdump":
                    print(format_peek_hexdump(data, va_p))
                else:
                    print(data.hex())
                return 0
            if args.command == "diff":
                va = int(args.va, 0)
                rep1 = _senser_cmd(sess, [f"peek {va:#x} {args.length}"])
                if not parse_cmd_reply(rep1)[0]:
                    return _emit_reply_or_err(rep1, json_mode=args.json, quiet=args.quiet)
                st1, before = _senser_read_bytes(sess, PL_PEEK)
                if st1 != 0:
                    print(f"diff read failed: 0x{st1:08x}", file=sys.stderr)
                    return 1
                time.sleep(args.wait)
                rep2 = _senser_cmd(sess, [f"peek {va:#x} {args.length}"])
                if not parse_cmd_reply(rep2)[0]:
                    return _emit_reply_or_err(rep2, json_mode=args.json, quiet=args.quiet)
                st2, after = _senser_read_bytes(sess, PL_PEEK)
                if st2 != 0:
                    print(f"diff read failed: 0x{st2:08x}", file=sys.stderr)
                    return 1
                diffs = format_diff(before, after, va)
                if args.symbolicate and diffs:
                    try:
                        rep_md = _senser_cmd(sess, ["maps"], wait_s=1.5)
                        if parse_cmd_reply(rep_md)[0]:
                            st_md, raw_md = _senser_read_bytes(sess, PL_MAPS)
                            if st_md == 0:
                                diffs = _annotate_diff_lines(diffs, raw_md.decode("utf-8", errors="replace"), body=infer_target_for_usb_pid(msc_pid))
                    except Exception:
                        pass
                if args.json:
                    print(json.dumps({"ok": True, "va": f"{va:#x}", "length": args.length, "diffs": diffs}, indent=2))
                else:
                    print("\n".join(diffs) if diffs else "NO_CHANGES")
                return 0
            if args.command == "watch":
                va = int(args.va, 0)
                rep_w0 = _senser_cmd(sess, [f"peek {va:#x} {args.length}"])
                if not parse_cmd_reply(rep_w0)[0]:
                    return _emit_reply_or_err(rep_w0, json_mode=args.json, quiet=args.quiet)
                st_w0, prev = _senser_read_bytes(sess, PL_PEEK)
                if st_w0 != 0:
                    print(f"watch read failed: 0x{st_w0:08x}", file=sys.stderr)
                    return 1
                samples_ws: list[dict[str, Any]] = []
                maps_cache_s = ""
                body_s = infer_target_for_usb_pid(msc_pid)
                for idx in range(args.count):
                    time.sleep(args.interval)
                    rep_wi = _senser_cmd(sess, [f"peek {va:#x} {args.length}"])
                    if not parse_cmd_reply(rep_wi)[0]:
                        return _emit_reply_or_err(rep_wi, json_mode=args.json, quiet=args.quiet)
                    st_wi, cur = _senser_read_bytes(sess, PL_PEEK)
                    if st_wi != 0:
                        print(f"watch read failed: 0x{st_wi:08x}", file=sys.stderr)
                        return 1
                    diffs = format_diff(prev, cur, va)
                    if getattr(args, "symbolicate", False) and diffs:
                        if not maps_cache_s:
                            try:
                                rep_mw = _senser_cmd(sess, ["maps"], wait_s=1.5)
                                if parse_cmd_reply(rep_mw)[0]:
                                    st_mw, raw_mw = _senser_read_bytes(sess, PL_MAPS)
                                    if st_mw == 0:
                                        maps_cache_s = raw_mw.decode("utf-8", errors="replace")
                            except Exception:
                                pass
                        diffs = _annotate_diff_lines(diffs, maps_cache_s, body=body_s)
                    if args.json:
                        samples_ws.append({"step": idx + 1, "diffs": diffs})
                    else:
                        print(f"[{idx + 1}/{args.count}] " + ("; ".join(diffs) if diffs else "NO_CHANGES"))
                    prev = cur
                if args.json:
                    print(json.dumps({"ok": True, "va": f"{va:#x}", "length": args.length, "samples": samples_ws}, indent=2))
                return 0
            if args.command == "truncate":
                return _emit_reply_or_err(_senser_cmd(sess, [f"truncate {args.path}"], wait_s=1.0), json_mode=args.json, quiet=args.quiet)
            if args.command == "read":
                rep_rd = _senser_cmd(sess, [f"read {args.path} {args.offset} {args.length}"])
                ok_rd, _rc_rd, hint_rd = parse_cmd_reply(rep_rd)
                if not args.quiet or not ok_rd:
                    print(rep_rd.strip(), file=sys.stderr)
                    if not ok_rd and hint_rd:
                        print(f"HINT: {hint_rd}", file=sys.stderr)
                if not ok_rd:
                    return 1
                st, data = _senser_read_bytes(sess, PL_READ)
                if st != 0:
                    return 1
                return _emit_binary_or_save(data, args.out, "bytes", json_mode=args.json)
            if args.command == "ui-ping":
                return _emit_reply_or_err(_senser_cmd(sess, ["ui-ping"], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
            if args.command == "crash-guard":
                return _emit_reply_or_err(_senser_cmd(sess, [f"crash-guard {args.state}"], wait_s=1.0), json_mode=args.json, quiet=args.quiet)
            if args.command == "flight":
                if args.clear:
                    return _emit_reply_or_err(_senser_cmd(sess, ["flight clear"], wait_s=1.0), json_mode=args.json, quiet=args.quiet)
                rep_fl = _senser_cmd(sess, ["flight"], wait_s=1.0)
                ok_fl, rc_fl, _hint_fl = parse_cmd_reply(rep_fl)
                if not ok_fl:
                    return _emit_reply_or_err(rep_fl, json_mode=args.json, quiet=args.quiet)
                st_fl, raw_fl = _senser_read_bytes(sess, PL_FLIGHT)
                if st_fl != 0:
                    return 1
                txt_fl = raw_fl.decode("utf-8", errors="replace")
                if args.json:
                    entries = parse_flight_lines(txt_fl)
                    print(json.dumps({
                        "ok": True,
                        "rc": rc_fl,
                        "reply": rep_fl.strip(),
                        "count": len(entries),
                        "entries": entries,
                        "text": txt_fl,
                    }, indent=2))
                else:
                    if not args.quiet:
                        print(rep_fl.strip(), file=sys.stderr)
                    print(txt_fl, end="" if txt_fl.endswith("\n") else "\n")
                return 0
            if args.command in ("klog", "tmonitor"):
                src = "/proc/klog" if args.command == "klog" else "/proc/tmonitor"
                def _s_read(p: str, off: int, want: int) -> bytes:
                    rep = _senser_cmd(sess, [f"read {p} {off} {want}"], wait_s=1.5)
                    if not parse_cmd_reply(rep)[0]:
                        raise RuntimeError(rep.strip())
                    st_r, buf = _senser_read_bytes(sess, PL_READ)
                    if st_r != 0:
                        raise RuntimeError(f"read failed: 0x{st_r:08x}")
                    return buf
                blob = _chunked_read_proc(_s_read, src)
                return _emit_proc_dump(
                    blob,
                    source=src,
                    tail=args.tail,
                    out_path=args.out,
                    scan_flags=(args.command == "klog"),
                    prev_boot=(args.command == "klog" and args.prev_boot),
                    json_mode=args.json,
                )
            if args.command == "crash-bundle":
                def _s_cb_read(p: str, off: int, want: int) -> bytes:
                    rep = _senser_cmd(sess, [f"read {p} {off} {want}"], wait_s=1.5)
                    if not parse_cmd_reply(rep)[0]:
                        return b""
                    st_r, buf = _senser_read_bytes(sess, PL_READ)
                    return buf if st_r == 0 else b""
                def _s_cb_status() -> dict[str, Any]:
                    rep = _senser_cmd(sess, ["status"], wait_s=1.0)
                    if not parse_cmd_reply(rep)[0]:
                        return {}
                    return json.loads(_senser_read_text(sess, PL_STATUS))
                def _s_cb_maps() -> bytes:
                    rep = _senser_cmd(sess, ["maps"], wait_s=1.5)
                    if parse_cmd_reply(rep)[0]:
                        st_m, buf_m = _senser_read_bytes(sess, PL_MAPS)
                        if st_m == 0 and buf_m:
                            return buf_m
                    return _chunked_read_proc(_s_cb_read, "/proc/self/maps")
                def _s_cb_flight() -> bytes:
                    rep_f = _senser_cmd(sess, ["flight"], wait_s=1.0)
                    if parse_cmd_reply(rep_f)[0]:
                        st_f, buf_f = _senser_read_bytes(sess, PL_FLIGHT)
                        if st_f == 0:
                            return buf_f
                    return b""
                return _collect_and_write_crash_bundle(
                    read_bytes_fn=lambda p: _chunked_read_proc(_s_cb_read, p),
                    get_status_fn=_s_cb_status,
                    get_maps_fn=_s_cb_maps,
                    out_dir=args.out,
                    transport="senser",
                    json_mode=args.json,
                    flight_fn=_s_cb_flight,
                )
            if args.command == "watchd":
                def _sen_try_read(p: str, n: int) -> bytes | None:
                    rep = _senser_cmd(sess, [f"read {p} 0 {n}"], wait_s=1.0)
                    if not parse_cmd_reply(rep)[0]:
                        return None
                    st_r, buf = _senser_read_bytes(sess, PL_READ)
                    return buf if st_r == 0 else None
                if args.action == "report":
                    def _s_rep(p: str, off: int, want: int) -> bytes:
                        rep = _senser_cmd(sess, [f"read {p} {off} {want}"], wait_s=1.5)
                        if not parse_cmd_reply(rep)[0]:
                            raise RuntimeError(rep.strip())
                        st_r, buf = _senser_read_bytes(sess, PL_READ)
                        if st_r != 0:
                            raise RuntimeError(f"read failed: 0x{st_r:08x}")
                        return buf
                    blob = _chunked_read_proc(_s_rep, "/tmp_bt/prism/freeze_report.txt")
                    return _emit_proc_dump(
                        blob,
                        source="/tmp_bt/prism/freeze_report.txt",
                        out_path=args.out,
                        json_mode=args.json,
                    )
                pid_b = _sen_try_read("/tmp_bt/prism/watchd.pid", 64)
                st_b = _sen_try_read("/tmp_bt/prism/watchd.status", 512)
                hb_b = _sen_try_read("/tmp_bt/prism/hb.bin", 64)
                fr_b = _sen_try_read("/tmp_bt/prism/freeze_report.txt", 64)
                return _emit_watchd_status(
                    transport="senser",
                    pid_txt=pid_b.decode("utf-8", errors="replace") if pid_b else None,
                    status_txt=st_b.decode("utf-8", errors="replace") if st_b else None,
                    hb_raw=hb_b,
                    freeze_present=bool(fr_b),
                    json_mode=args.json,
                )
            if args.command == "widget":
                return _emit_reply_or_err(_senser_cmd(sess, [f"widget {args.grp} {args.lay} {args.wid}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "emit":
                return _emit_reply_or_err(_senser_cmd(sess, [f"emit {args.event_hex} {args.type} {args.flag}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "tap":
                return _emit_reply_or_err(_senser_cmd(sess, [f"tap {args.x} {args.y}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "events":
                rep_ev = _senser_cmd(sess, [f"events {args.action}"])
                ok_ev, _rc_ev, hint_ev = parse_cmd_reply(rep_ev)
                if args.action == "flush":
                    if not ok_ev:
                        return _emit_reply_or_err(rep_ev, json_mode=args.json, quiet=args.quiet)
                    if not args.quiet:
                        print(rep_ev.strip(), file=sys.stderr)
                    st, data = _senser_read_bytes(sess, PL_EVENTS)
                    if st == 0:
                        ev_txt = data.decode("utf-8", errors="replace")
                        filt_ev = _filter_text_lines(ev_txt, tail=args.tail, kind=args.kind)
                        if args.json:
                            print(json.dumps({"ok": True, "events": filt_ev.splitlines()}, indent=2))
                        else:
                            print(filt_ev)
                        return 0
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"events read status=0x{st:08x}"}, indent=2))
                    return 1
                return _emit_reply_or_err(rep_ev, json_mode=args.json, quiet=args.quiet)
            if args.command == "batch":
                cmds_s = list(args.commands or [])
                if args.stdin:
                    cmds_s.extend(ln.strip() for ln in sys.stdin if ln.strip() and not ln.strip().startswith("#"))
                results_s: list[dict[str, Any]] = []
                all_ok_s = True
                for line in cmds_s:
                    rec_sb = _dispatch_senser_line(sess, line, wait_s=args.wait_s)
                    results_s.append(rec_sb)
                    if not rec_sb["ok"]:
                        all_ok_s = False
                    if not args.json:
                        print(f">>> {line}")
                        print(rec_sb["reply"], file=(sys.stdout if rec_sb["ok"] else sys.stderr))
                        if "data" in rec_sb:
                            d = rec_sb["data"]
                            print(json.dumps(d) if isinstance(d, (dict, list)) else str(d))
                        if not rec_sb["ok"] and rec_sb.get("hint"):
                            print(f"HINT: {rec_sb['hint']}", file=sys.stderr)
                    if not rec_sb["ok"] and args.fail_fast:
                        break
                if args.json:
                    print(json.dumps({"ok": all_ok_s, "results": results_s}, indent=2))
                return 0 if all_ok_s else 1
            if args.command == "shot":
                if args.buf:
                    return _emit_reply_or_err(_senser_cmd(sess, ["shot buf"], wait_s=1.2), json_mode=args.json, quiet=args.quiet)
                if args.half or args.ram:
                    cmd_txt = "shot ram"
                    remote_shot = PL_SHOT_RAW
                else:
                    cmd_txt = "shot"
                    remote_shot = ""
                rep_sh = _senser_cmd(sess, [cmd_txt], wait_s=1.2)
                ok_sh, _rc_sh, _hint_sh = parse_cmd_reply(rep_sh)
                if not ok_sh:
                    return _emit_reply_or_err(rep_sh, json_mode=args.json, quiet=args.quiet)
                if not remote_shot:
                    return _emit_reply_or_err(rep_sh, json_mode=args.json, quiet=args.quiet)
                if not args.quiet:
                    print(rep_sh.strip(), file=sys.stderr)
                st, data = _senser_read_bytes(sess, remote_shot)
                if st != 0:
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"shot read failed: 0x{st:08x}"}, indent=2))
                    else:
                        print(f"shot read failed: 0x{st:08x}", file=sys.stderr)
                    return 1
                try:
                    sess.j_delete(senser_path(remote_shot))
                    sess.j_delete(senser_path(remote_shot + ".tmp"))
                except Exception:
                    pass
                payload, fmt = save_shot_output(data, args.out, raw_ppm=args.ppm)
                if args.out:
                    if args.json:
                        print(json.dumps({"ok": True, "saved": str(args.out), "bytes": len(payload), "format": fmt}))
                    else:
                        print(f"SAVED {args.out} ({len(payload)} B, {fmt})")
                    return 0
                return _emit_binary_or_save(payload, None, fmt, json_mode=args.json)
            if args.command == "dump":
                return _emit_reply_or_err(_senser_cmd(sess, ["dump"], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
            if args.command == "maps":
                rep_mp = _senser_cmd(sess, ["maps"], wait_s=1.5)
                ok_mp, _rc_mp, hint_mp = parse_cmd_reply(rep_mp)
                if not ok_mp:
                    return _emit_reply_or_err(rep_mp, json_mode=args.json, quiet=args.quiet)
                if not args.quiet:
                    print(rep_mp.strip(), file=sys.stderr)
                st, data = _senser_read_bytes(sess, PL_MAPS)
                if st != 0:
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"maps read failed: 0x{st:08x}"}, indent=2))
                    else:
                        print(f"maps read failed: 0x{st:08x}", file=sys.stderr)
                    return 1
                if args.out:
                    return _emit_binary_or_save(data, args.out, "maps", json_mode=args.json)
                txt_mp = data.decode("utf-8", errors="replace")
                if args.summary:
                    from tools.camera_telemetry import parse_im_maps

                    print(json.dumps(parse_im_maps(txt_mp), indent=2))
                elif args.json:
                    print(json.dumps({"ok": True, "text": _filter_text_lines(txt_mp, grep=args.maps_filter)}, indent=2))
                else:
                    print(_filter_text_lines(txt_mp, grep=args.maps_filter))
                return 0
            if args.command == "hud":
                return _emit_reply_or_err(_senser_cmd(sess, [f"hud {args.mode}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "keypad":
                return _emit_reply_or_err(_senser_cmd(sess, [f"keypad {args.action}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "breadcrumbs":
                return _emit_reply_or_err(_senser_cmd(sess, [f"breadcrumbs {args.action}"]), json_mode=args.json, quiet=args.quiet)
            if args.command == "reload":
                if args.mod != "all":
                    check_mod_allowed(Path(args.mod))
                line = "reload" if args.mod == "all" else f"reload {args.mod}"
                return _emit_reply_or_err(_senser_cmd(sess, [line], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
            if args.command == "unload-all":
                return _emit_reply_or_err(_senser_cmd(sess, ["unload-all"], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
            if args.command == "debugger":
                if args.action == "on" and not getattr(args, "allow_senser_debugger", False):
                    msg = (
                        "Refusing `debugger on` over an active Senser (054C:0336) session: "
                        "prism_usb_debugd.elf contends with Senser on /dev/usb/usb_extcmd and drops USB (E2600008). "
                        "Use `prism_link --ptp usb msc --apply --debugger` from PC Remote instead "
                        "(or pass --allow-senser-debugger to override)."
                    )
                    if args.json:
                        print(json.dumps({"ok": False, "error": "senser_debugger_contention", "detail": msg}, indent=2))
                    else:
                        print(msg, file=sys.stderr)
                    return 2
                dbg_bin = args.bin if args.bin is not None else (_default_debugger_bin() if args.action == "on" else None)
                if args.action == "on" and dbg_bin is not None:
                    dbg_bytes = dbg_bin.read_bytes()
                    dbg_sha = hashlib.sha256(dbg_bytes).hexdigest()
                    prev_dbg_sha = None
                    try:
                        st_pd, raw_pd = _senser_read_bytes(sess, "/tmp_bt/prism_usb_debugd.elf")
                        if st_pd == 0 and raw_pd:
                            prev_dbg_sha = hashlib.sha256(raw_pd).hexdigest()
                    except Exception:
                        prev_dbg_sha = None
                    if prev_dbg_sha != dbg_sha:
                        try:
                            _senser_write_verified(sess, "/tmp_bt/prism_usb_debugd.elf", dbg_bytes, "prism_usb_debugd.elf")
                        except RuntimeError as exc:
                            if args.json:
                                print(json.dumps({"ok": False, "error": "debugger_upload_failed", "detail": str(exc)}, indent=2))
                            else:
                                print(f"debugger upload failed: {exc}", file=sys.stderr)
                            return 1
                rep_dbg = _senser_cmd(sess, [f"debugger {args.action}"], wait_s=1.5)
                ok_dbg = parse_cmd_reply(rep_dbg)[0]
                if not ok_dbg:
                    return _emit_reply_or_err(rep_dbg, json_mode=args.json, quiet=args.quiet)
                return _emit_reply_or_err(rep_dbg, json_mode=args.json, quiet=args.quiet)
            if args.command == "usb":
                want_dbg = bool(args.apply and args.debugger and args.mode == "msc")
                line = f"usb {args.mode} apply dbg" if want_dbg else (f"usb {args.mode} apply" if args.apply else f"usb {args.mode}")
                rep_us = ""
                interrupted_s = False
                if args.apply:
                    st_ok_u, raw_st_u = _senser_read_bytes(sess, PL_STATUS)
                    if st_ok_u != 0 or not raw_st_u:
                        msg_u = (
                            "PrismLink status.json not present; press MENU once on camera "
                            "or run `prism_link stage` first."
                        )
                        if args.json:
                            print(json.dumps({"ok": False, "error": "prism_link_not_ready", "detail": msg_u}, indent=2))
                        else:
                            print(f"Error: {msg_u}", file=sys.stderr)
                        return 1
                    try:
                        rep_us = _senser_cmd(sess, [line], wait_s=1.5)
                    except Exception as exc:
                        interrupted_s = True
                        if not args.quiet:
                            print(f"Note: Senser reply interrupted during USB switch ({exc}).", file=sys.stderr)
                    if not interrupted_s:
                        ok_us, rc_us, _hint_us = parse_cmd_reply(rep_us)
                        if not ok_us and rc_us not in ("ERR_TIMEOUT", "ERR_STALE_SEQ"):
                            return _emit_reply_or_err(rep_us, json_mode=args.json, quiet=args.quiet)
                        if not args.quiet:
                            print(rep_us.strip(), file=sys.stderr if args.json else sys.stdout)
                else:
                    return _emit_reply_or_err(_senser_cmd(sess, [line], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
                if args.apply and not args.no_wait:
                    _close_senser_bounded(sess)
                    sess = None
                    want = "ptp" if args.mode == "pcremote" else ("msc" if args.mode == "msc" else None)
                    if want is not None:
                        found = _wait_for_usb_mode(want, timeout_s=args.wait_s)
                        if found is None:
                            if args.json:
                                print(json.dumps({"ok": False, "error": "usb_enum_timeout", "want": want}, indent=2))
                            else:
                                print(f"Timed out waiting for {want} USB enumeration.", file=sys.stderr)
                            return 1
                        dbg_ok_s: bool | None = None
                        if want_dbg:
                            if sys.platform == "darwin":
                                _cl_unmount_sony_disks()
                            time.sleep(1.5)
                            dbg_ok_s = _wait_debugger_ping(timeout_s=8.0, host=args.dbg_host, port=args.dbg_port, socket_path=args.dbg_socket)
                        if args.receipt is not None:
                            write_receipt(
                                args.receipt,
                                {
                                    "ts_utc": utc_now_iso(),
                                    "transport": "senser",
                                    "mode": args.mode,
                                    "debugger": want_dbg,
                                    "debugger_verified": dbg_ok_s,
                                    "pid": f"{found:#06x}",
                                },
                            )
                        if args.json:
                            print(json.dumps({"ok": dbg_ok_s is not False, "kind": want, "pid": f"{found:#06x}", "debugger": dbg_ok_s}, indent=2))
                        elif want_dbg:
                            print(f"USB_MODE_SWITCHED kind={want} pid={found:#06x} debugger={'armed' if dbg_ok_s else 'unverified'}")
                        else:
                            print(f"USB_MODE_SWITCHED kind={want} pid={found:#06x}")
                        return 0 if (dbg_ok_s is not False) else 1
                elif args.json:
                    print(json.dumps({"ok": True, "reply": rep_us.strip(), "interrupted": interrupted_s}, indent=2))
                return 0
            if args.command == "stage":
                core_path = args.core or _default_core_for_msc_pid(msc_pid)
                if core_path is None or not core_path.is_file():
                    body_name = _default_target_for_msc_pid(msc_pid)
                    print(
                        f"Missing core.bin for {body_name}; pass --core <path> "
                        f"(build via `tools/native_camera/mlv2/build_macos.sh` or `build_wsl.sh`).",
                        file=sys.stderr,
                    )
                    return 2
                core_bytes = core_path.read_bytes()
                core_sha = hashlib.sha256(core_bytes).hexdigest()
                prev_core_sha: str | None = None
                try:
                    st_prev_c, raw_prev_c = _senser_read_bytes(sess, "/tmp_bt/mlv2/core.bin")
                    if st_prev_c == 0 and raw_prev_c:
                        prev_core_sha = hashlib.sha256(raw_prev_c).hexdigest()
                except Exception:
                    prev_core_sha = None
                core_changed = prev_core_sha != core_sha
                check_mod_allowed(args.mod)
                stage_target = args.target or _default_target_for_msc_pid(msc_pid)
                mod_bytes, _mod_info = prepare_mod_bytes(
                    args.mod, auto_on=True, strict_align8=args.strict_align8
                )
                check_core_gate(args.mod, core_bytes, target=stage_target, allow_old_core=args.allow_old_core)
                mod_sha = hashlib.sha256(mod_bytes).hexdigest()
                mod_dst = f"/tmp_bt/mods/{args.mod.name}"
                skipped: list[str] = []
                try:
                    if core_changed:
                        _senser_write_verified(sess, "/tmp_bt/mlv2/core.bin", core_bytes, "core.bin")
                    else:
                        skipped.append("core.bin")
                    prev_mod_sha: str | None = None
                    try:
                        st_pm, raw_pm = _senser_read_bytes(sess, mod_dst)
                        if st_pm == 0 and raw_pm:
                            prev_mod_sha = hashlib.sha256(raw_pm).hexdigest()
                    except Exception:
                        prev_mod_sha = None
                    if prev_mod_sha != mod_sha:
                        _senser_write_verified(sess, mod_dst, mod_bytes, args.mod.name)
                    else:
                        skipped.append(args.mod.name)
                    for extra_p in (args.extra_mod or []):
                        ex_bytes, _ex_info = prepare_mod_bytes(extra_p, auto_on=True, strict_align8=args.strict_align8)
                        ex_sha = hashlib.sha256(ex_bytes).hexdigest()
                        ex_dst = f"/tmp_bt/mods/{extra_p.name}"
                        prev_ex_sha: str | None = None
                        try:
                            st_pe, raw_pe = _senser_read_bytes(sess, ex_dst)
                            if st_pe == 0 and raw_pe:
                                prev_ex_sha = hashlib.sha256(raw_pe).hexdigest()
                        except Exception:
                            prev_ex_sha = None
                        if prev_ex_sha != ex_sha:
                            _senser_write_verified(sess, ex_dst, ex_bytes, extra_p.name)
                        else:
                            skipped.append(extra_p.name)
                    dbg_stage_bin = args.stage_debugger
                    if dbg_stage_bin is None and not args.no_stage_debugger:
                        dbg_stage_bin = _default_debugger_bin()
                    if dbg_stage_bin is not None:
                        dbg_bytes = dbg_stage_bin.read_bytes()
                        dbg_sha = hashlib.sha256(dbg_bytes).hexdigest()
                        prev_dbg_sha: str | None = None
                        try:
                            st_pd, raw_pd = _senser_read_bytes(sess, "/tmp_bt/prism_usb_debugd.elf")
                            if st_pd == 0 and raw_pd:
                                prev_dbg_sha = hashlib.sha256(raw_pd).hexdigest()
                        except Exception:
                            prev_dbg_sha = None
                        if prev_dbg_sha != dbg_sha:
                            _senser_write_verified(sess, "/tmp_bt/prism_usb_debugd.elf", dbg_bytes, "prism_usb_debugd.elf")
                        else:
                            skipped.append("prism_usb_debugd.elf")
                except RuntimeError as exc:
                    if args.json:
                        print(json.dumps({"ok": False, "error": "stage_upload_failed", "detail": str(exc)}, indent=2))
                    else:
                        print(f"stage failed: {exc}", file=sys.stderr)
                    return 1
                skip_note = f" skipped={','.join(skipped)}" if skipped else ""
                if not args.json:
                    print(f"STAGED core={core_path.name} ({len(core_bytes)} B) mod={args.mod.name} ({len(mod_bytes)} B){skip_note}")
                if args.receipt is not None:
                    write_receipt(
                        args.receipt,
                        {
                            "ts_utc": utc_now_iso(),
                            "transport": "senser",
                            "core": str(core_path),
                            "core_sha256": core_sha,
                            "mod": str(args.mod),
                            "mod_sha256": mod_sha,
                            "skipped_unchanged": skipped,
                        },
                    )
                if args.no_hop:
                    if args.json:
                        print(json.dumps({"ok": True, "core": core_path.name, "core_sha256": core_sha, "mod": args.mod.name, "mod_sha256": mod_sha, "skipped": skipped, "hopped": False}, indent=2))
                    return 0
                st_pre, raw_pre_st = _senser_read_bytes(sess, PL_STATUS)
                try:
                    _, raw_pre_log = _senser_read_bytes(sess, "/tmp_bt/mods/mod_loader.log")
                except Exception:
                    raw_pre_log = b""
                boot_cls = classify_boot_state(core_bytes, st_pre == 0 and bool(raw_pre_st), raw_pre_log)
                if not args.json and not args.quiet:
                    print(f"BOOT_STATE {boot_cls}", file=sys.stderr)
                if st_pre == 0 and raw_pre_st:
                    try:
                        if check_warm_reboot(json.loads(raw_pre_st.decode("utf-8", errors="replace")), args.state_file) and not args.quiet:
                            print("WARM_REBOOT_DETECTED", file=sys.stderr)
                    except Exception:
                        pass
                defer_ptp_reload = False
                if st_pre != 0:
                    try:
                        st_rec, raw_rec = _senser_read_bytes(sess, "/tmp_bt/mlv2/receipt")
                    except Exception:
                        st_rec, raw_rec = -1, b""
                    sw_bin = args.usb_switch_bin or _default_usb_switch_bin(msc_pid)
                    jit_bin = args.autoboot_jit or _default_autoboot_jit()
                    if (
                        not args.manual_menu
                        and sw_bin is not None
                        and sw_bin.is_file()
                        and ((st_rec == 0 and b"A7M3_RAM_WATCH_READY" in raw_rec) or (jit_bin is not None and jit_bin.is_file()))
                    ):
                        use_watcher = st_rec == 0 and b"A7M3_RAM_WATCH_READY" in raw_rec
                        try:
                            sess.j_delete(senser_path("/tmp_bt/mlv2/usb_pc_remote_bin"))
                        except Exception:
                            pass
                        sw_bytes = sw_bin.read_bytes()
                        try:
                            _senser_write_verified(sess, "/tmp_bt/mlv2/usb_pc_remote_bin", sw_bytes, "usb_pc_remote_bin")
                        except RuntimeError as exc:
                            print(f"usb_pc_remote_bin stage failed: {exc}", file=sys.stderr)
                            return 1
                        if use_watcher:
                            sess.j_write(senser_path("/tmp_bt/mlv2/usb_switch_req"), b"a2 2\n")
                            if not args.json:
                                print("Triggered touchless cold-boot (a2 auto_boot -> PC Remote)...", flush=True)
                            mode_tag = "touchless_a2"
                        else:
                            assert jit_bin is not None
                            guard_pair = _default_guard_pair(msc_pid)
                            if guard_pair is not None:
                                guard_bin, req_bin = guard_pair
                                for g_src, g_dst, g_name in (
                                    (guard_bin, "/tmp_bt/mlv2/mlv2_guard_arm", "mlv2_guard_arm"),
                                    (req_bin, "/tmp_bt/mlv2/mlv2.req", "mlv2.req"),
                                ):
                                    g_bytes = g_src.read_bytes()
                                    g_sha = hashlib.sha256(g_bytes).hexdigest()
                                    prev_g_sha: str | None = None
                                    try:
                                        st_pg, raw_pg = _senser_read_bytes(sess, g_dst)
                                        if st_pg == 0 and raw_pg:
                                            prev_g_sha = hashlib.sha256(raw_pg).hexdigest()
                                    except Exception:
                                        prev_g_sha = None
                                    if prev_g_sha != g_sha:
                                        _senser_write_verified(sess, g_dst, g_bytes, g_name)
                            for stale_log in (
                                "/tmp_bt/mlv2/prism_autoboot.log",
                                "/tmp_bt/mlv2/prism_guard.log",
                                "/tmp_bt/mlv2/prism_autoboot.lock/pid",
                                "/tmp_bt/mlv2/prism_autoboot.lock",
                            ):
                                try:
                                    sess.j_delete(senser_path(stale_log))
                                except Exception:
                                    pass
                            jit_bytes = jit_bin.read_bytes()
                            from tools.research.camlink.usb_host import is_senser_enospc

                            for j_attempt in range(2):
                                try:
                                    sess.j_set_path("/tmp/jiritsu/libJit.so")
                                    sess.jiritsu(0x10, b"\x00\xff\x00" + jit_bytes)
                                    break
                                except Exception as j_exc:
                                    if j_attempt == 0 and is_senser_enospc(j_exc):
                                        _cleanup_senser_tmp_bt(sess)
                                        continue
                                    try:
                                        sess.j_delete("/tmp/jiritsu/libJit.so")
                                    except Exception:
                                        pass
                                    raise
                            try:
                                sess.j_delete("/tmp/jiritsu/libJit.so")
                            except Exception:
                                pass
                            if not args.json:
                                print("Triggered touchless cold-boot (libJit.so a2 auto_boot -> PC Remote)...", flush=True)
                            mode_tag = "touchless_jit_a2"
                        if mode_tag == "touchless_jit_a2":
                            time.sleep(0.3)
                            # Single-shot zero-reconnect read so we never race PATH_DISCON at t~2.0s.
                            try:
                                sess.j_set_path(senser_path("/tmp_bt/mlv2/prism_autoboot.log"))
                                ab_ok, ab_raw = sess.jiritsu(0x11, b"\x00\xff\x00", check=False)
                                if ab_ok == 0 and ab_raw and b"PRISM_AUTOBOOT_ERR" in ab_raw:
                                    ab_txt = ab_raw.decode("utf-8", errors="replace").strip()
                                    guard_txt = ""
                                    try:
                                        sess.j_set_path(senser_path("/tmp_bt/mlv2/prism_guard.log"))
                                        g_ok, g_raw = sess.jiritsu(0x11, b"\x00\xff\x00", check=False)
                                        if g_ok == 0 and g_raw:
                                            guard_txt = g_raw.decode("utf-8", errors="replace").strip()
                                    except Exception:
                                        pass
                                    if args.json:
                                        payload_err: dict[str, Any] = {
                                            "ok": False,
                                            "error": "autoboot_failed",
                                            "mode": mode_tag,
                                            "log": ab_txt,
                                        }
                                        if guard_txt:
                                            payload_err["guard_log"] = guard_txt
                                        print(json.dumps(payload_err, indent=2))
                                    else:
                                        print(f"Touchless cold-boot failed ({ab_txt}).", file=sys.stderr)
                                        if guard_txt:
                                            print(f"prism_guard.log:\n{guard_txt}", file=sys.stderr)
                                        if "install-a2" in ab_txt:
                                            print(
                                                "Hint: install-a2 refuses when an AUTO_ON BUS1 mod already hooked "
                                                "EventManager::push (E2600008 #6). Upgrade boot core.bin to BUS1 v2 "
                                                "(bus_caps=127) or press MENU once to load PrismLink.",
                                                file=sys.stderr,
                                            )
                                    return 1
                            except Exception:
                                pass
                        else:
                            time.sleep(1.5)
                        _close_senser_bounded(sess)
                        sess = None
                        ptp_found = _wait_for_usb_mode("ptp", timeout_s=max(args.wait_s, 25.0))
                        if ptp_found is None:
                            rem_kind, rem_pid = _detect_sony_usb()
                            diag_ab = ""
                            diag_g = ""
                            diag_st = False
                            if rem_kind == "msc" and mode_tag == "touchless_jit_a2":
                                sess_diag = None
                                try:
                                    sess_diag = _open_senser(rem_pid or msc_pid)
                                    st_ab, raw_ab = _senser_read_bytes(sess_diag, "/tmp_bt/mlv2/prism_autoboot.log")
                                    if st_ab == 0 and raw_ab:
                                        diag_ab = raw_ab.decode("utf-8", errors="replace").strip()
                                    st_g, raw_g = _senser_read_bytes(sess_diag, "/tmp_bt/mlv2/prism_guard.log")
                                    if st_g == 0 and raw_g:
                                        diag_g = raw_g.decode("utf-8", errors="replace").strip()
                                    st_sj, _ = _senser_read_bytes(sess_diag, PL_STATUS)
                                    diag_st = st_sj == 0
                                except Exception:
                                    pass
                                finally:
                                    if sess_diag is not None:
                                        _close_senser_bounded(sess_diag)
                            if args.json:
                                print(json.dumps({
                                    "ok": False,
                                    "error": "ptp_enum_timeout",
                                    "mode": mode_tag,
                                    "usb_kind": rem_kind,
                                    "usb_pid": f"{rem_pid:#06x}" if rem_pid is not None else None,
                                    "status_json_present": diag_st,
                                    "autoboot_log": diag_ab or None,
                                    "guard_log": diag_g or None,
                                }, indent=2))
                            else:
                                pid_str = f"{rem_pid:#06x}" if rem_pid is not None else "none"
                                print(
                                    f"Timed out waiting for PC Remote USB enumeration (usb_kind={rem_kind or 'none'}, pid={pid_str}).",
                                    file=sys.stderr,
                                )
                                if diag_ab:
                                    print(f"prism_autoboot.log:\n{diag_ab}", file=sys.stderr)
                                if diag_g:
                                    print(f"prism_guard.log:\n{diag_g}", file=sys.stderr)
                                if rem_kind == "msc" and diag_st:
                                    print("Hint: PrismLink status.json IS present; try `prism_link usb pcremote --apply`.", file=sys.stderr)
                                elif rem_kind == "msc":
                                    print("Hint: Camera stayed in MSC without loading PrismLink; press MENU once or retry `stage --no-hop`.", file=sys.stderr)
                            return 1
                        st_hop: dict[str, Any] | None = None
                        deadline = time.monotonic() + 6.0
                        last_err: Exception | None = None
                        while time.monotonic() < deadline:
                            sess_hop = None
                            try:
                                sess_hop = PtpLinkSession(pid=ptp_found)
                                r_hop = sess_hop.cmd(["status"], wait_s=1.0)
                                if parse_cmd_reply(r_hop)[0]:
                                    raw_st = sess_hop.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace").strip()
                                    if raw_st:
                                        st_hop = json.loads(raw_st)
                                        break
                            except Exception as exc:
                                last_err = exc
                            finally:
                                if sess_hop is not None:
                                    sess_hop.close()
                            time.sleep(0.5)
                        if st_hop is None:
                            print(f"Timed out waiting for PrismLink status over PC Remote ({last_err}).", file=sys.stderr)
                            return 1
                        if args.json:
                            print(json.dumps({"ok": True, "pid": f"{ptp_found:#06x}", "mode": mode_tag, "status": st_hop}, indent=2))
                        else:
                            print(json.dumps(st_hop, indent=2))
                            print(f"STAGE_AND_HOP_OK pid={ptp_found:#06x} mode={mode_tag}")
                        return 0
                    if not args.manual_menu and (sw_bin is None or not sw_bin.is_file()):
                        print(
                            f"Note: usb_pc_remote_arm not present for {stage_target}; falling back to manual MENU wait.",
                            file=sys.stderr,
                        )
                    print("Press MENU once on camera to load PrismLink (waiting...)...", file=(sys.stderr if args.json else sys.stdout), flush=True)
                    deadline = time.monotonic() + args.wait_s
                    while time.monotonic() < deadline:
                        st_chk, _ = _senser_read_bytes(sess, PL_STATUS)
                        if st_chk == 0:
                            break
                        time.sleep(0.5)
                    else:
                        print("Timed out waiting for PrismLink status.json.", file=sys.stderr)
                        return 1
                else:
                    need_warm_reload = (args.mod.name not in skipped) or any(
                        p.name not in skipped for p in (args.extra_mod or [])
                    )
                    if need_warm_reload:
                        try:
                            sess.j_delete(senser_path("/tmp_bt/mlv2/reload.result"))
                        except Exception:
                            pass
                        r_wrl = _senser_cmd(sess, [f"reload {args.mod.name}"], wait_s=1.2)
                        if not parse_cmd_reply(r_wrl)[0]:
                            return _emit_reply_or_err(r_wrl, json_mode=args.json, quiet=args.quiet)
                        rr_ok_s, rr_txt_s = _poll_reload_result_senser(sess, [args.mod.name], wait_s=3.0)
                        if not rr_ok_s:
                            if "reload_timeout" in rr_txt_s:
                                # Sony MSC media view parks the im.elf UI loop; hop to PC Remote first and reload there.
                                defer_ptp_reload = True
                                if not args.json and not args.quiet:
                                    print(
                                        f"Note: MSC UI loop parked ({rr_txt_s}); deferring reload until after PC Remote hop.",
                                        file=sys.stderr,
                                    )
                            else:
                                if args.json:
                                    print(json.dumps({"ok": False, "error": "warm_reload_failed", "reload_result": rr_txt_s}, indent=2))
                                else:
                                    print(f"Warm stage reload failed: {rr_txt_s}", file=sys.stderr)
                                return 1
                try:
                    rep_sw = _senser_cmd(sess, ["usb pcremote apply"], wait_s=1.5)
                    if not args.json and not args.quiet:
                        print(rep_sw.strip())
                except Exception as exc:
                    if not args.quiet:
                        print(f"Note: Senser reply interrupted during USB switch ({exc}).", file=sys.stderr)
                _close_senser_bounded(sess)
                sess = None
                ptp_found = _wait_for_usb_mode("ptp", timeout_s=args.wait_s)
                if ptp_found is None:
                    print("Timed out waiting for PC Remote USB enumeration.", file=sys.stderr)
                    return 1
                st_hop = None
                deadline = time.monotonic() + 6.0
                last_err = None
                while time.monotonic() < deadline:
                    sess_hop = None
                    try:
                        sess_hop = PtpLinkSession(pid=ptp_found)
                        r_hop = sess_hop.cmd(["status"], wait_s=1.0)
                        if not parse_cmd_reply(r_hop)[0]:
                            last_err = RuntimeError(r_hop.strip())
                            time.sleep(0.35)
                            continue
                        st_hop = json.loads(sess_hop.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
                        if defer_ptp_reload:
                            sess_hop.ui_cmd(f"reload {args.mod.name}", auto_menu=True, wait_s=2.0)
                            r_hop_rl = sess_hop.cmd(["status"], wait_s=1.0)
                            if parse_cmd_reply(r_hop_rl)[0]:
                                st_hop = json.loads(sess_hop.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
                        elif st_pre == 0 and (core_changed or not (int(st_hop.get("bus_caps", 0)) & 0x40)):
                            sess_hop.pulse_menu()
                            time.sleep(0.5)
                            r_hop2 = sess_hop.cmd(["status"], wait_s=1.0)
                            if parse_cmd_reply(r_hop2)[0]:
                                st_hop = json.loads(sess_hop.read_channel(PL_CH_STATUS).decode("utf-8", errors="replace"))
                        break
                    except Exception as exc:
                        last_err = exc
                        time.sleep(0.4)
                    finally:
                        if sess_hop is not None:
                            sess_hop.close()
                if st_hop is None:
                    print(f"Timed out waiting for PrismLink status over PC Remote ({last_err}).", file=sys.stderr)
                    return 1
                if args.json:
                    print(json.dumps({"ok": True, "pid": f"{ptp_found:#06x}", "mode": "warm_hop", "status": st_hop}, indent=2))
                else:
                    print(json.dumps(st_hop, indent=2))
                    print(f"STAGE_AND_HOP_OK pid={ptp_found:#06x}")
                return 0
            if args.command == "prepare-off":
                return _emit_reply_or_err(_senser_cmd(sess, ["prepare-off"], wait_s=1.5), json_mode=args.json, quiet=args.quiet)
            if args.command == "selftest":
                rep_st = _senser_cmd(sess, ["selftest"], wait_s=1.0)
                ok_st, rc_st, _hint_st = parse_cmd_reply(rep_st)
                if not ok_st:
                    return _emit_reply_or_err(rep_st, json_mode=args.json, quiet=args.quiet)
                if not args.quiet:
                    print(rep_st.strip(), file=sys.stderr)
                st_txt = _senser_read_text(sess, PL_SELFTEST)
                if args.json:
                    print(json.dumps({"ok": True, "rc": rc_st, "text": st_txt}, indent=2))
                else:
                    print(st_txt)
                return 0
            if args.command == "teardown":
                pre: dict[str, Any] = {}
                post: dict[str, Any] = {}
                res = ""
                try:
                    pre_txt = _senser_read_text(sess, PL_STATUS)
                    pre = json.loads(pre_txt)
                except Exception as exc:
                    pre = {"error": f"{type(exc).__name__}: {exc}"}
                try:
                    res = _senser_cmd(sess, ["prepare-off"], wait_s=1.5)
                except Exception as exc:
                    res = f"ERR_PREPARE_OFF {type(exc).__name__}: {exc}"
                ok_po, rc_po, _hint_po = parse_cmd_reply(res)
                try:
                    post_txt = _senser_read_text(sess, PL_STATUS)
                    post = json.loads(post_txt)
                except Exception as exc:
                    post = {"error": f"{type(exc).__name__}: {exc}"}
                rebooted = _compare_reboot(pre, post)
                cleaned = False
                if ok_po or rc_po in ("ERR_TIMEOUT", "ERR_STALE_SEQ") or "error" in pre:
                    for remote in (
                        PL_CMD,
                        PL_STATUS,
                        PL_RESULTS,
                        PL_SELFTEST,
                        PL_EVENTS,
                        PL_MAPS,
                        PL_PEEK,
                        PL_READ,
                        PL_MODS_JSON,
                        PL_SHOT,
                        PL_SHOT_RAW,
                        "/tmp_bt/prism/shot.ppm.tmp",
                        "/tmp_bt/prism/shot.bin.tmp",
                        "/tmp_bt/mods/PrismLink.mod",
                        "/tmp_bt/prism_usb_debugd.elf",
                        "/tmp_bt/mlv2/usb_pc_remote_bin",
                        "/tmp_bt/mlv2/usb_pc_remote",
                        "/tmp_bt/mlv2/usb_switch_req",
                        "/tmp_bt/mlv2/reload.result",
                        "/tmp_bt/mlv2/prism_autoboot.log",
                        "/tmp_bt/mlv2/prism_autoboot.lock",
                        "/tmp_bt/mlv2/usb_switch.log",
                        "/tmp_bt/ro_page",
                    ):
                        try:
                            sess.j_delete(senser_path(remote))
                        except Exception:
                            pass
                    _cleanup_senser_tmp_bt(sess)
                    cleaned = True
                else:
                    print(
                        f"Warning: prepare-off returned {res.strip()!r}; skipping destructive /tmp_bt unlink.",
                        file=sys.stderr,
                    )
                out_path = args.receipt or (ROOT / "artifacts" / "tests" / "prism-link-session" / f"teardown-{int(time.time())}.json")
                _, digest = write_receipt(
                    out_path,
                    {
                        "ts_utc": utc_now_iso(),
                        "pre": pre,
                        "post": post,
                        "prepare_off_result": res.strip(),
                        "tmp_bt_cleaned": cleaned,
                        "warm_reboot_detected": rebooted,
                    },
                )
                ok_td = (rebooted is False) and cleaned
                if args.json:
                    print(json.dumps({"ok": ok_td, "sha256": digest, "warm_reboot": rebooted, "cleaned": cleaned, "saved": str(out_path)}, indent=2))
                else:
                    print(f"TEARDOWN_DONE sha256={digest} warm_reboot={rebooted} cleaned={cleaned} saved={out_path}")
                return 0 if ok_td else 1
        finally:
            if sess is not None:
                _close_senser_bounded(sess)
    print(f"Command {args.command!r} is not supported over Senser.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
