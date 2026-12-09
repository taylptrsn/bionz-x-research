"""Offline structural, disjointness, and dead-edge tests for Linked Engine v15 (E7060)."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.research import avcam_leaf_specs as leaf_specs
from tools.research import avcam_linked_v15_specs as lv15

REPO_ROOT = Path(__file__).resolve().parents[1]
MAP_DIR = REPO_ROOT / "docs" / "avcam-map"
V15_UPGRADES = MAP_DIR / "linked-v15-upgrades-1.jsonl"
S9R_SHARD = MAP_DIR / "shards" / "S9R_residue.json"


class TestAvcamLinkedV15Ledger(unittest.TestCase):
    def test_v15_ledger_schema_sorted_and_strict(self) -> None:
        self.assertTrue(V15_UPGRADES.is_file())
        records = leaf_specs.read_ledger(V15_UPGRADES)
        self.assertEqual(len(records), 296)
        transitions = lv15.check_v15_ledger(records)
        self.assertEqual(transitions[("9R", "DECOMPILED", "SPEC_READY")], 296)

    def test_v15_disjoint_from_v12_v13_v14_upgrades(self) -> None:
        v15_vas = {r["va"] for r in leaf_specs.read_ledger(V15_UPGRADES)}
        for name in (
            "linked-v12-upgrades-1.jsonl",
            "linked-v13-upgrades-1.jsonl",
            "linked-v14-upgrades-1.jsonl",
        ):
            p = MAP_DIR / name
            if p.is_file():
                other_vas = {r["va"] for r in leaf_specs.read_ledger(p)}
                self.assertEqual(v15_vas & other_vas, set(), f"Overlap between v15 and {name}")

    def test_s9r_shard_accounting_and_evidence(self) -> None:
        shard = json.loads(S9R_SHARD.read_text(encoding="utf-8"))
        fn = shard["functions"]
        self.assertEqual(
            fn["unmapped"] + fn["located"] + fn["decompiled"] + fn["spec_ready"],
            fn["total"],
        )
        self.assertEqual(fn["total"], 56782)
        self.assertGreaterEqual(fn["spec_ready"], 43957)
        self.assertLessEqual(fn["decompiled"], 11878)
        self.assertTrue(
            (REPO_ROOT / "docs" / "evidence" / "7059-avcam-nsx-opd-cdiag-error-10bin-tags-closure.md").is_file()
        )
        self.assertTrue(
            (REPO_ROOT / "docs" / "evidence" / "7060-avcam-linked-scale-engine-v15-upgrades.md").is_file()
        )

    def test_eval_cmp_branch_truth_table(self) -> None:
        self.assertTrue(lv15._eval_cmp_branch("beq", 1, 1))
        self.assertFalse(lv15._eval_cmp_branch("bne", 1, 1))
        self.assertTrue(lv15._eval_cmp_branch("bhi", 2, 1))
        self.assertTrue(lv15._eval_cmp_branch("blt", 0xFFFFFFFF, 0))
        self.assertFalse(lv15._eval_cmp_branch("blo", 0xFFFFFFFF, 0))


if __name__ == "__main__":
    unittest.main()
