"""Domain, window and model-status tests for the CP static census."""
from __future__ import annotations

from pathlib import Path
import struct
import unittest

from tools.research import cpmap_domains as d

from project_paths import emulator_dir, emulators_location

ROOT = Path(__file__).resolve().parents[1]
CP_SOURCE = emulator_dir("qemu-a6700") / "hw" / "arm" / "sony-a6700-cp.c"


class DomainTests(unittest.TestCase):
    def test_known_pages_land_in_their_domains(self):
        cases = {
            0xF42A0000: "VPH", 0xF42A6000: "VPH", 0xF5540000: "VPH", 0xF4C06000: "VPH",
            0xF55A0000: "JPG", 0xF55E1000: "JPG", 0xF300B000: "JPG",
            0xF5500000: "GPE", 0xF5510000: "GPE",
            0xF5410000: "PIPE", 0xF5412000: "PIPE",
            0xF4009000: "ISP", 0xF4709000: "ISP", 0xF3480000: "ISP", 0xF5800000: "ISP",
            0xF1388000: "SCU", 0xF5400000: "SCU", 0xF13A1000: "SCU",
            0xF1042000: "TMR", 0xF1052000: "TMR",
            0xF6780000: "LINK", 0xF11C0000: "LINK", 0xF6400000: "LINK",
            0xF3411000: "AIF", 0xF40A0000: "AIF", 0xF1056000: "AIF",
            0xF4808000: "STOR", 0xF48A2000: "STOR", 0xF1054000: "STOR", 0xD4000000: "STOR",
            0xF1012000: "PERI", 0xF1040000: "PERI",
            0xFE049000: "LDR", 0xFFFFF000: "LDR",
            0xF9000000: "RES", 0xF5300000: "RES",
        }
        for page, dom in cases.items():
            self.assertEqual(d.domain_of_page(page), dom, hex(page))

    def test_declared_windows(self):
        self.assertTrue(d.in_device_window(0xF42A0038))
        self.assertTrue(d.in_device_window(0xD4000000))
        self.assertTrue(d.in_device_window(0x00107F00))
        self.assertFalse(d.in_device_window(0x00108000))
        self.assertFalse(d.in_device_window(0xEFFFFFFF))

    def test_every_named_range_has_a_declared_domain_and_is_well_formed(self):
        for r in d.NAMED_RANGES:
            self.assertIn(r.domain, d.DOMAIN_IDS)
            self.assertLess(r.start, r.end)
        self.assertEqual(len(set(d.DOMAIN_IDS)), len(d.DOMAINS))
        self.assertEqual(len({x.filename for x in d.DOMAINS}), len(d.DOMAINS))

    def test_contract_ids_unique_and_domains_valid(self):
        ids = [c[0] for c in d.CONTRACTS]
        self.assertEqual(len(ids), len(set(ids)))
        for _, dom, desc in d.CONTRACTS:
            self.assertIn(dom, d.DOMAIN_IDS)
            self.assertTrue(desc)

    def test_model_status(self):
        self.assertEqual(d.model_of_page(0xF55A0000)[0], "opt-in")
        self.assertEqual(d.model_of_page(0xF5500000)[0], "opt-in")
        self.assertEqual(d.model_of_page(0xF5410000)[0], "mapped")
        self.assertEqual(d.model_of_page(0xF5412000)[0], "unmapped")
        self.assertEqual(d.model_of_page(0xF42A0000)[0], "unmapped")
        self.assertEqual(d.model_of_page(0xF1388000)[0], "partial")
        self.assertEqual(d.model_of_page(0xF35A1000)[0], "unmapped")

    def test_seed_pages(self):
        self.assertEqual(d.seed_page_state(0xF55A0000)[0], "CONTRACT")
        self.assertEqual(d.seed_page_state(0xF55A2000)[0], "CONTRACT")
        self.assertIsNone(d.seed_page_state(0xF55A3000))
        self.assertEqual(d.seed_page_state(0xF42A0000)[0], "DECODED")
        self.assertIsNone(d.seed_page_state(0xF1388000))

    @unittest.skipIf(emulators_location()[1] == "in-tree" or not CP_SOURCE.exists(),
                     "needs a checkout of AlphaPrism-dev/emulators")
    def test_declared_model_table_covers_every_literal_cp_create_regs_window(self):
        wins = d.parse_cp_create_regs(CP_SOURCE)
        self.assertGreater(len(wins), 10)
        for name, addr, size in wins:
            status, _ = d.model_of_page(addr)
            self.assertNotEqual(status, "unmapped", f"{name} {addr:#x} missing from MODEL_WINDOWS")
            if size and size > 0x1000:
                last = addr + size - 0x1000
                self.assertNotEqual(d.model_of_page(last)[0], "unmapped", f"{name} end {last:#x}")


BASE = 0x108000


def synthetic_image() -> bytearray:
    """A zero image carrying exactly the tables and bytes the declared entries read."""
    data = bytearray(17_892_024)

    def w(va: int, *words: int) -> None:
        struct.pack_into(f"<{len(words)}I", data, va - BASE, *words)

    w(0x00522234, *[0xF55A0000 + n * 0x10000 for n in range(5)])
    for i, port in {0xBE: 0xF5540200, 0xD1: 0xF55A1200, 0xDD: 0xF4C06200, 0xE9: 0xF42A1280, 0xEE: 0xF42A4200}.items():
        w(0x010E3920 + 12 * i, port)
    w(0x011A1874, *[0xF5541004 + n * 0x10000 for n in range(3)], *[0xF554107C + n * 0x10000 for n in range(3)],
      *[0xF5541080 + n * 0x10000 for n in range(3)], *[0xF55410B8 + n * 0x10000 for n in range(3)],
      *[0xF5541100 + n * 0x10000 for n in range(3)], *[0xF5541118 + n * 0x10000 for n in range(3)])
    w(0x010E7AD8, *[0xF42A2000, 0xF42A8000, 0xF42A3000, 0xF42A9000, 0xF42AC000, 0xF42AD000, 0xF42AA000,
                    0xF42AB000, 0xF4C30000, 0xF4C31000, 0xF4C32000, 0xF4C33000, 0xF4C48000, 0xF4C49000])
    seq = bytes.fromhex("0728" "06d2" "49f20001" "cff20041" "01eb0050" "7047")
    data[0x00B5BE3A - BASE:0x00B5BE3A - BASE + len(seq)] = seq
    return data


class TableIndirectTests(unittest.TestCase):
    def pages(self, data) -> dict[int, d.DeclaredPage]:
        return {p.page: p for p in d.resolve_table_indirect(bytes(data), BASE)}

    def test_every_entry_is_declared_with_rule_evidence_and_status(self):
        ids = [e.id for e in d.TABLE_INDIRECT]
        self.assertEqual(len(ids), len(set(ids)))
        for e in d.TABLE_INDIRECT:
            self.assertTrue(e.rule and e.evidence, e.id)
            self.assertIn(e.status, (d.STATUS_IMAGE, d.STATUS_CITED, d.STATUS_INFERRED))
            self.assertLess(e.window[0], e.window[1])
            if e.kind == d.KIND_TABLE:
                self.assertGreater(e.count, 0)
                self.assertEqual(e.status, d.STATUS_IMAGE)

    def test_synthetic_image_resolves_the_declared_pages(self):
        pages = self.pages(synthetic_image())
        self.assertEqual(set(pages) & {0xF55A0000, 0xF55A1000, 0xF55A2000, 0xF55E2000}, {0xF55A0000, 0xF55A1000, 0xF55A2000, 0xF55E2000})
        self.assertEqual(pages[0xF55A1000].entries, ("aic-port-table-display", "jpeg-unit-table"))
        self.assertEqual(pages[0xF5541000].entries, ("vfxmix-pointer-tables", "vfxmix-unit-formula"))
        self.assertEqual(pages[0xF5561000].entries, ("vfxmix-pointer-tables", "vfxmix-unit-formula"))
        self.assertEqual(pages[0xF5500000].entries, ("gpe-base-table",))
        self.assertEqual(pages[0xF5510000].statuses, (d.STATUS_CITED,))
        self.assertEqual([p for p in pages if 0xF4000000 <= p < 0xF4800000 and p & 0xFFFFF == 0x09000],
                         [0xF4009000 + i * 0x100000 for i in range(7)])
        self.assertEqual(pages[0xF4609000].statuses, (d.STATUS_INFERRED,))
        self.assertIn(0xF42A4000, pages)
        self.assertEqual(pages[0xF42AB000].entries, ("dcd-unit-table",))
        self.assertEqual(pages[0xF4C06000].entries, ("aic-port-table-display",))

    def test_resolution_is_sorted_and_deterministic(self):
        a = d.resolve_table_indirect(bytes(synthetic_image()), BASE)
        b = d.resolve_table_indirect(bytes(synthetic_image()), BASE)
        self.assertEqual(a, b)
        self.assertEqual([p.page for p in a], sorted(p.page for p in a))

    def test_a_table_word_outside_its_window_fails_closed(self):
        data = synthetic_image()
        struct.pack_into("<I", data, 0x00522234 - BASE + 8, 0xF6000000)
        with self.assertRaises(d.TableIndirectError):
            d.resolve_table_indirect(bytes(data), BASE)

    def test_changed_verified_instruction_bytes_fail_closed(self):
        data = synthetic_image()
        data[0x00B5BE3A - BASE] ^= 0xFF
        with self.assertRaises(d.TableIndirectError):
            d.resolve_table_indirect(bytes(data), BASE)

    def test_zero_slots_are_skipped_only_where_declared(self):
        data = synthetic_image()
        # the DCD table has no skip_zero: a zero word is outside the window and fails closed
        struct.pack_into("<I", data, 0x010E7AD8 - BASE, 0)
        with self.assertRaises(d.TableIndirectError):
            d.resolve_table_indirect(bytes(data), BASE)

    def test_declared_pages_belong_to_known_domains(self):
        for p in self.pages(synthetic_image()):
            self.assertNotEqual(d.domain_of_page(p), d.RESIDUE_DOMAIN, hex(p))



if __name__ == "__main__":
    unittest.main()
