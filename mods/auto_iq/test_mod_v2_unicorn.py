"""Offline Unicorn verification of mods/auto_iq/AutoIQ.mod (SMOD v2 + SMNU).

Author / contributor: taylptrsn
Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

ROOT = Path(__file__).resolve().parents[2]
MOD_DIR = ROOT / "mods" / "auto_iq"
MOD_PATH = MOD_DIR / "AutoIQ.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

IDX_PAGE_PA = 0x0447C000
IDX_OFF = 0xB38
BUF_PAGE_PA = 0x04494000
BUF1_OFF = 0x1668
DG_PAGE_PA = 0x037B1000
OFF_S1, OFF_S2, OFF_S3 = 0x2B6, 0xD60, 0xE46

S1_STOCK = bytes.fromhex("b37884f81834")
S2_STOCK = bytes.fromhex("b379d4f88402")
S3_STOCK = bytes.fromhex("b279002362f3")

MOD_BASE = 0x50000000
STACK_TOP = 0x60010000
LR_STOP = 0x60020000


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


class TestAutoIQFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "Auto IQ (OPD)")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.flags & 4, 0, "must not emit empty RLC1 trailer")
        self.assertEqual(mod.bss_size, 32)
        self.assertEqual(smnu[0], 2)
        self.assertEqual(smnu[1], 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        sha = hashlib.sha256(raw).hexdigest()
        if README_PATH.exists():
            m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
            if m:
                self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestAutoIQUnicorn(unittest.TestCase):
    def _setup(self, max_w2: int = 8000):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        mu.mem_map(MOD_BASE, 0x10000)
        mu.mem_map(STACK_TOP - 0x4000, 0x8000)
        mu.mem_map(LR_STOP, 0x1000)
        mu.mem_map(IDX_PAGE_PA, 0x1000)
        mu.mem_map(BUF_PAGE_PA, 0x2000)
        mu.mem_map(DG_PAGE_PA, 0x1000)
        mu.mem_write(MOD_BASE, code)
        mu.mem_write(MOD_BASE + len(code), b"\x00" * mod.bss_size)
        mu.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        # Seed cell (0,0) w2 in active buffer 1
        mu.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", max_w2))
        mu.mem_write(DG_PAGE_PA + OFF_S1, S1_STOCK)
        mu.mem_write(DG_PAGE_PA + OFF_S2, S2_STOCK)
        mu.mem_write(DG_PAGE_PA + OFF_S3, S3_STOCK)

        state = {"logs": []}

        def on_intr(u, intno, _):
            if intno != 2:
                return
            nr = u.reg_read(A.UC_ARM_REG_R7)
            if nr == 5:
                p = u.reg_read(A.UC_ARM_REG_R0)
                s = bytes(u.mem_read(p, 64)).split(b"\x00", 1)[0]
                u.reg_write(A.UC_ARM_REG_R0, 3 if b"dev/mem" in s else 4)
            elif nr == 192:  # mmap2: r5 = pgoff
                pgoff = u.reg_read(A.UC_ARM_REG_R5)
                u.reg_write(A.UC_ARM_REG_R0, pgoff << 12)
            elif nr == 4:
                buf = u.reg_read(A.UC_ARM_REG_R1)
                cnt = u.reg_read(A.UC_ARM_REG_R2)
                state["logs"].append(bytes(u.mem_read(buf, cnt)).decode("ascii", errors="replace"))
                u.reg_write(A.UC_ARM_REG_R0, cnt)
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        mu.hook_add(uc.UC_HOOK_INTR, on_intr)

        def call(off: int):
            mu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
            mu.reg_write(A.UC_ARM_REG_LR, LR_STOP | 1)
            mu.emu_start(MOD_BASE + off, LR_STOP, count=100000)
            r0 = mu.reg_read(A.UC_ARM_REG_R0)
            return r0 if r0 < 0x80000000 else r0 - 0x100000000

        return mu, len(code), on_off, off_off, smnu[2], call, state

    def test_smart_auto_switches_hcg_lcg_and_restores(self):
        # Low highlight scene (max_w2=8000 < 16384) -> Force HCG
        mu, code_len, on_off, off_off, cfg_off, call, state = self._setup(max_w2=8000)
        self.assertEqual(call(on_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S1, 2))[0], 0x2301)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S2, 2))[0], 0x2301)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S3, 2))[0], 0x2201)
        # Bright highlight scene (max_w2=40000 > 32768) -> Force LCG
        mu.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 40000))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S1, 2))[0], 0x2300)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S2, 2))[0], 0x2300)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S3, 2))[0], 0x2200)
        # Hysteresis zone (max_w2=24000) holds LCG
        mu.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 24000))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S1, 2))[0], 0x2300)
        # OFF restores exact stock halfwords
        self.assertEqual(call(off_off), 0)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S1, 2))[0], 0x78B3)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S2, 2))[0], 0x79B3)
        self.assertEqual(struct.unpack("<H", mu.mem_read(DG_PAGE_PA + OFF_S3, 2))[0], 0x79B2)
        joined = "".join(state["logs"])
        self.assertIn("aiq_on ", joined)
        self.assertIn("aiq_off", joined)

    def test_ettr_headroom_recorded(self):
        mu, code_len, on_off, _, _, call, _ = self._setup(max_w2=11000)
        self.assertEqual(call(on_off), 0)
        ev10 = struct.unpack("<i", mu.mem_read(MOD_BASE + code_len + 0x18, 4))[0]
        # ceil(-0.5 EV)=46341, 46341/11000 = 4.21x -> ~+20 ev10 (+2.0 EV)
        self.assertEqual(ev10, 20)


if __name__ == "__main__":
    unittest.main()
