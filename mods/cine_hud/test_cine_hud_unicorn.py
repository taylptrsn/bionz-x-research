"""Dual-base Unicorn 2.1.4 verification for CineHUD.mod Phase 1 + Phase 2 + Phase 3
(Z0 Tally, Z3 HudDock/FLK/thermal telemetry, Z4 Exposure Scope, Z5 Wake Card, Z8 Portrait Strip,
Z9 Framelines, OSD themes, Phase 3 verified IMG:Env thermal pill + fail-closed unresolved fields)."""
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

# Verified ILCE-7C FW 2.03 9x11 AE OPD ring pages (same layout used by EShutterSpeed tests)
OPD_PTRS_PA = 0x0447AAA4
OPD_IDX_PA = 0x0447CB38
OPD_PTRS_PAGE = 0x0447A000
OPD_IDX_PAGE = 0x0447C000
OPD_LO_PAGE = 0x04494000
OPD_HI_PAGE = 0x04495000
OPD_SLOT0_VA = 0x64494E04
OPD_SLOT1_VA = 0x64495668
OPD_IDX_VA = 0x62000000
OPD_PTRS_VA = 0x62001000
OPD_LO_VA = 0x62002000
OPD_HI_VA = 0x62003000
OPD_ROW_STRIDE = 0x84
OPD_CELL_STRIDE = 12

UIPC_POOL = 0x63000000
UIPC_POOL_SZ = 0x100000

# Verified ILCE-7C FW 2.03 IMG:Env thermal page (Astro.mod E2600054 / CineHUD Phase 3)
TEL_PAGE_PA = 0x04651000
TEL_VA = 0x62004000
TEL_TENV_OFF = 0x0A3E
TEL_TNOW_OFF = 0x0A40

# Phase 2/3 CineHudState offsets
OFF_CFG = 0x04
OFF_MOVREC = 0x20
OFF_DOCK_MASK = 0x34
OFF_FLK_ACTIVE = 0x144
OFF_Z4_HITS = 0x214
OFF_Z5_HITS = 0x218
OFF_Z8_HITS = 0x21C
OFF_Z5_WAKE_ACTIVE = 0x220
OFF_Z5_POWEROFF_EDGE = 0x224
OFF_Z5_DISMISS_CNT = 0x234
OFF_UIPC_FD = 0x238
OFF_UIPC_OK = 0x240
OFF_ACCEL_VALID = 0x24C
OFF_ACCEL_X = 0x250
OFF_ACCEL_Y = 0x252
OFF_ACCEL_Z = 0x254
OFF_ACCEL_ORIENT = 0x258
OFF_NO_DISP_INFO = 0x264
OFF_TEL_TRIED = 0x284
OFF_TEL_OK = 0x288
OFF_TEL_VA = 0x28C
OFF_TEL_FAIL_LOGGED = 0x290
OFF_TEL_TNOW = 0x294
OFF_TEL_TENV = 0x296
OFF_TEL_FRAMES = 0x298
OFF_Z3_TEL_HITS = 0x29C


def _luma8(w2: int) -> int:
    if w2 >= 462735:
        return 255
    return min(255, (w2 * 144) >> 18)


def _fc_color(l8: int) -> int:
    if l8 < 13:
        return 0x000F
    if l8 < 38:
        return 0x33AF
    if l8 < 77:
        return 0x3FFF
    if l8 < 128:
        return 0x3F3F
    if l8 < 179:
        return 0xFF2F
    if l8 < 217:
        return 0xF94F
    return 0xF11F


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

        # Phase 2 hardware/state knobs
        self.mem_ok = True
        self.mem_open_flags = []
        self.mmaps = []
        self.munmaps = []
        self.closes = {}
        self.opd_ptr_vas = (OPD_SLOT0_VA, OPD_SLOT1_VA)
        self.uipc_avail = True
        self.uipc_open_flags = []
        self.uipc_connect_ok = True
        self.uipc_geom = [0x100000, 0, 0, 0]
        self.uipc_connect_calls = 0
        self.uipc_msg_calls = 0
        self.uipc_queues = []
        self.uipc_msg_ops = []
        self.accel_valid = 1
        self.accel_xyz = (800, 0, -1000)
        self.mono_ms = 100000
        self.boot_offset_ms = 0
        self.tel_map_ok = True
        self.tel_tnow = 3700
        self.tel_tenv = 3600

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
            (OPD_IDX_VA, 0x4000),
            (TEL_VA, 0x1000),
            (UIPC_POOL, UIPC_POOL_SZ),
        ):
            m.mem_map(addr, sz, uc.UC_PROT_ALL)

        m.mem_write(TEL_VA + TEL_TENV_OFF, struct.pack("<h", self.tel_tenv))
        m.mem_write(TEL_VA + TEL_TNOW_OFF, struct.pack("<h", self.tel_tnow))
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

        # OPD ring defaults: ptr table -> verified slot VAs, active idx 0
        self.set_opd_ptr_vas()
        self.set_opd_idx(0)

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

    def _fd_path(self, fd):
        f = self.fds.get(fd)
        return f[0] if f else None

    def _on_svc(self, m, intno, _):
        r = [m.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(8)]
        n = r[7]
        if n == 5:
            p = self._cstr(r[0])
            if p == "/dev/mem":
                self.mem_open_flags.append(r[1])
                if not self.mem_ok:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFE)
                    return
                fd = self.nfd
                self.nfd += 1
                self.fds[fd] = [p, 0]
                m.reg_write(A.UC_ARM_REG_R0, fd)
            elif p == "/dev/uipc":
                self.uipc_open_flags.append(r[1])
                if not self.uipc_avail:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFE)
                    return
                fd = self.nfd
                self.nfd += 1
                self.fds[fd] = [p, 0]
                m.reg_write(A.UC_ARM_REG_R0, fd)
            elif p in self.files or (r[1] & 0x40):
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
            path = self._fd_path(r[0])
            if path:
                self.closes[path] = self.closes.get(path, 0) + 1
            self.fds.pop(r[0], None)
            m.reg_write(A.UC_ARM_REG_R0, 0)
        elif n == 19:
            f = self.fds.get(r[0])
            end = len(self.files.get(f[0], b"")) if f else 0
            m.reg_write(A.UC_ARM_REG_R0, end)
        elif n == 192:  # mmap2(addr, len, prot, flags, fd, pgoff)
            addr, length, prot, flags, fd, pgoff = r[0], r[1], r[2], r[3], r[4], r[5]
            path = self._fd_path(fd)
            self.mmaps.append((path, length, prot, flags, pgoff))
            if path == "/dev/mem":
                if pgoff == (TEL_PAGE_PA >> 12) and not self.tel_map_ok:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFEA)
                    return
                table = {
                    OPD_IDX_PAGE >> 12: OPD_IDX_VA,
                    OPD_PTRS_PAGE >> 12: OPD_PTRS_VA,
                    OPD_LO_PAGE >> 12: OPD_LO_VA,
                    OPD_HI_PAGE >> 12: OPD_HI_VA,
                    TEL_PAGE_PA >> 12: TEL_VA,
                }
                if length != 4096 or prot != 1 or pgoff not in table:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFEA)
                else:
                    m.reg_write(A.UC_ARM_REG_R0, table[pgoff])
            elif path == "/dev/uipc":
                if length != UIPC_POOL_SZ:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFEA)
                else:
                    m.reg_write(A.UC_ARM_REG_R0, UIPC_POOL)
            else:
                m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFEA)
        elif n == 91:  # munmap
            self.munmaps.append((r[0], r[1]))
            m.reg_write(A.UC_ARM_REG_R0, 0)
        elif n == 54:  # ioctl
            fd, req, arg = r[0], r[1], r[2]
            path = self._fd_path(fd)
            if path != "/dev/uipc":
                m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFF7)  # -EBADF
            elif req == 0x80000010:
                self.uipc_connect_calls += 1
                msg_ptr = struct.unpack("<I", m.mem_read(arg + 4, 4))[0]
                if self.uipc_connect_ok:
                    m.mem_write(msg_ptr, struct.pack("<4I", *self.uipc_geom))
                    m.reg_write(A.UC_ARM_REG_R0, 0)
                else:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFF)
            elif req == 0x80000006:
                self.uipc_msg_calls += 1
                queue = struct.unpack("<I", m.mem_read(arg, 4))[0]
                msg_ptr = struct.unpack("<I", m.mem_read(arg + 4, 4))[0]
                self.uipc_queues.append(queue)
                op = struct.unpack("<I", m.mem_read(msg_ptr + 16, 4))[0]
                out_ptr = struct.unpack("<I", m.mem_read(msg_ptr + 20, 4))[0]
                self.uipc_msg_ops.append(op)
                if queue != 0x00A30281 or op != 5:
                    m.mem_write(msg_ptr + 32, struct.pack("<I", 1))
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFFF)
                    return
                out = bytearray(16)
                if self.accel_valid:
                    out[0] = 1
                    struct.pack_into("<hhh", out, 8, *self.accel_xyz)
                m.mem_write(out_ptr, bytes(out))
                m.mem_write(msg_ptr + 32, struct.pack("<I", 0))
                m.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFF9)
        elif n == 263:  # clock_gettime(clk, ts)
            clk, ts_ptr = r[0], r[1]
            ms = self.mono_ms + (self.boot_offset_ms if clk == 7 else 0)
            m.mem_write(ts_ptr, struct.pack("<II", ms // 1000, (ms % 1000) * 1000000))
            m.reg_write(A.UC_ARM_REG_R0, 0)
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
        self.m.mem_write(self.bss + OFF_CFG, bytes(vals))

    def get_cfg(self):
        return list(self.m.mem_read(self.bss + OFF_CFG, 8))

    def set_u32(self, off, val):
        self.m.mem_write(self.bss + off, struct.pack("<I", val & 0xFFFFFFFF))

    def state_u32(self, off):
        return struct.unpack("<I", self.m.mem_read(self.bss + off, 4))[0]

    def state_i16(self, off):
        return struct.unpack("<h", self.m.mem_read(self.bss + off, 2))[0]

    def call_cfg(self, reason=2):
        return self.call(self.base + (self.syms["ch_cfg"] & ~1), reason)

    def render(self):
        _owner, _phase, _prio, cb, user = next(iter(self.rnd_subs.values()))
        self.call(cb, 0, self.RECS, 1, 0, user)

    def send_ev(self, eid):
        _owner, _prio, cb, user = next(iter(self.ev_subs.values()))
        return self.call(cb, eid, 0, 0, 0, user)

    def log_text(self):
        return self.files.get("/tmp_bt/mods/cine_hud.log", b"").decode(errors="replace")

    def advance_time(self, ms, boot_jump=0):
        self.mono_ms += ms
        self.boot_offset_ms += boot_jump

    # ---- OPD ring helpers ----
    def set_opd_ptr_vas(self, va0=OPD_SLOT0_VA, va1=OPD_SLOT1_VA):
        self.opd_ptr_vas = (va0, va1)
        self.m.mem_write(OPD_PTRS_VA + (OPD_PTRS_PA & 0xFFF), struct.pack("<II", va0, va1))

    def set_opd_idx(self, idx):
        self.m.mem_write(OPD_IDX_VA + (OPD_IDX_PA & 0xFFF), struct.pack("<I", idx))

    def _opd_slot_base(self, idx):
        va = self.opd_ptr_vas[idx]
        pa = va - 0x60000000
        page = pa & ~0xFFF
        if page == OPD_LO_PAGE:
            return OPD_LO_VA + (pa & 0xFFF)
        if page == OPD_HI_PAGE:
            return OPD_HI_VA + (pa & 0xFFF)
        return None

    def set_opd_cell(self, r, c, w2):
        for idx in (0, 1):
            base = self._opd_slot_base(idx)
            if base is not None:
                self.m.mem_write(base + r * OPD_ROW_STRIDE + c * OPD_CELL_STRIDE + 8,
                                 struct.pack("<I", w2 & 0xFFFFFFFF))

    def set_opd_uniform(self, w2):
        for r in range(9):
            for c in range(11):
                self.set_opd_cell(r, c, w2)

    def clear_opd(self):
        self.m.mem_write(OPD_LO_VA, b"\x00" * 0x1000)
        self.m.mem_write(OPD_HI_VA, b"\x00" * 0x1000)

    # ---- Phase 3 thermal page helpers ----
    def set_temp(self, tnow_centi, tenv_centi=None):
        if tenv_centi is None:
            tenv_centi = tnow_centi
        self.tel_tnow = tnow_centi
        self.tel_tenv = tenv_centi
        self.m.mem_write(TEL_VA + TEL_TNOW_OFF, struct.pack("<h", tnow_centi))
        self.m.mem_write(TEL_VA + TEL_TENV_OFF, struct.pack("<h", tenv_centi))

    def has_munmap(self, addr, size=4096):
        return (addr, size) in self.munmaps


class TestCineHudUnicorn(unittest.TestCase):
    def test_smod_contract_and_align8(self):
        raw = MOD_PATH.read_bytes()
        info = parse_smod(raw, require_align8=True)
        self.assertEqual(info.name, "CineHUD")
        self.assertEqual(info.auto_on, False)
        self.assertTrue(info.has_submenu)
        self.assertEqual(raw[68 + info.code_size + 4], 8)
        self.assertEqual(info.bss_size, 1024)
        # SMNU defaults: Framelines=0, Guide=0, Tally=1, HudDock=1, all Phase 2 rows Off
        smnu = 68 + info.code_size
        self.assertEqual(raw[smnu:smnu + 4], b"SMNU")
        defaults = []
        for i in range(8):
            item = smnu + 12 + i * 136
            defaults.append(raw[item + 1])
        self.assertEqual(defaults, [0, 0, 1, 1, 0, 0, 0, 0])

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

    # ---- Phase 2 tests ----
    def test_z4_exposure_scope_modes_and_fail_closed(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.mem_open_flags.clear()

        # Fail-closed when /dev/mem is unavailable (no ring => 0 px)
        h.mem_ok = False
        h.set_cfg([0, 0, 0, 0, 1, 0, 0, 0])  # 11-Col WFM
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(436, 304), 0x0000)
        self.assertEqual(h.px(440, 340), 0x0000)
        self.assertIn("ch_opd_open", h.log_text())
        h.mem_ok = True
        h.mem_open_flags.clear()
        h.mmaps.clear()

        # Ring open: O_RDONLY|O_SYNC (=0x101000), 4 KiB RO pages (ptrs, idx, lo, hi)
        h.set_cfg([0, 0, 0, 0, 1, 0, 0, 0])
        self.assertEqual(h.call_cfg(2), 0)
        h.set_opd_uniform(231368)  # luma 127
        for c in range(11):
            for r in range(9):
                h.set_opd_cell(r, c, 462735 if c == 0 else (231368 if c == 1 else 46273))
        h.clear_osd()
        h.render()
        self.assertIn(0x101000, h.mem_open_flags)
        mem_mmaps = [mm for mm in h.mmaps if mm[0] == "/dev/mem"]
        pages = sorted(mm[4] for mm in mem_mmaps)
        self.assertIn(OPD_IDX_PAGE >> 12, pages)
        self.assertIn(OPD_LO_PAGE >> 12, pages)
        self.assertIn(OPD_HI_PAGE >> 12, pages)
        for mm in mem_mmaps:
            self.assertEqual(mm[1], 4096)
            self.assertEqual(mm[2], 1)  # PROT_READ
        # Mode 1 WFM: col 0 peak=255 -> red bar from y=309; col 1 peak=127 -> yellow from y=341
        self.assertEqual(h.px(436, 304), 0xFF2F)   # accent border (stock yellow)
        self.assertEqual(h.px(440, 309), 0xF11F)   # col 0 clipped red top
        self.assertEqual(h.px(440, 372), 0x0000)   # below bar
        self.assertEqual(h.px(451, 341), 0xFF2F)   # col 1 accent bar top
        self.assertEqual(h.state_u32(OFF_Z4_HITS), 1)

        # dest_alpha == 0 preserve inside Z4
        h.set_cfg([0, 0, 0, 0, 2, 0, 0, 0])  # Mini 9x11 FC
        h.clear_osd()
        h.set_px(438, 307, 0xBEEF)
        h.set_opd_cell(0, 0, 462735)  # red
        h.set_opd_cell(0, 1, 231368)  # green
        h.set_opd_cell(0, 2, 46273)   # blue
        h.set_opd_cell(0, 3, 0)       # black
        h.render()
        self.assertEqual(h.px(438, 307), 0xBEEF)          # Sony icon preserved
        self.assertEqual(h.px(449, 307), _fc_color(_luma8(231368)))
        self.assertEqual(h.px(460, 307), _fc_color(_luma8(46273)))
        self.assertEqual(h.px(471, 307), _fc_color(0))
        self.assertEqual(h.px(482, 307), _fc_color(_luma8(46273)))

        # Mode 3 Sparse FC: active video only, <= 40 KiB dirty writes, EVF clips to y=26..453
        h.set_cfg([0, 0, 0, 0, 3, 0, 0, 0])
        h.set_opd_uniform(462735)  # all red
        h.panel_dev = 1
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(0, 0), 0xF11F)
        self.assertEqual(h.px(12, 12), 0xF11F)
        self.assertEqual(h.px(1, 1), 0x0000)
        buf = bytes(h.m.mem_read(h.OSD, h.STRIDE * h.H))
        nonzero = sum(1 for i in range(0, len(buf), 2) if buf[i] or buf[i + 1])
        self.assertLessEqual(nonzero * 2, 40 * 1024)
        h.panel_dev = 2
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(0, 26), 0xF11F)
        self.assertEqual(h.px(0, 10), 0x0000)    # above EVF active video
        self.assertEqual(h.px(0, 479), 0x0000)   # below EVF active video
        h.panel_dev = 1

        # Mode 4 ETTR: luma 127 -> +1.0 EV headroom green bar; clipped -> red pip marker
        h.set_cfg([0, 0, 0, 0, 4, 0, 0, 0])
        h.set_opd_uniform(231368)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(440, 332), 0x3F3F)
        self.assertEqual(h.px(459, 332), 0x3F3F)
        self.assertEqual(h.px(460, 332), 0x0000)
        self.assertEqual(h.px(440, 312), 0x0000)
        h.set_opd_uniform(462735)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(440, 332), 0x0000)  # 0 headroom => 0-width bar
        self.assertEqual(h.px(440, 312), 0xF11F)  # clipped-cell marker

        # Mode 5 Spot IRE: center zone (row 4, col 5)
        h.set_cfg([0, 0, 0, 0, 5, 0, 0, 0])
        h.clear_opd()
        h.set_opd_cell(4, 5, 231368)  # luma 127 -> IRE 50 -> yellow, 59 px bar
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(440, 332), 0xFF2F)
        self.assertEqual(h.px(498, 332), 0xFF2F)
        self.assertEqual(h.px(499, 332), 0x0000)
        h.clear_opd()
        h.set_opd_cell(4, 5, 462735)  # IRE 100 -> red, full 118 px
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(440, 332), 0xF11F)
        self.assertEqual(h.px(557, 332), 0xF11F)

        # Unknown/invalid OPD pointer VA -> fail closed (0 px)
        h2 = CineHudHarness(0x40000000)
        h2.call(h2.base + (h2.syms["ch_on"] & ~1), 0)
        h2.set_cfg([0, 0, 0, 0, 1, 0, 0, 0])
        h2.set_opd_ptr_vas(0, OPD_SLOT1_VA)
        h2.clear_osd()
        h2.render()
        self.assertEqual(h2.px(436, 304), 0x0000)
        self.assertIn("ch_opd_va", h2.log_text())

        # All-zero (absent) ring -> fail closed; no Z4 border drawn
        h3 = CineHudHarness(0x40000000)
        h3.call(h3.base + (h3.syms["ch_on"] & ~1), 0)
        h3.set_cfg([0, 0, 0, 0, 1, 0, 0, 0])
        h3.clear_opd()
        h3.clear_osd()
        h3.render()
        self.assertEqual(h3.px(436, 304), 0x0000)

    def test_z3_flk_badge_and_full_shelf(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_cfg([0, 0, 0, 2, 0, 0, 0, 0])  # HudDock Auto+FLK
        # Frame A: static -> first snapshot, no FLK
        h.set_opd_uniform(462735)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 0)
        self.assertEqual(h.px(176, 396), 0x0000)  # mask==0 and no FLK => 0 px

        # Frame B/C: large temporal swing -> FLK asserts after 2 consecutive frames
        h.set_opd_uniform(46273)
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 0)
        h.set_opd_uniform(462735)
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 1)
        # Badge draws even with dock_pill_mask == 0 in Auto+FLK mode
        self.assertEqual(h.px(176, 396), 0x88AF)   # dock border
        self.assertEqual(h.px(180, 397), 0xFF2F)   # amber top accent
        self.assertEqual(h.px(330, 402), 0xFF2F)   # "FLK" glyph F top row
        self.assertNotEqual(h.px(362, 402), 0x0000)  # "UP" prompt glyph

        # Decay: 3 low-score frames clear FLK; Auto+FLK returns to 0 px with mask==0
        for _ in range(2):
            h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 1)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 0)
        self.assertEqual(h.px(176, 396), 0x0000)

        # Re-arm FLK in Auto+FLK (2), then switch to Auto (1): badge must be ignored
        h.set_cfg([0, 0, 0, 2, 0, 0, 0, 0])
        h.set_opd_uniform(46273)
        h.render()
        h.set_opd_uniform(462735)
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 1)
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_FLK_ACTIVE), 1)
        self.assertEqual(h.px(176, 396), 0x0000)

        # Full+FLK (3) always draws the shelf (even mask==0 / no FLK) on LCD & EVF
        h.set_cfg([0, 0, 0, 3, 0, 0, 0, 0])
        h.clear_osd()
        h.panel_dev = 1
        h.render()
        self.assertEqual(h.px(176, 396), 0x88AF)
        self.assertEqual(h.px(180, 400), 0x112E)
        h.clear_osd()
        h.panel_dev = 2
        h.render()
        self.assertEqual(h.px(282, 428), 0x88AF)
        self.assertEqual(h.px(290, 436), 0x112E)
        h.panel_dev = 1
        # Off (0) draws nothing
        h.set_cfg([0, 0, 0, 0, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)

    def test_z5_wake_card_timing_and_s1_dismiss(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_cfg([0, 0, 0, 0, 0, 1, 0, 0])  # Wake Card
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 0)
        self.assertEqual(h.px(160, 124), 0x0000)

        # BOOTTIME - MONOTONIC jump > 50 ms => suspend wake
        h.advance_time(100, boot_jump=200)
        h.clear_osd()
        h.set_px(200, 150, 0x123F)  # Sony icon preserve inside card
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 1)
        self.assertEqual(h.px(160, 124), 0xFF2F)   # 2px accent border
        self.assertEqual(h.px(200, 140), 0x000E)   # panel bg
        self.assertEqual(h.px(180, 134), 0xFFFF)   # "C" glyph (CINEHUD)
        self.assertEqual(h.px(200, 150), 0x123F)   # dest_alpha == 0 preserve
        self.assertEqual(h.px(172, 164), 0xFF2F)   # full progress bar
        self.assertEqual(h.state_u32(OFF_Z5_HITS), 1)

        # At 1000 ms still visible, bar shrinks to 98 px
        h.advance_time(1000)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(160, 124), 0xFF2F)
        self.assertEqual(h.px(269, 164), 0xFF2F)
        self.assertEqual(h.px(270, 164), 0x000E)  # panel bg beyond shrunken bar

        # At 1500 ms the card expires
        h.advance_time(500)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 0)
        self.assertEqual(h.px(160, 124), 0x0000)

        # S1 press dismisses instantly (card was active before S1)
        h.advance_time(50, boot_jump=300)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 1)
        self.assertEqual(h.send_ev(0x15010022), 0)  # S1 press
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 0)
        self.assertEqual(h.state_u32(OFF_Z5_DISMISS_CNT), 1)
        self.assertEqual(h.send_ev(0x15010021), 0)  # S1 release
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(160, 124), 0x0000)

        # POWER_OFF edge wakes the card; it expires after 1.5 s
        self.assertEqual(h.send_ev(0x15010012), 0)
        self.assertEqual(h.state_u32(OFF_Z5_POWEROFF_EDGE), 1)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 1)
        self.assertEqual(h.state_u32(OFF_Z5_POWEROFF_EDGE), 0)
        self.assertEqual(h.px(160, 124), 0xFF2F)
        h.advance_time(1500)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(160, 124), 0x0000)

        # Disabled (cfg[5]=0): wake edges never draw the card
        h.set_cfg([0, 0, 0, 0, 0, 0, 0, 0])
        h.advance_time(50, boot_jump=300)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_Z5_WAKE_ACTIVE), 0)
        self.assertEqual(h.px(160, 124), 0x0000)

    def test_z8_portrait_strip_uipc_and_fail_closed(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_cfg([0, 0, 0, 0, 0, 2, 0, 0])  # Portrait
        h.clear_osd()
        h.render()
        # no_disp_info == 0 -> fail-closed: no UIPC open, no ioctl, no strip
        self.assertEqual(h.uipc_connect_calls, 0)
        self.assertEqual(h.uipc_msg_calls, 0)
        self.assertEqual(h.px(4, 64), 0x0000)

        # Opt-in state no_disp_info=1 opens /dev/uipc, connects, mmaps 1 MiB, polls op 5
        h.set_u32(OFF_NO_DISP_INFO, 1)
        h.accel_xyz = (800, 0, -1000)
        h.accel_valid = 1
        h.clear_osd()
        h.set_px(4, 64, 0xBEEF)  # Sony icon preserve at strip edge
        h.render()
        self.assertEqual(h.uipc_connect_calls, 1)
        self.assertEqual(h.uipc_msg_calls, 1)
        self.assertEqual(h.uipc_open_flags, [2])  # O_RDWR
        self.assertEqual(h.uipc_queues[0], 0x00A30281)
        self.assertEqual(h.uipc_msg_ops[0], 5)
        uipc_mmaps = [mm for mm in h.mmaps if mm[0] == "/dev/uipc"]
        self.assertEqual(len(uipc_mmaps), 1)
        self.assertEqual(uipc_mmaps[0][1], 0x100000)
        self.assertEqual(uipc_mmaps[0][2], 3)  # PROT_READ|PROT_WRITE
        self.assertEqual(uipc_mmaps[0][3], 1)  # MAP_SHARED
        self.assertEqual(h.state_u32(OFF_UIPC_OK), 1)
        self.assertEqual(h.state_u32(OFF_ACCEL_VALID), 1)
        self.assertEqual(h.state_i16(OFF_ACCEL_X), 800)
        self.assertEqual(h.state_i16(OFF_ACCEL_Z), -1000)
        self.assertEqual(h.state_u32(OFF_ACCEL_ORIENT), 1)
        self.assertEqual(h.px(4, 64), 0xBEEF)    # dest_alpha == 0 preserve
        self.assertEqual(h.px(5, 65), 0xFF2F)    # 2px accent border
        self.assertEqual(h.px(24, 66), 0x88AF)   # center tick / guide line
        self.assertEqual(h.px(620, 64), 0x0000)  # right strip not drawn
        self.assertEqual(h.state_u32(OFF_Z8_HITS), 1)

        # Poll throttle: < 15 frames does not re-issue ioctl
        h.accel_xyz = (-800, 0, -1000)
        h.render()
        self.assertEqual(h.uipc_msg_calls, 1)
        # After 15 rendered frames the poll runs and flips to the right strip
        for _ in range(14):
            h.render()
        self.assertEqual(h.uipc_msg_calls, 2)
        self.assertEqual(h.state_u32(OFF_ACCEL_ORIENT), 2)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(596, 64), 0xFF2F)
        self.assertEqual(h.px(24, 66), 0x0000)
        self.assertEqual(h.state_i16(OFF_ACCEL_X), -800)

        # Invalid accel sample -> no strip; small |X| -> no strip
        h.accel_valid = 0
        for _ in range(15):
            h.render()
        self.assertEqual(h.state_u32(OFF_ACCEL_VALID), 0)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(596, 64), 0x0000)
        self.assertEqual(h.px(4, 64), 0x0000)
        h.accel_valid = 1
        h.accel_xyz = (0, 0, -1000)
        for _ in range(15):
            h.render()
        self.assertEqual(h.state_u32(OFF_ACCEL_ORIENT), 0)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(4, 64), 0x0000)
        self.assertEqual(h.px(596, 64), 0x0000)

        # no_disp_info toggled off: valid accel still draws nothing
        h.accel_xyz = (800, 0, -1000)
        for _ in range(15):
            h.render()
        self.assertEqual(h.state_u32(OFF_ACCEL_ORIENT), 1)
        h.set_u32(OFF_NO_DISP_INFO, 0)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(4, 64), 0x0000)

        # Disabling portrait via live SMNU edit closes /dev/uipc and unmaps the pool
        self.assertEqual(h.call_cfg(2), 0)
        h.set_cfg([0, 0, 0, 0, 0, 1, 0, 0])
        self.assertEqual(h.call_cfg(2), 0)
        self.assertEqual(h.state_u32(OFF_UIPC_OK), 0)
        self.assertGreaterEqual(h.closes.get("/dev/uipc", 0), 1)
        self.assertTrue(any(va == UIPC_POOL for va, _ in h.munmaps))
        self.assertEqual(h.state_u32(OFF_UIPC_FD) & 0xFFFFFFFF, 0xFFFFFFFF)

        # Open failure (no /dev/uipc) fails closed, logs once, never crashes
        h2 = CineHudHarness(0x40000000)
        h2.call(h2.base + (h2.syms["ch_on"] & ~1), 0)
        h2.uipc_avail = False
        h2.set_cfg([0, 0, 0, 0, 0, 2, 0, 0])
        h2.set_u32(OFF_NO_DISP_INFO, 1)
        h2.clear_osd()
        h2.render()
        h2.render()
        self.assertEqual(h2.px(4, 64), 0x0000)
        self.assertEqual(h2.state_u32(OFF_UIPC_OK), 0)
        self.assertEqual(h2.log_text().count("ch_uipc_open"), 1)

        # Pool geometry mismatch -> fail closed (connect rejected), logs once
        h3 = CineHudHarness(0x40000000)
        h3.call(h3.base + (h3.syms["ch_on"] & ~1), 0)
        h3.uipc_geom = [0x800, 0, 0, 0]
        h3.set_cfg([0, 0, 0, 0, 0, 2, 0, 0])
        h3.set_u32(OFF_NO_DISP_INFO, 1)
        h3.clear_osd()
        h3.render()
        self.assertEqual(h3.px(4, 64), 0x0000)
        self.assertEqual(h3.state_u32(OFF_UIPC_OK), 0)
        self.assertIn("ch_uipc_conn", h3.log_text())

    def test_osd_theme_palettes_and_telemetry_fail_closed(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)

        # Guide Style Yellow (16:9) recolors with High-Con / Astro Red themes
        h.set_cfg([1, 2, 0, 0, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(100, 37), 0xFF2F)  # Stock yellow
        h.set_cfg([1, 2, 0, 0, 0, 0, 1, 0])  # High-Con
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(100, 37), 0xFF0F)
        h.set_cfg([1, 2, 0, 0, 0, 0, 2, 0])  # Astro Red
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(100, 37), 0xF33F)

        # Matte 50% off-white alpha differs per theme
        h.set_cfg([1, 3, 0, 0, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(20, 10), 0x0008)
        h.set_cfg([1, 3, 0, 0, 0, 0, 1, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(20, 10), 0x000A)
        h.set_cfg([1, 3, 0, 0, 0, 0, 2, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(20, 10), 0x1008)

        # REC tally + HudDock border/bg palette
        h.set_cfg([0, 0, 1, 1, 0, 0, 0, 0])
        h.set_u32(OFF_MOVREC, 1)
        h.set_u32(OFF_DOCK_MASK, 1)
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(0, 0), 0xF11F)
        self.assertEqual(h.px(176, 396), 0x88AF)
        self.assertEqual(h.px(180, 400), 0x112E)
        h.set_cfg([0, 0, 1, 1, 0, 0, 1, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(0, 0), 0xF00F)
        self.assertEqual(h.px(176, 396), 0xFFFF)
        self.assertEqual(h.px(180, 400), 0x000F)
        h.set_cfg([0, 0, 1, 1, 0, 0, 2, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(0, 0), 0xF00F)
        self.assertEqual(h.px(176, 396), 0xF22F)
        self.assertEqual(h.px(180, 400), 0x100E)

        # Telemetry Z3 (cfg[7]): verified thermal pill in Batt+Temp/All; Card-Min unresolved => 0 px
        for val in (1, 2, 3):
            ht = CineHudHarness(0x40000000)
            ht.call(ht.base + (ht.syms["ch_on"] & ~1), 0)
            ht.set_cfg([0, 0, 0, 1, 0, 0, 0, val])
            ht.clear_osd()
            ht.render()
            buf = bytes(ht.m.mem_read(ht.OSD, ht.STRIDE * ht.H))
            if val == 2:
                self.assertEqual(buf.count(0), len(buf), "Card-Min telemetry must stay fail-closed")
            else:
                self.assertLess(buf.count(0), len(buf), f"telemetry {val} drew no pixels")
                self.assertEqual(ht.px(176, 396), 0x88AF)
            self.assertIn(f"ch_tel_skip 0000000{val}", ht.log_text())

        # Invalid SMNU cfg values sanitize to 0 via ch_cfg
        h.set_cfg([9, 9, 9, 9, 9, 9, 9, 9])
        self.assertEqual(h.call_cfg(2), 0)
        self.assertEqual(h.get_cfg(), [0] * 8)
        h.set_u32(OFF_MOVREC, 0)
        h.set_u32(OFF_DOCK_MASK, 0)
        h.clear_osd()
        h.render()
        buf = bytes(h.m.mem_read(h.OSD, h.STRIDE * h.H))
        self.assertEqual(buf.count(0), len(buf))

    def test_phase3_telemetry_thermal_pill_palette_gating_and_fail_closed(self):
        h = CineHudHarness(0x40000000)
        h.call(h.base + (h.syms["ch_on"] & ~1), 0)
        h.set_temp(3742, 3588)  # 37.42 C / 35.88 C -> T37/35C
        h.mem_open_flags.clear()
        h.mmaps.clear()
        h.munmaps.clear()

        # Row 7 Off: 0 px, never opens/maps thermal page
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 0])
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_TEL_TRIED), 0)
        self.assertEqual(bytes(h.m.mem_read(h.OSD, h.STRIDE * h.H)).count(0), h.STRIDE * h.H)
        self.assertNotIn("ch_tel_skip", h.log_text())
        self.assertEqual([mm for mm in h.mmaps if mm[0] == "/dev/mem"], [])

        # Batt+Temp (1): O_RDONLY|O_SYNC 4 KiB RO thermal page; verified Tnow/Tenv drawn
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 1])
        h.clear_osd()
        h.render()
        self.assertIn(0x101000, h.mem_open_flags)
        mem_mmaps = [mm for mm in h.mmaps if mm[0] == "/dev/mem"]
        self.assertEqual(len(mem_mmaps), 1)
        self.assertEqual(mem_mmaps[0][1], 4096)
        self.assertEqual(mem_mmaps[0][2], 1)  # PROT_READ
        self.assertEqual(mem_mmaps[0][4], TEL_PAGE_PA >> 12)
        self.assertEqual(h.state_u32(OFF_TEL_OK), 1)
        self.assertEqual(h.state_u32(OFF_TEL_VA), TEL_VA)
        self.assertEqual(h.state_i16(OFF_TEL_TNOW), 3742)
        self.assertEqual(h.state_i16(OFF_TEL_TENV), 3588)
        self.assertEqual(h.state_u32(OFF_TEL_FRAMES), 1)
        self.assertEqual(h.state_u32(OFF_Z3_TEL_HITS), 1)
        # Shelf drawn in Auto even with dock_pill_mask == 0; stock accent yellow glyph at (180,402)
        self.assertEqual(h.px(176, 396), 0x88AF)
        self.assertEqual(h.px(180, 400), 0x112E)
        self.assertEqual(h.px(180, 402), 0xFF2F)  # 'T' top-left (row 0 = 111)
        self.assertEqual(h.px(182, 404), 0xFF2F)  # 'T' stem (row 1 = 010)
        self.assertEqual(h.px(180, 404), 0x112E)  # background beside stem
        # Skip log once for unresolved battery voltage field only
        h.render()
        self.assertEqual(h.log_text().count("ch_tel_skip 00000001"), 1)
        self.assertNotIn("ch_tel_skip 00000003", h.log_text())

        # Live thermal refresh: read-only sample updates state fields each rendered frame
        h.set_temp(4050, 3900)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_i16(OFF_TEL_TNOW), 4050)
        self.assertEqual(h.state_i16(OFF_TEL_TENV), 3900)
        self.assertEqual(h.state_u32(OFF_Z3_TEL_HITS), 3)

        # OSD theme palettes recolor telemetry glyph + shelf
        h.set_cfg([0, 0, 0, 1, 0, 0, 1, 1])  # High-Con
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(176, 396), 0xFFFF)
        self.assertEqual(h.px(180, 400), 0x000F)
        self.assertEqual(h.px(180, 402), 0xFF0F)
        h.set_cfg([0, 0, 0, 1, 0, 0, 2, 1])  # Astro Red
        h.clear_osd()
        h.render()
        self.assertEqual(h.px(176, 396), 0xF22F)
        self.assertEqual(h.px(180, 400), 0x100E)
        self.assertEqual(h.px(180, 402), 0xF22F)
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 1])  # back to Stock

        # EVF geometry (282,428,120,24) and negative temperatures format without crash
        h.panel_dev = 2
        h.set_temp(-512, -300)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_i16(OFF_TEL_TNOW), -512)
        self.assertEqual(h.state_i16(OFF_TEL_TENV), -300)
        self.assertEqual(h.px(282, 428), 0x88AF)
        self.assertEqual(h.px(290, 438), 0x112E)
        self.assertEqual(h.px(286, 435), 0xFF2F)
        h.panel_dev = 1
        h.set_temp(3742, 3588)

        # HudDock Z3 Off disables the pill; S1/menu/classic/live-view gating suppresses it
        h.set_cfg([0, 0, 0, 0, 0, 0, 0, 1])
        h.clear_osd()
        h.render()
        self.assertEqual(bytes(h.m.mem_read(h.OSD, h.STRIDE * h.H)).count(0), h.STRIDE * h.H)
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 1])
        h.clear_osd()
        h.send_ev(0x15010022)
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.send_ev(0x15010021)
        h.fn_menu = 1
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.fn_menu = 0
        h.classic_disp = 1
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.classic_disp = 0
        h.live_view = 0
        h.render()
        self.assertEqual(h.px(176, 396), 0x0000)
        h.live_view = 1

        # Card-Min (2): unresolved => 0 px, log once, ch_cfg closes/unmaps thermal page
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 2])
        self.assertEqual(h.call_cfg(2), 0)
        h.clear_osd()
        h.render()
        self.assertEqual(bytes(h.m.mem_read(h.OSD, h.STRIDE * h.H)).count(0), h.STRIDE * h.H)
        self.assertIn("ch_tel_skip 00000002", h.log_text())
        self.assertEqual(h.state_u32(OFF_TEL_OK), 0)
        self.assertEqual(h.state_u32(OFF_TEL_VA), 0)
        self.assertTrue(h.has_munmap(TEL_VA))

        # All (3): remaps thermal page, draws verified thermal only, logs battery+card mask once
        h.set_cfg([0, 0, 0, 1, 0, 0, 0, 3])
        self.assertEqual(h.call_cfg(2), 0)
        h.clear_osd()
        h.render()
        self.assertEqual(h.state_u32(OFF_TEL_OK), 1)
        self.assertEqual(h.state_u32(OFF_TEL_VA), TEL_VA)
        self.assertEqual(h.px(176, 396), 0x88AF)
        self.assertEqual(h.px(180, 402), 0xFF2F)
        self.assertIn("ch_tel_skip 00000003", h.log_text())
        self.assertEqual(h.log_text().count("ch_tel_skip 00000003"), 1)

        # ch_off unmaps telemetry page and resets lifecycle flags
        h.munmaps.clear()
        h.call(h.base + (h.syms["ch_off"] & ~1), 0)
        self.assertTrue(h.has_munmap(TEL_VA))
        self.assertEqual(h.state_u32(OFF_TEL_OK), 0)
        self.assertEqual(h.state_u32(OFF_TEL_VA), 0)
        self.assertEqual(h.state_u32(OFF_TEL_TRIED), 0)

        # Fail closed when /dev/mem open fails; retry works after ch_cfg reset
        h2 = CineHudHarness(0x40000000)
        h2.call(h2.base + (h2.syms["ch_on"] & ~1), 0)
        h2.mem_ok = False
        h2.set_cfg([0, 0, 0, 1, 0, 0, 0, 1])
        h2.clear_osd()
        h2.render()
        self.assertEqual(h2.px(176, 396), 0x0000)
        self.assertEqual(h2.state_u32(OFF_TEL_OK), 0)
        self.assertEqual(h2.state_u32(OFF_Z3_TEL_HITS), 0)
        self.assertIn("ch_tel_open 00000001", h2.log_text())
        h2.mem_ok = True
        self.assertEqual(h2.call_cfg(2), 0)
        h2.clear_osd()
        h2.render()
        self.assertEqual(h2.state_u32(OFF_TEL_OK), 1)
        self.assertEqual(h2.px(176, 396), 0x88AF)

        # Fail closed when thermal page mmap fails; retry works after ch_cfg reset
        h3 = CineHudHarness(0x40000000)
        h3.call(h3.base + (h3.syms["ch_on"] & ~1), 0)
        h3.tel_map_ok = False
        h3.set_cfg([0, 0, 0, 1, 0, 0, 0, 1])
        h3.clear_osd()
        h3.render()
        self.assertEqual(h3.px(176, 396), 0x0000)
        self.assertEqual(h3.state_u32(OFF_TEL_OK), 0)
        self.assertIn("ch_tel_open 00000002", h3.log_text())
        h3.tel_map_ok = True
        self.assertEqual(h3.call_cfg(2), 0)
        h3.clear_osd()
        h3.render()
        self.assertEqual(h3.state_u32(OFF_TEL_OK), 1)
        self.assertEqual(h3.px(176, 396), 0x88AF)


if __name__ == "__main__":
    unittest.main(verbosity=2)
