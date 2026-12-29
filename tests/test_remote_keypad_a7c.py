"""Offline verification of mods/remote_keypad/RemoteKeypad.mod (SMOD v2, EXC1 group 3).

Unicorn execution with svc-emulated /proc/self/maps + mprotect, stubbed
libObj PLT worker primitives, fake libInfraRemote.so pages holding the stock
hook words: install-on-appear, absent->present poll, stock-mismatch refusal,
OFF stock restore + cave zeroing, EXC1 trailer and README SHA-256.
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import parse_smod

ROOT = Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / "mods" / "remote_keypad"
MOD_PATH = MOD_DIR / "RemoteKeypad.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

LIBOBJ_RUN_BASE = 0x30000000
REMOTE_RUN_BASE = 0x40000000
MOD_BASE = 0x50000000
STACK_TOP = 0x60010000

OFF_PTHREAD_CREATE = 0x0010C600
OFF_PTHREAD_DETACH = 0x00109FEC
OFF_PTHREAD_JOIN = 0x00109CA8
OFF_USLEEP = 0x0010FB50

CAVE_AT = 0x81AE68
CAVE_SIZE = 210
CTRL_AT = 0x691D8C
ADV_AT = 0x6930BE
CTRL_STOCK = bytes.fromhex("2de9f043")
CTRL_NEW = bytes.fromhex("89f16cb8")
ADV_STOCK = bytes.fromhex("d6f7beee")
ADV_NEW = bytes.fromhex("87f115ff")
CAVE_FIRST4 = bytes.fromhex("83b24df2")

ST_REMOTE_BASE = 4
ST_RUNNING = 8
ST_INSTALLS = 24
ST_LAST_ERR = 28


def _maps(remote_base):
    lines = f"{LIBOBJ_RUN_BASE:08x}-{LIBOBJ_RUN_BASE + 0x1500000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
    if remote_base:
        lines += f"{remote_base:08x}-{remote_base + 0x820000:08x} r-xp 00000000 00:00 0 /usr/lib/libInfraRemote.so\n"
    return lines.encode()


def _parse_header(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    hdr_end = 68 + n_hooks * 40
    code = raw[hdr_end : hdr_end + code_len]
    return mod, code, on_off, off_off


class TestRemoteKeypadA7CFormat(unittest.TestCase):
    def test_smod_format_excl_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off = _parse_header(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "RemoteKeypad")
        self.assertEqual(mod.bss_size, 32)
        self.assertEqual(len(mod.hooks), 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        self.assertTrue(mod.flags & 128, "EXC1 flag missing")
        exc = raw.rfind(b"EXC1")
        self.assertGreaterEqual(exc, 0)
        group, = struct.unpack_from("<I", raw, exc + 4)
        self.assertEqual(group, 3)
        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m, "README.md missing SHA-256 line")
        self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestRemoteKeypadA7CUnicorn(unittest.TestCase):
    def _new_emu(self):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off = _parse_header(raw)
        bss_base = MOD_BASE + len(code)
        emu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        emu.mem_map(LIBOBJ_RUN_BASE, 0x01500000)
        emu.mem_map(REMOTE_RUN_BASE, 0x00820000)
        emu.mem_map(MOD_BASE, 0x10000)
        emu.mem_map(STACK_TOP - 0x10000, 0x10000)
        emu.mem_write(MOD_BASE, code)
        emu.mem_write(bss_base, b"\x00" * mod.bss_size)
        emu.mem_write(MOD_BASE + 0xF000, b"\x00\xbf\x00\xbf")
        for off in (OFF_PTHREAD_CREATE, OFF_PTHREAD_DETACH, OFF_PTHREAD_JOIN, OFF_USLEEP):
            emu.mem_write(LIBOBJ_RUN_BASE + off, b"\x1e\xff\x2f\xe1")
        return emu, mod, code, on_off, off_off, bss_base

    def _stock_sites(self, emu, base=REMOTE_RUN_BASE, ctrl=CTRL_STOCK):
        emu.mem_write(base + CTRL_AT, ctrl)
        emu.mem_write(base + ADV_AT, ADV_STOCK)
        emu.mem_write(base + CAVE_AT, b"\x00" * CAVE_SIZE)

    def _words(self, emu, base, off, n=4):
        return bytes(emu.mem_read(base + off, n))

    def _call(self, emu, addr, r0=0, sp=STACK_TOP):
        ret = MOD_BASE + 0xF000
        emu.reg_write(A.UC_ARM_REG_SP, sp)
        emu.reg_write(A.UC_ARM_REG_LR, ret | 1)
        emu.reg_write(A.UC_ARM_REG_R0, r0)
        emu.emu_start(addr | 1, ret)
        return emu.reg_read(A.UC_ARM_REG_R0)

    def _state_u32(self, emu, bss_base, off):
        return struct.unpack("<I", emu.mem_read(bss_base + off, 4))[0]

    def _run(self, maps0, ctrl_stock=CTRL_STOCK, sleep_actions=None):
        emu, mod, code, on_off, off_off, bss_base = self._new_emu()
        self._stock_sites(emu, ctrl=ctrl_stock)
        rec = {"created": [], "detached": [], "joined": [], "sleeps": [0],
               "maps": [maps0], "cursor": [0], "bss_base": bss_base,
               "off_entry": off_off, "emu": emu}
        actions = sleep_actions or {}
        stubs = {
            LIBOBJ_RUN_BASE + OFF_PTHREAD_CREATE: "create",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_DETACH: "detach",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_JOIN: "join",
            LIBOBJ_RUN_BASE + OFF_USLEEP: "usleep",
        }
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
                    act(emu, bss_base, rec)
                u.reg_write(A.UC_ARM_REG_R0, 0)

        def on_svc(u, intno, _):
            nr = u.reg_read(A.UC_ARM_REG_R7)
            if nr == 5:
                rec["cursor"][0] = 0
                u.reg_write(A.UC_ARM_REG_R0, 3)
            elif nr == 3:
                buf = u.reg_read(A.UC_ARM_REG_R1)
                maxlen = u.reg_read(A.UC_ARM_REG_R2)
                data = rec["maps"][0]
                chunk = data[rec["cursor"][0]:rec["cursor"][0] + maxlen]
                if chunk:
                    u.mem_write(buf, chunk)
                rec["cursor"][0] += len(chunk)
                u.reg_write(A.UC_ARM_REG_R0, len(chunk))
            elif nr == 125:  # mprotect
                u.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        h = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=LIBOBJ_RUN_BASE, end=LIBOBJ_RUN_BASE + 0x1500000)
        h2 = emu.hook_add(uc.UC_HOOK_INTR, on_svc)
        rec["close_hooks"] = lambda: (emu.hook_del(h), emu.hook_del(h2))
        rec["on_rc"] = self._call(emu, MOD_BASE + on_off, r0=1)
        if rec["created"]:
            self._call(emu, rec["created"][0][1], r0=0, sp=STACK_TOP - 0x2000)
        return emu, rec

    @staticmethod
    def _stop(emu, bss_base, rec):
        emu.mem_write(bss_base + ST_RUNNING, struct.pack("<I", 0))

    def test_install_when_lib_present_then_off_restores(self):
        emu, rec = self._run(_maps(REMOTE_RUN_BASE), sleep_actions={2: self._stop})
        self.assertEqual(rec["on_rc"], 0)
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, CTRL_AT), CTRL_NEW)
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, ADV_AT), ADV_NEW)
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, CAVE_AT), CAVE_FIRST4)
        self.assertGreaterEqual(self._state_u32(emu, rec["bss_base"], ST_INSTALLS), 1)
        self._call(emu, MOD_BASE + rec["off_entry"], r0=0)
        rec["close_hooks"]()
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, CTRL_AT), CTRL_STOCK)
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, ADV_AT), ADV_STOCK)
        self.assertEqual(bytes(emu.mem_read(REMOTE_RUN_BASE + CAVE_AT, CAVE_SIZE)), b"\x00" * CAVE_SIZE)

    def test_absent_then_present_installs(self):
        def appear(emu, bss_base, rec):
            rec["maps"][0] = _maps(REMOTE_RUN_BASE)
        emu, rec = self._run(_maps(0), sleep_actions={1: appear, 3: self._stop})
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, CTRL_AT), CTRL_NEW)
        self.assertGreaterEqual(self._state_u32(emu, rec["bss_base"], ST_INSTALLS), 1)

    def test_stock_mismatch_refused(self):
        emu, rec = self._run(_maps(REMOTE_RUN_BASE), ctrl_stock=b"\x00\x00\x00\x00",
                             sleep_actions={2: self._stop})
        self.assertEqual(self._words(emu, REMOTE_RUN_BASE, CTRL_AT), b"\x00\x00\x00\x00")
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_REMOTE_BASE), 0)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 2)


if __name__ == "__main__":
    unittest.main()
