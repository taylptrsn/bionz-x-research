"""D1B: the IDT buffer-address register replayed on the 7-binary VM (E2774).

Reuses the accepted 7-binary linked harness of
``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`` (av-cam.bin,
vmlinux.bin, osal_uipc.ko, liro.ko, backup.ko, utimer.ko and dmm.ko, each
module's own init run first). av-cam's AllocUnitNew request goes through ORIL
slot 176 to the real ``dmm_direct_call``; ``dmm.ko``'s timer request goes
through the real ``osal_snd_sync_direct`` to the real ``utimer.ko``.
``stub_hits == []`` proves no ORIL slot stub was used.

What the harness itself serves on this path is recorded, not hidden:
``__memzero``, ``memset`` and ``memcpy`` (byte semantics), ``_raw_spin_lock``
and ``_raw_spin_unlock`` (no-ops, single-threaded), and
``hwtimer_read_clock_cpu`` (the hardware clock; the harness returns 0). The
clock is a declared input here: the replay runs with three clock behaviours
and the register outcome must not change.

Skips without Unicorn or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import hashlib
import struct
import unittest
from collections import Counter

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d

AVCAM_SHA256 = "90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e"
DMM_KO_SHA256 = "c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f"
DMMCONFIG_SHA256 = "3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd"

PAGE_LO, PAGE_HI = 0xF3030000, 0xF3031FFF
IDT_REG = 0xF30317C4
SIBLING_REG = 0xF303159C

IDT_WRITER = 0x63B3AA14
IDT_READER = 0x63B37F3C
SIBLING_WRITER = 0x63B3BC9C
GUARD = 0x643D1A48
COPY = 0x643D17D8

# Granted by the original dmm.ko allocator for units 0x20600 and 0x346.
IDT_BASE = 0x16796000
SIBLING_BASE = 0x17AE3000

TIMER_QUEUE = 0x910042
CLOCK = "hwtimer_read_clock_cpu"
# Every import the harness serves while the writer runs (name -> calls).
WRITER_IMPORTS = {
    "__memzero": 9, "memset": 8, "memcpy": 6, CLOCK: 5,
    "_raw_spin_lock": 2, "_raw_spin_unlock": 2,
}
SIBLING_IMPORTS = dict(WRITER_IMPORTS, memset=7)

# Declared clock inputs: the harness default (0), a fixed large value, and a
# counter that advances on every read.
CLOCK_MODES = ("harness_zero", "fixed", "counter")
FIXED_CLOCK = 0x0123456789ABCDEF
DMM_KO_BASE = 0x01200000  # where the harness loads dmm.ko
# Kernel addresses the harness forces to return 0; none may be reached here.
FORCED_KERNEL_RETURNS = (0x603C44B8, 0x60257EFC, 0x60256B78)


def _build_vm():
    """Build the accepted VM and also return the harness's import names."""
    cls = s2d.s1b_harness.OriginalFirmwareS1bLiroBackupCommandReplayTests
    original = cls.__dict__["_load_ko"]
    captured: dict[str, dict[int, str]] = {}

    def capture(mu, raw, base, ext_base, ext_dict, ext_rev):
        captured["rev"] = ext_rev
        return original.__func__(mu, raw, base, ext_base, ext_dict, ext_rev)

    s2d.TestAvcamS2dSevenBinaryTagsAndContracts.setUpClass()
    helper = s2d.TestAvcamS2dSevenBinaryTagsAndContracts()
    cls._load_ko = staticmethod(capture)
    try:
        vm = helper._build_seven_binary_vm()
    finally:
        cls._load_ko = original
    return helper, vm, captured["rev"]


def _replay(mode: str) -> dict:
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1

    helper, (mu, call_fn, uipc_fns, stub_hits, _sends, _reg), ext_rev = _build_vm()
    word = lambda va: struct.unpack("<I", bytes(mu.mem_read(va, 4)))[0]  # noqa: E731
    io: list[tuple[str, int, int]] = []
    imports: Counter = Counter()
    timer_sends: list[tuple[int, int]] = []
    ticks = [0]

    def on_import(u, addr, _size, _d):
        name = ext_rev.get(addr & ~3)
        if not name:
            return
        imports[name] += 1
        if name == CLOCK and mode != "harness_zero":
            # Runs after the harness's own hook, so this value is the one returned.
            ticks[0] += 1
            value = FIXED_CLOCK if mode == "fixed" else 1000 * ticks[0]
            u.reg_write(UC_ARM_REG_R0, value & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_R1, value >> 32)

    mu.hook_add(UC_HOOK_CODE, on_import, begin=0x01F80000, end=0x01F81FFF)
    for kaddr in FORCED_KERNEL_RETURNS:
        mu.hook_add(UC_HOOK_CODE, lambda _u, a, _s, _d: imports.update([f"forced:{a:#x}"]), begin=kaddr, end=kaddr)
    mu.hook_add(
        UC_HOOK_CODE,
        lambda u, _a, _s, _d: timer_sends.append(
            (u.reg_read(UC_ARM_REG_R0), word(u.reg_read(UC_ARM_REG_R1)))
        ),
        begin=uipc_fns["osal_snd_sync_direct"],
        end=uipc_fns["osal_snd_sync_direct"],
    )
    mu.hook_add(UC_HOOK_MEM_WRITE, lambda _u, _a, addr, _s, v, _d: io.append(("W", addr, v & 0xFFFFFFFF)),
                begin=PAGE_LO, end=PAGE_HI)
    mu.hook_add(UC_HOOK_MEM_READ, lambda u, _a, addr, _s, _v, _d: io.append(("R", addr, word(addr))),
                begin=PAGE_LO, end=PAGE_HI)

    def run(fn: int, r0: int = 0) -> dict:
        io.clear()
        stub_hits.clear()
        imports.clear()
        timer_sends.clear()
        ret = call_fn(fn | 1, r0)
        return {"ret": ret, "io": list(io), "stub_hits": list(stub_hits),
                "imports": dict(imports), "timer_sends": list(timer_sends)}

    report: dict = {"helper": helper, "runs": {}}
    mu.mem_write(GUARD, bytes(4))
    report["runs"]["writer_first"] = run(IDT_WRITER)
    report["copy_after"] = word(COPY)
    report["guard_after"] = word(GUARD)
    report["runs"]["writer_second"] = run(IDT_WRITER)
    out = s2d.SCRATCH + 0x1F000
    mu.mem_write(out, b"\xAA" * 8)
    report["runs"]["reader"] = run(IDT_READER, out)
    report["reader_out"] = word(out)
    report["runs"]["sibling_writer"] = run(SIBLING_WRITER)
    # How often the fixed clock value's low word sits in dmm.ko's own memory.
    dmm_mem = bytes(mu.mem_read(DMM_KO_BASE, 0x100000))
    report["clock_words_in_dmm"] = dmm_mem.count(struct.pack("<I", FIXED_CLOCK & 0xFFFFFFFF))
    return report


class TestIdtdmmD1bSevenBinaryRegister(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.reports = {mode: _replay(mode) for mode in CLOCK_MODES}
        cls.base = cls.reports["harness_zero"]

    def test_input_identities(self):
        helper = self.base["helper"]
        self.assertEqual(hashlib.sha256(helper.img).hexdigest(), AVCAM_SHA256)
        self.assertEqual(hashlib.sha256(helper.dmm_raw).hexdigest(), DMM_KO_SHA256)
        self.assertEqual(hashlib.sha256(helper.dmm_cfg).hexdigest(), DMMCONFIG_SHA256)

    def test_no_slot_stubs(self):
        for mode, report in self.reports.items():
            for name, run in report["runs"].items():
                self.assertEqual(run["stub_hits"], [], (mode, name))

    def test_timer_requests_reach_the_real_utimer(self):
        for name in ("writer_first", "sibling_writer"):
            self.assertEqual(self.base["runs"][name]["timer_sends"], [(TIMER_QUEUE, 0x20)] * 5, name)

    def test_harness_served_imports_are_exactly_declared(self):
        runs = self.base["runs"]
        self.assertEqual(runs["writer_first"]["imports"], WRITER_IMPORTS)
        self.assertEqual(runs["writer_second"]["imports"], {})
        self.assertEqual(runs["reader"]["imports"], {})
        self.assertEqual(runs["sibling_writer"]["imports"], SIBLING_IMPORTS)

    def test_writer_writes_granted_base_once(self):
        run = self.base["runs"]["writer_first"]
        self.assertEqual(run["ret"], 1)
        self.assertEqual(run["io"], [("W", IDT_REG, IDT_BASE)])
        self.assertEqual(self.base["copy_after"], IDT_BASE)
        self.assertEqual(self.base["guard_after"], 1)

    def test_second_call_is_a_no_op(self):
        run = self.base["runs"]["writer_second"]
        self.assertEqual(run["ret"], 1)
        self.assertEqual(run["io"], [])

    def test_reader_reads_the_register_back(self):
        run = self.base["runs"]["reader"]
        self.assertEqual(run["io"], [("R", IDT_REG, IDT_BASE)])
        self.assertEqual(self.base["reader_out"], IDT_BASE)

    def test_sibling_writes_its_unit_base(self):
        self.assertEqual(self.base["runs"]["sibling_writer"]["io"], [("W", SIBLING_REG, SIBLING_BASE)])

    def test_clock_value_reaches_dmm(self):
        # The supplied clock is really consumed (as dmm.ko timestamps), so the
        # independence check below is not vacuous.
        self.assertEqual(self.base["clock_words_in_dmm"], 0)
        self.assertEqual(self.reports["fixed"]["clock_words_in_dmm"], 4)

    def test_outcome_does_not_depend_on_the_clock(self):
        def outcome(report):
            return ({k: (r["ret"], r["io"]) for k, r in report["runs"].items()},
                    report["copy_after"], report["guard_after"], report["reader_out"])

        for mode in CLOCK_MODES[1:]:
            self.assertEqual(outcome(self.reports[mode]), outcome(self.base), mode)


if __name__ == "__main__":
    unittest.main()
