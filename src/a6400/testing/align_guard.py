"""Unicorn ARMv7 Thumb-2 doubleword (LDRD/STRD) alignment trap hook (E2600006).

On ARMv7-A Cortex-A5:
- ``align=4`` models the Linux ARMv7 default (``SCTLR.A = 0``), where ``LDRD``/``STRD``
  requires 4-byte alignment (``ea & 3 == 0``).
- ``align=8`` models strict doubleword alignment (``SCTLR.A = 1``), where ``LDRD``/``STRD``
  requires 8-byte alignment (``ea & 7 == 0``).

Installing :func:`install_arm_align8_trap` in Unicorn harnesses catches misaligned
``LDRD``/``STRD`` accesses immediately before hardware deployment.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any


class MisalignedDoublewordAccessError(AssertionError):
    """Raised when a Thumb-2 LDRD or STRD violates the configured alignment (4 or 8 bytes)."""

    def __init__(self, pc: int, ea: int, op: str, hw1: int, hw2: int, *, align: int = 8) -> None:
        self.pc = pc
        self.ea = ea
        self.op = op
        self.hw1 = hw1
        self.hw2 = hw2
        self.align = align
        super().__init__(
            f"Misaligned Thumb-2 {op} at pc={pc:#010x}: ea={ea:#010x} (mod {align} = {ea & (align - 1)}) "
            f"insn={hw1:04x} {hw2:04x} (Cortex-A5 alignment fault, E2600006)"
        )


def _decode_thumb2_ldrd_strd_ea(
    hw1: int,
    hw2: int,
    pc: int,
    read_reg: Callable[[int], int],
) -> tuple[str, int] | None:
    """Decode Thumb-2 32-bit LDRD/STRD and LDREXD/STREXD encodings (CPSR.T == 1).

    ARMv7-A Architecture Reference Manual (A8.8.71 LDRD / A8.8.209 STRD / A8.8.75 LDREXD / A8.8.212 STREXD):
      - Encoding: ``1110 100 P U 1 W L Rn   Rt Rt2 ...``
      - hw1[15:9] == 0b1110100 and hw1[6] == 1 (excludes LDM/STM/PUSH/POP where bit 6 is 0)
      - ``P=0, U=1, W=0, hw2[7:4]==0x7`` -> ``LDREXD`` (L=1) / ``STREXD`` (L=0): unconditional 8-byte alignment
      - ``(P | W) != 0`` -> ``LDRD`` (L=1) / ``STRD`` (L=0): ``align``-byte alignment
      - ``Rn == 15`` is only valid for literal ``LDRD`` (``P=1, W=0, L=1``)
    """
    if (hw1 & 0xFE40) != 0xE840:
        return None
    p_bit = (hw1 >> 8) & 1
    u_bit = (hw1 >> 7) & 1
    w_bit = (hw1 >> 5) & 1
    l_bit = (hw1 >> 4) & 1
    rn = hw1 & 0xF
    if p_bit == 0 and w_bit == 0:
        if u_bit == 1 and (hw2 & 0x00F0) == 0x0070 and rn != 15:
            ea = read_reg(rn) & 0xFFFFFFFF
            return ("LDREXD" if l_bit else "STREXD"), ea
        return None
    if rn == 15 and not (p_bit == 1 and w_bit == 0 and l_bit == 1):
        return None
    imm = (hw2 & 0xFF) << 2
    if rn == 15:
        base = (pc + 4) & ~3
    else:
        base = read_reg(rn) & 0xFFFFFFFF
    if p_bit:
        ea = (base + imm) if u_bit else (base - imm)
    else:
        ea = base
    ea &= 0xFFFFFFFF
    return ("LDRD" if l_bit else "STRD"), ea


def install_arm_align8_trap(
    uc: Any,
    *,
    begin: int = 1,
    end: int = 0,
    align: int = 8,
    on_fault: Callable[[MisalignedDoublewordAccessError], None] | None = None,
) -> int:
    """Install a Unicorn ``UC_HOOK_CODE`` hook trapping misaligned Thumb-2 ``LDRD``/``STRD``.

    ``align`` must be ``4`` (Cortex-A5 ``SCTLR.A = 0`` hardware requirement) or ``8``
    (strict doubleword alignment, ``SCTLR.A = 1``). Returns the Unicorn hook handle.
    Raises :class:`MisalignedDoublewordAccessError` (or calls ``on_fault`` if provided)
    on any ``LDRD``/``STRD`` whose effective address violates ``align``.
    """
    if align not in (4, 8):
        raise ValueError(f"align must be 4 or 8, got {align!r}")
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_R9,
        UC_ARM_REG_R10,
        UC_ARM_REG_R11,
        UC_ARM_REG_R12,
        UC_ARM_REG_SP,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
    )

    reg_map = (
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_R9,
        UC_ARM_REG_R10,
        UC_ARM_REG_R11,
        UC_ARM_REG_R12,
        UC_ARM_REG_SP,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
    )

    def _hook(u: Any, addr: int, size: int, _user: Any) -> None:
        if size != 4:
            return
        if not (u.reg_read(UC_ARM_REG_CPSR) & 0x20):
            return  # ARM mode — Thumb-2 decoder only
        raw = bytes(u.mem_read(addr, 4))
        hw1 = raw[0] | (raw[1] << 8)
        hw2 = raw[2] | (raw[3] << 8)
        decoded = _decode_thumb2_ldrd_strd_ea(hw1, hw2, addr, lambda r: int(u.reg_read(reg_map[r])))
        if decoded is None:
            return
        op, ea = decoded
        req_align = 8 if op in ("LDREXD", "STREXD") else align
        if (ea & (req_align - 1)) != 0:
            err = MisalignedDoublewordAccessError(addr, ea, op, hw1, hw2, align=req_align)
            if on_fault is not None:
                on_fault(err)
            else:
                raise err

    return uc.hook_add(UC_HOOK_CODE, _hook, begin=begin, end=end)
