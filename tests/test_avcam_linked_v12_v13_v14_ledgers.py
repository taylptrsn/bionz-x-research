"""Ledger integrity, disjointness, and shard accounting tests for v12/v13/v14 (E7055-E7058)."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.research import avcam_linked_v12_specs as lv12
from tools.research import avcam_linked_v13_specs as lv13
from tools.research import avcam_linked_v14_specs as lv14

ROOT = Path(__file__).resolve().parents[1]
MAP_DIR = ROOT / "docs" / "avcam-map"


class TestAvcamLinkedV12V13V14Ledgers(unittest.TestCase):
    def _read_jsonl(self, name: str) -> list[dict]:
        p = MAP_DIR / name
        self.assertTrue(p.is_file(), f"Missing tracked ledger {p}")
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_v12_ledgers_valid_and_disjoint(self) -> None:
        upg = self._read_jsonl("linked-v12-upgrades-1.jsonl")
        fns = self._read_jsonl("linked-v12-functions-1.jsonl")
        dec = self._read_jsonl("linked-v12-decompiled-1.jsonl")
        self.assertEqual(len(upg), 483)
        self.assertEqual(len(fns), 215)
        self.assertEqual(len(dec), 190)
        lv12.check_v12_ledger(upg)
        lv12.check_v12_ledger(fns)
        lv12.check_v12_ledger(dec)
        all_vas = [r["va"] for r in (*upg, *fns, *dec)]
        self.assertEqual(len(all_vas), len(set(all_vas)))

    def test_v13_ledgers_valid_and_disjoint_from_v12(self) -> None:
        v12_vas = {
            r["va"]
            for nm in ("linked-v12-upgrades-1.jsonl", "linked-v12-functions-1.jsonl", "linked-v12-decompiled-1.jsonl")
            for r in self._read_jsonl(nm)
        }
        v12_dec_vas = {r["va"] for r in self._read_jsonl("linked-v12-decompiled-1.jsonl")}
        v12_non_dec = v12_vas - v12_dec_vas

        upg = self._read_jsonl("linked-v13-upgrades-1.jsonl")
        fns = self._read_jsonl("linked-v13-functions-1.jsonl")
        dec = self._read_jsonl("linked-v13-decompiled-1.jsonl")
        self.assertEqual(len(upg), 249)
        self.assertEqual(len(fns), 49)
        self.assertEqual(len(dec), 72)
        lv13.check_v13_ledger(upg)
        lv13.check_v13_ledger(fns)
        lv13.check_v13_ledger(dec)
        v13_unm = {r["va"] for r in (*fns, *dec)}
        v13_upg = {r["va"] for r in upg}
        self.assertEqual(v13_unm & v12_vas, set())
        self.assertEqual(v13_upg & v12_non_dec, set())
        self.assertEqual(v13_unm & v13_upg, set())

    def test_v14_upgrades_and_litpool_located_ledgers(self) -> None:
        upg = self._read_jsonl("linked-v14-upgrades-1.jsonl")
        lit = self._read_jsonl("linked-v14-litpool-located-1.jsonl")
        self.assertEqual(len(upg), 4)
        self.assertEqual(len(lit), 392)
        lv14.check_v14_ledger(upg)
        prev = -1
        for r in lit:
            va = int(r["va"], 16)
            self.assertGreater(va, prev)
            prev = va
            self.assertEqual(r["shard"], "9R")
            self.assertEqual(r["from_state"], "UNMAPPED")
            self.assertEqual(r["state"], "LOCATED")
            self.assertEqual(r["section"], ".text.litpool")
            self.assertGreaterEqual(len(r["ldr_sites"]), 1)
            self.assertEqual(len(r["body_sha256"]), 64)

    def test_shard_accounting_and_evidence_files(self) -> None:
        s9r = json.loads((MAP_DIR / "shards" / "S9R_residue.json").read_text(encoding="utf-8"))
        fn = s9r["functions"]
        self.assertEqual(fn["unmapped"] + fn["located"] + fn["decompiled"] + fn["spec_ready"], fn["total"])
        self.assertLessEqual(fn["unmapped"], 171)
        self.assertLessEqual(fn["located"], 776)
        self.assertLessEqual(fn["decompiled"], 12174)
        self.assertGreaterEqual(fn["spec_ready"], 43661)
        for ev in (
            "7055-avcam-linked-scale-engine-v12-full-image.md",
            "7056-avcam-s2a-7bin-tags-closure.md",
            "7057-avcam-linked-scale-engine-v13-unmapped-and-booted-upgrades.md",
            "7058-avcam-linked-v14-blx-vfp-and-litpool-audit.md",
        ):
            self.assertTrue((ROOT / "docs" / "evidence" / ev).is_file(), f"Missing {ev}")


if __name__ == "__main__":
    unittest.main()
