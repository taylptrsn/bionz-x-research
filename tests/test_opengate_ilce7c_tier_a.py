"""Hermetic & Unicorn verification for ILCE-7C FW 2.03 OpenGate v3 Tier A."""

from __future__ import annotations

from pathlib import Path
import struct
import unittest

from project_paths import PROJECT_ROOT
from src.a6400.avcam import og_patch_specs as ops

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn.arm_const import (
        UC_ARM_REG_R0,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_SP,
    )

    HAVE_UNICORN = True
except ImportError:
    HAVE_UNICORN = False

A7C_AVCAM = PROJECT_ROOT / "artifacts" / "ilce7c-203" / "av-cam.bin"
A7C_LIBMPR = PROJECT_ROOT / "artifacts" / "ilce7c-203" / "libmpr.so"
A7C_HEADER = PROJECT_ROOT / "mods" / "opengate_v3" / "generated_tables_ilce_7c_203.h"
A7C_LAYOUT = PROJECT_ROOT / "tools" / "native_camera" / "mlv2" / "reference_layout_ilce7c_203.txt"


class TestIlce7c203OpenGateTierA(unittest.TestCase):
    """Fail-closed identity, codegen, and reference-layout tests."""

    def test_reference_layout_covers_libmpr_tkhd_hook(self) -> None:
        pin = ops.get_target_pin("ilce_7c_203")
        text = A7C_LAYOUT.read_text(encoding="utf-8")
        rx_ranges = []
        for line in text.splitlines():
            if "/usr/lib/libmpr.so" in line and " r-xp " in line:
                span = line.split()[0]
                lo, hi = (int(x, 16) for x in span.split("-"))
                rx_ranges.append((lo, hi))
        self.assertEqual(len(rx_ranges), 1)
        lo, hi = rx_ranges[0]
        self.assertEqual(lo, pin.libmpr_ref_base)
        self.assertTrue(lo <= pin.libmpr_tkhd_hook_va < hi)
        self.assertTrue(lo <= pin.libmpr_tkhd_ret_va < hi)

    def test_header_matches_codegen_and_binary_identities(self) -> None:
        if not (A7C_AVCAM.is_file() and A7C_LIBMPR.is_file()):
            self.skipTest("ILCE-7C FW 2.03 av-cam.bin/libmpr.so not present locally")
        generated = ops.export_c_header("ilce_7c_203", verify_libmpr=True)
        committed = A7C_HEADER.read_text(encoding="utf-8")
        self.assertEqual(generated, committed)

        entries = ops.build_unified_entries("ilce_7c_203", verify_libmpr=True)
        self.assertEqual(len(entries), 4)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_4K_5K1), 1)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_LCD_DESQUEEZE), 3)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_4K_6K), 0)
        self.assertEqual(sum(1 for e in entries if e.group_mask & ops.OG_GRP_HD_M10_CORE), 0)

    def test_bad_oril_fails_closed(self) -> None:
        if not A7C_AVCAM.is_file():
            self.skipTest("ILCE-7C FW 2.03 av-cam.bin not present locally")
        corrupt = bytearray(A7C_AVCAM.read_bytes())
        corrupt[0xB8] ^= 0x01
        with self.assertRaises(ValueError):
            ops.verify_oril_for_target(bytes(corrupt), "ilce_7c_203")


@unittest.skipUnless(HAVE_UNICORN and A7C_AVCAM.is_file(), "requires unicorn and ILCE-7C 2.03 av-cam.bin")
class TestIlce7c203OpenGateTierAUnicorn(unittest.TestCase):
    """Cortex-A5 Thumb-2 Unicorn proofs for SyncRCCalc and VphCalcPanelAutoAspectBars."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.av = A7C_AVCAM.read_bytes()

    def _run_syncrc(self, patched: bool) -> dict[int, tuple[int, int, int]]:
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x63964000, 0x2000)
        code = bytearray(self.av[0x39E000:0x39F000])
        if patched:
            struct.pack_into("<H", code, 0x0C8E, 0x1B0E)
        else:
            self.assertEqual(struct.unpack_from("<H", code, 0x0C8E)[0], 0x1B14)
        uc.mem_write(0x63964000, bytes(code))
        uc.mem_map(0x20000000, 0x2000)
        out: dict[int, tuple[int, int, int]] = {}
        for case in range(7):
            uc.mem_write(0x20000000, b"\x00" * 0x2000)
            uc.mem_write(0x2000010C, struct.pack("<I", 0x20000200))
            uc.mem_write(0x20000280, struct.pack("<I", case))
            uc.reg_write(UC_ARM_REG_SP, 0x20001000)
            uc.reg_write(UC_ARM_REG_R5, 0x20000100)
            uc.reg_write(UC_ARM_REG_R6, 0)
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.emu_start(0x63964C7E | 1, 0x63964D12)
            out_enum = struct.unpack("<I", uc.mem_read(0x2000102C, 4))[0]
            aw = struct.unpack("<H", uc.mem_read(0x2000107C, 2))[0]
            ah = struct.unpack("<H", uc.mem_read(0x2000107E, 2))[0]
            out[case] = (out_enum, aw, ah)
        return out

    def _run_vph(self, patched: bool) -> dict[tuple[int, int], int | None]:
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x63DDE000, 0x2000)
        code = bytearray(self.av[0x03DDE000 - 0x035C6000 : 0x03DE0000 - 0x035C6000])
        if patched:
            struct.pack_into("<H", code, 0x0B38, 0xD005)
            struct.pack_into("<H", code, 0x0B52, 0xD005)
            struct.pack_into("<H", code, 0x0B6E, 0xE003)
        else:
            self.assertEqual(struct.unpack_from("<H", code, 0x0B38)[0], 0xD007)
            self.assertEqual(struct.unpack_from("<H", code, 0x0B52)[0], 0xD003)
            self.assertEqual(struct.unpack_from("<H", code, 0x0B6E)[0], 0xD103)
        uc.mem_write(0x63DDE000, bytes(code))
        uc.mem_map(0x63A8F000, 0x2000)
        uc.mem_write(
            0x63A8F000,
            self.av[0x03A8F000 - 0x035C6000 : 0x03A91000 - 0x035C6000],
        )
        uc.mem_map(0x20000000, 0x2000)
        out: dict[tuple[int, int], int | None] = {}
        for pa, ia in ((1, 0), (1, 1), (1, 2), (0, 0), (0, 1), (0, 2), (2, 0), (2, 1), (2, 2)):
            uc.mem_write(0x20000000, struct.pack("<II", pa, ia))
            uc.reg_write(UC_ARM_REG_R0, 0x20000000)
            uc.reg_write(UC_ARM_REG_SP, 0x20001000)
            hit: list[int | None] = [None]

            def hook(u: Uc, addr: int, _sz: int, _ud: object) -> None:
                if 0x63A8F000 <= addr < 0x63A91000 or addr in (0x63DDEACA, 0x63DDEAF2, 0x63DDEB78):
                    hit[0] = addr
                    u.emu_stop()

            h = uc.hook_add(UC_HOOK_CODE, hook)
            uc.emu_start(0x63DDEB26 | 1, 0x63DDEB80)
            uc.hook_del(h)
            out[(pa, ia)] = hit[0]
        return out

    def test_syncrccalc_tbb0_redirects_only_16_9_to_3_2(self) -> None:
        stock = self._run_syncrc(False)
        patched = self._run_syncrc(True)
        self.assertEqual(stock[0], (1, 16, 9))
        self.assertEqual(patched[0], (2, 3, 2))
        for case in range(1, 7):
            self.assertEqual(stock[case], patched[case], f"case {case} changed unexpectedly")

    def test_vph_lcd_evf_desqueeze_redirects_only_16_9_to_3_2(self) -> None:
        stock = self._run_vph(False)
        patched = self._run_vph(True)
        self.assertEqual(patched[(1, 1)], stock[(1, 2)])
        self.assertEqual(patched[(0, 1)], stock[(0, 2)])
        self.assertEqual(stock[(2, 1)], 0x63DDEACA)
        self.assertEqual(patched[(2, 1)], 0x63DDEB78)
        for key in ((1, 0), (1, 2), (0, 0), (0, 2), (2, 0), (2, 2)):
            self.assertEqual(stock[key], patched[key], f"case {key} changed unexpectedly")


if __name__ == "__main__":
    unittest.main()
