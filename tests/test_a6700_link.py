"""Tests for the A6700 AP<->CP link protocol (tools.research.a6700_link).

Offline only: no QEMU, no camera, no /dev/mem.  Every socket is a local
``socket.socketpair()`` closed by the test that created it.
"""

import io
import socket
import struct
import unittest

from tools.research import a6700_link as link

HEADER = struct.Struct("<HBBHHII")

# The first AP bank-A publish of run-cp-link-5 (docs/evidence/9241-a6700-cp-link-ap.md 5.5):
# 112 bytes = header + 96-byte WRITE body with slot 0x3f82020/32, tail
# 0x3f82004/4 and flag 0x3f83ce8/4.  Decoded here so a C-side drift from the
# documented bytes fails in this suite too.
GOLDEN_WRITE = bytes.fromhex(
    "414c013000001000010000006000000000030000000000002020f80300000000"
    "20000000000000000420f803000000000400000000000000e83cf80300000000"
    "0400000000000000c0f81f080400000060000000fc08a292a5a5a5a501000000"
    "00000000000000000100000001000000"
)


def _frame_bytes(body, sequence, flags=0, *, magic=link.MAGIC, version=link.VERSION,
                 ftype=None, header_len=link.HEADER_SIZE, payload=None):
    """Build raw frame bytes, with optional header/body corruption."""
    if payload is None:
        payload = link.Frame(body=body, sequence=sequence, flags=flags).body.to_bytes()
    ftype = int(body.frame_type) if ftype is None else ftype
    header = HEADER.pack(magic, version, ftype, flags, header_len, sequence, len(payload))
    return header + payload


def _socketpair(case):
    left, right = socket.socketpair()
    case.addCleanup(left.close)
    case.addCleanup(right.close)
    return left, right


def _open_pair(case):
    """Two peers with a completed handshake, AP on the left."""
    left, right = _socketpair(case)
    ap = link.Peer(left, link.Role.AP)
    cp = link.Peer(right, link.Role.CP)
    ap.send_hello()
    cp.send_hello()
    ap.recv_hello()
    cp.recv_hello()
    case.assertIs(ap.state, link.PeerState.OPEN)
    case.assertIs(cp.state, link.PeerState.OPEN)
    return ap, cp


def _open_against_raw(case, role=link.Role.AP, max_payload=64):
    """One opened peer plus the raw socket at the other end (for injected frames)."""
    left, right = _socketpair(case)
    peer = link.Peer(right, role)
    left.sendall(_frame_bytes(link.Hello(role.peer_role, max_payload), 0))
    peer.send_hello()
    peer.recv_hello()
    case.assertIs(peer.state, link.PeerState.OPEN)
    return peer, left


def _descriptor(**overrides):
    fields = dict(payload_pa=0x40000000, length=8, dst_qid=0x912503D0,
                  src_qid=0x828061CD, status=1, waiter=0)
    fields.update(overrides)
    return link.RingDescriptor(**fields)


class FrameCodecTests(unittest.TestCase):
    def test_header_is_fixed_little_endian(self):
        data = link.encode_frame(link.Hello(link.Role.AP, link.MAX_PAYLOAD), 0)
        self.assertEqual(data[:2], b"AL")
        self.assertEqual(len(data), link.HEADER_SIZE + 8)
        magic, version, ftype, flags, header_len, sequence, payload_len = HEADER.unpack(
            data[:link.HEADER_SIZE])
        self.assertEqual((magic, version, ftype, flags, header_len, sequence, payload_len),
                         (link.MAGIC, 1, int(link.FrameType.HELLO), 0, 16, 0, 8))
        self.assertEqual(data[16:], struct.pack("<II", int(link.Role.AP), link.MAX_PAYLOAD))

    def test_round_trip_every_type(self):
        bodies = [
            link.Hello(link.Role.CP, 512),
            link.Ack(7),
            link.Nack(link.NO_SEQUENCE, link.NackReason.SEQUENCE),
            link.ErrorReport(3, b"ring refused"),
            link.RingPublish(link.Side.CP, 1, 0, link.Window.HIGH, 61, _descriptor()),
            link.RingConsume(link.Side.AP, 0, 1, link.Window.LOW, 0),
            link.Doorbell(1, link.DoorbellKind.EDGE, 0),
            link.Irq(link.DMAC_INTID, link.IrqKind.LEVEL_RAISE, ch=0),
        ]
        for sequence, body in enumerate(bodies):
            with self.subTest(body=body):
                data = link.encode_frame(body, sequence, flags=link.FLAG_ACK_REQUIRED)
                frame = link.FrameIO.from_file(io.BytesIO(data)).read_frame()
                self.assertEqual(frame.body, body)
                self.assertEqual(frame.sequence, sequence)
                self.assertEqual(frame.flags, link.FLAG_ACK_REQUIRED)
                self.assertEqual(frame.ftype, body.frame_type)

    def test_unknown_type_fails_closed(self):
        data = _frame_bytes(link.Ack(0), 0, ftype=0x7F)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.UNKNOWN_TYPE)

    def test_bad_magic_fails_closed(self):
        data = _frame_bytes(link.Ack(0), 0, magic=0x4242)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_MAGIC)

    def test_bad_version_fails_closed(self):
        data = _frame_bytes(link.Ack(0), 4, version=link.VERSION + 1)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_VERSION)
        self.assertEqual(ctx.exception.sequence, 4)

    def test_bad_header_len_fails_closed(self):
        data = _frame_bytes(link.Ack(0), 0, header_len=12)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_HEADER)

    def test_unknown_flag_bits_fail_closed(self):
        data = _frame_bytes(link.Ack(0), 0, flags=0x8000)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_HEADER)

    def test_oversize_payload_is_refused_before_reading(self):
        header = HEADER.pack(link.MAGIC, link.VERSION, int(link.FrameType.RING_PUBLISH),
                             0, link.HEADER_SIZE, 0, link.MAX_PAYLOAD + 1)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(header)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)

    def test_short_header_is_refused(self):
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(b"AL\x01")).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_HEADER)

    def test_short_payload_is_refused_not_zero_padded(self):
        data = _frame_bytes(link.Hello(link.Role.AP, 64), 0)
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data[:-3])).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)

    def test_clean_close_at_frame_boundary(self):
        with self.assertRaises(link.StreamClosed):
            link.FrameIO.from_file(io.BytesIO(b"")).read_frame()

    def test_body_length_mismatch_is_refused(self):
        data = _frame_bytes(link.Hello(link.Role.AP, 64), 0,
                            payload=struct.pack("<I", int(link.Role.AP)))
        with self.assertRaises(link.FrameError) as ctx:
            link.FrameIO.from_file(io.BytesIO(data)).read_frame()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)

    def test_reserved_fields_must_be_zero(self):
        cases = (
            (link.Ack, struct.pack("<II", 0, 1)),
            (link.Nack, struct.pack("<IHH", 0, 1, 1)),
            (link.Doorbell, struct.pack("<BBBB", 0, 1, 1, 1)),
            (link.Irq, struct.pack("<BBHI", 0, 1, 1, 403)),
        )
        for body_cls, payload in cases:
            with self.subTest(body=body_cls.__name__):
                with self.assertRaises(link.FrameError) as ctx:
                    body_cls.from_bytes(payload)
                self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_hello_bounds_are_enforced(self):
        for max_payload in (0, link.MIN_PAYLOAD - 1, link.MAX_PAYLOAD + 1):
            with self.subTest(max_payload=max_payload):
                with self.assertRaises(ValueError):
                    link.Hello(link.Role.AP, max_payload)
        with self.assertRaises(link.FrameError) as ctx:
            link.Hello.from_bytes(struct.pack("<II", int(link.Role.CP), 32))
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_hello_role_must_be_known(self):
        with self.assertRaises(link.FrameError) as ctx:
            link.Hello.from_bytes(struct.pack("<II", 9, link.MAX_PAYLOAD))
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_error_body_is_bounded_and_ascii(self):
        with self.assertRaises(ValueError):
            link.ErrorReport(1, b"")
        with self.assertRaises(ValueError):
            link.ErrorReport(1, b"line\nbreak")
        with self.assertRaises(ValueError):
            link.ErrorReport(0, b"x")
        with self.assertRaises(ValueError):
            link.ErrorReport(1, b"x" * 201)
        declared = struct.pack("<HH", 1, 5) + b"abc"
        with self.assertRaises(link.FrameError) as ctx:
            link.ErrorReport.from_bytes(declared)
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)

    def test_nack_reason_zero_is_refused(self):
        with self.assertRaises(ValueError):
            link.Nack(0, 0)
        with self.assertRaises(link.FrameError) as ctx:
            link.Nack.from_bytes(struct.pack("<IHH", 0, 0, 0))
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_doorbell_and_irq_field_validation(self):
        with self.assertRaises(ValueError):
            link.Doorbell(2, link.DoorbellKind.EDGE, 1)
        with self.assertRaises(ValueError):
            link.Doorbell(0, link.DoorbellKind.EDGE, 2)
        with self.assertRaises(ValueError):
            link.Irq(0, link.IrqKind.EDGE_RAISE)
        with self.assertRaises(ValueError):
            link.Irq(403, link.IrqKind.EDGE_RAISE, ch=2)
        with self.assertRaises(link.FrameError) as ctx:
            link.Doorbell.from_bytes(struct.pack("<BBBB", 0, 0, 1, 0))
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_ring_frame_rejects_bad_geometry(self):
        for kwargs in (dict(side=link.Side.CP, ch=2, mode=0, window=link.Window.HIGH, index=0),
                       dict(side=link.Side.CP, ch=0, mode=2, window=link.Window.HIGH, index=0),
                       dict(side=link.Side.CP, ch=0, mode=0, window=link.Window.HIGH, index=62),
                       dict(side=link.Side.CP, ch=0, mode=0, window=link.Window.HIGH, index=-1)):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    link.RingConsume(**kwargs)

    def test_descriptor_round_trip_and_bounds(self):
        descriptor = _descriptor(payload_pa=(1 << 64) - 1, waiter=(1 << 64) - 1)
        self.assertEqual(link.RingDescriptor.from_bytes(descriptor.to_bytes()), descriptor)
        self.assertEqual(len(descriptor.to_bytes()), 32)
        self.assertEqual(link.RingDescriptor.from_bytes(bytes.fromhex(
            "341200000000000008000000d0032591a5a5a5a5010000000000000000000000")),
            _descriptor(payload_pa=0x1234, src_qid=0xA5A5A5A5))
        with self.assertRaises(ValueError):
            _descriptor(length=1 << 32)
        with self.assertRaises(link.FrameError) as ctx:
            link.RingDescriptor.from_bytes(b"\x00" * 31)
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)

    def test_encode_refuses_unknown_flags(self):
        with self.assertRaises(ValueError):
            link.encode_frame(link.Ack(0), 0, flags=0x0002)


class RingGeometryTests(unittest.TestCase):
    def test_page_index_mapping(self):
        self.assertEqual([link.ring_index(ch, mode) for ch in (0, 1) for mode in (0, 1)],
                         [0, 1, 2, 3])
        self.assertEqual([link.ring_of_index(i) for i in range(4)],
                         [(0, 0), (0, 1), (1, 0), (1, 1)])
        with self.assertRaises(ValueError):
            link.ring_index(2, 0)
        with self.assertRaises(ValueError):
            link.ring_of_index(4)

    def test_page_addresses_match_the_contract(self):
        cp_pages = [link.ring_page(link.Side.CP, ch, mode)
                    for ch in (0, 1) for mode in (0, 1)]
        self.assertEqual(cp_pages, [0x03F80000, 0x03FA0000, 0x03FC0000, 0x03FE0000])
        ap_pages = [link.ring_page(link.Side.AP, ch, mode)
                    for ch in (0, 1) for mode in (0, 1)]
        self.assertEqual(ap_pages, [0x403F80000, 0x403FA0000, 0x403FC0000, 0x403FE0000])
        for ch in (0, 1):
            for mode in (0, 1):
                self.assertEqual(link.ring_page(link.Side.AP, ch, mode)
                                 - link.ring_page(link.Side.CP, ch, mode),
                                 0x400000000)

    def test_slot_offsets_match_the_contract(self):
        offsets = link.ring_offsets()
        self.assertEqual(len(offsets), 62)
        self.assertEqual(len(set(offsets)), 62)
        self.assertEqual(offsets[0], 0x20)
        self.assertEqual(offsets[7], 0x400)
        self.assertEqual(offsets[61], 0x1CC0)
        self.assertEqual(max(offsets) + link.RING_SLOT_SIZE, link.RING_CONST_OFFSET)
        self.assertEqual(sorted(offsets), list(offsets))
        for index, offset in enumerate(offsets):
            self.assertEqual(link.ring_slot_index(offset), index)
        self.assertIsNone(link.ring_slot_index(link.RING_CONST_OFFSET))
        self.assertIsNone(link.ring_slot_index(0))
        with self.assertRaises(ValueError):
            link.ring_slot_offset(62)

    def test_window_addresses(self):
        high = link.RingWindow(link.Side.CP, 0, 0, link.Window.HIGH)
        self.assertEqual(high.page, 0x03F80000)
        self.assertEqual(high.base, 0x03F82000)
        self.assertEqual(high.head_address, 0x03F82000)
        self.assertEqual(high.tail_address, 0x03F82004)
        self.assertEqual(high.slot_address(0), 0x03F82020)
        self.assertEqual(high.slot_address(61), 0x03F83CC0)
        self.assertEqual(high.const_address, 0x03F83CE0)
        self.assertEqual(high.index_address, 0x03F83CE4)
        self.assertEqual(high.flag_address, 0x03F83CE8)

        low = link.RingWindow(link.Side.CP, 1, 1, link.Window.LOW)
        self.assertEqual(low.page, 0x03FE0000)
        self.assertEqual(low.base, 0x03FE0000)
        self.assertEqual(low.head_address, 0x03FE0000)
        self.assertEqual(low.tail_address, 0x03FE0004)
        self.assertEqual(low.slot_address(0), 0x03FE0020)
        self.assertEqual(low.flag_address, 0x03FE1CE8)

        ap = link.RingWindow(link.Side.AP, 1, 1, link.Window.HIGH)
        self.assertEqual(ap.base, 0x403FE2000)
        self.assertEqual(ap.key, (int(link.Side.AP), 1, 1, int(link.Window.HIGH)))

    def test_ring_ownership_table(self):
        self.assertEqual(link.ring_roles(link.Side.CP, link.Window.HIGH),
                         (link.Role.AP, link.Role.CP))
        self.assertEqual(link.ring_roles(link.Side.AP, link.Window.LOW),
                         (link.Role.CP, link.Role.AP))
        self.assertEqual(link.ring_roles(link.Side.AP, link.Window.HIGH),
                         (link.Role.CP, link.Role.AP))
        self.assertIsNone(link.ring_roles(link.Side.CP, link.Window.LOW))
        self.assertEqual(link.ring_producer(link.Side.CP, link.Window.HIGH), link.Role.AP)
        self.assertEqual(link.ring_consumer(link.Side.AP, link.Window.LOW), link.Role.AP)
        self.assertIsNone(link.ring_producer(link.Side.CP, link.Window.LOW))

    def test_ring_state_wraps_at_62(self):
        state = link.RingState(link.RingWindow(link.Side.CP, 0, 0, link.Window.HIGH))
        self.assertTrue(state.is_empty())
        state.tail = 61
        self.assertTrue(state.is_full())
        self.assertEqual(state.pending(), 61)
        state.head = 61
        self.assertEqual(state.pending(), 0)
        state.tail = 0
        state.head = 0
        self.assertFalse(state.is_full())


class MappingTests(unittest.TestCase):
    def test_doorbell_lines(self):
        ch0 = link.doorbell_line(0)
        self.assertEqual((ch0.gpio_port, ch0.gpio_bit, ch0.intid), (18, 3, 290))
        self.assertEqual(ch0.gpio_name, "P18.3")
        ch1 = link.doorbell_line(1)
        self.assertEqual((ch1.gpio_port, ch1.gpio_bit, ch1.intid), (18, 2, 289))
        self.assertEqual(ch1.gpio_name, "P18.2")
        with self.assertRaises(ValueError):
            link.doorbell_line(2)

    def test_dmac_banks(self):
        self.assertEqual(link.DMAC_BASE, 0xF6780000)
        self.assertEqual(link.DMAC_INTID, 403)
        bank_a = link.dmac_irq("A")
        self.assertEqual((bank_a.status_address, bank_a.clear_address), (0xF678004C, 0xF6780058))
        self.assertTrue(bank_a.level)
        bank_b = link.dmac_irq("B")
        self.assertEqual((bank_b.status_address, bank_b.clear_address), (0xF67800A0, 0xF67800AC))
        with self.assertRaises(ValueError):
            link.dmac_irq("C")

    def test_snd_init_done_address(self):
        self.assertEqual(link.SND_INIT_DONE, 0x019CA570)


class PeerHandshakeTests(unittest.TestCase):
    def test_handshake_opens_both_peers(self):
        ap, cp = _open_pair(self)
        self.assertEqual(ap.remote_role, link.Role.CP)
        self.assertEqual(cp.remote_role, link.Role.AP)
        self.assertEqual(ap.remote_max_payload, link.MAX_PAYLOAD)
        self.assertEqual((ap.next_send_sequence, ap.next_recv_sequence), (1, 1))
        ap.close()
        cp.close()
        self.assertIs(ap.state, link.PeerState.CLOSED)

    def test_same_role_is_nacked_on_the_wire(self):
        left, right = _socketpair(self)
        cp = link.Peer(right, link.Role.CP)
        cp.send_hello()
        left.sendall(_frame_bytes(link.Hello(link.Role.CP, 64), 0))
        with self.assertRaises(link.HandshakeError):
            cp.recv()
        self.assertIs(cp.state, link.PeerState.CLOSED)
        frames = link.FrameIO.from_socket(left)
        self.assertIsInstance(frames.read_frame().body, link.Hello)   # cp's own HELLO
        nack = frames.read_frame().body
        self.assertIsInstance(nack, link.Nack)
        self.assertEqual(nack.reason, int(link.NackReason.HANDSHAKE))
        self.assertEqual(nack.sequence, 0)

    def test_version_mismatch_is_refused(self):
        left, right = _socketpair(self)
        peer = link.Peer(right, link.Role.CP)
        left.sendall(_frame_bytes(link.Hello(link.Role.AP, 64), 0, version=99))
        with self.assertRaises(link.FrameError) as ctx:
            peer.recv()
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_VERSION)
        self.assertIs(peer.state, link.PeerState.CLOSED)

    def test_hello_payload_bounds_are_refused(self):
        for max_payload in (32, 0x2000):
            with self.subTest(max_payload=max_payload):
                left, right = _socketpair(self)
                peer = link.Peer(right, link.Role.CP)
                left.sendall(_frame_bytes(link.Ack(0), 0,
                                          payload=struct.pack("<II", int(link.Role.AP), max_payload),
                                          ftype=int(link.FrameType.HELLO)))
                with self.assertRaises(link.FrameError) as ctx:
                    peer.recv()
                self.assertIs(ctx.exception.reason, link.NackReason.BAD_BODY)

    def test_frame_before_hello_is_refused(self):
        left, right = _socketpair(self)
        peer = link.Peer(right, link.Role.CP)
        left.sendall(_frame_bytes(link.Doorbell(0, link.DoorbellKind.EDGE, 1), 0))
        with self.assertRaises(link.HandshakeError):
            peer.recv()
        self.assertIs(peer.state, link.PeerState.CLOSED)

    def test_repeated_hello_is_refused(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Hello(link.Role.CP, 64), 1))
        with self.assertRaises(link.HandshakeError):
            peer.recv()

    def test_unknown_type_is_nacked(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Ack(0), 1, ftype=0x55))
        with self.assertRaises(link.FrameError):
            peer.recv()
        self.assertIs(peer.state, link.PeerState.CLOSED)
        frames = link.FrameIO.from_socket(raw)
        self.assertIsInstance(frames.read_frame().body, link.Hello)
        nack = frames.read_frame().body
        self.assertIsInstance(nack, link.Nack)
        self.assertEqual((nack.sequence, nack.reason),
                         (1, int(link.NackReason.UNKNOWN_TYPE)))

    def test_sequence_gap_is_nacked(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Doorbell(0, link.DoorbellKind.EDGE, 1), 3))
        with self.assertRaises(link.SequenceError):
            peer.recv()
        self.assertIs(peer.state, link.PeerState.CLOSED)
        frames = link.FrameIO.from_socket(raw)
        self.assertIsInstance(frames.read_frame().body, link.Hello)   # peer's own HELLO
        nack = frames.read_frame().body
        self.assertIsInstance(nack, link.Nack)
        self.assertEqual((nack.sequence, nack.reason),
                         (3, int(link.NackReason.SEQUENCE)))

    def test_duplicate_sequence_is_refused(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Doorbell(0, link.DoorbellKind.EDGE, 1), 1))
        peer.recv()
        raw.sendall(_frame_bytes(link.Doorbell(0, link.DoorbellKind.EDGE, 0), 1))
        with self.assertRaises(link.SequenceError):
            peer.recv()

    def test_ack_for_unsent_sequence_is_refused(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Ack(5), 1))
        with self.assertRaises(link.LinkError):
            peer.recv()

    def test_nack_is_terminal(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.Nack(0, int(link.NackReason.RING_STATE)), 1))
        with self.assertRaises(link.NackReceived) as ctx:
            peer.recv()
        self.assertEqual(ctx.exception.sequence, 0)
        self.assertEqual(ctx.exception.reason, int(link.NackReason.RING_STATE))
        self.assertIs(peer.state, link.PeerState.CLOSED)

    def test_remote_error_is_terminal(self):
        peer, raw = _open_against_raw(self)
        raw.sendall(_frame_bytes(link.ErrorReport(9, b"dma refused"), 1))
        with self.assertRaises(link.RemoteError) as ctx:
            peer.recv()
        self.assertEqual((ctx.exception.code, ctx.exception.message), (9, "dma refused"))


class PeerLoopbackTests(unittest.TestCase):
    def test_publish_consume_doorbell_irq_in_order(self):
        ap, cp = _open_pair(self)
        descriptor = _descriptor()
        received = []

        published = ap.publish(link.Side.CP, 0, 0, link.Window.HIGH, descriptor,
                               flags=link.FLAG_ACK_REQUIRED)
        self.assertEqual(published, 1)
        body = cp.recv()
        received.append(("cp", body.frame_type))
        self.assertIsInstance(body, link.RingPublish)
        self.assertEqual(body.descriptor, descriptor)
        self.assertEqual((body.side, body.ch, body.mode, body.window, body.index),
                         (link.Side.CP, 0, 0, link.Window.HIGH, 0))
        self.assertEqual(cp.ring_state(link.Side.CP, 0, 0, link.Window.HIGH).pending(), 1)
        self.assertEqual(cp.pending(link.Side.CP, 0, 0, link.Window.HIGH), (descriptor,))

        acked = cp.send_ack(published)
        self.assertEqual(acked, 1)
        ack = ap.recv()
        received.append(("ap", ack.frame_type))
        self.assertIsInstance(ack, link.Ack)
        self.assertEqual(ap.last_ack.sequence, published)

        consumed = cp.consume(link.Side.CP, 0, 0, link.Window.HIGH, 0)
        self.assertEqual(consumed, descriptor)
        self.assertTrue(cp.ring_state(link.Side.CP, 0, 0, link.Window.HIGH).is_empty())
        consume_body = ap.recv()
        received.append(("ap", consume_body.frame_type))
        self.assertIsInstance(consume_body, link.RingConsume)
        self.assertEqual(consume_body.index, 0)
        self.assertTrue(ap.ring_state(link.Side.CP, 0, 0, link.Window.HIGH).is_empty())
        self.assertEqual(ap.ring_state(link.Side.CP, 0, 0, link.Window.HIGH).head, 1)

        bell_seq = ap.doorbell(0, link.DoorbellKind.EDGE, 1)
        self.assertEqual(bell_seq, 2)
        bell = cp.recv()
        received.append(("cp", bell.frame_type))
        self.assertEqual(bell, link.Doorbell(0, link.DoorbellKind.EDGE, 1))
        self.assertEqual(link.doorbell_line(bell.ch).intid, 290)

        irq_seq = cp.irq(link.DMAC_INTID, link.IrqKind.LEVEL_RAISE, ch=0)
        self.assertEqual(irq_seq, 3)
        irq = ap.recv()
        received.append(("ap", irq.frame_type))
        self.assertEqual(irq, link.Irq(403, link.IrqKind.LEVEL_RAISE, ch=0))
        self.assertIs(irq.kind, link.IrqKind.LEVEL_RAISE)

        self.assertEqual(received, [
            ("cp", link.FrameType.RING_PUBLISH),
            ("ap", link.FrameType.ACK),
            ("ap", link.FrameType.RING_CONSUME),
            ("cp", link.FrameType.DOORBELL),
            ("ap", link.FrameType.IRQ),
        ])
        self.assertEqual((ap.next_send_sequence, ap.next_recv_sequence), (3, 4))
        self.assertEqual((cp.next_send_sequence, cp.next_recv_sequence), (4, 3))
        ap.close()
        cp.close()

    def test_cp_ack_into_the_ap_page(self):
        ap, cp = _open_pair(self)
        ack_record = _descriptor(payload_pa=0, length=0, dst_qid=0, src_qid=0, status=0)
        cp.publish(link.Side.AP, 0, 0, link.Window.LOW, ack_record, flags=link.FLAG_ACK_REQUIRED)
        body = ap.recv()
        self.assertIsInstance(body, link.RingPublish)
        self.assertEqual((body.side, body.window, body.index),
                         (link.Side.AP, link.Window.LOW, 0))
        ap.send_ack(1)
        self.assertIsInstance(cp.recv(), link.Ack)
        self.assertEqual(ap.consume(link.Side.AP, 0, 0, link.Window.LOW, 0), ack_record)
        self.assertIsInstance(cp.recv(), link.RingConsume)

    def test_ring_full_is_refused_at_61(self):
        peer, raw = _open_against_raw(self)
        for _ in range(61):
            peer.publish(link.Side.CP, 0, 0, link.Window.HIGH, _descriptor())
        state = peer.ring_state(link.Side.CP, 0, 0, link.Window.HIGH)
        self.assertTrue(state.is_full())
        self.assertEqual(state.pending(), 61)
        with self.assertRaises(link.RingStateError):
            peer.publish(link.Side.CP, 0, 0, link.Window.HIGH, _descriptor())
        raw.close()

    def test_wrong_producer_role_is_refused(self):
        ap, cp = _open_pair(self)
        with self.assertRaises(link.RingStateError):
            cp.publish(link.Side.CP, 0, 0, link.Window.HIGH, _descriptor())
        with self.assertRaises(link.RingStateError):
            ap.publish(link.Side.AP, 0, 0, link.Window.LOW, _descriptor())
        ap.close()
        cp.close()

    def test_scratch_window_is_not_a_descriptor_ring(self):
        ap, cp = _open_pair(self)
        with self.assertRaises(link.RingStateError):
            ap.publish(link.Side.CP, 0, 0, link.Window.LOW, _descriptor())
        with self.assertRaises(link.RingStateError):
            ap.consume(link.Side.CP, 0, 0, link.Window.LOW, 0)
        ap.close()
        cp.close()

    def test_consume_wrong_index_and_empty_slot_are_refused(self):
        ap, cp = _open_pair(self)
        ap.publish(link.Side.CP, 0, 0, link.Window.HIGH, _descriptor())
        cp.recv()
        with self.assertRaises(link.RingStateError):
            cp.consume(link.Side.CP, 0, 0, link.Window.HIGH, 1)
        consumed = cp.consume(link.Side.CP, 0, 0, link.Window.HIGH, 0)
        self.assertEqual(consumed, _descriptor())
        with self.assertRaises(link.RingStateError):
            cp.consume(link.Side.CP, 0, 0, link.Window.HIGH, 0)
        ap.close()
        cp.close()

    def test_peer_publish_into_scratch_window_is_nacked(self):
        peer, raw = _open_against_raw(self, link.Role.CP)
        bad = link.RingPublish(link.Side.CP, 0, 0, link.Window.LOW, 0, _descriptor())
        raw.sendall(link.Frame(body=bad, sequence=1).encode())
        with self.assertRaises(link.RingStateError):
            peer.recv()
        self.assertIs(peer.state, link.PeerState.CLOSED)
        frames = link.FrameIO.from_socket(raw)
        self.assertIsInstance(frames.read_frame().body, link.Hello)
        nack = frames.read_frame().body
        self.assertIsInstance(nack, link.Nack)
        self.assertEqual(nack.reason, int(link.NackReason.RING_STATE))

    def test_doorbell_and_irq_require_open_link(self):
        left, right = _socketpair(self)
        peer = link.Peer(right, link.Role.CP)
        with self.assertRaises(link.LinkError):
            peer.doorbell(0)
        with self.assertRaises(link.LinkError):
            peer.irq(403)
        peer.close()
        left.close()

    def test_doorbell_unknown_channel_is_refused(self):
        ap, cp = _open_pair(self)
        with self.assertRaises(ValueError):
            ap.doorbell(2)
        ap.close()
        cp.close()


class ExtensionCodecTests(unittest.TestCase):
    """WRITE / READ_REQ / READ_RESP / BELL: docs/evidence/9241-a6700-cp-link-ap.md 3."""

    def test_golden_first_ap_write(self):
        # The first AP WRITE of run-cp-link-5 (docs/evidence/9241-a6700-cp-link-ap.md 5.5):
        # slot 0x3f82020 (32 B), tail 0x3f82004 (4 B), flag 0x3f83ce8 (4 B).
        frame = link.FrameIO.from_file(io.BytesIO(GOLDEN_WRITE)).read_frame()
        magic, version, ftype, flags, header_len, sequence, payload_len = HEADER.unpack(
            GOLDEN_WRITE[:16])
        self.assertEqual((magic, version, ftype, flags, header_len, sequence, payload_len),
                         (link.MAGIC, 1, 0x30, 0, 16, 1, 96))
        self.assertIs(frame.ftype, link.FrameType.WRITE)
        self.assertEqual((frame.sequence, frame.flags), (1, 0))

        body = frame.body
        self.assertIs(body.space, link.Space.CP_RING)
        self.assertEqual([(part.pa, part.length) for part in body.parts],
                         [(0x3F82020, 32), (0x3F82004, 4), (0x3F83CE8, 4)])
        window = link.RingWindow(link.Side.CP, 0, 0, link.Window.HIGH)
        self.assertEqual([part.pa for part in body.parts],
                         [window.slot_address(0), window.tail_address, window.flag_address])

        descriptor = link.RingDescriptor.from_bytes(body.parts[0].data)
        self.assertEqual(descriptor,
                         link.RingDescriptor(payload_pa=0x4081FF8C0, length=0x60,
                                             dst_qid=0x92A208FC, src_qid=0xA5A5A5A5,
                                             status=1, waiter=0))
        self.assertEqual(body.parts[1].data, struct.pack("<I", 1))
        self.assertEqual(body.parts[2].data, struct.pack("<I", 1))
        # A re-encode reproduces the captured bytes exactly.
        self.assertEqual(frame.encode(), GOLDEN_WRITE)

    def test_write_round_trip_every_space(self):
        parts = (link.WritePart(0x03F82020, bytes(range(32))),
                 link.WritePart(0x03F82004, struct.pack("<I", 1)),
                 link.WritePart(0x03F83CE8, struct.pack("<I", 1)))
        for space in link.Space:
            with self.subTest(space=space):
                body = link.Write(space, parts)
                data = link.encode_frame(body, 4, flags=link.FLAG_ACK_REQUIRED)
                frame = link.FrameIO.from_file(io.BytesIO(data)).read_frame()
                self.assertEqual(frame.body, body)
                self.assertEqual(frame.sequence, 4)
                self.assertEqual(frame.flags, link.FLAG_ACK_REQUIRED)
                self.assertEqual(body.parts, parts)

    def test_write_body_layout_is_the_contract(self):
        part = link.WritePart(0x403F80020, b"\x01\x02\x03\x04")
        body = link.Write(link.Space.AP, (part,))
        self.assertEqual(len(body.to_bytes()), 8 + 16 + 4)
        self.assertEqual(body.to_bytes()[:8], bytes([1, 1]) + b"\0" * 6)
        self.assertEqual(body.to_bytes()[8:24], struct.pack("<QII", 0x403F80020, 4, 0))
        self.assertEqual(body.to_bytes()[24:], b"\x01\x02\x03\x04")

    def test_write_rejects_bad_shapes(self):
        header = bytes([int(link.Space.AP), 1]) + b"\0" * 6
        entry = struct.pack("<QII", 0x403F80020, 4, 0)
        cases = {
            "short header": header[:7],
            "no parts": bytes([int(link.Space.AP), 0]) + b"\0" * 6,
            "five parts": bytes([int(link.Space.AP), 5]) + b"\0" * 6,
            "reserved bytes": bytes([int(link.Space.AP), 1, 1]) + b"\0" * 5 + entry + b"\0" * 4,
            "reserved word": header + struct.pack("<QII", 0x403F80020, 4, 1) + b"\0" * 4,
            "zero-length part": header + struct.pack("<QII", 0x403F80020, 0, 0),
            "oversize part": header + struct.pack("<QII", 0x403F80020, link.MAX_PAYLOAD + 1, 0),
            "truncated entries": header + entry[:12],
            "short data": header + struct.pack("<QII", 0x403F80020, 8, 0) + b"\0" * 4,
            "trailing data": header + entry + b"\0" * 5,
            "unknown space": bytes([5, 1]) + b"\0" * 6 + entry + b"\0" * 4,
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(link.FrameError):
                    link.Write.from_bytes(payload)

    def test_write_body_bound(self):
        # 4 parts of 1000 bytes fit (8 + 64 + 4000 = 4072).
        link.Write(link.Space.CP_RING,
                   tuple(link.WritePart(0x03F80000 + i, bytes(1000)) for i in range(4)))
        with self.assertRaises(ValueError):
            link.Write(link.Space.CP_RING,
                       tuple(link.WritePart(0x03F80000 + i, bytes(1020)) for i in range(4)))
        with self.assertRaises(ValueError):
            link.Write(link.Space.CP_RING, (link.WritePart(0, bytes(link.MAX_PAYLOAD)),))
        with self.assertRaises(ValueError):
            link.Write(link.Space.CP_RING, ())
        with self.assertRaises(ValueError):
            link.Write(link.Space.CP_RING,
                       tuple(link.WritePart(0, b"x") for _ in range(5)))

    def test_read_req_round_trip_and_layout(self):
        body = link.ReadReq(7, link.Space.CP_POOL, 0x600000000, 96)
        self.assertEqual(len(body.to_bytes()), 24)
        self.assertEqual(body.to_bytes(),
                         struct.pack("<IB3xQII", 7, 2, 0x600000000, 96, 0))
        data = link.encode_frame(body, 5)
        self.assertEqual(link.FrameIO.from_file(io.BytesIO(data)).read_frame().body, body)

    def test_read_req_rejects_bad_shapes(self):
        good = link.ReadReq(7, link.Space.CP_POOL, 0x600000000, 96).to_bytes()
        cases = {
            "short": good[:23],
            "long": good + b"\0",
            "reserved bytes": good[:5] + b"\x01" + good[6:],
            "reserved word": good[:20] + b"\x01\0\0\0",
            "zero length": struct.pack("<IB3xQII", 7, 2, 0x600000000, 0, 0),
            "oversize length": struct.pack("<IB3xQII", 7, 2, 0x600000000,
                                           link.MAX_PAYLOAD + 1, 0),
            "unknown space": struct.pack("<IB3xQII", 7, 5, 0x600000000, 96, 0),
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(link.FrameError):
                    link.ReadReq.from_bytes(payload)

    def test_read_resp_round_trip_and_status(self):
        for status in (0, 1, 0xFFFF):
            with self.subTest(status=status):
                body = link.ReadResp(9, status, bytes(range(16)))
                self.assertEqual(len(body.to_bytes()), 8 + 16)
                self.assertEqual(body.to_bytes()[:8], struct.pack("<IHH", 9, status, 16))
                data = link.encode_frame(body, 6)
                self.assertEqual(link.FrameIO.from_file(io.BytesIO(data)).read_frame().body,
                                 body)

    def test_read_resp_rejects_bad_shapes(self):
        with self.assertRaises(link.FrameError) as ctx:
            link.ReadResp.from_bytes(struct.pack("<IHH", 9, 0, 5) + b"\0" * 4)
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)
        with self.assertRaises(link.FrameError) as ctx:
            link.ReadResp.from_bytes(b"\0" * 7)
        self.assertIs(ctx.exception.reason, link.NackReason.BAD_LENGTH)
        with self.assertRaises(ValueError):
            link.ReadResp(9, 0, bytes(link.MAX_PAYLOAD))
        # A zero-length answer is explicit (len = 0), not a silent zero.
        self.assertEqual(link.ReadResp(9, 1, b"").to_bytes(), struct.pack("<IHH", 9, 1, 0))

    def test_bell_is_the_v1_doorbell(self):
        self.assertIs(link.FrameType.BELL, link.FrameType.DOORBELL)
        self.assertIs(link.BELL, link.Doorbell)
        data = link.encode_frame(link.Doorbell(1, link.DoorbellKind.EDGE, 1), 3)
        self.assertEqual(data[3], 0x20)
        self.assertEqual(link.FrameIO.from_file(io.BytesIO(data)).read_frame().body,
                         link.BELL(1, link.DoorbellKind.EDGE, 1))

    def test_space_values_and_side_mapping(self):
        self.assertEqual((int(link.Space.CP_RING), int(link.Space.AP), int(link.Space.CP_POOL)),
                         (0, 1, 2))
        self.assertIs(link.space_of_side(link.Side.CP), link.Space.CP_RING)
        self.assertIs(link.space_of_side(link.Side.AP), link.Space.AP)
        self.assertIs(link.side_of_space(link.Space.CP_RING), link.Side.CP)
        self.assertIs(link.side_of_space(link.Space.AP), link.Side.AP)
        with self.assertRaises(ValueError):
            link.side_of_space(link.Space.CP_POOL)


class ExtensionLoopbackTests(unittest.TestCase):
    def test_write_ack_read_req_read_resp_bell(self):
        ap, cp = _open_pair(self)
        window = link.RingWindow(link.Side.CP, 0, 0, link.Window.HIGH)
        descriptor = _descriptor()
        parts = (link.WritePart(window.slot_address(0), descriptor.to_bytes()),
                 link.WritePart(window.tail_address, struct.pack("<I", 1)),
                 link.WritePart(window.flag_address, struct.pack("<I", 1)))

        write_seq = ap.write(link.Space.CP_RING, parts, flags=link.FLAG_ACK_REQUIRED)
        self.assertEqual(write_seq, 1)
        body = cp.recv()
        self.assertIsInstance(body, link.Write)
        self.assertIs(body.space, link.Space.CP_RING)
        self.assertEqual(body.parts, parts)
        self.assertEqual(link.RingDescriptor.from_bytes(body.parts[0].data), descriptor)

        self.assertEqual(cp.send_ack(write_seq), 1)
        ack = ap.recv()
        self.assertIsInstance(ack, link.Ack)
        self.assertEqual(ap.last_ack.sequence, write_seq)

        read_seq = ap.read_req(7, link.Space.CP_POOL, 0x600000000, 96)
        self.assertEqual(read_seq, 2)
        request = cp.recv()
        self.assertIsInstance(request, link.ReadReq)
        self.assertEqual((request.request_id, request.space, request.pa, request.length),
                         (7, link.Space.CP_POOL, 0x600000000, 96))

        payload = bytes(range(96))
        self.assertEqual(cp.read_resp(7, payload), 2)
        response = ap.recv()
        self.assertIsInstance(response, link.ReadResp)
        self.assertEqual((response.request_id, response.status, response.data),
                         (7, 0, payload))

        self.assertEqual(cp.doorbell(0, link.DoorbellKind.EDGE, 1), 3)
        bell = ap.recv()
        self.assertIsInstance(bell, link.BELL)
        self.assertEqual(bell, link.BELL(0, link.DoorbellKind.EDGE, 1))
        self.assertEqual(link.doorbell_line(bell.ch).intid, 290)

        self.assertEqual((ap.next_send_sequence, ap.next_recv_sequence), (3, 4))
        self.assertEqual((cp.next_send_sequence, cp.next_recv_sequence), (4, 3))
        ap.close()
        cp.close()

    def test_failed_read_resp_status_is_carried(self):
        ap, cp = _open_pair(self)
        ap.read_req(1, link.Space.CP_RING, 0x03F80020, 8)
        self.assertIsInstance(cp.recv(), link.ReadReq)
        cp.read_resp(1, b"", status=1)
        response = ap.recv()
        self.assertEqual((response.request_id, response.status, response.data), (1, 1, b""))
        ap.close()
        cp.close()

    def test_write_before_open_is_refused(self):
        left, right = _socketpair(self)
        peer = link.Peer(right, link.Role.CP)
        with self.assertRaises(link.LinkError):
            peer.write(link.Space.CP_RING, (link.WritePart(0x03F80020, b"\0" * 32),))
        with self.assertRaises(link.LinkError):
            peer.read_req(1, link.Space.CP_POOL, 0, 1)
        with self.assertRaises(link.LinkError):
            peer.read_resp(1, b"x")
        peer.close()
        left.close()


if __name__ == "__main__":
    unittest.main()
