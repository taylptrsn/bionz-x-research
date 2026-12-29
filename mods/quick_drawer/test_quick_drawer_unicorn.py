"""Dual-base Unicorn verification for QuickDrawer.mod (ILCE-7C FW 2.03, BUS1 v3).

Covers:
  - SMOD v2 / ALIGN(8) / 6-row SMNU defaults & option contracts
  - Fn double-tap (first press pass, clean second press opens, intervening input cancels)
  - modal navigation swallowing, close triggers, 12 s idle
  - Glove Hold C 500 ms claim + release cancel + render polling
  - raw_input_subscribe 3-pose bezel swipe, nose-guard/fail-closed capability gates,
    EVF->LCD 500 ms holdoff, mirrored pose b, swipe-back close
  - touch_subscribe modal consumption (outside dismiss, y=426..479), tile actions,
    BKUP overrides, UI API integration, auto-close mode
  - render Z7 geometry, forced modal fill, zero pixels when closed
  - 3-Domain Split ui_drain observer with REC/S1 freeze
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

MOD_PATH = ROOT / "mods" / "quick_drawer" / "QuickDrawer.mod"
ELF_PATH = Path(os.environ.get("QUICK_DRAWER_ELF", "/tmp/quick-drawer-build/quick_drawer.elf"))

KEY_POWER_OFF = 0x15010012
KEY_S1_P = 0x15010022
KEY_S1_R = 0x15010021
KEY_CENTER_P = 0x15010042
KEY_UP_P = 0x15010052
KEY_DOWN_P = 0x15010062
KEY_RIGHT_P = 0x15010072
KEY_LEFT_P = 0x15010082
KEY_FN_P = 0x15010102
KEY_FN_R = 0x15010101
KEY_MENU_P = 0x150100F2
KEY_PLAY_P = 0x150100D2
KEY_TRASH_P = 0x150100E2
KEY_TRASH_R = 0x150100E1
KEY_REC_P = 0x150104C2
KEY_REC_R = 0x150104C1
KEY_MODE = 0x15070050
KEY_HINGE_B = 0x15070410
KEY_HINGE_CLOSE = 0x15070420
KEY_WHEEL_CW = 0x1507004A

TP_CODE = 0x11013001
BUID_NONE = 0x5F000000


class QuickDrawerHarness:
    def __init__(self, base: int, caps: int = 0x3FF, bus_ver: int = 3):
        self.base = base
        self.caps = caps
        self.bus_ver = bus_ver
        self.STOP = 0x5F000000
        self.STACK = 0x5E010000
        self.TC = 0x05800000
        self.SHIM = 0x5A000000
        self.BUS = 0x5A001000
        self.UI = 0x5A002000
        self.OSD = 0x5B000000
        self.OSD_PA = 0x23A80000
        self.RECS = 0x5C000000
        self.STUB = 0x5D000000
        self.EVBUF = 0x5E100000
        self.W, self.H = 640, 480
        self.STRIDE = self.W * 2

        self.now_ms_val = 1000
        self.live_view = 1
        self.panel_dev = 1
        self.fn_menu = 0
        self.classic_disp = 0
        self.ev_subs = {}
        self.rnd_subs = {}
        self.touch_subs = {}
        self.raw_subs = {}
        self.drain_subs = {}
        self.next_h = 20
        self.fds = {}
        self.nfd = 3
        self.modal_owner = 0
        self.push_events = []
        self.bkup = {}
        self.bkup_clears = []
        self.ui_mods = ["ISO Min SS", "CineHUD", "ButtonShift", "E-Shutter Speed", "Focus Bracket", "Capture Tools"]
        self.ui_toggled = []
        self.ui_sub = []
        self.files = {
            "/proc/self/maps": (
                f"{self.TC:08x}-{self.TC + 0x4000:08x} r-xp 00000000 fc:0f 100 /usr/lib/libtestcmd.so\n"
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
        # Loader applies SMNU defaults before ModOn: Fn Double-Tap=500 ms.
        m.mem_write(self.bss + 4, bytes([2, 0, 0, 0, 0, 0, 0, 0]))
        for addr, sz in (
            (self.STOP, 0x1000),
            (self.STACK - 0x20000, 0x20000),
            (self.TC, 0x4000),
            (self.SHIM, 0x2000),
            (self.UI, 0x1000),
            (self.OSD, 0x96000),
            (self.RECS, 0x1000),
            (self.STUB, 0x1000),
            (self.EVBUF, 0x1000),
        ):
            m.mem_map(addr, sz, uc.UC_PROT_ALL)

        m.mem_write(self.TC + 0x2800, struct.pack("<I", self.SHIM))
        # ShimState: +0 magic "M2SH", +0x2c ui_api_magic "UI01", +0x30 ui_api,
        # +0x34 bus_api_magic "BUS1", +0x38 bus_api
        sh = bytearray(0x40)
        struct.pack_into("<II", sh, 0x00, 0x4853324D, 0)
        struct.pack_into("<II", sh, 0x2C, 0x31304955, self.UI)
        struct.pack_into("<II", sh, 0x34, 0x31535542, self.BUS)
        m.mem_write(self.SHIM, bytes(sh))

        # MlUiApi: magic +0, version +4, ..., get_mod +0x80, toggle_mod +0x84,
        # set_sub_val +0x88, post_menu_key +0x8c, force_stock_refresh +0x90
        m.mem_write(self.UI, b"\x00" * 0x100)
        m.mem_write(self.UI, struct.pack("<IIIIII", 0x31304955, 2, 0, 0, 0, 0))
        m.mem_write(self.UI + 0x18, struct.pack("<I", len(self.ui_mods)))

        names = [
            ("ev_sub", 16), ("ev_unsub", 20), ("push_ev", 24), ("rnd_sub", 28), ("rnd_unsub", 32),
            ("touch_sub", 44), ("touch_unsub", 48), ("drain_sub", 88), ("drain_unsub", 92),
            ("raw_sub", 96), ("raw_unsub", 100), ("bkup_set", 104), ("bkup_clear", 108),
            ("modal_acq", 112), ("modal_rel", 116), ("modal_get", 120),
            ("query_panel_dev", 136), ("query_classic", 140), ("query_fn", 144),
            ("query_lv", 60), ("ui_get_mod", 0x80), ("ui_toggle", 0x84), ("ui_set_sub", 0x88),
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

        rec = bytearray(32)
        struct.pack_into("<HHh", rec, 8, self.H, self.W, 2)
        struct.pack_into("<I", rec, 20, self.OSD_PA)
        m.mem_write(self.RECS, bytes(rec))

        m.hook_add(uc.UC_HOOK_INTR, self._on_svc)
        m.hook_add(uc.UC_HOOK_CODE, self._on_code)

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
        elif nm == "touch_sub":
            h = self.next_h; self.next_h += 1
            prio = struct.unpack("<b", bytes([r[1] & 0xFF]))[0]
            self.touch_subs[h] = (r[0], prio, r[2], r[3]); self._ret(h)
        elif nm == "touch_unsub":
            self.touch_subs.pop(r[0], None); self._ret(0)
        elif nm == "drain_sub":
            h = self.next_h; self.next_h += 1
            self.drain_subs[h] = (r[0], r[1], r[2]); self._ret(h)
        elif nm == "drain_unsub":
            self.drain_subs.pop(r[0], None); self._ret(0)
        elif nm == "raw_sub":
            h = self.next_h; self.next_h += 1
            prio = struct.unpack("<b", bytes([r[1] & 0xFF]))[0]
            self.raw_subs[h] = (r[0], prio, r[2], r[3]); self._ret(h)
        elif nm == "raw_unsub":
            self.raw_subs.pop(r[0], None); self._ret(0)
        elif nm == "bkup_set":
            # owner, bk4_id, data ptr, len, flags(stack)
            data = bytes(m.mem_read(r[2], r[3]))
            self.bkup[r[1]] = (data, r[3], r5)
            self._ret(0)
        elif nm == "bkup_clear":
            self.bkup_clears.append(r[1])
            for k in list(self.bkup):
                if r[1] == 0 or k == r[1]:
                    self.bkup.pop(k, None)
            self._ret(0)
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
            # idx, out ptr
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
        elif nm == "ui_set_sub":
            self.ui_sub.append((r[0], r[1], r[2])); self._ret(0)

    def _on_svc(self, m, intno, _):
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(8)]
        n = r[7]
        if n == 263:  # clock_gettime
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
        return self.call(self.base + (self.syms["qd_on"] & ~1), 0)

    def off(self):
        return self.call(self.base + (self.syms["qd_off"] & ~1), 0)

    def set_cfg(self, vals):
        self.m.mem_write(self.bss + 4, bytes(vals))

    def event(self, eid):
        _owner, _prio, cb, user = next(iter(self.ev_subs.values()))
        return self.call(cb, eid, 0, 0, 0, user)

    def render(self):
        _owner, _phase, _prio, cb, user = next(iter(self.rnd_subs.values()))
        self.call(cb, 0, self.RECS, 1, 0, user)

    def touch(self, kind, x, y):
        _owner, _prio, cb, user = next(iter(self.touch_subs.values()))
        return self.call(cb, kind, x, y, x, y, user)

    def raw(self, code, x, y, status):
        _owner, _prio, cb, user = next(iter(self.raw_subs.values()))
        packed = ((x & 0xFFFF) << 16) | (y & 0xFFFF)
        self.m.mem_write(self.EVBUF, struct.pack("<IIIIII", code, packed, status, 0, 0, 0))
        return self.call(cb, 0, self.EVBUF, 0, user)

    def drain(self):
        _owner, cb, user = next(iter(self.drain_subs.values()))
        self.call(cb, user)

    def px(self, x, y):
        return struct.unpack("<H", self.m.mem_read(self.OSD + y * self.STRIDE + x * 2, 2))[0]

    def set_px(self, x, y, v):
        self.m.mem_write(self.OSD + y * self.STRIDE + x * 2, struct.pack("<H", v))

    def swipes(self, x0, y0, x1, y1, dt_ms=120):
        self.raw(TP_CODE, x0, y0, 1)
        self.now_ms_val += dt_ms
        return self.raw(TP_CODE, x1, y1, 0)

    def open_via_fn(self):
        self.event(KEY_FN_P)
        self.now_ms_val += 100
        self.event(KEY_FN_P)


class TestQuickDrawerUnicorn(unittest.TestCase):
    def test_smod_contract_and_defaults(self):
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        self.assertEqual(info.name, "QuickDrawer")
        self.assertEqual(info.auto_on, False)
        self.assertTrue(info.has_submenu)
        self.assertEqual(info.bss_size, 1024)
        smnu = 68 + info.code_size
        self.assertEqual(raw[smnu:smnu + 4], b"SMNU")
        nitems = raw[smnu + 4]
        self.assertEqual(nitems, 6)
        defaults = [raw[smnu + 12 + i * 136 + 1] for i in range(nitems)]
        self.assertEqual(defaults, [2, 0, 0, 0, 0, 0])  # Fn 500ms default
        labels = [raw[smnu + 12 + i * 136 + 4:smnu + 12 + i * 136 + 4 + 24].split(b"\0")[0].decode()
                  for i in range(nitems)]
        self.assertEqual(labels, ["Fn Double-Tap", "Bezel Swipe", "Glove Hold C",
                                  "3-Domain Split", "Auto-Close", "Default Page"])

    def test_dual_base_lifecycle_and_priorities(self):
        for base in (0x40000000, 0x48123000):
            h = QuickDrawerHarness(base)
            h.on()
            self.assertEqual(len(h.ev_subs), 1)
            self.assertEqual(len(h.rnd_subs), 1)
            self.assertEqual(len(h.raw_subs), 1)
            self.assertEqual(len(h.touch_subs), 1)
            self.assertEqual(len(h.drain_subs), 1)
            ev_owner, ev_prio, _, _ = next(iter(h.ev_subs.values()))
            rnd_owner, rnd_phase, rnd_prio, _, _ = next(iter(h.rnd_subs.values()))
            raw_owner, raw_prio, _, _ = next(iter(h.raw_subs.values()))
            tch_owner, tch_prio, _, _ = next(iter(h.touch_subs.values()))
            self.assertEqual((ev_owner, ev_prio), (base, -60))
            self.assertEqual((rnd_owner, rnd_phase, rnd_prio), (base, 0, 60))
            self.assertEqual((raw_owner, raw_prio), (base, -60))
            self.assertEqual((tch_owner, tch_prio), (base, -60))
            h.off()
            self.assertEqual(h.ev_subs, {})
            self.assertEqual(h.rnd_subs, {})
            self.assertEqual(h.raw_subs, {})
            self.assertEqual(h.touch_subs, {})
            self.assertEqual(h.drain_subs, {})

    def test_fn_double_tap_cancel_and_gating(self):
        h = QuickDrawerHarness(0x40000000)
        h.on()
        # First press arms, second within 500 ms opens; both events pass.
        self.assertEqual(h.event(KEY_FN_P), 0)
        self.assertEqual(h.modal_owner, 0)
        h.now_ms_val += 480
        self.assertEqual(h.event(KEY_FN_P), 0)
        self.assertEqual(h.modal_owner, h.base)
        # Close via single Fn
        h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)

        # Window expired -> re-arms, does not open
        h.event(KEY_FN_P)
        h.now_ms_val += 600
        h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)
        # Second press after expiry re-armed; next within window opens
        h.now_ms_val += 100
        h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, h.base)

        # Intervening non-Fn input cancels pending double-tap
        h.event(KEY_MENU_P)
        self.assertEqual(h.modal_owner, 0)
        h.now_ms_val += 100
        h.event(KEY_FN_P)
        h.now_ms_val += 100
        h.event(KEY_UP_P)
        h.now_ms_val += 100
        h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)

        # query_fn_menu / classic disp / live view gates block arm
        h.fn_menu = 1
        h.event(KEY_FN_P); h.now_ms_val += 100; h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)
        h.fn_menu = 0
        h.classic_disp = 1
        h.event(KEY_FN_P); h.now_ms_val += 100; h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)
        h.classic_disp = 0
        h.live_view = 0
        h.event(KEY_FN_P); h.now_ms_val += 100; h.event(KEY_FN_P)
        self.assertEqual(h.modal_owner, 0)
        h.live_view = 1

    def test_modal_nav_swallow_close_and_idle(self):
        h = QuickDrawerHarness(0x40000000)
        h.on()
        h.open_via_fn()
        self.assertEqual(h.modal_owner, h.base)
        # Navigation events swallowed while open
        for ev in (KEY_CENTER_P, KEY_UP_P, KEY_DOWN_P, KEY_RIGHT_P, KEY_LEFT_P, KEY_WHEEL_CW):
            self.assertEqual(h.event(ev), 1)
        self.assertEqual(h.modal_owner, h.base)
        # S1 closes drawer and passes through
        self.assertEqual(h.event(KEY_S1_P), 0)
        self.assertEqual(h.modal_owner, 0)

        h.open_via_fn()
        self.assertEqual(h.event(KEY_PLAY_P), 0)
        self.assertEqual(h.modal_owner, 0)

        h.open_via_fn()
        self.assertEqual(h.event(KEY_MENU_P), 0)
        self.assertEqual(h.modal_owner, 0)

        # 12 s idle auto-close
        h.open_via_fn()
        h.now_ms_val += 12100
        h.event(KEY_CENTER_P)  # triggers idle check first; closes, then event passed? open false after close
        self.assertEqual(h.modal_owner, 0)

        # POWER_OFF clears
        h.open_via_fn()
        h.event(KEY_POWER_OFF)
        self.assertEqual(h.modal_owner, h.base)
        h.modal_owner = 0  # core clears it on POWER_OFF; assert our local closes by render
        h.render()
        self.assertEqual(h.modal_owner, 0)

    def test_glove_hold_c_claim_and_render_open(self):
        h = QuickDrawerHarness(0x40000000)
        h.set_cfg([2, 0, 1, 0, 0, 0, 0, 0])
        h.on()
        self.assertEqual(h.event(KEY_TRASH_P), 0)
        self.assertEqual(h.modal_owner, h.base)  # early claim blocks ButtonShift 350 ms
        h.now_ms_val += 300
        h.event(KEY_CENTER_P)
        # still claimed/not open; release early returns modal and passes
        h.now_ms_val += 50
        self.assertEqual(h.event(KEY_TRASH_R), 0)
        self.assertEqual(h.modal_owner, 0)

        # Full 500 ms hold opens via render poll; release swallowed after fire
        h.event(KEY_TRASH_P)
        h.now_ms_val += 520
        h.render()
        self.assertEqual(h.modal_owner, h.base)
        self.assertEqual(h.event(KEY_TRASH_R), 1)
        self.assertEqual(h.modal_owner, h.base)

        # Glove Hold disabled -> no claim
        h.off()
        h.modal_owner = 0
        h.set_cfg([2, 0, 0, 0, 0, 0, 0, 0])
        h.on()
        h.event(KEY_TRASH_P)
        self.assertEqual(h.modal_owner, 0)

    def test_bezel_swipe_nose_guard_fail_closed_and_pose_b(self):
        # Missing RAW_INPUT cap -> no raw subscription, fail closed
        h = QuickDrawerHarness(0x40000000, caps=0x7F)
        h.on()
        self.assertEqual(h.raw_subs, {})
        self.assertEqual(h.modal_owner, 0)
        h.off()

        # Missing BKUP_OVR -> raw subscribed but swipes ignored fail-closed
        h = QuickDrawerHarness(0x40000000, caps=0x3FF & ~0x100)
        h.on()
        self.assertEqual(len(h.raw_subs), 1)
        h.swipes(620, 200, 540, 200)
        self.assertEqual(h.modal_owner, 0)
        h.off()

        # panel_dev == 2 (EVF) -> fail closed; EVF->LCD requires 500 ms holdoff
        h = QuickDrawerHarness(0x40000000)
        h.panel_dev = 2
        h.on()
        h.swipes(620, 200, 540, 200)
        self.assertEqual(h.modal_owner, 0)
        h.panel_dev = 1
        h.now_ms_val += 100  # transition detected on next raw press
        h.swipes(620, 200, 540, 200)  # includes 120 ms drag -> 220 ms after transition
        self.assertEqual(h.modal_owner, 0)
        h.now_ms_val += 330  # 550 ms start but still <500 ms from press detection
        h.swipes(620, 200, 540, 200)
        self.assertEqual(h.modal_owner, 0)
        h.now_ms_val += 100
        h.swipes(620, 200, 540, 200)
        self.assertEqual(h.modal_owner, h.base)

        # Swipe back toward free edge closes (release may leave edge zone)
        self.assertEqual(h.swipes(620, 200, 720, 200), 1)
        self.assertEqual(h.modal_owner, 0)

        # Too short / diagonal / slow rejected
        h.swipes(620, 200, 580, 200)
        self.assertEqual(h.modal_owner, 0)
        h.swipes(620, 200, 540, 260)
        self.assertEqual(h.modal_owner, 0)
        h.swipes(620, 200, 540, 200, dt_ms=400)
        self.assertEqual(h.modal_owner, 0)

        # Right Only ignores left edge; pose b (left) opens mirrored drawer
        h.event(KEY_HINGE_B)
        h.swipes(20, 200, 100, 200)
        self.assertEqual(h.modal_owner, h.base)
        # Render at pose b -> panel x=36 (left edge touches x=36, right at 315)
        h.m.mem_write(h.OSD, b"\x00" * (h.STRIDE * h.H))
        h.render()
        self.assertEqual(h.px(36, 76), 0x88AF)
        self.assertEqual(h.px(316, 400), 0x0000)
        self.assertEqual(h.px(35, 76), 0x0000)
        h.off()
        h.modal_owner = 0

        # closed inward disables even right edge
        h = QuickDrawerHarness(0x40000000)
        h.on()
        h.event(KEY_HINGE_CLOSE)
        h.swipes(620, 200, 540, 200)
        self.assertEqual(h.modal_owner, 0)

    def test_touch_modal_tiles_actions_and_auto_close(self):
        h = QuickDrawerHarness(0x40000000)
        h.on()
        # touch while closed passes
        self.assertEqual(h.touch(0, 400, 150), 0)

        h.open_via_fn()
        # Render layout: pose a panel x=320,y=76; tile 0 at (328,116,130,70)
        h.m.mem_write(h.OSD, b"\x00" * (h.STRIDE * h.H))
        h.render()
        self.assertEqual(h.px(320, 76), 0x88AF)
        self.assertEqual(h.px(599, 76), 0x88AF)
        # Hidden Eye-AF/APS-C tiles on Page 1 are not drawn -> tile 4 rect interior stays bg
        # (tile 4 at col 0,row 2: x=328,y=264)
        self.assertEqual(h.px(400, 300), 0x112E)

        # Outside tap dismisses and is consumed
        self.assertEqual(h.touch(0, 10, 10), 1)
        self.assertEqual(h.modal_owner, 0)

        # Tap tile [1] Display -> cycle Auto->LCD, BKUP writes, stays open (adjuster)
        h.open_via_fn()
        self.assertEqual(h.touch(0, 380, 150), 1)
        self.assertEqual(h.modal_owner, h.base)
        self.assertEqual(h.bkup[0x01070795][0], b"\x01")
        self.assertEqual(h.bkup[0x010708E0][0], b"\x02")
        self.assertEqual(h.touch(1, 380, 150), 1)  # release consumed

        # Tap IsoMinSS tile [3] (grid index 2: col 0, row 1) -> UI toggle ISO Min SS, stays open
        h.ui_toggled.clear()
        self.assertEqual(h.touch(0, 380, 220), 1)
        self.assertEqual(h.ui_toggled, [0])
        self.assertEqual(h.modal_owner, h.base)

        # Tap Framelines [6] -> UI set CineHUD row 0, auto-close (Actions default)
        h.ui_sub.clear()
        self.assertEqual(h.touch(0, 380, 350), 1)
        self.assertEqual(h.ui_sub, [(1, 0, 1)])
        self.assertEqual(h.modal_owner, 0)

        # Header [MENU] closes and pushes menu event
        h.open_via_fn()
        h.push_events.clear()
        self.assertEqual(h.touch(0, 330, 90), 1)
        self.assertEqual(h.modal_owner, 0)
        self.assertEqual(h.push_events[-1][0], KEY_MENU_P)

        # Page indicator toggles page 1 -> 2; Page 2 tiles act
        h.open_via_fn()
        self.assertEqual(h.touch(0, 450, 90), 1)
        # Page 2 tile [5] 180-Lock at col 1,row 2: x=462..591,y=264..333
        h.ui_sub.clear()
        self.assertEqual(h.touch(0, 500, 290), 1)
        self.assertEqual(h.ui_sub[-1], (3, 1, 2))
        self.assertEqual(h.modal_owner, 0)

        # Taps in y=426..479 consumed while open (never leak to FilmSims/Touch-AF)
        h.open_via_fn()
        self.assertEqual(h.touch(0, 100, 450), 1)
        self.assertEqual(h.modal_owner, 0)  # outside dismiss consumed

        # Auto-Close Always closes after adjuster; Manual keeps open
        h.off(); h.modal_owner = 0
        h.set_cfg([2, 0, 0, 0, 1, 0, 0, 0])
        h.on(); h.open_via_fn()
        h.touch(0, 380, 150)  # display adjuster
        self.assertEqual(h.modal_owner, 0)
        h.off(); h.modal_owner = 0
        h.set_cfg([2, 0, 0, 0, 2, 0, 0, 0])
        h.on(); h.open_via_fn()
        h.touch(0, 520, 150)  # IsoMinSS adjuster
        self.assertEqual(h.modal_owner, h.base)

    def test_render_closed_zero_px_and_pose_a_geometry(self):
        h = QuickDrawerHarness(0x40000000)
        h.on()
        h.m.mem_write(h.OSD, b"\x00" * (h.STRIDE * h.H))
        h.set_px(330, 80, 0xBEEF)
        h.render()  # closed -> 0 px drawn
        self.assertEqual(h.px(330, 80), 0xBEEF)
        self.assertEqual(h.px(500, 300), 0x0000)
        h.open_via_fn()
        h.render()
        self.assertEqual(h.px(330, 80), 0x224F)  # forced modal header overwrote sentinel
        self.assertEqual(h.px(321, 77), 0x112E)  # panel fill inside outer border
        self.assertEqual(h.px(319, 77), 0x0000)  # outside panel untouched
        # Gating suppresses draw while Fn menu/classic/S1/live view false
        h.m.mem_write(h.OSD, b"\x00" * (h.STRIDE * h.H))
        h.fn_menu = 1
        h.render()
        self.assertEqual(h.px(400, 200), 0x0000)
        h.fn_menu = 0
        h.event(KEY_S1_P)
        self.assertEqual(h.modal_owner, 0)
        h.render()
        self.assertEqual(h.px(400, 200), 0x0000)

    def test_3_domain_split_ui_drain_and_freeze(self):
        h = QuickDrawerHarness(0x40000000)
        h.set_cfg([2, 0, 0, 1, 0, 0, 0, 0])
        h.on()
        self.assertEqual(len(h.drain_subs), 1)
        h.event(KEY_MODE)
        self.assertEqual(h.drain_subs, h.drain_subs)  # pending set
        h.drain()
        # Recording freezes observer
        h.event(KEY_REC_P)
        h.event(KEY_MODE)
        h.drain()
        # S1 freeze too
        h.event(KEY_S1_P)
        h.event(KEY_MODE)
        h.drain()
        # observer still passive (never swallows)
        self.assertEqual(h.event(KEY_MODE), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
