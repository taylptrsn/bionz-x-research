"""Unit, fail-closed negative, and live unmodified binary replay tests for the
6 remaining unique active codebooks of ``sa_aaclcenc.bin`` (Wave-2b / E3600020).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import unittest

from tools.research import zima_aaclcenc_replays as za
from tools.research import zima_codec_pe as zcp
from tools.research import zima_codec_pe_wave2 as zw2
from tools.research.zima_dsp_isa import PeVliwBundle, ZimaFault

REPO_ROOT = Path(__file__).resolve().parents[1]
SABIN_DIR = zcp.discover_canonical_sabin_dir(REPO_ROOT)
HAS_CANONICAL_SABIN = SABIN_DIR is not None and (SABIN_DIR / "sa_aaclcenc.bin").is_file()

PINNED_AACLCENC_RECEIPT_SIZE = 8387
PINNED_AACLCENC_RECEIPT_SHA256 = (
    "617292c9f224223286304d05492324998ba1ccd8f26fb87f3bc18b24ccce474b"
)


class TestZimaAacLcEncWave2bIsolation(unittest.TestCase):
    def test_wave2b_o_keys_strictly_disjoint(self) -> None:
        self.assertEqual(za.AACLCENC_WAVE2B_O_KEYS & zcp.ALL_CODEC_E9897_O_KEYS, frozenset())
        self.assertEqual(za.AACLCENC_WAVE2B_O_KEYS & zw2.ALL_CODEC_WAVE2_O_KEYS, frozenset())
        self.assertEqual(len(za.AACLCENC_WAVE2B_ALU_O_KEYS), 3)
        self.assertEqual(len(za.AACLCENC_WAVE2B_LMEM_O_KEYS), 3)
        self.assertEqual(len(za.AACLCENC_WAVE2B_M0_O_PAIRS), 0)
        self.assertEqual(len(za.AACLCENC_WAVE2B_M1_O_PAIRS), 60)
        self.assertEqual(len(za.AACLCENC_WAVE2B_O_KEYS), 66)

    def test_promoted_encoder_deltas_classified_o(self) -> None:
        for lane, word13, expected_key in (
            (0, (0x0 << 9) | (0xF << 5) | 0x1F, ("ALU", 0, 0x0, "mov_sb1f")),
            (3, (0x0 << 9) | (0xF << 5) | 0x16, ("ALU", 3, 0x0, "mov_sb16")),
            (4, (0xA << 9) | (8 << 5) | 0x11, ("ALU", 4, 0xA, "sel_nt0")),
        ):
            op, key = za.classify_aaclcenc_alu_lane(lane, word13)
            self.assertIsNotNone(op)
            self.assertEqual(op.confidence, "O")
            self.assertEqual(key, expected_key)

        for lwr, lrd in ((0x20, 0x01), (0x08, 0x22), (0x08, 0x23)):
            op, key = za.classify_aaclcenc_lmem(lwr, lrd, 0)
            self.assertIsNotNone(op)
            self.assertEqual(op.confidence, "O")
            self.assertEqual(key, ("LMEM", lwr, lrd))

    def test_unproven_ops_stay_fail_closed(self) -> None:
        # Unreplayed dd51enc-only delayed write LMEM ops must remain non-[O]
        for lwr, lrd in ((0x28, 0x00), (0x28, 0x01)):
            op, key = za.classify_aaclcenc_lmem(lwr, lrd, 0)
            self.assertIsNotNone(op)
            self.assertNotEqual(op.confidence, "O")
            self.assertIsNone(key)

        # Unproven ALU op on L1 must remain non-[O]
        op, key = za.classify_aaclcenc_alu_lane(1, (0x6 << 9) | (0xF << 5) | 0x1F)
        self.assertIsNotNone(op)
        self.assertNotEqual(op.confidence, "O")
        self.assertIsNone(key)

        # Strict simulator must raise ZimaFault("unproven_pe_bundle") on unproven bundle
        bad_plane1 = (0xF << 60) | (0x28 << 51) | (0xF << 47) | (0xF << 40) | (0x01 << 34)
        bad_bundle = PeVliwBundle(
            index=0,
            plane0=0,
            plane1=bad_plane1,
            plane2=0,
            ctrl=0xB,
            xbar=(0xF,) * 15,
            shft_a=0,
            shft_b=0,
            shft_c=0,
            shft_d=0,
            shft_b34=0,
            m1=0x3FF,
            m0=0x3FF,
            alu_lanes=(0x1F7, 0x1F7, 0x1F7, 0x1F7, 0x1F7, 0x1F7),
        )
        stream = struct.pack("<I", 0x00000000)
        sim = za.ZimaAacLcEncSimulator(strict_bundle_check=True)
        mem_rd, mem_wr = zcp._make_memory_bus([(0, bytearray(0x100), True)])
        with self.assertRaises(ZimaFault) as ctx:
            sim.run(stream, 0, 0, [bad_bundle], mem_rd, mem_wr, max_cycles=10)
        self.assertEqual(ctx.exception.reason, "unproven_pe_bundle")


@unittest.skipUnless(HAS_CANONICAL_SABIN, "canonical ILCE-6400 2.00 sabin/ binaries not present")
class TestZimaAacLcEncWave2bLiveReplays(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert SABIN_DIR is not None
        cls.report = za.run_all_aaclcenc_replays(SABIN_DIR)

    def test_all_6_codebooks_100pct_and_zero_unexecuted_keys(self) -> None:
        r = self.report
        self.assertTrue(r["all_replays_passed"])
        self.assertEqual(r["evidence_id"], "E3600020")
        self.assertEqual(r["replay_count"], 6)
        self.assertEqual(r["declared_wave2b_O_keys_count"], 66)
        self.assertEqual(r["unexecuted_aaclcenc_O_keys"], [])

        expected_bundles = {
            "sa_aaclcenc_cb0_mdct_pretwiddle": 110,
            "sa_aaclcenc_cb1_sfb_dequant_and_huff_select": 105,
            "sa_aaclcenc_cb4_fft_butterfly": 93,
            "sa_aaclcenc_cb5_mdct_post_energy_tns": 94,
            "sa_aaclcenc_cb6_huff_quad_select_and_group": 108,
            "sa_aaclcenc_cb7_quant_floor_norm": 76,
        }
        for name, total in expected_bundles.items():
            rec = r["replays"][name]
            self.assertTrue(rec["pass"])
            self.assertEqual(rec["bundles_executed"], total)
            self.assertEqual(rec["bundles_total"], total)

    def test_both_aaclcenc_containers_strict_spec_ready_eligible(self) -> None:
        by_file = {row["file"]: row for row in self.report["per_container"]}
        for fn, expected_total in (
            ("sa_aaclcenc.bin", 675),
            ("sa_aaclcenc_aaclcdec.bin", 1040),
        ):
            row = by_file[fn]
            self.assertEqual(row["sub_images"], 1)
            self.assertEqual(row["bundles_total"], expected_total)
            self.assertEqual(row["bundles_wave2b_O"], expected_total)
            self.assertEqual(row["bundles_wave2b_I"], 0)
            self.assertEqual(row["bundles_wave2b_U"], 0)
            self.assertEqual(row["entry_reachable_scalar_cfg_non_O_outside_trampoline"], 0)
            self.assertTrue(row["strict_spec_ready_eligible"])

        # Cross-container reuse: 9/9 codebooks match byte-for-byte in both containers
        matches = self.report["cross_container_codebook_matches"]
        self.assertEqual(len(matches["sa_aaclcenc_aaclcdec.bin"]), 9)
        self.assertEqual(len(matches["sa_integenc.bin"]), 9)

    def test_deterministic_lf_receipt_matches_pinned_sha256(self) -> None:
        raw = (json.dumps(self.report, indent=2, sort_keys=True) + "\n").encode("utf-8")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(len(raw), PINNED_AACLCENC_RECEIPT_SIZE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), PINNED_AACLCENC_RECEIPT_SHA256)
        receipt_path = REPO_ROOT / za.DEFAULT_RECEIPT_REL
        if receipt_path.is_file():
            self.assertEqual(receipt_path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
