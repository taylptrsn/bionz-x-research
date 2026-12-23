"""ILCE-6400 open-gate test kit for the unified OpenGate v3 mod (mods/opengate_v3).

Commands (run from the repository root; add --host <camera IP> to use the Wi-Fi TCP debugger):

    python -m tools.kits.opengate_a6400 check     # read-only: VERDICT READY / NOT READY
    python -m tools.kits.opengate_a6400 apply     # needs a fresh READY check; stages OpenGate.mod in /tmp_bt/mods
    python -m tools.kits.opengate_a6400 verify    # read-only: mod log (OGV3_ON/CFG/OFF, HOOK k), live tkhd hook, optional ro_page
    python -m tools.kits.opengate_a6400 watch     # read-only: live timeline of log lines, hook state, restarts
    python -m tools.kits.opengate_a6400 reload    # replaces the enabled mod in place (Mod Loader v2 reload request)
    python -m tools.kits.opengate_a6400 cycle     # build + Unicorn gate + (apply | reload) + watch + verify
    python -m tools.kits.opengate_a6400 putback   # after you switch the mod OFF: confirms stock, removes staged OpenGate.mod
    python -m tools.kits.opengate_a6400 export    # read-only: zips this kit's receipts, logs, and optional ro_page telemetry
    python -m tools.kits.opengate_a6400 selftest  # no camera: runs the full lifecycle + negative cases on SimDriver

What the kit touches on the camera:
  * check / verify / watch / export only read: /proc files, im.elf process memory (debugger OP_MEM),
    library files, and logs under /tmp_bt. The kit NEVER writes to /dev/mem.
  * Optional read-only ro_page telemetry (--ro-page) is gated by tools/devmem_policy.py: only
    verified SIGBUS-catching pages (PA 0x044B0000 for Lost CAMOUT_V at 0x044B02B9) run automatically;
    GO pages (PA 0x04200000 for drive_key/mode_idx at 0x04200B64..0x04200B70) require explicit
    per-page --ro-page-go authorization.
  * apply writes one file, /tmp_bt/mods/OpenGate.mod (read back and hash-checked). The mod itself
    is switched ON by the user in MENU -> Mods -> Open Gate >; Mod Loader v2 must already be installed.
  * reload writes the same file through a .part + rename and publishes /tmp_bt/mlv2/reload; the loader
    core swaps the enabled copy on the Sony UI thread (E0576) and the kit reads the hook back.
  * putback removes /tmp_bt/mods/OpenGate.mod only after the mod's log and live hook confirm STOCK.

Receipts go to artifacts/tests/opengate_a6400_kit/ (ignored by Git).
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import re
import struct
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from tools import devmem_policy
from tools.camera_transport import push_atomic

ROOT = Path(__file__).resolve().parents[2]
MOD_DIR = ROOT / "mods" / "opengate_v3"
BUILD_SCRIPT = MOD_DIR / "build_v2_wsl.sh"
PRIVATE_DIR = ROOT / "artifacts" / "tests" / "opengate_a6400_kit"

REMOTE_MOD = "/tmp_bt/mods/OpenGate.mod"
REMOTE_LOG = "/tmp_bt/mods/opengate_v3.log"
REMOTE_LOADER_LOG = "/tmp_bt/mods/mod_loader.log"
REMOTE_RO_PAGE = "/tmp_bt/ro_page"
RELOAD_REQ = "/tmp_bt/mlv2/reload"
RELOAD_RESULT = "/tmp_bt/mlv2/reload.result"

CONFLICTING_MODS = (
    "/tmp_bt/mods/OpenGateA1.mod",
    "/tmp_bt/mods/OpenGateA2.mod",
    "/tmp_bt/mods/OpenGateA3.mod",
    "/tmp_bt/mods/OpenGate32.mod",
    "/tmp_bt/mods/OpenGateSensor.mod",
)

LIBMPR_PATH = "/usr/lib/libmpr.so"
LIBMPR_SHA256 = "bb31351cbd546d88e8ff9bef006db75bd1dabfe3d2f67f359f04155cff9ab8af"
LIBMPR_BYTES = 12665872
LIBMPR_REF_BASE = 0x07144000
TKHD_HOOK_OFFSET = 0x827B24
TKHD_HOOK_REF_VA = LIBMPR_REF_BASE + TKHD_HOOK_OFFSET  # 0x0796BB24
TKHD_HOOK_STOCK = bytes.fromhex("2de9f04fb7b004af4ff00008")
TKHD_HOOK_NAME = "tkhd_ser_tramp"

PA_SENSOR_STATE = 0x04200B64  # 16 bytes: u32 drive_key, prev_drive_key, pending_drive_key; u8 mode_idx at +0x0C
PA_SENSOR_STATE_PAGE = PA_SENSOR_STATE & ~0xFFF  # 0x04200000 (devmem_policy: GO with catching=True)
PA_SENSOR_STATE_LEN = 16

PA_LOST_CAMOUT_V = 0x044B02B9  # 1 byte: Lost CAMOUT_V latch (must be 0x00)
PA_LOST_CAMOUT_V_PAGE = PA_LOST_CAMOUT_V & ~0xFFF  # 0x044B0000 (devmem_policy: ALLOWED with catching=True)
PA_LOST_CAMOUT_V_LEN = 1

DRIVE_KEY_NAMES: dict[int, str] = {
    0x1F: "4K24p",
    0x89: "4K25p",
    0x44: "Mode10_HD_FullFOV",
    0x07: "HD24p_stock",
    0x05: "HD25p_30p_stock",
}

MODE_IDX_NAMES: dict[int, str] = {
    16: "4K24p",
    17: "4K25p",
    10: "Mode10",
}

DEFAULT_IDENTITY: dict[str, Any] = {
    "schema_version": 2,
    "kit": "opengate_a6400",
    "mod": "OpenGate.mod (opengate_v3)",
    "model": "ILCE-6400",
    "firmware": "2.00 (captured camera layout 8.2.6.0)",
    "libraries": {
        LIBMPR_PATH: {
            "bytes": LIBMPR_BYTES,
            "sha256": LIBMPR_SHA256,
            "source": (
                "artifacts/dumps/a6400-live-lib/libmpr.so, captured from the camera; its size matches "
                "the libmpr.so mappings in tools/native_camera/mlv2/reference_layout_ilce6400.txt"
            ),
            "local_copy": "artifacts/dumps/a6400-live-lib/libmpr.so",
        },
    },
    "avcam": {
        "sha256": "dd8f8d0cc74ad4b70100e5728cf8b159b5155e7fb50eaf1147b99c9054740209",
        "source": "artifacts/hardware/av-cam-camera-original.bin (ORIL RAM image, base VA 0x635C6000)",
        "read_by_check": False,
        "note": (
            "The kit never writes to /dev/mem. By default check/verify do not read /dev/mem DRAM; "
            "optional read-only ro_page telemetry (--ro-page) enforces tools/devmem_policy.py "
            "(PA 0x044B0000 ALLOWED, PA 0x04200000 requires explicit --ro-page-go 0x04200000). "
            "OpenGate.mod verifies the ORIL header and every target site before committing."
        ),
    },
    "mod_loader": {
        "core": "/tmp_bt/mlv2/core.bin",
        "mods_dir": "/tmp_bt/mods",
        "reference_layout": "tools/native_camera/mlv2/reference_layout_ilce6400.txt",
    },
}

READY_MAX_AGE_S = 30 * 60
MAX_MOD_BYTES = 1024 * 1024
MAX_LOG_BYTES = 64 * 1024
HOOK_SEARCH_WINDOW = 0x10000  # +/- bytes around the expected hook offset searched in live memory
OP_INFO = 1  # tools.camera_debugger.OP_INFO
OP_EXEC = 3  # tools.camera_debugger.OP_EXEC
OP_PS = 6  # tools.camera_debugger.OP_PS
ENOENT = 2
# Mod Loader v2 writes `ldr.w pc, [pc, #4]; nop; nop; <address>` over a hooked target (SMOD v2 template).
HOOK_JUMP_PREFIX = bytes.fromhex("dff804f000bf00bf")
# exec commands the kit may repeat after a dropped link: they only read.
READONLY_EXEC_PREFIXES = (
    "cat ",
    "test -f ",
    "busybox sha256sum ",
    "sha256sum ",
    "busybox tail ",
    "ls ",
    REMOTE_RO_PAGE + " ",
)


class KitError(RuntimeError):
    """A refusal: the kit stops before doing anything it cannot justify."""


# --------------------------------------------------------------------------- mod specification

@dataclass(frozen=True)
class Hook:
    name: str
    ref_va: int
    stock: bytes
    lib: str
    offset: int


@dataclass(frozen=True)
class ModSpec:
    mod_name: str
    remote_mod: str
    remote_log: str
    hooks: tuple[Hook, ...]


_HOOK_LITERAL = re.compile(r'--hook\s+"0x([0-9A-Fa-f]+):([0-9A-Fa-f]+):([A-Za-z0-9_]+)"')
_HOOK_VAR = re.compile(r'--hook\s+"\$\{?HOOK_VA\}?:([0-9A-Fa-f]+):([A-Za-z0-9_]+)"')
_MAP_LINE = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+([0-9a-f]+)\s+\S+\s+\d+\s+(\S+)\s*$")


def parse_maps(text: str) -> dict[str, int]:
    """Base address of each file mapped r-xp at file offset 0."""
    bases: dict[str, int] = {}
    for line in text.splitlines():
        m = _MAP_LINE.match(line.strip())
        if m and m.group(3).startswith("r-x") and int(m.group(4), 16) == 0:
            bases.setdefault(m.group(5), int(m.group(1), 16))
    return bases


def _resolve_hook_va_for_target(build_script: str, target: str = "ilce_6400") -> int | None:
    """Resolve HOOK_VA="..." for a target branch inside build_v2_wsl.sh."""
    branch = re.search(
        rf'"{re.escape(target)}"\s*\].*?HOOK_VA\s*=\s*"?0x([0-9A-Fa-f]+)"?',
        build_script,
        re.S,
    )
    if branch:
        return int(branch.group(1), 16)
    fallback = re.search(r'HOOK_VA\s*=\s*"?0x([0-9A-Fa-f]+)"?', build_script)
    return int(fallback.group(1), 16) if fallback else None


def parse_mod_spec(build_script: str, reference_layout: str, *, target: str = "ilce_6400") -> ModSpec:
    """Parse hook target(s) from an OpenGate v3 build_v2_wsl.sh against the reference layout."""
    bases = parse_maps(reference_layout)
    raw_hooks: list[tuple[int, bytes, str]] = []
    for va, stock, name in _HOOK_LITERAL.findall(build_script):
        raw_hooks.append((int(va, 16), bytes.fromhex(stock), name))
    if not raw_hooks:
        hook_va = _resolve_hook_va_for_target(build_script, target=target)
        for stock, name in _HOOK_VAR.findall(build_script):
            if hook_va is None:
                raise KitError(f"HOOK_VA for target {target} could not be resolved from build_v2_wsl.sh")
            raw_hooks.append((hook_va, bytes.fromhex(stock), name))
    if not raw_hooks:
        raise KitError("could not find any --hook declaration in build_v2_wsl.sh")

    hooks: list[Hook] = []
    for ref_va, stock, name in raw_hooks:
        owner = next(
            ((lib, base) for lib, base in sorted(bases.items(), key=lambda kv: -kv[1]) if base <= ref_va),
            None,
        )
        if owner is None:
            raise KitError(f"hook {name} at 0x{ref_va:08x} is outside the reference layout")
        hooks.append(Hook(name, ref_va, stock, owner[0], ref_va - owner[1]))
    return ModSpec("OpenGate", REMOTE_MOD, REMOTE_LOG, tuple(hooks))


def default_mod_spec(root: Path = ROOT) -> ModSpec:
    """Pinned OpenGate v3 spec for ILCE-6400 2.00 captured (8.2.6.0) libmpr.so +0x827B24."""
    identity = load_identity(root)
    layout_path = root / identity["mod_loader"]["reference_layout"]
    if layout_path.is_file():
        bases = parse_maps(layout_path.read_text(encoding="utf-8"))
        libmpr_base = bases.get(LIBMPR_PATH, LIBMPR_REF_BASE)
    else:
        libmpr_base = LIBMPR_REF_BASE
    hook = Hook(
        name=TKHD_HOOK_NAME,
        ref_va=libmpr_base + TKHD_HOOK_OFFSET,
        stock=TKHD_HOOK_STOCK,
        lib=LIBMPR_PATH,
        offset=TKHD_HOOK_OFFSET,
    )
    return ModSpec("OpenGate", REMOTE_MOD, REMOTE_LOG, (hook,))


def load_mod_spec(root: Path = ROOT) -> ModSpec:
    """Load OpenGate v3 spec from mods/opengate_v3/build_v2_wsl.sh when present, else pinned defaults."""
    build_path = root / BUILD_SCRIPT.relative_to(ROOT)
    identity = load_identity(root)
    layout_path = root / identity["mod_loader"]["reference_layout"]
    if build_path.is_file() and layout_path.is_file():
        return parse_mod_spec(
            build_path.read_text(encoding="utf-8"),
            layout_path.read_text(encoding="utf-8"),
            target="ilce_6400",
        )
    return default_mod_spec(root)


def load_identity(root: Path = ROOT) -> dict[str, Any]:
    """Return the pinned ILCE-6400 2.00 captured (8.2.6.0) identity record."""
    override = root / "mods" / "opengate_v3" / "kit" / "identity.json"
    if override.is_file():
        return json.loads(override.read_text(encoding="utf-8"))
    return copy.deepcopy(DEFAULT_IDENTITY)


# --------------------------------------------------------------------------- mod log (OpenGate v3)

_LOG_PREFIX = re.compile(r"^(OGV3_ON|OGV3_CFG|OGV3_OFF)\b(.*)$")
_HOOK_K = re.compile(r"^HOOK\s+k\b(.*)$")
_KV = re.compile(r"([A-Za-z0-9_]+)=([^\s]+)")


@dataclass(frozen=True)
class LogLine:
    action: str
    written: int
    already: int
    mismatched: int
    active: int | None
    error: str | None
    fields: dict[str, str]
    raw: str


def _parse_hex_or_int(val: str) -> int | None:
    try:
        return int(val, 16)
    except ValueError:
        return None


def parse_log_line(line: str) -> LogLine | None:
    """Parse an OpenGate v3 state line (OGV3_ON / OGV3_CFG / OGV3_OFF)."""
    raw = line.strip()
    m = _LOG_PREFIX.match(raw)
    if not m:
        return None
    action, rest = m.group(1), m.group(2)
    fields = dict(_KV.findall(rest))
    if not fields:
        return None
    err = fields.get("err")
    if err is None and not any(k in fields for k in ("w", "a", "x", "act")):
        return None
    w = _parse_hex_or_int(fields["w"]) if "w" in fields else 0
    a = _parse_hex_or_int(fields["a"]) if "a" in fields else 0
    x = _parse_hex_or_int(fields["x"]) if "x" in fields else 0
    act = _parse_hex_or_int(fields["act"]) if "act" in fields else None
    if w is None or a is None or x is None or ("act" in fields and act is None):
        return None
    return LogLine(action, w, a, x, act, err, fields, raw)


def last_log_line(text: str) -> LogLine | None:
    for line in reversed(text.strip().splitlines()):
        parsed = parse_log_line(line)
        if parsed:
            return parsed
    return None


def _fmt_fp16(raw_hex: str) -> str:
    val = _parse_hex_or_int(raw_hex)
    if val is None:
        return raw_hex
    if (val & 0xFFFF) == 0:
        return str(val >> 16)
    return f"{val / 65536.0:.2f}"


def describe_hook_line(line: str) -> str | None:
    """Human form of an OpenGate v3 `HOOK k ...` line (one per tkhd v0 serialization)."""
    m = _HOOK_K.match(line.strip())
    if not m:
        return None
    fields = dict(_KV.findall(m.group(1)))
    if not fields:
        return None
    act = fields.get("act", "?")
    w_str = _fmt_fp16(fields["w"]) if "w" in fields else "?"
    h_in_str = _fmt_fp16(fields["h_in"]) if "h_in" in fields else "?"
    h_out_str = _fmt_fp16(fields["h_out"]) if "h_out" in fields else "?"
    r_val = _parse_hex_or_int(fields["r"]) if "r" in fields else None
    r_str = f"0x{r_val:x}" if r_val is not None else fields.get("r", "?")
    extras = [
        f"{k}={v}"
        for k, v in fields.items()
        if k not in ("act", "w", "h_in", "h_out", "r")
    ]
    extra_suffix = (" " + " ".join(extras)) if extras else ""
    return f"tkhd_ser act={act} {w_str}x{h_in_str} -> {w_str}x{h_out_str} (r={r_str}){extra_suffix}"


def parse_mod_log(text: str, spec: ModSpec | None = None) -> dict[str, Any]:
    """Group OpenGate v3 log events (OGV3_ON / OGV3_CFG / OGV3_OFF) and HOOK k calls."""
    del spec  # reserved for signature compatibility
    events: list[dict[str, Any]] = []
    hooks_since_on: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        summary = parse_log_line(line)
        if summary:
            entry: dict[str, Any] = {
                "line": line,
                "action": summary.action,
                "written": summary.written,
                "already": summary.already,
                "mismatched": summary.mismatched,
                "active": summary.active,
                "error": summary.error,
                "fields": summary.fields,
            }
            events.append(entry)
            if summary.action == "OGV3_ON" or (summary.action == "OGV3_CFG" and summary.active == 1):
                hooks_since_on = []
        elif _HOOK_K.match(line):
            hooks_since_on.append(describe_hook_line(line) or line)
    return {
        "events": events[-10:],
        "last": events[-1] if events else None,
        "hooks_since_last_on": hooks_since_on,
    }


def classify_log(line: LogLine | None, spec: ModSpec | None = None) -> tuple[str, str]:
    """(state, explanation) for the newest log line: APPLIED, STOCK, MIXED or NONE."""
    del spec
    if line is None:
        return "NONE", "the mod has not logged an OGV3_ON, OGV3_CFG, or OGV3_OFF in this power-on"
    if line.error is not None:
        extra = ""
        if "pa" in line.fields:
            extra += f" pa=0x{line.fields['pa']}"
        if "cur" in line.fields:
            extra += f" cur=0x{line.fields['cur']}"
        return "MIXED", f"{line.action}: error={line.error}{extra}"
    if line.mismatched != 0:
        return "MIXED", (
            f"{line.action}: w={line.written} a={line.already} x={line.mismatched} "
            f"(nonzero site mismatches)"
        )
    if line.action == "OGV3_OFF":
        if line.active not in (None, 0):
            return "MIXED", f"OGV3_OFF reported active={line.active} (expected 0)"
        return "STOCK", f"OGV3_OFF: w={line.written} a={line.already} x=0 act={line.active if line.active is not None else 0}"
    if line.action == "OGV3_ON":
        if line.active == 0:
            return "MIXED", f"OGV3_ON reported act=0 (w={line.written} a={line.already} x=0)"
        return "APPLIED", f"OGV3_ON: w={line.written} a={line.already} x=0 act={line.active if line.active is not None else 1}"
    # OGV3_CFG: act=1 -> APPLIED, act=0 -> STOCK, omitted act -> APPLIED
    if line.active == 0:
        return "STOCK", f"OGV3_CFG: w={line.written} a={line.already} x=0 act=0"
    return "APPLIED", f"OGV3_CFG: w={line.written} a={line.already} x=0 act={line.active if line.active is not None else 1}"


# --------------------------------------------------------------------------- optional read-only ro_page telemetry

def parse_ro_page_sensor_state(hex_text: str) -> dict[str, Any]:
    """Parse 16 bytes read via ro_page from PA 0x04200B64..0x04200B73."""
    cleaned = re.sub(r"\s+", "", hex_text).lower()
    if not re.fullmatch(r"[0-9a-f]{32}", cleaned):
        raise KitError(f"ro_page sensor_state expected 16 bytes (32 hex chars), got {cleaned!r}")
    raw = bytes.fromhex(cleaned)
    drive_key, prev_key, pending_key = struct.unpack_from("<III", raw, 0)
    mode_idx = raw[12]
    return {
        "pa": f"0x{PA_SENSOR_STATE:08X}",
        "drive_key": f"0x{drive_key:08X}",
        "drive_key_name": DRIVE_KEY_NAMES.get(drive_key, "unknown"),
        "prev_drive_key": f"0x{prev_key:08X}",
        "pending_drive_key": f"0x{pending_key:08X}",
        "mode_idx": mode_idx,
        "mode_idx_name": MODE_IDX_NAMES.get(mode_idx, "unknown"),
        "raw_hex": cleaned,
    }


def parse_ro_page_lost_camout_v(hex_text: str) -> dict[str, Any]:
    """Parse 1 byte read via ro_page from PA 0x044B02B9 (Lost CAMOUT_V latch)."""
    cleaned = re.sub(r"\s+", "", hex_text).lower()
    if not re.fullmatch(r"[0-9a-f]{2}", cleaned):
        raise KitError(f"ro_page lost_camout_v expected 1 byte (2 hex chars), got {cleaned!r}")
    val = int(cleaned, 16)
    return {
        "pa": f"0x{PA_LOST_CAMOUT_V:08X}",
        "value": val,
        "hex": f"0x{val:02X}",
        "ok": val == 0,
    }


def read_ro_page_telemetry(
    dbg: Any,
    *,
    go_pages: set[int] | frozenset[int] = frozenset(),
    ro_page_path: str = REMOTE_RO_PAGE,
) -> dict[str, Any]:
    """Optional read-only ro_page telemetry gated strictly by tools/devmem_policy.py.

    Never writes to /dev/mem. Only reads single 4 KiB pages through the SIGBUS-guarded
    /tmp_bt/ro_page helper when present and permitted by devmem_policy (catching=True).
    """
    present = _exec(dbg, f"test -f {ro_page_path} && echo YES").strip() == "YES"
    if not present:
        return {"available": False, "reason": f"{ro_page_path} is not present on the camera"}

    telemetry: dict[str, Any] = {"available": True, "helper": ro_page_path}

    # 1. PA 0x044B02B9 (Lost CAMOUT_V latch, page 0x044B0000: ALLOWED with catching=True)
    v_camout = devmem_policy.classify(PA_LOST_CAMOUT_V_PAGE, catching=True)
    if v_camout.level == "ALLOWED" or (v_camout.level == "GO" and PA_LOST_CAMOUT_V_PAGE in go_pages):
        out = _exec(
            dbg,
            f"{ro_page_path} 0x{PA_LOST_CAMOUT_V_PAGE:08x} 0x{PA_LOST_CAMOUT_V & 0xFFF:x} {PA_LOST_CAMOUT_V_LEN}",
        ).strip()
        try:
            telemetry["lost_camout_v"] = parse_ro_page_lost_camout_v(out)
        except KitError as exc:
            telemetry["lost_camout_v"] = {"pa": f"0x{PA_LOST_CAMOUT_V:08X}", "error": str(exc), "raw": out}
    else:
        telemetry["lost_camout_v"] = {
            "pa": f"0x{PA_LOST_CAMOUT_V:08X}",
            "skipped": True,
            "policy": v_camout.level,
            "reason": v_camout.reason,
        }

    # 2. PA 0x04200B64..0x04200B70 (drive_key/mode_idx, page 0x04200000: GO with catching=True)
    v_state = devmem_policy.classify(PA_SENSOR_STATE_PAGE, catching=True)
    if v_state.level == "ALLOWED" or (v_state.level == "GO" and PA_SENSOR_STATE_PAGE in go_pages):
        out = _exec(
            dbg,
            f"{ro_page_path} 0x{PA_SENSOR_STATE_PAGE:08x} 0x{PA_SENSOR_STATE & 0xFFF:x} {PA_SENSOR_STATE_LEN}",
        ).strip()
        try:
            telemetry["sensor_state"] = parse_ro_page_sensor_state(out)
        except KitError as exc:
            telemetry["sensor_state"] = {"pa": f"0x{PA_SENSOR_STATE:08X}", "error": str(exc), "raw": out}
    else:
        telemetry["sensor_state"] = {
            "pa": f"0x{PA_SENSOR_STATE:08X}",
            "skipped": True,
            "policy": v_state.level,
            "reason": v_state.reason,
        }

    return telemetry


# --------------------------------------------------------------------------- camera access helpers

def _exec(dbg: Any, command: str) -> str:
    return dbg.request(OP_EXEC, command.encode("utf-8"))["payload"].decode("utf-8", "replace")


def read_text(dbg: Any, path: str, limit: int = MAX_LOG_BYTES) -> str | None:
    """Whole small camera file through OP_READ (no shell applets); None when it does not exist.

    The camera's shell has no `tail` link (only `busybox tail`), so logs are never read through `tail`.
    """
    try:
        data, truncated = dbg.read_all(path, limit=limit)
    except Exception as exc:  # DebuggerError from the real debugger, SimDebuggerError from the simulation
        if getattr(exc, "status", None) == -ENOENT:
            return None
        raise
    text = data.decode("utf-8", "replace")
    return text + ("\n[truncated]" if truncated else "")


def tail(text: str | None, lines: int) -> list[str]:
    return (text or "").strip().splitlines()[-lines:]


def _uptime(dbg: Any) -> float:
    text = read_text(dbg, "/proc/uptime", 64) or ""
    parts = text.split()
    if not parts:
        raise KitError("could not read /proc/uptime")
    return float(parts[0])


def find_im_pid(dbg: Any) -> int:
    listing = dbg.request(OP_PS)["payload"].decode("utf-8", "replace")
    pids = [
        int(p[0])
        for p in (line.strip().split(None, 1) for line in listing.splitlines())
        if len(p) == 2 and p[0].isdigit() and p[1].strip() == "im.elf"
    ]
    if len(pids) != 1:
        raise KitError(f"expected exactly one im.elf process, found {pids}")
    return pids[0]


def remote_sha256(dbg: Any, path: str, size: int) -> str | None:
    """SHA-256 of a camera file: `busybox sha256sum` (present on 2.00), else a bounded read-back."""
    for command in (f"busybox sha256sum {path} 2>/dev/null", f"sha256sum {path} 2>/dev/null"):
        out = _exec(dbg, command).strip().split()
        if out and re.fullmatch(r"[0-9a-f]{64}", out[0]):
            return out[0]
    data, truncated = dbg.read_all(path, limit=size + 1)
    if truncated:
        return None
    return hashlib.sha256(data).hexdigest()


def probe_transport(dbg: Any) -> dict[str, Any]:
    """Which debugger answers and which operations it serves (tcp_debugd lists them on OP_INFO)."""
    info = dbg.request(OP_INFO)["payload"].decode("utf-8", "replace")
    fields = dict(token.split("=", 1) for token in info.split() if "=" in token)
    transport = fields.get("transport", "unknown")
    ops = fields.get("ops")
    result = {"transport": transport, "pid": fields.get("pid"), "ops": ops.split(",") if ops else None}
    if transport == "tcp" and (ops is None or "mem" not in ops.split(",")):
        raise KitError(
            "the camera's tcp_debugd has no OP_MEM, so the libmpr.so hook site cannot be read. "
            "Start tcp-debugd-build-8 or later (custom_os/launcher/build_tcp_debugd_wsl.sh)"
        )
    return result


class ResilientDebugger:
    """Debugger proxy that reconnects once and repeats read-only requests after a dropped Wi-Fi link.

    Writes (push, non-allowlisted exec) are never repeated: a repeated write could double-apply.
    """

    def __init__(self, opener: Callable[[], Any]):
        self._opener = opener
        self._cm: Any = None
        self.dbg: Any = None
        self.retries = 0
        self._open()

    def _open(self, attempts: int = 3) -> None:
        for attempt in range(attempts):
            try:
                self._cm = self._opener()
                self.dbg = self._cm.__enter__()
                return
            except OSError:
                self._cm = None
                if attempt == attempts - 1:
                    raise
                self.retries += 1
                time.sleep(1.0 + attempt)

    def close(self) -> None:
        if self._cm is not None:
            with contextlib.suppress(Exception):
                self._cm.__exit__(None, None, None)
            self._cm = None

    def _retry(self, call: Callable[[], Any], retryable: bool) -> Any:
        try:
            return call()
        except OSError:
            if not retryable:
                raise
            self.retries += 1
            self.close()
            time.sleep(0.5)
            self._open()
            return call()

    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0) -> dict[str, Any]:
        retryable = op != OP_EXEC or payload.decode("utf-8", "replace").startswith(READONLY_EXEC_PREFIXES)
        return self._retry(lambda: self.dbg.request(op, payload, arg0, arg1), retryable)

    def read_all(self, path: str, limit: int = 2 * 1024 * 1024) -> tuple[bytes, bool]:
        return self._retry(lambda: self.dbg.read_all(path, limit), True)

    def memory(self, pid: int, address: int, size: int) -> bytes:
        return self._retry(lambda: self.dbg.memory(pid, address, size), True)

    def push(self, path: str, data: bytes) -> dict[str, Any]:
        return self.dbg.push(path, data)

    def ping(self) -> str:
        return self._retry(lambda: self.dbg.ping(), True)


def read_memory(dbg: Any, pid: int, address: int, size: int, chunk: int = 4000) -> bytes:
    out = bytearray()
    while len(out) < size:
        n = min(chunk, size - len(out))
        out.extend(dbg.memory(pid, address + len(out), n))
    return bytes(out)


# --------------------------------------------------------------------------- reports

@dataclass
class Report:
    command: str
    started_utc: str
    verdict: str = "NOT READY"
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def fail(self, reason: str) -> None:
        self.reasons.append(reason)

    @contextlib.contextmanager
    def timed(self, step: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self.facts.setdefault("timings_ms", {})[step] = round((time.perf_counter() - start) * 1000.0, 1)

    def to_json(self) -> dict[str, Any]:
        return {
            "kit": "opengate_a6400",
            "command": self.command,
            "started_utc": self.started_utc,
            "verdict": self.verdict,
            "reasons": self.reasons,
            "notes": self.notes,
            "facts": self.facts,
        }


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- hook diagnostics

def classify_hook_bytes(live: bytes, hook: Hook) -> str:
    if live == hook.stock:
        return "stock"
    if live.startswith(HOOK_JUMP_PREFIX) and len(live) >= len(HOOK_JUMP_PREFIX) + 4:
        return "hooked"
    return "foreign"


def find_unique(data: bytes, pattern: bytes) -> list[int]:
    hits, i = [], data.find(pattern)
    while i >= 0 and len(hits) < 4:
        hits.append(i)
        i = data.find(pattern, i + 1)
    return hits


def suggest_hook_fix(hook: Hook, found_offset: int) -> dict[str, Any]:
    shift = found_offset - hook.offset
    va = hook.ref_va + shift
    return {
        "found_offset": f"0x{found_offset:x}",
        "shift": f"{'-' if shift < 0 else '+'}0x{abs(shift):x}",
        "build_v2_wsl_line": f'--hook "0x{va:08x}:{hook.stock.hex()}:{hook.name}"',
    }


def locate_hook_live(dbg: Any, pid: int, base: int, hook: Hook, window: int = HOOK_SEARCH_WINDOW) -> dict[str, Any]:
    """Search the live library around the expected offset for the hook's stock bytes (read-only OP_MEM)."""
    start = max(0, hook.offset - window)
    blob = read_memory(dbg, pid, base + start, window * 2 + len(hook.stock))
    hits = [start + h for h in find_unique(blob, hook.stock)]
    result: dict[str, Any] = {
        "searched": f"+0x{start:x}..+0x{start + len(blob):x}",
        "hits": [f"0x{h:x}" for h in hits],
    }
    if len(hits) == 1:
        result.update(suggest_hook_fix(hook, hits[0]))
    return result


def locate_hook_local(root: Path, identity: dict[str, Any], hook: Hook) -> dict[str, Any] | None:
    """Same search in the pinned local copy of the library, when present locally."""
    pin = identity["libraries"].get(hook.lib, {})
    local = pin.get("local_copy")
    path = root / local if local else None
    if path is None or not path.is_file():
        return None
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin.get("sha256"):
        return {"local_copy": local, "error": "local copy does not match the pinned SHA-256"}
    hits = find_unique(data, hook.stock)
    result: dict[str, Any] = {"local_copy": local, "hits": [f"0x{h:x}" for h in hits]}
    if len(hits) == 1:
        result.update(suggest_hook_fix(hook, hits[0]))
    return result


# --------------------------------------------------------------------------- camera inspection

def read_hook_states(dbg: Any, pid: int, bases: dict[str, int], spec: ModSpec) -> dict[str, Any]:
    hooks: dict[str, Any] = {}
    for hook in spec.hooks:
        base = bases.get(hook.lib)
        if base is None:
            hooks[hook.name] = {"lib": hook.lib, "mapped": False, "state": "unmapped"}
            continue
        live = dbg.memory(pid, base + hook.offset, len(hook.stock))
        state = classify_hook_bytes(live, hook)
        entry: dict[str, Any] = {
            "lib": hook.lib,
            "offset": f"0x{hook.offset:x}",
            "live": live.hex(),
            "expected_stock": hook.stock.hex(),
            "stock": state == "stock",
            "state": state,
        }
        if state == "hooked":
            entry["jumps_to"] = f"0x{struct.unpack_from('<I', live, len(HOOK_JUMP_PREFIX))[0]:08x}"
        hooks[hook.name] = entry
    return hooks


def find_conflicting_mods(dbg: Any) -> list[str]:
    """Read-only check for stale legacy OpenGate mods in /tmp_bt/mods."""
    found: list[str] = []
    for path in CONFLICTING_MODS:
        if _exec(dbg, f"test -f {path} && echo YES").strip() == "YES":
            found.append(path)
    return found


def inspect(
    dbg: Any,
    spec: ModSpec,
    identity: dict[str, Any],
    report: Report,
    root: Path = ROOT,
    *,
    ro_page: bool = False,
    go_pages: set[int] | frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Read-only snapshot used by check, verify, putback, reload and cycle."""
    facts: dict[str, Any] = report.facts
    with report.timed("transport"):
        facts["transport"] = probe_transport(dbg)
        facts["uptime_start"] = _uptime(dbg)
        pid = find_im_pid(dbg)
        facts["im_pid"] = pid
        maps_raw, _ = dbg.read_all(f"/proc/{pid}/maps", limit=256 * 1024)
        bases = parse_maps(maps_raw.decode("utf-8", "replace"))
        facts["bases"] = {lib: f"0x{bases[lib]:08x}" for lib in identity["libraries"] if lib in bases}

    with report.timed("library_hashes"):
        libs: dict[str, Any] = {}
        for path, pin in identity["libraries"].items():
            digest = remote_sha256(dbg, path, int(pin["bytes"]))
            libs[path] = {"sha256": digest, "match": digest == pin["sha256"], "base": bases.get(path)}
        facts["libraries"] = libs

    with report.timed("sites"):
        hooks = read_hook_states(dbg, pid, bases, spec)
        for hook in spec.hooks:
            entry = hooks[hook.name]
            if entry["state"] == "foreign":
                entry["live_search"] = locate_hook_live(dbg, pid, bases[hook.lib], hook)
                local = locate_hook_local(root, identity, hook)
                if local is not None:
                    entry["local_search"] = local
        facts["hooks"] = hooks

    with report.timed("logs"):
        facts["mod_loader_core"] = _exec(dbg, f"test -f {identity['mod_loader']['core']} && echo YES").strip() == "YES"
        facts["conflicting_mods"] = find_conflicting_mods(dbg)
        staged = _exec(dbg, f"test -f {spec.remote_mod} && echo YES").strip() == "YES"
        facts["staged_mod"] = None
        if staged:
            blob, truncated = dbg.read_all(spec.remote_mod, limit=MAX_MOD_BYTES + 1)
            facts["staged_mod"] = None if truncated else hashlib.sha256(blob).hexdigest()
        log_text = read_text(dbg, spec.remote_log) or ""
        facts["mod_log_tail"] = tail(log_text, 16)
        facts["mod_log"] = parse_mod_log(log_text, spec)
        state, why = classify_log(last_log_line(log_text), spec)
        facts["mod_log_state"] = state
        facts["mod_log_detail"] = why
        facts["loader_log_tail"] = tail(read_text(dbg, REMOTE_LOADER_LOG), 12)
        facts["reload_result"] = (read_text(dbg, RELOAD_RESULT, 256) or "").strip() or None
        if ro_page:
            facts["ro_page"] = read_ro_page_telemetry(dbg, go_pages=go_pages)
        facts["uptime_end"] = _uptime(dbg)

    if facts["uptime_end"] < facts["uptime_start"]:
        report.fail("camera uptime went backwards during the session: it restarted")
    if hasattr(dbg, "retries"):
        facts["transport_retries"] = dbg.retries
    report.notes.append(identity["avcam"]["note"])
    return facts


def capture_failure_context(dbg: Any, report: Report) -> None:
    """On any non-success verdict: collect read-only diagnostic context via shared transport helper."""
    from tools.camera_transport import capture_failure_context as _capture_ctx

    ctx = _capture_ctx(dbg)
    report.facts["klog_tail"] = ctx.get("klog_tail", [])
    if ctx.get("loader_log_tail"):
        report.facts["loader_log_tail"] = ctx["loader_log_tail"]
    if ctx.get("reload_result"):
        report.facts["reload_result"] = ctx["reload_result"]
    if ctx.get("errors"):
        report.facts["failure_context_errors"] = ctx["errors"]


def _hook_reason(name: str, info: dict[str, Any]) -> str:
    reason = (
        f"hook {name}: {info['lib']}+{info['offset']} holds {info['live']}, the mod expects "
        f"{info['expected_stock']}; Mod Loader v2 would refuse or misplace this hook"
    )
    search = info.get("live_search") or {}
    if search.get("build_v2_wsl_line"):
        reason += (
            f". The stock bytes are at +{search['found_offset']} in the live library (shift "
            f"{search['shift']}): use {search['build_v2_wsl_line']} in build_v2_wsl.sh"
        )
    elif search:
        reason += f". Live search {search.get('searched')} found {len(search.get('hits', []))} copies"
    return reason


def check(dbg: Any, spec: ModSpec, identity: dict[str, Any], root: Path = ROOT) -> Report:
    """Read-only preflight: libmpr.so SHA-256, live +0x827B24 stock bytes, MLv2, no stale conflicts."""
    report = Report("check", _now())
    facts = inspect(dbg, spec, identity, report, root)
    for path, info in facts["libraries"].items():
        if info["base"] is None:
            report.fail(f"{path} is not mapped in im.elf")
        if not info["match"]:
            report.fail(
                f"{path} SHA-256 {info['sha256']} is not the {identity['firmware']} build this kit was "
                f"made for ({identity['libraries'][path]['sha256']})"
            )
    for name, info in facts["hooks"].items():
        if not info.get("mapped", True):
            report.fail(f"{info['lib']} is not mapped, so hook {name} cannot be checked")
        elif info["state"] == "hooked":
            report.fail(f"hook {name} is already installed (jumps to {info['jumps_to']}): a mod is active")
        elif not info["stock"]:
            report.fail(_hook_reason(name, info))
    if not facts["mod_loader_core"]:
        report.fail("Mod Loader v2 is not installed in this power-on (no /tmp_bt/mlv2/core.bin)")
    if facts["conflicting_mods"]:
        report.fail(
            "conflicting legacy OpenGate mod(s) found in /tmp_bt/mods: "
            + ", ".join(facts["conflicting_mods"])
            + "; remove them before staging OpenGate.mod"
        )
    if facts["mod_log_state"] in ("APPLIED", "MIXED"):
        report.fail(f"the mod is not off: {facts['mod_log_detail']}")
    if not report.reasons:
        report.verdict = "READY (stock preflight)"
    else:
        capture_failure_context(dbg, report)
    return report


def verify(
    dbg: Any,
    spec: ModSpec,
    identity: dict[str, Any],
    root: Path = ROOT,
    *,
    ro_page: bool = False,
    go_pages: set[int] | frozenset[int] = frozenset(),
) -> Report:
    """Read-only verification of OpenGate v3 log, live libmpr.so tkhd hook, and optional ro_page telemetry."""
    report = Report("verify", _now())
    facts = inspect(dbg, spec, identity, report, root, ro_page=ro_page, go_pages=go_pages)
    state = facts["mod_log_state"]
    hook_states = {name: info["state"] for name, info in facts["hooks"].items()}
    facts["hook_states"] = hook_states
    hooks_on = bool(hook_states) and set(hook_states.values()) == {"hooked"}
    hooks_off = bool(hook_states) and set(hook_states.values()) == {"stock"}

    # Check optional ro_page Lost CAMOUT_V latch
    camout_fault = False
    ro_info = facts.get("ro_page")
    if isinstance(ro_info, dict) and ro_info.get("available"):
        camout = ro_info.get("lost_camout_v")
        if isinstance(camout, dict) and camout.get("ok") is False:
            camout_fault = True
            report.fail(
                f"Lost CAMOUT_V latch at {camout['pa']} is non-zero ({camout['hex']}): "
                "stop recording and switch Open Gate OFF immediately"
            )
        sensor = ro_info.get("sensor_state")
        if isinstance(sensor, dict) and "drive_key" in sensor:
            report.notes.append(
                f"ro_page sensor state: drive_key={sensor['drive_key']} ({sensor['drive_key_name']}), "
                f"mode_idx={sensor['mode_idx']} ({sensor['mode_idx_name']})"
            )

    if not camout_fault and state == "APPLIED" and hooks_on:
        report.verdict = "APPLIED"
    elif not camout_fault and state in ("STOCK", "NONE") and hooks_off:
        report.verdict = "STOCK"
    else:
        report.verdict = "MIXED"
        report.fail(
            f"mod log: {facts['mod_log_detail']}; hooks: "
            + ", ".join(f"{n}={s}" for n, s in hook_states.items())
        )
        if state == "APPLIED" and not hooks_on:
            report.fail(
                "the mod logged APPLIED but its live libmpr.so tkhd hook is not installed: "
                "Mod Loader v2 refused it (see loader_log_tail) or another mod owns those bytes"
            )
        report.notes.append(
            "Switch Open Gate OFF in MENU -> Mods -> Open Gate > and run verify again. "
            "If it still is not STOCK, power off the camera and pull the battery for 10 seconds "
            "(cold boot reloads libmpr.so and av-cam.bin from flash)."
        )
        capture_failure_context(dbg, report)

    hooks_seen = facts["mod_log"]["hooks_since_last_on"]
    if report.verdict == "APPLIED":
        report.notes.append(
            "tkhd_ser hook calls since ON/CFG: "
            + ("; ".join(hooks_seen) if hooks_seen else "none yet (record a clip to log one HOOK k line per video track)")
        )
    return report


# --------------------------------------------------------------------------- receipts

def write_receipt(report: Report, private_dir: Path = PRIVATE_DIR) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = private_dir / f"{stamp}-{report.command}"
    suffix = 1
    while folder.exists():
        suffix += 1
        folder = private_dir / f"{stamp}-{report.command}-{suffix}"
    folder.mkdir(parents=True)
    path = folder / f"{report.command}.json"
    path.write_text(json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8")
    return path


def latest_ready(private_dir: Path = PRIVATE_DIR) -> dict[str, Any] | None:
    receipts = sorted(private_dir.glob("*-check*/check.json")) if private_dir.is_dir() else []
    for path in reversed(receipts):
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if data.get("verdict", "").startswith("READY") else None
    return None


def require_fresh_ready(previous: dict[str, Any] | None, current: Report) -> None:
    """apply only runs after a READY check from this power-on and this camera build."""
    if previous is None:
        raise KitError("no READY check on record: run `check` first")
    if not current.verdict.startswith("READY"):
        raise KitError("the check made just now is NOT READY: " + "; ".join(current.reasons))
    then = previous["facts"]
    now = current.facts
    if now["uptime_start"] < then["uptime_end"]:
        raise KitError("the camera restarted since the READY check: run `check` again")
    if now["uptime_start"] - then["uptime_end"] > READY_MAX_AGE_S:
        raise KitError("the READY check is older than 30 minutes: run `check` again")
    for path, info in now["libraries"].items():
        if then["libraries"].get(path, {}).get("sha256") != info["sha256"]:
            raise KitError(f"{path} changed since the READY check")


# --------------------------------------------------------------------------- commands

def apply(
    dbg: Any,
    spec: ModSpec,
    identity: dict[str, Any],
    mod_bytes: bytes,
    confirm: Callable[[str], bool],
    private_dir: Path = PRIVATE_DIR,
) -> Report:
    previous = latest_ready(private_dir)
    current = check(dbg, spec, identity)
    write_receipt(current, private_dir)
    require_fresh_ready(previous, current)
    if not 0 < len(mod_bytes) <= MAX_MOD_BYTES:
        raise KitError("the .mod file is empty or larger than 1 MiB")
    digest = hashlib.sha256(mod_bytes).hexdigest()
    if not confirm(f"Stage OpenGate.mod ({len(mod_bytes)} bytes, sha256 {digest[:16]}...) in {spec.remote_mod}?"):
        raise KitError("not confirmed; nothing was written")
    report = Report("apply", _now(), verdict="STAGED")
    with report.timed("push"):
        # A dropped reply from the rename leaves the outcome unknown.
        result = push_atomic(dbg, spec.remote_mod, mod_bytes, max_attempts=1, unique_part=True)
    report.facts.update(
        {
            "remote_path": spec.remote_mod,
            "sha256": digest,
            "bytes": len(mod_bytes),
            "readback_verified": bool(result.get("readback_verified")),
            "uptime": _uptime(dbg),
        }
    )
    report.notes.append(
        "Next, on the camera: MENU -> Mods -> Open Gate > -> select tier and switch Mod Status ON, "
        "leave the menu, then run `verify` (or let `watch --until APPLIED` follow it)."
    )
    return report


def putback(dbg: Any, spec: ModSpec, identity: dict[str, Any], private_dir: Path = PRIVATE_DIR) -> Report:
    report = verify(dbg, spec, identity)
    report.command = "putback"
    if report.verdict != "STOCK":
        report.notes.insert(0, "Switch 'Open Gate' OFF in MENU -> Mods -> Open Gate > first, then run putback again.")
        return report
    staged = report.facts.get("staged_mod")
    pushed = (
        [
            json.loads(p.read_text(encoding="utf-8")).get("facts", {}).get("sha256")
            for p in sorted(private_dir.glob("*-apply*/apply.json"))
            + sorted(private_dir.glob("*-reload*/reload.json"))
        ]
        if private_dir.is_dir()
        else []
    )
    if staged and staged in pushed:
        _exec(dbg, f"rm {spec.remote_mod}")
        gone = _exec(dbg, f"test -f {spec.remote_mod} || echo GONE").strip() == "GONE"
        report.facts["staged_mod_removed"] = gone
        if not gone:
            report.verdict = "STOCK (staged .mod not removed)"
    elif staged:
        report.notes.append(f"{spec.remote_mod} was not staged by this kit (hash unknown); it was left in place.")
    return report


def reload(
    dbg: Any,
    spec: ModSpec,
    identity: dict[str, Any],
    mod_bytes: bytes,
    confirm: Callable[[str], bool],
    *,
    timeout: float = 120.0,
    wait: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> Report:
    """Replace the enabled OpenGate.mod copy without a menu toggle (Mod Loader v2 reload request, E0576)."""
    from tools.research.reload_mod import hook_bytes, parse_result, parse_smod_v2

    report = Report("reload", _now())
    before = inspect(dbg, spec, identity, Report("reload-precheck", _now()))
    report.facts["before"] = {k: before[k] for k in ("mod_log_state", "hooks", "staged_mod")}
    if before["mod_log_state"] != "APPLIED":
        raise KitError(
            f"reload replaces an enabled mod; the mod log says {before['mod_log_state']} "
            f"({before['mod_log_detail']}). For a first run use apply and switch it ON"
        )
    core, _ = dbg.read_all(identity["mod_loader"]["core"], limit=256 * 1024)
    if RELOAD_REQ.encode() not in core:
        raise KitError("the installed Mod Loader v2 core has no reload request path (not reload-capable)")
    try:
        smod = parse_smod_v2(mod_bytes)
    except ValueError as exc:
        raise KitError(f"not a valid SMOD v2 file: {exc}") from exc
    for h in smod["hooks"]:
        match = [x for x in spec.hooks if x.ref_va == h["target"]]
        if not match or h["orig"] != match[0].stock:
            raise KitError(f"the .mod hook at 0x{h['target']:08x} does not match the pinned spec; rebuild OpenGate.mod")
    digest = hashlib.sha256(mod_bytes).hexdigest()
    if not confirm(f"Replace the enabled OpenGate.mod copy with {len(mod_bytes)} bytes (sha256 {digest[:16]}...)?"):
        raise KitError("not confirmed; nothing was written")
    name = Path(spec.remote_mod).name
    with report.timed("stage"):
        report.facts["push"] = dbg.push(f"/tmp_bt/mods/.{name}.part", mod_bytes)
        _exec(dbg, f"mv -f /tmp_bt/mods/.{name}.part {spec.remote_mod}")
        _exec(dbg, f"rm -f {RELOAD_RESULT}")
        dbg.push(RELOAD_REQ + ".part", name.encode() + b"\n")
        _exec(dbg, f"mv -f {RELOAD_REQ}.part {RELOAD_REQ}")
    say("Reload request published: open the Sony menu or move within it so the loader core acts.")
    result = None
    with report.timed("wait_result"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = read_text(dbg, RELOAD_RESULT, 256)
            result = parse_result(text.split("\n")[0]) if text and text.strip() else None
            if result:
                break
            wait(1.0)
    report.facts.update(
        {
            "sha256": digest,
            "bytes": len(mod_bytes),
            "result": f"{result[0]} {result[1]:08x}" if result else None,
        }
    )
    if result is None:
        report.verdict = "NO RESULT"
        report.fail(
            f"no {RELOAD_RESULT} within {timeout:.0f} s; the request may still be pending "
            f"({RELOAD_REQ} is consumed at the next menu refresh)"
        )
        capture_failure_context(dbg, report)
        return report
    if result[0] != "reload_ok":
        report.verdict = "RELOAD REFUSED"
        report.fail(f"loader answered {result[0]} 0x{result[1]:08x}; the old copy stays active")
        report.facts["loader_log_tail"] = tail(read_text(dbg, REMOTE_LOADER_LOG), 12)
        capture_failure_context(dbg, report)
        return report
    copy_base = result[1]
    pid = find_im_pid(dbg)
    maps_raw, _ = dbg.read_all(f"/proc/{pid}/maps", limit=256 * 1024)
    bases = parse_maps(maps_raw.decode("utf-8", "replace"))
    hooks_ok = True
    for h in smod["hooks"]:
        hook = next(x for x in spec.hooks if x.ref_va == h["target"])
        live = dbg.memory(pid, bases[hook.lib] + hook.offset, h["size"])
        expected = hook_bytes(h, copy_base)
        report.facts.setdefault("hooks_after", {})[hook.name] = {"live": live.hex(), "expected": expected.hex()}
        hooks_ok &= live == expected
    code = read_memory(dbg, pid, copy_base, smod["code_size"])
    report.facts["hooks_point_to_new_copy"] = hooks_ok
    report.facts["resident_code_matches_file"] = code == smod["code"]
    after = verify(dbg, spec, identity)
    report.facts["verify_after"] = {"verdict": after.verdict, "reasons": after.reasons}
    report.verdict = "RELOADED" if hooks_ok and code == smod["code"] and after.verdict == "APPLIED" else "MIXED"
    if report.verdict != "RELOADED":
        report.fail(
            "after reload_ok the hook or resident code does not match the new file, or verify is "
            f"{after.verdict}"
        )
        capture_failure_context(dbg, report)
    return report


def export(
    dbg: Any | None,
    private_dir: Path = PRIVATE_DIR,
    *,
    ro_page: bool = False,
    go_pages: set[int] | frozenset[int] = frozenset(),
) -> Path:
    """Zip this kit's receipts plus a read-only log snapshot. Never reads /setting or Backup files."""
    private_dir.mkdir(parents=True, exist_ok=True)
    snapshot: dict[str, str] = {}
    if dbg is not None:
        snapshot["uptime.txt"] = read_text(dbg, "/proc/uptime", 64) or ""
        snapshot["version.txt"] = read_text(dbg, "/proc/version", 1024) or ""
        snapshot["opengate_v3.log"] = read_text(dbg, REMOTE_LOG) or ""
        snapshot["mod_loader.log"] = read_text(dbg, REMOTE_LOADER_LOG) or ""
        snapshot["reload.result"] = read_text(dbg, RELOAD_RESULT, 256) or ""
        snapshot["klog-tail.txt"] = _exec(dbg, "busybox tail -n 200 /proc/klog 2>/dev/null")
        if ro_page:
            snapshot["ro_page_telemetry.json"] = json.dumps(
                read_ro_page_telemetry(dbg, go_pages=go_pages), indent=2
            ) + "\n"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = private_dir / f"opengate_a6400-logs-{stamp}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(private_dir.rglob("*.json")) + sorted(private_dir.rglob("*.jsonl")):
            zf.write(path, path.relative_to(private_dir).as_posix())
        for name, text in snapshot.items():
            zf.writestr(f"snapshot/{name}", text)
    return out


# --------------------------------------------------------------------------- watch

def quick_state(dbg: Any, spec: ModSpec, pid: int, bases: dict[str, int]) -> dict[str, Any]:
    """Cheap poll: uptime, opengate_v3.log, mod_loader.log, reload.result, live hook state."""
    state: dict[str, Any] = {"uptime": _uptime(dbg)}
    state["mod_log"] = read_text(dbg, spec.remote_log) or ""
    state["loader_log"] = read_text(dbg, REMOTE_LOADER_LOG) or ""
    state["reload_result"] = (read_text(dbg, RELOAD_RESULT, 256) or "").strip()
    state["hooks"] = {n: i["state"] for n, i in read_hook_states(dbg, pid, bases, spec).items()}
    state["log_state"] = classify_log(last_log_line(state["mod_log"]), spec)[0]
    return state


def summarize_state(state: dict[str, Any]) -> str:
    hooks = ",".join(f"{n}={s}" for n, s in state["hooks"].items())
    return f"log={state['log_state']} hooks[{hooks}] uptime={state['uptime']:.1f}"


def watch_verdict(state: dict[str, Any]) -> str:
    hooks = set(state["hooks"].values())
    if state["log_state"] == "APPLIED" and hooks == {"hooked"}:
        return "APPLIED"
    if state["log_state"] in ("STOCK", "NONE") and hooks == {"stock"}:
        return "STOCK"
    return "MIXED"


def new_lines(old: str, new: str) -> list[str]:
    """Lines appended since the previous poll (logs only grow within a power-on)."""
    if new.startswith(old):
        return [line for line in new[len(old):].splitlines() if line.strip()]
    return [line for line in new.splitlines() if line.strip()]


def watch(
    opener: Callable[[], Any],
    spec: ModSpec,
    *,
    interval: float = 1.0,
    until: str | None = None,
    timeout: float | None = None,
    timeline: Path | None = None,
    say: Callable[[str], None] = print,
    wait: Callable[[float], None] = time.sleep,
    max_polls: int | None = None,
) -> dict[str, Any]:
    """Follow the camera live and print only changes. Detects link loss and restarts (uptime going back)."""
    started = time.monotonic()
    prev: dict[str, Any] | None = None
    last_uptime: float | None = None
    restarts = polls = events = 0
    verdict = "UNKNOWN"
    out = timeline.open("a", encoding="utf-8") if timeline else None

    def emit(kind: str, text: str, **extra: Any) -> None:
        nonlocal events
        events += 1
        stamp = datetime.now().strftime("%H:%M:%S")
        say(f"[{stamp}] {kind:<8} {text}")
        if out:
            out.write(json.dumps({"t": _now(), "kind": kind, "text": text, **extra}) + "\n")
            out.flush()

    try:
        while True:
            if timeout is not None and time.monotonic() - started > timeout:
                emit("TIMEOUT", f"stopped after {timeout:.0f} s; last verdict {verdict}")
                return {"verdict": verdict, "reached": False, "events": events, "restarts": restarts}
            try:
                with opener() as dbg:
                    pid = find_im_pid(dbg)
                    maps_raw, _ = dbg.read_all(f"/proc/{pid}/maps", limit=256 * 1024)
                    bases = parse_maps(maps_raw.decode("utf-8", "replace"))
                    emit("LINK", f"connected; im.elf pid {pid}")
                    while True:
                        state = quick_state(dbg, spec, pid, bases)
                        polls += 1
                        if last_uptime is not None and state["uptime"] < last_uptime:
                            restarts += 1
                            emit(
                                "RESTART",
                                f"uptime went from {last_uptime:.1f} to {state['uptime']:.1f}: the camera rebooted",
                                uptime=state["uptime"],
                            )
                            prev = None
                        last_uptime = state["uptime"]
                        if prev is None:
                            emit("STATE", summarize_state(state))
                        else:
                            for line in new_lines(prev["mod_log"], state["mod_log"]):
                                text = describe_hook_line(line) or line
                                emit("MODLOG", text)
                            for line in new_lines(prev["loader_log"], state["loader_log"]):
                                emit("LOADER", line)
                            if state["reload_result"] != prev["reload_result"] and state["reload_result"]:
                                emit("RELOAD", state["reload_result"])
                            if (state["hooks"], state["log_state"]) != (prev["hooks"], prev["log_state"]):
                                emit("STATE", summarize_state(state))
                        verdict = watch_verdict(state)
                        prev = state
                        if until and verdict == until:
                            emit("REACHED", until)
                            return {"verdict": verdict, "reached": True, "events": events, "restarts": restarts}
                        if max_polls is not None and polls >= max_polls:
                            return {"verdict": verdict, "reached": False, "events": events, "restarts": restarts}
                        if timeout is not None and time.monotonic() - started > timeout:
                            break
                        wait(interval)
            except (OSError, KitError) as exc:
                emit("LINK", f"lost: {exc}; retrying every {max(interval, 2.0):.0f} s")
                polls += 1
                if max_polls is not None and polls >= max_polls:
                    return {"verdict": verdict, "reached": False, "events": events, "restarts": restarts}
                wait(max(interval, 2.0))
    finally:
        if out:
            out.close()


# --------------------------------------------------------------------------- cycle (build -> test -> stage)

def build_mod(out_dir: Path, run: Callable[..., Any] = subprocess.run) -> tuple[Path, dict[str, Any]]:
    """WSL build into a new directory, then the offline Unicorn gate; returns OpenGate.mod path and step log."""
    if out_dir.exists():
        raise KitError(f"build directory {out_dir} already exists; builds always go to a new directory")
    rel = out_dir.relative_to(ROOT).as_posix()
    target = "ilce_6400"
    steps: dict[str, Any] = {}
    start = time.perf_counter()
    built = run(
        ["wsl.exe", "--exec", "bash", BUILD_SCRIPT.relative_to(ROOT).as_posix(), rel, "--target", target],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    steps["build"] = {
        "returncode": built.returncode,
        "ms": round((time.perf_counter() - start) * 1000),
        "tail": tail(built.stdout + built.stderr, 12),
    }
    if built.returncode != 0:
        raise KitError("mod build failed:\n" + "\n".join(steps["build"]["tail"]))
    mod = out_dir / "OpenGate.mod"
    try:
        mod_sha256 = hashlib.sha256(mod.read_bytes()).hexdigest()
    except OSError as exc:
        raise KitError(f"cannot read the built module {mod}: {exc}") from exc
    start = time.perf_counter()
    try:
        tested = run(
            [
                sys.executable, "-m", "tests.test_opengate_v3", "verify-build",
                "--target", target, "--build-dir", rel, "--mod-sha256", mod_sha256,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise KitError(f"cannot start the Unicorn gate: {exc}") from exc
    steps["unicorn"] = {
        "returncode": tested.returncode,
        "ms": round((time.perf_counter() - start) * 1000),
        "tail": tail(tested.stdout + tested.stderr, 8),
    }
    if tested.returncode != 0:
        raise KitError("Unicorn gate failed (nothing sent to the camera):\n" + "\n".join(steps["unicorn"]["tail"]))
    steps["mod_sha256"] = mod_sha256
    return mod, steps


def next_build_dir(base: Path = ROOT / "artifacts" / "tests") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return base / f"opengate-v3-loop-{stamp}"


# --------------------------------------------------------------------------- simulated camera (SimDriver)

class SimDebuggerError(RuntimeError):
    def __init__(self, status: int):
        super().__init__(f"simulated debugger error {status}")
        self.status = status


class SimulatedCamera:
    """Offline debugger stand-in (SimDriver) for selftest and unit tests."""

    MPR_BASE = LIBMPR_REF_BASE
    COPY_BASE = 0x1F000000

    def __init__(
        self,
        spec: ModSpec,
        identity: dict[str, Any],
        *,
        libmpr_shift: int = 0,
        transport: str = "sim",
        ops: str = "info,read,exec,mem,ps",
        ro_page_present: bool = False,
        drive_key: int = 0x1F,
        mode_idx: int = 16,
        lost_camout_v: int = 0,
    ):
        self.spec = spec
        self.identity = identity
        self.uptime = 100.0
        self.files: dict[str, bytes] = {identity["mod_loader"]["core"]: b"core" + RELOAD_REQ.encode()}
        if ro_page_present:
            self.files[REMOTE_RO_PAGE] = b"ro_page-sim"
        self.mem: dict[int, int] = {}
        self.libmpr_shift = libmpr_shift
        for hook in spec.hooks:
            self._put_bytes(self.MPR_BASE + hook.offset + libmpr_shift, hook.stock)
        self.log: list[str] = []
        self.loader_log: list[str] = []
        self.lib_hashes = {p: pin["sha256"] for p, pin in identity["libraries"].items()}
        self.commands: list[str] = []
        self.info = f"protocol=2 pid=1 transport={transport}\nops={ops}\n"
        self.drive_key = drive_key
        self.prev_drive_key = drive_key
        self.pending_drive_key = drive_key
        self.mode_idx = mode_idx
        self.lost_camout_v = lost_camout_v

    def _put_bytes(self, addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    # debugger interface -------------------------------------------------------------------
    def request(self, op: int, payload: bytes = b"", arg0: int = 0, arg1: int = 0) -> dict[str, Any]:
        del arg0, arg1
        if op == OP_PS:
            return {"payload": b"  1 init\n412 im.elf\n", "status": 0, "flags": 0}
        if op == OP_INFO:
            return {"payload": self.info.encode(), "status": 0, "flags": 0}
        command = payload.decode()
        self.commands.append(command)
        self.uptime += 0.5
        out = ""
        words = command.split()
        if command == "cat /proc/uptime":
            out = f"{self.uptime:.2f} 10.00\n"
        elif command.startswith(("busybox sha256sum ", "sha256sum ")):
            path = words[2] if words[0] == "busybox" else words[1]
            if path in self.lib_hashes:
                out = f"{self.lib_hashes[path]}  {path}\n"
        elif command.startswith("test -f ") and "&& echo YES" in command:
            out = "YES\n" if words[2] in self.files else ""
        elif command.startswith("test -f ") and "|| echo GONE" in command:
            out = "" if words[2] in self.files else "GONE\n"
        elif command.startswith("rm "):
            self.files.pop(words[-1], None)
        elif command.startswith("mv -f "):
            self.files[words[3]] = self.files.pop(words[2])
        elif command.startswith("busybox tail "):
            out = "simulated klog\n"
        elif command.startswith(REMOTE_RO_PAGE + " ") and len(words) == 4:
            page_pa = int(words[1], 16)
            off = int(words[2], 16)
            length = int(words[3], 10)
            pa = page_pa + off
            if pa == PA_LOST_CAMOUT_V and length == PA_LOST_CAMOUT_V_LEN:
                out = f"{self.lost_camout_v & 0xFF:02x}\n"
            elif pa == PA_SENSOR_STATE and length == PA_SENSOR_STATE_LEN:
                raw = struct.pack("<IIIB3x", self.drive_key, self.prev_drive_key, self.pending_drive_key, self.mode_idx)
                out = raw.hex() + "\n"
            else:
                out = ("00" * length) + "\n"
        return {"payload": out.encode(), "status": 0, "flags": 0}

    def read_all(self, path: str, limit: int = 2 * 1024 * 1024) -> tuple[bytes, bool]:
        self.commands.append(f"read {path}")
        if path == "/proc/uptime":
            self.uptime += 0.5
            return f"{self.uptime:.2f} 10.00\n".encode(), False
        if path.endswith("/maps"):
            text = f"{self.MPR_BASE:08x}-07d32000 r-xp 00000000 fc:0f 22451      {LIBMPR_PATH}\n"
            return text.encode(), False
        if path == self.spec.remote_log:
            if not self.log:
                raise SimDebuggerError(-ENOENT)
            data = ("\n".join(self.log) + "\n").encode()
        elif path == REMOTE_LOADER_LOG:
            if not self.loader_log:
                raise SimDebuggerError(-ENOENT)
            data = ("\n".join(self.loader_log) + "\n").encode()
        elif path in self.files:
            data = self.files[path]
        elif path == "/proc/version":
            data = b"simulated\n"
        else:
            raise SimDebuggerError(-ENOENT)
        return data[:limit], len(data) > limit

    def memory(self, pid: int, address: int, size: int) -> bytes:
        del pid
        return bytes(self.mem.get(address + i, 0) for i in range(size))

    def push(self, path: str, data: bytes) -> dict[str, Any]:
        self.files[path] = bytes(data)
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "readback_verified": True}

    # user actions on the camera ------------------------------------------------------------
    def _write_hooks(self, on: bool, base: int) -> None:
        for hook in self.spec.hooks:
            addr = self.MPR_BASE + hook.offset + self.libmpr_shift
            if on:
                self._put_bytes(addr, HOOK_JUMP_PREFIX + struct.pack("<I", base + 0x609))
            else:
                self._put_bytes(addr, hook.stock)

    def toggle(
        self,
        on: bool,
        *,
        written: int = 176,
        already: int = 0,
        mismatched: int = 0,
        error: str | None = None,
        hooks: bool = True,
    ) -> None:
        if hooks:
            self._write_hooks(on, self.COPY_BASE)
        prefix = "OGV3_ON" if on else "OGV3_OFF"
        if error is not None:
            self.log.append(f"{prefix} err={error} pa=03909e74 cur=0000beef")
            return
        act = 1 if (on and mismatched == 0) else 0
        self.log.append(f"{prefix} w={written:08x} a={already:08x} x={mismatched:08x} act={act}")

    def configure(
        self,
        *,
        tier: str = "5k1",
        active: bool = True,
        written: int = 5,
        already: int = 0,
        mismatched: int = 0,
        error: str | None = None,
    ) -> None:
        if error is not None:
            self.log.append(f"OGV3_CFG tier={tier} err={error}")
            return
        act = 1 if (active and mismatched == 0) else 0
        self.log.append(f"OGV3_CFG tier={tier} w={written:08x} a={already:08x} x={mismatched:08x} act={act}")

    def record_clip(self, mode: str = "4k") -> None:
        if mode == "hd":
            self.log.append("HOOK k act=1 w=07800000 h_in=04380000 h_out=05000000 r=00000000")
        else:
            self.log.append("HOOK k act=1 w=0f000000 h_in=08700000 h_out=0a000000 r=00000000")

    def core_consumes_reload(self, ok: bool = True) -> None:
        """What the loader core does with /tmp_bt/mlv2/reload at the next menu refresh."""
        from tools.research.reload_mod import hook_bytes, parse_smod_v2

        if RELOAD_REQ not in self.files:
            return
        del self.files[RELOAD_REQ]
        if not ok:
            self.files[RELOAD_RESULT] = b"reload_refused 00000003\n"
            self.loader_log.append("reload OpenGate.mod refused hook_target")
            return
        smod = parse_smod_v2(self.files[self.spec.remote_mod])
        self.COPY_BASE += 0x10000
        for h in smod["hooks"]:
            hook = next(x for x in self.spec.hooks if x.ref_va == h["target"])
            self._put_bytes(self.MPR_BASE + hook.offset + self.libmpr_shift, hook_bytes(h, self.COPY_BASE))
        self._put_bytes(self.COPY_BASE, smod["code"])
        self.files[RELOAD_RESULT] = f"reload_ok {self.COPY_BASE:08x}\n".encode()
        self.loader_log.append(f"reload OpenGate.mod ok base={self.COPY_BASE:08x}")


SimDriver = SimulatedCamera


def selftest(spec: ModSpec, identity: dict[str, Any], private_dir: Path) -> list[str]:
    """Run full lifecycle + negative cases against SimDriver; returns the step log."""
    steps: list[str] = []

    # 1. Full happy path: check -> apply -> verify(APPLIED) -> putback -> verify(STOCK) -> export
    cam = SimDriver(spec, identity, ro_page_present=True)
    r = check(cam, spec, identity)
    write_receipt(r, private_dir)
    steps.append(f"check: {r.verdict}")

    a = apply(cam, spec, identity, b"SMOD-simulated-v3", lambda _q: True, private_dir)
    write_receipt(a, private_dir)
    steps.append(f"apply: {a.verdict}")

    cam.toggle(True)
    cam.record_clip("4k")
    v_on = verify(cam, spec, identity, ro_page=True, go_pages={PA_SENSOR_STATE_PAGE})
    write_receipt(v_on, private_dir)
    steps.append(f"verify after ON: {v_on.verdict}")

    cam.toggle(False)
    p = putback(cam, spec, identity, private_dir)
    write_receipt(p, private_dir)
    steps.append(f"putback after OFF: {p.verdict} (staged .mod removed: {p.facts.get('staged_mod_removed')})")

    v_off = verify(cam, spec, identity)
    write_receipt(v_off, private_dir)
    steps.append(f"verify after putback: {v_off.verdict}")

    bundle = export(cam, private_dir, ro_page=True, go_pages={PA_SENSOR_STATE_PAGE})
    with zipfile.ZipFile(bundle) as zf:
        names = zf.namelist()
    steps.append(f"export: {bundle.name} ({len(names)} entries)")

    # 2. Negative: MIXED (mismatched site)
    cam_mixed = SimDriver(spec, identity)
    cam_mixed.toggle(True, mismatched=2)
    v_mixed = verify(cam_mixed, spec, identity)
    steps.append(f"verify with mismatched sites: {v_mixed.verdict}")

    # 3. Negative: bad libmpr.so SHA-256
    cam_badhash = SimDriver(spec, identity)
    cam_badhash.lib_hashes[LIBMPR_PATH] = "1" * 64
    r_badhash = check(cam_badhash, spec, identity)
    steps.append(f"check with bad libmpr.so SHA-256: {r_badhash.verdict}")

    # 4. Negative: stale legacy OpenGateA1.mod conflict
    cam_conflict = SimDriver(spec, identity)
    cam_conflict.files["/tmp_bt/mods/OpenGateA1.mod"] = b"legacy"
    r_conflict = check(cam_conflict, spec, identity)
    steps.append(f"check with stale OpenGateA1.mod: {r_conflict.verdict}")

    # 5. Negative: shifted libmpr.so hook (-0xF480)
    shifted = SimDriver(spec, identity, libmpr_shift=-0xF480)
    s = check(shifted, spec, identity)
    hint = next((x for x in s.reasons if "use --hook" in x), "")
    steps.append(
        f"check with libmpr hook 0xF480 lower: {s.verdict}"
        + (f" (suggests {hint.split('use ')[-1].split(' in ')[0]})" if hint else "")
    )

    # 6. Negative: tcp_debugd without OP_MEM
    tcp_old = SimDriver(spec, identity, transport="tcp", ops="info,read,exec,ps")
    try:
        check(tcp_old, spec, identity)
        steps.append("check over a tcp_debugd without OP_MEM: not refused")
    except KitError as exc:
        steps.append(f"check over a tcp_debugd without OP_MEM: REFUSED ({str(exc)[:48]}...)")

    return steps


# --------------------------------------------------------------------------- CLI

def _opener(args: argparse.Namespace) -> Callable[[], Any]:
    from tools import camera_debugger as cd

    return lambda: cd.connect(args.transport, host=args.host, port=args.port)


@contextlib.contextmanager
def _connect(args: argparse.Namespace) -> Iterator[Any]:
    dbg = ResilientDebugger(_opener(args))
    try:
        yield dbg
    finally:
        dbg.close()


def _print(report: Report, receipt: Path | None) -> None:
    print(f"VERDICT {report.verdict}")
    for reason in report.reasons:
        print(f"  !! {reason}")
    for note in report.notes:
        print(f"  -- {note}")
    timings = report.facts.get("timings_ms")
    if timings:
        print("  .. timings ms: " + ", ".join(f"{k}={v:.0f}" for k, v in timings.items()))
    if report.facts.get("transport_retries"):
        print(f"  .. transport retries after a dropped link: {report.facts['transport_retries']}")
    if receipt:
        print(f"receipt: {receipt.relative_to(ROOT) if receipt.is_relative_to(ROOT) else receipt}")


def _confirm(args: argparse.Namespace) -> Callable[[str], bool]:
    return (lambda _q: True) if args.yes else (lambda q: input(f"{q} Type YES: ").strip() == "YES")


def _timeline_path() -> Path:
    PRIVATE_DIR.mkdir(parents=True, exist_ok=True)
    return PRIVATE_DIR / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-watch.jsonl"


def _parse_go_pages(values: list[str] | None) -> set[int]:
    pages: set[int] = set()
    for v in values or []:
        pa = int(v, 0)
        if pa & 0xFFF:
            raise KitError(f"--ro-page-go expects a 4 KiB page-aligned hex PA, got {v}")
        pages.add(pa)
    return pages


def _cycle(args: argparse.Namespace, spec: ModSpec, identity: dict[str, Any]) -> int:
    """build + Unicorn gate, then apply or reload, then watch + verify."""
    started = time.perf_counter()
    summary: dict[str, Any] = {}
    if args.build:
        out_dir = next_build_dir()
        print(f"[cycle] building {out_dir.relative_to(ROOT)} and running the Unicorn gate")
        mod_path, steps = build_mod(out_dir)
        try:
            mod_bytes = mod_path.read_bytes()
        except OSError as exc:
            raise KitError(f"cannot read the verified module {mod_path}: {exc}") from exc
        if hashlib.sha256(mod_bytes).hexdigest() != steps["mod_sha256"]:
            raise KitError("OpenGate.mod changed after the Unicorn gate")
        summary["build"] = steps
        print(
            f"[cycle] build {steps['build']['ms']} ms, Unicorn {steps['unicorn']['ms']} ms, "
            f"sha256 {steps['mod_sha256'][:16]}"
        )
    elif args.mod and args.mod.is_file():
        mod_bytes = args.mod.read_bytes()
    else:
        raise KitError("cycle needs --build or --mod <OpenGate.mod>")
    go_pages = _parse_go_pages(args.ro_page_go)
    with _connect(args) as dbg:
        pre = Report("cycle-precheck", _now())
        facts = inspect(dbg, spec, identity, pre)
        staged_same = facts["staged_mod"] == hashlib.sha256(mod_bytes).hexdigest()
        if facts["mod_log_state"] == "APPLIED" and not staged_same:
            print("[cycle] the mod is ON: replacing the enabled copy through a reload request")
            report = reload(dbg, spec, identity, mod_bytes, _confirm(args), timeout=args.timeout)
            write_receipt(report)
            _print(report, None)
            summary["path"] = "reload"
            ok = report.verdict == "RELOADED"
        else:
            if facts["mod_log_state"] == "APPLIED":
                print("[cycle] this exact build is already ON; going straight to watch/verify")
            else:
                ready = check(dbg, spec, identity)
                receipt = write_receipt(ready)
                _print(ready, receipt)
                if not ready.verdict.startswith("READY"):
                    return 1
                staged = apply(dbg, spec, identity, mod_bytes, _confirm(args))
                write_receipt(staged)
                _print(staged, None)
            summary["path"] = "apply"
            ok = True
    if ok and summary["path"] == "apply":
        print(
            "[cycle] switch 'Open Gate' ON in MENU -> Mods -> Open Gate >; watching until APPLIED "
            f"(timeout {args.timeout:.0f} s, Ctrl+C to stop)"
        )
        result = watch(
            _opener(args),
            spec,
            interval=args.interval,
            until="APPLIED",
            timeout=args.timeout,
            timeline=_timeline_path(),
        )
        summary["watch"] = result
        ok = result["reached"]
    with _connect(args) as dbg:
        final = verify(dbg, spec, identity, ro_page=args.ro_page, go_pages=go_pages)
    receipt = write_receipt(final)
    _print(final, receipt)
    print(f"[cycle] {summary.get('path')} path, final {final.verdict}, total {time.perf_counter() - started:.1f} s")
    return 0 if ok and final.verdict == "APPLIED" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.kits.opengate_a6400", description=__doc__.split("\n")[0])
    parser.add_argument(
        "command",
        choices=("check", "apply", "verify", "watch", "reload", "cycle", "putback", "export", "selftest"),
    )
    parser.add_argument("--transport", default="auto", choices=("auto", "winusb", "tcp", "qemu"))
    parser.add_argument("--host", help="TCP debugger host (Wi-Fi debugger)")
    parser.add_argument("--port", type=int, default=4640)
    parser.add_argument("--mod", type=Path, help="OpenGate.mod to stage (apply, reload, cycle)")
    parser.add_argument("--build", action="store_true", help="cycle: build the mod in WSL and run the Unicorn gate")
    parser.add_argument("--yes", action="store_true", help="answer the write confirmation with yes")
    parser.add_argument("--until", choices=("APPLIED", "STOCK"), help="watch: stop when this state is reached")
    parser.add_argument("--interval", type=float, default=1.0, help="watch: seconds between polls")
    parser.add_argument("--timeout", type=float, default=300.0, help="watch/reload/cycle: seconds before giving up")
    parser.add_argument(
        "--ro-page",
        action="store_true",
        help="verify/export: include optional read-only /tmp_bt/ro_page telemetry (gated by devmem_policy.py)",
    )
    parser.add_argument(
        "--ro-page-go",
        action="append",
        metavar="PA_HEX",
        help="explicit per-page GO authorization for devmem_policy GO pages (e.g. 0x04200000)",
    )
    args = parser.parse_args(argv)

    spec = load_mod_spec()
    identity = load_identity()
    try:
        go_pages = _parse_go_pages(args.ro_page_go)
        if args.command == "selftest":
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                for line in selftest(spec, identity, Path(tmp)):
                    print(line)
            return 0
        if args.command == "export":
            with _connect(args) as dbg:
                print(f"log zip: {export(dbg, ro_page=args.ro_page, go_pages=go_pages)}")
            return 0
        if args.command == "watch":
            timeline = _timeline_path()
            print(f"watching (Ctrl+C to stop); timeline: {timeline.relative_to(ROOT)}")
            try:
                result = watch(
                    _opener(args),
                    spec,
                    interval=args.interval,
                    until=args.until,
                    timeout=args.timeout if args.until else None,
                    timeline=timeline,
                )
            except KeyboardInterrupt:
                return 0
            return 0 if result.get("reached", True) else 1
        if args.command == "cycle":
            return _cycle(args, spec, identity)
        with _connect(args) as dbg:
            if args.command == "check":
                report = check(dbg, spec, identity)
            elif args.command == "verify":
                report = verify(dbg, spec, identity, ro_page=args.ro_page, go_pages=go_pages)
            elif args.command == "putback":
                report = putback(dbg, spec, identity)
            else:
                if not args.mod or not args.mod.is_file():
                    raise KitError(
                        f"{args.command} needs --mod <path to the built OpenGate.mod> "
                        "(wsl.exe --exec bash mods/opengate_v3/build_v2_wsl.sh <out-dir> --target ilce_6400)"
                    )
                if args.command == "reload":
                    report = reload(dbg, spec, identity, args.mod.read_bytes(), _confirm(args), timeout=args.timeout)
                else:
                    report = apply(dbg, spec, identity, args.mod.read_bytes(), _confirm(args))
        receipt = write_receipt(report)
        _print(report, receipt)
        return 0 if report.verdict.startswith(("READY", "STAGED", "APPLIED", "STOCK", "RELOADED")) else 1
    except KitError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(
            f"LINK: cannot reach the camera debugger ({exc}). Nothing more was sent. Check that the camera "
            "is on and on Wi-Fi (ping), or that tcp_debugd still runs; then repeat the command.",
            file=sys.stderr,
        )
        return 3


if __name__ == "__main__":
    sys.exit(main())
