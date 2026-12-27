"""Dual-base Unicorn 2.1.4 verification for CineHUD.mod Phase 1 (Z0 Tally, Z3 HudDock, Z9 Framelines)."""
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

MOD_PATH = ROOT / "mods" / "cine_hud" / "CineHUD.mod"
ELF_PATH = Path(os.environ.get("CINE_HUD_ELF", "/tmp/cine-hud-build/cine_hud.elf"))


class CineHudHarness:
    def __init__(self, base: int, bus_ver: int = 3):
        self.base = base
        self.bus_ver = bus_ver
        self.STOP = 0x5F000000
        self.STACK = 0x5E010000
        self.TC = 0x05800000
        self.SHIM = 0x5A000000
        self.BUS = 0x5A001000
        self.OSD = 0x5B000000
        self.OSD_PA = 0x23A80000
        self.RECS = 0x5C000000
        self.STUB = 0x5D000000
        self.W, self.H = 640, 480
        self.STRIDE = self.W * 2

        self.live_view = 1
        self.panel_dev = 1
        self.fn_menu = 0
        self.classic_disp = 0
        self.ev_subs = {}
        self.rnd_subs = {}
        self.next_h = 10
        self.fds = {}
        self.nfd = 3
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
        self.bss = base + info.code_size

        map_sz = (info.code_size + info.bss_size + 0xFFF) & ~0xFFF
        m.mem_map(base, map_sz, uc.UC_PROT_ALL)
        m.mem_write(base, code)
        for addr, sz in (
            (self.STOP, 0x1000),
            (self.STACK - 0x10000, 0x10000),
            (self.TC, 0x4000),
            (self.SHIM, 0x2000),
            (self.OSD, 0x96000),
            (self.RECS, 0x1000),
            (self.STUB, 0x1000),
        ):
            m.mem_map(addr, sz, uc.UC_PROT_ALL)

        m.mem_write(self.TC + 0x2800, struct.pack("<I", self.SHIM))
        # ShimState layout (mlv2.h): +0 magic ("M2SH"), +52 bus_api_magic ("BUS1"), +56 bus_api
        m.mem_write(self.SHIM, struct.pack("<15I", 0x4853324D, *([0] * 12), 0x31535542, self.BUS))

        # Populate MlBusApi stubs
        self.stub_map = {}
        names = [
            ("ev_sub", 16), ("ev_unsub", 20), ("rnd_sub", 28), ("rnd_unsub", 32),
            ("query_lv", 60), ("query_panel_dev", 136), ("query_classic", 140), ("query_fn", 144),
        ]
        m.mem_write(self.BUS, struct.pack("<4I", 0x31535542, bus_ver, 0x1FF, 0))
        for i, (nm, off) in enumerate(names):
            va = self.STUB + i * 4
            m.mem_write(va, b"\x70\x47\x00\xbf")
            self.stub_map[va] = nm
            m.mem_write(self.BUS + off, struct.pack("<I", va | 1))

        # Render record: rec_fmt=2 (+12), src_h=480 (+8), src_w=640 (+10), pa=OSD_PA (+20)
        rec = bytearray(32)
        struct.pack_into("<HHh", rec, 8, self.H, self.W, 2)
        struct.pack_into("<I", rec, 20, self.OSD_PA)
        m.mem_write(self.RECS, bytes(rec))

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
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(5)]
        if nm == "ev_sub":
            h = self.next_h
            self.next_h += 1
            prio = struct.unpack("<b", bytes([r[1] & 0xFF]))[0]
            self.ev_subs[h] = (r[0], prio, r[2], r[3])
            self._ret(h)
        elif nm == "ev_unsub":
            self.ev_subs.pop(r[0], None)
            self._ret(0)
        elif nm == "rnd_sub":
            h = self.next_h
            self.next_h += 1
            prio = struct.unpack("<b", bytes([r[2] & 0xFF]))[0]
            user = struct.unpack("<I", m.mem_read(m.reg_read(A.UC_ARM_REG_SP), 4))[0]
            self.rnd_subs[h] = (r[0], r[1], prio, r[3], user)
            self._ret(h)
        elif nm == "rnd_unsub":
            self.rnd_subs.pop(r[0], None)
            self._ret(0)
        elif nm == "query_lv":
            self._ret(self.live_view)
        elif nm == "query_panel_dev":
            self._ret(self.panel_dev)
        elif nm == "query_classic":
            self._ret(self.classic_disp)
        elif nm == "query_fn":
            self._ret(self.fn_menu)

    def _on_svc(self, m, intno, _):
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(8)]
        n = r[7]
        if n == 5:
            p = self._cstr(r[0])
            if p in self.files or (r[1] & 0x40):
                if r[1] & 0x200:
                    self.files[p] = b""
                fd = self.nfd
                self.nfd += 1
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
        if len(args) > 4:
            for i, a in enumerate(args[4:]):
                m.mem_write(sp + i * 4, struct.pack("<I", a))
        m.reg_write(A.UC_ARM_REG_SP, sp)
        m.reg_write(A.UC_ARM_REG_LR, self.STOP | 1)
        m.emu_start(addr | 1, self.STOP, count=2_000_000)
        return m.reg_read(A.UC_ARM_REG_R0)

    def clear_osd(self):
        self.m.mem_write(self.OSD, b"\x00" * (self.STRIDE * self.H))

    def px(self, x, y):
        return struct.unpack("<H", self.m.mem_read(self.OSD + y * self.STRIDE + x * 2, 2))[0]

    def set_px(self, x, y, v):
        self.m.mem_write(self.OSD + y * self.STRIDE + x * 2, struct.pack("<H", v))

    def set_cfg(self, vals):
        self.m.mem_write(self.bss + 4, bytes(vals))

    def set_u32(self, off, val):
        self.m.mem_write(self.bss + off, struct.pack("<I", val))

    def render(self):
        _owner, _phase, _prio, cb, user = next(iter(self.rnd_subs.values()))
        self.call(cb, 0, self.RECS, 1, 0, user)

    def send_ev(self, eid):
        _owner, _prio, cb, user = next(iter(self.ev_subs.values()))
        return self.call(cb, eid, 0, 0, 0, user)


class TestCineHudUnicorn(unittest.TestCase):
    def test_smod_contract_and_align8(self):
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        self.assertEqual(info.name, "CineHUD")
        self.assertEqual(info.auto_on, False)
        self.assertTrue(info.has_submenu)
        self.assertEqual(raw[68 + info.code_size + 4], 8)

    def test_dual_base_lifecycle_and_priorities(self):
        for base in (0x40000000, 0x48123000):
            h = CineHudHarness(base)
            h.call(h.base + (h.syms["ch_on"] & ~1), 0)
            self.assertEqual(len(h.ev_subs), 1)
            self.assertEqual(len(h.rnd_subs), 1)
            ev_owner, ev_prio, _, _ = next(iter(h.ev_subs.values()))
            rnd_owner, rnd_phase, rnd_prio, _, _ = next(iter(h.rnd_subs.values()))
            self.assertEqual(ev_owner, base)
            self.assertEqual(ev_prio, -120)
            self.assertEqual(rnd_owner, base)
            self.assertEqual(rnd_phase, 0)
            self.assertEqual(rnd_prio, -60)
            h.call(h.base + (h.syms["ch_off"] & ~1), 0)
            self.assertEqual(h.ev_subs, {})
            self.assertEqual(h.rnd_subs, {})

    def test_z9_framelines_and_dest_alpha_preserve(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        # 16:9 Matte 50% on LCD (0, 37, 640, 406)
        h.set_cfg([1, 3, 0, 0, 0, 0, 0, 0])
        h.clear_osd()
        # Plant an opaque Sony icon pixel inside the letterbox matte & on the guide line
        h.set_px(10, 10, 0xABCD)
        h.set_px(100, 37, 0x123F)
        h.render()
        self.assertEqual(h.px(10, 10), 0xABCD)   # Sony icon preserved!
        self.assertEqual(h.px(100, 37), 0x123F)  # Sony icon preserved!
        self.assertEqual(h.px(20, 10), 0x0008)   # Matte 50% drawn
        self.assertEqual(h.px(120, 37), 0xFFFF)  # White 1px border drawn

        # EVF 4:3 + 1:1 (mode=5, dev=2) -> outer (0, 26, 640, 428)
        h.panel_dev = 2
        h.set_cfg([5, 0, 0, 0, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(35, 100), 0xFFFF)   # 4:3 left
        self.assertEqual(h.px(106, 100), 0xFFFF)  # 1:1 left
        self.assertEqual(h.px(10, 10), 0x0000)    # Above EVF active area untouched

    def test_z0_red_tally_lcd_and_evf(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_cfg([0, 0, 1, 0, 0, 0, 0, 0])
        h.set_u32(0x20, 1)  # movrec = 1
        h.clear_osd()
        h.panel_dev = 1
        h.render()
        self.assertEqual(h.px(0, 0), 0xF11F)
        self.assertEqual(h.px(2, 100), 0xF11F)
        self.assertEqual(h.px(3, 100), 0x0000)   # 3 px L/R on LCD
        self.assertEqual(h.px(100, 3), 0xF11F)
        self.assertEqual(h.px(100, 4), 0x0000)   # 4 px T/B on LCD

        # EVF: active (0, 26, 640, 428), bottom bar y=454..479 untouched
        h.clear_osd()
        h.panel_dev = 2
        h.render()
        self.assertEqual(h.px(100, 26), 0xF11F)
        self.assertEqual(h.px(100, 453), 0xF11F)
        self.assertEqual(h.px(100, 454), 0x0000)
        self.assertEqual(h.px(100, 479), 0x0000)

    def test_z3_dock_and_gating(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)  # 0 px when dock_pill_mask == 0

        h.set_u32(0x34, 1)  # dock_pill_mask != 0
        h.render()
        self.assertEqual(h.px(176, 396), 0x88AF)  # LCD Z3 border
        self.assertEqual(h.px(180, 400), 0x112E)  # LCD Z3 bg

        # Gating: S1, !live_view, fn_menu, classic_disp
        h.clear_osd()
        self.assertEqual(h.send_ev(0x15010022), 0)  # S1 press (PASS)
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        self.assertEqual(h.send_ev(0x15010021), 0)  # S1 release
        h.fn_menu = 1
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.fn_menu = 0
        h.classic_disp = 1
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.classic_disp = 0
        self.assertEqual(h.send_ev(0x15010012), 0)  # KEY_POWER_OFF never swallowed


if __name__ == "__main__":
    unittest.main(verbosity=2)
