"""Offline & Unicorn verification for ILCE-7C FW 2.03 IMX410 Tier C 6K Full-Gate spec.

Verifies the 163-site research candidate spec (default OFF, unverified on silicon):
  - 65 FE_REC_0A vertical offsets (0x63e7d06c, +0x0FA == 0 excluded, dy = +624, v_step 5818 -> 6888)
  - 65 FE_REC_19 vertical offsets (0x63e8246c, +0x0FA == 0 excluded, dy = +624, v_step 5818 -> 6888)
  - 13 Ifmt1 U32 ceiling/Y_START pairs (0x63e8632c..0x63e8653c, descriptor 0x645e2f80[+0])
  - 13 Ifmt2 U32 ceiling/Y_START pairs (0x63e87130..0x63e87340, descriptor 0x645e2f80[+4])
  -  3 DFE_D6 U32 ceiling pairs (0x63e86bd8..0x63e86bf8, descriptor 0x645e2f80[+12])
  -  1 DFE_70 U32 buffer-size word (0x63e8a2ac: 760*3426 -> 760*4050, descriptor 0x645e2f80[+32])
  -  3 FUN_63bbc330 movw #0x1296 -> #0x1496 VTOTAL sites (0x63bbc774, 0x63bbc7a4, 0x63bbc81c)
"""

from __future__ import annotations

import struct
import unittest

from project_paths import PROJECT_ROOT
from src.a6400.avcam import og_patch_specs as ops

try:
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
    from unicorn.arm_const import (
        UC_ARM_REG_FP,
        UC_ARM_REG_R1,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R8,
        UC_ARM_REG_SP,
    )

    HAVE_UNICORN = True
except ImportError:
    HAVE_UNICORN = False

AVCAM_BASE = 0x635C6000
A7C_AVCAM = PROJECT_ROOT / "artifacts" / "ilce7c-203" / "av-cam.bin"
A7M3_AVCAM = PROJECT_ROOT / "artifacts" / "a7m3-404-inputs" / "av-cam.bin"

FE_REC_0A_VA = 0x63E7D06C
FE_REC_19_VA = 0x63E8246C
DY = 624
VSTEP_STOCK = 5818
VSTEP_6K = 6888

# (val_va, reg, stock_u32, patched_u32)
DFE_TIER_C_SITES: tuple[tuple[int, int, int, int], ...] = (
    # Ifmt1 (13 sites)
    (0x63E8632C, 0xFC0A1420, 0x035A0D71, 0x035A0FE1),
    (0x63E86344, 0xFC0A1434, 0x02FB0D71, 0x02FB0FE1),
    (0x63E86354, 0xFC0A143C, 0x02C60D6C, 0x02C60FDC),
    (0x63E86384, 0xFC0A1454, 0x02FB0D61, 0x02FB0FD1),
    (0x63E863CC, 0xFC0A1D14, 0x01440101, 0x000C0101),
    (0x63E863D4, 0xFC0A1D20, 0x0D710000, 0x0FE10000),
    (0x63E86404, 0xFC0A1D44, 0x0D3F0000, 0x0FAF0000),
    (0x63E8641C, 0xFC0A1D50, 0x0D710000, 0x0FE10000),
    (0x63E8644C, 0xFC0A1D74, 0x0D3F0000, 0x0FAF0000),
    (0x63E8648C, 0xFC0A1E74, 0x0D710000, 0x0FE10000),
    (0x63E864B4, 0xFC0A1E88, 0x02FB0D3F, 0x02FB0FAF),
    (0x63E864C4, 0xFC0A1E90, 0x0D710000, 0x0FE10000),
    (0x63E8653C, 0xFC0A1ECC, 0x02FB0D3F, 0x02FB0FAF),
    # Ifmt2 (13 mirror sites in descriptor 0x645e2f80[+4] = 0x63e8711c)
    (0x63E87130, 0xFC0A2420, 0x03910D71, 0x03910FE1),
    (0x63E87148, 0xFC0A2434, 0x03320D71, 0x03320FE1),
    (0x63E87158, 0xFC0A243C, 0x03320D6C, 0x03320FDC),
    (0x63E87188, 0xFC0A2454, 0x032A0D61, 0x032A0FD1),
    (0x63E871D0, 0xFC0A2D14, 0x01440101, 0x000C0101),
    (0x63E871D8, 0xFC0A2D20, 0x0D710000, 0x0FE10000),
    (0x63E87208, 0xFC0A2D44, 0x0D3F0000, 0x0FAF0000),
    (0x63E87220, 0xFC0A2D50, 0x0D710000, 0x0FE10000),
    (0x63E87250, 0xFC0A2D74, 0x0D3F0000, 0x0FAF0000),
    (0x63E87290, 0xFC0A2E74, 0x0D710000, 0x0FE10000),
    (0x63E872B8, 0xFC0A2E88, 0x032A0D3F, 0x032A0FAF),
    (0x63E872C8, 0xFC0A2E90, 0x0D710000, 0x0FE10000),
    (0x63E87340, 0xFC0A2ECC, 0x032A0D3F, 0x032A0FAF),
    # DFE_D6 (3 sites)
    (0x63E86BD8, 0xFC0AD620, 0x02F80D6C, 0x02F80FDC),
    (0x63E86BE8, 0xFC0AD62C, 0x02F70D6C, 0x02F70FDC),
    (0x63E86BF8, 0xFC0AD63C, 0x3FFE0D62, 0x3FFE0FD2),
    # DFE_70 (1 site: 760 * 3426 -> 760 * 4050)
    (0x63E8A2AC, 0xFC0A7018, 0x0027BAF0, 0x002EF770),
    # DFE_15 (2 sites, descriptor 0x645e2f80[+0x30] = 0x63e8a558: 3436 -> 4060)
    (0x63E8A574, 0xFC0A1520, 0x03360D6C, 0x03360FDC),
    (0x63E8A5EC, 0xFC0A1564, 0x0D6C0000, 0x0FDC0000),
)

# Pipe-height U16 descriptors on 0x645e2f80 (+0x44 left, +0x48 right, +0x54 full)
DFE_PIPE_H_SITES: tuple[tuple[int, int, int], ...] = (
    (0x63E8AFA4, 3437, 4061),
    (0x63E8BD54, 3437, 4061),
    (0x63E8C49C, 3437, 4061),
)

# (va, rd, stock_hw1_hw2, patched_imm16)
VTOTAL_MOVW_SITES: tuple[tuple[int, int, bytes, int], ...] = (
    (0x63BBC774, 1, bytes.fromhex("41f29621"), 0x1496),  # mode 4 (drive_mode 0x17)
    (0x63BBC7A4, 1, bytes.fromhex("41f29621"), 0x1496),  # mode 5 (field_8bc == 4)
    (0x63BBC81C, 12, bytes.fromhex("41f2962c"), 0x1496),  # default (mode 1)
)


def _encode_thumb2_movw(rd: int, imm16: int) -> bytes:
    i = (imm16 >> 11) & 1
    imm4 = (imm16 >> 12) & 0xF
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    hw1 = 0xF240 | (i << 10) | imm4
    hw2 = (imm3 << 12) | (rd << 8) | imm8
    return struct.pack("<HH", hw1, hw2)


class TestIlce7c203TierCMath(unittest.TestCase):
    """Pure arithmetic & non-overlap checks (always run in CI)."""

    def test_dfe_70_exact_line_stride_formula(self) -> None:
        self.assertEqual(760 * 3426, 0x0027BAF0)
        self.assertEqual(760 * (3426 + DY), 0x002EF770)

    def test_tier_c_total_count_and_no_overlap_with_tier_a(self) -> None:
        fe_offsets = [d for d in ops.FE_ALL_OFFSETS if d != 0x0FA]
        self.assertEqual(len(fe_offsets), 65)
        tier_c_pas = {
            *(FE_REC_0A_VA - 0x60000000 + d for d in fe_offsets),
            *(FE_REC_19_VA - 0x60000000 + d for d in fe_offsets),
            *(va - 0x60000000 for va, _, _, _ in DFE_TIER_C_SITES),
            *(va - 0x60000000 for va, _, _ in DFE_PIPE_H_SITES),
            *(va + 2 - 0x60000000 for va, _, _, _ in VTOTAL_MOVW_SITES),
        }
        self.assertEqual(len(tier_c_pas), 168)
        tier_a_pas = {e.pa for e in ops._build_ilce7c_203_tier_a_entries()}
        self.assertEqual(tier_c_pas & tier_a_pas, set())


@unittest.skipUnless(A7C_AVCAM.is_file(), "ILCE-7C FW 2.03 av-cam.bin not present locally")
class TestIlce7c203TierCBinary(unittest.TestCase):
    """Stock-byte verification of all 163 Tier C sites against real FW 2.03 av-cam.bin."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.c7 = A7C_AVCAM.read_bytes()

    def test_all_32_dfe_pairs_and_pipe_h_match_stock(self) -> None:
        for val_va, reg, stock, _patched in DFE_TIER_C_SITES:
            off = val_va - AVCAM_BASE
            got_reg, got_val = struct.unpack_from("<II", self.c7, off - 4)
            self.assertEqual(got_reg, reg, f"reg mismatch at 0x{val_va:08x}")
            self.assertEqual(got_val, stock, f"stock mismatch at 0x{val_va:08x}")
        for va, stock_u16, _patched_u16 in DFE_PIPE_H_SITES:
            got = struct.unpack_from("<H", self.c7, va - AVCAM_BASE)[0]
            self.assertEqual(got, stock_u16, f"pipe height mismatch at 0x{va:08x}")

    def test_generated_tier_c_header_matches_codegen(self) -> None:
        hdr_path = PROJECT_ROOT / "mods" / "opengate_v3" / "generated_tables_ilce_7c_203_tierc.h"
        generated = ops.export_c_header("ilce_7c_203", include_tier_c=True, verify_libmpr=True)
        self.assertEqual(generated, hdr_path.read_text(encoding="utf-8"))
        entries = ops.build_unified_entries("ilce_7c_203", include_tier_c=True, verify_libmpr=True)
        self.assertEqual(len(entries), 172)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_4K_6K), 168)

    def test_all_130_fe_vertical_offsets_and_vstep_match_stock(self) -> None:
        for rec_va in (FE_REC_0A_VA, FE_REC_19_VA):
            off = rec_va - AVCAM_BASE
            self.assertEqual(struct.unpack_from("<H", self.c7, off + 0x0FA)[0], 0)
            self.assertEqual(struct.unpack_from("<H", self.c7, off + ops.FE_OFFSET_SCALED)[0], VSTEP_STOCK)
            for d in ops.FE_OFFSETS_PLUS_DY:
                if d == 0x0FA:
                    continue
                v = struct.unpack_from("<H", self.c7, off + d)[0]
                self.assertTrue(3370 <= v <= 3435, f"unexpected FE+0x{d:03x}={v} at 0x{rec_va:08x}")
            for d in ops.FE_OFFSETS_PLUS_HALF_DY:
                v = struct.unpack_from("<H", self.c7, off + d)[0]
                self.assertTrue(1685 <= v <= 1720, f"unexpected half FE+0x{d:03x}={v}")
            for d in ops.FE_OFFSETS_PLUS_QUARTER_DY:
                v = struct.unpack_from("<H", self.c7, off + d)[0]
                self.assertTrue(840 <= v <= 860, f"unexpected quarter FE+0x{d:03x}={v}")

    def test_all_3_vtotal_movw_sites_match_stock(self) -> None:
        for va, rd, stock_bytes, _patched_imm in VTOTAL_MOVW_SITES:
            off = va - AVCAM_BASE
            self.assertEqual(self.c7[off : off + 4], stock_bytes)
            self.assertEqual(_encode_thumb2_movw(rd, 0x1296), stock_bytes)

    @unittest.skipUnless(A7M3_AVCAM.is_file(), "ILCE-7M3 FW 4.04 av-cam.bin not present locally")
    def test_fe_records_byte_identical_to_ilce_7m3_404(self) -> None:
        m3 = A7M3_AVCAM.read_bytes()
        for c7_va, m3_va in ((FE_REC_0A_VA, 0x63E0D798), (FE_REC_19_VA, 0x63E12B98)):
            a = self.c7[c7_va - AVCAM_BASE : c7_va - AVCAM_BASE + 0x500]
            b = m3[m3_va - AVCAM_BASE : m3_va - AVCAM_BASE + 0x500]
            self.assertEqual(a, b)


@unittest.skipUnless(HAVE_UNICORN and A7C_AVCAM.is_file(), "requires unicorn and ILCE-7C 2.03 av-cam.bin")
class TestIlce7c203TierCUnicorn(unittest.TestCase):
    """Cortex-A5 Thumb-2 Unicorn verification of FUN_63bbc330 0x1296 -> 0x1496."""

    def test_vtotal_generator_default_branch_lifts_4758_to_5270(self) -> None:
        c7 = A7C_AVCAM.read_bytes()
        for patched, expect in ((False, 0x1296), (True, 0x1496)):
            uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
            uc.mem_map(0x63BBC000, 0x1000)
            code = bytearray(c7[0x63BBC000 - AVCAM_BASE : 0x63BBD000 - AVCAM_BASE])
            if patched:
                for va, rd, _stk, imm in VTOTAL_MOVW_SITES:
                    code[va - 0x63BBC000 : va - 0x63BBC000 + 4] = _encode_thumb2_movw(rd, imm)
            uc.mem_write(0x63BBC000, bytes(code))
            uc.mem_map(0x20000000, 0x2000)
            uc.reg_write(UC_ARM_REG_SP, 0x20001000)
            uc.reg_write(UC_ARM_REG_R8, 0x20000200)
            uc.reg_write(UC_ARM_REG_FP, 0x20000300)
            uc.reg_write(UC_ARM_REG_R5, 0x20000400)
            uc.reg_write(UC_ARM_REG_R4, 0x20000500)
            uc.reg_write(UC_ARM_REG_R6, 0)
            uc.reg_write(UC_ARM_REG_R1, 1)
            uc.emu_start(0x63BBC818 | 1, 0x63BBC844)
            vtot = struct.unpack("<H", uc.mem_read(0x20000206, 2))[0]
            self.assertEqual(vtot, expect)


if __name__ == "__main__":
    unittest.main()
