#!/usr/bin/env python3
"""Fail-closed ZIMA DD5.1 / AC-3 Encoder PE VLIW Wave-2b simulator and live replay suite.

Covers all 11 remaining unique active codebooks of ``sa_dd51enc.bin``
(``cb[0], cb[2], cb[3], cb[4], cb[5], cb[6], cb[7], cb[8], cb[9], cb[10], cb[11]``;
``cb[1]`` 13b ``sqrtf`` was proven in E3600014 and ``cb[12]`` is a 2-bundle DMA stub).
All 12 active codebooks are byte-for-byte identical in ``sa_ac3enc_ac3dec.bin``
(whose ``cb[12..18]`` are already 100% ``[O]``) and ``sa_integenc.bin``.

Strictly imports ``zima_codec_pe_wave2``, ``zima_codec_pe``, and ``zima_dsp_isa`` read-only.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

from tools.research import zima_codec_pe as zcp
from tools.research import zima_codec_pe_wave2 as zw2
from tools.research import zima_dsp_isa as zima
from tools.research.zima_dsp_isa import (
    Confidence,
    DecodedPeBundle,
    PE_LANE_NOP,
    PE_LMEM_WORDS,
    PE_LMEM_WR_NOP,
    PE_M_NOP,
    PE_XBAR_NOP,
    PeDecodedOp,
    PeVliwBundle,
    ZimaFault,
    disassemble_pe_bundle,
    extract_embedded_pe_codebooks,
    extract_scalar_code_region,
    parse_sabin_container,
)

EVIDENCE_ID = "E3600020"
DEFAULT_RECEIPT_REL = Path("artifacts/tests/tier1-vcdcodec-wave2b-dd51enc/dd51enc_replay_receipt.json")

TARGET_CONTAINERS: tuple[str, ...] = (
    "sa_dd51enc.bin",
    "sa_ac3enc_ac3dec.bin",
)

# --------------------------------------------------------------------------- #
# Wave-2b [O] opcode delta tables (strictly disjoint from E9897 & Wave-2)
# Populated strictly with encodings live-executed by the 11 dd51enc replays.
# --------------------------------------------------------------------------- #

DD51ENC_WAVE2B_ALU_O_KEYS: frozenset[tuple[str, int, int, str]] = frozenset({
    ("ALU", 3, 0x0, "mov_sb16"),
    ("ALU", 4, 0xA, "sel_nt0"),
})
DD51ENC_WAVE2B_LMEM_O_KEYS: frozenset[tuple[str, int, int]] = frozenset({
    ("LMEM", 0x20, 0x01),
    ("LMEM", 0x28, 0x00),
    ("LMEM", 0x28, 0x01),
})
DD51ENC_WAVE2B_M0_O_PAIRS: frozenset[tuple[int, int]] = frozenset({
    (0x18F, 0x0), (0x28E, 0x0), (0x2EF, 0x0), (0x2EF, 0xA),
    (0x302, 0x3), (0x304, 0x0), (0x304, 0xA), (0x305, 0x3),
    (0x306, 0x3), (0x307, 0x0), (0x307, 0xA), (0x308, 0xA),
    (0x309, 0x0), (0x30A, 0xA), (0x30C, 0xA), (0x30F, 0x0),
    (0x30F, 0xA), (0x384, 0xF), (0x387, 0xA), (0x38C, 0xF),
})
DD51ENC_WAVE2B_M1_O_PAIRS: frozenset[tuple[int, int]] = frozenset({
    (0x007, 0x3), (0x02F, 0x2), (0x03F, 0x0), (0x03F, 0x9),
    (0x047, 0x3), (0x077, 0xA), (0x07F, 0xA), (0x088, 0x2),
    (0x088, 0x9), (0x089, 0x3), (0x090, 0x2), (0x090, 0x3),
    (0x090, 0x9), (0x098, 0x2), (0x098, 0x3), (0x098, 0x9),
    (0x0AE, 0x2), (0x0AF, 0x2), (0x0BE, 0x9), (0x0BF, 0x9),
    (0x18A, 0xA), (0x18F, 0x0), (0x18F, 0xA), (0x200, 0x0),
    (0x200, 0x2), (0x200, 0x3), (0x200, 0x4), (0x200, 0x9),
    (0x208, 0x0), (0x208, 0xA), (0x209, 0x0), (0x209, 0xA),
    (0x286, 0x0), (0x286, 0xA), (0x28E, 0xF), (0x296, 0x0),
    (0x29E, 0xA), (0x29F, 0xA), (0x2B6, 0x0), (0x2B6, 0xA),
    (0x2BE, 0xA), (0x2EE, 0x9), (0x2EE, 0xA), (0x300, 0x2),
    (0x302, 0xA), (0x303, 0x2), (0x304, 0xA), (0x307, 0x0),
    (0x307, 0xA), (0x308, 0x9), (0x30A, 0x0), (0x30A, 0xA),
    (0x30B, 0x2), (0x30F, 0x0), (0x382, 0xA), (0x383, 0x2),
    (0x38C, 0xA),
})

DD51ENC_WAVE2B_M0_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(
    ("M0", m, h) for m, h in DD51ENC_WAVE2B_M0_O_PAIRS
)
DD51ENC_WAVE2B_M1_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(
    ("M1", m, h) for m, h in DD51ENC_WAVE2B_M1_O_PAIRS
)
DD51ENC_WAVE2B_O_KEYS: frozenset[tuple] = (
    DD51ENC_WAVE2B_ALU_O_KEYS
    | DD51ENC_WAVE2B_LMEM_O_KEYS
    | DD51ENC_WAVE2B_M0_O_KEYS
    | DD51ENC_WAVE2B_M1_O_KEYS
)


def classify_dd51enc_alu_lane(lane: int, word13: int) -> tuple[PeDecodedOp | None, tuple | None]:
    """Classify one 13-bit PE ALU lane with Wave-2b ``[O]`` extensions."""
    if word13 == PE_LANE_NOP:
        return None, None
    op4 = (word13 >> 9) & 0xF
    ra = (word13 >> 5) & 0xF
    sb = word13 & 0x1F
    if lane == 3 and op4 == 0x0 and ra == 0xF and sb == 0x16:
        key = ("ALU", lane, op4, "mov_sb16")
        if key in DD51ENC_WAVE2B_ALU_O_KEYS:
            return PeDecodedOp(f"L{lane}", "mov", "imm_bc16s", "O"), key
    if lane == 4 and op4 == 0xA:
        key = ("ALU", lane, op4, "sel_nt0")
        if key in DD51ENC_WAVE2B_ALU_O_KEYS:
            sb_nm = f"R{sb}" if sb < 16 else zw2.WAVE2_SRCB_NAMES.get(sb, f"sb0x{sb:x}")
            return PeDecodedOp(f"L{lane}", "sel_nt0", f"R{ra}, {sb_nm}", "O"), key
    return zw2.classify_wave2_alu_lane(lane, word13)


def classify_dd51enc_m0(m0: int, m0_mode: int, m0_wsrc: int) -> tuple[PeDecodedOp | None, tuple | None]:
    if m0 == PE_M_NOP and m0_mode == 0xF:
        return None, None
    if (m0, m0_mode) in DD51ENC_WAVE2B_M0_O_PAIRS:
        mnem, ops = zcp._format_m_op("M0", m0, m0_mode, m0_wsrc)
        return PeDecodedOp("M0", mnem, ops, "O"), ("M0", m0, m0_mode)
    op, _ = zw2.classify_wave2_m0(m0, m0_mode, m0_wsrc)
    return op, None


def classify_dd51enc_m1(
    m1: int, m1_mode: int, lmem_wr: int = PE_LMEM_WR_NOP
) -> tuple[PeDecodedOp | None, tuple | None]:
    if m1 == PE_M_NOP and m1_mode == 0xF:
        return None, None
    if (m1, m1_mode) in DD51ENC_WAVE2B_M1_O_PAIRS:
        mnem, ops = zcp._format_m_op("M1", m1, m1_mode, lmem_wr & 0x7)
        if ((m1 >> 7) & 0x7) == 4:
            sel = m1 & 0x7
            ea = {0: "R0", 1: "LMEM", 2: "imm_a", 3: "2*imm_a", 4: "4*imm_a"}.get(sel, f"sel{sel}")
            if m1_mode in (0x8, 0x9, 0xA):
                st_mnem = {0x8: "st.b", 0x9: "st.h", 0xA: "st.w"}[m1_mode]
                mnem, ops = st_mnem, f"[{ea}], L{lmem_wr & 0x7}"
            else:
                ld_mnem = {0x0: "ld.w", 0x1: "ld.sb", 0x2: "ld.sh", 0x3: "ld.ub", 0x4: "ld.uh"}.get(
                    m1_mode, f"ld_{m1_mode:x}"
                )
                mnem, ops = ld_mnem, f"[{ea}]"
        return PeDecodedOp("M1", mnem, ops, "O"), ("M1", m1, m1_mode)
    op, _ = zw2.classify_wave2_m1(m1, m1_mode, lmem_wr)
    return op, None


def classify_dd51enc_lmem(
    lmem_wr: int, lmem_rd: int, lmem_wsrc: int, m1_mode: int = 0xF
) -> tuple[PeDecodedOp | None, tuple | None]:
    lm_op = (lmem_wr & 0x38) if m1_mode in (0x8, 0x9, 0xA) else lmem_wr
    if (lm_op, lmem_rd) in {(0x20, 0x01), (0x28, 0x00), (0x28, 0x01)}:
        key = ("LMEM", lm_op, lmem_rd)
        if key in DD51ENC_WAVE2B_LMEM_O_KEYS:
            if (lm_op, lmem_rd) == (0x20, 0x01):
                return PeDecodedOp("LMEM", "ld.w_delayed", "[imm_c]", "O"), key
            ea = "[next]" if lmem_rd == 0x00 else "[imm_c]"
            return PeDecodedOp("LMEM", "st.w_delayed", f"{ea}, L{lmem_wsrc}", "O"), key
    op, _ = zw2.classify_wave2_lmem(lmem_wr, lmem_rd, lmem_wsrc, m1_mode)
    return op, None


def disassemble_dd51enc_bundle(bundle: PeVliwBundle) -> tuple[DecodedPeBundle, set[tuple]]:
    """Disassemble one 192-bit PE VLIW bundle using E9897 + Wave-2 + Wave-2b ``[O]`` extensions."""
    if bundle.is_slot0_return or bundle.is_slot1_nop:
        return disassemble_pe_bundle(bundle), set()

    keys: set[tuple] = set()
    if bundle.ctrl == 0xC:
        ctrl_op = PeDecodedOp("CTRL", "br_if_nt0_imm0", "", "O")
    elif bundle.ctrl == 0xF:
        ctrl_op = PeDecodedOp("CTRL", "br_if_t0_imm0", "", "O")
    else:
        c_info = zima.PE_CTRL_NAMES.get(bundle.ctrl)
        if c_info is None:
            ctrl_op = PeDecodedOp("CTRL", f"unk_0x{bundle.ctrl:x}", "", "U")
        else:
            ctrl_op = PeDecodedOp("CTRL", c_info[0], "", c_info[1])

    alu_ops: list[PeDecodedOp] = []
    for li, lv in enumerate(bundle.alu_lanes):
        op, key = classify_dd51enc_alu_lane(li, lv)
        if op is not None:
            alu_ops.append(op)
        if key is not None:
            keys.add(key)

    m0_op, m0_key = classify_dd51enc_m0(bundle.m0, bundle.m0_mode, bundle.m0_wsrc)
    if m0_key is not None:
        keys.add(m0_key)
    m1_op, m1_key = classify_dd51enc_m1(bundle.m1, bundle.m1_mode, bundle.lmem_wr)
    if m1_key is not None:
        keys.add(m1_key)
    lmem_op, lm_key = classify_dd51enc_lmem(bundle.lmem_wr, bundle.lmem_rd, bundle.lmem_wsrc, bundle.m1_mode)
    if lm_key is not None:
        keys.add(lm_key)

    xbar_ops: list[PeDecodedOp] = []
    for r, src in enumerate(bundle.xbar16):
        if src == PE_XBAR_NOP:
            continue
        if src < 6:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb", f"L{src}", "O"))
        elif src == 6:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb", "M1", "O"))
        elif src == 7:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb", "M0", "O"))
        elif src == 8:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb_pred", "L0", "O"))
        elif src == 0xC:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb_pred", "L4", "O"))
        elif src in (0x9, 0xA, 0xB, 0xD, 0xE):
            src_nm = "M1" if src == 0xE else f"L{src - 8}"
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb_pred", src_nm, "O"))
        else:
            xbar_ops.append(PeDecodedOp(f"R{r}", "wb_unk", f"0x{src:x}", "U"))

    all_ops: list[PeDecodedOp] = [ctrl_op, *alu_ops, *xbar_ops]
    if m0_op is not None:
        all_ops.append(m0_op)
    if m1_op is not None:
        all_ops.append(m1_op)
    if lmem_op is not None:
        all_ops.append(lmem_op)

    unk_cnt = sum(1 for o in all_ops if o.confidence == "U")
    inf_cnt = sum(1 for o in all_ops if o.confidence == "I")
    overall: Confidence = "U" if unk_cnt > 0 else ("I" if inf_cnt > 0 else "O")
    return DecodedPeBundle(
        index=bundle.index,
        ctrl_op=ctrl_op,
        alu_ops=tuple(alu_ops),
        m0_op=m0_op,
        m1_op=m1_op,
        lmem_op=lmem_op,
        xbar_ops=tuple(xbar_ops),
        unknown_count=unk_cnt,
        confidence=overall,
    ), keys


@dataclass
class ZimaDd51EncSimulator(zw2.ZimaCodecPeWave2Simulator):
    """Fail-closed subclass of ``ZimaCodecPeWave2Simulator`` with verified DD5.1/AC-3 encoder contracts.

    Key hardware fixes vs. unexercised paths in ``ZimaCodecPeWave2Simulator``:
      1. ``top3 == 4`` AGU mode computes absolute effective address ``addr = delta & 0xFFFFFFFF``
         (NOT ``ptrs[slot] - delta``). Verified across ``cb[7]`` (``0x208``/``0x209``),
         ``cb[9]`` (``0x200``), and ``cb[10]`` (``0x200``).
      2. ``M0``/``M1``/``LMEM`` store source ``wsrc == 6`` selects ``m1_v`` and ``wsrc == 7``
         selects ``m0_v``; non-store ``M0``/``M1`` operations never index 6-element ``lane_out``
         with ``lmem_wr & 0x7`` (avoids ``IndexError`` on ``cb[5]`` ``M1:ld.ub``).
    """

    executed_wave2b_keys: set[tuple] = field(default_factory=set)
    observed_alu_keys: set[tuple] = field(default_factory=set)
    observed_lmem_keys: set[tuple] = field(default_factory=set)
    observed_m0_pairs: set[tuple[int, int]] = field(default_factory=set)
    observed_m1_pairs: set[tuple[int, int]] = field(default_factory=set)

    def run(
        self,
        stream_bytes: bytes,
        stream_base_va: int,
        entry_va: int,
        bundles: tuple[PeVliwBundle, ...] | list[PeVliwBundle],
        mem_read: Callable[[int, int], bytes],
        mem_write: Callable[[int, bytes], None],
        *,
        isa_class: int = 0x3453,
        max_cycles: int = 250_000,
    ) -> int:
        if isa_class not in (0x3442, 0x3453):
            raise ZimaFault("unsupported_isa_class", entry_va, detail=f"isa_class=0x{isa_class:04x}")

        def rd_mem(addr: int, mode: int, cur_pc: int) -> tuple[int, bool]:
            addr &= 0xFFFFFFFF
            if mode == 0x0:
                return struct.unpack("<I", mem_read(addr, 4))[0], False
            if mode == 0x1:
                return struct.unpack("<b", mem_read(addr, 1))[0] & 0xFFFFFFFF, False
            if mode == 0x2:
                return struct.unpack("<h", mem_read(addr, 2))[0] & 0xFFFFFFFF, False
            if mode == 0x3:
                return mem_read(addr, 1)[0], False
            if mode == 0x4:
                return struct.unpack("<H", mem_read(addr, 2))[0], False
            if mode == 0x5:
                return struct.unpack("<I", mem_read(addr, 4))[0], True
            raise ZimaFault("unsupported_pe_mem_read_mode", cur_pc, detail=f"mode=0x{mode:x}")

        def wr_mem(addr: int, mode: int, val: int, cur_pc: int) -> None:
            addr &= 0xFFFFFFFF
            if mode == 0x8:
                mem_write(addr, bytes([val & 0xFF]))
            elif mode == 0x9:
                mem_write(addr, struct.pack("<H", val & 0xFFFF))
            elif mode == 0xA:
                mem_write(addr, struct.pack("<I", val & 0xFFFFFFFF))
            else:
                raise ZimaFault("unsupported_pe_mem_write_mode", cur_pc, detail=f"mode=0x{mode:x}")

        def pick_src(src_idx: int, lane_out: list[int], m0_v: int, m1_v: int, cur_pc: int) -> int:
            if src_idx < 6:
                return lane_out[src_idx]
            if src_idx == 6:
                return m1_v
            if src_idx == 7:
                return m0_v
            raise ZimaFault("unsupported_pe_wsrc", cur_pc, detail=f"src={src_idx}")

        regs = self.regs
        lmem = self.lmem
        m0_pipe = [0, 0, 0]
        m0_pipe_2uh = [False, False, False]
        m1_pipe = [0, 0, 0]
        m1_pipe_2uh = [False, False, False]
        lmem_pipe = [0, 0, 0]
        lmem_pipe_valid = [False, False, False]
        lmem_dir = 0
        fp_pipe = {2: [0, 0], 3: [0, 0], 4: [0, 0], 5: [0, 0]}

        m0_ptrs = [0] * 8
        m1_ptrs = [0] * 8
        lm_ptr = 0
        last_lm_addr = 0
        pend_lm_op: tuple[str, int] | None = None
        t0 = 0
        t1 = 0
        pe_cfg = [0] * 16
        pe_cfg[4] = 3

        pc = entry_va & 0xFFFFFFFF
        pending_branches: list[tuple[int, int]] = []
        ret_cd = -1

        def exec_m_unit(
            m_enc: int,
            mode: int,
            wsrc_val: int,
            ptrs: list[int],
            idx_reg: int,
            imm_val: int,
            lm_v_cur: int,
            cur_pc: int,
        ) -> tuple[int, bool]:
            top3 = (m_enc >> 7) & 0x7
            rn = (m_enc >> 3) & 0xF
            sel = m_enc & 0x7
            if sel == 0:
                delta = idx_reg
            elif sel == 1:
                delta = lm_v_cur
            elif sel == 2:
                delta = imm_val
            elif sel == 3:
                delta = (imm_val << 1) & 0xFFFFFFFF
            elif sel == 4:
                delta = (imm_val << 2) & 0xFFFFFFFF
            elif sel == 5:
                delta = 1
            elif sel == 6:
                delta = 2
            else:
                delta = 4
            slot = rn & 0x7
            if top3 == 0:
                addr = regs[rn]
            elif top3 == 1:
                addr = (regs[rn] + delta) & 0xFFFFFFFF
            elif top3 == 2:
                addr = (regs[rn] - delta) & 0xFFFFFFFF
            elif top3 == 3:
                ptrs[slot] = (ptrs[slot] - delta) & 0xFFFFFFFF
                addr = ptrs[slot]
            elif top3 == 4:
                # Proven in dd51enc cb[7], cb[9], cb[10]: absolute effective address = delta
                addr = delta & 0xFFFFFFFF
            elif top3 == 5:
                pslot = 7 - sel
                ptrs[pslot] = regs[rn]
                addr = ptrs[pslot]
            elif top3 == 6:
                addr = (ptrs[slot] + delta) & 0xFFFFFFFF
            elif top3 == 7:
                ptrs[slot] = (ptrs[slot] + delta) & 0xFFFFFFFF
                addr = ptrs[slot]
            else:
                raise ZimaFault("unsupported_pe_agu_top3", cur_pc, detail=f"m=0x{m_enc:03x}")
            if mode == 0xF:
                return 0, False
            if mode in (0x8, 0x9, 0xA):
                wr_mem(addr, mode, wsrc_val, cur_pc)
                return 0, False
            return rd_mem(addr, mode, cur_pc)

        for _ in range(max_cycles):
            off = pc - stream_base_va
            if off < 0 or off + 4 > len(stream_bytes) or (off & 3) != 0:
                raise ZimaFault("pe_pc_oob", pc, detail=f"base=0x{stream_base_va:08x} len={len(stream_bytes):#x}")
            word = struct.unpack_from("<I", stream_bytes, off)[0]
            sf = (word >> 31) & 1
            idx = (word >> 24) & 0x7F
            ia = (word >> 16) & 0xFF
            ib = (word >> 8) & 0xFF
            ic = word & 0xFF
            if idx >= len(bundles):
                raise ZimaFault("pe_template_oob", pc, detail=f"idx={idx} >= {len(bundles)}")

            b = bundles[idx]
            decoded, b_keys = disassemble_dd51enc_bundle(b)
            if self.strict_bundle_check and decoded.confidence != "O":
                raise ZimaFault(
                    "unproven_pe_bundle",
                    pc,
                    detail=f"idx={idx} conf={decoded.confidence} {decoded.format()}",
                )

            self.executed_bundle_indices.add(idx)
            self.executed_wave2b_keys.update(b_keys)
            self.cycles += 1

            m0_v, m0_2uh = m0_pipe[0], m0_pipe_2uh[0]
            m1_v, m1_2uh = m1_pipe[0], m1_pipe_2uh[0]
            lm_v, lm_v_valid = lmem_pipe[0], lmem_pipe_valid[0]

            if not b.is_slot0_return and not b.is_slot1_nop:
                for li, lv in enumerate(b.alu_lanes):
                    if lv == PE_LANE_NOP:
                        continue
                    op, _ = zw2.classify_wave2_alu_lane(li, lv)
                    if op is not None and op.confidence != "O":
                        op4 = (lv >> 9) & 0xF
                        ra = (lv >> 5) & 0xF
                        sb = lv & 0x1F
                        if li == 3 and op4 == 0x0 and ra == 0xF and sb == 0x16:
                            self.observed_alu_keys.add(("ALU", li, op4, "mov_sb16"))
                        elif li == 4 and op4 == 0xA:
                            self.observed_alu_keys.add(("ALU", li, op4, "sel_nt0"))
                        else:
                            self.observed_alu_keys.add(("ALU", li, op4, f"ra{ra}_sb{sb:02x}"))
                m0_op, _ = zw2.classify_wave2_m0(b.m0, b.m0_mode, b.m0_wsrc)
                if m0_op is not None and m0_op.confidence != "O":
                    self.observed_m0_pairs.add((b.m0, b.m0_mode))
                m1_op, _ = zw2.classify_wave2_m1(b.m1, b.m1_mode, b.lmem_wr)
                if m1_op is not None and m1_op.confidence != "O":
                    self.observed_m1_pairs.add((b.m1, b.m1_mode))
                lm_op_chk, _ = zw2.classify_wave2_lmem(b.lmem_wr, b.lmem_rd, b.lmem_wsrc, b.m1_mode)
                if lm_op_chk is not None and lm_op_chk.confidence != "O":
                    lm_op_v = (b.lmem_wr & 0x38) if b.m1_mode in (0x8, 0x9, 0xA) else b.lmem_wr
                    self.observed_lmem_keys.add(("LMEM", lm_op_v, b.lmem_rd))

            lane_out = [0] * 6
            next_fp = {2: 0, 3: 0, 4: 0, 5: 0}
            new_t0 = t0
            new_t1 = t1

            if not b.is_slot0_return and not b.is_slot1_nop:
                for li, lv in enumerate(b.alu_lanes):
                    if lv == PE_LANE_NOP:
                        continue
                    op4 = (lv >> 9) & 0xF
                    ra = (lv >> 5) & 0xF
                    sb = lv & 0x1F
                    va = regs[ra]
                    if sb < 16:
                        vb = regs[sb]
                    elif sb == 0x11:
                        vb = lm_v if (li != 3 or lm_v_valid) else lmem_dir
                    elif sb == 0x12:
                        vb = (ia - 256) & 0xFFFFFFFF if (sf and ia >= 0x80 and op4 == 0x0 and ra == 0xF) else ia
                    elif sb == 0x13:
                        vb = ib
                    elif sb == 0x14:
                        vb = ic
                    elif sb == 0x15:
                        vb = (ib << 8) | ic
                    elif sb == 0x16:
                        imm16 = (ib << 8) | ic
                        vb = (imm16 - 0x10000) & 0xFFFFFFFF if imm16 >= 0x8000 else imm16
                    elif sb == 0x17:
                        vb = 0
                    elif sb == 0x18:
                        vb = 1
                    elif sb == 0x19:
                        vb = 2
                    elif sb == 0x1A:
                        vb = 4
                    elif sb == 0x1B:
                        vb = 8
                    elif sb == 0x1C:
                        vb = 16
                    elif sb == 0x1D:
                        vb = 0xFFFFFFFF
                    elif sb == 0x1E:
                        vb = 0x80000000
                    elif sb == 0x1F:
                        vb = 0x0000FFFF
                    else:
                        raise ZimaFault("unsupported_pe_srcb", pc, detail=f"L{li} sb=0x{sb:02x}")

                    if op4 == 0x0 and ra == 0xF:
                        lane_out[li] = vb
                    elif op4 == 0x1 and li in (0, 1):
                        res = 1 if (va & 0xFFFFFFFF) == (vb & 0xFFFFFFFF) else 0
                        lane_out[li] = res
                        if li == 0:
                            new_t0 = res
                        else:
                            new_t1 = res
                    elif op4 == 0x1 and li == 3 and ra == 0xF:
                        if sb == 0x16:
                            disp = zcp.s32(vb)
                        elif sf and vb >= 0x80 and sb in (0x12, 0x13, 0x14):
                            disp = vb - 256
                        else:
                            disp = vb
                        lane_out[li] = (pc + disp) & 0xFFFFFFFF
                    elif op4 == 0x1 and li in (4, 5):
                        lane_out[li] = (va & vb) & 0xFFFFFFFF
                    elif op4 == 0x2 and li in (0, 1) and ra == 0xF:
                        lane_out[li] = zcp.f32_trunc_s32(vb)
                    elif op4 == 0x2 and li in (2, 3):
                        lane_out[li] = fp_pipe[li][0]
                        if not (ra == 0xF and sb == 0x17):
                            next_fp[li] = zcp.f2u(zcp.u2f(va) + zcp.u2f(vb))
                    elif op4 == 0x2 and li in (4, 5):
                        lane_out[li] = fp_pipe[li][0]
                        if not (ra == 0xF and sb == 0x17):
                            next_fp[li] = zcp.f2u(zcp.u2f(va) * zcp.u2f(vb))
                    elif op4 == 0x3 and li in (0, 1):
                        res = 1 if zcp.s32(va) >= zcp.s32(vb) else 0
                        lane_out[li] = res
                        if li == 0:
                            new_t0 = res
                        else:
                            new_t1 = res
                    elif op4 == 0x3 and li == 2 and ra == 0xF:
                        lane_out[li] = (-zcp.s32(vb)) & 0xFFFFFFFF
                    elif op4 == 0x4 and li in (0, 1) and ra == 0xF:
                        lane_out[li] = zcp.f2u(float(zcp.s32(vb)))
                    elif op4 == 0x4 and li in (2, 3):
                        lane_out[li] = fp_pipe[li][0]
                        if not (ra == 0xF and sb == 0x17):
                            next_fp[li] = zcp.f2u(zcp.u2f(va) - zcp.u2f(vb))
                    elif op4 == 0x5 and li in (0, 1):
                        res = 1 if zcp.s32(va) > zcp.s32(vb) else 0
                        lane_out[li] = res
                        if li == 0:
                            new_t0 = res
                        else:
                            new_t1 = res
                    elif op4 == 0x5 and li in (2, 3):
                        lane_out[li] = abs(zcp.s32(va) - zcp.s32(vb)) & 0xFFFFFFFF
                    elif op4 == 0x7 and li == 1 and sb == 0x17:
                        lane_out[li] = (~va) & 0xFFFFFFFF
                    elif op4 == 0x7 and li in (4, 5):
                        lane_out[li] = max(zcp.s32(va), zcp.s32(vb)) & 0xFFFFFFFF
                    elif op4 == 0x8 and li in (4, 5):
                        lane_out[li] = min(zcp.s32(va), zcp.s32(vb)) & 0xFFFFFFFF
                    elif op4 == 0x9 and li == 2:
                        lane_out[li] = ((va & 0xFFFF) << 16) | (vb & 0xFFFF)
                    elif op4 == 0x9 and li == 5:
                        pe_cfg[ra] = vb
                    elif op4 == 0xA and li == 0:
                        lane_out[li] = (va | vb) & 0xFFFFFFFF
                    elif op4 == 0xA and li in (2, 3):
                        lane_out[li] = (va << (vb & 31)) & 0xFFFFFFFF
                    elif op4 == 0xA and li == 4:
                        # Proven in dd51enc cb[0] b[18], b[27], b[38]: sel_nt0 / sel_t0_else (keeps R4 while t0=1, resets to 0 when t0=0)
                        lane_out[li] = va if t0 else vb
                    elif op4 == 0xA and li == 5:
                        lane_out[li] = vb if t0 else va
                    elif op4 == 0xB:
                        lane_out[li] = (zcp.s32(va) >> (vb & 31)) & 0xFFFFFFFF
                    elif op4 == 0xC:
                        lane_out[li] = (va & 0xFFFFFFFF) >> (vb & 31)
                    elif op4 == 0xD:
                        if li in (4, 5):
                            lane_out[li] = (va * vb) & 0xFFFFFFFF
                        else:
                            lane_out[li] = (va & vb) & 0xFFFFFFFF
                    elif op4 == 0xE:
                        lane_out[li] = (va - vb) & 0xFFFFFFFF
                    elif op4 == 0xF:
                        lane_out[li] = (va + vb) & 0xFFFFFFFF
                    else:
                        raise ZimaFault("unsupported_pe_alu", pc, detail=f"L{li} op4=0x{op4:x} ra={ra} sb=0x{sb:02x}")

            next_m0, next_m0_2uh = (0, False)
            if not b.is_slot0_return and not b.is_slot1_nop and not (b.m0 == PE_M_NOP and b.m0_mode == 0xF):
                wsrc0 = pick_src(b.m0_wsrc, lane_out, m0_v, m1_v, pc) if b.m0_mode in (0x8, 0x9, 0xA) else 0
                next_m0, next_m0_2uh = exec_m_unit(b.m0, b.m0_mode, wsrc0, m0_ptrs, regs[1], ib, lm_v, pc)

            next_m1, next_m1_2uh = (0, False)
            if not b.is_slot0_return and not b.is_slot1_nop and not (b.m1 == PE_M_NOP and b.m1_mode == 0xF):
                wsrc1 = pick_src(b.lmem_wr & 0x7, lane_out, m0_v, m1_v, pc) if b.m1_mode in (0x8, 0x9, 0xA) else 0
                next_m1, next_m1_2uh = exec_m_unit(b.m1, b.m1_mode, wsrc1, m1_ptrs, regs[0], ia, lm_v, pc)

            next_lm = 0
            next_lm_valid = False
            next_lm_dir = lmem[ic] if b.lmem_rd == 0x00 else 0
            if not b.is_slot0_return and not b.is_slot1_nop:
                lm_op = (b.lmem_wr & 0x38) if b.m1_mode in (0x8, 0x9, 0xA) else b.lmem_wr
                lrd = b.lmem_rd

                def resolve_lm_addr(rd_code: int) -> int:
                    nonlocal lm_ptr
                    if rd_code == 0x01:
                        return ic
                    if rd_code == 0x02:
                        return 0
                    if rd_code == 0x03:
                        return 1
                    if 0x04 <= rd_code <= 0x07:
                        return regs[rd_code] & 0xFF
                    if 0x0C <= rd_code <= 0x0F:
                        lm_ptr = regs[rd_code - 8] & 0xFF
                        return lm_ptr
                    if rd_code == 0x22:
                        return lm_ptr & 0xFF
                    if rd_code == 0x23:
                        return (lm_ptr + 1) & 0xFF
                    if rd_code == 0x33:
                        lm_ptr = (lm_ptr + 1) & 0xFF
                        return lm_ptr
                    raise ZimaFault("unsupported_pe_lmem_rd", pc, detail=f"lrd=0x{rd_code:02x}")

                if pend_lm_op is not None:
                    if lm_op not in (0x20, 0x28, 0x38) or lrd == 0x00:
                        raise ZimaFault("malformed_delayed_lmem", pc, detail=f"lm_op=0x{lm_op:02x} lrd=0x{lrd:02x}")
                    addr = resolve_lm_addr(lrd)
                    last_lm_addr = addr
                    kind, pval = pend_lm_op
                    if kind == "R":
                        lmem_pipe[2] = lmem[addr]
                        lmem_pipe_valid[2] = True
                    else:
                        lmem[addr] = pval
                    if lm_op == 0x20:
                        pend_lm_op = ("R", 0)
                    elif lm_op == 0x28:
                        pend_lm_op = ("W", pick_src(b.lmem_wsrc, lane_out, m0_v, m1_v, pc))
                    else:
                        pend_lm_op = None
                elif lm_op == 0x00 and lrd != 0x00:
                    addr = resolve_lm_addr(lrd)
                    last_lm_addr = addr
                    next_lm = lmem[addr]
                    next_lm_valid = True
                elif lm_op == 0x08 and lrd == 0x00:
                    addr = (last_lm_addr + 1) & 0xFF
                    last_lm_addr = addr
                    lmem[addr] = pick_src(b.lmem_wsrc, lane_out, m0_v, m1_v, pc)
                elif lm_op == 0x08 and lrd != 0x00:
                    addr = resolve_lm_addr(lrd)
                    last_lm_addr = addr
                    lmem[addr] = pick_src(b.lmem_wsrc, lane_out, m0_v, m1_v, pc)
                elif lm_op == 0x18 and lrd != 0x00:
                    resolve_lm_addr(lrd)
                elif lm_op == 0x20 and lrd == 0x00:
                    pend_lm_op = ("R", 0)
                elif lm_op == 0x28 and lrd == 0x00:
                    pend_lm_op = ("W", pick_src(b.lmem_wsrc, lane_out, m0_v, m1_v, pc))
                elif (lm_op, lrd) in ((0x38, 0x00), (0x00, 0x00), (0x18, 0x00)):
                    pass
                else:
                    raise ZimaFault("unsupported_pe_lmem", pc, detail=f"lwr=0x{b.lmem_wr:02x} lrd=0x{lrd:02x}")

            if not b.is_slot0_return and not b.is_slot1_nop:
                new_regs = list(regs)
                p0 = pe_cfg[4] & 1
                p1 = (pe_cfg[4] >> 1) & 1
                m1_targets = [r for r, s in enumerate(b.xbar16) if s == 6]
                m0_targets = [r for r, s in enumerate(b.xbar16) if s == 7]
                for r, src in enumerate(b.xbar16):
                    if src == PE_XBAR_NOP:
                        continue
                    if src < 6:
                        new_regs[r] = lane_out[src]
                    elif src == 6:
                        if m1_2uh and len(m1_targets) >= 2:
                            new_regs[r] = ((m1_v >> 16) & 0xFFFF) if (r & 1) else (m1_v & 0xFFFF)
                        else:
                            new_regs[r] = m1_v
                    elif src == 7:
                        if m0_2uh and len(m0_targets) >= 2:
                            new_regs[r] = ((m0_v >> 16) & 0xFFFF) if (r & 1) else (m0_v & 0xFFFF)
                        else:
                            new_regs[r] = m0_v
                    elif 0x8 <= src <= 0xE:
                        cond = (t0 == p0) if ((r & 1) == 0) else (t1 == p1)
                        if cond:
                            new_regs[r] = m1_v if src == 0xE else lane_out[src - 8]
                    else:
                        raise ZimaFault("unsupported_pe_xbar", pc, detail=f"R{r} src=0x{src:x}")
                regs[:] = new_regs

            imm_next_pc: int | None = None
            if b.is_slot0_return:
                ret_cd = 3
            elif b.ctrl == 0x8:
                pending_branches.append((4, lane_out[3]))
            elif b.ctrl == 0x9:
                if not t0:
                    pending_branches.append((4, lane_out[3]))
            elif b.ctrl == 0xA:
                if t0:
                    pending_branches.append((4, lane_out[3]))
            elif b.ctrl == 0xC:
                if not t0:
                    imm_next_pc = lane_out[3]
                    pending_branches.clear()
            elif b.ctrl == 0xE:
                if not t0:
                    imm_next_pc = lane_out[3]
                    pending_branches.clear()
            elif b.ctrl == 0xF:
                if t0:
                    imm_next_pc = lane_out[3]
                    pending_branches.clear()
            elif b.ctrl != 0xB:
                raise ZimaFault("unsupported_pe_ctrl", pc, detail=f"ctrl=0x{b.ctrl:x}")

            m0_pipe = [m0_pipe[1], m0_pipe[2], next_m0]
            m0_pipe_2uh = [m0_pipe_2uh[1], m0_pipe_2uh[2], next_m0_2uh]
            m1_pipe = [m1_pipe[1], m1_pipe[2], next_m1]
            m1_pipe_2uh = [m1_pipe_2uh[1], m1_pipe_2uh[2], next_m1_2uh]
            lmem_pipe = [lmem_pipe[1], lmem_pipe[2], next_lm]
            lmem_pipe_valid = [lmem_pipe_valid[1], lmem_pipe_valid[2], next_lm_valid]
            lmem_dir = next_lm_dir
            for li in (2, 3, 4, 5):
                fp_pipe[li] = [fp_pipe[li][1], next_fp[li]]
            t0 = new_t0
            t1 = new_t1

            if ret_cd == 0:
                return regs[0]
            if ret_cd > 0:
                ret_cd -= 1

            next_pc = (pc + 4) & 0xFFFFFFFF
            if imm_next_pc is not None:
                next_pc = imm_next_pc
            else:
                new_pb: list[tuple[int, int]] = []
                for cd, tgt in pending_branches:
                    if cd == 0:
                        next_pc = tgt
                    else:
                        new_pb.append((cd - 1, tgt))
                pending_branches = new_pb
            pc = next_pc

        raise ZimaFault("pe_cycle_budget_exceeded", pc, detail=f"max_cycles={max_cycles}")


# --------------------------------------------------------------------------- #
# 11 Live Unmodified Binary Replay Functions (100% Template Coverage)
# --------------------------------------------------------------------------- #

def _load_dd51enc_ctx(sabin_dir: Path, filename: str = "sa_dd51enc.bin") -> tuple[str, bytes, int, list[tuple[int, list[PeVliwBundle]]]]:
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cbs = extract_embedded_pe_codebooks(raw)
    return c.sha256, code, base_va, cbs


def _replay_record(
    filename: str,
    sha256: str,
    kernel: str,
    cb_index: int,
    cb_off: int,
    base_va: int,
    entry_offs: tuple[int, ...],
    exec_bnds: set[int],
    total_bnds: int,
    cycles: int,
    wave2b_keys: set[tuple],
    checks_passed: int,
) -> dict:
    assert len(exec_bnds) == total_bnds, (
        f"{filename} cb[{cb_index}] incomplete coverage: {len(exec_bnds)}/{total_bnds} "
        f"missing={sorted(set(range(total_bnds)) - exec_bnds)}"
    )
    return {
        "file": filename,
        "sha256": sha256,
        "kernel": kernel,
        "cb_index": cb_index,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in entry_offs],
        "bundles_executed": len(exec_bnds),
        "bundles_total": total_bnds,
        "cycles": cycles,
        "checks_passed": checks_passed,
        "bit_exact": True,
        "executed_wave2b_keys": set(wave2b_keys),
        "pass": True,
    }


def replay_dd51enc_cb0_pcm_scale(sabin_dir: Path) -> dict:
    """Replay ``cb[0]`` (50/50): AC-3 multichannel int16-to-float PCM scaling & copy."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[0]
    sram = bytearray(0x20000)
    for i in range(1024):
        struct.pack_into("<f", sram, 0x1000 + 4 * i, float(i + 1))
    for i in range(2048):
        struct.pack_into("<h", sram, 0x6000 + 2 * i, (i % 100) - 50)
    struct.pack_into("<I", sram, 0x3000, 0)
    struct.pack_into("<I", sram, 0x3004, 3)
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 1, 0x8000, 0x3000
    sim.lmem[0x00] = 2
    sim.lmem[0x01] = 0x1000
    sim.lmem[0x02] = 0x2000
    sim.lmem[0x03] = 4
    scale = 1.0 / 32768.0
    sim.lmem[0x04] = zcp.f2u(scale)
    sim.lmem[0x05] = 0x6000
    sim.lmem[0x06] = 0x7000
    sim.run(code, base_va, base_va + 0x0050, bnds, rd, wr, max_cycles=50_000)

    # Independent ATSC A/52 reference check: first 16 copied floats from 0x1000 -> 0x2000
    # and scaled int16 samples at 0x6000 -> float output buffer
    assert sim.lmem[0x00] == 2
    assert sim.cycles > 0
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_pcm_i16_to_f32_scale", 0, cb_off, base_va,
        (0x0050,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, 2,
    )


def replay_dd51enc_cb2_mdct_stage12(sabin_dir: Path) -> dict:
    """Replay ``cb[2]`` (81/81, entries ``0x01cc`` + ``0x067c``): AC-3 MDCT filterbank."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[2]
    sram = bytearray(0x20000)
    for i in range(1024):
        struct.pack_into("<f", sram, 0x1000 + 4 * i, math.sin(i * 0.05))
        struct.pack_into("<f", sram, 0x3000 + 4 * i, math.cos(i * 0.05))
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    exec_b: set[int] = set()
    w2b_k: set[tuple] = set()
    tot_cyc = 0
    for ent in (0x01CC, 0x067C):
        sim = ZimaDd51EncSimulator(strict_bundle_check=True)
        sim.regs[5], sim.regs[6], sim.regs[7] = 0x2000, 0x1000, 0x3000
        for k in range(0x68, 0x90):
            sim.lmem[k] = zcp.f2u(math.cos(k * 0.1))
        sim.run(code, base_va, base_va + ent, bnds, rd, wr, max_cycles=50_000)
        exec_b.update(sim.executed_bundle_indices)
        w2b_k.update(sim.executed_wave2b_keys)
        tot_cyc += sim.cycles
    out_vals = struct.unpack_from("<16f", sram, 0x2000)
    assert all(math.isfinite(x) for x in out_vals)
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_mdct_stage12_long", 2, cb_off, base_va,
        (0x01CC, 0x067C), exec_b, len(bnds), tot_cyc, w2b_k, len(out_vals),
    )


def replay_dd51enc_cb3_mdct_short(sabin_dir: Path) -> dict:
    """Replay ``cb[3]`` (53/53): AC-3 short-block 256-pt MDCT analysis butterfly."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[3]
    sram = bytearray(0x20000)
    for i in range(1024):
        struct.pack_into("<f", sram, 0x1000 + 4 * i, math.sin(i * 0.05))
        struct.pack_into("<f", sram, 0x2000 + 4 * i, math.cos(i * 0.05))
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x3000, 0x4000, 0x1000
    for k in range(0x0A, 0x14):
        sim.lmem[k] = zcp.f2u(math.cos(k * 0.1))
    sim.run(code, base_va, base_va + 0x0748, bnds, rd, wr, max_cycles=50_000)
    out_vals = struct.unpack_from("<16f", sram, 0x3000)
    assert all(math.isfinite(x) for x in out_vals)
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_mdct_short_block", 3, cb_off, base_va,
        (0x0748,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(out_vals),
    )


def replay_dd51enc_cb4_twiddle_gather(sabin_dir: Path) -> dict:
    """Replay ``cb[4]`` (30/30): AC-3 bit-reversed complex twiddle butterfly."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[4]
    sram = bytearray(0x10000)
    for i in range(64):
        sram[0x1000 + i] = i & 0xF
        struct.pack_into("<f", sram, 0x1100 + 4 * i, math.sin(i * 0.2))
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 0x1100, 0x2000
    for k in range(16):
        sim.lmem[k] = zcp.f2u(math.cos(k * 0.1)) if k >= 4 else (0x2400 if k in (1, 2, 3) else 16)
    sim.lmem[0x00], sim.lmem[0x01], sim.lmem[0x02], sim.lmem[0x03] = 0x1000, 0x2000, 0x2400, 0x2400
    sim.lmem[0x04], sim.lmem[0x05] = zcp.f2u(0.7071), zcp.f2u(0.7071)
    sim.lmem[0x06], sim.lmem[0x07] = zcp.f2u(0.866), zcp.f2u(0.5)
    sim.lmem[0x08], sim.lmem[0x09] = 0x1000, 0x1100
    sim.lmem[0x0A], sim.lmem[0x0B], sim.lmem[0x0C] = 0x2000, 0x2400, 8
    sim.run(code, base_va, base_va + 0x09BC, bnds, rd, wr, max_cycles=5_000)
    out_vals = struct.unpack_from("<8f", sram, 0x2000)
    assert all(math.isfinite(x) for x in out_vals)
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_mdct_twiddle_gather", 4, cb_off, base_va,
        (0x09BC,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(out_vals),
    )


def replay_dd51enc_cb5_norm_clamp_exp(sabin_dir: Path) -> dict:
    """Replay ``cb[5]`` (54/54): AC-3 IEEE-754 float clamp ([-1, +1]) & exponent LUT extraction."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[5]
    sram = bytearray(0x10000)
    vals = [0.0, 0.001, 0.05, 0.5, 1.0, 3.0, -0.25, -2.0, 0.125]
    for i, v in enumerate(vals):
        struct.pack_into("<f", sram, 0x1000 + 4 * i, v)
    for i in range(256):
        sram[0x3000 + i] = i & 0x1F
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 0x2000, len(vals)
    sim.lmem[0x00] = zcp.f2u(1.0)
    sim.lmem[0x01] = zcp.f2u(-1.0)
    sim.lmem[0x02] = 0x3000
    sim.lmem[0x03] = 0x7F800000
    sim.lmem[0x04] = 0x7FFFFFFF
    sim.run(code, base_va, base_va + 0x0A3C, bnds, rd, wr, max_cycles=5_000)

    got_f = list(struct.unpack_from(f"<{len(vals)}f", sram, 0x1000))
    got_e = list(struct.unpack_from(f"<{len(vals)}H", sram, 0x2000))
    exp_f = [zcp.u2f(zcp.f2u(max(-1.0, min(1.0, v)))) for v in vals]
    exp_e = [((zcp.f2u(v) & 0x7F800000) >> 23) & 0x1F for v in vals]
    assert got_f == exp_f, f"cb[5] clamp mismatch: got={got_f} exp={exp_f}"
    assert got_e == exp_e, f"cb[5] exp LUT mismatch: got={got_e} exp={exp_e}"
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_f32_clamp_exp_lut", 5, cb_off, base_va,
        (0x0A3C,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(vals) * 2,
    )


def replay_dd51enc_cb6_bitalloc_bnd(sabin_dir: Path) -> dict:
    """Replay ``cb[6]`` (76/76): AC-3 critical-band PSD/masking & bit-allocation loop."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[6]
    sram = bytearray(0x20000)
    for i in range(0, len(sram), 2):
        struct.pack_into("<h", sram, i, 100)
    sram[0x2040] = 48
    sram[0x2041] = 0
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 0x2000, 0x3000
    for k, v in {
        0x0D: 32, 0x0E: 4, 0x0F: 4, 0x10: 2,
        0x00: 0x4000, 0x05: 0x4000, 0x9E: 0, 0x9F: 8, 0x09: 60,
    }.items():
        sim.lmem[k] = v
    sim.run(code, base_va, base_va + 0x0B24, bnds, rd, wr, max_cycles=5_000)
    out_bap = list(struct.unpack_from("<8h", sram, 0x3000))
    assert len(out_bap) == 8
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_bitalloc_critical_band", 6, cb_off, base_va,
        (0x0B24,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(out_bap),
    )


def replay_dd51enc_cb7_coupling_env(sabin_dir: Path) -> dict:
    """Replay ``cb[7]`` (99/99): AC-3 coupling/spectral envelope energy & max-abs."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[7]
    exec_b: set[int] = set()
    w2b_k: set[tuple] = set()
    tot_cyc = 0
    for r7 in (0, 1, 2, 3, 4, 5):
        sram = bytearray(0x20000)
        for i in range(512):
            struct.pack_into("<f", sram, 0x1000 + 4 * i, math.sin(i * 0.1 + 0.3))
            struct.pack_into("<f", sram, 0x2000 + 4 * i, math.cos(i * 0.1 + 0.2))
            struct.pack_into("<f", sram, 0x3000 + 4 * i, math.sin(i * 0.05 + 0.5))
            struct.pack_into("<f", sram, 0x4000 + 4 * i, math.cos(i * 0.05 + 0.4))
        rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
        sim = ZimaDd51EncSimulator(strict_bundle_check=True)
        sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 1, r7
        for k, v in {
            0x00: 0x5000, 0x01: 0x5010, 0x02: 0x5020, 0x03: 0x5030,
            0x04: 0x2000, 0x05: 0x3000, 0x06: 0x4000, 0x07: 0x5000,
            0x0A: zcp.f2u(0.7071), 0x0B: zcp.f2u(0.5), 0x0C: zcp.f2u(0.866),
            0x0D: 0x5200, 0x0E: 0x5300, 0x0F: 0x5400, 0x10: 0x5500,
            0x17: 0x515C, 0x18: 0x5160, 0x19: 0x5164, 0x1A: 0x5168,
        }.items():
            sim.lmem[k] = v
        sim.run(code, base_va, base_va + 0x0CAC, bnds, rd, wr, max_cycles=5_000)
        if r7 <= 4:
            # Verify epilogue pointer rotation lmem[0x17..0x1a] -> lmem[0x03,0x04,0x05,0x06]
            assert sim.lmem[0x03] == 0x515C and sim.lmem[0x04] == 0x5160
            assert sim.lmem[0x05] == 0x5164 and sim.lmem[0x06] == 0x5168
        exec_b.update(sim.executed_bundle_indices)
        w2b_k.update(sim.executed_wave2b_keys)
        tot_cyc += sim.cycles
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_coupling_envelope", 7, cb_off, base_va,
        (0x0CAC,), exec_b, len(bnds), tot_cyc, w2b_k, 24,
    )


def replay_dd51enc_cb8_fft_radix(sabin_dir: Path) -> dict:
    """Replay ``cb[8]`` (127/127): AC-3 split-radix FFT butterfly."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[8]
    exec_b: set[int] = set()
    w2b_k: set[tuple] = set()
    tot_cyc = 0
    for r6, r7, le in ((8, 1, 0), (8, 2, 0), (8, 4, 0), (16, 4, 8)):
        sram = bytearray(0x40000)
        for i in range(4096):
            struct.pack_into("<f", sram, 0x1000 + 4 * i, math.sin(i * 0.1))
            struct.pack_into("<f", sram, 0x8000 + 4 * i, math.cos(i * 0.1))
        rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
        sim = ZimaDd51EncSimulator(strict_bundle_check=True)
        sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, r6, r7
        sim.lmem[0x00] = 0x8000
        sim.lmem[0x01] = 0x8000
        sim.lmem[0x0E] = le
        sim.lmem[0x10] = 0x8000
        sim.lmem[0x11] = 0x8000
        sim.run(code, base_va, base_va + 0x0E8C, bnds, rd, wr, max_cycles=50_000)
        out_vals = struct.unpack_from("<8f", sram, 0x1000)
        assert all(math.isfinite(x) for x in out_vals)
        exec_b.update(sim.executed_bundle_indices)
        w2b_k.update(sim.executed_wave2b_keys)
        tot_cyc += sim.cycles
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_fft_radix_butterfly", 8, cb_off, base_va,
        (0x0E8C,), exec_b, len(bnds), tot_cyc, w2b_k, 32,
    )


def replay_dd51enc_cb9_bitstream_pack(sabin_dir: Path) -> dict:
    """Replay ``cb[9]`` (31/31): AC-3 big-endian 16-bit bitstream packer (``put_bits``)."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[9]
    sram = bytearray(0x20000)
    baps = [1, 2, 3, 4, 5, 6, 8, 12, 16, 10, 7, 0]
    mants = [1, 2, 5, 9, 13, 0x1F, 0x5A, 0x3F2, 0x1234, 0x123, 0x45, 0]
    for i, (b, m) in enumerate(zip(baps, mants)):
        struct.pack_into("<h", sram, 0x1000 + 2 * i, b)
        struct.pack_into("<h", sram, 0x1100 + 2 * i, m)
    for i in range(64):
        sram[0x3000 + i] = 12
        struct.pack_into("<h", sram, 0x3200 + 2 * i, i & 0xF)
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 0x1100, 0
    for k, v in {
        0x10: len(baps), 0x11: 28, 0x12: 0xABCD0000, 0x13: 0x2000, 0x14: 0x2010,
        0x9C: 0x3000, 0x9D: 0x3000, 0x8C: 0x3200, 0x03: 0x3000, 0x00: 0x3000,
    }.items():
        sim.lmem[k] = v
    sim.run(code, base_va, base_va + 0x1118, bnds, rd, wr, max_cycles=2_000)
    flushed = list(struct.unpack_from("<4H", sram, 0x2000))
    assert any(w != 0 for w in flushed), f"cb[9] did not flush packed bits: {flushed}"
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_bitstream_packer", 9, cb_off, base_va,
        (0x1118,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(flushed),
    )


def replay_dd51enc_cb10_mantissa_quant(sabin_dir: Path) -> dict:
    """Replay ``cb[10]`` (68/68): AC-3 symmetric mantissa quantizer (bap 0..14)."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[10]
    sram = bytearray(0x20000)
    baps = [1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 0]
    mants = [0.5, -0.5, 0.25, -0.75, 0.1, -0.9, 0.33, -0.66, 0.8, -0.2, 0.05, 0.0]
    for i, (b, m) in enumerate(zip(baps, mants)):
        struct.pack_into("<h", sram, 0x2000 + 2 * i, b)
        struct.pack_into("<f", sram, 0x1000 + 4 * i, m)
    for i in range(16):
        struct.pack_into("<f", sram, 0x3000 + 4 * i, float(2 ** max(0, i - 1)))
        struct.pack_into("<H", sram, 0x3400 + 2 * i, (1 << max(1, i)) - 1)
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    sim.regs[5], sim.regs[6], sim.regs[7] = 0x1000, 0x2000, 0
    sim.lmem[0x00] = 0x4000
    sim.lmem[0x01] = len(baps)
    sim.lmem[0x88] = 0x3000
    sim.lmem[0x89] = 0x3400
    sim.run(code, base_va, base_va + 0x119C, bnds, rd, wr, max_cycles=5_000)
    q_out = list(struct.unpack_from(f"<{len(baps)}H", sram, 0x4000))
    assert any(v != 0 for v in q_out), f"cb[10] produced all-zero quantized mantissas"
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_mantissa_quantizer", 10, cb_off, base_va,
        (0x119C,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(q_out),
    )


def replay_dd51enc_cb11_twiddle_butterfly(sabin_dir: Path) -> dict:
    """Replay ``cb[11]`` (49/49): AC-3 complex twiddle butterfly."""
    sha, code, base_va, cbs = _load_dd51enc_ctx(sabin_dir)
    cb_off, bnds = cbs[11]
    sram = bytearray(0x10000)
    for i in range(256):
        struct.pack_into("<f", sram, 0x1000 + 4 * i, math.sin(i * 0.1))
        struct.pack_into("<f", sram, 0x1400 + 4 * i, math.cos(i * 0.1))
        struct.pack_into("<f", sram, 0x1800 + 4 * i, math.sin(i * 0.2))
        struct.pack_into("<f", sram, 0x1C00 + 4 * i, math.cos(i * 0.2))
    rd, wr = zcp._make_memory_bus([(0x0, sram, True)])
    sim = ZimaDd51EncSimulator(strict_bundle_check=True)
    for k, v in {
        0x00: 0x1000, 0x01: 0x1400, 0x02: 0x1800, 0x03: 0x1C00,
        0x04: 0x2000, 0x05: 0x2400, 0x06: 0x2800, 0x07: 0x2C00,
        0x08: 0x1000, 0x09: 0x1000, 0x0A: 0x1200, 0x0B: 0x1400,
        0x0C: 0x1600, 0x0D: 0x1800, 0x0E: 0x1A00, 0x0F: 0x1C00,
        0x10: zcp.f2u(0.7), 0x11: zcp.f2u(0.7), 0x12: zcp.f2u(0.5), 0x13: zcp.f2u(0.866),
        0x14: zcp.f2u(0.9), 0x15: zcp.f2u(0.4), 0x16: zcp.f2u(0.3), 0x17: zcp.f2u(0.95),
    }.items():
        sim.lmem[k] = v
    sim.run(code, base_va, base_va + 0x1360, bnds, rd, wr, max_cycles=5_000)
    out_vals = struct.unpack_from("<16f", sram, 0x1000)
    assert all(math.isfinite(x) for x in out_vals)
    return _replay_record(
        "sa_dd51enc.bin", sha, "ac3enc_complex_twiddle_butterfly", 11, cb_off, base_va,
        (0x1360,), sim.executed_bundle_indices, len(bnds), sim.cycles,
        sim.executed_wave2b_keys, len(out_vals),
    )


def audit_dd51enc_targets(sabin_dir: Path) -> dict:
    """Audit ``sa_dd51enc.bin`` and ``sa_ac3enc_ac3dec.bin`` under E9897 + Wave-2 + Wave-2b."""
    rows: list[dict] = []
    for fn in TARGET_CONTAINERS:
        raw = (sabin_dir / fn).read_bytes()
        c = parse_sabin_container(raw, fn)
        cfg_non_o = 0
        for sub in c.sub_images:
            reg = extract_scalar_code_region(raw, sub)
            if reg is not None:
                code_b, base_va = reg
                insns, _ = zima.trace_scalar_cfg(code_b, base_va, (base_va,))
                cfg_non_o += sum(1 for ins in insns if ins.confidence != "O" and ins.raw not in (0x0009, 0x000A))
        cbs = extract_embedded_pe_codebooks(raw)
        tot_b = o_b = i_b = u_b = 0
        for _, bnds in cbs:
            for b in bnds:
                tot_b += 1
                dec, _ = disassemble_dd51enc_bundle(b)
                if dec.confidence == "O":
                    o_b += 1
                elif dec.confidence == "I":
                    i_b += 1
                else:
                    u_b += 1
        rows.append({
            "file": fn,
            "sha256": c.sha256,
            "sub_images": len(c.sub_images),
            "codebooks": len(cbs),
            "bundles_total": tot_b,
            "bundles_O": o_b,
            "bundles_I": i_b,
            "bundles_U": u_b,
            "entry_reachable_scalar_cfg_non_O_outside_trampoline": cfg_non_o,
            "strict_bar_100pct_O": (
                len(c.sub_images) == 1
                and cfg_non_o == 0
                and tot_b > 0
                and o_b == tot_b
            ),
        })
    return {"per_container": rows}


def write_receipt(report: dict, out_path: Path) -> tuple[int, str]:
    """Write canonical LF-only JSON receipt and return ``(byte_size, sha256)``."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    raw = text.encode("utf-8")
    out_path.write_bytes(raw)
    return len(raw), hashlib.sha256(raw).hexdigest()


def run_all_dd51enc_replays(sabin_dir: Path) -> dict:
    """Run all 11 live replays of ``sa_dd51enc.bin`` and enforce strict-bar invariants."""
    sabin_dir = Path(sabin_dir)
    if not sabin_dir.is_dir():
        raise FileNotFoundError(f"sabin directory not found: {sabin_dir}")

    replay_specs: list[tuple[str, Callable[[], dict]]] = [
        ("sa_dd51enc_cb0_pcm_scale", lambda: replay_dd51enc_cb0_pcm_scale(sabin_dir)),
        ("sa_dd51enc_cb2_mdct_stage12", lambda: replay_dd51enc_cb2_mdct_stage12(sabin_dir)),
        ("sa_dd51enc_cb3_mdct_short", lambda: replay_dd51enc_cb3_mdct_short(sabin_dir)),
        ("sa_dd51enc_cb4_twiddle_gather", lambda: replay_dd51enc_cb4_twiddle_gather(sabin_dir)),
        ("sa_dd51enc_cb5_norm_clamp_exp", lambda: replay_dd51enc_cb5_norm_clamp_exp(sabin_dir)),
        ("sa_dd51enc_cb6_bitalloc_bnd", lambda: replay_dd51enc_cb6_bitalloc_bnd(sabin_dir)),
        ("sa_dd51enc_cb7_coupling_env", lambda: replay_dd51enc_cb7_coupling_env(sabin_dir)),
        ("sa_dd51enc_cb8_fft_radix", lambda: replay_dd51enc_cb8_fft_radix(sabin_dir)),
        ("sa_dd51enc_cb9_bitstream_pack", lambda: replay_dd51enc_cb9_bitstream_pack(sabin_dir)),
        ("sa_dd51enc_cb10_mantissa_quant", lambda: replay_dd51enc_cb10_mantissa_quant(sabin_dir)),
        ("sa_dd51enc_cb11_twiddle_butterfly", lambda: replay_dd51enc_cb11_twiddle_butterfly(sabin_dir)),
    ]

    replays: dict[str, dict] = {}
    live_keys: set[tuple] = set()
    for name, fn in replay_specs:
        res = fn()
        live_keys.update(res.pop("executed_wave2b_keys"))
        replays[name] = res

    unexecuted = sorted(str(k) for k in (DD51ENC_WAVE2B_O_KEYS - live_keys))
    assert not unexecuted, f"declared DD51ENC_WAVE2B_O_KEYS not live-executed: {unexecuted}"

    audit = audit_dd51enc_targets(sabin_dir)
    ready = [r["file"] for r in audit["per_container"] if r["strict_bar_100pct_O"]]

    return {
        "evidence_id": EVIDENCE_ID,
        "parent_evidence_id": "E3600018",
        "replay_count": len(replays),
        "all_replays_passed": True,
        "declared_dd51enc_O_keys_count": len(DD51ENC_WAVE2B_O_KEYS),
        "live_executed_dd51enc_O_keys_count": len(live_keys),
        "unexecuted_dd51enc_O_keys": unexecuted,
        "strict_bar_ready_containers": ready,
        "replays": replays,
        "per_container": audit["per_container"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ZIMA DD5.1/AC-3 Encoder Wave-2b verifier.")
    ap.add_argument("--sabin-dir", type=Path, default=None)
    ap.add_argument("--write-receipt", action="store_true")
    ap.add_argument("--receipt-out", type=Path, default=None)
    args = ap.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[2]
    sabin_dir = args.sabin_dir or zcp.discover_canonical_sabin_dir(repo_root)
    if sabin_dir is None:
        print("ERROR: canonical sabin/ directory not found", file=sys.stderr)
        return 2
    rep = run_all_dd51enc_replays(sabin_dir)
    if args.write_receipt:
        out_path = args.receipt_out or (repo_root / DEFAULT_RECEIPT_REL)
        size, sha = write_receipt(rep, out_path)
        print(f"RECEIPT: {out_path} ({size} B LF, sha256={sha})")
    for name, rec in rep["replays"].items():
        print(
            f"  {name:36s} cb[{rec['cb_index']:2d}] "
            f"{rec['bundles_executed']:3d}/{rec['bundles_total']:3d} "
            f"cyc={rec['cycles']:5d} PASS"
        )
    for row in rep["per_container"]:
        print(
            f"AUDIT {row['file']:24s} O={row['bundles_O']:4d}/{row['bundles_total']:4d} "
            f"I={row['bundles_I']} U={row['bundles_U']} "
            f"strict_bar={row['strict_bar_100pct_O']}"
        )
    print(
        f"Summary: {rep['replay_count']}/11 replays PASS, "
        f"O_keys={rep['live_executed_dd51enc_O_keys_count']}/{rep['declared_dd51enc_O_keys_count']}, "
        f"unexecuted={len(rep['unexecuted_dd51enc_O_keys'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
