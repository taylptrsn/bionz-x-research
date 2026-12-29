"""Offline Unicorn 2.1.4 verification for CameraQoL.mod (ILCE-7C FW 2.03)."""
from __future__ import annotations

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

BUILD_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else Path("/tmp/camera-qol-build")

MOD_BASE = 0x40AB3000
STACK = 0x40FE0000
STOP = 0x40FF0000
OBJ_BUF = 0x41000000
WS_BUF = 0x41002000
MMAP_BASE = 0x50000000
SHIM = 0x5A000000
BUS = 0x5A001000
STUB = 0x5D000000

LIBOBJ_BASE = 0x05D18000
VU2_BASE = 0x155E6000
TC_BASE = 0x05660000
DEF_INH_BASE = 0x05692E98
STROBE_GATE = 0x06865E34
WS_GET_ADDR = 0x0632F024
SET_DUR_FN = LIBOBJ_BASE + 0x005EE495
GOT_LIBOBJ_DUR = LIBOBJ_BASE + 0x013D4014
GOT_VU2_DUR = VU2_BASE + 0x00B854A4
LRU_CMP7 = LIBOBJ_BASE + 0x0085ED00

PA_ORIL = 0x035C6000
PA_AE = 0x044B393C
PA_LIRO = 0x044B6450

EXPECTED_HOOKS = [
    (0x05E34FD8, "02b0bde8f087", 0x05E34FE4),
    (0x05E4CDC4, "bde8f081", 0x05E4CDD0),
    (0x05E4D0F6, "bde8f087", 0x05E4D102),
    (0x05E83628, "03b0f0bd", 0x05E83634),
    (0x05E4D82A, "bde8f087", 0x05E4D836),
    (0x05E4E2B0, "bde8f081", 0x05E4E2BC),
    (0x05E4FB0E, "02b0bde8f087", 0x05E4FB1A),
    (0x069A3D80, "0021bde8f081", 0x069A3D8C),  # movs r1, #0; pop {r4-r8,pc} (non-zero = 99 via stub)
]


class CameraQoLHarness:
    def __init__(self) -> None:
        self.raw = (BUILD_DIR / "CameraQoL.mod").read_bytes()
        self.info = parse_smod(self.raw, require_align8=True)
        _, _, _, _, self.code_sz, _, self.bss_sz, self.on_off, self.off_off, self.hooks = struct.unpack_from(
            "<III32s6I", self.raw, 0
        )
        elf = BUILD_DIR / "camera_qol.elf"
        _, _, self.syms = extract_elf_text(elf.read_bytes(), expected_code_addr=0)

        self.hook_entries = []
        for i in range(self.hooks):
            _, _, fix_off, _, tmpl = struct.unpack_from("<IBB2x16s16s", self.raw, 68 + i * 40)
            self.hook_entries.append(struct.unpack_from("<I", tmpl, fix_off)[0])

        code_off = 68 + self.hooks * 40
        code = self.raw[code_off : code_off + self.code_sz]
        self.bss = MOD_BASE + self.code_sz

        self.mu = mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        for a, sz in (
            (MOD_BASE, 0x10000),
            (STACK - 0x4000, 0x8000),
            (STOP, 0x1000),
            (OBJ_BUF, 0x4000),
            (MMAP_BASE, 0x10000),
            (SHIM, 0x2000),
            (STUB, 0x1000),
            (TC_BASE, 0x4000),
            (DEF_INH_BASE & ~0xFFF, 0x200000),
            (STROBE_GATE & ~0xFFF, 0x1000),
            (WS_GET_ADDR & ~0xFFF, 0x1000),
            (GOT_LIBOBJ_DUR & ~0xFFF, 0x1000),
            (GOT_VU2_DUR & ~0xFFF, 0x1000),
            (LRU_CMP7 & ~0xFFF, 0x1000),
        ):
            mu.mem_map(a, sz, uc.UC_PROT_ALL)
        for va, stub_hex, res in EXPECTED_HOOKS:
            for pg in (va & ~0xFFF, res & ~0xFFF):
                try:
                    mu.mem_map(pg, 0x1000, uc.UC_PROT_ALL)
                except uc.UcError:
                    pass
            mu.mem_write(res, bytes.fromhex(stub_hex))
        # ExcMgr resume stub returns 0x55 so we can tell bypass (0) vs passthrough (0x55)
        mu.mem_write(0x069A3D8C, bytes.fromhex("5520bde8f081"))

        mu.mem_write(MOD_BASE, code)
        mu.mem_write(self.bss, b"\x00" * self.bss_sz)

        # WidgetSystem
        mu.mem_write(WS_GET_ADDR, bytes.fromhex("00487047") + struct.pack("<I", WS_BUF))
        mu.mem_write(WS_BUF + 0x480, struct.pack("<I", 1))

        # GOT slots (pre-resolved to SET_DUR_FN)
        mu.mem_write(GOT_LIBOBJ_DUR, struct.pack("<I", SET_DUR_FN))
        mu.mem_write(GOT_VU2_DUR, struct.pack("<I", SET_DUR_FN))

        # LruBump halfwords: cmp r3, #7 (0x2b07); bls #0x1c (0xd90b)
        mu.mem_write(LRU_CMP7, struct.pack("<HH", 0x2B07, 0xD90B))

        # Strobe gate context (d003 = beq -> e00a = b)
        mu.mem_write(STROBE_GATE - 6, struct.pack("<HHHHHHH", 0xF240, 0x4351, 0x4298, 0xD003, 0xF242, 0x33E6, 0x0000))
        mu.mem_write(STROBE_GATE + 12, struct.pack("<H", 0x21AB))

        # DefInh::sm_refTbl: plant one Silent Shooting bit on feat 0x00b6 (DRO/HDR), fac 0x0a83
        cell = DEF_INH_BASE + (0x00B6 * 200 + (0x0A83 >> 5)) * 4
        mu.mem_write(cell, struct.pack("<I", 1 << (0x0A83 & 31)))

        # ShimState + BUS1 v3 with bkup_ovr_set (+104) and bkup_ovr_clear (+108)
        mu.mem_write(TC_BASE + 0x2800, struct.pack("<I", SHIM))
        mu.mem_write(SHIM, struct.pack("<15I", 0x4853324D, *([0] * 12), 0x31535542, BUS))
        mu.mem_write(BUS, struct.pack("<4I", 0x31535542, 3, 0x1FF, 0))
        mu.mem_write(STUB, b"\x70\x47\x00\xbf")
        mu.mem_write(STUB + 4, b"\x70\x47\x00\xbf")
        mu.mem_write(BUS + 104, struct.pack("<I", (STUB) | 1))
        mu.mem_write(BUS + 108, struct.pack("<I", (STUB + 4) | 1))

        self.bkup_events = []
        self.files = {
            "/proc/self/maps": (
                f"{LIBOBJ_BASE:08x}-{LIBOBJ_BASE + 0x1400000:08x} r-xp 00000000 fc:0f 1 /usr/lib/libObj.so\n"
                f"{VU2_BASE:08x}-{VU2_BASE + 0x0B90000:08x} r-xp 00000000 fc:0f 2 /usr/lib/viewUnified2.so\n"
                f"{TC_BASE:08x}-{TC_BASE + 0x4000:08x} r-xp 00000000 fc:0f 3 /usr/lib/libtestcmd.so\n"
                f"05671000-05994000 r-xp 00000000 fc:0f 4 /usr/lib/libSysDef.so\n"
            ).encode()
        }
        self.oril_page = bytearray(4096)
        struct.pack_into("<III", self.oril_page, 0, 0xEA00000A, 0x4C49524F, 4)
        struct.pack_into("<II", self.oril_page, 0xB8, 0x64588400, 0x000CA5C4)
        self.ae_page = bytearray(4096)
        struct.pack_into("<III", self.ae_page, PA_AE & 0xFFF, 2, 500, 0xCAFE0001)
        self.liro_page = bytearray(4096)
        struct.pack_into("<III", self.liro_page, PA_LIRO & 0xFFF, 3, 2000, 0xFACE0001)
        self.mapped = {}
        self.mmap_cur = MMAP_BASE
        self.fds = {}
        self.nfd = 10

        mu.hook_add(uc.UC_HOOK_INTR, self._on_intr)
        mu.hook_add(uc.UC_HOOK_CODE, self._on_code)

    def _ret(self, v=0):
        self.mu.reg_write(A.UC_ARM_REG_R0, v & 0xFFFFFFFF)
        self.mu.reg_write(A.UC_ARM_REG_PC, self.mu.reg_read(A.UC_ARM_REG_LR))

    def _cstr(self, a):
        b = bytearray()
        while (c := self.mu.mem_read(a, 1)[0]):
            b.append(c)
            a += 1
        return b.decode(errors="replace")

    def _on_code(self, mu, pc, sz, _):
        if pc == STUB:  # bkup_ovr_set(owner, id, data, len, flags)
            owner = mu.reg_read(A.UC_ARM_REG_R0)
            bkid = mu.reg_read(A.UC_ARM_REG_R1)
            dp = mu.reg_read(A.UC_ARM_REG_R2)
            ln = mu.reg_read(A.UC_ARM_REG_R3)
            self.bkup_events.append(("set", owner, bkid, bytes(mu.mem_read(dp, ln))))
            self._ret(0)
        elif pc == STUB + 4:  # bkup_ovr_clear(owner, id)
            self.bkup_events.append(("clear", mu.reg_read(A.UC_ARM_REG_R0), mu.reg_read(A.UC_ARM_REG_R1)))
            self._ret(0)

    def _sync_back(self):
        for va, pa in self.mapped.items():
            raw = bytes(self.mu.mem_read(va, 4096))
            if pa == PA_ORIL:
                self.oril_page[:] = raw
            elif pa == (PA_AE & ~0xFFF):
                self.ae_page[:] = raw
            elif pa == (PA_LIRO & ~0xFFF):
                self.liro_page[:] = raw

    def _on_intr(self, mu, intno, _):
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        r0, r1, r2, r5 = (mu.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in (0, 1, 2, 5))
        if nr == 5:
            p = self._cstr(r0)
            fd = self.nfd
            self.nfd += 1
            self.fds[fd] = [p, 0]
            mu.reg_write(A.UC_ARM_REG_R0, fd)
        elif nr == 3:
            f = self.fds.get(r0)
            d = self.files.get(f[0], b"")[f[1] : f[1] + r2] if f else b""
            if d:
                mu.mem_write(r1, d)
            if f:
                f[1] += len(d)
            mu.reg_write(A.UC_ARM_REG_R0, len(d))
        elif nr in (4, 19, 125, 0xF0002):
            mu.reg_write(A.UC_ARM_REG_R0, r2 if nr == 4 else 0)
        elif nr == 6:
            self.fds.pop(r0, None)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
        elif nr == 192:
            pa = (r5 << 12) & 0xFFFFFFFF
            va = self.mmap_cur
            self.mmap_cur += 4096
            self.mapped[va] = pa
            if pa == PA_ORIL:
                mu.mem_write(va, bytes(self.oril_page))
            elif pa == (PA_AE & ~0xFFF):
                mu.mem_write(va, bytes(self.ae_page))
            elif pa == (PA_LIRO & ~0xFFF):
                mu.mem_write(va, bytes(self.liro_page))
            mu.reg_write(A.UC_ARM_REG_R0, va)
        elif nr == 91:
            self._sync_back()
            self.mapped.pop(r0, None)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
        else:
            mu.reg_write(A.UC_ARM_REG_R0, 0)

    def call(self, addr, r0=0, r1=0, r2=0, r3=0, stack_args=()):
        mu = self.mu
        mu.reg_write(A.UC_ARM_REG_SP, STACK)
        for i, v in enumerate(stack_args):
            mu.mem_write(STACK + i * 4, struct.pack("<I", v))
        mu.reg_write(A.UC_ARM_REG_R0, r0)
        mu.reg_write(A.UC_ARM_REG_R1, r1)
        mu.reg_write(A.UC_ARM_REG_R2, r2)
        mu.reg_write(A.UC_ARM_REG_R3, r3)
        mu.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        mu.emu_start(addr | 1, STOP, count=200_000)
        self._sync_back()
        return mu.reg_read(A.UC_ARM_REG_R0)

    def u16(self, a):
        return struct.unpack("<H", self.mu.mem_read(a, 2))[0]

    def u32(self, a):
        return struct.unpack("<I", self.mu.mem_read(a, 4))[0]


class TestCameraQoLUnicorn(unittest.TestCase):
    def test_smod_contract(self):
        h = CameraQoLHarness()
        self.assertEqual(h.info.name, "Camera QoL")
        self.assertFalse(h.info.auto_on)
        self.assertTrue(h.info.has_submenu)
        self.assertEqual(h.hooks, 8)
        # RLC1 trailer precedes SMNU: header(8) + nlib*32 + nrel*4 + fnv(4)
        rlc_off = 68 + 8 * 40 + h.code_sz
        rlc_magic, nlib, nrel = struct.unpack_from("<IHH", h.raw, rlc_off)
        self.assertEqual(rlc_magic, 0x31434C52)
        self.assertEqual(nlib, 1)
        self.assertEqual(nrel, 9)
        smnu_off = rlc_off + 8 + nlib * 32 + nrel * 4 + 4
        self.assertEqual(h.raw[smnu_off + 4], 6)

    def test_all_five_subsystems_lifecycle_and_restore(self):
        h = CameraQoLHarness()
        # Pre-qol_on() race guard: silent_unlock_hook with silent_res_va == 0 must not jump to 0x0
        self.assertEqual(h.call(MOD_BASE + h.hook_entries[7], 0, 0x9983, 1, 0x9A53, stack_args=(1, 0)), 0x55)
        cell = DEF_INH_BASE + (0x00B6 * 200 + (0x0A83 >> 5)) * 4
        # ON
        self.assertEqual(h.call(MOD_BASE + h.on_off), 0)
        # 1. PerfFix: WS step 0 + GOT redirect installed + hook behavior
        self.assertEqual(h.u32(WS_BUF + 0x480), 0)
        self.assertNotEqual(h.u32(GOT_LIBOBJ_DUR), SET_DUR_FN)
        self.assertNotEqual(h.u32(GOT_VU2_DUR), SET_DUR_FN)
        h.call(MOD_BASE + h.hook_entries[0], 0x15010060, 0, 500, 150)
        self.assertEqual(h.mu.reg_read(A.UC_ARM_REG_R2), 60)
        self.assertEqual(h.mu.reg_read(A.UC_ARM_REG_R3), 25)
        h.mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 12))
        h.call(MOD_BASE + h.hook_entries[1], OBJ_BUF, 1)
        self.assertEqual(h.u32(OBJ_BUF + 0x170), 4)
        h.mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E4CCCCD))
        h.call(MOD_BASE + h.hook_entries[5], OBJ_BUF, 3, 0, 1)
        self.assertEqual(h.u32(OBJ_BUF + 0x364), 0x3F266666)
        # 2. LruBump: 16 slots (0x2b0f), live switch to 24 (0x2b17)
        self.assertEqual(h.u16(LRU_CMP7), 0x2B0F)
        h.mu.mem_write(h.bss + 2, bytes([1]))
        h.call(MOD_BASE + (h.syms["qol_cfg_changed"] & ~1), 2)
        self.assertEqual(h.u16(LRU_CMP7), 0x2B17)
        # 3. RearLcd60fps: BUS1 v3 bkup_ovr_set(0x01071489, b"\x01")
        self.assertEqual(h.bkup_events, [("set", MOD_BASE, 0x01071489, b"\x01")])
        # 4. IsoMinSS: untouched when cfg[4]=0; live 1/25600 s when cfg[4]=5
        self.assertEqual(struct.unpack_from("<III", h.ae_page, PA_AE & 0xFFF), (2, 500, 0xCAFE0001))
        h.mu.mem_write(h.bss + 4, bytes([5]))
        h.call(MOD_BASE + (h.syms["qol_cfg_changed"] & ~1), 4)
        self.assertEqual(struct.unpack_from("<III", h.ae_page, PA_AE & 0xFFF), (0, 25600, 0xCAFE0001))
        self.assertEqual(struct.unpack_from("<III", h.liro_page, PA_LIRO & 0xFFF), (0, 25600, 0xFACE0001))
        # 5. SilentShutterUnlock: DefInh bit cleared, strobe gate patched, ExcMgr bypassed
        self.assertEqual(h.u32(cell), 0)
        self.assertEqual(h.u16(STROBE_GATE), 0xE00A)
        self.assertEqual(h.call(MOD_BASE + h.hook_entries[7], 0, 0x9983, 1, 0x9A53, stack_args=(1, 0)), 0)
        # OFF restores every single subsystem cleanly
        self.assertEqual(h.call(MOD_BASE + h.off_off), 0)
        self.assertEqual(h.u32(WS_BUF + 0x480), 1)
        self.assertEqual(h.u32(GOT_LIBOBJ_DUR), SET_DUR_FN)
        self.assertEqual(h.u32(GOT_VU2_DUR), SET_DUR_FN)
        self.assertEqual(h.u16(LRU_CMP7), 0x2B07)
        self.assertEqual(h.bkup_events[-1], ("clear", MOD_BASE, 0x01071489))
        self.assertEqual(struct.unpack_from("<III", h.ae_page, PA_AE & 0xFFF), (2, 500, 0xCAFE0001))
        self.assertEqual(struct.unpack_from("<III", h.liro_page, PA_LIRO & 0xFFF), (3, 2000, 0xFACE0001))
        self.assertEqual(h.u32(cell), 1 << (0x0A83 & 31))
        self.assertEqual(h.u16(STROBE_GATE), 0xD003)
        self.assertEqual(h.call(MOD_BASE + h.hook_entries[7], 0, 0x9983, 1, 0x9A53, stack_args=(1, 0)), 0x55)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCameraQoLUnicorn)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
