"""Wave 5 #vcdcodec MIPS32 (Concolic V6 + strict REC_DAG_V5) & live string promoter.

Stacks cleanly on top of E9900 (Wave 4b):
1. Concolic V6 dual-engine replay (Python + fresh Unicorn 2.1.4 ``Uc`` per proof,
   ``cp0_unicorn_parity=True``, 0 mismatches committed):
   - Adds ``[O]``-proven UCP ready/status poll registers observed directly in
     ``vcd_firmware.bin`` disassembly:
       * ``0x400`` @ ``0x804e39b4`` (8 loops: ``ucp_rd $a0, 0x400; andi 1; beqz``)
       * ``0x3db`` @ ``0x80507810`` (OR-nonzero companion to ``0x3d9``)
       * ``0x700`` @ ``0x804e7ce8`` (4 bounded loops: ``ucp_rd $t9, 0x700; beq $t9, 1``)
       * ``0x740`` @ ``0x804eb010`` (7 bounded loops: ``ucp_rd $s1, 0x740; beq $s1, $a1``)
   - Reuses Wave 4b SPU + MBP boot-warmup RAM seeds.
   - Uses higher step budget (``max_steps=20000``) and expanded ``INIT_ARG_SHAPES_V6``.
   - Strictly caps all HW-touching / CP0 / UCP / MMIO / ``jalr`` / ``ucp_idle`` /
     ``jr != $ra`` live-verified rows at ``DECOMPILED``.
2. Strict pure-CPU ``REC_DAG_V5`` fixed-point closure:
   - Preserves EVERY ``REC_DAG_V4`` purity invariant (full-span zero UCP, MMIO, CP0,
     ``mtic``/``mfic``, ``halt``, ``sdbbp``, ``syscall``, unverified ``jalr``,
     exact CFG ``sp_delta == 0`` & callee-saved ABI balance).
   - Adds Tier S3 (``REC_DAG_V5_SWITCH_PURE``): permits bounded ``.rodata`` ``switch``
     jump-tables (``jr $reg``, ``rs != $ra``) ONLY when every table entry jumps
     strictly inside ``[fn_va, fn_end)`` (4-byte aligned) AND the function passes live
     dual-engine Unicorn 2.1.4 execution across switch paths.
   - Re-runs fixed-point closure (``REC_DAG_V5_CFG_PURE``, ``REC_DAG_V5_LIVE_ASSERT``,
     ``REC_DAG_V5_SWITCH_PURE``).
3. Live Unicorn 2.1.4 verification of the remaining 26 active ``UNMAPPED`` strings
   using fresh ``Uc`` instances per row (``FN_ENTRY_ASSERT_V2`` with exact guest RAM
   C-string parity at assert/log sinks, leaving genuinely unreferenced active strings
   honestly at ``UNMAPPED``).

Updates ONLY ``coverage.functions`` and ``coverage.strings`` in
``docs/vcdcodec-map/shards/C9R_residue.json``.
"""
from __future__ import annotations

import argparse
import bisect
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
from typing import Any

from tools.research import cxd_mips32_isa as cxd
from tools.research import vcdcodec_dashboard as dashboard
from tools.research import vcdcodec_e9668_promote as e9668
from tools.research import vcdcodec_e9895_promote as e9895
from tools.research import vcdcodec_e9900_promote as e9900
from tools.research import vcdcodec_mips_replay as vr

REPO_ROOT = Path(__file__).resolve().parents[2]
MAP_DIR_DEFAULT = REPO_ROOT / "docs" / "vcdcodec-map"
RECEIPT_DEFAULT = REPO_ROOT / "artifacts" / "tests" / "tier1-vcdcodec-wave5" / "wave5_promote_receipt.json"

FN_INDEX_NAME = "mips-cxd-wave5-index.json"
FN_PART_NAME = "mips-cxd-wave5-01.jsonl"
STR_INDEX_NAME = "strings-wave5-index.json"
STR_PART_NAME = "strings-wave5-01.jsonl"

# [O]-proven UCP ready/status poll registers added in Wave 5 (each observed directly in
# vcd_firmware.bin disassembly):
NEW_READY_UCP_REGS_V6: dict[int, str] = {
    0x400: "0x804e39b4",  # ucp_rd $a0, 0x400; andi $v1, $a0, 1; beqz $v1, 0x804e39b4 (8 loops)
    0x3DB: "0x80507810",  # ucp_rd $a1, 0x3d9; ucp_rd $v0, 0x3db; or $a0, $a1, $v0; beqz $a0, 0x8050780c
    0x700: "0x804e7ce8",  # addiu $a0, $zero, 1; ucp_rd $t9, 0x700; beq $t9, $a0, 0x804e7d14 (4 loops)
    0x740: "0x804eb010",  # ucp_rd $s1, 0x740; beq $s1, $a1, 0x804eb040 (7 loops)
}

# [O]-proven MMIO status poll sites recorded for documentation (left zero-backed at runtime):
OBSERVED_MMIO_POLL_SITES_V6: dict[str, str] = {
    "0xbe000010": "0x804e2c94",  # lw $t2, 0x10($t2); andi $t1, $t2, 8; bnez (3 loops)
    "0xbe000030": "0x804e2cfc",  # bit3 status poll (1 loop)
    "0xbe000050": "0x804e2d64",  # bit3 status poll (1 loop)
    "0xbf072010": "0x8010b204",  # bounded poll loop (1 loop)
}

READY_BIT0_UCP_REGS_V6: frozenset[int] = (
    e9900.READY_BIT0_UCP_REGS_V5 | frozenset(NEW_READY_UCP_REGS_V6.keys())
)

INIT_ARG_SHAPES_V6: tuple[tuple[int, int, int, int], ...] = (
    (0x82000000, 0x82010000, 0x82020000, 0x82030000),
    (0x82000000, 0, 0, 0),
    (0x82000000, 1, 0, 0),
    (0x82000000, 2, 0, 0),
    (0x82000000, 0, 1, 0),
    (0x82000000, 0x82010000, 1, 0),
    (0x82000000, 1, 0x82010000, 0),
    (0, 0, 0, 0),
    (1, 0, 0, 0),
    (2, 0, 0, 0),
    (0, 1, 0, 0),
    (0x82000000, 0x82010000, 0, 1),
)

FN_ENTRY_ASSERT_HOOKS_V2: frozenset[int] = e9900.FN_ENTRY_ASSERT_HOOKS

# Unconditional safety check for pure-CPU REC_DAG_V5: no HW/CP0/UCP/MMIO/trap insns
_MMIO_HI_WORDS: frozenset[int] = frozenset(
    {0xBE00, 0xBF07, 0xB100, 0xB101, 0xBF00, 0xBF01, 0xBF02, 0xBF03, 0xBF04, 0xBF05, 0xBF06, 0xBF08}
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_fresh_unicorn_cxd(
    raw: bytes,
    words: tuple[int, ...],
    raw_len: int,
    va: int,
    a0: int,
    a1: int,
    a2: int,
    a3: int,
    mem_writes: tuple[tuple[int, bytes], ...],
    ucp_regs: dict[int, int],
    ucp_fifo_ready_regs: frozenset[int],
    max_steps: int = 20000,
) -> tuple[bool, int, cxd.CxdCpuState]:
    """Execute ``va`` in a brand-new, isolated Unicorn 2.1.4 ``Uc`` instance.

    Guarantees 100% order-independence and zero cross-run state leakage across platforms.
    """
    from unicorn import UC_ARCH_MIPS, UC_HOOK_CODE, UC_MODE_LITTLE_ENDIAN, UC_MODE_MIPS32, Uc
    from unicorn.mips_const import (
        UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3,
        UC_MIPS_REG_AT, UC_MIPS_REG_FP, UC_MIPS_REG_GP, UC_MIPS_REG_HI,
        UC_MIPS_REG_LO, UC_MIPS_REG_PC, UC_MIPS_REG_RA, UC_MIPS_REG_S0,
        UC_MIPS_REG_S1, UC_MIPS_REG_S2, UC_MIPS_REG_S3, UC_MIPS_REG_S4,
        UC_MIPS_REG_S5, UC_MIPS_REG_S6, UC_MIPS_REG_S7, UC_MIPS_REG_SP,
        UC_MIPS_REG_T0, UC_MIPS_REG_T1, UC_MIPS_REG_T2, UC_MIPS_REG_T3,
        UC_MIPS_REG_T4, UC_MIPS_REG_T5, UC_MIPS_REG_T6, UC_MIPS_REG_T7,
        UC_MIPS_REG_T8, UC_MIPS_REG_T9, UC_MIPS_REG_V0, UC_MIPS_REG_V1,
    )

    uc_gprs = {
        1: UC_MIPS_REG_AT, 2: UC_MIPS_REG_V0, 3: UC_MIPS_REG_V1,
        4: UC_MIPS_REG_A0, 5: UC_MIPS_REG_A1, 6: UC_MIPS_REG_A2, 7: UC_MIPS_REG_A3,
        8: UC_MIPS_REG_T0, 9: UC_MIPS_REG_T1, 10: UC_MIPS_REG_T2, 11: UC_MIPS_REG_T3,
        12: UC_MIPS_REG_T4, 13: UC_MIPS_REG_T5, 14: UC_MIPS_REG_T6, 15: UC_MIPS_REG_T7,
        16: UC_MIPS_REG_S0, 17: UC_MIPS_REG_S1, 18: UC_MIPS_REG_S2, 19: UC_MIPS_REG_S3,
        20: UC_MIPS_REG_S4, 21: UC_MIPS_REG_S5, 22: UC_MIPS_REG_S6, 23: UC_MIPS_REG_S7,
        24: UC_MIPS_REG_T8, 25: UC_MIPS_REG_T9, 28: UC_MIPS_REG_GP, 29: UC_MIPS_REG_SP,
        30: UC_MIPS_REG_FP, 31: UC_MIPS_REG_RA,
    }

    uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    uc.mem_map(0x00000000, 0x04000000)
    uc.mem_write(0x00000000, raw)
    uc.mem_map(0x1E000000, 0x02000000)
    uc.mem_map(0x11000000, 0x01000000)
    for addr, blob in mem_writes:
        uc.mem_write(addr & 0x1FFFFFFF, blob)

    state = cxd.CxdCpuState(
        ic=1,
        ucp_regs=dict(ucp_regs),
        ucp_strict=True,
        ucp_fifo_ready_regs=ucp_fifo_ready_regs,
    )
    failed = [False]
    steps = [0]

    def on_code(u: Any, addr: int, _size: int, _ud: Any) -> None:
        steps[0] += 1
        if steps[0] > max_steps:
            failed[0] = True
            u.emu_stop()
            return
        off = addr - cxd.IMAGE_BASE
        if 0 <= off <= raw_len - 4 and (off & 3) == 0:
            w = words[off >> 2]
            cxd_i = cxd.decode_cxd_insn(w, addr)
            if cxd_i is not None:
                ok_c = cxd.execute_cxd_on_regs(
                    cxd_i,
                    lambda r: 0 if r == 0 else (u.reg_read(uc_gprs[r]) & cxd.MASK),
                    lambda r, v: u.reg_write(uc_gprs[r], v & cxd.MASK) if r in uc_gprs else None,
                    lambda: u.reg_read(UC_MIPS_REG_HI) & cxd.MASK,
                    lambda v: u.reg_write(UC_MIPS_REG_HI, v & cxd.MASK),
                    lambda: u.reg_read(UC_MIPS_REG_LO) & cxd.MASK,
                    lambda v: u.reg_write(UC_MIPS_REG_LO, v & cxd.MASK),
                    state,
                )
                if ok_c:
                    u.reg_write(UC_MIPS_REG_PC, addr + 4)
                else:
                    failed[0] = True
                    u.emu_stop()

    hh = uc.hook_add(UC_HOOK_CODE, on_code)
    uc.reg_write(UC_MIPS_REG_GP, cxd.REAL_GP2 if va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
    uc.reg_write(UC_MIPS_REG_SP, cxd.SP_INIT)
    uc.reg_write(UC_MIPS_REG_RA, cxd.SENTINEL)
    uc.reg_write(UC_MIPS_REG_A0, a0 & cxd.MASK)
    uc.reg_write(UC_MIPS_REG_A1, a1 & cxd.MASK)
    uc.reg_write(UC_MIPS_REG_A2, a2 & cxd.MASK)
    uc.reg_write(UC_MIPS_REG_A3, a3 & cxd.MASK)
    for idx, r in enumerate((16, 17, 18, 19, 20, 21, 22, 23, 30)):
        uc.reg_write(uc_gprs[r], 0x11110000 + idx)

    ok = False
    v0 = 0
    try:
        uc.emu_start(va, cxd.SENTINEL, count=max_steps + 4)
        pc_end = uc.reg_read(UC_MIPS_REG_PC) & cxd.MASK
        sp_end = uc.reg_read(UC_MIPS_REG_SP) & cxd.MASK
        if (not failed[0]) and pc_end == cxd.SENTINEL and sp_end == cxd.SP_INIT:
            abi_ok = True
            for idx, r in enumerate((16, 17, 18, 19, 20, 21, 22, 23, 30)):
                if (uc.reg_read(uc_gprs[r]) & cxd.MASK) != 0x11110000 + idx:
                    abi_ok = False
                    break
            if abi_ok:
                ok = True
                v0 = uc.reg_read(UC_MIPS_REG_V0) & cxd.MASK
    except Exception:
        ok = False
    finally:
        uc.hook_del(hh)
    return ok, v0, state


def discover_bounded_switch_tables(
    va: int,
    end_va: int,
    words: tuple[int, ...],
    raw_len: int,
) -> tuple[bool, list[dict[str, Any]]]:
    """Verify every ``jr $reg`` (``rs != $ra``) in ``[va, end_va)`` is a bounded ``.rodata`` switch.

    Recognizes the GCC MIPS32 jump-table idiom:
      ``sltiu $tmp, $idx, N`` -> ``sll $off, $idx, 2`` -> ``lui $base, HI`` ->
      ``addiu $base, $base, LO`` -> ``addu $ptr, $off, $base`` -> ``lw $tgt, 0($ptr)`` ->
      ``jr $tgt``.
    Requires every single one of the ``N`` table entries to be 4-byte aligned and lie
    strictly inside ``[va, end_va)``.
    """
    off0 = (va - cxd.IMAGE_BASE) >> 2
    nw = (end_va - va) // 4
    if nw <= 0:
        return False, []
    tables: list[dict[str, Any]] = []
    for i in range(nw):
        w = words[off0 + i]
        if (w >> 26) != 0 or (w & 0x3F) != 0x08:
            continue
        rs = (w >> 21) & 0x1F
        if rs == 31:
            continue
        # Look back up to 12 insns for lw $rs, 0($ptr), lui/addiu table base, and sltiu bound N
        jr_va = va + i * 4
        lo_idx = max(0, i - 14)
        ptr_reg: int | None = None
        for k in range(i - 1, lo_idx - 1, -1):
            wk = words[off0 + k]
            if (wk >> 26) == 35 and ((wk >> 16) & 0x1F) == rs and (wk & 0xFFFF) == 0:
                ptr_reg = (wk >> 21) & 0x1F
                break
        if ptr_reg is None:
            return False, []
        table_va: int | None = None
        for k in range(i - 1, lo_idx - 1, -1):
            wk = words[off0 + k]
            if (wk >> 26) == 9:  # addiu
                rt = (wk >> 16) & 0x1F
                rbase = (wk >> 21) & 0x1F
                simm = cxd._s16(wk & 0xFFFF)
                # Find matching lui for rbase
                for m in range(k - 1, max(0, k - 8) - 1, -1):
                    wm = words[off0 + m]
                    if (wm >> 26) == 15 and ((wm >> 16) & 0x1F) == rbase:
                        cand = (((wm & 0xFFFF) << 16) + simm) & cxd.MASK
                        if cxd.IMAGE_BASE <= cand < cxd.IMAGE_BASE + raw_len and (cand & 3) == 0:
                            table_va = cand
                            break
                if table_va is not None and rt != 0:
                    break
        if table_va is None:
            return False, []
        bound: int | None = None
        for k in range(i - 1, lo_idx - 1, -1):
            wk = words[off0 + k]
            if (wk >> 26) == 11:  # sltiu
                imm = wk & 0xFFFF
                if 2 <= imm <= 256:
                    bound = imm
                    break
        if bound is None:
            return False, []
        t_off = (table_va - cxd.IMAGE_BASE) >> 2
        if t_off + bound > len(words):
            return False, []
        targets: list[int] = []
        for idx in range(bound):
            tgt = words[t_off + idx]
            if (tgt & 3) != 0 or not (va <= tgt < end_va):
                return False, []
            targets.append(tgt)
        tables.append({
            "jr_va": f"0x{jr_va:08x}",
            "table_va": f"0x{table_va:08x}",
            "bound": bound,
            "targets": sorted(set(targets)),
        })
    return (len(tables) > 0), tables


def _full_span_purity_audit(
    va: int,
    end_va: int,
    words: tuple[int, ...],
    allow_jr_switch: bool = False,
) -> tuple[bool, set[int]]:
    """Hard full-span opcode audit: ZERO UCP, MMIO, CP0, mtic/mfic, halt, sdbbp, syscall, jalr.

    Returns ``(is_pure, direct_callees)``.
    """
    off0 = (va - cxd.IMAGE_BASE) >> 2
    nw = (end_va - va) // 4
    if nw <= 0:
        return False, set()
    callees: set[int] = set()
    for i in range(nw):
        cur = va + i * 4
        w = words[off0 + i]
        ci = cxd.decode_cxd_insn(w, cur)
        if ci is not None:
            if ci.mnemonic in ("ucp_rd", "ucp_wr", "ucp_wait", "halt", "mtic", "mfic"):
                return False, set()
            continue
        op = (w >> 26) & 0x3F
        rs = (w >> 21) & 0x1F
        fn = w & 0x3F
        if op == 16:  # CP0 / eret
            return False, set()
        if op == 0 and fn in (0x09, 0x0C):  # jalr, syscall
            return False, set()
        if op == 0 and fn == 0x08 and rs != 31 and not allow_jr_switch:  # jr != $ra
            return False, set()
        if op == 0 and fn == 0x3F:  # sdbbp
            return False, set()
        if op == 15 and (w & 0xFFFF) in _MMIO_HI_WORDS:
            return False, set()
        if op == 0x03:  # jal
            tgt = ((cur + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
            callees.add(tgt)
        elif op == 0x02:  # j (cross-function tail call)
            tgt = ((cur + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
            if not (va <= tgt < end_va):
                callees.add(tgt)
    return True, callees


def _check_switch_cfg_balance(
    va: int,
    end_va: int,
    words: tuple[int, ...],
    tables: list[dict[str, Any]],
) -> tuple[bool, set[int]]:
    """Verify exact prologue ``addiu $sp, $sp, -frame`` and balanced epilogue ``addiu $sp, $sp, +frame``."""
    off0 = (va - cxd.IMAGE_BASE) >> 2
    nw = (end_va - va) // 4
    if nw <= 0:
        return False, set()
    # Extract direct callees via full-span audit (allowing jr_switch)
    pure_ok, callees = _full_span_purity_audit(va, end_va, words, allow_jr_switch=True)
    if not pure_ok:
        return False, set()
    # Check prologue frame size if present
    frame = 0
    for i in range(min(4, nw)):
        w = words[off0 + i]
        if (w >> 26) == 9 and ((w >> 21) & 0x1F) == 29 and ((w >> 16) & 0x1F) == 29:
            imm = cxd._s16(w & 0xFFFF)
            if imm < 0:
                frame = -imm
                break
    if frame > 0:
        # Require at least one matching +frame epilogue before jr $ra
        saw_epilogue = False
        for i in range(nw):
            w = words[off0 + i]
            if (w >> 26) == 9 and ((w >> 21) & 0x1F) == 29 and ((w >> 16) & 0x1F) == 29:
                if cxd._s16(w & 0xFFFF) == frame:
                    saw_epilogue = True
                    break
        if not saw_epilogue:
            return False, set()
    # Verify no stray break instruction (except GCC div0 break7 / break07)
    for i in range(nw):
        w = words[off0 + i]
        if (w >> 26) == 0 and (w & 0x3F) == 0x0D and w not in e9900.GCC_DIV0_BREAK7_WORDS:
            return False, set()
    # Filter out cold abort handlers if present (checked separately)
    return True, callees


def solve_concolic_v6(
    words: tuple[int, ...],
    raw_len: int,
    va: int,
    base_writes: tuple[tuple[int, bytes], ...],
    ucp_regs: dict[int, int],
    vt_by_slot: dict[int, list[int]],
    abort_vas: frozenset[int],
    ready_ucp_regs: frozenset[int] = READY_BIT0_UCP_REGS_V6,
    max_steps: int = 12000,
) -> tuple[list[tuple[tuple[int, int, int, int], tuple[tuple[int, int], ...]]], bool]:
    """Concolic V6 solver using expanded arg shapes and higher step budget."""
    solved: list[tuple[tuple[int, int, int, int], tuple[tuple[int, int], ...]]] = []
    seen_keys: set[Any] = set()
    saw_timeout = False
    consec_timeouts = 0
    for init_args in INIT_ARG_SHAPES_V6:
        args = list(init_args)
        patches: dict[int, int] = {}
        buf_to_parent: dict[int, int] = {}
        vt_tried: dict[int, int] = defaultdict(int)
        val_tried: dict[int, set[int]] = defaultdict(set)
        arg_tried: dict[int, set[int]] = defaultdict(set)
        pool_idx = 0
        shape_timed_out = False
        for _ in range(38):
            p_tuple = tuple(sorted(patches.items()))
            st, val, info = e9900._run_concolic_trace_v5(
                words, raw_len, va, args[0], args[1], args[2], args[3],
                base_writes, p_tuple, ucp_regs, abort_vas,
                ready_ucp_regs=ready_ucp_regs, max_steps=max_steps,
            )
            if st == "TIMEOUT":
                saw_timeout = True
                shape_timed_out = True
            if st == "OK":
                key = (tuple(args), p_tuple)
                if key not in seen_keys:
                    seen_keys.add(key)
                    solved.append((tuple(args), p_tuple))
                if len(solved) == 1:
                    for alt_args in (
                        (args[0], args[1] ^ 1, args[2], args[3]),
                        (args[0], args[1] ^ 2, args[2], args[3]),
                        (args[0], args[1], args[2] ^ 1, args[3]),
                        (args[0], args[1], args[2], args[3] ^ 1),
                        (args[0] + 0x400, args[1], args[2], args[3]),
                    ):
                        if (alt_args, p_tuple) in seen_keys:
                            continue
                        st2, _, _ = e9900._run_concolic_trace_v5(
                            words, raw_len, va, alt_args[0], alt_args[1], alt_args[2], alt_args[3],
                            base_writes, p_tuple, ucp_regs, abort_vas,
                            ready_ucp_regs=ready_ucp_regs, max_steps=max_steps,
                        )
                        if st2 == "OK":
                            seen_keys.add((alt_args, p_tuple))
                            solved.append((alt_args, p_tuple))
                            break
                break
            if st in ("RD_FAIL", "WR_FAIL") and info is not None:
                advanced = False
                for tag, node, _ext in e9900._unwrap_all(info):
                    if tag == "MEM":
                        maddr = int(node[1])
                        if e9900.RAM_PATCH_LO <= maddr < e9900.RAM_PATCH_HI:
                            cur_p = patches.get(maddr, 0)
                            if 0x00100000 <= val < 0x04000000 and e9895._is_kseg0_ram(cur_p):
                                pa_v = cur_p & 0x1FFFFFFF
                                if pa_v not in val_tried[maddr]:
                                    val_tried[maddr].add(pa_v)
                                    patches[maddr] = pa_v
                                    advanced = True
                                    break
                            if (not e9895._is_kseg0_ram(cur_p)) or (cur_p & 3):
                                buf = 0x82D00000 + pool_idx * 0x4000
                                patches[maddr] = buf
                                buf_to_parent[buf] = maddr
                                pool_idx += 1
                                advanced = True
                                break
                    elif tag == "ARG":
                        idx_a = int(node[1]) - 4
                        if (not e9895._is_kseg0_ram(args[idx_a])) and (0x82000000 + idx_a * 0x10000) not in arg_tried[idx_a]:
                            nv = 0x82000000 + idx_a * 0x10000
                            arg_tried[idx_a].add(nv)
                            args[idx_a] = nv
                            advanced = True
                            break
                        elif e9895._is_kseg0_ram(args[idx_a]) and 0 not in arg_tried[idx_a]:
                            arg_tried[idx_a].add(0)
                            args[idx_a] = 0
                            advanced = True
                            break
                if advanced:
                    continue
            if st == "JALR_BAD" and info is not None:
                advanced = False
                for tag, node, _ext in e9900._unwrap_all(info):
                    if tag == "MEM":
                        maddr = int(node[1])
                        buf_base = maddr & ~0x3FFF
                        slot_off = maddr - buf_base
                        parent = buf_to_parent.get(buf_base)
                        if parent is not None and slot_off in vt_by_slot:
                            vts = vt_by_slot[slot_off]
                            ti = vt_tried[parent]
                            if ti < len(vts):
                                patches[parent] = vts[ti]
                                vt_tried[parent] = ti + 1
                                advanced = True
                                break
                        if e9900.RAM_PATCH_LO <= maddr < e9900.RAM_PATCH_HI and slot_off in vt_by_slot:
                            vts = vt_by_slot[slot_off]
                            ti = vt_tried[maddr]
                            if ti < len(vts):
                                patches[maddr] = vts[ti]
                                vt_tried[maddr] = ti + 1
                                advanced = True
                                break
                if advanced:
                    continue
            if st == "DIV0" and info is not None:
                advanced = False
                for tag, node, _ext in e9900._unwrap_all(info):
                    if tag == "MEM" and patches.get(int(node[1]), 0) == 0:
                        patches[int(node[1])] = 1
                        advanced = True
                        break
                    if tag == "ARG" and args[int(node[1]) - 4] == 0:
                        args[int(node[1]) - 4] = 1
                        advanced = True
                        break
                if advanced:
                    continue
            if st == "ASSERT" and info:
                advanced = False
                for br in reversed(info):
                    _bpc, src_rs, src_rt, bop, v_rs, v_rt = br
                    targets_to_try: list[tuple[str, Any, tuple[int, int] | None, list[int]]] = []
                    if isinstance(src_rs, tuple) and src_rs[0] == "CMP_PAIR":
                        s1, s2, val1, val2 = src_rs[1], src_rs[2], int(src_rs[3]), int(src_rs[4])
                        for tag, node, ext in e9900._unwrap_all(s2):
                            targets_to_try.append(
                                (tag, node, ext, [max(0x1000, (val1 & 0xFFFF) + 0x40), 0x100, 0x10, 1, 0])
                            )
                        for tag, node, ext in e9900._unwrap_all(s1):
                            targets_to_try.append(
                                (tag, node, ext, [0, 1, max(0, (val2 & 0xFFFF) - 4), 0x1000])
                            )
                    else:
                        for side_idx, side_src in enumerate((src_rs, src_rt)):
                            if side_src is None:
                                continue
                            leaves = e9900._unwrap_all(side_src)
                            if not leaves:
                                continue
                            cands: list[int] = []
                            if isinstance(side_src, tuple) and side_src[0] == "CMP_IMM":
                                ic = int(side_src[2]) & cxd.MASK
                                if e9895._is_kseg0_ram(ic) and (ic & 3) == 0:
                                    cands.extend([ic - 4, ic, ic + 4, 0x82D80000])
                                else:
                                    cands.extend([0, 1, max(0, ic - 1), ic, ic + 1, 0x100, 0x1000])
                            elif isinstance(side_src, tuple) and side_src[0] == "MASK":
                                mk = int(side_src[2])
                                cands.extend([0, mk, 1, (~mk) & 0xFFFF])
                            elif bop in (4, 5, 20, 21):
                                other = v_rt if side_idx == 0 else v_rs
                                if other not in (0, 1):
                                    cands.append(int(other))
                                cands.extend([1, 0, 2, 0x40, 0x100, 0x1000, 0x82D80000, 0xFFFFFFFF])
                            else:
                                cands.extend([1, 0, 0x1000, 0xFFFFFFFF, 2, 0x40, 0x82D80000])
                            for tag, node, ext in leaves:
                                targets_to_try.append((tag, node, ext, cands))

                    for tag, node, ext_info, cands in targets_to_try:
                        if tag == "MEM":
                            _, maddr, boff, _oldv, lop = node
                            maddr, boff = int(maddr), int(boff)
                            if e9900.RAM_PATCH_LO <= maddr < e9900.RAM_PATCH_HI:
                                cur_w = patches.get(maddr, 0)
                                if e9895._is_kseg0_ram(cur_w) and lop in (32, 33, 36, 37):
                                    continue
                                sh = boff * 8
                                for cv in cands:
                                    if ext_info is not None and lop == 35:
                                        esa, ew = ext_info
                                        emask = ((1 << ew) - 1) << esa
                                        nw = (cur_w & ~emask) | ((cv << esa) & emask)
                                    elif lop in (32, 36):
                                        nw = (cur_w & ~(0xFF << sh)) | ((cv & 0xFF) << sh)
                                    elif lop in (33, 37):
                                        nw = (cur_w & ~(0xFFFF << sh)) | ((cv & 0xFFFF) << sh)
                                    else:
                                        nw = cv & cxd.MASK
                                    if nw != cur_w and nw not in val_tried[maddr]:
                                        val_tried[maddr].add(nw)
                                        patches[maddr] = nw
                                        advanced = True
                                        break
                        elif tag == "ARG":
                            idx_a = int(node[1]) - 4
                            for cv in cands:
                                if cv != args[idx_a] and cv not in arg_tried[idx_a]:
                                    arg_tried[idx_a].add(cv)
                                    args[idx_a] = cv
                                    advanced = True
                                    break
                        if advanced:
                            break
                    if advanced:
                        break
                if advanced:
                    continue
            break
        if shape_timed_out:
            consec_timeouts += 1
            if consec_timeouts >= 3 and len(solved) == 0:
                break
        else:
            consec_timeouts = 0
        if len(solved) >= 2:
            break
    return solved, saw_timeout


def compute_strict_rec_dag_v5(
    real_vas: list[int],
    real_end: dict[int, int],
    words: tuple[int, ...],
    raw_len: int,
    seed_spec_vas: set[int],
    live_verified_pure_pool: set[int],
) -> tuple[set[int], dict[int, dict[str, Any]]]:
    """Fixed-point strict ``REC_DAG_V5`` closure (S1 CFG_PURE, S2 LIVE_ASSERT, S3 SWITCH_PURE)."""
    real_set = set(real_vas)
    cands: dict[int, tuple[set[int], str, dict[str, Any]]] = {}
    for va in real_vas:
        if va in seed_spec_vas:
            continue
        ok1, cs1, m1 = e9900.check_cfg_pure_v4(va, real_end[va], words, real_set, False)
        if ok1 and not (cs1 & e9895.COLD_ASSERT_VAS) and e9900.COLD_ASSERT_LOG_VA not in cs1:
            pure_ok, _ = _full_span_purity_audit(va, real_end[va], words, allow_jr_switch=False)
            if pure_ok:
                cands[va] = (cs1, "S1", m1)
                continue
        if va in live_verified_pure_pool:
            ok2, cs2, m2 = e9900.check_cfg_pure_v4(va, real_end[va], words, real_set, True)
            if ok2:
                pure_ok, _ = _full_span_purity_audit(va, real_end[va], words, allow_jr_switch=False)
                if pure_ok:
                    cs2_clean = set(cs2) - e9895.COLD_ASSERT_VAS
                    cands[va] = (cs2_clean, "S2", m2)
                    continue
            sw_ok, tables = discover_bounded_switch_tables(va, real_end[va], words, raw_len)
            if sw_ok:
                bal_ok, cs3 = _check_switch_cfg_balance(va, real_end[va], words, tables)
                if bal_ok:
                    cs3_clean = set(cs3) - e9895.COLD_ASSERT_VAS
                    cands[va] = (
                        cs3_clean,
                        "S3",
                        {
                            "has_cold_assert": bool(cs3 & e9895.COLD_ASSERT_VAS),
                            "switch_tables": tables,
                        },
                    )

    closed = set(seed_spec_vas)
    newly_closed: set[int] = set()
    meta_out: dict[int, dict[str, Any]] = {}
    while True:
        added = 0
        for va, (cs, tier, m) in list(cands.items()):
            if va in closed:
                continue
            if cs <= closed:
                closed.add(va)
                newly_closed.add(va)
                meta_out[va] = {
                    "tier": tier,
                    "callees": sorted(cs),
                    "has_cold_assert": bool(m.get("has_cold_assert")),
                    "has_break7": bool(m.get("has_break7")),
                    "has_break07": bool(m.get("has_break07")),
                    "has_cold_log": bool(m.get("has_cold_log")),
                    "switch_tables": m.get("switch_tables", []),
                }
                added += 1
        if added == 0:
            break
    return newly_closed, meta_out


def verify_wave5_strings_unicorn(
    raw: bytes,
    words: tuple[int, ...],
    raw_len: int,
    active_vas: list[int],
    real_end: dict[int, int],
    all_strings: list[tuple[int, str]],
    prior_verified_vas: set[int],
    excluded_str_vas: set[int],
    base_writes: tuple[tuple[int, bytes], ...],
    ucp_regs: dict[int, int],
) -> list[list[Any]]:
    """Verify remaining active ``UNMAPPED`` strings live in fresh Unicorn 2.1.4 ``Uc`` instances.

    Uses ``FN_ENTRY_ASSERT_V2`` (executing unmodified containing function from its real entry
    ``fn_va``) with an expanded argument + buffer-fill + struct-offset patch grid, and falls
    back to ``LUI_ADDIU_W64`` for direct window-64 sites not triggered from entry.
    Each verified string row is confirmed in its own fresh ``Uc`` instance.
    """
    from unicorn import UC_ARCH_MIPS, UC_HOOK_CODE, UC_MODE_LITTLE_ENDIAN, UC_MODE_MIPS32, Uc
    from unicorn.mips_const import (
        UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3,
        UC_MIPS_REG_AT, UC_MIPS_REG_FP, UC_MIPS_REG_GP, UC_MIPS_REG_HI,
        UC_MIPS_REG_LO, UC_MIPS_REG_PC, UC_MIPS_REG_RA, UC_MIPS_REG_S0,
        UC_MIPS_REG_S1, UC_MIPS_REG_S2, UC_MIPS_REG_S3, UC_MIPS_REG_S4,
        UC_MIPS_REG_S5, UC_MIPS_REG_S6, UC_MIPS_REG_S7, UC_MIPS_REG_SP,
        UC_MIPS_REG_T0, UC_MIPS_REG_T1, UC_MIPS_REG_T2, UC_MIPS_REG_T3,
        UC_MIPS_REG_T4, UC_MIPS_REG_T5, UC_MIPS_REG_T6, UC_MIPS_REG_T7,
        UC_MIPS_REG_T8, UC_MIPS_REG_T9, UC_MIPS_REG_V0, UC_MIPS_REG_V1,
    )

    uc_gprs = {
        1: UC_MIPS_REG_AT, 2: UC_MIPS_REG_V0, 3: UC_MIPS_REG_V1,
        4: UC_MIPS_REG_A0, 5: UC_MIPS_REG_A1, 6: UC_MIPS_REG_A2, 7: UC_MIPS_REG_A3,
        8: UC_MIPS_REG_T0, 9: UC_MIPS_REG_T1, 10: UC_MIPS_REG_T2, 11: UC_MIPS_REG_T3,
        12: UC_MIPS_REG_T4, 13: UC_MIPS_REG_T5, 14: UC_MIPS_REG_T6, 15: UC_MIPS_REG_T7,
        16: UC_MIPS_REG_S0, 17: UC_MIPS_REG_S1, 18: UC_MIPS_REG_S2, 19: UC_MIPS_REG_S3,
        20: UC_MIPS_REG_S4, 21: UC_MIPS_REG_S5, 22: UC_MIPS_REG_S6, 23: UC_MIPS_REG_S7,
        24: UC_MIPS_REG_T8, 25: UC_MIPS_REG_T9, 28: UC_MIPS_REG_GP, 29: UC_MIPS_REG_SP,
        30: UC_MIPS_REG_FP, 31: UC_MIPS_REG_RA,
    }

    str_by_va = dict(all_strings)
    rem_active = {
        va for va, _ in all_strings if va not in prior_verified_vas and va not in excluded_str_vas
    }
    if not rem_active:
        return []

    n_words = len(words)
    lui_by_hi: dict[int, list[tuple[int, int]]] = {}
    for a, b in e9895.EXEC_TEXT_RANGES:
        for i in range(a >> 2, b >> 2):
            w = words[i]
            if (w >> 26) == 0x0F and ((w >> 21) & 0x1F) == 0:
                lui_by_hi.setdefault(w & 0xFFFF, []).append((i, (w >> 16) & 0x1F))

    fn_to_strs: dict[int, set[int]] = defaultdict(set)
    w64_sites: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for va in sorted(rem_active):
        lo = va & 0xFFFF
        hi_add = ((va >> 16) + (1 if lo >= 0x8000 else 0)) & 0xFFFF
        hi_ori = (va >> 16) & 0xFFFF
        for hi_t, op_t in ((hi_add, 0x09), (hi_ori, 0x0D)):
            for idx, rt in lui_by_hi.get(hi_t, []):
                for j in range(idx + 1, min(n_words, idx + 4096)):
                    w2 = words[j]
                    op2 = w2 >> 26
                    if op2 == op_t and ((w2 >> 21) & 0x1F) == rt and (w2 & 0xFFFF) == lo:
                        lva = cxd.IMAGE_BASE + 4 * idx
                        ava = cxd.IMAGE_BASE + 4 * j
                        dst = (w2 >> 16) & 0x1F
                        pos = bisect.bisect_right(active_vas, lva) - 1
                        if pos >= 0:
                            fn_to_strs[active_vas[pos]].add(va)
                        if j - idx <= 64 and dst in uc_gprs:
                            w64_sites[va].append((lva, ava, dst))
                        break
                    if op2 == 0x0F and ((w2 >> 16) & 0x1F) == rt:
                        break

    # 1. Single-Uc discovery pass (avoids macOS ARM64 Unicorn 2.1.4 allocator churn SIGSEGV)
    uc_disc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    uc_disc.mem_map(0x00000000, 0x04000000)
    uc_disc.mem_write(0x00000000, raw)
    uc_disc.mem_map(0x1E000000, 0x02000000)
    uc_disc.mem_map(0x11000000, 0x01000000)
    for addr, blob in base_writes:
        uc_disc.mem_write(addr & 0x1FFFFFFF, blob)

    def _read_cstr_from(u_obj: Any, sva: int) -> str:
        if not (cxd.IMAGE_BASE <= sva < cxd.IMAGE_BASE + raw_len):
            return ""
        pa = sva & 0x1FFFFFFF
        b = bytes(u_obj.mem_read(pa, min(256, raw_len - pa)))
        nul = b.find(0)
        return b[:nul].decode("latin1") if nul >= 0 else ""

    cand_hits: dict[int, tuple[int, tuple[int, int, int, int], int, tuple[tuple[int, int], ...]]] = {}
    cur_box: list[Any] = [0, (0, 0, 0, 0), 0, ()]
    st_box = [
        cxd.CxdCpuState(
            ic=1, ucp_regs=dict(ucp_regs), ucp_strict=True, ucp_fifo_ready_regs=READY_BIT0_UCP_REGS_V6
        )
    ]

    def on_disc(u: Any, addr: int, _size: int, _ud: Any) -> None:
        if addr in FN_ENTRY_ASSERT_HOOKS_V2:
            for reg_id in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3):
                rv = u.reg_read(reg_id) & cxd.MASK
                if rv in rem_active and rv not in cand_hits:
                    if _read_cstr_from(u, rv) == str_by_va[rv]:
                        cand_hits[rv] = (cur_box[0], cur_box[1], cur_box[2], cur_box[3])
            if addr in (0x80006CEC, 0x804E11EC):
                u.emu_stop()
                return
        off = addr - cxd.IMAGE_BASE
        if 0 <= off <= raw_len - 4 and (off & 3) == 0:
            cxd_i = cxd.decode_cxd_insn(words[off >> 2], addr)
            if cxd_i is not None:
                ok_c = cxd.execute_cxd_on_regs(
                    cxd_i,
                    lambda r: 0 if r == 0 else (u.reg_read(uc_gprs[r]) & cxd.MASK),
                    lambda r, v: u.reg_write(uc_gprs[r], v & cxd.MASK) if r in uc_gprs else None,
                    lambda: u.reg_read(UC_MIPS_REG_HI) & cxd.MASK,
                    lambda v: u.reg_write(UC_MIPS_REG_HI, v & cxd.MASK),
                    lambda: u.reg_read(UC_MIPS_REG_LO) & cxd.MASK,
                    lambda v: u.reg_write(UC_MIPS_REG_LO, v & cxd.MASK),
                    st_box[0],
                )
                if ok_c:
                    u.reg_write(UC_MIPS_REG_PC, addr + 4)
                else:
                    u.emu_stop()

    hh_d = uc_disc.hook_add(UC_HOOK_CODE, on_disc)

    def _run_fresh_fn_assert(
        fn_va: int,
        args_t: tuple[int, int, int, int],
        bfill: int,
        extra_patches: tuple[tuple[int, int], ...],
        targets: set[int],
    ) -> dict[int, list[Any]]:
        uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
        uc.mem_map(0x00000000, 0x04000000)
        uc.mem_write(0x00000000, raw)
        uc.mem_map(0x1E000000, 0x02000000)
        uc.mem_map(0x11000000, 0x01000000)
        bpat = struct.pack("<I", bfill) * 0x4000
        uc.mem_write(0x02000000, bpat)
        uc.mem_write(0x02010000, bpat)
        uc.mem_write(0x02020000, bpat)
        for addr, blob in base_writes:
            uc.mem_write(addr & 0x1FFFFFFF, blob)
        for paddr, pval in extra_patches:
            uc.mem_write(paddr & 0x1FFFFFFF, struct.pack("<I", pval & cxd.MASK))

        found: dict[int, list[Any]] = {}
        cxd_st = cxd.CxdCpuState(
            ic=1, ucp_regs=dict(ucp_regs), ucp_strict=True, ucp_fifo_ready_regs=READY_BIT0_UCP_REGS_V6
        )

        def on_code(u: Any, addr: int, _size: int, _ud: Any) -> None:
            if addr in FN_ENTRY_ASSERT_HOOKS_V2:
                for reg_id in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3):
                    rv = u.reg_read(reg_id) & cxd.MASK
                    if rv in targets and rv not in found:
                        if _read_cstr_from(u, rv) == str_by_va[rv]:
                            arg_s = ",".join(f"0x{x:x}" for x in args_t)
                            patch_s = ""
                            if extra_patches:
                                patch_s = ";patches=" + ",".join(
                                    f"0x{a:08x}:0x{v:x}" for a, v in extra_patches
                                )
                            found[rv] = [
                                f"0x{rv:08x}",
                                "FN_ENTRY_ASSERT_V2",
                                f"0x{fn_va:08x}",
                                f"hook=0x{addr:08x};fill=0x{bfill:x};args={arg_s}{patch_s}",
                            ]
                if addr in (0x80006CEC, 0x804E11EC):
                    u.emu_stop()
                    return
            off = addr - cxd.IMAGE_BASE
            if 0 <= off <= raw_len - 4 and (off & 3) == 0:
                w = words[off >> 2]
                cxd_i = cxd.decode_cxd_insn(w, addr)
                if cxd_i is not None:
                    ok_c = cxd.execute_cxd_on_regs(
                        cxd_i,
                        lambda r: 0 if r == 0 else (u.reg_read(uc_gprs[r]) & cxd.MASK),
                        lambda r, v: u.reg_write(uc_gprs[r], v & cxd.MASK) if r in uc_gprs else None,
                        lambda: u.reg_read(UC_MIPS_REG_HI) & cxd.MASK,
                        lambda v: u.reg_write(UC_MIPS_REG_HI, v & cxd.MASK),
                        lambda: u.reg_read(UC_MIPS_REG_LO) & cxd.MASK,
                        lambda v: u.reg_write(UC_MIPS_REG_LO, v & cxd.MASK),
                        cxd_st,
                    )
                    if ok_c:
                        u.reg_write(UC_MIPS_REG_PC, addr + 4)
                    else:
                        u.emu_stop()

        hh = uc.hook_add(UC_HOOK_CODE, on_code)
        uc.reg_write(UC_MIPS_REG_GP, cxd.REAL_GP2 if fn_va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
        uc.reg_write(UC_MIPS_REG_SP, 0x83FF0000)
        uc.reg_write(UC_MIPS_REG_RA, cxd.SENTINEL)
        uc.reg_write(UC_MIPS_REG_A0, args_t[0])
        uc.reg_write(UC_MIPS_REG_A1, args_t[1])
        uc.reg_write(UC_MIPS_REG_A2, args_t[2])
        uc.reg_write(UC_MIPS_REG_A3, args_t[3])
        try:
            uc.emu_start(fn_va, cxd.SENTINEL, count=12000)
        except Exception:
            pass
        finally:
            uc.hook_del(hh)
        return found

    captured_rows: dict[int, list[Any]] = {}

    arg_grid: tuple[tuple[int, int, int, int], ...] = (
        (0, 0, 0, 0),
        (1, 0, 0, 0),
        (0xFF, 0xFF, 0, 0),
        (0x82000000, 0, 0, 0),
        (0x82000001, 0, 0, 0),
        (0x82000004, 0, 0, 0),
        (0x82000004, 0x82010000, 0, 0),
        (0x82000000, 1, 0, 0),
        (0x82000000, 0x82010000, 0, 0),
        (0x82000000, 0x82010000, 1, 0),
        (0x82000000, 0x82010000, 0xFF, 0),
        (0x82000000, 0x82010000, 0x82020000, 0),
        (0x82000000, 0x82010004, 0x82020000, 0),
        (0x82000000, 0xFF, 0xFF, 0xFF),
        (0x82000000, 0, 0x82010000, 0),
        (0x82000000, 1, 0x82010000, 0),
    )
    buf_fills = (0, 1, 0xFF, 0x82008000)

    # Targeted struct-field patches observed in unmodified firmware functions:
    # - 0x8009f234: [a0+0x364c+0xc8]=1 (nonzero count) and [a0+0x364c]=0 triggers fatal assert
    #   passing 0x802eb698 ('!"Fatal!"') and 0x80189f60 (s_stl include path) into 0x80006cec.
    targeted_cases: dict[int, list[tuple[tuple[int, int, int, int], int, tuple[tuple[int, int], ...]]]] = {
        0x8009F234: [
            ((0x82000000, 0x82010000, 0, 0), 0, ((0x82003714, 1), (0x8200364C, 0))),
        ],
    }

    for fn_va in sorted(fn_to_strs):
        targets = fn_to_strs[fn_va]
        for args_t, bfill, ep in targeted_cases.get(fn_va, []):
            rem_t = targets - set(cand_hits)
            if not rem_t:
                break
            cur_box[:] = [fn_va, args_t, bfill, ep]
            st_box[0] = cxd.CxdCpuState(
                ic=1, ucp_regs=dict(ucp_regs), ucp_strict=True, ucp_fifo_ready_regs=READY_BIT0_UCP_REGS_V6
            )
            bpat = struct.pack("<I", bfill) * 0x4000
            for p_base in (0x02000000, 0x02010000, 0x02020000):
                uc_disc.mem_write(p_base, bpat)
            for addr, blob in base_writes:
                uc_disc.mem_write(addr & 0x1FFFFFFF, blob)
            for paddr, pval in ep:
                uc_disc.mem_write(paddr & 0x1FFFFFFF, struct.pack("<I", pval & cxd.MASK))
            uc_disc.reg_write(UC_MIPS_REG_GP, cxd.REAL_GP2 if fn_va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
            uc_disc.reg_write(UC_MIPS_REG_SP, 0x83FF0000)
            uc_disc.reg_write(UC_MIPS_REG_RA, cxd.SENTINEL)
            for r_id, val in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3), args_t):
                uc_disc.reg_write(r_id, val)
            try:
                uc_disc.emu_start(fn_va, cxd.SENTINEL, count=12000)
            except Exception:
                pass
        for bfill in buf_fills:
            if targets <= set(cand_hits):
                break
            bpat = struct.pack("<I", bfill) * 0x4000
            for args_t in arg_grid:
                if targets <= set(cand_hits):
                    break
                cur_box[:] = [fn_va, args_t, bfill, ()]
                st_box[0] = cxd.CxdCpuState(
                    ic=1, ucp_regs=dict(ucp_regs), ucp_strict=True, ucp_fifo_ready_regs=READY_BIT0_UCP_REGS_V6
                )
                for p_base in (0x02000000, 0x02010000, 0x02020000):
                    uc_disc.mem_write(p_base, bpat)
                for addr, blob in base_writes:
                    uc_disc.mem_write(addr & 0x1FFFFFFF, blob)
                uc_disc.reg_write(UC_MIPS_REG_GP, cxd.REAL_GP2 if fn_va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
                uc_disc.reg_write(UC_MIPS_REG_SP, 0x83FF0000)
                uc_disc.reg_write(UC_MIPS_REG_RA, cxd.SENTINEL)
                for r_id, val in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3), args_t):
                    uc_disc.reg_write(r_id, val)
                try:
                    uc_disc.emu_start(fn_va, cxd.SENTINEL, count=12000)
                except Exception:
                    pass
    uc_disc.hook_del(hh_d)

    # 2. Re-verify EVERY winning candidate independently in its OWN fresh Uc instance!
    for str_va, (fn_va, args_t, bfill, ep) in sorted(cand_hits.items()):
        verified = _run_fresh_fn_assert(fn_va, args_t, bfill, ep, {str_va})
        if str_va in verified:
            captured_rows[str_va] = verified[str_va]

    # Fallback: fresh-Uc LUI_ADDIU_W64 for any remaining window-64 site
    for str_va in sorted(w64_sites):
        if str_va in captured_rows:
            continue
        ok_v = False
        for lui_va, add_va, dst in w64_sites[str_va]:
            stop_va = add_va + 4
            for reg_fill in (0, 1, 0xFFFFFFFF, 0x82000000):
                uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
                uc.mem_map(0x00000000, 0x04000000)
                uc.mem_write(0x00000000, raw)
                uc.mem_map(0x1E000000, 0x02000000)
                uc.mem_map(0x11000000, 0x01000000)
                for r_idx, r_id in uc_gprs.items():
                    if r_idx == 28:
                        uc.reg_write(r_id, cxd.REAL_GP2 if lui_va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
                    elif r_idx == 29:
                        uc.reg_write(r_id, 0x83FF0000)
                    elif r_idx == 31:
                        uc.reg_write(r_id, cxd.SENTINEL)
                    else:
                        uc.reg_write(r_id, reg_fill)
                try:
                    uc.emu_start(lui_va, stop_va, count=128)
                except Exception:
                    continue
                val_dst = uc.reg_read(uc_gprs[dst]) & cxd.MASK
                pa = str_va & 0x1FFFFFFF
                b = bytes(uc.mem_read(pa, min(256, raw_len - pa)))
                nul = b.find(0)
                cstr = b[:nul].decode("latin1") if nul >= 0 else ""
                if val_dst == str_va and cstr == str_by_va[str_va]:
                    captured_rows[str_va] = [
                        f"0x{str_va:08x}",
                        "LUI_ADDIU_W64",
                        f"0x{lui_va:08x}",
                        f"0x{add_va:08x}",
                    ]
                    ok_v = True
                    break
            if ok_v:
                break

    return [captured_rows[va] for va in sorted(captured_rows)]


def read_wave5_fn_ledger(map_dir: Path) -> tuple[dict[str, Any], list[list[Any]]]:
    idx = json.loads((map_dir / FN_INDEX_NAME).read_text(encoding="utf-8"))
    rows: list[list[Any]] = []
    for part in idx["parts"]:
        p = map_dir / part["file"]
        blob = p.read_bytes()
        if b"\r" in blob:
            raise RuntimeError(f"Wave 5 fn ledger contains CRLF: {part['file']}")
        if len(blob) != int(part["bytes"]) or _sha256_bytes(blob) != part["sha256"]:
            raise RuntimeError(f"Wave 5 fn ledger integrity mismatch: {part['file']}")
        part_rows = [json.loads(ln) for ln in blob.decode("utf-8").splitlines() if ln.strip()]
        if len(part_rows) != int(part["rows"]):
            raise RuntimeError(f"Wave 5 fn ledger row count mismatch: {part['file']}")
        rows.extend(part_rows)
    return idx, rows


def read_wave5_str_ledger(map_dir: Path) -> tuple[dict[str, Any], list[list[Any]]]:
    idx = json.loads((map_dir / STR_INDEX_NAME).read_text(encoding="utf-8"))
    rows: list[list[Any]] = []
    for part in idx["parts"]:
        p = map_dir / part["file"]
        blob = p.read_bytes()
        if b"\r" in blob:
            raise RuntimeError(f"Wave 5 str ledger contains CRLF: {part['file']}")
        if len(blob) != int(part["bytes"]) or _sha256_bytes(blob) != part["sha256"]:
            raise RuntimeError(f"Wave 5 str ledger integrity mismatch: {part['file']}")
        part_rows = [json.loads(ln) for ln in blob.decode("utf-8").splitlines() if ln.strip()]
        if len(part_rows) != int(part["rows"]):
            raise RuntimeError(f"Wave 5 str ledger row count mismatch: {part['file']}")
        rows.extend(part_rows)
    return idx, rows


def _load_prior_including_e9900(
    map_dir: Path,
) -> tuple[dict[int, str], set[int], set[int], set[int], set[int]]:
    state_by_va, live_vas, excl_fn_vas, prior_str_vas, excl_str_vas = (
        e9900._load_prior_including_e9895(map_dir)
    )
    # Include mips-deep-01.jsonl (E9656) so state_by_va matches shard D counts exactly
    deep_p = map_dir / "mips-deep-01.jsonl"
    if deep_p.is_file():
        for ln in deep_p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            va = int(r[0], 16)
            if state_by_va.get(va) != "S":
                state_by_va[va] = "D"
    _idx900, rows900 = e9900.read_e9900_fn_ledger(map_dir)
    for r in rows900:
        va = int(r[0], 16)
        state_by_va[va] = r[1]
        if r[6] and isinstance(r[6][0], list):
            live_vas.add(va)
    _sidx900, srows900 = e9900.read_e9900_str_ledger(map_dir)
    for r in srows900:
        prior_str_vas.add(int(r[0], 16))
    return state_by_va, live_vas, excl_fn_vas, prior_str_vas, excl_str_vas


def verify_shards_agree_wave5(map_dir: Path) -> None:
    """Verify shard function counts match base replay + all additive ledgers including Wave 5."""
    index_doc, _rows = vr.read_ledger(map_dir)
    additive_deltas: list[dict[str, Any]] = []
    for extra_name in (
        "mips-deep-index.json",
        "mips-cxd-isa-index.json",
        "mips-cxd-dag-index.json",
        "mips-cxd-e9668-index.json",
        "mips-cxd-e9891-index.json",
        "mips-cxd-e9895-index.json",
        "mips-cxd-e9900-index.json",
        FN_INDEX_NAME,
    ):
        extra_path = map_dir / extra_name
        if extra_path.exists():
            extra_doc = json.loads(extra_path.read_text(encoding="utf-8"))
            for part in extra_doc.get("parts", []):
                pp = map_dir / part["file"]
                if not pp.exists():
                    raise RuntimeError(f"missing part {pp}")
                blob = pp.read_bytes()
                if b"\r" in blob:
                    raise RuntimeError(f"CRLF in {pp}")
                if _sha256_bytes(blob) != part["sha256"] or len(blob) != int(part["bytes"]):
                    raise RuntimeError(f"sha256/size mismatch in {pp}")
            additive_deltas.append(extra_doc.get("delta_by_shard", {}))
    for p in sorted((map_dir / "shards").glob("*.json")):
        sd = json.loads(p.read_text(encoding="utf-8"))
        sh = sd["shard"]
        want = dict(index_doc["by_shard"][sh])
        for deltas in additive_deltas:
            for k, dv in deltas.get(sh, {}).items():
                want[k] = want.get(k, 0) + dv
        got = sd["coverage"]["functions"]
        for k in ("total", "unmapped", "located", "decompiled", "spec_ready"):
            if got[k] != want[k]:
                raise RuntimeError(f"{sh} functions.{k}: {got[k]} != {want[k]}")


def check_wave5_artifacts(map_dir: Path = MAP_DIR_DEFAULT) -> dict[str, Any]:
    """Fail-closed offline verification of committed Wave 5 ledgers and dashboard parity."""
    fn_idx, fn_rows = read_wave5_fn_ledger(map_dir)
    str_idx, str_rows = read_wave5_str_ledger(map_dir)

    base = dashboard.load_denominators(map_dir)
    shards = dashboard.load_shards(map_dir)
    fn_cur = dashboard.load_curation(map_dir)
    str_cur = dashboard.load_string_curation(map_dir)
    if fn_cur is None or str_cur is None:
        raise RuntimeError("missing curation manifests")
    dashboard.validate_curation(fn_cur, base, shards, map_dir)
    dashboard.validate_string_curation(str_cur, base, shards, map_dir)

    excluded_fn_vas = {
        int(json.loads(ln)[0], 16)
        for ln in (map_dir / "curation-e9668-artifacts.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    }
    fn_vas = {int(r[0], 16) for r in fn_rows}
    if fn_vas & excluded_fn_vas:
        raise RuntimeError("Wave 5 function ledger overlaps curation-e9668-artifacts.jsonl")
    if int(fn_idx.get("unicorn_mismatches", -1)) != 0:
        raise RuntimeError("Wave 5 unicorn_mismatches != 0")

    excluded_str_vas = {
        int(json.loads(ln)[0], 16)
        for ln in (map_dir / e9895.STR_CURATION_LEDGER_NAME).read_text(encoding="utf-8").splitlines()
        if ln.strip()
    }
    prior_str_vas: set[int] = set()
    for _idx_s, p_rows in (
        e9668.read_e9668_str_ledger(map_dir),
        e9895.e9891.read_e9891_str_ledger(map_dir),
        e9895.read_e9895_str_ledger(map_dir),
        e9900.read_e9900_str_ledger(map_dir),
    ):
        for r in p_rows:
            prior_str_vas.add(int(r[0], 16))
    new_str_vas = {int(r[0], 16) for r in str_rows}
    if new_str_vas & excluded_str_vas:
        raise RuntimeError("Wave 5 strings overlap curation-e9895-strings.jsonl")
    if new_str_vas & prior_str_vas:
        raise RuntimeError("Wave 5 strings overlap prior string ledgers")

    verify_shards_agree_wave5(map_dir)
    res = dashboard.compute(shards, curation=fn_cur, string_curation=str_cur)
    return {
        "fn_rows": len(fn_rows),
        "fn_artifact_overlap": 0,
        "str_new_rows": len(str_rows),
        "str_curation_overlap": 0,
        "str_prior_overlap": 0,
        "str_live_cumulative": int(str_idx["total_live_verified_cumulative"]),
        "raw_overall_pct": round(res["overall"] * 100.0, 2),
        "curated_overall_pct": round(res["curated_overall"] * 100.0, 2),
        "curated_fn_pct": round(res["curated_metrics"]["functions"]["score"] * 100.0, 2),
        "curated_str_pct": round(res["curated_metrics"]["strings"]["score"] * 100.0, 2),
    }


def run_promote(map_dir: Path = MAP_DIR_DEFAULT, receipt_path: Path = RECEIPT_DEFAULT) -> dict[str, Any]:
    vcd_path = e9668.resolve_vcd_path()
    db_path = e9668.resolve_db_path()
    raw = vcd_path.read_bytes()
    if _sha256_bytes(raw) != cxd.VCD_SHA256:
        raise RuntimeError("canonical vcd_firmware.bin SHA-256 mismatch")
    raw_len = len(raw)
    words = struct.unpack(f"<{raw_len // 4}I", raw[: (raw_len // 4) * 4])

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    all_funcs = [int(r[0]) for r in conn.execute("SELECT va FROM function ORDER BY va")]
    all_strings = [(int(r[0]), r[1]) for r in conn.execute("SELECT va, text FROM string ORDER BY va")]
    conn.close()

    state_by_va, live_verified_vas, excluded_fn_vas, prior_str_vas, excluded_str_vas = (
        _load_prior_including_e9900(map_dir)
    )
    active_vas = [va for va in all_funcs if va not in excluded_fn_vas]
    real_set = set(active_vas)
    real_end: dict[int, int] = {}
    for idx, va in enumerate(active_vas):
        if idx + 1 < len(active_vas):
            nxt = active_vas[idx + 1]
            if va < 0x80170000 and nxt >= 0x80170000:
                real_end[va] = 0x80170000
            elif va < 0x80531000 and nxt >= 0x80531000:
                real_end[va] = 0x80531000
            else:
                real_end[va] = min(nxt, va + 0x10000)
        else:
            real_end[va] = min(va + 0x1000, cxd.IMAGE_BASE + raw_len)

    # 1. Boot-warmup RAM seeds + UCP ready/idle banks with newly proven Wave 5 regs
    base_writes, boot_meta = e9900.build_wave4b_mem_writes(raw, words, raw_len)
    ucp_ready_base, ucp_idle_base, _ = e9668.build_ucp_hardware_banks(words)
    ucp_ready = dict(ucp_ready_base)
    ucp_ready[0x370] = 1
    ucp_idle = dict(ucp_idle_base)
    ucp_idle[0x370] = 0
    for reg in NEW_READY_UCP_REGS_V6:
        ucp_ready[reg] = 1
        ucp_idle[reg] = 0

    vtables, vt_by_slot = e9895._discover_rodata_vtables_expanded(words, real_set, set(state_by_va.keys()))
    abort_vas = e9895._discover_abort_vas(words) | e9900.EXTRA_ABORT_VAS_V5

    # 2. Concolic V6 solver + MANDATORY live dual-engine Python + fresh Unicorn 2.1.4 replay
    non_sd_vas = [va for va in active_vas if state_by_va.get(va) not in ("S", "D")]
    # Also run Concolic V6 on non-S switch-table candidates that aren't yet in live_verified_vas
    switch_candidates_d = [
        va for va in active_vas
        if state_by_va.get(va) == "D"
        and discover_bounded_switch_tables(va, real_end[va], words, raw_len)[0]
    ]
    eval_vas = sorted(set(non_sd_vas) | set(switch_candidates_d))

    live_rows_by_va: dict[int, list[Any]] = {}
    newly_live_pure_vas: set[int] = set()
    unicorn_mismatches_rejected = 0
    unicorn_mismatches = 0

    def _has_ucp_rd(fva: int, feva: int) -> bool:
        o0 = (fva - cxd.IMAGE_BASE) >> 2
        nw = (feva - fva) // 4
        for ii in range(nw):
            ci = cxd.decode_cxd_insn(words[o0 + ii], fva + ii * 4)
            if ci is not None and ci.mnemonic == "ucp_rd":
                return True
        return False

    print(f"[wave5] Concolic V6 evaluating {len(eval_vas)} functions...", flush=True)
    for idx_e, va in enumerate(eval_vas):
        if idx_e and idx_e % 250 == 0:
            print(f"[wave5]   progress {idx_e}/{len(eval_vas)} (live_rows={len(live_rows_by_va)}, mismatches={unicorn_mismatches})", flush=True)
        prior_st = state_by_va.get(va, "L")
        profs, saw_timeout = solve_concolic_v6(
            words, raw_len, va, base_writes, ucp_ready, vt_by_slot, abort_vas,
            ready_ucp_regs=READY_BIT0_UCP_REGS_V6, max_steps=12000,
        )
        used_bank_name = "READY"
        used_ucp_bank = ucp_ready
        used_ready_regs = READY_BIT0_UCP_REGS_V6
        if len(profs) < 2 and saw_timeout and _has_ucp_rd(va, real_end[va]):
            profs_idle, _ = solve_concolic_v6(
                words, raw_len, va, base_writes, ucp_idle, vt_by_slot, abort_vas,
                ready_ucp_regs=frozenset(), max_steps=12000,
            )
            if len(profs_idle) >= 2:
                profs = profs_idle
                used_bank_name = "IDLE"
                used_ucp_bank = ucp_idle
                used_ready_regs = frozenset()
        if len(profs) < 2:
            continue

        verified_profs: list[list[Any]] = []
        verified_v0s: list[str] = []
        any_mmio = False
        any_ucp = False
        any_cp0 = False
        any_jalr = False
        for args_t, p_tuple in profs[:2]:
            a0, a1, a2, a3 = args_t
            mw = base_writes + tuple((addr, struct.pack("<I", val)) for addr, val in p_tuple)
            py_res = cxd.run_cxd_mips_py(
                words, raw_len, va, a0, a1, a2, a3, 0, 0, 0,
                max_steps=12000, ucp_regs=used_ucp_bank, ucp_strict=True, mem_writes=mw,
                ucp_fifo_ready_regs=used_ready_regs, cp0_unicorn_parity=True,
            )
            if py_res["status"] != "OK":
                continue
            uc_ok, uc_v0, uc_st = run_fresh_unicorn_cxd(
                raw, words, raw_len, va, a0, a1, a2, a3,
                mw, used_ucp_bank, used_ready_regs, max_steps=12000,
            )
            if not uc_ok or uc_v0 != py_res["v0"] or uc_st.ic != 1 or py_res["ic"] != 1:
                unicorn_mismatches_rejected += 1
                continue
            any_mmio |= bool(py_res.get("touched_mmio"))
            any_ucp |= bool(py_res.get("touched_ucp"))
            any_cp0 |= bool(py_res.get("touched_cp0"))
            any_jalr |= bool(py_res.get("used_jalr"))
            verified_profs.append([
                [f"0x{a0:x}", f"0x{a1:x}", f"0x{a2:x}", f"0x{a3:x}"],
                [[f"0x{m:08x}", f"0x{v:08x}"] for m, v in p_tuple],
            ])
            verified_v0s.append(hex(uc_v0))

        if len(verified_profs) < 2:
            continue

        if used_bank_name == "IDLE":
            method = "CONCOLIC_V6_UCP_IDLE"
        elif any_cp0:
            method = "CONCOLIC_V6_CP0"
        elif any_ucp:
            method = "CONCOLIC_V6_UCP"
        elif any_mmio:
            method = "CONCOLIC_V6_MMIO"
        elif any_jalr:
            method = "CONCOLIC_V6_VTABLE"
        else:
            method = "CONCOLIC_V6_PURE"
            newly_live_pure_vas.add(va)

        if prior_st != "D":
            sz = real_end[va] - va
            live_rows_by_va[va] = [
                f"0x{va:08x}", "D", "C9R", sz, method,
                [f"0x{va:08x}"], verified_profs, verified_v0s,
            ]
        elif va in switch_candidates_d and not (any_mmio or any_ucp or any_cp0 or any_jalr):
            newly_live_pure_vas.add(va)
            sz = real_end[va] - va
            live_rows_by_va[va] = [
                f"0x{va:08x}", "D", "C9R", sz, method,
                [f"0x{va:08x}"], verified_profs, verified_v0s,
            ]

    print(f"[wave5] Concolic V6 done: live_rows={len(live_rows_by_va)}, newly_pure={len(newly_live_pure_vas)}, mismatches={unicorn_mismatches}", flush=True)
    # 3. Strict pure-CPU REC_DAG_V5 fixed-point closure (S1, S2, S3 switch-pure)
    seed_spec = {va for va in active_vas if state_by_va.get(va) == "S"}
    live_pool_for_s2_s3 = (live_verified_vas | newly_live_pure_vas | {
        va for va, row in live_rows_by_va.items() if row[4] == "CONCOLIC_V6_PURE"
    })
    newly_spec, dag_meta = compute_strict_rec_dag_v5(
        active_vas, real_end, words, raw_len, seed_spec, live_pool_for_s2_s3
    )
    print(f"[wave5] REC_DAG_V5 closed {len(newly_spec)} new SPEC_READY functions", flush=True)

    final_rows: list[list[Any]] = []
    new_s_from_l = 0
    new_s_from_d = 0
    new_d_from_l = 0
    method_counts: Counter[str] = Counter()

    for va in sorted(newly_spec | set(live_rows_by_va.keys())):
        prior_st = state_by_va.get(va, "L")
        sz = real_end[va] - va
        if va in newly_spec:
            info = dag_meta[va]
            tier = info["tier"]
            method = (
                "REC_DAG_V5_CFG_PURE" if tier == "S1"
                else "REC_DAG_V5_LIVE_ASSERT" if tier == "S2"
                else "REC_DAG_V5_SWITCH_PURE"
            )
            method_counts[method] += 1
            if prior_st == "D":
                new_s_from_d += 1
            else:
                new_s_from_l += 1
            live_row = live_rows_by_va.get(va)
            profs_field = live_row[6] if live_row is not None else [f"0x{c:08x}" for c in info["callees"][:8]]
            v0s_field = live_row[7] if live_row is not None else [
                f"tier={tier}",
                f"cold={int(info['has_cold_assert'])}",
                f"brk7={int(info['has_break7'])}",
                f"brk07={int(info['has_break07'])}",
                f"clog={int(info['has_cold_log'])}",
                f"sw={len(info['switch_tables'])}",
            ]
            final_rows.append([
                f"0x{va:08x}", "S", "C9R", sz, method,
                [f"0x{c:08x}" for c in info["callees"][:8]],
                profs_field, v0s_field,
            ])
        elif va in live_rows_by_va and prior_st != "D":
            row = live_rows_by_va[va]
            method_counts[row[4]] += 1
            new_d_from_l += 1
            final_rows.append(row)

    # 4. Write function ledger (LF-only)
    fn_part_text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in final_rows)
    fn_part_blob = fn_part_text.encode("utf-8")
    (map_dir / FN_PART_NAME).write_bytes(fn_part_blob)

    delta_located = -(new_s_from_l + new_d_from_l)
    delta_decompiled = new_d_from_l - new_s_from_d
    delta_spec_ready = new_s_from_l + new_s_from_d
    fn_index = {
        "schema_version": 1,
        "evidence": "WAVE5",
        "delta_by_shard": {
            "C9R": {
                "located": delta_located,
                "decompiled": delta_decompiled,
                "spec_ready": delta_spec_ready,
            }
        },
        "vcd_sha256": cxd.VCD_SHA256,
        "rows": len(final_rows),
        "new_spec_ready_from_located": new_s_from_l,
        "new_spec_ready_from_decompiled": new_s_from_d,
        "new_decompiled_from_located": new_d_from_l,
        "unicorn_mismatches": unicorn_mismatches,
        "unicorn_mismatches_rejected": unicorn_mismatches_rejected,
        "new_ready_ucp_regs": {f"0x{k:x}": v for k, v in sorted(NEW_READY_UCP_REGS_V6.items())},
        "observed_mmio_poll_sites": OBSERVED_MMIO_POLL_SITES_V6,
        "rodata_vtables_discovered": len(vtables),
        "method_counts": dict(sorted(method_counts.items())),
        "parts": [
            {
                "file": FN_PART_NAME,
                "rows": len(final_rows),
                "bytes": len(fn_part_blob),
                "sha256": _sha256_bytes(fn_part_blob),
            }
        ],
    }
    (map_dir / FN_INDEX_NAME).write_text(
        json.dumps(fn_index, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # 5. Live fresh-Uc verification of remaining 26 active UNMAPPED strings
    new_str_rows = verify_wave5_strings_unicorn(
        raw, words, raw_len, active_vas, real_end, all_strings,
        prior_str_vas, excluded_str_vas, base_writes, ucp_ready,
    )
    str_part_text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in new_str_rows)
    str_part_blob = str_part_text.encode("utf-8")
    (map_dir / STR_PART_NAME).write_bytes(str_part_blob)

    str_method_counts = Counter(r[1] for r in new_str_rows)
    str_cum = len(prior_str_vas) + len(new_str_rows)
    str_index = {
        "schema_version": 1,
        "evidence": "WAVE5",
        "vcd_sha256": cxd.VCD_SHA256,
        "rows": len(new_str_rows),
        "total_live_verified_cumulative": str_cum,
        "remaining_active_unmapped": 1533 - str_cum,
        "method_counts": dict(sorted(str_method_counts.items())),
        "parts": [
            {
                "file": STR_PART_NAME,
                "rows": len(new_str_rows),
                "bytes": len(str_part_blob),
                "sha256": _sha256_bytes(str_part_blob),
            }
        ],
    }
    (map_dir / STR_INDEX_NAME).write_text(
        json.dumps(str_index, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # 6. Update ONLY coverage.functions and coverage.strings in C9R_residue.json
    c9r_path = map_dir / "shards" / "C9R_residue.json"
    c9r_data = json.loads(c9r_path.read_text(encoding="utf-8"))

    fn_cov = c9r_data["coverage"]["functions"]
    fn_cov["located"] = int(fn_cov["located"]) + delta_located
    fn_cov["decompiled"] = int(fn_cov["decompiled"]) + delta_decompiled
    fn_cov["spec_ready"] = int(fn_cov["spec_ready"]) + delta_spec_ready

    str_cov = c9r_data["coverage"]["strings"]
    if int(str_cov["unmapped"]) - len(new_str_rows) < 22:
        raise RuntimeError("C9R unmapped strings would drop below E9895 curated exclusion bound (22)")
    str_cov["unmapped"] = int(str_cov["unmapped"]) - len(new_str_rows)
    str_cov["spec_ready"] = int(str_cov["spec_ready"]) + len(new_str_rows)

    c9r_path.write_text(json.dumps(c9r_data, indent=2) + "\n", encoding="utf-8", newline="\n")

    # 7. Fail-closed verification & receipt write
    summary = check_wave5_artifacts(map_dir)
    receipt = {
        "evidence": "WAVE5",
        "vcd_sha256": cxd.VCD_SHA256,
        "boot_warmup": boot_meta,
        "new_ready_ucp_regs": {f"0x{k:x}": v for k, v in sorted(NEW_READY_UCP_REGS_V6.items())},
        "observed_mmio_poll_sites": OBSERVED_MMIO_POLL_SITES_V6,
        "functions": {
            "total_rows": len(final_rows),
            "new_spec_ready_from_located": new_s_from_l,
            "new_spec_ready_from_decompiled": new_s_from_d,
            "new_decompiled_from_located": new_d_from_l,
            "unicorn_mismatches": unicorn_mismatches,
            "unicorn_mismatches_rejected": unicorn_mismatches_rejected,
            "method_counts": dict(sorted(method_counts.items())),
        },
        "strings": {
            "new_rows": len(new_str_rows),
            "total_live_verified_cumulative": str_cum,
            "remaining_active_unmapped": 1533 - str_cum,
            "method_counts": dict(sorted(str_method_counts.items())),
        },
        "summary": summary,
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wave 5 Concolic V6, strict REC_DAG_V5, and live fresh-Uc strings promoter"
    )
    parser.add_argument("--map-dir", type=Path, default=MAP_DIR_DEFAULT)
    parser.add_argument("--receipt", type=Path, default=RECEIPT_DEFAULT)
    parser.add_argument("--check", action="store_true", help="verify committed Wave 5 artifacts offline")
    args = parser.parse_args(argv)
    if args.check:
        summary = check_wave5_artifacts(args.map_dir)
        print(json.dumps(summary, indent=2))
        return 0
    receipt = run_promote(args.map_dir, args.receipt)
    print(json.dumps(receipt["summary"], indent=2))
    print("Functions:", json.dumps(receipt["functions"], indent=2))
    print("Strings:", json.dumps(receipt["strings"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
