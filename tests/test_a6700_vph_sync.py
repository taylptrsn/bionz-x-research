"""Hermetic source pins for the E9598 opt-in ``cp-vph-sync`` (CP VPH vertical-sync source).

No QEMU, camera, USB or SD.  The behaviour is a co-sim receipt (E9598 notes); these tests pin
the default-off, no-synthesis and snapshot properties of the C source so a later edit cannot
silently weaken them.
"""

import re
import unittest
from pathlib import Path

from project_paths import emulator_dir, emulators_location

if emulators_location()[1] == "in-tree":
    # The pre-split emulators/ copy in this repository is frozen; this module checks the current sources.
    raise unittest.SkipTest("needs a checkout of AlphaPrism-dev/emulators (docs/A6700_SESSION_SETUP.md section 0)")

ROOT = Path(__file__).resolve().parents[1]
CP = (emulator_dir("qemu-a6700") / "hw/arm/sony-a6700-cp.c").read_text(encoding="utf-8")
GATES = (ROOT / "artifacts/a6700-boot/gates/e9598_cp_gates.txt").read_text(encoding="utf-8")


def _body(signature: str) -> str:
    start = CP.index(signature)
    return CP[start:CP.index("\n}\n", start)]


class VphSyncTests(unittest.TestCase):
    def test_default_on_and_needs_the_vph_window(self):
        self.assertIn("bool vph_sync;", CP)
        self.assertIn('"cp-vph-sync", cp_get_vph_sync, cp_set_vph_sync', CP)
        flat = re.sub(r'"\s+"', "", CP)
        # E9605: hardware model, default on; an explicit =on without the window still refuses
        self.assertIn("(default: on (E9605), =off for a control)",
                      flat[flat.index("unit-2 one-shot timers (INTID 0x2A)"):])
        self.assertIn("cp-vph-sync needs cp-vph-window=on", flat)

    def test_only_the_option_creates_state(self):
        self.assertIn("if (s->vph_sync) {\n            cp_vph_sync_create(", CP)
        self.assertIn("if (!m) {\n        return;\n    }", _body("static void cp_vph_written("))

    def test_period_and_clock_come_from_the_register(self):
        self.assertIn("#define CP_VPHS_CLK_HZ          27000000ULL /* [A] */", CP)
        self.assertIn("& 0x3FFFFFF) + 1", _body("static uint32_t cp_vphs_period_ns("))
        self.assertIn("BIT(31)", _body("static bool cp_vphs_enabled("))

    def test_pulse_sets_only_status_bits_of_matching_enabled_channels(self):
        body = _body("static void cp_vphs_event(")
        self.assertIn("m->u2[0x10 >> 2] & BIT(ch)", body)
        self.assertIn("m->u2[(0x40 >> 2) + ch] == in", body)
        self.assertIn("m->u2[(0x60 >> 2) + in] != 0", body)
        self.assertIn("m->u2[0x04 >> 2] |= hit;", body)
        # the model never writes a reply, a queue or guest RAM
        for forbidden in ("address_space_write", "cpu_physical_memory_write", "stl_p("):
            self.assertNotIn(forbidden, body)

    def test_lines_are_levels_and_status_clears_on_write_one(self):
        lines = _body("static void cp_vphs_update_lines(")
        self.assertIn("~m->u2[0x0C >> 2]", lines)
        self.assertIn("qemu_set_irq(m->irq_frc, frc != 0);", lines)
        self.assertIn("qemu_set_irq(m->irq_rtg, rtg != 0);", lines)
        wr = _body("static void cp_vphs_u2_written(")
        self.assertIn("m->u2[0x04 >> 2] &= ~m->u2[0x08 >> 2];", wr)
        self.assertIn("m->u2[0xF4 >> 2] &= ~m->u2[0xFC >> 2];", wr)

    def test_timer_count_fits_the_snapshot_helper_and_state_is_blob_only(self):
        create = _body("static void cp_vph_sync_create(")
        self.assertEqual(create.count("a6700_snap_timer("), 2)  # A6700_SNAP_MAX_TIMERS is 4
        self.assertIn('a6700_snap_register("cp-vph-sync"', create)
        struct = CP[CP.index("typedef struct CpVphSync {"):CP.index("} CpVphSync;")]
        self.assertNotIn("VMStateDescription", struct)

    def test_gates_pin_signatures(self):
        names = re.findall(r"^(E9598_\w+) abs ([0-9a-f]+) .*sig16 ([0-9a-f]{32}) count=1", GATES, re.M)
        self.assertGreaterEqual(len(names), 15)
        self.assertIn("E9598_CP_FRC_ISR_DISPATCH", [n[0] for n in names])


if __name__ == "__main__":
    unittest.main()
