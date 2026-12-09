#!/usr/bin/env python3
"""Unicorn ARMv7 Thumb-2 end-to-end verification of RecipeLab.mod (A7 III FW 4.04)."""
import pathlib
import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_INTR, UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R7,
    UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC,
)

MOD_PATH = pathlib.Path(
    __import__("os").environ.get("MOD_PATH", "RecipeLab.mod")
)

MOD_BASE   = 0x50000000
STACK_TOP  = 0x50400000
HEAP_BASE  = 0x50200000
OSD_A_VA   = 0x51000000
OSD_B_VA   = 0x51100000
OSD_SIZE   = 0x00096000
LR_SENT    = 0x500ff000

# Shifted runtime library bases (different from reference_layout_ilce7m3.txt to prove RLC1 works!)
LIVE_OBJ_BASE = 0x09000000
LIVE_VU_BASE  = 0x18000000
REF_OBJ_BASE  = 0x062c0000
REF_VU_BASE   = 0x1436c000

def main():
    raw = MOD_PATH.read_bytes()
    magic, ver, flags, name, csz, fnv, bss, on_off, off_off, nh = struct.unpack_from("<III32sIIIIII", raw, 0)
    assert magic == 0x444f4d53 and ver == 2
    assert (flags & 4) and (flags & 16), f"Expected RLC1 + ACTION flags, got {flags:#x}"
    assert name.split(b"\x00")[0] == b"Recipe Lab"
    assert nh == 1

    # Parse hook
    hook_target, patch_sz, fixup_off = struct.unpack_from("<IBB", raw, 68)
    tmpl = raw[68 + 24 : 68 + 40]
    handler_off = struct.unpack_from("<I", tmpl, fixup_off)[0]

    code = bytearray(raw[68 + nh * 40 : 68 + nh * 40 + csz])

    # Parse & apply RLC1 table just like core.bin does
    rlc_off = 68 + nh * 40 + csz
    rlc_magic, nlib, nrel = struct.unpack_from("<IHH", raw, rlc_off)
    assert rlc_magic == 0x31434c52, f"Bad RLC1 magic {rlc_magic:#x}"
    pos = rlc_off + 8
    lib_bias = []
    for _ in range(nlib):
        ref_lo, ref_hi = struct.unpack_from("<II", raw, pos)
        lname = raw[pos + 8 : pos + 32].split(b"\x00")[0].decode()
        pos += 32
        if lname == "libObj.so":
            lib_bias.append(LIVE_OBJ_BASE - ref_lo)
        elif lname == "viewUnified2.so":
            lib_bias.append(LIVE_VU_BASE - ref_lo)
        else:
            raise AssertionError(f"Unexpected lib {lname}")
    for _ in range(nrel):
        entry = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        coff = entry & 0x00ffffff
        lidx = entry >> 24
        old = struct.unpack_from("<I", code, coff)[0]
        new = (old + lib_bias[lidx]) & 0xffffffff
        struct.pack_into("<I", code, coff, new)

    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    mu.mem_map(MOD_BASE, 0x100000)
    mu.mem_map(STACK_TOP - 0x10000, 0x10000)
    mu.mem_map(HEAP_BASE, 0x100000)
    mu.mem_map(OSD_A_VA, 0x100000)
    mu.mem_map(OSD_B_VA, 0x100000)
    mu.mem_map(LIVE_VU_BASE, 0x700000)
    mu.mem_map(LIVE_OBJ_BASE, 0x900000)

    mu.mem_write(MOD_BASE, bytes(code))
    mu.mem_write(LIVE_VU_BASE + 0x63fc55, b"@M00B\x00")

    # Mock Model singleton + vtable
    MODEL_OBJ = HEAP_BASE + 0x80000
    MODEL_VT  = HEAP_BASE + 0x80100
    MODEL_SET = LIVE_VU_BASE + 0x6f0000 | 1
    mu.mem_write(MODEL_OBJ, struct.pack("<I", MODEL_VT))
    mu.mem_write(MODEL_VT + 0x44, struct.pack("<I", MODEL_SET))

    # Stub addresses
    STUB_NEW        = LIVE_VU_BASE + 0x15867c
    STUB_PLIST_CTOR = LIVE_VU_BASE + 0x15d230
    STUB_PLIST_ADD  = LIVE_VU_BASE + 0x15c7b8
    STUB_REQ_EXEC   = LIVE_VU_BASE + 0x15aa58
    STUB_PINT_CTOR  = LIVE_VU_BASE + 0x1617cc
    STUB_GET_MODEL  = LIVE_VU_BASE + 0x161950
    STUB_RESUME_PUSH= LIVE_OBJ_BASE + 0x863f94
    # Picture Profile read (E0869): CmnViewBigModelUtil + BackupManager PLT entries (ARM)
    STUB_BMU_INST   = LIVE_VU_BASE + 0x15c808
    STUB_BMU_VIEW   = LIVE_VU_BASE + 0x15ac80
    STUB_BKUP_READ  = LIVE_VU_BASE + 0x159c54
    STUB_BKUP_ATTR  = LIVE_VU_BASE + 0x158758
    BMU_OBJ         = HEAP_BASE + 0x81000
    pp = {"value": 0, "view": 2, "reads": []}   # PP Off, rec view 2 (not an attr view)

    # Put `bx lr` at ARM stubs and Thumb stubs
    for a in (STUB_NEW, STUB_PLIST_CTOR, STUB_PLIST_ADD, STUB_REQ_EXEC,
              STUB_BMU_INST, STUB_BMU_VIEW, STUB_BKUP_READ, STUB_BKUP_ATTR):
        mu.mem_write(a, b"\x1e\xff\x2f\xe1")  # ARM bx lr
    for a in (STUB_PINT_CTOR, STUB_GET_MODEL, MODEL_SET & ~1, STUB_RESUME_PUSH):
        mu.mem_write(a, b"\x70\x47")          # Thumb bx lr

    heap_ptr = [HEAP_BASE]
    param_vals = {}
    param_lists = {}
    recorded_execs = []
    recorded_model_sets = []
    orig_push_calls = []

    def on_code(uc, addr, size, user_data):
        if addr == STUB_NEW:
            sz = uc.reg_read(UC_ARM_REG_R0)
            p = heap_ptr[0]
            heap_ptr[0] += (sz + 15) & ~15
            uc.reg_write(UC_ARM_REG_R0, p)
        elif addr == STUB_PLIST_CTOR:
            pl = uc.reg_read(UC_ARM_REG_R0)
            param_lists[pl] = {}
        elif addr == STUB_PINT_CTOR:
            p = uc.reg_read(UC_ARM_REG_R0)
            v = struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R1)))[0]
            param_vals[p] = v
        elif addr == STUB_PLIST_ADD:
            pl = uc.reg_read(UC_ARM_REG_R0)
            key = uc.reg_read(UC_ARM_REG_R1)
            p = uc.reg_read(UC_ARM_REG_R2)
            param_lists[pl][key] = param_vals.get(p)
        elif addr == STUB_REQ_EXEC:
            mptr = uc.reg_read(UC_ARM_REG_R0)
            cmd = uc.reg_read(UC_ARM_REG_R1)
            pl = uc.reg_read(UC_ARM_REG_R2)
            mname = uc.mem_read(mptr, 6).split(b"\x00")[0].decode()
            recorded_execs.append((mname, cmd, dict(param_lists.get(pl, {}))))
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif addr == STUB_GET_MODEL:
            uc.reg_write(UC_ARM_REG_R0, MODEL_OBJ)
        elif addr == (MODEL_SET & ~1):
            item_id = uc.reg_read(UC_ARM_REG_R1)
            val = uc.reg_read(UC_ARM_REG_R2)
            recorded_model_sets.append((item_id, val))
            uc.reg_write(UC_ARM_REG_R0, 1)
        elif addr == STUB_BMU_INST:
            uc.reg_write(UC_ARM_REG_R0, BMU_OBJ)
        elif addr == STUB_BMU_VIEW:
            assert uc.reg_read(UC_ARM_REG_R0) == BMU_OBJ and uc.reg_read(UC_ARM_REG_R1) == 0
            uc.reg_write(UC_ARM_REG_R0, pp["view"])
        elif addr in (STUB_BKUP_READ, STUB_BKUP_ATTR):
            if addr == STUB_BKUP_READ:
                bid, buf = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
                pp["reads"].append(("read", bid))
            else:
                assert uc.reg_read(UC_ARM_REG_R0) == 0
                bid, buf = uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2)
                pp["reads"].append(("attr", bid))
            assert bytes(uc.mem_read(buf, 4)) == b"\x00\x00\x00\x11", "stock buffer layout {s16 0, 0, 0x11}"
            uc.mem_write(buf, struct.pack("<h", pp["value"]))
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif addr == STUB_RESUME_PUSH:
            orig_push_calls.append(uc.reg_read(UC_ARM_REG_R0))
            uc.reg_write(UC_ARM_REG_R0, 0x1234)
            # Trampoline pushed {r4-r8, lr} and sub sp, #16 -> unwind!
            sp = uc.reg_read(UC_ARM_REG_SP) + 16
            r4, r5, r6, r7, r8, lr = struct.unpack("<6I", uc.mem_read(sp, 24))
            uc.reg_write(UC_ARM_REG_SP, sp + 24)
            uc.reg_write(UC_ARM_REG_LR, lr)

    for a in (STUB_NEW, STUB_PLIST_CTOR, STUB_PLIST_ADD, STUB_REQ_EXEC, STUB_PINT_CTOR, STUB_GET_MODEL, MODEL_SET & ~1,
              STUB_RESUME_PUSH, STUB_BMU_INST, STUB_BMU_VIEW, STUB_BKUP_READ, STUB_BKUP_ATTR):
        mu.hook_add(UC_HOOK_CODE, on_code, begin=a, end=a + 1)

    maps_bytes = (
        f"{OSD_A_VA:08x}-{OSD_A_VA+OSD_SIZE:08x} rw-s 22a80000 00:0f 0 /dev/mem\n"
        f"{OSD_B_VA:08x}-{OSD_B_VA+OSD_SIZE:08x} rw-s 22b16000 00:0f 0 /dev/mem\n"
    ).encode()
    maps_pos = [0]

    # VPH ch53 (panel OSD DMA) register page and an extra OSD buffer (movie-mode emulation, E0869)
    VPH_VA, XOSD_VA, XOSD_PA = 0x52000000, 0x52100000, 0x23400000
    mu.mem_map(VPH_VA, 0x1000)
    mu.mem_map(XOSD_VA, 0x100000)

    def set_ch53(base, lb=0x500, lines=480):
        mu.mem_write(VPH_VA + 0x320, struct.pack("<II", base, lb))
        mu.mem_write(VPH_VA + 0x32C, struct.pack("<I", lines - 1))
    set_ch53(0x22a80000)                      # photo: ch53 scans OSD_A, nothing extra to map
    MMAPS = []
    LOG = []
    CLK = {"ms": 0}  # monotonic clock seen by a7k_now_ms() (C4 long press)

    def on_svc(uc, intno, user_data):
        nr = uc.reg_read(UC_ARM_REG_R7)
        if nr == 5:  # open
            p = uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 64).split(b"\x00")[0].decode()
            if p == "/proc/self/maps":
                maps_pos[0] = 0
                uc.reg_write(UC_ARM_REG_R0, 10)
            else:
                uc.reg_write(UC_ARM_REG_R0, 11)
        elif nr == 3:  # read
            fd = uc.reg_read(UC_ARM_REG_R0)
            buf = uc.reg_read(UC_ARM_REG_R1)
            cnt = uc.reg_read(UC_ARM_REG_R2)
            if fd == 10:
                chunk = maps_bytes[maps_pos[0] : maps_pos[0] + cnt]
                maps_pos[0] += len(chunk)
                uc.mem_write(buf, chunk)
                uc.reg_write(UC_ARM_REG_R0, len(chunk))
            else:
                uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 4:  # write
            if uc.reg_read(UC_ARM_REG_R0) == 11:
                LOG.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2))).decode())
            uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R2))
        elif nr == 192:  # mmap2 of /dev/mem
            pgoff, prot = uc.reg_read(UC_ARM_REG_R5), uc.reg_read(UC_ARM_REG_R2)
            MMAPS.append((pgoff << 12, prot))
            if pgoff == 0xF3441:
                assert prot == 1, "VPH page must be mapped read-only"
                uc.reg_write(UC_ARM_REG_R0, VPH_VA)
            elif pgoff == XOSD_PA >> 12:
                uc.reg_write(UC_ARM_REG_R0, XOSD_VA)
            else:
                uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 263:  # clock_gettime(CLOCK_MONOTONIC): CLK["ms"] as the mod rebuilds it (ns >> 20)
            ms = CLK["ms"]
            uc.mem_write(uc.reg_read(UC_ARM_REG_R1), struct.pack("<II", ms // 1000, (ms % 1000) << 20))
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 6:  # close
            uc.reg_write(UC_ARM_REG_R0, 0)
        else:
            uc.reg_write(UC_ARM_REG_R0, 0)


    # Syscalls of the banner keeper: clone (120), anonymous mmap2 (192, fd=-1), sigprocmask (175),
    # nanosleep (162). clone() returns a fake tid; the test runs the keeper body itself (step K).
    KSTACK = 0x50600000
    mu.mem_map(KSTACK, 0x10000)
    kev = {"clone": [], "sleep": 0, "sigmask": [], "on_sleep": None}

    OSD_GONE = set()          # OSD VAs the "camera" has unmapped (movie round trip)
    OSD_EXTRA = []            # OSD VAs it mapped instead

    def keeper_svc(uc):
        nr = uc.reg_read(UC_ARM_REG_R7)
        if nr == 144:  # msync: 0 if the whole range is a live OSD map, else -ENOMEM
            lo, ln = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
            ok = any(b not in OSD_GONE and b <= lo and lo + ln <= b + 0x100000
                     for b in [OSD_A_VA, OSD_B_VA, XOSD_VA] + OSD_EXTRA)
            uc.reg_write(UC_ARM_REG_R0, 0 if ok else (-12) & 0xffffffff)
            return True
        if nr == 120:
            kev["clone"].append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R4)))
            uc.reg_write(UC_ARM_REG_R0, 4242)
            return True
        if nr == 192 and uc.reg_read(UC_ARM_REG_R4) == 0xFFFFFFFF:
            uc.reg_write(UC_ARM_REG_R0, KSTACK)
            return True
        if nr == 175:
            kev["sigmask"].append((uc.reg_read(UC_ARM_REG_R0), bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R1), 8)),
                                   uc.reg_read(UC_ARM_REG_R3)))
            uc.reg_write(UC_ARM_REG_R0, 0)
            return True
        if nr == 162:
            kev["sleep"] += 1
            if kev["on_sleep"]:
                kev["on_sleep"]()
            uc.reg_write(UC_ARM_REG_R0, 0)
            return True
        return False

    mu.hook_add(UC_HOOK_INTR, lambda uc, i, u: keeper_svc(uc) or on_svc(uc, i, u))

    def call_thumb(entry, r0=0, r1=0, r2=0):
        mu.reg_write(UC_ARM_REG_SP, STACK_TOP)
        mu.reg_write(UC_ARM_REG_LR, LR_SENT | 1)
        mu.reg_write(UC_ARM_REG_R0, r0)
        mu.reg_write(UC_ARM_REG_R1, r1)
        mu.reg_write(UC_ARM_REG_R2, r2)
        mu.emu_start(entry | 1, LR_SENT)
        return mu.reg_read(UC_ARM_REG_R0)

    # 1. Call rl_life(1) -> arms on Classic Chrome (idx=11)
    call_thumb(MOD_BASE + on_off, 1)
    print("After rl_life(1) [Classic Chrome]:")
    for e in recorded_execs:
        print("  requestModelExecute:", e)
    print("  Model->set:", recorded_model_sets)
    assert recorded_execs[0] == ("@M00B", 0x5b, {0x2b4: 0})
    assert recorded_execs[1] == ("@M00B", 0x26, {0x17f: 1, 0x182: 2, 0x185: -1, 0x188: 0})
    assert recorded_execs[2] == ("@M00B", 0x12, {0x136: 1, 0x139: 3, 0x13c: -1})
    assert recorded_model_sets[0] == (0x27, 1)
    assert pp["reads"] == [("read", 0x107031c)], f"PP Off read through Bkup_Read(0x107031c): {pp['reads']}"
    assert (0xF3441000, 1) in MMAPS and not any(pa == XOSD_PA for pa, _ in MMAPS), "photo: ch53 = OSD_A, no extra map"
    print("PP Off -> recipe applied (Bkup_Read 0x107031c = 0); ch53 on OSD_A: nothing extra mapped: OK")

    osd_a_nz = sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0)
    osd_b_nz = sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_B_VA, OSD_SIZE)) if x != 0)
    print(f"  OSD_A non-zero px={osd_a_nz}, OSD_B non-zero px={osd_b_nz}")
    assert osd_a_nz > 5000 and osd_b_nz == osd_a_nz

    # 2. core.bin's own MENU post (0x15010102) -> passes through, stays armed
    EV_BUF = HEAP_BASE + 0x90000
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010102))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 1, "core MENU post must pass through to close menu"
    assert struct.unpack("<I", mu.mem_read(EV_BUF + 4, 4))[0] == 0x15010112, "core post retagged to A7 III MENU"
    # A later 0x15010102 is a real C4 press (preset-key candidate C4 LARGO, HK5); a C4 release whose press was
    # not ours passes untouched
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010101))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 2 and struct.unpack("<I", mu.mem_read(EV_BUF + 4, 4))[0] == 0x15010101, "C4 release untouched"

    # 3. Send KEY_RIGHT_PRESS -> Classic Negative (idx=12: STD, sat=-3, con=+3, sharp=+1, ab=-1, gm=+1 -> -1)
    recorded_execs.clear()
    recorded_model_sets.clear()
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010092))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    print("After KEY_RIGHT [Classic Negative]:", recorded_execs)
    assert recorded_execs[1] == ("@M00B", 0x26, {0x17f: 1, 0x182: 3, 0x185: -3, 0x188: 1})
    assert recorded_execs[2] == ("@M00B", 0x12, {0x136: 1, 0x139: -1, 0x13c: -1})

    # 4. Send KEY_DOWN_PRESS -> jump to next group: Fuji Film (idx=24: Fuji Pro 400H: LIGHT=9, sat=-2, con=-2, sharp=0, ab=-1, gm=+1 -> -1)
    recorded_execs.clear()
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010082))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    print("After KEY_DOWN [Fuji Pro 400H]:", recorded_execs)
    assert recorded_execs[1] == ("@M00B", 0x26, {0x17f: 9, 0x182: -2, 0x185: -2, 0x188: 0})
    assert recorded_execs[2] == ("@M00B", 0x12, {0x136: 1, 0x139: -1, 0x13c: -1})

    # 4b. A key release the mod does not use passes through and keeps it armed
    recorded_execs.clear()
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010051))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 3 and not recorded_execs, "unknown release must pass through"
    assert sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0) > 5000, "release must not lock"
    # 4c. Auto-lock: any other key press (old Enter ID 0x15010052 here) passes through and locks (banner off, look kept)
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010052))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 4 and not recorded_execs, "other key must pass through and not re-apply a recipe"
    assert sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0) == 0, "auto-lock clears the banner"
    assert sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_B_VA, OSD_SIZE)) if x != 0) == 0
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010092))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 5 and not recorded_execs, "after auto-lock, Right must reach the camera"
    # 4d. Mode dial: the position event at arm passes; a changed position or 0x15070050 passes and locks
    def osd_px():
        return sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0)
    call_thumb(MOD_BASE + on_off, 1)
    for ev_id in (0x11012002, 0x11012002):
        mu.mem_write(EV_BUF, struct.pack("<II", 0, ev_id))
        call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 7 and osd_px() > 5000, "same dial position passes and does not lock"
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x11012001))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 8 and osd_px() == 0, "changed dial position passes and auto-locks"
    call_thumb(MOD_BASE + on_off, 1)
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15070050))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 9 and osd_px() == 0, "0x15070050 passes and auto-locks"
    orig_push_calls[:] = orig_push_calls[:3]
    call_thumb(MOD_BASE + on_off, 1)   # re-arm for the Enter test

    # 5. Send KEY_ENTER_PRESS (A7 III 4.04: 0x15010062) -> locks & clears OSD completely
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010062))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    osd_a_after = sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0)
    osd_b_after = sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_B_VA, OSD_SIZE)) if x != 0)
    assert osd_a_after == 0 and osd_b_after == 0, "Banner must clear cleanly on lock"

    # 5b. Enter release after lock is swallowed; a later d-pad press passes through (disarmed)
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010061))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 3, "Enter release after lock must be swallowed"
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010092))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 4, "after lock, Right must reach the camera"

    # 6. Re-arm, then the real MENU key (0x15010112) disarms at once and passes through
    call_thumb(MOD_BASE + on_off, 1)
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010112))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 5, "MENU must pass through"
    assert sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0) == 0
    recorded_execs.clear()
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x15010082))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert len(orig_push_calls) == 6 and not recorded_execs, "after MENU disarm, Down must reach the camera"


    # K. Banner keeper thread: started by on(), redraws only when the camera painted over the banner.
    assert kev["clone"], "earlier on() calls spawned keepers"
    blob = bytes(mu.mem_read(MOD_BASE + csz, 0x1000))
    st = MOD_BASE + csz + blob.find(struct.pack("<I", 0x524C4142))
    mu.mem_write(st + 32, struct.pack("<I", 0))   # the previous keeper exited (it never ran here)
    n0 = len(kev["clone"])
    call_thumb(MOD_BASE + on_off, 1)
    assert len(kev["clone"]) == n0 + 1, "on() must spawn the keeper thread"
    kflags, kstk, kentry = kev["clone"][-1]
    assert kflags == 0x50F00 and KSTACK < kstk <= KSTACK + 0x10000 and kstk % 8 == 0, kev["clone"][-1]
    n1 = len(kev["clone"])
    call_thumb(MOD_BASE + on_off, 1)
    assert len(kev["clone"]) == n1, "no second keeper while one is running"
    assert st >= MOD_BASE + csz and struct.unpack("<I", mu.mem_read(st + 32, 4))[0] == 1, "keeper flag set"
    BX, BY, BW, BH, BORDER = 90, 336, 460, 74, 0x000D   # a7_banner.h card; BORDER = edge-midpoint panel value
    MX, MY = BX + BW // 2, BY + BH // 2

    def px(base, x, y):
        return struct.unpack("<H", mu.mem_read(base + (y * 640 + x) * 2, 2))[0]

    def run_keeper(disarm_after):
        mu.mem_write(st + 4, struct.pack("<I", 1))      # armed
        mu.mem_write(st + 32, struct.pack("<I", 1))     # keeper running (as after spawn)
        kev["sleep"] = 0
        seen = []

        def on_sleep():
            seen.append((px(OSD_A_VA, MX, BY), px(OSD_B_VA, BX + BW - 1, MY), px(OSD_A_VA, 300, 345)))
            if kev["sleep"] >= disarm_after:
                mu.mem_write(st + 4, struct.pack("<I", 0))
        kev["on_sleep"] = on_sleep
        call_thumb(kentry)
        kev["on_sleep"] = None
        assert struct.unpack("<I", mu.mem_read(st + 32, 4))[0] == 0, "keeper clears its flag on exit"
        assert kev["sigmask"][-1] == (0, b"\xff" * 8, 8), "keeper blocks all signals"
        return seen

    # K1: banner intact -> no redraw (a marker inside the banner survives)
    mu.mem_write(OSD_A_VA + (345 * 640 + 300) * 2, struct.pack("<H", 0x1234))
    seen = run_keeper(1)
    assert seen == [(BORDER, BORDER, 0x1234)], f"intact banner must not be redrawn ({seen})"
    # K2: camera repaints the top band of both planes -> redrawn before the next sleep
    for base in (OSD_A_VA, OSD_B_VA):
        for y in range(BY, BY + BH):
            mu.mem_write(base + (y * 640 + BX) * 2, b"\x00" * (BW * 2))
    seen = run_keeper(2)
    assert len(seen) == 2 and all(s[0] == BORDER and s[1] == BORDER and s[2] != 0x1234 for s in seen), seen
    # K4: idle auto-lock: ~10 s (200 keeper ticks) without a d-pad press locks; a d-pad press resets the count
    mu.mem_write(st + 40, struct.pack("<I", 150))
    mu.mem_write(EV_BUF, struct.pack("<II", 0, 0x150100a2))
    mu.mem_write(st + 4, struct.pack("<I", 1))
    call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
    assert struct.unpack("<I", mu.mem_read(st + 40, 4))[0] == 0, "Left press resets the idle count"
    mu.mem_write(st + 40, struct.pack("<I", 197))
    seen = run_keeper(10)
    assert len(seen) == 3, f"keeper locks on the 200th tick ({len(seen)} sleeps)"
    assert struct.unpack("<I", mu.mem_read(st + 4, 4))[0] == 0, "idle auto-lock disarms"
    assert sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(OSD_A_VA, OSD_SIZE)) if x != 0) == 0, "idle auto-lock clears the banner"
    print("Auto-lock (other key press, 10 s idle): OK")
    # K3: off() with the keeper gone returns at once and clears the banner
    recorded_execs.clear(); recorded_model_sets.clear()
    call_thumb(MOD_BASE + off_off, 0)
    assert recorded_execs == [("@M00B", 0x5b, {0x2b4: 0}),
                              ("@M00B", 0x26, {0x17f: 1, 0x182: 0, 0x185: 0, 0x188: 0}),
                              ("@M00B", 0x12, {0x136: 1, 0x139: 0, 0x13c: 0})], f"OFF restores FACTORY (ST): {recorded_execs}"
    assert recorded_model_sets == [(0x27, 1)], "OFF sets DRO Auto"
    print("OFF restores the factory look (Standard 0/0/0, AWB, PE off, DRO Auto): OK")
    assert px(OSD_A_VA, MX, BY) == 0 and px(OSD_B_VA, MX, BY) == 0, "off() clears the banner"
    print("Banner keeper: spawn, no-op when intact, redraw after repaint, exit on disarm: OK")


    # ---------------- E0869: Picture Profile block, preset key, movie OSD plane ----------------
    ST_HK, ST_HKDOWN, ST_AWAY, ST_HKMSG, ST_PPB, ST_PPRAW, ST_APPLIED = (st + o for o in range(564, 592, 4))
    ST_SCAN = st + 592

    def u32(a):
        return struct.unpack("<I", mu.mem_read(a, 4))[0]

    def ev(ev_id):
        """Push one event; True = it reached the camera (original push called)."""
        n = len(orig_push_calls)
        mu.mem_write(EV_BUF, struct.pack("<II", 0, ev_id))
        call_thumb(MOD_BASE + handler_off, 0xdeadbeef, EV_BUF, 1)
        return len(orig_push_calls) == n + 1

    def fresh_on():
        mu.mem_write(st + 32, struct.pack("<I", 0))     # no keeper running
        recorded_execs.clear(); recorded_model_sets.clear(); pp["reads"].clear()
        call_thumb(MOD_BASE + on_off, 1)
        assert ev(0x15010102), "core MENU post passes (retagged)"

    def card_px(base):
        return sum(1 for x in struct.unpack(f"<{OSD_SIZE//2}H", mu.mem_read(base, OSD_SIZE)) if x != 0)

    def caption_rgb():
        """Set of full-coverage caption colours (RGB nibbles) in the caption band of OSD_A."""
        out = set()
        for y in range(BY + 10, BY + 26):
            for x in struct.unpack("<460H", mu.mem_read(OSD_A_VA + (y * 640 + BX) * 2, 920)):
                if (x & 15) == 15:
                    out.add(x >> 4)
        return out

    call_thumb(MOD_BASE + off_off, 0)

    # PP1. PP3 active -> on() applies nothing, red warning card, OFF restores nothing
    pp["value"] = 3
    fresh_on()
    assert not recorded_execs and not recorded_model_sets, f"PP active: nothing applied ({recorded_execs})"
    assert u32(ST_PPB) == 1 and u32(ST_PPRAW) == 3 and u32(ST_APPLIED) == 0
    assert card_px(OSD_A_VA) > 5000, "warning card drawn"
    assert 0xe44 in caption_rgb() and 0xf60 not in caption_rgb(), "red warning caption"
    assert any("pp_block 00000003" in l for l in LOG), LOG[-6:]
    # the warning has no position bar
    assert all(px(OSD_A_VA, x, BY + BH - 13) & 0xFFF0 != 0x3340 for x in range(BX + 40, BX + BW - 40, 7)), "no bar"
    assert not ev(0x15010092), "Right dismisses the warning (swallowed)"
    assert not recorded_execs and u32(st + 4) == 0 and card_px(OSD_A_VA) == 0, "dismissed, nothing applied"
    call_thumb(MOD_BASE + off_off, 0)
    assert not recorded_execs and not recorded_model_sets, "blocked session: OFF does not touch WB/DRO/Style"
    print("PP active -> blocked: nothing applied, red warning card, OFF changes nothing: OK")

    # PP2. Memory-recall rec view (7) reads through Bkup_Read_Setting_Attr(0, 0x1070ee2); PP10 blocks, 0 applies
    pp["view"], pp["value"] = 7, 10
    fresh_on()
    assert pp["reads"] == [("attr", 0x1070ee2)] and not recorded_execs and u32(ST_PPB) == 1
    call_thumb(MOD_BASE + off_off, 0)
    pp["value"] = 11                         # out of 1..10 = Off
    fresh_on()
    assert recorded_execs and u32(ST_PPB) == 0 and u32(ST_APPLIED) == 1, "value 11 is not a PP: applied"
    call_thumb(MOD_BASE + off_off, 0)
    assert recorded_execs[-1][1] == 0x12, "applied session: OFF restores the factory look"
    pp["view"], pp["value"] = 2, 0
    print("PP read: attr path for rec views 7/19/20, PP1..PP10 block, anything else applies: OK")

    # HK1. Preset key (default C1) reopens the carousel from live view without applying anything
    fresh_on()
    assert ev(0x15010062) is False and u32(st + 4) == 0, "Center locks"
    assert not ev(0x15010061), "Center release swallowed"
    assert u32(ST_HK) == 0, "never set = default (C4 LARGO, HK5)"
    mu.mem_write(ST_HK, struct.pack("<I", 2))           # these cases use C1 (stored 2)
    recorded_execs.clear()
    assert not ev(0x150102e2), "C1 press swallowed"
    assert u32(st + 4) == 1 and card_px(OSD_A_VA) > 5000 and not recorded_execs, "carousel reopened, nothing applied"
    assert 0xf60 in caption_rgb(), "orange picker caption"
    assert any(l.startswith("hk_open 150102e2") for l in LOG), LOG[-4:]
    assert not ev(0x150103a2) and u32(st + 4) == 1, "C1's second id is the same press: swallowed, stays open"
    assert not ev(0x150102e1) and not ev(0x150103a1) and u32(ST_HKDOWN) == 0, "both C1 releases swallowed"
    assert not ev(0x15010092) and recorded_execs, "Right in the reopened carousel applies the next recipe"
    assert not ev(0x150102e2) and u32(st + 4) == 0 and card_px(OSD_A_VA) == 0, "C1 again closes (like Center)"
    assert not ev(0x150103a2) and not ev(0x150102e1) and not ev(0x150103a1)
    assert ev(0x15010092), "closed: Right reaches the camera"
    print("Preset key C1: reopens, second id/releases swallowed, closes, d-pad free after: OK")

    # HK2. In the open carousel C2 becomes the preset key (caption), then C1 is stock again and C2 reopens
    assert not ev(0x150102e2) and u32(st + 4) == 1
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert not ev(0x150103b2) and u32(ST_HK) == 3 and u32(ST_HKMSG) == 1 and u32(st + 4) == 1, "C2 assigned"
    assert not ev(0x150103b1)
    assert any(l.startswith("hk_set 00000002") for l in LOG)
    assert not ev(0x15010062) and u32(st + 4) == 0
    ev(0x15010061)
    assert ev(0x150102e2) and ev(0x150102e1), "C1 is no longer the preset key: reaches the camera"
    assert not ev(0x150103b2) and u32(st + 4) == 1, "C2 reopens"
    assert not ev(0x150103b1)
    # Fn in the carousel = preset key OFF; then C2 is stock again
    assert not ev(0x15010122) and u32(ST_HK) == 1 and u32(st + 4) == 1, "Fn sets OFF, carousel stays open"
    assert not ev(0x15010121)
    assert not ev(0x15010062); ev(0x15010061)
    assert ev(0x150103b2) and ev(0x150103b1) and u32(st + 4) == 0, "preset key OFF: C2 reaches the camera"
    mu.mem_write(ST_HK, struct.pack("<I", 2))           # back to C1
    print("Preset key setting in the carousel: C2 assigned, C1 freed, Fn -> OFF: OK")

    # HK3. Away from live view: after MENU (or Fn/Playback) the preset key is stock until a shutter press
    assert ev(0x15010112), "MENU passes"
    assert ev(0x150102e2) and u32(st + 4) == 0, "in MENU the preset key reaches the camera"
    ev(0x150102e1); ev(0x150103a2); ev(0x150103a1)
    assert ev(0x15010022), "half-press passes and marks live view"
    assert not ev(0x150102e2) and u32(st + 4) == 1, "back in live view: C1 reopens"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert ev(0x15010112) and u32(st + 4) == 0, "MENU disarms and passes"
    assert ev(0x150102e2), "MENU opened from the carousel: preset key is stock there"
    ev(0x150102e1); ev(0x150103a2); ev(0x150103a1)
    assert ev(0x15010112), "MENU closes the menu"
    assert not ev(0x150102e2) and u32(st + 4) == 1, "MENU toggled back: C1 reopens"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert not ev(0x15010062); ev(0x15010061)
    assert not ev(0x150102e2) and u32(st + 4) == 1
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert ev(0x150100f2) and u32(st + 4) == 0, "Playback while open: auto-locks and passes"
    assert ev(0x150102e2) and ev(0x150102e1), "in playback the preset key is stock"
    ev(0x150103a2); ev(0x150103a1)
    assert ev(0x150100f2), "Playback again returns to shooting"
    assert not ev(0x150102e2) and u32(st + 4) == 1, "back in live view: C1 reopens"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert not ev(0x15010062); ev(0x15010061)
    print("Preset key is stock inside MENU / playback; a shutter press or the second MENU/Playback press re-enables it: OK")

    # HK4. Preset key with a Picture Profile active -> warning card instead of the carousel
    pp["value"] = 1
    recorded_execs.clear()
    assert not ev(0x150102e2) and u32(st + 4) == 1 and u32(ST_PPB) == 1 and not recorded_execs
    assert any(l.startswith("hk_open_pp") for l in LOG)
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert not ev(0x15010092) and not recorded_execs and u32(st + 4) == 0, "d-pad only dismisses it"
    pp["value"] = 0
    print("Preset key under a Picture Profile: warning card, nothing applied: OK")
    call_thumb(MOD_BASE + off_off, 0)

    # HK5. Preset key C4 LARGO (stored 7): the press reaches the camera, the release opens after 600 ms
    ST_C4DOWN, ST_C4T0 = ST_SCAN + 44, ST_SCAN + 48
    mu.mem_write(ST_HK, struct.pack("<I", 7))
    fresh_on()
    assert u32(ST_HK) == 7, "C4 at ON is the core post, not a preset-key choice"
    assert not ev(0x15010062) and u32(st + 4) == 0, "Center locks"
    ev(0x15010061)
    recorded_execs.clear()
    CLK["ms"] = 10000
    assert ev(0x15010102) and u32(ST_C4DOWN) == 1 and u32(st + 4) == 0, "C4 press reaches the camera"
    CLK["ms"] = 10250
    assert ev(0x15010101) and u32(ST_C4DOWN) == 0 and u32(st + 4) == 0, "short C4: stock, no carousel"
    CLK["ms"] = 20000
    assert ev(0x15010102)
    CLK["ms"] = 20300
    assert ev(0x15010102) and u32(ST_C4T0) == 20000, "a repeated press keeps the first time"
    CLK["ms"] = 20700
    assert not ev(0x15010101) and u32(st + 4) == 1, "held 700 ms: the release opens the carousel"
    assert card_px(OSD_A_VA) > 5000 and not recorded_execs, "reopen applies nothing"
    assert any(l.startswith("hk_open 15010101") for l in LOG), LOG[-4:]
    assert not ev(0x15010102) and u32(st + 4) == 0 and card_px(OSD_A_VA) == 0, "C4 in the carousel closes it"
    assert not ev(0x15010101), "its release is swallowed"
    CLK["ms"] = 30000
    assert ev(0x15010102)
    assert ev(0x15010092), "another key while C4 is down passes"
    CLK["ms"] = 31000
    assert ev(0x15010101) and u32(st + 4) == 0, "another key in between cancels the hold"
    assert ev(0x150102e2) and ev(0x150102e1), "C1 is stock while C4 LARGO is the preset key"
    ev(0x150103a2); ev(0x150103a1)
    assert ev(0x15010112), "MENU passes"
    CLK["ms"] = 40000
    assert ev(0x15010102)
    CLK["ms"] = 41000
    assert ev(0x15010101) and u32(st + 4) == 0, "in MENU a long C4 stays stock"
    assert ev(0x15010022), "half-press: back in live view"
    mu.mem_write(ST_HK, struct.pack("<I", 2))
    assert not ev(0x150102e2) and u32(st + 4) == 1
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert not ev(0x15010102) and u32(ST_HK) == 7 and u32(ST_HKMSG) == 1 and u32(st + 4) == 1, "C4 -> C4 LARGO"
    assert not ev(0x15010101)
    assert any(l.startswith("hk_set 00000006") for l in LOG)
    assert not ev(0x15010062) and u32(st + 4) == 0
    ev(0x15010061)
    CLK["ms"] = 50000
    ev(0x15010102)
    CLK["ms"] = 50650
    assert not ev(0x15010101) and u32(st + 4) == 1, "C4 LARGO reopens"
    assert not ev(0x15010062); ev(0x15010061)
    call_thumb(MOD_BASE + off_off, 0)
    print("C4 long press: short = stock, 600 ms = carousel, C4 closes, cancel, MENU stock, set: OK")

    # HK6. Default preset key = C1 DOBLE: 1st press stock, 2nd within 600 ms -> half-press + carousel
    ST_C1PH = ST_SCAN + 52
    evid = lambda: struct.unpack("<I", mu.mem_read(EV_BUF + 4, 4))[0]
    mu.mem_write(ST_HK, struct.pack("<I", 0))
    fresh_on()
    assert not ev(0x15010062) and u32(st + 4) == 0
    ev(0x15010061)
    CLK["ms"] = 10000
    assert ev(0x150102e2) and evid() == 0x150102e2 and ev(0x150103a2), "1st C1 press reaches the camera"
    CLK["ms"] = 10150
    assert ev(0x150102e1) and ev(0x150103a1) and u32(st + 4) == 0, "1st release stock, no carousel"
    CLK["ms"] = 10400
    assert ev(0x150102e2) and evid() == 0x15010022, "2nd press passes as a shutter half-press"
    assert u32(st + 4) == 1 and card_px(OSD_A_VA) > 5000, "and the carousel opens"
    assert any(l.startswith("c1_double") for l in LOG)
    for e in (0x11012001, 0x11012008, 0x11012009):   # QEMU p28f: leaving the Fn menu
        assert ev(e) and u32(st + 4) == 1, f"screen-return {e:#x} within the grace: not a dial turn"
    assert not ev(0x150103a2), "2nd press, other id swallowed"
    CLK["ms"] = 10500
    assert ev(0x150102e1) and evid() == 0x15010021, "its first release passes as the half-press release"
    assert not ev(0x150103a1) and u32(ST_C1PH) == 0, "last release swallowed, idle again"
    assert u32(st + 4) == 1
    assert not ev(0x150102e2) and u32(st + 4) == 0 and card_px(OSD_A_VA) == 0, "one C1 in the carousel closes it"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        assert not ev(e)
    CLK["ms"] = 20000
    for e in (0x150102e2, 0x150103a2, 0x150102e1, 0x150103a1):
        assert ev(e)
    CLK["ms"] = 21000
    assert ev(0x150102e2) and evid() == 0x150102e2 and u32(st + 4) == 0, "too slow: a new 1st press"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        assert ev(e)
    CLK["ms"] = 30000
    for e in (0x150102e2, 0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert ev(0x15010092), "another key in between passes"
    CLK["ms"] = 30200
    assert ev(0x150102e2) and evid() == 0x150102e2 and u32(st + 4) == 0, "and cancels the double press"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert ev(0x15010112), "MENU passes"
    CLK["ms"] = 40000
    for e in (0x150102e2, 0x150103a2, 0x150102e1, 0x150103a1):
        assert ev(e)
    CLK["ms"] = 40200
    assert ev(0x150102e2) and evid() == 0x150102e2 and u32(st + 4) == 0, "in MENU C1 twice stays stock"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        ev(e)
    assert ev(0x15010022), "half-press: back in live view"
    mu.mem_write(ST_HK, struct.pack("<I", 3))       # C2, then C1 chosen in the carousel = C1 DOBLE
    assert not ev(0x150103b2) and u32(st + 4) == 1
    assert not ev(0x150103b1)
    assert not ev(0x150102e2) and u32(ST_HK) == 8 and u32(st + 4) == 1, "C1 in the carousel -> C1 DOBLE"
    for e in (0x150103a2, 0x150102e1, 0x150103a1):
        assert not ev(e)
    assert any(l.startswith("hk_set 00000007") for l in LOG)
    assert not ev(0x15010092) and u32(st + 4) == 1, "carousel open, grace long over"
    assert ev(0x11012003) and u32(st + 4) == 1, "first 0x11012xxx after a reopen is the baseline"
    assert ev(0x11012004) and u32(st + 4) == 0, "outside the grace a different 0x11012xxx locks (dial)"
    call_thumb(MOD_BASE + off_off, 0)
    print("C1 double press (default): 1st stock, 2nd = half-press + carousel, slow/cancel/MENU stock, set: OK")

    # MV1. Movie-mode OSD emulation: ch53 scans another 640x480 buffer -> mapped and drawn there too
    mu.mem_write(XOSD_VA, b"\x00" * OSD_SIZE)
    set_ch53(XOSD_PA)
    fresh_on()
    assert any(pa == XOSD_PA and prot == 3 for pa, prot in MMAPS), "extra plane mapped RW"
    assert any(l.startswith("osd53_map 23400000") for l in LOG), LOG[-8:]
    assert card_px(XOSD_VA) > 5000 and card_px(XOSD_VA) == card_px(OSD_A_VA), "banner on the scanned movie plane"
    assert not ev(0x15010062) and card_px(XOSD_VA) == 0, "lock clears it there too"
    ev(0x15010061)
    call_thumb(MOD_BASE + off_off, 0)
    # MV2. Other geometry (e.g. 640x360) -> logged only, never written
    XO2 = 0x23500000
    set_ch53(XO2, lb=0x500, lines=360)
    n_maps = len(MMAPS)
    fresh_on()
    assert not any(pa == XO2 for pa, _ in MMAPS[n_maps:]), "unverified geometry: not mapped"
    assert any(l.startswith("osd53_geom 050000167") or l.startswith("osd53_geom 05000167") for l in LOG), LOG[-8:]
    call_thumb(MOD_BASE + off_off, 0)
    # MV3. The movie plane is drawn only while scanned: 40 polls after ch53 left it, the keeper skips it
    set_ch53(XOSD_PA)
    fresh_on()
    set_ch53(0x22a80000)
    tick0 = u32(ST_SCAN + 32)
    mu.mem_write(ST_SCAN + 32, struct.pack("<I", tick0 + 45))     # 45 polls later
    mu.mem_write(XOSD_VA, b"\x00" * OSD_SIZE)
    assert not ev(0x15010092), "Right while armed redraws"
    assert card_px(XOSD_VA) == 0 and card_px(OSD_A_VA) > 5000, "stale movie plane not written"
    assert not ev(0x15010062); ev(0x15010061)
    call_thumb(MOD_BASE + off_off, 0)
    set_ch53(0x22a80000)
    print("Movie OSD plane via VPH ch53: mapped + drawn when 640x480, logged only otherwise, skipped when stale: OK")

    print("\nALL UNICORN TESTS PASSED! RecipeLab.mod verified end-to-end.")

if __name__ == "__main__":
    main()
