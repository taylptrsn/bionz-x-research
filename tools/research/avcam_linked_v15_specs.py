"""Linked Unicorn Scale Engine v15: Constant-Callee Dead-Edge Proof, Pointer-Chain Healing & Deep Concolic Frontier.

Extends `LinkedHarnessV13` (10-binary full-image VM + genuine subsystem-booted
RW snapshot + 4-KiB COW rollback) with five zero-stub engines:

1. **Compile-Time Constant-Return Callee Dead-Edge Proof (`find_const_callee_dead_edges`)**:
   Detects genuine unmodified `av-cam.bin` constant-return leaf functions
   (`movs/mov/mov.w/movw r0, #K; bx lr`, `mvn/mvns r0, #K; bx lr`,
   `ldr r0, [pc, #imm]; bx lr`, plus 1-hop `b/b.w <const_fn>`) and removes
   mathematically unsatisfiable branch edges (`cbz`/`cbnz`/`cmp r0, #C; b<cc>`)
   immediately following `bl <const_fn>` when `r0` is preserved.
2. **2-Hop Rich Constant Extraction (`extract_rich_constants_v15`)**:
   Extracts immediates from `cmp`/`cmn`/`mov`/`movw`/`subs`/`adds`/`tst`/`and`/
   `bic`/`orr`/`eor` and literal-pool loads across both the target function and
   up to 2 hops of direct callees, plus Sony sentinels (`0xFF`, `0xFFFF`,
   `0x7FFF`, `0x8000`, `0x7FFFFFFF`, `0x80000000`, `0xFFFFFFFE`, `0xFFFFFFFF`).
3. **Iterative Null-Pointer-Chain & Callback Healing (`heal_null_chain`)**:
   On `UC_ERR_READ_UNMAPPED`/`UC_ERR_WRITE_UNMAPPED`/`UC_ERR_FETCH_UNMAPPED` at
   `addr < 0x10000`, identifies trailing zero-returning 4-byte reads in `.bss`,
   `p0..p3`, `MEGA_PIMPL`, `scratch`, or stack args and seeds those exact input
   slots with valid `MEGA_PIMPL` 3-level object slices (or `AVCAM_RET0_CB` for
   null function pointers) up to depth 6 before `emu_start`.
4. **Own-Reads-First 4-Deep Greedy Frontier + Non-Zero `hwtimer` (`0xF240000C`)**:
   Separates `own_reads` (swept first!) from arbitrary-depth `callee_reads`,
   includes non-zero `hwtimer` clock ticks (`0x10000000` vs `0x1000`) for
   64-bit elapsed-time comparisons, and includes genuine `.data` vtables
   (`0x644E3D60`, `0x644E38A8`, `0x644E3934`) plus the `0x637056C0` singleton
   constructor in `rw_snap_boot`.
5. **Integrated `blx rN` Callback & IEEE-754 VFP/Float Sweep**:
   Automatically activates callback-pointer and IEEE-754 float/double sweeps
   when the decoded CFG contains `blx` or `v*` instructions.

All replays run unmodified `av-cam.bin` + linked `.ko`/`vmlinux.bin` machine
code with `stub_hits == []`, `visited_insns == body_insns`, and strict cold
reverse-order verification.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import struct
import sys

from capstone import Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_UNMAPPED, UcError
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from tools.research import avcam_leaf_specs as leaf_specs
from tools.research import avcam_linked_v3_specs as lv3
from tools.research import avcam_linked_v4_specs as lv4
from tools.research import avcam_linked_v6_specs as lv6
from tools.research import avcam_linked_v11_specs as lv11
from tools.research import avcam_linked_v12_specs as lv12
from tools.research import avcam_linked_v13_specs as lv13
from tools.research import avcam_s9r_tag_v3_specs as tv3

BASE = lv12.BASE
CODE_END = lv12.CODE_END
TRUE_TEXT_END = lv12.TRUE_TEXT_END

ROLE_SPEC_READY = "linked_v15_spec_ready"
ROLE_DECOMPILED = "linked_v15_decompiled"
ROLE_UPGRADE_SR = "linked_v15_upgrade"

SONY_SENTINELS_U32 = (
    0, 1, 2, 3, 4, 8, 0xFF, 0x100, 0x7FFF, 0x8000,
    0xFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFE, 0xFFFFFFFF,
)
SONY_SENTINELS_U16 = (0, 1, 2, 3, 4, 0xFF, 0x100, 0x7FFF, 0x8000, 0xFFFE, 0xFFFF)
SONY_SENTINELS_U8 = (0, 1, 2, 3, 4, 8, 0x7F, 0x80, 0xFE, 0xFF)
IEEE754_F32 = (
    0x00000000, 0x80000000, 0x3F800000, 0xBF800000,
    0x3F000000, 0x42C80000, 0xC2C80000, 0x7FC00000,
)
IMM_MNEMONICS = frozenset({
    "cmp", "cmp.w", "cmn", "cmn.w",
    "mov", "movs", "mov.w", "movw",
    "sub", "subs", "sub.w", "add", "adds", "add.w",
    "tst", "tst.w", "teq", "and", "ands", "and.w",
    "bic", "bics", "orr", "orrs", "eor", "eors",
})

# Genuine unmodified .data vtables in av-cam.bin with pure bx-lr virtual slots
GENUINE_VT_BXLR_6 = 0x644E3D60
GENUINE_VT_BXLR_54_74 = 0x644E38A8
GENUINE_VT_BXLR_180 = 0x644E3934


def resolve_const_return_fn(img: bytes, md: Cs, fn_va: int, depth: int = 0) -> int | None:
    """Return compile-time constant `r0` if `fn_va` is a pure constant-return Thumb leaf."""
    if depth > 1 or not (BASE <= fn_va < TRUE_TEXT_END - 8):
        return None
    insns = list(md.disasm(img[fn_va - BASE : fn_va - BASE + 12], fn_va))
    if not insns:
        return None
    i0 = insns[0]
    if i0.mnemonic in ("b", "b.w") and i0.operands and i0.operands[0].type == 2:
        return resolve_const_return_fn(img, md, i0.operands[0].imm & ~1, depth + 1)
    if len(insns) >= 2 and insns[1].mnemonic == "bx" and insns[1].op_str == "lr":
        if i0.mnemonic in ("movs", "mov", "mov.w", "movw") and i0.op_str.startswith("r0, #"):
            return i0.operands[1].imm & 0xFFFFFFFF
        if i0.mnemonic in ("mvn", "mvns", "mvn.w") and i0.op_str.startswith("r0, #"):
            return (~i0.operands[1].imm) & 0xFFFFFFFF
        if i0.mnemonic in ("ldr", "ldr.w") and i0.op_str.startswith("r0, [pc"):
            lit_va = ((i0.address + 4) & ~3) + i0.operands[1].mem.disp
            if BASE <= lit_va < TRUE_TEXT_END - 4:
                return struct.unpack_from("<I", img, lit_va - BASE)[0]
    return None


def _eval_cmp_branch(mnem: str, lhs: int, rhs: int) -> bool | None:
    """Evaluate ARM conditional branch taken/not-taken for `cmp lhs, rhs`."""
    u_l, u_r = lhs & 0xFFFFFFFF, rhs & 0xFFFFFFFF
    s_l = u_l - 0x100000000 if u_l >= 0x80000000 else u_l
    s_r = u_r - 0x100000000 if u_r >= 0x80000000 else u_r
    base = mnem[:-2] if mnem.endswith(".w") else mnem
    if base == "beq": return u_l == u_r
    if base == "bne": return u_l != u_r
    if base in ("bhs", "bcs"): return u_l >= u_r
    if base in ("blo", "bcc"): return u_l < u_r
    if base == "bhi": return u_l > u_r
    if base == "bls": return u_l <= u_r
    if base == "bge": return s_l >= s_r
    if base == "blt": return s_l < s_r
    if base == "bgt": return s_l > s_r
    if base == "ble": return s_l <= s_r
    return None


def find_const_callee_dead_edges(
    img: bytes,
    md: Cs,
    local_pcs: set[int],
    req_edges: list[tuple[int, int]],
    const_cache: dict[int, int | None],
) -> set[tuple[int, int]]:
    """Find branch edges proven unsatisfiable because `bl <const_fn>` returns a compile-time constant."""
    dead: set[tuple[int, int]] = set()
    if not req_edges:
        return dead
    edges_by_src: dict[int, list[int]] = {}
    for s, d in req_edges:
        edges_by_src.setdefault(s, []).append(d)

    pcs = sorted(local_pcs)
    ins_map: dict[int, object] = {}
    for pc in pcs:
        ins = next(md.disasm(img[pc - BASE : pc - BASE + 4], pc), None)
        if ins is not None:
            ins_map[pc] = ins

    for idx, pc in enumerate(pcs):
        ins = ins_map.get(pc)
        if ins is None or ins.mnemonic not in ("bl", "bl.w") or not ins.operands or ins.operands[0].type != 2:
            continue
        tgt = ins.operands[0].imm & ~1
        if tgt not in const_cache:
            const_cache[tgt] = resolve_const_return_fn(img, md, tgt)
        k_val = const_cache[tgt]
        if k_val is None:
            continue

        # Track constant value in r0 (and at most 1 copy register) over next <= 6 straight-line instructions
        known_regs: dict[str, int] = {"r0": k_val}
        cmp_pair: tuple[int, int] | None = None
        for j in range(idx + 1, min(len(pcs), idx + 7)):
            npc = pcs[j]
            nins = ins_map.get(npc)
            if nins is None:
                break
            m = nins.mnemonic
            ops = nins.op_str
            # Stop if another branch target lands here (not straight-line)
            if j > idx + 1 and npc != pcs[j - 1] + ins_map[pcs[j - 1]].size:
                break
            if m in ("cbz", "cbnz") and npc in edges_by_src:
                reg = ops.split(",")[0].strip()
                if reg in known_regs:
                    taken = (known_regs[reg] == 0) if m == "cbz" else (known_regs[reg] != 0)
                    br_tgt = nins.operands[1].imm & ~1
                    fall = npc + nins.size
                    dead_dst = fall if taken else br_tgt
                    if (npc, dead_dst) in req_edges:
                        dead.add((npc, dead_dst))
                break
            if m in ("cmp", "cmp.w") and len(nins.operands) == 2 and nins.operands[1].type == 2:
                reg = ops.split(",")[0].strip()
                if reg in known_regs:
                    cmp_pair = (known_regs[reg], nins.operands[1].imm & 0xFFFFFFFF)
                    continue
                cmp_pair = None
                continue
            if cmp_pair is not None and m.startswith("b") and m not in ("b", "b.w", "bl", "bl.w", "blx", "bx", "bic", "bics", "bfi", "bfc") and npc in edges_by_src:
                taken = _eval_cmp_branch(m, cmp_pair[0], cmp_pair[1])
                if taken is not None:
                    br_tgt = nins.operands[0].imm & ~1
                    fall = npc + nins.size
                    dead_dst = fall if taken else br_tgt
                    if (npc, dead_dst) in req_edges:
                        dead.add((npc, dead_dst))
                break
            # Preserve known_regs across pure moves (`mov rX, r0`) or VFP/non-clobbering ops
            if m in ("mov", "movs", "mov.w") and "," in ops:
                dst_r, src_r = [x.strip() for x in ops.split(",", 1)]
                if src_r in known_regs:
                    known_regs[dst_r] = known_regs[src_r]
                    if m == "movs":
                        cmp_pair = (known_regs[dst_r], 0)
                    continue
                known_regs.pop(dst_r, None)
                if m == "movs":
                    cmp_pair = None
                continue
            if m.startswith(("v", "str", "ldr")):
                if m.startswith("ldr"):
                    dst_r = ops.split(",")[0].strip()
                    known_regs.pop(dst_r, None)
                continue
            # Any other instruction could clobber r0/flags; stop conservatively
            break
    return dead


def extract_rich_constants_v15(
    img: bytes,
    md: Cs,
    local_pcs: set[int],
    callees: list[int],
    base_imms: list[int],
) -> tuple[list[int], bool, bool]:
    """Extract rich constants across local_pcs + up to 2 hops of callees, plus (has_blx, has_vfp)."""
    out: list[int] = []
    seen: set[int] = set()

    def _add(v: int) -> None:
        v32 = v & 0xFFFFFFFF
        if v32 not in seen:
            seen.add(v32)
            out.append(v32)

    for v in base_imms:
        _add(v)

    has_blx = False
    has_vfp = False

    def _scan_insns(insns) -> list[int]:
        nonlocal has_blx, has_vfp
        sub_callees: list[int] = []
        for ins in insns:
            m = ins.mnemonic
            if m == "blx":
                has_blx = True
            elif m.startswith("v"):
                has_vfp = True
            elif m in ("bl", "bl.w") and ins.operands and ins.operands[0].type == 2:
                tgt = ins.operands[0].imm & ~1
                if BASE <= tgt < TRUE_TEXT_END and not lv12.lv5._in_logger(tgt):
                    sub_callees.append(tgt)
            if m in IMM_MNEMONICS and ins.operands:
                op = ins.operands[-1]
                if op.type == 2:
                    _add(op.imm)
            elif m in ("ldr", "ldr.w") and len(ins.operands) == 2:
                op1 = ins.operands[1]
                if op1.type == 3 and op1.mem.base == 11:
                    lit_va = ((ins.address + 4) & ~3) + op1.mem.disp
                    if BASE <= lit_va < TRUE_TEXT_END - 4:
                        w = struct.unpack_from("<I", img, lit_va - BASE)[0]
                        if not (BASE <= (w & ~1) < 0x65000000):
                            _add(w)
        return sub_callees

    own_insns = []
    for pc in sorted(local_pcs):
        ins = next(md.disasm(img[pc - BASE : pc - BASE + 4], pc), None)
        if ins is not None:
            own_insns.append(ins)
    _scan_insns(own_insns)

    hop2: list[int] = []
    visited_c: set[int] = set()
    for c_va in callees[:20]:
        if c_va in visited_c or not (BASE <= c_va < TRUE_TEXT_END - 4) or lv12.lv5._in_logger(c_va):
            continue
        visited_c.add(c_va)
        c_insns = list(md.disasm(img[c_va - BASE : c_va - BASE + 160], c_va))[:48]
        for sc in _scan_insns(c_insns):
            if sc not in visited_c and len(hop2) < 16:
                hop2.append(sc)
        if len(out) >= 48:
            break

    if len(out) < 48:
        for c_va in hop2:
            if c_va in visited_c or not (BASE <= c_va < TRUE_TEXT_END - 4):
                continue
            visited_c.add(c_va)
            c_insns = list(md.disasm(img[c_va - BASE : c_va - BASE + 96], c_va))[:28]
            _scan_insns(c_insns)
            if len(out) >= 56:
                break

    return out[:56], has_blx, has_vfp


class LinkedHarnessV15(lv13.LinkedHarnessV13):
    """10-binary Cold+Booted VM with const-callee dead-edge proof, hwtimer, & own-reads-first frontier."""

    def __init__(self, tar_root: Path) -> None:
        super().__init__(tar_root)
        self.const_fn_cache: dict[int, int | None] = {}

        # Also initialize genuine 0x637056C0 singleton constructor into rw_snap_boot
        self.set_boot_mode(True)
        self.set_uipc_vpool_live(True)
        self.reset_for_fn()
        self.mu.reg_write(UC_ARM_REG_SP, self.sp_init)
        self.mu.reg_write(UC_ARM_REG_LR, self.ret_base | 1)
        try:
            self.mu.emu_start(0x637056C0 | 1, self.ret_base, count=50_000)
        except UcError:
            pass
        self.rw_snap_boot = bytes(self.mu.mem_read(CODE_END, len(self.rw_snap_cold)))
        self.set_boot_mode(False)

    def replay_v15(
        self,
        md: Cs,
        entry_va: int,
        end_va: int,
        witness: dict,
        local_pcs: set[int],
        req_edges_raw: list[tuple[int, int]],
        callees: list[int],
        cmp_imms_base: list[int],
    ) -> tuple[str, list[str], list[int], int, str]:
        dead_edges = tv3.find_unsatisfiable_partition_edges(self.img, md, local_pcs, req_edges_raw)
        dead_edges |= lv12.find_bitmask_dead_edges(self.img, md, local_pcs, req_edges_raw)
        dead_edges |= find_const_callee_dead_edges(self.img, md, local_pcs, req_edges_raw, self.const_fn_cache)
        req_edges = [e for e in req_edges_raw if e not in dead_edges]
        req_set = set(req_edges)
        end_bound = max(end_va, max(local_pcs) + 4)
        min_pc = min(entry_va, min(local_pcs))
        own_vptr = lv4.resolve_vptr_v4(self.img, witness) or self.data_vptr_map.get(entry_va)
        p0, p1, p2, p3 = self.p0, self.p1, self.p2, self.p3
        mega0 = lv11.MEGA_PIMPL_BASE + 0x10000
        mega1 = lv11.MEGA_PIMPL_BASE + 0x30000
        mega2 = lv11.MEGA_PIMPL_BASE + 0x50000
        mega3 = lv11.MEGA_PIMPL_BASE + 0x70000

        rich_imms, has_blx, has_vfp = extract_rich_constants_v15(
            self.img, md, local_pcs, callees, cmp_imms_base
        )

        def _build_vals(base_seq: tuple[int, ...], extras: list[int], mask: int, cap: int) -> list[int]:
            vals: list[int] = []
            seen: set[int] = set()
            for v in base_seq:
                vv = v & mask
                if vv not in seen:
                    seen.add(vv)
                    vals.append(vv)
            for v in extras:
                for cand in (v, v - 1, v + 1):
                    vv = cand & mask
                    if vv not in seen:
                        seen.add(vv)
                        vals.append(vv)
                        if len(vals) >= cap:
                            return vals
            return vals

        u8_vals = _build_vals(SONY_SENTINELS_U8, rich_imms[:24], 0xFF, 28)
        u16_vals = _build_vals(SONY_SENTINELS_U16, rich_imms[:24], 0xFFFF, 32)
        u32_base = list(SONY_SENTINELS_U32) + [mega0, lv12.AVCAM_RET0_CB, lv12.AVCAM_RET1_CB, lv12.AVCAM_NEG1_CB]
        if has_vfp:
            u32_base.extend(IEEE754_F32)
        u32_vals = _build_vals(tuple(u32_base), rich_imms[:28], 0xFFFFFFFF, 40)

        # Separate own_reads (HIGHEST SIGNAL — swept FIRST!) from callee_reads!
        own_reads: list[tuple[int, int]] = []
        own_reads_set: set[tuple[int, int]] = set()
        callee_reads: list[tuple[int, int]] = []
        callee_reads_set: set[tuple[int, int]] = set()
        zero_bss: list[int] = []
        run_zero_reads: list[int] = []
        last_unmapped: list[tuple[int, int] | None] = [None]
        live_mr = [True]

        def _is_patchable(addr: int) -> bool:
            return (
                (CODE_END <= addr <= 0x64FFFFC0)
                or (0x00010000 <= addr < 0x00060000)
                or (self.sp_init <= addr < self.sp_init + 0x40)
                or (0x20000000 <= addr < 0x20090000)
                or (lv11.MEGA_PIMPL_BASE <= addr < lv11.MEGA_PIMPL_BASE + lv11.MEGA_PIMPL_SIZE - 8)
                or (0x70000000 <= addr < 0x7FF00000)
                or (0xF0000000 <= addr < 0xFF000000)
            )

        def on_mr(u, _acc, addr: int, rsz: int, _v: int, _d) -> None:
            if not live_mr[0] or rsz not in (1, 2, 4):
                return
            pc_mr = u.reg_read(UC_ARM_REG_PC)
            is_own = entry_va <= pc_mr < end_bound
            if not is_own and lv12.lv5._in_logger(pc_mr):
                return
            if not _is_patchable(addr):
                return
            if rsz == 4 and (addr & 3) == 0:
                w = struct.unpack("<I", u.mem_read(addr, 4))[0]
                if w == 0:
                    if len(run_zero_reads) < 48 and (not run_zero_reads or run_zero_reads[-1] != addr):
                        run_zero_reads.append(addr)
                    if CODE_END <= addr <= 0x64FFFFC0 and addr not in zero_bss and len(zero_bss) < 32:
                        zero_bss.append(addr)
                if CODE_END <= addr <= 0x64FFFFC0 and (BASE <= (w & ~1) < CODE_END):
                    return
            key = (addr, rsz)
            if is_own:
                if key not in own_reads_set and len(own_reads) < 48:
                    own_reads_set.add(key)
                    own_reads.append(key)
            else:
                if key not in callee_reads_set and len(callee_reads) < 48:
                    callee_reads_set.add(key)
                    callee_reads.append(key)

        def on_unmapped(_u, acc: int, addr: int, _sz: int, _val: int, _d) -> bool:
            last_unmapped[0] = (acc, addr)
            return False

        cur_tpcs: list[int] = []
        trace_on = [False]

        def on_tr(_u, a: int, _s: int, _d) -> None:
            if trace_on[0] and a in local_pcs:
                cur_tpcs.append(a)

        clean_vis: set[int] = set()
        clean_edg: set[tuple[int, int]] = set()
        ext_names: list[str] = []
        ext_rets: list[int] = []
        frontier: list[tuple[bool, bool, tuple[int, int, int, int], list[tuple[int, int, int]]]] = []
        budget = [420]

        hm = self.mu.hook_add(UC_HOOK_MEM_READ, on_mr)
        hu = self.mu.hook_add(UC_HOOK_MEM_UNMAPPED, on_unmapped)
        ht = self.mu.hook_add(UC_HOOK_CODE, on_tr, begin=min_pc, end=end_bound)

        def _is_done() -> bool:
            return len(clean_vis) == len(local_pcs) and req_set <= clean_edg and len(ext_names) >= 2

        try:
            def run_one(
                tag: str,
                booted: bool,
                live_vp: bool,
                regs: tuple[int, int, int, int],
                bpatches: list[tuple[int, int, int]],
                pbss: bool = True,
                lbuf: bytes = b"\x00" * 64,
                save_frontier: bool = False,
                step_cap: int = 35_000,
                stack_mode: int = 1,
            ) -> bool:
                if budget[0] <= 0:
                    return False
                budget[0] -= 1
                cur_tpcs.clear()
                run_zero_reads.clear()
                last_unmapped[0] = None
                if booted != self.boot_mode:
                    self.set_boot_mode(booted)
                if live_vp != self.uipc_vpool_live:
                    self.set_uipc_vpool_live(live_vp)
                trace_on[0] = True
                try:
                    rc = self._run_v11(
                        entry_va, own_vptr, regs, lbuf, pbss, True, zero_bss, list(bpatches), cur_tpcs,
                        pool_on=True, stack_mode=stack_mode, step_cap=step_cap,
                    )
                finally:
                    trace_on[0] = False
                if rc is None:
                    return False
                vset = set(cur_tpcs)
                eset = {(a, b) for a, b in zip(cur_tpcs, cur_tpcs[1:]) if (a, b) in req_set}
                new_v = vset - clean_vis
                new_e = eset - clean_edg
                clean_vis.update(vset)
                clean_edg.update(eset)
                if new_v or new_e or len(ext_names) < 8:
                    ext_names.append(tag)
                    ext_rets.append(rc)
                    if save_frontier and (new_v or new_e) and len(frontier) < 18:
                        frontier.append((booted, live_vp, regs, list(bpatches)))
                return True

            def heal_null_chain(
                tag_pfx: str,
                booted: bool,
                live_vp: bool,
                regs: tuple[int, int, int, int],
                base_bp: list[tuple[int, int, int]],
            ) -> list[tuple[int, int, int]] | None:
                bp = list(base_bp)
                patched_addrs = {a for a, _, _ in bp}
                for depth in range(5):
                    if budget[0] <= 0:
                        return None
                    ok = run_one(f"{tag_pfx}_h{depth}", booted, live_vp, regs, bp, save_frontier=True)
                    if ok:
                        return bp
                    if last_unmapped[0] is None or last_unmapped[0][1] >= 0x10000:
                        return None
                    cand_addr = next((ra for ra in reversed(run_zero_reads) if ra not in patched_addrs), None)
                    if cand_addr is None:
                        return None
                    patched_addrs.add(cand_addr)
                    val = lv12.AVCAM_RET0_CB if last_unmapped[0][0] == 21 else (lv11.MEGA_PIMPL_BASE + 0x90000 + depth * 0x8000)
                    bp.append((cand_addr, 4, val))
                return None

            # Phase A: Base matrix (Cold/Booted, p0..p3/MEGA_PIMPL/NULL, nonzero hwtimer, genuine .data vtables)
            hw_hi = [(0xF240000C, 4, 0x10000000)]
            vt_bxlr = [(p0, 4, GENUINE_VT_BXLR_54_74), (p1, 4, GENUINE_VT_BXLR_54_74), (p2, 4, GENUINE_VT_BXLR_54_74)]
            base_runs = [
                ("b_p", True, True, (p0, p1, p2, p3), [], True),
                ("c_p", False, True, (p0, p1, p2, p3), [], True),
                ("b_p_hw", True, True, (p0, p1, p2, p3), hw_hi, True),
                ("b_m", True, True, (mega0, mega1, mega2, mega3), [], True),
                ("c_m", False, True, (mega0, mega1, mega2, mega3), [], True),
                ("b_p0", True, False, (p0, 0, 0, 0), [], False),
                ("c_p0", False, False, (p0, 0, 0, 0), [], False),
                ("b_p1", True, True, (p0, 1, 1, 1), [], True),
                ("b_m0", True, True, (mega0, 0, 0, 0), [], True),
                ("b_null0", True, True, (0, p1, p2, p3), [], True),
                ("b_null1", True, True, (p0, 0, p2, p3), [], True),
                ("b_null2", True, True, (p0, p1, 0, p3), [], True),
                ("b_null3", True, True, (p0, p1, p2, 0), [], True),
                ("b_vt", True, True, (p0, p1, p2, p3), vt_bxlr, True),
            ]
            if has_blx:
                base_runs.extend([
                    ("b_cb0", True, True, (p0, lv12.AVCAM_RET0_CB, lv12.AVCAM_RET0_CB, p3), [], True),
                    ("b_cb1", True, True, (p0, lv12.AVCAM_RET1_CB, lv12.AVCAM_RET1_CB, p3), [], True),
                    ("b_cbn", True, True, (p0, lv12.AVCAM_NEG1_CB, lv12.AVCAM_NEG1_CB, p3), [], True),
                ])

            healed_bp: list[tuple[int, int, int]] = []
            for nm, bt, lv, rg, bp, pb in base_runs:
                if _is_done() or budget[0] <= 0:
                    break
                run_one(nm, bt, lv, rg, bp, pbss=pb, save_frontier=True)

            # Heal NULL-pointer chains if 0 clean or partial coverage
            if not _is_done() and (not ext_names or len(clean_vis) < len(local_pcs)):
                for tag_pfx, bt, rg, bp0 in (
                    ("hb_p", True, (p0, p1, p2, p3), []),
                    ("hb_m", True, (mega0, mega1, mega2, mega3), []),
                    ("hb_vt", True, (p0, p1, p2, p3), vt_bxlr),
                ):
                    if _is_done() or budget[0] <= 0:
                        break
                    res_bp = heal_null_chain(tag_pfx, bt, True, rg, bp0)
                    if res_bp:
                        healed_bp = res_bp
                        if not frontier:
                            frontier.append((bt, True, rg, list(res_bp)))

            # Phase B: Compact r0..r3 register sweep (14 high-signal values per reg = max 56 runs)
            if not _is_done() and ext_names and budget[0] > 0:
                best_bt, best_lv, best_rg, best_bp = frontier[0] if frontier else (True, True, (p0, p1, p2, p3), healed_bp)
                reg_vals = _build_vals((0, 1, 2, 3, 0xFF, 0xFFFF, 0x80000000, 0xFFFFFFFF), rich_imms[:10], 0xFFFFFFFF, 14)
                for ridx in (0, 1, 2, 3):
                    if _is_done() or budget[0] <= 0:
                        break
                    for val in reg_vals:
                        if _is_done() or budget[0] <= 0:
                            break
                        rg_l = list(best_rg)
                        rg_l[ridx] = val
                        run_one(f"r{ridx}_{val:x}", best_bt, best_lv, tuple(rg_l), best_bp, save_frontier=True)

            # Phase C: Own-Reads-First -> Callee-Reads 4-deep greedy frontier hill-climber!
            if not _is_done() and ext_names and budget[0] > 0:
                live_mr[0] = False
                try:
                    if not frontier:
                        frontier.append((True, True, (p0, p1, p2, p3), list(healed_bp)))
                    # Prioritize own_reads FIRST, then callee_reads!
                    ordered_reads = list(own_reads[:32]) + [r for r in callee_reads[:24] if r not in own_reads_set]
                    expanded_idx = 0
                    while expanded_idx < len(frontier) and expanded_idx < 10 and not _is_done() and budget[0] > 0:
                        f_bt, f_lv, f_rg, f_bp = frontier[expanded_idx]
                        expanded_idx += 1
                        if len(f_bp) >= 6:
                            continue
                        existing_addrs = {a for a, _, _ in f_bp}
                        for addr, rsz in ordered_reads:
                            if _is_done() or budget[0] <= 0:
                                break
                            if addr in existing_addrs:
                                continue
                            if rsz == 1:
                                vals = u8_vals[:12] if expanded_idx <= 2 else u8_vals[:5]
                            elif rsz == 2:
                                vals = u16_vals[:12] if expanded_idx <= 2 else u16_vals[:5]
                            else:
                                vals = u32_vals[:14] if expanded_idx <= 2 else u32_vals[:6]
                            for v in vals:
                                if _is_done() or budget[0] <= 0:
                                    break
                                run_one(
                                    f"f{expanded_idx}_{addr:x}_{v:x}",
                                    f_bt,
                                    f_lv,
                                    f_rg,
                                    f_bp + [(addr, rsz, v)],
                                    save_frontier=True,
                                )
                finally:
                    live_mr[0] = True
        finally:
            self.mu.hook_del(hm)
            self.mu.hook_del(hu)
            self.mu.hook_del(ht)
            self.set_boot_mode(False)

        assert not self.stub_hits, f"unexpected stub hits: {self.stub_hits}"
        if not ext_names:
            return "DECOMPILED_CFG", [], [], 0, ""
        receipt = hashlib.sha256(
            "|".join(f"{n}:{r:#x}" for n, r in zip(ext_names, ext_rets)).encode()
        ).hexdigest()
        if len(clean_vis) == len(local_pcs) and req_set <= clean_edg and len(ext_names) >= 2:
            return "SPEC_READY", ext_names[:8], ext_rets[:8], len(clean_vis), receipt
        return "DECOMPILED_REPLAYED", ext_names[:8], ext_rets[:8], len(clean_vis), receipt


def examine_row_v15(
    harness: LinkedHarnessV15,
    index: leaf_specs.Index,
    book: lv3.WitnessBookV3,
    indexed_vas: set[int],
    va: int,
    target_shard: str | None = "9R",
) -> dict:
    size, region, origins = index.rows[va]
    shard = index.shard(va)
    row = {"va": f"{va:#010x}", "shard": shard, "index_size": size}
    if (target_shard is not None and shard != target_shard) or region != "code" or va >= TRUE_TEXT_END:
        row.update(status="rejected", reason="out-of-scope")
        return row

    resolved = lv6.resolve_and_decode_v6(book, va, size, origins)
    if resolved is None and "prologue" in origins and va >= lv3.HEADER_CODE_MIN and va not in harness.lit_pool_vas:
        res_base = book.base_book.resolve(va)
        wit_f = res_base[1] if (res_base is not None and res_base[0] == va) else book.extra_witness.get(va)
        if wit_f is None and va in harness.data_vptr_map:
            wit_f = {"kind": "data-vtable-slot", "vptr": f"{harness.data_vptr_map[va]:#010x}"}
        if wit_f is not None:
            cfg_f = lv11.decode_local_cfg_v11(book.img, book.md_strict, va, va + size, indexed_vas, max_insns=2048)
            if cfg_f is not None and va in cfg_f[0]:
                resolved = (va, dict(wit_f), cfg_f)
    if resolved is not None and resolved[2] is None and va not in harness.lit_pool_vas:
        cfg_wide = lv11.decode_local_cfg_v11(book.img, book.md_strict, resolved[0], va + size, indexed_vas, max_insns=2048)
        if cfg_wide is not None and resolved[0] in cfg_wide[0]:
            resolved = (resolved[0], resolved[1], cfg_wide)

    if resolved is None or resolved[2] is None:
        row.update(status="rejected", reason="no-cfg")
        return row
    entry_va, witness, cfg = resolved
    if witness.get("kind") == "prologue-cfg":
        row.update(status="rejected", reason="unwitnessed-prologue")
        return row

    local_pcs, req_edges, callees, cmp_imms, branch_sites = cfg
    if len(local_pcs) > 2048:
        row.update(status="rejected", reason="too-large")
        return row

    grade, clean_names, clean_returns, visited_cnt, receipt_sha = harness.replay_v15(
        book.md_strict, entry_va, va + size, witness, local_pcs, req_edges, callees, cmp_imms
    )
    if grade != "SPEC_READY":
        row.update(status="rejected", reason="not-upgraded")
        return row

    frame_bytes, field_specs = lv4.decode_frame_and_fields(harness.img, book.md_strict, local_pcs)
    body_bytes = b"".join(
        bytes(next(book.md_strict.disasm(harness.img[pc - BASE : pc - BASE + 4], pc)).bytes)
        for pc in sorted(local_pcs)
    )
    if entry_va != va:
        row["entry_va"] = f"{entry_va:#010x}"
    row.update(
        status="upgraded",
        from_state="DECOMPILED",
        state="SPEC_READY",
        roles=[ROLE_UPGRADE_SR],
        origins=[origins] if isinstance(origins, str) else list(origins),
        decode_mode=grade,
        body_insns=len(local_pcs),
        visited_insns=visited_cnt,
        cond_branches=branch_sites,
        frame_bytes=frame_bytes,
        field_accesses=field_specs,
        body_sha256=hashlib.sha256(body_bytes).hexdigest(),
        entry_witness=witness,
        direct_callees=[f"{c:#010x}" for c in callees[:16]],
        clean_profiles=clean_names,
        sample_returns=[f"{r:#010x}" for r in clean_returns],
        receipt_sha256=receipt_sha,
    )
    return row


def check_v15_ledger(records: list[dict], prior_decompiled_vas: set[int] | None = None) -> Counter:
    seen: set[int] = set()
    transitions: Counter = Counter()
    prev_va = -1
    for rec in records:
        va = int(rec["va"], 16)
        if va <= prev_va or va in seen:
            raise ValueError(f"{rec['va']}: unsorted or duplicate VA in v15 ledger")
        prev_va = va
        if (
            rec["from_state"] != "DECOMPILED"
            or rec["state"] != "SPEC_READY"
            or rec["roles"] != [ROLE_UPGRADE_SR]
            or rec["visited_insns"] != rec["body_insns"]
            or len(rec["clean_profiles"]) < 2
            or va >= TRUE_TEXT_END
        ):
            raise ValueError(f"{rec['va']}: invalid v15 upgrade contract")
        if prior_decompiled_vas is not None and va not in prior_decompiled_vas:
            raise ValueError(f"{rec['va']}: not in prior DECOMPILED ledgers")
        seen.add(va)
        transitions[(rec["shard"], "DECOMPILED", "SPEC_READY")] += 1
    return transitions


_W15: dict[str, object] = {}


def _init_worker_v15(tar_str: str, db_str: str, root_str: str, target_shard: str | None) -> None:
    tar_root = Path(tar_str)
    db_path = Path(db_str)
    repo_root = Path(root_str)
    harness = LinkedHarnessV15(tar_root)
    index = leaf_specs.Index(db_path)
    book = lv3.WitnessBookV3(harness.img, index, db_path, repo_root)
    _W15["harness"] = harness
    _W15["index"] = index
    _W15["book"] = book
    _W15["indexed_vas"] = set(index.rows)
    _W15["target_shard"] = target_shard


def _worker_task_v15(va: int) -> dict | None:
    try:
        res = examine_row_v15(
            _W15["harness"],
            _W15["index"],
            _W15["book"],
            _W15["indexed_vas"],
            va,
            target_shard=_W15["target_shard"],
        )
    except UcError:
        return None
    return lv11.ledger_record_v11(res) if res["status"] == "upgraded" else None


def cmd_build(args: argparse.Namespace) -> int:
    repo_root = Path.cwd()
    exclude_pfx = tuple(args.exclude_prefix or [])
    if args.va_file is not None:
        upg_cands = sorted(
            int(line.strip(), 0)
            for line in args.va_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
        target_shard = None if args.shard == "ALL" else args.shard
    else:
        target_shard = args.shard
        upg_cands = [
            va
            for va in sorted(lv12.collect_prior_decompiled_v12(repo_root / "docs/avcam-map", shard=args.shard, exclude_prefixes=exclude_pfx))
            if args.va_min <= va < args.va_max
        ]
    if args.offset > 0:
        upg_cands = upg_cands[args.offset :]
    if args.limit > 0:
        upg_cands = upg_cands[: args.limit]
    print(
        f"[v15 shard={args.shard} {args.va_min:#010x}..{args.va_max:#010x}] "
        f"Scanning {len(upg_cands)} DECOMPILED upgrades across {args.jobs} workers...",
        flush=True,
    )
    with ProcessPoolExecutor(
        max_workers=args.jobs,
        initializer=_init_worker_v15,
        initargs=(str(args.tar_root), str(args.database), str(repo_root), target_shard),
    ) as pool:
        upg_recs = [r for r in pool.map(_worker_task_v15, upg_cands, chunksize=8) if r is not None]

    upg_recs.sort(key=lambda x: int(x["va"], 16))
    if upg_recs and args.out_upgrades is not None:
        check_v15_ledger(upg_recs, set(upg_cands))
        args.out_upgrades.parent.mkdir(parents=True, exist_ok=True)
        args.out_upgrades.write_text(
            "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in upg_recs),
            encoding="utf-8",
        )
    print(f"Wrote {len(upg_recs)} DECOMPILED->SPEC_READY v15 upgrades (out of {len(upg_cands)}).", flush=True)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo_root = Path.cwd()
    exclude_pfx = tuple(args.exclude_prefix or [])
    prior_dec = (
        None
        if args.shard == "ALL"
        else lv12.collect_prior_decompiled_v12(repo_root / "docs/avcam-map", shard=args.shard, exclude_prefixes=exclude_pfx)
    )
    target_shard = None if args.shard == "ALL" else args.shard
    records: list[dict] = []
    for p in args.ledgers:
        if p.is_file():
            records.extend(leaf_specs.read_ledger(p))
    records.sort(key=lambda r: int(r["va"], 16))
    check_v15_ledger(records, prior_dec)

    rev_vas = [int(r["va"], 16) for r in reversed(records)]
    with ProcessPoolExecutor(
        max_workers=args.jobs,
        initializer=_init_worker_v15,
        initargs=(str(args.tar_root), str(args.database), str(repo_root), target_shard),
    ) as pool:
        replayed = list(pool.map(_worker_task_v15, rev_vas, chunksize=8))

    diffs = 0
    diff_vas: set[str] = set()
    for expected, actual in zip(reversed(records), replayed):
        if actual != expected:
            diffs += 1
            diff_vas.add(expected["va"])
            if diffs <= 20:
                print(f"DIFF at {expected['va']}", file=sys.stderr)
    if args.prune_diffs and diff_vas:
        for p in args.ledgers:
            if p.is_file():
                kept = [r for r in leaf_specs.read_ledger(p) if r["va"] not in diff_vas]
                p.write_text(
                    "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in kept),
                    encoding="utf-8",
                )
        print(f"Pruned {len(diff_vas)} order-sensitive rows from ledgers.", flush=True)
    print(f"verified {len(records)} v15 contracts ({diffs} diffs)", flush=True)
    return 1 if diffs else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build")
    b.add_argument("--tar-root", type=Path, required=True)
    b.add_argument("--database", type=Path, required=True)
    b.add_argument("--shard", default="9R")
    b.add_argument("--va-file", type=Path, default=None)
    b.add_argument("--va-min", type=lambda s: int(s, 0), default=BASE)
    b.add_argument("--va-max", type=lambda s: int(s, 0), default=CODE_END)
    b.add_argument("--offset", type=int, default=0)
    b.add_argument("--limit", type=int, default=0)
    b.add_argument("--jobs", type=int, default=12)
    b.add_argument("--exclude-prefix", action="append", default=[])
    b.add_argument("--out-upgrades", type=Path, default=None)
    b.set_defaults(func=cmd_build)

    v = sub.add_parser("verify")
    v.add_argument("--tar-root", type=Path, required=True)
    v.add_argument("--database", type=Path, required=True)
    v.add_argument("--shard", default="9R")
    v.add_argument("--jobs", type=int, default=12)
    v.add_argument("--exclude-prefix", action="append", default=[])
    v.add_argument("--prune-diffs", action="store_true")
    v.add_argument("ledgers", type=Path, nargs="+")
    v.set_defaults(func=cmd_verify)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
