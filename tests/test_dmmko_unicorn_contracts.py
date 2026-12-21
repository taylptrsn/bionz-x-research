"""Offline ledger integrity tests and firmware-gated Unicorn replays for dmm.ko (E1600003-E1600009)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.research import dmmko_dashboard as dashboard
from tools.research import dmmko_unicorn as du

ROOT = Path(__file__).resolve().parents[1]
MAP_DIR = ROOT / "docs" / "dmmko-map"


class DmmKoReplayLedgerTests(unittest.TestCase):
    """CI-safe stdlib-only checks requiring no firmware or unicorn."""

    def test_pinned_index_parts_and_size(self) -> None:
        index_doc, rows = du.read_ledger(MAP_DIR)
        self.assertEqual(index_doc["image_sha256"], du.PINNED_KO_SHA256)
        self.assertEqual(len(rows), 431)
        for part in index_doc["parts"]:
            size = (MAP_DIR / part["file"]).stat().st_size
            self.assertLess(size, 1_500_000)

    def test_shards_agree_with_ledger_and_exceed_90_pct(self) -> None:
        res = du.verify_shards_agree(MAP_DIR)
        self.assertEqual(res["checked_items"], 431)
        self.assertEqual(res["ledger_rows"], 431)
        summary = dashboard.compute_summary(MAP_DIR)
        self.assertGreaterEqual(summary["overall_pct"], 90.0)

    def test_crlf_checkout_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_map = Path(td)
            shutil.copy(MAP_DIR / du.INDEX_NAME, tmp_map / du.INDEX_NAME)
            index_doc = json.loads((tmp_map / du.INDEX_NAME).read_text(encoding="utf-8"))
            for part in index_doc["parts"]:
                src = MAP_DIR / part["file"]
                (tmp_map / part["file"]).write_bytes(src.read_bytes().replace(b"\n", b"\r\n"))
            _idx, rows = du.read_ledger(tmp_map)
            self.assertEqual(len(rows), index_doc["rows"])

    def test_tampered_part_or_index_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_map = Path(td)
            shutil.copy(MAP_DIR / du.INDEX_NAME, tmp_map / du.INDEX_NAME)
            index_doc = json.loads((tmp_map / du.INDEX_NAME).read_text(encoding="utf-8"))
            for part in index_doc["parts"]:
                shutil.copy(MAP_DIR / part["file"], tmp_map / part["file"])
            p1 = tmp_map / index_doc["parts"][0]["file"]
            p1.write_bytes(p1.read_bytes() + b"\n")
            with self.assertRaises(SystemExit):
                du.read_ledger(tmp_map)
            (tmp_map / du.INDEX_NAME).write_text(
                json.dumps({**index_doc, "rows": 0}) + "\n", encoding="utf-8"
            )
            with self.assertRaises(SystemExit):
                du.read_ledger(tmp_map)


@unittest.skipUnless(
    du.DEFAULT_KO.exists()
    and du.DEFAULT_CONFIG.exists()
    and importlib.util.find_spec("unicorn") is not None
    and importlib.util.find_spec("elftools") is not None,
    "dmm.ko/DmmConfig.bin not staged or unicorn/elftools unavailable",
)
class LiveDmmKoUnicornTests(unittest.TestCase):
    """Representative original-code ARMv7 Unicorn replays across K1A-K2D."""

    def test_k1a_crc32_and_tables(self) -> None:
        h = du.DmmKoHarness(map_noncache=True)
        buf = h.malloc(16)
        h.write_bytes(buf, b"123456789")
        r_crc = h.call("crc32", (buf, 9))
        self.assertEqual(r_crc["status"], "ok")
        self.assertEqual(r_crc["return_value"], 0x340BC6D9)
        self.assertEqual((~r_crc["return_value"]) & 0xFFFFFFFF, 0xCBF43926)

        h.write_bss_u32(0x14, du.CONFIG_BASE)
        self.assertEqual(h.call("dmm_ext_tbl_Init")["return_value"], 0)
        self.assertEqual(h.call("dmm_unit_tbl_Init")["return_value"], 0)
        self.assertEqual(h.call("dmm_ext_tbl_GetBootExtentCnt")["return_value"], 3)

    def test_k1b_phys_to_noncache_and_cache(self) -> None:
        h = du.DmmKoHarness(map_noncache=True)
        pa = 0x09916000
        self.assertEqual(h.call_addr(h._alloc_stub_code("arch_phys_to_noncache"), (pa,))["return_value"], 0x29916000)
        self.assertEqual(h.call_addr(h._alloc_stub_code("arch_phys_to_cache"), (pa,))["return_value"], 0x49916000)

    def test_k2d_procfs_create_and_write_limit(self) -> None:
        h = du.DmmKoHarness(map_noncache=True)
        r_mk = h.call("dmm_udm_procfs_CreateProcfs")
        self.assertEqual(r_mk["status"], "ok")
        self.assertEqual(r_mk["return_value"], 0)
        self.assertEqual(len(h.proc_entries), 11)
        buf = h.malloc(16)
        h.write_bytes(buf, b"42\n\x00")
        pw_s = h.malloc(32)
        h.write_u32(pw_s + 0x00, buf)
        h.write_u32(pw_s + 0x04, 3)
        r_wr = h.call("proc_write", (pw_s,))
        self.assertEqual(r_wr["status"], "ok")
        self.assertEqual(r_wr["return_value"], 3)


if __name__ == "__main__":
    unittest.main()
