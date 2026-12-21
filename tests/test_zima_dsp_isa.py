#!/usr/bin/env python3
"""Unit tests and canonical binary replay verification for tools.research.zima_dsp_isa."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import unittest

from tools.research.zima_dsp_isa import (
    DecodedPeBundle,
    PE_CTRL_NORMAL,
    PE_CTRL_RETURN,
    PE_LANE_NOP,
    PE_LMEM_RD_NOP,
    PE_LMEM_WR_NOP,
    PE_M_NOP,
    PE_SHFT_NOP,
    PE_SLOT0_PLANES,
    PE_SLOT1_NOP_PLANES,
    PE_XBAR_NOP,
    SABIN_DESC_CHECK_BYTE,
    SABIN_MAGIC,
    SABIN_VERSION,
    SUB_CONST_W11,
    SUB_RESET_VEC0,
    SabinFormatError,
    parse_sabin_container,
    ZimaFault,
    ZimaPeVliwSimulator,
    ZimaScalarEmulator,
    audit_pe_vliw_corpus,
    compute_sabin_sum32,
    decode_insn,
    decode_pe_alu_lane,
    decode_pe_lmem,
    decode_pe_m0,
    decode_pe_m1,
    decode_pe_stream_word,
    decode_pe_vliw_bundle,
    disassemble_pe_bundle,
    extract_embedded_pe_codebooks,
    extract_pe_vliw_bundles,
    run_binary_replay_proofs,
    run_e9667_pe_replay_proofs,
    extract_nested_sub_images,
    E9901_TARGET_CONTAINERS,
    WAVE6_TARGET_CONTAINERS,
    run_e9890_pe_replay_proofs,
    run_e9894_pe_replay_proofs,
    run_e9901_pe_replay_proofs,
    run_wave6_pe_replay_proofs,
    run_wave6b_dfdet_replay_proofs,
    scan_sabin_corpus,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _locate_canonical_sabin_dir() -> Path | None:
    roots = [REPO_ROOT]
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=REPO_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        common_root = (REPO_ROOT / common).resolve().parent
        if common_root not in roots:
            roots.append(common_root)
    except (OSError, subprocess.SubprocessError):
        pass

    rel_paths = (
        "firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin",
        "firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin",
    )
    for root in roots:
        for rel in rel_paths:
            cand = root / rel
            if cand.is_dir() and (cand / "sa_aes_sha2.bin").is_file():
                return cand
    return None


def _build_synthetic_sabin(
    *,
    corrupt_sum: bool = False,
    corrupt_check_byte: bool = False,
    include_pe: bool = True,
    bad_pe_units3: bool = False,
) -> bytes:
    """Build a minimal valid SABIN v5 container with 1 sub-image (0x3442)."""
    hdr = bytearray(0x200)
    struct.pack_into("<I", hdr, 0x00, SABIN_MAGIC)
    struct.pack_into("<I", hdr, 0x04, (0x200 << 16) | 5)
    struct.pack_into("<I", hdr, 0x08, (1 << 24) | 0x000001)
    hdr[0x0E] = 1  # desc_count
    hdr[0x14:0x20] = b"SA_TEST_0x00"
    hdr[0x20 + 0x14] = 0x5F if corrupt_check_byte else SABIN_DESC_CHECK_BYTE
    struct.pack_into("<I", hdr, 0x44, 0x200)
    hdr[0x48:0x54] = b"TESTSUB_0x00"

    # Sub-image: 0x100 header + 0x10 scalar payload + optional 0x30 PE payload (2 bundles)
    seg_off = 0x80
    seg_words = [
        0x00000000, 0x00000000, (0x0F << 16) | 0x4000, 0x0F << 16,  # mem_flat 16 B -> VA 0
    ]
    if include_pe:
        u3 = 15 if bad_pe_units3 else (48 // 3)
        seg_words += [
            0x00000010,
            0x04000000,
            0x80004000 | ((48 - 1) << 16),
            0x40000200 | ((u3 - 1) << 16),
        ]
    seg_words += [0x00000001, 0x40000000, 0, 0]
    seg_len = len(seg_words) * 4

    payload_off = 0x100
    scalar_code = struct.pack("<8H", 0x9010, 0x0003, 0, 0, 0, 0, 0, 0)
    pe_bytes = b""
    if include_pe:
        pe_bytes = (
            PE_SLOT0_PLANES[0] + PE_SLOT1_NOP_PLANES[0]
            + PE_SLOT0_PLANES[1] + PE_SLOT1_NOP_PLANES[1]
            + PE_SLOT0_PLANES[2] + PE_SLOT1_NOP_PLANES[2]
        )

    sub = bytearray(payload_off + len(scalar_code) + len(pe_bytes))
    # reset_vec0 = 0x003d, bra to +0x6c (disp = (0x6c - 6) // 2 = 0x33 -> 0xb033)
    struct.pack_into("<I", sub, 0x00, (0xB033 << 16) | 0x003D)
    struct.pack_into("<I", sub, 0x04, (0x0001 << 16) | 0x3442)
    struct.pack_into("<I", sub, 0x08, 0x10000001)
    struct.pack_into("<I", sub, 0x0C, len(sub))
    struct.pack_into("<I", sub, 0x10, payload_off)
    struct.pack_into("<I", sub, 0x14, len(sub))
    struct.pack_into("<I", sub, 0x20, seg_off)
    struct.pack_into("<I", sub, 0x24, seg_len)
    struct.pack_into("<I", sub, 0x28, 0x00017800)
    struct.pack_into("<I", sub, 0x2C, 0x0682)
    struct.pack_into("<I", sub, 0x40, 0x00000000)
    # Minimal boot stub at +0x6c: nop; wait
    struct.pack_into("<2H", sub, 0x6C, 0x0000, 0x0004)
    struct.pack_into(f"<{len(seg_words)}I", sub, seg_off, *seg_words)
    sub[payload_off : payload_off + len(scalar_code)] = scalar_code
    if include_pe:
        sub[payload_off + len(scalar_code) :] = pe_bytes

    body = bytes(hdr) + bytes(sub)
    trailer = compute_sabin_sum32(body + b"\x00\x00\x00\x00")
    if corrupt_sum:
        trailer ^= 1
    return body + struct.pack("<I", trailer)


class TestSabinContainerParser(unittest.TestCase):
    def test_valid_synthetic_container(self) -> None:
        raw = _build_synthetic_sabin(include_pe=True)
        c = parse_sabin_container(raw, "synthetic.bin")
        self.assertEqual(c.version, 5)
        self.assertEqual(c.tag, "SA_TEST_0x00")
        self.assertTrue(c.checksum_ok)
        self.assertTrue(c.avcam_desc_walk_ok)
        self.assertEqual(len(c.sub_images), 1)
        sub = c.sub_images[0]
        self.assertEqual(sub.boot_stub_offset, 0x6C)
        self.assertEqual(len(sub.segments), 2)
        self.assertEqual(sub.segments[0].form, "mem_flat")
        self.assertEqual(sub.segments[1].form, "pe_vliw3")
        self.assertEqual(sub.segments[1].pe_bundle_count, 2)
        self.assertTrue(sub.segments[1].pe_slot0_ok)
        self.assertTrue(sub.segments[1].pe_slot1_nop_ok)

    def test_fail_closed_bad_sum32(self) -> None:
        with self.assertRaises(SabinFormatError):
            parse_sabin_container(_build_synthetic_sabin(corrupt_sum=True), "bad_sum.bin")

    def test_fail_closed_bad_avcam_check_byte(self) -> None:
        with self.assertRaises(SabinFormatError):
            parse_sabin_container(_build_synthetic_sabin(corrupt_check_byte=True), "bad_chk.bin")

    def test_fail_closed_bad_pe_units3(self) -> None:
        with self.assertRaises(SabinFormatError):
            parse_sabin_container(_build_synthetic_sabin(bad_pe_units3=True), "bad_pe.bin")


class TestZimaScalarDisassembler(unittest.TestCase):
    def test_proven_opcodes(self) -> None:
        cases = [
            (0x0000, 0x0, "nop", "O", True),
            (0x0001, 0x0, "clrt", "O", True),
            (0x0003, 0x0, "ret", "O", True),
            (0x0004, 0x0, "wait", "O", True),
            (0x0029, 0x0, "movt", "O", True),
            (0x003D, 0x0, "getpc", "O", True),
            (0x0055, 0x0, "rotcl", "O", True),
            (0x0071, 0x0, "shll", "O", True),
            (0x0082, 0x0, "shar", "O", True),
            (0x009B, 0x0, "shlr", "O", True),
            (0x00A1, 0x0, "jmp", "O", True),
            (0x00B1, 0x0, "call", "O", True),
            (0x00CF, 0x0, "pop", "O", True),
            (0x00DF, 0x0, "push", "O", True),
            (0x188F, 0x0, "push", "O", True),
            (0x0CF8, 0x0, "pop", "O", True),
            (0x50B1, 0x1010, "ld.w", "O", True),
            (0x4181, 0x04A2, "ld.sh", "O", True),
            (0x9FF1, 0x0, "mov", "O", True),
            (0xAFCD, 0x0, "add", "O", True),
            (0xB033, 0x2, "bra", "O", True),
            (0xC03A, 0x1084, "bt", "O", True),
            (0xDFEB, 0x10EA, "bf", "O", True),
            (0xF032, 0x0, "lsl", "O", True),
            (0xF381, 0x0, "lsr", "O", True),
            (0xF461, 0x0, "asr", "O", True),
        ]
        for hw, pc, mnem, conf, known in cases:
            ins = decode_insn(hw, pc)
            self.assertEqual(ins.mnemonic, mnem, hex(hw))
            self.assertEqual(ins.confidence, conf, hex(hw))
            self.assertEqual(ins.known, known, hex(hw))

        # Check exact PC-relative targets
        self.assertEqual(decode_insn(0xB033, 0x0002).target, 0x006C)
        self.assertEqual(decode_insn(0x50B1, 0x1010).target, 0x1040)
        self.assertEqual(decode_insn(0x50B1, 0x1016).target, 0x1044)
        self.assertEqual(decode_insn(0x4181, 0x04A2).target, 0x04D6)

    def test_inferred_and_unknown_fail_closed(self) -> None:
        for hw, mnem in [(0x0002, "sett"), (0x0009, "pe_exec"), (0x000A, "pe_sync"), (0x0069, "rotcr"), (0x1F12, "addc")]:
            ins = decode_insn(hw, 0)
            self.assertEqual(ins.mnemonic, mnem)
            self.assertEqual(ins.confidence, "I")
            self.assertTrue(ins.known)

        for hw in (0x3531, 0xE000, 0xEFFF, 0xF600, 0xFFFF, 0x0005, 0x0013, 0x2C12):
            ins = decode_insn(hw, 0)
            self.assertEqual(ins.confidence, "U", hex(hw))
            self.assertFalse(ins.known, hex(hw))


class TestZimaScalarEmulator(unittest.TestCase):
    def test_synthetic_signed_div_by_64_and_64bit_shift(self) -> None:
        # GCC ZIMA idiom for (-129) / 64 = -2:
        # mov r1, r2; shll r1; subc r1, r1; lsr r1, #26; add r1, r2; asr r1, #6; ret
        prog = struct.pack("<7H", 0x1B21, 0x0071, 0x2111, 0xF3A1, 0x1E21, 0xF461, 0x0003)
        emu = ZimaScalarEmulator()
        emu.map_region(0x0000, 0x100, prog, writable=False)
        emu.regs[2] = (-129) & 0xFFFFFFFF
        emu.lr = 0xDEAD0000
        stop = emu.run(0x0000, stop_pc=0xDEAD0000)
        self.assertEqual(stop, "stop_pc")
        self.assertEqual(emu.regs[1], (-2) & 0xFFFFFFFF)

        # 64-bit left shift by 1 via shll r4; rotcl r5; ret
        prog2 = struct.pack("<3H", 0x0074, 0x0055, 0x0003)
        emu2 = ZimaScalarEmulator()
        emu2.map_region(0x0000, 0x100, prog2, writable=False)
        emu2.regs[4] = 0x80000001
        emu2.regs[5] = 0x00000003
        emu2.lr = 0xDEAD0000
        emu2.run(0x0000, stop_pc=0xDEAD0000)
        self.assertEqual(emu2.regs[4], 0x00000002)
        self.assertEqual(emu2.regs[5], 0x00000007)

    def test_fail_closed_unknown_and_coproc_opcodes(self) -> None:
        for hw in (0x3531, 0xE000, 0x0009, 0x000A):
            emu = ZimaScalarEmulator()
            emu.map_region(0x0000, 0x10, struct.pack("<H", hw), writable=False)
            with self.assertRaises(ZimaFault) as ctx:
                emu.run(0x0000, max_steps=10)
            self.assertEqual(ctx.exception.pc, 0x0000)
            self.assertEqual(ctx.exception.raw, hw)




class TestPeVliwAndStreamDecoder(unittest.TestCase):
    def test_decode_slot0_and_slot1_nop_bundles(self) -> None:
        s0 = decode_pe_vliw_bundle(
            *(struct.unpack("<Q", b)[0] for b in PE_SLOT0_PLANES), index=0
        )
        self.assertTrue(s0.is_slot0_return)
        self.assertFalse(s0.is_slot1_nop)
        self.assertEqual(s0.ctrl, PE_CTRL_RETURN)
        self.assertEqual(s0.xbar, (PE_XBAR_NOP,) * 15)

        s1 = decode_pe_vliw_bundle(
            *(struct.unpack("<Q", b)[0] for b in PE_SLOT1_NOP_PLANES), index=1
        )
        self.assertTrue(s1.is_slot1_nop)
        self.assertFalse(s1.is_slot0_return)
        self.assertFalse(s1.is_shifter_only)
        self.assertEqual(s1.ctrl, PE_CTRL_NORMAL)
        self.assertEqual(s1.xbar, (PE_XBAR_NOP,) * 15)
        self.assertEqual(
            (s1.shft_a, s1.shft_b, s1.shft_c, s1.shft_d, s1.shft_b34),
            PE_SHFT_NOP,
        )
        self.assertEqual(s1.m0, PE_M_NOP)
        self.assertEqual(s1.m1, PE_M_NOP)
        self.assertEqual(s1.alu_lanes, (PE_LANE_NOP,) * 6)

    def test_decode_pe_stream_branch_and_fail_closed_oob(self) -> None:
        s0 = decode_pe_vliw_bundle(
            *(struct.unpack("<Q", b)[0] for b in PE_SLOT0_PLANES), index=0
        )
        s1 = decode_pe_vliw_bundle(
            *(struct.unpack("<Q", b)[0] for b in PE_SLOT1_NOP_PLANES), index=1
        )
        # Construct synthetic branch bundle (CTRL=0x9, L3=0x03F4 -> imm_c selector)
        p0, p1, p2 = (struct.unpack("<Q", b)[0] for b in PE_SLOT1_NOP_PLANES)
        w192 = p0 | (p1 << 64) | (p2 << 128)
        w192 = (w192 & ~(0xF << 188)) | (0x9 << 188)
        w192 = (w192 & ~(0x1FFF << 39)) | (0x03F4 << 39)
        br_c = decode_pe_vliw_bundle(
            w192 & 0xFFFFFFFFFFFFFFFF,
            (w192 >> 64) & 0xFFFFFFFFFFFFFFFF,
            (w192 >> 128) & 0xFFFFFFFFFFFFFFFF,
            index=2,
        )
        # CTRL=0xF with L3=0x03F2 -> imm_a selector (tests -1 unaligned outlier -> [I])
        w_f = (w192 & ~(0xF << 188)) | (0xF << 188)
        w_f = (w_f & ~(0x1FFF << 39)) | (0x03F2 << 39)
        br_a = decode_pe_vliw_bundle(
            w_f & 0xFFFFFFFFFFFFFFFF,
            (w_f >> 64) & 0xFFFFFFFFFFFFFFFF,
            (w_f >> 128) & 0xFFFFFFFFFFFFFFFF,
            index=3,
        )
        bundles = (s0, s1, br_c, br_a)

        # Return & NOP stream words
        w_ret = decode_pe_stream_word(0x00000000, 0x006C, bundles)
        self.assertTrue(w_ret.is_return)
        self.assertEqual(w_ret.confidence, "O")
        w_nop = decode_pe_stream_word(0x01000000, 0x0070, bundles)
        self.assertTrue(w_nop.is_nop)

        # Signed 9-bit backward branch: sign_flag=1, idx=2, imm_c=0xE0 (-32) at 0x58 -> 0x38
        w_br = decode_pe_stream_word(0x820000E0, 0x0058, bundles)
        self.assertEqual(w_br.sign_flag, 1)
        self.assertEqual(w_br.branch_disp9, -32)
        self.assertEqual(w_br.branch_target, 0x0038)
        self.assertEqual(w_br.confidence, "O")

        # Unaligned -1 immediate with CTRL=0xF stays honestly [I] with no fabricated target
        w_out = decode_pe_stream_word(0x83FF0000, 0x500004A0, bundles)
        self.assertEqual(w_out.branch_disp9, -1)
        self.assertIsNone(w_out.branch_target)
        self.assertEqual(w_out.confidence, "I")

        # Out-of-bounds template index fails closed when strict=True
        with self.assertRaises(SabinFormatError):
            decode_pe_stream_word(0x09000000, 0x001C, bundles, strict=True)
        w_oob = decode_pe_stream_word(0x09000000, 0x001C, bundles, strict=False)
        self.assertEqual(w_oob.confidence, "U")
        self.assertIsNone(w_oob.bundle)




class TestPeVliwInnerIsaAndSimulator(unittest.TestCase):
    @staticmethod
    def _make_nop_w192() -> int:
        p0, p1, p2 = (struct.unpack("<Q", b)[0] for b in PE_SLOT1_NOP_PLANES)
        return p0 | (p1 << 64) | (p2 << 128)

    @staticmethod
    def _bundle_from_w192(w192: int, index: int = 2):
        return decode_pe_vliw_bundle(
            w192 & 0xFFFFFFFFFFFFFFFF,
            (w192 >> 64) & 0xFFFFFFFFFFFFFFFF,
            (w192 >> 128) & 0xFFFFFFFFFFFFFFFF,
            index=index,
        )

    def test_xbar16_and_lmem_field_partition(self) -> None:
        w = self._make_nop_w192()
        # Set R0 writeback (W[127:124] = p1[63:60]) to L0 (0x0), and R15 (W[187:184]) to L5 (0x5)
        w = (w & ~(0xF << 124)) | (0x0 << 124)
        w = (w & ~(0xF << 184)) | (0x5 << 184)
        # Set L0 to ADD(R1, R2): op4=0xF, ra=1, sb=2
        l0_add = (0xF << 9) | (1 << 5) | 2
        w = (w & ~0x1FFF) | l0_add
        b = self._bundle_from_w192(w)
        self.assertEqual(len(b.xbar16), 16)
        self.assertEqual(b.xbar16[0], 0)
        self.assertEqual(b.xbar16[15], 5)
        self.assertEqual(b.lmem_wr, PE_LMEM_WR_NOP)
        self.assertEqual(b.lmem_rd, PE_LMEM_RD_NOP)
        db = disassemble_pe_bundle(b)
        self.assertIsInstance(db, DecodedPeBundle)
        self.assertEqual(db.confidence, "O")
        self.assertEqual(db.unknown_count, 0)
        self.assertEqual(db.alu_ops[0].mnemonic, "add")

    def test_disassemble_pe_bundle_proven_and_fail_closed_unknown(self) -> None:
        # Proven E9667 + E9890 ALU opcodes
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (0xF << 5) | 0x12).mnemonic, "mov")
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (4 << 5) | 2).mnemonic, "cmov_t0")
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (4 << 5) | 2).confidence, "O")
        self.assertEqual(decode_pe_alu_lane(0, (0x3 << 9) | (1 << 5) | 2).mnemonic, "cmp_ge_t0")
        self.assertEqual(decode_pe_alu_lane(0, (0x4 << 9) | (1 << 5) | 2).mnemonic, "cmp_hi_clrc")
        self.assertEqual(decode_pe_alu_lane(0, (0x5 << 9) | (1 << 5) | 2).mnemonic, "cmp_gt_t0")
        self.assertEqual(decode_pe_alu_lane(2, (0x2 << 9) | (1 << 5) | 2).mnemonic, "sub_cmp_lt")
        self.assertEqual(decode_pe_alu_lane(2, (0x4 << 9) | (1 << 5) | 2).mnemonic, "max")
        self.assertEqual(decode_pe_alu_lane(3, (0x2 << 9) | (1 << 5) | 2).mnemonic, "min")
        self.assertEqual(decode_pe_alu_lane(3, (0x3 << 9) | (0 << 5) | 2).mnemonic, "clz")
        self.assertEqual(decode_pe_alu_lane(3, (0x3 << 9) | (1 << 5) | 2).mnemonic, "clo")
        self.assertEqual(decode_pe_alu_lane(2, (0x5 << 9) | (1 << 5) | 2).mnemonic, "abs_diff")
        self.assertEqual(decode_pe_alu_lane(0, (0xA << 9) | (1 << 5) | 2).mnemonic, "xor")
        self.assertEqual(decode_pe_alu_lane(2, (0xA << 9) | (1 << 5) | 2).mnemonic, "lsl")
        self.assertEqual(decode_pe_alu_lane(4, (0x9 << 9) | (1 << 5) | 2).mnemonic, "pack8")
        self.assertEqual(decode_pe_alu_lane(5, (0x9 << 9) | (3 << 5) | 0x18).mnemonic, "agu_cfg")
        self.assertEqual(decode_pe_alu_lane(1, (0x8 << 9) | (6 << 5) | 10).mnemonic, "add_shr")
        self.assertEqual(decode_pe_alu_lane(4, (0x7 << 9) | (1 << 5) | 2).mnemonic, "max")
        self.assertEqual(decode_pe_alu_lane(5, (0x8 << 9) | (1 << 5) | 2).mnemonic, "min")
        self.assertEqual(decode_pe_alu_lane(3, (0x7 << 9) | (7 << 5) | 7).mnemonic, "ror16")
        self.assertEqual(decode_pe_alu_lane(2, (0x1 << 9) | (3 << 5) | 0x18).mnemonic, "addc")
        self.assertEqual(decode_pe_alu_lane(0, (0xB << 9) | (1 << 5) | 2).mnemonic, "asr")
        self.assertEqual(decode_pe_alu_lane(1, (0xC << 9) | (1 << 5) | 2).confidence, "O")
        self.assertEqual(decode_pe_alu_lane(4, (0xD << 9) | (1 << 5) | 2).mnemonic, "mul")
        self.assertEqual(decode_pe_alu_lane(4, (0xD << 9) | (1 << 5) | 2).confidence, "O")
        self.assertEqual(decode_pe_alu_lane(0, (0xE << 9) | (1 << 5) | 2).confidence, "O")

        # Proven Wave 3 CTRL nibbles (0x8 jmp_rel, 0xA br_if_t0, 0xE br_if_nt0_imm0)
        for c_nib, exp_m in ((0x8, "jmp_rel"), (0xA, "br_if_t0"), (0xE, "br_if_nt0_imm0")):
            w_c = (self._make_nop_w192() & ~(0xF << 188)) | (c_nib << 188)
            db_c = disassemble_pe_bundle(self._bundle_from_w192(w_c))
            self.assertEqual(db_c.ctrl_op.mnemonic, exp_m)
            self.assertEqual(db_c.ctrl_op.confidence, "O")

        # Universal XBAR even/odd predicate bank rule (0x8..0xD: even=T0, odd=T1)
        w_xb = (self._make_nop_w192() & ~(0xF << 124) & ~(0xF << 128)) | (0xA << 124) | (0xA << 128)
        db_xb = disassemble_pe_bundle(self._bundle_from_w192(w_xb))
        self.assertEqual([(o.unit, o.mnemonic, o.operands, o.confidence) for o in db_xb.xbar_ops], [
            ("R0", "wb_t0", "L2", "O"),
            ("R1", "wb_t1", "L2", "O"),
        ])

        # Unproven ALU op4=0x6, L4:opA, and unproven srcB=0x1C must stay strictly [U]
        self.assertEqual(decode_pe_alu_lane(0, (0x6 << 9) | (1 << 5) | 2).confidence, "U")
        self.assertEqual(decode_pe_alu_lane(4, (0xA << 9) | (1 << 5) | 2).confidence, "U")
        self.assertEqual(decode_pe_alu_lane(0, (0xF << 9) | (1 << 5) | 0x1C).confidence, "U")

        # Unexecuted lane/register-symmetry generalizations must stay strictly [I] (not [O])
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (6 << 5) | 2).confidence, "I")  # L0:cmov_t1
        self.assertEqual(decode_pe_m0(0x287, 0x3, 0).confidence, "I")                       # M0 ld.ub_init [R0]
        self.assertEqual(decode_pe_m1(0x2DF, 0xC).confidence, "I")                          # M1 unpack16 [R11]
        self.assertEqual(decode_pe_lmem(0x08, 0x0A, 0).confidence, "I")                     # LMEM st.w [ptr=0]

        # Unproven M0/M1/LMEM must stay strictly [U]
        self.assertEqual(decode_pe_m0(0x3FF, 0x5, 0).confidence, "U")
        self.assertEqual(decode_pe_m1(0x3FF, 0x5).confidence, "U")
        self.assertEqual(decode_pe_lmem(0x00, 0x3E, 0).confidence, "U")

        # Bundle containing an unproven CTRL nibble (0xF/0xC) or XBAR (0xE) must report [U]
        for bad_w in (
            (self._make_nop_w192() & ~(0xF << 188)) | (0xF << 188),
            (self._make_nop_w192() & ~(0xF << 188)) | (0xC << 188),
            (self._make_nop_w192() & ~(0xF << 124)) | (0xE << 124),
        ):
            db = disassemble_pe_bundle(self._bundle_from_w192(bad_w))
            self.assertEqual(db.confidence, "U")
            self.assertGreater(db.unknown_count, 0)

    def test_simulator_fail_closed_on_unknown_ops_and_oob(self) -> None:
        s0 = decode_pe_vliw_bundle(*(struct.unpack("<Q", b)[0] for b in PE_SLOT0_PLANES), index=0)
        s1 = decode_pe_vliw_bundle(*(struct.unpack("<Q", b)[0] for b in PE_SLOT1_NOP_PLANES), index=1)

        # 1. Unknown ALU opcode (op4=0x6 on L0) and unexecuted [I] cmov (L0 ra=6)
        w_bad_alu = (self._make_nop_w192() & ~0x1FFF) | ((0x6 << 9) | (1 << 5) | 2)
        b_bad_alu = self._bundle_from_w192(w_bad_alu, index=2)
        stream = struct.pack("<5I", 0x02000000, 0x00000000, 0x01000000, 0x01000000, 0x01000000)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, b_bad_alu), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_alu")

        w_i_cmov = (self._make_nop_w192() & ~0x1FFF) | ((0x0 << 9) | (6 << 5) | 2)
        b_i_cmov = self._bundle_from_w192(w_i_cmov, index=2)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, b_i_cmov), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_alu")

        # 1b. Unexecuted [I] M0 (0x287 h=3), [I] LMEM (wr=0x08 rd=0x0A), and [U] XBAR (0xE) fail closed
        w_i_m0 = (self._make_nop_w192() & ~(0x3FF << 78) & ~(0xF << 98)) | (0x287 << 78) | (0x3 << 98)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, self._bundle_from_w192(w_i_m0, index=2)), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_m0")

        w_i_lm = (self._make_nop_w192() & ~(0x3F << 115) & ~(0x3F << 109)) | (0x08 << 115) | (0x0A << 109)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, self._bundle_from_w192(w_i_lm, index=2)), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_lmem")

        w_u_xb = (self._make_nop_w192() & ~(0xF << 124)) | (0xE << 124)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, self._bundle_from_w192(w_u_xb, index=2)), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_xbar")

        # 2. Unknown M0 op
        w_bad_m0 = (self._make_nop_w192() & ~(0x3FF << 78)) | (0x3FF << 78)
        b_bad_m0 = self._bundle_from_w192(w_bad_m0, index=2)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, b_bad_m0), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_m0")

        # 3. Unknown CTRL nibble (0xF)
        w_bad_ctrl = (self._make_nop_w192() & ~(0xF << 188)) | (0xF << 188)
        b_bad_ctrl = self._bundle_from_w192(w_bad_ctrl, index=2)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(stream, (s0, s1, b_bad_ctrl), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_unknown_ctrl")

        # 4. Out-of-bounds template index
        bad_idx_stream = struct.pack("<I", 0x09000000)
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(bad_idx_stream, (s0, s1), 0, bytearray(64))
        self.assertEqual(ctx.exception.reason, "pe_template_oob")

        # 5. Cycle budget exhaustion on infinite NOP stream
        nop_stream = struct.pack("<8I", *([0x01000000] * 8))
        with self.assertRaises(ZimaFault) as ctx:
            ZimaPeVliwSimulator().run(nop_stream, (s0, s1), 0, bytearray(64), max_cycles=4)
        self.assertEqual(ctx.exception.reason, "pe_cycle_budget_exceeded")

    def test_scalar_emulator_opt_in_pe_handler_vs_default_fail_closed(self) -> None:
        code = struct.pack("<3H", 0x000A, 0x0009, 0x0004)  # pe_sync; pe_exec; wait
        # Default pe_handler=None MUST fail closed on 0x000a
        emu_default = ZimaScalarEmulator()
        emu_default.map_region(0x0000, len(code), code, writable=False)
        with self.assertRaises(ZimaFault) as ctx:
            emu_default.run(0x0000, max_steps=10)
        self.assertEqual(ctx.exception.reason, "unsupported_op00")

        # Explicit opt-in pe_handler receives 0x000a and 0x0009 cleanly
        seen: list[int] = []
        emu_opt = ZimaScalarEmulator(pe_handler=lambda e, hw: seen.append(hw))
        emu_opt.map_region(0x0000, len(code), code, writable=False)
        stop = emu_opt.run(0x0000, max_steps=10)
        self.assertEqual(stop, "wait")
        self.assertEqual(seen, [0x000A, 0x0009])


    def test_wave4_opt_in_decoder_and_fail_closed(self) -> None:
        # Baseline (wave4=False) retains E9890/E9893 strictness
        self.assertEqual(decode_pe_alu_lane(3, (0x6 << 9) | (1 << 5) | 2).confidence, "U")
        self.assertEqual(decode_pe_alu_lane(4, (0x5 << 9) | (1 << 5) | 2).confidence, "U")
        self.assertEqual(decode_pe_alu_lane(2, (0x8 << 9) | (1 << 5) | 2).confidence, "U")
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (0xF << 5) | 0x1B).confidence, "U")
        self.assertEqual(decode_pe_m0(0x397, 0x6, 0).confidence, "U")

        # Wave 4 (wave4=True) promotes live-verified E9894 ops to [O]
        self.assertEqual(decode_pe_alu_lane(0, (0x0 << 9) | (0x8 << 5) | 0x12, wave4=True).mnemonic, "set_simd16")
        self.assertEqual(decode_pe_alu_lane(2, (0x0 << 9) | (0x2 << 5) | 0x05, wave4=True).operands, "m1_ptr1")
        self.assertEqual(decode_pe_alu_lane(0, (0x2 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "cmp_hs_t0")
        self.assertEqual(decode_pe_alu_lane(2, (0x3 << 9) | (0xF << 5) | 3, wave4=True).mnemonic, "neg")
        self.assertEqual(decode_pe_alu_lane(1, (0x4 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "cmp_hi_t1")
        self.assertEqual(decode_pe_alu_lane(4, (0x5 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "smuad")
        self.assertEqual(decode_pe_alu_lane(3, (0x6 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "sub_sat0")
        self.assertEqual(decode_pe_alu_lane(2, (0x8 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "clamp_asr")
        self.assertEqual(decode_pe_alu_lane(3, (0x9 << 9) | (1 << 5) | 2, wave4=True).mnemonic, "pack16")
        self.assertEqual(decode_pe_alu_lane(4, (0xA << 9) | (1 << 5) | 2, wave4=True).mnemonic, "sel_t0")
        self.assertEqual(decode_pe_m0(0x397, 0x6, 0, wave4=True).mnemonic, "ld.2sh")
        self.assertEqual(decode_pe_m1(0x387, 0xA, (7 << 3) | 7, wave4=True).operands, "[ptr0+=4], M0")
        self.assertEqual(decode_pe_lmem(0x00, 0x11, 0, wave4=True).operands, "[R2+imm_c]")

        # Unproven FPU (L1 op4 ra=0xF) and unproven M0 wsrc=7 / M1 wsrc=6 stay fail-closed [U]
        self.assertEqual(decode_pe_alu_lane(1, (0x4 << 9) | (0xF << 5) | 2, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_m0(0x387, 0xA, 7, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_m1(0x387, 0xA, (7 << 3) | 6, wave4=True).confidence, "U")

    def test_wave4_simulator_packed_clamp_smuad_shift_and_fail_closed(self) -> None:
        slot0 = decode_pe_vliw_bundle(*(int.from_bytes(p, "little") for p in PE_SLOT0_PLANES), index=0)
        slot1 = decode_pe_vliw_bundle(*(int.from_bytes(p, "little") for p in PE_SLOT1_NOP_PLANES), index=1)

        def _pack_bnd(idx: int, lanes: dict[int, int], wb: dict[int, int], ctrl: int = PE_CTRL_NORMAL):
            w = 0
            for li in range(6):
                lv = lanes.get(li, PE_LANE_NOP)
                w |= (lv & 0x1FFF) << (13 * li)
            w |= (PE_M_NOP & 0x3FF) << 78
            w |= (PE_M_NOP & 0x3FF) << 88
            p1_hi = (
                ((PE_LMEM_RD_NOP & 0x3F) << 34)
                | (0xF << 40)
                | (0xF << 47)
                | ((PE_LMEM_WR_NOP & 0x3F) << 51)
                | ((wb.get(0, PE_XBAR_NOP) & 0xF) << 60)
            )
            w |= (p1_hi >> 34) << 98
            for r in range(1, 16):
                w |= (wb.get(r, PE_XBAR_NOP) & 0xF) << (128 + 4 * (r - 1))
            w |= (ctrl & 0xF) << 188
            return decode_pe_vliw_bundle(w & ((1 << 64) - 1), (w >> 64) & ((1 << 64) - 1), (w >> 128) & ((1 << 64) - 1), index=idx)

        # b2: L5 agu_cfg r0, R0 (pe_cfg[0]=0xFF80007F -> [-128,+127]); L4 smuad R1, R2 -> R5; L3 sub_sat0 R3, R4 -> R6
        b2 = _pack_bnd(
            2,
            {
                5: (0x9 << 9) | (0 << 5) | 0,
                4: (0x5 << 9) | (1 << 5) | 2,
                3: (0x6 << 9) | (3 << 5) | 4,
            },
            {5: 4, 6: 3},
        )
        # b3: L2 clamp_asr R7, #0 -> R8 (clamps -200 -> -128); L3 lsr R9, #32 -> R10 (saturates to 0)
        b3 = _pack_bnd(
            3,
            {
                2: (0x8 << 9) | (7 << 5) | 0x17,
                3: (0xC << 9) | (9 << 5) | 0x12,
            },
            {8: 2, 10: 3},
        )
        stream = struct.pack("<6I", 2 << 24, (3 << 24) | (32 << 16), 0, 1 << 24, 1 << 24, 1 << 24)
        sim = ZimaPeVliwSimulator(wave4=True)
        sim.regs[0] = 0xFF80007F
        sim.regs[1] = ((-3 & 0xFFFF) << 16) | (4 & 0xFFFF)
        sim.regs[2] = ((5 & 0xFFFF) << 16) | (6 & 0xFFFF)
        sim.regs[3] = 5
        sim.regs[4] = 12
        sim.regs[7] = (-200) & 0xFFFFFFFF
        sim.regs[9] = 0x12345678
        sim.run(stream, (slot0, slot1, b2, b3), 0, bytearray(0x100))
        self.assertEqual(sim.regs[5], (4 * 6 + (-3) * 5) & 0xFFFFFFFF)  # 9
        self.assertEqual(sim.regs[6], 0)  # max(0, 5 - 12) == 0
        self.assertEqual(sim.regs[8], (-128) & 0xFFFFFFFF)  # clamp(-200, -128, 127)
        self.assertEqual(sim.regs[10], 0)  # lsr by 32 saturates to 0

        # Same stream MUST fault fail-closed when wave4=False!
        sim_base = ZimaPeVliwSimulator(wave4=False)
        with self.assertRaises(ZimaFault):
            sim_base.run(stream, (slot0, slot1, b2, b3), 0, bytearray(0x100))


class TestCanonicalSabinCorpus(unittest.TestCase):
    def setUp(self) -> None:
        self.sabin_dir = _locate_canonical_sabin_dir()
        if self.sabin_dir is None:
            self.skipTest("canonical ILCE-6400 2.00 sabin/ directory not present")

    def test_all_58_canonical_containers(self) -> None:
        summary = scan_sabin_corpus(self.sabin_dir)
        self.assertEqual(summary["container_count"], 58)
        self.assertEqual(summary["sub_image_count"], 80)
        self.assertEqual(summary["dma_descriptor_count"], 459)
        self.assertEqual(summary["pe_vliw"]["segment_count"], 189)
        self.assertEqual(summary["pe_vliw"]["slot0_invariant_ok"], 189)
        self.assertEqual(summary["pe_vliw"]["slot1_nop_invariant_ok"], 189)
        self.assertEqual(summary["pe_vliw"]["bundle_count_192bit"], 13204)
        self.assertEqual(summary["scalar_cfg"]["unknown_U"], 1)
        self.assertEqual(summary["pure_scalar_spec_ready_count"], 7)
        self.assertEqual(summary["active_pe_or_nested_decompiled_count"], 51)
        self.assertEqual(
            summary["pure_scalar_spec_ready_files"],
            [
                "sa_pcmcc.bin",
                "sa_replacer.bin",
                "sa_shapep.bin",
                "sa_zima_startup_minna.bin",
                "sa_zima_startup_minna1.bin",
                "sa_zima_startup_zma0.bin",
                "sa_zima_startup_zma1.bin",
            ],
        )
        by_file = {c["file"]: c for c in summary["containers"]}
        # Trailing nested PE sub-images must be caught fail-closed
        self.assertEqual(by_file["sa_apollo.bin"]["nested_sub_count"], 14)
        self.assertFalse(by_file["sa_apollo.bin"]["pure_scalar_spec_ready"])
        # Embedded 0x000a/0x0009 PE trampoline must keep audio stub containers DECOMPILED
        self.assertGreaterEqual(by_file["sa_bd_lpcmenc.bin"]["raw_pe_trampoline_hits"], 1)
        self.assertFalse(by_file["sa_bd_lpcmenc.bin"]["pure_scalar_spec_ready"])
        # entry_va=0x50000000 sub-images must decode scalar code cleanly
        self.assertGreater(by_file["sa_replacer.bin"]["sub_images"][0]["cfg_insns"], 0)
        self.assertTrue(by_file["sa_replacer.bin"]["pure_scalar_spec_ready"])

    def test_live_binary_replay_proofs(self) -> None:
        rep = run_binary_replay_proofs(self.sabin_dir)
        self.assertTrue(rep["all_passed"])
        self.assertEqual(len(rep["proofs"]), 5)



    def test_e9666_pe_vliw_and_dead_stub_audit(self) -> None:
        rep = audit_pe_vliw_corpus(self.sabin_dir)
        pv = rep["pe_vliw_corpus"]
        self.assertEqual(pv["segment_count"], 189)
        self.assertEqual(pv["bundle_count_total"], 13204)
        self.assertEqual(pv["unique_bundle_count"], 3781)
        self.assertEqual(pv["max_bundles_per_segment"], 128)
        self.assertTrue(pv["fits_7bit_index"])
        self.assertEqual(pv["slot0_invariant_ok"], 189)
        self.assertEqual(pv["slot1_nop_invariant_ok"], 189)
        self.assertEqual(
            pv["unobserved_ctrl_nibbles"], ["0x0", "0x3", "0x4", "0x5", "0x6", "0x7"]
        )
        self.assertEqual(pv["inner_alu_m_shifter_opcodes"], "U")

        ps = rep["pe_stream_corpus"]
        self.assertEqual(ps["clean_subimages"], 30)
        self.assertEqual(ps["stream_words_total"], 5830)
        self.assertEqual(ps["return_epilogue_3nop_ok"], 77)
        self.assertEqual(ps["return_epilogue_3nop_bad"], 0)
        self.assertEqual(ps["sign_flag_total"], 87)
        self.assertEqual(ps["sign_flag_paired_ge80_imm"], 87)
        self.assertEqual(ps["branch_l3_disp9_aligned_in_stream"], 166)

        sh = rep["sha256_rosetta_stone"]
        self.assertTrue(sh["all_matched"])
        self.assertEqual(sh["anchors_matched"], 12)
        self.assertEqual(sh["pure_shifter_anchor_count"], 3)

        ds = rep["dead_pe_stub_audit"]
        self.assertEqual(ds["verified_count"], 2)
        self.assertEqual(ds["verified_files"], ["sa_bd_lpcmenc.bin", "sa_zma_lpcmdec.bin"])
        self.assertEqual(len(ds["excluded_runtime_overlay_pe_files"]), 9)

        lpcm = rep["lpcm_scalar_replays"]
        self.assertTrue(lpcm["all_passed"])
        self.assertEqual(len(lpcm["proofs"]), 2)



    def test_e9667_pe_vliw_live_crypto_and_rotate90_replays(self) -> None:
        rep = run_e9667_pe_replay_proofs(self.sabin_dir)
        self.assertTrue(rep["all_passed"])
        self.assertEqual(rep["promoted_active_pe_containers"], ["sa_aes_sha2.bin", "sa_rotate90.bin"])

        aes = rep["sa_aes_sha2"]
        self.assertEqual(aes["embedded_pe_codebook_count"], 13)
        self.assertEqual(aes["aes_codebook_bundles"], 117)
        self.assertEqual(aes["aes_codebook_unknown_ops"], 0)
        self.assertEqual(aes["aes_bundles_executed"], 117)
        self.assertEqual(aes["sha256_codebook_bundles"], 73)
        self.assertEqual(aes["sha256_codebook_unknown_ops"], 0)
        self.assertEqual(aes["sha256_bundles_executed"], 73)
        self.assertEqual(aes["scalar_cfg_non_O"], 0)
        self.assertEqual(len(aes["sha256_direct_pe_vectors"]), 4)
        self.assertEqual(len(aes["hmac_sha256_scalar_pe_cosim"]), 2)
        self.assertEqual(
            aes["hmac_sha256_scalar_pe_cosim"][0]["hmac128_out_hex"],
            "5bdcc146bf60754e6a042426089575c7",
        )
        self.assertEqual(len(aes["aes256_ctr_direct_pe_vectors"]), 12)
        self.assertTrue(all(v["guard_ok"] and v["pass"] for v in aes["aes256_ctr_direct_pe_vectors"]))
        self.assertTrue(aes["aes256_ctr_scalar_pe_cosim"]["pass"])
        self.assertTrue(aes["aes256_ctr_128bit_carry_wraparound"]["pass"])

        r90 = rep["sa_rotate90"]
        self.assertEqual(r90["codebook_bundles"], 28)
        self.assertEqual(r90["codebook_unknown_ops"], 0)
        self.assertEqual(r90["bundles_executed"], 28)
        self.assertEqual(r90["scalar_cfg_non_O"], 0)
        self.assertEqual(len(r90["uyvy_rotation_kernels"]), 4)
        self.assertEqual(sum(k["bytes_verified"] for k in r90["uyvy_rotation_kernels"]), 17408)

        cov = rep["corpus_pe_vliw_decode_coverage"]
        self.assertEqual(cov["total_bundles"], 13204)
        self.assertEqual(cov["fully_decoded_O_bundles"], 6563)



    def test_e9890_pe_vliw_wave3_9container_replays(self) -> None:
        rep = run_e9890_pe_replay_proofs(self.sabin_dir)
        self.assertEqual(rep["evidence"], "E9890")
        self.assertEqual(rep["containers_verified"], 9)
        self.assertEqual(
            rep["promoted_spec_ready_containers"],
            ["sa_cecil.bin", "sa_dcv.bin", "sa_fec_enc32.bin", "sa_nlap.bin", "sa_zphdefdet.bin"],
        )
        self.assertEqual(
            rep["retained_decompiled_nested_containers"],
            ["sa_aed.bin", "sa_bayes_tracker.bin", "sa_bayes_tracker_edge.bin", "sa_sftfcs.bin"],
        )
        self.assertEqual(rep["total_bundles_executed"], 507)
        expected_bundles = {
            "sa_fec_enc32": 60,
            "sa_zphdefdet": 41,
            "sa_dcv": 26,
            "sa_bayes_tracker": 19,
            "sa_bayes_tracker_edge": 19,
            "sa_aed": 37,
            "sa_sftfcs": 85,
            "sa_nlap": 93,
            "sa_cecil": 127,
        }
        for key, n_b in expected_bundles.items():
            entry = rep["containers"][key]
            self.assertTrue(entry["pass"], key)
            self.assertEqual(entry["codebook_bundles"], n_b, key)
            self.assertEqual(entry["bundles_executed"], n_b, key)
            self.assertEqual(entry["codebook_unknown_ops"], 0, key)
        cov = rep["corpus_pe_vliw_decode_coverage"]
        self.assertEqual(cov["total_bundles"], 13204)
        self.assertEqual(cov["fully_decoded_O_bundles"], 6563)
        self.assertEqual(cov["zero_unknown_bundles"], 8676)

    def test_e9667_every_corpus_O_signature_is_live_executed(self) -> None:
        def _raw_o_keys(bundle):
            db = disassemble_pe_bundle(bundle)
            keys = set()
            if db.ctrl_op.confidence == "O":
                keys.add(("CTRL", bundle.is_slot0_return, bundle.ctrl))
            if not bundle.is_slot0_return and not bundle.is_slot1_nop:
                for li, lv in enumerate(bundle.alu_lanes):
                    if lv != PE_LANE_NOP:
                        op = next(o for o in db.alu_ops if o.unit == f"L{li}")
                        if op.confidence == "O":
                            op4 = (lv >> 9) & 0xF
                            ra = (lv >> 5) & 0xF
                            if op4 == 0 and 4 <= ra <= 7:
                                keys.add(("ALU", li, 0, "cmov", ra))
                            elif op4 == 3 and li == 3 and ra in (0, 1):
                                keys.add(("ALU", 3, 3, ra))
                            else:
                                keys.add(("ALU", li, op4))
            if db.m0_op is not None and db.m0_op.confidence == "O":
                keys.add(("M0", bundle.m0, bundle.m0_mode))
            if db.m1_op is not None and db.m1_op.confidence == "O":
                keys.add(("M1", bundle.m1, bundle.m1_mode))
            if db.lmem_op is not None and db.lmem_op.confidence == "O":
                keys.add(("LMEM", bundle.lmem_op, bundle.lmem_rd))
            if not bundle.is_slot0_return and not bundle.is_slot1_nop:
                for r, xv in enumerate(bundle.xbar16):
                    if xv != PE_XBAR_NOP:
                        op = next(o for o in db.xbar_ops if o.unit == f"R{r}")
                        if op.confidence == "O":
                            if 8 <= xv <= 13:
                                keys.add(("XBAR", xv, r & 1))
                            else:
                                keys.add(("XBAR", xv))
            return keys

        live_files = (
            "sa_aes_sha2.bin",
            "sa_rotate90.bin",
            "sa_fec_enc32.bin",
            "sa_zphdefdet.bin",
            "sa_dcv.bin",
            "sa_bayes_tracker.bin",
            "sa_bayes_tracker_edge.bin",
            "sa_aed.bin",
            "sa_sftfcs.bin",
            "sa_nlap.bin",
            "sa_cecil.bin",
        )
        live_keys = set()
        for fn in live_files:
            raw_l = (self.sabin_dir / fn).read_bytes()
            sub_l = parse_sabin_container(raw_l, fn).sub_images[0]
            seg_l = next(s for s in sub_l.segments if s.pe_bundle_count is not None)
            for b in extract_pe_vliw_bundles(raw_l, sub_l, seg_l):
                live_keys |= _raw_o_keys(b)
            if fn == "sa_aes_sha2.bin":
                b_sha = next(b for _, b in extract_embedded_pe_codebooks(raw_l) if len(b) == 73)
                for b in b_sha:
                    live_keys |= _raw_o_keys(b)

        corpus_keys = set()
        for path in sorted(self.sabin_dir.glob("*.bin")):
            raw = path.read_bytes()
            if len(raw) < 4 or struct.unpack_from("<I", raw, 0)[0] != SABIN_MAGIC:
                continue
            c = parse_sabin_container(raw, path.name)
            for sub in c.sub_images:
                for seg in sub.segments:
                    if seg.pe_bundle_count is None:
                        continue
                    for b in extract_pe_vliw_bundles(raw, sub, seg):
                        corpus_keys |= _raw_o_keys(b)

        unexecuted_o = sorted(corpus_keys - live_keys)
        self.assertEqual(unexecuted_o, [], f"Corpus [O] signatures never executed in live replays: {unexecuted_o}")


    def test_e9894_pe_vliw_wave4_8container_replays(self) -> None:
        rep = run_e9894_pe_replay_proofs(self.sabin_dir)
        self.assertEqual(rep["evidence"], "E9894")
        self.assertEqual(rep["containers_verified"], 8)
        self.assertTrue(rep["c1a_containers_closed_100pct"])
        self.assertEqual(
            rep["promoted_spec_ready_containers"],
            [
                "sa_defect.bin",
                "sa_frc2.bin",
                "sa_lfnr_minna0.bin",
                "sa_lfnr_minna1.bin",
                "sa_lfnr_zma0.bin",
                "sa_sftfcs.bin",
                "sa_smod.bin",
                "sa_tbox.bin",
            ],
        )
        self.assertEqual(rep["total_sub_images_verified"], 15)
        self.assertEqual(rep["total_codebooks_verified"], 56)
        self.assertEqual(rep["total_bundles_executed_unique"], 2415)
        self.assertEqual(rep["total_bundles_covered_all_codebooks"], 3557)
        self.assertEqual(rep["total_scalar_cfg_insns_verified"], 24923)
        self.assertEqual(rep["total_scalar_cfg_non_O_outside_trampoline"], 0)
        self.assertEqual(rep["corpus_nested_overlays_discovered"], 97)
        self.assertEqual(rep["wave4_delta_O_counts"]["unexecuted_wave4_O_count"], 0)

        for fn, entry in rep["containers"].items():
            self.assertEqual(entry["bundles_executed_unique"], entry["bundles_unique"], fn)
            self.assertEqual(entry["scalar_cfg_non_O_outside_trampoline"], 0, fn)

        cov = rep["corpus_pe_vliw_decode_coverage_wave4"]
        self.assertEqual(cov["total_bundles"], 13204)
        self.assertEqual(cov["fully_decoded_O_bundles"], 9461)
        self.assertEqual(cov["zero_unknown_bundles"], 11663)

        receipt = REPO_ROOT / "artifacts/tests/tier1-vcdcodec-e9894/pe_vliw_replay_receipt.json"
        if receipt.is_file():
            raw = receipt.read_bytes()
            self.assertNotIn(b"\r", raw)
            expected_raw = (json.dumps(rep, indent=2) + "\n").encode("utf-8")
            self.assertEqual(raw, expected_raw)

    def test_e9894_every_wave4_corpus_O_signature_is_live_executed(self) -> None:
        def _raw_o_keys_w4(bundle):
            db = disassemble_pe_bundle(bundle, wave4=True)
            keys = set()
            if db.ctrl_op.confidence == "O":
                keys.add(("CTRL", bundle.is_slot0_return, bundle.ctrl))
            if not bundle.is_slot0_return and not bundle.is_slot1_nop:
                for li, lv in enumerate(bundle.alu_lanes):
                    if lv != PE_LANE_NOP:
                        op = next(o for o in db.alu_ops if o.unit == f"L{li}")
                        if op.confidence == "O":
                            op4 = (lv >> 9) & 0xF
                            ra = (lv >> 5) & 0xF
                            if op4 == 0 and 4 <= ra <= 7:
                                keys.add(("ALU", li, 0, "cmov", ra))
                            elif op4 == 0 and ((li == 0 and ra == 8) or (li == 2 and ra == 2)):
                                keys.add(("ALU", li, 0, ra))
                            elif op4 == 3 and li == 3 and ra in (0, 1):
                                keys.add(("ALU", 3, 3, ra))
                            else:
                                keys.add(("ALU", li, op4))
            if db.m0_op is not None and db.m0_op.confidence == "O":
                keys.add(("M0", bundle.m0, bundle.m0_mode))
            if db.m1_op is not None and db.m1_op.confidence == "O":
                keys.add(("M1", bundle.m1, bundle.m1_mode))
            if db.lmem_op is not None and db.lmem_op.confidence == "O":
                keys.add(("LMEM", bundle.lmem_op, bundle.lmem_rd))
            if not bundle.is_slot0_return and not bundle.is_slot1_nop:
                for r, xv in enumerate(bundle.xbar16):
                    if xv != PE_XBAR_NOP:
                        op = next(o for o in db.xbar_ops if o.unit == f"R{r}")
                        if op.confidence == "O":
                            if 8 <= xv <= 13:
                                keys.add(("XBAR", xv, r & 1))
                            else:
                                keys.add(("XBAR", xv))
            return keys

        live_files_e9667_e9890 = (
            "sa_aes_sha2.bin", "sa_rotate90.bin", "sa_fec_enc32.bin", "sa_zphdefdet.bin",
            "sa_dcv.bin", "sa_bayes_tracker.bin", "sa_bayes_tracker_edge.bin",
            "sa_aed.bin", "sa_sftfcs.bin", "sa_nlap.bin", "sa_cecil.bin",
        )
        live_files_e9894 = (
            "sa_lfnr_minna0.bin", "sa_lfnr_minna1.bin", "sa_lfnr_zma0.bin",
            "sa_defect.bin", "sa_sftfcs.bin", "sa_smod.bin", "sa_tbox.bin", "sa_frc2.bin",
        )
        live_keys = set()
        for fn in live_files_e9667_e9890:
            raw_l = (self.sabin_dir / fn).read_bytes()
            sub_l = parse_sabin_container(raw_l, fn).sub_images[0]
            seg_l = next(s for s in sub_l.segments if s.pe_bundle_count is not None)
            for b in extract_pe_vliw_bundles(raw_l, sub_l, seg_l):
                live_keys |= _raw_o_keys_w4(b)
            if fn == "sa_aes_sha2.bin":
                b_sha = next(b for _, b in extract_embedded_pe_codebooks(raw_l) if len(b) == 73)
                for b in b_sha:
                    live_keys |= _raw_o_keys_w4(b)
        for fn in live_files_e9894:
            raw_l = (self.sabin_dir / fn).read_bytes()
            for _, bnds in extract_embedded_pe_codebooks(raw_l):
                for b in bnds:
                    live_keys |= _raw_o_keys_w4(b)

        corpus_keys = set()
        for path in sorted(self.sabin_dir.glob("*.bin")):
            raw = path.read_bytes()
            if len(raw) < 4 or struct.unpack_from("<I", raw, 0)[0] != SABIN_MAGIC:
                continue
            c = parse_sabin_container(raw, path.name)
            for sub in c.sub_images:
                for seg in sub.segments:
                    if seg.pe_bundle_count is None:
                        continue
                    for b in extract_pe_vliw_bundles(raw, sub, seg):
                        corpus_keys |= _raw_o_keys_w4(b)

        unexecuted_o = sorted(corpus_keys - live_keys)
        self.assertEqual(unexecuted_o, [], f"Wave 4 corpus [O] signatures never executed: {unexecuted_o}")

    def test_e9901_pe_vliw_wave5_11container_replays_and_receipt(self) -> None:
        rep = run_e9901_pe_replay_proofs(self.sabin_dir)
        self.assertEqual(rep["experiment"], "E9901")
        self.assertEqual(rep["containers_verified"], 11)
        self.assertEqual(tuple(rep["target_containers"]), E9901_TARGET_CONTAINERS)
        self.assertEqual(rep["non_O_pe_bundles_total"], 0)
        self.assertEqual(rep["non_O_scalar_insns_total"], 0)
        self.assertEqual(rep["wave5_delta_tables"]["unexecuted_wave5_O_count"], 0)
        self.assertEqual(rep["total_bundles_covered_all_codebooks"], 7815)
        self.assertEqual(rep["total_scalar_cfg_insns_verified"], 77194)

        cov = rep["corpus_pe_vliw_decode_coverage_wave5"]
        self.assertEqual(cov["total_bundles"], 13204)
        self.assertEqual(cov["fully_decoded_O_bundles"], 11760)
        self.assertEqual(cov["zero_unknown_bundles"], 13194)

        receipt = REPO_ROOT / "artifacts/tests/tier1-vcdcodec-e9901/pe_vliw_replay_receipt.json"
        if receipt.is_file():
            raw = receipt.read_bytes()
            self.assertNotIn(b"\r", raw)
            expected_raw = (json.dumps(rep, indent=2) + "\n").encode("utf-8")
            self.assertEqual(raw, expected_raw)



class TestZimaWave5OptInAndFailClosed(unittest.TestCase):
    """Verify opt-in wave5=True scalar FPU/rotcr and PE VLIW semantics and fail-closed defaults."""

    def test_scalar_fpu_and_rotcr_opt_in_and_fail_closed(self) -> None:
        # Default (wave5=False): 0x34..0x39 are unknown [U] and 0x006n rotcr stays [I]; executor faults
        for op8 in (0x34, 0x35, 0x36, 0x37, 0x38, 0x39):
            hw = (op8 << 8) | 0x21  # rn=2, rd=1
            self.assertEqual(decode_insn(hw).confidence, "U")
            self.assertEqual(decode_insn(hw, wave5=True).confidence, "O")
            emu_def = ZimaScalarEmulator()
            emu_def.map_region(0, 16, struct.pack("<HH", hw, 0x0004))
            with self.assertRaises(ZimaFault):
                emu_def.run(0, max_steps=4)

        self.assertEqual(decode_insn(0x0062).confidence, "I")
        self.assertEqual(decode_insn(0x0062, wave5=True).confidence, "O")
        emu_def_rot = ZimaScalarEmulator()
        emu_def_rot.map_region(0, 16, struct.pack("<HH", 0x0062, 0x0004))
        with self.assertRaises(ZimaFault):
            emu_def_rot.run(0, max_steps=4)

        # Opt-in wave5=True: execute itof -> fmul -> fadd -> fsub -> fdiv -> ftoi + 64-bit rotcr
        prog = struct.pack(
            "<HHHHHHHHHH",
            0x3911,  # itof r1, r1 (10 -> 10.0)
            0x3922,  # itof r2, r2 (4 -> 4.0)
            0x3621,  # fmul r1, r2 (40.0)
            0x3421,  # fadd r1, r2 (44.0)
            0x3521,  # fsub r1, r2 (40.0)
            0x3721,  # fdiv r1, r2 (10.0)
            0x3813,  # ftoi r3, r1 (10)
            0x0001,  # clrt
            0x0065,  # rotcr r5 (hi=3 -> hi=1, T=1)
            0x0064,  # rotcr r4 (lo=4 -> lo=0x80000002, T=0)
        ) + struct.pack("<H", 0x0004)
        emu = ZimaScalarEmulator(wave5=True)
        emu.map_region(0, 64, prog)
        emu.regs[1] = 10
        emu.regs[2] = 4
        emu.regs[4] = 4
        emu.regs[5] = 3
        self.assertEqual(emu.run(0, max_steps=32), "wait")
        self.assertEqual(emu.regs[3], 10)
        self.assertEqual(emu.regs[5], 1)
        self.assertEqual(emu.regs[4], 0x80000002)
        self.assertEqual(emu.t_flag, 0)

    def test_pe_wave5_decoders_strict_opt_in_and_fail_closed(self) -> None:
        # L0:op6 tstz, L0:op7 abs_diff, L2:op7 pack16_hi, L3:op4 shift_t0t1, L4:op2 fmul, L4:op4 range_acc
        checks = [
            (0, (0x6 << 9) | (2 << 5) | 3, "tstz_t0"),
            (1, (0x6 << 9) | (2 << 5) | 3, "tstz_t1"),
            (0, (0x7 << 9) | (4 << 5) | 0x17, "abs_diff"),
            (2, (0x6 << 9) | (4 << 5) | 5, "sub_sat0"),
            (4, (0x6 << 9) | (4 << 5) | 5, "sub_sat0"),
            (2, (0x7 << 9) | (4 << 5) | 5, "pack16_hi"),
            (3, (0x4 << 9) | (1 << 5) | 6, "shift_t0t1"),
            (4, (0x2 << 9) | (4 << 5) | 5, "fmul"),
            (4, (0x4 << 9) | (0 << 5) | 8, "range_acc"),
        ]
        for lane, w13, expected_mnem in checks:
            self.assertEqual(decode_pe_alu_lane(lane, w13, wave4=True).confidence, "U")
            op5 = decode_pe_alu_lane(lane, w13, wave5=True)
            self.assertEqual(op5.confidence, "O")
            self.assertEqual(op5.mnemonic, expected_mnem)

        # M0 mode=0x1 (ld.sb), M1 wsrc=6 (M1 bypass), LMEM ptr_nop / delayed ld.w
        self.assertEqual(decode_pe_m0(0x0AA, 0x1, 0, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_m0(0x0AA, 0x1, 0, wave5=True).mnemonic, "ld.sb")
        self.assertEqual(decode_pe_m1(0x382, 0xA, (7 << 3) | 6, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_m1(0x382, 0xA, (7 << 3) | 6, wave5=True).confidence, "O")
        self.assertEqual(decode_pe_lmem(3 << 3, 0x00, 0, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_lmem(3 << 3, 0x00, 0, wave5=True).mnemonic, "ptr_nop")
        self.assertEqual(decode_pe_lmem(4 << 3, 0x00, 0, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_lmem(4 << 3, 0x00, 0, wave5=True).mnemonic, "ld.w_delay")


class TestZimaWave6OptInAndFailClosed(unittest.TestCase):
    """Verify opt-in wave6=True PE VLIW deltas, fail-closed defaults, and live replay receipt."""

    def test_pe_wave6_decoders_strict_opt_in_and_fail_closed(self) -> None:
        # LMEM ld.w [ptr+=R7] (op=0, rd=0x37): [U] under wave4/wave5, [O] under wave6
        self.assertEqual(decode_pe_lmem(0, 0x37, 0).confidence, "U")
        self.assertEqual(decode_pe_lmem(0, 0x37, 0, wave4=True).confidence, "U")
        self.assertEqual(decode_pe_lmem(0, 0x37, 0, wave5=True).confidence, "U")
        op_lm = decode_pe_lmem(0, 0x37, 0, wave6=True)
        self.assertEqual(op_lm.confidence, "O")
        self.assertEqual(op_lm.mnemonic, "ld.w")
        self.assertEqual(op_lm.operands, "[ptr+=R7]")

        # M0/M1 Wave-6 pairs stay [I] under wave5=True and promote to [O] only under wave6=True
        self.assertEqual(decode_pe_m0(0x192, 0x0, 0, wave5=True).confidence, "I")
        self.assertEqual(decode_pe_m0(0x192, 0x0, 0, wave6=True).confidence, "O")
        self.assertEqual(decode_pe_m1(0x208, 0x0, PE_LMEM_WR_NOP, wave5=True).confidence, "I")
        self.assertEqual(decode_pe_m1(0x208, 0x0, PE_LMEM_WR_NOP, wave6=True).confidence, "O")

    def test_wave6_pe_vliw_replays_and_receipt(self) -> None:
        sabin_dir = _locate_canonical_sabin_dir()
        if sabin_dir is None:
            self.skipTest("canonical SABIN directory not present")
        rep = run_wave6_pe_replay_proofs(sabin_dir)
        self.assertEqual(rep["experiment"], "E3600017")
        self.assertEqual(tuple(rep["target_containers"]), WAVE6_TARGET_CONTAINERS)
        self.assertEqual(rep["promoted_spec_ready_containers"], ["sa_zoom_nr.bin"])
        self.assertEqual(
            rep["retained_decompiled_containers"],
            ["sa_aed.bin", "sa_dfdet.bin", "sa_dtcf.bin", "sa_motionshot.bin", "sa_staple.bin"],
        )
        self.assertEqual(rep["wave6_delta_tables"]["unexecuted_wave6_O_count"], 0)
        self.assertEqual(rep["total_bundles_executed_unique"], 543)
        self.assertEqual(rep["total_bundles_covered_all_codebooks"], 545)
        self.assertEqual(rep["promoted"]["sa_zoom_nr.bin"]["non_O_pe_bundles"], 0)
        self.assertEqual(rep["promoted"]["sa_zoom_nr.bin"]["non_O_scalar_insns"], 0)

        cov = rep["corpus_pe_vliw_decode_coverage_wave6"]
        self.assertEqual(cov["total_bundles"], 13204)
        self.assertEqual(cov["fully_decoded_O_bundles"], 11898)
        self.assertEqual(cov["zero_unknown_bundles"], 13194)

        receipt = REPO_ROOT / "artifacts/tests/tier1-vcdcodec-wave6/pe_vliw_replay_receipt.json"
        if receipt.is_file():
            raw = receipt.read_bytes()
            self.assertNotIn(b"\r", raw)
            expected_raw = (json.dumps(rep, indent=2) + "\n").encode("utf-8")
            self.assertEqual(raw, expected_raw)


class TestZimaWave6bDfdet(unittest.TestCase):
    """Verify opt-in wave6b=True PE VLIW deltas, fail-closed defaults, and sa_dfdet.bin live replay receipt."""

    def test_pe_wave6b_decoders_strict_opt_in_and_fail_closed(self) -> None:
        # M0 (0x300, 0x6) ld.2sh [ptr0+R1]: [U] under default, [I] under wave5/wave6, [O] only under wave6b=True
        self.assertEqual(decode_pe_m0(0x300, 0x6, 0).confidence, "U")
        self.assertEqual(decode_pe_m0(0x300, 0x6, 0, wave5=True).confidence, "I")
        self.assertEqual(decode_pe_m0(0x300, 0x6, 0, wave6=True).confidence, "I")
        self.assertEqual(decode_pe_m0(0x300, 0x6, 0, wave6b=True).confidence, "O")

        # M1 (0x2bf, 0xa) st.w_init [ptr0=R7]: [I] under wave6=True, [O] only under wave6b=True
        self.assertEqual(decode_pe_m1(0x2BF, 0xA, PE_LMEM_WR_NOP, wave6=True).confidence, "I")
        self.assertEqual(decode_pe_m1(0x2BF, 0xA, PE_LMEM_WR_NOP, wave6b=True).confidence, "O")

        # LMEM (1, 0x05) st.w [R5] and (1, 0x06) st.w [R6]: [I] under wave6=True, [O] only under wave6b=True
        self.assertEqual(decode_pe_lmem(1 << 3, 0x05, 3, wave6=True).confidence, "I")
        self.assertEqual(decode_pe_lmem(1 << 3, 0x05, 3, wave6b=True).confidence, "O")
        self.assertEqual(decode_pe_lmem(1 << 3, 0x06, 3, wave6=True).confidence, "I")
        self.assertEqual(decode_pe_lmem(1 << 3, 0x06, 3, wave6b=True).confidence, "O")

    def test_wave6b_dfdet_live_replays_and_receipt(self) -> None:
        sabin_dir = _locate_canonical_sabin_dir()
        if sabin_dir is None:
            self.skipTest("canonical SABIN directory not present")
        rep = run_wave6b_dfdet_replay_proofs(sabin_dir)
        self.assertEqual(rep["experiment"], "E3600021")
        self.assertEqual(rep["container"], "sa_dfdet.bin")
        self.assertEqual(rep["state"], "SPEC_READY")
        self.assertEqual(rep["primary_sub_images"], 8)
        self.assertEqual(rep["nested_overlays"], 0)
        self.assertEqual(rep["non_O_scalar_insns"], 0)
        self.assertEqual(rep["embedded_codebooks_total"], 23)
        self.assertEqual(rep["unique_codebooks_replayed"], 21)
        self.assertEqual(rep["O_pe_bundles"], 1889)
        self.assertEqual(rep["I_pe_bundles"], 0)
        self.assertEqual(rep["U_pe_bundles"], 0)
        self.assertEqual(rep["bundles_executed_unique"], 1746)
        self.assertEqual(rep["bundles_total_unique"], 1746)
        self.assertEqual(rep["wave6b_delta_tables"]["m0_pairs"], 22)
        self.assertEqual(rep["wave6b_delta_tables"]["m1_pairs"], 20)
        self.assertEqual(rep["wave6b_delta_tables"]["lmem_pairs"], 2)
        self.assertEqual(rep["wave6b_delta_tables"]["unexecuted_wave6b_O_count"], 0)
        self.assertEqual(len(rep["codebooks"]), 21)
        for cb in rep["codebooks"]:
            self.assertEqual(cb["bundles_executed"], cb["bundles_total"])

        receipt = REPO_ROOT / "artifacts/tests/tier1-vcdcodec-wave6b/dfdet_replay_receipt.json"
        if receipt.is_file():
            raw = receipt.read_bytes()
            self.assertNotIn(b"\r", raw)
            expected_raw = (json.dumps(rep, indent=2) + "\n").encode("utf-8")
            self.assertEqual(raw, expected_raw)


if __name__ == "__main__":
    unittest.main()
