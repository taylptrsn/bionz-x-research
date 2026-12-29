"""Offline format and Unicorn verification for mods/stills_iq/StillsIQ.mod.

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
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import SMOD_V2_FLAG_SUBMENU, parse_smod

MOD_PATH = Path(__file__).with_name("StillsIQ.mod")
README_PATH = Path(__file__).with_name("README.md")

CODE_BASE = 0x0E100000
STACK_TOP = 0x0E13F000
STOP_ADDR = 0x0E13FF00

IDX_PAGE_PA = 0x0447C000
IDX_OFF = 0xB38
BUF_PAGE_PA = 0x04494000
BUF1_OFF = 0x1668

IMX_PAGE_PA = 0x037B1000
OFF_S1, OFF_S2, OFF_S3, OFF_AD = 0x2B6, 0xD60, 0xE46, 0xE4E

YDET_PAGE_PA = 0x044B9000
YDET_B0_OFF = 0x0F40
YDET_STRIDE = 0x0148
YDET_IDX_OFF = 0x11D0
YDET_CLIP_BIN = 31

EB_PAGE_PA = 0x044B6000
EB_SW_OFF = 0x035F
EB_VAL_OFF = 0x0360
EB_STEP_OFF = 0x0364

S1_STOCK = bytes.fromhex("b37884f81834")
S2_STOCK = bytes.fromhex("b379d4f88402")
S3_STOCK = bytes.fromhex("b279002362f3")
AD_STOCK_CTX = bytes.fromhex("c303b27a6ff3")

S1_HCG = bytes.fromhex("012384f81834")
S2_HCG = bytes.fromhex("0123d4f88402")
S3_HCG = bytes.fromhex("0122002362f3")
S1_LCG = bytes.fromhex("002384f81834")
S2_LCG = bytes.fromhex("0023d4f88402")
S3_LCG = bytes.fromhex("0022002362f3")


def _parse(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    code_off = 68 + n_hooks * 40
    code = raw[code_off : code_off + code_len]
    smnu_magic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, code_off + code_len)
    assert smnu_magic == 0x554E4D53
    return mod, code, on_off, off_off, (n_items, bss_off, cfg_off)


def _read_cstr(uc: Uc, addr: int) -> str:
    out = bytearray()
    for i in range(256):
        b = uc.mem_read(addr + i, 1)[0]
        if b == 0:
            break
        out.append(b)
    return out.decode("ascii", errors="replace")


class TestStillsIQFormat(unittest.TestCase):
    def test_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "StillsIQ")
        self.assertEqual(mod.flags, SMOD_V2_FLAG_SUBMENU | 0x80)  # SMNU | EXCL_GROUP
        self.assertEqual(mod.flags & 4, 0)
        self.assertEqual(mod.bss_size, 128)
        self.assertEqual(smnu[0], 5)
        self.assertEqual(smnu[1], 0)
        self.assertEqual(mod.excl_group, 2)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        if README_PATH.exists():
            m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
            self.assertIsNotNone(m)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), m.group(1))


class TestStillsIQUnicorn(unittest.TestCase):
    def _setup(self, max_w2: int = 8000):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(IDX_PAGE_PA, 0x1000)
        uc.mem_map(BUF_PAGE_PA, 0x2000)
        uc.mem_map(IMX_PAGE_PA, 0x1000)
        uc.mem_map(YDET_PAGE_PA, 0x2000)
        uc.mem_map(EB_PAGE_PA, 0x1000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))
        uc.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", max_w2))
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, S2_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S3, S3_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_AD - 2, AD_STOCK_CTX)
        # Default Ydet: write idx=0 -> completed read bank=1 (50,274 px in bin 10, 0 clip)
        uc.mem_write(YDET_PAGE_PA + YDET_IDX_OFF, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 50274))
        # Default LiroSeq ExposureBias: SW=1, sc_ExposureBias=0, Step=1 (1/3 EV)
        uc.mem_write(EB_PAGE_PA + EB_SW_OFF, b"\x01\x00")
        uc.mem_write(EB_PAGE_PA + EB_STEP_OFF, struct.pack("<I", 1))

        mounts: list[str] = []
        logs = bytearray()
        clone_info: dict[str, int] = {}
        clone_fail: list[bool] = [False]
        sleep_hook: list[object] = []
        fake_maps: list[bytes] = []
        fail_sd_open: list[bool] = [False]
        log_size: list[int] = [0]
        log_trunc_flags: list[int] = []
        maps_read = [False]
        anon_stack_base = 0x0E180000
        uc.mem_map(anon_stack_base, 0x8000)

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                path = _read_cstr(uc_, r0)
                if path == "/proc/self/maps":
                    maps_read[0] = False
                    uc_.reg_write(UC_ARM_REG_R0, 7 if fake_maps else -2)
                elif fail_sd_open[0] and "dcv_psf_table_still" in path:
                    uc_.reg_write(UC_ARM_REG_R0, -28)  # -ENOSPC
                elif "stills_iq.log" in path:
                    log_trunc_flags.append(r1)
                    uc_.reg_write(UC_ARM_REG_R0, 9)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 3)
            elif nr == 19:  # SYS_lseek
                uc_.reg_write(UC_ARM_REG_R0, log_size[0] if r0 == 9 else 0)
            elif nr == 3:
                if r0 == 7 and fake_maps and not maps_read[0]:
                    data = fake_maps[0][:r2]
                    uc_.mem_write(r1, data)
                    maps_read[0] = True
                    uc_.reg_write(UC_ARM_REG_R0, len(data))
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 192:
                flags = uc_.reg_read(UC_ARM_REG_R3)
                pgoff = uc_.reg_read(UC_ARM_REG_R5)
                if flags & 0x20:  # MAP_ANONYMOUS (worker stack)
                    uc_.reg_write(UC_ARM_REG_R0, anon_stack_base)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, pgoff << 12)
            elif nr == 120:  # SYS_clone (CLONE_CHILD_CLEARTID)
                if clone_fail[0]:
                    uc_.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                    return
                clone_info["flags"] = r0
                clone_info["ctid"] = uc_.reg_read(UC_ARM_REG_R4)
                clone_info["fn"] = uc_.reg_read(UC_ARM_REG_R5)
                clone_info["gen"] = uc_.reg_read(UC_ARM_REG_R6)
                uc_.reg_write(UC_ARM_REG_R0, 4242)
            elif nr == 162:  # SYS_nanosleep
                if sleep_hook:
                    cb = sleep_hook[0]
                    cb(uc_)
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 4:
                logs.extend(uc_.mem_read(r1, r2))
                uc_.reg_write(UC_ARM_REG_R0, r2)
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

        return uc, code, on_off, off_off, smnu[2], call, mounts, logs, clone_info, sleep_hook, fake_maps, fail_sd_open, log_size, log_trunc_flags

    def _setup_ext(self, max_w2: int = 8000):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(IDX_PAGE_PA, 0x1000)
        uc.mem_map(BUF_PAGE_PA, 0x2000)
        uc.mem_map(IMX_PAGE_PA, 0x1000)
        uc.mem_map(YDET_PAGE_PA, 0x2000)
        uc.mem_map(EB_PAGE_PA, 0x1000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))
        uc.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", max_w2))
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, S2_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S3, S3_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_AD - 2, AD_STOCK_CTX)
        uc.mem_write(YDET_PAGE_PA + YDET_IDX_OFF, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 50274))
        uc.mem_write(EB_PAGE_PA + EB_SW_OFF, b"\x01\x00")
        uc.mem_write(EB_PAGE_PA + EB_STEP_OFF, struct.pack("<I", 1))
        anon_stack_base = 0x0E180000
        uc.mem_map(anon_stack_base, 0x8000)
        state = {"clone_fail": False, "maps": b"", "maps_read": False, "clone": {}, "sleep": None}

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                path = _read_cstr(uc_, r0)
                if path == "/proc/self/maps":
                    state["maps_read"] = False
                    uc_.reg_write(UC_ARM_REG_R0, 7 if state["maps"] else -2)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 3)
            elif nr == 3:
                if r0 == 7 and state["maps"] and not state["maps_read"]:
                    data = state["maps"][:r2]
                    uc_.mem_write(r1, data)
                    state["maps_read"] = True
                    uc_.reg_write(UC_ARM_REG_R0, len(data))
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 192:
                flags = uc_.reg_read(UC_ARM_REG_R3)
                pgoff = uc_.reg_read(UC_ARM_REG_R5)
                uc_.reg_write(UC_ARM_REG_R0, anon_stack_base if (flags & 0x20) else (pgoff << 12))
            elif nr == 120:
                if state["clone_fail"]:
                    uc_.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                else:
                    state["clone"]["fn"] = uc_.reg_read(UC_ARM_REG_R5)
                    state["clone"]["gen"] = uc_.reg_read(UC_ARM_REG_R6)
                    uc_.reg_write(UC_ARM_REG_R0, 4242)
            elif nr == 162:
                if state["sleep"] is not None:
                    state["sleep"](uc_)
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 4:
                uc_.reg_write(UC_ARM_REG_R0, r2)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)

        def call(off: int) -> int:
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start((CODE_BASE + off) | 1, STOP_ADDR)
            return struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]

        return uc, code, on_off, off_off, smnu[2], call, state

    def test_auto_hcg_lcg_calibrated_and_clean_off_restore(self):
        uc, code, on_off, off_off, cfg_off, call, mounts, logs, clone_info, _, _, _, _, _ = self._setup(max_w2=80000)
        # ON with defaults: Auto OPD (max=80000 < 115684 -> HCG), Still Detail=Stock
        self.assertEqual(call(on_off), 0)
        self.assertIn("fn", clone_info)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_HCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_HCG)

        # Raise max_w2 above calibrated LCG threshold (231368) -> Auto switches to LCG
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 250000))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_LCG)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_LCG)

        # Inside hysteresis deadband (150000 in [32000, 231368]) -> stays LCG
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 150000))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_LCG)

        # OFF restores ALL 3 Mconv sites cleanly
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_STOCK)
        self.assertEqual(mounts, [])
        self.assertIn("siq_off", logs.decode("ascii"))

    def test_worker_5hz_debounce_and_hysteresis(self):
        uc, code, on_off, off_off, _, call, _, logs, clone_info, sleep_hook, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)

        # Script 10 ticks: 1 bright glint -> deadband reset -> 3 bright ticks (switches to LCG!)
        # -> 4 ticks at 51,612 (5.14x LCG gain drop > 32,000: MUST HOLD LCG, zero oscillation!) -> stop
        seq = [250000, 150000, 250000, 250000, 250000, 51612, 51612, 51612, 51612, None]
        seen_s1: list[bytes] = []
        tick = [0]

        def on_sleep(uc_: Uc) -> None:
            i = tick[0]
            tick[0] += 1
            if i > 0:
                seen_s1.append(bytes(uc_.mem_read(IMX_PAGE_PA + OFF_S1, 6)))
            if i >= len(seq) or seq[i] is None:
                uc_.mem_write(bss_base + 8, struct.pack("<I", 0))  # enabled = 0
                return
            uc_.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", seq[i]))

        sleep_hook.append(on_sleep)
        uc.reg_write(UC_ARM_REG_R0, clone_info["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(clone_info["fn"] | 1, STOP_ADDR)

        # After ticks 0..3 (glint, deadband reset, bright #1, #2): still HCG!
        # After tick 4 (bright #3) and ticks 5..8 (51,612 LCG gain drop): stays LCG with zero oscillation!
        self.assertEqual(seen_s1[:4], [S1_HCG, S1_HCG, S1_HCG, S1_HCG])
        self.assertEqual(seen_s1[4:9], [S1_LCG] * 5)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x2C, 4))[0], 0)  # worker_running == 0
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x3C, 4))[0], 1)  # sw_count == 1
        self.assertEqual(logs.decode("ascii").count("siq_sw"), 1)

        sleep_hook.clear()
        uc.mem_write(bss_base + 0x68, struct.pack("<I", 0))  # kernel CLONE_CHILD_CLEARTID on exit
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)

    def test_ettr_hud_draws_and_clears_on_off(self):
        uc, code, on_off, off_off, cfg_off, call, _, _, _, _, fake_maps, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        osd_va = 0x10000000
        osd_sz = 640 * 480 * 2
        uc.mem_map(osd_va, (osd_sz + 0xFFF) & ~0xFFF)
        fake_maps.append(f"{osd_va:08x}-{osd_va + osd_sz:08x} rw-s 22ab2000 00:05 123 /dev/stream\n".encode("ascii"))

        # ON with ETTR HUD = On (cfg_hud=0) draws pill strictly inside (472, 10, 156, 26)
        self.assertEqual(call(on_off), 0)
        fb = bytes(uc.mem_read(osd_va, osd_sz))
        inside = 0
        outside = 0
        for y in range(480):
            row_off = y * 640 * 2
            in_y = 10 <= y < 36
            for x in range(640):
                px = fb[row_off + x * 2 : row_off + x * 2 + 2]
                if px != b"\x00\x00":
                    if in_y and 472 <= x < 628:
                        inside += 1
                    else:
                        outside += 1
        self.assertEqual(inside, 156 * 26)
        self.assertEqual(outside, 0)

        # Toggle cfg_hud = 1 (Off) -> clears pill cleanly
        uc.mem_write(bss_base + 3, bytes([1]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(osd_va, osd_sz)), bytes(osd_sz))

        # Re-enable HUD, then siq_off() -> clears pill cleanly
        uc.mem_write(bss_base + 3, bytes([0]))
        self.assertEqual(call(cfg_off), 0)
        self.assertNotEqual(bytes(uc.mem_read(osd_va + (10 * 640 + 472) * 2, 2)), b"\x00\x00")
        self.assertEqual(call(off_off), 0)
        self.assertEqual(bytes(uc.mem_read(osd_va, osd_sz)), bytes(osd_sz))

    def test_siq_on_rolls_back_imx_on_sd_failure(self):
        uc, code, on_off, _, _, call, _, _, clone_info, _, _, fail_sd_open, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        uc.mem_write(bss_base + 2, bytes([1]))  # cfg_detail = Natural 75%
        fail_sd_open[0] = True
        self.assertEqual(call(on_off), -1)
        self.assertNotIn("fn", clone_info)  # worker not spawned on failed enable
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 8, 4))[0], 0)  # enabled == 0
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x0C, 4))[0], 0)  # cur_dg == STOCK
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), S2_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S3, 6)), S3_STOCK)

    def test_cur_sd_short_circuit_skips_remount(self):
        uc, code, on_off, _, cfg_off, call, mounts, _, _, _, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        # Pretend Still Detail = Natural 75% is already bound (sd_mounted=1, cur_sd=1)
        uc.mem_write(bss_base + 2, bytes([1]))  # cfg_detail = 1
        uc.mem_write(bss_base + 0x10, struct.pack("<I", 1))  # sd_mounted = 1
        uc.mem_write(bss_base + 0x4C, struct.pack("<I", 1))  # cur_sd = 1
        self.assertEqual(call(on_off), 0)
        # Must NOT have unmounted/re-mounted Still Detail!
        self.assertEqual(mounts, [])
        # Changing HUD item while cfg_detail stays 1 must still NOT touch mounts!
        uc.mem_write(bss_base + 3, bytes([1]))
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(mounts, [])

    def test_log_truncates_at_32k_and_on_respects_lock(self):
        uc, code, on_off, _, _, call, _, _, _, _, _, _, log_size, log_trunc_flags = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        log_size[0] = 40000  # >= 32,768 B
        self.assertEqual(call(on_off), 0)
        # Must have reopened with O_TRUNC (0x200) instead of O_APPEND (0x400)
        self.assertTrue(any(f & 0x200 for f in log_trunc_flags))

        # If state_lock is already held, siq_on() fails closed (-1) without touching IMX410
        uc.mem_write(bss_base + 0x50, struct.pack("<I", 1))
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        self.assertEqual(call(on_off), -1)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)

    def test_ydet_specular_override_pulls_ec_down_and_restores(self):
        uc, code, on_off, off_off, _, call, _, logs, clone_info, sleep_hook, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        # Enable Auto-ETTR = On (0.2% Sp) (cfg_ettr = 1 at +0x04)
        uc.mem_write(bss_base + 4, bytes([1]))
        # Set low block OPD (80,000 -> positive headroom > +1.5 EV), BUT inject 1.0% clipped Ydet bin 31!
        uc.mem_write(YDET_PAGE_PA + YDET_IDX_OFF, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 49500))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + YDET_CLIP_BIN * 4, struct.pack("<I", 500))
        # Pre-mod sc_ExposureBias = +1 (+0.3 EV)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 1))

        self.assertEqual(call(on_off), 0)
        tick = [0]
        def on_sleep(uc_: Uc) -> None:
            tick[0] += 1
            if tick[0] >= 10:  # 3 ticks DG cooldown + 3 -> 0 + 3 -> -1
                uc_.mem_write(bss_base + 8, struct.pack("<I", 0))
        sleep_hook.append(on_sleep)
        uc.reg_write(UC_ARM_REG_R0, clone_info["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(clone_info["fn"] | 1, STOP_ADDR)

        # Specular guard overrode positive OPD headroom and stepped EC down from +1 -> -1
        eb_after = struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0]
        self.assertEqual(eb_after, -1)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x5C, 4))[0], 1)  # sp_trip == 1
        self.assertIn("siq_ec ", logs.decode("ascii"))

        # OFF restores user's exact pre-mod sc_ExposureBias (+1)
        sleep_hook.clear()
        uc.mem_write(bss_base + 0x68, struct.pack("<I", 0))  # kernel CLONE_CHILD_CLEARTID
        self.assertEqual(call(off_off), 0)
        eb_restored = struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0]
        self.assertEqual(eb_restored, 1)

    def test_ettr_dir_reversal_and_manual_dial_override(self):
        uc, code, on_off, off_off, _, call, _, _, clone_info, sleep_hook, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        uc.mem_write(bss_base + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss_base + 4, bytes([3]))  # Auto-ETTR = On (OPD)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        self.assertEqual(call(on_off), 0)
        self.assertEqual(clone_info["flags"] & 0x00200000, 0x00200000)  # CLONE_CHILD_CLEARTID
        self.assertEqual(clone_info["ctid"], bss_base + 0x68)

        # Ticks 1-2: bright+dark -> dir=+1 (+1, +1); tick 3 flips to clip (dir=-1).
        # Must NOT step -1 on tick 3 (needs 3 consecutive -1 ticks)!
        # Tick 4: user turns physical EV dial to -2; mod must adopt -2 and NOT overwrite back to 0!
        tick = [0]
        seq = [80000, 80000, 450000, 450000, None]
        def on_sleep(uc_: Uc) -> None:
            i = tick[0]
            tick[0] += 1
            if i == 3:
                # Simulate user turning EV dial to -2 after verifying tick 3 did NOT step!
                eb_t3 = struct.unpack("<b", uc_.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0]
                self.assertEqual(eb_t3, 0, "reversal bypassed 3-tick debounce!")
                uc_.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", -2))
            if i >= len(seq) or seq[i] is None:
                uc_.mem_write(bss_base + 8, struct.pack("<I", 0))
                return
            uc_.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", seq[i]))
        sleep_hook.append(on_sleep)
        uc.reg_write(UC_ARM_REG_R0, clone_info["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(clone_info["fn"] | 1, STOP_ADDR)

        # On exit, mod must have adopted user's manual dial (-2) as new orig_eb!
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], -2)
        sleep_hook.clear()
        uc.mem_write(bss_base + 0x68, struct.pack("<I", 0))
        self.assertEqual(call(off_off), 0)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], -2)

    def test_auto_ettr_blocks_opd_up_in_hcg_and_restores_immediately_on_cfg_off(self):
        uc, code, on_off, _, cfg_off, call, _, _, clone_info, sleep_hook, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        # DualGain=Auto (HCG since max_w2=80000 < 115684), Auto-ETTR=On (OPD) (cfg_ettr=3)
        uc.mem_write(bss_base + 4, bytes([3]))
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        self.assertEqual(call(on_off), 0)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x0C, 4))[0], 1)  # cur_dg == HCG
        tick = [0]
        def on_sleep(uc_: Uc) -> None:
            tick[0] += 1
            if tick[0] >= 8:
                uc_.mem_write(bss_base + 8, struct.pack("<I", 0))
        sleep_hook.append(on_sleep)
        uc.reg_write(UC_ARM_REG_R0, clone_info["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(clone_info["fn"] | 1, STOP_ADDR)
        # Must NOT have pushed EC upward while cur_dg == HCG!
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)

        # Now pretend EC was shifted to +2 and switch Auto-ETTR -> Off via siq_cfg_changed()
        sleep_hook.clear()
        uc.mem_write(bss_base + 8, struct.pack("<I", 1))  # enabled = 1
        uc.mem_write(bss_base + 4, bytes([0]))  # cfg_ettr = Off
        uc.mem_write(bss_base + 5, struct.pack("<b", 0))  # orig_eb = 0
        uc.mem_write(bss_base + 6, struct.pack("<b", 2))  # cur_eb = 2
        uc.mem_write(bss_base + 7, bytes([1]))  # eb_saved = 1
        uc.mem_write(bss_base + 0x5C, struct.pack("<I", 1))  # sp_trip = 1
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 2))
        self.assertEqual(call(cfg_off), 0)
        # Immediate restore inside siq_cfg_changed() (without waiting for worker tick)!
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x5C, 4))[0], 0)

    def test_ydet_rejects_corrupt_oversized_total(self):
        uc, code, on_off, _, _, call, _, _, clone_info, sleep_hook, _, _, _, _ = self._setup(max_w2=80000)
        bss_base = CODE_BASE + len(code)
        uc.mem_write(bss_base + 4, bytes([1]))  # Auto-ETTR = On (0.2% Sp)
        # Corrupt Ydet bank: bin 31 = 5,000,000 (> SIQ_YDET_MAX_TOTAL = 1,000,000)
        uc.mem_write(YDET_PAGE_PA + YDET_IDX_OFF, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + YDET_CLIP_BIN * 4, struct.pack("<I", 5000000))
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        self.assertEqual(call(on_off), 0)
        tick = [0]
        def on_sleep(uc_: Uc) -> None:
            tick[0] += 1
            if tick[0] >= 5:
                uc_.mem_write(bss_base + 8, struct.pack("<I", 0))
        sleep_hook.append(on_sleep)
        uc.reg_write(UC_ARM_REG_R0, clone_info["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(clone_info["fn"] | 1, STOP_ADDR)
        # Sanity guard rejected corrupt total -> no sp_trip, no EC change
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss_base + 0x5C, 4))[0], 0)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)

        # Also verify siq_on() fails cleanly on foreign bytes with zero clobber
        uc.mem_write(IMX_PAGE_PA + OFF_S2, bytes.fromhex("deadbeef0000"))
        self.assertEqual(call(on_off), -1)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), bytes.fromhex("deadbeef0000"))

    def test_stock_opd_steps_up_and_clamps_plus6(self):
        uc, code, on_off, off_off, _, call, st = self._setup_ext(max_w2=40000)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss + 4, bytes([3]))  # Auto-ETTR = On (OPD)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 5))
        self.assertEqual(call(on_off), 0)
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 8:  # 3 ticks -> +6; ticks 4..8 must stay clamped at +6
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 6)
        st["sleep"] = None
        uc.mem_write(bss + 0x68, struct.pack("<I", 0))
        self.assertEqual(call(off_off), 0)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 5)

    def test_out_of_range_user_orig_eb_not_snapped(self):
        uc, code, on_off, _, _, call, st = self._setup_ext(max_w2=40000)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss + 4, bytes([3]))  # Auto-ETTR = On (OPD)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 8))  # outside [-9, +6]
        self.assertEqual(call(on_off), 0)
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 4:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 8)

    def test_ydet_05pct_threshold_boundary(self):
        uc, code, on_off, _, _, call, st = self._setup_ext(max_w2=80000)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 4, bytes([2]))  # Auto-ETTR = On (0.5% Sp)
        # 0.4% (200 / 50000) must NOT trip
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 49800))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + YDET_CLIP_BIN * 4, struct.pack("<I", 200))
        self.assertEqual(call(on_off), 0)
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] == 2:
                self.assertEqual(struct.unpack("<I", uc_.mem_read(bss + 0x5C, 4))[0], 0)
                # Bump to 0.6% (300 / 50000) -> MUST trip
                uc_.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 49700))
                uc_.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + YDET_CLIP_BIN * 4, struct.pack("<I", 300))
            if t[0] >= 4:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x5C, 4))[0], 1)

    def test_forced_dualgain_and_maps_shared_filter(self):
        uc, code, on_off, _, cfg_off, call, st = self._setup_ext(max_w2=80000)
        bss = CODE_BASE + len(code)
        # Non-shared and non-/dev/stream mappings MUST be ignored
        st["maps"] = (
            b"10000000-10096000 rw-p 22ab2000 00:05 123 /dev/stream\n"
            b"11000000-11096000 rw-s 22ab2000 00:05 124 /dev/other\n"
        )
        uc.mem_write(bss + 0, bytes([2]))  # Force HCG
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x40, 4))[0], 0)
        uc.mem_write(bss + 0, bytes([3]))  # Force LCG
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_LCG)
        uc.mem_write(bss + 0, bytes([1]))  # Stock
        self.assertEqual(call(cfg_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)

    def test_siq_off_lock_timeout_and_clone_failure(self):
        uc, code, on_off, off_off, _, call, st = self._setup_ext(max_w2=80000)
        bss = CODE_BASE + len(code)
        # clone failure now rolls back siq_on() to -1 and restores IMX410 stock!
        st["clone_fail"] = True
        self.assertEqual(call(on_off), -1)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 8, 4))[0], 0)     # enabled == 0
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x2C, 4))[0], 0)  # worker_running == 0
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x68, 4))[0], 0)  # worker_tid == 0
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)

        # Lock held during siq_off() -> must fail closed (-1) without touching IMX410!
        st["clone_fail"] = False
        self.assertEqual(call(on_off), 0)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        uc.mem_write(bss + 0x50, struct.pack("<I", 1))
        self.assertEqual(call(off_off), -1)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_HCG)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x20, 4))[0], 13)  # last_err == 13

    def test_ydet_64bit_wrap_guard_and_suppresses_upward_ec(self):
        uc, code, on_off, _, _, call, st = self._setup_ext(max_w2=40000)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss + 4, bytes([1]))  # Auto-ETTR = On (0.2% Sp)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        # Wrap-attack bank: bin0=0xffffffff, bin1=1, bin31=100 (u32 sum would wrap to 100!)
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 0 * 4, struct.pack("<I", 0xFFFFFFFF))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 1 * 4, struct.pack("<I", 1))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + 10 * 4, struct.pack("<I", 0))
        uc.mem_write(YDET_PAGE_PA + YDET_B0_OFF + YDET_STRIDE + YDET_CLIP_BIN * 4, struct.pack("<I", 100))
        self.assertEqual(call(on_off), 0)
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 5:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        # Must reject wrapped bank (last_err=7), NOT trip SP!, and suppress upward EC in Stock!
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x5C, 4))[0], 0)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x20, 4))[0], 7)

    def test_worker_ettr_off_restore_guards_sw(self):
        uc, code, on_off, _, _, call, st = self._setup_ext(max_w2=80000)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 4, bytes([0]))  # Auto-ETTR = Off
        self.assertEqual(call(on_off), 0)
        # Simulate pending restore (eb_saved=1, orig_eb=+1, cur_eb=+3) with sw==0!
        uc.mem_write(bss + 5, struct.pack("<b", 1))
        uc.mem_write(bss + 6, struct.pack("<b", 3))
        uc.mem_write(bss + 7, bytes([1]))
        uc.mem_write(EB_PAGE_PA + EB_SW_OFF, bytes([0]))
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 3))
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 2:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        # Must refuse blind write when sw==0, keep eb_saved==1, and record last_err==14!
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 3)
        self.assertEqual(uc.mem_read(bss + 7, 1)[0], 1)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x20, 4))[0], 14)

    def test_fails_closed_on_foreign_imx_bytes(self):
        uc, _, on_off, _, _, call, _, _, clone_info, _, _, _, _, _ = self._setup(max_w2=40000)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, bytes.fromhex("deadbeef0000"))
        self.assertEqual(call(on_off), -1)
        self.assertNotIn("fn", clone_info)  # must NOT spawn worker on fail-closed
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S1, 6)), S1_STOCK)
        self.assertEqual(bytes(uc.mem_read(IMX_PAGE_PA + OFF_S2, 6)), bytes.fromhex("deadbeef0000"))

    def test_stale_bind_detached_once_on_fnv_mismatch(self):
        # Build a valid 57,848 B stock IMX157 PSF table matching FNV 0x550a9864 via header+zeroed body
        # Instead of brute-forcing FNV, verify both branches:
        # (a) bad file -> MNT_DETACH called ONCE -> still bad -> fail-closed (-22 / last_sd_rc!=0, no MS_BIND)
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, _, _, = _parse(raw)
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(CODE_BASE, 0x10000)
        uc.mem_map(STACK_TOP - 0x4000, 0x8000)
        uc.mem_map(IDX_PAGE_PA, 0x1000)
        uc.mem_map(BUF_PAGE_PA, 0x2000)
        uc.mem_map(IMX_PAGE_PA, 0x1000)
        uc.mem_map(YDET_PAGE_PA, 0x2000)
        uc.mem_map(EB_PAGE_PA, 0x1000)
        uc.mem_write(CODE_BASE, code)
        uc.mem_write(CODE_BASE + len(code), bytes(mod.bss_size))
        uc.mem_write(IDX_PAGE_PA + IDX_OFF, struct.pack("<I", 1))
        uc.mem_write(BUF_PAGE_PA + BUF1_OFF + 8, struct.pack("<I", 80000))
        uc.mem_write(IMX_PAGE_PA + OFF_S1, S1_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S2, S2_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_S3, S3_STOCK)
        uc.mem_write(IMX_PAGE_PA + OFF_AD - 2, AD_STOCK_CTX)
        uc.mem_write(YDET_PAGE_PA + YDET_IDX_OFF, struct.pack("<I", 0))
        uc.mem_write(EB_PAGE_PA + EB_SW_OFF, b"\x01\x00")
        uc.mem_write(EB_PAGE_PA + EB_STEP_OFF, struct.pack("<I", 1))
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 2, bytes([1]))  # Still Detail = Natural 75%

        mounts: list[str] = []
        sd_read_off = [0]
        bad_table = b"STALE_MS_BIND" + b"\x00" * 16

        def on_intr(uc_: Uc, intno: int, _data: object) -> None:
            if intno != 2:
                return
            nr = uc_.reg_read(UC_ARM_REG_R7)
            r0 = uc_.reg_read(UC_ARM_REG_R0)
            r1 = uc_.reg_read(UC_ARM_REG_R1)
            r2 = uc_.reg_read(UC_ARM_REG_R2)
            if nr == 5:
                path = _read_cstr(uc_, r0)
                if path == "/usr/sabin/dcv_psf_table_still.bin":
                    sd_read_off[0] = 0
                    uc_.reg_write(UC_ARM_REG_R0, 9)
                elif path == "/dev/mem":
                    uc_.reg_write(UC_ARM_REG_R0, 3)
                else:
                    uc_.reg_write(UC_ARM_REG_R0, -2)
            elif nr == 3:
                if r0 == 9:
                    chunk = bad_table[sd_read_off[0] : sd_read_off[0] + r2]
                    if chunk:
                        uc_.mem_write(r1, chunk)
                        sd_read_off[0] += len(chunk)
                    uc_.reg_write(UC_ARM_REG_R0, len(chunk))
                else:
                    uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 192:
                pgoff = uc_.reg_read(UC_ARM_REG_R5)
                uc_.reg_write(UC_ARM_REG_R0, pgoff << 12)
            elif nr == 21:
                mounts.append(f"M:{_read_cstr(uc_, r0)}->{_read_cstr(uc_, r1)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 52:
                mounts.append(f"U:{_read_cstr(uc_, r0)}")
                uc_.reg_write(UC_ARM_REG_R0, 0)
            else:
                uc_.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start((CODE_BASE + on_off) | 1, STOP_ADDR)
        rc = struct.unpack("<i", struct.pack("<I", uc.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF))[0]
        self.assertEqual(rc, -1)
        self.assertEqual(mounts, ["U:/usr/sabin/dcv_psf_table_still.bin"])

    def test_maps_literal_rw_s_only(self):
        uc, code, on_off, _, _, call, st = self._setup_ext(max_w2=80000)
        uc.mem_map(0x14000000, 0x96000)
        bss = CODE_BASE + len(code)
        st["maps"] = (
            b"10000000-10096000 rwxs 22ab2000 00:05 123 /dev/stream\n"
            b"11000000-11096000 -w-s 22ab2000 00:05 124 /dev/stream\n"
            b"12000000-12096000 rw-p 22ab2000 00:05 125 /dev/stream\n"
            b"13000000-13096000 rw-s 22ab2000 00:05 126 /dev/stream2\n"
            b"14000000-14096000 rw-s 22b48000 00:05 127 /dev/stream\n"
        )
        self.assertEqual(call(on_off), 0)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x40, 4))[0], 0)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x44, 4))[0], 0x14000000)

    def _setup_bus1(self, max_w2: int = 40000, lv_ret: int = 1):
        """Extend _setup_ext with a fake /libtestcmd.so + ShimState + MlBusApi."""
        uc, code, on_off, off_off, cfg_off, call, st = self._setup_ext(max_w2=max_w2)
        tc_base = 0x05660000
        shim_va = 0x05663000
        bus_va = 0x05664000
        stub_va = 0x05665000
        uc.mem_map(tc_base, 0x8000)

        # Tiny Thumb stubs (use data words so Unicorn TB caching never masks updates):
        #   query_live_view @ stub_va + 0x00: ldr r0, [pc, #4]; bx lr; .word lv_ret
        #   ev_subscribe    @ stub_va + 0x10: str r2, [r0]; ... simpler: ldr r0, =bus_info_va; str r2, [r0,#0]; str r3, [r0,#4]; movs r0, #7; bx lr
        #   ev_unsubscribe  @ stub_va + 0x20: movs r0, #0; bx lr
        #   query_fn_menu   @ stub_va + 0x30: ldr r0, [pc, #4]; bx lr; .word fn_ret
        lv_data = stub_va + 0x08
        fn_data = stub_va + 0x38
        # Thumb: ldr r0, [pc, #4] -> 0x4801 (pc aligned down to 4 + 4 + 4 = +8), bx lr -> 0x4770
        uc.mem_write(stub_va + 0x00, struct.pack("<HHI", 0x4801, 0x4770, 0) + struct.pack("<I", lv_ret))
        uc.mem_write(stub_va + 0x30, struct.pack("<HHI", 0x4801, 0x4770, 0) + struct.pack("<I", 0))

        def set_lv(val: int) -> None:
            uc.mem_write(lv_data, struct.pack("<I", val))

        def set_fn(val: int) -> None:
            uc.mem_write(fn_data, struct.pack("<I", val))

        # ev_subscribe(owner=r0, prio=r1, cb=r2, user=r3): store cb & user into cap_va, return 7
        cap_va = stub_va + 0x40
        # Thumb: ldr r0, [pc, #8] (0x4802); str r2, [r0, #0] (0x6002); str r3, [r0, #4] (0x6043); movs r0, #7 (0x2007); bx lr (0x4770); nop (0xBF00); .word cap_va
        uc.mem_write(
            stub_va + 0x10,
            struct.pack("<HHHHHHI", 0x4802, 0x6002, 0x6043, 0x2007, 0x4770, 0xBF00, cap_va),
        )
        uc.mem_write(stub_va + 0x20, struct.pack("<HH", 0x2000, 0x4770))

        class _BusInfo:
            def __getitem__(self, key: str) -> int:
                off = 0 if key == "cb" else 4
                return struct.unpack("<I", uc.mem_read(cap_va + off, 4))[0]

        bus_info = _BusInfo()

        # Exact ARM32 offsets verified against tools/native_camera/mlv2/mlv2.h:
        # ShimState: magic=+0x00 ("M2SH"), bus_api_magic=+0x34 ("BUS1"), bus_api=+0x38
        # MlBusApi:  magic=+0x00, version=+0x04, ev_subscribe=+0x10, ev_unsubscribe=+0x14,
        #            query_live_view=+0x3C, query_fn_menu=+0x90
        uc.mem_write(tc_base + 0x2800, struct.pack("<I", shim_va))
        shim_magic, bus_magic = 0x4853324D, 0x31535542
        uc.mem_write(shim_va + 0x00, struct.pack("<I", shim_magic))
        uc.mem_write(shim_va + 0x34, struct.pack("<I", bus_magic))
        uc.mem_write(shim_va + 0x38, struct.pack("<I", bus_va))
        uc.mem_write(bus_va + 0x00, struct.pack("<I", bus_magic))
        uc.mem_write(bus_va + 0x04, struct.pack("<I", 3))
        uc.mem_write(bus_va + 0x10, struct.pack("<I", (stub_va + 0x10) | 1))
        uc.mem_write(bus_va + 0x14, struct.pack("<I", (stub_va + 0x20) | 1))
        uc.mem_write(bus_va + 0x3C, struct.pack("<I", (stub_va + 0x00) | 1))
        uc.mem_write(bus_va + 0x90, struct.pack("<I", (stub_va + 0x30) | 1))

        # Advertise /libtestcmd.so + /dev/stream in /proc/self/maps
        uc.mem_map(0x14000000, 0x96000)
        st["maps"] = (
            b"05660000-05668000 r-xp 00000000 00:05 1 /usr/lib/libtestcmd.so\n"
            b"14000000-14096000 rw-s 22ab2000 00:05 2 /dev/stream\n"
        )
        return uc, code, on_off, off_off, cfg_off, call, st, bus_info, set_lv, set_fn

    def test_bus1_menu_playback_gating_pauses_ettr_and_clears_hud(self):
        uc, code, on_off, off_off, _, call, st, bus_info, set_lv, _ = self._setup_bus1(max_w2=40000, lv_ret=0)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss + 4, bytes([3]))  # Auto-ETTR = On (OPD)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        self.assertEqual(call(on_off), 0)
        self.assertNotEqual(struct.unpack("<I", uc.mem_read(bss + 0x70, 4))[0], 0)  # bus_api_va set
        self.assertEqual(uc.mem_read(bss + 0x78, 1)[0], 1)  # ev_sub == 1
        self.assertEqual(uc.mem_read(bss + 0x7A, 1)[0], 1)  # ui_paused == 1 (Menu/PB)
        self.assertEqual(struct.unpack("<I", uc.mem_read(bss + 0x48, 4))[0], 0)  # HUD NOT drawn in Menu

        # Run 5 worker ticks in Menu/PB -> EB must stay 0, ui_paused stays 1
        t = [0]
        def on_sleep(uc_: Uc) -> None:
            t[0] += 1
            if t[0] == 5:
                self.assertEqual(struct.unpack("<b", uc_.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)
                set_lv(1)  # Exit Menu back to Live View!
            if t[0] >= 10:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(uc.mem_read(bss + 0x7A, 1)[0], 0)  # ui_paused cleared
        self.assertGreater(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)  # ETTR resumed
        self.assertEqual(call(off_off), 0)
        self.assertEqual(uc.mem_read(bss + 0x78, 1)[0], 0)  # ev_sub detached

    def test_bus1_s1_half_press_pauses_ettr(self):
        uc, code, on_off, off_off, _, call, st, bus_info, _, _ = self._setup_bus1(max_w2=40000, lv_ret=1)
        bss = CODE_BASE + len(code)
        uc.mem_write(bss + 0, bytes([1]))  # DualGain = Stock
        uc.mem_write(bss + 4, bytes([3]))  # Auto-ETTR = On (OPD)
        uc.mem_write(EB_PAGE_PA + EB_VAL_OFF, struct.pack("<b", 0))
        self.assertEqual(call(on_off), 0)
        cb = bus_info["cb"]
        user = bus_info["user"]

        def send_ev(ev_id: int) -> None:
            uc.reg_write(UC_ARM_REG_R0, ev_id)
            uc.reg_write(UC_ARM_REG_R1, 0)
            uc.reg_write(UC_ARM_REG_R2, 0)
            uc.reg_write(UC_ARM_REG_R3, 0)
            uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
            uc.mem_write(STACK_TOP, struct.pack("<I", user))
            uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
            uc.emu_start(cb | 1, STOP_ADDR)

        send_ev(0x15010022)  # SIQ_KEY_S1_PRESS_A
        self.assertEqual(uc.mem_read(bss + 0x79, 1)[0], 1)  # s1_held == 1

        # Phase 1: 5 worker ticks with S1 held -> EB must stay 0 and ui_paused == 1
        t = [0]
        def on_sleep_held(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 5:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep_held
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(uc.mem_read(bss + 0x7A, 1)[0], 1)
        self.assertEqual(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)

        # Phase 2: release S1 via callback outside emu_start, then run 5 ticks -> ETTR resumes!
        send_ev(0x15010021)  # SIQ_KEY_S1_REL_A
        self.assertEqual(uc.mem_read(bss + 0x79, 1)[0], 0)  # s1_held == 0
        uc.mem_write(bss + 8, struct.pack("<I", 1))
        t[0] = 0
        def on_sleep_rel(uc_: Uc) -> None:
            t[0] += 1
            if t[0] >= 5:
                uc_.mem_write(bss + 8, struct.pack("<I", 0))
        st["sleep"] = on_sleep_rel
        uc.reg_write(UC_ARM_REG_R0, st["clone"]["gen"])
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.emu_start(st["clone"]["fn"] | 1, STOP_ADDR)
        self.assertEqual(uc.mem_read(bss + 0x7A, 1)[0], 0)  # ui_paused == 0
        self.assertGreater(struct.unpack("<b", uc.mem_read(EB_PAGE_PA + EB_VAL_OFF, 1))[0], 0)
        self.assertEqual(call(off_off), 0)


if __name__ == "__main__":
    unittest.main()
