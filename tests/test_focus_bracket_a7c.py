"""Offline verification of mods/focus_bracket_a7c/FocusBracket.mod (SMOD v2 + BUS1 v3).

Checks:
1. SMOD v2 header, FNV-1a checksum, RLC1 relocation table, SMNU trailer, and README SHA-256.
2. Unicorn ARM Thumb execution of the WriteStillComp hook + trampoline at a non-reference base:
   AAPCS 8-byte stack alignment across bl fb_mark_saved, save_seq increment, and exact
   register/stack state at the resume target (libObj + 0x90be34).
3. Unicorn execution of fb_on / BUS1 ev+ui_drain / fb_worker / fb_off against stubbed
   libObj.so PLT+Thumb functions, a fabricated /proc/self/maps (svc emulation), fake
   ShimState and MlBusApi: capture_owner arm, S2-triggered worker, save synchronization,
   Exp Smooth setAel marshaling on ui_drain, pthread_create failure recovery, capture-busy
   refusal, and bounded fb_off join/detach under a mid-sequence toggle race.
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import (
    SMOD_V2_FLAG_RELOC,
    SMOD_V2_FLAG_SUBMENU,
    fnv1a_32,
    parse_smod,
)

ROOT = Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / "mods" / "focus_bracket_a7c"
MOD_PATH = MOD_DIR / "FocusBracket.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

LIBOBJ_REF_BASE = 0x05D18000
LIBOBJ_RUN_BASE = 0x40000000
VIEW_RUN_BASE = 0x48000000
TESTCMD_RUN_BASE = 0x30000000
SHIM_BASE = 0x31000000
BUS_BASE = 0x32000000
STUB_BASE = 0x33000000
OSD_A_RUN = 0x34000000
OSD_B_RUN = 0x35000000
MOD_BASE = 0x50000000
STACK_TOP = 0x60010000
EVTMGR_OBJ = 0x70002000
CAM_OBJ = 0x70001000

OFF_GET_OBJ_HANDLE = 0x003C786E
OFF_OBJMSG_CTOR = 0x0010B304
OFF_OBJMSG_DTOR = 0x0010AAE4
OFF_OBJMSG_ADDPARAM = 0x0010E404
OFF_PARAM_INT_CTOR = 0x0010BE84
OFF_PARAM_INT_DTOR = 0x0010A424
OFF_ISSUE_CMD_SYNC = 0x0010BA48
OFF_PTHREAD_CREATE = 0x0010C600
OFF_PTHREAD_DETACH = 0x00109FEC
OFF_PTHREAD_JOIN = 0x00109CA8
OFF_USLEEP = 0x0010FB50
OFF_ZNWJ = 0x00108C44
OFF_G_PEVTMGR = 0x0148D210
OFF_EVENT_CTOR = 0x008A02E8
OFF_EVENT_PUSH = 0x008A1894
OFF_WRITE_STILL = 0x0090BE24
OFF_WRITE_STILL_RESUME = 0x0090BE34
OFF_WRITE_STILL_R1_RESOLVED = 0x010504B0
OFF_SET_AEL = 0x0049F638

LIBOBJ_REF_HOOK = LIBOBJ_REF_BASE + OFF_WRITE_STILL

# fb_state field offsets (must match focus_bracket.c struct fb_state)
ST_CFG = 0
ST_LIBOBJ_BASE = 8
ST_VIEW_BASE = 12
ST_BUS_VA = 16
ST_EV_H = 28
ST_ARMED = 40
ST_RUNNING = 44
ST_WORKER_ACTIVE = 48
ST_SAVE_SEQ = 52
ST_SHOTS_DONE = 56
ST_GEN = 64
ST_PENDING_AEL = 68
ST_APPLIED_AEL = 72
ST_WORKER_TID = 76
ST_CAPTURE_HELD = 80
ST_LAST_ERR = 92

FAKE_MAPS = (
    f"{TESTCMD_RUN_BASE:08x}-{TESTCMD_RUN_BASE + 0x3000:08x} r-xp 00000000 00:00 0 /usr/lib/libtestcmd.so\n"
    f"{LIBOBJ_RUN_BASE:08x}-{LIBOBJ_RUN_BASE + 0x1500000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
    f"{VIEW_RUN_BASE:08x}-{VIEW_RUN_BASE + 0x500000:08x} r-xp 00000000 00:00 0 /usr/lib/viewUnified2.so\n"
    f"{OSD_A_RUN:08x}-{OSD_A_RUN + 0x100000:08x} rw-p 22ab2000 00:00 0 /dev/osd_a\n"
    f"{OSD_B_RUN:08x}-{OSD_B_RUN + 0x100000:08x} rw-p 22b48000 00:00 0 /dev/osd_b\n"
).encode()


def _int8(v: int) -> int:
    v &= 0xFF
    return v - 256 if v & 0x80 else v


def _parse_rlc1_and_smnu(raw: bytes):
    mod = parse_smod(raw)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    hdr_end = 68 + n_hooks * 40
    code = raw[hdr_end : hdr_end + code_len]
    off = hdr_end + code_len
    libs = []
    relocs = []
    if mod.flags & SMOD_V2_FLAG_RELOC:
        rmagic, n_libs, n_rel = struct.unpack_from("<IHH", raw, off)
        assert rmagic == 0x31434C52
        off += 8
        for _ in range(n_libs):
            lo, hi, lname = struct.unpack_from("<II24s", raw, off)
            libs.append((lo, hi, lname.rstrip(b"\x00").decode("ascii")))
            off += 32
        relocs = list(struct.unpack_from(f"<{n_rel}I", raw, off))
        off += 4 * n_rel
        rcrc, = struct.unpack_from("<I", raw, off)
        assert rcrc == fnv1a_32(raw[hdr_end + code_len : off])
        off += 4
    smnu = None
    if mod.flags & SMOD_V2_FLAG_SUBMENU:
        smagic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, off)
        assert smagic == 0x554E4D53
        smnu = (n_items, bss_off, cfg_off)
    return mod, code, on_off, off_off, libs, relocs, smnu


def _load_and_relocate(raw: bytes, libobj_base: int, mod_base: int):
    mod, code_bytes, on_off, off_off, libs, relocs, smnu = _parse_rlc1_and_smnu(raw)
    code = bytearray(code_bytes)
    bias = libobj_base - LIBOBJ_REF_BASE
    for r in relocs:
        ro = r & 0xFFFFFF
        val, = struct.unpack_from("<I", code, ro)
        struct.pack_into("<I", code, ro, (val + bias) & 0xFFFFFFFF)
    return mod, bytes(code), on_off, off_off, smnu


class TestFocusBracketA7CFormat(unittest.TestCase):
    def test_smod_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, libs, relocs, smnu = _parse_rlc1_and_smnu(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "Focus Bracket")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_RELOC | SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.bss_size, 96)
        self.assertEqual(len(mod.hooks), 1)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        self.assertEqual(int(mod.hooks[0]["target"], 16), LIBOBJ_REF_HOOK)
        self.assertEqual(mod.hooks[0]["orig_hex"], "2de9f04f0d46f5498fb00446")
        self.assertTrue(any(lo == LIBOBJ_REF_BASE for lo, _, _ in libs), libs)
        self.assertGreaterEqual(len(relocs), 2)
        self.assertIsNotNone(smnu)
        self.assertEqual(smnu[0], 6)
        self.assertEqual(smnu[1], 0)
        self.assertTrue(smnu[2] & 1)

        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m, "README.md missing SHA-256 line")
        self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestFocusBracketA7CUnicorn(unittest.TestCase):
    # stub slots in STUB_BASE page (each 16 B, Thumb bx lr)
    ST_EV_SUB = STUB_BASE + 0x000
    ST_RENDER_SUB = STUB_BASE + 0x010
    ST_UI_DRAIN_REG = STUB_BASE + 0x020
    ST_CAPTURE_ACQ = STUB_BASE + 0x030
    ST_CAPTURE_REL = STUB_BASE + 0x040
    ST_CLEANUP = STUB_BASE + 0x050

    def _new_emu(self):
        raw = MOD_PATH.read_bytes()
        mod, reloc_code, on_off, off_off, smnu = _load_and_relocate(raw, LIBOBJ_RUN_BASE, MOD_BASE)
        bss_base = MOD_BASE + len(reloc_code)

        emu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        emu.mem_map(LIBOBJ_RUN_BASE, 0x01500000)
        emu.mem_map(VIEW_RUN_BASE, 0x00500000)
        emu.mem_map(TESTCMD_RUN_BASE, 0x00004000)
        emu.mem_map(SHIM_BASE, 0x00001000)
        emu.mem_map(BUS_BASE, 0x00001000)
        emu.mem_map(STUB_BASE, 0x00001000)
        emu.mem_map(OSD_A_RUN, 0x00100000)
        emu.mem_map(OSD_B_RUN, 0x00100000)
        emu.mem_map(MOD_BASE, 0x10000)
        emu.mem_map(STACK_TOP - 0x10000, 0x10000)
        emu.mem_map(0x70000000, 0x10000)

        # stub slots: bx lr
        for slot in (0x000, 0x010, 0x020, 0x030, 0x040, 0x050):
            emu.mem_write(STUB_BASE + slot, b"\x70\x47")

        # ShimState + BUS1 api
        emu.mem_write(TESTCMD_RUN_BASE + 0x2800, struct.pack("<I", SHIM_BASE))
        emu.mem_write(SHIM_BASE + 0x00, struct.pack("<I", 0x4853324D))  # M2SH
        emu.mem_write(SHIM_BASE + 0x34, struct.pack("<I", 0x31535542))  # BUS1
        emu.mem_write(SHIM_BASE + 0x38, struct.pack("<I", BUS_BASE))
        emu.mem_write(BUS_BASE + 0x00, struct.pack("<I", 0x31535542))
        emu.mem_write(BUS_BASE + 0x04, struct.pack("<I", 3))  # version 3
        emu.mem_write(BUS_BASE + 0x08, struct.pack("<I", 0xFFFFFFFF))  # caps
        emu.mem_write(BUS_BASE + 0x10, struct.pack("<I", self.ST_EV_SUB | 1))
        emu.mem_write(BUS_BASE + 0x1C, struct.pack("<I", self.ST_RENDER_SUB | 1))
        emu.mem_write(BUS_BASE + 0x54, struct.pack("<I", self.ST_CLEANUP | 1))
        emu.mem_write(BUS_BASE + 0x58, struct.pack("<I", self.ST_UI_DRAIN_REG | 1))
        emu.mem_write(BUS_BASE + 0x7C, struct.pack("<I", self.ST_CAPTURE_ACQ | 1))
        emu.mem_write(BUS_BASE + 0x80, struct.pack("<I", self.ST_CAPTURE_REL | 1))

        emu.mem_write(MOD_BASE, reloc_code)
        emu.mem_write(bss_base, b"\x00" * mod.bss_size)
        emu.mem_write(LIBOBJ_RUN_BASE + OFF_G_PEVTMGR, struct.pack("<I", EVTMGR_OBJ))

        hk = mod.hooks[0]
        target = LIBOBJ_RUN_BASE + OFF_WRITE_STILL
        emu.mem_write(target, bytes.fromhex(hk["orig_hex"]))
        patch = bytearray.fromhex(hk["tmpl_hex"])
        fix = hk["fixup"]
        struct.pack_into("<I", patch, fix, MOD_BASE + struct.unpack_from("<I", patch, fix)[0])
        emu.mem_write(target, bytes(patch))

        emu.mem_write(LIBOBJ_RUN_BASE + OFF_WRITE_STILL_RESUME, b"\x70\x47")
        emu.mem_write(MOD_BASE + 0xF000, b"\x00\xbf\x00\xbf")
        return emu, mod, reloc_code, on_off, off_off, bss_base

    def _call_thumb(self, emu, addr: int, r0: int = 0, sp: int = STACK_TOP):
        ret = MOD_BASE + 0xF000
        emu.reg_write(A.UC_ARM_REG_SP, sp)
        emu.reg_write(A.UC_ARM_REG_LR, ret | 1)
        emu.reg_write(A.UC_ARM_REG_R0, r0)
        emu.emu_start(addr | 1, ret)

    def _state_u32(self, emu, bss_base, off):
        return struct.unpack("<I", emu.mem_read(bss_base + off, 4))[0]

    def test_write_still_hook_alignment_and_resume_state(self):
        emu, mod, _, _, _, _ = self._new_emu()
        sp0 = STACK_TOP - 0x100
        emu.reg_write(A.UC_ARM_REG_SP, sp0)
        emu.reg_write(A.UC_ARM_REG_R0, 0x12345678)
        emu.reg_write(A.UC_ARM_REG_R1, 0xABCDEF01)
        emu.reg_write(A.UC_ARM_REG_LR, (MOD_BASE + 0xF000) | 1)

        mark_saved_sps = []
        hk = mod.hooks[0]
        patch = bytes.fromhex(hk["tmpl_hex"])
        hook_addr = MOD_BASE + struct.unpack_from("<I", patch, hk["fixup"])[0]
        bl_pc = (hook_addr & ~1) + 4

        def check_bl(u, addr, size, _):
            if addr == bl_pc:
                mark_saved_sps.append(u.reg_read(A.UC_ARM_REG_SP))

        h1 = emu.hook_add(uc.UC_HOOK_CODE, check_bl, begin=bl_pc, end=bl_pc + 4)
        emu.emu_start((LIBOBJ_RUN_BASE + OFF_WRITE_STILL) | 1, LIBOBJ_RUN_BASE + OFF_WRITE_STILL_RESUME)
        emu.hook_del(h1)

        self.assertEqual(len(mark_saved_sps), 1)
        self.assertEqual(mark_saved_sps[0] % 8, 0, "SP must be 8-byte aligned across bl fb_mark_saved")
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_R0), 0x12345678)
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_R4), 0x12345678)
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_R5), 0xABCDEF01)
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_R1), LIBOBJ_RUN_BASE + OFF_WRITE_STILL_R1_RESOLVED)
        expected_sp = sp0 - 36 - 60  # stmdb {r4-r11, lr} (36) + sub sp, #60
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_SP), expected_sp)
        self.assertEqual(emu.reg_read(A.UC_ARM_REG_R7), expected_sp + 16)

    def _run_scenario(self, cfg_bytes, fail_pthread=False, race_toggle=False,
                      capture_busy=False, exp_smooth_drain=False):
        emu, mod, reloc_code, on_off, off_off, bss_base = self._new_emu()
        emu.mem_write(bss_base + ST_CFG, cfg_bytes)

        rec = {
            "ev_sub": [], "render_sub": [], "drain_reg": [], "capture_acq": [],
            "capture_rel": [], "cleanup": [], "events": [], "steps": [],
            "created": [], "detached": [], "joined": [], "ael": [],
        }
        param_ints = {}
        next_ev = [0x70003000]
        next_tid = [100]
        maps_cursor = [0]
        raced = [False]
        on_rc = []

        stubs = {
            LIBOBJ_RUN_BASE + OFF_PTHREAD_CREATE: "pthread_create",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_DETACH: "pthread_detach",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_JOIN: "pthread_join",
            LIBOBJ_RUN_BASE + OFF_GET_OBJ_HANDLE: "get_obj_handle",
            LIBOBJ_RUN_BASE + OFF_OBJMSG_CTOR: "objmsg_ctor",
            LIBOBJ_RUN_BASE + OFF_OBJMSG_DTOR: "objmsg_dtor",
            LIBOBJ_RUN_BASE + OFF_OBJMSG_ADDPARAM: "objmsg_addparam",
            LIBOBJ_RUN_BASE + OFF_PARAM_INT_CTOR: "param_int_ctor",
            LIBOBJ_RUN_BASE + OFF_PARAM_INT_DTOR: "param_int_dtor",
            LIBOBJ_RUN_BASE + OFF_ISSUE_CMD_SYNC: "issue_cmd_sync",
            LIBOBJ_RUN_BASE + OFF_USLEEP: "usleep",
            LIBOBJ_RUN_BASE + OFF_ZNWJ: "znwj",
            LIBOBJ_RUN_BASE + OFF_EVENT_CTOR: "event_ctor",
            LIBOBJ_RUN_BASE + OFF_EVENT_PUSH: "event_push",
            VIEW_RUN_BASE + OFF_SET_AEL: "set_ael",
            self.ST_EV_SUB: "bus_ev_subscribe",
            self.ST_RENDER_SUB: "bus_render_subscribe",
            self.ST_UI_DRAIN_REG: "bus_ui_drain_register",
            self.ST_CAPTURE_ACQ: "bus_capture_acquire",
            self.ST_CAPTURE_REL: "bus_capture_release",
            self.ST_CLEANUP: "bus_cleanup_owner",
        }
        thumb_stubs = {
            LIBOBJ_RUN_BASE + OFF_GET_OBJ_HANDLE,
            LIBOBJ_RUN_BASE + OFF_EVENT_CTOR,
            LIBOBJ_RUN_BASE + OFF_EVENT_PUSH,
            VIEW_RUN_BASE + OFF_SET_AEL,
            self.ST_EV_SUB, self.ST_RENDER_SUB, self.ST_UI_DRAIN_REG,
            self.ST_CAPTURE_ACQ, self.ST_CAPTURE_REL, self.ST_CLEANUP,
        }
        for addr in stubs:
            if addr not in thumb_stubs:
                emu.mem_write(addr, b"\x1e\xff\x2f\xe1")  # ARM bx lr
            elif (LIBOBJ_RUN_BASE <= addr < LIBOBJ_RUN_BASE + 0x1500000) or \
                    (VIEW_RUN_BASE <= addr < VIEW_RUN_BASE + 0x500000):
                emu.mem_write(addr, b"\x70\x47")  # Thumb bx lr

        regs = (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3,
                A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R7, A.UC_ARM_REG_SP, A.UC_ARM_REG_LR)

        def save_regs(u):
            return [u.reg_read(r) for r in regs]

        def restore_regs(u, saved):
            for reg, val in zip(regs, saved):
                u.reg_write(reg, val)

        def fire_write_still(u):
            u.reg_write(A.UC_ARM_REG_LR, (LIBOBJ_RUN_BASE + OFF_WRITE_STILL_RESUME) | 1)
            u.emu_start((LIBOBJ_RUN_BASE + OFF_WRITE_STILL) | 1, LIBOBJ_RUN_BASE + OFF_WRITE_STILL_RESUME)

        def call_drain(u):
            if rec["drain_reg"]:
                cb = rec["drain_reg"][0][1]
                u.reg_write(A.UC_ARM_REG_LR, (MOD_BASE + 0xF000) | 1)
                u.emu_start(cb | 1, MOD_BASE + 0xF000)

        def on_stub(u, addr, size, _):
            name = stubs.get(addr)
            if not name:
                return
            r0 = u.reg_read(A.UC_ARM_REG_R0)
            r1 = u.reg_read(A.UC_ARM_REG_R1)
            r2 = u.reg_read(A.UC_ARM_REG_R2)
            r3 = u.reg_read(A.UC_ARM_REG_R3)
            if name == "pthread_create":
                if fail_pthread:
                    u.reg_write(A.UC_ARM_REG_R0, 11)
                    return
                tid = next_tid[0]
                next_tid[0] += 1
                u.mem_write(r0, struct.pack("<I", tid))
                rec["created"].append((tid, r2))
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "pthread_detach":
                rec["detached"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "pthread_join":
                rec["joined"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "get_obj_handle":
                u.reg_write(A.UC_ARM_REG_R0, CAM_OBJ if r0 == 8 else 0)
            elif name == "param_int_ctor":
                param_ints[r0] = r1
            elif name == "objmsg_addparam":
                if r1 == 0x9C40:
                    param_ints[r0] = param_ints.get(r2)
            elif name == "issue_cmd_sync":
                rec["steps"].append(param_ints.get(r1))
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "znwj":
                ev = next_ev[0]
                next_ev[0] += 0x40
                u.reg_write(A.UC_ARM_REG_R0, ev)
            elif name == "event_ctor":
                param_ints[r0] = r1
            elif name == "event_push":
                rec["events"].append(param_ints.get(r1))
            elif name == "set_ael":
                rec["ael"].append(r0)
            elif name == "bus_ev_subscribe":
                rec["ev_sub"].append((r0, _int8(r1), r2))
                u.reg_write(A.UC_ARM_REG_R0, 11)
            elif name == "bus_render_subscribe":
                rec["render_sub"].append((r0, r1, _int8(r2), r3))
                u.reg_write(A.UC_ARM_REG_R0, 13)
            elif name == "bus_ui_drain_register":
                rec["drain_reg"].append((r0, r1))
                u.reg_write(A.UC_ARM_REG_R0, 12)
            elif name == "bus_capture_acquire":
                rec["capture_acq"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0 if capture_busy else 1)
            elif name == "bus_capture_release":
                rec["capture_rel"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "bus_cleanup_owner":
                rec["cleanup"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "usleep":
                if r0 == 100000:
                    if race_toggle and not raced[0]:
                        raced[0] = True
                        saved = save_regs(u)
                        u.reg_write(A.UC_ARM_REG_R0, 0)
                        u.reg_write(A.UC_ARM_REG_LR, (MOD_BASE + 0xF000) | 1)
                        u.emu_start((MOD_BASE + off_off) | 1, MOD_BASE + 0xF000)
                        u.reg_write(A.UC_ARM_REG_R0, 1)
                        u.reg_write(A.UC_ARM_REG_LR, (MOD_BASE + 0xF000) | 1)
                        u.emu_start((MOD_BASE + on_off) | 1, MOD_BASE + 0xF000)
                        restore_regs(u, saved)
                        fire_write_still(u)
                        restore_regs(u, saved)
                    else:
                        saved = save_regs(u)
                        fire_write_still(u)
                        restore_regs(u, saved)
                        if exp_smooth_drain:
                            saved2 = save_regs(u)
                            call_drain(u)
                            restore_regs(u, saved2)
                u.reg_write(A.UC_ARM_REG_R0, 0)

        def on_svc(u, intno, _):
            nr = u.reg_read(A.UC_ARM_REG_R7)
            if nr == 5:  # open
                u.reg_write(A.UC_ARM_REG_R0, 3)
            elif nr == 3:  # read(fd, buf, len)
                buf = u.reg_read(A.UC_ARM_REG_R1)
                maxlen = u.reg_read(A.UC_ARM_REG_R2)
                chunk = FAKE_MAPS[maps_cursor[0]:maps_cursor[0] + maxlen]
                if chunk:
                    u.mem_write(buf, chunk)
                maps_cursor[0] += len(chunk)
                u.reg_write(A.UC_ARM_REG_R0, len(chunk))
            elif nr == 6:  # close
                u.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        h = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=LIBOBJ_RUN_BASE, end=VIEW_RUN_BASE + 0x500000)
        h2 = emu.hook_add(uc.UC_HOOK_INTR, on_svc)
        h3 = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=STUB_BASE, end=STUB_BASE + 0x1000)

        # fb_on -> arm (capture + subscriptions), no worker yet
        ret_sentinel = MOD_BASE + 0xF000
        emu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
        emu.reg_write(A.UC_ARM_REG_LR, ret_sentinel | 1)
        emu.reg_write(A.UC_ARM_REG_R0, 1)
        emu.emu_start((MOD_BASE + on_off) | 1, ret_sentinel)
        on_rc.append(emu.reg_read(A.UC_ARM_REG_R0))

        # user S2 press through the registered ev callback
        if rec["ev_sub"]:
            ev_cb = rec["ev_sub"][0][2]
            emu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
            emu.reg_write(A.UC_ARM_REG_LR, ret_sentinel | 1)
            emu.reg_write(A.UC_ARM_REG_R0, 0x15010032)
            emu.emu_start(ev_cb | 1, ret_sentinel)

        if rec["created"]:
            self._call_thumb(emu, rec["created"][0][1], r0=0, sp=STACK_TOP - 0x2000)
        emu.hook_del(h)
        emu.hook_del(h2)
        emu.hook_del(h3)
        rec["on_rc"] = on_rc
        rec["bss_base"] = bss_base
        rec["off_entry"] = off_off
        rec["on_entry"] = on_off
        return emu, rec

    def test_landscape_arm_then_s2_worker(self):
        emu, rec = self._run_scenario(bytes([0, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(rec["on_rc"], [0])
        self.assertEqual(len(rec["capture_acq"]), 1)
        self.assertEqual(rec["ev_sub"][0][1], -90)
        self.assertEqual(rec["render_sub"][0][1:3], (0, 20))
        self.assertEqual(len(rec["created"]), 1)
        # frame 1 = user's S2; worker posts frames 2..5
        self.assertEqual(rec["events"], [0x15010032, 0x15010031] * 4)
        self.assertEqual(rec["steps"], [0x68D] * (4 * 8))
        self.assertEqual(rec["ael"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_SHOTS_DONE), 5)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_WORKER_ACTIVE), 0)
        # capture_owner released at worker exit (not held past the sequence)
        self.assertEqual(len(rec["capture_rel"]), 1)

    def test_custom_alternating_exp_smooth_ael(self):
        emu, rec = self._run_scenario(bytes([2, 0, 0, 1, 1, 0, 0, 0]), exp_smooth_drain=True)
        self.assertEqual(rec["events"], [0x15010032, 0x15010031] * 4)
        self.assertEqual(rec["steps"], [0x68C] * 1 + [0x68D] * 2 + [0x68C] * 3 + [0x68D] * 4)
        self.assertEqual(rec["ael"], [1])
        # drain again after worker exit (pending cleared) -> setAel(0) queued in state
        cb = rec["drain_reg"][0][1]
        ret = MOD_BASE + 0xF000
        emu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
        emu.reg_write(A.UC_ARM_REG_LR, ret | 1)
        emu.emu_start(cb | 1, ret)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_PENDING_AEL), 0)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_APPLIED_AEL), 0)

    def test_capture_busy_refuses_arm(self):
        emu, rec = self._run_scenario(bytes([0] * 8), capture_busy=True)
        self.assertEqual(rec["on_rc"], [0xFFFFFFFF])
        self.assertEqual(rec["ev_sub"], [])
        self.assertEqual(rec["created"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 3)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_ARMED), 0)

    def test_pthread_create_failure_recovers(self):
        emu, rec = self._run_scenario(bytes([0] * 8), fail_pthread=True)
        self.assertEqual(rec["created"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_WORKER_ACTIVE), 0)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_RUNNING), 0)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 4)

    def test_off_on_race_during_worker_no_second_worker(self):
        emu, rec = self._run_scenario(bytes([0] * 8), race_toggle=True)
        self.assertEqual(len(rec["created"]), 1)
        self.assertEqual(rec["detached"], [rec["created"][0][0]])
        # exactly one capture release despite fb_off + worker-exit racing
        self.assertEqual(len(rec["capture_rel"]), 1)


if __name__ == "__main__":
    unittest.main()
