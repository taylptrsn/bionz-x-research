"""Offline Unicorn verification for EShutterSpeed.mod v3 (ILCE-7C FW 2.03)."""
from __future__ import annotations

import math
import os
import pathlib
import random
import struct
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_READ, UC_MODE_THUMB, Uc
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
from src.a6400.testing.align_guard import install_arm_align8_trap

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

AE_RING_PTRS_PAGE = 0x0447A000
AE_RING_PTRS_OFF = 0xAA4
AE_RING_IDX_PAGE = 0x0447C000
AE_RING_IDX_OFF = 0xB38
AE_RING_LO_PAGE = 0x04494000
AE_RING_HI_PAGE = 0x04495000
AE_SLOT0_VA = 0x64494E04
AE_SLOT1_VA = 0x64495668
AE_SLOT0_OFF = 0x0E04
AE_SLOT1_OFF = 0x1668
AE_ROW_STRIDE = 0x84
AE_CELL_STRIDE = 12
AE_ROWS = 9
AE_COLS = 11

OSD_A_PA = 0x22AB2000
OSD_B_PA = 0x22B48000
OSD_SIZE = 640 * 480 * 2

VIEW_SET_SILENT_UI_OFF = 0x006D75CA
LIBOBJ_DS_READ_OFF = 0x0012E610
LIBOBJ_BKUP_READ_OFF = 0x00168140
BKID_MOVIE_FPS_1459 = 0x01071459
LIBOBJ_PTHREAD_CREATE_OFF = 0x0010C600
LIBOBJ_PTHREAD_DETACH_OFF = 0x00109FEC
LIBOBJ_USLEEP_OFF = 0x0010FB50

CAVE_PA_OFF = 0x600
CAVE_VA = AVCAM_VA_BASE + CAVE_PA_OFF
CAVE_SIZE = 0x280
CAVE_OFF_VAR_US_Q8 = 0x26C
CAVE_OFF_VAR_TV_Q8 = 0x270
CAVE_OFF_VERSION = 0x274
CAVE_OFF_MAGIC = 0x278
CAVE_OFF_TV_MAX = 0x27C
ESS2_MAGIC = 0x32535345
CAVE_VERSION = 4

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
    0x03BD5B14 - AVCAM_PA_BASE,  # SITE12_EE_SOLVE
    0x03E2C824 - AVCAM_PA_BASE,  # SITE13_EE_DELTA
    0x03BD6FA4 - AVCAM_PA_BASE,  # SITE14_EE_TV32_6FA4
    0x03BD78D4 - AVCAM_PA_BASE,  # SITE15_EE_TV32_78D4
    0x03BE4828 - AVCAM_PA_BASE,  # SITE16_EE_TV32_4828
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
KEY_PLAYBACK = 0x150100D2
KEY_MENU_EVENT = 0x150100F2
KEY_DIAL_CW = 0x1507003A
KEY_DIAL_CCW = 0x1507003B
KEY_WHEEL_CW = 0x1507004A
KEY_WHEEL_CCW = 0x1507004B

# struct es_state offsets
OFF_ACTIVE = 12
OFF_SKIP_FIRST_MENU = 52
OFF_HYBRID_OWNS = 56
OFF_WORKER_RUN = 60
OFF_S1_HELD = 68
OFF_DIAL_PULSE_MS = 72
OFF_LAST_SWITCH_MS = 76
OFF_VAR_ENABLED = 96
OFF_VAR_ARMED = 100
OFF_VAR_DENOM_X1000 = 104
OFF_VAR_US_LO = 108
OFF_VAR_BASE_US_Q8 = 112
OFF_VAR_TV_Q8 = 116
OFF_HYB_FAIL_COUNT = 120
OFF_DOWN_PRESS_MS = 124
OFF_SWALLOW_ENTER_REL = 128
OFF_IN_MOVIE_CACHED = 132
OFF_IN_ELEC_CACHED = 136
OFF_VAR_UPDATE_COUNT = 160
OFF_VAR_BASE = 172
OFF_LAST_DIAL_DEN = 176
OFF_SCAN_REQ = 180
OFF_SCAN_RUNNING = 184
OFF_SCAN_BEST_DENOM = 188
OFF_SCAN_BEST_SCORE = 192
OFF_SCAN_START_SCORE = 196
OFF_SCAN_COUNT = 200
OFF_DIAL_SYNC_COUNT = 204
OFF_UP_PRESS_MS = 208
OFF_LAST_CFG6 = 212
OFF_SCAN_SLOW_UNTIL_MS = 216
OFF_SCAN_PROGRESS = 220
OFF_SCAN_RESULT_UNTIL_MS = 224
OFF_SCAN_RESULT_KIND = 228
OFF_FPS_US_Q8_180 = 236
OFF_AV_F100 = 240
OFF_BOKEH_ACTIVE = 244
OFF_FPS_RAW_CODE = 248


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
        self.ae_ptrs_page = bytearray(0x1000)
        self.ae_idx_page = bytearray(0x1000)
        self.ae_buf = bytearray(0x2000)
        struct.pack_into("<II", self.ae_ptrs_page, AE_RING_PTRS_OFF, AE_SLOT0_VA, AE_SLOT1_VA)
        struct.pack_into("<I", self.ae_idx_page, AE_RING_IDX_OFF, 0)
        self.ae_active_idx = 0
        self.ae_frame_idx = 0
        self.ae_synth_mode: str | None = None
        self.ae_t_lv_us: int = 16667
        self._ae_next_flip_us: int = 0
        self.ae_pwm_hz: float = 120.3
        self.ae_duty: float = 0.5
        self.ae_cycles: float = 2.0
        self.ae_drift: float = 0.17
        self.ae_scene: str = "horizon"
        self.ae_noise_sd: float = 0.008  # relative luma noise (~0.8%, matching silicon 0.83%)
        self.ae_mod_depth: float = 1.0
        self.ae_rng: random.Random = random.Random(42)
        self.ae_jolt_at_denom: float | None = None
        self.ae_jolt_done: bool = False
        self.ae_bump2_at_denom: float | None = None
        self.ae_bump2_done: bool = False
        self._ae_bump2_hits: int = 0
        self.ae_waveform: str = "pulse"
        self.ae_pipe_lag: int = 0
        self.ae_freeze_idx: bool = False
        self.ae_repeat_raw: bool = False
        self.ae_tear_remaining: int = 0
        self.ae_tear_events: int = 0
        self._ae_tear_flip: bool = False
        self._ae_tear_hook = None
        self.ae_denom_hist: list[float] = []
        self.scan_dump: bytearray = bytearray()
        self.logs: list[str] = []
        self.silent_ui_calls: list[int] = []
        self.block_silent_ui: bool = False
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
        self.ds_av = bytearray(32)
        self.bkup_fps = 0
        self.bkup_fps_ok = False
        self.bkup_calls: list[int] = []
        self.capture_owner = 0
        self.set_shutter(1, 2000, valid=1)
        self.set_mm(0)

        self.mono_us: int = 1_000_000
        self.worker_fn: int = 0
        self.worker_arg: int = 0
        self.worker_detached: bool = False
        self.on_worker_sleep = None

        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        if os.environ.get("ES_ALIGN8_GUARD", "1") != "0":
            install_arm_align8_trap(self.uc, align=8)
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
        for stub_off in (0x00, 0x10, 0x20, 0x30, 0x40, 0x50):
            self.uc.mem_write(self.BUS_STUB_BASE + stub_off, b"\x70\x47")

        bus_hdr = bytearray(0x98)
        struct.pack_into("<IIII", bus_hdr, 0x00, 0x31535542, 3, 0x3F, 0)
        struct.pack_into("<I", bus_hdr, 0x10, self.BUS_STUB_BASE + 0x01)  # ev_subscribe
        struct.pack_into("<I", bus_hdr, 0x1C, self.BUS_STUB_BASE + 0x31)  # render_subscribe
        struct.pack_into("<I", bus_hdr, 0x24, self.BUS_STUB_BASE + 0x41)  # ppf_subscribe
        struct.pack_into("<I", bus_hdr, 0x3C, self.BUS_STUB_BASE + 0x21)  # query_live_view
        struct.pack_into("<I", bus_hdr, 0x54, self.BUS_STUB_BASE + 0x11)  # cleanup_owner
        struct.pack_into("<I", bus_hdr, 0x84, self.BUS_STUB_BASE + 0x51)  # capture_get_owner (v3)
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
        self.uc.mem_map(self.LIBOBJ_BASE + 0x00168000, 0x1000)
        arm_bxlr = b"\x1e\xff\x2f\xe1"
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_CREATE_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_PTHREAD_DETACH_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_USLEEP_OFF, arm_bxlr)
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_DS_READ_OFF, b"\x70\x47")
        self.uc.mem_write(self.LIBOBJ_BASE + LIBOBJ_BKUP_READ_OFF, b"\x70\x47")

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
            end=self.LIBOBJ_BASE + 0x00169000,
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

    def set_av(self, f100: int, valid: int = 1) -> None:
        self.ds_av = bytearray(32)
        struct.pack_into("<H", self.ds_av, 0, f100 & 0xFFFF)
        struct.pack_into("<H", self.ds_av, 10, valid & 0xFFFF)

    def set_180_fps(self, code: int | None) -> None:
        if code is None:
            self.bkup_fps_ok = False
            self.bkup_fps = 0
        else:
            self.bkup_fps_ok = True
            self.bkup_fps = code & 0xFF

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
        elif address == self.BUS_STUB_BASE + 0x50:
            uc.reg_write(UC_ARM_REG_R0, self.capture_owner)

    @property
    def mono_ms(self) -> int:
        return self.mono_us // 1000

    @mono_ms.setter
    def mono_ms(self, val: int) -> None:
        self.mono_us = int(val) * 1000

    def _on_view_stub(self, uc: Uc, address: int, size: int, user_data: object) -> None:
        if address == self.VIEW_BASE + VIEW_SET_SILENT_UI_OFF:
            val = uc.reg_read(UC_ARM_REG_R1)
            self.silent_ui_calls.append(val)
            if not self.block_silent_ui:
                self.set_liro(silent=(1 if val == 2 else 0))
            uc.reg_write(UC_ARM_REG_R0, 0)

    def current_cave_denom(self) -> float:
        us_q8 = struct.unpack_from("<I", self.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8)[0]
        if us_q8 == 0:
            return 100.0
        return 256_000_000.0 / float(us_q8)

    def _sync_ae_mmaps(self) -> None:
        for va, pa_page in self.mmap_pages.items():
            if pa_page == AE_RING_IDX_PAGE:
                self.uc.mem_write(va, bytes(self.ae_idx_page))
            elif pa_page == AE_RING_LO_PAGE:
                self.uc.mem_write(va, bytes(self.ae_buf[:0x1000]))
            elif pa_page == AE_RING_HI_PAGE:
                self.uc.mem_write(va, bytes(self.ae_buf[0x1000:0x2000]))
            elif pa_page == AE_RING_PTRS_PAGE:
                self.uc.mem_write(va, bytes(self.ae_ptrs_page))

    def _on_ae_idx_read(
        self, uc: Uc, access: int, address: int, size: int, value: int, user_data: object
    ) -> None:
        if self.mmap_pages.get(address & ~0xFFF) != AE_RING_IDX_PAGE:
            return
        if (address & 0xFFF) != AE_RING_IDX_OFF:
            return
        if self.ae_tear_remaining <= 0:
            self._ae_tear_flip = False
            return
        # Flip on every second read (post-loop verification read inside es_sample_ae_rows)
        if self._ae_tear_flip:
            cur = struct.unpack_from("<I", uc.mem_read(address, 4), 0)[0]
            nxt = cur ^ 1
            uc.mem_write(address, struct.pack("<I", nxt))
            struct.pack_into("<I", self.ae_idx_page, AE_RING_IDX_OFF, nxt)
            self.ae_tear_remaining -= 1
            self.ae_tear_events += 1
        self._ae_tear_flip = not self._ae_tear_flip

    def enable_ae_tear(self, max_tears: int) -> None:
        self.ae_tear_remaining = max_tears
        self.ae_tear_events = 0
        self._ae_tear_flip = False
        if self._ae_tear_hook is None:
            self._ae_tear_hook = self.uc.hook_add(
                UC_HOOK_MEM_READ,
                self._on_ae_idx_read,
                begin=self.MMAP_ARENA,
                end=self.MMAP_ARENA + 0x40000,
            )

    def _render_ae_synth_frame(self) -> None:
        if not self.ae_synth_mode:
            return
        if not self.ae_freeze_idx:
            self.ae_active_idx ^= 1
        if self.ae_repeat_raw:
            self.ae_frame_idx += 1
            struct.pack_into("<I", self.ae_idx_page, AE_RING_IDX_OFF, self.ae_active_idx)
            self._sync_ae_mmaps()
            return
        self.ae_frame_idx += 1
        raw_denom = self.current_cave_denom()
        if self.ae_pipe_lag > 0:
            self.ae_denom_hist.append(raw_denom)
            lag_idx = max(0, len(self.ae_denom_hist) - 1 - self.ae_pipe_lag)
            denom = self.ae_denom_hist[lag_idx]
        else:
            denom = raw_denom

        f_pwm = self.ae_pwm_hz
        duty = self.ae_duty
        cycles = self.ae_cycles
        drift = self.ae_drift
        noise_rel = self.ae_noise_sd
        scene_kind = self.ae_scene
        T = 1.0 / denom
        T_ro = cycles / max(f_pwm, 1.0)
        phase = self.ae_frame_idx * drift
        jolt_rows = 0
        if (
            self.ae_jolt_at_denom is not None
            and not self.ae_jolt_done
            and abs(denom - self.ae_jolt_at_denom) / max(self.ae_jolt_at_denom, 1.0) < 0.04
        ):
            jolt_rows = 1
            self.ae_jolt_done = True
        if (
            self.ae_bump2_at_denom is not None
            and not self.ae_bump2_done
            and abs(denom - self.ae_bump2_at_denom) / max(self.ae_bump2_at_denom, 1.0) < 0.02
        ):
            self._ae_bump2_hits += 1
            if self._ae_bump2_hits == 5:
                jolt_rows = 2
            if self._ae_bump2_hits >= 7:
                self.ae_bump2_done = True
        elif self.ae_bump2_at_denom is not None and not self.ae_bump2_done:
            self._ae_bump2_hits = 0

        # Linear exposure scale matching physical ILCE-7C AE OPD w2 sums (~3000..8000 per cell)
        base_scale = 800_000.0 * T
        slot_off = AE_SLOT0_OFF if self.ae_active_idx == 0 else AE_SLOT1_OFF
        sub_n = 8
        for r in range(AE_ROWS):
            sr = max(0, min(AE_ROWS - 1, r + jolt_rows))
            if scene_kind == "flat":
                sv = 1.0
            elif scene_kind == "blinds":
                sv = 1.0 + 0.35 * math.sin(2.0 * math.pi * sr * 2.5 / AE_ROWS)
            else:  # "horizon": linear gradient + sharp step edge
                sv = 0.85 + 0.30 * (sr / (AE_ROWS - 1.0) - 0.5) + (0.25 if sr > 4 else -0.25)

            if f_pwm <= 0.0:
                p_eff = 1.0
            else:
                # Physically faithful box average over the row's 1/9th vertical readout band
                p_acc = 0.0
                for sub in range(sub_n):
                    frac = (r + (sub + 0.5) / sub_n) / float(AE_ROWS)
                    t0 = frac * T_ro + phase / f_pwm
                    if self.ae_waveform == "sine":
                        x = f_pwm * T
                        sinc = math.sin(math.pi * x) / (math.pi * x) if x > 1e-9 else 1.0
                        p_sub = 1.0 + self.ae_mod_depth * sinc * math.cos(2.0 * math.pi * f_pwm * (t0 + 0.5 * T))
                    else:
                        x0p = t0 * f_pwm
                        x1p = (t0 + T) * f_pwm
                        k0 = math.floor(x0p)
                        k1 = math.floor(x1p)
                        f0 = k0 * duty + min(x0p - k0, duty)
                        f1 = k1 * duty + min(x1p - k1, duty)
                        p = (f1 - f0) / ((x1p - x0p) * duty)
                        p_sub = (1.0 - self.ae_mod_depth) + self.ae_mod_depth * p
                    p_acc += p_sub
                p_eff = p_acc / sub_n

            mean_cell = base_scale * sv * p_eff
            row_off = slot_off + r * AE_ROW_STRIDE
            for c in range(AE_COLS):
                val = int(round(mean_cell * (1.0 + self.ae_rng.gauss(0.0, noise_rel))))
                if val < 10:
                    val = 10
                elif val > 0x00FFFFFF:
                    val = 0x00FFFFFF
                cell_off = row_off + c * AE_CELL_STRIDE
                struct.pack_into("<III", self.ae_buf, cell_off, val, val, val)

        struct.pack_into("<I", self.ae_idx_page, AE_RING_IDX_OFF, self.ae_active_idx)
        self._sync_ae_mmaps()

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
            self.mono_us += us
            if self.ae_synth_mode:
                if self._ae_next_flip_us == 0:
                    self._ae_next_flip_us = self.mono_us
                while self.mono_us >= self._ae_next_flip_us:
                    self._ae_next_flip_us += self.ae_t_lv_us
                    self._render_ae_synth_frame()
            if self.on_worker_sleep is not None:
                self.on_worker_sleep(self)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif off == LIBOBJ_DS_READ_OFF:
            did = uc.reg_read(UC_ARM_REG_R0)
            buf = uc.reg_read(UC_ARM_REG_R1)
            if did == 0:
                uc.mem_write(buf, bytes(self.ds_av))
            elif did == 1:
                uc.mem_write(buf, bytes(self.ds_shutter))
            elif did == 2:
                uc.mem_write(buf, bytes(self.ds_mm))
        elif off == LIBOBJ_BKUP_READ_OFF:
            bkid = uc.reg_read(UC_ARM_REG_R0)
            buf = uc.reg_read(UC_ARM_REG_R1)
            self.bkup_calls.append(bkid)
            if bkid == BKID_MOVIE_FPS_1459 and self.bkup_fps_ok:
                uc.mem_write(buf, bytes([self.bkup_fps & 0xFF]))
                uc.reg_write(UC_ARM_REG_R0, 1)
            else:
                uc.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)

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
            elif path == "/tmp_bt/mods/eshutter_scan.bin":
                self.scan_dump = bytearray()
                self.fds[fd] = {"kind": "scan_dump", "path": path}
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
            raw = bytes(uc.mem_read(r1, r2))
            if info and info["kind"] == "scan_dump":
                self.scan_dump.extend(raw)
            elif info and info["kind"] == "log":
                self.logs.append(raw.decode("ascii", errors="replace").strip())
            uc.reg_write(UC_ARM_REG_R0, r2)
        elif nr == 19:  # lseek
            info = self.fds.get(r0)
            if info and info.get("kind") == "log":
                info["size"] = info.get("size", 0)
                uc.reg_write(UC_ARM_REG_R0, info["size"])
            else:
                uc.reg_write(UC_ARM_REG_R0, 0)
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
            elif pa_page == AE_RING_PTRS_PAGE:
                self.uc.mem_write(va, bytes(self.ae_ptrs_page))
            elif pa_page == AE_RING_IDX_PAGE:
                self.uc.mem_write(va, bytes(self.ae_idx_page))
            elif pa_page == AE_RING_LO_PAGE:
                self.uc.mem_write(va, bytes(self.ae_buf[:0x1000]))
            elif pa_page == AE_RING_HI_PAGE:
                self.uc.mem_write(va, bytes(self.ae_buf[0x1000:0x2000]))
            elif 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                self.uc.mem_write(va, bytes(self.avcam_mem[off : off + 0x1000]))
            self.mmap_pages[va] = pa_page
            uc.reg_write(UC_ARM_REG_R0, va)
        elif nr == 91:  # munmap
            pa_page = self.mmap_pages.pop(r0, None)
            ro_pages = (
                LIROSEQ_PA_PAGE,
                AE_RING_PTRS_PAGE,
                AE_RING_IDX_PAGE,
                AE_RING_LO_PAGE,
                AE_RING_HI_PAGE,
            )
            if pa_page is not None and pa_page not in ro_pages:
                off = pa_page - AVCAM_PA_BASE
                if 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                    self.avcam_mem[off : off + 0x1000] = self.uc.mem_read(r0, 0x1000)
            self.uc.mem_unmap(r0, 0x1000)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 162:  # nanosleep
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 263:  # clock_gettime
            uc.mem_write(r1, struct.pack("<2I", self.mono_us // 1_000_000, (self.mono_us % 1_000_000) * 1000))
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
        cfg4: int | None = None,
        cfg5: int | None = None,
        cfg6: int | None = None,
        cfg7: int | None = None,
    ) -> int:
        self.uc.mem_write(self.bss_base + self.smnu_bss_off + 0, bytes([cfg0]))
        if cfg1 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 1, bytes([cfg1]))
        if cfg2 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 2, bytes([cfg2]))
        if cfg3 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 3, bytes([cfg3]))
        if cfg4 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 4, bytes([cfg4]))
        if cfg5 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 5, bytes([cfg5]))
        if cfg6 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 6, bytes([cfg6]))
        if cfg7 is not None:
            self.uc.mem_write(self.bss_base + self.smnu_bss_off + 7, bytes([cfg7]))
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
            self.call(self.worker_fn, (self.worker_arg,), max_steps=100_000_000)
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
        self.assertEqual(smnu_cnt, 8)
        self.assertEqual(smnu_bss_off, 4)
        self.assertEqual(smnu_flags, 0)

        row_opts = []
        for row in range(8):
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
            ["Off", "Live Tune", "180 Auto", "1/50 (50Hz)", "1/100 (50Hz)", "1/120 (60Hz)"],
        )
        self.assertEqual(row_opts[2], ["On", "Off (Warn)"])
        self.assertEqual(row_opts[3], ["0.1 Fine", "0.5 Medium", "Exact 1H"])
        self.assertEqual(row_opts[4], ["Menu+Dpad", "Menu Only", "HUD Off"])
        self.assertEqual(row_opts[5], ["On (Harmonic)", "Off"])
        self.assertEqual(row_opts[6], ["Off", "Ready 1 Oct", "Ready +-10%", "Run 1 Oct", "Run +-10%"])
        self.assertEqual(row_opts[7], ["Off", "<=f/2.0", "<=f/2.8"])

        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.ev_cb_va, 0)
        self.assertNotEqual(sim.render_cb_va, 0)
        self.assertNotEqual(sim.ppf_cb_va, 0)
        self.assertEqual(
            struct.unpack_from("<5I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8),
            (0, 0, CAVE_VERSION, ESS2_MAGIC, 0x1D00),
        )
        for off in HOOK_SITES_PA_OFF:
            self.assertNotEqual(sim.avcam_mem[off : off + 4], self.avcam_orig[off : off + 4])

        # Live ceiling picks: 0=1/8000, 1=1/16000, 2=1/25000, 3=Stock 1/4000
        for cfg0, exp_tv in [(1, 0x1E00), (2, 0x1EAA), (3, 0x1C00), (0, 0x1D00)]:
            self.assertEqual(sim.call_cfg(cfg0, 0), 0)
            self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_TV_MAX)[0], exp_tv)

        # Clean OFF restores every hook site and every byte outside the cave verbatim,
        # while keeping the cave code intact & disarmed (tv_max=0x1C00, var_us_q8=0)
        # so any stale RTOS I-cache BL cave executes a 100% stock pass-through.
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem[:CAVE_PA_OFF]), self.avcam_orig[:CAVE_PA_OFF])
        self.assertEqual(bytes(sim.avcam_mem[CAVE_PA_OFF + CAVE_SIZE :]), self.avcam_orig[CAVE_PA_OFF + CAVE_SIZE :])
        for off in HOOK_SITES_PA_OFF:
            self.assertEqual(sim.avcam_mem[off : off + 4], self.avcam_orig[off : off + 4])
        self.assertEqual(
            struct.unpack_from("<5I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8),
            (0, 0, CAVE_VERSION, ESS2_MAGIC, 0x1C00),
        )

        # Re-enabling over an intact disarmed cave succeeds cleanly; H01 KEY_POWER_OFF
        # always passes and does NOT tear down mid-session.
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.trigger_power_off(), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_MAGIC)[0], ESS2_MAGIC)
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem[CAVE_PA_OFF + CAVE_SIZE :]), self.avcam_orig[CAVE_PA_OFF + CAVE_SIZE :])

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

        # Fail-closed guard 3: mutated opcode at EVERY ONE of the 16 hook sites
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
        if bank == 0:
            uc.mem_write(CAVE_VA + CAVE_OFF_VAR_US_Q8, struct.pack("<II", 0, 0))
            return
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_TV_Q8, struct.pack("<I", tv_q8))
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_US_Q8, struct.pack("<I", us_q8 & 0xFFFFFFFF))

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

        # Precompute stock 1/100 s baseline with var_us_q8 = 0
        self._set_av_liro(uc, silent=1)
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_US_Q8, struct.pack("<I", 0))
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

        # 6b) Live View (EE) Sites 12-16 (proven active in sony-a7c QEMU TCG trace)
        ee_ctx = stack_base + 0x4000
        ee_svr = stack_base + 0x4100
        ee_shr = stack_base + 0x4104
        # Layout read by 0x63bd5b14: [r1+0]=offset_base, [r1+4]=1H_q8, [r1+8]=offset_sub, [r1+0x10]=vmax, [r1+0x14]=shr_min, [r1+0x24]=period, [r1+0x28]=flag
        uc.mem_write(ee_ctx, b"\x00" * 0x40)
        uc.mem_write(ee_ctx + 0x00, struct.pack("<I", 0))
        uc.mem_write(ee_ctx + 0x04, struct.pack("<I", one_h))
        uc.mem_write(ee_ctx + 0x10, struct.pack("<H", 1000))
        uc.mem_write(ee_ctx + 0x14, struct.pack("<H", 4))
        uc.mem_write(ee_ctx + 0x24, struct.pack("<I", 4268554))
        # Ensure global byte [r7 + r3]+0x2c is 0 (mapped zero)
        us_120_3 = round(256_000_000 / 120.3)
        self._set_var_slot(uc, 1, us_120_3, 0x16EA)
        self._set_av_liro(uc, stlmov=0, movrec=0, silent=1, stype=0, cwb=0)
        uc.mem_write(ee_svr, struct.pack("<I", 0xDEADBEEF))
        uc.mem_write(ee_shr, struct.pack("<I", 0xDEADBEEF))
        uc.reg_write(UC_ARM_REG_R0, 4268554)  # stock 1/60 s
        uc.reg_write(UC_ARM_REG_R1, ee_ctx)
        uc.reg_write(UC_ARM_REG_R2, ee_svr)
        uc.reg_write(UC_ARM_REG_R3, ee_shr)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63BD5B14 | 1, sentinel, count=20000)
        self.assertEqual(struct.unpack("<I", uc.mem_read(ee_svr, 4))[0], 0)
        exp_shr_120 = 1000 - (us_120_3 // one_h)
        self.assertEqual(struct.unpack("<I", uc.mem_read(ee_shr, 4))[0], exp_shr_120)

        # Site 12 inactive (Mechanical still) stays 100% stock (r0 = 2565734 -> 1/100 s, < period)
        self._set_av_liro(uc, stlmov=0, movrec=0, silent=0, stype=0, cwb=0)
        uc.reg_write(UC_ARM_REG_R0, 2565734)
        uc.reg_write(UC_ARM_REG_R1, ee_ctx)
        uc.reg_write(UC_ARM_REG_R2, ee_svr)
        uc.reg_write(UC_ARM_REG_R3, ee_shr)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63BD5B14 | 1, sentinel, count=20000)
        self.assertEqual(struct.unpack("<I", uc.mem_read(ee_shr, 4))[0], 1000 - (2565734 // one_h))

        # Site 13: ee_delta_tv returns 0 when active
        self._set_av_liro(uc, stlmov=0, movrec=0, silent=1, stype=0, cwb=0)
        uc.reg_write(UC_ARM_REG_R0, 500)
        uc.reg_write(UC_ARM_REG_R1, 0)
        uc.reg_write(UC_ARM_REG_R2, 0x16A5)
        uc.reg_write(UC_ARM_REG_R3, ee_ctx)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        uc.emu_start(0x63E2C824 | 1, sentinel, count=20000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)

        # Sites 14-16: Live View tv_to_us_32 callers return exact slot->us_q8_lo when active
        for site_va in (0x63BD6FA4, 0x63BD78D4, 0x63BE4828):
            self._set_av_liro(uc, stlmov=0, movrec=0, silent=1, stype=0, cwb=0)
            uc.reg_write(UC_ARM_REG_R0, 0x15E8)  # 1/60 s
            uc.reg_write(UC_ARM_REG_R1, 0x1000)
            uc.reg_write(UC_ARM_REG_R2, 0x0F424000)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
            uc.emu_start(site_va | 1, site_va + 4, count=2000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), us_120_3, f"Site 0x{site_va:08x} active")

            self._set_av_liro(uc, stlmov=0, movrec=0, silent=0, stype=0, cwb=0)
            uc.reg_write(UC_ARM_REG_R0, 0x15E8)
            uc.reg_write(UC_ARM_REG_R1, 0x1000)
            uc.reg_write(UC_ARM_REG_R2, 0x0F424000)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
            uc.emu_start(site_va | 1, site_va + 4, count=2000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 4268554, f"Site 0x{site_va:08x} inactive")

        # Restore bank 1 -> 1/240.5 s for Part C negative controls below
        self._set_var_slot(uc, 1, us_240_5, tv_240_5)

        # 7) SAFETY NEGATIVE CONTROLS — must stay 100% stock!
        # (a) Still Mechanical / EFCS (stlmov=0, movrec=0, silent=0, stype=0 or 1)
        for stype in (0, 1):
            self._set_av_liro(uc, stlmov=0, movrec=0, silent=0, stype=stype)
            self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)
            self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_50, one_h), base_lines_1_50)
        # (b) Custom WB active (CWB=1) in Silent Still & Movie
        self._set_av_liro(uc, stlmov=1, silent=1, cwb=1)
        self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)
        # (c) var_us_q8 = 0
        self._set_av_liro(uc, stlmov=1, silent=1, cwb=0)
        uc.mem_write(CAVE_VA + CAVE_OFF_VAR_US_Q8, struct.pack("<I", 0))
        self.assertEqual(self._call_tv_to_lines(uc, sp, sentinel, stock_1_100, one_h), base_lines_1_100)

    def test_part_d_live_tune_hud_pingpong_and_movie_hybrid_guard(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, 100, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, hotshoe=0, extstrobe=0, cwb=0)
        self.assertEqual(sim.call_on(), 0)

        # Select Var. Shutter = On (Live Tune) -> cfg[1] = 1, Auto Silent = On -> cfg[2] = 0
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ENABLED), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8)[0], 2560000)

        # First MENU press (exiting Mod Menu) must NOT disarm Live Tune (skip_first_menu!)
        sim.live_view = 0
        self.assertEqual(sim.send_bus_event(KEY_MENU_EVENT), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ARMED), 1)
        sim.live_view = 1

        # HUD pill pixels should be drawn in OSD_A (bottom shutter slot x=76, y=434)
        # without touching the adjacent Film Sims 0 FS badge area (x=6, y=434).
        px = struct.unpack("<H", sim.uc.mem_read(sim.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertNotEqual(px, 0)
        px_fs = struct.unpack("<H", sim.uc.mem_read(sim.OSD_A_VA + (434 * 640 + 6) * 2, 2))[0]
        self.assertEqual(px_fs, 0)
        # Leaving Live View (Menu / Mass Storage / Playback) clears the pill rect once.
        sim.live_view = 0
        self.assertNotEqual(sim.render_cb_va, 0)
        sim.call(sim.render_cb_va, (0, 0, 0, 0, 0))
        px_hidden = struct.unpack("<H", sim.uc.mem_read(sim.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertEqual(px_hidden, 0)
        sim.live_view = 1

        # Fine step RIGHT (+0.1) -> 100.1, cave var_us_q8 updates atomically
        us_before = struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8)[0]
        ret = sim.send_bus_event(KEY_RIGHT_PRESS)
        self.assertEqual(ret, 1)  # MLV2_EVT_SWALLOW
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100100)
        us_after = struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8)[0]
        self.assertLess(us_after, us_before)

        # Short-press UP (< 600 ms) -> harmonic x2 (200.2)
        sim.mono_ms = 2000
        self.assertEqual(sim.send_bus_event(KEY_UP_PRESS), 1)
        sim.mono_ms = 2150
        self.assertEqual(sim.send_bus_event(KEY_UP_REL), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 200200)

        # DOWN -> harmonic /2 (100.1)
        self.assertEqual(sim.send_bus_event(KEY_DOWN_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100100)

        # Exact 1H step (cfg[3]=2)
        self.assertEqual(sim.call_cfg(0, 1, 0, 2, 0), 0)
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

        # Cinema preset 1/50.0 (50Hz) -> cfg[1] = 3
        self.assertEqual(sim.call_cfg(0, 3, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 50000)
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

        # Auto Silent = On (cfg[2]=0) automatically turns Silent ON in Stills when Var. Shutter is active
        sim.silent_ui_calls.clear()
        sim.set_liro(stlmov=0, movrec=0, silent=0, hotshoe=0, extstrobe=0, cwb=0)
        sim.set_shutter(1, 100, valid=1)
        sim.set_mm(0)
        self.assertEqual(sim.call_cfg(0, 3, 0, 0, 0), 0)  # preset 1/47.95, Auto Silent = On
        ticks_as = [0]

        def drive_auto_silent(h: _ModHostSim) -> None:
            ticks_as[0] += 1
            if ticks_as[0] >= 3:
                h.stop_worker()

        sim.run_worker(drive_auto_silent)
        self.assertEqual(sim.silent_ui_calls, [2])
        self.assertEqual(sim.read_state_u32(OFF_HYBRID_OWNS), 1)

        # Auto Silent = Off (Warn) (cfg[2]=1) leaves Silent=0 in Stills
        sim.silent_ui_calls.clear()
        sim.set_liro(stlmov=0, movrec=0, silent=0)
        sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        sim.uc.mem_write(sim.bss_base + OFF_HYBRID_OWNS, struct.pack("<I", 0))
        self.assertEqual(sim.call_cfg(0, 3, 1, 0, 0), 0)
        ticks_warn = [0]

        def drive_warn_silent(h: _ModHostSim) -> None:
            ticks_warn[0] += 1
            if ticks_warn[0] >= 3:
                h.stop_worker()

        sim.run_worker(drive_warn_silent)
        self.assertEqual(sim.silent_ui_calls, [])

        # Movie-aware Hybrid M+E guard: never calls SetSilentUI in Movie mode!
        sim.silent_ui_calls.clear()
        sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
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

        # Clean OFF restores all hook sites & disarms cave (var_tv_q8 is left unchanged;
        # is_var_shutter_active gates on var_us_q8 == 0).
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem[CAVE_PA_OFF + CAVE_SIZE :]), self.avcam_orig[CAVE_PA_OFF + CAVE_SIZE :])
        us_q8, _tv_q8, ver, magic, tv_max = struct.unpack_from(
            "<5I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8
        )
        self.assertEqual((us_q8, ver, magic, tv_max), (0, CAVE_VERSION, ESS2_MAGIC, 0x1C00))

    def _run_pulse_scan(
        self,
        start_den: int,
        *,
        f_pwm: float,
        duty: float = 0.5,
        cycles: float = 2.0,
        drift: float = 0.0,
        scene: str = "horizon",
        noise_sd: float = 0.008,
        mod_depth: float = 1.0,
        jolt_at_denom: float | None = None,
        bump2_at_denom: float | None = None,
        seed: int = 42,
        waveform: str = "pulse",
        pipe_lag: int = 0,
        t_lv_us: int | None = None,
    ) -> _ModHostSim:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, start_den, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, hotshoe=0, extstrobe=0, cwb=0)
        sim.ae_synth_mode = "pulse"
        sim.ae_pwm_hz = f_pwm
        sim.ae_duty = duty
        sim.ae_cycles = cycles
        sim.ae_drift = drift
        sim.ae_scene = scene
        sim.ae_noise_sd = noise_sd
        sim.ae_mod_depth = mod_depth
        sim.ae_rng = random.Random(seed)
        sim.ae_jolt_at_denom = jolt_at_denom
        sim.ae_jolt_done = False
        sim.ae_bump2_at_denom = bump2_at_denom
        sim.ae_bump2_done = False
        sim._ae_bump2_hits = 0
        sim.ae_waveform = waveform
        sim.ae_pipe_lag = pipe_lag
        if t_lv_us is not None:
            sim.ae_t_lv_us = t_lv_us
        elif drift == 0.0 and f_pwm > 0.0:
            # Physically, zero frame-to-frame drift requires f_pwm * T_lv to be an integer.
            chosen = 16667
            for k in range(1, 16):
                cand = int(round(k * 1_000_000.0 / f_pwm))
                if 15000 <= cand <= 40000:
                    chosen = cand
                    break
            sim.ae_t_lv_us = chosen
        elif abs(drift - 0.002) < 1e-6:
            sim.ae_t_lv_us = 16683  # 59.94 fps
        else:
            sim.ae_t_lv_us = 16667  # 60 fps
        self.assertEqual(sim.call_on(), 0)
        # cfg[1]=1 seeds from DM_DATAID_SHUTTER (start_den); cfg[6]=3 triggers Run 1 Oct
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0, 0, 3), 0)
        self.assertEqual(sim.read_state_u32(OFF_SCAN_REQ), 1)

        def stop_after_scan(h: _ModHostSim) -> None:
            if h.read_state_u32(OFF_SCAN_COUNT) >= 1 and h.read_state_u32(OFF_SCAN_RUNNING) == 0:
                h.stop_worker()

        sim.run_worker(stop_after_scan)
        return sim

    def test_part_e_auto_scan_hard_scenarios_and_guards(self) -> None:
        # E1: Frozen mains 100 Hz @ 50 fps (0 drift, 2 cycles, horizon + gradient + noise)
        #     at 50% and 10% duty from off-center starting speeds (1/85, 1/115, 1/130)
        for duty in (0.5, 0.1):
            for start_den in (85, 115, 130):
                sim = self._run_pulse_scan(start_den, f_pwm=100.0, duty=duty, cycles=2.0, drift=0.0)
                got = sim.read_state_u32(OFF_VAR_DENOM_X1000)
                self.assertGreaterEqual(got, 97000, f"E1 duty={duty} start=1/{start_den} got={got}")
                self.assertLessEqual(got, 103000, f"E1 duty={duty} start=1/{start_den} got={got}")
                self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim.logs), f"E1 {sim.logs}")
                self.assertEqual(sim.call_off(), 0)

        # E2: Near-frozen mains 120 Hz @ 59.94 fps (0.002 cyc/frame, 2 cycles, 50% & 10% duty)
        for duty in (0.5, 0.1):
            sim = self._run_pulse_scan(100, f_pwm=120.0, duty=duty, cycles=2.0, drift=0.002)
            got = sim.read_state_u32(OFF_VAR_DENOM_X1000)
            self.assertGreaterEqual(got, 118200, f"E2 duty={duty} got={got}")
            self.assertLessEqual(got, 121800, f"E2 duty={duty} got={got}")
            self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim.logs))
            self.assertEqual(sim.call_off(), 0)

        # E3: Former dead-zone 140 Hz (drifting & frozen) starting from 1/100 s
        for drift in (0.33, 0.0):
            sim = self._run_pulse_scan(100, f_pwm=140.0, duty=0.5, cycles=2.3, drift=drift)
            got = sim.read_state_u32(OFF_VAR_DENOM_X1000)
            self.assertGreaterEqual(got, 137900, f"E3 drift={drift} got={got}")
            self.assertLessEqual(got, 142100, f"E3 drift={drift} got={got}")
            self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim.logs))
            self.assertEqual(sim.call_off(), 0)

        # E4: Low-duty non-standard PWM: 157.3 Hz (5% duty) and 384 Hz LED wall (10% duty)
        sim_157 = self._run_pulse_scan(125, f_pwm=157.3, duty=0.05, cycles=2.6, drift=0.21)
        got_157 = sim_157.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_157, 156500, f"E4 157.3Hz got={got_157}")
        self.assertLessEqual(got_157, 158100, f"E4 157.3Hz got={got_157}")
        self.assertEqual(sim_157.call_off(), 0)

        sim_384 = self._run_pulse_scan(100, f_pwm=384.0, duty=0.10, cycles=6.4, drift=0.17)
        got_384 = sim_384.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_384, 95400, f"E4 384Hz got={got_384}")
        self.assertLessEqual(got_384, 96600, f"E4 384Hz got={got_384}")
        self.assertEqual(sim_384.call_off(), 0)

        # E5: Multi-null tie-breaker (240 Hz: 1/48 keeps 1/48; 1/55 locks nearest null 1/60)
        sim_48 = self._run_pulse_scan(48, f_pwm=240.0, duty=0.5, cycles=4.0, drift=0.004)
        self.assertEqual(sim_48.read_state_u32(OFF_VAR_DENOM_X1000), 48000)
        self.assertTrue(any(ln.startswith("es_scan_keep ") for ln in sim_48.logs))
        self.assertEqual(sim_48.call_off(), 0)

        sim_55 = self._run_pulse_scan(55, f_pwm=240.0, duty=0.5, cycles=4.0, drift=0.004)
        got_55 = sim_55.read_state_u32(OFF_VAR_DENOM_X1000)
        # Accept either exact 240 Hz harmonic null (1/60.0 or 1/48.0 within +/-1.5%).
        # With 9x11 AE OPD low-noise sampling, the Stage 1 grid point 55000/1143=48119 hits 1/48.0
        # 5x more closely than 55000/905=60773 hits 1/60.0.
        self.assertTrue(
            (59100 <= got_55 <= 60900) or (47280 <= got_55 <= 48720),
            f"E5 1/55 got={got_55} (expected 1/60.0 or 1/48.0 +/-1.5%)",
        )
        self.assertEqual(sim_55.call_off(), 0)

        # E6: Handheld jolt (jolt_rows=1 on one frame of true null candidate) still locks 120.3 Hz
        sim_jolt = self._run_pulse_scan(
            100, f_pwm=120.3, duty=0.5, cycles=2.0, drift=0.17, jolt_at_denom=120300.0
        )
        got_jolt = sim_jolt.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_jolt, 119000, f"E6 jolt got={got_jolt}")
        self.assertLessEqual(got_jolt, 121600, f"E6 jolt got={got_jolt}")
        self.assertEqual(sim_jolt.call_off(), 0)

        # E7: Zero-flicker noisy daylight controls (flat, horizon, 8-cyc blinds) keep 1/100.0
        for scene in ("flat", "horizon", "blinds"):
            sim_dl = self._run_pulse_scan(100, f_pwm=0.0, scene=scene, noise_sd=0.012)
            self.assertEqual(sim_dl.read_state_u32(OFF_VAR_DENOM_X1000), 100000, f"E7 {scene}")
            self.assertEqual(sim_dl.read_state_u32(OFF_SCAN_SLOW_UNTIL_MS), 0, f"E7 {scene} slow")
            self.assertEqual(sim_dl.read_state_u32(OFF_SCAN_RESULT_KIND), 2, f"E7 {scene} ok flash")
            px_ok = struct.unpack("<H", sim_dl.uc.mem_read(sim_dl.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
            self.assertEqual(px_ok, 0xBBBF, f"E7 {scene} ok border")
            self.assertTrue(any(ln.startswith("es_scan_keep ") for ln in sim_dl.logs), f"E7 {scene}")
            self.assertEqual(sim_dl.call_off(), 0)

        # E8: Unsolvable fast shutter (1/1000 s under 120.3 Hz LED) -> keeps 1/1000 + VS SLOW! pill
        sim_slow = self._run_pulse_scan(1000, f_pwm=120.3, duty=0.5, cycles=2.0, drift=0.17)
        self.assertEqual(sim_slow.read_state_u32(OFF_VAR_DENOM_X1000), 1000000)
        self.assertGreater(sim_slow.read_state_u32(OFF_SCAN_SLOW_UNTIL_MS), 0)
        self.assertTrue(any(ln.startswith("es_scan_slow ") for ln in sim_slow.logs), f"E8 {sim_slow.logs}")
        px_slow = struct.unpack("<H", sim_slow.uc.mem_read(sim_slow.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertEqual(px_slow, 0xFA0F)  # amber-red warning border (RGBA4444)
        self.assertEqual(sim_slow.call_off(), 0)

        # E9: Guards — S1 held, movrec=1, AE ring pointers=0, and UP long-press trigger
        sim4 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim4.set_shutter(1, 100, valid=1)
        sim4.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        self.assertEqual(sim4.call_on(), 0)
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 3), 0)
        sim4.uc.mem_write(sim4.bss_base + OFF_S1_HELD, struct.pack("<I", 1))
        ticks4 = [0]

        def stop_short(h: _ModHostSim) -> None:
            ticks4[0] += 1
            if ticks4[0] >= 2:
                h.stop_worker()

        sim4.run_worker(stop_short)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_COUNT), 0)
        self.assertTrue(any(ln.startswith("es_scan_abort ") for ln in sim4.logs))

        # movrec=1 blocks Auto Scan
        sim4.logs.clear()
        sim4.uc.mem_write(sim4.bss_base + OFF_S1_HELD, struct.pack("<I", 0))
        sim4.uc.mem_write(sim4.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        sim4.set_liro(movrec=1)
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 3), 0)
        ticks4[0] = 0
        sim4.run_worker(stop_short)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_COUNT), 0)

        # Invalid AE ring pointers=0 fails closed cleanly
        sim4.logs.clear()
        sim4.set_liro(movrec=0, silent=1)
        struct.pack_into("<II", sim4.ae_ptrs_page, AE_RING_PTRS_OFF, 0, 0)
        sim4.uc.mem_write(sim4.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 3), 0)
        ticks4[0] = 0
        sim4.run_worker(stop_short)
        self.assertEqual(sim4.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_RUNNING), 0)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(sim4.read_state_u32(OFF_LAST_CFG6), 3)
        # Unrelated cfg edit while core.c still mirrors cfg[6]==3 must NOT re-trigger scan_req
        self.assertEqual(sim4.call_cfg(0, 4, 0, 1, 0, 0, 3), 0)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)

        # Long-press UP (>= 600 ms) while armed triggers scan_req
        self.assertEqual(sim4.call_cfg(0, 1, 0, 0, 0, 0, 1), 0)
        sim4.live_view = 1
        sim4.mono_ms = 10000
        self.assertEqual(sim4.send_bus_event(KEY_UP_PRESS), 1)
        sim4.mono_ms = 10700
        self.assertEqual(sim4.send_bus_event(KEY_UP_REL), 1)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 1)
        self.assertEqual(sim4.read_state_u32(OFF_VAR_ARMED), 0)

        # Direct Hold UP (>= 600 ms) from LOCKED Live View triggers scan_req when cfg[4] == 0
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 0, 0, 1, 0), 0)
        sim4.uc.mem_write(sim4.bss_base + OFF_SCAN_REQ, struct.pack("<I", 0))
        sim4.mono_ms = 12000
        self.assertEqual(sim4.send_bus_event(KEY_UP_PRESS), 0)
        sim4.mono_ms = 12700
        self.assertEqual(sim4.send_bus_event(KEY_UP_REL), 1)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 1)

        # Menu Only (cfg[4] == 1) disables Hold UP from locked Live View
        self.assertEqual(sim4.call_cfg(0, 4, 0, 0, 1, 0, 1, 0), 0)
        sim4.uc.mem_write(sim4.bss_base + OFF_SCAN_REQ, struct.pack("<I", 0))
        sim4.mono_ms = 14000
        self.assertEqual(sim4.send_bus_event(KEY_UP_PRESS), 0)
        sim4.mono_ms = 14700
        self.assertEqual(sim4.send_bus_event(KEY_UP_REL), 0)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)

        # Pressing CENTER while scan_running clears scan_req immediately
        sim4.uc.mem_write(sim4.bss_base + OFF_SCAN_RUNNING, struct.pack("<I", 1))
        sim4.uc.mem_write(sim4.bss_base + OFF_SCAN_REQ, struct.pack("<I", 1))
        self.assertEqual(sim4.send_bus_event(KEY_ENTER_PRESS), 1)
        self.assertEqual(sim4.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(sim4.send_bus_event(KEY_ENTER_REL), 1)
        sim4.uc.mem_write(sim4.bss_base + OFF_SCAN_RUNNING, struct.pack("<I", 0))
        self.assertEqual(sim4.call_off(), 0)

        # E10: Run +-10% (Fast, cfg[6]=4) runs 11 steps with progress bar & green LOCK flash
        sim_fast = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_fast.set_shutter(1, 100, valid=1)
        sim_fast.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_fast.ae_synth_mode = "pulse"
        sim_fast.ae_pwm_hz = 105.0
        sim_fast.ae_duty = 0.5
        sim_fast.ae_cycles = 2.0
        sim_fast.ae_drift = 0.25
        sim_fast.ae_scene = "horizon"
        sim_fast.ae_noise_sd = 0.008
        sim_fast.ae_rng = random.Random(42)
        self.assertEqual(sim_fast.call_on(), 0)
        self.assertEqual(sim_fast.call_cfg(0, 1, 0, 0, 0, 0, 4, 0), 0)
        seen_prog = []

        def track_fast(h: _ModHostSim) -> None:
            p = h.read_state_u32(OFF_SCAN_PROGRESS)
            if p:
                seen_prog.append((p >> 8, p & 0xFF))
            if h.read_state_u32(OFF_SCAN_COUNT) >= 1 and h.read_state_u32(OFF_SCAN_RUNNING) == 0:
                h.stop_worker()

        sim_fast.run_worker(track_fast)
        got_fast = sim_fast.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_fast, 103500)
        self.assertLessEqual(got_fast, 106500)
        self.assertTrue(any(tot == 11 for _d, tot in seen_prog), f"Expected 11-step fast scan, got {seen_prog[:5]}")
        self.assertEqual(sim_fast.scan_dump[:4], b"ESD2")
        _magic, dump_n, dump_start_us, _dump_best_us, _ref_us, _ref_et, _sc_mode, dump_rows = struct.unpack_from(
            "<8I", sim_fast.scan_dump, 0
        )
        self.assertEqual(dump_n, 7)  # Stage 1 fast sweep = 7 records
        self.assertEqual(dump_start_us, 2560000)  # 1/100.0 s in Q8 us
        self.assertEqual(dump_rows, 9)
        self.assertEqual(len(sim_fast.scan_dump), 52 + dump_n * 36)
        self.assertEqual(sim_fast.read_state_u32(OFF_LAST_CFG6), 4)
        self.assertEqual(sim_fast.read_state_u32(OFF_SCAN_RESULT_KIND), 1)
        self.assertGreater(sim_fast.read_state_u32(OFF_SCAN_RESULT_UNTIL_MS), 0)
        px_lock = struct.unpack("<H", sim_fast.uc.mem_read(sim_fast.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertEqual(px_lock, 0x4F6F)  # green LOCK border (RGBA4444)
        # Changing another row while cfg[6] stays 4 must NOT re-trigger Auto Scan
        self.assertEqual(sim_fast.call_cfg(0, 1, 0, 1, 0, 0, 4, 0), 0)
        self.assertEqual(sim_fast.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(sim_fast.call_off(), 0)

        # E11a: Reflected drifting fluorescent on textured blinds (20% and 12% mod depth)
        for mod_d in (0.20, 0.12):
            sim_e11a = self._run_pulse_scan(
                100, f_pwm=120.3, duty=0.5, cycles=2.0, drift=0.17,
                scene="blinds", noise_sd=0.008, mod_depth=mod_d,
            )
            got_e11a = sim_e11a.read_state_u32(OFF_VAR_DENOM_X1000)
            self.assertGreaterEqual(got_e11a, 118500, f"E11a mod={mod_d} got={got_e11a}")
            self.assertLessEqual(got_e11a, 122000, f"E11a mod={mod_d} got={got_e11a}")
            self.assertEqual(sim_e11a.read_state_u32(OFF_SCAN_RESULT_KIND), 1, f"E11a mod={mod_d} lock flash")
            self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim_e11a.logs), f"E11a {sim_e11a.logs}")
            self.assertEqual(sim_e11a.call_off(), 0)

        # E11b: Reflected FROZEN fluorescent on textured horizon (35% mod depth)
        sim_e11b = self._run_pulse_scan(
            100, f_pwm=120.0, duty=0.5, cycles=2.0, drift=0.0,
            scene="horizon", noise_sd=0.008, mod_depth=0.35,
        )
        got_e11b = sim_e11b.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_e11b, 118000, f"E11b reflected frozen got={got_e11b}")
        self.assertLessEqual(got_e11b, 122000, f"E11b reflected frozen got={got_e11b}")
        self.assertEqual(sim_e11b.read_state_u32(OFF_SCAN_RESULT_KIND), 1, "E11b lock flash")
        self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim_e11b.logs), f"E11b {sim_e11b.logs}")
        self.assertEqual(sim_e11b.call_off(), 0)

        # E12: Realistic US 120 Hz sinusoidal fluorescent @ 59.94 fps (T_ro=12 ms => 1.44 cyc, 3-frame lag)
        for start_den in (100, 160, 200):
            sim_e12 = self._run_pulse_scan(
                start_den, f_pwm=120.0, duty=0.5, cycles=1.44, drift=0.002,
                scene="horizon", noise_sd=0.008, mod_depth=0.50,
                waveform="sine", pipe_lag=3,
            )
            got_e12 = sim_e12.read_state_u32(OFF_VAR_DENOM_X1000)
            self.assertGreaterEqual(got_e12, 115000, f"E12 start=1/{start_den} got={got_e12}")
            self.assertLessEqual(got_e12, 125000, f"E12 start=1/{start_den} got={got_e12}")
            self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim_e12.logs), f"E12 start=1/{start_den} {sim_e12.logs}")
            self.assertEqual(sim_e12.call_off(), 0)

    def test_part_f_harmonic_dial_sync(self) -> None:
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, 100, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        self.assertEqual(sim.call_on(), 0)
        # Lock at 1/100.3 s (manual fine tune x3 from 100.0)
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0, 0, 0), 0)
        sim.live_view = 1
        for _ in range(3):
            self.assertEqual(sim.send_bus_event(KEY_RIGHT_PRESS), 1)
        self.assertEqual(sim.send_bus_event(KEY_ENTER_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100300)
        self.assertEqual(sim.read_state_u32(OFF_VAR_BASE), 100300)

        # F1: Dialing faster (100 -> 200) MUST stay anchored at 100300 (no unsafe upward harmonic).
        #     Dialing slower (100 -> 50 -> 33 -> 25) snaps to exact subharmonics with zero drift.
        tick = [0]

        def drive_dial_sync(h: _ModHostSim) -> None:
            tick[0] += 1
            if tick[0] == 2:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 200, valid=1)
            elif tick[0] == 4:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 50, valid=1)
            elif tick[0] == 6:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 33, valid=1)
            elif tick[0] == 8:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 25, valid=1)
            elif tick[0] == 10:
                # F2: AE drift (stale dial_pulse_ms > 800 ms) must NOT change var_denom_x1000
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms - 1200))
                h.set_shutter(1, 20, valid=1)
            elif tick[0] >= 12:
                h.stop_worker()

        sim.run_worker(drive_dial_sync)
        self.assertEqual(sim.read_state_u32(OFF_DIAL_SYNC_COUNT), 3)
        self.assertEqual(sim.read_state_u32(OFF_VAR_BASE), 100300)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 25075)
        hsync_logs = [ln for ln in sim.logs if ln.startswith("es_hsync ")]
        self.assertEqual(len(hsync_logs), 3)
        self.assertIn(f"{50150:08x}", hsync_logs[0])
        self.assertIn(f"{33433:08x}", hsync_logs[1])
        self.assertIn(f"{25075:08x}", hsync_logs[2])

        # F3: Dial Sync = Off (cfg[5] = 1) must NOT snap even with fresh dial pulse
        self.assertEqual(sim.call_cfg(0, 4, 0, 0, 0, 1, 0), 0)
        sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        sim.uc.mem_write(sim.bss_base + OFF_DIAL_SYNC_COUNT, struct.pack("<I", 0))
        t3 = [0]

        def drive_off(h: _ModHostSim) -> None:
            t3[0] += 1
            if t3[0] == 2:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 200, valid=1)
            elif t3[0] >= 4:
                h.stop_worker()

        sim.run_worker(drive_off)
        self.assertEqual(sim.read_state_u32(OFF_DIAL_SYNC_COUNT), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100000)

        # F4: movrec == 1 blocks Dial Sync even with cfg[5] = 0 and fresh dial pulse
        self.assertEqual(sim.call_cfg(0, 4, 0, 0, 0, 0, 0), 0)
        sim.set_liro(movrec=1)
        sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        t4 = [0]

        def drive_rec(h: _ModHostSim) -> None:
            t4[0] += 1
            if t4[0] == 2:
                h.uc.mem_write(h.bss_base + OFF_DIAL_PULSE_MS, struct.pack("<I", h.mono_ms))
                h.set_shutter(1, 400, valid=1)
            elif t4[0] >= 4:
                h.stop_worker()

        sim.run_worker(drive_rec)
        self.assertEqual(sim.read_state_u32(OFF_DIAL_SYNC_COUNT), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertEqual(sim.call_off(), 0)

    def test_part_g_v3_stepping_stale_frames_esd2_and_regressions(self) -> None:
        # G1 (A-01): Exact 1H at slow shutter (1/4.0 s, D <= 5.31) must not stall or drift.
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, 4, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim.live_view = 1
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.call_cfg(0, 1, 0, 2, 0, 0, 0, 0), 0)  # Exact 1H
        self.assertEqual(sim.read_state_u32(OFF_VAR_US_LO), 64_000_000)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 4000)
        for _ in range(10):
            self.assertEqual(sim.send_bus_event(KEY_RIGHT_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_US_LO), 64_000_000 - 10 * 4530)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 4003)
        for _ in range(10):
            self.assertEqual(sim.send_bus_event(KEY_LEFT_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_US_LO), 64_000_000)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 4000)

        # G2 (A-04): Symmetric threshold at 200.0 (200000) & 0.5H floor (0.1 step = 0.14H -> 1H = 4530 Q8).
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0, 0, 0, 0), 0)  # 0.1 Fine
        sim.set_shutter(1, 200, valid=1)
        self.assertEqual(sim.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 200000)
        self.assertEqual(sim.send_bus_event(KEY_LEFT_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_US_LO), 1_280_000 + 4530)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 199295)
        self.assertEqual(sim.send_bus_event(KEY_RIGHT_PRESS), 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_US_LO), 1_280_000)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 200000)

        sim.set_shutter(1, 4000, valid=1)
        self.assertEqual(sim.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim.call_cfg(0, 1, 0, 0, 0, 0, 0, 0), 0)
        us_4000 = sim.read_state_u32(OFF_VAR_US_LO)
        self.assertEqual(sim.send_bus_event(KEY_LEFT_PRESS), 1)
        self.assertGreaterEqual(sim.read_state_u32(OFF_VAR_US_LO) - us_4000, 4530)
        self.assertEqual(sim.call_off(), 0)

        # G3 (C-03): Frozen AE ring index (flip timeout) must abort, never falsely lock.
        sim_frz = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_frz.set_shutter(1, 100, valid=1)
        sim_frz.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_frz.ae_synth_mode = "pulse"
        sim_frz.ae_freeze_idx = True
        self.assertEqual(sim_frz.call_on(), 0)
        self.assertEqual(sim_frz.call_cfg(0, 1, 0, 0, 0, 0, 4, 0), 0)
        sim_frz.run_worker(lambda h: h.stop_worker() if h.read_state_u32(OFF_SCAN_REQ) == 0 else None)
        self.assertEqual(sim_frz.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertTrue(any(ln.startswith("es_scan_abort ") for ln in sim_frz.logs), sim_frz.logs)
        self.assertEqual(sim_frz.call_off(), 0)

        # G4 (C-03): Identical raw AE OPD frames across 3 captures must be rejected (no E_temp==0 lock).
        sim_rep = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_rep.set_shutter(1, 100, valid=1)
        sim_rep.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_rep.ae_synth_mode = "pulse"
        sim_rep.ae_repeat_raw = True
        for slot_off in (AE_SLOT0_OFF, AE_SLOT1_OFF):
            for r in range(AE_ROWS):
                for c in range(AE_COLS):
                    struct.pack_into("<III", sim_rep.ae_buf, slot_off + r * AE_ROW_STRIDE + c * AE_CELL_STRIDE, 5000, 5000, 5000)
        self.assertEqual(sim_rep.call_on(), 0)
        self.assertEqual(sim_rep.call_cfg(0, 1, 0, 0, 0, 0, 4, 0), 0)
        sim_rep.run_worker(lambda h: h.stop_worker() if h.read_state_u32(OFF_SCAN_REQ) == 0 else None)
        self.assertEqual(sim_rep.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertTrue(any(ln.startswith("es_scan_abort ") for ln in sim_rep.logs), sim_rep.logs)
        self.assertEqual(sim_rep.call_off(), 0)

        # G5: Full-mode scan writes ESD2 dump with 15 Stage 1 records.
        sim_dump = self._run_pulse_scan(100, f_pwm=120.0, duty=0.5, cycles=2.0, drift=0.002)
        self.assertEqual(sim_dump.scan_dump[:4], b"ESD2")
        _magic, dump_n, dump_start_us, _dump_best_us, dump_ref_us, _ref_et, _sc_mode, dump_rows = struct.unpack_from(
            "<8I", sim_dump.scan_dump, 0
        )
        self.assertEqual(dump_n, 15)
        self.assertEqual(dump_start_us, 2560000)
        self.assertEqual(dump_rows, 9)
        self.assertGreater(dump_ref_us, 2_500_000)  # measured ~16.68 ms (59.94 fps)
        self.assertEqual(len(sim_dump.scan_dump), 52 + dump_n * 36)
        self.assertEqual(sim_dump.call_off(), 0)

        # G6 (v3 regressions): BUG-01 log2_q8 accuracy, iAUTO retry cap, active 0.6s hold timer.
        sim_v3 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_v3.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_v3.live_view = 1
        self.assertEqual(sim_v3.call_on(), 0)
        # Exact APEX Tv via ES_LOG2_Q8_LUT: 1/100 -> 0x16A5, 1/120 -> 0x16E8, 1/4000 -> 0x1BF7 (1/4096 = 0x1C00)
        for cfg1, exp_tv in [(4, 0x16A5), (5, 0x16E8)]:
            self.assertEqual(sim_v3.call_cfg(0, cfg1, 0, 0, 0, 0, 0, 0), 0)
            got_tv = sim_v3.read_state_u32(OFF_VAR_TV_Q8)
            self.assertLessEqual(abs(got_tv - exp_tv), 1, f"cfg1={cfg1} got=0x{got_tv:x} exp=0x{exp_tv:x}")
        sim_v3.set_shutter(1, 4000, valid=1)
        self.assertEqual(sim_v3.call_cfg(0, 1, 0, 0, 0, 0, 0, 0), 0)
        self.assertLessEqual(abs(sim_v3.read_state_u32(OFF_VAR_TV_Q8) - 0x1BF7), 1)

        # Active 0.6 s Hold DOWN & Hold UP timers fire inside worker tick without key release
        self.assertEqual(sim_v3.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)  # locked 1/100.0
        self.assertEqual(sim_v3.read_state_u32(OFF_VAR_ARMED), 0)
        sim_v3.mono_ms = 20000
        self.assertEqual(sim_v3.send_bus_event(KEY_DOWN_PRESS), 0)
        hold_ticks = [0]

        def drive_hold_dn(h: _ModHostSim) -> None:
            hold_ticks[0] += 1
            if hold_ticks[0] >= 5:  # 5 * 150 ms = 750 ms >= 600 ms
                h.stop_worker()

        sim_v3.run_worker(drive_hold_dn)
        self.assertEqual(sim_v3.read_state_u32(OFF_VAR_ARMED), 1)

        # iAUTO retry cap: when camera rejects SetSilentUI, stop retrying after 3 attempts
        sim_v3.silent_ui_calls.clear()
        sim_v3.block_silent_ui = True
        sim_v3.set_liro(stlmov=0, movrec=0, silent=0, hotshoe=0, extstrobe=0, cwb=0)
        sim_v3.uc.mem_write(sim_v3.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
        sim_v3.uc.mem_write(sim_v3.bss_base + OFF_HYBRID_OWNS, struct.pack("<I", 0))
        sim_v3.uc.mem_write(sim_v3.bss_base + OFF_HYB_FAIL_COUNT, struct.pack("<I", 0))
        self.assertEqual(sim_v3.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)
        iauto_ticks = [0]

        def drive_iauto(h: _ModHostSim) -> None:
            iauto_ticks[0] += 1
            h.mono_ms += 2000  # advance past 1500 ms cooldown every tick
            if iauto_ticks[0] >= 12:
                h.stop_worker()

        sim_v3.run_worker(drive_iauto)
        self.assertEqual(len(sim_v3.silent_ui_calls), 3)
        self.assertEqual(sim_v3.read_state_u32(OFF_HYB_FAIL_COUNT), 3)

        # MEDIUM (cfg[3]=1) 5H floor at 1/4000 s stays 5x faster than Fine mode
        sim_v3.set_shutter(1, 4000, valid=1)
        self.assertEqual(sim_v3.call_cfg(0, 4, 0, 1, 0, 0, 0, 0), 0)
        self.assertEqual(sim_v3.call_cfg(0, 1, 0, 1, 0, 0, 0, 0), 0)
        us_4000_med = sim_v3.read_state_u32(OFF_VAR_US_LO)
        self.assertEqual(sim_v3.send_bus_event(KEY_LEFT_PRESS), 1)
        self.assertGreaterEqual(sim_v3.read_state_u32(OFF_VAR_US_LO) - us_4000_med, 5 * 4530)
        self.assertEqual(sim_v3.call_off(), 0)

        # G7 (audit regression): Stationary 120 Hz + single 2-frame handheld bump must NOT
        # invert score_mode to 0 (temporal-only); must stay in mode 1 and lock 1/120 Hz.
        sim_bump = self._run_pulse_scan(
            100, f_pwm=120.0, duty=0.5, cycles=2.0, drift=0.0,
            scene="horizon", bump2_at_denom=100.0,
        )
        got_bump = sim_bump.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertEqual(sim_bump.scan_dump[:4], b"ESD2")
        _m, bump_n, _bs, _bb, _br, _ret, bump_mode, _brows = struct.unpack_from("<8I", sim_bump.scan_dump, 0)
        bump_ets = [struct.unpack_from("<I", sim_bump.scan_dump, 52 + i * 36 + 4)[0] for i in range(bump_n)]
        self.assertTrue(any(et >= 160 for et in bump_ets), f"Expected bumped candidate et >= 160, got {bump_ets}")
        self.assertEqual(bump_mode, 1, f"Single bump inverted mode to {bump_mode}, ets={bump_ets}")
        self.assertGreaterEqual(got_bump, 118000, f"G7 bump got={got_bump}")
        self.assertLessEqual(got_bump, 122000, f"G7 bump got={got_bump}")
        self.assertEqual(sim_bump.call_off(), 0)

        # G8 (audit regression): Unsolvable high-start_score scan must never flash slate OK (kind=2).
        sim_no_ok = self._run_pulse_scan(1000, f_pwm=120.3, duty=0.5, cycles=2.0, drift=0.17)
        self.assertNotEqual(sim_no_ok.read_state_u32(OFF_SCAN_RESULT_KIND), 2)
        self.assertGreater(sim_no_ok.read_state_u32(OFF_SCAN_SLOW_UNTIL_MS), 0)
        self.assertEqual(sim_no_ok.call_off(), 0)

    def test_part_h_golden_patch_regressions(self) -> None:
        # H1: AUTO_ON / re-enable with persisted cfg[1]=1 must NOT boot armed.
        sim_h1 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h1.set_shutter(1, 100, valid=1)
        sim_h1.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h1.uc.mem_write(sim_h1.bss_base + sim_h1.smnu_bss_off + 1, bytes([1]))
        self.assertEqual(sim_h1.call_on(), 0)
        self.assertEqual(sim_h1.read_state_u32(OFF_VAR_ENABLED), 1)
        self.assertEqual(sim_h1.read_state_u32(OFF_VAR_ARMED), 0)
        self.assertEqual(sim_h1.read_state_u32(OFF_SKIP_FIRST_MENU), 0)
        self.assertEqual(sim_h1.call_off(), 0)

        # H2: cfg[4]=2 (HUD Off) must NOT auto-arm Live Tune via es_cfg.
        sim_h2 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h2.set_shutter(1, 100, valid=1)
        sim_h2.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h2.live_view = 1
        self.assertEqual(sim_h2.call_on(), 0)
        self.assertEqual(sim_h2.call_cfg(0, 1, 0, 0, 2, 0, 0, 0), 0)
        self.assertEqual(sim_h2.read_state_u32(OFF_VAR_ENABLED), 1)
        self.assertEqual(sim_h2.read_state_u32(OFF_VAR_ARMED), 0)
        self.assertEqual(sim_h2.read_state_u32(OFF_SKIP_FIRST_MENU), 0)
        self.assertEqual(sim_h2.call_off(), 0)

        # H3: Hold DOWN auto-arm followed by repeat KEY_DOWN_PRESS must NOT drop shutter
        #     1 octave; matching KEY_DOWN_REL is swallowed.
        sim_h3 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h3.set_shutter(1, 100, valid=1)
        sim_h3.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h3.live_view = 1
        self.assertEqual(sim_h3.call_on(), 0)
        self.assertEqual(sim_h3.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)  # locked 1/100.0
        self.assertEqual(sim_h3.read_state_u32(OFF_VAR_ARMED), 0)
        sim_h3.mono_ms = 20000
        self.assertEqual(sim_h3.send_bus_event(KEY_DOWN_PRESS), 0)
        hold_ticks = [0]

        def drive_hold_dn_h3(h: _ModHostSim) -> None:
            hold_ticks[0] += 1
            if hold_ticks[0] >= 5:  # >= 600 ms
                h.stop_worker()

        sim_h3.run_worker(drive_hold_dn_h3)
        self.assertEqual(sim_h3.read_state_u32(OFF_VAR_ARMED), 1)
        # Repeat KEY_DOWN_PRESS while finger still held -> swallowed, NO /2 octave drop!
        self.assertEqual(sim_h3.send_bus_event(KEY_DOWN_PRESS), 1)
        self.assertEqual(sim_h3.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        # Matching KEY_DOWN_REL is swallowed once
        self.assertEqual(sim_h3.send_bus_event(KEY_DOWN_REL), 1)
        # Subsequent fresh KEY_DOWN_PRESS drops 1 octave normally
        self.assertEqual(sim_h3.send_bus_event(KEY_DOWN_PRESS), 1)
        self.assertEqual(sim_h3.read_state_u32(OFF_VAR_DENOM_X1000), 50000)
        self.assertEqual(sim_h3.call_off(), 0)

        # H4: S1/S2/MENU/PLAYBACK latch scan_req = 0 when scan_running == 1;
        #     es_off() clears HUD cleanly after stopping worker.
        sim_h4 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h4.set_shutter(1, 100, valid=1)
        sim_h4.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h4.live_view = 1
        self.assertEqual(sim_h4.call_on(), 0)
        self.assertEqual(sim_h4.call_cfg(0, 1, 0, 0, 0, 0, 0, 0), 0)
        px_before_off = struct.unpack("<H", sim_h4.uc.mem_read(sim_h4.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertNotEqual(px_before_off, 0)
        for ev in (KEY_S1_PRESS, KEY_S2_PRESS, KEY_MENU_EVENT, KEY_PLAYBACK):
            sim_h4.uc.mem_write(sim_h4.bss_base + OFF_SCAN_RUNNING, struct.pack("<I", 1))
            sim_h4.uc.mem_write(sim_h4.bss_base + OFF_SCAN_REQ, struct.pack("<I", 1))
            self.assertEqual(sim_h4.send_bus_event(ev), 0, f"ev 0x{ev:08x} must pass")
            self.assertEqual(sim_h4.read_state_u32(OFF_SCAN_REQ), 0, f"ev 0x{ev:08x} must cancel scan_req")
        sim_h4.uc.mem_write(sim_h4.bss_base + OFF_SCAN_RUNNING, struct.pack("<I", 0))
        self.assertEqual(sim_h4.call_off(), 0)
        self.assertEqual(sim_h4.read_state_u32(OFF_WORKER_RUN), 0)
        px_after_off = struct.unpack("<H", sim_h4.uc.mem_read(sim_h4.OSD_A_VA + (434 * 640 + 76) * 2, 2))[0]
        self.assertEqual(px_after_off, 0)

        # H5: Bulb (ss_num == 0xFFFF) must NOT trigger Auto-Silent lockout.
        sim_h5 = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h5.set_liro(stlmov=0, movrec=0, silent=0, hotshoe=0, extstrobe=0, cwb=0)
        sim_h5.set_shutter(0xFFFF, 1, valid=1)
        self.assertEqual(sim_h5.call_on(), 0)
        self.assertEqual(sim_h5.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)  # Auto Silent = On
        bulb_ticks = [0]

        def drive_bulb(h: _ModHostSim) -> None:
            bulb_ticks[0] += 1
            if bulb_ticks[0] >= 4:
                h.stop_worker()

        sim_h5.run_worker(drive_bulb)
        self.assertEqual(sim_h5.silent_ui_calls, [])
        self.assertEqual(sim_h5.read_state_u32(OFF_HYBRID_OWNS), 0)
        self.assertEqual(sim_h5.call_off(), 0)

        # H6a: es_sample_ae_rows tear retry recovery (2 tears -> retries and finishes scan).
        sim_h6a = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h6a.set_shutter(1, 100, valid=1)
        sim_h6a.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h6a.ae_synth_mode = "pulse"
        sim_h6a.ae_pwm_hz = 105.0
        sim_h6a.ae_duty = 0.5
        sim_h6a.ae_cycles = 2.0
        sim_h6a.ae_drift = 0.25
        sim_h6a.ae_scene = "horizon"
        sim_h6a.ae_noise_sd = 0.008
        sim_h6a.ae_rng = random.Random(42)
        self.assertEqual(sim_h6a.call_on(), 0)
        sim_h6a.enable_ae_tear(2)
        self.assertEqual(sim_h6a.call_cfg(0, 1, 0, 0, 0, 0, 4, 0), 0)
        sim_h6a.run_worker(
            lambda h: h.stop_worker()
            if h.read_state_u32(OFF_SCAN_COUNT) >= 1 and h.read_state_u32(OFF_SCAN_RUNNING) == 0
            else None
        )
        self.assertEqual(sim_h6a.ae_tear_events, 2)
        got_h6a = sim_h6a.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_h6a, 103500)
        self.assertLessEqual(got_h6a, 106500)
        self.assertEqual(sim_h6a.call_off(), 0)

        # H6b: es_sample_ae_rows 3-try exhaustion returns -1 and aborts scan cleanly.
        sim_h6b = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim_h6b.set_shutter(1, 100, valid=1)
        sim_h6b.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        sim_h6b.ae_synth_mode = "pulse"
        sim_h6b.ae_pwm_hz = 105.0
        sim_h6b.ae_duty = 0.5
        sim_h6b.ae_cycles = 2.0
        sim_h6b.ae_drift = 0.25
        self.assertEqual(sim_h6b.call_on(), 0)
        sim_h6b.enable_ae_tear(100)
        self.assertEqual(sim_h6b.call_cfg(0, 1, 0, 0, 0, 0, 4, 0), 0)
        sim_h6b.run_worker(
            lambda h: h.stop_worker()
            if h.read_state_u32(OFF_SCAN_REQ) == 0 and h.read_state_u32(OFF_SCAN_RUNNING) == 0
            else None
        )
        self.assertGreaterEqual(sim_h6b.ae_tear_events, 3)
        self.assertEqual(sim_h6b.read_state_u32(OFF_VAR_DENOM_X1000), 100000)
        self.assertEqual(sim_h6b.read_state_u32(OFF_SCAN_RUNNING), 0)
        self.assertEqual(sim_h6b.call_off(), 0)

        # H7: Clean 2.25T boundary null (score < 96) locks instead of being rejected as a wall.
        sim_h7 = self._run_pulse_scan(225, f_pwm=100.0, duty=0.5, cycles=2.0, drift=0.25)
        got_h7 = sim_h7.read_state_u32(OFF_VAR_DENOM_X1000)
        self.assertGreaterEqual(got_h7, 98000, f"H7 2.25T boundary null got={got_h7}")
        self.assertLessEqual(got_h7, 102000, f"H7 2.25T boundary null got={got_h7}")
        self.assertEqual(sim_h7.read_state_u32(OFF_SCAN_RESULT_KIND), 1, "H7 must flash LOCK")
        self.assertTrue(any(ln.startswith("es_scan_ok ") for ln in sim_h7.logs), f"H7 {sim_h7.logs}")
        self.assertEqual(sim_h7.call_off(), 0)

        # H8: 1000 Hz @ 1/4000 s severely banded scan reports SLOW!, never false LOCK.
        sim_h8 = self._run_pulse_scan(4000, f_pwm=1000.0, duty=0.5, cycles=16.0, drift=0.17)
        self.assertGreater(sim_h8.read_state_u32(OFF_SCAN_SLOW_UNTIL_MS), 0, f"H8 {sim_h8.logs}")
        self.assertNotEqual(sim_h8.read_state_u32(OFF_SCAN_RESULT_KIND), 1, "H8 must not report LOCK")
        self.assertTrue(any(ln.startswith("es_scan_slow ") for ln in sim_h8.logs), f"H8 {sim_h8.logs}")
        self.assertEqual(sim_h8.call_off(), 0)

    def test_part_i_wave2_180_auto_bokeh_guard_and_capture_owner(self) -> None:
        def run_ticks(sim: _ModHostSim, n: int) -> None:
            ticks = [0]

            def on_sleep(h: _ModHostSim) -> None:
                ticks[0] += 1
                if ticks[0] > n:
                    h.stop_worker()

            sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))
            sim.run_worker(on_sleep)
            sim.uc.mem_write(sim.bss_base + OFF_WORKER_RUN, struct.pack("<I", 1))

        def cave_us(sim: _ModHostSim) -> int:
            return struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + CAVE_OFF_VAR_US_Q8)[0]

        # I1: 180 Auto fail-closed until worker decodes a known FPS code, then /1.001-aware lock.
        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        sim.set_shutter(1, 100, valid=1)
        sim.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.call_cfg(0, 2, 0, 0, 0, 0, 0, 0), 0)
        self.assertEqual(sim.read_state_u32(OFF_VAR_ENABLED), 0)
        self.assertEqual(cave_us(sim), 0)

        for code, exp_den in [(24, 47952), (60, 119880), (120, 239760), (25, 50000), (30, 59940), (100, 200000)]:
            sim.set_180_fps(code)
            run_ticks(sim, 1)
            self.assertEqual(sim.read_state_u32(OFF_VAR_ENABLED), 1, f"code={code}")
            self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), exp_den, f"code={code}")
            self.assertEqual(sim.read_state_u32(OFF_FPS_US_Q8_180), (256000000000 + exp_den // 2) // exp_den, f"code={code}")
            self.assertNotEqual(cave_us(sim), 0)

        # Unknown byte or failed Bkup_Read must fail closed to stock shutter (var_us_q8=0).
        for bad in (None, 7, 0):
            sim.set_180_fps(bad)
            run_ticks(sim, 1)
            self.assertEqual(sim.read_state_u32(OFF_VAR_ENABLED), 0, f"bad={bad}")
            self.assertEqual(cave_us(sim), 0, f"bad={bad}")
            self.assertTrue(any(ln.startswith("es_180_fail ") for ln in sim.logs), sim.logs)
        sim.set_180_fps(24)
        run_ticks(sim, 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 47952)
        self.assertTrue(any(ln.startswith("es_180_ok ") for ln in sim.logs) or any(ln.startswith("es_180_on ") for ln in sim.logs))

        # I2: BUS1 v3 capture_owner freezes 180 re-lock and hybrid worker actions.
        sim.capture_owner = 0x1234
        sim.set_180_fps(60)
        run_ticks(sim, 2)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 47952)
        self.assertEqual(sim.read_state_u32(OFF_FPS_US_Q8_180), (256000000000 + 47952 // 2) // 47952)
        sim.capture_owner = 0
        run_ticks(sim, 1)
        self.assertEqual(sim.read_state_u32(OFF_VAR_DENOM_X1000), 119880)
        self.assertEqual(sim.call_off(), 0)

        # I3: Bokeh Guard blocks Auto Silent at wide aperture + >1/1000 s, reverts
        #     hybrid-owned Silent, fails closed on invalid Av, and allows at f/4.
        def make_bokeh_sim(guard: int) -> _ModHostSim:
            sb = _ModHostSim(self.mod_bytes, self.avcam_orig)
            sb.set_shutter(1, 4000, valid=1)  # seed var 1/4000 (faster than 1/1000 s)
            sb.set_av(200, valid=1)           # f/2.0
            sb.set_liro(silent=0, stlmov=0, movrec=0, hotshoe=0, extstrobe=0, cwb=0)
            sb.live_view = 1
            self.assertEqual(sb.call_on(), 0)
            self.assertEqual(sb.call_cfg(0, 1, 0, 0, 0, 0, 0, guard), 0)
            self.assertEqual(sb.read_state_u32(OFF_VAR_ENABLED), 1)
            return sb

        # Guard Off -> wide open fast still allows Auto Silent (control)
        s_off = make_bokeh_sim(0)
        run_ticks(s_off, 3)
        self.assertEqual(s_off.silent_ui_calls, [2])
        self.assertEqual(s_off.read_state_u32(OFF_HYBRID_OWNS), 1)
        self.assertEqual(s_off.call_off(), 0)

        # Guard <=f/2.0 -> blocks Auto Silent on fresh silent=0
        s_g1 = make_bokeh_sim(1)
        run_ticks(s_g1, 3)
        self.assertEqual(s_g1.silent_ui_calls, [])
        self.assertEqual(s_g1.read_state_u32(OFF_HYBRID_OWNS), 0)
        self.assertEqual(s_g1.read_state_u32(OFF_BOKEH_ACTIVE), 1)

        # Hybrid-owned Silent from before the guard turns on is reverted to EFCS/mechanical
        s_g1.set_liro(silent=1)
        s_g1.uc.mem_write(s_g1.bss_base + OFF_HYBRID_OWNS, struct.pack("<I", 1))
        run_ticks(s_g1, 1)
        self.assertEqual(s_g1.silent_ui_calls, [1])
        self.assertEqual(s_g1.read_state_u32(OFF_HYBRID_OWNS), 0)
        self.assertEqual(s_g1.read_state_u32(OFF_BOKEH_ACTIVE), 1)

        # Narrow aperture f/4 (400 > 200) -> no violation, Auto Silent re-allowed
        s_g1.set_av(400, valid=1)
        s_g1.mono_us += 2_000_000
        run_ticks(s_g1, 2)
        self.assertEqual(s_g1.read_state_u32(OFF_BOKEH_ACTIVE), 0)
        self.assertIn(2, s_g1.silent_ui_calls)
        self.assertEqual(s_g1.read_state_u32(OFF_HYBRID_OWNS), 1)

        # Invalid Av -> fail closed: blocks Auto Silent and reverts hybrid-owned Silent
        s_g1.set_av(400, valid=0)
        run_ticks(s_g1, 1)
        self.assertEqual(s_g1.silent_ui_calls[-1], 1)
        self.assertEqual(s_g1.read_state_u32(OFF_HYBRID_OWNS), 0)
        calls_before = list(s_g1.silent_ui_calls)
        run_ticks(s_g1, 2)
        self.assertEqual(s_g1.silent_ui_calls, calls_before)
        self.assertEqual(s_g1.call_off(), 0)

        # Guard <=f/2.8 (cfg7=2) triggers at f/2.8 boundary (280) but not f/3.5 (350)
        s_g2 = make_bokeh_sim(2)
        s_g2.set_av(280, valid=1)
        run_ticks(s_g2, 2)
        self.assertEqual(s_g2.silent_ui_calls, [])
        self.assertEqual(s_g2.read_state_u32(OFF_BOKEH_ACTIVE), 1)
        s_g2.set_av(350, valid=1)
        run_ticks(s_g2, 2)
        self.assertEqual(s_g2.read_state_u32(OFF_BOKEH_ACTIVE), 0)
        self.assertIn(2, s_g2.silent_ui_calls)
        self.assertEqual(s_g2.call_off(), 0)

        # Slow shutter (1/100 s) with wide aperture f/2.0 does NOT trigger Bokeh Guard
        s_slow = _ModHostSim(self.mod_bytes, self.avcam_orig)
        s_slow.set_shutter(1, 100, valid=1)
        s_slow.set_av(200, valid=1)
        s_slow.set_liro(silent=0, stlmov=0, movrec=0, cwb=0)
        s_slow.live_view = 1
        self.assertEqual(s_slow.call_on(), 0)
        self.assertEqual(s_slow.call_cfg(0, 4, 0, 0, 0, 0, 0, 1), 0)  # 1/100.0 preset, guard f/2.0
        run_ticks(s_slow, 2)
        self.assertEqual(s_slow.read_state_u32(OFF_BOKEH_ACTIVE), 0)
        self.assertEqual(s_slow.silent_ui_calls, [2])
        self.assertEqual(s_slow.call_off(), 0)

        # I4: capture_owner freezes hybrid Auto Silent action
        s_cap = make_bokeh_sim(0)
        s_cap.capture_owner = 0x5678
        run_ticks(s_cap, 3)
        self.assertEqual(s_cap.silent_ui_calls, [])
        self.assertEqual(s_cap.read_state_u32(OFF_HYBRID_OWNS), 0)
        s_cap.capture_owner = 0
        run_ticks(s_cap, 2)
        self.assertEqual(s_cap.silent_ui_calls, [2])
        self.assertEqual(s_cap.read_state_u32(OFF_HYBRID_OWNS), 1)
        self.assertEqual(s_cap.call_off(), 0)

        # I5: Auto Scan Off (cfg[6]=0) disables Hold UP scan trigger; Ready enables it.
        s_scan = _ModHostSim(self.mod_bytes, self.avcam_orig)
        s_scan.set_shutter(1, 100, valid=1)
        s_scan.set_liro(silent=1, stlmov=0, movrec=0, cwb=0)
        s_scan.live_view = 1
        self.assertEqual(s_scan.call_on(), 0)
        self.assertEqual(s_scan.call_cfg(0, 4, 0, 0, 0, 0, 0, 0), 0)
        s_scan.mono_ms = 30000
        self.assertEqual(s_scan.send_bus_event(KEY_UP_PRESS), 0)
        s_scan.mono_ms = 30700
        self.assertEqual(s_scan.send_bus_event(KEY_UP_REL), 0)
        self.assertEqual(s_scan.read_state_u32(OFF_SCAN_REQ), 0)
        self.assertEqual(s_scan.call_cfg(0, 4, 0, 0, 0, 0, 1, 0), 0)  # Ready 1 Oct
        s_scan.mono_ms = 32000
        self.assertEqual(s_scan.send_bus_event(KEY_UP_PRESS), 0)
        s_scan.mono_ms = 32700
        self.assertEqual(s_scan.send_bus_event(KEY_UP_REL), 1)
        self.assertEqual(s_scan.read_state_u32(OFF_SCAN_REQ), 1)
        self.assertEqual(s_scan.call_off(), 0)


if __name__ == "__main__":
    unittest.main()
