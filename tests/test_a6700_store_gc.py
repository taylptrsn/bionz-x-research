"""Retention rule of tools/research/a6700_store_gc.py on constructed directories (no QEMU, no artifacts)."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from tools.research import a6700_store_gc as gc


def _touch(p: Path, data: bytes = b"x", mtime: float | None = None) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


class StoreGcTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="storegc"))

    def _run(self, name: str, age: float) -> Path:
        r = self.d / "runs" / name
        _touch(r / "ap" / "emmc.qcow2")
        _touch(r / "cp-snap.qcow2")
        _touch(r / "ap" / "model.log", b"log")
        stamp = time.time() - 3600 - age  # older than the live-run window
        for f in [*r.rglob("*"), r]:
            os.utime(f, (stamp, stamp))
        return r

    def _rung(self, tag: str) -> Path:
        r = self.d / "cosim" / tag
        _touch(r / "pair.manifest.json", b"{}")
        _touch(r / "ap" / "emmc.qcow2")
        return r

    def test_runs_keep_disks_of_newest_and_always_keep_logs(self):
        old, mid, new = self._run("a", 300), self._run("b", 200), self._run("c", 100)
        plan = gc.run_disk_plan(self.d / "runs", keep=2)
        self.assertEqual(sorted(plan), sorted([old / "ap" / "emmc.qcow2", old / "cp-snap.qcow2"]))
        self.assertEqual(gc.main(["--runs", str(self.d / "runs"), "--keep-run-disks", "2", "--apply"]), 0)
        self.assertFalse((old / "ap" / "emmc.qcow2").exists())
        self.assertTrue((old / "ap" / "model.log").exists())
        self.assertTrue((mid / "cp-snap.qcow2").exists() and (new / "cp-snap.qcow2").exists())

    def test_newer_run_dirs_without_disks_do_not_take_keep_slots(self):
        with_disks = self._run("old", 300)
        logs_only = self.d / "runs" / "newer-failed"
        _touch(logs_only / "harness.log", b"log")
        self.assertEqual(gc.run_disk_plan(self.d / "runs", keep=1), [])
        self.assertTrue((with_disks / "ap" / "emmc.qcow2").exists())

    def test_live_run_dirs_are_never_touched(self):
        old = self._run("old", 300)
        live = self._run("live", 400)
        _touch(live / "ap" / "pc_gates.log", b"still writing")  # fresh write = live run
        plan = gc.run_disk_plan(self.d / "runs", keep=0)
        self.assertEqual(sorted(plan), sorted([old / "ap" / "emmc.qcow2", old / "cp-snap.qcow2"]))

    def test_rungs_keep_newest_epoch_per_family_and_pins(self):
        for tag in ("e1-e100", "e1-e200", "e1-e300", "e2-e50", "e2-e60"):
            self._rung(tag)
        (self.d / "cosim" / "PINNED").write_text("e1-e100  # base rung\n")
        delete, kept = gc.rung_plan(self.d / "cosim", 1, gc.read_pins(self.d / "cosim", []))
        self.assertEqual([p.name for p in delete], ["e1-e200", "e2-e50"])
        self.assertEqual([p.name for p in kept], ["e1-e100", "e1-e300", "e2-e60"])

    def test_dry_run_deletes_nothing_and_ensure_free_fails_closed(self):
        r = self._run("a", 300)
        self._run("b", 100)
        rc = gc.main(["--runs", str(self.d / "runs"), "--keep-run-disks", "1",
                      "--ensure-free", "1e9"])
        self.assertEqual(rc, 3)
        self.assertTrue((r / "ap" / "emmc.qcow2").exists())
        # an extra --free-path is checked too (the drive under a sparse image)
        rc = gc.main(["--runs", str(self.d / "runs"), "--keep-run-disks", "5",
                      "--ensure-free", "0", "--free-path", str(self.d)])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
