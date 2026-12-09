import struct
import unittest
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_SP,
)

CODE_BASE = 0x04864000
SHM_BASE = 0x04860000
PARAM2_BASE = 0x04900000
COORD_BASE = 0x04910000
EC_DIR_BASE = 0x04920000
STACK_TOP = 0x04940000
STOP_ADDR = 0x0486FFF0

BIN_PATH = Path("artifacts/tests/liro_cc/bionz_cc_hook.bin")
SYMS_PATH = Path("artifacts/tests/liro_cc/syms.txt")

# SHM offsets (from bionz_cc_shm.h)
OFF_MAGIC = 0x00
OFF_PROTO = 0x04
OFF_MODE = 0x08
OFF_ACTIVE_BANK = 0x0C
OFF_GENERATION = 0x10
OFF_DESC = 0x14  # 28 bytes
OFF_ORIG_CAP = OFF_DESC + 28
OFF_ORIG_LIVE = OFF_ORIG_CAP + 7 * 4
OFF_ORIG_EC_DIR = OFF_ORIG_LIVE + 11 * 4
OFF_COUNTERS = OFF_ORIG_EC_DIR + 72 * 4
OFF_BANKS = OFF_COUNTERS + 8 * 4

# Bank layout
BANK_SIZE = 2132
BANK_OFF_GEN = 0
BANK_OFF_CH_MASK = 4
BANK_OFF_FLAGS = 8
BANK_OFF_PHOTO_MAT = 12
BANK_OFF_LIVE_MAT = 30
BANK_OFF_PHOTO_COEF8 = 48
BANK_OFF_LIVE_COEF8 = 64
BANK_OFF_LUT_BLEND_Y = 80
BANK_OFF_LUT_BLEND_C = 81
BANK_OFF_LUT_MODE_FLAG = 82
BANK_OFF_LUT3D = 84
BANK_OFF_EC_SUB0 = 84 + 405 * 4


def _load_syms():
    syms = {}
    for line in SYMS_PATH.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


class LiroCcHookUnicornTests(unittest.TestCase):
    def _setup_uc(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (0x04860000, 0x04900000, 0x04910000, 0x04920000, 0x04930000):
            uc.mem_map(base, 0x10000)
        uc.mem_write(CODE_BASE, BIN_PATH.read_bytes())
        uc.mem_write(STOP_ADDR, b"\x00\xbf\x00\xbf")

        # Initialize SHM header + descriptor
        uc.mem_write(SHM_BASE + OFF_MAGIC, struct.pack("<5I", 0x42434353, 1, 1, 0, 1))
        desc = struct.pack(
            "<I10HI",
            0x64,   # coord_out_ptr_off
            0x0C,   # off_lut_en
            0x0D,   # off_lut_blend_y
            0x0E,   # off_lut_blend_c
            0x0F,   # off_lut_mode_flag
            0x10,   # off_lut_bypass_hi
            0x14,   # off_lut_ptr
            0x18,   # off_lut_write_flag
            0x36,   # off_coef8
            0x50,   # off_mat3x3
            4,      # ec_dir_cnt
            EC_DIR_BASE,
        )
        uc.mem_write(SHM_BASE + OFF_DESC, desc)

        # Stock EC_DIR entries
        orig_ec = struct.pack("<4I", 0x63001000, 0x63001100, 0x63001200, 0x63001300)
        uc.mem_write(EC_DIR_BASE, orig_ec)
        uc.mem_write(SHM_BASE + OFF_ORIG_EC_DIR, orig_ec)

        # param2 -> coord_out
        uc.mem_write(PARAM2_BASE + 0x64, struct.pack("<I", COORD_BASE))
        # Stock coord_out: identity Q10 matrix, zero coef8, lut_en=0, lut_ptr=0x11223344
        stock_mat = struct.pack("<9h", 1024, 0, 0, 0, 1024, 0, 0, 0, 1024)
        uc.mem_write(COORD_BASE + 0x50, stock_mat)
        uc.mem_write(COORD_BASE + 0x36, struct.pack("<8h", *([0] * 8)))
        uc.mem_write(COORD_BASE + 0x14, struct.pack("<I", 0x11223344))
        return uc, _load_syms()

    def _call(self, uc, addr, r0, r1, r2=0):
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_R1, r1)
        uc.reg_write(UC_ARM_REG_R2, r2)
        uc.emu_start((CODE_BASE + addr) | 1, STOP_ADDR)

    def test_active_apply_mat_mul_coef8_ec_lut_and_bypass_restore(self):
        uc, syms = self._setup_uc()
        # Populate bank 0: MAT_MUL (1.5x, 1.0x, 0.5x) + coef8 + GAMMA96 + LUT3D
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_GEN, struct.pack("<3I", 1, 0x0F, 0x03))
        mat = struct.pack("<9h", 1536, 0, 0, 0, 1024, 0, 0, 0, 512)
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_LIVE_MAT, mat)
        coef8 = struct.pack("<8h", 10, 20, 30, 40, -10, -20, -30, -40)
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_LIVE_COEF8, coef8)
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_LUT_BLEND_Y, bytes([0x20, 0x18, 1]))

        # Call pre + post (live=1)
        self._call(uc, syms["bionz_cc_pre"], SHM_BASE, PARAM2_BASE)
        self._call(uc, syms["bionz_cc_post"], SHM_BASE, PARAM2_BASE, 1)

        got_mat = struct.unpack("<9h", uc.mem_read(COORD_BASE + 0x50, 18))
        self.assertEqual(got_mat, (1536, 0, 0, 0, 1024, 0, 0, 0, 512))
        got_c8 = struct.unpack("<8h", uc.mem_read(COORD_BASE + 0x36, 16))
        self.assertEqual(got_c8, (10, 20, 30, 40, -10, -20, -30, -40))
        self.assertEqual(uc.mem_read(COORD_BASE + 0x0C, 4), bytes([1, 0x20, 0x18, 1]))
        got_lut_ptr = struct.unpack("<I", uc.mem_read(COORD_BASE + 0x14, 4))[0]
        self.assertEqual(got_lut_ptr, SHM_BASE + OFF_BANKS + BANK_OFF_LUT3D)
        got_ec0 = struct.unpack("<I", uc.mem_read(EC_DIR_BASE, 4))[0]
        self.assertEqual(got_ec0, SHM_BASE + OFF_BANKS + BANK_OFF_EC_SUB0)

        # Call pre + post again WITHOUT firmware rewriting coord_out -> anti-compounding!
        self._call(uc, syms["bionz_cc_pre"], SHM_BASE, PARAM2_BASE)
        self._call(uc, syms["bionz_cc_post"], SHM_BASE, PARAM2_BASE, 1)
        got_mat2 = struct.unpack("<9h", uc.mem_read(COORD_BASE + 0x50, 18))
        self.assertEqual(got_mat2, (1536, 0, 0, 0, 1024, 0, 0, 0, 512))

        # Switch to BYPASS (mode=0) -> 3-frame counted stock restore
        uc.mem_write(SHM_BASE + OFF_MODE, struct.pack("<I", 0))
        for _ in range(3):
            self._call(uc, syms["bionz_cc_post"], SHM_BASE, PARAM2_BASE, 1)
        restored_mat = struct.unpack("<9h", uc.mem_read(COORD_BASE + 0x50, 18))
        self.assertEqual(restored_mat, (1024, 0, 0, 0, 1024, 0, 0, 0, 1024))
        restored_lut_ptr = struct.unpack("<I", uc.mem_read(COORD_BASE + 0x14, 4))[0]
        self.assertEqual(restored_lut_ptr, 0x11223344)
        restored_ec0 = struct.unpack("<I", uc.mem_read(EC_DIR_BASE, 4))[0]
        self.assertEqual(restored_ec0, 0x63001000)
        counters = struct.unpack("<8I", uc.mem_read(SHM_BASE + OFF_COUNTERS, 32))
        self.assertEqual(counters[5], 3)  # stock_restores == 3


    def test_live_thunk_0_end_to_end_dispatch(self):
        uc, syms = self._setup_uc()
        # Patch hdr_shm_vma (+0x0c) with SHM_BASE
        uc.mem_write(CODE_BASE + 0x0C, struct.pack("<I", SHM_BASE))
        # Put a tiny orig_live_fn[0] stub at 0x0486F000: movw r0, #0x1234; bx lr
        orig_fn = 0x0486F000
        uc.mem_write(orig_fn, bytes([0x41, 0xF2, 0x34, 0x20, 0x70, 0x47]))
        uc.mem_write(SHM_BASE + OFF_ORIG_LIVE, struct.pack("<I", orig_fn | 1))

        # Populate bank 0 with coef8 + matrix replace
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_GEN, struct.pack("<3I", 1, 0x03, 0x00))
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_LIVE_MAT, struct.pack("<9h", 900, 0, 0, 0, 1024, 0, 0, 0, 1100))
        uc.mem_write(SHM_BASE + OFF_BANKS + BANK_OFF_LIVE_COEF8, struct.pack("<8h", 50, 60, 70, 80, -50, -60, -70, -80))

        self._call(uc, syms["live_thunk_0"], 0xDEADBEEF, PARAM2_BASE)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0x1234)
        self.assertEqual(struct.unpack("<9h", uc.mem_read(COORD_BASE + 0x50, 18)), (900, 0, 0, 0, 1024, 0, 0, 0, 1100))
        self.assertEqual(struct.unpack("<8h", uc.mem_read(COORD_BASE + 0x36, 16)), (50, 60, 70, 80, -50, -60, -70, -80))


if __name__ == "__main__":
    unittest.main()
