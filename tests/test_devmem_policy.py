"""tools/devmem_policy.py: /dev/mem rules for the ILCE-6400 (E0647)."""
import unittest

from tools import devmem_policy as p


class DevmemPolicyTests(unittest.TestCase):
    def test_proven_fatal_and_reserved_mib_are_forbidden(self):
        for pa in (0x00000000, 0x000F8000, 0x000FF000):
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))
        self.assertIn("WARMBOOT", p.classify(0x000F8000).reason)
        self.assertEqual(p.classify(0x000F8000).level, "FORBIDDEN")     # uncaught readers

    def test_dram_is_forbidden_in_both_banks(self):
        for pa in (0x00100000, 0x10000000, 0x23A80000, 0x3FFFF000, 0x80000000, 0x8FFFF000):
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))

    def test_verified_register_page_is_allowed(self):
        self.assertGreaterEqual(len(p.VERIFIED_PAGES), 13)
        for pa in p.VERIFIED_PAGES:
            self.assertEqual(pa % p.PAGE, 0, hex(pa))
            in_iotable = any(p._inside(pa, p.PAGE, r) for r in p.IOTABLE)
            in_sram = p._inside(pa, p.PAGE, p.SRAM)
            self.assertTrue(in_iotable or in_sram, hex(pa))
            self.assertEqual(p.classify(pa).level, "ALLOWED", hex(pa))
            self.assertEqual(p.classify(pa, catching=True).level, "ALLOWED", hex(pa))
        res = p.check_pages(list(p.VERIFIED_PAGES))
        self.assertTrue(all(ok for _, _, ok in res))

    def test_device_map_and_sram_need_go(self):
        self.assertEqual(p.classify(0xF2402000).level, "GO")
        self.assertEqual(p.classify(0xFE006000).level, "GO")
        self.assertEqual(p.classify(0xBF800000).level, "GO")

    def test_holes_sram_tail_bulk_and_read_are_forbidden(self):
        self.assertEqual(p.classify(0xC0000000).level, "FORBIDDEN")      # undecoded
        self.assertEqual(p.classify(0xFE800000).level, "FORBIDDEN")      # beyond 1 MiB SRAM
        self.assertEqual(p.classify(0xF2915000, size=0x2000).level, "FORBIDDEN")
        self.assertEqual(p.classify(0xF2915004).level, "FORBIDDEN")      # unaligned
        self.assertEqual(p.classify(0xF2915000, method="read").level, "FORBIDDEN")

    def test_catching_reader_unlocks_abort_pages_but_not_dram(self):
        self.assertEqual(p.classify(0x000F8000, catching=True).level, "GO")
        self.assertEqual(p.classify(0x00000000, catching=True).level, "GO")
        self.assertEqual(p.classify(0xC0000000, catching=True).level, "GO")
        self.assertEqual(p.classify(0x10000000, catching=True).level, "FORBIDDEN")
        self.assertEqual(p.classify(0xF2915000, method="read", catching=True).level, "FORBIDDEN")
        self.assertIn("caught", p.classify(0x000F8000).reason)

    def test_oril_ram_needs_catching_reader_and_go(self):
        for pa in (0x035C7000, 0x04505000, 0x048C5000):
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, catching=True).level, "GO", hex(pa))
        for pa in (0x035C5000, 0x048C6000):                      # just outside the image
            self.assertEqual(p.classify(pa, catching=True).level, "FORBIDDEN", hex(pa))
        self.assertEqual(p.classify(0x035C7000, method="read", catching=True).level, "FORBIDDEN")
        self.assertEqual(p.classify(0x035C7000, size=0x2000, catching=True).level, "FORBIDDEN")

    def test_verified_oril_pages_are_allowed_only_with_catching(self):
        self.assertGreaterEqual(len(p.VERIFIED_ORIL_PAGES), 22)
        for pa in p.VERIFIED_ORIL_PAGES:
            self.assertEqual(pa % p.PAGE, 0, hex(pa))
            self.assertTrue(p._inside(pa, p.PAGE, p.ORIL_RAM), hex(pa))
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, catching=True).level, "ALLOWED", hex(pa))
            self.assertEqual(p.classify(pa, method="read", catching=True).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, size=0x2000, catching=True).level, "FORBIDDEN", hex(pa))

        pages = [0x035C6000, 0x04378000, 0x048C5000]
        res_catching = {pa: ok for pa, _, ok in p.check_pages(pages, catching=True)}
        self.assertTrue(res_catching[0x035C6000])
        self.assertTrue(res_catching[0x04378000])
        self.assertFalse(res_catching[0x048C5000])

        res_uncaught = {pa: ok for pa, _, ok in p.check_pages(pages, catching=False)}
        self.assertFalse(any(res_uncaught.values()))

    def test_wbimem_ram_and_verified_wbimem_pages(self):
        for pa in (0x03085000, 0x03584000):
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, catching=True).level, "GO", hex(pa))
        for pa in (0x03084000, 0x03585000):                      # just outside wbimem
            self.assertEqual(p.classify(pa, catching=True).level, "FORBIDDEN", hex(pa))

        self.assertGreaterEqual(len(p.VERIFIED_WBIMEM_PAGES), 2)
        for pa in p.VERIFIED_WBIMEM_PAGES:
            self.assertEqual(pa % p.PAGE, 0, hex(pa))
            self.assertTrue(p._inside(pa, p.PAGE, p.WBIMEM_RAM), hex(pa))
            self.assertEqual(p.classify(pa).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, catching=True).level, "ALLOWED", hex(pa))
            self.assertEqual(p.classify(pa, method="read", catching=True).level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, size=0x2000, catching=True).level, "FORBIDDEN", hex(pa))

    def test_go_list_only_unlocks_go_pages(self):
        res = dict((pa, ok) for pa, _, ok in p.check_pages([0xFE006000, 0x000F8000], go={0xFE006000, 0x000F8000}))
        self.assertTrue(res[0xFE006000])
        self.assertFalse(res[0x000F8000])

    def test_body_mem_profiles_ilce7c_203_and_siblings(self):
        # Verified ILCE-7C FW 2.03 pages are ALLOWED only with catching=True.
        for pa in (0x035C6000, 0x0447A000, 0x0447C000, 0x04494000, 0x04495000, 0x044B6000, 0x04651000):
            self.assertEqual(p.classify(pa, catching=False, target="ilce_7c_203").level, "FORBIDDEN", hex(pa))
            self.assertEqual(p.classify(pa, catching=True, target="ilce_7c_203").level, "ALLOWED", hex(pa))
        # Unverified A7C ORIL pages stay GO.
        for pa in (0x044B3000, 0x044E2000):
            self.assertEqual(p.classify(pa, catching=True, target="ilce_7c_203").level, "GO", hex(pa))
        # Ydet (0x0445C27C), VPH ch51, and Movie OSD fe_xram stay FORBIDDEN on A7C even with catching=True.
        for pa in (0x0445C000, 0x16B2C000, 0xFE33A000):
            self.assertEqual(p.classify(pa, catching=True, target="ilce_7c_203").level, "FORBIDDEN", hex(pa))
        # Sibling profiles stay fail-closed (header only).
        for target in ("ilce_7m3_404", "ilce_7rm4a_113", "zve10_203"):
            self.assertEqual(p.classify(0x035C6000, catching=True, target=target).level, "ALLOWED", target)
            self.assertEqual(p.classify(0x044B6000, catching=True, target=target).level, "GO", target)
        with self.assertRaises(ValueError):
            p.classify(0x035C6000, catching=True, target="unknown_body")


if __name__ == "__main__":
    unittest.main()
