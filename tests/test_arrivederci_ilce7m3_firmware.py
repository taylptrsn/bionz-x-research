"""ILCE-7M3 4.04 Arrivederci (S-Log3 EC gamma only): tables proven against the real image (E0868).

Checks the repo build (mods/ilce_7m3/Arrivederci.mod) and, when ARRIVEDERCI_7M3_PACK_MOD points at it,
the GCC build shipped in the v3 tester pack (82b17130..., pinned in mods/ilce_7m3/manifest.json):
  * the 96 u16 GAMMA_STOCK words embedded in the mod equal record 31 at PA 0x03E7D90C of av-cam.bin
    e1b0f84e... and occur once in the image;
  * GAMMA_ARRI / GAMMA_LEGACY are the make_data.py --from-v5-mod --u16-gamma tables;
  * the only PA the mod maps is page 0x03E7D000 (mmap2 pgoff 0x3e7d, offset 0x90c), which is
    outside every range Cine422 and Film Sims 3D write;
  * the Unicorn lifecycle harness passes (8 ON/OFF cases, one page mapped).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from project_paths import PROJECT_ROOT

FW = PROJECT_ROOT / "firmware/extracted_a7iii_v4.04/firmware.tar_unpacked/0700_part_image/dev"
AVCAM_PATH = FW / "nflasha3_unpacked/av-cam.bin"
AVCAM_SHA = "e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7"
BASE = 0x035C6000
GAMMA_PA = 0x03E7D90C
REPO_MOD = PROJECT_ROOT / "mods/ilce_7m3/Arrivederci.mod"
PACK_MOD = os.environ.get("ARRIVEDERCI_7M3_PACK_MOD")
PACK_SHA = "82b17130b4e92ec0e7315a4803762d0128a851915cfd23de255e524878f5eac2"
MAKE_DATA = PROJECT_ROOT / "mods/arri_isp/arrivederci/make_data.py"
HARNESS = PROJECT_ROOT / "mods/arri_isp/arrivederci/test_mod_v2_unicorn.py"
# Write ranges of the other video/colour mods (PA, end exclusive).
OTHER_WRITES = (
    (0x03E34054, 0x03E34054 + 15 * 0x64),             # Cine422 AVC rows 0..14
    (0x03E389F4, 0x03E389F4 + 15 * 0x28),             # Cine422 create_ch 0..14
    (0x03689922, 0x039F137A), (0x0433A3AC, 0x0433A420),  # Cine422 HD comp=0 sites (span)
    (0x04725618, 0x0472563C),                          # Film Sims 3D CC_Cap / CC_MonLV vtables
    (0x04860000, 0x04868000),                          # Film Sims 3D SHM + code window
)


def _tables(hdr: str) -> dict[str, bytes]:
    out = {}
    for n in ("GAMMA_STOCK", "GAMMA_ARRI", "GAMMA_LEGACY"):
        vals = [int(v, 0) for v in re.search(rf"{n}\[96\] = \{{([^}}]*)\}}", hdr).group(1).split(",")]
        out[n] = struct.pack("<96H", *vals)
    return out


def _mods() -> list[Path]:
    mods = [REPO_MOD]
    if PACK_MOD:
        mods.append(Path(PACK_MOD))
    return mods


@unittest.skipUnless(AVCAM_PATH.is_file(), "Local ILCE-7M3 4.04 firmware missing")
class TestArrivederciIlce7m3Firmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = AVCAM_PATH.read_bytes()
        cls.tmp = Path(tempfile.mkdtemp())
        subprocess.run([sys.executable, str(MAKE_DATA), str(cls.tmp / "arrivederci_data.h"), "--from-v5-mod",
                        "--u16-gamma", "--no-sabin", "--no-refadr"], cwd=PROJECT_ROOT, check=True,
                       capture_output=True)
        cls.hdr = (cls.tmp / "arrivederci_data.h").read_text()
        cls.t = _tables(cls.hdr)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_stock_record_31_in_image(self):
        self.assertEqual(hashlib.sha256(self.img).hexdigest(), AVCAM_SHA)
        off = GAMMA_PA - BASE
        self.assertEqual(self.img[off : off + 192], self.t["GAMMA_STOCK"])
        self.assertEqual(self.img.count(self.t["GAMMA_STOCK"]), 1)
        self.assertEqual(self.img.count(self.t["GAMMA_ARRI"]), 0)
        for lo, hi in OTHER_WRITES:
            self.assertFalse(lo < GAMMA_PA + 192 and GAMMA_PA < hi, hex(lo))

    def test_mods_embed_the_proven_tables_and_one_page(self):
        for p in _mods():
            mod = p.read_bytes()
            if p != REPO_MOD:
                self.assertEqual(hashlib.sha256(mod).hexdigest(), PACK_SHA)
            for n, blob in self.t.items():
                self.assertEqual(mod.count(blob), 1, f"{p.name} {n}")
            # mmap2 pgoff is built with movw r5, #0x3e7d and the page offset with addw rX, r0, #0x90c.
            self.assertEqual(mod.count(bytes.fromhex("43f67d65")), 1, p)
            self.assertNotIn(b"/usr/sabin", mod)
            self.assertNotIn(b"/setting", mod)

    def test_unicorn_lifecycle(self):
        for p in _mods():
            d = self.tmp / hashlib.sha256(p.read_bytes()).hexdigest()[:8]
            d.mkdir(exist_ok=True)
            shutil.copy(p, d / "Arrivederci.mod")
            shutil.copy(self.tmp / "arrivederci_data.h", d / "arrivederci_data.h")
            r = subprocess.run([sys.executable, str(HARNESS), str(d)], cwd=PROJECT_ROOT, capture_output=True,
                               text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("ALL ARRIVEDERCI ILCE-7M3 CHECKS PASSED", r.stdout)
            self.assertEqual(r.stdout.count("  ok: "), 8)


if __name__ == "__main__":
    unittest.main()
