"""ILCE-7RM4A PCIe card reader contract on sony-a7rm4a (E0813).

This body's own ``mmc_drv.ko`` (2db1e4a8...) binds 1217:8520/8750/8751. Its slot table
(.rodata+0xCE) maps only 1217:8750 to the first PCI-bus slot and 1217:8751 to the second,
and gives both entries PCIe channel 1. Its ``mcmn_drv.ko`` (0b8d66b2...) reads card detect
from MODEREAD 0xF2915010: bit 24 for slot 1 and bit 26 for slot 2, both active low. Write
protect is bit 25 for slot 1 and bit 27 for slot 2, both active high. QEMU refuses read-only
drives as SD cards, so only the writable state is tested.

``pcie-card-reader-device=0x8750+0x8751`` puts one two-function endpoint behind RC1. The
default stays the 0x8520 single-function contract, and an id outside the driver table is
refused.
"""

from __future__ import annotations

import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests import test_qemu_liveview
from tests.test_qemu_emmc import NATIVE_AVAILABLE, QEMU
from tools.research.qemu_boot_probe import Qmp
from tools.research.qemu_snapshot import save_live

RC1_TARGET = 0xF0180000 + 0x1110
RC1_CFGWIN = 0xBFE00000
MODEREAD = 0xF2915010
BASE = "sony-a7rm4a,crcdc-model=on,pcie-linkup=on,pcie-rootport=on,pcie-card-reader=on"
DUAL = BASE + ",pcie-card-reader-device=0x8750+0x8751"


@unittest.skipUnless(NATIVE_AVAILABLE, "Optional WSL/Linux sony-a6400 QEMU build absent")
class QemuA7rm4aCardReaderTests(unittest.TestCase):
    start_qtest = test_qemu_liveview.QemuLiveViewPipelineTests.start_qtest
    _stop_proc = test_qemu_liveview.QemuLiveViewPipelineTests._stop_proc
    qtest = test_qemu_liveview.QemuLiveViewPipelineTests.qtest

    def session(self, machine, *extra):
        proc, _ = self.start_qtest(machine, *extra)
        pending = [b""]
        return lambda text: self.qtest(proc, pending, text)

    def cfg(self, q, fn, offset=0):
        q(f"writel {RC1_TARGET:#x} {fn:#x}")
        return q(f"readl {RC1_CFGWIN + offset:#x}")

    def card(self, size=64 << 20):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "card.img"
        with path.open("wb") as handle:
            handle.truncate(size)
        return path

    def test_two_function_reader_answers_8750_and_8751(self) -> None:
        q = self.session(DUAL)
        self.assertEqual(self.cfg(q, 0), 0x87501217)
        self.assertTrue(self.cfg(q, 0, 0x0C) & 0x00800000, "function 0 multi-function bit")
        self.assertEqual(self.cfg(q, 1), 0x87511217)
        self.assertEqual(self.cfg(q, 1, 0x08), 0x08050101)
        self.assertEqual(self.cfg(q, 2), 0xFFFFFFFF)

    def test_default_reader_keeps_the_8520_contract(self) -> None:
        q = self.session(BASE)
        self.assertEqual(self.cfg(q, 0), 0x85201217)
        self.assertFalse(self.cfg(q, 0, 0x0C) & 0x00800000)
        self.assertEqual(self.cfg(q, 1), 0xFFFFFFFF)

    def test_fresh_restore_keeps_reader_configuration_and_bar_mappings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            card = Path(directory) / "card.qcow2"
            socket = card.with_suffix(".sock")
            subprocess.run([QEMU.with_name("qemu-img"), "create", "-f", "qcow2", card, "64M"],
                           check=True, capture_output=True)
            options = ("-drive", f"if=none,id=pcie-sd0,file={card},format=qcow2",
                       "-qmp", f"unix:{socket},server=on,wait=off", "-S")
            proc, _ = self.start_qtest(DUAL, *options)
            pending = [b""]
            bases = (0xE8000000, 0xE8002000)
            for fn, base in enumerate(bases):
                self.qtest(proc, pending, f"writel {RC1_TARGET:#x} {fn}")
                for offset, value in ((0x10, base), (0x14, base + 0x1000), (4, 2)):
                    self.qtest(proc, pending, f"writel {RC1_CFGWIN + offset:#x} {value:#x}")
                self.qtest(proc, pending, f"writel {base + 0x1020:#x} {0x1234 + fn:#x}")
            qmp = Qmp(socket, time.monotonic() + 30)
            try:
                save_live(qmp, "reader")
                qmp.quit(proc)
            finally:
                qmp.close()

            q = self.session(DUAL, *options, "-loadvm", "reader")
            self.assertEqual(q(f"readl {RC1_TARGET:#x}"), 1)
            for fn, base in enumerate(bases):
                self.assertEqual(self.cfg(q, fn, 0x10), base)
                self.assertEqual(self.cfg(q, fn, 0x14), base + 0x1000)
                self.assertNotEqual(q(f"readl {base + 0x40:#x}"), 0, "SDHCI capabilities")
                self.assertEqual(q(f"readl {base + 0x1020:#x}"), 0x1234 + fn)

    def test_an_id_outside_the_driver_table_is_refused(self) -> None:
        result = subprocess.run(
            [str(QEMU), "-M", BASE + ",pcie-card-reader-device=0x1234", "-display", "none"],
            capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pcie-card-reader-device must be", result.stderr)

    def test_card_detect_follows_the_slot_one_medium(self) -> None:
        q = self.session(DUAL, "-drive", f"if=none,id=pcie-sd0,format=raw,file={self.card()}")
        value = q(f"readl {MODEREAD:#x}")
        self.assertFalse(value & (1 << 24), "slot 1 card present (active low)")
        self.assertFalse(value & (1 << 25), "slot 1 writable")
        self.assertTrue(value & (1 << 26), "slot 2 empty")

    def test_empty_slot_one_reads_no_card(self) -> None:
        q = self.session(DUAL, "-drive", "if=none,id=pcie-sd0")
        value = q(f"readl {MODEREAD:#x}")
        self.assertTrue(value & (1 << 24))
        self.assertTrue(value & (1 << 26))
        self.assertTrue(value & (1 << 16), "no Memory Stick")

    def test_card_detect_follows_the_slot_two_medium(self) -> None:
        q = self.session(DUAL, "-drive", f"if=none,id=pcie-sd1,format=raw,file={self.card()}")
        value = q(f"readl {MODEREAD:#x}")
        self.assertFalse(value & (1 << 26), "slot 2 card present (active low)")
        self.assertFalse(value & (1 << 27), "slot 2 writable")
        self.assertTrue(value & (1 << 24), "slot 1 empty")

    def test_without_reader_drives_moderead_is_not_modelled(self) -> None:
        q = self.session(DUAL)
        self.assertEqual(q(f"readl {MODEREAD:#x}"), 0)


if __name__ == "__main__":
    unittest.main()
