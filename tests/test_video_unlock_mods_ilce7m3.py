"""Offline checks of the ILCE-7M3 4.04 video mods that the USB-to-RAM pack can take as extras (E0871).

Needs the private 4.04 firmware tree (firmware/extracted_a7iii_v4.04/..., not in Git); skipped when absent.

- SLog3Ext.mod (mods/ilce_7m3, TARGET_ILCE7M3_404): Unicorn run with /dev/mem emulated from the real av-cam.bin
  (PA 0x035C6000). ON writes the eight top knots of EC record 31 (PA 0x03E7D9BC..0x03E7D9CB), OFF writes stock
  back, and a record already changed by Arrivederci (same record, knots 0..95) is refused with nothing written.
- BitrateBoost.mod vs Cine422: both write the same config_start_param_avc words; documented exclusion check.
- Every extra candidate references no path outside /dev/mem and /tmp_bt.
"""
from __future__ import annotations

import importlib.util
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "firmware/extracted_a7iii_v4.04/firmware.tar_unpacked/0700_part_image/dev"
AVCAM = DEV / "nflasha3_unpacked/av-cam.bin"
M7 = ROOT / "mods/ilce_7m3"
AVCAM_PA = 0x035C6000
REC31_PA = 0x03E7D90C
SLOT63_PA = 0x0472949C
REC31_VA = 0x63E7D90C
STOCK_TOP = 803 << 6
EXT = [816, 828, 839, 849, 858, 867, 874, 882]


def fnv(b: bytes) -> int:
    h = 2166136261
    for c in b:
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return h


def parse_smod(b: bytes):
    csz, cfnv, bss, on, off, nh = struct.unpack_from("<6I", b, 44)
    code = b[68 + 40 * nh:68 + 40 * nh + csz]
    assert fnv(code) == cfnv
    return dict(csz=csz, bss=bss, on=on, off=off, nh=nh, code=code)


@unittest.skipUnless(AVCAM.is_file(), "private ILCE-7M3 4.04 av-cam.bin not present")
class VideoModsIlce7m3(unittest.TestCase):
    def test_paths_are_ram_only(self) -> None:
        import re
        for name in ("SLog3Ext.mod", "MovieNR.mod", "BitrateBoost.mod", "RearLcd60fps.mod"):
            b = (M7 / name).read_bytes()
            paths = {p.decode() for p in re.findall(rb"/[A-Za-z_][A-Za-z0-9_./]{2,}", b)}
            for p in paths:
                self.assertTrue(p == "/dev/mem" or p.startswith("/tmp_bt/"), (name, p))
            self.assertNotIn(b"/setting", b)

    def test_slog3ext_record31_static(self) -> None:
        a = AVCAM.read_bytes()
        w = struct.unpack_from("<105H", a, REC31_PA - AVCAM_PA)
        self.assertEqual(list(w[88:96]), [STOCK_TOP] * 8)
        self.assertEqual(list(w[96:]), [3, 3, 4, 4, 3, 3, 3, 4, 3])
        body = b"".join(struct.pack("<H", w[i]) for i in range(105) if not 88 <= i < 96)
        self.assertEqual(fnv(body), 0xC2EE2F98)
        hdr = struct.unpack_from("<48I", a, 0)
        self.assertEqual((hdr[0], hdr[1], hdr[2], hdr[0xB8 // 4], hdr[0xBC // 4]),
                         (0xEA00000A, 0x4C49524F, 4, 0x64696C80, 0x000BCC34))

    @unittest.skipUnless(importlib.util.find_spec("unicorn"), "unicorn not installed")
    def test_slog3ext_unicorn(self) -> None:
        r = self.run_slog3(arrivederci=False)
        self.assertEqual(r["after_on"], [e << 6 for e in EXT])
        self.assertEqual(r["after_off"], [STOCK_TOP] * 8)
        self.assertEqual(r["rest_changed"], False)
        self.assertIn("SL3X_ON rsn=1 top=0000c8c0 st=ok w=00000008 now=0000dc80", r["log"][0])
        self.assertIn("SL3X_OFF rsn=0 top=0000dc80 st=ok w=00000008 now=0000c8c0", r["log"][1])
        r = self.run_slog3(arrivederci=True)
        self.assertIn("err=record", r["log"][0])
        self.assertEqual(r["writes_to_record"], 0)  # refused: the guest wrote nothing to the record
        self.assertEqual(r["after_on"], [STOCK_TOP] * 8)

    def run_slog3(self, arrivederci: bool):
        import unicorn as uc
        from unicorn import arm_const as A
        b = (M7 / "SLog3Ext.mod").read_bytes()
        m = parse_smod(b)
        self.assertEqual(m["nh"], 0)
        a = AVCAM.read_bytes()
        mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        MB, ST, RET, WIN = 0x30000000, 0x70000000, 0x60000000, 0x80000000
        for x in (MB, ST - 0x10000, RET):
            mu.mem_map(x, 0x10000)
        mu.mem_write(MB, m["code"])
        mapped = {}
        writes = {"n": 0}

        def page_for(pa_page: int) -> int:
            va = WIN + (pa_page - (AVCAM_PA & ~0xFFF))
            if pa_page not in mapped:
                mu.mem_map(va, 0x1000)
                off = pa_page - AVCAM_PA
                if 0 <= off < len(a):
                    mu.mem_write(va, a[off:off + 0x1000])
                if pa_page == SLOT63_PA & ~0xFFF:
                    mu.mem_write(va + (SLOT63_PA & 0xFFF), struct.pack("<I", REC31_VA))
                mapped[pa_page] = va
            return mapped[pa_page]

        rec_va = page_for(REC31_PA & ~0xFFF) + (REC31_PA & 0xFFF)

        def on_write(mu, access, addr, size, value, _):
            if rec_va <= addr < rec_va + 210:
                writes["n"] += 1
        mu.hook_add(uc.UC_HOOK_MEM_WRITE, on_write, begin=rec_va, end=rec_va + 210)
        if arrivederci:  # stand-in for Arrivederci: a different S-Log3 knot 40
            mu.mem_write(rec_va + 80, struct.pack("<H", 0x8000))
        before_rest = bytes(mu.mem_read(rec_va, 176))
        log: list[str] = []

        def intr(mu, n, _):
            r7 = mu.reg_read(A.UC_ARM_REG_R7)
            r0, r1, r2 = (mu.reg_read(x) for x in (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2))
            if r7 == 5:
                path = bytes(mu.mem_read(r0, 64)).split(b"\0")[0]
                self.assertIn(path, (b"/dev/mem", b"/tmp_bt/mods/slog3_ext.log"))
                mu.reg_write(A.UC_ARM_REG_R0, 3 if path == b"/dev/mem" else 9)
            elif r7 == 192:
                r5 = mu.reg_read(A.UC_ARM_REG_R5)
                mu.reg_write(A.UC_ARM_REG_R0, page_for(r5 << 12))
            elif r7 in (91, 6):
                mu.reg_write(A.UC_ARM_REG_R0, 0)
            elif r7 == 4:
                log.append(bytes(mu.mem_read(r1, r2)).decode())
                mu.reg_write(A.UC_ARM_REG_R0, r2)
            else:
                raise AssertionError(f"unexpected syscall {r7}")
        mu.hook_add(uc.UC_HOOK_INTR, intr)

        def call(fn, arg):
            mu.reg_write(A.UC_ARM_REG_R0, arg)
            mu.reg_write(A.UC_ARM_REG_SP, ST - 0x400)
            mu.reg_write(A.UC_ARM_REG_LR, RET | 1)
            mu.emu_start((MB + fn) | 1, RET, count=200000)

        top = lambda: list(struct.unpack("<8H", mu.mem_read(rec_va + 176, 16)))
        call(m["on"], 1)
        after_on = top()
        call(m["off"], 0)
        after_off = top()
        return dict(after_on=after_on, after_off=after_off, log=log, writes_to_record=writes["n"],
                    rest_changed=bytes(mu.mem_read(rec_va, 176)) != before_rest)

    def test_bitrateboost_conflicts_with_cine422(self) -> None:
        """Both mods write config_start_param_avc (row 0 at PA 0x03E34054, stride 0x64): rows 0, 1, 4 rate words
        (+0x38/+0x40/+0x48) and rows 10..14 rate and GOP words. The two cannot be ON together."""
        bb = (M7 / "BitrateBoost.mod").read_bytes()
        c4 = (ROOT / "mods/cine422/ilce_7m3/Cine422.mod").read_bytes()
        self.assertIn(struct.pack("<I", 0x03E34054), bb)       # BitrateBoost: row base
        self.assertIn(struct.pack("<I", 0x03E34070), c4)       # Cine422: row base + 0x1C (GOP words)
        a = AVCAM.read_bytes()
        for r in (0, 1, 4):
            o = 0x03E34054 - AVCAM_PA + r * 0x64
            self.assertEqual(struct.unpack_from("<I", a, o + 0x38)[0], 0x00172068)


if __name__ == "__main__":
    unittest.main()
