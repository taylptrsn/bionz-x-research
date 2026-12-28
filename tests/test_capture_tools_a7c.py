"""Offline verification of mods/capture_tools/CaptureTools.mod (SMOD v2 + BUS1 v3).

Unicorn execution against stubbed libObj.so PLT+Thumb functions, a fabricated
/proc/self/maps (svc emulation), fake ShimState and MlBusApi:
  - format/SMNU/README SHA-256;
  - arm (ev -90, render BEFORE +20; capture NOT held while armed);
  - S2 trigger swallow + capture_owner acquisition;
  - Bulb Timer virtual hold (press ... release), including release-on-abort;
  - Intervalometer pulse cadence, finite and continuous modes;
  - tool-Off / capture-busy refusals, pthread_create failure recovery
    (capture released), bounded ct_off join/detach under a mid-sequence race.
"""
from __future__ import annotations

import hashlib
import re
import struct
import unittest
from pathlib import Path

from src.a6400.mod_manager.smod import (
    SMOD_V2_FLAG_SUBMENU,
    parse_smod,
)

ROOT = Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / "mods" / "capture_tools"
MOD_PATH = MOD_DIR / "CaptureTools.mod"
README_PATH = MOD_DIR / "README.md"

try:
    import unicorn as uc
    from unicorn import arm_const as A
except ModuleNotFoundError:
    uc = None
    A = None

LIBOBJ_RUN_BASE = 0x40000000
TESTCMD_RUN_BASE = 0x30000000
SHIM_BASE = 0x31000000
BUS_BASE = 0x32000000
STUB_BASE = 0x33000000
OSD_A_RUN = 0x34000000
OSD_B_RUN = 0x35000000
MOD_BASE = 0x50000000
STACK_TOP = 0x60010000
EVTMGR_OBJ = 0x70002000

OFF_PTHREAD_CREATE = 0x0010C600
OFF_PTHREAD_DETACH = 0x00109FEC
OFF_PTHREAD_JOIN = 0x00109CA8
OFF_USLEEP = 0x0010FB50
OFF_ZNWJ = 0x00108C44
OFF_G_PEVTMGR = 0x0148D210
OFF_EVENT_CTOR = 0x008A02E8
OFF_EVENT_PUSH = 0x008A1894

ST_ARMED = 32
ST_RUNNING = 36
ST_WORKER_ACTIVE = 40
ST_SHOTS_DONE = 44
ST_CAPTURE_HELD = 56
ST_BULB_HOLDING = 60
ST_LAST_ERR = 80

FAKE_MAPS = (
    f"{TESTCMD_RUN_BASE:08x}-{TESTCMD_RUN_BASE + 0x3000:08x} r-xp 00000000 00:00 0 /usr/lib/libtestcmd.so\n"
    f"{LIBOBJ_RUN_BASE:08x}-{LIBOBJ_RUN_BASE + 0x1500000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
    f"{OSD_A_RUN:08x}-{OSD_A_RUN + 0x100000:08x} rw-p 22ab2000 00:00 0 /dev/osd_a\n"
    f"{OSD_B_RUN:08x}-{OSD_B_RUN + 0x100000:08x} rw-p 22b48000 00:00 0 /dev/osd_b\n"
).encode()


def _int8(v: int) -> int:
    v &= 0xFF
    return v - 256 if v & 0x80 else v


def _parse_header(raw: bytes):
    mod = parse_smod(raw, require_align8=True)
    _, _, _, _, code_len, _, _, on_off, off_off, n_hooks = struct.unpack_from("<III32s6I", raw, 0)
    hdr_end = 68 + n_hooks * 40
    code = raw[hdr_end : hdr_end + code_len]
    off = hdr_end + code_len
    if mod.flags & 4:  # SMOD_V2_FLAG_RELOC: skip RLC1 block before SMNU
        rmagic, n_libs, n_rel = struct.unpack_from("<IHH", raw, off)
        assert rmagic == 0x31434C52
        off += 8 + 32 * n_libs + 4 * n_rel + 4
    smnu = None
    if mod.flags & SMOD_V2_FLAG_SUBMENU:
        smagic, n_items, bss_off, _, cfg_off = struct.unpack_from("<IBBHI", raw, off)
        assert smagic == 0x554E4D53
        smnu = (n_items, bss_off, cfg_off)
    return mod, code, on_off, off_off, smnu


class TestCaptureToolsA7CFormat(unittest.TestCase):
    def test_smod_format_and_readme_sha256(self):
        raw = MOD_PATH.read_bytes()
        mod, _, on_off, off_off, smnu = _parse_header(raw)
        self.assertEqual(mod.version, 2)
        self.assertEqual(mod.name, "Capture Tools")
        self.assertEqual(mod.flags & 4, 0, "CaptureTools.mod must not emit empty RLC1 trailer")
        self.assertEqual(mod.bss_size, 84)
        self.assertEqual(len(mod.hooks), 0)
        self.assertTrue(on_off & 1)
        self.assertTrue(off_off & 1)
        self.assertIsNotNone(smnu)
        self.assertEqual(smnu[0], 4)
        self.assertEqual(smnu[1], 0)
        self.assertTrue(smnu[2] & 1)

        sha = hashlib.sha256(raw).hexdigest()
        m = re.search(r"SHA-256:\s*`([0-9a-f]{64})`", README_PATH.read_text(encoding="utf-8"))
        self.assertIsNotNone(m, "README.md missing SHA-256 line")
        self.assertEqual(sha, m.group(1))


@unittest.skipIf(uc is None, "unicorn is not installed")
class TestCaptureToolsA7CUnicorn(unittest.TestCase):
    ST_EV_SUB = STUB_BASE + 0x000
    ST_RENDER_SUB = STUB_BASE + 0x010
    ST_CAPTURE_ACQ = STUB_BASE + 0x020
    ST_CAPTURE_REL = STUB_BASE + 0x030
    ST_CLEANUP = STUB_BASE + 0x040

    def _new_emu(self):
        raw = MOD_PATH.read_bytes()
        mod, code, on_off, off_off, smnu = _parse_header(raw)
        bss_base = MOD_BASE + len(code)

        emu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        emu.mem_map(LIBOBJ_RUN_BASE, 0x01500000)
        emu.mem_map(TESTCMD_RUN_BASE, 0x00004000)
        emu.mem_map(SHIM_BASE, 0x00001000)
        emu.mem_map(BUS_BASE, 0x00001000)
        emu.mem_map(STUB_BASE, 0x00001000)
        emu.mem_map(OSD_A_RUN, 0x00100000)
        emu.mem_map(OSD_B_RUN, 0x00100000)
        emu.mem_map(MOD_BASE, 0x10000)
        emu.mem_map(STACK_TOP - 0x10000, 0x10000)
        emu.mem_map(0x70000000, 0x10000)

        for slot in (0x000, 0x010, 0x020, 0x030, 0x040):
            emu.mem_write(STUB_BASE + slot, b"\x70\x47")

        emu.mem_write(TESTCMD_RUN_BASE + 0x2800, struct.pack("<I", SHIM_BASE))
        emu.mem_write(SHIM_BASE + 0x00, struct.pack("<I", 0x4853324D))
        emu.mem_write(SHIM_BASE + 0x34, struct.pack("<I", 0x31535542))
        emu.mem_write(SHIM_BASE + 0x38, struct.pack("<I", BUS_BASE))
        emu.mem_write(BUS_BASE + 0x00, struct.pack("<I", 0x31535542))
        emu.mem_write(BUS_BASE + 0x04, struct.pack("<I", 3))
        emu.mem_write(BUS_BASE + 0x08, struct.pack("<I", 0xFFFFFFFF))
        emu.mem_write(BUS_BASE + 0x10, struct.pack("<I", self.ST_EV_SUB | 1))
        emu.mem_write(BUS_BASE + 0x1C, struct.pack("<I", self.ST_RENDER_SUB | 1))
        emu.mem_write(BUS_BASE + 0x54, struct.pack("<I", self.ST_CLEANUP | 1))
        emu.mem_write(BUS_BASE + 0x7C, struct.pack("<I", self.ST_CAPTURE_ACQ | 1))
        emu.mem_write(BUS_BASE + 0x80, struct.pack("<I", self.ST_CAPTURE_REL | 1))

        emu.mem_write(MOD_BASE, code)
        emu.mem_write(bss_base, b"\x00" * mod.bss_size)
        emu.mem_write(LIBOBJ_RUN_BASE + OFF_G_PEVTMGR, struct.pack("<I", EVTMGR_OBJ))
        emu.mem_write(MOD_BASE + 0xF000, b"\x00\xbf\x00\xbf")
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

    def _run_scenario(self, cfg_bytes, fail_pthread=False, capture_busy=False,
                      abort_after_usleep=None, abort_arg_us=1000000):
        """abort_after_usleep: after N usleep(abort_arg_us) calls in the worker,
        run ct_off nested once (bounded-join poll sees worker still active)."""
        emu, mod, code, on_off, off_off, bss_base = self._new_emu()
        emu.mem_write(bss_base, cfg_bytes)

        rec = {"ev_sub": [], "render_sub": [], "capture_acq": [], "capture_rel": [],
               "cleanup": [], "events": [], "created": [], "detached": [], "joined": [],
               "ev_rc": []}
        param_ints = {}
        next_ev = [0x70003000]
        next_tid = [100]
        maps_cursor = [0]
        usleep_count = [0]
        aborted = [False]

        stubs = {
            LIBOBJ_RUN_BASE + OFF_PTHREAD_CREATE: "pthread_create",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_DETACH: "pthread_detach",
            LIBOBJ_RUN_BASE + OFF_PTHREAD_JOIN: "pthread_join",
            LIBOBJ_RUN_BASE + OFF_USLEEP: "usleep",
            LIBOBJ_RUN_BASE + OFF_ZNWJ: "znwj",
            LIBOBJ_RUN_BASE + OFF_EVENT_CTOR: "event_ctor",
            LIBOBJ_RUN_BASE + OFF_EVENT_PUSH: "event_push",
            self.ST_EV_SUB: "bus_ev_subscribe",
            self.ST_RENDER_SUB: "bus_render_subscribe",
            self.ST_CAPTURE_ACQ: "bus_capture_acquire",
            self.ST_CAPTURE_REL: "bus_capture_release",
            self.ST_CLEANUP: "bus_cleanup_owner",
        }
        thumb_stubs = {
            LIBOBJ_RUN_BASE + OFF_EVENT_CTOR,
            LIBOBJ_RUN_BASE + OFF_EVENT_PUSH,
            self.ST_EV_SUB, self.ST_RENDER_SUB, self.ST_CAPTURE_ACQ,
            self.ST_CAPTURE_REL, self.ST_CLEANUP,
        }
        for addr in stubs:
            if addr not in thumb_stubs:
                emu.mem_write(addr, b"\x1e\xff\x2f\xe1")
            elif LIBOBJ_RUN_BASE <= addr < LIBOBJ_RUN_BASE + 0x1500000:
                emu.mem_write(addr, b"\x70\x47")

        regs = (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3,
                A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R7, A.UC_ARM_REG_SP, A.UC_ARM_REG_LR)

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
            elif name == "znwj":
                ev = next_ev[0]
                next_ev[0] += 0x40
                u.reg_write(A.UC_ARM_REG_R0, ev)
            elif name == "event_ctor":
                param_ints[r0] = r1
            elif name == "event_push":
                rec["events"].append(param_ints.get(r1))
            elif name == "bus_ev_subscribe":
                rec["ev_sub"].append((r0, _int8(r1), r2))
                u.reg_write(A.UC_ARM_REG_R0, 11)
            elif name == "bus_render_subscribe":
                rec["render_sub"].append((r0, r1, _int8(r2), r3))
                u.reg_write(A.UC_ARM_REG_R0, 13)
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
                if abort_after_usleep is not None and r0 == abort_arg_us and not aborted[0]:
                    usleep_count[0] += 1
                    if usleep_count[0] >= abort_after_usleep:
                        aborted[0] = True
                        saved = [u.reg_read(r) for r in regs]
                        u.reg_write(A.UC_ARM_REG_R0, 0)
                        u.reg_write(A.UC_ARM_REG_LR, (MOD_BASE + 0xF000) | 1)
                        u.emu_start((MOD_BASE + off_off) | 1, MOD_BASE + 0xF000)
                        for reg, val in zip(regs, saved):
                            u.reg_write(reg, val)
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
            else:
                u.reg_write(A.UC_ARM_REG_R0, 0)

        h = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=LIBOBJ_RUN_BASE, end=LIBOBJ_RUN_BASE + 0x1500000)
        h2 = emu.hook_add(uc.UC_HOOK_INTR, on_svc)
        h3 = emu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=STUB_BASE, end=STUB_BASE + 0x1000)

        on_rc = self._call(emu, MOD_BASE + on_off, r0=1)
        rec["on_rc"] = on_rc
        if rec["ev_sub"]:
            ev_cb = rec["ev_sub"][0][2]
            rec["ev_rc"].append(self._call(emu, ev_cb, r0=0x15010032))
        if rec["created"]:
            self._call(emu, rec["created"][0][1], r0=0, sp=STACK_TOP - 0x2000)
        if not abort_after_usleep:
            # clean shutdown after natural worker completion
            self._call(emu, MOD_BASE + off_off, r0=0)
        emu.hook_del(h)
        emu.hook_del(h2)
        emu.hook_del(h3)
        rec["bss_base"] = bss_base
        return emu, rec

    def test_bulb_timer_hold_and_release(self):
        # Mode=1 (Bulb), Bulb idx 0 (10 s)
        emu, rec = self._run_scenario(bytes([1, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(rec["on_rc"], 0)
        self.assertEqual(rec["ev_sub"][0][1], -90)
        self.assertEqual(rec["render_sub"][0][1:3], (0, 20))
        self.assertEqual(rec["ev_rc"], [1])  # trigger press swallowed
        self.assertEqual(len(rec["capture_acq"]), 1)
        self.assertEqual(rec["events"], [0x15010032, 0x15010031])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_SHOTS_DONE), 1)
        # ct_off after completion: join + cleanup; capture released once (worker exit)
        self.assertEqual(rec["joined"], [rec["created"][0][0]])
        self.assertEqual(len(rec["capture_rel"]), 1)
        self.assertEqual(len(rec["cleanup"]), 1)

    def test_bulb_abort_still_posts_release(self):
        # abort (nested ct_off) after 3 x 1 s bulb ticks
        emu, rec = self._run_scenario(bytes([1, 0, 0, 0, 0, 0, 0, 0]),
                                      abort_after_usleep=3, abort_arg_us=1000000)
        self.assertEqual(rec["events"], [0x15010032, 0x15010031])
        self.assertEqual(rec["detached"], [rec["created"][0][0]])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_BULB_HOLDING), 0)

    def test_intervalometer_five_shots(self):
        # Mode=2 (Interval), Interval idx 0 (1 s), Shots idx 0 (5)
        emu, rec = self._run_scenario(bytes([2, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(rec["events"], [0x15010032, 0x15010031] * 5)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_SHOTS_DONE), 5)

    def test_interval_continuous_abort(self):
        # Shots idx 5 (Cont); abort on the 21st 100 ms chunk (frame 3's wait)
        emu, rec = self._run_scenario(bytes([2, 0, 0, 5, 0, 0, 0, 0]),
                                      abort_after_usleep=21, abort_arg_us=100000)
        self.assertEqual(rec["events"], [0x15010032, 0x15010031] * 3)
        self.assertEqual(rec["detached"], [rec["created"][0][0]])

    def test_tool_off_refuses_start_and_passes_press(self):
        emu, rec = self._run_scenario(bytes([0, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(rec["ev_rc"], [0])  # PASS: stock S2 proceeds
        self.assertEqual(rec["created"], [])
        self.assertEqual(rec["capture_acq"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 5)

    def test_capture_busy_refuses_start(self):
        emu, rec = self._run_scenario(bytes([1, 0, 0, 0, 0, 0, 0, 0]), capture_busy=True)
        self.assertEqual(rec["ev_rc"], [0])
        self.assertEqual(rec["created"], [])
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 3)

    def test_pthread_create_failure_releases_capture(self):
        emu, rec = self._run_scenario(bytes([1, 0, 0, 0, 0, 0, 0, 0]), fail_pthread=True)
        self.assertEqual(rec["ev_rc"], [0])
        self.assertEqual(len(rec["capture_acq"]), 1)
        self.assertEqual(len(rec["capture_rel"]), 1)  # released on create failure; ct_off does not re-release
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_LAST_ERR), 4)
        self.assertEqual(self._state_u32(emu, rec["bss_base"], ST_CAPTURE_HELD), 0)


if __name__ == "__main__":
    unittest.main()
