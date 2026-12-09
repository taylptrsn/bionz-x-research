"""ILCE-7M3 4.04 Film Sims 3D: the live-view / movie colour path against the real av-cam.bin (E0870).

* Table A (0x64725618, CC_Cap) and table B (0x64725638, 23 live-view / movie pipeline states) in the image
  equal the stock arrays the mod checks before it patches anything (film_sims_3d.c).
* Both tables are reached through PC-relative loads in the two per-frame callers (0x63b0c892 / 0x63b0db0a)
  and nowhere else; the selector 0x63b0df3c indexes B through 0x64725694.
* Unicorn runs the stock selector 0x63b0df3c for each pipeline mode word (ctx+0x14): modes 0x400..0x402
  short-circuit to state 0, whose entry B[0] (0x63d9a40e) never calls a CC setter, so before E0870 a look
  was not post-processed in that state.
* The three still-only non-virtual CC dispatcher callers named in E0869 log SetDualRecParam /
  SetDevDetectDevelopParam / SetReviewDevelopParam, i.e. they are still-capture develop paths.
* The mod hooks all 23 B states (Unicorn harness section MV5, when the build exists).
"""
from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
import unittest

from project_paths import PROJECT_ROOT

FW = PROJECT_ROOT / "firmware/extracted_a7iii_v4.04/firmware.tar_unpacked/0700_part_image/dev"
AVCAM_PATH = FW / "nflasha3_unpacked/av-cam.bin"
BASE = 0x635C6000
TAB_A, TAB_B, TAB_SEL = 0x64725618, 0x64725638, 0x64725694
DISPATCH, NEUTRAL = 0x63D9348A, 0x63D934C0
MOD_DIR = PROJECT_ROOT / "mods/ilce_7m3/color/film_sims_3d"
SRC = MOD_DIR / "film_sims_3d.c"
MOD = MOD_DIR / "build/FilmSims3D.mod"

try:
    import unicorn  # noqa: F401
    HAVE_UC = True
except ImportError:  # pragma: no cover
    HAVE_UC = False


def _src_array(name: str) -> list[int]:
    m = re.search(name + r"\[\d+\] = \{([^}]*)\}", SRC.read_text())
    assert m, name
    return [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", m.group(1))]


@unittest.skipUnless(AVCAM_PATH.is_file(), "firmware symlink with av-cam.bin 4.04 missing")
class FilmSims3DMoviePath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = AVCAM_PATH.read_bytes()

    def u32(self, va):
        return struct.unpack_from("<I", self.b, va - BASE)[0]

    def test_tables_equal_mod_stock_arrays(self):
        self.assertEqual([self.u32(TAB_A + 4 * i) for i in range(8)], _src_array("A7M3_STOCK_VT_A"))
        self.assertEqual([self.u32(TAB_B + 4 * i) for i in range(23)], _src_array("A7M3_STOCK_VT_B"))

    def _pcrel_targets(self, lo, hi):
        out = []
        b = self.b
        for off in range(0, len(b) - 16, 2):
            h1 = struct.unpack_from("<H", b, off)[0]
            if (h1 & 0xF800) != 0x4800:
                continue
            rt = (h1 >> 8) & 7
            lit = ((BASE + off + 4) & ~3) + (h1 & 0xFF) * 4 - BASE
            if not 0 <= lit < len(b) - 4:
                continue
            v = struct.unpack_from("<I", b, lit)[0]
            for k in range(2, 14, 2):
                if struct.unpack_from("<H", b, off + k)[0] == (0x4478 | rt):
                    t = (v + BASE + off + k + 4) & 0xFFFFFFFF
                    if lo <= t < hi:
                        out.append((BASE + off + k, t))
                    break
        return out

    def test_tables_have_exactly_the_frame_callers(self):
        self.assertEqual(self._pcrel_targets(0x64725600, 0x64725700),
                         [(0x63B0C892, TAB_A), (0x63B0DB0A, TAB_B), (0x63B0DF60, TAB_SEL)])

    def test_still_only_dispatcher_callers_are_capture_develop(self):
        def logstr(ldr_va, add_va):
            h = struct.unpack_from("<H", self.b, ldr_va - BASE)[0]
            lit = ((ldr_va + 4) & ~3) + (h & 0xFF) * 4
            s = (self.u32(lit) + add_va + 4) & 0xFFFFFFFF
            o = s - BASE
            return self.b[o:self.b.index(b"\0", o)].decode()
        self.assertTrue(logstr(0x63AE7D4C, 0x63AE7D50).startswith("SetDualRecParam()"))
        self.assertTrue(logstr(0x63AE7B86, 0x63AE7B8E).startswith("SetDevDetectDevelopParam()"))
        self.assertTrue(logstr(0x63AE82C6, 0x63AE82CE).startswith("SetReviewDevelopParam()"))

    def test_b0_entry_has_no_cc_call(self):
        # 0x63d9a40e: ldr r3,[r0]; ldrh r2,[r3,#0x14]; movw r3,#0x402; cmp; beq bx-lr; add r1,#0x144; b.w 0x63d97e82
        self.assertEqual(self.b[0x63D9A40E - BASE:0x63D9A424 - BASE].hex(),
                         "03689a8a40f202439a4203d001f5a271fdf730bd7047")

    @unittest.skipUnless(HAVE_UC, "unicorn missing")
    def test_selector_routes_modes(self):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
        from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        size = (len(self.b) + 0xFFFFF) & ~0xFFFFF
        mu.mem_map(BASE, size + 0x400000)
        mu.mem_write(BASE, self.b)
        mu.mem_map(0x10000000, 0x200000)
        mu.mem_map(0, 0x10000)
        ctx, ctxs, st, hdr, s18, scr, stk, ret = (0x10000000, 0x10001000, 0x10002000, 0x10003000,
                                                 0x10004000, 0x10005000, 0x10100000, 0x10180000)
        mu.mem_write(ret, b"\x00\xbf\x00\xbf")

        def run(mode, prev):
            mu.mem_write(0x10000000, b"\0" * 0x8000)
            mu.mem_write(ctx, struct.pack("<III", ctxs, 0, scr))
            mu.mem_write(ctxs + 0x14, struct.pack("<H", mode))
            mu.mem_write(st + 0xC, struct.pack("<I", hdr))
            mu.mem_write(st + 0x18, struct.pack("<I", s18))
            mu.mem_write(hdr, bytes([prev]))
            mu.mem_write(s18 + 0xC, b"\x01")
            mu.reg_write(UC_ARM_REG_R0, ctx)
            mu.reg_write(UC_ARM_REG_R1, st)
            mu.reg_write(UC_ARM_REG_SP, stk)
            mu.reg_write(UC_ARM_REG_LR, ret | 1)
            mu.emu_start(0x63B0DF3C | 1, ret, count=200000)
            return mu.mem_read(hdr, 2)[0], mu.mem_read(hdr + 1, 1)[0]

        def settle(mode, start=4):
            s = start
            for _ in range(6):
                s, old = run(mode, s)
            return s
        for m in (0x400, 0x401, 0x402):
            self.assertEqual(settle(m), 0, hex(m))
            self.assertEqual(settle(m, 0x11), 0, hex(m))
        self.assertEqual(settle(0x403), 4)          # still live view (QEMU E0869: live_thunks[2] = B[4/5/7/21])
        self.assertEqual(settle(0x405), 5)
        self.assertEqual(settle(0x482), 9)
        self.assertEqual(settle(0x483), 8)
        self.assertEqual(settle(0x480, 0), 3)       # 0 -> 1 -> 2 -> 3
        for m in (0x404, 0x40E, 0x482, 0x483, 0x484, 0x486):   # state 0 is sticky for these modes
            self.assertEqual(settle(m, 0), 0, hex(m))
        for m, s in ((0x403, 4), (0x405, 5), (0x409, 6)):
            self.assertEqual(settle(m, 0), s, hex(m))
        self.assertEqual(run(0x403, 9)[1], 9, "hdr[1] keeps the previous state")

    @unittest.skipUnless(HAVE_UC and MOD.is_file(), "FilmSims3D.mod not built (build_film_sims_3d.py)")
    def test_unicorn_harness_all_states_hooked(self):
        env = dict(os.environ, MOD_PATH=str(MOD))
        r = subprocess.run([sys.executable, str(MOD_DIR / "test_film_sims_3d_unicorn.py")], cwd=MOD_DIR,
                           env=env, capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertIn("MV4: a foreign word in any table A/B slot refuses the install", r.stdout)
        self.assertIn("MV5: all 23 table-B states hooked", r.stdout)
        self.assertIn("ALL DUAL-SIDE UNICORN TESTS PASSED", r.stdout)


if __name__ == "__main__":
    unittest.main()
