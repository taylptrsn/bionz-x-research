#!/usr/bin/env python3
"""Fail-closed ZIMA Codec PE Wave-2 VLIW ISA extension, simulator, and live replay suite
(E3600018; extends E3600014 / E9897 without mutating ``zima_codec_pe.py`` or ``zima_dsp_isa.py``).

Scope and evidence discipline:
- Strictly imports ``tools.research.zima_codec_pe`` and ``tools.research.zima_dsp_isa`` read-only;
  E3600014's 31-replay contract, pinned receipt SHA-256, and ``ALL_CODEC_E9897_O_KEYS`` remain
  100% untouched.
- Targets the 10 remaining ``DECOMPILED`` Audio-Encoder & H.264/AVC SABIN containers:
    * Priority 1 (5 single-sub-image audio encoders in ``C2D``):
        ``sa_aaclcenc.bin``, ``sa_aaclcenc_aaclcdec.bin``, ``sa_dd51enc.bin``,
        ``sa_ac3enc_ac3dec.bin``, ``sa_integenc.bin``
    * Priority 2 (5 two-sub-image H.264/AVC containers in ``C2D``/``C2A``):
        ``sa_avcd_performance_zma.bin``, ``sa_avcd_compatible_zma.bin``,
        ``sa_avce_quality_zma.bin``, ``sa_avce_performance_zma.bin``,
        ``sa_avce_performance_plus_zma.bin``
- Explicitly OUT OF SCOPE (untouched at ``DECOMPILED``):
    ``sa_jpeg_dec_1core.bin``, ``sa_jpeg_dec_1unit.bin``,
    ``sa_jpeg_enc_1core.bin``, ``sa_jpeg_enc_1unit.bin``.
- Strict-bar promotion rules:
    * ``sub_images == 1``
    * ``0`` non-``[O]`` entry-reachable scalar CFG instructions outside ``0x0009``/``0x000a``
      trampolines across ALL sub-images
    * ``100%`` ``[O]`` across ALL embedded PE codebooks (0 ``[I]`` / ``[U]`` bundles)
    * ``unexecuted_wave2_O_keys == []`` (every declared Wave-2 ``[O]`` key live-executed)
    * Live unmodified binary replay at 100% template coverage verified against independent
      ISO/IEC 13818-7 (AAC-LC), ATSC A/52 (AC-3), or ITU-T H.264 (AVC) references.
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
from tools.research import zima_dsp_isa as zima
from tools.research.zima_dsp_isa import (
    Confidence,
    DecodedPeBundle,
    PE_LANE_NOP,
    PE_LMEM_RD_NOP,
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

EVIDENCE_ID = "E3600018"
DEFAULT_RECEIPT_REL = Path("artifacts/tests/tier1-vcdcodec-wave2-codec/codec_pe_wave2_receipt.json")

PRIORITY1_AUDIO_ENCODERS: tuple[str, ...] = (
    "sa_aaclcenc.bin",
    "sa_aaclcenc_aaclcdec.bin",
    "sa_dd51enc.bin",
    "sa_ac3enc_ac3dec.bin",
    "sa_integenc.bin",
)

PRIORITY2_AVC_C2D: tuple[str, ...] = (
    "sa_avcd_performance_zma.bin",
    "sa_avcd_compatible_zma.bin",
)

PRIORITY2_AVC_C2A: tuple[str, ...] = (
    "sa_avce_quality_zma.bin",
    "sa_avce_performance_zma.bin",
    "sa_avce_performance_plus_zma.bin",
)

PRIORITY2_AVC_CONTAINERS: tuple[str, ...] = PRIORITY2_AVC_C2D + PRIORITY2_AVC_C2A
WAVE2_10_CONTAINERS: tuple[str, ...] = PRIORITY1_AUDIO_ENCODERS + PRIORITY2_AVC_CONTAINERS

OUT_OF_SCOPE_JPEG: tuple[str, ...] = (
    "sa_jpeg_dec_1core.bin",
    "sa_jpeg_dec_1unit.bin",
    "sa_jpeg_enc_1core.bin",
    "sa_jpeg_enc_1unit.bin",
)

# --------------------------------------------------------------------------- #
# Wave-2 [O] opcode delta tables (disjoint from E9897's ALL_CODEC_E9897_O_KEYS)
# Populated strictly with encodings proven live-executed by Wave-2 replays.
# --------------------------------------------------------------------------- #

WAVE2_SRCB_NAMES: dict[int, str] = {
    **zcp.CODEC_SRCB_NAMES,
    0x1F: "imm_ffff",
}

WAVE2_ALU_O_KEYS: frozenset[tuple[str, int, int, str]] = frozenset()

WAVE2_LMEM_O_KEYS: frozenset[tuple[str, int, int]] = frozenset()

# Documented encoder-only Wave-2 candidates NOT yet promoted to [O] (remain fail-closed [U]/[I]
# until their owning codebooks are live-replayed at 100% template coverage):
#   ALU: L0:mov_sb1f (aaclcenc cb[6]), L3:mov_sb16 (aaclcenc cb[7], dd51enc cb[7]),
#        L4:opA (aaclcenc cb[1], dd51enc cb[0])
#   LMEM: (0x08, 0x22), (0x08, 0x23) (aaclcenc cb[7]),
#         (0x20, 0x01) (aaclcenc cb[0], dd51enc cb[0]),
#         (0x28, 0x00), (0x28, 0x01) (dd51enc cb[0], cb[11])
DOCUMENTED_UNREPLAYED_WAVE2_DELTAS: tuple[str, ...] = (
    "ALU:L0:op4=0x0:sb=0x1f",
    "ALU:L3:op4=0x0:sb=0x16",
    "ALU:L4:op4=0xa",
    "LMEM:wr=0x08:rd=0x22",
    "LMEM:wr=0x08:rd=0x23",
    "LMEM:wr=0x20:rd=0x01",
    "LMEM:wr=0x28:rd=0x00",
    "LMEM:wr=0x28:rd=0x01",
)

# Exact (m0, m0_mode) / (m1, m1_mode) tuples added in Wave-2 (live-executed check enforced).
# Every single tuple below is live-executed by the Wave-2 replay suite (unexecuted == []).
WAVE2_M0_O_PAIRS: frozenset[tuple[int, int]] = frozenset()
WAVE2_M1_O_PAIRS: frozenset[tuple[int, int]] = frozenset({
    # sa_aaclcenc.bin cb[3] (ISO/IEC 13818-7 forward quantizer, 49/49 bundles live-executed)
    (0x02F, 0x3), (0x037, 0x2), (0x03F, 0x3), (0x0AD, 0x3),
    (0x0E9, 0x0), (0x0F9, 0x0),
    (0x2D7, 0x1), (0x2DE, 0x9),
    (0x385, 0x1), (0x38E, 0x9),
})

WAVE2_M0_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(("M0", m, h) for m, h in WAVE2_M0_O_PAIRS)
WAVE2_M1_O_KEYS: frozenset[tuple[str, int, int]] = frozenset(("M1", m, h) for m, h in WAVE2_M1_O_PAIRS)

ALL_CODEC_WAVE2_O_KEYS: frozenset[tuple] = (
    WAVE2_ALU_O_KEYS | WAVE2_LMEM_O_KEYS | WAVE2_M0_O_KEYS | WAVE2_M1_O_KEYS
)


# --------------------------------------------------------------------------- #
# Wave-2 Disassembler (read-only extension of zima_codec_pe)
# --------------------------------------------------------------------------- #

def classify_wave2_alu_lane(lane: int, word13: int) -> tuple[PeDecodedOp | None, tuple | None]:
    """Classify one 13-bit PE ALU lane with live-proven Wave-2 extensions; returns ``(op, wave2_key)``."""
    op, _ = zcp.classify_codec_alu_lane(lane, word13)
    return op, None


def classify_wave2_m0(m0: int, m0_mode: int, m0_wsrc: int) -> tuple[PeDecodedOp | None, tuple | None]:
    if m0 == PE_M_NOP and m0_mode == 0xF:
        return None, None
    if (m0, m0_mode) in WAVE2_M0_O_PAIRS:
        mnem, ops = zcp._format_m_op("M0", m0, m0_mode, m0_wsrc)
        return PeDecodedOp("M0", mnem, ops, "O"), ("M0", m0, m0_mode)
    op, _ = zcp.classify_codec_m0(m0, m0_mode, m0_wsrc)
    return op, None


def classify_wave2_m1(m1: int, m1_mode: int, lmem_wr: int = PE_LMEM_WR_NOP) -> tuple[PeDecodedOp | None, tuple | None]:
    if m1 == PE_M_NOP and m1_mode == 0xF:
        return None, None
    if (m1, m1_mode) in WAVE2_M1_O_PAIRS:
        mnem, ops = zcp._format_m_op("M1", m1, m1_mode, lmem_wr & 0x7)
        if m1_mode == 0x5:
            mnem = "ld.2uh_init" if ((m1 >> 7) & 0x7) == 5 else "ld.2uh"
        return PeDecodedOp("M1", mnem, ops, "O"), ("M1", m1, m1_mode)
    op, _ = zcp.classify_codec_m1(m1, m1_mode, lmem_wr)
    return op, None


def classify_wave2_lmem(
    lmem_wr: int, lmem_rd: int, lmem_wsrc: int, m1_mode: int = 0xF
) -> tuple[PeDecodedOp | None, tuple | None]:
    """Classify LMEM sub-op with live-proven Wave-2 extensions; returns ``(op, wave2_key)``."""
    op, _ = zcp.classify_codec_lmem(lmem_wr, lmem_rd, lmem_wsrc, m1_mode)
    return op, None


def disassemble_codec_pe_wave2_bundle(bundle: PeVliwBundle) -> tuple[DecodedPeBundle, set[tuple]]:
    """Disassemble one 192-bit PE VLIW bundle using E9897 + Wave-2 ``[O]`` extensions."""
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
        op, key = classify_wave2_alu_lane(li, lv)
        if op is not None:
            alu_ops.append(op)
        if key is not None:
            keys.add(key)

    m0_op, m0_key = classify_wave2_m0(bundle.m0, bundle.m0_mode, bundle.m0_wsrc)
    if m0_key is not None:
        keys.add(m0_key)
    m1_op, m1_key = classify_wave2_m1(bundle.m1, bundle.m1_mode, bundle.lmem_wr)
    if m1_key is not None:
        keys.add(m1_key)
    lmem_op, lm_key = classify_wave2_lmem(bundle.lmem_wr, bundle.lmem_rd, bundle.lmem_wsrc, bundle.m1_mode)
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


# --------------------------------------------------------------------------- #
# Fail-Closed Cycle-Accurate ZIMA Codec PE Wave-2 Simulator
# --------------------------------------------------------------------------- #

@dataclass
class ZimaCodecPeWave2Simulator:
    """Fail-closed cycle-accurate simulator extending E9897 with verified Wave-2 semantics.

    Wave-2 deltas:
      - ``ALU``: ``L3:mov_sb16``, ``L0:mov_sb1f`` (``0x0000FFFF``), ``L4:opA`` (``sel_t0``).
      - ``M0/M1``: ``top3=4`` (``[ptr{slot}-delta]`` non-updating), ``mode=0x1`` (``ld.sb``),
        ``mode=0x5`` (``ld.2uh`` packed pair: even GPR gets lo16, odd GPR gets hi16).
      - ``LMEM``: decoupled 1-cycle delayed read (``0x20``) and delayed write (``0x28``),
        address-only terminator (``0x38, rd=0x01``), ``rd=0x22`` (``[ptr]``), ``rd=0x23`` (``[ptr+1]``).
    """

    regs: list[int] = field(default_factory=lambda: [0] * 16)
    lmem: list[int] = field(default_factory=lambda: [0] * PE_LMEM_WORDS)
    cycles: int = 0
    executed_bundle_indices: set[int] = field(default_factory=set)
    executed_wave2_keys: set[tuple] = field(default_factory=set)
    # Optional debug/discovery hooks (always strict fail-closed when strict_bundle_check=True)
    strict_bundle_check: bool = True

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
        pend_lm_op: tuple[str, int] | None = None  # ("R", 0) or ("W", val)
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
            decoded, b_keys = disassemble_codec_pe_wave2_bundle(b)
            if self.strict_bundle_check and decoded.confidence != "O":
                raise ZimaFault(
                    "unproven_pe_bundle",
                    pc,
                    detail=f"idx={idx} conf={decoded.confidence} {decoded.format()}",
                )

            self.executed_bundle_indices.add(idx)
            self.executed_wave2_keys.update(b_keys)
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
                m1_wsrc = 0
                if b.m1_mode in (0x8, 0x9, 0xA):
                    ws = b.lmem_wr & 0x7
                    if ws < 6:
                        m1_wsrc = lane_out[ws]
                    elif ws == 6:
                        m1_wsrc = m1_v
                    elif ws == 7:
                        m1_wsrc = m0_v
                next_m1, next_m1_2uh = exec_m_unit(b.m1, b.m1_mode, m1_wsrc, m1_ptrs, regs[0], ia, lm_v, pc)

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


def audit_wave2_containers(sabin_dir: Path) -> dict:
    """Audit all 10 Wave-2 containers (5 Priority 1 audio encoders + 5 Priority 2 AVC)."""
    sabin_dir = Path(sabin_dir)
    rows: list[dict] = []
    for fn in WAVE2_10_CONTAINERS:
        raw = (sabin_dir / fn).read_bytes()
        c = parse_sabin_container(raw, fn)
        cfg_total = 0
        cfg_non_o = 0
        for sub in c.sub_images:
            reg = extract_scalar_code_region(raw, sub)
            if reg is not None:
                code_b, base_va = reg
                insns, _ = zima.trace_scalar_cfg(code_b, base_va, (base_va,))
                cfg_total += len(insns)
                cfg_non_o += sum(1 for ins in insns if ins.confidence != "O" and ins.raw not in (0x0009, 0x000A))
        cbs = extract_embedded_pe_codebooks(raw)
        tot_b = o_b = i_b = u_b = 0
        for _, bnds in cbs:
            for b in bnds:
                tot_b += 1
                dec, _ = disassemble_codec_pe_wave2_bundle(b)
                if dec.confidence == "O":
                    o_b += 1
                elif dec.confidence == "I":
                    i_b += 1
                else:
                    u_b += 1
        rows.append({
            "file": fn,
            "sha256": c.sha256,
            "shard": "C2A" if fn in PRIORITY2_AVC_C2A else "C2D",
            "priority": 1 if fn in PRIORITY1_AUDIO_ENCODERS else 2,
            "sub_images": len(c.sub_images),
            "codebooks": len(cbs),
            "bundles_total": tot_b,
            "bundles_wave2_O": o_b,
            "bundles_wave2_I": i_b,
            "bundles_wave2_U": u_b,
            "entry_reachable_scalar_cfg_insns": cfg_total,
            "entry_reachable_scalar_cfg_non_O_outside_trampoline": cfg_non_o,
        })
    return {
        "evidence_id": EVIDENCE_ID,
        "containers_audited": len(rows),
        "per_container": rows,
    }


def replay_aacenc_fwd_quant_kernel(
    sabin_dir: Path,
    filename: str,
    cb_index: int,
    stream_code_off: int,
) -> dict:
    """Replay ISO/IEC 13818-7 AAC-LC forward quantizer (49/49 bundles, bit-exact).

    Exercises active bands with both negative (``sf > sf_base``) and positive
    (``sf < sf_base``) scalefactor deltas plus skipped bands (``sf_en != 0``),
    verifying IEEE-754 round-to-nearest-even via ``+12582912.0f`` (``0x4b400000``)
    and ``-0.0946f`` (``0xbdc1bda5 = 0.4054 - 0.5``) and signed byte sign multiplication.
    """
    raw = (sabin_dir / filename).read_bytes()
    c = parse_sabin_container(raw, filename)
    code, base_va = extract_scalar_code_region(raw, c.sub_images[0])
    cb_off, bundles = extract_embedded_pe_codebooks(raw)[cb_index]

    sram = bytearray(0x10000)
    sf_en = [0, 0, 1]
    sf = [24, 16, 12]
    sfb_w = [8, 8, 4]
    sf_base = 20
    x_in = [
        1.5, 3.25, 0.25, 10.75, 5.5, 8.1, 0.0, 2.9,
        1.0, 2.0, 3.0, 4.0, 1.2, 2.3, 3.4, 4.5,
        0.5, 1.5, 2.5, 3.5,
    ]
    signs = [1 if (i % 3 != 1) else -1 for i in range(20)]

    struct.pack_into("<3B", sram, 0x1000, *sf_en)
    struct.pack_into("<3h", sram, 0x1010, *sf)
    struct.pack_into("<3B", sram, 0x1020, *sfb_w)
    for i, v in enumerate(x_in):
        struct.pack_into("<f", sram, 0x2000 + 4 * i, v)
    for i in range(80):
        struct.pack_into("<f", sram, 0x3000 + 4 * i, 2.0 ** (i - 40))
    for i in range(40):
        struct.pack_into("<f", sram, 0x3200 + 4 * i, 2.0 ** ((i - 16) * 3.0 / 16.0))
    for i, s in enumerate(signs):
        struct.pack_into("<b", sram, 0x2400 + i, s)

    mem_rd, mem_wr = zcp._make_memory_bus([(0x00000000, sram, True)])
    sim = ZimaCodecPeWave2Simulator(strict_bundle_check=True)
    sim.regs[5] = 0x1000
    sim.regs[6] = 0x1010
    sim.regs[7] = 0x1020
    sim.lmem[0x00] = 0x3000
    sim.lmem[0x01] = 0x3200
    sim.lmem[0x02] = 0x2000
    sim.lmem[0x03] = 0x2200
    sim.lmem[0x04] = 0x2400
    sim.lmem[0x07] = len(sf_en)
    sim.lmem[0x09] = sf_base
    sim.lmem[0x0A] = 0x4B400000  # 12582912.0f
    sim.lmem[0x0B] = 0xBDC1BDA5  # -0.0946f = 0.4054 - 0.5
    sim.run(code, base_va, base_va + stream_code_off, bundles, mem_rd, mem_wr, max_cycles=2000)

    got = list(struct.unpack_from("<20h", sram, 0x2200))
    assert len(sim.executed_bundle_indices) == len(bundles) == 49

    # Independent ISO/IEC 13818-7 forward-quantization reference
    exp: list[int] = []
    pos = 0
    for en, sfi, wi in zip(sf_en, sf, sfb_w):
        if en != 0:
            exp.extend([0] * wi)
        else:
            d = sf_base - sfi
            if d >= 0:
                d3 = d * 3
                c_idx = (d3 >> 4) + 0x28
                f_idx = (d3 & 0xF) + 0x10
            else:
                d3 = -d * 3
                c_idx = d3 >> 4
                f_idx = d3 & 0xF
            g = (2.0 ** (c_idx - 40)) * (2.0 ** ((f_idx - 16) * 3.0 / 16.0))
            for k in range(wi):
                x = x_in[pos + k]
                q = int(round(x * g - 0.0946))
                exp.append(q * signs[pos + k])
        pos += wi

    assert got == exp, f"{filename} cb[{cb_index}] mismatch: got={got} exp={exp}"
    return {
        "file": filename,
        "sha256": c.sha256,
        "kernel": "aaclcenc_fwd_quant_signed",
        "cb_index": cb_index,
        "cb_file_offset": f"0x{cb_off:x}",
        "stream_va": f"0x{base_va + stream_code_off:08x}",
        "bundles_executed": len(sim.executed_bundle_indices),
        "bundles_total": len(bundles),
        "cycles": sim.cycles,
        "samples_checked": len(got),
        "bit_exact": True,
        "executed_wave2_keys": set(sim.executed_wave2_keys),
        "pass": True,
    }


def write_receipt(report: dict, out_path: Path) -> tuple[int, str]:
    """Write canonical LF-only JSON receipt and return ``(byte_size, sha256)``."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    raw = text.encode("utf-8")
    out_path.write_bytes(raw)
    return len(raw), hashlib.sha256(raw).hexdigest()


def run_all_codec_pe_wave2_replays(sabin_dir: Path) -> dict:
    """Run all verified Wave-2 live replays and strict-bar audits across the 10 target containers."""
    sabin_dir = Path(sabin_dir)
    if not sabin_dir.is_dir():
        raise FileNotFoundError(f"sabin directory not found: {sabin_dir}")

    # Live-replayed Wave-2 kernels (100% template coverage, strict_bundle_check=True)
    replayed_active_cbs: dict[str, set[int]] = {fn: set() for fn in WAVE2_10_CONTAINERS}
    replay_specs: list[tuple[str, tuple[int, ...], Callable[[], dict]]] = [
        # AAC-LC forward quantizer (49/49 [O] bundles, bit-exact across all 3 containers carrying it)
        ("sa_aaclcenc_cb3_fwd_quant", (3,), lambda: replay_aacenc_fwd_quant_kernel(sabin_dir, "sa_aaclcenc.bin", 3, 0x05D0)),
        ("sa_aaclcenc_aaclcdec_cb3_fwd_quant", (3,), lambda: replay_aacenc_fwd_quant_kernel(sabin_dir, "sa_aaclcenc_aaclcdec.bin", 3, 0x05D0)),
        ("sa_integenc_cb15_fwd_quant", (15,), lambda: replay_aacenc_fwd_quant_kernel(sabin_dir, "sa_integenc.bin", 15, 0x19B0)),
    ]

    replays: dict[str, dict] = {}
    live_executed_wave2_keys: set[tuple] = set()
    for name, cb_idxs, fn in replay_specs:
        res = fn()
        live_executed_wave2_keys.update(res.pop("executed_wave2_keys"))
        replayed_active_cbs[res["file"]].update(cb_idxs)
        replays[name] = res

    audit = audit_wave2_containers(sabin_dir)
    promoted: list[str] = []
    retained: list[str] = []
    per_container: list[dict] = []
    for row in audit["per_container"]:
        fn = row["file"]
        raw = (sabin_dir / fn).read_bytes()
        cbs = extract_embedded_pe_codebooks(raw)
        active_cb_indices = [
            i for i, (_, bnds) in enumerate(cbs)
            if not (len(bnds) == 2 and bnds[0].is_slot0_return and bnds[1].is_slot1_nop)
        ]
        strict_eligible = (
            row["sub_images"] == 1
            and row["entry_reachable_scalar_cfg_non_O_outside_trampoline"] == 0
            and row["bundles_total"] > 0
            and row["bundles_wave2_O"] == row["bundles_total"]
            and set(active_cb_indices).issubset(replayed_active_cbs[fn])
        )
        status = "SPEC_READY" if strict_eligible else "DECOMPILED"
        if strict_eligible:
            promoted.append(fn)
        else:
            retained.append(fn)
        per_container.append({
            **row,
            "active_codebooks_total": len(active_cb_indices),
            "active_codebooks_replayed": len(replayed_active_cbs[fn] & set(active_cb_indices)),
            "status_after_wave2": status,
        })

    # Enforce strict 100% live-execution of every declared Wave-2 [O] key
    unexecuted_wave2 = sorted(str(k) for k in (ALL_CODEC_WAVE2_O_KEYS - live_executed_wave2_keys))
    assert not unexecuted_wave2, f"declared Wave-2 [O] keys not live-executed: {unexecuted_wave2}"

    return {
        "evidence_id": EVIDENCE_ID,
        "parent_evidence_id": "E3600014",
        "codec_wave2_containers_audited": len(per_container),
        "out_of_scope_jpeg_untouched": list(OUT_OF_SCOPE_JPEG),
        "documented_unreplayed_wave2_deltas": list(DOCUMENTED_UNREPLAYED_WAVE2_DELTAS),
        "promoted_spec_ready_count": len(promoted),
        "promoted_spec_ready": promoted,
        "retained_decompiled_count": len(retained),
        "retained_decompiled": retained,
        "replay_count": len(replays),
        "all_replays_passed": True,
        "declared_wave2_O_keys_count": len(ALL_CODEC_WAVE2_O_KEYS),
        "live_executed_wave2_O_keys_count": len(live_executed_wave2_keys),
        "unexecuted_wave2_O_keys": unexecuted_wave2,
        "replays": replays,
        "per_container": per_container,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ZIMA Codec PE Wave-2 verifier (E3600018).")
    ap.add_argument("--sabin-dir", type=Path, default=None)
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--write-receipt", action="store_true")
    ap.add_argument("--receipt-out", type=Path, default=None)
    args = ap.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[2]
    sabin_dir = args.sabin_dir or zcp.discover_canonical_sabin_dir(repo_root)
    if sabin_dir is None:
        print("ERROR: canonical sabin/ directory not found", file=sys.stderr)
        return 2
    rep = run_all_codec_pe_wave2_replays(sabin_dir)
    if args.write_receipt:
        out_path = args.receipt_out or (repo_root / DEFAULT_RECEIPT_REL)
        size, sha = write_receipt(rep, out_path)
        print(f"RECEIPT: {out_path} ({size} B LF, sha256={sha})")
    for row in rep["per_container"]:
        print(
            f"P{row['priority']} {row['file']:32s} subs={row['sub_images']} "
            f"O={row['bundles_wave2_O']:4d}/{row['bundles_total']:4d} "
            f"I={row['bundles_wave2_I']:3d} U={row['bundles_wave2_U']:3d} "
            f"cb={row['active_codebooks_replayed']}/{row['active_codebooks_total']} "
            f"status={row['status_after_wave2']}"
        )
    print(
        f"Wave-2 summary: {rep['replay_count']} live replays PASS, "
        f"{rep['promoted_spec_ready_count']} promoted, {rep['retained_decompiled_count']} retained DECOMPILED, "
        f"unexecuted_wave2_O_keys={len(rep['unexecuted_wave2_O_keys'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
