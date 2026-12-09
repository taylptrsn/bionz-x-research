"""Real-QEMU receipt for the CP GPE FIFO-accounting model (E9502), driven over qtest (no guest code).

Checked: the free counts at +0x0 (C-FIFO, one count for both data ports +0x0/+0x120) and +0x60
(S-FIFO), the drain after the virtual-clock latency, plain storage elsewhere, the "NOT executed"
log, that no status bit appears, that an unknown property value is refused, and that with the
property off the window stays in the fail-closed catch-all.

E9503 adds cp-gpe=sync: only the PE[0] <- 1 packet and the S-FIFO 0xD000 sync complete (status
+0x14/+0x108), the line of each bank is (status & enable) != 0, +0x10/+0x104 are W1C.

Run deliberately: A6700_QEMU_TESTS=1, QBIN pointing at a binary with cp-gpe=sync (E9503).
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_cp_run as cp
from tests.test_a6700_cpjpeg_qtest import Qtest

UNIT0 = 0xF5500000
UNIT1 = 0xF5510000


@unittest.skipUnless(os.environ.get("A6700_QEMU_TESTS") == "1",
                     "real-QEMU receipts; set A6700_QEMU_TESTS=1 to run")
class CpGpeQtest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.err = Path(self.tmp.name) / "stderr.log"

    def machine(self, extra):
        return f"sony-a6700-cp,cp-image={cp.DEFAULT_IMAGE}{extra}"

    def test_fifo_accounting_and_drain(self):
        q = Qtest(cp.QBIN, self.machine(",cp-gpe=fifo"), self.err)
        try:
            depth = q.r32(UNIT0)
            self.assertEqual(q.r32(UNIT0 + 0x60), depth)
            for word in (0x48000001, 0x00000001, 0xDECAFACE):  # PE[0] <- 1 packet
                q.w32(UNIT0, word)
            q.w32(UNIT0 + 0x120, 0x48000001)                    # C-FIFO 1 shares the count
            q.w32(UNIT0 + 0x60, 0xD000)
            self.assertEqual(q.r32(UNIT0), depth - 4)
            self.assertEqual(q.r32(UNIT0 + 0x60), depth - 1)
            self.assertEqual(q.r32(UNIT1), depth)               # units are independent
            q.w32(UNIT0 + 0x18, 7)
            self.assertEqual(q.r32(UNIT0 + 0x18), 7)            # storage
            q.assertok(q.cmd("clock_step 2000"))
            self.assertEqual(q.r32(UNIT0), depth)
            self.assertEqual(q.r32(UNIT0 + 0x60), depth)
            self.assertEqual(q.r32(UNIT0 + 0x14), 0)            # no status bit is produced
            for _ in range(depth + 1):                          # overflow is dropped
                q.w32(UNIT1, 0)
            self.assertEqual(q.r32(UNIT1), 0)
        finally:
            q.close()
        log = self.err.read_text(errors="replace")
        self.assertIn("cp-gpe=fifo", log)
        self.assertIn("unit 0 drained 5 words", log)
        self.assertIn("NOT executed, no completion", log)
        self.assertIn("unit 1 cfifo0 overflow", log)

    def test_sync_completion_status_irq_and_w1c(self):
        """E9503 cp-gpe=sync: only the PE[0] <- 1 / 0xD000 syncs complete; level IRQ, W1C."""
        q = Qtest(cp.QBIN, self.machine(",cp-gpe=sync"), self.err)
        try:
            q.assertok(q.cmd("irq_intercept_out /machine/cp-gpe-dev sysbus-irq"))
            # an ordinary PE packet and an unknown word complete nothing
            for word in (0x48020001, 0x00080000, 0xDECAFACE, 0x12345678):
                q.w32(UNIT0, word)
            q.assertok(q.cmd("clock_step 2000"))
            self.assertEqual(q.r32(UNIT0 + 0x14), 0)
            self.assertEqual(q.irqs, [])
            # FUN_00BD7990 order: clear +0x10, enable +0x0C, packet PE[0] <- 1
            q.w32(UNIT0 + 0x10, 0x01000000)
            q.w32(UNIT0 + 0x0C, 0x01000000)
            for word in (0x48000001, 0x00000001, 0xDECAFACE):
                q.w32(UNIT0, word)
            self.assertEqual(q.r32(UNIT0 + 0x14), 0)            # not before the drain
            q.assertok(q.cmd("clock_step 2000"))
            self.assertEqual(q.r32(UNIT0 + 0x14), 0x01000000)
            self.assertEqual(q.r32(UNIT0 + 0x108), 0)
            self.assertEqual(q.irqs, ["IRQ raise 0"])           # unit 0 bank 0 = INTID 0x7B
            q.w32(UNIT0 + 0x14, 0)                              # read-only
            self.assertEqual(q.r32(UNIT0 + 0x14), 0x01000000)
            q.w32(UNIT0 + 0x10, 0x01000000)                     # ISR: +0x10 <- enable & status
            self.assertEqual(q.r32(UNIT0 + 0x14), 0)
            self.assertEqual(q.irqs, ["IRQ raise 0", "IRQ lower 0"])
            # S-FIFO SP write + 0xD000 sets 0x10000000 in bank 0; line follows the enable
            for word in (0x0003B000, 0x00000005, 0xD000, 0xDECAFACE):
                q.w32(UNIT0 + 0x60, word)
            q.assertok(q.cmd("clock_step 2000"))
            self.assertEqual(q.r32(UNIT0 + 0x14), 0x10000000)
            self.assertEqual(len(q.irqs), 2)                    # enable is 0x01000000 only
            q.w32(UNIT0 + 0x0C, 0x10000000)
            self.assertEqual(q.irqs[-1], "IRQ raise 0")
            q.w32(UNIT0 + 0x0C, 0)
            self.assertEqual(q.irqs[-1], "IRQ lower 0")
            # C-FIFO 1 on unit 1 -> bank 1 (+0x108, INTID 0x7E = sysbus IRQ 3)
            q.w32(UNIT1 + 0x100, 0x01000000)
            for word in (0x48000001, 0x00000001):
                q.w32(UNIT1 + 0x120, word)
            q.assertok(q.cmd("clock_step 2000"))
            self.assertEqual(q.r32(UNIT1 + 0x108), 0x01000000)
            self.assertEqual(q.r32(UNIT1 + 0x14), 0)
            self.assertEqual(q.irqs[-1], "IRQ raise 3")
            q.w32(UNIT1 + 0x104, 0x01000000)
            self.assertEqual(q.irqs[-1], "IRQ lower 3")
        finally:
            q.close()
        log = self.err.read_text(errors="replace")
        self.assertIn("cp-gpe=sync", log)
        self.assertIn("PE-unit sync (PE[0] <- 1) complete", log)
        self.assertIn("SP sync (0xD000) complete", log)
        self.assertIn("word 0x12345678 is not a packet header, NOT executed", log)
        self.assertIn("1 packets NOT executed, 1 unknown words, 0 PE-unit syncs", log)

    def test_off_window_is_unmapped(self):
        """cp-gpe is default sync since E9605; cp-gpe=off is the flag-off control."""
        q = Qtest(cp.QBIN, self.machine(",cp-gpe=off"), self.err)
        try:
            try:
                q.cmd("readl 0x%x" % UNIT0)
            except RuntimeError:
                pass                                          # the catch-all may end QEMU
        finally:
            q.close()
        log = self.err.read_text(errors="replace")
        self.assertIn("UNMAPPED", log)
        self.assertNotIn("a6700-cpgpe", log)

    def test_unknown_value_is_refused(self):
        r = subprocess.run([str(cp.QBIN), "-M", self.machine(",cp-gpe=exec"), "-accel", "qtest",
                            "-display", "none", "-serial", "null", "-monitor", "none"],
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not one of off, fifo, sync", r.stderr)


if __name__ == "__main__":
    unittest.main()
