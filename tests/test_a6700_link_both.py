"""Offline unit tests for the both-sides routing middle of the link harness.

Offline only: no QEMU, no camera, USB, SD or /dev/mem.  The router tests use
in-memory endpoints that record calls; the sequence test uses two
``socket.socketpair()`` pairs driven by short-lived threads.  The live
two-machine run is a preserved receipt under
``artifacts/a6700-boot/analysis/a6700-link-harness/``, never a unit test.
"""

import socket
import struct
import threading
import time
import unittest

from tools.research import a6700_link as link
from tools.research import a6700_link_harness as h


def _golden_body():
    """The documented first AP bank-A publish as a decoded Write body."""
    return link.decode_frame(h.GOLDEN_WRITE[:16], h.GOLDEN_WRITE[16:]).body


class FakeEndpoint:
    """A recording stand-in for ``a6700_link.Peer``'s send methods."""

    def __init__(self):
        self.calls = []

    def write(self, space, parts, flags=0):
        self.calls.append(("write", space,
                           tuple((part.pa, part.data) for part in parts)))

    def read_req(self, request_id, space, pa, length):
        self.calls.append(("read_req", request_id, space, pa, length))

    def read_resp(self, request_id, data, status=0):
        self.calls.append(("read_resp", request_id, data, status))

    def doorbell(self, ch, kind=link.DoorbellKind.EDGE, level=1):
        self.calls.append(("doorbell", ch, kind, level))


class BridgeRouterTests(unittest.TestCase):
    def _router(self):
        ap, cp = FakeEndpoint(), FakeEndpoint()
        return h.BridgeRouter(ap, cp), ap, cp

    def test_ap_bank_a_publish_reaches_the_cp_guest_ring(self):
        router, ap, cp = self._router()
        body = _golden_body()
        decision = router.handle("ap", body)
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "cp")
        self.assertIsNone(router.error)
        self.assertEqual(cp.calls[0][0], "write")
        self.assertIs(cp.calls[0][1], link.Space.CP_RING)
        self.assertEqual(cp.calls[0][2],
                         ((0x3F82020, body.parts[0].data),
                          (0x3F82004, body.parts[1].data),
                          (0x3F83CE8, body.parts[2].data)))
        self.assertEqual(router.counters["writes"]["ap->cp"], 1)
        self.assertEqual(ap.calls, [])

    def test_cp_bank_a_publish_reaches_the_ap_peer_shadow(self):
        router, ap, cp = self._router()
        body = link.Write(link.Space.AP, (
            link.WritePart(0x403F82020, b"\x11" * 32),
            link.WritePart(0x403F82004, struct.pack("<I", 1)),
            link.WritePart(0x403F83CE8, struct.pack("<I", 1))))
        decision = router.handle("cp", body)
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "ap")
        self.assertIsNone(router.error)
        self.assertEqual(ap.calls[0][0], "write")
        self.assertIs(ap.calls[0][1], link.Space.AP)
        self.assertEqual(cp.calls, [])

    def test_ap_write_into_ap_space_is_refused_not_looped(self):
        router, ap, cp = self._router()
        body = link.Write(link.Space.AP, (
            link.WritePart(0x403F82020, b"\x00" * 32),))
        decision = router.handle("ap", body)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("peer-shadow", decision.reason)
        self.assertIsNotNone(router.error)
        self.assertEqual(router.refusals[0]["source"], "ap")
        self.assertEqual(ap.calls, [])
        self.assertEqual(cp.calls, [])

    def test_cp_write_into_cp_ring_is_refused_not_looped(self):
        router, ap, cp = self._router()
        body = link.Write(link.Space.CP_RING, (
            link.WritePart(0x3F82020, b"\x00" * 32),))
        decision = router.handle("cp", body)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("loop back", decision.reason)
        self.assertEqual(ap.calls, [])

    def test_out_of_range_parts_fail_closed(self):
        router, ap, cp = self._router()
        body = link.Write(link.Space.CP_RING, (
            link.WritePart(0x50000020, b"\x00" * 32),))
        decision = router.handle("ap", body)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("0x03F80000", decision.reason)
        self.assertEqual(cp.calls, [])

    def test_read_req_is_answered_by_the_cp_side(self):
        router, ap, cp = self._router()
        request = link.ReadReq(7, link.Space.CP_POOL, 0x035C6000, 8)
        decision = router.handle("ap", request)
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "cp")
        self.assertEqual(cp.calls[0], ("read_req", 7, link.Space.CP_POOL,
                                       0x035C6000, 8))
        self.assertIn(7, router.pending_reads)
        answer = link.ReadResp(7, 0, b"12345678")
        decision = router.handle("cp", answer)
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "ap")
        self.assertEqual(ap.calls[0], ("read_resp", 7, b"12345678", 0))
        self.assertEqual(router.pending_reads, {})
        self.assertEqual(router.counters["reads"]["ap->cp"], 1)
        self.assertEqual(router.counters["reads"]["cp->ap"], 1)

    def test_cp_pool_read_is_forwarded_to_the_cp_transport(self):
        router, ap, cp = self._router()
        # 9241/E9243 record 0x6_0000_0000 as the AP-side pool name. The bridge
        # routes by space; the CP transport is the address authority and
        # answers or refuses that PA itself (E9254 sections 3 and 10 item 4).
        request = link.ReadReq(1, link.Space.CP_POOL, 0x600000000, 8)
        decision = router.handle("ap", request)
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "cp")
        self.assertEqual(cp.calls[0], ("read_req", 1, link.Space.CP_POOL,
                                       0x600000000, 8))
        self.assertIn(1, router.pending_reads)

    def test_ap_space_read_req_is_refused(self):
        router, ap, cp = self._router()
        decision = router.handle(
            "ap", link.ReadReq(2, link.Space.AP, 0x403F82020, 32))
        self.assertEqual(decision.action, "refuse")
        self.assertIn("not a CP memory space", decision.reason)
        self.assertEqual(cp.calls, [])

    def test_duplicate_read_req_id_is_refused(self):
        router, ap, cp = self._router()
        request = link.ReadReq(3, link.Space.CP_RING, 0x03F82020, 32)
        router.handle("ap", request)
        decision = router.handle("ap", request)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("duplicate READ_REQ", decision.reason)
        self.assertEqual(len(cp.calls), 1)

    def test_read_resp_without_a_request_is_refused(self):
        router, ap, cp = self._router()
        decision = router.handle("cp", link.ReadResp(9, 0, b"x"))
        self.assertEqual(decision.action, "refuse")
        self.assertEqual(ap.calls, [])

    def test_ap_icdt_cp_dram_write_is_forwarded_inside_the_window(self):
        # E9594: the data of an AP bank-A q=5 list, one part, CP PA window only.
        router, ap, cp = self._router()
        data = bytes(range(256)) * 15
        body = link.Write(link.Space.CP_DRAM,
                          (link.WritePart(0x1B800000 + 0xC800, data),))
        decision = router.handle("ap", body)
        self.assertEqual((decision.action, decision.target), ("forward", "cp"))
        self.assertEqual(cp.calls[0][:2], ("write", link.Space.CP_DRAM))
        self.assertEqual(cp.calls[0][2], ((0x1B80C800, data),))
        self.assertEqual(link.Write.from_bytes(body.to_bytes()), body)

    def test_ap_icdt_cp_dram_write_outside_the_window_or_multipart_is_refused(self):
        for parts in (
                (link.WritePart(0x1B7FFFFF, b"\x00\x01"),),            # straddles the low end
                (link.WritePart(0x3FFFFFFF, b"\x00\x01"),),            # straddles the high end
                (link.WritePart(0x0003F820, b"\x00" * 4),),            # a CP ring PA
                (link.WritePart(0x1B800000, b"\x00" * 4),
                 link.WritePart(0x1B800010, b"\x00" * 4))):            # two parts
            router, ap, cp = self._router()
            decision = router.handle("ap", link.Write(link.Space.CP_DRAM, parts))
            self.assertEqual(decision.action, "refuse")
            self.assertIn("CP_DRAM", decision.reason)
            self.assertEqual(cp.calls, [])

    def test_cp_never_writes_cp_dram_towards_the_ap(self):
        router, ap, cp = self._router()
        decision = router.handle("cp", link.Write(
            link.Space.CP_DRAM, (link.WritePart(0x1B800000, b"\x00" * 4),)))
        self.assertEqual(decision.action, "refuse")
        self.assertIn("CP_DRAM", decision.reason)
        self.assertEqual(ap.calls, [])

    def test_cp_read_req_is_refused(self):
        router, ap, cp = self._router()
        decision = router.handle(
            "cp", link.ReadReq(1, link.Space.CP_RING, 0x03F82020, 32))
        self.assertEqual(decision.action, "refuse")
        self.assertIn("sends no READ_REQ", decision.reason)

    def test_cp_ap_dram_peer_pull_round_trip(self):
        # E9422 section 4: CP READ_REQ AP_DRAM -> AP, AP READ_RESP -> CP; the
        # CP id space is separate from the AP pulls (same id 1 in both).
        router, ap, cp = self._router()
        router.handle("ap", link.ReadReq(1, link.Space.CP_RING, 0x03F82020, 32))
        request = link.ReadReq(1, link.Space.AP_DRAM, 0x4081FF5C0, 0x60)
        decision = router.handle("cp", request)
        self.assertEqual((decision.action, decision.target), ("forward", "ap"))
        self.assertEqual(ap.calls[0], ("read_req", 1, link.Space.AP_DRAM,
                                       0x4081FF5C0, 0x60))
        decision = router.handle("cp", request)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("duplicate CP READ_REQ", decision.reason)
        router.error = None
        decision = router.handle("ap", link.ReadResp(1, 0, b"\x00" * 0x60))
        self.assertEqual((decision.action, decision.target), ("forward", "cp"))
        self.assertEqual(router.pending_cp_reads, {})
        self.assertIn(1, router.pending_reads)          # the AP pull is untouched
        self.assertEqual(router.counters["peer_pulls"], {"cp->ap": 1, "ap->cp": 1})
        decision = router.handle("ap", link.ReadResp(1, 0, b"x"))
        self.assertEqual(decision.action, "refuse")

    def test_ap_dram_read_req_from_the_ap_is_refused(self):
        router, ap, cp = self._router()
        decision = router.handle(
            "ap", link.ReadReq(2, link.Space.AP_DRAM, 0x4081FF5C0, 0x60))
        self.assertEqual(decision.action, "refuse")
        self.assertIn("not a CP memory space", decision.reason)
        self.assertEqual(link.ReadReq.from_bytes(
            link.ReadReq(5, link.Space.AP_DRAM, 0x4081FF5C0, 8).to_bytes()).space,
            link.Space.AP_DRAM)

    def test_bells_route_to_the_opposite_machine(self):
        router, ap, cp = self._router()
        decision = router.handle(
            "ap", link.Doorbell(0, link.DoorbellKind.EDGE, 1))
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "cp")
        self.assertIn("INTID 290", decision.translation)
        decision = router.handle(
            "cp", link.Doorbell(1, link.DoorbellKind.EDGE, 1))
        self.assertEqual(decision.action, "forward")
        self.assertEqual(decision.target, "ap")
        self.assertIn("P17.4", decision.translation)
        self.assertEqual(cp.calls, [("doorbell", 0, link.DoorbellKind.EDGE, 1)])
        self.assertEqual(ap.calls, [("doorbell", 1, link.DoorbellKind.EDGE, 1)])

    def test_unsupported_frame_type_is_refused(self):
        router, ap, cp = self._router()
        publish = link.RingPublish(link.Side.CP, 0, 0, link.Window.HIGH, 0,
                                   link.RingDescriptor(0, 1, 0, 0, 1, 0))
        decision = router.handle("ap", publish)
        self.assertEqual(decision.action, "refuse")
        self.assertIn("not a routable frame", decision.reason)

    def test_unserved_reads_are_reported(self):
        router, ap, cp = self._router()
        router.handle("ap", link.ReadReq(4, link.Space.CP_RING, 0x03F82020, 32))
        self.assertEqual(router.unserved_reads(),
                         [{"request_id": 4, "space": "CP_RING",
                           "pa": 0x03F82020, "length": 32}])


class BridgeSessionTests(unittest.TestCase):
    """The real BridgeSession over socketpairs; a sequence gap is terminal."""

    @unittest.skipUnless(hasattr(socket, "MSG_DONTWAIT"), "needs MSG_DONTWAIT; the a6700 runners run under WSL on Windows")
    def test_sequence_gap_ends_the_bridge_with_a_receipt(self):
        ap_bridge, ap_far = socket.socketpair()
        cp_bridge, cp_far = socket.socketpair()
        self.addCleanup(ap_bridge.close)
        self.addCleanup(ap_far.close)
        self.addCleanup(cp_bridge.close)
        self.addCleanup(cp_far.close)

        def ap_machine():
            peer = link.Peer(ap_far, link.Role.AP, name="test-ap")
            peer.send_hello()
            peer.recv_hello()
            time.sleep(0.05)
            # Skip sequence 1: the bridge must refuse the gap terminally.
            ap_far.sendall(link.encode_frame(_golden_body(), 3))

        def cp_machine():
            peer = link.Peer(cp_far, link.Role.CP, name="test-cp")
            peer.send_hello()
            peer.recv_hello()
            time.sleep(0.5)

        threads = [threading.Thread(target=ap_machine, daemon=True),
                   threading.Thread(target=cp_machine, daemon=True)]
        for thread in threads:
            thread.start()
        for thread in threads:
            self.addCleanup(thread.join, timeout=10)

        session = h.BridgeSession(ap_bridge, cp_bridge,
                                  time.monotonic() + 10.0, lambda m: None)
        summary = session.run()
        self.assertIsNotNone(summary["error"])
        self.assertIn("SequenceError", summary["error"])
        self.assertEqual(summary["closed_by"].get("ap"), "refused a frame")
        self.assertEqual(summary["handshakes"],
                         {"ap": {"role": "AP", "max_payload": 4096},
                          "cp": {"role": "CP", "max_payload": 4096}})
        self.assertEqual(summary["frames_tx"], {"ap": 0, "cp": 0})


if __name__ == "__main__":
    unittest.main()
