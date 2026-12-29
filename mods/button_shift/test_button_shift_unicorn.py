"""Dual-base Unicorn verification for ButtonShift.mod (ILCE-7C FW 2.03, BUS1 v3).

Covers:
  - SMOD v2 / ALIGN(8) / 7-row SMNU defaults & option contracts
  - dual-base lifecycle, ev -40 / lock +40 / render -20 / ui_drain subscriptions
  - Trash/C Hold 350 ms, Tap C LV, QuickDrawer Glove Hold C precedence
  - Top REC 5-way enum (Pure Shift, Shift+TapREC, Latch MyDial, Tap FilmSim)
  - My Dial shelf HUD, amber 2 px accent, shrinking 5 s bar, timeout, modal release
  - EV 0x15060030 interception, ui_drain-marshaled +0x54aeb4, 4 bomb paths, Soft-Hold/Warn
  - ev +40 wheel / L-R lock gating and cleanup
"""
from __future__ import annotations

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

MOD_PATH = ROOT / "mods" / "button_shift" / "ButtonShift.mod"
ELF_PATH = Path(os.environ.get("BUTTON_SHIFT_ELF", "/tmp/button-shift-build/button_shift.elf"))

KEY_POWER_OFF = 0x15010012
KEY_S1_P = 0x15010022
KEY_S1_R = 0x15010021
KEY_LEFT_P = 0x15010082
KEY_RIGHT_P = 0x15010072
KEY_MENU_P = 0x150100F2
KEY_TRASH_P = 0x150100E2
KEY_TRASH_R = 0x150100E1
KEY_REC_P = 0x150104C2
KEY_REC_R = 0x150104C1
KEY_MODE = 0x15070050
KEY_WHEEL_CW = 0x1507004A
KEY_WHEEL_CCW = 0x1507004B
KEY_DIAL_CW = 0x1507003A
KEY_EV_DIAL = 0x15060030


class ButtonShiftHarness:
    def __init__(self, base: int, caps: int = 0x1FF, bus_ver: int = 3):
        self.base = base
        self.caps = caps
        self.bus_ver = bus_ver
        self.STOP = 0x5F000000
        self.STACK = 0x5E010000
        self.TC = 0x05800000
        self.VIEW = 0x07000000
        self.VIEW_PAGE = self.VIEW + 0x54A000
        self.SHIM = 0x5A000000
        self.BUS = 0x5A001000
        self.UI = 0x5A002000
        self.OSD = 0x5B000000
        self.OSD_PA = 0x23A80000
        self.RECS = 0x5C000000
        self.STUB = 0x5D000000
        self.W, self.H = 640, 480
        self.STRIDE = self.W * 2

        self.now_ms_val = 1000
        self.live_view = 1
        self.panel_dev = 1
        self.fn_menu = 0
        self.classic_disp = 0
        self.ev_subs = {}
        self.rnd_subs = {}
        self.drain_subs = {}
        self.next_h = 20
        self.fds = {}
        self.nfd = 3
        self.modal_owner = 0
        self.push_events = []
        self.ui_mods = ["CineHUD", "ButtonShift", "Film Simulations"]
        self.ui_toggled = []
        self.ev_status_ret = 0
        self.ui_status_calls = 0
        self.files = {
            "/proc/self/maps": (
                f"{self.TC:08x}-{self.TC + 0x4000:08x} r-xp 00000000 fc:0f 100 /usr/lib/libtestcmd.so\n"
                f"{self.VIEW:08x}-{self.VIEW + 0x1000:08x} r-xp 00000000 fc:0f 100 /usr/lib/viewUnified2.so\n"
                f"{self.OSD:08x}-{self.OSD + 0x96000:08x} rw-s {self.OSD_PA:08x} 00:05 1 /dev/stream\n"
            ).encode()
        }

        self.m = m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        code = raw[68:68 + info.code_size]
        _, _, self.syms = extract_elf_text(ELF_PATH.read_bytes(), expected_code_addr=0)
        self.code_size = info.code_size
        self.bss_size = info.bss_size
        self.bss = base + info.code_size

        map_sz = (info.code_size + info.bss_size + 0xFFF) & ~0xFFF
        m.mem_map(base, map_sz, uc.UC_PROT_ALL)
        m.mem_write(base, code)
        # Loader applies all-zero SMNU defaults before ModOn (AUTO_ON=0).
        m.mem_write(self.bss + 4, bytes([0, 0, 0, 0, 0, 0, 0, 0]))
        for addr, sz in (
            (self.STOP, 0x1000),
            (self.STACK - 0x20000, 0x20000),
            (self.TC, 0x4000),
            (self.SHIM, 0x2000),
            (self.UI, 0x1000),
            (self.OSD, 0x96000),
            (self.RECS, 0x1000),
            (self.STUB, 0x1000),
            (self.VIEW_PAGE, 0x1000),
        ):
            m.mem_map(addr, sz, uc.UC_PROT_ALL)

        m.mem_write(self.TC + 0x2800, struct.pack("<I", self.SHIM))
        sh = bytearray(0x40)
        struct.pack_into("<II", sh, 0x00, 0x4853324D, 0)
        struct.pack_into("<II", sh, 0x2C, 0x31304955, self.UI)
        struct.pack_into("<II", sh, 0x34, 0x31535542, self.BUS)
        m.mem_write(self.SHIM, bytes(sh))

        # MlUiApi +0x80 get_mod, +0x84 toggle_mod, +0x88 set_sub_val
        m.mem_write(self.UI, b"\x00" * 0x100)
        m.mem_write(self.UI, struct.pack("<IIIIII", 0x31304955, 2, 0, 0, 0, 0))
        m.mem_write(self.UI + 0x18, struct.pack("<I", len(self.ui_mods)))

        names = [
            ("ev_sub", 16), ("ev_unsub", 20), ("push_ev", 24), ("rnd_sub", 28), ("rnd_unsub", 32),
            ("query_lv", 60), ("drain_sub", 88), ("drain_unsub", 92),
            ("modal_acq", 112), ("modal_rel", 116), ("modal_get", 120),
            ("query_panel_dev", 136), ("query_classic", 140), ("query_fn", 144),
            ("ui_get_mod", 0x80), ("ui_toggle", 0x84),
        ]
        self.stub_map = {}
        m.mem_write(self.BUS, struct.pack("<IIII", 0x31535542, bus_ver, caps, 0))
        for i, (nm, off) in enumerate(names):
            va = self.STUB + i * 4
            m.mem_write(va, b"\x70\x47\x00\xbf")
            self.stub_map[va] = nm
            if nm.startswith("ui_"):
                m.mem_write(self.UI + off, struct.pack("<I", va | 1))
            else:
                m.mem_write(self.BUS + off, struct.pack("<I", va | 1))

        # +0x54aeb4 Thumb function stub (actual entry at +0x54aeb5).
        m.mem_write(self.VIEW + 0x54AEB4, b"\x70\x47")

        rec = bytearray(32)
        struct.pack_into("<HHh", rec, 8, self.H, self.W, 2)
        struct.pack_into("<I", rec, 20, self.OSD_PA)
        m.mem_write(self.RECS, bytes(rec))

        m.hook_add(uc.UC_HOOK_INTR, self._on_svc)
        m.hook_add(uc.UC_HOOK_CODE, self._on_code)
        m.hook_add(uc.UC_HOOK_CODE, self._on_view_code,
                   begin=self.VIEW + 0x54AEB4, end=self.VIEW + 0x54AEB6)

    # ---- stubs ----
    def _ret(self, v=0):
        self.m.reg_write(A.UC_ARM_REG_R0, v & 0xFFFFFFFF)
        self.m.reg_write(A.UC_ARM_REG_PC, self.m.reg_read(A.UC_ARM_REG_LR))

    def _cstr(self, a):
        b = bytearray()
        while (c := self.m.mem_read(a, 1)[0]):
            b.append(c)
            a += 1
        return b.decode(errors="replace")

    def _on_view_code(self, m, pc, sz, _):
        self.ui_status_calls += 1
        self._ret(self.ev_status_ret)

    def _on_code(self, m, pc, sz, _):
        nm = self.stub_map.get(pc)
        if not nm:
            return
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(4)]
        sp = m.reg_read(A.UC_ARM_REG_SP)
        r5 = struct.unpack("<I", m.mem_read(sp, 4))[0]
        if nm == "ev_sub":
            h = self.next_h; self.next_h += 1
            prio = struct.unpack("<b", bytes([r[1] & 0xFF]))[0]
            self.ev_subs[h] = (r[0], prio, r[2], r[3])
            self._ret(h)
        elif nm == "ev_unsub":
            self.ev_subs.pop(r[0], None); self._ret(0)
        elif nm == "push_ev":
            self.push_events.append((r[0], r[1], r[2])); self._ret(0)
        elif nm == "rnd_sub":
            h = self.next_h; self.next_h += 1
            prio = struct.unpack("<b", bytes([r[2] & 0xFF]))[0]
            self.rnd_subs[h] = (r[0], r[1], prio, r[3], r5)
            self._ret(h)
        elif nm == "rnd_unsub":
            self.rnd_subs.pop(r[0], None); self._ret(0)
        elif nm == "drain_sub":
            h = self.next_h; self.next_h += 1
            self.drain_subs[h] = (r[0], r[1], r[2]); self._ret(h)
        elif nm == "drain_unsub":
            self.drain_subs.pop(r[0], None); self._ret(0)
        elif nm == "modal_acq":
            if self.modal_owner in (0, r[0]):
                self.modal_owner = r[0]; self._ret(1)
            else:
                self._ret(0)
        elif nm == "modal_rel":
            if self.modal_owner == r[0]:
                self.modal_owner = 0; self._ret(1)
            else:
                self._ret(0)
        elif nm == "modal_get":
            self._ret(self.modal_owner)
        elif nm == "query_panel_dev":
            self._ret(self.panel_dev)
        elif nm == "query_classic":
            self._ret(self.classic_disp)
        elif nm == "query_fn":
            self._ret(self.fn_menu)
        elif nm == "query_lv":
            self._ret(self.live_view)
        elif nm == "ui_get_mod":
            if r[0] >= len(self.ui_mods):
                self._ret(1)
            else:
                info = bytearray(1180)
                nb = self.ui_mods[r[0]].encode()[:31]
                info[0:len(nb)] = nb
                m.mem_write(r[1], bytes(info))
                self._ret(0)
        elif nm == "ui_toggle":
            self.ui_toggled.append(r[0]); self._ret(0)

    def _on_svc(self, m, intno, _):
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(8)]
        n = r[7]
        if n == 263:
            sec = self.now_ms_val // 1000
            nsec = (self.now_ms_val % 1000) * 1000000
            m.mem_write(r[1], struct.pack("<II", sec, nsec))
            m.reg_write(A.UC_ARM_REG_R0, 0)
        elif n == 5:
            p = self._cstr(r[0])
            if p in self.files or (r[1] & 0x40):
                if r[1] & 0x200:
                    self.files[p] = b""
                fd = self.nfd; self.nfd += 1
                self.fds[fd] = [p, 0]
                m.reg_write(A.UC_ARM_REG_R0, fd)
            else:
                m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFE)
        elif n == 3:
            f = self.fds.get(r[0])
            d = self.files.get(f[0], b"")[f[1]:f[1] + r[2]] if f else b""
            if d:
                m.mem_write(r[1], d)
            if f:
                f[1] += len(d)
            m.reg_write(A.UC_ARM_REG_R0, len(d))
        elif n == 4:
            f = self.fds.get(r[0])
            if f:
                self.files[f[0]] = self.files.get(f[0], b"") + bytes(m.mem_read(r[1], r[2]))
            m.reg_write(A.UC_ARM_REG_R0, r[2])
        elif n == 6:
            self.fds.pop(r[0], None)
            m.reg_write(A.UC_ARM_REG_R0, 0)
        elif n == 19:
            f = self.fds.get(r[0])
            end = len(self.files.get(f[0], b"")) if f else 0
            m.reg_write(A.UC_ARM_REG_R0, end)
        else:
            m.reg_write(A.UC_ARM_REG_R0, 0)

    def call(self, addr, *args):
        m = self.m
        for i, a in enumerate(args[:4]):
            m.reg_write(getattr(A, f"UC_ARM_REG_R{i}"), a)
        sp = self.STACK - 0x100
        for i, a in enumerate(args[4:]):
            m.mem_write(sp + i * 4, struct.pack("<I", a))
        m.reg_write(A.UC_ARM_REG_SP, sp)
        m.reg_write(A.UC_ARM_REG_LR, self.STOP | 1)
        m.emu_start(addr | 1, self.STOP, count=2_000_000)
        return m.reg_read(A.UC_ARM_REG_R0)

    # ---- helpers ----
    def on(self):
        return self.call(self.base + (self.syms["bs_on"] & ~1), 0)

    def off(self):
        return self.call(self.base + (self.syms["bs_off"] & ~1), 0)

    def apply_cfg(self, vals):
        self.m.mem_write(self.bss + 4, bytes(vals))
        return self.call(self.base + (self.syms["bs_cfg"] & ~1), 2)

    def u32(self, off):
        return struct.unpack("<I", self.m.mem_read(self.bss + off, 4))[0]

    def i32(self, off):
        return struct.unpack("<i", self.m.mem_read(self.bss + off, 4))[0]

    def ev_sub(self, prio):
        for _h, (owner, p, cb, user) in self.ev_subs.items():
            if p == prio:
                return cb, user
        raise AssertionError(f"no ev sub at prio {prio}")

    def event(self, eid):
        cb, user = self.ev_sub(-40)
        return self.call(cb, eid, 0, 0, 0, user)

    def lock_event(self, eid):
        cb, user = self.ev_sub(40)
        return self.call(cb, eid, 0, 0, 0, user)

    def render(self):
        _owner, _phase, _prio, cb, user = next(iter(self.rnd_subs.values()))
        self.call(cb, 0, self.RECS, 1, 0, user)

    def drain(self):
        _owner, cb, user = next(iter(self.drain_subs.values()))
        self.call(cb, user)

    def px(self, x, y):
        return struct.unpack("<H", self.m.mem_read(self.OSD + y * self.STRIDE + x * 2, 2))[0]

    def logs(self):
        return self.files.get("/tmp_bt/mods/button_shift.log", b"").decode(errors="replace")


class TestButtonShiftUnicorn(unittest.TestCase):
    def test_smod_contract_and_defaults(self):
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        self.assertEqual(info.name, "ButtonShift")
        self.assertEqual(info.auto_on, False)
        self.assertTrue(info.has_submenu)
        self.assertEqual(info.bss_size, 1024)
        smnu = 68 + info.code_size
        self.assertEqual(raw[smnu:smnu + 4], b"SMNU")
        nitems = raw[smnu + 4]
        self.assertEqual(nitems, 7)
        defaults = [raw[smnu + 12 + i * 136 + 1] for i in range(nitems)]
        self.assertEqual(defaults, [0] * 7)
        labels = [raw[smnu + 12 + i * 136 + 4:smnu + 12 + i * 136 + 4 + 24].split(b"\0")[0].decode()
                  for i in range(nitems)]
        self.assertEqual(labels, ["Top REC Still", "Trash/C LV", "My Dial Func", "My Dial Hold",
                                  "EV Dial M-Fix", "EV Bomb Guard", "Wheel Lock"])
        opts = []
        for i in range(nitems):
            o = smnu + 12 + i * 136
            n = raw[o]
            opts.append([
                raw[o + 28 + k * 18:o + 28 + (k + 1) * 18].split(b"\0")[0].decode()
                for k in range(n)
            ])
        self.assertEqual(opts[0], ["Stock REC", "Pure Shift", "Shift+TapREC", "Latch MyDial", "Tap FilmSim"])
        self.assertEqual(opts[1], ["Stock", "Hold C (350ms)", "Tap C LV"])
        self.assertEqual(opts[2], ["ISO", "Aperture", "Shutter", "Kelvin WB"])
        self.assertEqual(opts[3], ["3s", "5s", "10s", "Latch", "5s+Beep"])
        self.assertEqual(opts[4], ["Stock", "ISO", "Aperture", "Shutter", "Kelvin WB"])
        self.assertEqual(opts[5], ["Soft-Hold 0", "Warn Only"])
        self.assertEqual(opts[6], ["Off", "Rear Wheel", "Wheel+L/R"])

    def test_dual_base_lifecycle_and_priorities(self):
        for base in (0x40000000, 0x48123000):
            h = ButtonShiftHarness(base)
            h.on()
            self.assertEqual(len(h.ev_subs), 2)
            self.assertEqual(len(h.rnd_subs), 1)
            self.assertEqual(len(h.drain_subs), 1)
            self.assertEqual(sorted(p for _, p, _, _ in h.ev_subs.values()), [-40, 40])
            ev_cb, ev_user = h.ev_sub(-40)
            lock_cb, lock_user = h.ev_sub(40)
            self.assertNotEqual(ev_cb, 0)
            self.assertNotEqual(lock_cb, 0)
            self.assertEqual(ev_user, h.bss)
            self.assertEqual(lock_user, h.bss)
            rnd_owner, rnd_phase, rnd_prio, _, _ = next(iter(h.rnd_subs.values()))
            self.assertEqual((rnd_owner, rnd_phase, rnd_prio), (base, 0, -20))
            h.off()
            self.assertEqual(h.ev_subs, {})
            self.assertEqual(h.rnd_subs, {})
            self.assertEqual(h.drain_subs, {})

    def test_hold_c_and_quickdrawer_precedence(self):
        h = ButtonShiftHarness(0x40000000)
        h.on()
        h.apply_cfg([0, 1, 0, 1, 0, 0, 0])
        self.assertEqual(h.event(KEY_TRASH_P), 0)  # tap stays stock
        h.now_ms_val += 349
        h.render()
        self.assertEqual(h.u32(0x34), 0)  # not yet
        h.now_ms_val += 1
        h.render()
        self.assertEqual(h.u32(0x34), 1)  # My Dial on at 350 ms
        self.assertEqual(h.modal_owner, h.base)
        self.assertEqual(h.event(KEY_TRASH_R), 1)  # release swallowed after fire

        # QuickDrawer Glove Hold C claims modal_owner first (prio -60): ButtonShift yields.
        h2 = ButtonShiftHarness(0x40000000)
        h2.on()
        h2.apply_cfg([0, 1, 0, 0, 0, 0, 0])
        h2.modal_owner = 0x12345678
        self.assertEqual(h2.event(KEY_TRASH_P), 0)
        h2.now_ms_val += 500
        h2.render()
        self.assertEqual(h2.u32(0x34), 0)
        self.assertEqual(h2.modal_owner, 0x12345678)

    def test_tap_c_and_my_dial_hud_timeout(self):
        h = ButtonShiftHarness(0x40000000)
        h.on()
        h.apply_cfg([0, 2, 1, 0, 0, 0, 0])  # Tap C LV, Aperture, 3 s
        self.assertEqual(h.event(KEY_TRASH_P), 1)
        self.assertEqual(h.u32(0x34), 1)
        self.assertEqual(h.u32(0x38), 1)
        self.assertEqual(h.modal_owner, h.base)
        self.assertEqual(h.event(KEY_WHEEL_CW), 1)
        self.assertEqual(h.i32(0x3C), 1)
        self.assertEqual(h.event(KEY_DIAL_CW), 1)
        self.assertEqual(h.i32(0x3C), 2)
        h.render()
        self.assertGreater(h.u32(0x9C), 0)
        # LCD shelf (176,396,200,22), 2 px amber top accent, dark bg, shrinking bar.
        self.assertEqual(h.px(176, 396) & 0xFFFF, 0xFB0F)
        self.assertEqual(h.px(180, 397), 0xFB0F)
        self.assertEqual(h.px(180, 400), 0x110E)
        bar_x = 176 + 3 + 190
        self.assertEqual(h.px(bar_x, 414), 0xFB0F)  # full bar near start
        h.now_ms_val += 2500
        h.render()
        self.assertEqual(h.px(bar_x, 414), 0x3310)  # shrunk past right end
        # timeout after 3 s
        h.now_ms_val += 600
        h.render()
        self.assertEqual(h.u32(0x34), 0)
        self.assertEqual(h.modal_owner, 0)

    def test_top_rec_five_way(self):
        h = ButtonShiftHarness(0x40000000)
        h.on()
        # Pure Shift: Hold REC + Rear Wheel; 0-tick release is safe NO-OP.
        h.apply_cfg([1, 0, 0, 0, 0, 0, 0])
        self.assertEqual(h.event(KEY_REC_P), 1)
        self.assertEqual(h.event(KEY_WHEEL_CW), 1)
        self.assertEqual(h.i32(0x3C), 1)
        h.now_ms_val += 300
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.push_events, [])
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 100
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.push_events, [])

        # Shift+TapREC: tap <250 ms with no ticks emits REC press/release; long hold does not.
        h.apply_cfg([2, 0, 0, 0, 0, 0, 0])
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 100
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.push_events, [(KEY_REC_P, 0, 0), (KEY_REC_R, 0, 0)])
        h.push_events.clear()
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 300
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.push_events, [])

        # Latch MyDial via tap; second tap turns off.
        h.apply_cfg([3, 0, 0, 3, 0, 0, 0])
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 100
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.u32(0x34), 1)
        self.assertEqual(h.u32(0x48), 1)  # Latch
        h.now_ms_val += 60000
        h.render()
        self.assertEqual(h.u32(0x34), 1)  # Latch persists
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 100
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.u32(0x34), 0)
        self.assertEqual(h.modal_owner, 0)

        # Tap FilmSim toggles UI01 "Film Simulations".
        h.apply_cfg([4, 0, 0, 0, 0, 0, 0])
        self.assertEqual(h.event(KEY_REC_P), 1)
        h.now_ms_val += 100
        self.assertEqual(h.event(KEY_REC_R), 1)
        self.assertEqual(h.ui_toggled, [2])

    def test_ev_bomb_guard_ui_drain_and_four_paths(self):
        h = ButtonShiftHarness(0x40000000)
        h.on()
        h.apply_cfg([0, 0, 0, 0, 1, 0, 0])  # EV Dial -> ISO, Soft-Hold 0
        self.assertEqual(h.u32(0x90), 2)  # M-Fixed/config path
        h.ev_status_ret = 0x8001
        h.drain()
        self.assertEqual(h.ui_status_calls, 1)
        self.assertEqual(h.u32(0x74), 0x8001)
        self.assertEqual(h.u32(0x80), 1)  # soft hold active
        self.assertEqual(h.event(KEY_EV_DIAL), 1)
        self.assertEqual(h.u32(0x8C), 1)  # ev_hold_count
        # Mode Dial path
        self.assertEqual(h.event(KEY_MODE), 0)
        self.assertEqual(h.u32(0x90), 1)
        # MR exit / menu path
        self.assertEqual(h.event(KEY_MENU_P), 0)
        self.assertEqual(h.u32(0x90), 3)
        # sref wake path (never swallow POWER_OFF)
        self.assertEqual(h.event(KEY_POWER_OFF), 0)
        self.assertEqual(h.u32(0x90), 4)
        # Returning knob to 0 releases Soft-Hold.
        h.ev_status_ret = 0
        h.drain()
        self.assertEqual(h.u32(0x80), 0)
        h.now_ms_val += 10
        self.assertEqual(h.event(KEY_EV_DIAL), 1)
        self.assertEqual(h.u32(0x88), 1)  # swallow count
        self.assertEqual(h.u32(0x94), 1)  # local remap steps

        # Warn Only sets warn flag but not Soft-Hold.
        h.apply_cfg([0, 0, 0, 0, 2, 1, 0])
        h.ev_status_ret = 3
        h.drain()
        self.assertEqual(h.u32(0x84), 1)
        self.assertEqual(h.u32(0x80), 0)
        self.assertEqual(h.event(KEY_EV_DIAL), 1)

        # Stock mode passes 0x15060030 untouched and never calls view stub.
        h2 = ButtonShiftHarness(0x40000000)
        h2.on()
        h2.apply_cfg([0, 0, 0, 0, 0, 0, 0])
        self.assertEqual(h2.event(KEY_EV_DIAL), 0)
        h2.drain()
        self.assertEqual(h2.ui_status_calls, 0)

    def test_wheel_lock_prio40_and_s1_dismiss(self):
        h = ButtonShiftHarness(0x40000000)
        h.on()
        h.apply_cfg([0, 2, 0, 0, 0, 0, 1])
        self.assertEqual(h.lock_event(KEY_WHEEL_CW), 1)
        self.assertEqual(h.lock_event(KEY_LEFT_P), 0)
        self.assertEqual(h.u32(0x98), 1)
        h.apply_cfg([0, 2, 0, 0, 0, 0, 2])
        self.assertEqual(h.lock_event(KEY_LEFT_P), 1)
        self.assertEqual(h.lock_event(KEY_RIGHT_P), 1)
        h.fn_menu = 1
        self.assertEqual(h.lock_event(KEY_WHEEL_CW), 0)
        h.fn_menu = 0
        h.apply_cfg([0, 2, 0, 3, 0, 0, 0])
        h.event(KEY_TRASH_P)
        self.assertEqual(h.u32(0x34), 1)
        h.event(KEY_S1_P)
        self.assertEqual(h.u32(0x34), 0)
        self.assertEqual(h.modal_owner, 0)

        # Element not in BUS is fail-closed for wheel lock.
        h2 = ButtonShiftHarness(0x40000000)
        h2.on()
        h2.off()
        self.assertEqual(h2.u32(0x2C), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
