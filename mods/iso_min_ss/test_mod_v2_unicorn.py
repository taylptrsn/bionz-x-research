"""Offline Unicorn test of the SMOD v2 IsoMinSS build (no camera).

Usage: python mods/iso_min_ss/test_mod_v2_unicorn.py BUILD_DIR
"""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.a6400.mod_manager.smod import parse_smod  # noqa: E402
from tools.research.pack_mod import extract_elf_text  # noqa: E402

BUILD_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None

PA_BASE = 0x035C6000
MINSS_MODE_PA = 0x0448E734
A7C_AE_MODE_PA = 0x044B393C
A7C_LIRO_MODE_PA = 0x044B6450

MOD_BASE = 0x40AB3000
STOP = 0x3F000000
STACK = 0x20000000
MMAP_BASE = 0x50000000


def _make_oril_header(va: int = 0x64560700, sz: int = 0x000D7A20) -> bytes:
    buf = bytearray(4096)
    struct.pack_into("<III", buf, 0, 0xEA00000A, 0x4C49524F, 4)
    struct.pack_into("<II", buf, 0xB8, va, sz)
    return bytes(buf)


class _Harness:
    def __init__(self, blob: bytes, *, bad_oril: bool = False, a7c: bool = False) -> None:
        magic, ver, _flags, name, code_sz, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
            "<III32s6I", blob, 0
        )
        assert magic == 0x444F4D53 and ver == 2 and name.rstrip(b"\0") == b"ISO Min SS" and hooks == 0
        self.info = parse_smod(blob, require_align8=True)
        self.on_off = on_off
        self.off_off = off_off
        self.code_sz = code_sz
        self.a7c = a7c
        code = blob[68 : 68 + code_sz]
        elf_path = BUILD_DIR / "iso_min_ss.elf" if BUILD_DIR else None
        self.syms = extract_elf_text(elf_path.read_bytes(), expected_code_addr=0)[2] if elf_path and elf_path.is_file() else {}

        self.mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        self.mu.mem_map(MOD_BASE, 0x10000)
        self.mu.mem_map(STACK, 0x10000)
        self.mu.mem_map(STOP, 0x1000)
        self.mu.mem_map(MMAP_BASE, 0x10000)

        self.mu.mem_write(MOD_BASE, code)
        self.mu.mem_write(MOD_BASE + len(code), b"\x00" * bss)

        if a7c:
            self.oril_page = bytearray(_make_oril_header(0x64588400, 0x000CA5C4))
        else:
            self.oril_page = bytearray(_make_oril_header())
        if bad_oril:
            struct.pack_into("<I", self.oril_page, 0xB8, 0xDEAD0000)

        self.pref_page = bytearray(4096)
        struct.pack_into("<III", self.pref_page, MINSS_MODE_PA & 0xFFF, 1, 1000, 0xBEEF0001)
        self.a7c_ae_page = bytearray(4096)
        struct.pack_into("<III", self.a7c_ae_page, A7C_AE_MODE_PA & 0xFFF, 2, 500, 0xCAFE0001)
        self.a7c_liro_page = bytearray(4096)
        struct.pack_into("<III", self.a7c_liro_page, A7C_LIRO_MODE_PA & 0xFFF, 3, 2000, 0xFACE0001)

        self.mmap_cursor = MMAP_BASE
        self.mapped: dict[int, int] = {}
        self.logs: list[bytes] = []
        self._next_fd = 10
        self.mu.hook_add(uc.UC_HOOK_INTR, self._on_intr)

    def _sync_back(self) -> None:
        for va, pa in self.mapped.items():
            raw = bytes(self.mu.mem_read(va, 4096))
            if pa == PA_BASE:
                self.oril_page[:] = raw
            elif pa == (MINSS_MODE_PA & ~0xFFF):
                self.pref_page[:] = raw
            elif pa == (A7C_AE_MODE_PA & ~0xFFF):
                self.a7c_ae_page[:] = raw
            elif pa == (A7C_LIRO_MODE_PA & ~0xFFF):
                self.a7c_liro_page[:] = raw

    def _on_intr(self, mu: uc.Uc, intno: int, _user) -> None:
        if intno != 2:
            return
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        r0 = mu.reg_read(A.UC_ARM_REG_R0)
        r1 = mu.reg_read(A.UC_ARM_REG_R1)
        r2 = mu.reg_read(A.UC_ARM_REG_R2)
        r5 = mu.reg_read(A.UC_ARM_REG_R5)
        if nr == 5:
            fd = self._next_fd
            self._next_fd += 1
            mu.reg_write(A.UC_ARM_REG_R0, fd)
        elif nr == 6:
            mu.reg_write(A.UC_ARM_REG_R0, 0)
        elif nr == 4:
            self.logs.append(bytes(mu.mem_read(r1, r2)))
            mu.reg_write(A.UC_ARM_REG_R0, r2)
        elif nr == 192:
            pa = (r5 << 12) & 0xFFFFFFFF
            va = self.mmap_cursor
            self.mmap_cursor += 4096
            self.mapped[va] = pa
            if pa == PA_BASE:
                mu.mem_write(va, bytes(self.oril_page))
            elif pa == (MINSS_MODE_PA & ~0xFFF):
                mu.mem_write(va, bytes(self.pref_page))
            elif pa == (A7C_AE_MODE_PA & ~0xFFF):
                mu.mem_write(va, bytes(self.a7c_ae_page))
            elif pa == (A7C_LIRO_MODE_PA & ~0xFFF):
                mu.mem_write(va, bytes(self.a7c_liro_page))
            mu.reg_write(A.UC_ARM_REG_R0, va)
        elif nr == 91:
            self._sync_back()
            self.mapped.pop(r0, None)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
        else:
            mu.reg_write(A.UC_ARM_REG_R0, (-38) & 0xFFFFFFFF)

    def call(self, entry_off: int, arg: int = 0) -> None:
        self.mu.reg_write(A.UC_ARM_REG_R0, arg)
        self.mu.reg_write(A.UC_ARM_REG_SP, STACK + 0xF000)
        self.mu.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        self.mu.emu_start((MOD_BASE + entry_off) | 1, STOP)
        self._sync_back()

    def read_pref(self) -> tuple[int, int, int]:
        return struct.unpack_from("<III", self.pref_page, MINSS_MODE_PA & 0xFFF)

    def read_a7c_ae(self) -> tuple[int, int, int]:
        return struct.unpack_from("<III", self.a7c_ae_page, A7C_AE_MODE_PA & 0xFFF)

    def read_a7c_liro(self) -> tuple[int, int, int]:
        return struct.unpack_from("<III", self.a7c_liro_page, A7C_LIRO_MODE_PA & 0xFFF)


class IsoMinSSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if BUILD_DIR is None or not (BUILD_DIR / "IsoMinSS.mod").is_file():
            raise unittest.SkipTest("IsoMinSS.mod build dir not provided")
        cls.blob = (BUILD_DIR / "IsoMinSS.mod").read_bytes()

    def test_on_off_lifecycle(self) -> None:
        h = _Harness(self.blob)
        h.call(h.on_off, 1)
        mode, denom, numer_word = h.read_pref()
        self.assertEqual(mode, 0)
        self.assertEqual(denom, 250)
        self.assertEqual(numer_word, 0xBEEF0001)

        h.call(h.off_off, 0)
        self.assertEqual(h.read_pref(), (1, 1000, 0xBEEF0001))

    def test_fail_closed_on_bad_oril(self) -> None:
        h = _Harness(self.blob, bad_oril=True)
        h.call(h.on_off, 1)
        self.assertEqual(h.read_pref(), (1, 1000, 0xBEEF0001))
        self.assertTrue(any(b"err=oril" in log for log in h.logs))

    def test_a7c_203_dual_write_cfg_and_restore(self) -> None:
        h = _Harness(self.blob, a7c=True)
        self.assertTrue(h.info.has_submenu)
        self.assertFalse(h.info.auto_on)
        h.call(h.on_off, 1)
        self.assertEqual(h.read_a7c_ae(), (0, 250, 0xCAFE0001))
        self.assertEqual(h.read_a7c_liro(), (0, 250, 0xFACE0001))
        if "min_ss_cfg" in h.syms:
            h.mu.mem_write(MOD_BASE + h.code_sz + 4, bytes([5]))  # 1/25600 s
            h.call(h.syms["min_ss_cfg"] & ~1, 0)
            self.assertEqual(h.read_a7c_ae(), (0, 25600, 0xCAFE0001))
            self.assertEqual(h.read_a7c_liro(), (0, 25600, 0xFACE0001))
        h.call(h.off_off, 0)
        self.assertEqual(h.read_a7c_ae(), (2, 500, 0xCAFE0001))
        self.assertEqual(h.read_a7c_liro(), (3, 2000, 0xFACE0001))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(IsoMinSSTests)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
