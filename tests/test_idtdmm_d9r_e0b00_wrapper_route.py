"""D9R: how ILCE-6400 av-cam requests DMM unit 0xE0B00 (E2778).

E0847 showed that none of the 33 direct ``AllocNew`` ``0x63940284`` call sites
in ILCE-6400 2.00 av-cam passes ``0xE0B00`` as an immediate or PC literal, and
left parameter paths open. This test closes the question for this image:

* **Static.** Of the 47 direct call sites of the C++ wrapper ``0x63940be4``
  (E0871), exactly four load ``r1 = 0xE0B00`` from a PC literal. The wrapper
  passes its ``r1`` to ``AllocNew`` at ``0x63940bfa``, one of the 33 direct
  sites, as ``r0``. No other direct site loads the value.
* **Replay.** On the accepted 7-binary VM of
  ``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`` (via the D1B
  builder), the wrapper called with each site's argument set reaches the real
  ``dmm.ko``, which grants a 0x1000-byte block. Repeated grants step by 0x1000;
  the 33rd without a free fails and the wrapper logs the dmm code -1 with the
  unit (the E0796/E0864 ``ERR_DMM`` line), returning -4.

Declared inputs: the wrapper's ``this`` object is zeroed scratch memory; the
flag of site ``0x6392bf7e`` comes from the caller's ``r5`` and is replayed as 0
and 1. Skips without Unicorn or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import struct
import unittest
from collections import Counter

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tests import test_idtdmm_d1a_idt_block_handoff as handoff
from tests import test_idtdmm_d1b_seven_binary_register as d1b

UNIT = 0xE0B00
ALLOCNEW = 0x63940284
WRAPPER = 0x63940BE4
WRAPPER_ALLOCNEW_SITE = 0x63940BFA
LOG = 0x6393FF0C
ERR_FORMAT = 0x63F1E1B5      # the wrapper's AllocNew error format string
RULE = 5

# site -> (pc-relative ldr of r1, literal address, count r2, flag r3)
WRAPPER_SITES = {
    0x638F2BDA: (0x638F2BD8, 0x638F2BFC, 0x11, 0),
    0x638F2BF4: (0x638F2BF2, 0x638F2BFC, 0x11, 0),
    0x638F2C22: (0x638F2C20, 0x638F2C5C, 0x1, 0),
    0x6392BF7E: (0x6392BF78, 0x6392C060, 0x1, None),   # flag from the caller's r5
}
FIRST_GRANT = (0x0403, UNIT, 0x1096C700, 0x1000)
SLOTS = 32
LIVE_QEMU_PA = 0x10971700    # E0870 /proc/udm/dmm_units row for 0xE0B00


def _image() -> bytes:
    return (s2d._find_extracted_tar_root() / "0700_part_image/dev/nflasha3_unpacked/av-cam.bin").read_bytes()


def _pc_literal(img: bytes, ldr_va: int) -> tuple[int, int, int]:
    """Decode a Thumb-1 ``ldr rD, [pc, #imm8*4]``: (rD, literal address, value)."""
    (op,) = struct.unpack_from("<H", img, ldr_va - s2d.ORIL_BASE)
    if op >> 11 != 0b01001:
        raise ValueError(f"not a Thumb ldr literal at {ldr_va:#x}")
    lit = ((ldr_va + 4) & ~3) + (op & 0xFF) * 4
    return (op >> 8) & 7, lit, struct.unpack_from("<I", img, lit - s2d.ORIL_BASE)[0]


def _new_vm():
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2

    _helper, (mu, call_fn, _fns, stub_hits, _sends, _reg), ext_rev = d1b._build_vm()
    rec = {"imports": [], "allocnew": [], "logs": []}
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: rec["imports"].append(ext_rev[a & ~3]) if (a & ~3) in ext_rev else None,
                begin=0x01F80000, end=0x01F81FFF)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: rec["allocnew"].append(
        (u.reg_read(UC_ARM_REG_R0), (u.reg_read(UC_ARM_REG_LR) & ~1) - 4)), begin=ALLOCNEW, end=ALLOCNEW)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: rec["logs"].append(
        tuple(u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))), begin=LOG, end=LOG)

    def alloc(obj: int, count: int, flag: int) -> dict:
        for v in rec.values():
            v.clear()
        stub_hits.clear()
        mu.mem_write(obj, b"\0" * 0x40)
        ret = call_fn(WRAPPER | 1, obj, UNIT, count, flag, stack4=RULE)
        handle_word, unit, pa, size = struct.unpack("<4I", bytes(mu.mem_read(obj, 16)))
        return {"ret": ret, "grant": (handle_word & 0xFFFF, unit, pa, size), "handle_word": handle_word,
                "imports": Counter(rec["imports"]), "allocnew": list(rec["allocnew"]),
                "logs": list(rec["logs"]), "stub_hits": list(stub_hits)}

    return alloc


class TestIdtdmmD9rE0b00WrapperRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.img = _image()
        cls.callers = handoff._direct_callers(cls.img, s2d.ORIL_BASE, {ALLOCNEW, WRAPPER})
        cls.per_site = {}
        for site, (_ldr, _lit, count, flag) in WRAPPER_SITES.items():
            for f in ((0, 1) if flag is None else (flag,)):
                cls.per_site[(site, f)] = _new_vm()(s2d.SCRATCH + 0x1E000, count, f)
        alloc = _new_vm()
        cls.series = [alloc(s2d.SCRATCH + 0x1E000 + 0x40 * (i % 8), 1, 0) for i in range(SLOTS + 1)]

    def test_site_counts(self):
        self.assertEqual(len(self.callers[ALLOCNEW]), 33)
        self.assertEqual(len(self.callers[WRAPPER]), 47)
        self.assertIn(WRAPPER_ALLOCNEW_SITE, self.callers[ALLOCNEW])

    def test_exactly_four_wrapper_sites_load_the_unit(self):
        found = {}
        for site in self.callers[WRAPPER]:
            for back in range(2, 0x20, 2):
                try:
                    reg, lit, value = _pc_literal(self.img, site - back)
                except ValueError:
                    continue
                if reg == 1 and value == UNIT:
                    found[site] = (site - back, lit)
                    break
        self.assertEqual(found, {s: v[:2] for s, v in WRAPPER_SITES.items()})

    def test_no_direct_site_loads_the_unit(self):
        for site in self.callers[ALLOCNEW]:
            for back in range(2, 0x30, 2):
                try:
                    _reg, _lit, value = _pc_literal(self.img, site - back)
                except ValueError:
                    continue
                self.assertNotEqual(value, UNIT, hex(site))

    def test_no_immediate_encoding_of_the_unit(self):
        # 0xE0B00 is not a Thumb-2 modified immediate, and no movw #0xb00 /
        # movt #0xe exists anywhere in the image: code can only hold it as a
        # PC literal (the site scans decode the literal loads near each call).
        self.assertFalse(any(((UNIT << r | UNIT >> (32 - r)) & 0xFFFFFFFF) < 0x100 for r in range(32)))

        def imm16(h1: int, h2: int) -> int:
            return ((h1 & 0xF) << 12) | ((h1 >> 10 & 1) << 11) | ((h2 >> 12 & 7) << 8) | (h2 & 0xFF)

        found = []
        for i in range(0, len(self.img) - 3, 2):
            h1, h2 = struct.unpack_from("<HH", self.img, i)
            if h2 >> 15:
                continue
            if (h1 & 0xFBF0) == 0xF240 and imm16(h1, h2) == UNIT & 0xFFFF:
                found.append(("movw", s2d.ORIL_BASE + i))
            elif (h1 & 0xFBF0) == 0xF2C0 and imm16(h1, h2) == UNIT >> 16:
                found.append(("movt", s2d.ORIL_BASE + i))
        self.assertEqual(found, [])

    def test_each_site_argument_set_is_granted_by_dmm_ko(self):
        for key, run in self.per_site.items():
            self.assertEqual(run["ret"], 0, key)
            self.assertEqual(run["grant"], FIRST_GRANT, key)
            self.assertEqual(run["allocnew"], [(UNIT, WRAPPER_ALLOCNEW_SITE)], key)
            self.assertEqual(run["stub_hits"], [], key)
            self.assertEqual(run["logs"], [], key)
            self.assertEqual(run["imports"], Counter({"__memzero": 9, "memset": 9, "memcpy": 6,
                                                      "hwtimer_read_clock_cpu": 5, "_raw_spin_lock": 2,
                                                      "_raw_spin_unlock": 2}), key)

    def test_grants_step_by_one_block(self):
        grants = [run["grant"] for run in self.series[:SLOTS]]
        self.assertEqual(grants, [(0x0403 + i, UNIT, 0x1096C700 + 0x1000 * i, 0x1000) for i in range(SLOTS)])
        # Cross-check: the live QEMU row's PA is a block of this series.
        self.assertEqual(grants[5][2], LIVE_QEMU_PA)

    def test_unfreed_grants_run_out_with_the_err_dmm_log(self):
        last = self.series[SLOTS]
        self.assertEqual(last["ret"], 0xFFFFFFFC)        # wrapper returns -4
        self.assertEqual(last["grant"], (0, 0, 0, 0))
        self.assertEqual(last["logs"], [(ERR_FORMAT, 0xFFFFFFFF, UNIT)])  # dmm code -1, unit
        self.assertEqual(last["allocnew"], [(UNIT, WRAPPER_ALLOCNEW_SITE)])
        self.assertEqual(last["stub_hits"], [])


if __name__ == "__main__":
    unittest.main()
