"""Pluggable PTP wire transports, resilient retry proxy, and offline ``SimulatedPtpWire``."""
from __future__ import annotations

import json
import struct
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

PTP_RC_OK = 0x2001
PTP_OC_GET_STORAGE_IDS = 0x1004
PTP_OC_GET_OBJECT_HANDLES = 0x1007
PTP_OC_GET_OBJECT_INFO = 0x1008
PTP_OC_GET_OBJECT = 0x1009
PTP_OC_SONY_EXT_INFO = 0x9202
PTP_OC_SONY_SET_CTRL_A = 0x9205
PTP_OC_SONY_SET_CTRL_B = 0x9207
PTP_OC_SONY_GET_ALL_PROPS = 0x9209
PTP_OC_SONY_REQ_RECONNECT = 0x9282

SONY_HANDLE_LIVEVIEW = 0xFFFFC002
SONY_HANDLE_STILL = 0xFFFFC001

PTP_OP_CODE = 0xD2FE
PTP_ARG_CODE = 0xD2FF

PL_PTP_RD_MAGIC = 0x30524C50    # "PLR0"
PL_PTP_SEEK_MAGIC = 0x30534C50  # "PLS0"
PL_PTP_WR_MAGIC = 0x30574C50    # "PLW0"
PL_PTP_UP_MAGIC = 0x30554C50    # "PLU0"
PL_SHOT_RAW_MAGIC = 0x48534C50  # "PLSH"

# Stateless read-only PTP opcodes safe to retry blindly after a transient USB drop.
# Note: 0x9209 (PTP_OC_SONY_GET_ALL_PROPS) is intentionally EXCLUDED because Prism Link's
# PLR0 streaming advances ``ptp_rd_off`` and self-disarms on EOF; channel-level retries
# belong in ``read_channel`` via ``PLS0`` re-seek.
_READONLY_PTP_OPS = frozenset(
    {
        PTP_OC_GET_STORAGE_IDS,
        PTP_OC_GET_OBJECT_HANDLES,
        PTP_OC_GET_OBJECT_INFO,
        PTP_OC_GET_OBJECT,
        PTP_OC_SONY_EXT_INFO,
    }
)


def _is_transient_usb_error(exc: BaseException) -> bool:
    return isinstance(exc, OSError) or type(exc).__name__ == "GenericUsbException"


@runtime_checkable
class PtpWireTransport(Protocol):
    """Low-level PTP transaction adapter (USB pmca, QEMU socket, or offline fake)."""

    def send_write(self, op: int, params: Sequence[int], data: bytes) -> int: ...

    def send_read(self, op: int, params: Sequence[int]) -> tuple[int, bytes]: ...

    def close(self) -> None: ...


class PmcaPtpWire:
    """Adapt a ``pmca`` Sony PTP client (``drv.sendWriteCommand`` / ``transact``)."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self._op_count = 0
        self.drain_events()

    def drain_events(self, max_packets: int = 16) -> int:
        fn = getattr(self.client, "drain_events", None)
        if not callable(fn):
            return 0
        try:
            return int(fn(max_packets))
        except Exception:
            return 0

    def _maybe_drain(self) -> None:
        self._op_count += 1
        if (self._op_count & 7) == 0:
            self.drain_events()

    def send_write(self, op: int, params: Sequence[int], data: bytes) -> int:
        self._maybe_drain()
        drv = getattr(self.client, "drv", None)
        if drv is not None and hasattr(drv, "sendWriteCommand"):
            return int(drv.sendWriteCommand(op, list(params), data))
        resp = self.client.transact(op, tuple(params), data)
        return int(resp[0]) if isinstance(resp, tuple) else int(resp)

    def send_read(self, op: int, params: Sequence[int]) -> tuple[int, bytes]:
        self._maybe_drain()
        drv = getattr(self.client, "drv", None)
        if drv is not None and hasattr(drv, "sendReadCommand"):
            rc, data = drv.sendReadCommand(op, list(params))
            return int(rc), bytes(data or b"")
        resp = self.client.transact(op, tuple(params), None)
        if isinstance(resp, tuple):
            return int(resp[0]), bytes(resp[1] or b"")
        raise RuntimeError(f"PmcaPtpWire.send_read expected (rc, bytes) tuple, got {type(resp).__name__}")

    def close(self) -> None:
        self.drain_events()
        close = getattr(self.client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


_PTP_HDR = struct.Struct("<IHHI")
_PTP_COMMAND, _PTP_DATA, _PTP_RESPONSE = 1, 2, 3
_PTP_MAX_CONTAINER = 4 * 1024 * 1024


def _parse_sony_still_image_endpoints(enumeration: dict[str, Any]) -> tuple[int, int, int]:
    """Extract ``(bulk_out_ep, bulk_in_ep, out_max_packet)`` from any Sony PC Remote USB descriptor set."""
    device = bytes.fromhex(enumeration["device_hex"])
    if len(device) != 18 or device[:2] != b"\x12\x01":
        raise ValueError("Malformed USB device descriptor")
    vid = int.from_bytes(device[8:10], "little")
    if vid != 0x054C:
        raise ValueError(f"Expected Sony USB VID 0x054C, got {vid:#06x}")
    config = bytes.fromhex(enumeration["configuration_hex"])
    if len(config) < 9 or config[:2] != b"\x09\x02":
        raise ValueError("Malformed USB configuration descriptor")
    pos = 0
    total = int.from_bytes(config[2:4], "little")
    if total != len(config):
        raise ValueError("USB configuration descriptor length mismatch")
    interfaces: list[tuple[int, list[bytes]]] = []
    current: tuple[int, list[bytes]] | None = None
    while pos < len(config):
        length = config[pos]
        if length < 2 or pos + length > len(config):
            raise ValueError("Malformed USB descriptor entry")
        kind = config[pos + 1]
        entry = config[pos : pos + length]
        if kind == 4:
            if length != 9:
                raise ValueError("Malformed interface descriptor")
            current = (entry[4], []) if (entry[3] == 0 and entry[5:8] == b"\x06\x01\x01") else None
            if current is not None:
                interfaces.append(current)
        elif kind == 5 and current is not None:
            if length != 7:
                raise ValueError("Malformed endpoint descriptor")
            current[1].append(entry)
        pos += length
    if len(interfaces) != 1 or len(interfaces[0][1]) != interfaces[0][0]:
        raise ValueError("Expected one complete Sony still-image interface (06/01/01)")
    bulk: dict[int, int] = {}
    bulk_pkt: dict[int, int] = {}
    for entry in interfaces[0][1]:
        address = entry[2]
        if (entry[3] & 3) != 2:
            continue
        number, direction = address & 0x0F, address >> 7
        packet = int.from_bytes(entry[4:6], "little")
        if not 1 <= number <= 7 or (address & 0x70) or packet not in (8, 16, 32, 64, 512, 1024):
            raise ValueError("Unsupported Sony bulk endpoint")
        if direction in bulk:
            raise ValueError("Ambiguous Sony bulk endpoints")
        bulk[direction] = number * 2 + direction
        bulk_pkt[direction] = packet
    if set(bulk) != {0, 1}:
        raise ValueError("Sony still-image interface lacks bulk OUT/IN endpoint pair")
    return bulk[0], bulk[1], bulk_pkt[0]


class _Dwc3PtpSession:
    """Minimal ISO 15740 bulk-container PTP session over ``Ep0Host``."""

    def __init__(self, host: Any, out_ep: int, in_ep: int, packet: int = 512) -> None:
        self.host = host
        self.out_ep = out_ep
        self.in_ep = in_ep
        self.packet = packet
        self.tid = 0

    def _container(self) -> tuple[int, int, int, bytes]:
        raw = bytearray(self.host.bulk_in(self.in_ep))
        if len(raw) < _PTP_HDR.size:
            raise ValueError("Truncated PTP container header")
        length, kind, code, tid = _PTP_HDR.unpack_from(raw)
        if not _PTP_HDR.size <= length <= _PTP_MAX_CONTAINER:
            raise ValueError(f"PTP container length out of bounds: {length}")
        if len(raw) > length:
            raise ValueError(f"PTP container longer than its header: got {len(raw)}, header {length}")
        while len(raw) < length:
            chunk = self.host.bulk_in(self.in_ep)
            if not chunk or len(chunk) > length - len(raw):
                raise ValueError("Truncated or coalesced PTP container")
            raw.extend(chunk)
        if len(raw) != length:
            raise ValueError(f"PTP container length mismatch: got {len(raw)}, header {length}")
        return kind, code, tid, bytes(raw[_PTP_HDR.size :])

    def transact(
        self, code: int, params: Sequence[int] = (), data_out: bytes | None = None
    ) -> tuple[int, bytes | None]:
        tid = self.tid
        self.host.bulk_out(
            self.out_ep,
            _PTP_HDR.pack(_PTP_HDR.size + 4 * len(params), _PTP_COMMAND, code, tid)
            + b"".join(struct.pack("<I", p) for p in params),
        )
        if data_out is not None:
            payload = _PTP_HDR.pack(_PTP_HDR.size + len(data_out), _PTP_DATA, code, tid) + data_out
            self.host.bulk_out_transfer(
                self.out_ep,
                payload,
                max_packet=self.packet,
                send_zlp=(len(payload) % self.packet == 0),
            )
        data: bytes | None = None
        seen_data = False
        while True:
            kind, rcode, rtid, body = self._container()
            if rtid != tid:
                raise ValueError(f"PTP transaction ID mismatch: got {rtid}, expected {tid}")
            if kind == _PTP_DATA:
                if seen_data:
                    raise ValueError(f"Duplicate PTP DATA container for op={code:#x}")
                if rcode != code:
                    raise ValueError(f"PTP DATA opcode mismatch: got {rcode:#x}, expected {code:#x}")
                seen_data = True
                data = body
                continue
            if kind == _PTP_RESPONSE:
                self.tid += 1
                return rcode, data
            raise ValueError(f"Unexpected PTP container kind: {kind}")


class QemuSocketPtpWire:
    """Adapt an ISO 15740 ``PtpSession`` over QEMU's ``cxd90045-dwc3`` unix socket."""

    def __init__(self, ptp_session: Any, *, owned_host: Any = None, owned_sock: Any = None) -> None:
        if not hasattr(ptp_session, "transact"):
            raise TypeError(
                f"QemuSocketPtpWire requires a PtpSession with .transact(); got {type(ptp_session).__name__}. "
                "Use QemuSocketPtpWire.from_socket(path) to connect to an AF_UNIX socket."
            )
        self.ptp = ptp_session
        self._owned_host = owned_host
        self._owned_sock = owned_sock

    @classmethod
    def from_socket(cls, socket_path: Path | str, *, timeout_s: float = 30.0) -> QemuSocketPtpWire:
        """Connect to a QEMU DWC3 ``AF_UNIX`` socket and run the PC Remote PTP handshake."""
        import socket

        from tools.research.qemu_ep0_host import Ep0Host

        min_retries = max(200, int(timeout_s / 0.05) + 20)

        class _SlowEp0Host(Ep0Host):
            def token(self, line: str, prefix: str, *, retries: int = 100) -> str:
                return super().token(line, prefix, retries=max(retries, min_retries))

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        host: Any = None
        connected = False
        try:
            sock.connect(str(socket_path))
            # Short recv timeout keeps Ep0Host.token() polling responsive to deadline.
            sock.settimeout(0.2)
            host = _SlowEp0Host(sock, deadline=time.monotonic() + timeout_s)
            host.connect()
            connected = True
            enum = host.enumerate_device()
            out_ep, in_ep, out_packet = _parse_sony_still_image_endpoints(enum)
            ptp = _Dwc3PtpSession(host, out_ep, in_ep, packet=out_packet)
            rc, _ = ptp.transact(0x1001, ())  # GetDeviceInfo
            if int(rc) != PTP_RC_OK:
                raise RuntimeError(f"QEMU GetDeviceInfo failed rc={int(rc):#x}")
            rc, _ = ptp.transact(0x1002, (1,))  # OpenSession
            if int(rc) != PTP_RC_OK:
                raise RuntimeError(f"QEMU OpenSession failed rc={int(rc):#x}")
            for code, params in (
                (0x9201, (1, 0, 0)),
                (0x9201, (2, 0, 0)),
                (0x9202, (0xC8,)),
                (0x9201, (3, 0, 0)),
            ):
                rc, _ = ptp.transact(code, params)
                if int(rc) != PTP_RC_OK:
                    raise RuntimeError(f"QEMU PTP handshake op={code:#x} failed rc={int(rc):#x}")
            # Clear handshake deadline so subsequent transact() calls use per-token budgets.
            host.deadline = None
            return cls(ptp, owned_host=host, owned_sock=sock)
        except Exception:
            if connected and host is not None:
                try:
                    host.disconnect()
                except Exception:
                    pass
            try:
                sock.close()
            except Exception:
                pass
            raise

    def send_write(self, op: int, params: Sequence[int], data: bytes) -> int:
        rc, _ = self.ptp.transact(op, tuple(params), data)
        return int(rc)

    def send_read(self, op: int, params: Sequence[int]) -> tuple[int, bytes]:
        rc, data = self.ptp.transact(op, tuple(params), None)
        return int(rc), bytes(data or b"")

    def close(self) -> None:
        if self._owned_host is not None:
            disc = getattr(self._owned_host, "disconnect", None)
            if callable(disc):
                try:
                    disc()
                except Exception:
                    pass
            self._owned_host = None
        close = getattr(self.ptp, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        if self._owned_sock is not None:
            try:
                self._owned_sock.close()
            except Exception:
                pass
            self._owned_sock = None


class ResilientPtpWire:
    """Wrap a ``PtpWireTransport``: retry stateless read-only ops & PLS0 on transient drops."""

    def __init__(
        self,
        wire_or_factory: PtpWireTransport | Callable[[], PtpWireTransport],
        *,
        max_ro_retries: int = 1,
    ) -> None:
        if max_ro_retries < 0:
            raise ValueError(f"max_ro_retries must be >= 0, got {max_ro_retries}")
        if callable(wire_or_factory) and not hasattr(wire_or_factory, "send_write"):
            self._factory: Callable[[], PtpWireTransport] | None = wire_or_factory
            self._wire: PtpWireTransport = wire_or_factory()
        else:
            self._factory = None
            self._wire = wire_or_factory  # type: ignore[assignment]
        self.max_ro_retries = max_ro_retries
        self.ro_retries = 0

    def _reconnect(self) -> None:
        if self._factory is None:
            return
        try:
            self._wire.close()
        except Exception:
            pass
        self._wire = self._factory()

    def send_write(self, op: int, params: Sequence[int], data: bytes) -> int:
        # Only PLS0 seek (idempotent channel pointer reset) is safe to retry.
        is_pls0 = (
            op == PTP_OC_SONY_SET_CTRL_A
            and len(params) == 1
            and params[0] == PTP_OP_CODE
            and len(data) == 12
            and struct.unpack_from("<I", data, 0)[0] == PL_PTP_SEEK_MAGIC
        )
        attempts = (1 + self.max_ro_retries) if is_pls0 else 1
        for attempt in range(attempts):
            try:
                return self._wire.send_write(op, params, data)
            except Exception as exc:
                if not _is_transient_usb_error(exc) or not is_pls0 or attempt + 1 >= attempts:
                    raise
                self.ro_retries += 1
                self._reconnect()
        raise RuntimeError("unreachable")

    def send_read(self, op: int, params: Sequence[int]) -> tuple[int, bytes]:
        retryable = op in _READONLY_PTP_OPS
        attempts = (1 + self.max_ro_retries) if retryable else 1
        for attempt in range(attempts):
            try:
                return self._wire.send_read(op, params)
            except Exception as exc:
                if not _is_transient_usb_error(exc) or not retryable or attempt + 1 >= attempts:
                    raise
                self.ro_retries += 1
                self._reconnect()
        raise RuntimeError("unreachable")

    def drain_events(self, max_packets: int = 16) -> int:
        fn = getattr(self._wire, "drain_events", None)
        if not callable(fn):
            return 0
        try:
            return int(fn(max_packets))
        except Exception:
            return 0

    def close(self) -> None:
        self._wire.close()


def _make_minimal_jpeg(width: int = 32, height: int = 24) -> bytes:
    """Tiny valid SOI..SOF0..EOI JPEG stub for offline ``SimulatedPtpWire`` tests."""
    sof0 = b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + sof0 + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"


class SimulatedPtpWire:
    """Full offline in-memory Prism Link PTP fake for hermetic unit & ``prism_check`` tests.

    Supports ``PLS0``, ``PLW0``, ``PLU0`` (``.mod`` and ``.uxc``/``.uxd``), auto-disarming
    ``PLR0`` reads with stock ``0x9209`` passthrough, ``0x9207`` keys, ``0x1009`` liveview
    and still object pulls, ``0x9282`` recover, warm-reboot injection, and USB drop faults.
    """

    def __init__(
        self,
        *,
        body: str = "ilce_7c_203",
        pid: int = 162,
        uptime_ms: int = 50000,
        bus_caps: int = 0x7F,
        allow_dbg: bool = False,
        chunk_max: int = 16384,
    ) -> None:
        self.body = body
        self.pid = pid
        self.uptime_ms = uptime_ms
        self.bus_caps = bus_caps
        self.allow_dbg = allow_dbg
        self.ui_queued_mode = False
        self.tmp_bt_limit = 1024 * 1024
        self.plu0_errs = 0
        self.chunk_max = chunk_max
        self.closed = False
        self.recovered = False
        self.usb_mode = 0
        self.hud_mode = 0
        self.evt_mode = 0
        self.evt_lines: list[str] = []
        self.last_uxc = ""
        self.keypad_en = True
        self.breadcrumbs = False
        self.debugger_state = 3  # PL_DBG_UNQUALIFIED
        self.key_pulses: list[tuple[int, int]] = []
        self.write_log: list[tuple[int, tuple[int, ...], bytes]] = []
        self.read_log: list[tuple[int, tuple[int, ...]]] = []
        self.fail_next_reads = 0
        self.fail_next_writes = 0
        self.stock_props_blob = struct.pack("<II", 0, 0)

        self._tgt_idx = {"ilce_7c_203": 0, "ilce_6400_8257": 1, "ilce_6400_8260": 2, "ilce_7m3_404": 3, "zv_e10_203": 6}.get(body, 0)
        self._mods_state: list[dict[str, Any]] = [
            {"idx": 0, "name": "Prism Link (Dev)", "on": True, "inv": False, "subs": []}
        ]
        self._rd_armed = False
        self._rd_chan = 0
        self._rd_off = 0
        self._uploads_tmp: dict[str, bytearray] = {}
        self._uxc_files: dict[str, bytes] = {}
        self._seq = 0
        self.files: dict[str, bytes] = {
            "/tmp_bt/mods/mod_loader.log": b"core_init 00000007\nbus_init 0000007f\nauto_on 0e5d1000\n",
            "/tmp_bt/prism/selftest.txt": (
                f"PASS 1_target {self.body}\nPASS 2_mlv2_bus caps={self.bus_caps:#x}\n"
                "PASS 3_helper tid=827\nPASS 4_hooks keypad_en=1\n"
                "PASS 5_read_guard\nPASS 6_peek_guard\nSUMMARY 6/6\n"
            ).encode("ascii"),
            "/tmp_bt/prism/maps.txt": (
                b"0400c000-0400e000 r-xp 00000000 fc:0f 37012 /usr/lib/libtestcmd.so\n"
                b"0ea75000-0eb0b000 rw-s 22ab2000 fc:07 291 /dev/stream\n"
            ),
            "/tmp_bt/prism/mods.json": (
                b'{"mods":[{"idx":0,"name":"Prism Link (Dev)","on":true,"inv":false,"subs":[]}]}\n'
            ),
            "/tmp_bt/prism/events.txt": b"",
            "/tmp_bt/prism/peek.bin": b"\x7fELF" + b"\x00" * 12,
            "/tmp_bt/prism/read.bin": b"",
            "/tmp_bt/prism/results.txt": b"0 OK init\n",
            "/proc/uptime": b"50.00 120.00\n",
            "/proc/meminfo": b"MemTotal: 262144 kB\nMemFree: 32768 kB\nBuffers: 4096 kB\nCached: 16384 kB\n",
            "/proc/mounts": b"tmpfs /tmp_bt tmpfs rw,size=1024k 0 0\n",
            "/proc/udm/dmm_units": b"unit0 0x1000\n",
            "/proc/udm/dmm_extents": b"ext0 0x2000\n",
        }
        self._mods: dict[str, bytes] = {}
        # Pre-seed a tiny 640x480 RGBA4444 PLSH shot buffer
        self._shot_w = 640
        self._shot_h = 480
        px = struct.pack("<H", 0xF00F) * (self._shot_w * self._shot_h)
        self._shot_buf = struct.pack("<IIII", PL_SHOT_RAW_MAGIC, self._shot_w, self._shot_h, 1) + px
        self._shot_ready = True
        self._liveview = _make_minimal_jpeg(64, 48)
        self._still_objects: dict[int, tuple[str, bytes]] = {
            0xFFFFC001: ("DSC00001.JPG", _make_minimal_jpeg(64, 48)),
        }
        self._refresh_status()

    def _body_qualified_dbg(self) -> bool:
        return self.body == "ilce_7c_203" or self.body.startswith("ilce_6400_")

    def _body_qualified_usb(self) -> bool:
        return self.body in ("ilce_7c_203", "ilce_6400_8257", "ilce_6400_8260", "ilce_7m3_404")

    def _tmp_bt_used(self) -> int:
        used = sum(len(v) for k, v in self.files.items() if k.startswith("/tmp_bt/"))
        used += sum(len(v) for v in self._mods.values())
        used += sum(len(v) for v in self._uxc_files.values())
        used += sum(len(v) for v in self._uploads_tmp.values())
        return used

    def _sync_mods_json(self) -> None:
        self.files["/tmp_bt/prism/mods.json"] = (json.dumps({"mods": self._mods_state}) + "\n").encode("utf-8")

    def _refresh_status(self) -> None:
        self.uptime_ms += 10
        st = {
            "magic": "PLNK",
            "ver": 2,
            "tgt_idx": self._tgt_idx,
            "body": self.body,
            "verified": True,
            "hooks": True,
            "pid": self.pid,
            "ui_tid": 404,
            "ev_tid": 0,
            "helper_tid": 827,
            "uptime_ms": self.uptime_ms,
            "ack_seq": self._seq,
            "last_rc": "OK",
            "bus_caps": self.bus_caps,
            "ml_ctrl_en": True,
            "keypad_en": self.keypad_en,
            "hook_hits": len(self.key_pulses),
            "ptp_io_hits": len(self.write_log) + len(self.read_log),
            "plu0_errs": self.plu0_errs,
            "hud_mode": self.hud_mode,
            "hud_draws": 10 if self.hud_mode else 0,
            "osd_src": 3,
            "osd_w": self._shot_w,
            "osd_h": self._shot_h,
            "evt_mode": self.evt_mode,
            "evt_count": len(self.evt_lines),
            "last_uxc": self.last_uxc,
            "breadcrumbs": self.breadcrumbs,
            "usb_mode": self.usb_mode,
            "usb_hits": 0,
            "debugger": self.debugger_state,
            "shot_state": 0,
            "shot_ready": self._shot_ready,
            "shot_count": 1 if self._shot_ready else 0,
            "live_view": 1,
            "on_mods_tab": 0,
            "enter_seq": 0,
            "mod_count": len(self._mods_state),
            "ppf_frames": 100,
            "fps_x10": 300,
            "rss_kb": 64000,
            "threads": 196,
            "tmp_free_kb": max(0, (self.tmp_bt_limit - self._tmp_bt_used()) // 1024),
            "cmds": [
                "status", "selftest", "maps", "peek", "phys-peek", "read", "truncate",
                "dump", "shot", "gfx-off", "breadcrumbs", "hud", "events", "keypad",
                "debugger", "usb", "mods", "mod-on", "mod-off", "mod-set", "reload",
                "unload-all", "prepare-off", "emit", "tap", "widget",
            ],
        }
        self.files["/tmp_bt/prism/status.json"] = (json.dumps(st) + "\n").encode("utf-8")

    def _chan_bytes(self, chan: int) -> bytes:
        mapping = {
            0: "/tmp_bt/prism/status.json",
            1: "/tmp_bt/prism/results.txt",
            2: "/tmp_bt/prism/mods.json",
            3: "/tmp_bt/prism/events.txt",
            4: "/tmp_bt/prism/maps.txt",
            5: "/tmp_bt/prism/peek.bin",
            6: "/tmp_bt/prism/read.bin",
            7: "/tmp_bt/prism/selftest.txt",
            9: "/tmp_bt/mods/mod_loader.log",
        }
        if chan == 8:
            return self._shot_buf if self._shot_ready else b""
        path = mapping.get(chan)
        return self.files.get(path, b"") if path else b""

    def _exec_cmd_blob(self, blob: bytes) -> None:
        text = blob.decode("utf-8", errors="replace")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines or lines[-1] != "@end":
            return  # atomic @end framing holds partial commands
        for raw in lines[:-1]:
            tok = raw.split()
            if not tok:
                continue
            if tok[0].startswith("@") and tok[0][1:].isdigit():
                self._seq = int(tok[0][1:])
                tok = tok[1:]
            if not tok:
                continue
            cmd = tok[0]
            if cmd == "status":
                self._refresh_status()
                self._set_res("OK", "status")
            elif cmd == "selftest":
                self._set_res("OK", "selftest")
            elif cmd == "maps":
                self._set_res("OK", "maps")
            elif cmd == "peek":
                va = int(tok[1], 0) if len(tok) > 1 else 0
                length = int(tok[2], 0) if len(tok) > 2 else 4
                if va == 0 or va < 0x1000 or va >= 0xFFFF0000:
                    self._set_res("ERR_RANGE", "peek_denied")
                elif length <= 0 or length > 65536:
                    self._set_res("ERR_RANGE", "peek_len")
                else:
                    self.files["/tmp_bt/prism/peek.bin"] = (b"\x7fELF" + b"\x00" * max(0, length - 4))[:length]
                    self._set_res("OK", "peek")
            elif cmd == "phys-peek":
                pa = int(tok[1], 0) if len(tok) > 1 else 0
                length = int(tok[2], 0) if len(tok) > 2 else 0
                width = int(tok[3], 0) if len(tok) > 3 else 4
                if length <= 0 or length > 256 or width not in (1, 2, 4):
                    self._set_res("ERR_ARGS", "phys_args")
                elif ((pa | length) & (width - 1)) != 0 or ((pa & 0xFFF) + length) > 0x1000:
                    self._set_res("ERR_RANGE", "phys_bounds")
                else:
                    blob = struct.pack("<I", pa) * ((length + 3) // 4)
                    self.files["/tmp_bt/prism/read.bin"] = blob[:length]
                    self._set_res("OK", f"phys_peek {length}")
            elif cmd == "truncate":
                path = tok[1] if len(tok) > 1 else ""
                flat_ok = (
                    ".." not in path
                    and "//" not in path
                    and path.endswith(".log")
                    and (
                        (path.startswith("/tmp_bt/mods/") and "/" not in path[13:])
                        or (path.startswith("/tmp_bt/prism/") and "/" not in path[14:])
                    )
                )
                if not flat_ok:
                    self._set_res("ERR_RANGE", "trunc_denied")
                elif path not in self.files:
                    self._set_res("ERR_IO", "trunc_open")
                else:
                    self.files[path] = b""
                    self._set_res("OK", "truncated")
            elif cmd == "read":
                path = tok[1] if len(tok) > 1 else ""
                r_off = int(tok[2], 0) if len(tok) > 2 else 0
                r_len = int(tok[3], 0) if len(tok) > 3 else 65536
                if (
                    ".." in path.split("/")
                    or path.startswith("/dev/")
                    or path.startswith("/sys/")
                    or path in ("/proc/self/mem", "/proc/kmsg", "/proc/kcore")
                ):
                    self._set_res("ERR_RANGE", "read_denied")
                elif path in self.files:
                    src = self.files[path]
                    chunk = src[r_off : r_off + r_len]
                    self.files["/tmp_bt/prism/read.bin"] = chunk
                    self._set_res("OK", f"read {len(chunk)}/{len(src)}")
                elif path.startswith("/tmp_bt/mods/uxc/") and path.rsplit("/", 1)[-1] in self._uxc_files:
                    src = self._uxc_files[path.rsplit("/", 1)[-1]]
                    chunk = src[r_off : r_off + r_len]
                    self.files["/tmp_bt/prism/read.bin"] = chunk
                    self._set_res("OK", f"read {len(chunk)}/{len(src)}")
                elif path.startswith("/tmp_bt/mods/") and path.rsplit("/", 1)[-1] in self._mods:
                    src = self._mods[path.rsplit("/", 1)[-1]]
                    chunk = src[r_off : r_off + r_len]
                    self.files["/tmp_bt/prism/read.bin"] = chunk
                    self._set_res("OK", f"read {len(chunk)}/{len(src)}")
                else:
                    self.files["/tmp_bt/prism/read.bin"] = b""
                    self._set_res("ERR_IO", "read_open")
            elif cmd == "hud":
                mode = tok[1] if len(tok) > 1 else "off"
                self.hud_mode = {"off": 0, "corner": 1, "full": 2}.get(mode, 0)
                self._refresh_status()
                self._set_res("OK", "hud")
            elif cmd == "shot":
                self._shot_ready = True
                self._refresh_status()
                self._set_res("OK", "shot_buf_ready" if "buf" in tok else "shot_armed_ram")
            elif cmd == "events":
                sub = tok[1] if len(tok) > 1 else "off"
                if sub == "flush":
                    self.files["/tmp_bt/prism/events.txt"] = ("\n".join(self.evt_lines) + ("\n" if self.evt_lines else "")).encode("utf-8")
                    self._set_res("OK", "events_flushed")
                else:
                    self.evt_mode = {"off": 0, "keys": 1, "touch": 2, "uxc": 4, "all": 7}.get(sub, 0)
                    if self.evt_mode & 4:
                        self.last_uxc = "lang_cmn.uxc"
                        self.evt_lines = ["50010 UXC 0x87f70d11 0x1"]
                    self._refresh_status()
                    self._set_res("OK", "events")
            elif cmd == "mods":
                if self.ui_queued_mode and not (self.bus_caps & 0x40):
                    self._set_res("OK", "queued_ui")
                else:
                    self._sync_mods_json()
                    self._set_res("OK", "mods")
            elif cmd == "reload":
                if self.ui_queued_mode and not (self.bus_caps & 0x40):
                    self._set_res("OK", "queued_ui")
                else:
                    mname = tok[1] if len(tok) > 1 else "all"
                    self.files["/tmp_bt/mlv2/reload.result"] = (
                        f"reload_ok 0e5d1000\nreload_mod_tag {mname} 0e5d1000\n"
                    ).encode("utf-8")
                    self._set_res("OK", f"reload_ok {mname}")
            elif cmd == "debugger":
                want = tok[1] if len(tok) > 1 else "off"
                has_elf = any(
                    self.files.get(p, b"").startswith(b"\x7fELF")
                    for p in ("/tmp_bt/prism_usb_debugd.elf", "/tmp_bt/usb_debugd.elf")
                )
                if want == "on" and not self.allow_dbg and not (self._body_qualified_dbg() and has_elf):
                    if not self._body_qualified_dbg():
                        self._set_res("ERR_UNSUPPORTED", "dbg_unqualified")
                    else:
                        self._set_res("ERR_UNSUPPORTED", "dbg_no_bin")
                else:
                    self.debugger_state = 1 if want == "on" else 0
                    self._set_res("OK", "dbg_running" if want == "on" else "dbg_off")
            elif cmd == "usb":
                if not self._body_qualified_usb():
                    self._set_res("ERR_UNSUPPORTED", "usb_unsupported")
                else:
                    mode = tok[1] if len(tok) > 1 else "stock"
                    self.usb_mode = {"stock": 0, "pcremote": 1, "msc": 2}.get(mode, 0)
                    if "apply" in tok and "dbg" in tok:
                        self.debugger_state = 1
                    self._refresh_status()
                    self._set_res("OK", "usb_apply_started" if "apply" in tok else f"usb_{mode}")
            elif cmd == "prepare-off":
                self.hud_mode = 0
                self.evt_mode = 0
                self.keypad_en = False
                self.breadcrumbs = False
                self.usb_mode = 0
                self.debugger_state = 0
                for m in self._mods_state:
                    if m["idx"] != 0:
                        m["on"] = False
                self._sync_mods_json()
                self._refresh_status()
                self._set_res("OK", "prepare_off")
            elif cmd == "dump":
                self._set_res("OK", "/tmp_bt/prism/dump.txt")
            elif cmd == "keypad":
                self.keypad_en = (tok[1] if len(tok) > 1 else "on") == "on"
                self._set_res("OK", "keypad_on" if self.keypad_en else "keypad_off")
            elif cmd == "breadcrumbs":
                self.breadcrumbs = (tok[1] if len(tok) > 1 else "on") == "on"
                self._set_res("OK", "bc_on" if self.breadcrumbs else "bc_off")
            elif cmd in ("mod-on", "mod-off"):
                want_on = cmd == "mod-on"
                key = tok[1] if len(tok) > 1 else ""
                for m in self._mods_state:
                    if str(m["idx"]) == key or m["name"] == key:
                        if not want_on and m["idx"] == 0:
                            self._set_res("ERR_ARGS", "self_protected")
                            break
                        m["on"] = want_on
                        self._sync_mods_json()
                        self._set_res("OK", cmd)
                        break
                else:
                    self._set_res("ERR_ARGS", "mod_not_found")
            elif cmd == "unload-all":
                for m in self._mods_state:
                    if m["idx"] != 0:
                        m["on"] = False
                self._sync_mods_json()
                self._set_res("OK", cmd)
            elif cmd in ("mod-set", "widget", "emit", "tap", "gfx-off"):
                self._set_res("OK", cmd)
            else:
                self._set_res("ERR_ARGS", "unknown_cmd")

    def _set_res(self, rc: str, msg: str) -> None:
        self.files["/tmp_bt/prism/results.txt"] = f"{self._seq} {rc} {msg}\n".encode("utf-8")

    def send_write(self, op: int, params: Sequence[int], data: bytes) -> int:
        self.write_log.append((op, tuple(params), bytes(data)))
        if self.fail_next_writes > 0:
            self.fail_next_writes -= 1
            raise OSError("simulated USB write drop")
        if op == PTP_OC_SONY_REQ_RECONNECT:
            self.recovered = True
            return PTP_RC_OK
        if op == PTP_OC_SONY_SET_CTRL_B:
            val = struct.unpack_from("<H", data, 0)[0] if len(data) >= 2 else 0
            self.key_pulses.append((params[0] if params else 0, val))
            return PTP_RC_OK
        if op == PTP_OC_SONY_SET_CTRL_A and len(params) == 1 and params[0] == PTP_OP_CODE and len(data) >= 4:
            tag = struct.unpack_from("<I", data, 0)[0]
            if tag == PL_PTP_SEEK_MAGIC and len(data) >= 12:
                _, chan, off = struct.unpack_from("<III", data, 0)
                if chan == 0xFFFFFFFF:
                    self._rd_armed = False
                else:
                    self._rd_chan = chan
                    self._rd_off = off
                    self._rd_armed = True
                return PTP_RC_OK
            if tag == PL_PTP_WR_MAGIC and 5 <= len(data) <= 1024:
                self._exec_cmd_blob(data[4:])
                return PTP_RC_OK
            if tag == PL_PTP_UP_MAGIC and len(data) >= 18:
                flags, off = struct.unpack_from("<II", data, 4)
                rest = data[12:]
                nul = rest.find(b"\x00")
                if nul < 0 or nul >= 40:
                    self.plu0_errs += 1
                    return PTP_RC_OK
                name = rest[:nul].decode("ascii", errors="replace")
                chunk = rest[nul + 1 :]
                if (
                    len(name) < 5
                    or name[0] in (".", "-")
                    or "/" in name
                    or "\\" in name
                    or ".." in name
                    or off + len(chunk) > 65536
                    or (self._tmp_bt_used() + len(chunk)) > self.tmp_bt_limit
                ):
                    self.plu0_errs += 1
                    return PTP_RC_OK
                is_uxc = bool(flags & 2)
                if is_uxc and not name.endswith((".uxc", ".uxd")):
                    self.plu0_errs += 1
                    return PTP_RC_OK
                if not is_uxc and not name.endswith(".mod"):
                    self.plu0_errs += 1
                    return PTP_RC_OK
                buf = self._uploads_tmp.setdefault(name, bytearray()) if off > 0 else bytearray()
                if off != len(buf):
                    self._uploads_tmp.pop(name, None)
                    self.plu0_errs += 1
                    return PTP_RC_OK
                buf.extend(chunk)
                self._uploads_tmp[name] = buf
                if flags & 1:
                    final_bytes = bytes(self._uploads_tmp.pop(name))
                    if is_uxc:
                        self._uxc_files[name] = final_bytes
                    else:
                        self._mods[name] = final_bytes
                return PTP_RC_OK
        return PTP_RC_OK

    def send_read(self, op: int, params: Sequence[int]) -> tuple[int, bytes]:
        self.read_log.append((op, tuple(params)))
        if self.fail_next_reads > 0:
            self.fail_next_reads -= 1
            raise OSError("simulated USB read drop")
        if op == PTP_OC_SONY_GET_ALL_PROPS:
            if not self._rd_armed:
                return PTP_RC_OK, self.stock_props_blob
            full = self._chan_bytes(self._rd_chan)
            total = len(full)
            off = self._rd_off
            chunk = full[off : off + self.chunk_max]
            self._rd_off = off + len(chunk)
            if self._rd_off >= total or not chunk:
                self._rd_armed = False
            return PTP_RC_OK, struct.pack("<IIII", PL_PTP_RD_MAGIC, total, off, len(chunk)) + chunk
        if op == PTP_OC_GET_STORAGE_IDS:
            return PTP_RC_OK, struct.pack("<II", 1, 0x00010001)
        if op == PTP_OC_GET_OBJECT_HANDLES:
            handles = list(self._still_objects.keys())
            return PTP_RC_OK, struct.pack("<I" + "I" * len(handles), len(handles), *handles)
        if op == PTP_OC_GET_OBJECT_INFO and params:
            entry = self._still_objects.get(params[0])
            if not entry:
                return 0x2009, b""
            name, blob = entry
            fn = name.encode("utf-16-le") + b"\x00\x00"
            info = bytearray(52)
            struct.pack_into("<I", info, 8, len(blob))
            return PTP_RC_OK, bytes(info) + bytes([len(name) + 1]) + fn
        if op == PTP_OC_GET_OBJECT and params:
            h = params[0]
            if h == SONY_HANDLE_LIVEVIEW:
                return PTP_RC_OK, b"\x00" * 8 + self._liveview
            entry = self._still_objects.get(h)
            if entry:
                return PTP_RC_OK, entry[1]
            return 0x2009, b""
        return PTP_RC_OK, b""

    def close(self) -> None:
        self.closed = True

