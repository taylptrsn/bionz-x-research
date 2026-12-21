"""Unit and live unmodified binary replay tests for ZIMA DD5.1/AC-3 Encoder Wave-2b (E3600020)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import unittest

from tools.research import zima_codec_pe as zcp
from tools.research import zima_codec_pe_wave2 as zw2
from tools.research import zima_dd51enc_replays as dd
from tools.research import zima_dsp_isa as zima

REPO_ROOT = Path(__file__).resolve().parents[1]
SABIN_DIR = zcp.discover_canonical_sabin_dir(REPO_ROOT)
HAS_CANONICAL_SABIN = SABIN_DIR is not None and (SABIN_DIR / "sa_dd51enc.bin").is_file()

PINNED_DD51ENC_RECEIPT_SIZE = 6241
PINNED_DD51ENC_RECEIPT_SHA256 = "7bf90864a0ae22e8d4d4425e52923b89244bffd7f404a504173c631cf2c10c7f"

EXPECTED_REPLAY_TOTALS: dict[str, tuple[int, int]] = {
    "sa_dd51enc_cb0_pcm_scale": (0, 50),
    "sa_dd51enc_cb2_mdct_stage12": (2, 81),
    "sa_dd51enc_cb3_mdct_short": (3, 53),
    "sa_dd51enc_cb4_twiddle_gather": (4, 30),
    "sa_dd51enc_cb5_norm_clamp_exp": (5, 54),
    "sa_dd51enc_cb6_bitalloc_bnd": (6, 76),
    "sa_dd51enc_cb7_coupling_env": (7, 99),
    "sa_dd51enc_cb8_fft_radix": (8, 127),
    "sa_dd51enc_cb9_bitstream_pack": (9, 31),
    "sa_dd51enc_cb10_mantissa_quant": (10, 68),
    "sa_dd51enc_cb11_twiddle_butterfly": (11, 49),
}


class TestZimaDd51EncIsolationAndFailClosed(unittest.TestCase):
    def test_o_keys_strictly_disjoint_from_e9897_and_wave2(self) -> None:
        self.assertEqual(dd.DD51ENC_WAVE2B_O_KEYS & zcp.ALL_CODEC_E9897_O_KEYS, frozenset())
        self.assertEqual(dd.DD51ENC_WAVE2B_O_KEYS & zw2.ALL_CODEC_WAVE2_O_KEYS, frozenset())
        self.assertEqual(len(dd.DD51ENC_WAVE2B_ALU_O_KEYS), 2)
        self.assertEqual(len(dd.DD51ENC_WAVE2B_LMEM_O_KEYS), 3)
        self.assertEqual(len(dd.DD51ENC_WAVE2B_M0_O_PAIRS), 20)
        self.assertEqual(len(dd.DD51ENC_WAVE2B_M1_O_PAIRS), 57)
        self.assertEqual(len(dd.DD51ENC_WAVE2B_O_KEYS), 82)

    def test_unreplayed_aac_only_deltas_stay_fail_closed(self) -> None:
        # L0:mov_sb1f and LMEM (0x08, 0x22)/(0x08, 0x23) belong to aaclcenc, NOT dd51enc
        op, key = dd.classify_dd51enc_alu_lane(0, (0x0 << 9) | (0xF << 5) | 0x1F)
        self.assertIsNotNone(op)
        self.assertNotEqual(op.confidence, "O")
        self.assertIsNone(key)

        for lwr, lrd in ((0x08, 0x22), (0x08, 0x23)):
            op, key = dd.classify_dd51enc_lmem(lwr, lrd, 0)
            self.assertIsNotNone(op)
            self.assertNotEqual(op.confidence, "O")
            self.assertIsNone(key)

    def test_proven_wave2b_deltas_classify_o(self) -> None:
        op, key = dd.classify_dd51enc_alu_lane(3, (0x0 << 9) | (0xF << 5) | 0x16)
        self.assertIsNotNone(op)
        self.assertEqual(op.confidence, "O")
        self.assertEqual(key, ("ALU", 3, 0x0, "mov_sb16"))

        op, key = dd.classify_dd51enc_alu_lane(4, (0xA << 9) | (4 << 5) | 0x17)
        self.assertIsNotNone(op)
        self.assertEqual(op.confidence, "O")
        self.assertEqual(op.mnemonic, "sel_nt0")
        self.assertEqual(key, ("ALU", 4, 0xA, "sel_nt0"))

        for lm_op, lrd in ((0x20, 0x01), (0x28, 0x00), (0x28, 0x01)):
            op, key = dd.classify_dd51enc_lmem(lm_op, lrd, 0)
            self.assertIsNotNone(op)
            self.assertEqual(op.confidence, "O")
            self.assertEqual(key, ("LMEM", lm_op, lrd))

    def test_strict_bundle_check_rejects_unproven_bundle(self) -> None:
        # Synthetic bundle with unknown ALU op in L0 (sb=0x1f) must fault under strict_bundle_check=True
        raw_stream = struct.pack("<I", 0)
        from types import SimpleNamespace
        b_bad = SimpleNamespace(
            index=0,
            plane0=0,
            plane1=0,
            plane2=0,
            ctrl=0xB,
            alu_lanes=((0x0 << 9) | (0xF << 5) | 0x1F, zima.PE_LANE_NOP, zima.PE_LANE_NOP, zima.PE_LANE_NOP, zima.PE_LANE_NOP, zima.PE_LANE_NOP),
            m0=zima.PE_M_NOP,
            m0_mode=0xF,
            m0_wsrc=0,
            m1=zima.PE_M_NOP,
            m1_mode=0xF,
            m1_wsrc=0,
            lmem_wr=zima.PE_LMEM_WR_NOP,
            lmem_rd=zima.PE_LMEM_RD_NOP,
            lmem_wsrc=0,
            xbar=0,
            xbar16=(zima.PE_XBAR_NOP,) * 16,
            is_slot0_return=False,
            is_slot1_nop=False,
        )
        rd, wr = zcp._make_memory_bus([(0x0, bytearray(0x100), True)])
        sim = dd.ZimaDd51EncSimulator(strict_bundle_check=True)
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim.run(raw_stream, 0x1000, 0x1000, [b_bad], rd, wr)
        self.assertEqual(ctx.exception.reason, "unproven_pe_bundle")


@unittest.skipUnless(HAS_CANONICAL_SABIN, "canonical ILCE-6400 2.00 sabin/ binaries not present")
class TestZimaDd51EncLiveReplays(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert SABIN_DIR is not None
        cls.report = dd.run_all_dd51enc_replays(SABIN_DIR)

    def test_all_11_codebooks_replayed_at_100pct(self) -> None:
        r = self.report
        self.assertTrue(r["all_replays_passed"])
        self.assertEqual(r["evidence_id"], "E3600020")
        self.assertEqual(r["parent_evidence_id"], "E3600018")
        self.assertEqual(r["replay_count"], 11)
        self.assertEqual(r["declared_dd51enc_O_keys_count"], 82)
        self.assertEqual(r["live_executed_dd51enc_O_keys_count"], 82)
        self.assertEqual(r["unexecuted_dd51enc_O_keys"], [])
        self.assertEqual(r["strict_bar_ready_containers"], ["sa_dd51enc.bin", "sa_ac3enc_ac3dec.bin"])

        for name, (cb_idx, total_bnds) in EXPECTED_REPLAY_TOTALS.items():
            rec = r["replays"][name]
            self.assertTrue(rec["pass"], name)
            self.assertTrue(rec["bit_exact"], name)
            self.assertEqual(rec["cb_index"], cb_idx, name)
            self.assertEqual(rec["bundles_executed"], total_bnds, name)
            self.assertEqual(rec["bundles_total"], total_bnds, name)

    def test_100pct_O_bundles_on_dd51enc_and_ac3enc_ac3dec(self) -> None:
        by_file = {row["file"]: row for row in self.report["per_container"]}
        for fn, exp_total in (("sa_dd51enc.bin", 733), ("sa_ac3enc_ac3dec.bin", 1305)):
            row = by_file[fn]
            self.assertEqual(row["sub_images"], 1, fn)
            self.assertEqual(row["entry_reachable_scalar_cfg_non_O_outside_trampoline"], 0, fn)
            self.assertEqual(row["bundles_total"], exp_total, fn)
            self.assertEqual(row["bundles_O"], exp_total, fn)
            self.assertEqual(row["bundles_I"], 0, fn)
            self.assertEqual(row["bundles_U"], 0, fn)
            self.assertTrue(row["strict_bar_100pct_O"], fn)

    def test_deterministic_lf_receipt_matches_pinned_sha256(self) -> None:
        raw = (json.dumps(self.report, indent=2, sort_keys=True) + "\n").encode("utf-8")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(len(raw), PINNED_DD51ENC_RECEIPT_SIZE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), PINNED_DD51ENC_RECEIPT_SHA256)
        receipt_path = REPO_ROOT / dd.DEFAULT_RECEIPT_REL
        if receipt_path.is_file():
            self.assertEqual(receipt_path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
