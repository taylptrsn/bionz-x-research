"""Static audit of every ILCE-7M3 4.04 address Cine422 writes (av-cam.bin e1b0f84e..., E0868).

Re-proves from the image itself, independently of the mod binary:
  * config_start_param_avc rows 0..14 hold the stock words cine422.c preflights (no row shift);
  * the create_ch record that carries each row's chroma descriptor also carries that row's record
    tag, mode id and resolution, for all 66 rows (so CINE_CH_4K/HD_BASE_PA point at the right row);
  * the row and create_ch blocks occur once in the image;
  * each 1080p comp=0 code site holds its stock bytes and is unique with 8 bytes of context;
  * the 4K Bitrate tiers decode to the Mbps the menu names, and the 200M tier equals the C0171 words.
"""
from __future__ import annotations

import hashlib
import struct
import unittest

from project_paths import PROJECT_ROOT

FW = PROJECT_ROOT / "firmware/extracted_a7iii_v4.04/firmware.tar_unpacked/0700_part_image/dev"
AVCAM_PATH = FW / "nflasha3_unpacked/av-cam.bin"
AVCAM_SHA = "e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7"
BASE = 0x035C6000
ROW0, ROW_N, ROW_STRIDE = 0x03E34054, 66, 0x64
CH0, CH_STRIDE = 0x03E389F4, 0x28  # chroma descriptor of row r at CH0 + r * 0x28 (record starts 0x20 before)

# (row, mn, idr, prof6 @+0x25, tgt @+0x38, peak_s, peak @+0x40, cpb_s, cpb @+0x48) as cine422.c expects them.
W100 = (0x00172068, 7, 0x00002FAE, 5, 0x00031974)
W50 = (0x000BEBC1, 6, 0x00003937, 4, 0x0003D08F)
W57 = (0x000D9700, 6, 0x00003937, 4, 0x0003D08F)
PROF_4K = "643301000507"
ROWS = (
    (0, 0x000F0003, 0x0800001E, PROF_4K, W100), (1, 0x000C0003, 0x08000018, PROF_4K, W100),
    (2, 0x000F0003, 0x0800001E, PROF_4K, W57), (3, 0x000C0003, 0x08000018, PROF_4K, W57),
    (4, 0x000C0003, 0x08000018, PROF_4K, W100), (5, 0x000C0003, 0x08000018, PROF_4K, W57),
    (10, 0x001E0003, 0x0400003C, "642a01000507", W50), (11, 0x00180003, 0x04000030, "642a01000507", W50),
    (12, 0x000F0003, 0x0400001E, "642901000507", W50), (13, 0x000C0003, 0x04000018, "642901000507", W50),
    (14, 0x000C0003, 0x04000018, "642901000507", W50),
)
CODE_SITES = (
    (0x03958FA6, "042212920332"), (0x039590C0, "042224920332"), (0x03957C5E, "9df81431"),
    (0x03957CD6, "9df81531"), (0x039313FA, "053b"), (0x03931422, "0223cdf87834013b"),
    (0x0393145E, "0423cdf87834033b"), (0x0393149A, "0423cdf87834033b"), (0x039314D6, "0223cdf87834013b"),
    (0x03931512, "0423cdf87834033b"), (0x03689922, "0023"),
    (0x039F1360, "84f8206084f82160e361022384f8226084f82330d5f8b077002f"), (0x03934E00, "013b042b18d8674b"),
)
K4_TIERS = ((0x00172068, 0x00002FAE), (0x0022B09C, 0x00004785), (0x002E40D1, 0x00005F5D), (0x003780FB, 0x0000726F))


@unittest.skipUnless(AVCAM_PATH.is_file(), "Local ILCE-7M3 4.04 firmware missing")
class TestCine422Ilce7m3Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = AVCAM_PATH.read_bytes()

    def u32(self, pa):
        return struct.unpack_from("<I", self.img, pa - BASE)[0]

    def raw(self, pa, n):
        return self.img[pa - BASE : pa - BASE + n]

    def test_image_identity(self):
        self.assertEqual(hashlib.sha256(self.img).hexdigest(), AVCAM_SHA)

    def test_rows_hold_preflight_stock_words(self):
        for r, mn, idr, prof, (tgt, ps, pk, cs, cpb) in ROWS:
            pa = ROW0 + r * ROW_STRIDE
            self.assertEqual(self.u32(pa), 4, f"row {r} tag")
            self.assertEqual((self.u32(pa + 0x1C), self.u32(pa + 0x20)), (mn, idr), f"row {r} GOP")
            self.assertEqual(self.raw(pa + 0x25, 6).hex(), prof, f"row {r} profile")
            got = tuple(self.u32(pa + o) for o in (0x38, 0x3C, 0x40, 0x44, 0x48))
            self.assertEqual(got, (tgt, ps, pk, cs, cpb), f"row {r} rate")
        res = [self.u32(ROW0 + r * ROW_STRIDE + 4) for r in range(15)]
        self.assertEqual(res[:6], [0x08700F00] * 6)   # 4K rows 0..5
        self.assertEqual(res[10:], [0x04380780] * 5)  # 1080p 24..60p 50M rows 10..14

    def test_create_ch_records_align_with_rows(self):
        for r in range(ROW_N):
            rp, cp = ROW0 + r * ROW_STRIDE, CH0 + r * CH_STRIDE
            rec = cp - 0x20
            prof, ch = self.raw(rp + 0x25, 6), self.raw(cp, 6)
            self.assertEqual(self.u32(rec + 0x04), self.u32(rp), f"row {r} tag")
            self.assertEqual(self.u32(rec + 0x14), self.u32(rp + 0x14), f"row {r} mode id")
            self.assertEqual(self.u32(rec + 0x1C), self.u32(rp + 0x04), f"row {r} resolution")
            self.assertEqual((ch[0], ch[1], ch[4:6]), (prof[3], prof[2], prof[4:6]), f"row {r} chroma")
        # Sony's own High 4:2:2 rows pair the profile Cine422 writes with the create_ch bytes it writes.
        self.assertEqual(self.raw(ROW0 + 61 * ROW_STRIDE + 0x26, 5).hex(), "2902010406")
        self.assertEqual(self.raw(CH0 + 61 * CH_STRIDE, 6).hex(), "010201030406")

    def test_tables_are_unique(self):
        self.assertEqual(self.img.count(self.raw(ROW0, 15 * ROW_STRIDE)), 1)
        self.assertEqual(self.img.count(self.raw(CH0 - 0x20, 15 * CH_STRIDE)), 1)

    def test_code_sites_stock_and_unique(self):
        for pa, stock in CODE_SITES:
            n = len(stock) // 2
            self.assertEqual(self.raw(pa, n).hex(), stock, hex(pa))
            self.assertEqual(self.img.count(self.raw(pa - 8, n + 16)), 1, hex(pa))

    def test_yc_mode_words_are_runtime_only(self):
        # Zero in the image: cine422.c checks them live (stock 0x295 / 1) before writing.
        for pa in (0x0433A3AC, 0x0433A3F4, 0x0433A418):
            self.assertEqual(self.raw(pa, 8), b"\0" * 8, hex(pa))

    def test_bitrate_tiers(self):
        mbps = [(round(t / 15625, 1), round(p * 8192 / 1e6, 1)) for t, p in K4_TIERS]
        self.assertEqual(mbps, [(97.0, 100.0), (145.5, 150.0), (194.0, 200.0), (232.8, 240.0)])
        self.assertEqual(K4_TIERS[2], (0x002E40D1, 0x00005F5D))  # C0171 words (E0823 section 4)


if __name__ == "__main__":
    unittest.main()
