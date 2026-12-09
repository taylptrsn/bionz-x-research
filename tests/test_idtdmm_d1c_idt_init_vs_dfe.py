"""D1C: IDT init and the DFE Denali low-power wait are independent (E2775).

Replays two original ILCE-6400 2.00 av-cam routines on the accepted 7-binary
VM of ``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`` (via the
D1B test's builder):

* ``IDT_Init`` ``0x63b41184``. It gets the image address from Backup
  (``0x63b4114c`` -> ``0x635dd754(0x00fa0074)``), maps it with the kernel's
  conversion (``0x635dd834``) and checks ``word[0] & 0xffff == 0x3d``
  (``0x63b41158``).
* ``pollingWait_Denali_060`` ``0x63782a50(id, field)``. It reads Denali
  ``0xFC01C060`` through FE-DMAC channel 5 and waits until bits 21:16 equal
  ``field``, or logs a timeout after ``0x1E8481`` timer ticks. Its only
  caller, ``0x63783788``, passes ``(1, 0x240000)``.

Declared inputs and models (none is firmware):

* the IDT image: ``sabin/idt_cam.bin`` written at the mapped address, or
  absent (zero memory);
* the Denali ``+0x060`` word;
* the timer ``0xF3C300E0``: a counter advancing by ``TIMER_STEP`` per read;
* FE-DMAC: on a start write to ``+0x10`` the transfer is copied at once and
  ``+0x14`` reports status 5 (success). Source and destination bus addresses
  are mapped to CPU addresses by ``+0xFB000000``, the firmware's own pairing
  (it sets destination ``0x0103BFF0`` and reads the result at ``0xFC03BFF0``).

Skips without Unicorn or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import hashlib
import itertools
import struct
import unittest

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tests import test_idtdmm_d1b_seven_binary_register as d1b

IDT_CAM_SHA256 = "d21e2c0b6b87f49f70ccf451781093037db8093b5a378587ec0029a16dcaef92"
IDT_CAM_REL = "0700_part_image/dev/nflasha3_unpacked/sabin/idt_cam.bin"

IDT_INIT = 0x63B41184
IDT_PA_GETTER = 0x63B4114C
IDT_CHECK = 0x63B41158
PA_TO_VA = 0x635DD834
DENALI_060_WAIT = 0x63782A50
LOG = 0x6393FF0C           # IMG log (format string, args)
INIT_NG_LOG = 0x637645E0   # IDT log used for "Init NG : address = %x"
ERROR_REPORT = 0x63D404A4
IDT_CONFIG = 0x63D4E228

IDT_PA = 0x20152000
IDT_VA = 0x80152000
DENALI_060 = 0xFC01C060
TIMER = 0xF3C300E0
TIMER_STEP = 0x10000
FEDMAC_LO, FEDMAC_HI = 0xFC01D000, 0xFC01D0FF
BUS_TO_CPU = 0xFB000000
DMA_RESULT = 0xFC03BFF0  # CPU view of the channel-5 destination 0x0103BFF0

WAIT_ARGS = (1, 0x240000)   # from the only caller, 0x63783788
DENALI_INPUTS = {"ready": 0x00240000, "not_ready": 0x00000000}
DFE_WINDOWS = ((0xFC01C000, 0xFC03FFFF), (TIMER, TIMER + 3))


def _string(mu, va: int) -> str:
    return bytes(mu.mem_read(va, 96)).split(b"\0", 1)[0].decode("ascii", "replace")


def _scenario(idt_present: bool, denali: str, wait_first: bool) -> dict:
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2

    helper, (mu, call_fn, _fns, stub_hits, _sends, _reg), ext_rev = d1b._build_vm()
    word = lambda va: struct.unpack("<I", bytes(mu.mem_read(va, 4)))[0]  # noqa: E731
    image = (s2d._find_extracted_tar_root() / IDT_CAM_REL).read_bytes()
    if idt_present:
        mu.mem_write(IDT_VA, image)
    mu.mem_write(DENALI_060, struct.pack("<I", DENALI_INPUTS[denali]))

    events: list[tuple] = []
    reads: list[int] = []
    imports: list[str] = []
    clock = [0]

    def on_timer(u, _acc, _addr, _size, _value, _d):
        clock[0] += TIMER_STEP
        u.mem_write(TIMER, struct.pack("<I", clock[0] & 0xFFFFFFFF))

    def on_fedmac(u, _acc, addr, _size, value, _d):
        # Channel ch: ctrl 0xFC01D010+ch*0x10, cfg/status +4, src +8, dst +0xC.
        if addr < FEDMAC_LO + 0x10 or addr & 0xF or not value & 0x80000000:
            return
        words = (value & 0xFFFF) + 1
        src = (word(addr + 0x8) + BUS_TO_CPU) & 0xFFFFFFFF
        dst = (word(addr + 0xC) + BUS_TO_CPU) & 0xFFFFFFFF
        u.mem_write(dst, bytes(u.mem_read(src, 4 * words)))
        u.mem_write(addr + 0x4, struct.pack("<I", (word(addr + 0x4) & ~0x70000) | 0x50000))
        events.append(("dma", src, dst, words))

    def args(u):
        return [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)]

    mu.hook_add(UC_HOOK_MEM_READ, on_timer, begin=TIMER, end=TIMER + 3)
    mu.hook_add(UC_HOOK_MEM_WRITE, on_fedmac, begin=FEDMAC_LO, end=FEDMAC_HI)
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: imports.append(ext_rev[a & ~3]) if (a & ~3) in ext_rev else None,
                begin=0x01F80000, end=0x01F81FFF)
    for kaddr in d1b.FORCED_KERNEL_RETURNS:
        mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: imports.append(f"forced:{a:#x}"), begin=kaddr, end=kaddr)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: events.append(("log", _string(u, args(u)[0]), args(u)[1])),
                begin=LOG, end=LOG)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: events.append(("init_ng", args(u)[1])),
                begin=INIT_NG_LOG, end=INIT_NG_LOG)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: events.append(("error", *args(u))),
                begin=ERROR_REPORT, end=ERROR_REPORT)
    mu.hook_add(UC_HOOK_CODE, lambda u, *_: events.append(("idt_config", *args(u)[:2])),
                begin=IDT_CONFIG, end=IDT_CONFIG)
    mu.hook_add(UC_HOOK_MEM_READ, lambda _u, _a, addr, *_: reads.append(addr),
                begin=IDT_VA, end=IDT_VA + len(image) - 1)
    for lo, hi in DFE_WINDOWS:
        mu.hook_add(UC_HOOK_MEM_READ, lambda _u, _a, addr, *_: reads.append(addr), begin=lo, end=hi)

    def run(name: str, fn: int, *regs: int) -> dict:
        events.clear()
        reads.clear()
        imports.clear()
        stub_hits.clear()
        ret = call_fn(fn | 1, *regs)
        return {"ret": ret, "events": list(events), "reads": sorted(set(reads)),
                "stub_hits": list(stub_hits), "imports": list(imports)}

    steps = [("idt_init", IDT_INIT, ()), ("denali_060_wait", DENALI_060_WAIT, WAIT_ARGS)]
    if wait_first:
        steps.reverse()
    out = {"helper": helper, "image": image}
    out["pa_lookup"] = run("pa", IDT_PA_GETTER)
    out["pa"] = out["pa_lookup"]["ret"]
    out["va_lookup"] = run("va", PA_TO_VA, out["pa"])
    out["va"] = out["va_lookup"]["ret"]
    for name, fn, regs in steps:
        out[name] = run(name, fn, *regs)
    return out


def _in(addr: int, lo: int, hi: int) -> bool:
    return lo <= addr <= hi


class TestIdtdmmD1cIdtInitVsDfe(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.runs = {
            key: _scenario(*key)
            for key in itertools.product((False, True), DENALI_INPUTS, (False, True))
        }

    def test_input_identity(self):
        any_run = next(iter(self.runs.values()))
        self.assertEqual(hashlib.sha256(any_run["image"]).hexdigest(), IDT_CAM_SHA256)
        self.assertEqual(hashlib.sha256(any_run["helper"].img).hexdigest(), d1b.AVCAM_SHA256)

    def test_image_address_comes_from_backup_and_the_kernel(self):
        for run in self.runs.values():
            self.assertEqual((run["pa"], run["va"]), (IDT_PA, IDT_VA))

    def test_no_slot_stubs(self):
        for key, run in self.runs.items():
            for name in ("pa_lookup", "va_lookup", "idt_init", "denali_060_wait"):
                self.assertEqual(run[name]["stub_hits"], [], (key, name))

    def test_harness_served_imports_are_exactly_declared(self):
        # backup.ko's read lock (no-ops in the single-threaded VM) and the log
        # timestamp clock (harness returns 0); nothing else is served.
        from collections import Counter

        lock = {"rt_down_read": 1, "rt_up_read": 1}
        log_clock = {"hwtimer_read_clock_cpu": 2}
        for (idt_present, denali, order), run in self.runs.items():
            key = (idt_present, denali, order)
            self.assertEqual(Counter(run["pa_lookup"]["imports"]), lock, key)
            self.assertEqual(run["va_lookup"]["imports"], [], key)
            self.assertEqual(Counter(run["idt_init"]["imports"]),
                             lock if idt_present else {**lock, **log_clock}, key)
            self.assertEqual(Counter(run["denali_060_wait"]["imports"]),
                             {} if denali == "ready" else log_clock, key)

    def test_idt_init_outcome_follows_the_image_only(self):
        absent = [("init_ng", IDT_PA), ("error", 6, 0, 7)]
        present = [("idt_config", 13, 0), ("idt_config", 14, 0), ("idt_config", 15, 0),
                   ("idt_config", 16, 0), ("idt_config", 13, 2), ("idt_config", 13, 3),
                   ("idt_config", 14, 2), ("idt_config", 15, 2), ("idt_config", 16, 2)]
        for (idt_present, _denali, _order), run in self.runs.items():
            self.assertEqual(run["idt_init"]["events"], present if idt_present else absent)
            self.assertEqual(run["idt_init"]["ret"], 0)

    def test_idt_init_reads_only_the_image_header_word(self):
        for key, run in self.runs.items():
            self.assertEqual(run["idt_init"]["reads"], [IDT_VA], key)

    def test_wait_outcome_follows_the_denali_word_only(self):
        for (_idt, denali, _order), run in self.runs.items():
            events = run["denali_060_wait"]["events"]
            logs = [e for e in events if e[0] == "log"]
            dmas = [e for e in events if e[0] == "dma"]
            self.assertTrue(dmas)
            self.assertTrue(all(e[1:] == (DENALI_060, DMA_RESULT, 1) for e in dmas))
            if denali == "ready":
                self.assertEqual(logs, [])
                self.assertEqual(len(dmas), 1)
            else:
                self.assertEqual(logs, [("log", "IMG:pollingWait_Denali_060 : polling timeout. ID=%d", 1)])

    def test_wait_never_reads_the_idt_image(self):
        for key, run in self.runs.items():
            reads = run["denali_060_wait"]["reads"]
            self.assertFalse([a for a in reads if _in(a, IDT_VA, IDT_VA + 0x2B18F)], key)
            # The CPU sees the Denali word only through the DMA result word.
            self.assertNotIn(DENALI_060, reads)
            self.assertIn(DMA_RESULT, reads)
            self.assertIn(TIMER, reads)

    def test_outcomes_do_not_depend_on_the_other_side_or_order(self):
        def idt(key):
            r = self.runs[key]["idt_init"]
            return r["ret"], r["events"], r["reads"]

        def wait(key):
            r = self.runs[key]["denali_060_wait"]
            return r["ret"], r["events"]

        for idt_present, denali, order in self.runs:
            for other_denali, other_order in itertools.product(DENALI_INPUTS, (False, True)):
                self.assertEqual(idt((idt_present, denali, order)),
                                 idt((idt_present, other_denali, other_order)))
            for other_idt, other_order in itertools.product((False, True), (False, True)):
                self.assertEqual(wait((idt_present, denali, order)),
                                 wait((other_idt, denali, other_order)))


if __name__ == "__main__":
    unittest.main()
