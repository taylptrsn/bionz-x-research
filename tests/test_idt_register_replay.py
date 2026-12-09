"""Tests for the IDT buffer-address register replay (D1B, E2774).

The import rules are pure and always tested. The firmware replays need the
extracted ILCE-6400 2.00 updater tree and skip without it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from tools.research import idt_register_replay as replay
    HAVE_TOOLS = True
except ImportError:  # pragma: no cover - unicorn/capstone/pyelftools missing
    HAVE_TOOLS = False

TAR_ROOT = ROOT / "firmware/extracted_a6400/firmware.tar_unpacked"
HAVE_FIRMWARE = HAVE_TOOLS and (TAR_ROOT / replay.DMM_KO_REL).exists() if HAVE_TOOLS else False


@unittest.skipUnless(HAVE_TOOLS, "unicorn, capstone or pyelftools not installed")
class ImportRules(unittest.TestCase):
    def test_default_serves_nothing(self):
        for name, queue, word in (("memcpy", 0, 0), ("_raw_spin_lock", 0, 0),
                                  ("osal_snd_sync_direct", 0x910042, 0x20)):
            self.assertIsNone(replay.import_action(name, queue, word), name)

    def test_conditional_rules(self):
        self.assertEqual(replay.import_action("memcpy", 0, 0, True), "copy")
        self.assertEqual(replay.import_action("_raw_spin_lock", 0, 0, True), "zero")
        self.assertEqual(replay.import_action("_raw_spin_unlock", 0, 0, True), "zero")
        self.assertEqual(replay.import_action("osal_snd_sync_direct", 0x910042, 0x20, True), "timer")

    def test_conditional_timer_only_for_its_queue_and_request(self):
        self.assertIsNone(replay.import_action("osal_snd_sync_direct", 0x910042, 0x21, True))
        self.assertIsNone(replay.import_action("osal_snd_sync_direct", 0x910043, 0x20, True))

    def test_everything_else_stops_even_when_conditional(self):
        for name in ("kmalloc", "osal_valloc_msg_wait", "memmove", "_raw_spin_lock_irqsave"):
            self.assertIsNone(replay.import_action(name, 0, 0, True), name)

    def test_every_conditional_behaviour_is_declared(self):
        for key in ("memcpy", "_raw_spin_lock", "_raw_spin_unlock", "timer", "ulogio"):
            self.assertIn(key, replay.ASSUMPTIONS)

    def test_only_allocunitnew_is_handed_to_dmm(self):
        self.assertEqual(replay.SYNC_MSG_HDLR, {1: "dmm_ctrl_AllocUnitNewHdlr"})


@unittest.skipUnless(HAVE_FIRMWARE, "pinned updater tree not extracted")
class DefaultReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = replay.replay(TAR_ROOT)

    def test_all_checks_pass_and_nothing_is_supplied(self):
        self.assertEqual([k for k, v in self.report["checks"].items() if not v], [])
        self.assertEqual(self.report["dmm_imports_served"], {})
        self.assertEqual(self.report["assumptions_in_use"], {})

    def test_allocator_core(self):
        extents = {u: row.get("extents") for u, row in self.report["allocator"].items()}
        self.assertEqual(extents["0x20600"], ["0x16796000", "0x25800"])
        self.assertEqual(extents["0x296"], ["0x14e90000", "0x10a400"])

    def test_stop_point(self):
        stop = self.report["runs"]["writer_first"]["dmm_requests"][0]
        self.assertEqual(stop["boundary"]["symbol"], "osal_snd_sync_direct")
        self.assertEqual(stop["call_chain"][:3], ["dmm_timer_GetSyscnt",
                                                  "dmm_unit_ctrl_SetUnitAccInfo",
                                                  "dmm_ctrl_AllocUnitNewHdlr"])
        self.assertEqual(self.report["runs"]["writer_first"]["mmio"], [])


@unittest.skipUnless(HAVE_FIRMWARE, "pinned updater tree not extracted")
class ConditionalReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = replay.replay(TAR_ROOT, conditional=True)

    def test_all_checks_pass_with_only_the_timer_used(self):
        self.assertEqual([k for k, v in self.report["checks"].items() if not v], [])
        self.assertEqual(set(self.report["dmm_imports_served"]), {"timer"})

    def test_register_written_and_read_back(self):
        self.assertEqual(self.report["granted_base"], "0x16796000")
        runs = self.report["runs"]
        self.assertEqual(runs["writer_first"]["mmio"], [("W", "0xf30317c4", "0x16796000")])
        self.assertEqual(runs["reader"]["mmio"], [("R", "0xf30317c4", "0x16796000")])
        self.assertEqual(runs["sibling_writer"]["mmio"], [("W", "0xf303159c", "0x17ae3000")])


if __name__ == "__main__":
    unittest.main()
