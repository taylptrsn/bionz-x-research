"""Offline Unicorn verification for EShutterSpeed.mod v2 (ILCE-7C FW 2.03)."""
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
    UC_ARM_REG_R6,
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
VA_MOVREC = 0x644B6264
VA_STLMOV = 0x644B6290
VA_BK4_30079 = 0x644D6CDE
VA_BK4_30085 = 0x644D99F4
VA_BK4_3012B = 0x644D4E54

LIROSEQ_PA_PAGE = 0x044B6000
LIRO_OFF_MOVREC = 0x264
LIRO_OFF_STLMOV = 0x290
LIRO_OFF_SILENT = 0x41C
LIRO_OFF_STYPE = 0x420
LIRO_OFF_HOTSHOE = 0x5B8
LIRO_OFF_EXTSTROBE = 0x5C0
LIRO_OFF_CWB = 0x8F4

OSD_A_PA = 0x22AB2000
OSD_B_PA = 0x22B48000
OSD_SIZE = 640 * 480 * 2

VIEW_SET_SILENT_UI_OFF = 0x006D75CA
LIBOBJ_DS_READ_OFF = 0x0012E610
LIBOBJ_PTHREAD_CREATE_OFF = 0x0010C600
LIBOBJ_PTHREAD_DETACH_OFF = 0x00109FEC
LIBOBJ_USLEEP_OFF = 0x0010FB50

CAVE_PA_OFF = 0x600
CAVE_VA = AVCAM_VA_BASE + CAVE_PA_OFF
CAVE_SIZE = 0x200
CAVE_OFF_SLOT0 = 0x1D0
CAVE_OFF_SLOT1 = 0x1E0
CAVE_OFF_VAR_CTRL = 0x1F0
CAVE_OFF_VERSION = 0x1F4
CAVE_OFF_MAGIC = 0x1F8
CAVE_OFF_TV_MAX = 0x1FC
ESS2_MAGIC = 0x32535345

HOOK_SITES_PA_OFF = [
    0x03BA9CB8 - AVCAM_PA_BASE,  # SITE1_GET_TV_MAX
    0x03BB1AA8 - AVCAM_PA_BASE,  # SITE2_BK4_30085
    0x03BDFFF0 - AVCAM_PA_BASE,  # SITE3_BK4_30079
    0x03BAE258 - AVCAM_PA_BASE,  # SITE4_BK4_3012B_BAE
    0x03BB1EA0 - AVCAM_PA_BASE,  # SITE5_BK4_3012B_EA0
    0x03BA0448 - AVCAM_PA_BASE,  # SITE6_VAR_TV_PRI
    0x03B9F948 - AVCAM_PA_BASE,  # SITE7_VAR_US64
    0x03B9F9C0 - AVCAM_PA_BASE,  # SITE8_VAR_US32
    0x03B9FAB8 - AVCAM_PA_BASE,  # SITE9_VAR_TV_SEC
    0x03E26BC8 - AVCAM_PA_BASE,  # SITE10_VAR_DELTA1
    0x03E26C68 - AVCAM_PA_BASE,  # SITE11_VAR_DELTA2
]

# ILCE-7C FW 2.03 (a7c_203) event IDs
KEY_POWER_OFF = 0x15010012
KEY_S1_PRESS = 0x15010022
KEY_S1_REL = 0x15010021
KEY_S2_PRESS = 0x15010032
KEY_S2_REL = 0x15010031
KEY_ENTER_PRESS = 0x15010042
KEY_ENTER_REL = 0x15010041
KEY_UP_PRESS = 0x15010052
KEY_UP_REL = 0x15010051
KEY_DOWN_PRESS = 0x15010062
KEY_DOWN_REL = 0x15010061
KEY_RIGHT_PRESS = 0x15010072
KEY_RIGHT_REL = 0x15010071
KEY_LEFT_PRESS = 0x15010082
KEY_LEFT_REL = 0x15010081
KEY_PLAYBACK = 0x150100E2
KEY_MENU_EVENT = 0x150100F2
KEY_DIAL_CW = 0x1507003A
KEY_DIAL_CCW = 0x1507003B
KEY_WHEEL_CW = 0x1507004A
KEY_WHEEL_CCW = 0x1507004B

# struct es_state offsets
OFF_ACTIVE = 8
OFF_HYBRID_OWNS = 52
OFF_WORKER_RUN = 56
OFF_S1_HELD = 64
OFF_DIAL_PULSE_MS = 68
OFF_LAST_SWITCH_MS = 72
OFF_VAR_ENABLED = 92
OFF_VAR_ARMED = 96
OFF_VAR_DENOM_X1000 = 100
OFF_VAR_US_LO = 104
OFF_VAR_US_HI = 108
OFF_VAR_TV_Q8 = 112
OFF_VAR_CTRL_SHADOW = 116
OFF_IN_MOVIE_CACHED = 128
OFF_IN_ELEC_CACHED = 132
OFF_VAR_UPDATE_COUNT = 156


def find_avcam() -> pathlib.Path | None:
    cands = [
        REPO_ROOT / "artifacts" / "ilce7c-203" / "av-cam.bin",
        REPO_ROOT / "firmware" / _AVCAM_REL,
    ]
    env_fw = os.environ.get("BIONZX_FIRMWARE_DIR")
    if env_fw:
        cands.insert(0, pathlib.Path(env_fw) / _AVCAM_REL)
    for p in cands:
        if p.exists():
            return p
    return None


class _ModHostSim:
    """Unicorn harness simulating Linux syscalls + /dev/mem + MlBusApi + view/libObj + OSD."""

    MOD_BASE = 0x20000000
    STACK_TOP = 0x20200000
    SENTINEL = 0x20300000

    LIBTESTCMD_BASE = 0x21000000
    SHIM_STATE_VA = 0x21100000
    BUS_API_VA = 0x21200000
    BUS_STUB_BASE = 0x21300000

    VIEW_BASE = 0x22000000
    LIBOBJ_BASE = 0x23000000

    OSD_A_VA = 0x24000000
    OSD_B_VA = 0x24100000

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
            self.smnu_flags,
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
        self.render_cb_va: int = 0
        self.ppf_cb_va: int = 0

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

        # Mock OSD A/B buffers
        self.uc.mem_map(self.OSD_A_VA, 0xA0000)
        self.uc.mem_map(self.OSD_B_VA, 0xA0000)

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
        for stub_off in (0x00, 0x10, 0x20, 0x30, 0x40):
            self.uc.mem_write(self.BUS_STUB_BASE + stub_off, b"\x70\x47")

        bus_hdr = bytearray(0x60)
        struct.pack_into("<IIII", bus_hdr, 0x00, 0x31535542, 1, 0x3F, 0)
        struct.pack_into("<I", bus_hdr, 0x10, self.BUS_STUB_BASE + 0x01)  # ev_subscribe
        struct.pack_into("<I", bus_hdr, 0x1C, self.BUS_STUB_BASE + 0x31)  # render_subscribe
        struct.pack_into("<I", bus_hdr, 0x24, self.BUS_STUB_BASE + 0x41)  # ppf_subscribe
        struct.pack_into("<I", bus_hdr, 0x3C, self.BUS_STUB_BASE + 0x21)  # query_live_view
        struct.pack_into("<I", bus_hdr, 0x54, self.BUS_STUB_BASE + 0x11)  # cleanup_owner
        self.uc.mem_write(self.BUS_API_VA, bytes(bus_hdr))

        # Mock viewUnified2.so + libObj.so entry stubs
        self.uc.mem_map(self.VIEW_BASE, 0x1000)
        self.uc.mem_map(self.VIEW_BASE + 0x006D7000, 0x1000)
        self.uc.mem_write(self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF, b"\x70\x47")

        self.uc.mem_map(self.LIBOBJ_BASE, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x00109000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0010C000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0010F000, 0x1000)
        self.uc.mem_map(self.LIBOBJ_BASE + 0x0012E000, 0x1000)
        arm_bxlr = b"\x1e\xff\x2f\xe1"
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_CREATE_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_DETACH_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_USLEEP_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_DS_READ_OFF, b"\x70\x47")

        self.uc.hook_add(UC_HOOK_INTR, self._on_intr)
        self.uc.hook_add(
            UC_HOOK_CODE,
            self._on_bus_stub,
            begin=self.BUS_STUB_BASE,
            end=self.BUS_STUB_BASE + 0x50,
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
        stype: int | None = None,
        movrec: int | None = None,
        stlmov: int | None = None,
        hotshoe: int | None = None,
        extstrobe: int | None = None,
        cwb: int | None = None,
    ) -> None:
        if silent is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_SILENT, silent)
        if stype is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_STYPE, stype)
        if movrec is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_MOVREC, movrec)
        if stlmov is not None:
            struct.pack_into("<I", self.liro_page, LIRO_OFF_STLMOV, stlmov)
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
        self.uc.mem_write(self.bss_base + OFF_WORKER_RUN, struct.pack("<I", 0))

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
            self.render_cb_va = 0
            self.ppf_cb_va = 0
            uc.reg_write(UC_ARM_REG_R0, 1)
        elif address == self.BUS_STUB_BASE + 0x20:
            uc.reg_write(UC_ARM_REG_R0, self.live_view)
        elif address == self.BUS_STUB_BASE + 0x30:
            self.render_cb_va = uc.reg_read(UC_ARM_REG_R3)
            uc.reg_write(UC_ARM_REG_R0, 2)
        elif address == self.BUS_STUB_BASE + 0x40:
            self.ppf_cb_va = uc.reg_read(UC_ARM_REG_R2)
            uc.reg_write(UC_ARM_REG_R0, 3)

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
                    f"{self.OSD_A_VA:08x}-{self.OSD_A_VA+0x96000:08x} rw-s {OSD_A_PA:08x} 00:00 0 /dev/mem\n"
                    f"{self.OSD_B_VA:08x}-{self.OSD_B_VA+0x96000:08x} rw-s {OSD_B_PA:08x} 00:00 0 /dev/mem\n"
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

    def call(self, addr: int, args: tuple[int, ...] = (), max_steps: int = 500000) -> int:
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

    def call_cfg(
        self,
        cfg0: int,
        cfg1: int | None = None,
        cfg2: int | None = None,
        cfg3: int | None = None,
    ) -> int:
        self.uc.mem_write(self.bss_base + self.smnu_bss_off + 0, bytes([cfg0]))
        if cfg1 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 1, bytes([cfg1]))
        if cfg2 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 2, bytes([cfg2]))
        if cfg3 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 3, bytes([cfg3]))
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
        smnu_magic, smnu_cnt, smnu_bss_off, smnu_flags, _smnu_cfg_off = struct.unpack_from(
            "<IBBHI", self.mod_bytes, smnu_off
        )
        self.assertEqual(smnu_magic, 0x554E4D53)  # "SMNU"
        self.assertEqual(smnu_cnt, 4)
        self.assertEqual(smnu_bss_off, 4)
        self.assertEqual(smnu_flags, 0)

        row_opts = []
        for row in range(4):
            item_off = smnu_off + 12 + row * 136
            opt_cnt = self.mod_bytes[item_off]
            opts = [
                self.mod_bytes[item_off + 28 + k * 18 : item_off + 28 + (k + 1) * 18]
                .split(b"\x00", 1)[0]
                .decode("ascii")
                for k in range(opt_cnt)
            ]
            row_opts.append(opts)
        self.assertEqual(row_opts[0], ["1/8000 s", "1/16000 s", "1/25000 s", "Stock (1/4000)"])
        self.assertEqual(
            row_opts[1],
            ["Off", "On (Live Tune)", "1/48.0 (24p)", "1/47.95 (23.98)", "1/100.0 (50Hz)", "1/120.0 (60Hz)"],
        )
        self.assertEqual(row_opts[2], ["0.1 Fine", "0.5 Medium", "Exact 1H"])
        self.assertEqual(row_opts[3], ["Menu+Hold DN", "Menu Only", "HUD Off"])

        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.ev_cb_va, 0)
        self.assertNotEqual(sim.render_cb_va, 0)
        self.assertNotEqual(sim.ppf_cb_va, 0)
        self.assertEqual(
            struct.unpack_from("<4I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_CTRL),
            (0, 2, ESS2_MAGIC, 0x1D00),
        )
        for off in HOOK_SITES_PA_OFF:
            self.assertNotEqual(sim.avcam_mem[off : off + 4], self.avcam_orig[off : off + 4])

        # Live ceiling picks: 0=1/8000, 1=1/16000, 2=1/25000, 3=Stock 1/4000
        for cfg0, exp_tv in [(1, 0x1E00), (2, 0x1EAA), (3, 0x1C00), (0, 0x1D00)]:
            self.assertEqual(sim.call_cfg(cfg0, 0), 0)
            self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_TV_MAX)[0], exp_tv)

        # Clean OFF restores every single byte of av-cam.bin verbatim
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)

        # H01 KEY_POWER_OFF always passes and does NOT tear down mid-session
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.trigger_power_off(), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_MAGIC)[0], ESS2_MAGIC)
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

        # Fail-closed guard 3: mutated opcode at EVERY ONE of the 11 hook sites
        for idx, off in enumerate(HOOK_SITES_PA_OFF):
            bad_site = bytearray(self.avcam_orig)
            bad_site[off] ^= 0xFF
            sim_site = _ModHostSim(self.mod_bytes, bytes(bad_site))
            self.assertEqual(sim_site.call_on(), -1, f"site {idx} guard failed")
            self.assertEqual(bytes(sim_site.avcam_mem), bytes(bad_site))

    def _run_ceiling_sites(self, patched_avcam: bytes, tv_expected: int) -> None:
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
            self.assertEqual(struct.unpack("<H", uc.mem_read(sp + 0x134, 2))[0], exp)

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
            self.assertEqual(struct.unpack("<H", uc.mem_read(r4_obj + 0x7E, 2))[0], exp)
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
            self.assertEqual(struct.unpack("<H", uc.mem_read(r4_bae + 0x2E6, 2))[0], exp)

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
            self.assertEqual(struct.unpack("<H", uc.mem_read(sp + 0x12C, 2))[0], exp)
            self.assertEqual(struct.unpack("<H", uc.mem_read(r5_ea0 + 0x2E6, 2))[0], exp)

        self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_30079, 2))[0], 0x1C00)
        self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_30085, 2))[0], 0x1C00)
        self.assertEqual(struct.unpack("<H", uc.mem_read(VA_BK4_3012B, 2))[0], 0x1C00)

    def test_part_b_real_avcam_ceiling_sites(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self._run_ceiling_sites(bytes(sim.avcam_mem), 0x1D00)

        self.assertEqual(sim.call_cfg(1, 0), 0)
        self._run_ceiling_sites(bytes(sim.avcam_mem), 0x1E00)

        self.assertEqual(sim.call_cfg(2, 0), 0)
        self._run_ceiling_sites(bytes(sim.avcam_mem), 0x1EAA)

        self.assertEqual(sim.call_cfg(3, 0), 0)
        self._run_ceiling_sites(bytes(sim.avcam_mem), 0x1C00)

        self.assertEqual(sim.call_off(), 0)
        self._run_ceiling_sites(bytes(sim.avcam_mem), 0x1C00)

    def _new_avcam_uc(self, avcam_bytes: bytes):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        av_sz = (len(avcam_bytes) + 0xFFF) & ~0xFFF
        uc.mem_map(AVCAM_VA_BASE, av_sz)
        uc.mem_write(AVCAM_VA_BASE, avcam_bytes)
        av_end = AVCAM_VA_BASE + av_sz
        uc.mem_map(av_end, 0x64800000 - av_end)
        stack_base = 0x65000000
        uc.mem_map(stack_base, 0x10000)
        sentinel = 0x66000000
        uc.mem_map(sentinel, 0x1000)
        return uc, stack_base, sentinel

    def _set_av_liro(self, uc: Uc, *, stlmov=0, movrec=0, silent=0, stype=0, cwb=0) -> None:
        uc.mem_write(VA_STLMOV, struct.pack("<I", stlmov))
        uc.mem_write(VA_MOVREC, struct.pack("<I", movrec))
        uc.mem_write(VA_SILENT, struct.pack("<I", silent))
        uc.mem_write(VA_STYPE, struct.pack("<I", stype))
        uc.mem_write(VA_CWB, struct.pack("<I", cwb))

    def _set_var_slot(self, uc: Uc, bank: int, us_q8: int, tv_q8: int) -> None:
        off = CAVE_VA + (CAVE_OFF_SLOT0 if bank == 1 else CAVE_OFF_SLOT1)
        uc.mem_write(off, struct.pack("<4I", us_q8 & 0xFFFFFFFF, (us_q8 >> 32) & 0xFFFFFFFF, tv_q8, 0))
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_CTRL, struct.pack("<I", bank))

    def _call_tv_to_lines(self, uc: Uc, sp: int, sentinel: int, tv_q8: int, one_h_q8: int) -> int:
        uc.reg_write(UC_ARM_REG_R0, tv_q8)
        uc.reg_write(UC_ARM_REG_R1, one_h_q8)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63B9F944 | 1, sentinel, count=20000)
        return uc.reg_read(UC_ARM_REG_R0)

    def _call_fast_recompute(
        self, uc: Uc, sp: int, sentinel: int, obj: int, one_h_q8: int, tv_q8: int, init_lines: int,
        shr_min_b: int = 4, cur_us: int | None = None,
    ) -> int:
        # obj layout: [obj+0]=cur_us, [obj+8]=offset_sub, [obj+0x10]=SHR_min_h, [obj+0x18]=SHR_min_b
        if cur_us is None:
            cur_us = one_h_q8 * shr_min_b
        uc.mem_write(obj, b"\x00" * 0x40)
        uc.mem_write(obj + 0x00, struct.pack("<I", cur_us))
        uc.mem_write(obj + 0x10, struct.pack("<H", 0))
        uc.mem_write(obj + 0x18, struct.pack("<H", shr_min_b))
        lines_ptr = obj + 0x30
        off_ptr = obj + 0x34
        uc.mem_write(lines_ptr, struct.pack("<I", init_lines))
        uc.mem_write(off_ptr, struct.pack("<I", 0))
        uc.mem_write(sp, struct.pack("<I", off_ptr))
        uc.reg_write(UC_ARM_REG_R0, obj)
        uc.reg_write(UC_ARM_REG_R1, one_h_q8)
        uc.reg_write(UC_ARM_REG_R2, tv_q8)
        uc.reg_write(UC_ARM_REG_R3, lines_ptr)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63B9F988 | 1, sentinel, count=20000)
        return struct.unpack("<I", uc.mem_read(lines_ptr, 4))[0]

    def test_part_c_real_avcam_variable_shutter_execution(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        patched = bytes(sim.avcam_mem)
        uc, stack_base, sentinel = self._new_avcam_uc(patched)
        sp = stack_base + 0x8000
        obj = stack_base + 0x2000

        one_h = 4530  # IMX410 17.695 us/line in 1/256 us units
        stock_1_100 = 0x16A5  # ~1/100 s in Q8.8
        stock_1_50 = 0x15A5   # ~1/50 s in Q8.8

        # Precompute stock 1/100 s baseline with var_ctrl = 0
        self._set_av_liro(uc, silent=1)
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_CTRL, struct.pack("<I", 0))
        base_lines_1_100 = self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h)
        base_lines_1_50 = self._call_tv_to_lines(uc, sp, sentinel, stock_1_50, one_h)

        # 1) Silent Still at 1/100.3 s -> exact round(256e6 / 100.3 / 4530) = 563 lines
        us_100_3 = round(256_000_000 / 100.3)
        tv_100_3 = 0x16A6
        self._set_var_slot(uc, 1, us_100_3, tv_100_3)
        self._set_av_liro(uc, silent=1)
        got_lines = self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h)
        self.assertEqual(got_lines, (us_100_3 + (one_h >> 1)) // one_h)
        self.assertEqual(got_lines, 563)
        # Fast-Tv recompute (> 1/60s) keeps exact 1/100.3 s lines (does NOT clobber!)
        got_fast = self._call_fast_recompute(uc, sp, sentinel, obj, one_h, tv_100_3, got_lines)
        self.assertEqual(got_fast, 563)
        # Verify Sony's own sensor-offset correction (cur_us=0 vs SHR_min=4*1H) is preserved (+4 lines)
        got_fast_off = self._call_fast_recompute(uc, sp, sentinel, obj, one_h, tv_100_3, got_lines, cur_us=0)
        self.assertEqual(got_fast_off, 567)

        # 2) Movie EE (stlmov=1, silent=0) & S&Q (stlmov=3, silent=0) at 1/48.0 s (slow) & 1/240.5 s (fast)
        us_48_0 = round(256_000_000 / 48.0)
        tv_48_0 = 0x1595  # <= 0x15e7 (slow)
        self._set_var_slot(uc, 2, us_48_0, tv_48_0)
        for stlmov in (1, 3):
            self._set_av_liro(uc, stlmov=stlmov, silent=0)
            got = self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h)
            self.assertEqual(got, (us_48_0 + (one_h >> 1)) // one_h)
            # Cross-1/60s boundary: dial 1/100 s -> Var 1/48.0 s; fast recompute with tv_48_0 does NOT clobber
            kept = self._call_fast_recompute(uc, sp, sentinel, obj, one_h, tv_48_0, got)
            self.assertEqual(kept, got)

        us_240_5 = round(256_000_000 / 240.5)
        tv_240_5 = 0x17E8  # > 0x15e7 (fast)
        self._set_var_slot(uc, 1, us_240_5, tv_240_5)
        self._set_av_liro(uc, stlmov=1, silent=0)
        got_240 = self._call_fast_recompute(uc, sp, sentinel, obj, one_h, tv_240_5, 0)
        self.assertEqual(got_240, (us_240_5 + (one_h >> 1)) // one_h)

        # 3) Direct Movie REC from Still dial (stlmov=0, movrec=1, silent=0)
        self._set_av_liro(uc, stlmov=0, movrec=1, silent=0)
        got_rec = self._call_tv_to_lines(uc, sp, sentinel, stock_1_50, one_h)
        self.assertEqual(got_rec, (us_240_5 + (one_h >> 1)) // one_h)

        # 4) Site 6: pre_Tv_helper wrapper at 0x63ba0448 injects var_tv_q8 into [r4 + 0x38]
        r4_pri = stack_base + 0x3000
        uc.mem_write(r4_pri, b"\x00" * 0x100)
        uc.mem_write(r4_pri + 0x38, struct.pack("<H", stock_1_50))
        uc.mem_write(sp, struct.pack("<I", r4_pri + 0x94))
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_R1, 0)
        uc.reg_write(UC_ARM_REG_R2, r4_pri)
        uc.reg_write(UC_ARM_REG_R3, r4_pri + 0x38)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63BA0448 | 1, 0x63BA044C, count=1000)
        self.assertEqual(struct.unpack("<H", uc.mem_read(r4_pri + 0x38, 2))[0], tv_240_5)

        # 5) Site 9: secondary strh.w r0, [sp, #0x44] at 0x63b9fab8 injects var_tv_q8
        uc.reg_write(UC_ARM_REG_R0, stock_1_50)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.emu_start(0x63B9FAB8 | 1, 0x63B9FABC, count=1000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), tv_240_5)
        self.assertEqual(struct.unpack("<H", uc.mem_read(sp + 0x44, 2))[0], tv_240_5)

        # 6) DGain guards (Sites 10 & 11): return 0 when Variable Shutter active
        uc.mem_write(obj, b"\x00" * 0x300)
        uc.mem_write(obj + 0x246, struct.pack("<H", 0x1800))
        uc.reg_write(UC_ARM_REG_R0, obj)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63E26BBC | 1, sentinel, count=1000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)

        uc.reg_write(UC_ARM_REG_R0, 0x1800)
        uc.reg_write(UC_ARM_REG_R1, 100)
        uc.reg_write(UC_ARM_REG_R2, 10)
        uc.reg_write(UC_ARM_REG_R3, 0)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63E26C68 | 1, sentinel, count=1000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)

        # 7) SAFETY NEGATIVE CONTROLS — must stay 100% stock!
        # (a) Still Mechanical / EFCS (stlmov=0, movrec=0, silent=0, stype=0 or 1)
        for stype in (0, 1):
            self._set_av_liro(uc, stlmov=0, movrec=0, silent=0, stype=stype)
            self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)
            self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_50, one_h), base_lines_1_50)
        # (b) Custom WB active (CWB=1) in Silent Still & Movie
        self._set_av_liro(uc, stlmov=1, silent=1, cwb=1)
        self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)
        # (c) var_ctrl = 0
        self._set_av_liro(uc, stlmov=1, silent=1, cwb=0)
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_CTRL, struct.pack("<I", 0))
        self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)

    def test_part_d_live_tune_hud_pingpong_and_movie_hybrid_guard(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, 100, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, hotshoe=0, extstrobe=0, cwb=0)
        self.assertEqual(sim.call_on(), 0)

        # Select Var. Shutter = On (Live Tune) -> cfg[1] = 1
        self.assertEqual(sim.call_cfg(0, 1, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ENABLED), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_CTRL)[0], 1)

        # HUD pill pixels should be drawn in OSD_A (at x=212, y=92)
        px = struct.unpack("<H", sim.uc.mem_read(sim.OSD_A_VA + (92 * 640 + 212) * 2, 2))[0]
        self.assertNotEqual(px, 0)

        # Fine step RIGHT (+0.1) -> 100.1, ping-pong flips bank 1 -> 2
        ctrl_before = struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_CTRL)[0]
        ret = sim.send_bus_event(KEY_RIGHT_PRESS)
        self.assertEqual(ret, 1)  # MLV2_EVT_SWALLOW
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100100)
        ctrl_after = struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_CTRL)[0]
        self.assertNotEqual(ctrl_before, ctrl_after)

        # UP -> harmonic x2 (200.2)
        self.assertEqual(sim.send_bus_event(KEY_UP_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 200200)

        # DOWN -> harmonic /2 (100.1)
        self.assertEqual(sim.send_bus_event(KEY_DOWN_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100100)

        # Exact 1H step (cfg[2]=2)
        self.assertEqual(sim.call_cfg(0, 1, 2, 0), 0)
        d_before = sim.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertEqual(sim.send_bus_event(KEY_RIGHT_PRESS), 1)
        self.assertGreater(sim.read_state_u32(OFF_VAR_DENOM_X1000), d_before)

        # ENTER locks and swallows ENTER_REL
        self.assertEqual(sim.send_bus_event(KEY_ENTER_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 0)
        self.assertEqual(sim.send_bus_event(KEY_ENTER_REL), 1)
        # Keys pass through while locked
        self.assertEqual(sim.send_bus_event(KEY_RIGHT_PRESS), 0)

        # Long-press DOWN (>= 600 ms) re-arms Live Tune
        sim.mono_ms = 5000
        self.assertEqual(sim.send_bus_event(KEY_DOWN_PRESS), 0)
        sim.mono_ms = 5700
        self.assertEqual(sim.send_bus_event(KEY_DOWN_REL), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 1)

        # Cinema preset 1/47.95 (23.98) -> cfg[1] = 3
        self.assertEqual(sim.call_cfg(0, 3, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 47952)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 0)

        # S1/S2 tracking
        self.assertEqual(sim.send_bus_event(KEY_S1_PRESS), 0)
        self.assertEqual(sim.read_state_u32(OFF_S1_HELD), 1)
        self.assertEqual(sim.send_bus_event(KEY_S2_PRESS), 0)
        self.assertEqual(sim.read_state_u32(OFF_S1_HELD), 3)
        self.assertEqual(sim.send_bus_event(KEY_S2_REL), 0)
        self.assertEqual(sim.read_state_u32(OFF_S1_HELD), 1)
        self.assertEqual(sim.send_bus_event(KEY_S1_REL), 0)
        self.assertEqual(sim.read_state_u32(OFF_S1_HELD), 0)

        # Movie-aware Hybrid M+E guard: never calls SetSilentUI in Movie mode!
        sim.silent_ui_calls.clear()
        sim.set_liro(stlmov=1, silent=0)
        sim.set_shutter(1, 4000, valid=1)
        sim.set_mm(3)
        ticks = [0]

        def drive_movie(h: _ModHostSim) -> None:
            ticks[0] += 1
            if ticks[0] >= 6:
                h.stop_worker()

        sim.run_worker(drive_movie)
        self.assertEqual(sim.silent_ui_calls, [])
        self.assertEqual(sim.read_state_u32(OFF_IN_MOVIE_CACHED), 1)

        # Clean OFF restores everything
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)


if __name__ == "__main__":
    unittest.main()
