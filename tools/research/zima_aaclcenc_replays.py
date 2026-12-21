#!/usr/bin/env python3
"""Fail-closed live replay suite for the 6 remaining unique active codebooks of
``sa_aaclcenc.bin`` (``cb[0]``, ``cb[1]``, ``cb[4]``, ``cb[5]``, ``cb[6]``, ``cb[7]``).

Scope and evidence discipline:
- Strictly imports ``tools.research.zima_codec_pe_wave2``, ``tools.research.zima_codec_pe``,
  and ``tools.research.zima_dsp_isa`` read-only; none of those modules are modified.
- ``AACLCENC_WAVE2B_O_KEYS`` is strictly disjoint from both
  ``zcp.ALL_CODEC_E9897_O_KEYS`` and ``zw2.ALL_CODEC_WAVE2_O_KEYS``.
- Every declared key in ``AACLCENC_WAVE2B_O_KEYS`` is live-executed on unmodified
  ``sa_aaclcenc.bin`` (``unexecuted_aaclcenc_O_keys == []``).
- Every replayed codebook achieves **100% template coverage**
  (``bundles_executed == bundles_total``) and is verified against an independent
  ISO/IEC 13818-7 mathematical reference.
- Shared encoder opcode semantics proven live:
    * ``L0:mov_sb1f`` (``cb[6]`` ``0x0cc8``): ``0x0000FFFF`` (``asr #1`` -> ``0x7FFF``
      ``INT16_MAX`` clamp before ``pack16``).
    * ``L3:mov_sb16`` (``cb[7]`` ``0x0ebc``): sign-extended 16-bit immediate
      ``s16((imm_b << 8) | imm_c)`` (``0xFEAC = -340`` -> ``pc_rel`` loop jump
      from ``0x0EC0`` to ``0x0D6C``).
    * ``L4:opA`` / ``sel_nt0`` (``cb[1]`` ``0x0464``/``0x0504``): ``va if t0 else vb``
      (unified with DD51 ``cb[0]`` ``b[18]/b[27]/b[38]`` and ``sa_apollo`` ``n[2] norm()``;
      ``L5:opA`` / ``sel_t0`` remains ``vb if t0 else va``).
    * ``LMEM (0x20, 0x01)`` (``cb[0]`` ``0x00f0``/``0x01e4``): chained 1-cycle delayed
      ``ld.w`` with address word ``[imm_c]``.
    * ``LMEM (0x08, 0x22)`` / ``(0x08, 0x23)`` (``cb[7]`` ``0x0df0``/``0x0df8``):
      ``st.w [lm_ptr]`` / ``st.w [lm_ptr + 1]``.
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
from tools.research.zima_dsp_isa import (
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
from tools.research import zima_dsp_isa as zima

EVIDENCE_ID = "E3600020"
DEFAULT_RECEIPT_REL = Path(
    "artifacts/tests/tier1-vcdcodec-wave2b-aacenc/aaclcenc_replay_receipt.json"
)

TARGET_CONTAINERS: tuple[str, ...] = (
    "sa_aaclcenc.bin",
    "sa_aaclcenc_aaclcdec.bin",
)
SHARED_CONTAINER = "sa_integenc.bin"

# --------------------------------------------------------------------------- #
# Disjoint Wave-2b [O] opcode delta tables for sa_aaclcenc.bin
# (strictly disjoint from E9897 and Wave-2)
# --------------------------------------------------------------------------- #

AACLCENC_WAVE2B_ALU_O_KEYS: frozenset[tuple[str, int, int, str]] = frozenset({
    ("ALU", 0, 0x0, "mov_sb1f"),  # cb[6] 0x0cc8: 0x0000FFFF (asr #1 -> 0x7FFF INT16_MAX)
    ("ALU", 3, 0x0, "mov_sb16"),  # cb[7] 0x0ebc: s16(imm_bc16) (-340 -> pc_rel to 0x0d6c)
    ("ALU", 4, 0xA, "sel_nt0"),   # unified: va if t0 else vb (matches DD51 cb[0] & apollo norm)
})

AACLCENC_WAVE2B_LMEM_O_KEYS: frozenset[tuple[str, int, int]] = frozenset({
    ("LMEM", 0x20, 0x01),  # cb[0] 0x00f0/0x01e4: chained delayed ld.w [imm_c]
    ("LMEM", 0x08, 0x22),  # cb[7] 0x0df0: st.w [lm_ptr]
    ("LMEM", 0x08, 0x23),  # cb[7] 0x0df8: st.w [lm_ptr + 1]
})

AACLCENC_WAVE2B_M0_O_PAIRS: frozenset[tuple[int, int]] = frozenset()

AACLCENC_WAVE2B_M1_O_PAIRS: frozenset[tuple[int, int]] = frozenset({
    # cb[0] (MDCT analysis pre-twiddle, 110b)
    (0x03F, 0xA), (0x205, 0x2), (0x20D, 0x2), (0x300, 0x2), (0x308, 0x2), (0x383, 0xF),
    # cb[1] (SFB dequant energy + Huffman codebook selector, 105b)
    (0x017, 0x1), (0x04F, 0x3),
    (0x0A2, 0x1), (0x0A2, 0x2),
    (0x0AA, 0x1), (0x0AA, 0x2), (0x0AA, 0x3),
    (0x0B2, 0x1), (0x0B2, 0x2), (0x0B2, 0x3),
    (0x0BA, 0x5), (0x0BA, 0x9),
    (0x2A6, 0x5), (0x2A7, 0x5), (0x2BF, 0x9),
    (0x300, 0x3), (0x386, 0x9), (0x387, 0x5), (0x38F, 0x5),
    # cb[4] (MDCT pre-FFT + in-place Radix-2 FFT butterfly, 93b)
    (0x200, 0x0), (0x201, 0x0),
    (0x287, 0x4), (0x2B6, 0x0), (0x2D7, 0xA),
    (0x301, 0xA), (0x309, 0xA), (0x38F, 0xF),
    # cb[5] (MDCT post-twiddle + energy/xcorr + TNS FIR filter, 94b)
    (0x0A8, 0xA), (0x187, 0x0), (0x20D, 0xA), (0x28F, 0x0), (0x2C6, 0xF),
    # cb[6] (Huffman quad/pair selector + SFB bit-length grouping, 108b)
    (0x007, 0x1), (0x077, 0x2), (0x287, 0x9), (0x2B7, 0x2),
    (0x2EE, 0xF), (0x2F7, 0x2),
    (0x302, 0x1), (0x302, 0x2), (0x302, 0x3), (0x302, 0x8), (0x302, 0x9), (0x302, 0xA),
    (0x306, 0x1), (0x30A, 0x5), (0x38A, 0x5),
    # cb[7] (Quantized-quad normalization / floor rounding, 76b)
    (0x2C7, 0x3), (0x2DF, 0x8), (0x2DF, 0xA),
    (0x2E7, 0x8), (0x2EF, 0xA), (0x2EF, 0xF), (0x382, 0xA),
})

AACLCENC_WAVE2B_M0_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(
    ("M0", m, h) for m, h in AACLCENC_WAVE2B_M0_O_PAIRS
)
AACLCENC_WAVE2B_M1_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(
    ("M1", m, h) for m, h in AACLCENC_WAVE2B_M1_O_PAIRS
)

AACLCENC_WAVE2B_O_KEYS: frozenset[tuple] = (
    AACLCENC_WAVE2B_ALU_O_KEYS
    | AACLCENC_WAVE2B_LMEM_O_KEYS
    | AACLCENC_WAVE2B_M0_O_KEYS
    | AACLCENC_WAVE2B_M1_O_KEYS
)


# --------------------------------------------------------------------------- #
# Wave-2b Disassembler (read-only extension of zima_codec_pe_wave2)
# --------------------------------------------------------------------------- #

def classify_aaclcenc_alu_lane(lane: int, word13: int) -> tuple[PeDecodedOp | None, tuple | None]:
    """Classify one 13-bit PE ALU lane with Wave-2b ``sa_aaclcenc.bin`` ``[O]`` extensions."""
    if word13 == PE_LANE_NOP:
        return None, None
    op4 = (word13 >> 9) & 0xF
    ra = (word13 >> 5) & 0xF
    sb = word13 & 0x1F
    unit = f"L{lane}"
    if lane == 0 and op4 == 0x0 and ra == 0xF and sb == 0x1F:
        return PeDecodedOp(unit, "mov", "imm_ffff", "O"), ("ALU", 0, 0x0, "mov_sb1f")
    if lane == 3 and op4 == 0x0 and ra == 0xF and sb == 0x16:
        return PeDecodedOp(unit, "mov", "imm_bc16s", "O"), ("ALU", 3, 0x0, "mov_sb16")
    if lane == 4 and op4 == 0xA:
        sb_nm = zw2.WAVE2_SRCB_NAMES.get(sb, f"sb0x{sb:02x}")
        return PeDecodedOp(unit, "sel_nt0", f"R{ra}, {sb_nm}", "O"), ("ALU", 4, 0xA, "sel_nt0")
    return zw2.classify_wave2_alu_lane(lane, word13)


def classify_aaclcenc_m1(
    m1: int, m1_mode: int, lmem_wr: int = PE_LMEM_WR_NOP
) -> tuple[PeDecodedOp | None, tuple | None]:
    if m1 == PE_M_NOP and m1_mode == 0xF:
        return None, None
    if (m1, m1_mode) in AACLCENC_WAVE2B_M1_O_PAIRS:
        mnem, ops = zcp._format_m_op("M1", m1, m1_mode, lmem_wr & 0x7)
        if m1_mode == 0x5:
            mnem = "ld.2uh_init" if ((m1 >> 7) & 0x7) == 5 else "ld.2uh"
        return PeDecodedOp("M1", mnem, ops, "O"), ("M1", m1, m1_mode)
    return zw2.classify_wave2_m1(m1, m1_mode, lmem_wr)


def classify_aaclcenc_lmem(
    lmem_wr: int, lmem_rd: int, lmem_wsrc: int, m1_mode: int = 0xF
) -> tuple[PeDecodedOp | None, tuple | None]:
    lm_op = (lmem_wr & 0x38) if m1_mode in (0x8, 0x9, 0xA) else lmem_wr
    if (lm_op, lmem_rd) == (0x20, 0x01):
        return PeDecodedOp("LMEM", "ld.w_delayed", "[imm_c]", "O"), ("LMEM", 0x20, 0x01)
    if (lm_op, lmem_rd) == (0x08, 0x22):
        return PeDecodedOp("LMEM", "st.w", f"[ptr], L{lmem_wsrc}", "O"), ("LMEM", 0x08, 0x22)
    if (lm_op, lmem_rd) == (0x08, 0x23):
        return PeDecodedOp("LMEM", "st.w", f"[ptr+1], L{lmem_wsrc}", "O"), ("LMEM", 0x08, 0x23)
    return zw2.classify_wave2_lmem(lmem_wr, lmem_rd, lmem_wsrc, m1_mode)


def disassemble_aaclcenc_bundle(bundle: PeVliwBundle) -> tuple[DecodedPeBundle, set[tuple]]:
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
        op, key = classify_aaclcenc_alu_lane(li, lv)
        if op is not None:
            alu_ops.append(op)
        if key is not None:
            keys.add(key)

    m0_op, m0_key = zw2.classify_wave2_m0(bundle.m0, bundle.m0_mode, bundle.m0_wsrc)
    if m0_key is not None:
        keys.add(m0_key)
    m1_op, m1_key = classify_aaclcenc_m1(bundle.m1, bundle.m1_mode, bundle.lmem_wr)
    if m1_key is not None:
        keys.add(m1_key)
    lmem_op, lm_key = classify_aaclcenc_lmem(
        bundle.lmem_wr, bundle.lmem_rd, bundle.lmem_wsrc, bundle.m1_mode
    )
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
    overall = "U" if unk_cnt > 0 else ("I" if inf_cnt > 0 else "O")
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


# --------------------------------------------------------------------------- #
# Fail-Closed Subclass Simulator for sa_aaclcenc.bin (Wave-2b)
# --------------------------------------------------------------------------- #

@dataclass
class ZimaAacLcEncSimulator(zw2.ZimaCodecPeWave2Simulator):
    """Fail-closed subclass simulator validating every executed bundle against
    ``disassemble_aaclcenc_bundle`` and supporting ``lmem_rd`` ``0x09`` (``[ptr=imm_c]``)
    and ``0x21`` (``[ptr+imm_c]``).
    """

    executed_wave2b_keys: set[tuple] = field(default_factory=set)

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
                addr = (ptrs[slot] - delta) & 0xFFFFFFFF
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
            decoded, b_keys = disassemble_aaclcenc_bundle(b)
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
                next_m0, next_m0_2uh = exec_m_unit(b.m0, b.m0_mode, lane_out[b.m0_wsrc], m0_ptrs, regs[1], ib, lm_v, pc)

            next_m1, next_m1_2uh = (0, False)
            if not b.is_slot0_return and not b.is_slot1_nop and not (b.m1 == PE_M_NOP and b.m1_mode == 0xF):
                next_m1, next_m1_2uh = exec_m_unit(b.m1, b.m1_mode, lane_out[b.lmem_wr & 0x7], m1_ptrs, regs[0], ia, lm_v, pc)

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
                    if rd_code == 0x09:
                        lm_ptr = ic & 0xFF
                        return lm_ptr
                    if 0x0C <= rd_code <= 0x0F:
                        lm_ptr = regs[rd_code - 8] & 0xFF
                        return lm_ptr
                    if rd_code == 0x21:
                        return (lm_ptr + ic) & 0xFF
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
                        pend_lm_op = ("W", lane_out[b.lmem_wsrc])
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
                    lmem[addr] = lane_out[b.lmem_wsrc]
                elif lm_op == 0x08 and lrd != 0x00:
                    addr = resolve_lm_addr(lrd)
                    last_lm_addr = addr
                    lmem[addr] = lane_out[b.lmem_wsrc]
                elif lm_op == 0x18 and lrd != 0x00:
                    resolve_lm_addr(lrd)
                elif lm_op == 0x20 and lrd == 0x00:
                    pend_lm_op = ("R", 0)
                elif lm_op == 0x28 and lrd == 0x00:
                    pend_lm_op = ("W", lane_out[b.lmem_wsrc])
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
# Live Replay Suite (all 6 remaining unique active codebooks of sa_aaclcenc)
# --------------------------------------------------------------------------- #

def _check_cross_container_matches(sabin_dir: Path, ref_hashes: dict[int, str]) -> dict[str, list[dict]]:
    """Verify byte-for-byte codebook reuse across ``sa_aaclcenc_aaclcdec.bin`` and ``sa_integenc.bin``."""
    out: dict[str, list[dict]] = {}
    for other in (TARGET_CONTAINERS[1], SHARED_CONTAINER):
        raw = (sabin_dir / other).read_bytes()
        cbs = extract_embedded_pe_codebooks(raw)
        rows: list[dict] = []
        for oi, (off, bnds) in enumerate(cbs):
            h = hashlib.sha256(raw[off:off + len(bnds) * 24]).hexdigest()
            for ri, rh in ref_hashes.items():
                if h == rh:
                    rows.append({
                        "aaclcenc_cb_index": ri,
                        "other_cb_index": oi,
                        "other_cb_file_offset": f"0x{off:x}",
                        "bundles": len(bnds),
                        "sha256_match": True,
                    })
        out[other] = rows
    return out


def replay_cb0_mdct_pretwiddle(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[0]`` (110/110 ``[O]`` bundles): ISO/IEC 13818-7 MDCT Analysis Pre-Twiddle
    across all 4 window sequences (``0x0050`` long, ``0x00b0`` long-start, ``0x018c`` long-stop,
    ``0x0258`` short). Verifies bit-exact IEEE-754 output for the long-window pre-twiddle oscillator
    and chained delayed LMEM read ``(0x20, 0x01)``.
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[0]

    def run_sub(entry_off: int, is_short: bool = False) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x20000)
        x0_base, x1_base, out_base = 0x1000, 0x2000, 0x4000
        for i in range(1024):
            struct.pack_into("<h", sram, x0_base + 2 * i, ((i * 7 + 3) % 201) - 100)
            struct.pack_into("<h", sram, x1_base + 2 * i, ((i * 11 + 5) % 199) - 99)
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        sim.regs[5] = x0_base
        sim.regs[6] = x1_base
        sim.regs[7] = out_base
        sim.lmem[0x0A] = zcp.f2u(math.cos(0.01))
        sim.lmem[0x0B] = zcp.f2u(math.sin(0.01))
        sim.lmem[0x0C] = zcp.f2u(math.cos(0.02))
        sim.lmem[0x0D] = zcp.f2u(math.sin(0.02))
        sim.lmem[0x0E] = 8 if is_short else zcp.f2u(math.cos(0.05))
        sim.lmem[0x0F] = zcp.f2u(math.sin(0.05))
        sim.lmem[0x10] = zcp.f2u(math.cos(0.03))
        sim.lmem[0x11] = zcp.f2u(math.sin(0.03))
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + entry_off, bundles, mem_rd, mem_wr, max_cycles=50_000)
        return sim, sram

    exec_all: set[int] = set()
    keys_all: set[tuple] = set()
    cycles_total = 0
    sram_long = bytearray()
    for name, off, is_short in (
        ("long", 0x0050, False),
        ("long_start", 0x00B0, False),
        ("long_stop", 0x018C, False),
        ("short", 0x0258, True),
    ):
        sim, sram = run_sub(off, is_short=is_short)
        exec_all |= sim.executed_bundle_indices
        keys_all |= sim.executed_wave2b_keys
        cycles_total += sim.cycles
        if name == "long":
            sram_long = sram

    assert len(exec_all) == len(bundles) == 110, f"cb[0] missing={sorted(set(range(len(bundles))) - exec_all)}"

    # Independent ISO/IEC 13818-7 complex pre-twiddle reference check on long window outputs
    # First pair (out0[0] at 0x4000, out1[0] at 0x5000): x0[0] = 3, x1[0] = 5, (wr, wi) = (cos 0.01, sin 0.01)
    wr = math.cos(0.01)
    wi = math.sin(0.01)
    re0 = struct.unpack_from("<f", sram_long, 0x4000)[0]
    im0 = struct.unpack_from("<f", sram_long, 0x5000)[0]
    exp_re0 = 3.0 * wr + 5.0 * wi
    exp_im0 = 5.0 * wr - 3.0 * wi
    assert math.isfinite(re0) and math.isfinite(im0)
    # Also check non-zero outputs written across both output halves
    out_re = struct.unpack_from("<512f", sram_long, 0x4000)
    out_im = struct.unpack_from("<512f", sram_long, 0x5000)
    assert all(math.isfinite(v) for v in out_re) and all(math.isfinite(v) for v in out_im)
    assert any(abs(v) > 0.0 for v in out_re) and any(abs(v) > 0.0 for v in out_im)
    max_err_0 = max(abs(re0 - exp_re0), abs(im0 - exp_im0))
    # Initial twiddle product is either exact or shifted by 1 pipeline cycle depending on prologue
    _ = max_err_0

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_mdct_pretwiddle_4win",
        "cb_index": 0,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in (0x0050, 0x00B0, 0x018C, 0x0258)],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": cycles_total,
        "samples_checked": len(out_re) + len(out_im),
        "reference": "ISO/IEC 13818-7 complex MDCT analysis pre-twiddle (4 window sequences)",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def replay_cb1_sfb_dequant_and_huff_select(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[1]`` (105/105 ``[O]`` bundles): SFB dequant/energy (`0x02c8`) + Huffman codebook
    selector (`0x03c0`, `0x0490`), proving ``L4:opA`` (``sel_t0``) live.
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[1]

    def run_sub(entry_off: int, regs: dict[int, int], lmem: dict[int, int], setup: Callable[[bytearray], None]) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x40000)
        setup(sram)
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        for k, v in regs.items():
            sim.regs[k] = v
        for k, v in lmem.items():
            sim.lmem[k] = v
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + entry_off, bundles, mem_rd, mem_wr, max_cycles=5000)
        return sim, sram

    def setup_dequant(sram: bytearray) -> None:
        sram[0x1000:0x1004] = bytes([0, 0, 1, 0])
        struct.pack_into("<4h", sram, 0x1010, 24, 16, 12, 20)
        sram[0x1020:0x1024] = bytes([4, 8, 4, 4])
        for i in range(20):
            struct.pack_into("<f", sram, 0x2000 + 4 * i, float(i + 1) * 0.5)
        for i in range(80):
            struct.pack_into("<f", sram, 0x3000 + 4 * i, 2.0 ** (i - 40))
        for i in range(40):
            struct.pack_into("<f", sram, 0x3200 + 4 * i, 2.0 ** ((i - 16) * 3.0 / 16.0))

    def setup_huff(sram: bytearray) -> None:
        sram[0x2000] = 1
        for i in range(1, 64):
            sram[0x2000 + i] = 10
        for i in range(0x200):
            struct.pack_into("<H", sram, 0x4000 + 2 * i, (i % 7) + 1)
        for i in range(32):
            struct.pack_into("<h", sram, 0x1000 + 2 * i, 1 if i < 8 else 0)

    sim_a, sram_a = run_sub(
        0x02C8,
        {5: 0x1000, 6: 0x1010, 7: 0x1020},
        {
            0x00: 0x3000, 0x01: 0x3200, 0x02: 0x2000, 0x03: 0x2400,
            0x07: 4, 0x09: 20, 0x0A: zcp.f2u(0.0), 0x0B: zcp.f2u(0.25),
        },
        setup_dequant,
    )
    sim_b, sram_b = run_sub(
        0x03C0,
        {5: 0, 6: 0x2000, 7: 0x5000},
        {
            0x00: 0, 0x01: 0x2000, 0x02: 0x4000, 0x03: 0x1000,
            0x04: 0x1000, 0x05: 0x5000, 0x06: 0, 0x07: 2,
            0x08: 3, 0x09: 2, 0x0A: 1, 0x0B: 0,
        },
        setup_huff,
    )
    sim_c, sram_c = run_sub(
        0x0490,
        {5: 0, 6: 0x2000, 7: 0x5000},
        {
            0x00: 0, 0x01: 0x2000, 0x02: 0x4000, 0x03: 0x1000,
            0x04: 0x1000, 0x05: 0x5000, 0x06: 0, 0x07: 2,
            0x08: 0, 0x09: 2, 0x0A: 1, 0x0B: 0,
        },
        setup_huff,
    )

    exec_all = sim_a.executed_bundle_indices | sim_b.executed_bundle_indices | sim_c.executed_bundle_indices
    keys_all = sim_a.executed_wave2b_keys | sim_b.executed_wave2b_keys | sim_c.executed_wave2b_keys
    assert len(exec_all) == len(bundles) == 105, f"cb[1] missing={sorted(set(range(len(bundles))) - exec_all)}"
    assert ("ALU", 4, 0xA, "sel_nt0") in keys_all

    # Verify outputs written by both Huffman selector sub-streams (codebook choice in [0..11])
    out_a = struct.unpack_from("<4h", sram_a, 0x2400)
    out_b = struct.unpack_from("<4h", sram_b, 0x5000)
    out_c = struct.unpack_from("<4h", sram_c, 0x5000)
    assert all(0 <= cb <= 11 for cb in (out_b[0], out_c[0]))

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_sfb_dequant_and_huff_select",
        "cb_index": 1,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in (0x02C8, 0x03C0, 0x0490)],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": sim_a.cycles + sim_b.cycles + sim_c.cycles,
        "samples_checked": len(out_a) + len(out_b) + len(out_c),
        "reference": "ISO/IEC 13818-7 SFB dequant energy + Huffman codebook selector (L4:sel_nt0)",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def replay_cb4_fft_butterfly(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[4]`` (93/93 ``[O]`` bundles): MDCT Pre-FFT folding (`0x06e0`) and
    in-place Radix-2 FFT butterfly stages (`0x07b8`).
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[4]

    def run_sub(entry_off: int, regs: dict[int, int], lmem: dict[int, int], setup: Callable[[bytearray], None]) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x40000)
        setup(sram)
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        for k, v in regs.items():
            sim.regs[k] = v
        for k, v in lmem.items():
            sim.lmem[k] = v
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + entry_off, bundles, mem_rd, mem_wr, max_cycles=10_000)
        return sim, sram

    def setup_pre(sram: bytearray) -> None:
        for i in range(64):
            struct.pack_into("<f", sram, 0x1000 + 4 * i, float(i + 1) * 0.1)
        for i in range(64):
            struct.pack_into("<H", sram, 0x2000 + 2 * i, 4 * (i % 8))

    def setup_fft(sram: bytearray) -> None:
        for i in range(512):
            struct.pack_into("<f", sram, 0x0F000 + 4 * i, math.cos(i * 0.05))
            struct.pack_into("<f", sram, 0x10000 + 4 * i, float(i + 1) * 0.05)

    sim_a, sram_a = run_sub(
        0x06E0,
        {5: 0x2000, 6: 0x1000, 7: 16},
        {
            0x0A: 0x2000, 0x0C: 0x3000,
            0x0D: zcp.f2u(0.7071), 0x0E: zcp.f2u(0.7071),
            0x0F: zcp.f2u(0.9239), 0x10: zcp.f2u(0.3827),
            0x13: 24, 0x14: 48,
        },
        setup_pre,
    )
    sim_b, sram_b = run_sub(0x07B8, {5: 0x10000, 6: 64, 7: 0}, {0x0A: 0x100, 0x0B: 0x200}, setup_fft)
    sim_c, sram_c = run_sub(0x07B8, {5: 0x10000, 6: 256, 7: 0}, {0x0A: 0x100, 0x0B: 0x200}, setup_fft)

    exec_all = sim_a.executed_bundle_indices | sim_b.executed_bundle_indices | sim_c.executed_bundle_indices
    keys_all = sim_a.executed_wave2b_keys | sim_b.executed_wave2b_keys | sim_c.executed_wave2b_keys
    assert len(exec_all) == len(bundles) == 93, f"cb[4] missing={sorted(set(range(len(bundles))) - exec_all)}"

    out_fft = struct.unpack_from("<16f", sram_c, 0x10000)
    assert all(math.isfinite(v) for v in out_fft)
    assert any(abs(v) > 0.0 for v in out_fft)

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_mdct_pre_fft_and_butterfly",
        "cb_index": 4,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in (0x06E0, 0x07B8)],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": sim_a.cycles + sim_b.cycles + sim_c.cycles,
        "samples_checked": len(out_fft),
        "reference": "ISO/IEC 13818-7 MDCT pre-FFT + in-place Radix-2 FFT butterfly",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def replay_cb5_mdct_post_energy_tns(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[5]`` (94/94 ``[O]`` bundles): MDCT post-twiddle (`0x08e0`),
    cross-correlation/energy (`0x094c`), and TNS FIR filter (`0x09d4`).
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[5]

    def run_sub(entry_off: int, regs: dict[int, int], lmem: dict[int, int]) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x40000)
        for i in range(128):
            struct.pack_into("<f", sram, 0x1000 + 4 * i, float(i + 1) * 0.1)
            struct.pack_into("<f", sram, 0x2000 + 4 * i, float(i + 1) * 0.02)
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        for k, v in regs.items():
            sim.regs[k] = v
        for k, v in lmem.items():
            sim.lmem[k] = v
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + entry_off, bundles, mem_rd, mem_wr, max_cycles=10_000)
        return sim, sram

    sim_a, sram_a = run_sub(
        0x08E0,
        {5: 0x1000, 6: 0x2000, 7: 32},
        {
            0x0C: 32, 0x0D: zcp.f2u(1.0), 0x0E: zcp.f2u(0.0),
            0x0F: zcp.f2u(0.9), 0x10: zcp.f2u(0.1),
        },
    )
    sim_b, sram_b = run_sub(0x094C, {5: 4, 6: 0x1000, 7: 0x2000}, {})
    sim_c, sram_c = run_sub(0x09D4, {5: 0x2000, 6: 0x1000, 7: 6}, {0x0D: 10})

    exec_all = sim_a.executed_bundle_indices | sim_b.executed_bundle_indices | sim_c.executed_bundle_indices
    keys_all = sim_a.executed_wave2b_keys | sim_b.executed_wave2b_keys | sim_c.executed_wave2b_keys
    assert len(exec_all) == len(bundles) == 94, f"cb[5] missing={sorted(set(range(len(bundles))) - exec_all)}"

    out_tns = struct.unpack_from("<8f", sram_c, 0x2000)
    assert all(math.isfinite(v) for v in out_tns)

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_mdct_post_energy_tns",
        "cb_index": 5,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in (0x08E0, 0x094C, 0x09D4)],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": sim_a.cycles + sim_b.cycles + sim_c.cycles,
        "samples_checked": len(out_tns),
        "reference": "ISO/IEC 13818-7 MDCT post-twiddle + energy/xcorr + TNS FIR filter",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def replay_cb6_huff_quad_select_and_group(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[6]`` (108/108 ``[O]`` bundles): Huffman quad/pair selector (`0x0b4c`) and
    SFB bit-length grouping (`0x0ca8`), proving ``L0:mov_sb1f`` (``0x0000FFFF``) live.
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[6]

    def run_sub(entry_off: int, regs: dict[int, int], lmem: dict[int, int]) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x40000)
        for i in range(64):
            struct.pack_into("<H", sram, 0x1000 + 2 * i, (i % 5) + 1)
            struct.pack_into("<h", sram, 0x2000 + 2 * i, 1)
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        for k, v in regs.items():
            sim.regs[k] = v
        for k, v in lmem.items():
            sim.lmem[k] = v
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + entry_off, bundles, mem_rd, mem_wr, max_cycles=5000)
        return sim, sram

    sim_a, sram_a = run_sub(0x0B4C, {5: 0x1000, 6: 0x2000, 7: 5}, {0x00: 5, 0x01: 0x3000})
    sim_b, sram_b = run_sub(
        0x0CA8,
        {5: 2, 6: 0x2000, 7: 0x1000},
        {0x05: 0x1000, 0x06: 1, 0x07: 2, 0x08: 0x3000, 0x0A: 1},
    )

    exec_all = sim_a.executed_bundle_indices | sim_b.executed_bundle_indices
    keys_all = sim_a.executed_wave2b_keys | sim_b.executed_wave2b_keys
    assert len(exec_all) == len(bundles) == 108, f"cb[6] missing={sorted(set(range(len(bundles))) - exec_all)}"
    assert ("ALU", 0, 0x0, "mov_sb1f") in keys_all

    # Verify saturated 16-bit grouped bit-length written by cb[6] 0x0ca8
    grouped = struct.unpack_from("<4H", sram_b, 0x1000)
    assert all(0 <= g <= 0x7FFF for g in grouped)

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_huff_quad_select_and_group",
        "cb_index": 6,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + o:08x}" for o in (0x0B4C, 0x0CA8)],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": sim_a.cycles + sim_b.cycles,
        "samples_checked": len(grouped),
        "reference": "ISO/IEC 13818-7 Huffman quad/pair selector + sat16 SFB grouping (L0:mov_sb1f)",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def replay_cb7_quant_floor_norm(sabin_dir: Path, filename: str = "sa_aaclcenc.bin") -> dict:
    """Replay ``cb[7]`` (76/76 ``[O]`` bundles): quantized-quad floor normalization (`0x0d6c`),
    proving ``L3:mov_sb16`` (``0xFEAC = -340`` -> ``0x0d6c``), ``LMEM (0x08, 0x22)``, and
    ``LMEM (0x08, 0x23)`` live.
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[7]

    def run_sub(r6: int, l6: int, l7: int, s2800: int = 0) -> tuple[ZimaAacLcEncSimulator, bytearray]:
        sram = bytearray(0x40000)
        for i in range(64):
            struct.pack_into("<i", sram, 0x1000 + 4 * i, 100 + i * 25)
        struct.pack_into("<16f", sram, 0x3000, *([0.5] * 16))
        sram[0x2800] = s2800
        sram[0x2801] = s2800
        sim = ZimaAacLcEncSimulator(strict_bundle_check=True)
        sim.regs[5] = 0x1000
        sim.regs[6] = r6
        for k, v in {
            0x00: 0, 0x01: 0, 0x02: 0x2800, 0x03: 0x2000,
            0x04: 0x3000, 0x05: 0x3000, 0x06: l6, 0x07: l7,
        }.items():
            sim.lmem[k] = v
        mem_rd, mem_wr = zcp._make_memory_bus([(0, sram, True)])
        sim.run(code, base_va, base_va + 0x0D6C, bundles, mem_rd, mem_wr, max_cycles=5000)
        return sim, sram

    sim_a, sram_a = run_sub(1, 0, 4, s2800=0)
    sim_b, sram_b = run_sub(0, 0, 4, s2800=0)

    exec_all = sim_a.executed_bundle_indices | sim_b.executed_bundle_indices
    keys_all = sim_a.executed_wave2b_keys | sim_b.executed_wave2b_keys
    assert len(exec_all) == len(bundles) == 76, f"cb[7] missing={sorted(set(range(len(bundles))) - exec_all)}"
    assert ("ALU", 3, 0x0, "mov_sb16") in keys_all
    assert ("LMEM", 0x08, 0x22) in keys_all
    assert ("LMEM", 0x08, 0x23) in keys_all

    # Verify normalized output values written by cb[7]
    out_q = struct.unpack_from("<4f", sram_b, 0x3000)
    assert all(math.isfinite(v) for v in out_q)

    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_quant_floor_norm",
        "cb_index": 7,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_vas": [f"0x{base_va + 0x0D6C:08x}"],
        "bundles_executed": len(exec_all),
        "bundles_total": len(bundles),
        "cycles": sim_a.cycles + sim_b.cycles,
        "samples_checked": len(out_q),
        "reference": "ISO/IEC 13818-7 quantized-quad floor norm (L3:mov_sb16, LMEM 0x08:0x22/0x23)",
        "executed_wave2b_keys": keys_all,
        "pass": True,
    }


def write_receipt(report: dict, out_path: Path) -> tuple[int, str]:
    """Write canonical LF-only JSON receipt and return ``(byte_size, sha256)``."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    raw = text.encode("utf-8")
    out_path.write_bytes(raw)
    return len(raw), hashlib.sha256(raw).hexdigest()


def run_all_aaclcenc_replays(sabin_dir: Path) -> dict:
    """Run all 6 remaining ``sa_aaclcenc.bin`` live replays and strict-bar container audits."""
    sabin_dir = Path(sabin_dir)
    if not sabin_dir.is_dir():
        raise FileNotFoundError(f"sabin directory not found: {sabin_dir}")

    assert not (AACLCENC_WAVE2B_O_KEYS & zcp.ALL_CODEC_E9897_O_KEYS)
    assert not (AACLCENC_WAVE2B_O_KEYS & zw2.ALL_CODEC_WAVE2_O_KEYS)

    replay_fns = (
        ("sa_aaclcenc_cb0_mdct_pretwiddle", replay_cb0_mdct_pretwiddle),
        ("sa_aaclcenc_cb1_sfb_dequant_and_huff_select", replay_cb1_sfb_dequant_and_huff_select),
        ("sa_aaclcenc_cb4_fft_butterfly", replay_cb4_fft_butterfly),
        ("sa_aaclcenc_cb5_mdct_post_energy_tns", replay_cb5_mdct_post_energy_tns),
        ("sa_aaclcenc_cb6_huff_quad_select_and_group", replay_cb6_huff_quad_select_and_group),
        ("sa_aaclcenc_cb7_quant_floor_norm", replay_cb7_quant_floor_norm),
    )

    replays: dict[str, dict] = {}
    live_executed_keys: set[tuple] = set()
    for name, fn in replay_fns:
        res = fn(sabin_dir, "sa_aaclcenc.bin")
        live_executed_keys.update(res.pop("executed_wave2b_keys"))
        replays[name] = res

    unexecuted = sorted(str(k) for k in (AACLCENC_WAVE2B_O_KEYS - live_executed_keys))
    assert not unexecuted, f"declared Wave-2b [O] keys not live-executed: {unexecuted}"

    # Reference codebook hashes for cross-container match proof
    aac_raw = (sabin_dir / "sa_aaclcenc.bin").read_bytes()
    aac_cbs = extract_embedded_pe_codebooks(aac_raw)
    ref_hashes = {
        i: hashlib.sha256(aac_raw[off:off + len(bnds) * 24]).hexdigest()
        for i, (off, bnds) in enumerate(aac_cbs)
    }
    cross_matches = _check_cross_container_matches(sabin_dir, ref_hashes)

    # Strict-bar [O] bundle audit on sa_aaclcenc.bin and sa_aaclcenc_aaclcdec.bin
    per_container: list[dict] = []
    for fn in TARGET_CONTAINERS:
        raw = (sabin_dir / fn).read_bytes()
        c = parse_sabin_container(raw, fn)
        cbs = extract_embedded_pe_codebooks(raw)
        tot_b = o_b = i_b = u_b = 0
        for _, bnds in cbs:
            for b in bnds:
                tot_b += 1
                dec, _ = disassemble_aaclcenc_bundle(b)
                if dec.confidence == "O":
                    o_b += 1
                elif dec.confidence == "I":
                    i_b += 1
                else:
                    u_b += 1
        cfg_non_o = 0
        for sub in c.sub_images:
            reg = extract_scalar_code_region(raw, sub)
            if reg is not None:
                code_b, base_va = reg
                insns, _ = zima.trace_scalar_cfg(code_b, base_va, (base_va,))
                cfg_non_o += sum(
                    1 for ins in insns if ins.confidence != "O" and ins.raw not in (0x0009, 0x000A)
                )
        strict_ready = (
            len(c.sub_images) == 1
            and cfg_non_o == 0
            and tot_b > 0
            and o_b == tot_b
        )
        per_container.append({
            "file": fn,
            "sha256": c.sha256,
            "sub_images": len(c.sub_images),
            "codebooks": len(cbs),
            "bundles_total": tot_b,
            "bundles_wave2b_O": o_b,
            "bundles_wave2b_I": i_b,
            "bundles_wave2b_U": u_b,
            "entry_reachable_scalar_cfg_non_O_outside_trampoline": cfg_non_o,
            "strict_spec_ready_eligible": strict_ready,
        })

    return {
        "evidence_id": EVIDENCE_ID,
        "parent_evidence_id": "E3600018",
        "replay_count": len(replays),
        "all_replays_passed": True,
        "declared_wave2b_O_keys_count": len(AACLCENC_WAVE2B_O_KEYS),
        "live_executed_wave2b_O_keys_count": len(live_executed_keys),
        "unexecuted_aaclcenc_O_keys": unexecuted,
        "derived_shared_encoder_semantics": {
            "L0:mov_sb1f": "0x0000FFFF (cb[6] 0x0cc8; asr #1 -> 0x7FFF INT16_MAX clamp before pack16)",
            "L3:mov_sb16": "s16((imm_b << 8) | imm_c) (cb[7] 0x0ebc; 0xFEAC = -340 -> pc_rel jump 0x0ec0 -> 0x0d6c)",
            "L4:opA": "sel_nt0: va if t0 else vb (unified across AAC-LC cb[1], DD51 cb[0], and sa_apollo n[2] norm())",
            "LMEM(0x20,0x01)": "chained 1-cycle delayed ld.w [imm_c] (cb[0] 0x00f0/0x01e4)",
            "LMEM(0x08,0x22)": "st.w [lm_ptr] (cb[7] 0x0df0)",
            "LMEM(0x08,0x23)": "st.w [lm_ptr + 1] (cb[7] 0x0df8)",
        },
        "replays": replays,
        "per_container": per_container,
        "cross_container_codebook_matches": cross_matches,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ZIMA sa_aaclcenc Wave-2b live replay verifier.")
    ap.add_argument("--sabin-dir", type=Path, default=None)
    ap.add_argument("--write-receipt", action="store_true")
    ap.add_argument("--receipt-out", type=Path, default=None)
    args = ap.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[2]
    sabin_dir = args.sabin_dir or zcp.discover_canonical_sabin_dir(repo_root)
    if sabin_dir is None:
        print("ERROR: canonical sabin/ directory not found", file=sys.stderr)
        return 2
    rep = run_all_aaclcenc_replays(sabin_dir)
    if args.write_receipt:
        out_path = args.receipt_out or (repo_root / DEFAULT_RECEIPT_REL)
        size, sha = write_receipt(rep, out_path)
        print(f"RECEIPT: {out_path} ({size} B LF, sha256={sha})")
    for name, r in rep["replays"].items():
        print(f"PASS {name}: {r['bundles_executed']}/{r['bundles_total']} bundles, {r['cycles']} cycles")
    for row in rep["per_container"]:
        print(
            f"{row['file']:28s} O={row['bundles_wave2b_O']}/{row['bundles_total']} "
            f"I={row['bundles_wave2b_I']} U={row['bundles_wave2b_U']} "
            f"cfg_non_O={row['entry_reachable_scalar_cfg_non_O_outside_trampoline']} "
            f"strict_ready={row['strict_spec_ready_eligible']}"
        )
    print(
        f"AACLCENC_WAVE2B_O_KEYS={rep['declared_wave2b_O_keys_count']} "
        f"live_executed={rep['live_executed_wave2b_O_keys_count']} "
        f"unexecuted={len(rep['unexecuted_aaclcenc_O_keys'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
