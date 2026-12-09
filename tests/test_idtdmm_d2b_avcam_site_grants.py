"""D2B: ten av-cam DMM units granted by the original dmm.ko from their call sites (E2779).

For ten D2B units, the ILCE-6400 2.00 av-cam ``AllocNew`` ``0x63940284`` call
sites (E0871/E0876) fix every argument in code: the unit, the count ``r1``,
the flag ``r2`` and the rule on the stack. Some arguments are a register that
a ``cbnz``/``cmp`` before the call proves zero. This test:

* checks each site statically: the BL targets ``AllocNew``, and the arguments
  decoded from the instructions before it are the ones replayed;
* replays each argument set on a freshly built accepted 7-binary VM
  (``tests/test_avcam_s2d_seven_binary_tags_and_contracts.py``, via the D1B
  builder): ``AllocNew`` sends the request to the original ``dmm.ko``, which
  returns a handle and extent list.

The grant size is the unit's allocation budget. The PA is where ``dmm.ko``
places a first request on the VM's post-build state, not a run-time address.
Skips without Unicorn, Capstone or the extracted ILCE-6400 2.00 updater tree.
"""
from __future__ import annotations

import struct
import unittest
from collections import Counter

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tests import test_idtdmm_d1a_idt_block_handoff as handoff
from tests import test_idtdmm_d1b_seven_binary_register as d1b

ALLOCNEW = 0x63940284
LOG = 0x6393FF0C
ZERO = "zero"   # a register the code proves is 0 on the path to the call

# unit -> (owner function, sites, count, flag, rule, granted (PA, size))
UNITS = {
    0x50505: (0x63947C58, (0x63947CCA,), 1, 0, 5, (0x96000000, 0x1800000)),
    0x170571: (0x637A3A74, (0x637A3A8E,), 0x11, ZERO, 5, (0x16118F00, 0x12C000)),
    0x80170572: (0x637A3A74, (0x637A3AC0,), 0x11, ZERO, 5, (0xFE595E80, 0x26800)),
    0x80203264: (0x637525D8, (0x63752606,), 0x11, 0, 10, (0xFE060000, 0x44000)),
    0x1B6: (0x63CFC3A4, (0x63CFC3BC,), 1, ZERO, 5, (0x3E83A400, 0x8000)),
    0x292: (0x637525D8, (0x6375267A,), 0x11, 0, 10, (0xFE0A4000, 0x51E00)),
    0x29D: (None, (0x63936736, 0x63B42882, 0x63B476A6), 1, 0, 5, (0x1A000000, 0x5E000)),
    0x2FA: (0x637A2CCC, (0x637A2CE8,), 1, ZERO, 5, (0x3E980A00, 0xFA000)),
    0x3A8: (0x63AC54F0, (0x63AC5528,), 1, 0xFFFFFFFF, 5, (0x0A000000, 0x1800000)),
    0x3AC: (0x63943F60, (0x6394401C, 0x63944100), 1, 0, 5, (0x1A000000, 0x100000)),
}
# Registers proven zero, per site: (register, the test instruction's mnemonic)
ZERO_PROOF = {0x637A3A8E: ("r5", "cbnz"), 0x637A3AC0: ("r5", "cbnz"),
              0x63CFC3BC: ("r5", "cbnz"), 0x637A2CE8: ("r2", "cbnz")}


def _decode_site(img: bytes, site: int) -> dict:
    """Constant registers and the stacked rule set in the 0x1C bytes before ``site``."""
    from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs

    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    lo = site - 0x1C
    insns = list(md.disasm(img[lo - s2d.ORIL_BASE:site - s2d.ORIL_BASE + 4], lo))
    assert insns[-1].address == site and insns[-1].mnemonic == "bl", hex(site)
    regs: dict[str, int | str] = {}
    out = {"stack": None, "tests": []}
    for i in insns[:-1]:
        ops = [o.strip() for o in i.op_str.split(",")]
        if i.mnemonic in ("movs", "mov.w", "movw", "mov") and len(ops) == 2 and ops[1].startswith("#"):
            regs[ops[0]] = int(ops[1][1:], 0) & 0xFFFFFFFF
        elif i.mnemonic in ("mov", "movs") and len(ops) == 2 and ops[1] in regs:
            regs[ops[0]] = regs[ops[1]]
        elif i.mnemonic == "mov" and len(ops) == 2:
            regs[ops[0]] = ("reg", ops[1])
        elif i.mnemonic.startswith("ldr") and "[pc, #" in i.op_str:
            lit = ((i.address + 4) & ~3) + int(i.op_str.split("#")[1].rstrip("]"), 16)
            regs[ops[0]] = struct.unpack_from("<I", img, lit - s2d.ORIL_BASE)[0]
        elif i.mnemonic in ("adds", "subs") and len(ops) == 2 and ops[0] in regs and ops[1].startswith("#"):
            delta = int(ops[1][1:], 0)
            regs[ops[0]] = (regs[ops[0]] + (delta if i.mnemonic == "adds" else -delta)) & 0xFFFFFFFF
        elif i.mnemonic in ("str", "str.w") and ops[1:] == ["[sp]"]:
            out["stack"] = regs.get(ops[0])
        elif i.mnemonic in ("cbnz", "cbz"):
            out["tests"].append((i.mnemonic, ops[0]))
        elif i.mnemonic.startswith("mov") and ops and ops[0] in regs:
            regs.pop(ops[0], None)
    out.update({r: regs.get(r) for r in ("r0", "r1", "r2")})
    return out


def _grant(unit: int, count: int, flag: int, rule: int) -> dict:
    from unicorn import UC_HOOK_CODE

    _helper, (mu, call_fn, _fns, stub_hits, _sends, _reg), ext_rev = d1b._build_vm()
    imports: list[str] = []
    logs: list[int] = []
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: imports.append(ext_rev[a & ~3]) if (a & ~3) in ext_rev else None,
                begin=0x01F80000, end=0x01F81FFF)
    mu.hook_add(UC_HOOK_CODE, lambda _u, a, *_: logs.append(a), begin=LOG, end=LOG)
    out = s2d.SCRATCH + 0x1E000
    mu.mem_write(out, b"\0" * 0x80)
    stub_hits.clear()
    ret = call_fn(ALLOCNEW | 1, unit, count, flag, out, stack4=rule)
    raw = bytes(mu.mem_read(out, 0x80))
    n = raw[8]
    return {"ret": ret, "handle": struct.unpack_from("<H", raw, 4)[0], "n": n,
            "extents": [struct.unpack_from("<2I", raw, 0x10 + 8 * i) for i in range(min(n, 8))],
            "imports": Counter(imports), "logs": logs, "stub_hits": list(stub_hits)}


class TestIdtdmmD2bAvcamSiteGrants(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not s2d.HAVE_RUNTIME:
            raise unittest.SkipTest("Unicorn / pyelftools not installed")
        try:
            import capstone  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("Capstone not installed") from None
        if s2d._find_extracted_tar_root() is None:
            raise unittest.SkipTest("Local extracted ILCE-6400 2.00 firmware not present")
        cls.img = (s2d._find_extracted_tar_root() / "0700_part_image/dev/nflasha3_unpacked/av-cam.bin").read_bytes()
        cls.callers = handoff._direct_callers(cls.img, s2d.ORIL_BASE, {ALLOCNEW})[ALLOCNEW]
        cls.grants = {unit: _grant(unit, count, 0 if flag == ZERO else flag, rule)
                      for unit, (_f, _s, count, flag, rule, _g) in UNITS.items()}

    def test_sites_call_allocnew(self):
        for unit, (_owner, sites, *_rest) in UNITS.items():
            for site in sites:
                self.assertIn(site, self.callers, (hex(unit), hex(site)))

    def test_site_arguments_are_fixed_in_code(self):
        for unit, (_owner, sites, count, flag, rule, _g) in UNITS.items():
            for site in sites:
                got = _decode_site(self.img, site)
                key = (hex(unit), hex(site))
                self.assertEqual(got["r0"], unit, key)
                self.assertEqual(got["r1"], count, key)
                self.assertEqual(got["stack"], rule, key)
                if flag == ZERO:
                    reg, test = ZERO_PROOF[site]
                    # r2 is either copied from the tested register or is that register, untouched.
                    self.assertEqual(got["r2"], None if reg == "r2" else ("reg", reg), key)
                    self.assertIn((test, reg), got["tests"], key)  # falls through only when reg == 0
                else:
                    self.assertEqual(got["r2"], flag, key)

    def test_dmm_ko_grants_each_unit(self):
        for unit, (*_head, granted) in UNITS.items():
            g = self.grants[unit]
            key = hex(unit)
            self.assertEqual(g["ret"], 0, key)
            self.assertEqual(g["handle"], 0x0403, key)
            self.assertEqual(g["n"], 1, key)
            self.assertEqual(g["extents"], [granted], key)
            self.assertEqual(g["logs"], [], key)
            self.assertEqual(g["stub_hits"], [], key)

    def test_only_declared_imports(self):
        declared = {"__memzero", "memset", "memcpy", "hwtimer_read_clock_cpu", "_raw_spin_lock", "_raw_spin_unlock"}
        for unit, g in self.grants.items():
            self.assertLessEqual(set(g["imports"]), declared, hex(unit))
            self.assertEqual(g["imports"]["_raw_spin_lock"], g["imports"]["_raw_spin_unlock"], hex(unit))


if __name__ == "__main__":
    unittest.main()
