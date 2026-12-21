"""Unit and live unmodified binary replay tests for E9897 ZIMA Audio/Video-Codec PE ISA."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import unittest

from tools.research import zima_codec_pe as zcp
from tools.research import zima_dsp_isa as zima

REPO_ROOT = Path(__file__).resolve().parents[1]
SABIN_DIR = zcp.discover_canonical_sabin_dir(REPO_ROOT)
HAS_CANONICAL_SABIN = SABIN_DIR is not None and (SABIN_DIR / "sa_aaclcdec.bin").is_file()

PINNED_RECEIPT_SIZE = 25891
PINNED_RECEIPT_SHA256 = "aafa3363bfaed6c8dcd86dd3de4f816b133e63e1c9133b664aa0aac856c51a92"


def _make_bundle(
    *,
    ctrl: int = 0xB,
    alu_lanes: tuple[int, ...] = (zima.PE_LANE_NOP,) * 6,
    m0: int = zima.PE_M_NOP,
    m1: int = zima.PE_M_NOP,
    m0_mode: int = 0xF,
    m1_mode: int = 0xF,
    m0_wsrc: int = 0,
    lmem_wr: int = zima.PE_LMEM_WR_NOP,
    lmem_rd: int = zima.PE_LMEM_RD_NOP,
    lmem_wsrc: int = 0,
    xbar16: tuple[int, ...] = (zima.PE_XBAR_NOP,) * 16,
) -> zima.PeVliwBundle:
    w = 0
    for li, lv in enumerate(alu_lanes):
        w |= (lv & 0x1FFF) << (13 * li)
    w |= (m0 & 0x3FF) << 78
    w |= (m1 & 0x3FF) << 88
    p1_hi = (
        ((lmem_rd & 0x3F) << 34)
        | ((m0_mode & 0xF) << 40)
        | ((m0_wsrc & 0x7) << 44)
        | ((m1_mode & 0xF) << 47)
        | ((lmem_wr & 0x3F) << 51)
        | ((lmem_wsrc & 0x7) << 57)
        | ((xbar16[0] & 0xF) << 60)
    )
    w |= (p1_hi >> 34) << 98
    for i in range(15):
        w |= (xbar16[i + 1] & 0xF) << (128 + 4 * i)
    w |= (ctrl & 0xF) << 188
    p0 = w & 0xFFFFFFFFFFFFFFFF
    p1 = (w >> 64) & 0xFFFFFFFFFFFFFFFF
    p2 = (w >> 128) & 0xFFFFFFFFFFFFFFFF
    return zima.decode_pe_vliw_bundle(p0, p1, p2, index=2)


class TestZimaCodecPeDecoderAndFailClosed(unittest.TestCase):
    def test_alu_decoder_strictness_and_e9897_extensions(self) -> None:
        # L0/L1 op4 (ra=15) -> itof [O]; L0 op4 (ra!=15) remains base cmp_hi_clrc [O]
        op_itof0, k_itof0 = zcp.classify_codec_alu_lane(0, (0x4 << 9) | (0xF << 5) | 1)
        self.assertEqual((op_itof0.mnemonic, op_itof0.confidence, k_itof0), ("itof", "O", ("ALU", 0, 0x4, "itof")))
        op_itof1, k_itof1 = zcp.classify_codec_alu_lane(1, (0x4 << 9) | (0xF << 5) | 0x16)
        self.assertEqual((op_itof1.mnemonic, op_itof1.confidence, k_itof1), ("itof", "O", ("ALU", 1, 0x4, "itof_sb16")))
        op_hi, k_hi = zcp.classify_codec_alu_lane(0, (0x4 << 9) | (2 << 5) | 3)
        self.assertEqual((op_hi.mnemonic, op_hi.confidence, k_hi), ("cmp_hi_clrc", "O", None))

        # L0 opA -> or [O] (proven live in AC-3 S1/S2 & AAC PNS/InvQuant); L5 opA -> sel_t0 [O]
        op_or, k_or = zcp.classify_codec_alu_lane(0, (0xA << 9) | (8 << 5) | 15)
        self.assertEqual((op_or.mnemonic, op_or.confidence, k_or), ("or", "O", ("ALU", 0, 0xA, "or")))
        op_sel, k_sel = zcp.classify_codec_alu_lane(5, (0xA << 9) | (1 << 5) | 6)
        self.assertEqual((op_sel.mnemonic, op_sel.confidence, k_sel), ("sel_t0", "O", ("ALU", 5, 0xA, "sel_t0")))

        # sb=0x16 is [O] on proven L0/L1/L4/L5 mov, but stays [U] on unproven L2/L3 mov
        w_sb16 = (0x0 << 9) | (0xF << 5) | 0x16
        for lane in (0, 1, 4, 5):
            op_ok, k_ok = zcp.classify_codec_alu_lane(lane, w_sb16)
            self.assertEqual((op_ok.mnemonic, op_ok.confidence, k_ok), ("mov", "O", ("ALU", lane, 0x0, "mov_sb16")))
        for lane in (2, 3):
            op_u, k_u = zcp.classify_codec_alu_lane(lane, w_sb16)
            self.assertEqual((op_u.confidence, k_u), ("U", None))

        # Unproven op6 remains [U] fail-closed across lanes
        for lane in (0, 2, 3):
            op_unk6, k_unk6 = zcp.classify_codec_alu_lane(lane, (0x6 << 9) | (1 << 5) | 2)
            self.assertEqual((op_unk6.confidence, k_unk6), ("U", None))

        # Unproven L4 opA (encoder-only) stays [U] fail-closed in E9897
        op_l4_opa, k_l4_opa = zcp.classify_codec_alu_lane(4, (0xA << 9) | (1 << 5) | 2)
        self.assertEqual((op_l4_opa.confidence, k_l4_opa), ("U", None))

    def test_xbar_lmem_and_ctrl_strictness(self) -> None:
        # XBAR 0xB (L3) and 0xE (M1) are proven [O] in E9897
        for src in (0x9, 0xA, 0xB, 0xD, 0xE):
            b = _make_bundle(xbar16=(src,) + (zima.PE_XBAR_NOP,) * 15)
            dec, keys = zcp.disassemble_codec_pe_bundle(b)
            self.assertEqual(dec.confidence, "O")
            self.assertIn(("XBAR", src), keys)

        # CTRL=0xD remains [U] fail-closed; CTRL=0xC and CTRL=0xF are proven [O]
        for ctrl_ok in (0xC, 0xF):
            dec_ok, keys_ok = zcp.disassemble_codec_pe_bundle(_make_bundle(ctrl=ctrl_ok))
            self.assertEqual(dec_ok.confidence, "O")
            self.assertIn(("CTRL", ctrl_ok), keys_ok)
        dec_u, _ = zcp.disassemble_codec_pe_bundle(_make_bundle(ctrl=0xD))
        self.assertEqual(dec_u.confidence, "U")

        # Unproven M1 (e.g. top3=4 mode=1 encoder-only) stays non-[O]
        dec_m1_i, _ = zcp.disassemble_codec_pe_bundle(_make_bundle(m1=0x207, m1_mode=0x1))
        self.assertNotEqual(dec_m1_i.confidence, "O")

    def test_simulator_fail_closed_faults(self) -> None:
        slot0 = zima.decode_pe_vliw_bundle(
            *(int.from_bytes(p, "little") for p in zima.PE_SLOT0_PLANES), index=0
        )
        slot1 = zima.decode_pe_vliw_bundle(
            *(int.from_bytes(p, "little") for p in zima.PE_SLOT1_NOP_PLANES), index=1
        )
        b_unk = _make_bundle(ctrl=0xD)
        mem_rd, mem_wr = zcp._make_memory_bus([(0x00100000, bytearray(0x100), False)])

        # 1. Unproven [U] bundle faults before execution
        sim = zcp.ZimaCodecPeSimulator()
        stream_unk = struct.pack("<I", (2 << 24))
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim.run(stream_unk, 0x50000000, 0x50000000, (slot0, slot1, b_unk), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "unproven_pe_bundle")

        # 2. OOB template index faults
        stream_oob_idx = struct.pack("<I", (99 << 24))
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim.run(stream_oob_idx, 0x50000000, 0x50000000, (slot0, slot1), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "pe_template_oob")

        # 3. OOB stream PC faults
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim.run(stream_unk, 0x50000000, 0x50000100, (slot0, slot1), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "pe_pc_oob")

        # 4. Write to read-only memory faults
        b_st = _make_bundle(m1=0x007, m1_mode=0x9, lmem_wr=0x38)
        sim_ro = zcp.ZimaCodecPeSimulator()
        sim_ro.regs[0] = 0x00100000
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim_ro.run(struct.pack("<I", 2 << 24), 0x50000000, 0x50000000, (slot0, slot1, b_st), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "pe_write_readonly")

        # 5. Unmapped read faults
        b_ld = _make_bundle(m0=0x037, m0_mode=0x0)
        sim_unm = zcp.ZimaCodecPeSimulator()
        sim_unm.regs[6] = 0xDEADBEEF
        with self.assertRaises(zima.ZimaFault) as ctx:
            sim_unm.run(struct.pack("<I", 2 << 24), 0x50000000, 0x50000000, (slot0, slot1, b_ld), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "pe_unmapped_read")

        # 6. Cycle budget exhaustion faults
        stream_nop = struct.pack("<4I", 0x01000000, 0x01000000, 0x01000000, 0x01000000)
        with self.assertRaises(zima.ZimaFault) as ctx:
            zcp.ZimaCodecPeSimulator().run(stream_nop, 0x50000000, 0x50000000, (slot0, slot1), mem_rd, mem_wr, max_cycles=2)
        self.assertEqual(ctx.exception.reason, "pe_cycle_budget_exceeded")

        # 7. Unsupported ISA class faults
        with self.assertRaises(zima.ZimaFault) as ctx:
            zcp.ZimaCodecPeSimulator().run(stream_nop, 0x50000000, 0x50000000, (slot0, slot1), mem_rd, mem_wr, isa_class=0x1234)
        self.assertEqual(ctx.exception.reason, "unsupported_isa_class")

        # 8. Malformed delayed LMEM read (missing next-cycle address word) faults
        b_delay = _make_bundle(lmem_wr=0x20, lmem_rd=0x00)
        b_bad_next = _make_bundle(lmem_wr=0x00, lmem_rd=0x01)
        stream_delay = struct.pack("<2I", (2 << 24), (3 << 24))
        with self.assertRaises(zima.ZimaFault) as ctx:
            zcp.ZimaCodecPeSimulator().run(stream_delay, 0x50000000, 0x50000000, (slot0, slot1, b_delay, b_bad_next), mem_rd, mem_wr)
        self.assertEqual(ctx.exception.reason, "malformed_delayed_lmem")


class TestZimaCodecPeShardIsolation(unittest.TestCase):
    def test_shards_promote_only_3_strict_bar_decoders_and_retain_10_decompiled(self) -> None:
        shards_dir = REPO_ROOT / "docs" / "vcdcodec-map" / "shards"
        e3600014_annotated: set[str] = set()
        codec_states: dict[str, tuple[str, list[str]]] = {}
        for p in sorted(shards_dir.glob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            for item in data.get("items", {}).get("containers", []):
                cid = item["id"]
                ev = item.get("evidence", [])
                if "E3600014" in ev:
                    self.assertIn(p.name, ("C2A_avce_encoder_limits.json", "C2D_codec_containers_adaptors.json"))
                    self.assertIn(cid, zcp.CODEC_13_CONTAINERS)
                    e3600014_annotated.add(cid)
                if cid in zcp.CODEC_13_CONTAINERS:
                    codec_states[cid] = (item["state"], list(ev))

        self.assertEqual(e3600014_annotated, set(zcp.CODEC_13_CONTAINERS))
        promoted = {cid for cid, (st, _) in codec_states.items() if st == "SPEC_READY"}
        retained = {cid for cid, (st, _) in codec_states.items() if st == "DECOMPILED"}
        self.assertTrue(set(zcp.PROMOTED_3_SPEC_READY_CONTAINERS).issubset(promoted))
        self.assertEqual(promoted | retained, set(zcp.CODEC_13_CONTAINERS))
        # Any Wave-2/2b promotion beyond E3600014's 3 decoders must cite E3600018 or E3600020.
        for cid in promoted - set(zcp.PROMOTED_3_SPEC_READY_CONTAINERS):
            ev = set(codec_states[cid][1])
            self.assertTrue(ev & {"E3600018", "E3600020"}, f"{cid} promoted without E3600018/E3600020")


@unittest.skipUnless(HAS_CANONICAL_SABIN, "canonical ILCE-6400 2.00 sabin/ binaries not present")
class TestZimaCodecPeLiveBinaryReplays(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert SABIN_DIR is not None
        cls.report = zcp.run_all_codec_pe_replays(SABIN_DIR)

    def test_all_31_live_replays_and_3_strict_bar_promotions_pass(self) -> None:
        r = self.report
        self.assertTrue(r["all_replays_passed"])
        self.assertEqual(r["evidence_id"], "E9897")
        self.assertEqual(r["claim_id"], "VCD58")
        self.assertEqual(r["replay_count"], 31)
        self.assertEqual(r["promoted_spec_ready_count"], 3)
        self.assertEqual(tuple(r["promoted_spec_ready"]), zcp.PROMOTED_3_SPEC_READY_CONTAINERS)
        self.assertEqual(r["replayed_container_count"], 11)
        self.assertEqual(r["retained_decompiled_count"], 10)
        self.assertEqual(r["codec_containers_audited"], 13)
        self.assertEqual(r["entry_reachable_scalar_cfg_insns_13"], 155835)
        self.assertEqual(r["entry_reachable_scalar_cfg_non_O_outside_trampoline_13"], 0)
        self.assertEqual(r["codec_13_bundles_total"], 13767)
        self.assertEqual(r["codec_13_bundles_base_O"], 3718)
        self.assertEqual(r["codec_13_bundles_e9897_O"], 8009)

        # Verify every promoted container meets the 100%-[O], subs==1, 100%-active-cb strict bar
        by_file = {row["file"]: row for row in r["per_container"]}
        for fn in zcp.PROMOTED_3_SPEC_READY_CONTAINERS:
            row = by_file[fn]
            self.assertEqual(row["status_after_e9897"], "SPEC_READY")
            self.assertEqual(row["sub_images"], 1)
            self.assertEqual(row["bundles_e9897_O"], row["bundles_total"])
            self.assertEqual(row["active_codebooks_replayed"], row["active_codebooks_total"])
            self.assertEqual(row["entry_reachable_scalar_cfg_non_O_outside_trampoline"], 0)

        # Verify all 10 partial/multi-subimage containers remain honestly DECOMPILED
        for fn in set(zcp.CODEC_13_CONTAINERS) - set(zcp.PROMOTED_3_SPEC_READY_CONTAINERS):
            self.assertEqual(by_file[fn]["status_after_e9897"], "DECOMPILED")

        # Verify all 4 scalar+PE trampoline co-sims passed (including corrected AVCE argmax)
        for key in (
            "sa_aaclcdec_cb0_f32_i16",
            "sa_aaclcenc_mse",
            "sa_ac3dec_cb4_cb5_cb6_imdct",
            "sa_avce_perf_argmax",
        ):
            self.assertIsNotNone(r["replays"][key]["scalar_pe_cosim"], f"missing scalar+PE co-sim on {key}")
        self.assertEqual(r["replays"]["sa_avce_perf_argmax"]["kernel"], "h264_avce_2d_2x2_argmax")

    def test_e9897_every_codec_O_signature_is_live_executed(self) -> None:
        r = self.report
        self.assertEqual(r["declared_e9897_O_keys_count"], 156)
        self.assertEqual(r["live_executed_e9897_O_keys_count"], 156)
        self.assertEqual(r["unexecuted_declared_e9897_O_keys"], [])
        self.assertEqual(r["unexecuted_corpus_e9897_O_keys"], [])

    def test_deterministic_lf_receipt_matches_pinned_sha256(self) -> None:
        raw = (json.dumps(self.report, indent=2, sort_keys=True) + "\n").encode("utf-8")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(len(raw), PINNED_RECEIPT_SIZE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), PINNED_RECEIPT_SHA256)
        receipt_path = REPO_ROOT / zcp.DEFAULT_RECEIPT_REL
        if receipt_path.is_file():
            disk_raw = receipt_path.read_bytes()
            self.assertEqual(disk_raw, raw)


if __name__ == "__main__":
    unittest.main()
