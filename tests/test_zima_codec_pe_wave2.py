"""Unit and live unmodified binary replay tests for ZIMA Codec PE Wave-2 (E3600018)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import unittest

from tools.research import zima_codec_pe as zcp
from tools.research import zima_codec_pe_wave2 as zw2

REPO_ROOT = Path(__file__).resolve().parents[1]
SABIN_DIR = zcp.discover_canonical_sabin_dir(REPO_ROOT)
HAS_CANONICAL_SABIN = SABIN_DIR is not None and (SABIN_DIR / "sa_aaclcenc.bin").is_file()

PINNED_WAVE2_RECEIPT_SIZE = 8234
PINNED_WAVE2_RECEIPT_SHA256 = "0db3539b792d38202f532de9172283754a5fa7d98fa25a79372e3dfb89ece221"


class TestZimaCodecPeWave2Isolation(unittest.TestCase):
    def test_wave2_o_keys_disjoint_from_e9897(self) -> None:
        self.assertEqual(zw2.ALL_CODEC_WAVE2_O_KEYS & zcp.ALL_CODEC_E9897_O_KEYS, frozenset())
        self.assertEqual(len(zw2.WAVE2_M1_O_PAIRS), 10)
        self.assertEqual(len(zw2.ALL_CODEC_WAVE2_O_KEYS), 10)
        self.assertEqual(len(zw2.WAVE2_ALU_O_KEYS), 0)
        self.assertEqual(len(zw2.WAVE2_LMEM_O_KEYS), 0)

    def test_unreplayed_wave2_deltas_stay_fail_closed(self) -> None:
        # Unreplayed L0:mov sb=0x1f, L3:mov sb=0x16, L4:opA must remain non-[O]
        for lane, word13 in (
            (0, (0x0 << 9) | (0xF << 5) | 0x1F),
            (3, (0x0 << 9) | (0xF << 5) | 0x16),
            (4, (0xA << 9) | (8 << 5) | 0x11),
        ):
            op, key = zw2.classify_wave2_alu_lane(lane, word13)
            self.assertIsNotNone(op)
            self.assertNotEqual(op.confidence, "O")
            self.assertIsNone(key)

        # Unreplayed delayed LMEM writes / rd=0x23 must remain non-[O]
        for lwr, lrd in ((0x08, 0x22), (0x08, 0x23), (0x20, 0x01), (0x28, 0x00), (0x28, 0x01)):
            op, key = zw2.classify_wave2_lmem(lwr, lrd, 0)
            self.assertIsNotNone(op)
            self.assertNotEqual(op.confidence, "O")
            self.assertIsNone(key)

        # Proven Wave-2 M1 pairs (from cb[3]/cb[15] live replays) must be [O]
        for m1, mode in zw2.WAVE2_M1_O_PAIRS:
            op, key = zw2.classify_wave2_m1(m1, mode)
            self.assertIsNotNone(op)
            self.assertEqual(op.confidence, "O")
            self.assertEqual(key, ("M1", m1, mode))


@unittest.skipUnless(HAS_CANONICAL_SABIN, "canonical ILCE-6400 2.00 sabin/ binaries not present")
class TestZimaCodecPeWave2LiveReplays(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert SABIN_DIR is not None
        cls.report = zw2.run_all_codec_pe_wave2_replays(SABIN_DIR)

    def test_wave2_live_replays_and_strict_bar_audit(self) -> None:
        r = self.report
        self.assertTrue(r["all_replays_passed"])
        self.assertEqual(r["evidence_id"], "E3600018")
        self.assertEqual(r["parent_evidence_id"], "E3600014")
        self.assertEqual(r["codec_wave2_containers_audited"], 10)
        self.assertEqual(r["replay_count"], 3)
        self.assertEqual(r["promoted_spec_ready_count"], 0)
        self.assertEqual(r["retained_decompiled_count"], 10)
        self.assertEqual(r["declared_wave2_O_keys_count"], 10)
        self.assertEqual(r["live_executed_wave2_O_keys_count"], 10)
        self.assertEqual(r["unexecuted_wave2_O_keys"], [])
        self.assertEqual(tuple(r["out_of_scope_jpeg_untouched"]), zw2.OUT_OF_SCOPE_JPEG)

        for key in (
            "sa_aaclcenc_cb3_fwd_quant",
            "sa_aaclcenc_aaclcdec_cb3_fwd_quant",
            "sa_integenc_cb15_fwd_quant",
        ):
            rec = r["replays"][key]
            self.assertTrue(rec["pass"])
            self.assertTrue(rec["bit_exact"])
            self.assertEqual(rec["bundles_executed"], 49)
            self.assertEqual(rec["bundles_total"], 49)

        for row in r["per_container"]:
            self.assertEqual(row["entry_reachable_scalar_cfg_non_O_outside_trampoline"], 0)
            self.assertEqual(row["status_after_wave2"], "DECOMPILED")

    def test_deterministic_lf_receipt_matches_pinned_sha256(self) -> None:
        raw = (json.dumps(self.report, indent=2, sort_keys=True) + "\n").encode("utf-8")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(len(raw), PINNED_WAVE2_RECEIPT_SIZE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), PINNED_WAVE2_RECEIPT_SHA256)
        receipt_path = REPO_ROOT / zw2.DEFAULT_RECEIPT_REL
        if receipt_path.is_file():
            self.assertEqual(receipt_path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
