"""Read-only live telemetry, OSD capture, streaming monitor, and MSC preflight for Sony BIONZ X cameras.

Works over both the native USB debugger (``feature 0x23`` in explicit Mass Storage) and
the RAM-only Wi-Fi TCP debugger (``--transport tcp``, port 4640, E0757/E0813).
All camera operations here are strictly read-only; no camera files, memory, or modes are modified.
"""
from __future__ import annotations

import contextlib
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any, Callable

from src.a6400.mod_manager.camera_service import TARGET_MLV2_LAYOUTS
from src.a6400.targets.usb_debugger_compat import find_debugger_target_by_model
from tools.camera_debugger import OP_THREADS, ProtocolError
from tools.camera_transport import (
    UptimeTracker,
    exec_text,
    find_im_pid,
    probe_transport,
    read_memory,
    read_text,
    read_uptime,
    remote_sha256,
    tail,
    timed_step,
    verify_live_v2_shim,
)

LOW_MEM_FLOOR_KIB = 8192
KEY_APPLETS = (
    "sha256sum",
    "md5sum",
    "dd",
    "gunzip",
    "gzip",
    "tail",
    "awk",
    "stat",
    "base64",
    "uudecode",
)
TRACKED_LIBS = (
    "viewUnified2.so",
    "libtestcmd.so",
    "libObj.so",
    "libmpr.so",
    "libbackup.so",
    "libInfraFsys.so",
    "libMWF.so",
)
OSD_STREAM_OFFSETS = {"osd_a": "23a80000", "osd_b": "23b16000"}
OSD_WIDTH = 640
OSD_HEIGHT = 480
OSD_BYTES = OSD_WIDTH * OSD_HEIGHT * 2

from tools.research.camlink.usb_host import (
    infer_target_for_usb_pid as _infer_target_for_usb_pid,
    known_msc_pids as _known_msc_pids,
    known_pc_remote_pids as _known_pc_remote_pids,
    normalize_target_id as _camlink_normalize_target_id,
)

KNOWN_USB_PIDS: dict[int, dict[str, str]] = {
    0x0CA7: {"model": "ILCE-6400", "mode": "mtp"},
    0x0CA8: {"model": "ILCE-6400", "mode": "mass_storage"},
    0x0CAA: {"model": "ILCE-6400", "mode": "pc_remote"},
    0x0C91: {"model": "ILCE-6400A", "mode": "mass_storage"},
    0x0C93: {"model": "ILCE-6400A", "mode": "pc_remote"},
    0x0F0F: {"model": "ILCE-6400A", "mode": "mass_storage"},
    0x0D29: {"model": "ILCE-7C", "mode": "mass_storage"},
    0x0D2B: {"model": "ILCE-7C", "mode": "pc_remote"},
    0x0C01: {"model": "ILCE-7M3", "mode": "auto"},
    0x0C02: {"model": "ILCE-7M3", "mode": "mass_storage"},
    0x0C34: {"model": "ILCE-7M3", "mode": "pc_remote"},
    0x0D98: {"model": "ILCE-7RM4A", "mode": "mass_storage"},
    0x0D9A: {"model": "ILCE-7RM4A", "mode": "pc_remote"},
    0x0D9D: {"model": "ILCE-7RM4A", "mode": "mass_storage"},
    0x0D9F: {"model": "ILCE-7RM4A", "mode": "pc_remote"},
    0x0336: {"model": "Sony Service Mode", "mode": "senser_service"},
    0x02A9: {"model": "Sony Service Mode", "mode": "senser_service"},
}
for _p in _known_msc_pids():
    if _p not in KNOWN_USB_PIDS:
        _b = _infer_target_for_usb_pid(_p) or "unknown"
        KNOWN_USB_PIDS[_p] = {"model": _b.upper().replace("_", "-"), "mode": "mass_storage"}
for _p in _known_pc_remote_pids():
    if _p not in KNOWN_USB_PIDS:
        _b = _infer_target_for_usb_pid(_p) or "unknown"
        KNOWN_USB_PIDS[_p] = {"model": _b.upper().replace("_", "-"), "mode": "pc_remote"}


def _normalize_target_id(target_id: str | None) -> str | None:
    if target_id is None:
        return None
    key = target_id.strip().lower().replace("-", "_")
    if not key:
        return None
    return _camlink_normalize_target_id(key)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- pure parsers

def parse_meminfo(text: str) -> dict[str, Any]:
    """Parse ``/proc/meminfo`` and compute reclaimable headroom (``MemFree + Buffers + Cached``, E0811)."""
    vals: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":") and parts[1].isdigit():
            vals[parts[0][:-1]] = int(parts[1])
    mem_total = vals.get("MemTotal")
    mem_free = vals.get("MemFree")
    buffers = vals.get("Buffers", 0)
    cached = vals.get("Cached", 0)
    avail = (mem_free + buffers + cached) if mem_free is not None else None
    return {
        "mem_total_kib": mem_total,
        "mem_free_kib": mem_free,
        "buffers_kib": buffers,
        "cached_kib": cached,
        "avail_kib": avail,
        "low_mem_warning": (avail is None) or (avail < LOW_MEM_FLOOR_KIB),
    }


def parse_cmdline(text: str) -> dict[str, Any]:
    """Extract ``klog.addr``, ``klog.size``, ``mem``, and ``memrsv`` tokens from ``/proc/cmdline``."""
    raw = text.strip()
    tokens = raw.split()
    klog_addr = None
    klog_size = None
    mem_args: list[str] = []
    memrsv_args: list[str] = []
    for tok in tokens:
        if tok.startswith("klog.addr="):
            klog_addr = tok.split("=", 1)[1]
        elif tok.startswith("klog.size="):
            klog_size = tok.split("=", 1)[1]
        elif tok.startswith("mem="):
            mem_args.append(tok.split("=", 1)[1])
        elif tok.startswith("memrsv="):
            memrsv_args.append(tok.split("=", 1)[1])
    return {
        "raw": raw,
        "klog_addr": klog_addr,
        "klog_size": klog_size,
        "mem": mem_args,
        "memrsv": memrsv_args,
    }


def parse_mounts(text: str) -> dict[str, Any]:
    """Parse ``/proc/mounts`` and summarize ``/tmp_bt`` tmpfs mount state."""
    mounts: list[dict[str, str]] = []
    tmp_bt: dict[str, str] | None = None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        entry = {"device": parts[0], "mountpoint": parts[1], "fstype": parts[2], "options": parts[3]}
        mounts.append(entry)
        if parts[1] == "/tmp_bt":
            tmp_bt = entry
    return {"count": len(mounts), "tmp_bt": tmp_bt, "mounts": mounts}


def parse_modules(text: str) -> dict[str, Any]:
    """Parse ``/proc/modules`` into module count, names, and raw SHA-256 baseline digest."""
    names = [line.split()[0] for line in text.splitlines() if line.strip()]
    return {
        "count": len(names),
        "names": names,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def parse_interrupts(text: str) -> dict[str, Any]:
    """Extract IRQ counters for Sony GPU, LIRO, USB, and SDIO lines from ``/proc/interrupts``."""
    interesting = ("dmpgles2", "liro-", "fusb_usb_vbus", "fusb_usb_id", "dwc3", "mmc0")
    entries: dict[str, dict[str, Any]] = {}
    liro_total = 0
    for line in text.splitlines():
        if ":" not in line:
            continue
        irq_id, rest = line.split(":", 1)
        irq_id = irq_id.strip()
        if not irq_id.isdigit():
            continue
        tokens = rest.split()
        counts: list[int] = []
        idx = 0
        while idx < len(tokens) and tokens[idx].isdigit():
            counts.append(int(tokens[idx]))
            idx += 1
        desc = " ".join(tokens[idx:])
        if not any(tag in desc for tag in interesting):
            continue
        total = sum(counts)
        if "liro-" in desc:
            liro_total += total
        entries[f"{irq_id}:{desc}"] = {"irq": int(irq_id), "counts": counts, "total": total, "desc": desc}
    return {"matched_count": len(entries), "liro_total_irqs": liro_total, "entries": entries}


def parse_proc_status(text: str) -> dict[str, Any]:
    """Parse ``/proc/<pid>/status`` for ``TracerPid``, ``VmRSS``, and ``Threads``."""
    tracer_pid = 0
    vm_rss_kib = None
    threads = None
    for line in text.splitlines():
        if line.startswith("TracerPid:"):
            tok = line.split(":", 1)[1].strip()
            if tok.isdigit():
                tracer_pid = int(tok)
        elif line.startswith("VmRSS:"):
            parts = line.split(":", 1)[1].strip().split()
            if parts and parts[0].isdigit():
                vm_rss_kib = int(parts[0])
        elif line.startswith("Threads:"):
            tok = line.split(":", 1)[1].strip()
            if tok.isdigit():
                threads = int(tok)
    return {
        "tracer_pid": tracer_pid,
        "tracer_attached": tracer_pid != 0,
        "vm_rss_kib": vm_rss_kib,
        "threads": threads,
    }


def parse_im_maps(text: str, target_id: str | None = None) -> dict[str, Any]:
    """Extract live library bases, ASLR biases, and ``/dev/stream`` OSD A/B VMA addresses."""
    libraries: dict[str, int] = {}
    osd_buffers: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6:
            continue
        addr_range, perms, offset_hex, path = parts[0], parts[1], parts[2], parts[-1]
        if "-" not in addr_range:
            continue
        start_s, end_s = addr_range.split("-", 1)
        try:
            start = int(start_s, 16)
            end = int(end_s, 16)
        except ValueError:
            continue
        if offset_hex == "00000000":
            for lib in TRACKED_LIBS:
                if path.endswith("/" + lib) and lib not in libraries:
                    libraries[lib] = start
        if path == "/dev/stream":
            off_low = offset_hex.lower().lstrip("0") or "0"
            for name, expected_off in OSD_STREAM_OFFSETS.items():
                if off_low == expected_off and name not in osd_buffers:
                    osd_buffers[name] = {
                        "vaddr": start,
                        "size": end - start,
                        "perms": perms,
                        "phys_offset": "0x" + expected_off,
                    }

    view_bias: int | None = None
    testcmd_bias: int | None = None
    norm_target = _normalize_target_id(target_id)
    if norm_target and norm_target in TARGET_MLV2_LAYOUTS:
        spec = TARGET_MLV2_LAYOUTS[norm_target]
        if "viewUnified2.so" in libraries:
            view_bias = libraries["viewUnified2.so"] - int(spec["ref_view_base"])
        if "libtestcmd.so" in libraries:
            testcmd_bias = libraries["libtestcmd.so"] - int(spec["ref_testcmd_base"])
    return {
        "libraries": {k: hex(v) for k, v in libraries.items()},
        "libraries_int": libraries,
        "view_bias": view_bias,
        "testcmd_bias": testcmd_bias,
        "osd_buffers": osd_buffers,
    }


def decode_rgba4444_to_rgba8888(raw: bytes, width: int = OSD_WIDTH, height: int = OSD_HEIGHT) -> bytes:
    """Decode little-endian 16-bit RGBA4444 (``[B:4|G:4|R:4|A:4]`` Sony OSD) to RGBA8888."""
    expected = width * height * 2
    if len(raw) != expected:
        raise ValueError(f"Expected {expected} bytes for {width}x{height} RGBA4444, got {len(raw)}")
    out = bytearray(width * height * 4)
    j = 0
    for i in range(0, expected, 2):
        lo = raw[i]
        hi = raw[i + 1]
        a = (lo & 0x0F) * 17
        b = ((lo >> 4) & 0x0F) * 17
        g = (hi & 0x0F) * 17
        r = ((hi >> 4) & 0x0F) * 17
        out[j] = r
        out[j + 1] = g
        out[j + 2] = b
        out[j + 3] = a
        j += 4
    return bytes(out)


# --------------------------------------------------------------------------- collectors

def collect_system_info(dbg: Any) -> dict[str, Any]:
    uptime = read_uptime(dbg)
    version = (read_text(dbg, "/proc/version", 512) or "").strip()
    cmdline = parse_cmdline(read_text(dbg, "/proc/cmdline", 4096) or "")
    meminfo = parse_meminfo(read_text(dbg, "/proc/meminfo", 4096) or "")
    loadavg = (read_text(dbg, "/proc/loadavg", 256) or "").strip()
    mounts = parse_mounts(read_text(dbg, "/proc/mounts", 16384) or "")
    modules = parse_modules(read_text(dbg, "/proc/modules", 32768) or "")
    return {
        "uptime_s": uptime,
        "version": version,
        "cmdline": cmdline,
        "meminfo": meminfo,
        "loadavg": loadavg,
        "mounts": {"count": mounts["count"], "tmp_bt": mounts["tmp_bt"]},
        "modules": modules,
    }


def _parse_busybox_help_applets(help_text: str) -> list[str]:
    """Parse ``Currently defined functions:`` output from older BusyBox (e.g. 1.13.4)."""
    marker = "Currently defined functions:"
    idx = help_text.find(marker)
    if idx < 0:
        return []
    body = help_text[idx + len(marker):]
    tokens = [tok.strip().strip(",") for tok in re.split(r"[,\s]+", body)]
    return sorted({tok for tok in tokens if tok})


def collect_shell_inventory(dbg: Any) -> dict[str, Any]:
    bb_out = exec_text(dbg, "busybox --list 2>/dev/null")
    applets = sorted(
        {
            ln.strip()
            for ln in bb_out.splitlines()
            if ln.strip() and " " not in ln.strip() and not ln.strip().startswith("BusyBox")
        }
    )
    if not applets:
        bb_help = exec_text(dbg, "busybox 2>&1")
        applets = _parse_busybox_help_applets(bb_help)
    applet_set = set(applets)
    bin_out = exec_text(dbg, "ls -1 /bin /usr/bin 2>/dev/null")
    linked = {ln.strip() for ln in bin_out.splitlines() if ln.strip() and not ln.endswith(":")}
    key_status = {
        name: {"busybox_applet": name in applet_set, "linked_in_path": name in linked}
        for name in KEY_APPLETS
    }
    return {
        "busybox_applet_count": len(applets),
        "key_applets": key_status,
        "busybox_applets": applets,
    }


def collect_sony_proc(dbg: Any, *, full_osal: bool = False) -> dict[str, Any]:
    udm: dict[str, Any] = {}
    for name in ("dmm_rule", "dmm_units", "dmm_info", "dmm_extents", "gpio", "ma_memspace_info"):
        txt = read_text(dbg, f"/proc/udm/{name}", 32768)
        if txt is not None:
            udm[name] = txt.strip()
    udm_input = read_text(dbg, "/proc/udm/input", 65536)
    if udm_input is not None:
        lines = udm_input.splitlines()
        udm["input_lines"] = len(lines)
        if full_osal:
            udm["input"] = udm_input
    if "dmm_units" in udm:
        udm["dmm_units_count"] = len([ln for ln in udm["dmm_units"].splitlines() if ln.strip()])

    osal: dict[str, Any] = {}
    minfo = read_text(dbg, "/proc/osal/minfo", 32768)
    if minfo is not None:
        osal["minfo"] = minfo.strip()
    uipc = read_text(dbg, "/proc/osal/uipc", 131072 if full_osal else 16384)
    if uipc is not None:
        uipc_lines = uipc.splitlines()
        osal["uipc_lines"] = len(uipc_lines)
        osal["uipc_head"] = uipc_lines if full_osal else uipc_lines[:60]

    irqs_text = read_text(dbg, "/proc/interrupts", 32768) or ""
    return {
        "udm": udm,
        "osal": osal,
        "interrupts": parse_interrupts(irqs_text),
    }


def collect_im_state(dbg: Any, *, target_id: str | None = None) -> dict[str, Any]:
    try:
        im_pid = find_im_pid(dbg)
    except Exception:
        out = exec_text(
            dbg,
            'for c in /proc/[0-9]*/comm; do [ "$(cat "$c" 2>/dev/null)" = im.elf ] && echo "${c#/proc/}"; done',
        )
        pids = [int(ln.strip().split("/", 1)[0]) for ln in out.splitlines() if ln.strip().split("/", 1)[0].isdigit()]
        if len(pids) != 1:
            return {"im_pid": None, "error": f"expected 1 im.elf, found {pids}"}
        im_pid = pids[0]

    status = parse_proc_status(read_text(dbg, f"/proc/{im_pid}/status", 8192) or "")
    threads_op_count: int | None = None
    with contextlib.suppress(Exception):
        t_out = dbg.request(OP_THREADS, arg0=im_pid)["payload"].decode("utf-8", "replace")
        threads_op_count = len([ln for ln in t_out.splitlines() if ln.strip()])

    maps_text = read_text(dbg, f"/proc/{im_pid}/maps", 512 * 1024) or ""
    parsed_maps = parse_im_maps(maps_text, target_id=target_id)
    return {
        "im_pid": im_pid,
        "status": status,
        "threads_op_count": threads_op_count,
        "libraries": parsed_maps["libraries"],
        "view_bias": parsed_maps["view_bias"],
        "testcmd_bias": parsed_maps["testcmd_bias"],
        "osd_buffers": parsed_maps["osd_buffers"],
    }


def collect_mlv2_state(
    dbg: Any,
    *,
    im_pid: int | None,
    target_id: str | None,
    view_bias: int | None,
    testcmd_bias: int | None,
    req_path: Path | None = None,
) -> dict[str, Any]:
    core_data: bytes | None = None
    with contextlib.suppress(Exception):
        raw, truncated = dbg.read_all("/tmp_bt/mlv2/core.bin", limit=128 * 1024)
        if not truncated and raw:
            core_data = raw
    core_sha = hashlib.sha256(core_data).hexdigest() if core_data is not None else None
    reload_capable = bool(core_data is not None and b"/tmp_bt/mlv2/reload" in core_data)

    norm_target = _normalize_target_id(target_id)
    hooks: dict[str, str] = {}
    if im_pid is not None and norm_target in TARGET_MLV2_LAYOUTS and view_bias is not None:
        for name, (addr, size) in TARGET_MLV2_LAYOUTS[norm_target]["hooks"].items():
            with contextlib.suppress(Exception):
                hooks[name] = dbg.memory(im_pid, (addr + view_bias) & 0xFFFFFFFF, size).hex()

    shim_check: dict[str, Any] | None = None
    if req_path is not None and req_path.is_file() and im_pid is not None and view_bias is not None and testcmd_bias is not None:
        shim_check = verify_live_v2_shim(
            dbg, im_pid, req_path.read_bytes(), testcmd_bias=testcmd_bias, view_bias=view_bias
        )

    mods_out = exec_text(dbg, "ls -1 /tmp_bt/mods/*.mod 2>/dev/null")
    mods: dict[str, str | None] = {}
    for line in mods_out.splitlines():
        path = line.strip()
        if path.endswith(".mod"):
            mods[Path(path).name] = remote_sha256(dbg, path)

    loader_log_tail = tail(read_text(dbg, "/tmp_bt/mods/mod_loader.log", 32768), 20)
    reload_result = read_text(dbg, "/tmp_bt/mlv2/reload.result", 256)
    return {
        "core_present": core_data is not None,
        "core_bytes": len(core_data) if core_data is not None else 0,
        "core_sha256": core_sha,
        "reload_capable": reload_capable,
        "hooks": hooks,
        "shim_check": shim_check,
        "mods": mods,
        "mod_loader_log_tail": loader_log_tail,
        "reload_result": reload_result.strip() if reload_result is not None else None,
    }


def collect_v2_diagnostics(
    dbg: Any,
    *,
    dump_ring_dir: Path | None = None,
    force_dump_ring: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        out["transport"] = probe_transport(dbg, require_mem=False)

    if hasattr(dbg, "usb_state"):
        try:
            out["usb_state"] = dbg.usb_state()
        except Exception as exc:
            out["usb_state"] = {"unsupported_or_error": str(exc)}
    else:
        out["usb_state"] = {"unsupported_or_error": "no usb_state method"}

    if hasattr(dbg, "dmesg"):
        try:
            dmesg_res = dbg.dmesg()
            dmesg_bytes = dmesg_res[0] if isinstance(dmesg_res, tuple) else dmesg_res
            dmesg_text = dmesg_bytes.decode("utf-8", "replace") if isinstance(dmesg_bytes, (bytes, bytearray)) else str(dmesg_bytes)
            out["dmesg_bytes"] = len(dmesg_bytes)
            out["dmesg_tail"] = tail(dmesg_text, 40)
        except Exception as exc:
            out["dmesg_tail"] = []
            out["dmesg_error"] = str(exc)

    ring_info: Any = None
    if hasattr(dbg, "ring_info"):
        try:
            ring_info = dbg.ring_info()
            out["ring_info"] = ring_info
        except Exception as exc:
            out["ring_info"] = {"unsupported_or_error": str(exc)}

    warmboot_markers = 0
    if isinstance(ring_info, dict):
        warmboot_markers = int(ring_info.get("warmboot_markers") or 0)
    elif isinstance(ring_info, str):
        m = re.search(r"warmboot_markers=(\d+)", ring_info)
        if m:
            warmboot_markers = int(m.group(1))

    out["warmboot_markers"] = warmboot_markers
    if dump_ring_dir is not None and hasattr(dbg, "ring_capture") and (force_dump_ring or warmboot_markers > 1):
        try:
            cap = dbg.ring_capture()
            dump_ring_dir.mkdir(parents=True, exist_ok=True)
            bin_path = dump_ring_dir / "klog-ring.bin"
            json_path = dump_ring_dir / "klog-ring.json"
            if isinstance(cap, tuple) and len(cap) == 4:
                raw_ring, analysis, receipt, verification = cap
                meta = {"analysis": analysis, "daemon_receipt": receipt, "verification": verification}
            elif isinstance(cap, dict):
                raw_ring = cap.get("data", b"")
                meta = {k: v for k, v in cap.items() if k != "data"}
            else:
                raw_ring = b""
                meta = {"raw": str(cap)}
            bin_path.write_bytes(raw_ring)
            json_path.write_text(json.dumps(meta, indent=2, default=lambda o: o.hex() if isinstance(o, (bytes, bytearray)) else str(o)) + "\n", encoding="utf-8")
            out["ring_dumped"] = {"bin": str(bin_path), "json": str(json_path), "bytes": len(raw_ring)}
        except Exception as exc:
            out["ring_dump_error"] = str(exc)
    return out


def encode_rgba_png_stdlib(width: int, height: int, rgba: bytes) -> bytes:
    """Encode RGBA8888 bytes to PNG using pure stdlib zlib (zero Pillow dependency)."""
    import struct as _struct
    import zlib

    if len(rgba) != width * height * 4:
        raise ValueError(f"RGBA length mismatch: {len(rgba)} != {width * height * 4}")

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        return _struct.pack(">I", len(data)) + ctype + data + _struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    ihdr = _struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")


def capture_osd_png(
    dbg: Any,
    im_pid: int,
    osd_buffers: dict[str, dict[str, Any]],
    out_dir: Path,
    *,
    width: int = OSD_WIDTH,
    height: int = OSD_HEIGHT,
) -> dict[str, str]:
    """Capture RGBA4444 OSD A/B buffers safely from ``im.elf`` via ``OP_MEM`` (E0298)."""
    from tools.research.camlink.receipts import atomic_write_bytes

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}
    size = width * height * 2
    for name, info in osd_buffers.items():
        raw = read_memory(dbg, im_pid, int(info["vaddr"]), size)
        rgba = decode_rgba4444_to_rgba8888(raw, width=width, height=height)
        dest = out_dir / f"{name}.png"
        try:
            import io
            from PIL import Image

            buf = io.BytesIO()
            Image.frombytes("RGBA", (width, height), rgba).save(buf, format="PNG")
            atomic_write_bytes(dest, buf.getvalue())
        except ImportError:
            atomic_write_bytes(dest, encode_rgba_png_stdlib(width, height, rgba))
        saved[name] = str(dest)
    return saved


def collect_snapshot(
    dbg: Any,
    *,
    target_id: str | None = None,
    req_path: Path | None = None,
    osd_png_dir: Path | None = None,
    dump_ring_dir: Path | None = None,
    force_dump_ring: bool = False,
    full_osal: bool = False,
) -> dict[str, Any]:
    """Collect a complete read-only live telemetry snapshot from a connected camera."""
    norm_target = _normalize_target_id(target_id)
    timings_ms: dict[str, float] = {}
    tracker = UptimeTracker()
    uptime_start, _ = tracker.sample(dbg)

    with timed_step(timings_ms, "system"):
        system = collect_system_info(dbg)
    with timed_step(timings_ms, "shell"):
        shell = collect_shell_inventory(dbg)
    with timed_step(timings_ms, "sony_proc"):
        sony_proc = collect_sony_proc(dbg, full_osal=full_osal)
    with timed_step(timings_ms, "im_state"):
        im_state = collect_im_state(dbg, target_id=norm_target)
    with timed_step(timings_ms, "mlv2"):
        mlv2 = collect_mlv2_state(
            dbg,
            im_pid=im_state.get("im_pid"),
            target_id=norm_target,
            view_bias=im_state.get("view_bias"),
            testcmd_bias=im_state.get("testcmd_bias"),
            req_path=req_path,
        )
    with timed_step(timings_ms, "v2_diagnostics"):
        v2_diag = collect_v2_diagnostics(
            dbg, dump_ring_dir=dump_ring_dir, force_dump_ring=force_dump_ring
        )

    osd_saved: dict[str, str] = {}
    if osd_png_dir is not None and im_state.get("im_pid") is not None and im_state.get("osd_buffers"):
        with timed_step(timings_ms, "osd_capture"):
            osd_saved = capture_osd_png(dbg, int(im_state["im_pid"]), im_state["osd_buffers"], osd_png_dir)

    uptime_end, restarted = tracker.sample(dbg)
    warnings: list[str] = []
    if norm_target is not None and norm_target not in TARGET_MLV2_LAYOUTS:
        warnings.append(
            f"unknown target_id {target_id!r} (known: {', '.join(sorted(TARGET_MLV2_LAYOUTS))}); "
            "ASLR bias and hook reads skipped"
        )
    if system["meminfo"]["low_mem_warning"]:
        warnings.append(f"low reclaimable memory: avail_kib={system['meminfo']['avail_kib']}")
    if im_state.get("status", {}).get("tracer_attached"):
        warnings.append(f"im.elf has TracerPid={im_state['status']['tracer_pid']} attached")
    if restarted:
        warnings.append(f"camera uptime regressed during snapshot ({uptime_start:.2f}s -> {uptime_end:.2f}s)")

    return {
        "captured_utc": _utc_now(),
        "target_id": norm_target,
        "uptime_start_s": uptime_start,
        "uptime_end_s": uptime_end,
        "restarted": restarted,
        "warnings": warnings,
        "system": system,
        "shell": shell,
        "sony_proc": sony_proc,
        "im_state": im_state,
        "mlv2": mlv2,
        "v2_diagnostics": v2_diag,
        "osd_pngs": osd_saved,
        "timings_ms": timings_ms,
    }


def _new_tail_lines(prev: list[str], curr: list[str]) -> list[str]:
    if not curr:
        return []
    if not prev:
        return curr
    if len(curr) >= len(prev) and curr[:len(prev)] == prev:
        return curr[len(prev):]
    # Overlap search in case log rolled/truncated
    max_ov = min(len(prev), len(curr))
    for k in range(max_ov, 0, -1):
        if prev[-k:] == curr[:k]:
            return curr[k:]
    return curr


def watch_camera(
    dbg: Any,
    *,
    interval: float = 1.0,
    count: int | None = None,
    log_path: Path | None = None,
    dump_ring_dir: Path | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    emit_fn: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Stream live log deltas, memory/thread health, and restart detection over USB or TCP."""
    tracker = UptimeTracker()
    seen_logs: dict[str, list[str]] = {}
    last_reload: str | None = None
    last_dmesg: list[str] = []
    dmesg_unsupported = False
    events_buf: Any = deque(maxlen=1000) if count is None else []
    iteration = 0

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fp = log_path.open("a", encoding="utf-8") if log_path is not None else None
    try:
        while count is None or iteration < count:
            iteration += 1
            now = _utc_now()
            uptime_s, restarted = tracker.sample(dbg)
            mem = parse_meminfo(read_text(dbg, "/proc/meminfo", 4096) or "")
            im_pid = None
            with contextlib.suppress(Exception):
                im_pid = find_im_pid(dbg)
            im_status = (
                parse_proc_status(read_text(dbg, f"/proc/{im_pid}/status", 4096) or "")
                if im_pid is not None
                else {"tracer_pid": 0, "tracer_attached": False, "threads": None, "vm_rss_kib": None}
            )

            ev: dict[str, Any] = {
                "t": now,
                "seq": iteration,
                "uptime_s": uptime_s,
                "restarted": restarted,
                "mem_free_kib": mem["mem_free_kib"],
                "avail_kib": mem["avail_kib"],
                "im_pid": im_pid,
                "threads": im_status["threads"],
                "tracer_pid": im_status["tracer_pid"],
                "deltas": {},
            }

            if restarted:
                emit_fn(f"[{now}] RESTART detected (uptime={uptime_s:.2f}s)")
                if dump_ring_dir is not None and hasattr(dbg, "ring_capture"):
                    ev["ring_dump"] = collect_v2_diagnostics(
                        dbg, dump_ring_dir=dump_ring_dir, force_dump_ring=True
                    ).get("ring_dumped")

            # Stream /tmp_bt/mods/*.log deltas
            log_list_out = exec_text(dbg, "ls -1 /tmp_bt/mods/*.log 2>/dev/null")
            log_files = [ln.strip() for ln in log_list_out.splitlines() if ln.strip().endswith(".log")]
            if "/tmp_bt/mods/mod_loader.log" not in log_files:
                log_files.insert(0, "/tmp_bt/mods/mod_loader.log")
            for lf in log_files:
                txt = read_text(dbg, lf, 32768)
                if txt is None:
                    continue
                curr = [ln for ln in txt.splitlines() if ln.strip()]
                delta = _new_tail_lines(seen_logs.get(lf, []), curr)
                seen_logs[lf] = curr
                if delta:
                    ev["deltas"][Path(lf).name] = delta
                    for ln in delta:
                        emit_fn(f"[{now}] {Path(lf).name}: {ln}")

            rr = read_text(dbg, "/tmp_bt/mlv2/reload.result", 256)
            rr_s = rr.strip() if rr is not None else None
            if rr_s is not None and rr_s != last_reload:
                last_reload = rr_s
                ev["deltas"]["reload.result"] = [rr_s]
                emit_fn(f"[{now}] reload.result: {rr_s}")

            if not dmesg_unsupported and hasattr(dbg, "dmesg"):
                try:
                    dm_res = dbg.dmesg()
                    dm_raw = dm_res[0] if isinstance(dm_res, tuple) else dm_res
                    dm_txt = dm_raw.decode("utf-8", "replace") if isinstance(dm_raw, (bytes, bytearray)) else str(dm_raw)
                    dm_lines = [ln for ln in dm_txt.splitlines() if ln.strip()]
                    dm_delta = _new_tail_lines(last_dmesg, dm_lines)
                    last_dmesg = dm_lines
                    if dm_delta:
                        ev["deltas"]["dmesg"] = dm_delta
                        for ln in dm_delta[-10:]:
                            emit_fn(f"[{now}] dmesg: {ln}")
                except Exception as exc:
                    if getattr(exc, "status", None) == -38 or isinstance(exc, ProtocolError):
                        dmesg_unsupported = True

            emit_fn(
                f"[{now}] uptime={uptime_s:.1f}s mem_free={mem['mem_free_kib']}k "
                f"avail={mem['avail_kib']}k im_pid={im_pid} threads={im_status['threads']} "
                f"tracer={im_status['tracer_pid']}"
            )
            events_buf.append(ev)
            if log_fp is not None:
                log_fp.write(json.dumps(ev) + "\n")
                log_fp.flush()

            if count is None or iteration < count:
                sleep_fn(interval)
    finally:
        if log_fp is not None:
            log_fp.close()
    return list(events_buf)


def build_preflight_report(
    *,
    usb_devices: list[dict[str, Any]],
    model_info: dict[str, Any] | None = None,
    debugger_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a read-only MSC preflight & debugger-readiness report (E0509/E0646/E0809/E0401)."""
    warnings: list[str] = []
    classified: list[dict[str, Any]] = []
    for dev in usb_devices:
        pid = int(dev["pid"])
        known = KNOWN_USB_PIDS.get(pid, {"model": "unknown", "mode": "unknown"})
        entry = {**dev, "pid_hex": f"0x{pid:04x}", "known_model": known["model"], "usb_mode": known["mode"]}
        if known["mode"] == "auto":
            warnings.append(
                f"Device PID 0x{pid:04x} ({known['model']}) is in USB Connection=Auto (E0809); "
                "switch camera Setup -> USB Connection to explicit Mass Storage before flashing."
            )
        elif known["mode"] == "mtp":
            warnings.append(
                f"Device PID 0x{pid:04x} ({known['model']}) is in MTP mode; "
                "switch camera Setup -> USB Connection to explicit Mass Storage for feature 0x23 debugger."
            )
        elif known["mode"] == "pc_remote":
            warnings.append(
                f"Device PID 0x{pid:04x} ({known['model']}) is in PC Remote; "
                "feature 0x23 is unreachable in PC Remote (E0401). Switch to Mass Storage or use Wi-Fi tcp_debugd."
            )
        classified.append(entry)

    compat_summary: dict[str, Any] | None = None
    if model_info and model_info.get("model_name"):
        spec = find_debugger_target_by_model(
            str(model_info["model_name"]),
            str(model_info.get("firmware_version") or "") or None,
        )
        if spec is not None:
            compat_summary = {
                "target_id": spec.target_id,
                "model_name": spec.model_name,
                "qualification": spec.qualification,
                "bootstrap_mode": spec.bootstrap_mode,
                "mlv2_layout_present": spec.target_id in TARGET_MLV2_LAYOUTS,
            }

    debugger_summary: dict[str, Any] = {"reachable": debugger_info is not None}
    if debugger_info is not None:
        raw_info = str(debugger_info.get("raw") or "")
        proto_m = re.search(r"protocol=(\d+)", raw_info)
        proto = int(proto_m.group(1)) if proto_m else int(debugger_info.get("protocol") or 1)
        debugger_summary["protocol"] = proto
        debugger_summary["upgrade_v1_to_v2_available"] = proto < 2
        if proto < 2:
            warnings.append(
                "Native USB debugger is protocol v1 (no dmesg/dump-ring/usb-state). "
                "Zero-Senser live hot-upgrade to v2 is available via tools/research/upgrade_usb_debugger.py (E0401)."
            )

    return {
        "captured_utc": _utc_now(),
        "usb_devices": classified,
        "model_info": model_info,
        "compat": compat_summary,
        "debugger": debugger_summary,
        "warnings": warnings,
    }
