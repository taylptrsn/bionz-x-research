"""Offline Unicorn verification for EShutterSpeed.mod (ILCE-7C FW 2.03)."""
from __future__ import annotations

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
    UC_ARM_REG_SB,
    UC_ARM_REG_SL,
    UC_ARM_REG_SP,
)

from src.a6400.mod_manager.smod import parse_smod

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
MOD_PATH = REPO_ROOT / "mods" / "ilce_7c_203" / "EShutterSpeed.mod"
AVCAM_CANDS = [
    REPO_ROOT / "firmware" / "extracted_Update_ILCE7CV203" / "firmware.tar_unpacked" / "0700_part_image" / "dev" / "nflasha3_unpacked" / "av-cam.bin",
]

AVCAM_VA_BASE = 0x635C6000
AVCAM_PA_BASE = 0x035C6000
BSS_VA_BASE = 0x64400000
BSS_SIZE = 0x00400000

VA_CWB = 0x644B68F4
VA_SILENT = 0x644B641C
VA_STYPE = 0x644B6420
VA_BK4_30079 = 0x644D6CDE
VA_BK4_30085 = 0x644D99F4
VA_BK4_3012B = 0x644D4E54

CAVE_PA_OFF = 0x600
CAVE_SIZE = 0x100

HOOK_SITES_PA_OFF = [
    0x03BA9CB8 - AVCAM_PA_BASE,
    0x03BB1AA8 - AVCAM_PA_BASE,
    0x03BDFFF0 - AVCAM_PA_BASE,
    0x03BAE258 - AVCAM_PA_BASE,
    0x03BB1EA0 - AVCAM_PA_BASE,
]


def find_avcam() -> pathlib.Path | None:
    for p in AVCAM_CANDS:
        if p.exists():
            return p
    return None


class _ModHostSim:
    """Unicorn harness simulating Linux syscalls + /dev/mem + MlBusApi for EShutterSpeed.mod."""

    MOD_BASE = 0x20000000
    BSS_BASE = 0x20100000
    STACK_TOP = 0x20200000
    SENTINEL = 0x20300000

    LIBTESTCMD_BASE = 0x21000000
    SHIM_STATE_VA = 0x21100000
    BUS_API_VA = 0x21200000
    BUS_STUB_BASE = 0x21300000

    MMAP_ARENA = 0x30000000

    def __init__(self, mod_bytes: bytes, avcam_orig: bytes) -> None:
        self.parsed = parse_smod(mod_bytes)
        hdr = struct.unpack_from("<III32s6I", mod_bytes, 0)
        self.code_size = hdr[4]
        self.on_off = hdr[7]
        self.off_off = hdr[8]
        self.code_bytes = mod_bytes[68 : 68 + self.code_size]
        smnu_off = 68 + self.code_size
        self.smnu_magic, self.smnu_cnt, self.smnu_bss_off, _pad, self.smnu_cfg_off = struct.unpack_from("<IBBHI", mod_bytes, smnu_off)
        self.avcam_mem = bytearray(avcam_orig)
        self.logs: list[str] = []
        self.mmap_cursor = self.MMAP_ARENA
        self.mmap_pages: dict[int, int] = {}  # va -> pa_page
        self.next_fd = 10
        self.fds: dict[int, dict] = {}
        self.ev_cb_va: int = 0
        self.ev_cb_owner: int = 0

        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.uc.mem_map(self.MOD_BASE, 0x10000)
        self.uc.mem_write(self.MOD_BASE, self.code_bytes)
        self.uc.mem_map(self.BSS_BASE, 0x10000)
        self.uc.mem_map(self.STACK_TOP - 0x10000, 0x10000)
        self.uc.mem_map(self.SENTINEL, 0x1000)

        # Mock libtestcmd.so + ShimState + MlBusApi ("BUS1")
        self.uc.mem_map(self.LIBTESTCMD_BASE, 0x10000)
        self.uc.mem_write(self.LIBTESTCMD_BASE + 0x2800, struct.pack("<I", self.SHIM_STATE_VA))

        self.uc.mem_map(self.SHIM_STATE_VA, 0x1000)
        shim_hdr = bytearray(0x40)
        struct.pack_into("<II", shim_hdr, 0x00, 0x32564C4D, 2)  # "MLV2"
        struct.pack_into("<II", shim_hdr, 0x34, 0x31535542, self.BUS_API_VA)  # "BUS1"
        self.uc.mem_write(self.SHIM_STATE_VA, bytes(shim_hdr))

        self.uc.mem_map(self.BUS_API_VA, 0x1000)
        self.uc.mem_map(self.BUS_STUB_BASE, 0x1000)
        # Put `bx lr` (0x4770) at stub offsets +0x00 (ev_subscribe) and +0x10 (cleanup_owner)
        self.uc.mem_write(self.BUS_STUB_BASE + 0x00, b"\x70\x47")
        self.uc.mem_write(self.BUS_STUB_BASE + 0x10, b"\x70\x47")

        bus_hdr = bytearray(0x60)
        struct.pack_into("<IIII", bus_hdr, 0x00, 0x31535542, 1, 0x3F, 0)
        struct.pack_into("<I", bus_hdr, 0x10, self.BUS_STUB_BASE + 0x01)  # ev_subscribe
        struct.pack_into("<I", bus_hdr, 0x54, self.BUS_STUB_BASE + 0x11)  # cleanup_owner
        self.uc.mem_write(self.BUS_API_VA, bytes(bus_hdr))

        self.uc.hook_add(UC_HOOK_INTR, self._on_intr)
        self.uc.hook_add(
            UC_HOOK_CODE,
            self._on_bus_stub,
            begin=self.BUS_STUB_BASE,
            end=self.BUS_STUB_BASE + 0x20,
        )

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
            uc.reg_write(UC_ARM_REG_R0, 1)  # handle = 1
        elif address == self.BUS_STUB_BASE + 0x10:
            self.ev_cb_va = 0
            uc.reg_write(UC_ARM_REG_R0, 1)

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
                data = f"{self.LIBTESTCMD_BASE:08x}-{self.LIBTESTCMD_BASE+0x10000:08x} r-xp 00000000 00:00 0 /usr/lib/libtestcmd.so\n".encode("ascii")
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
        elif nr == 192:  # mmap2(addr, len, prot, flags, fd, pgoff)
            pgoff = uc.reg_read(UC_ARM_REG_R5)
            pa_page = pgoff << 12
            va = self.mmap_cursor
            self.mmap_cursor += 0x1000
            self.uc.mem_map(va, 0x1000)
            off = pa_page - AVCAM_PA_BASE
            if 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                self.uc.mem_write(va, bytes(self.avcam_mem[off : off + 0x1000]))
            self.mmap_pages[va] = pa_page
            uc.reg_write(UC_ARM_REG_R0, va)
        elif nr == 91:  # munmap(addr, len)
            pa_page = self.mmap_pages.pop(r0, None)
            if pa_page is not None:
                off = pa_page - AVCAM_PA_BASE
                if 0 <= off and off + 0x1000 <= len(self.avcam_mem):
                    self.avcam_mem[off : off + 0x1000] = self.uc.mem_read(r0, 0x1000)
            self.uc.mem_unmap(r0, 0x1000)
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif nr == 162:  # nanosleep
            uc.reg_write(UC_ARM_REG_R0, 0)
        else:
            raise AssertionError(f"Unhandled SVC {nr}")

    def call(self, addr: int, args: tuple[int, ...] = ()) -> int:
        regs = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]
        for i, val in enumerate(args[:4]):
            self.uc.reg_write(regs[i], val & 0xFFFFFFFF)
        sp = self.STACK_TOP - 0x40
        if len(args) > 4:
            for idx, val in enumerate(args[4:]):
                self.uc.mem_write(sp + idx * 4, struct.pack("<I", val & 0xFFFFFFFF))
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x33)  # SVC + Thumb
        self.uc.reg_write(UC_ARM_REG_SP, sp)
        self.uc.reg_write(UC_ARM_REG_LR, self.SENTINEL | 1)
        self.uc.emu_start(addr | 1, self.SENTINEL, count=200000)
        ret = self.uc.reg_read(UC_ARM_REG_R0)
        return ret - 0x100000000 if (ret & 0x80000000) else ret

    def call_on(self) -> int:
        return self.call(self.MOD_BASE + self.on_off)

    def call_off(self) -> int:
        return self.call(self.MOD_BASE + self.off_off)

    def call_cfg(self, val: int) -> int:
        self.uc.mem_write(self.MOD_BASE + self.code_size + self.smnu_bss_off, bytes([val]))
        return self.call(self.MOD_BASE + self.smnu_cfg_off, (2,))

    def trigger_power_off(self) -> int:
        assert self.ev_cb_va != 0
        return self.call(self.ev_cb_va, (0x15010012, 0, 0, 0))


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
        smnu_magic, smnu_cnt, smnu_bss_off, _pad, _smnu_cfg_off = struct.unpack_from("<IBBHI", self.mod_bytes, smnu_off)
        self.assertEqual(smnu_cnt, 1)
        self.assertEqual(smnu_magic, 0x554E4D53)  # "SMNU"
        self.assertEqual(smnu_bss_off, 4)
        item_label = self.mod_bytes[smnu_off + 16 : smnu_off + 16 + 32].split(b"\x00", 1)[0].decode("ascii")
        self.assertEqual(item_label, "Max Speed")

        sim = _ModHostSim(self.mod_bytes, self.avcam_orig)
        self.assertEqual(sim.call_on(), 0)
        self.assertNotEqual(sim.ev_cb_va, 0)
        self.assertEqual(struct.unpack_from("<2I", sim.avcam_mem, CAVE_PA_OFF + 0xF8), (0x31535345, 0x1D00))
        for off in HOOK_SITES_PA_OFF:
            self.assertNotEqual(sim.avcam_mem[off : off + 4], self.avcam_orig[off : off + 4])

        # Live SMNU toggle 1/16000 s <-> 1/25000 s <-> 1/8000 s
        self.assertEqual(sim.call_cfg(1), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1E00)
        self.assertEqual(sim.call_cfg(2), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1EAA)
        self.assertEqual(sim.call_cfg(0), 0)
        self.assertEqual(struct.unpack_from("<I", sim.avcam_mem, CAVE_PA_OFF + 0xFC)[0], 0x1D00)

        # Clean OFF restores every single byte of av-cam.bin verbatim
        self.assertEqual(sim.call_off(), 0)
        self.assertEqual(bytes(sim.avcam_mem), self.avcam_orig)

        # KEY_POWER_OFF (H01) restores every byte verbatim and returns MLV2_EVT_PASS (0)
        self.assertEqual(sim.call_on(), 0)
        self.assertEqual(sim.trigger_power_off(), 0)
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

        # Seed stock BK4 RAM words (must never be mutated!)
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

        # --- Site 1: GetTvMax (0x63ba9cb8) ---
        for (silent, stype, cwb, r0_cwb, exp) in [
            (0, 0, 0, 0, 0x1C00),  # Mech / EFCS
            (0, 1, 0, 0, 0x1C00),  # Explicit Mech
            (1, 0, 1, 0, 0x1C00),  # CWB via RAM
            (1, 0, 0, 1, 0x1C00),  # CWB via r0
            (1, 0, 0, 0, tv_expected),  # Stock Silent Shooting
            (0, 2, 0, 0, tv_expected),  # Explicit Electronic
        ]:
            set_mode(silent, stype, cwb)
            uc.reg_write(UC_ARM_REG_R0, r0_cwb)
            uc.reg_write(UC_ARM_REG_R1, 5)
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
            uc.emu_start(0x63BA9CB8 | 1, sentinel, count=1000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), exp)

        # --- Site 2: BK4 0x00030085+0x16 (0x63bb1aa2..0x63bb1ab6) ---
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
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP), sp)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R4), 0x12345678)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R5), 0x9ABCDEF0)

        # --- Site 3: BK4 0x00030079+0x000 (0x63bdffd4..0x63bdfff4 -> real 0x63dff91a) ---
        r4_obj = stack_base + 0x2000
        for (silent, stype, bk4_val, exp) in [
            (0, 0, 0x1C00, 0x1C00),
            (1, 0, 0x1C00, tv_expected),
            (0, 2, 0x1C00, tv_expected),
            (0, 0, 0x0000, 0x1F00),  # 0xFFFF unlimited preserves 0x1F00
        ]:
            set_mode(silent, stype, 0)
            uc.mem_write(VA_BK4_30079, struct.pack("<H", bk4_val))
            uc.mem_write(r4_obj + 0x7E, struct.pack("<H", 0x1F00))
            uc.mem_write(r4_obj + 0xA2, struct.pack("<H", 0x0B00))
            uc.reg_write(UC_ARM_REG_R4, r4_obj)
            uc.reg_write(UC_ARM_REG_R5, 0x646529C4)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.mem_write(sp + 12, struct.pack("<I", sentinel | 1))  # popped into LR at 0x63bdffec
            uc.reg_write(UC_ARM_REG_CPSR, 0x33)
            uc.emu_start(0x63BDFFD4 | 1, sentinel, count=1000)
            got = struct.unpack("<H", uc.mem_read(r4_obj + 0x7E, 2))[0]
            self.assertEqual(got, exp)
        uc.mem_write(VA_BK4_30079, struct.pack("<H", 0x1C00))

        # --- Site 4: BK4 0x0003012b+0x16 at 0x63bae23a..0x63bae25c ---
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

        # --- Site 5: BK4 0x0003012b+0x16 clamp at 0x63bb1e62..0x63bb1ea8 ---
        r4_ea0 = stack_base + 0x4000
        r5_ea0 = stack_base + 0x4400
        for (silent, stype, r6_prior, exp) in [
            (0, 0, 0x1C00, 0x1C00),       # Mech / EFCS
            (0, 1, 0x1C00, 0x1C00),       # Explicit Mech
            (1, 0, tv_expected, tv_expected),  # Stock Silent Shooting
            (0, 2, tv_expected, tv_expected),  # Explicit Electronic
            (1, 0, 0x1800, 0x1800),       # Lower scene ceiling preserved in Silent
            (0, 2, 0x1800, 0x1800),       # Lower scene ceiling preserved in Elec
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

        self.assertEqual(sim.call_cfg(1), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1E00)

        self.assertEqual(sim.call_cfg(2), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1EAA)

        self.assertEqual(sim.call_off(), 0)
        self._run_avcam_sites(bytes(sim.avcam_mem), 0x1C00)


if __name__ == "__main__":
    unittest.main()
