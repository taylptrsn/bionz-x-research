"""Real-QEMU receipt for the E9599 CP hardware-gap opt-ins, driven over qtest (no guest code).

cp-hs-latch (0xF48081E0 strobe self-clears), cp-prc-ports (0xF35A1000 mapped, busy bit 31 cleared by the
stop bit 30), cp-scu-cmd (SCU command block +0xF48 W1C status completed by the go write) and cp-adc-irq
(ADC start -> status -> level IRQ INTID 452/453 -> clear). Each property is default on since E9605: with =off (the flag-off control) the
old behaviour is checked (spin value kept, page unmapped, F48 mis-aliased, no status).

Run deliberately: A6700_QEMU_TESTS=1, QBIN pointing at the E9599 binary.
"""

import os
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_cp_run as cp
from tests.test_a6700_cpjpeg_qtest import Qtest

GICD = 0xF13A1000  # CP_GIC_CBAR + 0x1000 (checked against the source below)


@unittest.skipUnless(os.environ.get("A6700_QEMU_TESTS") == "1",
                     "real-QEMU receipts; set A6700_QEMU_TESTS=1 to run")
class CpGapsQtest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.err = Path(self.tmp.name) / "stderr.log"

    def q(self, extra=""):
        return Qtest(cp.QBIN, f"sony-a6700-cp,cp-image={cp.DEFAULT_IMAGE}{extra}", self.err)

    def w16(self, q, addr, val):
        q.assertok(q.cmd(f"writew 0x{addr:x} 0x{val:x}"))

    def r16(self, q, addr):
        return int(q.cmd(f"readw 0x{addr:x}").split()[1], 16)

    def test_hs_latch(self):
        for on in (False, True):
            q = self.q(",cp-hs-latch=on" if on else ",cp-hs-latch=off")
            try:
                q.w32(0xF48081E0, 1)
                self.assertEqual(q.r32(0xF48081E0), 0 if on else 1)
                q.w32(0xF48081E4, 0x5A5A)
                self.assertEqual(q.r32(0xF48081E4), 0x5A5A)      # latched words stay storage
            finally:
                q.close()

    def test_prc_ports(self):
        q = self.q(",cp-prc-ports=on")
        try:
            q.w32(0xF35A1280, 0x2)
            self.assertEqual(q.r32(0xF35A1280), 2)
            q.w32(0xF35A1284, 0x80000000)                       # busy (only a guest write can set it)
            self.assertEqual(q.r32(0xF35A1284), 0x80000000)
            q.w32(0xF35A1284, 0xC0000000)                       # stop request clears busy
            self.assertEqual(q.r32(0xF35A1284), 0x40000000)
            q.w32(0xF35A1204, 0xC0000000)
            self.assertEqual(q.r32(0xF35A1204), 0x40000000)
        finally:
            q.close()

    def test_prc_ports_off_is_unmapped(self):
        q = self.q(",cp-prc-ports=off")
        try:
            try:
                q.cmd("readl 0xF35A1284")
            except RuntimeError:
                pass
        finally:
            q.close()
        self.assertIn("UNMAPPED", self.err.read_text(errors="replace"))

    def test_scu_cmd(self):
        for on in (False, True):
            q = self.q(",cp-scu-cmd=on" if on else ",cp-scu-cmd=off")
            try:
                base = 0xF1388000
                q.w32(base + 0xF48, 0x101)                       # fn 0xBEF642 arm
                q.w32(base + 0xF54, 0x0155)
                q.w32(base + 0xF50, 1)                           # go
                v = q.r32(base + 0xF48)
                if on:
                    self.assertEqual(v & 0x101, 1)               # poll exit value
                    self.assertEqual(q.r32(base + 0xF54), 0x0155)
                else:
                    self.assertNotEqual(v & 0x101, 1)            # the old hang
                self.assertEqual(q.r32(base + 0xF58) & 0x100, 0)
                q.w32(base + 0xF48, 0x101)                       # W1C
                if on:
                    self.assertEqual(q.r32(base + 0xF48), 0)
            finally:
                q.close()

    def test_adc_irq(self):
        for ch, line in ((0, 452), (1, 453)):
            q = self.q(",cp-adc-irq=on")
            base = 0xF1040000 + ch * 0x1000
            pend = GICD + 0x200 + 4 * (line // 32)
            bit = 1 << (line % 32)
            try:
                # unconditional SPI enable so the pending state is observable
                q.w32(GICD + 0x100 + 4 * (line // 32), bit)
                self.w16(q, base + 0x0C, 0x100)                  # enable (bit 8)
                self.assertEqual(self.r16(q, base + 0x0C) & 1, 0)
                self.w16(q, base + 0x04, 1)                      # start
                self.assertEqual(self.r16(q, base + 0x0C) & 0x101, 0x101)
                self.assertEqual(self.r16(q, base + 0x04) & 1, 0)
                self.assertTrue(q.r32(pend) & bit)
                self.w16(q, base + 0x0C, 0x110)                  # clear (bit 4)
                self.assertEqual(self.r16(q, base + 0x0C), 0x100)
                self.w16(q, base + 0x14, 0x3FF)                  # result slots are storage
                self.assertEqual(self.r16(q, base + 0x14), 0x3FF)
            finally:
                q.close()

    def test_adc_off(self):
        q = self.q(",cp-adc-irq=off")
        try:
            self.w16(q, 0xF1040000 + 0x04, 1)
            self.assertEqual(self.r16(q, 0xF1040000 + 0x0C) & 1, 0)
        finally:
            q.close()
