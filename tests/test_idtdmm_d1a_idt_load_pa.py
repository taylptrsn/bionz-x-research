"""D1A: where idt_cam.bin is loaded and how av-cam maps it (E2776).

Replays the original ILCE-6400 2.00 address path of ``IDT_Init`` on the
accepted 7-binary VM of ``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py``
(via the D1B test's builder):

* ``0x63b4114c`` calls av-cam's ORIL thunk ``0x635dd754`` (service ``+0x2e0``)
  with Backup item ``0x00FA0074``. The thunk lands in ``backup.ko``, which reads
  the item from the Backup preset ``CX62600_UC2.bin``.
* ``0x63b41158`` calls the ORIL thunk ``0x635dd834`` (service ``+0x304``),
  which lands in vmlinux ``arch_phys_to_noncache`` ``0x6011f130`` (traced
  here; E0872 and E2775 called it "pa_to_va"). It accepts a PA only in the
  uncached ranges set by the memory limits.
* For comparison, ``arch_phys_to_va`` ``0x6011f1f4`` (reached through the
  ``+0x324`` thunk ``0x635dd888``) is a fixed map that ignores the limits.

The VM's memory limits are the ones the original ``parse_memrsv``
``0x60492d54`` derives from the ``memrsv=`` tokens of ``kemco.txt`` during the
VM build (E1965). No harness value is supplied on this path except the two
kernel calls already forced by the VM (printk and ``__backtrace`` on the
conversion error path) and ``backup.ko``'s read lock pair.

Skips without Unicorn or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import hashlib
import struct
import unittest
from collections import Counter

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tests import test_idtdmm_d1b_seven_binary_register as d1b
from tests import test_idtdmm_d1c_idt_init_vs_dfe as d1c

PRESET_SHA256 = "241c8521035bc9ff1edbe66cf3d42d81879a4bef8ff9e21cbfb84530a1446154"

BACKUP_THUNK = 0x635DD754    # ORIL +0x2e0, lands in backup.ko
NONCACHE_THUNK = 0x635DD834  # ORIL +0x304 -> arch_phys_to_noncache
BACKUP_ITEM = 0x00FA0074
BACKUP_KO_LO, BACKUP_KO_HI = 0x00400000, 0x004FFFFF
PRESET_VA = 0x61100000       # where the VM loads the preset
PRESET_OFFSET = 0xB4DC0      # the only preset word the lookup reads
PRESET_COPIES = (0xB4DC0, 0xB4DDC, 0xB4DF8)

ARCH_PHYS_TO_VA = 0x6011F1F4
ARCH_PHYS_TO_CACHE = 0x6011F07C
ARCH_PHYS_TO_NONCACHE = 0x6011F130
ARCH_PHYS_TO_CACHETYPE = 0x6011EF9C
LIMITS = 0x604D8CA0          # lim0, lim1, VA lim0, VA lim1
PRINTK, BACKTRACE = 0x603C44B8, 0x60256B78

IDT_PA, IDT_VA = d1c.IDT_PA, d1c.IDT_VA
IDT_SIZE = 0x2B190           # file size, equal to the image's own +0x18 word


def _word(mu, va: int) -> int:
    return struct.unpack("<I", bytes(mu.mem_read(va, 4)))[0]


def _replay() -> dict:
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

    helper, (mu, call_fn, _fns, stub_hits, _sends, _reg), ext_rev = d1b._build_vm()
    preset_len = len(helper.preset_raw)
    imports: list[str] = []
    entered: list[int] = []
    preset_reads: list[tuple[int, int]] = []
    kernel: list[int] = []

    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: imports.append(ext_rev[a & ~3]) if (a & ~3) in ext_rev else None,
                begin=0x01F80000, end=0x01F81FFF)
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: entered.append(a) if not entered else None,
                begin=BACKUP_KO_LO, end=BACKUP_KO_HI)
    mu.hook_add(UC_HOOK_MEM_READ, lambda _u, _a, addr, size, *_: preset_reads.append((addr - PRESET_VA, size)),
                begin=PRESET_VA, end=PRESET_VA + preset_len - 1)
    for addr in (ARCH_PHYS_TO_VA, ARCH_PHYS_TO_CACHE, ARCH_PHYS_TO_NONCACHE, PRINTK, BACKTRACE):
        mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: kernel.append(a), begin=addr, end=addr)

    def run(fn: int, *regs: int) -> dict:
        imports.clear()
        entered.clear()
        preset_reads.clear()
        kernel.clear()
        stub_hits.clear()
        ret = call_fn(fn, *regs)
        return {"ret": ret, "imports": Counter(imports), "entered": list(entered),
                "preset_reads": sorted(set(preset_reads)), "kernel": list(kernel),
                "stub_hits": list(stub_hits)}

    out: dict = {"helper": helper, "limits": struct.unpack("<4I", bytes(mu.mem_read(LIMITS, 16)))}
    out["lookup"] = run(BACKUP_THUNK | 1, BACKUP_ITEM)
    out["getter"] = run(d1c.IDT_PA_GETTER | 1)
    out["to_va"] = run(NONCACHE_THUNK | 1, IDT_PA)

    # Which preset copy is the source: patch each one alone.
    out["patched"] = {}
    for off in PRESET_COPIES:
        mu.mem_write(PRESET_VA + off, struct.pack("<I", 0x21000000))
        out["patched"][off] = run(BACKUP_THUNK | 1, BACKUP_ITEM)["ret"]
        mu.mem_write(PRESET_VA + off, struct.pack("<I", IDT_PA))

    # The conversion family on the first and last image byte and the pool edges.
    out["conv"] = {}
    for pa in (IDT_PA, IDT_PA + IDT_SIZE - 1, 0x13FFFFFF, 0x14000000, 0x3FFFFFFF, 0x40000000):
        out["conv"][pa] = {name: run(fn, pa) for name, fn in (
            ("to_va", ARCH_PHYS_TO_VA), ("cache", ARCH_PHYS_TO_CACHE),
            ("noncache", ARCH_PHYS_TO_NONCACHE), ("cachetype", ARCH_PHYS_TO_CACHETYPE))}

    # The same calls with the limits vmlinux.bin holds before parse_memrsv runs.
    mu.mem_write(LIMITS, struct.pack("<4I", 0x40000000, 0x90000000, 0xA0000000, 0xB0000000))
    out["to_va_image_limits"] = run(NONCACHE_THUNK | 1, IDT_PA)
    out["arch_to_va_image_limits"] = run(ARCH_PHYS_TO_VA, IDT_PA)
    out["cachetype_image_limits"] = run(ARCH_PHYS_TO_CACHETYPE, IDT_PA)
    return out


class TestIdtdmmD1aIdtLoadPa(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.r = _replay()

    def test_input_identity(self):
        helper = self.r["helper"]
        self.assertEqual(hashlib.sha256(helper.img).hexdigest(), d1b.AVCAM_SHA256)
        self.assertEqual(hashlib.sha256(helper.preset_raw).hexdigest(), PRESET_SHA256)
        image = (s2d._find_extracted_tar_root() / d1c.IDT_CAM_REL).read_bytes()
        self.assertEqual(hashlib.sha256(image).hexdigest(), d1c.IDT_CAM_SHA256)
        self.assertEqual(len(image), IDT_SIZE)
        self.assertEqual(struct.unpack_from("<I", image, 0x18)[0], IDT_SIZE)

    def test_no_slot_stubs(self):
        for name in ("lookup", "getter", "to_va", "to_va_image_limits", "arch_to_va_image_limits"):
            self.assertEqual(self.r[name]["stub_hits"], [], name)
        for pa, conv in self.r["conv"].items():
            for name, run in conv.items():
                self.assertEqual(run["stub_hits"], [], (hex(pa), name))

    def test_backup_item_gives_the_load_address(self):
        for name in ("lookup", "getter"):
            run = self.r[name]
            self.assertEqual(run["ret"], IDT_PA, name)
            self.assertEqual(run["entered"][:1], [0x00401038], name)  # backup.ko
            self.assertEqual(run["imports"], Counter({"rt_down_read": 1, "rt_up_read": 1}), name)

    def test_lookup_reads_one_preset_word(self):
        self.assertEqual(self.r["lookup"]["preset_reads"],
                         [(0x11, 1), (0x6DC, 1), (0x1D245, 1), (PRESET_OFFSET, 4)])
        self.assertEqual(struct.unpack_from("<I", self.r["helper"].preset_raw, PRESET_OFFSET)[0], IDT_PA)

    def test_address_follows_that_preset_word_only(self):
        self.assertEqual(self.r["patched"], {0xB4DC0: 0x21000000, 0xB4DDC: IDT_PA, 0xB4DF8: IDT_PA})

    def test_conversion_thunk_is_arch_phys_to_noncache(self):
        run = self.r["to_va"]
        self.assertEqual(run["ret"], IDT_VA)
        self.assertEqual(run["kernel"], [ARCH_PHYS_TO_NONCACHE])
        self.assertEqual(run["imports"], Counter())

    def test_limits_are_the_kemco_derived_ones(self):
        self.assertEqual(self.r["limits"], (0x14000000, 0x80000000, 0x74000000, 0xA0000000))

    def test_whole_image_lies_in_the_uncached_pool(self):
        conv = self.r["conv"]
        for pa in (IDT_PA, IDT_PA + IDT_SIZE - 1):
            got = {name: run["ret"] for name, run in conv[pa].items()}
            self.assertEqual(got, {"to_va": pa + 0x60000000, "cache": 0,
                                   "noncache": pa + 0x60000000, "cachetype": 0x12}, hex(pa))
            # The cached conversion refuses it on the error path (printk, __backtrace).
            self.assertEqual(conv[pa]["cache"]["kernel"], [ARCH_PHYS_TO_CACHE, PRINTK, BACKTRACE], hex(pa))
            self.assertEqual(conv[pa]["noncache"]["kernel"], [ARCH_PHYS_TO_NONCACHE], hex(pa))

    def test_pool_edges(self):
        ret = {pa: {n: r["ret"] for n, r in c.items()} for pa, c in self.r["conv"].items()}
        self.assertEqual(ret[0x13FFFFFF], {"to_va": 0x73FFFFFF, "cache": 0x73FFFFFF,
                                           "noncache": 0, "cachetype": 0x11})
        self.assertEqual(ret[0x14000000], {"to_va": 0x74000000, "cache": 0,
                                           "noncache": 0x74000000, "cachetype": 0x12})
        self.assertEqual(ret[0x3FFFFFFF], {"to_va": 0x9FFFFFFF, "cache": 0,
                                           "noncache": 0x9FFFFFFF, "cachetype": 0x12})
        self.assertEqual(ret[0x40000000], {"to_va": 0, "cache": 0, "noncache": 0, "cachetype": 0})

    def test_address_needs_the_kemco_limits(self):
        # Before parse_memrsv lowers lim0, the PA is cacheable lowmem and the
        # non-cache conversion refuses it (error path, returns 0).
        run = self.r["to_va_image_limits"]
        self.assertEqual(run["ret"], 0)
        self.assertEqual(run["kernel"], [ARCH_PHYS_TO_NONCACHE, PRINTK, BACKTRACE])
        self.assertEqual(self.r["cachetype_image_limits"]["ret"], 0x11)
        # arch_phys_to_va itself ignores the limits.
        self.assertEqual(self.r["arch_to_va_image_limits"]["ret"], IDT_VA)


if __name__ == "__main__":
    unittest.main()
