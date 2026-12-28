"""Offline format and Unicorn syscall tests for mods/still_detail/StillDetail.mod.

Author / contributor: taylptrsn
Target: Sony ILCE-7C FW 2.03 only (untested on ILCE-6400 / other bodies).
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_INTR, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

MOD_PATH = Path(__file__).with_name("StillDetail.mod")
README_PATH = Path(__file__).with_name("README.md")

CODE_BASE = 0x0E100000
STACK_TOP = 0x0E13F000
STOP_ADDR = 0x0E13FF00


def _fnv1a32(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


def _make_stock_table() -> bytes:
    buf = bytearray(57848)
    buf[0:6] = b"IMX410"
    for g in range(360):
        off = 248 + g * 160
        struct.pack_into("<h", buf, off + 38 * 2, 5624)
        struct.pack_into("<h", buf, off + 37 * 2, -1480)
        struct.pack_into("<h", buf, off + 39 * 2, -1480)
        struct.pack_into("<h", buf, off + 36 * 2, 92)
        struct.pack_into("<h", buf, off + 40 * 2, 92)
    return bytes(buf)


def _read_cstr(uc: Uc, addr: int) -> str:
    out = bytearray()
    for i in range(256):
        b = uc.mem_read(addr + i, 1)[0]
        if b == 0:
            break
        out.append(b)
    return out.decode("ascii", errors="replace")


class TestStillDetailFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "Still Detail")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU)
        self.assertEqual(mod.flags & 4, 0)
        self.assertEqual(mod.bss_size, 32)
        self.assertEqual(smnu[0], 1)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        if README_PATH.exists():
            m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
            self.assertIsNotNone(m)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), m.group(1))


class TestStillDetailUnicorn(unittest.TestCase):
    def _run_lifecycle(self, stock_bytes: bytes, cfg: int = 0) -> tuple[int, int, dict[str, bytes], list[str], str]:
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, _ = _parse(raw)

        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes([cfg]) + bytes(mod.bss_size - 1))

        files: dict[str, bytes] = {"/usr/sabin/dcv_psf_table_still.bin": stock_bytes}
        fds: dict[int, tuple[str, int, int]] = {}
        next_fd = 3
        mounts: list[str] = []
        logs = bytearray()

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            nonlocal next_fd
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                path = _read_cstr(uc_, r0)
                if path == "/tmp_bt/mods/still_detail.log" or (r1 & 1):
                    if path != "/tmp_bt/mods/still_detail.log":
                        files[path] = b""
                    fd = next_fd
                    next_fd += 1
                    fds[fd] = (path, 0, r1)
                    uc_.reg_write(UC_ARM_REG_R0, fd)
                elif path in files:
                    fd = next_fd
                    next_fd += 1
                    fds[fd] = (path, 0, r1)
                    uc_.reg_write(UC_ARM_REG_R0, fd)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 0xFFFFFFFE)
            elif nr == 3:
                path, pos, _ = fds[r0]
                chunk = files[path][pos : pos + r2]
                if chunk:
                    uc_.mem_write(r1, chunk)
                fds[r0] = (path, pos + len(chunk), 0)
                uc_.reg_write(UC_ARM_REG_R0, len(chunk))
            elif nr == 4:
                path, _, _ = fds[r0]
                blob = bytes(uc_.mem_read(r1, r2))
                if path == "/tmp_bt/mods/still_detail.log":
                    logs.extend(blob)
                else:
                    files[path] = files.get(path, b"") + blob
                uc_.reg_write(UC_ARM_REG_R0, len(blob))
            elif nr == 6:
                fds.pop(r0, None)
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 39:
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 21:
                mounts.append(f"M:{_read_cstr(uc_, r0)}->{_read_cstr(uc_, r1)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 52:
                mounts.append(f"U:{_read_cstr(uc_, r0)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(off: int) -> int:
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start((CODE_BASE + off) | 1, STOP_ADDR)
            return struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]

        rc_on = call(on_off)
        rc_off = call(off_off)
        return rc_on, rc_off, files, mounts, logs.decode("ascii")

    def test_scales_and_mounts_valid_table(self):
        stock = _make_stock_table()
        rc_on, rc_off, files, mounts, log = self._run_lifecycle(stock, cfg=0)
        self.assertEqual(rc_on, 0)
        self.assertEqual(rc_off, 0)
        self.assertEqual(mounts, [
            "M:/tmp_bt/mods/still_detail/dcv_psf_table_still.bin->/usr/sabin/dcv_psf_table_still.bin",
            "U:/usr/sabin/dcv_psf_table_still.bin",
        ])
        out = files["/tmp_bt/mods/still_detail/dcv_psf_table_still.bin"]
        self.assertEqual(len(out), 57848)
        self.assertEqual(out[:248], stock[:248])
        c0 = struct.unpack_from("<h", out, 248 + 38 * 2)[0]
        self.assertEqual(c0, round(5624 * 3 / 4))
        self.assertIn(f"sfnv={_fnv1a32(stock):08x}", log)

    def test_fails_closed_on_unknown_table_size(self):
        rc_on, rc_off, _files, mounts, log = self._run_lifecycle(b"WRONGSIZE", cfg=0)
        self.assertEqual(rc_on, -22)
        self.assertEqual(mounts, ["U:/usr/sabin/dcv_psf_table_still.bin"])
        self.assertIn("sz=00000009", log)


if __name__ == "__main__":
    unittest.main()
