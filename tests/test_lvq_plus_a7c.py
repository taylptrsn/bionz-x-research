"""Offline verification of mods/lvq_plus/LVQPlus.mod (SMOD v2).

Unicorn execution with svc-emulated /proc/self/maps + /dev/mem mmap2 windows
(fake ORIL header page and JPEG-object page), stubbed libObj PLT functions:
stock->LVQ+ apply with low-byte preservation, SET_PATH-reset re-apply,
unknown-object refusal, bad-ORIL refusal, OFF stock restore.
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import parse_smod

ROOT = Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / "mods" / "lvq_plus"
MOD_PATH = MOD_DIR / "LVQPlus.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

LIBOBJ_RUN_BASE = 0x40000000
PAGE_ORIL = 0x70000000     # PA 0x035C6000
PAGE_OBJ = 0x70100000      # PA 0x0444F000
MOD_BASE = 0x50000000
STACK_TOP = 0x60010000

OFF_PTHREAD_CREATE = 0x0010C600
OFF_PTHREAD_DETACH = 0x00109FEC
OFF_PTHREAD_JOIN = 0x00109CA8
OFF_USLEEP = 0x0010FB50

OBJ_OFF = 0xF58            # 0x0444FF58 - 0x0444F000
ST_RUNNING = 8
ST_APPLIES = 24
ST_LAST_ERR = 28
ST_MEMFD = 4

FAKE_MAPS = (
    "00100000-00101000 r-xp 00000000 00:00 0\n"
    "20000000-20001000 r-xp 00000000 00:00 0 /usr/lib/libtestcmd.so\n"
    f"{LIBOBJ_RUN_BASE:08x}-{LIBOBJ_RUN_BASE + 0x1500000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
    "60000000-60001000 rw-p 00000000 00:00 0 /usr/lib/libObj.so\n"
).encode()


def _stock_object(emu, vt=0x645B6178):
    emu.mem_write(PAGE_OBJ + OBJ_OFF + 0x00, struct.pack("<I", vt))
    emu.mem_write(PAGE_OBJ + OBJ_OFF + 0x28, struct.pack("<I", 0x05010203))  # ratio 5, low bytes kept
    emu.mem_write(PAGE_OBJ + OBJ_OFF + 0x2C, struct.pack("<I", 0x00000400))  # width 1024, height 0
    emu.mem_write(PAGE_OBJ + OBJ_OFF + 0x30, struct.pack("<I", 0x00000100))
    emu.mem_write(PAGE_OBJ + OBJ_OFF + 0x244, struct.pack("<I", 0x00050028))  # min 5, max 40


def _oril_page(emu, ok=True):
    emu.mem_write(PAGE_ORIL + 0x00, struct.pack("<I", 0xEA00000A if ok else 0xDEADBEEF))
    emu.mem_write(PAGE_ORIL + 0x04, struct.pack("<I", 0x4C49524F))
    emu.mem_write(PAGE_ORIL + 0x08, struct.pack("<I", 4))
    emu.mem_write(PAGE_ORIL + 0xB8, struct.pack("<I", 0x64588400))
    emu.mem_write(PAGE_ORIL + 0xBC, struct.pack("<I", 0x000CA5C4))


def _obj_words(emu):
    rd = lambda off: struct.unpack("<I", emu.mem_read(PAGE_OBJ + OBJ_OFF + off, 4))[0]
    return rd(0x28), rd(0x244)


def _parse_header(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    hdr_end = 68 + n_hooks * 40
    code = raw[hdr_end : hdr_end + code_len]
    return mod, code, on_off, off_off


class TestLVQPlusA7CFormat(unittest.TestCase):
    def test_smod_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off = _parse_header(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "LVQ+")
        self.assertEqual(mod.bss_size, 32)
        self.assertEqual(len(mod.hooks), 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m, "README.md missing SHA-256 line")
        self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestLVQPlusA7CUnicorn(unittest.TestCase):
    def _new_emu(self):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off = _parse_header(raw)
        bss_base = MOD_BASE + len(code)
        emu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        emu.mem_map(LIBOBJ_RUN_BASE, 0x01500000)
        emu.mem_map(PAGE_ORIL, 0x1000)
        emu.mem_map(PAGE_OBJ, 0x2000)  # object words cross into PA page 0x04450000
        emu.mem_map(MOD_BASE, 0x10000)
        emu.mem_map(STACK_TOP - 0x10000, 0x10000)
        emu.mem_write(MOD_BASE, code)
        emu.mem_write(bss_base, b"\x00" * mod.bss_size)
        emu.mem_write(MOD_BASE + 0xF000, b"\x00\xbf\x00\xbf")
        _oril_page(emu, ok=True)
        _stock_object(emu)
        for off in (OFF_PTHREAD_CREATE, OFF_PTHREAD_DETACH, OFF_PTHREAD_JOIN, OFF_USLEEP):
            emu.mem_write(LIBOBJ_RUN_BASE + off, b"\x1e\xff\x2f\xe1")  # ARM bx lr
        return emu, mod, code, on_off, off_off, bss_base

    def _call(self, emu, addr, r0=0, sp=STACK_TOP):
        ret = MOD_BASE + 0xF000
        emu.reg_write(A.UC_ARM_REG_SP, sp)
        emu.reg_write(A.UC_ARM_REG_LR, ret | 1)
        emu.reg_write(A.UC_ARM_REG_R0, r0)
        emu.emu_start(addr | 1, ret)
        return emu.reg_read(A.UC_ARM_REG_R0)

    def _state_u32(self, emu, bss_base, off):
        return struct.unpack("<I", emu.mem_read(bss_base + off, 4))[0]

    def _run(self, oril_ok=True, vt=0x645B6178, sleep_actions=None):
        emu, mod, code, on_off, off_off, bss_base = self._new_emu()
        if not oril_ok:
            _oril_page(emu, ok=False)
        _stock_object(emu, vt=vt)
        rec = {"created": [], "detached": [], "joined": [], "sleeps": [0]}
        actions = sleep_actions or {}
        stubs = {
            LIBOBJ_RUN_BASE + OFF_PTHREAD_CREATE: "create",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_DETACH: "detach",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_JOIN: "join",
            LIBOBJ_RUN_BASE + OFF_USLEEP: "usleep",
        }
        maps_cursor = [0]
        next_tid = [100]

        def on_stub(u, addr, size, _):
            name = stubs.get(addr)
            if not name:
                return
            r0 = u.reg_read(A.UC_ARM_REG_R0)
            r2 = u.reg_read(A.UC_ARM_REG_R2)
            if name == "create":
                tid = next_tid[0]
                next_tid[0] += 1
                u.mem_write(r0, struct.pack("<I", tid))
                rec["created"].append((tid, r2))
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "detach":
                rec["detached"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "join":
                rec["joined"].append(r0)
                u.reg_write(A.UC_ARM_REG_R0, 0)
            elif name == "usleep":
                rec["sleeps"][0] += 1
                act = actions.get(rec["sleeps"][0])
                if act:
                    act(emu, bss_base)
                u.reg_write(A.UC_ARM_REG_R0, 0)

        def on_svc(u, intno, _):
            nr = u.reg_read(A.UC_ARM_REG_R7)
            if nr == 5:
                u.reg_write(A.UC_ARM_REG_R0, 3)
            elif nr == 3:
                buf = u.reg_read(A.UC_ARM_REG_R1)
                maxlen = u.reg_read(A.UC_ARM_REG_R2)
                chunk = FAKE_MAPS[maps_cursor[0]:maps_cursor[0] + maxlen]
                if chunk:
                    u.mem_write(buf, chunk)
                maps_cursor[0] += len(chunk)
                u.reg_write(A.UC_ARM_REG_R0, len(chunk))
            elif nr == 192:  # mmap2(0, 4096, prot, flags, fd, pgoff)
                pgoff = u.reg_read(A.UC_ARM_REG_R5)
                if pgoff == 0x035C6:
                    u.reg_write(A.UC_ARM_REG_R0, PAGE_ORIL)
                elif pgoff == 0x0444F:
                    u.reg_write(A.UC_ARM_REG_R0, PAGE_OBJ)
                elif pgoff == 0x04450:
                    u.reg_write(A.UC_ARM_REG_R0, PAGE_OBJ + 0x1000)
                else:
                    u.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFF)
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        h = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=LIBOBJ_RUN_BASE, end=LIBOBJ_RUN_BASE + 0x1500000)
        h2 = emu.hook_add(uc.UC_HOOK_INTR, on_svc)
        rc_on = self._call(emu, MOD_BASE + on_off, r0=1)
        rec["on_rc"] = rc_on
        if rec["created"]:
            self._call(emu, rec["created"][0][1], r0=0, sp=STACK_TOP - 0x2000)
        rec["close_hooks"] = lambda: (emu.hook_del(h), emu.hook_del(h2))
        rec["bss_base"] = bss_base
        rec["off_entry"] = off_off
        rec["emu"] = emu
        return emu, rec

    @staticmethod
    def _stop_worker(emu, bss_base):
        emu.mem_write(bss_base + ST_RUNNING, struct.pack("<I", 0))

    def test_stock_applied_lvq_then_off_restores(self):
        emu, rec = self._run(sleep_actions={2: self._stop_worker})
        self.assertEqual(rec["on_rc"], 0)
        w28, w244 = _obj_words(emu)
        self.assertEqual(w28, 0x06010203)          # ratio 6, low bytes preserved
        self.assertEqual(w244 & 0xFFFF, 80)        # maxq 80
        self.assertEqual(w244 >> 16, 5)            # minq untouched
        self.assertGreaterEqual(self._state_u32(emu, rec["bss_base"], ST_APPLIES), 1)
        # OFF restores stock (hooks still live for svc/PLT stubs)
        self._call(emu, MOD_BASE + rec["off_entry"], r0=0)
        rec["close_hooks"]()
        w28, w244 = _obj_words(emu)
        self.assertEqual(w28, 0x05010203)
        self.assertEqual(w244 & 0xFFFF, 40)

    def test_setpath_reset_reapplied(self):
        def reset_stock(emu, bss_base):
            _stock_object(emu)
        emu, rec = self._run(sleep_actions={1: reset_stock, 3: self._stop_worker})
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_APPLIES), 2)
        w28, w244 = _obj_words(emu)
        self.assertEqual(w28, 0x06010203)
        self.assertEqual(w244 & 0xFFFF, 80)

    def test_unknown_object_never_written(self):
        emu, rec = self._run(vt=0x11111111, sleep_actions={2: self._stop_worker})
        w28, w244 = _obj_words(emu)
        self.assertEqual(w28, 0x05010203)
        self.assertEqual(w244 & 0xFFFF, 40)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_APPLIES), 0)

    def test_bad_oril_refuses_on(self):
        emu, rec = self._run(oril_ok=False)
        self.assertEqual(rec["on_rc"] & 0xFFFFFFFF, 0xFFFFFFFF)
        self.assertEqual(rec["created"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 3)


if __name__ == "__main__":
    unittest.main()
