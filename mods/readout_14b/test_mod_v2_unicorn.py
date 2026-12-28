"""Offline format and Unicorn verification for mods/readout_14b/Readout14b.mod.

Author / contributor: taylptrsn
Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_INTR, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

MOD_PATH = Path(__file__).with_name("Readout14b.mod")
README_PATH = Path(__file__).with_name("README.md")

CODE_BASE = 0x0E100000
STACK_TOP = 0x0E13F000
STOP_ADDR = 0x0E13FF00
PAGE_PA = 0x037B1000
SITE_OFF = 0xE4E

CTX_STOCK = bytes.fromhex("c303b27a6ff3")
CTX_1H2H = bytes.fromhex("c30302226ff3")
CTX_1H1H = bytes.fromhex("c30301226ff3")


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


class TestReadout14bFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "Readout 14b")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.flags & 4, 0)
        self.assertEqual(mod.bss_size, 16)
        self.assertEqual(smnu[0], 1)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        if README_PATH.exists():
            m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
            self.assertIsNotNone(m)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), m.group(1))


class TestReadout14bUnicorn(unittest.TestCase):
    def _setup(self, initial: bytes = CTX_STOCK):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(PAGE_PA, 0x1000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))
        uc.mem_write(PAGE_PA + SITE_OFF - 2, initial)
        logs = bytearray()

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                uc_.reg_write(UC_ARM_REG_R0, 3)
            elif nr == 192:
                uc_.reg_write(UC_ARM_REG_R0, PAGE_PA)
            elif nr == 4:
                logs.extend(uc_.mem_read(r1, r2))
                uc_.reg_write(UC_ARM_REG_R0, r2)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(off: int) -> int:
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start((CODE_BASE + off) | 1, STOP_ADDR)
            return struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]

        return uc, code, on_off, off_off, smnu[2], call, logs

    def test_switches_1h2h_1h1h_and_restores(self):
        uc, code, on_off, off_off, cfg_off, call, _ = self._setup()
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(PAGE_PA + SITE_OFF - 2, 6)), CTX_1H2H)
        uc.mem_write(CODE_BASE + len(code), bytes([2]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(PAGE_PA + SITE_OFF - 2, 6)), CTX_1H1H)
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(PAGE_PA + SITE_OFF - 2, 6)), CTX_STOCK)

    def test_fails_closed_on_wrong_context(self):
        uc, _, on_off, _, _, call, _ = self._setup(bytes.fromhex("ffffb27affff"))
        self.assertEqual(call(on_off), -22)
        self.assertEqual(bytes(uc.mem_read(PAGE_PA + SITE_OFF - 2, 6)), bytes.fromhex("ffffb27affff"))


if __name__ == "__main__":
    unittest.main()
