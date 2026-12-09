"""Manifest, identity and savevm helpers of tools/research/a6700_snapshot.py (no QEMU, fakes only)."""
import json
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_snapshot as s


def make_identity(d: Path, **over) -> dict:
    qbin, kern, base = d / "qemu", d / "kernel", d / "emmc"
    for p, data in ((qbin, b"qemu-1"), (kern, b"kernel"), (base, b"base")):
        if not p.exists():       # an unchanged input keeps its mtime across calls
            p.write_bytes(data)
    args = dict(machine="sony-a6700", machine_opts="a=on,b=on", icount="shift=1,sleep=off", qbin=qbin,
                inputs={"kernel": kern}, generated={"kemco": "console=x"}, backing=base)
    args.update(over)
    return s.collect_identity(**args)


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="snid"))

    def test_same_inputs_match_and_option_order_is_irrelevant(self):
        a = make_identity(self.d)
        b = make_identity(self.d, machine_opts="b=on,a=on")
        self.assertEqual(s.compare_identity(a, b), [])
        self.assertEqual(s.identity_digest(a), s.identity_digest(b))

    def test_rebind_waives_declared_added_machine_opts_only(self):
        import os
        from unittest import mock
        a = make_identity(self.d)
        old_sha = a["qemu"]["sha256"]
        (self.d / "qemu").write_bytes(b"qemu-rebuilt")
        b = make_identity(self.d, machine_opts="a=on,b=on,x=on")
        on = {"A6700_REBIND_QEMU": old_sha, "A6700_REBIND_AP_OPTS": "x=on"}
        with mock.patch.dict(os.environ, on):
            self.assertEqual(s.compare_identity(a, b), [])
        for env in ({"A6700_REBIND_QEMU": old_sha, "A6700_REBIND_AP_OPTS": ""},
                    {"A6700_REBIND_QEMU": "", "A6700_REBIND_AP_OPTS": "x=on"},
                    {"A6700_REBIND_QEMU": old_sha, "A6700_REBIND_AP_OPTS": "y=on"}):
            with mock.patch.dict(os.environ, env):
                self.assertTrue(s.compare_identity(a, b), env)

    def test_every_strict_difference_is_reported(self):
        a = make_identity(self.d)
        (self.d / "qemu").write_bytes(b"qemu-2")
        (self.d / "kernel").write_bytes(b"kernel2")
        (self.d / "emmc").write_bytes(b"base-grown")
        b = make_identity(self.d, machine_opts="a=on,c=on", icount="off", generated={"kemco": "other"})
        diffs = "\n".join(s.compare_identity(a, b))
        for needle in ("qemu binary", "input kernel", "backing image", "machine_opts", "icount",
                       "generated input kemco"):
            self.assertIn(needle, diffs)

    def test_rtc_base_is_part_of_the_identity(self):
        # E9463: a rung saved with another -rtc base (or before the RTC was pinned) refuses.
        a = make_identity(self.d, rtc="base=2026-01-01T00:00:00,clock=vm")
        self.assertEqual(s.compare_identity(a, make_identity(self.d, rtc="base=2026-01-01T00:00:00,clock=vm")), [])
        for other in ("base=2027-01-01T00:00:00,clock=vm", None):
            self.assertTrue(any(x.startswith("rtc:") for x in
                                s.compare_identity(a, make_identity(self.d, rtc=other))))

    def test_plugin_is_compared_only_when_both_sides_have_one(self):
        plug_a, plug_b = self.d / "pa", self.d / "pb"
        plug_a.write_bytes(b"a")
        plug_b.write_bytes(b"b")
        none, a, b = (make_identity(self.d), make_identity(self.d, plugin=plug_a),
                      make_identity(self.d, plugin=plug_b))
        self.assertEqual(s.compare_identity(a, none), [])      # built with gates, loaded without
        self.assertEqual(s.compare_identity(none, a), [])
        self.assertTrue(any("plugin" in x for x in s.compare_identity(a, b)))

    def test_backing_image_uses_size_and_mtime_not_a_hash(self):
        e = make_identity(self.d)["backing"]
        self.assertEqual(e["policy"], "size-mtime")
        self.assertIsNone(e["sha256"])


class ManifestTests(unittest.TestCase):
    ENTRY = {"id": "1", "name": "t1", "vm-state-size": 10, "date-sec": 1, "date-nsec": 2,
             "vm-clock-sec": 3, "vm-clock-nsec": 4}

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="snmf"))
        self.snap = self.d / "snap"
        self.snap.mkdir()
        (self.snap / "emmc.qcow2").write_bytes(b"x" * 100)
        self.ident = make_identity(self.d)
        self.entries = [dict(self.ENTRY)]

    def info(self, _):
        return {"snapshots": self.entries}

    def write(self, tag="t1", **kw):
        m = s.build_manifest(tag=tag, event="G1", identity=self.ident,
                             verdict={"event": {"name": "G1", "kind": "target", "guest_ns": 9, "icount": 4}},
                             stop={"stop_guest_ns": 10, "stop_icount": 5}, entry=self.ENTRY,
                             qcow2=self.snap / "emmc.qcow2", qcow2_bytes=100, **kw)
        return s.write_manifest(self.snap, m)

    def verify(self, current=None):
        return s.verify_for_load(self.snap, "t1", current or self.ident, info_fn=self.info)

    def test_roundtrip_and_verify(self):
        self.write()
        m = self.verify()
        self.assertEqual((m["guest_ns"], m["icount"], m["event"]), (10, 5, "G1"))
        self.assertEqual(m["identity_sha256"], s.identity_digest(self.ident))
        self.assertEqual(m["schema_version"], 1)

    def test_missing_manifest_refuses(self):
        with self.assertRaises(s.SnapshotError) as cm:
            self.verify()
        self.assertIn("no snapshot manifest", str(cm.exception))

    def test_identity_mismatch_lists_every_difference(self):
        self.write()
        (self.d / "qemu").write_bytes(b"qemu-2")
        cur = make_identity(self.d, machine_opts="z=on")
        with self.assertRaises(s.SnapshotMismatch) as cm:
            self.verify(cur)
        self.assertGreaterEqual(len(cm.exception.mismatches), 2)
        self.assertIn("refusing to load", str(cm.exception))

    def test_changed_or_missing_qcow2_entry_refuses(self):
        self.write()
        self.entries = [dict(self.ENTRY, **{"vm-state-size": 11})]
        with self.assertRaises(s.SnapshotMismatch):
            self.verify()
        self.entries = []
        with self.assertRaises(s.SnapshotMismatch) as cm:
            self.verify()
        self.assertIn("no snapshot tag", str(cm.exception))

    def test_missing_overlay_refuses(self):
        self.write()
        (self.snap / "emmc.qcow2").unlink()
        with self.assertRaises(s.SnapshotError):
            self.verify()

    def test_corrupt_wrong_schema_and_wrong_tag_refuse(self):
        p = self.write()
        p.write_text("{not json")
        with self.assertRaises(s.SnapshotError):
            self.verify()
        p.write_text(json.dumps({"schema": "other", "schema_version": 1, "tag": "t1"}))
        with self.assertRaises(s.SnapshotError):
            self.verify()
        p.write_text(json.dumps({"schema": s.SCHEMA, "schema_version": 1, "tag": "t2"}))
        with self.assertRaises(s.SnapshotError):
            self.verify()

    def test_tag_validation(self):
        for bad in ("", "a b", "x" * 33, "a/b"):
            with self.assertRaises(s.SnapshotError):
                s.validate_tag(bad)
        self.assertEqual(s.default_tag("G1_frame_loop"), "ev-G1_frame_loop")
        self.assertLessEqual(len(s.default_tag("e" * 80)), 32)


class SaveHookTests(unittest.TestCase):
    def test_hook_saves_only_at_the_requested_event(self):
        calls = []
        state = {}
        hook = s.make_on_final("G1", "t1", state, savevm=lambda q, t: calls.append(t) or {"tag": t})
        q = type("Q", (), {"command": lambda self, n, a=None, timeout_s=None: json.dumps(
            {"stop_guest_ns": 7, "stop_icount": 3})})()
        hook(q, {"verdict": "budget", "event": None})
        self.assertFalse(state["saved"])
        hook(q, {"verdict": "reached", "event": {"name": "G2"}})
        self.assertFalse(state["saved"])
        self.assertEqual(calls, [])
        hook(q, {"verdict": "reached", "event": {"name": "G1"}})
        self.assertTrue(state["saved"])
        self.assertEqual((calls, state["stop"]["stop_icount"]), (["t1"], 3))

    def test_hook_never_raises(self):
        state = {}

        def boom(q, t):
            raise s.SnapshotError("disk full")
        s.make_on_final("G1", "t1", state, savevm=boom)(
            type("Q", (), {"command": lambda self, *a, **k: "{}"})(),
            {"verdict": "reached", "event": {"name": "G1"}})
        self.assertFalse(state["saved"])
        self.assertIn("disk full", state["reason"])

    def test_parse_hmp_result(self):
        self.assertEqual(s.parse_hmp_result("savevm", "  "), "")
        with self.assertRaises(s.SnapshotError):
            s.parse_hmp_result("savevm", "Error: no block device can store vmstate")

    def test_finalize_without_save_changes_nothing(self):
        st = {"saved": False, "reason": "x"}
        self.assertIs(s.finalize_manifest(state=st, snapdir=Path("/nonexistent"), identity={}, verdict={},
                                          parent=None), st)

    def test_check_event_known(self):
        s.check_event_known("G1", ["G1"], False)
        s.check_event_known("content-frame", [], False)
        s.check_event_known("uart-stop", [], True)
        for args in (("uart-stop", [], False), ("G9", ["G1"], False)):
            with self.assertRaises(s.SnapshotError):
                s.check_event_known(*args)


if __name__ == "__main__":
    unittest.main()
