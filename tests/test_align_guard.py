"""Hermetic unit tests for src.a6400.testing.align_guard (no live USB)."""
from __future__ import annotations

import struct
import unittest

try:
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
    from unicorn import arm_const as A

    HAVE_UNICORN = True
except ImportError:
    HAVE_UNICORN = False
    UC_ARCH_ARM = UC_MODE_THUMB = Uc = A = None  # type: ignore[assignment]

from src.a6400.testing.align_guard import (
    MisalignedDoublewordAccessError,
    _decode_thumb2_ldrd_strd_ea,
    install_arm_align8_trap,
)


def _run_thumb_insn(insn_bytes: bytes, *, r0: int, align: int = 8) -> None:
    base = 0x10000
    data = 0x20000
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(base, 0x1000)
    uc.mem_map(data, 0x1000)
    # Append NOP so stop address is clean
    uc.mem_write(base, insn_bytes + b"\x00\xbf")
    uc.reg_write(A.UC_ARM_REG_R0, r0)
    uc.reg_write(A.UC_ARM_REG_R1, 0x11111111)
    uc.reg_write(A.UC_ARM_REG_R2, 0x22222222)
    install_arm_align8_trap(uc, begin=base, end=base + 0x100, align=align)
    uc.emu_start(base | 1, base + len(insn_bytes), count=10)


class TestAlignGuard(unittest.TestCase):
    # STRD R1, R2, [R0, #0] -> hw1=0xE9C0, hw2=0x1200
    STRD_R1_R2_R0_0 = struct.pack("<HH", 0xE9C0, 0x1200)
    # LDRD R1, R2, [R0, #0] -> hw1=0xE9D0, hw2=0x1200
    LDRD_R1_R2_R0_0 = struct.pack("<HH", 0xE9D0, 0x1200)

    def test_decode_excludes_pop_w(self) -> None:
        # POP.W {r4-r8, pc}: 0xE8BD 0x81F0
        self.assertIsNone(_decode_thumb2_ldrd_strd_ea(0xE8BD, 0x81F0, 0x1000, lambda _r: 0x50017FE4))

    @unittest.skipUnless(HAVE_UNICORN, "unicorn is not installed")
    def test_align8_traps_mod4_strd_and_ldrd(self) -> None:
        with self.assertRaises(MisalignedDoublewordAccessError) as ctx_s:
            _run_thumb_insn(self.STRD_R1_R2_R0_0, r0=0x20004, align=8)
        self.assertEqual(ctx_s.exception.op, "STRD")
        self.assertEqual(ctx_s.exception.ea, 0x20004)
        self.assertEqual(ctx_s.exception.align, 8)

        with self.assertRaises(MisalignedDoublewordAccessError) as ctx_l:
            _run_thumb_insn(self.LDRD_R1_R2_R0_0, r0=0x20004, align=8)
        self.assertEqual(ctx_l.exception.op, "LDRD")
        self.assertEqual(ctx_l.exception.ea, 0x20004)

    @unittest.skipUnless(HAVE_UNICORN, "unicorn is not installed")
    def test_align8_allows_8byte_aligned_access(self) -> None:
        _run_thumb_insn(self.STRD_R1_R2_R0_0, r0=0x20000, align=8)
        _run_thumb_insn(self.LDRD_R1_R2_R0_0, r0=0x20008, align=8)

    @unittest.skipUnless(HAVE_UNICORN, "unicorn is not installed")
    def test_align4_allows_mod4_and_traps_mod2(self) -> None:
        # Cortex-A5 SCTLR.A=0 hardware requirement: 4-byte aligned succeeds
        _run_thumb_insn(self.STRD_R1_R2_R0_0, r0=0x20004, align=4)
        _run_thumb_insn(self.LDRD_R1_R2_R0_0, r0=0x2000C, align=4)
        # Non-4-byte-aligned traps
        with self.assertRaises(MisalignedDoublewordAccessError) as ctx:
            _run_thumb_insn(self.STRD_R1_R2_R0_0, r0=0x20002, align=4)
        self.assertEqual(ctx.exception.align, 4)
        self.assertEqual(ctx.exception.ea, 0x20002)

    @unittest.skipUnless(HAVE_UNICORN, "unicorn is not installed")
    def test_invalid_align_raises(self) -> None:
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        with self.assertRaises(ValueError):
            install_arm_align8_trap(uc, align=2)

    def test_decode_offsets_writeback_literal_and_unpredictable(self) -> None:
        regs = lambda _r: 0x20000
        # STRD R1, R2, [R0, #8] (P=1,U=1,W=0,L=0, imm8=2)
        self.assertEqual(_decode_thumb2_ldrd_strd_ea(0xE9C0, 0x1202, 0x1000, regs), ("STRD", 0x20008))
        # LDRD R1, R2, [R0, #-4] (P=1,U=0,W=0,L=1, imm8=1)
        self.assertEqual(_decode_thumb2_ldrd_strd_ea(0xE950, 0x1201, 0x1000, regs), ("LDRD", 0x1FFFC))
        # Pre-index writeback STRD R1, R2, [R0, #4]! (P=1,U=1,W=1,L=0, imm8=1)
        self.assertEqual(_decode_thumb2_ldrd_strd_ea(0xE9E0, 0x1201, 0x1000, regs), ("STRD", 0x20004))
        # Post-index writeback LDRD R1, R2, [R0], #4 (P=0,U=1,W=1,L=1, imm8=1)
        self.assertEqual(_decode_thumb2_ldrd_strd_ea(0xE8F0, 0x1201, 0x1000, regs), ("LDRD", 0x20000))
        # Literal LDRD R1, R2, [PC, #8] (Rn=15, P=1,U=1,W=0,L=1, imm8=2)
        self.assertEqual(_decode_thumb2_ldrd_strd_ea(0xE9DF, 0x1202, 0x1002, regs), ("LDRD", 0x100C))
        # UNPREDICTABLE STRD with Rn=15 must be ignored
        self.assertIsNone(_decode_thumb2_ldrd_strd_ea(0xE9CF, 0x1202, 0x1000, regs))

    @unittest.skipUnless(HAVE_UNICORN, "unicorn is not installed")
    def test_ldrexd_strexd_unconditional_8byte_trap_under_align4(self) -> None:
        # LDREXD R1, R2, [R0]: hw1=0xE8D0, hw2=0x127F
        ldrexd = struct.pack("<HH", 0xE8D0, 0x127F)
        # STREXD R3, R1, R2, [R0]: hw1=0xE8C0, hw2=0x1273
        strexd = struct.pack("<HH", 0xE8C0, 0x1273)
        with self.assertRaises(MisalignedDoublewordAccessError) as ctx_l:
            _run_thumb_insn(ldrexd, r0=0x20004, align=4)
        self.assertEqual((ctx_l.exception.op, ctx_l.exception.align), ("LDREXD", 8))
        with self.assertRaises(MisalignedDoublewordAccessError) as ctx_s:
            _run_thumb_insn(strexd, r0=0x20004, align=4)
        self.assertEqual((ctx_s.exception.op, ctx_s.exception.align), ("STREXD", 8))
        # 8-byte aligned LDREXD succeeds
        _run_thumb_insn(ldrexd, r0=0x20000, align=4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
