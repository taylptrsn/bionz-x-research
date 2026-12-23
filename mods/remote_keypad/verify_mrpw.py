#!/usr/bin/env python3
"""Unicorn ARM Thumb-2 proof for the ILCE-7C FW 2.03 MrpwDeviceManager port.

usage: verify_mrpw.py libInfraRemote.so mrpw_c2k.bin ADV_HOOK_ADDR

Verifies:
1. All 65,523 non-keypad 16-bit codes (0x0000..0xFFFF minus 0xD2F1..0xD2FD):
   ctrl_dev_hook executes the displaced `push.w {r4-r8,sb,lr}` and branches directly to
   ControlDevice+4 (0x691d90) with r0/r1/r2/r4-r11/lr unchanged and sp decremented by 28 B.
2. Boundary / null safety on keypad codes: size=0, data=NULL, *data=NULL all return 4
   with zero OSAL message calls.
3. All 13 keypad codes x all 256 signed byte values (-128..127):
   only osal_valloc_msg_wait (PLT 0x65feec) and osal_snd_msg (PLT 0x67412c) are called;
   every message is {phys, 0, state, 0} with id 0x016A8471 on queue 0x7A0020; keys post
   (1, 0) for value 1 only; wheels post |v| pairs (+-24, 0); returns 0; r4-r11/sp preserved.
4. adv_hook appends 0xD2F1..0xD2FD followed by 0x0000 via PLT 0x669e3c push_back.
"""
from __future__ import annotations

import struct
import sys

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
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
    UC_ARM_REG_SP,
)

CTRL_AT = 0x691D8C
CTRL_NEXT = 0x691D90
ADV_AT = 0x6930BE
CAVE_AT = 0x81AE68
PLT_VALLOC = 0x65FEEC
PLT_SND = 0x67412C
PLT_VEC_PUSH = 0x669E3C
QUEUE_ID = 0x7A0020
MSG_ID = 0x016A8471
DETENT = 24

KP = {
    0xD2F1: 0x01AB,
    0xD2F2: 0x7095,
    0xD2F3: 0x0066,
    0xD2F4: 0x01F8,
    0xD2F5: 0x01AC,
    0xD2F6: 0x01F7,
    0xD2F7: 0x0003,
    0xD2F8: 0x0030,
    0xD2F9: 0x0015,
    0xD2FA: 0x01AF,
    0xD2FB: 0x01F9,
    0xD2FC: 0x10000016,
    0xD2FD: 0x10000017,
}

RET = 0x900000
STACK = 0xA00000
HEAP = 0xB00000
SAVED = (
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_R9,
    UC_ARM_REG_R10,
    UC_ARM_REG_R11,
)


def _setup(cave_bytes: bytes, adv_addr: int, events: dict) -> Uc:
    from gen_patch_mrpw import thumb_b_w, thumb_bl

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    # Map code region around hooks and cave
    uc.mem_map(0x650000, 0x050000)  # PLTs + ControlDevice + MakeSupportedCodeListFromBoard
    uc.mem_map(0x81A000, 0x002000)  # RX page tail cave
    uc.mem_map(RET, 0x001000)
    uc.mem_map(STACK, 0x010000)
    uc.mem_map(HEAP, 0x010000)

    uc.mem_write(CTRL_AT, thumb_b_w(CTRL_AT, CAVE_AT))
    uc.mem_write(ADV_AT, thumb_bl(ADV_AT, adv_addr))
    uc.mem_write(CAVE_AT, cave_bytes)

    def hook(uc: Uc, addr: int, size: int, _):
        if addr == CTRL_NEXT:
            events["stock_entry"] = (
                uc.reg_read(UC_ARM_REG_R0),
                uc.reg_read(UC_ARM_REG_R1),
                uc.reg_read(UC_ARM_REG_R2),
                uc.reg_read(UC_ARM_REG_SP),
                uc.reg_read(UC_ARM_REG_LR),
            )
            uc.emu_stop()
        elif addr == PLT_VALLOC:
            r0, r1, r2, r3 = [uc.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            if not (r0 == QUEUE_ID and r2 == 0x10 and r3 == 1):
                events["calls"].append(("bad-valloc", r0, r1, r2, r3))
            msg = HEAP + 0x200 + 0x20 * (len(events["calls"]) % 64)
            uc.mem_write(msg - 4, b"\xee" * 20)
            uc.mem_write(r1, struct.pack("<I", msg))
            events["calls"].append(("valloc",))
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif addr == PLT_SND:
            r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
            mid, w0, w1, w2, w3 = struct.unpack("<5I", uc.mem_read(r1 - 4, 20))
            if r0 != QUEUE_ID or mid != MSG_ID:
                events["calls"].append(("bad-snd", r0, mid))
            signed_w2 = w2 if w2 < 0x80000000 else w2 - (1 << 32)
            events["calls"].append(("snd", w0, w1, signed_w2, w3))
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif addr == PLT_VEC_PUSH:
            vec_ptr = uc.reg_read(UC_ARM_REG_R0)
            val_ptr = uc.reg_read(UC_ARM_REG_R1)
            val = struct.unpack("<H", uc.mem_read(val_ptr, 2))[0]
            events["pushed"].append((vec_ptr, val))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    uc.hook_add(UC_HOOK_CODE, hook, begin=CTRL_NEXT, end=CTRL_NEXT + 2)
    uc.hook_add(UC_HOOK_CODE, hook, begin=PLT_VALLOC, end=PLT_VALLOC + 4)
    uc.hook_add(UC_HOOK_CODE, hook, begin=PLT_SND, end=PLT_SND + 4)
    uc.hook_add(UC_HOOK_CODE, hook, begin=PLT_VEC_PUSH, end=PLT_VEC_PUSH + 4)
    return uc


def expected_posts(code: int, v: int) -> list[tuple[int, int, int, int]]:
    phys = KP[code]
    if code >= 0xD2FC:
        if v == 0:
            return []
        d = DETENT if v > 0 else -DETENT
        out = []
        for _ in range(abs(v)):
            out.append((phys, 0, d, 0))
            out.append((phys, 0, 0, 0))
        return out
    return [(phys, 0, 1, 0), (phys, 0, 0, 0)] if v == 1 else []


def verify_all(lib_path: str, bin_path: str, adv_addr: int) -> None:
    from gen_patch_mrpw import check_inputs

    with open(lib_path, "rb") as f:
        lib = f.read()
    with open(bin_path, "rb") as f:
        cave = f.read()
    check_inputs(lib, cave, adv_addr)

    events: dict = {"calls": [], "pushed": [], "stock_entry": None}
    uc = _setup(cave, adv_addr, events)
    sp0 = STACK + 0x8000
    buf_ptr = HEAP + 0x40
    ptr_slot = HEAP + 0x20
    uc.mem_write(ptr_slot, struct.pack("<I", buf_ptr))

    # 1. All 65,523 non-keypad codes pass through to CTRL_NEXT identically
    stock_bad = 0
    for code in range(0x10000):
        if code in KP:
            continue
        events["stock_entry"] = None
        events["calls"].clear()
        for i, r in enumerate(SAVED):
            uc.reg_write(r, 0x11110000 + i)
        uc.reg_write(UC_ARM_REG_R0, code)
        uc.reg_write(UC_ARM_REG_R1, 2)
        uc.reg_write(UC_ARM_REG_R2, ptr_slot)
        uc.reg_write(UC_ARM_REG_SP, sp0)
        uc.reg_write(UC_ARM_REG_LR, RET | 1)
        uc.emu_start(CTRL_AT | 1, RET, count=50)
        se = events["stock_entry"]
        if se != (code, 2, ptr_slot, sp0 - 28, RET | 1) or events["calls"]:
            stock_bad += 1
            if stock_bad <= 5:
                print(f"STOCK MISMATCH code=0x{code:04x}: {se} calls={events['calls']}")
        assert all(uc.reg_read(r) == 0x11110000 + i for i, r in enumerate(SAVED))
    assert stock_bad == 0, f"stock_bad={stock_bad}"
    print(f"part 1: {0x10000 - len(KP)} stock codes passed through cleanly (diffs 0)")

    # 2. Null / zero-size safety
    for sz, dp in ((0, ptr_slot), (2, 0)):
        events["calls"].clear()
        uc.reg_write(UC_ARM_REG_R0, 0xD2F1)
        uc.reg_write(UC_ARM_REG_R1, sz)
        uc.reg_write(UC_ARM_REG_R2, dp)
        uc.reg_write(UC_ARM_REG_SP, sp0)
        uc.reg_write(UC_ARM_REG_LR, RET | 1)
        uc.emu_start(CTRL_AT | 1, RET, count=200)
        assert uc.reg_read(UC_ARM_REG_R0) == 4 and not events["calls"]
    uc.mem_write(ptr_slot, struct.pack("<I", 0))
    events["calls"].clear()
    uc.reg_write(UC_ARM_REG_R0, 0xD2F1)
    uc.reg_write(UC_ARM_REG_R1, 2)
    uc.reg_write(UC_ARM_REG_R2, ptr_slot)
    uc.reg_write(UC_ARM_REG_SP, sp0)
    uc.reg_write(UC_ARM_REG_LR, RET | 1)
    uc.emu_start(CTRL_AT | 1, RET, count=200)
    assert uc.reg_read(UC_ARM_REG_R0) == 4 and not events["calls"]
    uc.mem_write(ptr_slot, struct.pack("<I", buf_ptr))
    print("part 2: null / zero-size guards return 4 with 0 calls")

    # 3. All 13 keypad codes x 256 signed values
    kp_bad = 0
    for code in sorted(KP):
        for v in range(-128, 128):
            uc.mem_write(buf_ptr, struct.pack("<h", v))
            events["calls"].clear()
            for i, r in enumerate(SAVED):
                uc.reg_write(r, 0x22220000 + i)
            uc.reg_write(UC_ARM_REG_R0, code)
            uc.reg_write(UC_ARM_REG_R1, 2)
            uc.reg_write(UC_ARM_REG_R2, ptr_slot)
            uc.reg_write(UC_ARM_REG_SP, sp0)
            uc.reg_write(UC_ARM_REG_LR, RET | 1)
            uc.emu_start(CTRL_AT | 1, RET, count=50000)
            got_snd = [c[1:] for c in events["calls"] if c[0] == "snd"]
            bad_calls = [c for c in events["calls"] if c[0] not in ("valloc", "snd")]
            exp = expected_posts(code, v)
            regs_ok = all(uc.reg_read(r) == 0x22220000 + i for i, r in enumerate(SAVED)) and uc.reg_read(UC_ARM_REG_SP) == sp0
            if uc.reg_read(UC_ARM_REG_R0) != 0 or got_snd != exp or bad_calls or not regs_ok:
                kp_bad += 1
                if kp_bad <= 5:
                    print(f"KP BAD code=0x{code:04x} v={v}: rc={uc.reg_read(UC_ARM_REG_R0)} got={got_snd[:4]} exp={exp[:4]} regs_ok={regs_ok}")
    assert kp_bad == 0, f"kp_bad={kp_bad}"
    print("part 3: 13 keypad codes x 256 values, bad cases 0")

    # 4. adv_hook appends 0xD2F1..0xD2FD then 0x0000
    events["pushed"].clear()
    zero_slot = HEAP + 0x80
    uc.mem_write(zero_slot, struct.pack("<H", 0))
    vec_addr = HEAP + 0x100
    for i, r in enumerate(SAVED):
        uc.reg_write(r, 0x33330000 + i)
    uc.reg_write(UC_ARM_REG_R0, vec_addr)
    uc.reg_write(UC_ARM_REG_R1, zero_slot)
    uc.reg_write(UC_ARM_REG_SP, sp0)
    uc.reg_write(UC_ARM_REG_LR, RET | 1)
    uc.emu_start(ADV_AT | 1, RET, count=5000)
    pushed_vals = [val for vec, val in events["pushed"] if vec == vec_addr]
    assert pushed_vals == list(range(0xD2F1, 0xD2FE)) + [0], pushed_vals
    assert all(uc.reg_read(r) == 0x33330000 + i for i, r in enumerate(SAVED)) and uc.reg_read(UC_ARM_REG_SP) == sp0
    print(f"part 4: adv_hook at 0x{adv_addr:x} pushed 0xD2F1..0xD2FD + 0x0000 ... OK")
    print("VERDICT PASS")


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("usage: verify_mrpw.py libInfraRemote.so mrpw_c2k.bin ADV_HOOK_ADDR", file=sys.stderr)
        return 2
    verify_all(argv[1], argv[2], int(argv[3], 16))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
