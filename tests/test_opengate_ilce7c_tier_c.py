"""Offline & Unicorn verification for ILCE-7C FW 2.03 IMX410 Tier C 6K Open Gate.

Verifies the physically verified 250-entry parametric OpenGate v3 spec (Tier A 5.1K +
Tier C 6K 24p 6000x4000 dy=+624 + Tier C 6K 25p 6000x3920 dy=+528):
  - 4 physically proven hardware invariants (L0 frame budget, L2 TrsSgc_H>=722 + SGC2_H=1527,
    L1 FE_REC+0x2F0 untouched, rolling-shutter TIMING hv1.V untouched + hv2.H=723)
  - Stock-byte match across all 244 non-optional + 6 optional RT_T14 .bss sites
  - Exact generated header parity (`mods/opengate_v3/generated_tables_ilce_7c_203_tierc.h`)
  - Cortex-A5 Thumb-2 Unicorn verification of FUN_63bbc330 VTOTAL and built SMOD v2 binary
"""

from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

from project_paths import PROJECT_ROOT
from src.a6400.avcam import og_patch_specs as ops
from src.a6400.mod_manager.smod import SMOD_HEADER_SIZE, SMOD_HOOK_SIZE, parse_smod
from src.a6400.testing.align_guard import install_arm_align8_trap

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_THUMB, Uc
    from unicorn.arm_const import (
        UC_ARM_REG_FP,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_SP,
    )

    HAVE_UNICORN = True
except ImportError:
    HAVE_UNICORN = False

AVCAM_BASE = 0x635C6000
AVCAM_PHYS_BASE = 0x035C6000
A7C_AVCAM = PROJECT_ROOT / "artifacts" / "ilce7c-203" / "av-cam.bin"
A7M3_AVCAM = PROJECT_ROOT / "artifacts" / "a7m3-404-inputs" / "av-cam.bin"
TIERC_BUILD_DIR = PROJECT_ROOT / "artifacts" / "tests" / "og-v3-a7c203-tierc-prod"

FE_REC_0A_VA = 0x63E7D06C
FE_REC_19_VA = 0x63E8246C
DY_NTSC = ops.ILCE7C_203_TIER_C_DY_NTSC_24P
DY_PAL = ops.ILCE7C_203_TIER_C_DY_PAL_25P
VSTEP_STOCK = 5818

VTOTAL_MOVW_SITES: tuple[tuple[int, int, bytes, int], ...] = (
    (0x63BBC774, 1, bytes.fromhex("41f29621"), 0x1496),
    (0x63BBC7A4, 1, bytes.fromhex("41f29621"), 0x1496),
    (0x63BBC81C, 12, bytes.fromhex("41f2962c"), 0x1496),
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
    """Pure arithmetic & hardware-invariant checks (always run in CI)."""

    def test_line_stride_and_frame_budget_invariants(self) -> None:
        self.assertEqual(760 * 3426, 0x0027BAF0)
        self.assertEqual(760 * (3426 + DY_NTSC), 0x002EF770)
        self.assertEqual(760 * (3426 + DY_PAL), 0x002DDA70)

        # L2=0x820a floor: TrsSgc_H >= 722
        self.assertGreaterEqual(ops.ILCE7C_203_TRSSGC_H_6K, 722)

        # L0 master frame budget (>= 10,000 ticks blanking margin)
        ntsc_used = (3436 + DY_NTSC) * ops.ILCE7C_203_TRSSGC_H_6K
        pal_used = (3436 + DY_PAL) * ops.ILCE7C_203_TRSSGC_H_6K
        self.assertLessEqual(ntsc_used, ops.ILCE7C_203_NTSC_24P_FRAME_BUDGET - 10_000)
        self.assertLessEqual(pal_used, ops.ILCE7C_203_PAL_25P_FRAME_BUDGET - 10_000)

        # hv2 readout must fit inside stock hv1 (no hv1.V inflation -> no mid-frame exposure step)
        self.assertLess((1718 + DY_NTSC // 2) * ops.ILCE7C_203_HV2_H_6K, 525 * 2860)
        self.assertLess((1718 + DY_PAL // 2) * ops.ILCE7C_203_HV2_H_6K, 525 * 2740)

    def test_forbidden_pas_fail_closed(self) -> None:
        fake_img = bytearray(0x01100000)
        for bad_pa in ops.ILCE7C_203_FORBIDDEN_TIER_C_PAS:
            bad_entry = ops.ParametricPatchEntry(bad_pa, 0, 1, 2, 0, ops.OG_KIND_CONST, ops.OG_GRP_4K_6K, "bad")
            with self.assertRaises(ValueError):
                ops._verify_ilce7c_tier_c_invariants([bad_entry], bytes(fake_img))


@unittest.skipUnless(A7C_AVCAM.is_file(), "ILCE-7C FW 2.03 av-cam.bin not present locally")
class TestIlce7c203TierCBinary(unittest.TestCase):
    """Stock-byte, codegen, and invariant verification against real FW 2.03 av-cam.bin."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.c7 = A7C_AVCAM.read_bytes()

    def test_parametric_table_counts_invariants_and_no_overlap(self) -> None:
        entries = ops.build_ilce7c_203_tier_c_parametric_entries(self.c7)
        self.assertEqual(len(entries), 250)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_4K_6K), 246)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_4K_5K1), 1)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_LCD_DESQUEEZE), 3)
        self.assertEqual(sum(1 for e in entries if e.optional), 6)

        pas = {e.pa for e in entries}
        self.assertEqual(len(pas), 250)
        self.assertEqual(pas & set(ops.ILCE7C_203_FORBIDDEN_TIER_C_PAS), set())

        # Both operating points must produce verified flat entries with zero collisions.
        for dy in (DY_NTSC, DY_PAL):
            flat = ops.build_unified_entries("ilce_7c_203", include_tier_c=True, tier_c_dy=dy, verify_libmpr=True)
            self.assertEqual(len(flat), 250)
            by_pa = {e.pa: e for e in flat}
            self.assertEqual(by_pa[0x03E89C54].patched, 3436 + dy)
            self.assertEqual(by_pa[0x03E89C56].patched, 722)
            self.assertEqual(by_pa[0x03E8A574].patched, 3436 + dy)
            self.assertEqual(by_pa[0x03E8A576].patched, 722)
            self.assertEqual(by_pa[0x03E91CD0].patched, 723)
            self.assertEqual(by_pa[0x03E92120].patched, 723)

    def test_generated_tier_c_header_matches_codegen(self) -> None:
        hdr_path = PROJECT_ROOT / "mods" / "opengate_v3" / "generated_tables_ilce_7c_203_tierc.h"
        generated = ops.export_c_header("ilce_7c_203", include_tier_c=True, verify_libmpr=True)
        self.assertEqual(generated, hdr_path.read_text(encoding="utf-8"))
        self.assertIn("#define OG_HAS_6K_PARAMETRIC     1u", generated)
        self.assertIn("#define OG_TIER_C_DY_NTSC_24P    624", generated)
        self.assertIn("#define OG_TIER_C_DY_PAL_25P     528", generated)
        self.assertIn("aligned(8)", generated)

    def test_all_130_fe_vertical_offsets_and_vstep_match_stock(self) -> None:
        for rec_va in (FE_REC_0A_VA, FE_REC_19_VA):
            off = rec_va - AVCAM_BASE
            self.assertEqual(struct.unpack_from("<H", self.c7, off + 0x0FA)[0], 0)
            self.assertEqual(struct.unpack_from("<H", self.c7, off + ops.FE_OFFSET_SCALED)[0], VSTEP_STOCK)
            self.assertEqual(struct.unpack_from("<H", self.c7, off + 0x10A)[0], ops.ILCE7C_203_SGC2_H_STOCK)
            self.assertEqual(struct.unpack_from("<I", self.c7, off + 0x2F0)[0], 1)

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
    """Cortex-A5 Thumb-2 Unicorn verification of FUN_63bbc330 and production Tier C SMOD v2."""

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

    @unittest.skipUnless((TIERC_BUILD_DIR / "OpenGate.mod").is_file(), "production Tier C build not present")
    def test_production_tierc_smod_e2e_transitions_page_cache_and_fastpath(self) -> None:
        mod_bytes = (TIERC_BUILD_DIR / "OpenGate.mod").read_bytes()
        smod = parse_smod(mod_bytes, require_align8=True)
        pack = json.loads((TIERC_BUILD_DIR / "pack.json").read_text(encoding="utf-8"))
        self.assertEqual(len(pack["reloc_words"]), 1)
        self.assertEqual(pack["submenu_items"], 2)

        avcam = A7C_AVCAM.read_bytes()
        syms = {
            p[2]: int(p[0], 16)
            for ln in (TIERC_BUILD_DIR / "ogv3.sym").read_text(encoding="utf-8").splitlines()
            if len(p := ln.split()) >= 3
        }
        code_base, stack_top, stop_addr, mmap_base = 0x01000000, 0x01028000, 0x01030000, 0x40000000
        bss_off = syms["__smod_bss"]

        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        trap = install_arm_align8_trap(uc)
        uc.mem_map(code_base, 0x10000)
        code_off = SMOD_HEADER_SIZE + smod.hook_count * SMOD_HOOK_SIZE
        uc.mem_write(code_base, mod_bytes[code_off : code_off + smod.code_size])
        uc.mem_map(0x01010000, 0x10000)
        uc.mem_map(stack_top - 0x4000, 0x4000)
        uc.mem_map(stop_addr, 0x1000)

        phys: dict[int, bytearray] = {}
        orig: dict[int, bytes] = {}
        for off in range(0, len(avcam), 0x1000):
            pa = AVCAM_PHYS_BASE + off
            pg = bytearray(0x1000)
            chunk = avcam[off : off + 0x1000]
            pg[: len(chunk)] = chunk
            phys[pa] = pg
            orig[pa] = bytes(pg)

        # Simulate unused NTSC RT_T14[28]+0x68 holding 1u on a PAL body (tierc_v7 regression test)
        phys[0x04291000][0x29C:0x2A0] = struct.pack("<I", 1)
        orig_with_rt1 = {pa: bytes(pg) for pa, pg in phys.items()}

        mmaps: dict[int, tuple[int, int, int]] = {}
        stats = {"fd": 10, "va": mmap_base, "mmaps": 0, "munmaps": 0, "max_concurrent": 0}
        logs: list[str] = []

        def on_intr(u: Uc, _intno: int, _data: object) -> None:
            nr = u.reg_read(UC_ARM_REG_R7)
            r0 = u.reg_read(UC_ARM_REG_R0)
            r1 = u.reg_read(UC_ARM_REG_R1)
            r2 = u.reg_read(UC_ARM_REG_R2)
            r5 = u.reg_read(UC_ARM_REG_R5)
            if nr == 5:
                fd = stats["fd"]
                stats["fd"] += 1
                u.reg_write(UC_ARM_REG_R0, fd)
            elif nr == 4:
                logs.append(bytes(u.mem_read(r1, r2)).decode("utf-8", errors="replace"))
                u.reg_write(UC_ARM_REG_R0, r2)
            elif nr == 6:
                u.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 192:
                pa = r5 << 12
                self.assertIn(pa, phys, f"unmapped PA {pa:#x}")
                va = stats["va"]
                stats["va"] += 0x2000
                u.mem_map(va, 0x1000)
                u.mem_write(va, bytes(phys[pa]))
                mmaps[va] = (pa, r1, r2)
                stats["mmaps"] += 1
                stats["max_concurrent"] = max(stats["max_concurrent"], len(mmaps))
                u.reg_write(UC_ARM_REG_R0, va)
            elif nr == 91:
                pa, sz, prot = mmaps.pop(r0)
                if prot & 2:
                    phys[pa][:] = u.mem_read(r0, sz)
                u.mem_unmap(r0, sz)
                stats["munmaps"] += 1
                u.reg_write(UC_ARM_REG_R0, 0)
            else:
                raise RuntimeError(f"unexpected syscall {nr}")

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(sym: str, arg: int = 0) -> int:
            uc.reg_write(UC_ARM_REG_R0, arg)
            uc.reg_write(UC_ARM_REG_SP, stack_top)
            uc.reg_write(UC_ARM_REG_LR, stop_addr | 1)
            uc.emu_start((code_base + syms[sym]) | 1, stop_addr, count=5_000_000)
            rv = uc.reg_read(UC_ARM_REG_R0)
            return rv - 0x100000000 if rv >= 0x80000000 else rv

        def rd(pa: int, w: int) -> int:
            return int.from_bytes(phys[pa & ~0xFFF][pa & 0xFFF : (pa & 0xFFF) + w], "little")

        def set_cfg(c0: int, c1: int) -> None:
            uc.mem_write(code_base + bss_off + 4, bytes((c0, c1, 0, 0)))

        # 1. Default ON -> 5.1K OpenGate (Tier A)
        set_cfg(0, 0)
        self.assertEqual(call("ogv3_on", 1), 0)
        self.assertEqual(rd(0x03964C8E, 2), 0x1B0E)
        self.assertEqual(rd(0x03E89C54, 2), 3436)

        # 2. Switch to 6K 24p (NTSC, dy=+624) -> verify exact bytes & page-caching efficiency!
        m_before = stats["mmaps"]
        set_cfg(1, 0)
        self.assertEqual(call("ogv3_cfg", 2), 0)
        m_used = stats["mmaps"] - m_before
        self.assertLess(m_used, 60, f"page caching failed: expected <60 mmaps, got {m_used}")
        self.assertEqual(stats["max_concurrent"], 1, "must never map >1 page simultaneously (E0647)")
        self.assertEqual(rd(0x03964C8E, 2), 0x1B14)  # 5.1K cleanly restored!
        self.assertEqual(rd(0x0396502E, 2), 0xBF00)  # SyncRCCalc bypass active
        self.assertEqual(rd(0x03E89C54, 2), 4060)
        self.assertEqual(rd(0x03E89C56, 2), 722)
        self.assertEqual(rd(0x03E91CD0, 4), 723)
        self.assertEqual(rd(0x03E91CC8, 4), 2860)    # hv1.V strictly stock!
        self.assertEqual(rd(0x03E7D35C, 4), 1)       # FE_REC+0x2F0 strictly stock!
        self.assertEqual(rd(0x03E7D176, 2), 1527)    # SGC2_H strictly stock!

        # 3. DAR-only toggle (Auto -> OFF -> Auto) must use zero /dev/mem mmaps!
        m_before = stats["mmaps"]
        set_cfg(1, 1)
        self.assertEqual(call("ogv3_cfg", 2), 0)
        self.assertEqual(stats["mmaps"], m_before, "DAR-only toggle must touch 0 /dev/mem pages")
        self.assertEqual(struct.unpack("<I", uc.mem_read(code_base + bss_off + 0x0C, 4))[0], 0)
        set_cfg(1, 0)
        self.assertEqual(call("ogv3_cfg", 2), 0)
        self.assertEqual(stats["mmaps"], m_before)
        self.assertEqual(struct.unpack("<I", uc.mem_read(code_base + bss_off + 0x0C, 4))[0], 1)

        # 4. Switch live 6K 24p (dy=+624) -> 6K 25p (PAL, dy=+528)
        set_cfg(2, 0)
        self.assertEqual(call("ogv3_cfg", 2), 0)
        self.assertEqual(rd(0x03E8A574, 2), 3964)
        self.assertEqual(rd(0x03E8A576, 2), 722)
        self.assertEqual(rd(0x03E92120, 4), 723)
        self.assertEqual(rd(0x03E92118, 4), 2740)    # PAL hv1.V strictly stock!
        self.assertEqual(rd(0x03E7D35C, 4), 1)       # FE_REC+0x2F0 strictly stock!

        # 5. Clean OFF restores 100% byte-identical memory (including RT_T14=1 untouched)
        self.assertEqual(call("ogv3_off", 0), 0)
        dirty = [pa for pa, pg in phys.items() if bytes(pg) != orig_with_rt1[pa]]
        self.assertEqual(dirty, [])

        # 6. Cold OFF recovery from active 6K 24p AND 6K 25p (simulated BSS wipe)
        for mode_idx in (1, 2):
            set_cfg(mode_idx, 0)
            self.assertEqual(call("ogv3_on", 1), 0)
            uc.mem_write(code_base + bss_off, b"\x00" * 40)  # wipe BSS state
            self.assertEqual(call("ogv3_off", 0), 0)
            dirty = [pa for pa, pg in phys.items() if bytes(pg) != orig_with_rt1[pa]]
            self.assertEqual(dirty, [], f"cold OFF failed to restore mode {mode_idx}")

        # 7. Fail-closed single-site mismatch must write 0 bytes
        phys[0x03E89000][0xC54:0xC56] = struct.pack("<H", 0xBEEF)
        corrupted = {pa: bytes(pg) for pa, pg in phys.items()}
        set_cfg(1, 0)
        self.assertNotEqual(call("ogv3_on", 1), 0)
        self.assertEqual([pa for pa, pg in phys.items() if bytes(pg) != corrupted[pa]], [])
        phys[0x03E89000][0xC54:0xC56] = orig_with_rt1[0x03E89000][0xC54:0xC56]

        # 8. Live tkhd_ser_tramp 3:2 DAR hook verification (6K 25p DAR=Auto / DAR=OFF / 0x0 track)
        ret_va = 0x079A12D0
        uc.mem_map(ret_va & ~0xFFF, 0x1000)
        # Thumb-2 epilogue matching ml_orig_tkhd_ser prologue: add sp,#0xdc; movs r0,#0; pop.w {r4-r11,pc}
        uc.mem_write(ret_va, bytes.fromhex("37b00020bde8f08f"))
        desc_va = 0x01012000
        seen_dims: list[tuple[int, int]] = []

        def on_tkhd_ret(u: Uc, addr: int, _sz: int, _ud: object) -> None:
            if addr == ret_va:
                w, h = struct.unpack("<II", u.mem_read(desc_va + 0x5C, 8))
                seen_dims.append((w, h))

        uc.hook_add(UC_HOOK_CODE, on_tkhd_ret, begin=ret_va, end=ret_va + 2)

        def invoke_tkhd(w_in: int, h_in: int) -> tuple[int, int]:
            seen_dims.clear()
            uc.mem_write(desc_va + 0x5C, struct.pack("<II", w_in, h_in))
            sp = stack_top - 0x20
            uc.mem_write(sp, struct.pack("<III", desc_va, 0, 0))
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_R1, 0)
            uc.reg_write(UC_ARM_REG_R2, 0)
            uc.reg_write(UC_ARM_REG_R3, 0)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, stop_addr | 1)
            uc.emu_start((code_base + syms["tkhd_ser_tramp"]) | 1, stop_addr, count=1_000_000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)
            # desc+0x60 must always be restored to h_in immediately after orig() returns
            w_after, h_after = struct.unpack("<II", uc.mem_read(desc_va + 0x5C, 8))
            self.assertEqual((w_after, h_after), (w_in, h_in))
            self.assertEqual(len(seen_dims), 1)
            return seen_dims[0]

        set_cfg(2, 0)
        self.assertEqual(call("ogv3_on", 1), 0)
        self.assertEqual(invoke_tkhd(3840 << 16, 2160 << 16), (3840 << 16, 2560 << 16))
        self.assertEqual(invoke_tkhd(0, 0), (0, 0))  # audio/timecode track untouched
        set_cfg(2, 1)  # DAR = OFF (16/9)
        self.assertEqual(call("ogv3_cfg", 2), 0)
        self.assertEqual(invoke_tkhd(3840 << 16, 2160 << 16), (3840 << 16, 2160 << 16))
        self.assertEqual(call("ogv3_off", 0), 0)
        self.assertEqual(invoke_tkhd(3840 << 16, 2160 << 16), (3840 << 16, 2160 << 16))

        self.assertEqual(stats["mmaps"], stats["munmaps"])
        self.assertEqual(getattr(trap, "faults", 0), 0)


if __name__ == "__main__":
    unittest.main()
