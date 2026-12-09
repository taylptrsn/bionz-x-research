"""D1A: av-cam hands idt_cam.bin to the IDT block whole (E2777).

Replays the original ILCE-6400 2.00 ``IDT_Init`` ``0x63b41184`` on the accepted
7-binary VM of ``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py``
(via the D1B test's builder) and records every CPU access to the register page
``0xF3030000..0xF3031FFF`` and to the image.

After a passing header check, ``IDT_Init`` calls ``0x63cd2e04`` with the
image's physical address. That reaches ``0x63779354``, which programs the block
at ``0xF3030000``: ``+0x04`` bit 0 cleared, ``+0x00`` bit 0 set, ``+0x08`` =
``0x80000000``, ``+0x30`` = the image PA (setter ``0x63779288``), ``+0x04``
bit 0 set. av-cam then clears ``+0x1000..+0x17FC`` and writes the
per-channel words ``+0x104..+0x608``. It never reads the image beyond word 0
and never reads a status register of the block.

Declared inputs: the image is written at its mapped address (or absent), and
one scenario patches the Backup preset word ``0xB4DC0`` (E2776) to move it.
The page is plain VM memory; no register behaviour is modelled.

Skips without Unicorn or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import struct
import unittest
from collections import Counter

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tests import test_idtdmm_d1a_idt_load_pa as d1a
from tests import test_idtdmm_d1b_seven_binary_register as d1b
from tests import test_idtdmm_d1c_idt_init_vs_dfe as d1c

PAGE_LO, PAGE_HI = 0xF3030000, 0xF3031FFF
CLEAR_LO, CLEAR_HI = 0x1000, 0x17FC          # page offsets cleared word by word
PATCHED_PA = 0x21000000

HANDOFF = 0x63CD2E04          # b.w 0x63779354; only caller 0x63b4122a (IDT_Init)
PROGRAM = 0x63779354
PA_SETTER = 0x63779288        # str r0, [0xF3030030]
CLEAR_STORE = 0x637792EE      # str.w r1, [r2, r3, lsl #2], 0x200 words

# (kind, page offset, value or None, PC) for every access outside the clear.
EXPECTED_PROGRAM = [
    ("R", 0x04, None, 0x63779262), ("W", 0x04, 0x0, 0x63779268),
    ("R", 0x00, None, 0x63779252), ("W", 0x00, 0x1, 0x63779258),
    ("W", 0x08, 0x80000000, 0x63779272),
    ("W", 0x30, "PA", 0x6377928A),
    ("R", 0x04, None, 0x63779262), ("W", 0x04, 0x1, 0x63779268),
]
EXPECTED_CHANNELS = [
    ("W", 0x104, 0xFF, 0x63778E72), ("W", 0x144, 0xFF, 0x63778E96),
    ("W", 0x204, 0xFF, 0x63778EBA), ("W", 0x304, 0xFF, 0x63778EDE),
    ("W", 0x404, 0xFF, 0x63778F02), ("W", 0x504, 0xFF, 0x63778F26),
    ("W", 0x604, 0xFF, 0x63778F4A),
    ("W", 0x108, 0x0, 0x63778E8A), ("W", 0x148, 0x0, 0x63778EAE),
    ("W", 0x208, 0x0, 0x63778ED2), ("W", 0x308, 0x0, 0x63778EF6),
    ("W", 0x408, 0x0, 0x63778F1A), ("W", 0x508, 0x0, 0x63778F3E),
    ("W", 0x608, 0x0, 0x63778F62),
]


def _scenario(present: bool, pa: int) -> dict:
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_PC

    helper, (mu, call_fn, _fns, stub_hits, _sends, _reg), ext_rev = d1b._build_vm()
    image = (s2d._find_extracted_tar_root() / d1c.IDT_CAM_REL).read_bytes()
    if pa != d1c.IDT_PA:
        mu.mem_write(d1a.PRESET_VA + d1a.PRESET_OFFSET, struct.pack("<I", pa))
    va = pa + 0x60000000
    if present:
        mu.mem_write(va, image)

    page: list[tuple] = []
    image_reads: list[int] = []
    imports: list[str] = []
    entered: list[int] = []
    pc = lambda u: u.reg_read(UC_ARM_REG_PC)  # noqa: E731
    mu.hook_add(UC_HOOK_MEM_WRITE,
                lambda u, _a, addr, _s, value, _d: page.append(("W", addr - PAGE_LO, value & 0xFFFFFFFF, pc(u))),
                begin=PAGE_LO, end=PAGE_HI)
    mu.hook_add(UC_HOOK_MEM_READ,
                lambda u, _a, addr, *_: page.append(("R", addr - PAGE_LO, None, pc(u))),
                begin=PAGE_LO, end=PAGE_HI)
    mu.hook_add(UC_HOOK_MEM_READ, lambda _u, _a, addr, *_: image_reads.append(addr),
                begin=va, end=va + len(image) - 1)
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: imports.append(ext_rev[a & ~3]) if (a & ~3) in ext_rev else None,
                begin=0x01F80000, end=0x01F81FFF)
    for addr in (HANDOFF, PROGRAM, PA_SETTER):
        mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: entered.append(a), begin=addr, end=addr)

    stub_hits.clear()
    ret = call_fn(d1c.IDT_INIT | 1)
    return {"ret": ret, "page": page, "image_reads": sorted(set(image_reads)), "va": va,
            "imports": Counter(imports), "entered": entered, "stub_hits": list(stub_hits)}


def _direct_callers(img: bytes, base: int, targets: set[int]) -> dict[int, list[int]]:
    """Thumb-2 BL / BLX / B.W (T4) sites in ``img`` whose target is in ``targets``."""
    out: dict[int, list[int]] = {t: [] for t in targets}
    for i in range(0, len(img) - 3, 2):
        h1, h2 = struct.unpack_from("<HH", img, i)
        if h1 >> 11 != 0b11110 or not h2 >> 15 & 1:
            continue
        kind = h2 >> 12 & 5
        if kind not in (5, 4, 1):
            continue
        s = h1 >> 10 & 1
        i1 = 1 ^ ((h2 >> 13 & 1) ^ s)
        i2 = 1 ^ ((h2 >> 11 & 1) ^ s)
        off = (s << 24) | (i1 << 23) | (i2 << 22) | ((h1 & 0x3FF) << 12) | ((h2 & 0x7FF) << 1)
        if s:
            off -= 1 << 25
        target = base + i + 4 + off
        if kind == 4:
            target &= ~3
        if target in out:
            out[target].append(base + i)
    return out


class TestIdtdmmD1aIdtBlockHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.runs = {
            "present": _scenario(True, d1c.IDT_PA),
            "absent": _scenario(False, d1c.IDT_PA),
            "patched": _scenario(True, PATCHED_PA),
        }

    def _split(self, run):
        clear = [e for e in run["page"] if e[0] == "W" and CLEAR_LO <= e[1] <= CLEAR_HI]
        rest = [e for e in run["page"] if e not in clear]
        return clear, rest

    def test_no_slot_stubs_and_declared_imports(self):
        for name, run in self.runs.items():
            self.assertEqual(run["stub_hits"], [], name)
            self.assertEqual(run["ret"], 0, name)
        lock = Counter({"rt_down_read": 1, "rt_up_read": 1})
        self.assertEqual(self.runs["present"]["imports"], lock)
        self.assertEqual(self.runs["patched"]["imports"], lock)
        # Absent image: the Init NG log path also reads the log clock twice.
        self.assertEqual(self.runs["absent"]["imports"], lock + Counter({"hwtimer_read_clock_cpu": 2}))

    def test_image_is_handed_over_by_address(self):
        for name, pa in (("present", d1c.IDT_PA), ("patched", PATCHED_PA)):
            run = self.runs[name]
            self.assertEqual(run["entered"], [HANDOFF, PROGRAM, PA_SETTER], name)
            _clear, rest = self._split(run)
            expected = [(k, o, pa if v == "PA" else v, p) for k, o, v, p in EXPECTED_PROGRAM]
            self.assertEqual(rest, expected + EXPECTED_CHANNELS, name)

    def test_cpu_reads_only_the_header_word(self):
        for name in ("present", "patched"):
            run = self.runs[name]
            self.assertEqual(run["image_reads"], [run["va"]], name)

    def test_no_status_read_or_wait(self):
        for name in ("present", "patched"):
            reads = {e[1] for e in self.runs[name]["page"] if e[0] == "R"}
            self.assertEqual(reads, {0x00, 0x04}, name)

    def test_register_bank_is_cleared_after_start(self):
        run = self.runs["present"]
        clear, _rest = self._split(run)
        self.assertEqual(clear, [("W", off, 0, CLEAR_STORE) for off in range(CLEAR_LO, CLEAR_HI + 4, 4)])
        start = run["page"].index(("W", 0x04, 0x1, 0x63779268))
        self.assertLess(start, run["page"].index(clear[0]))
        # This bank holds the D1B registers +0x159C and +0x17C4 (E2774).
        self.assertIn(("W", 0x17C4, 0, CLEAR_STORE), clear)
        self.assertIn(("W", 0x159C, 0, CLEAR_STORE), clear)

    def test_absent_image_never_touches_the_block(self):
        run = self.runs["absent"]
        self.assertEqual(run["page"], [])
        self.assertEqual(run["entered"], [])

    def test_pa_setter_has_one_direct_call_chain(self):
        img = (s2d._find_extracted_tar_root() / "0700_part_image/dev/nflasha3_unpacked/av-cam.bin").read_bytes()
        callers = _direct_callers(img, s2d.ORIL_BASE, {PA_SETTER, PROGRAM, HANDOFF})
        self.assertEqual(callers, {PA_SETTER: [0x6377938A], PROGRAM: [HANDOFF], HANDOFF: [0x63B4122A]})


if __name__ == "__main__":
    unittest.main()
