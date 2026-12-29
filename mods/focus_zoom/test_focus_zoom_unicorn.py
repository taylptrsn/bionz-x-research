"""Dual-base Unicorn 2.1.4 verification for FocusZoom.mod (EVF Lever 4, pure BUS1 v3)."""
import os
import struct
import sys
import unittest
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.a6400.mod_manager.smod import parse_smod  # noqa: E402
from tools.research.pack_mod import extract_elf_text  # noqa: E402
from src.a6400.testing.align_guard import install_arm_align8_trap  # noqa: E402

MOD_PATH = ROOT / "mods" / "focus_zoom" / "FocusZoom.mod"
BUILD_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else Path("/tmp/focus-zoom-build")
ELF_PATH = Path(os.environ.get("FOCUS_ZOOM_ELF", str(BUILD_DIR / "focus_zoom.elf")))

KEY_ZOOM_P = 0x15010172
KEY_ZOOM_R = 0x15010171
KEY_DEL_P = 0x150100E2
KEY_DEL_R = 0x150100E1
KEY_REC_P = 0x150104C2
KEY_REC_R = 0x150104C1
KEY_AFON_P = 0x150103B2
KEY_AFON_R = 0x150103B1
KEY_S1_R = 0x15010021
KEY_S2_R = 0x15010031
KEY_MENU_P = 0x150100F2
KEY_PLAY_P = 0x150100D2
KEY_POWER_OFF = 0x15010012
UI_DRAIN_EVT = 0x150FFF01


class FocusZoomHarness:
    def __init__(self, base: int = 0x42000000, bus_ver: int = 3):
        self.base = base
        self.STOP = 0x5F000000
        self.STACK = 0x5E010000
        self.TC = 0x05800000
        self.SHIM = 0x5A000000
        self.BUS = 0x5A001000
        self.STUB = 0x5D000000

        self.live_view = 1
        self.panel_dev = 1
        self.fn_menu = 0
        self.classic_disp = 0
        self.modal_owner = 0
        self.capture_owner = 0
        self.now_ms = 1000
        self.ev_subs = {}
        self.drain_subs = {}
        self.pushed = []
        self.next_h = 10
        self.fds = {}
        self.nfd = 3
        self.files = {
            "/proc/self/maps": (
                f"{self.TC:08x}-{self.TC + 0x4000:08x} r-xp 00000000 fc:0f 100 /usr/lib/libtestcmd.so\n"
            ).encode()
        }

        self.m = m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        raw = MOD_PATH.read_bytes()
        self.info = parse_smod(raw, require_align8=True)
        code = raw[68:68 + self.info.code_size]
        _, _, self.syms = extract_elf_text(ELF_PATH.read_bytes(), expected_code_addr=0)
        self.bss = base + self.info.code_size

        map_sz = (self.info.code_size + self.info.bss_size + 0xFFF) & ~0xFFF
        m.mem_map(base, map_sz, uc.UC_PROT_ALL)
        m.mem_write(base, code)
        for addr, sz in (
            (self.STOP, 0x1000),
            (self.STACK - 0x10000, 0x10000),
            (self.TC, 0x4000),
            (self.SHIM, 0x2000),
            (self.STUB, 0x1000),
        ):
            m.mem_map(addr, sz, uc.UC_PROT_ALL)

        m.mem_write(self.TC + 0x2800, struct.pack("<I", self.SHIM))
        m.mem_write(self.SHIM, struct.pack("<15I", 0x4853324D, *([0] * 12), 0x31535542, self.BUS))

        self.stub_map = {}
        names = [
            ("ev_sub", 16), ("ev_unsub", 20), ("push_event", 24),
            ("query_lv", 60),
            ("ui_drain_reg", 88), ("ui_drain_unreg", 92),
            ("modal_get_owner", 120), ("capture_get_owner", 132),
            ("query_panel_dev", 136), ("query_classic", 140), ("query_fn", 144),
        ]
        m.mem_write(self.BUS, struct.pack("<4I", 0x31535542, bus_ver, 0x1FF, 0))
        for i, (nm, off) in enumerate(names):
            va = self.STUB + i * 4
            m.mem_write(va, b"\x70\x47\x00\xbf")
            self.stub_map[va] = nm
            m.mem_write(self.BUS + off, struct.pack("<I", va | 1))

        install_arm_align8_trap(m, align=8)
        m.hook_add(uc.UC_HOOK_INTR, self._on_svc)
        m.hook_add(uc.UC_HOOK_CODE, self._on_code)

    def _ret(self, v=0):
        self.m.reg_write(A.UC_ARM_REG_R0, v & 0xFFFFFFFF)
        self.m.reg_write(A.UC_ARM_REG_PC, self.m.reg_read(A.UC_ARM_REG_LR))

    def _cstr(self, a):
        b = bytearray()
        while (c := self.m.mem_read(a, 1)[0]):
            b.append(c)
            a += 1
        return b.decode(errors="replace")

    def _on_code(self, m, pc, sz, _):
        nm = self.stub_map.get(pc)
        if not nm:
            return
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(4)]
        if nm == "ev_sub":
            h = self.next_h
            self.next_h += 1
            prio = struct.unpack("<b", bytes([r[1] & 0xFF]))[0]
            self.ev_subs[h] = (r[0], prio, r[2], r[3])
            self._ret(h)
        elif nm == "ev_unsub":
            self.ev_subs.pop(r[0], None)
            self._ret(0)
        elif nm == "ui_drain_reg":
            h = self.next_h
            self.next_h += 1
            self.drain_subs[h] = (r[0], r[1], r[2])
            self._ret(h)
        elif nm == "ui_drain_unreg":
            self.drain_subs.pop(r[0], None)
            self._ret(0)
        elif nm == "push_event":
            self.pushed.append((r[0], r[1] & 0xFF, r[2] & 0xFF))
            self._ret(1)
        elif nm == "query_lv":
            self._ret(self.live_view)
        elif nm == "modal_get_owner":
            self._ret(self.modal_owner)
        elif nm == "capture_get_owner":
            self._ret(self.capture_owner)
        elif nm == "query_panel_dev":
            self._ret(self.panel_dev)
        elif nm == "query_classic":
            self._ret(self.classic_disp)
        elif nm == "query_fn":
            self._ret(self.fn_menu)

    def _on_svc(self, m, intno, _):
        if intno != 2:
            raise AssertionError(f"unexpected intr {intno}")
        nr = m.reg_read(A.UC_ARM_REG_R7)
        a0 = m.reg_read(A.UC_ARM_REG_R0)
        a1 = m.reg_read(A.UC_ARM_REG_R1)
        a2 = m.reg_read(A.UC_ARM_REG_R2)
        if nr == 5:  # open
            path = self._cstr(a0)
            if path == "/proc/self/maps":
                fd = self.nfd; self.nfd += 1
                self.fds[fd] = [path, self.files[path], 0]
                m.reg_write(A.UC_ARM_REG_R0, fd)
            else:
                m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFF & (-2))
        elif nr == 3:  # read
            ent = self.fds.get(a0)
            if not ent:
                m.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                chunk = ent[1][ent[2]:ent[2] + a2]
                m.mem_write(a1, chunk)
                ent[2] += len(chunk)
                m.reg_write(A.UC_ARM_REG_R0, len(chunk))
        elif nr == 6:  # close
            self.fds.pop(a0, None)
            m.reg_write(A.UC_ARM_REG_R0, 0)
        elif nr == 263:  # clock_gettime
            sec = self.now_ms // 1000
            nsec = (self.now_ms % 1000) * 1_000_000
            m.mem_write(a1, struct.pack("<ii", sec, nsec))
            m.reg_write(A.UC_ARM_REG_R0, 0)
        else:
            m.reg_write(A.UC_ARM_REG_R0, 0)

    def call(self, addr: int, *args: int) -> int:
        m = self.m
        m.reg_write(A.UC_ARM_REG_SP, self.STACK)
        m.reg_write(A.UC_ARM_REG_LR, self.STOP | 1)
        for i, v in enumerate(args[:4]):
            m.reg_write(getattr(A, f"UC_ARM_REG_R{i}"), v & 0xFFFFFFFF)
        if len(args) > 4:
            sp = self.STACK - ((4 * (len(args) - 4) + 7) & ~7)
            m.reg_write(A.UC_ARM_REG_SP, sp)
            for i, v in enumerate(args[4:]):
                m.mem_write(sp + i * 4, struct.pack("<I", v & 0xFFFFFFFF))
        m.emu_start(addr | 1, self.STOP)
        return m.reg_read(A.UC_ARM_REG_R0)

    def on(self):
        self.call(self.base + self.syms["fz_on"], 0)

    def off(self):
        self.call(self.base + self.syms["fz_off"], 0)

    def set_cfg(self, idx: int, val: int):
        self.m.mem_write(self.bss + 4 + idx, bytes([val]))
        self.call(self.base + self.syms["fz_cfg"], idx)

    def ev(self, event_id: int) -> int:
        assert self.ev_subs, "not subscribed to ev"
        _, _, cb, user = next(iter(self.ev_subs.values()))
        return self.call(cb, event_id, 0, 0, 0, user)

    def drain(self):
        assert self.drain_subs, "not subscribed to ui_drain"
        _, cb, user = next(iter(self.drain_subs.values()))
        self.call(cb, user)

    def zoom_stage(self) -> int:
        return struct.unpack("<I", self.m.mem_read(self.bss + 0x20, 4))[0]


class TestFocusZoomUnicorn(unittest.TestCase):
    def test_smod_contract(self):
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        self.assertEqual(info.name, "FocusZoom")
        self.assertEqual(info.code_size % 8, 0)
        self.assertEqual(info.hook_count, 0)
        self.assertFalse(info.auto_on)
        self.assertFalse(info.has_reloc)
        self.assertTrue(info.has_submenu)
        smnu_off = 68 + info.code_size
        magic, count, bss_off, _pad = struct.unpack_from("<4sBBH", raw, smnu_off)
        self.assertEqual(magic, b"SMNU")
        self.assertEqual(count, 5)
        self.assertEqual(bss_off, 4)

    def test_trash_punch_and_cycle(self):
        h = FocusZoomHarness()
        h.on()
        self.assertEqual(len(h.ev_subs), 1)
        self.assertEqual(len(h.drain_subs), 1)
        _, prio, _, _ = next(iter(h.ev_subs.values()))
        self.assertEqual(prio, -35)

        # 1x -> 5.9x (2 zoom pairs)
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        self.assertEqual(h.ev(KEY_DEL_R), 1)
        self.assertEqual(h.pushed, [(UI_DRAIN_EVT, 4, 3)])
        h.pushed.clear()
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)
        self.assertEqual(h.pushed, [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)] * 2)

        # Now in FOCUS_MAGNIFICATION (live_view == 0); cycle 5.9x -> 11.7x (1 pair)
        h.live_view = 0
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        self.assertEqual(h.ev(KEY_DEL_R), 1)
        h.drain()
        self.assertEqual(h.zoom_stage(), 2)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)])

        # Cycle 11.7x -> 1x (1 pair)
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        self.assertEqual(h.ev(KEY_DEL_R), 1)
        h.drain()
        self.assertEqual(h.zoom_stage(), 0)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)])

        h.off()
        self.assertEqual(len(h.ev_subs), 0)
        self.assertEqual(len(h.drain_subs), 0)

    def test_toggle_modes(self):
        h = FocusZoomHarness()
        h.on()
        # Mode 1: 5.9x <-> 1x
        h.set_cfg(1, 1)
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        h.ev(KEY_DEL_R)
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)
        h.live_view = 0
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        h.ev(KEY_DEL_R)
        h.drain()
        self.assertEqual(h.zoom_stage(), 0)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)] * 2)

        # Mode 2: 11.7x <-> 1x
        h.live_view = 1
        h.set_cfg(1, 2)
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        h.ev(KEY_DEL_R)
        h.drain()
        self.assertEqual(h.zoom_stage(), 2)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)] * 3)

    def test_auto_cancel_s2_and_s1(self):
        h = FocusZoomHarness()
        h.on()
        h.ev(KEY_DEL_P)
        h.ev(KEY_DEL_R)
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)

        # S2 release auto-cancels passively (never swallowed)
        h.live_view = 0
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_S2_R), 0)
        h.drain()
        self.assertEqual(h.zoom_stage(), 0)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)] * 2)

        # If camera already exited to Live View, drain skips pushing zoom keys
        h.live_view = 1
        h.ev(KEY_DEL_P)
        h.ev(KEY_DEL_R)
        h.drain()
        h.live_view = 0
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_S2_R), 0)
        h.live_view = 1
        h.drain()
        self.assertEqual(h.zoom_stage(), 0)
        self.assertEqual(h.pushed, [(UI_DRAIN_EVT, 4, 3)])

        # S1 release auto-cancel
        h.set_cfg(2, 1)
        h.ev(KEY_DEL_P)
        h.ev(KEY_DEL_R)
        h.drain()
        h.live_view = 0
        h.pushed.clear()
        self.assertEqual(h.ev(KEY_S1_R), 0)
        h.drain()
        self.assertEqual(h.zoom_stage(), 0)
        self.assertEqual(h.pushed[1:], [(KEY_ZOOM_P, 4, 1), (KEY_ZOOM_R, 4, 1)] * 2)

    def test_evf_only_gate_and_afon_dbltap(self):
        h = FocusZoomHarness()
        h.on()
        h.set_cfg(3, 1)  # EVF Only
        h.panel_dev = 1
        self.assertEqual(h.ev(KEY_DEL_P), 0)
        h.panel_dev = 2
        self.assertEqual(h.ev(KEY_DEL_P), 1)
        self.assertEqual(h.ev(KEY_DEL_R), 1)
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)

        # AF-ON double-tap within 400 ms
        h.live_view = 1
        h.set_cfg(0, 2)
        h.set_cfg(3, 0)
        h.pushed.clear()
        h.now_ms = 2000
        self.assertEqual(h.ev(KEY_AFON_P), 0)
        self.assertEqual(h.ev(KEY_AFON_R), 0)
        h.now_ms = 2350
        self.assertEqual(h.ev(KEY_AFON_P), 1)
        self.assertEqual(h.ev(KEY_AFON_R), 1)
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)

        # Outside 400 ms window passes through
        h.live_view = 1
        h.now_ms = 3000
        self.assertEqual(h.ev(KEY_AFON_P), 0)
        h.now_ms = 3500
        self.assertEqual(h.ev(KEY_AFON_P), 0)

    def test_gates_and_resets(self):
        h = FocusZoomHarness()
        h.on()
        # Playback / Menu passthrough
        h.live_view = 0
        self.assertEqual(h.ev(KEY_DEL_P), 0)
        # Modal / capture preemption
        h.live_view = 1
        h.modal_owner = 0x12340000
        self.assertEqual(h.ev(KEY_DEL_P), 0)
        h.modal_owner = 0
        h.capture_owner = 0x56780000
        self.assertEqual(h.ev(KEY_DEL_P), 0)
        h.capture_owner = 0
        # Top REC trigger
        h.set_cfg(0, 1)
        self.assertEqual(h.ev(KEY_REC_P), 1)
        self.assertEqual(h.ev(KEY_REC_R), 1)
        h.drain()
        self.assertEqual(h.zoom_stage(), 1)
        # MENU resets stage
        h.live_view = 0
        self.assertEqual(h.ev(KEY_MENU_P), 0)
        self.assertEqual(h.zoom_stage(), 0)
        # POWER_OFF resets stage and passes through
        h.live_view = 1
        h.ev(KEY_REC_P)
        h.ev(KEY_REC_R)
        h.drain()
        self.assertEqual(h.ev(KEY_POWER_OFF), 0)
        self.assertEqual(h.zoom_stage(), 0)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestFocusZoomUnicorn)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
