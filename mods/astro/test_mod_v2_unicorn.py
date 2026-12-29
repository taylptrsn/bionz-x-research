"""Offline format and Unicorn verification for mods/astro/Astro.mod.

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
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

MOD_PATH = Path(__file__).with_name("Astro.mod")
README_PATH = Path(__file__).with_name("README.md")

CODE_BASE = 0x0E100000
STACK_TOP = 0x0E13F000
STOP_ADDR = 0x0E13FF00

SE_PAGE_PA = 0x0390C000
SE_OFF = 0x09EA
SE_CTX_STOCK = bytes.fromhex("002b10d004db")
SE_CTX_BYPASS = bytes.fromhex("002b10e004db")

IMX_PAGE_PA = 0x037B1000
OFF_S1, OFF_S2, OFF_S3, OFF_AD = 0x2B6, 0xD60, 0xE46, 0xE4E
S1_STOCK = bytes.fromhex("b37884f81834")
S2_STOCK = bytes.fromhex("b379d4f88402")
S3_STOCK = bytes.fromhex("b279002362f3")
AD_STOCK_CTX = bytes.fromhex("c303b27a6ff3")
S1_HCG = bytes.fromhex("012384f81834")
S2_HCG = bytes.fromhex("0123d4f88402")
S3_HCG = bytes.fromhex("0122002362f3")
AD_1H2H = bytes.fromhex("0222")
AD_STOCK = bytes.fromhex("b27a")

TEMP_PAGE_PA = 0x04651000
TENV_OFF = 0x0A3E
TNOW_OFF = 0x0A40

IDX_PAGE_PA = 0x0447C000
IDX_OFF = 0x0B38
BUF_PAGE_PA = 0x04494000
BUF1_OFF = 0x1668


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
    for i in range(160):
        b = uc.mem_read(addr + i, 1)[0]
        if b == 0:
            break
        out.append(b)
    return out.decode("ascii", "replace")


class TestAstroFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, _, _, (n_items, bss_off, _) = _parse(raw)
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU | 0x80)  # SMNU | EXC1, AUTO_ON=0
        self.assertEqual(mod.excl_group, 2)
        self.assertEqual(mod.bss_size, 96)
        self.assertEqual(n_items, 5)
        self.assertEqual(bss_off, 0)
        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), sha)


class TestAstroUnicorn(unittest.TestCase):
    def _setup(self, max_w2: int = 12345, tnow: int = 3401, tenv: int = 2309, with_osd: bool = False):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(SE_PAGE_PA, 0x1000)
        uc.mem_map(IMX_PAGE_PA, 0x1000)
        uc.mem_map(TEMP_PAGE_PA, 0x1000)
        uc.mem_map(IDX_PAGE_PA, 0x1000)
        uc.mem_map(BUF_PAGE_PA, 0x2000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))

        uc.mem_write(SE_PAGE_PA + SE_OFF - 2, SE_CTX_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, S2_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S3, S3_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_AD - 2, AD_STOCK_CTX)
        uc.mem_write(TEMP_PAGE_PA + TENV_OFF, struct.pack("<h", tenv))
        uc.mem_write(TEMP_PAGE_PA + TNOW_OFF, struct.pack("<h", tnow))
        uc.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", max_w2))

        anon_stack = 0x0E180000
        uc.mem_map(anon_stack, 0x8000)
        osd_a = 0x14000000
        if with_osd:
            uc.mem_map(osd_a, 0x96000)

        st: dict = {
            "logs": bytearray(),
            "log_size": 0,
            "log_flags": [],
            "clone_fail": False,
            "clone": {},
            "sleep": None,
            "maps": (
                b"14000000-14096000 rw-s 22ab2000 00:05 1 /dev/stream\n"
                if with_osd else b""
            ),
            "maps_read": False,
        }

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                path = _read_cstr(uc_, r0)
                if path == "/proc/self/maps":
                    st["maps_read"] = False
                    uc_.reg_write(UC_ARM_REG_R0, 7 if st["maps"] else -2)
                elif path == "/tmp_bt/mods/astro.log":
                    st["log_flags"].append(r1)
                    uc_.reg_write(UC_ARM_REG_R0, 8)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 3)
            elif nr == 3:
                if r0 == 7 and st["maps"] and not st["maps_read"]:
                    data = st["maps"][:r2]
                    uc_.mem_write(r1, data)
                    st["maps_read"] = True
                    uc_.reg_write(UC_ARM_REG_R0, len(data))
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 19:  # SYS_lseek
                uc_.reg_write(UC_ARM_REG_R0, st["log_size"])
            elif nr == 4:
                st["logs"].extend(uc_.mem_read(r1, r2))
                uc_.reg_write(UC_ARM_REG_R0, r2)
            elif nr == 192:
                flags = uc_.reg_read(UC_ARM_REG_R3)
                pgoff = uc_.reg_read(UC_ARM_REG_R5)
                uc_.reg_write(UC_ARM_REG_R0, anon_stack if (flags & 0x20) else (pgoff << 12))
            elif nr == 120:
                if st["clone_fail"]:
                    uc_.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                else:
                    st["clone"]["fn"] = uc_.reg_read(UC_ARM_REG_R5)
                    st["clone"]["gen"] = uc_.reg_read(UC_ARM_REG_R6)
                    uc_.reg_write(UC_ARM_REG_R0, 5151)
            elif nr == 162:
                if st["sleep"] is not None:
                    st["sleep"](uc_)
                uc_.reg_write(UC_ARM_REG_R0, 0)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(off: int) -> int:
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start((CODE_BASE + off) | 1, STOP_ADDR)
            return struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]

        return uc, code, on_off, off_off, smnu[2], call, st, osd_a

    def test_default_on_patches_se_and_hcg_draws_red_pill_and_clean_off(self):
        uc, code, on_off, off_off, _, call, st, osd_a = self._setup(with_osd=True)
        bss = CODE_BASE + len(code)
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(SE_PAGE_PA + SE_OFF - 2, 6)), SE_CTX_BYPASS)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), AD_STOCK)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x18, 4))[0], 3401)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x1C, 4))[0], 2309)

        # Red pill border at (472, 10) must be 0x900F; log contains ast_on & 34C/23C
        px = struct.unpack("<H", uc.mem_read(osd_a + (10 * 640 + 472) * 2, 2))[0]
        self.assertEqual(px, 0x900F)
        log = st["logs"].decode("ascii")
        self.assertIn("ast_on ", log)
        self.assertIn("tn=34C", log)
        self.assertIn("te=23C", log)

        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(SE_PAGE_PA + SE_OFF - 2, 6)), SE_CTX_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), AD_STOCK)
        px_off = struct.unpack("<H", uc.mem_read(osd_a + (10 * 640 + 472) * 2, 2))[0]
        self.assertEqual(px_off, 0x0000)

    def test_bulb_14b_and_dim_red_tint_preserve_sony_ui(self):
        uc, code, on_off, off_off, cfg_off, call, _, osd_a = self._setup(with_osd=True)
        bss = CODE_BASE + len(code)
        # Put a mock Sony UI pixel (0xFFFF) outside the pill
        sony_ui_off = (200 * 640 + 100) * 2
        empty_off = (200 * 640 + 102) * 2
        uc.mem_write(osd_a + sony_ui_off, struct.pack("<H", 0xFFFF))
        uc.mem_write(bss + 2, bytes([1]))  # Bulb 14-bit = Force 1H2H
        uc.mem_write(bss + 3, bytes([1]))  # Night HUD = Dim Red Tint
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), AD_1H2H)
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + sony_ui_off, 2))[0], 0xFFFF)
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + empty_off, 2))[0], 0x3005)
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_AD, 2)), AD_STOCK)
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + sony_ui_off, 2))[0], 0xFFFF)
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + empty_off, 2))[0], 0x0000)

    def test_foreign_se_fails_closed_and_foreign_imx_rolls_back_se(self):
        uc, _, on_off, _, _, call, st, _ = self._setup()
        uc.mem_write(SE_PAGE_PA + SE_OFF - 2, bytes.fromhex("dead10d004db"))
        self.assertEqual(call(on_off), -1)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertNotIn("fn", st["clone"])

        uc2, _, on_off2, _, _, call2, st2, _ = self._setup()
        uc2.mem_write(IMX_PAGE_PA + OFF_S2, bytes.fromhex("deadbeef0000"))
        self.assertEqual(call2(on_off2), -1)
        self.assertEqual(bytes(uc2.mem_read(SE_PAGE_PA + SE_OFF - 2, 6)), SE_CTX_STOCK)  # rolled back!
        self.assertNotIn("fn", st2["clone"])

    def test_clone_failure_rolls_back_and_off_respects_lock(self):
        uc, code, on_off, off_off, _, call, st, _ = self._setup()
        bss = CODE_BASE + len(code)
        st["clone_fail"] = True
        self.assertEqual(call(on_off), -1)
        self.assertEqual(bytes(uc.mem_read(SE_PAGE_PA + SE_OFF - 2, 6)), SE_CTX_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 8, 4))[0], 0)

        st["clone_fail"] = False
        self.assertEqual(call(on_off), 0)
        uc.mem_write(bss + 0x40, struct.pack("<I", 1))  # lock held
        self.assertEqual(call(off_off), -1)
        self.assertEqual(bytes(uc.mem_read(SE_PAGE_PA + SE_OFF - 2, 6)), SE_CTX_BYPASS)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x24, 4))[0], 13)

    def test_thermal_log_30s_cadence_and_32k_truncation(self):
        uc, code, on_off, _, _, call, st, _ = self._setup()
        bss = CODE_BASE + len(code)
        st["log_size"] = 40000
        self.assertEqual(call(on_off), 0)
        self.assertTrue(any(f & 0x200 for f in st["log_flags"]))  # O_TRUNC
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 61:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertIn("ast_th ", st["logs"].decode("ascii"))

    def test_bus1_menu_gating_clears_night_hud(self):
        uc, code, on_off, off_off, _, call, st, osd_a = self._setup(with_osd=True)
        tc_base = 0x05660000
        shim_va, bus_va, stub_va = 0x05663000, 0x05664000, 0x05665000
        uc.mem_map(tc_base, 0x8000)
        lv_data, fn_data = stub_va + 0x08, stub_va + 0x38
        uc.mem_write(stub_va + 0x00, struct.pack("<HHI", 0x4801, 0x4770, 0) + struct.pack("<I", 0))
        uc.mem_write(stub_va + 0x30, struct.pack("<HHI", 0x4801, 0x4770, 0) + struct.pack("<I", 0))
        uc.mem_write(tc_base + 0x2800, struct.pack("<I", shim_va))
        uc.mem_write(shim_va + 0x00, struct.pack("<I", 0x4853324D))
        uc.mem_write(shim_va + 0x34, struct.pack("<I", 0x31535542))
        uc.mem_write(shim_va + 0x38, struct.pack("<I", bus_va))
        uc.mem_write(bus_va + 0x00, struct.pack("<I", 0x31535542))
        uc.mem_write(bus_va + 0x04, struct.pack("<I", 3))
        uc.mem_write(bus_va + 0x3C, struct.pack("<I", (stub_va + 0x00) | 1))
        uc.mem_write(bus_va + 0x90, struct.pack("<I", (stub_va + 0x30) | 1))
        st["maps"] = (
            b"05660000-05668000 r-xp 00000000 00:05 1 /usr/lib/libtestcmd.so\n"
            b"14000000-14096000 rw-s 22ab2000 00:05 2 /dev/stream\n"
        )
        bss = CODE_BASE + len(code)
        self.assertEqual(call(on_off), 0)
        self.assertEqual(uc.mem_read(bss + 7, 1)[0], 1)  # ui_paused == 1
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + (10 * 640 + 472) * 2, 2))[0], 0x0000)
        uc.mem_write(lv_data, struct.pack("<I", 1))
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 2:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(uc.mem_read(bss + 7, 1)[0], 0)
        self.assertEqual(struct.unpack("<H", uc.mem_read(osd_a + (10 * 640 + 472) * 2, 2))[0], 0x900F)
        self.assertEqual(call(off_off), 0)


if __name__ == "__main__":
    unittest.main()
