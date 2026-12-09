"""E9607 cp-mtg-status: MTG status bit 28 of 0xF5410800 (read side of the RECV sync enable).

Hermetic part (always runs): the property is default on, the derivation is read-only, touches only
bit 28 of the word at 0x800 of the cp-pipe window, and only while bit 31 of 0xF5410A30 is set.
Real-QEMU part (A6700_QEMU_TESTS=1, QBIN with cp-mtg-status): register receipts over qtest, no guest
code runs.  Labels and evidence: artifacts/a6700-boot/analysis/notes/e9607/mtg_status.md.
"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_cp_run as cp

from project_paths import emulator_dir, emulators_location

if emulators_location()[1] == "in-tree":
    # The pre-split emulators/ copy in this repository is frozen; this module checks the current sources.
    raise unittest.SkipTest("needs a checkout of AlphaPrism-dev/emulators (docs/A6700_SESSION_SETUP.md section 0)")

ROOT = Path(__file__).resolve().parents[1]
CP = (emulator_dir("qemu-a6700") / "hw/arm/sony-a6700-cp.c").read_text(encoding="utf-8")
GATES = (ROOT / "artifacts/a6700-boot/gates/e9607_cp_gates.txt").read_text(encoding="utf-8")

PIPE_STATUS = 0xF5410800
PIPE_RECV_PERIOD = 0xF5410A30
ENABLE = 0x800DBF23      # bit 31 set, period word of the E9551 rung (row 0)
DISABLE = 0x000DBF23     # same period, enable clear
BIT28 = 1 << 28


def _body(signature: str) -> str:
    start = CP.index(signature)
    return CP[start:CP.index("\n}\n", start)]


class MtgStatusSourceTests(unittest.TestCase):
    def test_default_on_and_read_side_property(self):
        self.assertIn("bool mtg_status;", CP)
        self.assertIn('object_class_property_add_bool(oc, "cp-mtg-status", cp_get_mtg_status',
                      CP)
        self.assertIn("SONY_A6700_CP_MACHINE(obj)->mtg_status = true;", CP)
        flat = re.sub(r'"\s+"', "", CP)
        self.assertIn("(default: on (E9605 policy), =off for a control)",
                      flat[flat.index('"cp-mtg-status"'):flat.index('"cp-vph-sync", cp_get_vph_sync')])

    def test_derivation_touches_only_bit_28_of_the_status_word(self):
        body = _body("static uint32_t cp_mtg_status_derive(")
        self.assertIn("r->base != CP_MTG_PIPE_BASE || word != CP_MTG_STATUS_OFF", body)
        self.assertIn("r->r[CP_MTG_PERIOD_OFF >> 2] & BIT(31)", body)
        self.assertIn("v |= BIT(CP_MTG_STATUS_BIT);", body)
        self.assertEqual(CP.count("v |= BIT(CP_MTG_STATUS_BIT);"), 1)
        # the derivation never stores into the register file
        self.assertNotRegex(body, r"r->r\[[^\]]*\]\s*=[^=]")
        self.assertRegex(CP, r"#define CP_MTG_STATUS_BIT\s+28\b")
        self.assertRegex(CP, r"#define CP_MTG_STATUS_OFF\s+0x800\b")

    def test_read_path_only_and_flag_set_at_init(self):
        self.assertIn("v = cp_mtg_status_derive(s, off & ~3ULL, v);", _body("static uint64_t cp_regs_read("))
        self.assertNotIn("cp_mtg_status_derive", _body("static void cp_regs_write("))
        self.assertIn("cp_mtg_status_on = s->mtg_status;", CP)

    def test_gate_file_pins_the_continuation_gate(self):
        self.assertRegex(GATES, r"(?m)^E9607_CP_ISR_CONT_BC7332 abs bc7332 .*count=1")
        self.assertRegex(GATES, r"(?m)^E9606_CP_CC7AE_RET abs 1f592c")


class Qtest:
    """Minimal qtest driver (same protocol as test_a6700_cpjpeg_qtest.Qtest)."""

    def __init__(self, qbin, machine_opts, stderr_path):
        self.err = open(stderr_path, "w")
        self.p = subprocess.Popen(
            [str(qbin), "-M", machine_opts, "-accel", "qtest", "-qtest", "stdio",
             "-display", "none", "-serial", "null", "-monitor", "none", "-no-reboot"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True)

    def cmd(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        while True:
            out = self.p.stdout.readline()
            if not out:
                raise RuntimeError(f"qtest ended on {line!r}")
            out = out.strip()
            if out.startswith("OK") or out.startswith("FAIL"):
                return out

    def w32(self, addr, val):
        resp = self.cmd(f"writel 0x{addr:x} 0x{val & 0xFFFFFFFF:x}")
        if not resp.startswith("OK"):
            raise AssertionError(resp)

    def r32(self, addr):
        return int(self.cmd(f"readl 0x{addr:x}").split()[1], 16)

    def r8(self, addr):
        return int(self.cmd(f"readb 0x{addr:x}").split()[1], 16)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:  # pragma: no cover - teardown only
            self.p.kill()
        self.err.close()


@unittest.skipUnless(os.environ.get("A6700_QEMU_TESTS") == "1",
                     "real-QEMU receipts; set A6700_QEMU_TESTS=1 to run")
class MtgStatusQtest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def open(self, extra):
        err = Path(self.tmp.name) / "stderr.log"
        q = Qtest(cp.QBIN, f"sony-a6700-cp,cp-image={cp.DEFAULT_IMAGE}{extra}", err)
        self.addCleanup(q.close)
        return q

    def test_bit28_follows_the_recv_enable_and_other_bits_stay_plain(self):
        q = self.open("")
        q.w32(PIPE_RECV_PERIOD, DISABLE)
        self.assertEqual(q.r32(PIPE_STATUS), 0)
        q.w32(PIPE_STATUS, 0x5)                       # plain storage while the enable is clear
        self.assertEqual(q.r32(PIPE_STATUS), 0x5)
        q.w32(PIPE_RECV_PERIOD, ENABLE)
        self.assertEqual(q.r32(PIPE_STATUS), 0x5 | BIT28)
        self.assertEqual(q.r8(PIPE_STATUS + 3), 0x10)  # byte 3 carries bit 28 as bit 4
        q.w32(PIPE_RECV_PERIOD, DISABLE)
        self.assertEqual(q.r32(PIPE_STATUS), 0x5)      # back to the stored word

    def test_flag_off_control_keeps_plain_storage(self):
        q = self.open(",cp-mtg-status=off")
        q.w32(PIPE_RECV_PERIOD, ENABLE)
        self.assertEqual(q.r32(PIPE_STATUS), 0)
        self.assertEqual(q.r32(PIPE_RECV_PERIOD), ENABLE)


if __name__ == "__main__":
    unittest.main()
