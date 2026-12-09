"""Transport-agnostic AP <-> CP link protocol for the ILCE-6700 simulator.

Stage 1 of the CP/AP link layer: a typed, sequenced, length-prefixed frame
protocol over any byte stream (a UNIX socket or a binary file-like object), the
32-byte ring descriptor codec, the ring page/channel/mode geometry of the
CP-side contract, the doorbell and interrupt maps, and a :class:`Peer` that can
act as either side for a host-only loopback.

The AP endpoint's extension is included with the same header, sequence and
bounds: ``WRITE`` (0x30, one atomic multi-part write), ``READ_REQ`` (0x31) and
``READ_RESP`` (0x32), plus ``BELL`` as its name for the v1 doorbell body at
0x20.  Their shapes are ``docs/evidence/9241-a6700-cp-link-ap.md`` 3; stage-1 frames are
unchanged.

This module carries *transport* only.  It never reads guest memory, models no
device, and claims no hardware behaviour that the evidence records do not
state.  The hardware constants below are lifted from
``docs/evidence/9240-a6700-cp-ap-link.md`` (which cites E9217/E9218 and the AP-side
E9214/E9215/E9216) and each is labelled [O] (observed in instruction bytes,
data words or a recorded guest measurement), [I] (inference from [O] facts) or
[A] (a chosen value).  The wire format and the state machine are documented in
``docs/evidence/9242-a6700-link-protocol.md``; the C chardev endpoint implements the same
frames, not this Python code.

Layer boundary: the ring *words* below are guest physical addresses on the
CP-local page (``0x03F80000 + idx<<17``) or on the AP mirror
(``0x403F80000 + idx<<17``).  A ``RING_PUBLISH``/``RING_CONSUME`` frame mirrors
exactly one 32-byte descriptor write or one 4-byte index advance, and a
``WRITE`` mirrors its parts in order, so a transport endpoint can replay a
frame into guest memory without interpreting it.
"""

from __future__ import annotations

import dataclasses
import enum
import struct
from typing import Callable, Dict, Optional, Tuple, Type, Union

__all__ = [
    # wire
    "MAGIC",
    "VERSION",
    "HEADER_SIZE",
    "MAX_PAYLOAD",
    "MIN_PAYLOAD",
    "NO_SEQUENCE",
    "FLAG_ACK_REQUIRED",
    "FLAG_MASK",
    "FrameType",
    "Role",
    "Side",
    "Space",
    "Window",
    "DoorbellKind",
    "IrqKind",
    "NackReason",
    "Frame",
    "FrameIO",
    "Peer",
    "PeerState",
    "Hello",
    "Ack",
    "Nack",
    "ErrorReport",
    "RingPublish",
    "RingConsume",
    "Doorbell",
    "BELL",
    "Irq",
    "WritePart",
    "Write",
    "ReadReq",
    "ReadResp",
    "RingDescriptor",
    "LinkError",
    "FrameError",
    "StreamClosed",
    "ShortRead",
    "SequenceError",
    "HandshakeError",
    "NackReceived",
    "RemoteError",
    "RingStateError",
    # ring geometry
    "RING_PAGE_BASE",
    "RING_PAGE_SIZE",
    "RING_CH_STEP",
    "RING_MODE_STEP",
    "RING_SLOT_COUNT",
    "RING_SLOT_SIZE",
    "RING_HEAD_OFFSET",
    "RING_TAIL_OFFSET",
    "RING_CONST_OFFSET",
    "RING_INDEX_OFFSET",
    "RING_FLAG_OFFSET",
    "RING_SLOT_BASE_OFFSET",
    "ring_index",
    "ring_of_index",
    "ring_page",
    "ring_window_base",
    "ring_slot_offset",
    "ring_slot_index",
    "ring_offsets",
    "ring_roles",
    "ring_producer",
    "ring_consumer",
    "RingWindow",
    "RingState",
    "SPACE_OF_SIDE",
    "space_of_side",
    "side_of_space",
    # hardware maps
    "DOORBELLS",
    "doorbell_line",
    "DMAC_BASE",
    "DMAC_INTID",
    "DmacIrq",
    "dmac_irq",
    "SND_INIT_DONE",
    "encode_frame",
    "decode_frame",
    "describe",
]

# ---------------------------------------------------------------------------
# Wire constants
# ---------------------------------------------------------------------------

#: Frame magic, little endian: the bytes ``b"AL"`` on the stream.
MAGIC = 0x4C41

#: Protocol version carried in every header; a mismatch is a fail-closed NACK.
VERSION = 1

#: Fixed header size in bytes.
HEADER_SIZE = 16

#: Absolute payload bound.  [O]/[I] The CP send core rejects ``len > 0x1000``
#: (``0x5591AE: cmp.w sb,#0x1000`` in ``cpapp-b.bin``, A6700_CP_AP_LINK 3.2),
#: so no frame body this protocol describes can be larger than 4096 bytes.
MAX_PAYLOAD = 0x1000

#: Smallest payload bound a peer may advertise in HELLO.  The largest body in
#: this version is a 40-byte RING_PUBLISH; 64 leaves room for one extension
#: without renegotiating, and a lower bound is refused rather than clamped.
MIN_PAYLOAD = 64

#: ``sequence`` value meaning "no frame" (a NACK that cannot name a sequence).
NO_SEQUENCE = 0xFFFFFFFF

#: The sender expects an ACK frame for this frame.  The only flag in version 1;
#: every other bit is refused so an unknown semantic cannot be ignored.
FLAG_ACK_REQUIRED = 0x0001
FLAG_MASK = FLAG_ACK_REQUIRED

_HEADER = struct.Struct("<HBBHHII")


class FrameType(enum.IntEnum):
    """Frame types carried in the header's type byte."""

    HELLO = 0x01
    ACK = 0x02
    NACK = 0x03
    ERROR = 0x04
    RING_PUBLISH = 0x10
    RING_CONSUME = 0x11
    DOORBELL = 0x20
    BELL = 0x20          # the AP endpoint's name for the same body (0x20)
    IRQ = 0x21
    WRITE = 0x30         # one atomic multi-part write (AP bank A)
    READ_REQ = 0x31      # pull request, answered later (AP bank B)
    READ_RESP = 0x32     # the pull's answer


class Role(enum.IntEnum):
    """Which side of the link a peer is."""

    AP = 1
    CP = 2

    @property
    def peer_role(self) -> "Role":
        return Role.CP if self is Role.AP else Role.AP


class Side(enum.IntEnum):
    """Which physical ring page a frame addresses.

    ``AP`` is the AP-local mirror (PA ``0x403F80000 + idx<<17``); ``CP`` is the
    CP-local page (PA ``0x03F80000 + idx<<17``).  The two are kept separate: a
    single shared page is the loopback artefact the CP peer model exists to
    prevent (A6700_CP_AP_LINK 5.6, E9215 8).
    """

    AP = 1
    CP = 2


class Space(enum.IntEnum):
    """Address space of a ``WRITE``/``READ_REQ`` operand.

    ``CP_RING`` (0) is the CP-local ring page ``0x03F80000 + idx<<17`` - the
    AP mirror ``0x403F80000 + idx<<17`` minus the ``0x4_00000000`` translation;
    ``AP`` (1) is an AP physical address (only the four AP ring pages are
    accepted for an inbound write); ``CP_POOL`` (2) is the CP payload pool
    ``0x6_0000_0000 + q*0x40_0000`` (A6700_CP_LINK_AP 2, [O] for the constants
    and the AP-side routing, [I] for a CP-side model that does not exist yet).
    ``AP_DRAM`` (3) is a CP ``READ_REQ`` of an AP request body in AP DRAM
    (E9422 section 4, opt-in ``cp-link-peer-pull`` / ``cp-link-serve-pull``):
    the PA is the 64-bit payload address the AP itself published in a CP ring
    request slot, and the AP answers only that exact ``(pa, len)``.
    ``CP_DRAM`` (4) is an AP WRITE of the bytes an AP dw-edma bank-A queue-5 list
    describes (E9594, opt-in ``cp-link-icdt-dma`` / ``cp-link-dram-write``): the PA
    is the CP physical address (the AP list destination minus the PCIe outbound
    base ``0x8_0000_0000``, [I]); the CP accepts only ``0x1B800000..0x3FFFFFFF``
    backed by RAM, one part per frame.

    The values are the wire's, not ``Side``'s: ``Side.AP`` is 1 and
    ``Side.CP`` is 2, while the CP *page* space is 0.
    """

    CP_RING = 0
    AP = 1
    CP_POOL = 2
    AP_DRAM = 3
    CP_DRAM = 4


#: A ring page's space: the CP page is CP_RING, the AP mirror is AP.
SPACE_OF_SIDE = {Side.CP: Space.CP_RING, Side.AP: Space.AP}


def space_of_side(side: Side) -> Space:
    """Wire space of a ring page side (only CP_RING and AP are ring pages)."""
    try:
        return SPACE_OF_SIDE[_check_enum(side, Side, "side")]
    except KeyError:
        raise ValueError(f"side {side!r} has no ring-page space") from None


def side_of_space(space: Space) -> Side:
    """Ring page side of a wire space; ``CP_POOL`` is not a ring page."""
    space = _check_enum(space, Space, "space")
    for side, mapped in SPACE_OF_SIDE.items():
        if mapped is space:
            return side
    raise ValueError(f"space {space.name} is not a ring page")


class Window(enum.IntEnum):
    """Which of the two 7392-byte windows inside a 128 KiB ring page."""

    LOW = 0
    HIGH = 1

    @property
    def base_offset(self) -> int:
        #: [O] ``window = page | 0x2000`` (0xBD2770); LOW stays at page + 0.
        return 0x0000 if self is Window.LOW else 0x2000


class DoorbellKind(enum.IntEnum):
    """How a DOORBELL frame describes the line.

    ``EDGE`` is one event (the CP ring-back is a *toggle*, not a pulse:
    A6700_CP_AP_LINK 1.4), ``LEVEL`` is the steady level the line now reads.
    """

    EDGE = 1
    LEVEL = 2


class IrqKind(enum.IntEnum):
    """How an IRQ frame drives an interrupt line."""

    EDGE_RAISE = 1
    LEVEL_RAISE = 2
    LEVEL_CLEAR = 3


class NackReason(enum.IntEnum):
    """Refusal codes carried by a NACK frame (1..255; 0 is not a reason)."""

    UNKNOWN_TYPE = 1
    BAD_MAGIC = 2
    BAD_VERSION = 3
    BAD_HEADER = 4
    BAD_LENGTH = 5
    BAD_BODY = 6
    SEQUENCE = 7
    HANDSHAKE = 8
    RING_STATE = 9
    RING_OWNER = 10
    UNSUPPORTED = 11


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class LinkError(Exception):
    """Base class for every refusal this module raises."""


class StreamClosed(LinkError):
    """The stream ended exactly at a frame boundary (a clean close)."""


class ShortRead(LinkError):
    """The stream ended inside a frame header or body."""

    def __init__(self, expected: int, received: int):
        super().__init__(f"stream ended after {received} of {expected} bytes")
        self.expected = expected
        self.received = received


class FrameError(LinkError):
    """A frame on the wire is malformed; the stream is not trustworthy."""

    def __init__(self, reason: NackReason, detail: str, sequence: Optional[int] = None):
        super().__init__(f"{reason.name}: {detail}")
        self.reason = reason
        self.detail = detail
        self.sequence = sequence


class SequenceError(LinkError):
    """A frame arrived out of order, duplicated, or before HELLO."""


class HandshakeError(LinkError):
    """The peer's HELLO is missing, repeated, or incompatible."""


class NackReceived(LinkError):
    """The peer refused a frame with a NACK; version 1 treats it as terminal."""

    def __init__(self, sequence: int, reason: int):
        super().__init__(f"peer NACK: refused sequence {sequence}, reason {reason}")
        self.sequence = sequence
        self.reason = reason


class RemoteError(LinkError):
    """The peer reported an ERROR frame."""

    def __init__(self, code: int, message: str):
        super().__init__(f"peer ERROR {code}: {message}")
        self.code = code
        self.message = message


class RingStateError(LinkError):
    """A ring frame does not match the local ring model (index, full, empty)."""


# ---------------------------------------------------------------------------
# Bounded-value helpers
# ---------------------------------------------------------------------------


def _check_uint(value: int, bits: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int, got {type(value).__name__}")
    limit = (1 << bits) - 1
    if not 0 <= value <= limit:
        raise ValueError(f"{what} must be 0..{limit}, got {value}")
    return value


def _check_enum(value, enum_cls, what: str):
    if isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except ValueError:
        raise ValueError(f"{what} must be one of {[m.name for m in enum_cls]}, got {value!r}") from None


def _check_ascii(message: bytes, what: str) -> bytes:
    if not isinstance(message, (bytes, bytearray)):
        raise ValueError(f"{what} must be bytes")
    message = bytes(message)
    if len(message) > 200:
        raise ValueError(f"{what} is limited to 200 bytes, got {len(message)}")
    for byte in message:
        if not 0x20 <= byte <= 0x7E:
            raise ValueError(f"{what} must be printable ASCII, byte 0x{byte:02x}")
    return message


# ---------------------------------------------------------------------------
# Frame bodies
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Hello:
    """Peer identity and the largest payload body it will accept.

    [O] The CP's single link object (``0x11A724C``) is registered with the name
    ``pcieif`` and one public callback; the two sides are role-distinct, so a
    HELLO with the same role on both ends is refused.
    """

    role: Role
    max_payload: int
    frame_type = FrameType.HELLO
    SIZE = 8

    def __post_init__(self):
        object.__setattr__(self, "role", _check_enum(self.role, Role, "hello.role"))
        if not MIN_PAYLOAD <= self.max_payload <= MAX_PAYLOAD:
            raise ValueError(
                f"hello.max_payload must be {MIN_PAYLOAD}..{MAX_PAYLOAD}, got {self.max_payload}")

    def to_bytes(self) -> bytes:
        return struct.pack("<II", int(self.role), self.max_payload)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Hello":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"HELLO body is {cls.SIZE} bytes, got {len(payload)}")
        role, max_payload = struct.unpack("<II", payload)
        try:
            return cls(Role(role), max_payload)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class Ack:
    """Acceptance of the frame with sequence ``sequence``."""

    sequence: int
    reserved: int = 0
    frame_type = FrameType.ACK
    SIZE = 8

    def __post_init__(self):
        _check_uint(self.sequence, 32, "ack.sequence")
        if self.reserved != 0:
            raise ValueError("ack.reserved must be 0")

    def to_bytes(self) -> bytes:
        return struct.pack("<II", self.sequence, self.reserved)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Ack":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"ACK body is {cls.SIZE} bytes, got {len(payload)}")
        sequence, reserved = struct.unpack("<II", payload)
        try:
            return cls(sequence, reserved)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class Nack:
    """Refusal of the frame with sequence ``sequence`` (or NO_SEQUENCE)."""

    sequence: int
    reason: int
    reserved: int = 0
    frame_type = FrameType.NACK
    SIZE = 8

    def __post_init__(self):
        _check_uint(self.sequence, 32, "nack.sequence")
        _check_uint(self.reason, 8, "nack.reason")
        if self.reason == 0:
            raise ValueError("nack.reason must not be 0 (a refusal needs a reason)")
        if self.reserved != 0:
            raise ValueError("nack.reserved must be 0")

    def to_bytes(self) -> bytes:
        return struct.pack("<IHH", self.sequence, self.reason, self.reserved)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Nack":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"NACK body is {cls.SIZE} bytes, got {len(payload)}")
        sequence, reason, reserved = struct.unpack("<IHH", payload)
        try:
            return cls(sequence, reason, reserved)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class ErrorReport:
    """A non-protocol failure, with a bounded printable-ASCII message."""

    code: int
    message: bytes
    frame_type = FrameType.ERROR
    SIZE = None

    def __post_init__(self):
        _check_uint(self.code, 16, "error.code")
        if self.code == 0:
            raise ValueError("error.code must not be 0")
        _check_ascii(self.message, "error.message")
        if not self.message:
            raise ValueError("error.message must not be empty")

    def to_bytes(self) -> bytes:
        return struct.pack("<HH", self.code, len(self.message)) + self.message

    @classmethod
    def from_bytes(cls, payload: bytes) -> "ErrorReport":
        if len(payload) < 4:
            raise FrameError(NackReason.BAD_LENGTH, f"ERROR body needs >=4 bytes, got {len(payload)}")
        code, length = struct.unpack("<HH", payload[:4])
        message = payload[4:]
        if len(message) != length:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"ERROR declares {length} message bytes, carries {len(message)}")
        try:
            return cls(code, message)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class RingDescriptor:
    """The 32-byte per-slot record both sides move.

    [O] size 32 (``movs r2,#0x20`` at 0x56036A / 0x55FB6E).  Field offsets are
    the AP writer/reader layout (E9215 3.2, ``pcie-if.ko`` .text 0x34e8 and
    0xca8/0xcac/0xd48/0xdf8); the byte order of the two 64-bit halves and the
    exact CP use of ``waiter`` are [U], so the record is carried verbatim.
    ``status`` 1 = request; an ack overwrites it.
    """

    payload_pa: int
    length: int
    dst_qid: int
    src_qid: int
    status: int
    waiter: int
    SIZE = 32
    _FMT = struct.Struct("<QIIIIQ")

    def __post_init__(self):
        _check_uint(self.payload_pa, 64, "descriptor.payload_pa")
        _check_uint(self.length, 32, "descriptor.length")
        _check_uint(self.dst_qid, 32, "descriptor.dst_qid")
        _check_uint(self.src_qid, 32, "descriptor.src_qid")
        _check_uint(self.status, 32, "descriptor.status")
        _check_uint(self.waiter, 64, "descriptor.waiter")

    def to_bytes(self) -> bytes:
        return self._FMT.pack(self.payload_pa, self.length, self.dst_qid,
                              self.src_qid, self.status, self.waiter)

    @classmethod
    def from_bytes(cls, data: bytes) -> "RingDescriptor":
        if len(data) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"ring descriptor is {cls.SIZE} bytes, got {len(data)}")
        fields = cls._FMT.unpack(data)
        try:
            return cls(*fields)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class _RingRef:
    """Common addressing prefix of the two ring frames."""

    side: Side
    ch: int
    mode: int
    window: Window
    index: int

    def __post_init__(self):
        object.__setattr__(self, "side", _check_enum(self.side, Side, "ring.side"))
        object.__setattr__(self, "window", _check_enum(self.window, Window, "ring.window"))
        if self.ch not in (0, 1):
            raise ValueError(f"ring.ch must be 0 or 1, got {self.ch}")
        if self.mode not in (0, 1):
            raise ValueError(f"ring.mode must be 0 or 1, got {self.mode}")
        if not 0 <= self.index < RING_SLOT_COUNT:
            raise ValueError(f"ring.index must be 0..{RING_SLOT_COUNT - 1}, got {self.index}")

    @property
    def window_ref(self) -> "RingWindow":
        return RingWindow(self.side, self.ch, self.mode, self.window)

    def _prefix(self) -> bytes:
        return struct.pack("<BBBB", int(self.side), self.ch, self.mode, int(self.window))

    @classmethod
    def _parse_prefix(cls, payload: bytes):
        if len(payload) < 4:
            raise FrameError(NackReason.BAD_LENGTH, f"ring body needs >=4 bytes, got {len(payload)}")
        side, ch, mode, window = struct.unpack("<BBBB", payload[:4])
        return side, ch, mode, window


@dataclasses.dataclass(frozen=True)
class RingPublish(_RingRef):
    """One 32-byte descriptor written at ``index`` (the producer's tail).

    [O] The producer writes ``slot(index)``, then the window tail, then the
    flag (``0x560344..0x560360`` for AP requests; ``0xBD28C2``/``0xBD28AE``/
    ``0xBD28CE`` for CP messages).  One frame describes the descriptor write;
    the tail and flag words are the endpoint's own bookkeeping, derived from
    this frame's ``index`` (see docs/evidence/9242-a6700-link-protocol.md 4).
    """

    descriptor: RingDescriptor
    frame_type = FrameType.RING_PUBLISH
    SIZE = 40

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.descriptor, RingDescriptor):
            raise ValueError("ring_publish.descriptor must be a RingDescriptor")

    def to_bytes(self) -> bytes:
        return self._prefix() + struct.pack("<I", self.index) + self.descriptor.to_bytes()

    @classmethod
    def from_bytes(cls, payload: bytes) -> "RingPublish":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"RING_PUBLISH body is {cls.SIZE} bytes, got {len(payload)}")
        side, ch, mode, window = cls._parse_prefix(payload)
        (index,) = struct.unpack("<I", payload[4:8])
        descriptor = RingDescriptor.from_bytes(payload[8:])
        try:
            return cls(Side(side), ch, mode, Window(window), index, descriptor)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class RingConsume(_RingRef):
    """The consumer advanced its head past ``index``."""

    frame_type = FrameType.RING_CONSUME
    SIZE = 8

    def to_bytes(self) -> bytes:
        return self._prefix() + struct.pack("<I", self.index)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "RingConsume":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"RING_CONSUME body is {cls.SIZE} bytes, got {len(payload)}")
        side, ch, mode, window = cls._parse_prefix(payload)
        (index,) = struct.unpack("<I", payload[4:8])
        try:
            return cls(Side(side), ch, mode, Window(window), index)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class Doorbell:
    """A doorbell event on one channel.

    [O] CP -> AP ring-back is GPIO port 18, bit 3 (ch 0) / bit 2 (ch 1),
    *toggled* by ``0xBD2380``; AP -> CP is an edge on INTID 290 (ch 0) /
    289 (ch 1).  Which physical pin carries an AP doorbell to the CP is [U],
    so this frame is an event and the mapping is a helper, not a wire.
    """

    ch: int
    kind: DoorbellKind
    level: int
    reserved: int = 0
    frame_type = FrameType.DOORBELL
    SIZE = 4

    def __post_init__(self):
        if self.ch not in (0, 1):
            raise ValueError(f"doorbell.ch must be 0 or 1, got {self.ch}")
        object.__setattr__(self, "kind", _check_enum(self.kind, DoorbellKind, "doorbell.kind"))
        if self.level not in (0, 1):
            raise ValueError(f"doorbell.level must be 0 or 1, got {self.level}")
        if self.reserved != 0:
            raise ValueError("doorbell.reserved must be 0")

    def to_bytes(self) -> bytes:
        return struct.pack("<BBBB", self.ch, int(self.kind), self.level, self.reserved)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Doorbell":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"DOORBELL body is {cls.SIZE} bytes, got {len(payload)}")
        ch, kind, level, reserved = struct.unpack("<BBBB", payload)
        try:
            return cls(ch, DoorbellKind(kind), level, reserved)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class Irq:
    """One interrupt event: ``intid`` raised (edge/level) or cleared.

    [O] 289/290 are **edge**, core 0; 403 (the PCIe DMAC completion) is
    **level**, core 0, held until the guest's write-1-to-clear
    (A6700_CP_AP_LINK 1.2/1.3).
    """

    intid: int
    kind: IrqKind
    ch: int = 0xFF
    reserved: int = 0
    frame_type = FrameType.IRQ
    SIZE = 8

    def __post_init__(self):
        _check_uint(self.intid, 32, "irq.intid")
        if self.intid == 0:
            raise ValueError("irq.intid must not be 0")
        object.__setattr__(self, "kind", _check_enum(self.kind, IrqKind, "irq.kind"))
        if self.ch not in (0, 1, 0xFF):
            raise ValueError(f"irq.ch must be 0, 1 or 0xFF, got {self.ch}")
        if self.reserved != 0:
            raise ValueError("irq.reserved must be 0")

    def to_bytes(self) -> bytes:
        return struct.pack("<BBHI", self.ch, int(self.kind), self.reserved, self.intid)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Irq":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH, f"IRQ body is {cls.SIZE} bytes, got {len(payload)}")
        ch, kind, reserved, intid = struct.unpack("<BBHI", payload)
        try:
            return cls(intid, IrqKind(kind), ch, reserved)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class WritePart:
    """One part of a ``WRITE``: a contiguous span of ``pa`` plus its bytes.

    [O] The AP's bank-A publish carries three parts in one 112-byte frame:
    ``slot(index) 32 B``, ``tail 4 B``, ``flag 4 B`` (A6700_CP_LINK_AP 3.3,
    run-cp-link-5).  The part entry is ``{u64 pa, u32 len, u32 0}``.
    """

    pa: int
    data: bytes
    SIZE = 16

    def __post_init__(self):
        _check_uint(self.pa, 64, "part.pa")
        if not isinstance(self.data, (bytes, bytearray)):
            raise ValueError("part.data must be bytes")
        data = bytes(self.data)
        if not data:
            raise ValueError("part.data must not be empty (a zero-length part is not a write)")
        if len(data) > MAX_PAYLOAD:
            raise ValueError(f"part.data is limited to {MAX_PAYLOAD} bytes, got {len(data)}")
        object.__setattr__(self, "data", data)

    @property
    def length(self) -> int:
        return len(self.data)


@dataclasses.dataclass(frozen=True)
class Write:
    """One atomic multi-part write into one address space.

    Layout (A6700_CP_LINK_AP 3.3)::

        u8 space; u8 nparts (1..4); u8[6] reserved = 0
        nparts * { u64 pa; u32 len; u32 reserved = 0 }
        sum(len) bytes, parts in order

    ``payload_len`` must equal ``8 + 16*nparts + sum(len)``.  The AP validates
    every part before applying any, so a multi-part frame is all-or-nothing;
    a 32-byte slot is therefore never visible without its tail and flag.
    """

    space: Space
    parts: Tuple[WritePart, ...]
    frame_type = FrameType.WRITE
    HEADER_SIZE = 8
    PART_SIZE = WritePart.SIZE
    MAX_PARTS = 4

    def __post_init__(self):
        object.__setattr__(self, "space", _check_enum(self.space, Space, "write.space"))
        parts = tuple(self.parts)
        if not 1 <= len(parts) <= self.MAX_PARTS:
            raise ValueError(f"write.parts must hold 1..{self.MAX_PARTS} parts, got {len(parts)}")
        if not all(isinstance(part, WritePart) for part in parts):
            raise ValueError("write.parts must hold WritePart entries")
        object.__setattr__(self, "parts", parts)
        body_size = self.HEADER_SIZE + self.PART_SIZE * len(parts) + sum(p.length for p in parts)
        if body_size > MAX_PAYLOAD:
            raise ValueError(f"write body is {body_size} bytes (max {MAX_PAYLOAD})")

    def to_bytes(self) -> bytes:
        header = struct.pack("<BB6x", int(self.space), len(self.parts))
        entries = b"".join(struct.pack("<QII", part.pa, part.length, 0)
                           for part in self.parts)
        return header + entries + b"".join(part.data for part in self.parts)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "Write":
        if len(payload) < cls.HEADER_SIZE:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"WRITE body needs >={cls.HEADER_SIZE} bytes, got {len(payload)}")
        space = payload[0]
        nparts = payload[1]
        if payload[2:cls.HEADER_SIZE] != b"\0" * (cls.HEADER_SIZE - 2):
            raise FrameError(NackReason.BAD_BODY, "WRITE reserved bytes are not zero")
        if not 1 <= nparts <= cls.MAX_PARTS:
            raise FrameError(NackReason.BAD_BODY,
                             f"WRITE part count {nparts} is outside 1..{cls.MAX_PARTS}")
        entries_end = cls.HEADER_SIZE + cls.PART_SIZE * nparts
        if len(payload) < entries_end:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"WRITE declares {nparts} parts but carries {len(payload)} bytes")
        data = payload[entries_end:]
        parts = []
        offset = 0
        total = 0
        for index in range(nparts):
            pa, length, reserved = struct.unpack_from(
                "<QII", payload, cls.HEADER_SIZE + index * cls.PART_SIZE)
            if reserved != 0:
                raise FrameError(NackReason.BAD_BODY,
                                 f"WRITE part {index} reserved word is not zero")
            if length == 0 or length > MAX_PAYLOAD:
                raise FrameError(NackReason.BAD_BODY,
                                 f"WRITE part {index} length {length} is outside 1..{MAX_PAYLOAD}")
            total += length
            if cls.HEADER_SIZE + cls.PART_SIZE * nparts + total > MAX_PAYLOAD:
                raise FrameError(NackReason.BAD_BODY,
                                 f"WRITE parts declare {total} data bytes, over the body bound")
            if offset + length > len(data):
                raise FrameError(NackReason.BAD_LENGTH,
                                 f"WRITE part {index} needs {length} bytes, {len(data) - offset} left")
            try:
                parts.append(WritePart(pa, data[offset:offset + length]))
            except ValueError as exc:
                raise FrameError(NackReason.BAD_BODY, str(exc)) from None
            offset += length
        if offset != len(data):
            raise FrameError(NackReason.BAD_LENGTH,
                             f"WRITE carries {len(data) - offset} trailing bytes")
        try:
            return cls(Space(space), tuple(parts))
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class ReadReq:
    """Ask the peer for ``length`` bytes of ``space``/``pa`` (answer is late).

    Layout (A6700_CP_LINK_AP 3.2)::

        u32 id; u8 space; u8[3] reserved = 0; u64 pa; u32 len; u32 reserved = 0

    The AP validates that ``id`` matches the outstanding pull and that the
    response length matches before it latches a completion, so the id is part
    of the contract, not a tag.
    """

    request_id: int
    space: Space
    pa: int
    length: int
    frame_type = FrameType.READ_REQ
    SIZE = 24

    def __post_init__(self):
        _check_uint(self.request_id, 32, "read_req.request_id")
        object.__setattr__(self, "space", _check_enum(self.space, Space, "read_req.space"))
        _check_uint(self.pa, 64, "read_req.pa")
        if not 1 <= self.length <= MAX_PAYLOAD:
            raise ValueError(f"read_req.length must be 1..{MAX_PAYLOAD}, got {self.length}")

    def to_bytes(self) -> bytes:
        return struct.pack("<IB3xQII", self.request_id, int(self.space),
                           self.pa, self.length, 0)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "ReadReq":
        if len(payload) != cls.SIZE:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"READ_REQ body is {cls.SIZE} bytes, got {len(payload)}")
        request_id, space, pa, length, reserved = struct.unpack("<IB3xQII", payload)
        if payload[5:8] != b"\0" * 3:
            raise FrameError(NackReason.BAD_BODY, "READ_REQ reserved bytes are not zero")
        if reserved != 0:
            raise FrameError(NackReason.BAD_BODY, "READ_REQ reserved word is not zero")
        try:
            return cls(request_id, Space(space), pa, length)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


@dataclasses.dataclass(frozen=True)
class ReadResp:
    """The peer's answer to a ``READ_REQ``: ``len`` bytes, or a status.

    Layout (A6700_CP_LINK_AP 3.2)::

        u32 id; u16 status (0 = ok); u16 len; len bytes

    ``status != 0`` is a legitimate wire value (the AP sets the pull's error
    bit), so it is carried, not refused.  ``len`` must equal the bytes present.
    """

    request_id: int
    status: int
    data: bytes
    frame_type = FrameType.READ_RESP
    SIZE = None

    def __post_init__(self):
        _check_uint(self.request_id, 32, "read_resp.request_id")
        _check_uint(self.status, 16, "read_resp.status")
        if not isinstance(self.data, (bytes, bytearray)):
            raise ValueError("read_resp.data must be bytes")
        data = bytes(self.data)
        if len(data) > MAX_PAYLOAD - 8:
            raise ValueError(f"read_resp.data is limited to {MAX_PAYLOAD - 8} bytes, got {len(data)}")
        object.__setattr__(self, "data", data)

    @property
    def length(self) -> int:
        return len(self.data)

    def to_bytes(self) -> bytes:
        return struct.pack("<IHH", self.request_id, self.status, self.length) + self.data

    @classmethod
    def from_bytes(cls, payload: bytes) -> "ReadResp":
        if len(payload) < 8:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"READ_RESP body needs >=8 bytes, got {len(payload)}")
        request_id, status, length = struct.unpack("<IHH", payload[:8])
        data = payload[8:]
        if length != len(data):
            raise FrameError(NackReason.BAD_LENGTH,
                             f"READ_RESP declares {length} bytes, carries {len(data)}")
        try:
            return cls(request_id, status, data)
        except ValueError as exc:
            raise FrameError(NackReason.BAD_BODY, str(exc)) from None


#: The AP endpoint's name for the v1 doorbell body (``BELL``, type 0x20).
BELL = Doorbell

Body = Union[Hello, Ack, Nack, ErrorReport, RingPublish, RingConsume, Doorbell,
             Irq, Write, ReadReq, ReadResp]

_BODY_CODECS: Dict[FrameType, Type[Body]] = {
    FrameType.HELLO: Hello,
    FrameType.ACK: Ack,
    FrameType.NACK: Nack,
    FrameType.ERROR: ErrorReport,
    FrameType.RING_PUBLISH: RingPublish,
    FrameType.RING_CONSUME: RingConsume,
    FrameType.DOORBELL: Doorbell,
    FrameType.IRQ: Irq,
    FrameType.WRITE: Write,
    FrameType.READ_REQ: ReadReq,
    FrameType.READ_RESP: ReadResp,
}


def encode_body(body: Body) -> bytes:
    if not hasattr(body, "frame_type"):
        raise TypeError(f"not a link body: {body!r}")
    payload = body.to_bytes()
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"{body.frame_type.name} body is {len(payload)} bytes (max {MAX_PAYLOAD})")
    return payload


def decode_body(ftype: FrameType, payload: bytes) -> Body:
    try:
        ftype = FrameType(ftype)
    except ValueError:
        raise FrameError(NackReason.UNKNOWN_TYPE, f"unknown frame type {int(ftype)}") from None
    return _BODY_CODECS[ftype].from_bytes(payload)


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Frame:
    """One wire frame: a typed body plus its sequence and flags."""

    body: Body
    sequence: int
    flags: int = 0

    @property
    def ftype(self) -> FrameType:
        return self.body.frame_type

    def encode(self) -> bytes:
        _check_uint(self.sequence, 32, "frame.sequence")
        if self.flags & ~FLAG_MASK:
            raise ValueError(f"frame.flags has unknown bits 0x{self.flags & ~FLAG_MASK:x}")
        payload = encode_body(self.body)
        header = _HEADER.pack(MAGIC, VERSION, int(self.ftype), self.flags,
                              HEADER_SIZE, self.sequence, len(payload))
        return header + payload


def encode_frame(body: Body, sequence: int, flags: int = 0) -> bytes:
    """Convenience wrapper: encode one frame in one call."""
    return Frame(body=body, sequence=sequence, flags=flags).encode()


def decode_frame(header: bytes, payload: bytes) -> Frame:
    """Decode a header/payload pair that was already read off the stream."""
    if len(header) != HEADER_SIZE:
        raise FrameError(NackReason.BAD_HEADER,
                         f"frame header is {HEADER_SIZE} bytes, got {len(header)}")
    magic, version, ftype, flags, header_len, sequence, payload_len = _HEADER.unpack(header)
    if magic != MAGIC:
        raise FrameError(NackReason.BAD_MAGIC,
                         f"magic 0x{magic:04x} is not 0x{MAGIC:04x}")
    if version != VERSION:
        raise FrameError(NackReason.BAD_VERSION,
                         f"protocol version {version} is not {VERSION}", sequence)
    try:
        ftype = FrameType(ftype)
    except ValueError:
        raise FrameError(NackReason.UNKNOWN_TYPE, f"unknown frame type 0x{ftype:02x}", sequence) from None
    if header_len != HEADER_SIZE:
        raise FrameError(NackReason.BAD_HEADER,
                         f"header_len {header_len} is not {HEADER_SIZE}", sequence)
    if flags & ~FLAG_MASK:
        raise FrameError(NackReason.BAD_HEADER,
                         f"unknown flag bits 0x{flags & ~FLAG_MASK:x}", sequence)
    if payload_len > MAX_PAYLOAD:
        raise FrameError(NackReason.BAD_LENGTH,
                         f"payload_len {payload_len} exceeds {MAX_PAYLOAD}", sequence)
    if len(payload) != payload_len:
        raise FrameError(NackReason.BAD_LENGTH,
                         f"frame declares {payload_len} payload bytes, carries {len(payload)}",
                         sequence)
    body = decode_body(ftype, payload)
    return Frame(body=body, sequence=sequence, flags=flags)


def describe(frame_or_body) -> str:
    """One-line human-readable form for logs and test failure messages."""
    if isinstance(frame_or_body, Frame):
        return (f"{frame_or_body.ftype.name} seq={frame_or_body.sequence} "
                f"flags=0x{frame_or_body.flags:x} {frame_or_body.body!r}")
    return repr(frame_or_body)


# ---------------------------------------------------------------------------
# Ring geometry (CP-side contract, A6700_CP_AP_LINK 2)
# ---------------------------------------------------------------------------

#: [O] Page base per side.  CP: ``0x03F80000 + idx<<17`` (0xBD2718/0xBD272E);
#: AP mirror: ``0x403F80000 + idx<<17`` ((0x201FC + idx) << 17, E9215 3.3).
RING_PAGE_BASE = {Side.CP: 0x03F80000, Side.AP: 0x403F80000}

#: [O] Four 128 KiB pages: 0x03F80000..0x03FFFFFF on the CP.
RING_PAGE_SIZE = 0x20000
RING_CH_STEP = 0x40000          # one channel step = 2 pages = 2 << 17
RING_MODE_STEP = 0x20000

#: [A->O] 62 slots: the send loop stops at 61 outstanding
#: (``cmp r0,#0x3d; blo`` at 0x560482, A6700_CP_AP_LINK 2.2).
RING_SLOT_COUNT = 62
RING_SLOT_SIZE = 32

#: [O] Window-relative word offsets (identical for the LOW and HIGH windows;
#: the window itself starts at page + 0x2000 for HIGH).
RING_HEAD_OFFSET = 0x0000       # consumer index (page owner)
RING_TAIL_OFFSET = 0x0004       # producer index (peer)
RING_SLOT_BASE_OFFSET = 0x0020  # slot 0
RING_CONST_OFFSET = 0x1CE0      # constant 1 (the DMA source word)
RING_INDEX_OFFSET = 0x1CE4      # receive index (HIGH) / send index (LOW)
RING_FLAG_OFFSET = 0x1CE8       # flag written by the peer, 1 = data available

def ring_index(ch: int, mode: int) -> int:
    """Page index ``2*ch + mode`` (0..3)."""
    if ch not in (0, 1):
        raise ValueError(f"ch must be 0 or 1, got {ch}")
    if mode not in (0, 1):
        raise ValueError(f"mode must be 0 or 1, got {mode}")
    return 2 * ch + mode


def ring_of_index(index: int) -> Tuple[int, int]:
    """Inverse of :func:`ring_index`."""
    if not 0 <= index <= 3:
        raise ValueError(f"ring index must be 0..3, got {index}")
    return index >> 1, index & 1


def ring_page(side: Side, ch: int, mode: int) -> int:
    """Physical address of a 128 KiB ring page."""
    side = _check_enum(side, Side, "side")
    return RING_PAGE_BASE[side] + (ring_index(ch, mode) << 17)


def ring_window_base(side: Side, ch: int, mode: int, window: Window) -> int:
    """Physical address of the LOW or HIGH window inside a page."""
    window = _check_enum(window, Window, "window")
    return ring_page(side, ch, mode) + window.base_offset


def ring_slot_offset(index: int) -> int:
    """Window-relative offset of slot ``index`` (0..61).

    [O] ``slot(i) = W + 0x20*((((i+1)&7)-1) + ((i+1)>>3)*32 + 1)`` verified in
    the CP send path 0x560344..0x560360, the CP ack path 0x55FB44..0x55FB58 and
    the AP ``queue_get_direct`` (E9214 3.5).  Slot 0 is at +0x20, slot 7 at
    +0x400, slot 61 at +0x1CC0, and slot 61 ends exactly at the const word.
    """
    if not 0 <= index < RING_SLOT_COUNT:
        raise ValueError(f"slot index must be 0..{RING_SLOT_COUNT - 1}, got {index}")
    n = index + 1
    return RING_SLOT_BASE_OFFSET * (((n & 7) - 1) + ((n >> 3) * 32) + 1)


def ring_offsets() -> Tuple[int, ...]:
    """All 62 slot offsets, in slot order."""
    return tuple(ring_slot_offset(i) for i in range(RING_SLOT_COUNT))


_SLOT_INDEX_BY_OFFSET = {offset: i for i, offset in enumerate(ring_offsets())}


def ring_slot_index(offset: int) -> Optional[int]:
    """Slot index whose window-relative offset is ``offset``, else ``None``.

    A transport that observes a 32-byte DMA into a window can map the write
    back to a slot without re-deriving the arithmetic.
    """
    return _SLOT_INDEX_BY_OFFSET.get(offset)


@dataclasses.dataclass(frozen=True)
class RingWindow:
    """Addressable identity of one window: page side, channel, mode, LOW/HIGH."""

    side: Side
    ch: int
    mode: int
    window: Window

    def __post_init__(self):
        object.__setattr__(self, "side", _check_enum(self.side, Side, "ring.side"))
        object.__setattr__(self, "window", _check_enum(self.window, Window, "ring.window"))
        if self.ch not in (0, 1):
            raise ValueError(f"ring.ch must be 0 or 1, got {self.ch}")
        if self.mode not in (0, 1):
            raise ValueError(f"ring.mode must be 0 or 1, got {self.mode}")

    @property
    def page(self) -> int:
        return ring_page(self.side, self.ch, self.mode)

    @property
    def page_index(self) -> int:
        return ring_index(self.ch, self.mode)

    @property
    def base(self) -> int:
        return ring_window_base(self.side, self.ch, self.mode, self.window)

    @property
    def head_address(self) -> int:
        """Consumer index word (page owner writes it)."""
        return self.base + RING_HEAD_OFFSET

    @property
    def tail_address(self) -> int:
        """Producer index word (the peer writes it)."""
        return self.base + RING_TAIL_OFFSET

    @property
    def const_address(self) -> int:
        return self.base + RING_CONST_OFFSET

    @property
    def index_address(self) -> int:
        return self.base + RING_INDEX_OFFSET

    @property
    def flag_address(self) -> int:
        return self.base + RING_FLAG_OFFSET

    def slot_address(self, index: int) -> int:
        return self.base + ring_slot_offset(index)

    @property
    def key(self) -> Tuple[int, int, int, int]:
        return int(self.side), self.ch, self.mode, int(self.window)


#: [O] Who produces and who consumes each descriptor ring (A6700_CP_AP_LINK
#: 5.4).  The CP page HIGH window carries AP requests; the AP page LOW window
#: carries CP acks; the AP page HIGH window carries CP messages.  The CP page
#: LOW window is CP-owned scratch (const/send index + an AP-written flag), not
#: a descriptor ring, so it has no entry here.
_RING_ROLES: Dict[Tuple[Side, Window], Tuple[Role, Role]] = {
    (Side.CP, Window.HIGH): (Role.AP, Role.CP),
    (Side.AP, Window.LOW): (Role.CP, Role.AP),
    (Side.AP, Window.HIGH): (Role.CP, Role.AP),
}


def ring_roles(side: Side, window: Window) -> Optional[Tuple[Role, Role]]:
    """``(producer, consumer)`` for a descriptor ring, or ``None`` if the
    window is not a descriptor ring (the CP LOW scratch window)."""
    return _RING_ROLES.get((_check_enum(side, Side, "side"), _check_enum(window, Window, "window")))


def ring_producer(side: Side, window: Window) -> Optional[Role]:
    roles = ring_roles(side, window)
    return None if roles is None else roles[0]


def ring_consumer(side: Side, window: Window) -> Optional[Role]:
    roles = ring_roles(side, window)
    return None if roles is None else roles[1]


@dataclasses.dataclass
class RingState:
    """Local model of one descriptor ring: indices plus the pending slots."""

    window: RingWindow
    head: int = 0          # consumer index, 0..61, mod 62
    tail: int = 0          # producer index, 0..61, mod 62
    slots: Dict[int, RingDescriptor] = dataclasses.field(default_factory=dict)

    def pending(self) -> int:
        return (self.tail - self.head) % RING_SLOT_COUNT

    def is_full(self) -> bool:
        return (self.tail + 1) % RING_SLOT_COUNT == self.head

    def is_empty(self) -> bool:
        return self.head == self.tail


# ---------------------------------------------------------------------------
# Doorbell and interrupt maps
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class DoorbellLine:
    """[O] The decoded doorbell identity for one channel.

    ``gpio_port``/``gpio_bit`` are the CP-written ring-back latch (P18.3 ch 0,
    P18.2 ch 1, toggled, table 0xE7CC98 / 0xBD2380); ``intid`` is the CP GIC
    line an AP doorbell raises (290 ch 0, 289 ch 1, both edge, core 0, entries
    109/110 of the table at 0xE8B664).  Nothing here asserts that the GPIO pin
    and the INTID are the same wire: that link is [U].
    """

    ch: int
    gpio_port: int
    gpio_bit: int
    intid: int

    @property
    def gpio_name(self) -> str:
        return f"P{self.gpio_port}.{self.gpio_bit}"


DOORBELLS = {
    0: DoorbellLine(ch=0, gpio_port=18, gpio_bit=3, intid=290),
    1: DoorbellLine(ch=1, gpio_port=18, gpio_bit=2, intid=289),
}


def doorbell_line(ch: int) -> DoorbellLine:
    try:
        return DOORBELLS[ch]
    except KeyError:
        raise ValueError(f"doorbell channel must be 0 or 1, got {ch!r}") from None


#: [O] PCIe DMAC register base from the CP config struct (0x11A742C).
DMAC_BASE = 0xF6780000
#: [O] DMAC completion interrupt: INTID 403, level, core 0 (handler 0x560D10).
DMAC_INTID = 403


@dataclasses.dataclass(frozen=True)
class DmacIrq:
    """[O] Which DMAC status/clear registers a completion touches.

    Bank A (write / local -> link) reports in ``+0x4C`` and clears through
    ``+0x58``; bank B (pull from the peer) reports in ``+0xA0`` and clears
    through ``+0xAC``.  Both are write-1-to-clear: the clear value is never
    stored (A6700_CP_AP_LINK 1.2).
    """

    bank: str
    status_offset: int
    clear_offset: int
    intid: int = DMAC_INTID
    level: bool = True

    @property
    def status_address(self) -> int:
        return DMAC_BASE + self.status_offset

    @property
    def clear_address(self) -> int:
        return DMAC_BASE + self.clear_offset


_DMAC_BANKS = {
    "A": DmacIrq(bank="A", status_offset=0x4C, clear_offset=0x58),
    "B": DmacIrq(bank="B", status_offset=0xA0, clear_offset=0xAC),
}


def dmac_irq(bank: str) -> DmacIrq:
    try:
        return _DMAC_BANKS[bank]
    except KeyError:
        raise ValueError(f"DMAC bank must be 'A' or 'B', got {bank!r}") from None

#: [O] ``snd_init_done``: the byte the CP's send threads gate on, set only by
#: an INTID 290 edge or a ``P17.2 == 1`` sample at pcie-if init (0x560654).
SND_INIT_DONE = 0x019CA570


# ---------------------------------------------------------------------------
# Stream plumbing
# ---------------------------------------------------------------------------


class FrameIO:
    """Read and write whole frames on a byte stream.

    Accepts a socket (``recv``/``sendall``) or a binary file-like object
    (``read``/``write``).  Every read is exact; a short read is an error, never
    a zero-padded frame.
    """

    def __init__(self, read_fn: Callable[[int], bytes], write_fn: Callable[[bytes], object],
                 stream=None, name: str = "stream"):
        self._read_fn = read_fn
        self._write_fn = write_fn
        self._stream = stream
        self.name = name
        self.closed = False

    @classmethod
    def from_socket(cls, sock, name: Optional[str] = None) -> "FrameIO":
        return cls(sock.recv, sock.sendall, sock, name or "socket")

    @classmethod
    def from_file(cls, fobj, name: Optional[str] = None) -> "FrameIO":
        return cls(fobj.read, fobj.write, fobj, name or "file")

    def read_exact(self, size: int) -> bytes:
        chunks = []
        received = 0
        while received < size:
            chunk = self._read_fn(size - received)
            if not chunk:
                if received == 0:
                    raise StreamClosed(f"{self.name}: closed at a frame boundary")
                raise ShortRead(size, received)
            chunks.append(chunk)
            received += len(chunk)
        return b"".join(chunks)

    def write_all(self, data: bytes) -> None:
        if self.closed:
            raise LinkError(f"{self.name}: stream is closed")
        view = memoryview(data)
        while view:
            written = self._write_fn(bytes(view))
            if written is None:            # sendall() writes everything
                written = len(view)
            if written <= 0:
                raise LinkError(f"{self.name}: stream accepted {written} bytes")
            view = view[written:]

    def read_frame(self, max_payload: int = MAX_PAYLOAD) -> Frame:
        try:
            header = self.read_exact(HEADER_SIZE)
        except ShortRead as exc:
            raise FrameError(NackReason.BAD_HEADER, str(exc)) from None
        (magic, version, _ftype, _flags, _header_len, sequence,
         payload_len) = _HEADER.unpack(header)
        # Refuse a distrustful stream before reading its payload; decode_frame
        # below repeats and completes the checks for callers that hold bytes.
        if magic != MAGIC:
            raise FrameError(NackReason.BAD_MAGIC, f"magic 0x{magic:04x} is not 0x{MAGIC:04x}")
        if version != VERSION:
            raise FrameError(NackReason.BAD_VERSION,
                             f"protocol version {version} is not {VERSION}", sequence)
        if payload_len > max_payload:
            raise FrameError(NackReason.BAD_LENGTH,
                             f"payload_len {payload_len} exceeds the accepted {max_payload}",
                             sequence)
        try:
            payload = self.read_exact(payload_len)
        except ShortRead as exc:
            raise FrameError(NackReason.BAD_LENGTH, str(exc), sequence) from None
        return decode_frame(header, payload)

    def write_frame(self, frame: Frame) -> None:
        self.write_all(frame.encode())

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        close = getattr(self._stream, "close", None)
        if close is not None:
            close()


def as_frame_io(stream, name: Optional[str] = None) -> FrameIO:
    """Wrap a socket or binary file-like object in a :class:`FrameIO`."""
    if isinstance(stream, FrameIO):
        return stream
    if hasattr(stream, "recv") and hasattr(stream, "sendall"):
        return FrameIO.from_socket(stream, name)
    if hasattr(stream, "read") and hasattr(stream, "write"):
        return FrameIO.from_file(stream, name)
    raise TypeError(f"cannot use {type(stream).__name__} as a link stream "
                    "(needs recv/sendall or read/write)")


# ---------------------------------------------------------------------------
# Peer
# ---------------------------------------------------------------------------


class PeerState(enum.Enum):
    CONNECTING = "connecting"
    OPEN = "open"
    CLOSED = "closed"


class Peer:
    """One side of the link: the state machine, sequence checks and ring model.

    For a first loopback instantiate one peer per end of a ``socket.socketpair``
    and drive them in order (``send_hello`` on both, then ``recv_hello``).  The
    same class is the reference behaviour a C endpoint must reproduce; it does
    not read guest memory, so a frame it accepts is a frame the endpoint must
    apply to the guest page named by the frame's ``side``/``ch``/``mode``.
    """

    def __init__(self, stream, role: Role, name: Optional[str] = None,
                 max_payload: int = MAX_PAYLOAD):
        self.role = _check_enum(role, Role, "role")
        if not MIN_PAYLOAD <= max_payload <= MAX_PAYLOAD:
            raise ValueError(f"max_payload must be {MIN_PAYLOAD}..{MAX_PAYLOAD}, got {max_payload}")
        self.max_payload = max_payload
        self.name = name or self.role.name.lower()
        self._io = as_frame_io(stream, self.name)
        self.state = PeerState.CONNECTING
        self.remote_role: Optional[Role] = None
        self.remote_max_payload: Optional[int] = None
        self.last_frame: Optional[Frame] = None
        self.last_sent: Optional[Frame] = None
        self.last_ack: Optional[Ack] = None
        self.last_nack: Optional[Nack] = None
        self._send_next = 0
        self._recv_next = 0
        self._hello_sent = False
        self._hello_received = False
        self._rings: Dict[RingWindow, RingState] = {}
        self._door_level: Dict[int, Optional[int]] = {0: None, 1: None}

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> "Peer":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        if self.state is PeerState.CLOSED:
            return
        self.state = PeerState.CLOSED
        self._io.close()

    def _fail(self, reason: NackReason, detail: str, refused: Optional[int] = None) -> None:
        """Best-effort NACK, then close; the caller re-raises the refusal."""
        if self.state is not PeerState.CLOSED:
            try:
                self.send_nack(NO_SEQUENCE if refused is None else refused, reason)
            except (LinkError, OSError):
                pass
        self.close()

    # -- sequence bookkeeping ---------------------------------------------

    @property
    def next_send_sequence(self) -> int:
        return self._send_next

    @property
    def next_recv_sequence(self) -> int:
        return self._recv_next

    # -- handshake ---------------------------------------------------------

    def send_hello(self, max_payload: Optional[int] = None) -> int:
        """Send our HELLO (sequence 0 on a fresh stream)."""
        if self._hello_sent:
            raise HandshakeError(f"{self.name}: HELLO already sent")
        body = Hello(self.role, self.max_payload if max_payload is None else max_payload)
        sequence = self._send(body)
        self._hello_sent = True
        if self._hello_received:
            self.state = PeerState.OPEN
        return sequence

    def recv_hello(self) -> Hello:
        """Receive the peer's HELLO and open the link.

        Refused when the peer sends anything else first, repeats HELLO, claims
        the same role, or advertises a payload bound outside
        ``MIN_PAYLOAD..MAX_PAYLOAD``.
        """
        body = self.recv()
        if not isinstance(body, Hello):        # recv() already enforces this
            raise HandshakeError(f"{self.name}: expected HELLO, got {body.frame_type.name}")
        return body

    def handshake(self) -> Hello:
        """Send our HELLO, then wait for the peer's."""
        self.send_hello()
        return self.recv_hello()

    # -- pair snapshots (E9413) -------------------------------------------

    def export_state(self) -> dict:
        """Sequence and handshake state of an OPEN peer, for a co-sim pair snapshot.

        Refused for a peer that is not open or that holds ring-model state (the bridge peers
        never do: they relay WRITE frames, they do not publish ring entries).
        """
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: only an open peer can be exported (state {self.state.value})")
        if any(state.slots or state.head or state.tail for state in self._rings.values()):
            raise LinkError(f"{self.name}: ring-model state is not part of a pair snapshot")
        return {
            "role": self.role.name,
            "max_payload": self.max_payload,
            "remote_role": self.remote_role.name if self.remote_role is not None else None,
            "remote_max_payload": self.remote_max_payload,
            "send_next": self._send_next,
            "recv_next": self._recv_next,
            "door_level": {str(ch): level for ch, level in sorted(self._door_level.items())},
        }

    def restore_state(self, state: dict) -> None:
        """Open a fresh peer on a reconnected stream with an exported state (no HELLO).

        The other end is a machine loaded from the same pair snapshot; its endpoint kept the
        matching sequence numbers.  Refused unless this peer is fresh and the roles match.
        """
        if self.state is not PeerState.CONNECTING or self._send_next or self._recv_next:
            raise LinkError(f"{self.name}: restore needs a fresh peer")
        if state.get("role") != self.role.name:
            raise LinkError(f"{self.name}: snapshot role {state.get('role')!r} is not {self.role.name}")
        remote = state.get("remote_role")
        self.remote_role = Role[remote] if remote is not None else None
        self.remote_max_payload = state.get("remote_max_payload")
        self._send_next = _check_uint(int(state["send_next"]), 32, "send_next")
        self._recv_next = _check_uint(int(state["recv_next"]), 32, "recv_next")
        self._door_level = {int(ch): level for ch, level in (state.get("door_level") or {}).items()}
        for ch in (0, 1):
            self._door_level.setdefault(ch, None)
        self._hello_sent = self._hello_received = True
        self.state = PeerState.OPEN

    # -- sends -------------------------------------------------------------

    def _send(self, body: Body, flags: int = 0) -> int:
        if self.state is PeerState.CLOSED:
            raise LinkError(f"{self.name}: peer is closed")
        frame = Frame(body=body, sequence=self._send_next, flags=flags)
        data = frame.encode()
        self._io.write_all(data)
        self._send_next += 1
        self.last_sent = frame
        return frame.sequence

    def send_ack(self, sequence: int) -> int:
        return self._send(Ack(sequence))

    def send_nack(self, sequence: int, reason: NackReason) -> int:
        return self._send(Nack(sequence, int(reason)))

    def send_error(self, code: int, message: str) -> int:
        return self._send(ErrorReport(code, message.encode("ascii")))

    def publish(self, side: Side, ch: int, mode: int, window: Window,
                descriptor: RingDescriptor, flags: int = 0) -> int:
        """Publish one descriptor at our producer tail and send the frame."""
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: publish before the link is open")
        if not isinstance(descriptor, RingDescriptor):
            raise TypeError("publish() takes a RingDescriptor")
        roles = ring_roles(side, window)
        if roles is None:
            raise RingStateError(f"{self.name}: ({side.name}, {window.name}) is not a descriptor ring")
        if self.role != roles[0]:
            raise RingStateError(
                f"{self.name}: {self.role.name} is not the producer of "
                f"({side.name}, {window.name})")
        state = self.ring_state(side, ch, mode, window)
        if state.is_full():
            raise RingStateError(f"{self.name}: ring ({side.name}, {window.name}) "
                                 f"ch {ch} mode {mode} is full at 61 outstanding")
        body = RingPublish(side, ch, mode, window, state.tail, descriptor)
        sequence = self._send(body, flags=flags)
        self._commit_publish(state, body.index, descriptor)
        return sequence

    def consume(self, side: Side, ch: int, mode: int, window: Window,
                index: int) -> RingDescriptor:
        """Consume the entry at our consumer head and send RING_CONSUME."""
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: consume before the link is open")
        roles = ring_roles(side, window)
        if roles is None:
            raise RingStateError(f"{self.name}: ({side.name}, {window.name}) is not a descriptor ring")
        if self.role != roles[1]:
            raise RingStateError(
                f"{self.name}: {self.role.name} is not the consumer of "
                f"({side.name}, {window.name})")
        state = self.ring_state(side, ch, mode, window)
        if state.head != index:
            raise RingStateError(f"{self.name}: consume index {index} is not the head "
                                 f"{state.head} of ({side.name}, {window.name}) "
                                 f"ch {ch} mode {mode}")
        descriptor = state.slots.get(index)
        if descriptor is None:
            raise RingStateError(f"{self.name}: slot {index} of ({side.name}, {window.name}) "
                                 f"ch {ch} mode {mode} holds no published entry")
        self._send(RingConsume(side, ch, mode, window, index))
        self._commit_consume(state, index)
        return descriptor

    def doorbell(self, ch: int, kind: DoorbellKind = DoorbellKind.EDGE,
                 level: int = 1) -> int:
        """Send one doorbell event on channel ``ch``."""
        doorbell_line(ch)                      # fail closed on an unknown channel
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: doorbell before the link is open")
        body = Doorbell(ch, kind, level)
        self._door_level[ch] = level
        return self._send(body)

    def doorbell_level(self, ch: int) -> Optional[int]:
        """Last level sent or received on ``ch`` (``None`` before any event).

        The CP ring-back is a toggle, so the level alone cannot say how many
        events happened; it is exposed so a model can drive the latch state and
        compare it with the guest's own read of P18.3/P18.2.
        """
        doorbell_line(ch)
        return self._door_level[ch]

    def irq(self, intid: int, kind: IrqKind = IrqKind.EDGE_RAISE, ch: int = 0xFF) -> int:
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: irq before the link is open")
        return self._send(Irq(intid, kind, ch))

    def write(self, space: Space, parts, flags: int = 0) -> int:
        """Send one ``WRITE`` frame: all parts, one space, in order, atomically.

        The parts are the caller's; the ring contract's bank-A publish is
        ``[slot 32 B, tail 4 B, flag 4 B]`` with ``Space.CP_RING``
        (docs/evidence/9242-a6700-link-protocol.md 3.9).
        """
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: write before the link is open")
        return self._send(Write(space, tuple(parts)), flags=flags)

    def read_req(self, request_id: int, space: Space, pa: int, length: int) -> int:
        """Ask the peer for ``length`` bytes; the answer is a later READ_RESP."""
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: read_req before the link is open")
        return self._send(ReadReq(request_id, space, pa, length))

    def read_resp(self, request_id: int, data: bytes, status: int = 0) -> int:
        """Answer a ``READ_REQ``; ``status != 0`` reports the pull as failed."""
        if self.state is not PeerState.OPEN:
            raise LinkError(f"{self.name}: read_resp before the link is open")
        return self._send(ReadResp(request_id, status, data))

    # -- ring model --------------------------------------------------------

    def ring_state(self, side: Side, ch: int, mode: int, window: Window) -> RingState:
        window_ref = RingWindow(side, ch, mode, window)
        state = self._rings.get(window_ref)
        if state is None:
            state = RingState(window_ref)
            self._rings[window_ref] = state
        return state

    @staticmethod
    def _commit_publish(state: RingState, index: int, descriptor: RingDescriptor) -> None:
        if index != state.tail:
            raise RingStateError(f"publish index {index} is not the tail {state.tail}")
        state.slots[index] = descriptor
        state.tail = (index + 1) % RING_SLOT_COUNT

    @staticmethod
    def _commit_consume(state: RingState, index: int) -> None:
        if index != state.head:
            raise RingStateError(f"consume index {index} is not the head {state.head}")
        state.slots.pop(index, None)
        state.head = (index + 1) % RING_SLOT_COUNT

    def _apply_publish(self, body: RingPublish) -> None:
        roles = ring_roles(body.side, body.window)
        if roles is None:
            raise RingStateError(f"{self.name}: ({body.side.name}, {body.window.name}) "
                                 "is not a descriptor ring")
        if roles[0] != self.remote_role:
            raise RingStateError(f"{self.name}: peer role {self.remote_role} is not the producer "
                                 f"of ({body.side.name}, {body.window.name})")
        state = self.ring_state(body.side, body.ch, body.mode, body.window)
        if state.is_full():
            raise RingStateError(f"{self.name}: peer published into a full ring "
                                 f"({body.side.name}, {body.window.name})")
        if body.index != state.tail:
            raise RingStateError(f"{self.name}: peer published at index {body.index}, "
                                 f"local tail is {state.tail}")
        self._commit_publish(state, body.index, body.descriptor)

    def _apply_consume(self, body: RingConsume) -> None:
        roles = ring_roles(body.side, body.window)
        if roles is None:
            raise RingStateError(f"{self.name}: ({body.side.name}, {body.window.name}) "
                                 "is not a descriptor ring")
        if roles[1] != self.remote_role:
            raise RingStateError(f"{self.name}: peer role {self.remote_role} is not the consumer "
                                 f"of ({body.side.name}, {body.window.name})")
        state = self.ring_state(body.side, body.ch, body.mode, body.window)
        if body.index != state.head:
            raise RingStateError(f"{self.name}: peer consumed index {body.index}, "
                                 f"local head is {state.head}")
        self._commit_consume(state, body.index)

    def pending(self, side: Side, ch: int, mode: int, window: Window) -> Tuple[RingDescriptor, ...]:
        state = self.ring_state(side, ch, mode, window)
        return tuple(state.slots[i] for i in sorted(state.slots))

    # -- receive -----------------------------------------------------------

    def recv(self) -> Body:
        """Read, validate and apply one frame; return its body.

        Raises :class:`StreamClosed` on a clean EOF, :class:`FrameError` for a
        malformed frame, :class:`SequenceError` for an out-of-order or
        pre-HELLO frame, :class:`HandshakeError` for a bad HELLO,
        :class:`NackReceived`/:class:`RemoteError` for the peer's refusals and
        :class:`RingStateError` for a ring frame that contradicts the model.
        Every refusal NACKs (best effort) and closes the link.
        """
        if self.state is PeerState.CLOSED:
            raise LinkError(f"{self.name}: peer is closed")
        try:
            frame = self._io.read_frame(self.max_payload)
        except StreamClosed:
            self.state = PeerState.CLOSED
            raise
        except FrameError as exc:
            self._fail(exc.reason, exc.detail, exc.sequence)
            raise

        if frame.sequence != self._recv_next:
            error = SequenceError(
                f"{self.name}: expected sequence {self._recv_next}, got {frame.sequence}")
            self._fail(NackReason.SEQUENCE, str(error), frame.sequence)
            raise error

        body = frame.body
        if not self._hello_received:
            if not isinstance(body, Hello):
                error = HandshakeError(
                    f"{self.name}: first frame is {body.frame_type.name}, not HELLO")
                self._fail(NackReason.HANDSHAKE, str(error), frame.sequence)
                raise error
            if body.role == self.role:
                error = HandshakeError(f"{self.name}: peer claims the same role {body.role.name}")
                self._fail(NackReason.HANDSHAKE, str(error), frame.sequence)
                raise error
            self._hello_received = True
            self.remote_role = body.role
            self.remote_max_payload = body.max_payload
        elif isinstance(body, Hello):
            error = HandshakeError(f"{self.name}: repeated HELLO at sequence {frame.sequence}")
            self._fail(NackReason.HANDSHAKE, str(error), frame.sequence)
            raise error

        self._recv_next += 1
        self.last_frame = frame

        if isinstance(body, Hello):
            if self._hello_sent:
                self.state = PeerState.OPEN
            return body
        if isinstance(body, Ack):
            if body.sequence >= self._send_next:
                error = LinkError(f"{self.name}: ACK for unsent sequence {body.sequence}")
                self._fail(NackReason.BAD_BODY, str(error), frame.sequence)
                raise error
            self.last_ack = body
            return body
        if isinstance(body, Nack):
            self.last_nack = body
            self.close()
            raise NackReceived(body.sequence, body.reason)
        if isinstance(body, ErrorReport):
            message = body.message.decode("ascii", "replace")
            self.close()
            raise RemoteError(body.code, message)
        try:
            if isinstance(body, RingPublish):
                self._apply_publish(body)
            elif isinstance(body, RingConsume):
                self._apply_consume(body)
            elif isinstance(body, Doorbell):
                self._door_level[body.ch] = body.level
        except RingStateError as exc:
            self._fail(NackReason.RING_STATE, str(exc), frame.sequence)
            raise
        return body
