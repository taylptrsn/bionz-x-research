"""Offline Unicorn test of the SMOD v2 PerfFix v2 build (no camera).

Usage: python mods/perf_fix/test_mod_v2_unicorn.py BUILD_DIR [--target ilce_7c_203|ilce_6400]
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod  # noqa: E402

args = sys.argv[1:]
TARGET = "ilce_6400"
if "--target" in args:
    ti = args.index("--target")
    TARGET = args[ti + 1]
    del args[ti : ti + 2]
BUILD_DIR = Path(args[0])
mod = (BUILD_DIR / "PerfFix.mod").read_bytes()
parse_smod(mod, require_align8=True)

magic, ver, flags, name, code_size, fnv, bss, on_off, off_off, hooks = struct.unpack_from(
    "<III32s6I", mod
)
assert magic == 0x444F4D53, f"bad magic {magic:#x}"
assert ver == 2, f"bad ver {ver}"
assert name.rstrip(b"\0") == b"PerfFix", name
assert bss == 84, f"unexpected bss {bss}"
assert hooks == 7, f"expected 7 hooks, got {hooks}"
assert (flags & 4) != 0, "expected FLAG_RELOC (4)"
assert (flags & SMOD_V2_FLAG_SUBMENU) != 0, "expected FLAG_SUBMENU (32)"

if TARGET == "ilce_7c_203":
    expected_hooks = [
        (0x05E34FD8, bytes.fromhex("2de9f04782b002af06468846")),
        (0x05E4CDC4, bytes.fromhex("2de9f04100f5b67500af0446")),
        (0x05E4D0F6, bytes.fromhex("2de9f04700f5b678044600af")),
        (0x05E83628, bytes.fromhex("f0b583b000afc0f800330446")),
        (0x05E4D82A, bytes.fromhex("2de9f0479a46d0f89c3100af")),
        (0x05E4E2B0, bytes.fromhex("2de9f041044600af0d469046")),
        (0x05E4FB0E, bytes.fromhex("2de9f04782b002af04461546")),
    ]
    WS_GET_ADDR = 0x0632F024
    RESUME_STUBS = [
        (0x05E34FE4, "02b0bde8f087"),
        (0x05E4CDD0, "bde8f081"),
        (0x05E4D102, "bde8f087"),
        (0x05E83634, "03b0f0bd"),
        (0x05E4D836, "bde8f087"),
        (0x05E4E2BC, "bde8f081"),
        (0x05E4FB1A, "02b0bde8f087"),
    ]
else:
    expected_hooks = [
        (0x060E81D4, bytes.fromhex("2de9f04782b002af06468846")),
        (0x060FFB10, bytes.fromhex("2de9f04100f5b67500af0446")),
        (0x060FFE42, bytes.fromhex("2de9f04700f5b678044600af")),
        (0x061325C8, bytes.fromhex("f0b583b000afc0f800330446")),
        (0x06100576, bytes.fromhex("2de9f0479a46d0f89c3100af")),
        (0x06100FFC, bytes.fromhex("2de9f041044600af0d469046")),
        (0x0610285A, bytes.fromhex("2de9f04782b002af04461546")),
    ]
    WS_GET_ADDR = 0x06308D30
    RESUME_STUBS = [
        (0x060E81E0, "02b0bde8f087"),
        (0x060FFB1C, "bde8f081"),
        (0x060FFE4E, "bde8f087"),
        (0x061325D4, "03b0f0bd"),
        (0x06100582, "bde8f087"),
        (0x06101008, "bde8f081"),
        (0x06102866, "02b0bde8f087"),
    ]

hook_entries = []
for i, (exp_va, exp_bytes) in enumerate(expected_hooks):
    off = 68 + i * 40
    target_va, orig_len, fix_off, orig_bytes, tmpl_bytes = struct.unpack_from(
        "<IBB2x16s16s", mod, off
    )
    assert target_va == exp_va, f"hook {i} bad va {target_va:#x}"
    assert orig_len == 12, f"hook {i} bad orig_len {orig_len}"
    assert orig_bytes[:12] == exp_bytes, f"hook {i} bad bytes {orig_bytes[:12].hex()}"
    hook_entry_off = struct.unpack_from("<I", tmpl_bytes, fix_off)[0]
    assert (hook_entry_off & 1) == 1, f"hook {i} must be Thumb: {hook_entry_off:#x}"
    hook_entries.append(hook_entry_off)

code_off = 68 + hooks * 40
code = mod[code_off : code_off + code_size]

rlc_off = code_off + code_size
rlc_magic, rlc_libs, rlc_count = struct.unpack_from("<IHH", mod, rlc_off)
assert rlc_magic == 0x31434C52, f"expected RLC1 trailer, got {rlc_magic:#x}"
assert rlc_libs == 1 and rlc_count == 8, f"expected 1 lib / 8 words, got {rlc_libs}/{rlc_count}"

smnu_off = rlc_off + 8 + 32 * rlc_libs + 4 * rlc_count + 4
smnu_magic, smnu_items, smnu_bss_off, _, cfg_off = struct.unpack_from("<IBBHI", mod, smnu_off)
assert smnu_magic == 0x554E4D53, f"expected SMNU trailer, got {smnu_magic:#x}"
assert smnu_items == 5 and smnu_bss_off == 0 and (cfg_off & 1) == 1

BASE = 0x40AB3000
STACK = 0x40FE0000
LR_STOP = 0x40FF0000
LIBOBJ_PAGES = sorted(
    {a & ~0xFFF for a, _ in expected_hooks}
    | {a & ~0xFFF for a, _ in RESUME_STUBS}
    | {WS_GET_ADDR & ~0xFFF}
)
OBJ_BUF = 0x41000000
WS_BUF = 0x41002000

mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
mu.mem_map(BASE, 0x10000)
mu.mem_map(STACK - 0x4000, 0x8000)
mu.mem_map(LR_STOP, 0x1000)
mu.mem_map(OBJ_BUF, 0x4000)
for p in LIBOBJ_PAGES:
    mu.mem_map(p, 0x1000)

mu.mem_write(BASE, code)
mu.mem_write(BASE + code_size, b"\x00" * bss)
mu.mem_write(WS_GET_ADDR, bytes.fromhex("00487047") + struct.pack("<I", WS_BUF))
mu.mem_write(WS_BUF + 0x480, struct.pack("<I", 1))  # 30 fps default
for addr, stub_hex in RESUME_STUBS:
    mu.mem_write(addr, bytes.fromhex(stub_hex))

logs: list[str] = []


def on_intr(uc_inst, intno, _user):
    if intno != 2:  # svc #0
        return
    nr = uc_inst.reg_read(A.UC_ARM_REG_R7)
    if nr == 5:  # open
        uc_inst.reg_write(A.UC_ARM_REG_R0, 7)
    elif nr == 4:  # write
        ptr = uc_inst.reg_read(A.UC_ARM_REG_R1)
        length = uc_inst.reg_read(A.UC_ARM_REG_R2)
        logs.append(bytes(uc_inst.mem_read(ptr, length)).decode("ascii", errors="replace"))
        uc_inst.reg_write(A.UC_ARM_REG_R0, length)
    elif nr == 6:  # close
        uc_inst.reg_write(A.UC_ARM_REG_R0, 0)
    else:
        uc_inst.reg_write(A.UC_ARM_REG_R0, 0)


mu.hook_add(uc.UC_HOOK_INTR, on_intr)


def call(addr: int, r0=0, r1=0, r2=0, r3=0, stack_args=()):
    mu.reg_write(A.UC_ARM_REG_SP, STACK)
    for idx, val in enumerate(stack_args):
        mu.mem_write(STACK + idx * 4, struct.pack("<I", val))
    mu.reg_write(A.UC_ARM_REG_R0, r0)
    mu.reg_write(A.UC_ARM_REG_R1, r1)
    mu.reg_write(A.UC_ARM_REG_R2, r2)
    mu.reg_write(A.UC_ARM_REG_R3, r3)
    mu.reg_write(A.UC_ARM_REG_LR, LR_STOP | 1)
    mu.emu_start(addr, LR_STOP, count=20000)
    return mu.reg_read(A.UC_ARM_REG_R0)


def set_cfg(prof: int, kr: int = 0, anim: int = 0, scr: int = 0, uxc: int = 0):
    mu.mem_write(BASE + code_size, bytes([prof, kr, anim, scr, uxc]))
    assert call(BASE + cfg_off) == 0


# 1) Default preset: Crisp (0) -> 60fps, 60/25, 3x [2,4], 0.65f
assert call(BASE + on_off) == 0
assert struct.unpack("<I", mu.mem_read(WS_BUF + 0x480, 4))[0] == 0
call(BASE + hook_entries[0], 0x15010060, 0, 500, 150)
assert mu.reg_read(A.UC_ARM_REG_R2) == 60
assert mu.reg_read(A.UC_ARM_REG_R3) == 25
mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 12))
call(BASE + hook_entries[1], OBJ_BUF, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0] == 4
call(BASE + hook_entries[2], OBJ_BUF, 1, 100, 15)
assert mu.reg_read(A.UC_ARM_REG_R3) == 4
mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 9))
call(BASE + hook_entries[3], OBJ_BUF, 1, 0x3F800000, 0, stack_args=(0, 0))
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0] == 3
mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E4CCCCD))
call(BASE + hook_entries[5], OBJ_BUF, 3, 0, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x364, 4))[0] == 0x3F266666
assert mu.reg_read(A.UC_ARM_REG_R3) == 1

# 2) Snappy (1) -> 45/18, 5x [1,2] (>= 1-frame floor), 0.85f
set_cfg(1)
call(BASE + hook_entries[0], 0x15010060, 0, 500, 150)
assert mu.reg_read(A.UC_ARM_REG_R2) == 45
assert mu.reg_read(A.UC_ARM_REG_R3) == 18
mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 3))
call(BASE + hook_entries[1], OBJ_BUF, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0] == 1  # floor >= 1
mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E4CCCCD))
call(BASE + hook_entries[5], OBJ_BUF, 3, 0, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x364, 4))[0] == 0x3F59999A

# 3) Aggressive (2) -> 1.00f
set_cfg(2)
mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E4CCCCD))
call(BASE + hook_entries[5], OBJ_BUF, 3, 0, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x364, 4))[0] == 0x3F800000

# 4) Custom (3) all Stock -> restores ws+0x480=1 and leaves params untouched
set_cfg(3, kr=2, anim=2, scr=3)
assert struct.unpack("<I", mu.mem_read(WS_BUF + 0x480, 4))[0] == 1
call(BASE + hook_entries[0], 0x15010060, 0, 500, 150)
assert mu.reg_read(A.UC_ARM_REG_R2) == 500
assert mu.reg_read(A.UC_ARM_REG_R3) == 150
mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 12))
call(BASE + hook_entries[1], OBJ_BUF, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0] == 12
mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E4CCCCD))
call(BASE + hook_entries[5], OBJ_BUF, 3, 0, 1)
assert struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x364, 4))[0] == 0x3E4CCCCD

# 5) Disable PerfFix -> restores ws+0x480=1 and emits pf_off log
assert call(BASE + off_off) == 0
assert struct.unpack("<I", mu.mem_read(WS_BUF + 0x480, 4))[0] == 1
joined = "".join(logs)
assert "pf_on  cfg=00000 ws_orig=00000001 ws_new=00000000" in joined, joined
assert "pf_cfg cfg=10000 ws_step=00000000" in joined, joined
assert "pf_off kr_call=00000003 kr_clmp=00000002 anim=00000004 grid=00000003" in joined, joined
assert "ws_rst=00000001" in joined, joined
print("PerfFix v2 Unicorn test PASS")
print(joined.strip())
