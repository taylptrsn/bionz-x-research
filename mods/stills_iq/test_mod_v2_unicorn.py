"""Offline format and Unicorn verification for mods/stills_iq/StillsIQ.mod.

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

MOD_PATH = Path(__file__).with_name("StillsIQ.mod")
README_PATH = Path(__file__).with_name("README.md")

CODE_BASE = 0x0E100000
STACK_TOP = 0x0E13F000
STOP_ADDR = 0x0E13FF00

IDX_PAGE_PA = 0x0447C000
IDX_OFF = 0xB38
BUF_PAGE_PA = 0x04494000
BUF1_OFF = 0x1668

IMX_PAGE_PA = 0x037B1000
OFF_S1, OFF_S2, OFF_S3, OFF_AD = 0x2B6, 0xD60, 0xE46, 0xE4E

S1_STOCK = bytes.fromhex("b37884f81834")
S2_STOCK = bytes.fromhex("b379d4f88402")
S3_STOCK = bytes.fromhex("b279002362f3")
AD_STOCK_CTX = bytes.fromhex("c303b27a6ff3")

S1_HCG = bytes.fromhex("012384f81834")
S2_HCG = bytes.fromhex("0123d4f88402")
S3_HCG = bytes.fromhex("0122002362f3")
S1_LCG = bytes.fromhex("002384f81834")
S2_LCG = bytes.fromhex("0023d4f88402")
S3_LCG = bytes.fromhex("0022002362f3")


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


def _read_cstr(uc: Uc, addr: int) -> str:
    out = bytearray()
    for i in range(256):
        b = uc.mem_read(addr + i, 1)[0]
        if b == 0:
            break
        out.append(b)
    return out.decode("ascii", errors="replace")


class TestStillsIQFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "StillsIQ")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.flags & 4, 0)
        self.assertEqual(mod.bss_size, 40)
        self.assertEqual(smnu[0], 4)
        self.assertEqual(smnu[1], 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        if README_PATH.exists():
            m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
            self.assertIsNotNone(m)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), m.group(1))


class TestStillsIQUnicorn(unittest.TestCase):
    def _setup(self, max_w2: int = 8000):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(IDX_PAGE_PA, 0x1000)
        uc.mem_map(BUF_PAGE_PA, 0x2000)
        uc.mem_map(IMX_PAGE_PA, 0x1000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))
        uc.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", max_w2))
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, S2_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S3, S3_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_AD - 2, AD_STOCK_CTX)

        mounts: list[str] = []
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
                off_pg = uc_.reg_read(UC_ARM_REG_R1)
                # mmap2 arg6 is in r5
                from unicorn.arm_const import UC_ARM_REG_R5
                pgoff = uc_.reg_read(UC_ARM_REG_R5)
                uc_.reg_write(UC_ARM_REG_R0, pgoff << 12)
            elif nr == 4:
                logs.extend(uc_.mem_read(r1, r2))
                uc_.reg_write(UC_ARM_REG_R0, r2)
            elif nr == 21:
                mounts.append(f"M:{_read_cstr(uc_, r0)}->{_read_cstr(uc_, r1)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 52:
                mounts.append(f"U:{_read_cstr(uc_, r0)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(off: int) -> int:
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start((CODE_BASE + off) | 1, STOP_ADDR)
            return struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]

        return uc, code, on_off, off_off, smnu[2], call, mounts, logs

    def test_auto_hcg_readout_and_clean_off_restore(self):
        uc, code, on_off, off_off, cfg_off, call, mounts, logs = self._setup(max_w2=8000)
        # ON with defaults: Auto OPD (max=8000 -> HCG), Readout=Stock, Still Detail=Stock
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), bytes.fromhex("b27a"))

        # Switch to Force LCG + Force 1H2H (14b)
        uc.mem_write(CODE_BASE + len(code), bytes([3, 0, 1, 0]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), bytes.fromhex("0222"))

        # Switch to Force 1H1H (12b) + Auto OPD (within deadband -> stays LCG)
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 24000))
        uc.mem_write(CODE_BASE + len(code), bytes([0, 0, 2, 0]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), bytes.fromhex("0122"))

        # OFF restores ALL 4 sites cleanly
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), bytes.fromhex("b27a"))
        self.assertEqual(mounts, [])
        self.assertIn("siq_off", logs.decode("ascii"))

    def test_fails_closed_on_foreign_imx_bytes(self):
        uc, _, on_off, _, _, call, _, _ = self._setup(max_w2=8000)
        uc.mem_write(IMX_PAGE_PA + OFF_AD, bytes.fromhex("dead"))
        self.assertEqual(call(on_off), -1)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), bytes.fromhex("dead"))


if __name__ == "__main__":
    unittest.main()
