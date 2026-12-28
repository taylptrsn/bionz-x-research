"""Offline Unicorn verification of mods/lru_bump/LruBump.mod (SMOD v2 + SMNU).

Usage: python mods/lru_bump/test_mod_v2_unicorn.py
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

ROOT = Path(__file__).resolve().parents[2]
MOD_DIR = ROOT / "mods" / "lru_bump"
MOD_PATH = MOD_DIR / "LruBump.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

LIBOBJ_BASE = 0x40000000
CMP7_OFF = 0x0085ED00
MOD_BASE = 0x50000000
STACK_TOP = 0x60010000
LR_STOP = 0x60020000

FAKE_MAPS = (
    f"{LIBOBJ_BASE:08x}-{LIBOBJ_BASE + 0x1500000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
).encode()


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


class TestLruBumpFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "LRU Bump")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.flags & 4, 0, "must not emit empty RLC1 trailer")
        self.assertEqual(mod.bss_size, 32)
        self.assertEqual(len(mod.hooks), 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        self.assertEqual(smnu[0], 1)
        self.assertEqual(smnu[1], 0)
        self.assertTrue(smnu[2] & 1)
        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m)
        self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestLruBumpUnicorn(unittest.TestCase):
    def _setup(self, stock_bytes: bytes = bytes.fromhex("072b0bd9")):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        mu.mem_map(MOD_BASE, 0x10000)
        mu.mem_map(STACK_TOP - 0x4000, 0x8000)
        mu.mem_map(LR_STOP, 0x1000)
        mu.mem_map((LIBOBJ_BASE + CMP7_OFF) & ~0xFFF, 0x2000)
        mu.mem_write(MOD_BASE, code)
        mu.mem_write(MOD_BASE + len(code), b"\x00" * mod.bss_size)
        mu.mem_write(LIBOBJ_BASE + CMP7_OFF, stock_bytes)

        state = {"fd_kind": {}, "maps_pos": 0, "logs": []}

        def on_intr(u, intno, _):
            if intno != 2:
                return
            nr = u.reg_read(A.UC_ARM_REG_R7)
            if nr == 5:  # open
                p = u.reg_read(A.UC_ARM_REG_R0)
                s = bytes(u.mem_read(p, 64)).split(b"\x00", 1)[0]
                if b"maps" in s:
                    state["fd_kind"][3] = "maps"
                    state["maps_pos"] = 0
                    u.reg_write(A.UC_ARM_REG_R0, 3)
                else:
                    state["fd_kind"][4] = "log"
                    u.reg_write(A.UC_ARM_REG_R0, 4)
            elif nr == 3:  # read
                fd = u.reg_read(A.UC_ARM_REG_R0)
                buf = u.reg_read(A.UC_ARM_REG_R1)
                cnt = u.reg_read(A.UC_ARM_REG_R2)
                if state["fd_kind"].get(fd) == "maps":
                    chunk = FAKE_MAPS[state["maps_pos"] : state["maps_pos"] + cnt]
                    state["maps_pos"] += len(chunk)
                    if chunk:
                        u.mem_write(buf, chunk)
                    u.reg_write(A.UC_ARM_REG_R0, len(chunk))
                else:
                    u.reg_write(A.UC_ARM_REG_R0, 0)
            elif nr == 4:  # write
                buf = u.reg_read(A.UC_ARM_REG_R1)
                cnt = u.reg_read(A.UC_ARM_REG_R2)
                state["logs"].append(bytes(u.mem_read(buf, cnt)).decode("ascii", errors="replace"))
                u.reg_write(A.UC_ARM_REG_R0, cnt)
            elif nr in (6, 125, 0x0F0002):
                u.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        mu.hook_add(uc.UC_HOOK_INTR, on_intr)

        def call(off: int):
            mu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
            mu.reg_write(A.UC_ARM_REG_LR, LR_STOP | 1)
            mu.emu_start(MOD_BASE + off, LR_STOP, count=50000)
            r0 = mu.reg_read(A.UC_ARM_REG_R0)
            return r0 if r0 < 0x80000000 else r0 - 0x100000000

        return mu, len(code), on_off, off_off, smnu[2], call, state

    def test_on_cfg_off_lifecycle(self):
        mu, code_len, on_off, off_off, cfg_off, call, state = self._setup()
        addr = LIBOBJ_BASE + CMP7_OFF
        self.assertEqual(call(on_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x2B0F)  # #15 (16 slots)
        mu.mem_write(MOD_BASE + code_len, bytes([1]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x2B17)  # #23 (24 slots)
        mu.mem_write(MOD_BASE + code_len, bytes([2]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x2B07)  # #7 (stock)
        mu.mem_write(MOD_BASE + code_len, bytes([0]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x2B0F)
        self.assertEqual(call(off_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x2B07)
        joined = "".join(state["logs"])
        self.assertIn("lb_on ", joined)
        self.assertIn("lb_off", joined)

    def test_fail_closed_on_signature_mismatch(self):
        mu, _, on_off, _, _, call, state = self._setup(stock_bytes=bytes.fromhex("00000000"))
        addr = LIBOBJ_BASE + CMP7_OFF
        self.assertEqual(call(on_off), -1)
        self.assertEqual(struct.unpack("<H", mu.mem_read(addr, 2))[0], 0x0000)
        self.assertIn("err=00000003", "".join(state["logs"]))


if __name__ == "__main__":
    unittest.main()
