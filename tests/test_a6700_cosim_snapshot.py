"""E9413 co-sim pair snapshots: identity, quiescence proof, saver, rung files, selection, harness plan.

Pure tests: no QEMU, no sockets to a machine.  QMP clients, qemu-img and clones are test doubles.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_cosim_snapshot as ps
from tools.research import a6700_link as link
from tools.research import a6700_link_harness as h

Q = 1_000_000


def _status(tx=5, rx=7, quiescent=True, **kw):
    s = {"link": True, "snap": True, "opened": True, "ready": True, "failed": False,
         "tx_seq": tx, "rx_seq": rx, "rx_len": 0, "txq_len": 0, "nparts": 0,
         "quiescent": quiescent, "why": "" if quiescent else "rx_len 12", "resume": False}
    s.update(kw)
    return s


def _bridge(ap=(7, 5), cp=(3, 4), held=None, partial=None, pending=()):
    """``ap``/``cp`` = (send_next, recv_next) of the bridge peer facing that machine."""
    return {"peers": {"ap": {"send_next": ap[0], "recv_next": ap[1]},
                      "cp": {"send_next": cp[0], "recv_next": cp[1]}},
            "held": held or {"ap": 0, "cp": 0}, "partial": partial or {"ap": 0, "cp": 0},
            "pending_reads": list(pending), "counters": {}, "cross_hits": {}}


class IdentityTests(unittest.TestCase):
    def test_runner_args_drop_run_specific_options(self):
        cmd = ["py", "-m", "tools.research.a6700_cp_run", "/r/cp", "--image", "/x/img",
               "--cp-link", "/s.sock", "--qmp", "/q.sock", "--budget", "16", "--max-wall", "900",
               "--load-snapshot", "T", "--snapshot-drive", "/d.qcow2", "--no-compress-logs",
               "--qmp-external", "--cp-link-snap", "--until=x", "--timebase-quantum-ns", "1000000"]
        self.assertEqual(ps.runner_identity_args(cmd),
                         ["--image", "/x/img", "--cp-link-snap", "--timebase-quantum-ns", "1000000"])

    def test_identity_digest_changes_with_options(self):
        a = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=["--x"], cp_runner=[],
                             ap_identity={"m": 1})
        b = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=["--y"], cp_runner=[],
                             ap_identity={"m": 1})
        self.assertNotEqual(ps.identity_digest(a), ps.identity_digest(b))
        self.assertTrue(any("ap_args" in d for d in ps.identity_diff(a, b)))


    def test_observer_gates_do_not_change_the_pair_identity(self):
        # E9517: a rung saved observer-free serves a gated run (log-only pc_gate_trace plugin)
        bare = ["py", "-m", "tools.research.a6700_run", "/r/ap", "--machine-opts", "a=on"]
        gated = bare + ["--gates", "/g/ap.txt", "--pc-gate-plugin", "/p/libpc_gate_trace.so"]
        free_id = {"qemu": {"sha256": "q"}, "plugin": None, "gates_source": None}
        gated_id = {"qemu": {"sha256": "q"}, "plugin": {"sha256": "p"}, "gates_source": {"sha256": "g"}}
        a = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=bare, cp_runner=[],
                             ap_identity=free_id)
        b = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=gated,
                             cp_runner=["--gates=/g/cp.txt"], ap_identity=gated_id)
        self.assertEqual(ps.identity_digest(a), ps.identity_digest(b))
        # a guest-relevant difference still changes it
        c = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=gated + ["--backup", "/b"],
                             cp_runner=[], ap_identity=gated_id)
        self.assertNotEqual(ps.identity_digest(a), ps.identity_digest(c))


class RebindTests(unittest.TestCase):
    """E9551: a recorded rebind waives only the binary hash and the declared added CP tokens."""
    OLD = "a" * 64
    NEW = "b" * 64
    ADD = ["--qemu-arg=-machine", "--qemu-arg=cp-x=on"]

    def _ids(self, **kw):
        rec = ps.pair_identity(qemu_sha256=self.OLD, quantum_ns=Q, ap_runner=["--x"],
                               cp_runner=["--y"], ap_identity={"q": self.OLD})
        cur = ps.pair_identity(qemu_sha256=self.NEW, quantum_ns=Q, ap_runner=["--x"],
                               cp_runner=["--y"] + kw.get("added", []), ap_identity={"q": self.NEW})
        return rec, cur

    def _diff(self, env, rec, cur):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, env, clear=False):
            return ps.identity_diff(rec, cur)

    def test_default_refuses_a_new_binary(self):
        rec, cur = self._ids(added=self.ADD)
        env = {"A6700_REBIND_QEMU": "", "A6700_REBIND_CP_ARGS": ""}
        self.assertTrue(any(d.startswith("qemu_sha256") for d in self._diff(env, rec, cur)))

    def test_rebind_waives_only_the_named_binary_and_added_tokens(self):
        rec, cur = self._ids(added=self.ADD)
        env = {"A6700_REBIND_QEMU": self.OLD, "A6700_REBIND_CP_ARGS": " ".join(self.ADD)}
        self.assertEqual(self._diff(env, rec, cur), [])
        # a different recorded binary, an undeclared extra token or a changed quantum still refuse
        other = dict(rec, qemu_sha256="c" * 64)
        self.assertTrue(self._diff(env, other, cur))
        self.assertTrue(self._diff({"A6700_REBIND_QEMU": self.OLD, "A6700_REBIND_CP_ARGS": ""},
                                   rec, cur))
        self.assertTrue(self._diff(env, rec, dict(cur, quantum_ns=2 * Q)))

    def test_rebind_waives_declared_added_ap_machine_opts_only(self):
        rec = ps.pair_identity(qemu_sha256=self.OLD, quantum_ns=Q,
                               ap_runner=["--machine-opts", "a=on,b=on"], cp_runner=[],
                               ap_identity={"q": self.OLD})
        cur = ps.pair_identity(qemu_sha256=self.NEW, quantum_ns=Q,
                               ap_runner=["--machine-opts", "a=on,b=on,x=on"], cp_runner=[],
                               ap_identity={"q": self.NEW})
        base = {"A6700_REBIND_QEMU": self.OLD, "A6700_REBIND_CP_ARGS": ""}
        self.assertEqual(self._diff(dict(base, A6700_REBIND_AP_OPTS="x=on"), rec, cur), [])
        # undeclared, or declared without a rebind, or a different option: still refused
        self.assertTrue(self._diff(dict(base, A6700_REBIND_AP_OPTS=""), rec, cur))
        self.assertTrue(self._diff({"A6700_REBIND_QEMU": "", "A6700_REBIND_AP_OPTS": "x=on"},
                                   rec, cur))
        self.assertTrue(self._diff(dict(base, A6700_REBIND_AP_OPTS="y=on"), rec, cur))


class QuiescenceTests(unittest.TestCase):
    def proof(self, **kw):
        status = kw.pop("status", {"ap": _status(tx=5, rx=7), "cp": _status(tx=4, rx=3)})
        vclock = kw.pop("vclock", {"ap": 10 * Q, "cp": 10 * Q})
        bridge = kw.pop("bridge", _bridge())
        return ps.quiescence(10, Q, status, vclock, bridge)

    def test_quiescent_boundary(self):
        reasons, proof = self.proof()
        self.assertEqual(reasons, [])
        self.assertTrue(proof["quiescent"])
        self.assertEqual(proof["boundary_ns"], 10 * Q)

    def test_each_refusal(self):
        cases = {
            "clock": dict(vclock={"ap": 10 * Q + 1, "cp": 10 * Q}),
            "not quiescent": dict(status={"ap": _status(tx=5, rx=7, quiescent=False),
                                          "cp": _status(tx=4, rx=3)}),
            "machine sent": dict(bridge=_bridge(ap=(7, 4))),
            "bridge sent": dict(bridge=_bridge(cp=(4, 4))),
            "holds": dict(bridge=_bridge(held={"ap": 1, "cp": 0})),
            "partial": dict(bridge=_bridge(partial={"ap": 0, "cp": 16})),
            "READ_REQ": dict(bridge=_bridge(pending=["1"])),
            "bank-B pull": dict(status={"ap": _status(tx=5, rx=7, pull_outstanding=True),
                                        "cp": _status(tx=4, rx=3)}),
            "cp-link-snap": dict(status={"ap": _status(tx=5, rx=7, snap=False),
                                         "cp": _status(tx=4, rx=3)}),
        }
        for word, kw in cases.items():
            with self.subTest(word):
                reasons, proof = self.proof(**kw)
                self.assertTrue(any(word in r for r in reasons), reasons)
                self.assertFalse(proof["quiescent"])

    def test_parse_link_status_refuses_non_json(self):
        with self.assertRaises(ps.PairSnapshotError):
            ps.parse_link_status("nope")
        with self.assertRaises(ps.PairSnapshotError):
            ps.parse_link_status(json.dumps({"x": 1}))
        self.assertTrue(ps.parse_link_status(json.dumps(_status()))["quiescent"])


class _Client:
    def __init__(self, status):
        self.status = status
        self.sent = []

    def send_requests(self, cmds):
        self.sent.append(cmds)

    def gather(self, n):
        return [json.dumps(self.status)]


class _Skew:
    def __init__(self, epoch):
        self.last = {"ap_vclock_ns": epoch * Q, "cp_vclock_ns": epoch * Q,
                     "ap_icount": 100 + epoch, "cp_icount": 200 + epoch}


class _Clock:
    quantum_ns = Q

    def __init__(self, ap_status, cp_status):
        self.clients = {"ap": _Client(ap_status), "cp": _Client(cp_status)}
        self.skew = _Skew(0)


class _Peer:
    def __init__(self, send_next, recv_next):
        self.state = {"send_next": send_next, "recv_next": recv_next, "role": "X"}

    def export_state(self):
        return dict(self.state)


class _Deferred:
    held = 0


class _Reader:
    partial = 0


class _Router:
    def __init__(self):
        self.pending_reads = {}
        self.counters = {"writes": {"ap->cp": 0}, "reads": {"ap->cp": 0}}


class _BridgeObj:
    def __init__(self):
        self.ap = _Peer(7, 5)
        self.cp = _Peer(3, 4)
        self.deferred = {"ap": _Deferred(), "cp": _Deferred()}
        self.readers = {"ap": _Reader(), "cp": _Reader()}
        self.router = _Router()
        self.cross = None


class PairSaverTests(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock(_status(tx=5, rx=7), _status(tx=4, rx=3))
        self.bridge = _BridgeObj()
        self.saved = []

    def saver(self, **kw):
        kw.setdefault("savevm", lambda client, tag: self.saved.append((client, tag)))
        return ps.PairSaver("pair1", self.clock, lambda: self.bridge, **kw)

    def boundary(self, saver, epoch):
        self.clock.skew = _Skew(epoch)
        saver(epoch)

    def test_needs_a_save_point(self):
        with self.assertRaises(ps.PairSnapshotError):
            ps.PairSaver("t", self.clock, lambda: self.bridge)

    def test_saves_at_the_first_quiescent_boundary_at_or_after_n(self):
        s = self.saver(at_epoch=3)
        self.boundary(s, 2)
        self.assertIsNone(s.record)
        self.bridge.deferred["ap"].held = 1          # epoch 3: a frame held -> skipped
        self.boundary(s, 3)
        self.assertIsNone(s.record)
        self.bridge.deferred["ap"].held = 0
        self.boundary(s, 4)
        self.assertEqual(s.record["epoch"], 4)
        self.assertEqual(s.record["due_epoch"], 3)
        self.assertEqual(len(s.skipped), 1)
        self.assertEqual(s.record["icount"], {"ap": 104, "cp": 204})
        self.assertEqual(len(self.saved), 2)
        self.boundary(s, 5)                          # once only
        self.assertEqual(len(self.saved), 2)

    def test_on_event_waits_for_the_counter(self):
        s = self.saver(on_event=("link-first-ap-publish", "writes", "ap->cp"))
        self.boundary(s, 9)
        self.assertIsNone(s.record)
        self.bridge.router.counters["writes"]["ap->cp"] = 1
        self.boundary(s, 10)
        self.assertEqual(s.record["epoch"], 10)

    def test_rolling_saves_rearm_and_keep_the_newest(self):
        # E9517: every N epochs a new tag <tag>-e<epoch>; only the newest K records are kept
        s = self.saver(at_epoch=3, every=4, keep=2)
        for e in range(3, 16):
            self.boundary(s, e)
        self.assertEqual([tag for _c, tag in self.saved][::2],
                         ["pair1-e3", "pair1-e7", "pair1-e11", "pair1-e15"])
        self.assertEqual([r["epoch"] for r in s.records], [11, 15])
        self.assertEqual(s.record["tag"], "pair1-e15")
        self.bridge.deferred["ap"].held = 1          # a non-quiescent due boundary is skipped
        self.boundary(s, 19)
        self.bridge.deferred["ap"].held = 0
        self.boundary(s, 20)
        self.assertEqual([r["epoch"] for r in s.records], [15, 20])
        with self.assertRaises(ps.PairSnapshotError):
            self.saver(at_epoch=1, every=0)

    def test_search_bound_and_savevm_refusal(self):
        s = self.saver(at_epoch=1, search_max=2)
        self.bridge.router.pending_reads = {1: object()}
        self.boundary(s, 1)
        self.boundary(s, 2)
        with self.assertRaises(ps.PairSnapshotError):
            self.boundary(s, 3)

        def refuse(client, tag):
            raise RuntimeError("Error: cp-link-snap: link not quiescent")
        self.bridge.router.pending_reads = {}
        s = self.saver(at_epoch=1, savevm=refuse)
        with self.assertRaises(ps.PairSnapshotError):
            self.boundary(s, 1)


class RungTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pairsnap"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ap_q = self.tmp / "run" / "emmc.qcow2"
        self.cp_q = self.tmp / "run" / "cp-snap.qcow2"
        self.ap_q.parent.mkdir()
        self.ap_q.write_bytes(b"ap")
        self.cp_q.write_bytes(b"cp")
        self.identity = ps.pair_identity(qemu_sha256="q", quantum_ns=Q, ap_runner=[],
                                         cp_runner=[], ap_identity={"m": 1})
        self.entry = {"id": "1", "name": "p1", "vm-state-size": 10, "date-sec": 1,
                      "date-nsec": 0, "vm-clock-sec": 5, "vm-clock-nsec": 53000000}

    def info(self, q):
        tag = Path(q).parent.parent.name      # <root>/<tag>/{ap,cp}/file.qcow2
        return {"snapshots": [dict(self.entry, name=tag)]}

    def clone(self, src, dst):
        shutil.copyfile(src, dst)
        return "copy"

    def record(self, tag="p1", epoch=5053, hits=None):
        return {"tag": tag, "epoch": epoch, "guest_ns": epoch * Q,
                "icount": {"ap": 1, "cp": 2}, "due_epoch": epoch, "skipped": [],
                "proof": {"quiescent": True}, "link_status": {},
                "bridge": {"peers": {}, "cross_hits": hits or {}},
                "uart_offsets": {"ap": 10, "cp": 20}, "savevm_wall_s": {"ap": 1.0, "cp": 0.1}}

    def finalize(self, **kw):
        return ps.finalize_rung(record=kw.get("record") or self.record(), root=self.tmp / "cosim",
                                ap_overlay=self.ap_q, cp_drive=self.cp_q,
                                identity=kw.get("identity", self.identity),
                                ap_identity={"m": 1}, options={}, clone=self.clone,
                                info_fn=self.info)

    def test_finalize_verify_and_refuse_overwrite(self):
        rung = self.finalize()
        self.assertTrue((rung / "ap" / "emmc.qcow2").is_file())
        self.assertTrue((rung / "ap" / "p1.manifest.json").is_file())
        m = ps.verify_pair_for_load(rung, self.identity, info_fn=self.info)
        self.assertEqual((m["epoch"], m["guest_ns"]), (5053, 5053 * Q))
        with self.assertRaises(ps.PairSnapshotError):
            self.finalize()
        other = dict(self.identity, qemu_sha256="other")
        with self.assertRaises(ps.PairSnapshotError):
            ps.verify_pair_for_load(rung, other, info_fn=self.info)
        changed = dict(self.entry, **{"vm-state-size": 11})   # name p1
        with self.assertRaises(ps.PairSnapshotError):
            ps.verify_pair_for_load(rung, self.identity,
                                    info_fn=lambda q: {"snapshots": [changed]})

    def test_missing_snapshot_entry_refuses(self):
        with self.assertRaises(ps.PairSnapshotError):
            ps.finalize_rung(record=self.record(), root=self.tmp / "cosim", ap_overlay=self.ap_q,
                             cp_drive=self.cp_q, identity=self.identity, ap_identity={},
                             options={}, clone=self.clone, info_fn=lambda q: {"snapshots": []})

    def test_select_latest_matching_rung_before_targets(self):
        root = self.tmp / "cosim"
        self.finalize(record=self.record("early", 100))
        self.finalize(record=self.record("late", 5053,
                                         hits={"link-first-cp-read-req": {"epoch": 5053}}))
        best, _ = ps.select_rung(root, self.identity)
        self.assertEqual(best["tag"], "late")
        best, reasons = ps.select_rung(root, self.identity, stop_epoch=5000)
        self.assertEqual(best["tag"], "early")
        self.assertTrue(any("late" in r for r in reasons))
        best, _ = ps.select_rung(root, self.identity, cross_targets=["link-first-cp-read-req"])
        self.assertEqual(best["tag"], "early")
        # a hit only visible in the counters (rung saved before the hook-order fix) also counts
        m = ps.read_pair_manifest(root / "early")
        m["bridge"]["counters"] = {"writes": {"ap->cp": 1}}
        self.assertTrue(ps._hit_at_rung(m, "link-first-ap-publish"))
        self.assertFalse(ps._hit_at_rung(m, "link-first-cp-read-req"))
        best, _ = ps.select_rung(root, self.identity, budget_ns=50 * Q)
        self.assertIsNone(best)
        best, reasons = ps.select_rung(root, self.identity, machine_targets=["content-frame"])
        self.assertIsNone(best)
        best, _ = ps.select_rung(root, dict(self.identity, quantum_ns=2 * Q))
        self.assertIsNone(best)
        best, _ = ps.select_rung(root, self.identity, pair_save=True)
        self.assertIsNone(best)


class CompareTests(unittest.TestCase):
    def test_identical_and_divergent(self):
        tmp = Path(tempfile.mkdtemp(prefix="pcmp"))
        self.addCleanup(shutil.rmtree, tmp, True)

        def run(name, rows, ap_uart, cp_uart, saved=None):
            d = tmp / name
            (d / "ap").mkdir(parents=True)
            (d / "cp").mkdir()
            (d / "timebase-samples.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
            (d / "ap" / "uart0.log").write_bytes(ap_uart)
            (d / "cp" / "cp-uart.log").write_bytes(cp_uart)
            (d / "harness.json").write_text(json.dumps(
                {"wall_seconds": 10, "pair_snapshot": {"saved": saved} if saved else {}}))
            return d

        def row(e, ic=0):
            return {"epoch": e, "ap_vclock_ns": e * Q, "cp_vclock_ns": e * Q, "skew_ns": 0,
                    "ap_icount": e * 10 + ic, "cp_icount": e * 20}

        saved = {"epoch": 2, "uart_offsets": {"ap": 4, "cp": 2}}
        cold = run("cold", [row(1), row(2), row(3), row(4)], b"boothello", b"cpXY", saved)
        good = run("good", [row(3), row(4)], b"hello", b"XY")
        bad = run("bad", [row(3), row(4, 1)], b"hello", b"XY")
        self.assertTrue(ps.compare_runs(cold, good)["identical"])
        self.assertFalse(ps.compare_runs(cold, bad)["identical"])
        with self.assertRaises(ps.PairSnapshotError):
            ps.compare_runs(good, good)


class PeerStateTests(unittest.TestCase):
    class Stream:
        def recv(self, n):
            return b""

        def sendall(self, data):
            pass

        def close(self):
            pass

    def test_restore_then_export_roundtrip_and_refusals(self):
        state = {"role": "CP", "max_payload": 4096, "remote_role": "AP",
                 "remote_max_payload": 4096, "send_next": 17, "recv_next": 23,
                 "door_level": {"0": 1, "1": None}}
        peer = link.Peer(self.Stream(), link.Role.CP, name="t")
        peer.restore_state(state)
        out = peer.export_state()
        self.assertEqual((out["send_next"], out["recv_next"], out["remote_role"]), (17, 23, "AP"))
        with self.assertRaises(link.LinkError):
            peer.restore_state(state)                          # not fresh any more
        with self.assertRaises(link.LinkError):
            link.Peer(self.Stream(), link.Role.AP, name="u").restore_state(state)   # role
        with self.assertRaises(link.LinkError):
            link.Peer(self.Stream(), link.Role.CP, name="v").export_state()          # not open


class HarnessPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pplan"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def plan(self, **kw):
        return h.build_plan(self.tmp / "h", side="both", dry_run=True, timebase="lockstep",
                            runctl=True, quantum_ns=Q, **kw)

    def test_lockstep_always_carries_the_snapshot_capable_link(self):
        p = self.plan()
        self.assertIn("cp-link-snap=on", p.ap.runner_command[p.ap.runner_command.index("--machine-opts") + 1])
        self.assertIn("--cp-link-snap", p.cp.runner_command)
        self.assertIn("--snapshot-drive", p.cp.runner_command)
        self.assertIn("cp-link-snap=on", ",".join(p.cp.qemu_command))
        self.assertIsNone(p.pair["load"])

    def test_load_plan_passes_rung_and_remaining_budget(self):
        load = {"tag": "p1", "rung": str(self.tmp / "cosim" / "p1"), "epoch": 5053}
        p = self.plan(budget_s=16, pair_load=load, stop_epoch=6000)
        ap, cp = p.ap.runner_command, p.cp.runner_command
        self.assertEqual(ap[ap.index("--load-snapshot") + 1], "p1")
        self.assertEqual(ap[ap.index("--snapshot-dir") + 1], str(self.tmp / "cosim" / "p1" / "ap"))
        self.assertEqual(cp[cp.index("--load-snapshot") + 1], "p1")
        self.assertEqual(ap[ap.index("--budget") + 1], "10.947")
        self.assertEqual(p.runctl["runner_budget_s"], 10.947)
        self.assertEqual(p.pair["stop_epoch"], 6000)

    def test_refusals(self):
        with self.assertRaises(h.HarnessError):     # not lockstep
            h.build_plan(self.tmp / "a", side="both", dry_run=True, timebase="icount",
                         runctl=True, stop_epoch=5)
        with self.assertRaises(h.HarnessError):
            self.plan(stop_epoch=10, pair_load={"tag": "p", "rung": "/x", "epoch": 10})
        with self.assertRaises(h.HarnessError):
            self.plan(pair_save={"tag": "p", "at_epoch": None, "on_event": None})
        with self.assertRaises(h.HarnessError):
            self.plan(pair_save={"tag": "p", "at_epoch": 5, "on_event": None}, stop_epoch=5)
        with self.assertRaises(h.HarnessError):
            self.plan(machine_opts=h.AP_MACHINE_OPTS + ",cp-link-snap=on")
        load = {"tag": "p", "rung": "/x", "epoch": 10, "guest_ns": 10 * Q, "icount": {}}
        with self.assertRaises(h.HarnessError):     # E9517: a save in a loaded run lies after the rung
            self.plan(pair_load=load, pair_save={"tag": "q", "at_epoch": 10, "on_event": None})
        p = self.plan(pair_load=load, pair_save={"tag": "q", "at_epoch": 11, "on_event": None,
                                                 "every": 5, "keep": 2})
        self.assertEqual(p.pair["save"]["every"], 5)

    def test_stop_epoch_verdict(self):
        p = self.plan(stop_epoch=12)

        class Clock:
            epochs, terminal = 12, None
        v = h.harness_verdict(p, {"bridge": {"stop_epoch": 12}}, Clock())
        self.assertEqual((v["name"], v["exit_code"], v["ended_by"], v["event"]["guest_ns"]),
                         ("reached", 0, "stop-epoch", 12 * Q))


if __name__ == "__main__":
    unittest.main()
