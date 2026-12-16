"""Offline Unicorn verification for EShutterSpeed.mod (ILCE-7C FW 2.03)."""
from __future__ import annotations

import os
import pathlib
import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_SL,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import parse_smod

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
MOD_PATH = REPO_ROOT / "mods" / "ilce_7c_203" / "EShutterSpeed.mod"
_AVCAM_REL = (
    pathlib.Path("extracted_Update_ILCE7CV203")
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha3_unpacked"
    / "av-cam.bin"
)

AVCAM_VA_BASE = 0x635C6000
AVCAM_PA_BASE = 0x035C6000

VA_CWB = 0x644B68F4
VA_SILENT = 0x644B641C
VA_STYPE = 0x644B6420
VA_BK4_30079 = 0x644D6CDE
VA_BK4_30085 = 0x644D99F4
VA_BK4_3012B = 0x644D4E54

LIROSEQ_PA_PAGE = 0x044B6000
LIRO_OFF_SILENT = 0x41C
LIRO_OFF_HOTSHOE = 0x5B8
LIRO_OFF_EXTSTROBE = 0x5C0
LIRO_OFF_CWB = 0x8F4

VIEW_SET_SILENT_UI_OFF = 0x006D75CA
LIBOBJ_DS_READ_OFF = 0x0012E610
LIBOBJ_PTHREAD_CREATE_OFF = 0x0010C600
LIBOBJ_PTHREAD_DETACH_OFF = 0x00109FEC
LIBOBJ_USLEEP_OFF = 0x0010FB50

CAVE_PA_OFF = 0x600

HOOK_SITES_PA_OFF = [
    0x03BA9CB8 - AVCAM_PA_BASE,
    0x03BB1AA8 - AVCAM_PA_BASE,
    0x03BDFFF0 - AVCAM_PA_BASE,
    0x03BAE258 - AVCAM_PA_BASE,
    0x03BB1EA0 - AVCAM_PA_BASE,
]

KEY_POWER_OFF = 0x15010012
KEY_S1_PRESS = 0x15010022
KEY_S1_REL = 0x15010021
KEY_S2_PRESS = 0x15010032
KEY_S2_REL = 0x15010031
KEY_DIAL_CW = 0x1507003A


def find_avcam() -> pathlib.Path | None:
    cands = [REPO_ROOT / "firmware" / _AVCAM_REL]
    env_fw = os.environ.get("BIONZX_FIRMWARE_DIR")
    if env_fw:
        cands.insert(0, pathlib.Path(env_fw) / _AVCAM_REL)
    for p in cands:
        if p.exists():
            return p
    return None


class _ModHostSim:
    """Unicorn harness simulating Linux syscalls + /dev/mem + MlBusApi + view/libObj."""

    MOD_BASE = 0x20000000
    STACK_TOP = 0x20200000
    SENTINEL = 0x20300000

    LIBTESTCMD_BASE = 0x21000000
    SHIM_STATE_VA = 0x21100000
    BUS_API_VA = 0x21200000
    BUS_STUB_BASE = 0x21300000

    VIEW_BASE = 0x22000000
    LIBOBJ_BASE = 0x23000000

    MMAP_ARENA = 0x30000000

    def __init__(self, mod_bytes: bytes, avcam_orig: bytes) -> None:
        self.parsed = parse_smod(mod_bytes)
        hdr = struct.unpack_from("<III32s6I", mod_bytes, 0)
        self.code_size = hdr[4]
        self.on_off = hdr[7]
        self.off_off = hdr[8]
        self.code_bytes = mod_bytes[68 : 68 + self.code_size]
        smnu_off = 68 + self.code_size
        (
            self.smnu_magic,
            self.smnu_cnt,
            self.smnu_bss_off,
            _pad,
            self.smnu_cfg_off,
        ) = struct.unpack_from("<IBBHI", mod_bytes, smnu_off)
        self.smnu_defaults = [
            mod_bytes[smnu_off + 12 + i * 136 + 1] for i in range(self.smnu_cnt)
        ]

        self.avcam_mem = bytearray(avcam_orig)
        self.liro_page = bytearray(0x1000)
        self.logs: list[str] = []
        self.silent_ui_calls: list[int] = []
        self.mmap_cursor = self.MMAP_ARENA
        self.mmap_pages: dict[int, int] = {}
        self.next_fd = 10
        self.fds: dict[int, dict] = {}
        self.ev_cb_va: int = 0
        self.ev_cb_owner: int = 0

        self.live_view: int = 1
        self.ds_shutter = bytearray(32)
        self.ds_mm = bytearray(32)
        self.set_shutter(1, 2000, valid=1)
        self.set_mm(0)

        self.mono_ms: int = 1000
        self.worker_fn: int = 0
        self.worker_arg: int = 0
        self.worker_detached: bool = False
        self.on_worker_sleep = None

        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.uc.mem_map(self.MOD_BASE, 0x10000)
        self.uc.mem_write(self.MOD_BASE, self.code_bytes)
        self.bss_base = self.MOD_BASE + self.code_size
        self.uc.mem_write(self.bss_base + self.smnu_bss_off, bytes(self.smnu_defaults))
        self.uc.mem_map(self.STACK_TOP - 0x10000, 0x10000)
        self.uc.mem_map(self.SENTINEL, 0x1000)

        # Mock libtestcmd.so + ShimState + MlBusApi ("BUS1")
        self.uc.mem_map(self.LIBTESTCMD_BASE, 0x10000)
        self.uc.mem_write(self.LIBTESTCMD_BASE + 0x2800, struct.pack("<I", self.SHIM_STATE_VA))

        self.uc.mem_map(self.SHIM_STATE_VA, 0x1000)
        shim_hdr = bytearray(0x40)
        struct.pack_into("<II", shim_hdr, 0x00, 0x4853324D, 2)  # "M2SH"
        struct.pack_into("<II", shim_hdr, 0x34, 0x31535542, self.BUS_API_VA)  # "BUS1"
        self.uc.mem_write(self.SHIM_STATE_VA, bytes(shim_hdr))

        self.uc.mem_map(self.BUS_API_VA, 0x1000)
        self.uc.mem_map(self.BUS_STUB_BASE, 0x1000)
        self.uc.mem_write(self.BUS_STUB_BASE + 0x00, b"\x70\x47")  # ev_subscribe
        self.uc.mem_write(self.BUS_STUB_BASE + 0x10, b"\x70\x47")  # cleanup_owner
        self.uc.mem_write(self.BUS_STUB_BASE + 0x20, b"\x70\x47")  # query_live_view

        bus_hdr = bytearray(0x60)
        struct.pack_into("<IIII", bus_hdr, 0x00, 0x31535542, 1, 0x3F, 0)
        struct.pack_into("<I", bus_hdr, 0x10, self.BUS_STUB_BASE + 0x01)
        struct.pack_into("<I", bus_hdr, 0x3C, self.BUS_STUB_BASE + 0x21)
        struct.pack_into("<I", bus_hdr, 0x54, self.BUS_STUB_BASE + 0x11)
        self.uc.mem_write(self.BUS_API_VA, bytes(bus_hdr))

        # Mock viewUnified2.so + libObj.so entry stubs
        self.uc.mem_map(self.VIEW_BASE, 0x1000)
        self.uc.mem_map(self.VIEW_BASE + 0x006D7000, 0x1000)
        self.uc.mem_write(self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF, b"\x70\x47")  # Thumb bx lr

        self.uc.mem_map(self.LIBOBJ_BASE, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x00109000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0010C000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0010F000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0012E000, 0x1000)
        arm_bxlr = b"\x1e\xff\x2f\xe1"
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_CREATE_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_DETACH_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_USLEEP_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_DS_READ_OFF, b"\x70\x47")  # Thumb bx lr

        self.uc.hook_add(UC_HOOK_INTR, self._on_intr)
        self.uc.hook_add(
            UC_HOOK_CODE,
            self._on_bus_stub,
            begin=self.BUS_STUB_BASE,
            end=self.BUS_STUB_BASE + 0x30,
        )
        self.uc.hook_add(
            UC_HOOK_CODE,
            self._on_view_stub,
            begin=self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF,
            end=self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF + 4,
        )
        self.uc.hook_add(
            UC_HOOK_CODE,
            self._on_libobj_stub,
            begin=self.LIBOBJ_BASE + 0x00109000,
            end=self.LIBOBJ_BASE + 0x0012F000,
        )

    def set_liro(
        self,
        *,
        silent: int | None = None,
        hotshoe: int | None = None,
        extstrobe: int | None = None,
        cwb: int | None = None,
    ) -> None:
        if silent is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_SILENT, silent)
        if hotshoe is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_HOTSHOE, hotshoe)
        if extstrobe is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_EXTSTROBE, extstrobe)
        if cwb is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_CWB, cwb)
        for va, pa_page in self.mmap_pages.items():
            if pa_page == LIROSEQ_PA_PAGE:
                self.uc.mem_write(va, bytes(self.liro_page))

    def set_shutter(self, num: int, den: int, valid: int = 1) -> None:
        self.ds_shutter = bytearray(32)
        struct.pack_into("<HH", self.ds_shutter, 0, num & 0xFFFF, den & 0xFFFF)
        struct.pack_into("<H", self.ds_shutter, 14, valid & 0xFFFF)

    def set_mm(self, ev_steps: int) -> None:
        self.ds_mm = bytearray(32)
        struct.pack_into("<b", self.ds_mm, 7, ev_steps)

    def stop_worker(self) -> None:
        self.uc.mem_write(self.bss_base + 56, struct.pack("<I", 0))

    def read_state_u32(self, off: int) -> int:
        return struct.unpack("<I", self.uc.mem_read(self.bss_base + off, 4))[0]

    def _read_cstr(self, addr: int) -> str:
        out = bytearray()
        for i in range(256):
            b = self.uc.mem_read(addr + i, 1)[0]
            if b == 0:
                break
            out.append(b)
        return out.decode("ascii", errors="replace")

    def _on_bus_stub(self, uc: Uc, address: int, size: int, user_data: object) -> None:
        if address == self.BUS_STUB_BASE + 0x00:
            self.ev_cb_owner = uc.reg_read(UC_ARM_REG_R0)
            self.ev_cb_va = uc.reg_read(UC_ARM_REG_R2)
            uc.reg_write(UC_ARM_REG_R0, 1)
        elif address == self.BUS_STUB_BASE + 0x10:
            self.ev_cb_va = 0
            uc.reg_write(UC_ARM_REG_R0, 1)
        elif address == self.BUS_STUB_BASE + 0x20:
            uc.reg_write(UC_ARM_REG_R0, self.live_view)

    def _on_view_stub(self, uc: Uc, address: int, size: int, user_data: object) -> None:
        if address == self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF:
            val = uc.reg_read(UC_ARM_REG_R1)
            self.silent_ui_calls.append(val)
            self.set_liro(silent=(1 if val == 2 else 0))
            uc.reg_write(UC_ARM_REG_R0, 0)

    def _on_libobj_stub(self, uc: Uc, address: int, size: int, user_data: object) -> None:
        off = address - self.LIBOBJ_BASE
        if off == LIBOBJ_PTHREAD_CREATE_OFF:
            tid_ptr = uc.reg_read(UC_ARM_REG_R0)
            self.worker_fn = uc.reg_read(UC_ARM_REG_R2)
            self.worker_arg = uc.reg_read(UC_ARM_REG_R3)
            if tid_ptr:
                uc.mem_write(tid_ptr, struct.pack("<I", 1))
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif off == LIBOBJ_PTHREAD_DETACH_OFF:
            self.worker_detached = True
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif off == LIBOBJ_USLEEP_OFF:
            us = uc.reg_read(UC_ARM_REG_R0)
            self.mono_ms += us // 1000
            if self.on_worker_sleep is not None:
                self.on_worker_sleep(self)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif off == LIBOBJ_DS_READ_OFF:
            did = uc.reg_read(UC_ARM_REG_R0)
            buf = uc.reg_read(UC_ARM_REG_R1)
            if did == 1:
                uc.mem_write(buf, bytes(self.ds_shutter))
            elif did == 2:
                uc.mem_write(buf, bytes(self.ds_mm))

    def _on_intr(self, uc: Uc, intno: int, user_data: object) -> None:
        if intno != 2:
            raise AssertionError(f"Unexpected interrupt {intno} at PC=0x{uc.reg_read(UC_ARM_REG_PC):08x}")
        nr = uc.reg_read(UC_ARM_REG_R7)
        r0 = uc.reg_read(UC_ARM_REG_R0)
        r1 = uc.reg_read(UC_ARM_REG_R1)
        r2 = uc.reg_read(UC_ARM_REG_R2)

        if nr == 5:  # open
            path = self._read_cstr(r0)
            fd = self.next_fd
            self.next_fd += 1
            if path == "/proc/self/maps":
                data = (
                    f"{self.LIBTESTCMD_BASE:08x}-{self.LIBTESTCMD_BASE+0x10000:08x} r-xp 00000000 00:00 0 /usr/lib/libtestcmd.so\n"
                    f"{self.VIEW_BASE:08x}-{self.VIEW_BASE+0x800000:08x} r-xp 00000000 00:00 0 /usr/lib/viewUnified2.so\n"
                    f"{self.LIBOBJ_BASE:08x}-{self.LIBOBJ_BASE+0x200000:08x} r-xp 00000000 00:00 0 /usr/lib/libObj.so\n"
                ).encode("ascii")
                self.fds[fd] = {"kind": "maps", "data": data, "pos": 0}
            elif path == "/dev/mem":
                self.fds[fd] = {"kind": "devmem"}
            else:
                self.fds[fd] = {"kind": "log", "path": path}
            uc.reg_write(UC_ARM_REG_R0, fd)
        elif nr == 3:  # read
            info = self.fds.get(r0)
            if not info or info["kind"] != "maps":
                uc.reg_write(UC_ARM_REG_R0, 0)
                return
            pos = info["pos"]
            chunk = info["data"][pos : pos + r2]
            info["pos"] += len(chunk)
            if chunk:
                uc.mem_write(r1, chunk)
            uc.reg_write(UC_ARM_REG_R0, len(chunk))
        elif nr == 4:  # write
            info = self.fds.get(r0)
            msg = bytes(uc.mem_read(r1, r2)).decode("ascii", errors="replace")
            if info and info["kind"] == "log":
                self.logs.append(msg.strip())
            uc.reg_write(UC_ARM_REG_R0, r2)
        elif nr == 6:  # close
            self.fds.pop(r0, None)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 192:  # mmap2
            pgoff = uc.reg_read(UC_ARM_REG_R5)
            pa_page = pgoff << 12
            va = self.mmap_cursor
            self.mmap_cursor += 0x1000
            self.uc.mem_map(va, 0x1000)
            off = pa_page - AVCAM_PA_BASE
            if pa_page == LIROSEQ_PA_PAGE:
                self.uc.mem_write(va, bytes(self.liro_page))
            elif 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                self.uc.mem_write(va, bytes(self.avcam_mem[off : off + 0x1000]))
            self.mmap_pages[va] = pa_page
            uc.reg_write(UC_ARM_REG_R0, va)
        elif nr == 91:  # munmap
            pa_page = self.mmap_pages.pop(r0, None)
            if pa_page is not None and pa_page != LIROSEQ_PA_PAGE:
                off = pa_page - AVCAM_PA_BASE
                if 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                    self.avcam_mem[off : off + 0x1000] = self.uc.mem_read(r0, 0x1000)
            self.uc.mem_unmap(r0, 0x1000)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 162:  # nanosleep
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 263:  # clock_gettime
            uc.mem_write(r1, struct.pack("<2I", self.mono_ms // 1000, (self.mono_ms % 1000) * 1000000))
            uc.reg_write(UC_ARM_REG_R0, 0)
        else:
            raise AssertionError(f"Unhandled SVC {nr}")

    def call(self, addr: int, args: tuple[int, ...] = (), max_steps: int = 200000) -> int:
        regs = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]
        for i, val in enumerate(args[:4]):
            self.uc.reg_write(regs[i], val & 0xFFFFFFFF)
        sp = self.STACK_TOP - 0x40
        if len(args) > 4:
            for idx, val in enumerate(args[4:]):
                self.uc.mem_write(sp + idx * 4, struct.pack("<I", val & 0xFFFFFFFF))
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        self.uc.reg_write(UC_ARM_REG_SP, sp)
        self.uc.reg_write(UC_ARM_REG_LR, self.SENTINEL | 1)
        self.uc.emu_start(addr | 1, self.SENTINEL, count=max_steps)
        ret = self.uc.reg_read(UC_ARM_REG_R0)
        return ret - 0x100000000 if (ret & 0x80000000) else ret

    def call_on(self) -> int:
        return self.call(self.MOD_BASE + self.on_off)

    def call_off(self) -> int:
        return self.call(self.MOD_BASE + self.off_off)

    def call_cfg(self, cfg0: int, cfg1: int | None = None) -> int:
        self.uc.mem_write(self.bss_base + self.smnu_bss_off, bytes([cfg0]))
        if cfg1 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 1, bytes([cfg1]))
        return self.call(self.MOD_BASE + self.smnu_cfg_off, (2,))

    def send_bus_event(self, event_id: int) -> int:
        assert self.ev_cb_va != 0
        return self.call(self.ev_cb_va, (event_id, 0, 0, 0))

    def trigger_power_off(self) -> int:
        return self.send_bus_event(KEY_POWER_OFF)

    def run_worker(self, on_sleep) -> None:
        assert self.worker_fn != 0
        self.on_worker_sleep = on_sleep
        try:
            self.call(self.worker_fn, (self.worker_arg,), max_steps=5_000_000)
        finally:
            self.on_worker_sleep = None


class TestEShutterSpeedUnicorn(unittest.TestCase):
    avcam_orig: bytes = b""
    mod_bytes: bytes = b""

    @classmethod
    def setUpClass(cls) -> None:
        av = find_avcam()
        if av is None:
            raise unittest.SkipTest("ILCE-7C 2.03 av-cam.bin not present")
        cls.avcam_orig = av.read_bytes()
        cls.mod_bytes = MOD_PATH.read_bytes()

    def test_part_a_smod_format_lifecycle_and_guards(self) -> None:
        parsed = parse_smod(self.mod_bytes)
        self.assertEqual(parsed.name, "E-Shutter Speed")
        self.assertEqual(len(parsed.hooks), 0)
        self.assertTrue(parsed.has_submenu)
        smnu_off = 68 + parsed.code_size
        smnu_magic, smnu_cnt, smnu_bss_off, smnu_flags, _smnu_cfg_off = struct.unpack_from("<IBBHI", self.mod_bytes, smnu_off)
        self.assertEqual(smnu_cnt, 1)
        self.assertEqual(smnu_magic, 0x554E4D53)  # "SMNU"
        self.assertEqual(smnu_bss_off, 4)
        self.assertEqual(smnu_flags, 3)  # SMOD_SUBMENU_FLAG_RADIO | SMOD_SUBMENU_FLAG_AUTO_CLOSE

        opt_cnt, item0_def = struct.unpack_from("<BB", self.mod_bytes, smnu_off + 12)
        self.assertEqual(opt_cnt, 4)
        self.assertEqual(item0_def, 0)
        opts = [
            self.mod_bytes[smnu_off + 40 + k * 18 : smnu_off + 40 + (k + 1) * 18].split(b"\x00", 1)[0].decode("ascii")
            for k in range(4)
        ]
        self.assertEqual(opts, ["Off", "1/8000 s", "1/16000 s", "1/25000 s"])

        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.ev_cb_va, 0)
        self.assertEqual(struct.unpack_from("<2I", sim.avcam_mem, CAVE_PA_OFF + 0xF8), (0x31535345, 0x1D00))
        for off in HOOK_SITES_PA_OFF:
            self.assertNotEqual(sim.avcam_mem[off : off + 4], self.avcam_orig[off : off + 4])

        # Live radio picks: 2 = 1/16000 s, 3 = 1/25000 s, 1 = 1/8000 s
        self.assertEqual(sim.call_cfg(2), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1E00)
        self.assertEqual(sim.call_cfg(3), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1EAA)
        self.assertEqual(sim.call_cfg(1), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1D00)

        # Clean OFF restores every single byte of av-cam.bin verbatim
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)

        # 0x15010012 (H01) always returns MLV2_EVT_PASS (0) and does NOT tear down active patch mid-session
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.trigger_power_off(), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xF8)[0], 0x31535345)
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)

        # Fail-closed guard 1: ORIL mismatch
        bad_oril = bytearray(self.avcam_orig)
        bad_oril[0xB8] ^= 1
        sim_bad = _ModHostSim(self.mod_bytes, bytes(bad_oril))
        self.assertEqual(sim_bad.call_on(), -1)
        self.assertEqual(bytes(sim_bad.avcam_mem), bytes(bad_oril))

        # Fail-closed guard 2: foreign cave byte
        bad_cave = bytearray(self.avcam_orig)
        bad_cave[CAVE_PA_OFF + 4] = 0xAA
        sim_cave = _ModHostSim(self.mod_bytes, bytes(bad_cave))
        self.assertEqual(sim_cave.call_on(), -1)
        self.assertEqual(bytes(sim_cave.avcam_mem), bytes(bad_cave))

        # Fail-closed guard 3: mutated opcode at each of the 5 hook sites
        for idx, off in enumerate(HOOK_SITES_PA_OFF):
            bad_site = bytearray(self.avcam_orig)
            bad_site[off] ^= 0xFF
            sim_site = _ModHostSim(self.mod_bytes, bytes(bad_site))
            self.assertEqual(sim_site.call_on(), -1, f"site {idx} guard failed")
            self.assertEqual(bytes(sim_site.avcam_mem), bytes(bad_site))

    def _run_avcam_sites(self, patched_avcam: bytes, tv_expected: int) -> None:
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        av_sz = (len(patched_avcam) + 0xFFF) & ~0xFFF
        uc.mem_map(AVCAM_VA_BASE, av_sz)
        uc.mem_write(AVCAM_VA_BASE, patched_avcam)
        av_end = AVCAM_VA_BASE + av_sz
        uc.mem_map(av_end, 0x64800000 - av_end)
        stack_base = 0x65000000
        uc.mem_map(stack_base, 0x10000)
        sentinel = 0x66000000
        uc.mem_map(sentinel, 0x1000)

        uc.mem_write(VA_BK4_30079, struct.pack("<H", 0x1C00))
        uc.mem_write(VA_BK4_30079 + 0x98, struct.pack("<H", 0x1D00))
        uc.mem_write(VA_BK4_30079 + 0xB8, struct.pack("<H", 0x1C00))
        uc.mem_write(VA_BK4_30085, struct.pack("<H", 0x1C00))
        uc.mem_write(VA_BK4_3012B, struct.pack("<H", 0x1C00))

        def set_mode(silent: int, stype: int, cwb: int) -> None:
            uc.mem_write(VA_SILENT, struct.pack("<I", silent))
            uc.mem_write(VA_STYPE, struct.pack("<I", stype))
            uc.mem_write(VA_CWB, struct.pack("<I", cwb))

        def check_bk4_untouched() -> None:
            self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_30079, 2))[0], 0x1C00)
            self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_30085, 2))[0], 0x1C00)
            self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_3012B, 2))[0], 0x1C00)

        sp = stack_base + 0x8000

        for (silent, stype, cwb, r0_cwb, exp) in [
            (0, 0, 0, 0, 0x1C00),
            (0, 1, 0, 0, 0x1C00),
            (1, 0, 1, 0, 0x1C00),
            (1, 0, 0, 1, 0x1C00),
            (1, 0, 0, 0, tv_expected),
            (0, 2, 0, 0, tv_expected),
        ]:
            set_mode(silent, stype, cwb)
            uc.reg_write(UC_ARM_REG_R0, r0_cwb)
            uc.reg_write(UC_ARM_REG_R1, 5)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
            uc.emu_start(0x63BA9CB8 | 1, sentinel, count=1000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), exp)

        for (silent, stype, exp) in [(0, 0, 0x1C00), (1, 0, tv_expected), (0, 2, tv_expected)]:
            set_mode(silent, stype, 0)
            uc.reg_write(UC_ARM_REG_SL, VA_BK4_30085 - 0x16)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_R4, 0x12345678)
            uc.reg_write(UC_ARM_REG_R5, 0x9ABCDEF0)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.emu_start(0x63BB1AA2 | 1, 0x63BB1AB6, count=1000)
            val = struct.unpack("<H", uc.mem_read(sp + 0x134, 2))[0]
            self.assertEqual(val, exp)

        r4_obj = stack_base + 0x2000
        for (silent, stype, bk4_val, exp) in [
            (0, 0, 0x1C00, 0x1C00),
            (1, 0, 0x1C00, tv_expected),
            (0, 2, 0x1C00, tv_expected),
            (0, 0, 0x0000, 0x1F00),
        ]:
            set_mode(silent, stype, 0)
            uc.mem_write(VA_BK4_30079, struct.pack("<H", bk4_val))
            uc.mem_write(r4_obj + 0x7E, struct.pack("<H", 0x1F00))
            uc.mem_write(r4_obj + 0xA2, struct.pack("<H", 0x0B00))
            uc.reg_write(UC_ARM_REG_R4, r4_obj)
            uc.reg_write(UC_ARM_REG_R5, 0x646529C4)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.mem_write(sp + 12, struct.pack("<I", sentinel | 1))
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.emu_start(0x63BDFFD4 | 1, sentinel, count=1000)
            got = struct.unpack("<H", uc.mem_read(r4_obj + 0x7E, 2))[0]
            self.assertEqual(got, exp)
        uc.mem_write(VA_BK4_30079, struct.pack("<H", 0x1C00))

        r4_bae = stack_base + 0x3000
        r5_bae = stack_base + 0x3400
        r0_bae = stack_base + 0x3800
        for (silent, stype, exp) in [(0, 0, 0x1C00), (1, 0, tv_expected)]:
            set_mode(silent, stype, 0)
            uc.mem_write(r0_bae + 2, b"\x01")
            uc.mem_write(r4_bae + 0x2E2, b"\x00")
            uc.mem_write(r4_bae + 0x2E6, struct.pack("<H", 0))
            uc.mem_write(r5_bae + 0x470, struct.pack("<I", stype))
            uc.mem_write(sp + 0x18, struct.pack("<I", 0x646529C4))
            uc.mem_write(sp + 0x24, struct.pack("<I", r0_bae))
            uc.reg_write(UC_ARM_REG_R4, r4_bae)
            uc.reg_write(UC_ARM_REG_R5, r5_bae)
            uc.reg_write(UC_ARM_REG_R7, 0x646529C4)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.emu_start(0x63BAE23A | 1, 0x63BAE25C, count=1000)
            got = struct.unpack("<H", uc.mem_read(r4_bae + 0x2E6, 2))[0]
            self.assertEqual(got, exp)

        r4_ea0 = stack_base + 0x4000
        r5_ea0 = stack_base + 0x4400
        for (silent, stype, r6_prior, exp) in [
            (0, 0, 0x1C00, 0x1C00),
            (0, 1, 0x1C00, 0x1C00),
            (1, 0, tv_expected, tv_expected),
            (0, 2, tv_expected, tv_expected),
            (1, 0, 0x1800, 0x1800),
            (0, 2, 0x1800, 0x1800),
        ]:
            set_mode(silent, stype, 0)
            uc.mem_write(r4_ea0 + 0x4C4, struct.pack("<I", 0))
            uc.mem_write(r4_ea0 + 0x46C, struct.pack("<I", 5))
            uc.mem_write(r4_ea0 + 0x470, struct.pack("<I", stype))
            uc.mem_write(sp + 0x12C, struct.pack("<H", r6_prior))
            uc.mem_write(r5_ea0 + 0x2E6, struct.pack("<H", 0))
            uc.reg_write(UC_ARM_REG_R4, r4_ea0)
            uc.reg_write(UC_ARM_REG_R5, r5_ea0)
            uc.reg_write(UC_ARM_REG_R8, 0x646529C4)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.emu_start(0x63BB1E62 | 1, 0x63BB1EA8, count=1000)
            got_sp = struct.unpack("<H", uc.mem_read(sp + 0x12C, 2))[0]
            got_r5 = struct.unpack("<H", uc.mem_read(r5_ea0 + 0x2E6, 2))[0]
            self.assertEqual(got_sp, exp)
            self.assertEqual(got_r5, exp)

        check_bk4_untouched()

    def test_part_b_real_avcam_execution_1_8000_and_1_16000(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1D00)

        self.assertEqual(sim.call_cfg(2), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1E00)

        self.assertEqual(sim.call_cfg(3), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1EAA)

        self.assertEqual(sim.call_off(), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1C00)

    def test_part_c_radio_menu_always_starts_hybrid_auto(self) -> None:
        # Picking 1/8000 (1), 1/16000 (2), or 1/25000 (3) enables Hybrid Auto automatically
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_liro(silent=0)
        sim.uc.mem_write(sim.bss_base + sim.smnu_bss_off, b"\x02")  # 1/16000 s
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.worker_fn, 0)
        self.assertTrue(sim.worker_detached)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1E00)
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(sim.read_state_u32(56), 0)  # worker_run == 0

    def test_part_d_hybrid_me_state_machine_and_guards(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_liro(silent=0, hotshoe=0, extstrobe=0, cwb=0)
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.worker_fn, 0)
        self.assertTrue(sim.worker_detached)
        self.assertEqual(sim.silent_ui_calls, [])

        # Scenario 1: Overexposed at 1/4000 -> ON on tick 2, cooldown blocks immediate revert,
        # then <= 1/2000 for 7 ticks reverts OFF.
        ticks = [0]

        def drive_over_and_revert(h: _ModHostSim) -> None:
            t = ticks[0]
            ticks[0] += 1
            if t == 0:
                h.set_shutter(1, 2000)
                h.set_mm(0)
            elif t == 1:
                # 1/4000 mm=+2 tick 1 (not enough yet)
                h.set_shutter(1, 4000)
                h.set_mm(2)
            elif t == 2:
                # tick 2 -> should switch ON
                self.assertEqual(h.silent_ui_calls, [])
            elif t == 3:
                self.assertEqual(h.silent_ui_calls, [2])
                # Drop to 1/2000: must hold for cooldown (1500ms) + 7 ticks
                h.set_shutter(1, 2000)
                h.set_mm(0)
            elif t < 13:
                # Cooldown ends around t=12, 7 ticks from t=3..9 already counted,
                # check it stays ON at least until cooldown expires
                if h.mono_ms - h.read_state_u32(72) < 1500:
                    self.assertEqual(h.silent_ui_calls, [2])
            elif t == 15:
                self.assertEqual(h.silent_ui_calls, [2, 1])
                h.stop_worker()

        sim.run_worker(drive_over_and_revert)
        self.assertEqual(sim.silent_ui_calls, [2, 1])

        # Scenario 2: Guards block ON (Flash, CWB, BULB, S1 held, Menu/Playback),
        # then Dial CW at 1/4000 triggers ON immediately, then Flash forces immediate revert.
        sim.silent_ui_calls.clear()
        sim.mono_ms = 20000
        sim.set_liro(silent=0, hotshoe=0, extstrobe=0, cwb=0)
        sim.uc.mem_write(sim.bss_base + 56, struct.pack("<I", 1))  # worker_run = 1
        ticks2 = [0]

        def drive_guards_and_dial(h: _ModHostSim) -> None:
            t = ticks2[0]
            ticks2[0] += 1
            if t == 0:
                h.set_shutter(1, 4000)
                h.set_mm(3)
                h.set_liro(hotshoe=1)
            elif t in (1, 2):
                h.set_liro(hotshoe=0, cwb=1)
            elif t in (3, 4):
                h.set_liro(cwb=0)
                h.set_shutter(0xFFFF, 0)  # BULB
            elif t in (5, 6):
                h.set_shutter(1, 4000)
                h.uc.mem_write(h.bss_base + 64, struct.pack("<I", 1))  # s1_held = 1
            elif t in (7, 8):
                h.uc.mem_write(h.bss_base + 64, struct.pack("<I", 0))  # s1_held = 0
                h.live_view = 0  # Menu / Playback
            elif t == 9:
                self.assertEqual(h.silent_ui_calls, [])
                h.live_view = 1
                h.set_mm(0)
                # Dial DOWN at 1/4000 -> 1/3200: stamp dial_pulse_ms at t=9 (age 0 < 100ms),
                # then shutter drops to 1/3200 on t=10 -> must NOT trigger Silent=On!
                h.uc.mem_write(h.bss_base + 68, struct.pack("<I", h.mono_ms))
            elif t == 10:
                self.assertEqual(h.silent_ui_calls, [])
                h.set_shutter(1, 3200)
            elif t == 11:
                self.assertEqual(h.silent_ui_calls, [])
                # Dial UP against 1/4000 stop: stays 1/4000 for 150ms (>= 100ms settle) -> triggers ON!
                h.set_shutter(1, 4000)
                h.uc.mem_write(h.bss_base + 68, struct.pack("<I", h.mono_ms - 150))
            elif t == 12:
                self.assertEqual(h.silent_ui_calls, [2])
                # Regression: async lag (silent still 0 during cooldown) must NOT clear hybrid_owns_silent!
                h.set_liro(silent=0)
            elif t == 13:
                self.assertEqual(h.read_state_u32(52), 1)  # hybrid_owns_silent preserved!
                h.set_liro(silent=1)
                # Attaching flash reverts immediately
                h.set_liro(hotshoe=1)
            elif t == 14:
                self.assertEqual(h.silent_ui_calls, [2, 1])
                h.set_liro(hotshoe=0)
                # Manual user Silent=On must NEVER be reverted by Hybrid
                h.set_liro(silent=1)
                h.set_shutter(1, 60)
            elif t == 25:
                self.assertEqual(h.silent_ui_calls, [2, 1])
                h.stop_worker()

        sim.run_worker(drive_guards_and_dial)
        self.assertEqual(sim.silent_ui_calls, [2, 1])

        # Verify MlBusApi event callback tracks S1 (bit 0) and S2 (bit 1) independently
        self.assertEqual(sim.send_bus_event(KEY_S1_PRESS), 0)
        self.assertEqual(sim.read_state_u32(64), 1)
        self.assertEqual(sim.send_bus_event(KEY_S2_PRESS), 0)
        self.assertEqual(sim.read_state_u32(64), 3)
        self.assertEqual(sim.send_bus_event(KEY_S2_REL), 0)
        self.assertEqual(sim.read_state_u32(64), 1)  # S1 still held!
        self.assertEqual(sim.send_bus_event(KEY_S1_REL), 0)
        self.assertEqual(sim.read_state_u32(64), 0)
        self.assertEqual(sim.send_bus_event(KEY_DIAL_CW), 0)
        self.assertNotEqual(sim.read_state_u32(68), 0)

        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)


if __name__ == "__main__":
    unittest.main()
