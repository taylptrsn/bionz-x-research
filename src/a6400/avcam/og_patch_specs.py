"""Deterministic ``ram_patch_ctl`` RAM patch ``.spec`` generator and stock-byte verifier.

Targets physical camera ``ILCE-6400`` 2.00 ``av-cam.bin`` (SHA-256
``dd8f8d0cc74ad4b70100e5728cf8b159b5155e7fb50eaf1147b99c9054740209``, ORIL VA base
``0x635C6000``, physical RAM ``PA = VA - 0x60000000``).

All generated ``.spec`` files conform to ``tools/native_camera/ram_patch_ctl.c``
syntax (``ORIL``, ``U16``, ``U32``, ``BYTES``, max 512 sites, < 64 KiB).
"""
from __future__ import annotations

from dataclasses import dataclass
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
from typing import Dict, Iterable, List, Literal, Optional, Sequence, Tuple

from project_paths import PROJECT_ROOT
from src.a6400.avcam import og_sensor_mode_state as sms

AVCAM_ORIL_BASE = 0x635C6000
AVCAM_PHYS_BASE = 0x035C6000
AVCAM_PHYS_DELTA = 0x60000000
AVCAM_SIZE = 16_803_048
AVCAM_SHA256 = "dd8f8d0cc74ad4b70100e5728cf8b159b5155e7fb50eaf1147b99c9054740209"
ORIL_MAGIC_0 = 0xEA00000A
ORIL_MAGIC_1 = 0x4C49524F
ORIL_VERSION = 0x00000004
ORIL_DATA_VA = 0x644F1000
ORIL_DATA_SZ = 0x000D0798

RAM_PATCH_MAX_SITES = 512
RAM_PATCH_MAX_BYTES = 32
RAM_PATCH_SPEC_BUF_SIZE = 65536

# dd8f8d0c VAs for Patch B (6K Full-Gate 6000x4000)
FE_REC_0A_VA = 0x63E14E94
FE_REC_19_VA = 0x63E15E54
FE_BASE_HEIGHT = 3392
FE_SCALE_BASE_20E = 5818

FE_OFFSETS_PLUS_DY: Tuple[int, ...] = (
    0x002, 0x00A, 0x012, 0x016, 0x01E, 0x026, 0x02A, 0x032, 0x03A, 0x03E,
    0x046, 0x04E, 0x082, 0x08A, 0x092, 0x0AA, 0x0B2, 0x0BA, 0x0BE, 0x0C6,
    0x0CE, 0x0FA, 0x108, 0x114, 0x11C, 0x144, 0x14C, 0x154, 0x15C, 0x160,
    0x190, 0x198, 0x1A0, 0x1A8, 0x1B0, 0x1B8, 0x1BC, 0x1C0, 0x1C4, 0x1CC,
    0x1D4, 0x202, 0x206, 0x218, 0x220, 0x228, 0x22C, 0x230, 0x242, 0x3B8,
    0x3C0, 0x3C8, 0x3CC, 0x3E6, 0x3F4, 0x3FC, 0x404, 0x408, 0x40C, 0x426,
    0x432,
)
FE_OFFSETS_PLUS_HALF_DY: Tuple[int, ...] = (0x1E4, 0x1EC)
FE_OFFSETS_PLUS_QUARTER_DY: Tuple[int, ...] = (0x250, 0x254)
FE_OFFSET_SCALED = 0x20E
FE_ALL_OFFSETS: Tuple[int, ...] = (
    FE_OFFSETS_PLUS_DY + FE_OFFSETS_PLUS_HALF_DY + FE_OFFSETS_PLUS_QUARTER_DY + (FE_OFFSET_SCALED,)
)

RCV_DESC_FIELDS: Tuple[Tuple[int, int, str], ...] = (
    (0x63E19754, 3396, "rcv_a_ysize"),
    (0x63E19768, 3392, "rcv_a_fe_h"),
    (0x63E19794, 3396, "rcv_b_ysize"),
    (0x63E19798, 3376, "rcv_b_vact"),
    (0x63E197AA, 3392, "rcv_b_fe_h"),
    (0x63E197B0, 3447, "rcv_b_vtot"),
)

REGLIST_VA = sms.ADDRESS_PINS["table_reglist_1"].va_dd8f8d0c
REGLIST_ROW_STRIDE = sms.REGLIST_ROW_STRIDE
REGLIST_COL_4K = 11
REGLIST_COL11_Y_ROWS: Tuple[Tuple[int, int, str], ...] = (
    (10, 0x000A, "Y_START_LO"),
    (11, 0x000B, "Y_START_HI"),
    (12, 0x000C, "Y_SIZE_LO"),
    (13, 0x000D, "Y_SIZE_HI"),
)

TIMING_NTSC_VA = sms.ADDRESS_PINS["table_timing_ntsc"].va_dd8f8d0c
TIMING_PAL_VA = sms.ADDRESS_PINS["table_timing_pal"].va_dd8f8d0c
TIMING_ROM_STRIDE = 24
SIZE_ROWS_VA = sms.ADDRESS_PINS["table_size_rows"].va_dd8f8d0c
SIZE_ROWS_STRIDE = 0x4C
SIZE_ROWS_VACTIVE_OFF = 0x3C

RT_T14_VA = sms.BSS_INDICATORS["rt_t14"].va_dd8f8d0c
RT_T14_STRIDE = 0x78
RT_T14_H1_OFF = 0x08
RT_T14_V1_OFF = 0x0C
RT_T14_VACTIVE_OFF = 0x50
RT_T14_H2_OFF = 0x68
RT_T14_V2_OFF = 0x6C

SELE_GUARD_VA = sms.ADDRESS_PINS["s_ele_refresh_guard"].va_dd8f8d0c  # 0x63907870

PATCH_B_DY = 624
PATCH_B_Y_START = 30
PATCH_B_Y_SIZE = 4020
PATCH_B_TIMING_HV = {
    16: ((862, 1740), (731, 2052)),  # Mode 16 (0x1F) 24p
    17: ((827, 1740), (701, 2052)),  # Mode 17 (0x89) 25p
}

# dd8f8d0c VAs for Patch A (Anamorphic 3:2 in 1920x1080 via Mode 10 drive_key=0x44)
PATCH_A_DRIVE_KEY_SITES: Tuple[Tuple[int, int, str], ...] = (
    (0x63909E1C, 0x2007, "GetInfo_MainLsi 24p HD drive_key A 0x07 -> 0x44"),
    (0x63909E30, 0x2007, "GetInfo_MainLsi 24p HD drive_key B 0x07 -> 0x44"),
    (0x63909E74, 0x2007, "GetInfo_MainLsi 24p HD drive_key fallback 0x07 -> 0x44"),
    (0x63909F10, 0x2005, "GetInfo_MainLsi 25p HD drive_key A 0x05 -> 0x44"),
    (0x63909F24, 0x2005, "GetInfo_MainLsi 25p HD drive_key B 0x05 -> 0x44"),
    (0x63909FA6, 0x2005, "GetInfo_MainLsi 25p HD drive_key C 0x05 -> 0x44"),
    (0x63D4DA98, 0x2005, "GetInfo_MainLsi 30p/60p HD drive_key A 0x05 -> 0x44"),
    (0x63D4DAAC, 0x2005, "GetInfo_MainLsi 30p/60p HD drive_key B 0x05 -> 0x44"),
    (0x63D4DAC8, 0x2005, "GetInfo_MainLsi 30p/60p HD drive_key fallback 0x05 -> 0x44"),
)
PATCH_A_ASPECT_CALLER_SITES: Tuple[Tuple[int, str], ...] = (
    (0x6376F4F2, "0x6376F30C -> ExlHelper_CalcCrop movs r1, #1 -> #0 (3:2)"),
    (0x63CE28AE, "0x63CE279A -> ExlHelper_CalcCrop movs r1, #1 -> #0 (3:2)"),
)
CAMCORE_0X44_BASE_VA = 0x63E14414
CAMCORE_0X44_STOCK_3C_50 = struct.pack("<10H", 1616, 1192, 0, 0, 1616, 1192, 6, 2, 1600, 1188)
CAMCORE_0X44_STOCK_6C_80_94 = struct.pack("<10H", 1632, 1192, 8, 0, 1616, 1192, 14, 2, 1600, 1188)
CAMCORE_0X44_STOCK_D0 = struct.pack("<8H", 1600, 1188, 400, 297, 0, 0, 400, 297)
CAMCORE_0X44_UNCROP_3C_50 = struct.pack("<10H", 2008, 1336, 0, 0, 2008, 1336, 4, 2, 1996, 1332)
CAMCORE_0X44_UNCROP_6C_80_94 = struct.pack("<10H", 2024, 1336, 8, 0, 2008, 1336, 12, 2, 1996, 1332)
CAMCORE_0X44_UNCROP_D0 = struct.pack("<8H", 1996, 1332, 499, 333, 0, 0, 499, 333)
CAMCORE_0X44_MAX_IN_VA = 0x63E146A4
CAMCORE_0X44_ASPECT_VA = 0x63E14704
CAMCORE_OUTPUT_ASPECT_OFF = 0x2F0
EXL_CALC_CROP_ASPECT_CALLER_SITES = PATCH_A_ASPECT_CALLER_SITES

PATCH_A_EXTRA_24P_DRIVE_KEY_SITES: Tuple[Tuple[int, int, str], ...] = (
    (0x63909E1A, 0x206D, "GetInfo_MainLsi 24p HD drive_key 0x6D -> 0x44"),
    (0x63909E2E, 0x206E, "GetInfo_MainLsi 24p HD drive_key 0x6E -> 0x44"),
    (0x63909E50, 0x203B, "GetInfo_MainLsi 24p HD drive_key 0x3B -> 0x44"),
    (0x63909E54, 0x203C, "GetInfo_MainLsi 24p HD drive_key 0x3C -> 0x44"),
    (0x63909E58, 0x2019, "GetInfo_MainLsi 24p HD drive_key 0x19 -> 0x44"),
    (0x63909E5C, 0x2033, "GetInfo_MainLsi 24p HD drive_key 0x33 -> 0x44"),
)
SYNCRCCALC_NOCROP_VA = 0x6392F93E
SYNCRCCALC_NOCROP_STOCK = 0xD01E
SYNCRCCALC_NOCROP_PATCHED = 0xBF00

# Tier 2 (4K 5.1K-Safe): 1-site post-RSZ6K SyncRCCalc tbb[0] 3:2 horizontal crop
# (6000x3376 -> 5063x3376 -> 3840x2160 + tkhd 3840x2560; 0 bytes changed in fe_rec_0a/fe_rec_19).
# Redirects SyncRCCalc aspect switch case 0 (16:9) -> case 2 (3:2) so RC0_H/RC1_H compute exact
# 3:2 crop (h_step=3521, v_step=5818, 0.000000 px L/R seam error, Lost CAMOUT_V == 0).
# See docs/avcam-map/og-4k-camcore-3to2-spec.md.
SYNCRCCALC_TBB_4K_3TO2_VA = 0x6392F5AA
SYNCRCCALC_TBB_4K_3TO2_STOCK = 0x1612
SYNCRCCALC_TBB_4K_3TO2_PATCHED = 0x160C

# Patch B v4 DFE register-list value sites (dd8f8d0c VAs, 32 x U32).
# Fixes physical 6K Full-Gate VBLANK@3402 / frame-wrap@3462 caused by unpatched
# 4K 24p/25p DFE sub-tables (DrvSGC1, Ifmt0, Ifmt1, DFE_D6, DFE_70).
# See docs/avcam-map/og-6k-vmax-spec.md.
PATCH_B_V4_DFE_SITES: Tuple[Tuple[str, int, int, int, str], ...] = (
    # DrvSGC1 (3 sites, base 0x63E202E8)
    ("dfe_drvsgc1", 0x63E202FC, 0x00000D8A, 0x00000FFA, "DrvSGC1 0xFC0A1224: 3466 -> 4090"),
    ("dfe_drvsgc1", 0x63E2032C, 0x02F80D8A, 0x02F80FFA, "DrvSGC1 0xFC0A1244: 3466 -> 4090"),
    ("dfe_drvsgc1", 0x63E2035C, 0x02F80D88, 0x02F80FF8, "DrvSGC1 0xFC0A125C: 3464 -> 4088"),
    # Ifmt0 (11 sites, base 0x63E1FDF0)
    ("dfe_ifmt0", 0x63E1FE0C, 0x064F0D7B, 0x064F0FEB, "Ifmt0 0xFC0A1320: 3451 -> 4075"),
    ("dfe_ifmt0", 0x63E1FE44, 0x05F50D7B, 0x05F50FEB, "Ifmt0 0xFC0A1344: 3451 -> 4075"),
    ("dfe_ifmt0", 0x63E1FE64, 0x05F40D7B, 0x05F40FEB, "Ifmt0 0xFC0A1354: 3451 -> 4075"),
    ("dfe_ifmt0", 0x63E1FE74, 0x05F50D73, 0x05F50FE3, "Ifmt0 0xFC0A135C: 3443 -> 4067"),
    ("dfe_ifmt0", 0x63E1FEB4, 0x05F00D73, 0x05F00FE3, "Ifmt0 0xFC0A137C: 3443 -> 4067"),
    ("dfe_ifmt0", 0x63E1FF34, 0x0D7B0000, 0x0FEB0000, "Ifmt0 0xFC0A13BC: 3451 -> 4075"),
    ("dfe_ifmt0", 0x63E1FF84, 0x013C0101, 0x00040101, "Ifmt0 0xFC0A1C14: Y_START-26 316 -> 4"),
    ("dfe_ifmt0", 0x63E1FF94, 0x0D430000, 0x0FB30000, "Ifmt0 0xFC0A1C20: active V-end 3395 -> 4019"),
    ("dfe_ifmt0", 0x63E1FFC4, 0x0D430000, 0x0FB30000, "Ifmt0 0xFC0A1C44: active V-end 3395 -> 4019"),
    ("dfe_ifmt0", 0x63E1FFE4, 0x0D7B0030, 0x0FEB0030, "Ifmt0 0xFC0A1C50: 3451 -> 4075"),
    ("dfe_ifmt0", 0x63E2002C, 0x0D7B0030, 0x0FEB0030, "Ifmt0 0xFC0A1C74: 3451 -> 4075"),
    # Ifmt1 (13 sites, base 0x63E1E0FC)
    ("dfe_ifmt1", 0x63E1E110, 0x064E0D7B, 0x064E0FEB, "Ifmt1 0xFC0A1420: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E128, 0x05EF0D7B, 0x05EF0FEB, "Ifmt1 0xFC0A1434: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E138, 0x05EF0D76, 0x05EF0FE6, "Ifmt1 0xFC0A143C: 3446 -> 4070"),
    ("dfe_ifmt1", 0x63E1E168, 0x05EF0D73, 0x05EF0FE3, "Ifmt1 0xFC0A1454: 3443 -> 4067"),
    ("dfe_ifmt1", 0x63E1E1B0, 0x013C0101, 0x00040101, "Ifmt1 0xFC0A1D14: Y_START-26 316 -> 4"),
    ("dfe_ifmt1", 0x63E1E1B8, 0x0D7B0000, 0x0FEB0000, "Ifmt1 0xFC0A1D20: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E1E8, 0x0D430000, 0x0FB30000, "Ifmt1 0xFC0A1D44: active V-end 3395 -> 4019"),
    ("dfe_ifmt1", 0x63E1E200, 0x0D7B0000, 0x0FEB0000, "Ifmt1 0xFC0A1D50: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E230, 0x0D430000, 0x0FB30000, "Ifmt1 0xFC0A1D74: active V-end 3395 -> 4019"),
    ("dfe_ifmt1", 0x63E1E270, 0x0D7B0000, 0x0FEB0000, "Ifmt1 0xFC0A1E74: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E298, 0x05EF0D43, 0x05EF0FB3, "Ifmt1 0xFC0A1E88: active V-end 3395 -> 4019"),
    ("dfe_ifmt1", 0x63E1E2A8, 0x0D7B0000, 0x0FEB0000, "Ifmt1 0xFC0A1E90: 3451 -> 4075"),
    ("dfe_ifmt1", 0x63E1E320, 0x05EF0D43, 0x05EF0FB3, "Ifmt1 0xFC0A1ECC: active V-end 3395 -> 4019"),
    # DFE_D6 (4 sites, base 0x63E1EB40)
    ("dfe_d6", 0x63E1EB54, 0x05F00D76, 0x05F00FE6, "DFE_D6 0xFC0AD620: 3446 -> 4070"),
    ("dfe_d6", 0x63E1EB64, 0x05EF0D76, 0x05EF0FE6, "DFE_D6 0xFC0AD62C: 3446 -> 4070"),
    ("dfe_d6", 0x63E1EB74, 0x3FFE0D74, 0x3FFE0FE4, "DFE_D6 0xFC0AD63C: 3444 -> 4068"),
    ("dfe_d6", 0x63E1EBD4, 0x0009FE4F, 0x000BCD6F, "DFE_D6 0xFC0AD314: 190*3447-3 -> 190*4071-3"),
    # DFE_70 (1 site, base 0x63E1EE14)
    ("dfe_70", 0x63E1EE30, 0x0027F060, 0x002F2CE0, "DFE_70 0xFC0A7018: 760*3444 -> 760*4068"),
)

# Rear LCD & EVF 3:2 Desqueeze sites in VphCalcPanelAutoAspectBars (dd8f8d0c VAs, 2 x U16).
# See docs/avcam-map/og-lcd-desqueeze-spec.md.
LCD_DESQUEEZE_SITES: Tuple[Tuple[int, int, int, str], ...] = (
    (
        0x63D86E2C,
        0xD007,
        0xD005,
        "vph_lcd_169_to_32: beq LCD_169 -> beq LCD_32 (540x480, hbar 25,25)",
    ),
    (
        0x63D86E46,
        0xD003,
        0xD005,
        "vph_evf_169_to_32: beq EVF_169 -> beq EVF_32 (EVF 1024x682, 4:3 640x428)",
    ),
)

# Mode 10 PAL 25p lockstep timing (660x2180 -> 600x2400 = 1,440,000 exact 25.000p)
MODE10_PAL_25P_STOCK_HV: Tuple[int, int] = (660, 2180)
MODE10_PAL_25P_PATCHED_HV: Tuple[int, int] = (600, 2400)

# Unified OpenGate v4 group mask bits (bitmask of OG_GRP_* flags)
OG_GRP_4K_6K = 1 << 0            # Tier 1: 4K 6K-FullGate (Patch B v4, 209 sites with DFE + SyncRCCalc)
OG_GRP_4K_5K1 = 1 << 1           # Tier 2: 4K 5.1K-Safe (1-site post-RSZ6K SyncRCCalc tbb[0] 3:2 crop, 0 FE bytes)
OG_GRP_HD_M10_CORE = 1 << 2      # Tier 3: HD M10 drive-key exits (all 9 24p + 25p + 30p/60p) + S-Ele guard
OG_GRP_HD_M10_UNCROP = 1 << 3    # Tier 3: Patch A v4 CamCore 0x44 uncrop + ExlHelper aspect + col 12 Y_START/Y_SIZE
OG_GRP_HD_M10_24P_TIME = 1 << 4  # Tier 3: Mode 10 24p lockstep timing (TIMING_NTSC[10] + rt_t14[10] 1820->2275)
OG_GRP_HD_SYNCRCCALC = 1 << 5    # Tier 3 optional: SyncRCCalc full-frame no-crop bypass (0xD01E -> 0xBF00)
OG_GRP_HD_M10_25P_TIME = 1 << 6  # Tier 3: Mode 10 PAL 25p lockstep timing (TIMING_PAL[10] + rt_t14[10] 660x2180->600x2400)
OG_GRP_LCD_DESQUEEZE = 1 << 7    # Display: Rear LCD & EVF 3:2 LiveView desqueeze (VphCalcPanelAutoAspectBars, 2 sites)
OG_GRP_ALL = (
    OG_GRP_4K_6K
    | OG_GRP_4K_5K1
    | OG_GRP_HD_M10_CORE
    | OG_GRP_HD_M10_UNCROP
    | OG_GRP_HD_M10_24P_TIME
    | OG_GRP_HD_SYNCRCCALC
    | OG_GRP_HD_M10_25P_TIME
    | OG_GRP_LCD_DESQUEEZE
)

LIBMPR_REF_BASE = 0x07144000
LIBMPR_TKHD_PROLOGUE_HEX = "2de9f04fb7b004af4ff00008"
LIBMPR_TKHD_PROLOGUE_BYTES = bytes.fromhex(LIBMPR_TKHD_PROLOGUE_HEX)

SiteKind = Literal["U8", "U16", "U32", "BYTES"]


@dataclass(frozen=True)
class TargetPin:
    """Pinned firmware identity for deterministic OpenGate v3 C-header generation."""

    name: str
    description: str
    avcam_build_id: str
    avcam_sha256: str
    avcam_size: int
    oril_pa: int
    oril_data_va: int
    oril_data_sz: int
    libmpr_sha256: str
    libmpr_ref_base: int
    libmpr_tkhd_hook_off: int
    libmpr_tkhd_hook_va: int
    libmpr_tkhd_ret_va: int
    libmpr_tkhd_prologue: str
    avcam_rel_path: Path
    libmpr_rel_path: Path


TARGET_PINS: Dict[str, TargetPin] = {
    "ilce_6400": TargetPin(
        name="ilce_6400",
        description="ILCE-6400 2.00 captured camera (8.2.6.0)",
        avcam_build_id="dd8f8d0c",
        avcam_sha256=AVCAM_SHA256,
        avcam_size=AVCAM_SIZE,
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        libmpr_sha256="bb31351cbd546d88e8ff9bef006db75bd1dabfe3d2f67f359f04155cff9ab8af",
        libmpr_ref_base=LIBMPR_REF_BASE,
        libmpr_tkhd_hook_off=0x00827B24,
        libmpr_tkhd_hook_va=LIBMPR_REF_BASE + 0x00827B24,
        libmpr_tkhd_ret_va=LIBMPR_REF_BASE + 0x00827B24 + 12 + 1,
        libmpr_tkhd_prologue=LIBMPR_TKHD_PROLOGUE_HEX,
        avcam_rel_path=Path("artifacts") / "hardware" / "av-cam-camera-original.bin",
        libmpr_rel_path=Path("artifacts") / "dumps" / "a6400-live-lib" / "libmpr.so",
    ),
    "ilce_6400_8257": TargetPin(
        name="ilce_6400_8257",
        description="ILCE-6400 2.00 retail / QEMU (8.2.5.7)",
        avcam_build_id="90d515cf",
        avcam_sha256="90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e",
        avcam_size=16_674_456,
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=0x644D3380,
        oril_data_sz=0x000CEE64,
        libmpr_sha256="40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12",
        libmpr_ref_base=LIBMPR_REF_BASE,
        libmpr_tkhd_hook_off=0x00836FA4,
        libmpr_tkhd_hook_va=LIBMPR_REF_BASE + 0x00836FA4,
        libmpr_tkhd_ret_va=LIBMPR_REF_BASE + 0x00836FA4 + 12 + 1,
        libmpr_tkhd_prologue=LIBMPR_TKHD_PROLOGUE_HEX,
        avcam_rel_path=Path("artifacts") / "qemu-a6400" / "capture-20261117" / "run" / "av-cam.bin",
        libmpr_rel_path=(
            Path("firmware")
            / "extracted_a6400"
            / "firmware.tar_unpacked"
            / "0700_part_image"
            / "dev"
            / "nflasha15_unpacked"
            / "lib"
            / "libmpr.so"
        ),
    ),
    "ilce_7c_203": TargetPin(
        name="ilce_7c_203",
        description="ILCE-7C FW 2.03 (8.2.7.6, IMX410) Tier A 5.1K 3:2 + LCD/EVF desqueeze",
        avcam_build_id="0c77df57",
        avcam_sha256="0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9",
        avcam_size=17_398_676,
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=0x64588400,
        oril_data_sz=0x000CA5C4,
        libmpr_sha256="1ea528de5f459ea96a29b76bdb0fb5e3154d92fcad9f703b8d64510e6205b3b2",
        libmpr_ref_base=LIBMPR_REF_BASE,
        libmpr_tkhd_hook_off=0x0085D2C4,
        libmpr_tkhd_hook_va=LIBMPR_REF_BASE + 0x0085D2C4,
        libmpr_tkhd_ret_va=LIBMPR_REF_BASE + 0x0085D2C4 + 12 + 1,
        libmpr_tkhd_prologue=LIBMPR_TKHD_PROLOGUE_HEX,
        avcam_rel_path=Path("artifacts") / "ilce7c-203" / "av-cam.bin",
        libmpr_rel_path=Path("artifacts") / "ilce7c-203" / "libmpr.so",
    ),
}


@dataclass(frozen=True)
class UnifiedPatchEntry:
    """Single scalar entry in the generated OpenGate v3 C patch table."""

    pa: int
    stock: int
    patched: int
    width: int
    optional: int
    group_mask: int
    note: str = ""

    @property
    def va(self) -> int:
        return self.pa + AVCAM_PHYS_DELTA


@dataclass(frozen=True)
class PatchSite:
    """Single ``ram_patch_ctl`` patch directive."""

    group: str
    kind: SiteKind
    va: int
    stock: bytes
    patched: bytes
    note: str = ""
    is_bss: bool = False

    @property
    def pa(self) -> int:
        return self.va - AVCAM_PHYS_DELTA

    @property
    def file_offset(self) -> int:
        return self.va - AVCAM_ORIL_BASE

    def format_directive(self) -> str:
        """Render as a ``ram_patch_ctl`` directive line."""
        if self.kind == "U16":
            st = struct.unpack("<H", self.stock)[0]
            pt = struct.unpack("<H", self.patched)[0]
            return f"U16 0x{self.pa:08x} 0x{st:04x} 0x{pt:04x}"
        if self.kind == "U32":
            st = struct.unpack("<I", self.stock)[0]
            pt = struct.unpack("<I", self.patched)[0]
            return f"U32 0x{self.pa:08x} 0x{st:08x} 0x{pt:08x}"
        return f"BYTES 0x{self.pa:08x} {self.stock.hex()} {self.patched.hex()}"


@dataclass(frozen=True)
class PatchSpec:
    """Complete declarative ``ram_patch_ctl`` patch specification."""

    name: str
    description: str
    oril_pa: int
    oril_data_va: int
    oril_data_sz: int
    sites: Tuple[PatchSite, ...]


def _resolve_repo_path(rel_path: Path, env_var: Optional[str] = None) -> Path:
    """Resolve a repository-relative path across main checkout or git worktrees."""
    if env_var:
        env_path = os.environ.get(env_var)
        if env_path:
            p = Path(env_path)
            if p.exists():
                return p

    direct = PROJECT_ROOT / rel_path
    if direct.exists():
        return direct

    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(PROJECT_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            common = Path(out)
            if not common.is_absolute():
                common = (PROJECT_ROOT / common).resolve()
            candidate = common.parent / rel_path
            if candidate.exists():
                return candidate
    except (OSError, subprocess.CalledProcessError):
        pass

    hint = f" (set {env_var} if outside repo)" if env_var else ""
    raise FileNotFoundError(f"Could not locate {rel_path}{hint}")


def resolve_dd8f8d0c_path() -> Path:
    """Locate ``artifacts/hardware/av-cam-camera-original.bin`` across main or worktree checkouts."""
    return _resolve_repo_path(
        Path("artifacts") / "hardware" / "av-cam-camera-original.bin",
        env_var="A6400_AVCAM_DD8F8D0C",
    )


def resolve_target_avcam_path(target: str) -> Path:
    """Locate the pinned ``av-cam.bin`` image for ``target``."""
    pin = get_target_pin(target)
    env_var = "A6400_AVCAM_DD8F8D0C" if target == "ilce_6400" else "A6400_AVCAM_90D515CF"
    return _resolve_repo_path(pin.avcam_rel_path, env_var=env_var)


def resolve_target_libmpr_path(target: str) -> Path:
    """Locate the pinned ``libmpr.so`` binary for ``target``."""
    pin = get_target_pin(target)
    return _resolve_repo_path(pin.libmpr_rel_path)


def get_target_pin(target: str) -> TargetPin:
    """Return pinned firmware identity for ``target`` (fail-closed on unknown targets)."""
    if target not in TARGET_PINS:
        supported = ", ".join(sorted(TARGET_PINS))
        raise ValueError(f"Unsupported target {target!r} (supported: {supported})")
    return TARGET_PINS[target]


def verify_oril_for_target(image: bytes, target: str) -> None:
    """Verify ``image`` matches the pinned SHA-256, size, and ORIL header for ``target``."""
    pin = get_target_pin(target)
    if len(image) != pin.avcam_size:
        raise ValueError(f"{target}: unexpected av-cam.bin size: {len(image)} != {pin.avcam_size}")
    digest = hashlib.sha256(image).hexdigest()
    if digest != pin.avcam_sha256:
        raise ValueError(f"{target}: av-cam.bin SHA-256 mismatch: {digest} != {pin.avcam_sha256}")
    m0, m1, ver = struct.unpack_from("<III", image, 0x00)
    if (m0, m1, ver) != (ORIL_MAGIC_0, ORIL_MAGIC_1, ORIL_VERSION):
        raise ValueError(f"{target}: unexpected ORIL header: ({m0:#x}, {m1:#x}, {ver:#x})")
    _zero, data_va, data_sz = struct.unpack_from("<III", image, 0xB4)
    if (data_va, data_sz) != (pin.oril_data_va, pin.oril_data_sz):
        raise ValueError(
            f"{target}: unexpected ORIL data identity: ({data_va:#x}, {data_sz:#x}) != "
            f"({pin.oril_data_va:#x}, {pin.oril_data_sz:#x})"
        )


def verify_libmpr_for_target(libmpr_bytes: bytes, target: str) -> None:
    """Verify ``libmpr.so`` SHA-256 and 12-byte ``tkhd`` serializer prologue for ``target``."""
    pin = get_target_pin(target)
    digest = hashlib.sha256(libmpr_bytes).hexdigest()
    if digest != pin.libmpr_sha256:
        raise ValueError(f"{target}: libmpr.so SHA-256 mismatch: {digest} != {pin.libmpr_sha256}")
    off = pin.libmpr_tkhd_hook_off
    expected = bytes.fromhex(pin.libmpr_tkhd_prologue)
    actual = libmpr_bytes[off : off + len(expected)]
    if actual != expected:
        raise ValueError(
            f"{target}: libmpr.so prologue mismatch at +0x{off:06x}: "
            f"got {actual.hex()}, expected {expected.hex()}"
        )


def verify_oril_dd8f8d0c(image: bytes) -> None:
    """Verify ``image`` matches ``dd8f8d0c...`` and its ORIL header identity."""
    verify_oril_for_target(image, "ilce_6400")


def _compute_fe_value(offset: int, stock_val: int, dy: int) -> int:
    if offset in FE_OFFSETS_PLUS_DY:
        return stock_val + dy
    if offset in FE_OFFSETS_PLUS_HALF_DY:
        return stock_val + (dy // 2)
    if offset in FE_OFFSETS_PLUS_QUARTER_DY:
        return stock_val + (dy // 4)
    if offset == FE_OFFSET_SCALED:
        return round(FE_SCALE_BASE_20E * (FE_BASE_HEIGHT + dy) / FE_BASE_HEIGHT)
    raise KeyError(f"Unsupported FE offset {offset:#x}")


def _reglist_col_va(row_idx: int, col: int) -> int:
    return REGLIST_VA + row_idx * REGLIST_ROW_STRIDE + 4 + col


def build_patch_b_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Patch B (6K Full-Gate ``6000x4000``) ``ram_patch_ctl`` spec for ``dd8f8d0c``."""
    verify_oril_dd8f8d0c(image)
    sites: List[PatchSite] = []

    # 1. IMX284 col 11 reg 0x0001: 0x41 -> 0x40 (clear 16:9 vertical window clamp)
    reg01_va = _reglist_col_va(1, REGLIST_COL_4K)
    sites.append(
        PatchSite(
            group="imx284_reglist",
            kind="BYTES",
            va=reg01_va,
            stock=bytes([0x41]),
            patched=bytes([0x40]),
            note="col 11 row 1 reg 0x0001: 0x41 (16:9 clamp) -> 0x40 (full-gate 3:2)",
        )
    )

    # 2. IMX284 col 11 rows 10..13: Y_START=30 (0x001E), Y_SIZE=4020 (0x0FB4)
    y_old = {
        0x000A: 342 & 0xFF,
        0x000B: (342 >> 8) & 0xFF,
        0x000C: 3396 & 0xFF,
        0x000D: (3396 >> 8) & 0xFF,
    }
    y_new = {
        0x000A: PATCH_B_Y_START & 0xFF,
        0x000B: (PATCH_B_Y_START >> 8) & 0xFF,
        0x000C: PATCH_B_Y_SIZE & 0xFF,
        0x000D: (PATCH_B_Y_SIZE >> 8) & 0xFF,
    }
    for row_idx, reg_id, label in REGLIST_COL11_Y_ROWS:
        sites.append(
            PatchSite(
                group="imx284_reglist",
                kind="BYTES",
                va=_reglist_col_va(row_idx, REGLIST_COL_4K),
                stock=bytes([y_old[reg_id]]),
                patched=bytes([y_new[reg_id]]),
                note=f"col 11 row {row_idx} reg {reg_id:#06x} {label}",
            )
        )

    # 3. FE[6] (fe_rec_0a) and FE[9] (fe_rec_19) 66 vertical offsets each (+624 -> 4016 active)
    for rec_name, rec_va in (("fe_rec_0a", FE_REC_0A_VA), ("fe_rec_19", FE_REC_19_VA)):
        base_off = rec_va - AVCAM_ORIL_BASE
        for off in FE_ALL_OFFSETS:
            stock_val = struct.unpack_from("<H", image, base_off + off)[0]
            new_val = _compute_fe_value(off, stock_val, PATCH_B_DY)
            sites.append(
                PatchSite(
                    group=rec_name,
                    kind="U16",
                    va=rec_va + off,
                    stock=struct.pack("<H", stock_val),
                    patched=struct.pack("<H", new_val),
                    note=f"{rec_name}+0x{off:03x}: {stock_val} -> {new_val}",
                )
            )

    # 4. size_rows[16, 17]+0x3C v_active: 3376 -> 4000
    for mode_idx in (16, 17):
        va = SIZE_ROWS_VA + mode_idx * SIZE_ROWS_STRIDE + SIZE_ROWS_VACTIVE_OFF
        sites.append(
            PatchSite(
                group="size_rows",
                kind="U32",
                va=va,
                stock=struct.pack("<I", 3376),
                patched=struct.pack("<I", 4000),
                note=f"size_rows[{mode_idx}]+0x3C v_active: 3376 -> 4000",
            )
        )

    # 5. rcv_desc (6 halfwords +624)
    for va, stock_val, label in RCV_DESC_FIELDS:
        sites.append(
            PatchSite(
                group="rcv_desc",
                kind="U16",
                va=va,
                stock=struct.pack("<H", stock_val),
                patched=struct.pack("<H", stock_val + PATCH_B_DY),
                note=f"{label}: {stock_val} -> {stock_val + PATCH_B_DY}",
            )
        )

    # 6. Lockstep timing in TIMING_NTSC and TIMING_PAL (hv1 and hv2 for modes 16, 17)
    for tv_name, table_va in (("timing_ntsc", TIMING_NTSC_VA), ("timing_pal", TIMING_PAL_VA)):
        for mode_idx in (16, 17):
            (h0, v0), (h1, v1) = PATCH_B_TIMING_HV[mode_idx]
            row_va = table_va + mode_idx * TIMING_ROM_STRIDE
            for slot_off, slot_name in ((0x00, "hv1"), (0x0C, "hv2")):
                sites.append(
                    PatchSite(
                        group=tv_name,
                        kind="U32",
                        va=row_va + slot_off,
                        stock=struct.pack("<I", h0),
                        patched=struct.pack("<I", h1),
                        note=f"{tv_name}[{mode_idx}] {slot_name}.h: {h0} -> {h1}",
                    )
                )
                sites.append(
                    PatchSite(
                        group=tv_name,
                        kind="U32",
                        va=row_va + slot_off + 4,
                        stock=struct.pack("<I", v0),
                        patched=struct.pack("<I", v1),
                        note=f"{tv_name}[{mode_idx}] {slot_name}.v: {v0} -> {v1}",
                    )
                )

    # 7. S-Ele crash guard at 0x63907870: str r7, [r7] (0x603F) -> nop (0xBF00)
    sites.append(
        PatchSite(
            group="s_ele_guard",
            kind="U16",
            va=SELE_GUARD_VA,
            stock=struct.pack("<H", 0x603F),
            patched=struct.pack("<H", 0xBF00),
            note="S-Ele Refresh fault guard: 0x603F -> 0xBF00 (NOP)",
        )
    )

    # 8. Live .bss rt_t14[16, 17] (populated at boot by 0x63CF0018)
    if include_bss:
        for mode_idx in (16, 17):
            (h0, v0), (h1, v1) = PATCH_B_TIMING_HV[mode_idx]
            entry_va = RT_T14_VA + mode_idx * RT_T14_STRIDE
            for h_off, v_off, label in (
                (RT_T14_H1_OFF, RT_T14_V1_OFF, "hv1"),
                (RT_T14_H2_OFF, RT_T14_V2_OFF, "hv2"),
            ):
                sites.append(
                    PatchSite(
                        group="rt_t14_bss",
                        kind="U32",
                        va=entry_va + h_off,
                        stock=struct.pack("<I", h0),
                        patched=struct.pack("<I", h1),
                        note=f"rt_t14[{mode_idx}] {label}.h: {h0} -> {h1}",
                        is_bss=True,
                    )
                )
                sites.append(
                    PatchSite(
                        group="rt_t14_bss",
                        kind="U32",
                        va=entry_va + v_off,
                        stock=struct.pack("<I", v0),
                        patched=struct.pack("<I", v1),
                        note=f"rt_t14[{mode_idx}] {label}.v: {v0} -> {v1}",
                        is_bss=True,
                    )
                )
            sites.append(
                PatchSite(
                    group="rt_t14_bss",
                    kind="U32",
                    va=entry_va + RT_T14_VACTIVE_OFF,
                    stock=struct.pack("<I", 3376),
                    patched=struct.pack("<I", 4000),
                    note=f"rt_t14[{mode_idx}]+0x50 v_active: 3376 -> 4000",
                    is_bss=True,
                )
            )

    spec = PatchSpec(
        name="patch_b_6k_full_gate",
        description="Patch B: 6K Full-Gate 6000x4000 (reg 0x0001 0x41->0x40, Y_START=30, Y_SIZE=4020, FE+624, rcv_desc+624, lockstep timing, S-Ele guard)",
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_patch_b_v2_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Patch B v2 (6K Full-Gate ``6000x4000`` with ``3:2`` ``v_step`` aspect unlock)."""
    v1_spec = build_patch_b_spec(image, include_bss=include_bss)
    sites: List[PatchSite] = list(v1_spec.sites)

    # 9. ExlHelper_CalcCrop callers: movs r1, #1 (16:9) -> movs r1, #0 (3:2)
    for va, note in EXL_CALC_CROP_ASPECT_CALLER_SITES:
        sites.append(
            PatchSite(
                group="exl_calc_crop_aspect",
                kind="U16",
                va=va,
                stock=struct.pack("<H", 0x2101),
                patched=struct.pack("<H", 0x2100),
                note=note,
            )
        )

    # 10. FE[6] (fe_rec_0a) and FE[9] (fe_rec_19) +0x2F0 (+0x108+0x1E8) output_aspect: 1 -> 0 (3:2)
    for rec_name, rec_va in (("fe_rec_0a", FE_REC_0A_VA), ("fe_rec_19", FE_REC_19_VA)):
        sites.append(
            PatchSite(
                group="camcore_4k_output_aspect",
                kind="U32",
                va=rec_va + CAMCORE_OUTPUT_ASPECT_OFF,
                stock=struct.pack("<I", 1),
                patched=struct.pack("<I", 0),
                note=f"{rec_name}+0x2F0 output_aspect: 1 (16:9) -> 0 (3:2)",
            )
        )

    spec = PatchSpec(
        name="patch_b_v2_6k_full_gate",
        description=(
            "Patch B v2: 6K Full-Gate 6000x4000 -> 3840x2160 with 3:2 output_aspect "
            "(172 v1 sites + 4 ExlHelper_CalcCrop/FE output_aspect sites for ~1.185x v_step)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_patch_b_v3_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Patch B v3 (6K Full-Gate ``6000x4000`` + ``SyncRCCalc`` bypass, 177 sites)."""
    v2_spec = build_patch_b_v2_spec(image, include_bss=include_bss)
    syncrc_spec = build_syncrccalc_bypass_spec(image)
    sites: List[PatchSite] = list(v2_spec.sites) + list(syncrc_spec.sites)

    spec = PatchSpec(
        name="patch_b_v3_6k_full_gate",
        description=(
            "Patch B v3: 6K Full-Gate 6000x4000 -> 3840x2160 with 3:2 output_aspect "
            "and SyncRCCalc full-frame no-crop bypass (176 v2 sites + 1 SyncRCCalc)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_patch_b_v4_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Patch B v4 (6K Full-Gate ``6000x4000`` + ``SyncRCCalc`` + 32 DFE U32 sites, 209 sites)."""
    v3_spec = build_patch_b_v3_spec(image, include_bss=include_bss)
    sites: List[PatchSite] = list(v3_spec.sites)

    for grp, va, stock_u32, patched_u32, note in PATCH_B_V4_DFE_SITES:
        sites.append(
            PatchSite(
                group=grp,
                kind="U32",
                va=va,
                stock=struct.pack("<I", stock_u32),
                patched=struct.pack("<I", patched_u32),
                note=note,
            )
        )

    spec = PatchSpec(
        name="patch_b_v4_6k_full_gate",
        description=(
            "Patch B v4: 6K Full-Gate 6000x4000 -> 3840x2160 with 3:2 output_aspect, "
            "SyncRCCalc bypass, and 32 DFE sub-table timing/active-line sites "
            "(DrvSGC1 + Ifmt0 + Ifmt1 + DFE_D6 + DFE_70; 209 sites total)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_lcd_desqueeze_spec(image: bytes) -> PatchSpec:
    """Build rear LCD & EVF 3:2 LiveView desqueeze spec (``VphCalcPanelAutoAspectBars``, 2 U16 sites)."""
    verify_oril_dd8f8d0c(image)
    sites = tuple(
        PatchSite(
            group="vph_lcd_desqueeze",
            kind="U16",
            va=va,
            stock=struct.pack("<H", stock_u16),
            patched=struct.pack("<H", patched_u16),
            note=note,
        )
        for va, stock_u16, patched_u16, note in LCD_DESQUEEZE_SITES
    )
    spec = PatchSpec(
        name="lcd_evf_desqueeze_3to2",
        description=(
            "Rear LCD & EVF 3:2 LiveView desqueeze in VphCalcPanelAutoAspectBars "
            "(2 U16 beq target redirects: LCD 640x480->540x480 hbar 25,25; EVF 1024x576->1024x682 vbar 43,43)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=sites,
    )
    verify_spec_against_image(spec, image)
    return spec


def build_patch_a_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Patch A (Anamorphic 3:2 in ``1920x1080`` via Mode 10) ``ram_patch_ctl`` spec."""
    verify_oril_dd8f8d0c(image)
    sites: List[PatchSite] = []

    # 1. GetInfo_MainLsi HD movie drive_key -> 0x44 (Mode 10, 1996x1332, reg 0x0001=0x40)
    for va, stock_u16, note in PATCH_A_DRIVE_KEY_SITES:
        sites.append(
            PatchSite(
                group="hd_drive_key_mode10",
                kind="U16",
                va=va,
                stock=struct.pack("<H", stock_u16),
                patched=struct.pack("<H", 0x2044),
                note=note,
            )
        )

    # 2. ExlHelper_CalcCrop callers: hardcoded movs r1, #1 (16:9) -> movs r1, #0 (3:2)
    for va, note in PATCH_A_ASPECT_CALLER_SITES:
        sites.append(
            PatchSite(
                group="exl_calc_crop_aspect",
                kind="U16",
                va=va,
                stock=struct.pack("<H", 0x2101),
                patched=struct.pack("<H", 0x2100),
                note=note,
            )
        )

    # 3. CamCore drive_key=0x44 descriptor (0x63E14414): uncrop 1600x1188 -> 1996x1332
    for off, stock_bytes, patched_bytes, label in (
        (0x3C, CAMCORE_0X44_STOCK_3C_50, CAMCORE_0X44_UNCROP_3C_50, "+0x3C uncrop 1600x1188 -> 1996x1332"),
        (0x50, CAMCORE_0X44_STOCK_3C_50, CAMCORE_0X44_UNCROP_3C_50, "+0x50 uncrop 1600x1188 -> 1996x1332"),
        (0x6C, CAMCORE_0X44_STOCK_6C_80_94, CAMCORE_0X44_UNCROP_6C_80_94, "+0x6C uncrop 1600x1188 -> 1996x1332"),
        (0x80, CAMCORE_0X44_STOCK_6C_80_94, CAMCORE_0X44_UNCROP_6C_80_94, "+0x80 raw_cut uncrop 1600x1188 -> 1996x1332"),
        (0x94, CAMCORE_0X44_STOCK_6C_80_94, CAMCORE_0X44_UNCROP_6C_80_94, "+0x94 uncrop 1600x1188 -> 1996x1332"),
        (0xD0, CAMCORE_0X44_STOCK_D0, CAMCORE_0X44_UNCROP_D0, "+0xD0..+0xDC uncrop 1600x1188 -> 1996x1332"),
    ):
        sites.append(
            PatchSite(
                group="camcore_mode10_uncrop",
                kind="BYTES",
                va=CAMCORE_0X44_BASE_VA + off,
                stock=stock_bytes,
                patched=patched_bytes,
                note=f"CamCore 0x44 {label}",
            )
        )

    sites.append(
        PatchSite(
            group="camcore_mode10_uncrop",
            kind="U32",
            va=CAMCORE_0X44_MAX_IN_VA,
            stock=struct.pack("<HH", 1195, 1591),
            patched=struct.pack("<HH", 1339, 1983),
            note="CamCore 0x44 +0x108+0x164+0x24 max_in (1195,1591) -> (1339,1983)",
        )
    )
    sites.append(
        PatchSite(
            group="camcore_mode10_uncrop",
            kind="U32",
            va=CAMCORE_0X44_ASPECT_VA,
            stock=struct.pack("<I", 1),
            patched=struct.pack("<I", 0),
            note="CamCore 0x44 +0x108+0x1E8 default output_aspect 1 (16:9) -> 0 (3:2)",
        )
    )
    for off, stock_u16, patched_u16, label in (
        (0x208, 1616, 2008, "+0x208 tail w 1616 -> 2008"),
        (0x20A, 1192, 1336, "+0x20A tail h 1192 -> 1336"),
        (0x230, 1195, 1339, "+0x230 tail h 1195 -> 1339"),
        (0x242, 1192, 1336, "+0x242 tail h 1192 -> 1336"),
        (0x25A, 1616, 2008, "+0x25A tail w 1616 -> 2008"),
        (0x288, 1196, 1340, "+0x288 tail h 1196 -> 1340"),
        (0x28C, 1195, 1339, "+0x28C tail h 1195 -> 1339"),
        (0x2A2, 1188, 1332, "+0x2A2 tail h 1188 -> 1332"),
        (0x2B8, 1616, 2008, "+0x2B8 tail w 1616 -> 2008"),
        (0x2BA, 1192, 1336, "+0x2BA tail h 1192 -> 1336"),
    ):
        sites.append(
            PatchSite(
                group="camcore_mode10_uncrop_tail",
                kind="U16",
                va=CAMCORE_0X44_BASE_VA + off,
                stock=struct.pack("<H", stock_u16),
                patched=struct.pack("<H", patched_u16),
                note=f"CamCore 0x44 {label}",
            )
        )

    # 4. Mode 10 24p lockstep NTSC timing (VMAX 1820 -> 2275, 29.97p -> 23.976p)
    mode10_ntsc_va = TIMING_NTSC_VA + 10 * TIMING_ROM_STRIDE
    for off, label in ((0x04, "v1"), (0x10, "v2")):
        sites.append(
            PatchSite(
                group="mode10_24p_timing_ntsc",
                kind="U32",
                va=mode10_ntsc_va + off,
                stock=struct.pack("<I", 1820),
                patched=struct.pack("<I", 2275),
                note=f"TIMING_NTSC[10] {label} 1820 -> 2275 (24p)",
            )
        )
    if include_bss:
        mode10_t14_va = RT_T14_VA + 10 * RT_T14_STRIDE
        for off, label in ((RT_T14_V1_OFF, "v1"), (RT_T14_V2_OFF, "v2")):
            sites.append(
                PatchSite(
                    group="mode10_24p_rt_t14_bss",
                    kind="U32",
                    va=mode10_t14_va + off,
                    stock=struct.pack("<I", 1820),
                    patched=struct.pack("<I", 2275),
                    is_bss=True,
                    note=f"live .bss rt_t14[10] {label} 1820 -> 2275 (24p)",
                )
            )

    # 5. S-Ele crash guard (0x63907870: str r7, [r7] -> nop)
    sites.append(
        PatchSite(
            group="s_ele_guard",
            kind="U16",
            va=SELE_GUARD_VA,
            stock=struct.pack("<H", 0x603F),
            patched=struct.pack("<H", 0xBF00),
            note="NOP S-Ele deliberate null-deref at 0x63907870",
        )
    )

    # 6. IMX284 REGLIST_1 col 12 (Mode 10): Y_START 106 -> 30, Y_SIZE 1132 -> 1348
    for row, stock_b, patched_b, label in (
        (10, 0x6A, 0x1E, "Y_START_LO 106 -> 30"),
        (12, 0x6C, 0x44, "Y_SIZE_LO 1132 -> 1348"),
        (13, 0x04, 0x05, "Y_SIZE_HI 1132 -> 1348"),
    ):
        sites.append(
            PatchSite(
                group="imx284_reglist_col12",
                kind="U8",
                va=REGLIST_VA + row * REGLIST_ROW_STRIDE + 4 + 12,
                stock=bytes([stock_b]),
                patched=bytes([patched_b]),
                note=f"IMX284 col 12 row {row} {label}",
            )
        )

    spec = PatchSpec(
        name="patch_a_anamorphic_hd_3to2",
        description="Patch A: Anamorphic 3:2 in 1920x1080 via Mode 10 (drive_key=0x44, 1996x1332 -> 1920x1080, no libmpr.so changes)",
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_tier2_5k1_safe_spec(
    image: bytes,
    *,
    extra_sites: Sequence[PatchSite] = (),
) -> PatchSpec:
    """Build Tier 2 (4K 5.1K-Safe, 1-site ``SyncRCCalc`` ``tbb[0]`` 3:2 crop) spec for ``dd8f8d0c``.

    Zero-stutter, zero-seam post-``RSZ6K`` horizontal 3:2 crop
    (``6000x3376 -> 5063x3376 -> 3840x2160`` + ``tkhd 3840x2560``):
    1 ``U16`` site at ``0x6392F5AA`` (``0x1612 -> 0x160C``) redirecting ``SyncRCCalc`` aspect
    case ``0`` (16:9) to case ``2`` (3:2). Touches ``0`` bytes in ``fe_rec_0a``/``fe_rec_19`` and
    has zero overlap with ``OG_GRP_4K_6K`` or ``OG_GRP_HD_*``.
    """
    verify_oril_dd8f8d0c(image)
    sites: List[PatchSite] = [
        PatchSite(
            group="syncrccalc_tbb_3to2",
            kind="U16",
            va=SYNCRCCALC_TBB_4K_3TO2_VA,
            stock=struct.pack("<H", SYNCRCCALC_TBB_4K_3TO2_STOCK),
            patched=struct.pack("<H", SYNCRCCALC_TBB_4K_3TO2_PATCHED),
            note="SyncRCCalc tbb[0] (16:9 -> 3:2): 0x1612 -> 0x160C (post-RSZ6K RC0_H/RC1_H 3:2 crop, 0 FE bytes)",
        ),
    ]

    sites.extend(extra_sites)

    spec = PatchSpec(
        name="tier2_4k_5k1_safe",
        description=(
            "Tier 2: 4K 5.1K-Safe (1-site post-RSZ6K SyncRCCalc tbb[0] 3:2 crop, "
            "0 bytes in fe_rec_0a/fe_rec_19, 5063x3376 -> 3840x2160)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_mode10_25p_pal_timing_spec(image: bytes, *, include_bss: bool = True) -> PatchSpec:
    """Build Mode 10 PAL 25p lockstep timing spec (``660x2180 -> 600x2400``, 8 sites)."""
    verify_oril_dd8f8d0c(image)
    h0, v0 = MODE10_PAL_25P_STOCK_HV
    h1, v1 = MODE10_PAL_25P_PATCHED_HV
    sites: List[PatchSite] = []

    mode10_pal_va = TIMING_PAL_VA + 10 * TIMING_ROM_STRIDE
    for slot_off, slot_name in ((0x00, "hv1"), (0x0C, "hv2")):
        sites.append(
            PatchSite(
                group="mode10_25p_timing_pal",
                kind="U32",
                va=mode10_pal_va + slot_off,
                stock=struct.pack("<I", h0),
                patched=struct.pack("<I", h1),
                note=f"TIMING_PAL[10] {slot_name}.h {h0} -> {h1} (25p PAL)",
            )
        )
        sites.append(
            PatchSite(
                group="mode10_25p_timing_pal",
                kind="U32",
                va=mode10_pal_va + slot_off + 4,
                stock=struct.pack("<I", v0),
                patched=struct.pack("<I", v1),
                note=f"TIMING_PAL[10] {slot_name}.v {v0} -> {v1} (25p PAL)",
            )
        )

    if include_bss:
        mode10_t14_va = RT_T14_VA + 10 * RT_T14_STRIDE
        for h_off, v_off, slot_name in (
            (RT_T14_H1_OFF, RT_T14_V1_OFF, "hv1"),
            (RT_T14_H2_OFF, RT_T14_V2_OFF, "hv2"),
        ):
            sites.append(
                PatchSite(
                    group="mode10_25p_rt_t14_bss",
                    kind="U32",
                    va=mode10_t14_va + h_off,
                    stock=struct.pack("<I", h0),
                    patched=struct.pack("<I", h1),
                    is_bss=True,
                    note=f"live .bss rt_t14[10] {slot_name}.h {h0} -> {h1} (25p PAL)",
                )
            )
            sites.append(
                PatchSite(
                    group="mode10_25p_rt_t14_bss",
                    kind="U32",
                    va=mode10_t14_va + v_off,
                    stock=struct.pack("<I", v0),
                    patched=struct.pack("<I", v1),
                    is_bss=True,
                    note=f"live .bss rt_t14[10] {slot_name}.v {v0} -> {v1} (25p PAL)",
                )
            )

    spec = PatchSpec(
        name="mode10_25p_pal_timing",
        description="Mode 10 PAL 25p lockstep timing (TIMING_PAL[10] + rt_t14[10] 660x2180 -> 600x2400)",
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_syncrccalc_bypass_spec(image: bytes) -> PatchSpec:
    """Build optional SyncRCCalc full-frame no-crop bypass spec (``0xD01E -> 0xBF00``)."""
    verify_oril_dd8f8d0c(image)
    spec = PatchSpec(
        name="syncrccalc_nocrop_bypass",
        description="SyncRCCalc.cpp full-frame no-crop bypass (beq -> nop at 0x6392F93E)",
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=(
            PatchSite(
                group="syncrccalc_nocrop",
                kind="U16",
                va=SYNCRCCALC_NOCROP_VA,
                stock=struct.pack("<H", SYNCRCCALC_NOCROP_STOCK),
                patched=struct.pack("<H", SYNCRCCALC_NOCROP_PATCHED),
                note="SyncRCCalc.cpp full-frame no-crop bypass: 0xD01E (beq) -> 0xBF00 (nop)",
            ),
        ),
    )
    verify_spec_against_image(spec, image)
    return spec


def build_patch_a_v4_spec(
    image: bytes,
    *,
    include_bss: bool = True,
    include_all_24p_exits: bool = True,
    include_syncrccalc: bool = False,
) -> PatchSpec:
    """Build Tier 3 (HD M10 Full-FOV) Patch A v4 spec for ``dd8f8d0c``.

    Extends ``build_patch_a_spec`` (37 sites) with the remaining 6 HD 24p exits in
    ``0x63909DAC`` (all 9 HD 24p exits total, matching ``opengate_a3.c``), and
    optionally appends the ``SyncRCCalc`` full-frame no-crop bypass site.
    """
    base = build_patch_a_spec(image, include_bss=include_bss)
    sites: List[PatchSite] = list(base.sites)

    if include_all_24p_exits:
        for va, stock_u16, note in PATCH_A_EXTRA_24P_DRIVE_KEY_SITES:
            sites.append(
                PatchSite(
                    group="hd_drive_key_mode10",
                    kind="U16",
                    va=va,
                    stock=struct.pack("<H", stock_u16),
                    patched=struct.pack("<H", 0x2044),
                    note=note,
                )
            )

    if include_syncrccalc:
        sites.extend(build_syncrccalc_bypass_spec(image).sites)

    spec = PatchSpec(
        name="patch_a_v4_hd_m10_full_fov",
        description=(
            "Tier 3: Patch A v4 HD Mode 10 Full-FOV (all 9 HD 24p exits + 25p/30p, "
            "CamCore 0x44 uncrop, col 12 Y_START/Y_SIZE, 24p lockstep timing, S-Ele guard)"
        ),
        oril_pa=AVCAM_PHYS_BASE,
        oril_data_va=ORIL_DATA_VA,
        oril_data_sz=ORIL_DATA_SZ,
        sites=tuple(sites),
    )
    verify_spec_against_image(spec, image)
    return spec


def verify_spec_against_image(spec: PatchSpec, image: bytes) -> None:
    """Verify every site's alignment, page bounds, non-overlap, and stock bytes against ``dd8f8d0c``."""
    verify_oril_dd8f8d0c(image)
    if len(spec.sites) > RAM_PATCH_MAX_SITES:
        raise ValueError(f"Spec has {len(spec.sites)} sites > MAX_SITES ({RAM_PATCH_MAX_SITES})")

    seen_bytes: Dict[int, int] = {}
    for idx, site in enumerate(spec.sites):
        n = len(site.stock)
        if n != len(site.patched) or n == 0 or n > RAM_PATCH_MAX_BYTES:
            raise ValueError(f"Site {idx} ({site.note}) invalid length {n}")
        if site.kind == "U16" and (site.pa & 1 or n != 2):
            raise ValueError(f"Site {idx} U16 alignment/len error at PA 0x{site.pa:08x}")
        if site.kind == "U32" and (site.pa & 3 or n != 4):
            raise ValueError(f"Site {idx} U32 alignment/len error at PA 0x{site.pa:08x}")
        if (site.pa & 0xFFF) + n > 4096:
            raise ValueError(f"Site {idx} crosses 4 KiB page boundary at PA 0x{site.pa:08x}")

        for b_off in range(n):
            b_pa = site.pa + b_off
            if b_pa in seen_bytes:
                raise ValueError(
                    f"Overlapping sites {seen_bytes[b_pa]} and {idx} at PA 0x{b_pa:08x}"
                )
            seen_bytes[b_pa] = idx

        off = site.file_offset
        if off < 0 or off + n > len(image):
            raise ValueError(f"Site {idx} VA 0x{site.va:08x} outside av-cam.bin")
        actual = image[off : off + n]
        if site.is_bss:
            if actual != b"\x00" * n:
                raise ValueError(f"BSS site {idx} at 0x{site.va:08x} is non-zero in file: {actual.hex()}")
        else:
            if actual != site.stock:
                raise ValueError(
                    f"Stock mismatch at site {idx} ({site.note}, VA 0x{site.va:08x}): "
                    f"file={actual.hex()}, spec={site.stock.hex()}"
                )


def render_spec(spec: PatchSpec) -> str:
    """Render ``PatchSpec`` into ``ram_patch_ctl`` ``.spec`` text."""
    lines: List[str] = [
        f"# {spec.name}",
        f"# {spec.description}",
        f"ORIL 0x{spec.oril_pa:08x} 0x{spec.oril_data_va:08x} 0x{spec.oril_data_sz:08x}",
    ]
    current_group: Optional[str] = None
    for site in spec.sites:
        if site.group != current_group:
            current_group = site.group
            lines.append(f"# [{current_group}]")
        lines.append(site.format_directive())
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) >= RAM_PATCH_SPEC_BUF_SIZE:
        raise ValueError(f"Rendered spec exceeds SPEC_BUF_SIZE ({RAM_PATCH_SPEC_BUF_SIZE})")
    return text


def parse_spec_text(text: str) -> Tuple[Tuple[int, int, int], List[Tuple[str, int, bytes, bytes]]]:
    """Parse and validate ``ram_patch_ctl`` ``.spec`` text using the C parser's exact rules."""
    raw = text.encode("utf-8")
    if len(raw) >= RAM_PATCH_SPEC_BUF_SIZE:
        raise ValueError("Spec exceeds SPEC_BUF_SIZE")
    oril: Optional[Tuple[int, int, int]] = None
    parsed: List[Tuple[str, int, bytes, bytes]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        toks = stripped.split()
        if len(toks) != 4:
            raise ValueError(f"Line {lineno}: expected 4 tokens, got {len(toks)}")
        op = toks[0]
        pa = int(toks[1], 16)
        if op == "ORIL":
            oril = (pa, int(toks[2], 16), int(toks[3], 16))
        elif op == "U16":
            if pa & 1:
                raise ValueError(f"Line {lineno}: unaligned U16 PA 0x{pa:08x}")
            st = int(toks[2], 16)
            pt = int(toks[3], 16)
            if not (0 <= st <= 0xFFFF and 0 <= pt <= 0xFFFF):
                raise ValueError(f"Line {lineno}: U16 value out of range")
            parsed.append((op, pa, struct.pack("<H", st), struct.pack("<H", pt)))
        elif op == "U32":
            if pa & 3:
                raise ValueError(f"Line {lineno}: unaligned U32 PA 0x{pa:08x}")
            st = int(toks[2], 16)
            pt = int(toks[3], 16)
            if not (0 <= st <= 0xFFFFFFFF and 0 <= pt <= 0xFFFFFFFF):
                raise ValueError(f"Line {lineno}: U32 value out of range")
            parsed.append((op, pa, struct.pack("<I", st), struct.pack("<I", pt)))
        elif op == "BYTES":
            st_b = bytes.fromhex(toks[2])
            pt_b = bytes.fromhex(toks[3])
            if len(st_b) != len(pt_b) or not (1 <= len(st_b) <= RAM_PATCH_MAX_BYTES):
                raise ValueError(f"Line {lineno}: invalid BYTES length")
            if (pa & 0xFFF) + len(st_b) > 4096:
                raise ValueError(f"Line {lineno}: BYTES crosses 4 KiB page")
            parsed.append((op, pa, st_b, pt_b))
        else:
            raise ValueError(f"Line {lineno}: unknown directive {op!r}")
    if len(parsed) > RAM_PATCH_MAX_SITES:
        raise ValueError(f"Too many sites: {len(parsed)} > {RAM_PATCH_MAX_SITES}")
    if oril is None:
        raise ValueError("Missing ORIL directive")
    return oril, parsed


def apply_spec_to_image(image: bytearray, spec: PatchSpec, *, include_bss: bool = False) -> None:
    """Apply ``spec`` in-memory to ``image`` (ROM sites by default; BSS sites if ``include_bss``)."""
    for site in spec.sites:
        if site.is_bss and not include_bss:
            continue
        off = site.file_offset
        cur = bytes(image[off : off + len(site.stock)])
        if cur != site.stock:
            raise ValueError(f"Refusing write at 0x{site.va:08x}: got {cur.hex()}, expected {site.stock.hex()}")
        image[off : off + len(site.patched)] = site.patched


def _pack_scalar(value: int, width: int) -> bytes:
    if width == 1:
        return struct.pack("<B", value)
    if width == 2:
        return struct.pack("<H", value)
    if width == 4:
        return struct.pack("<I", value)
    raise ValueError(f"Unsupported scalar width {width} (must be 1, 2, or 4)")


def _unpack_scalar(raw: bytes) -> int:
    width = len(raw)
    if width == 1:
        return raw[0]
    if width == 2:
        return struct.unpack("<H", raw)[0]
    if width == 4:
        return struct.unpack("<I", raw)[0]
    raise ValueError(f"Unsupported scalar length {width} (must be 1, 2, or 4)")


def _decompose_site_to_scalars(site: PatchSite, group_mask: int) -> List[UnifiedPatchEntry]:
    """Decompose a ``PatchSite`` into aligned scalar entries with ``width`` in ``{1, 2, 4}``."""
    n = len(site.stock)
    if n != len(site.patched) or n == 0:
        raise ValueError(f"Invalid site length {n} at PA 0x{site.pa:08x}")
    opt = 1 if site.is_bss else 0

    if n in (1, 2, 4):
        if site.pa & (n - 1):
            raise ValueError(f"Unaligned width-{n} site at PA 0x{site.pa:08x}")
        st_v = _unpack_scalar(site.stock)
        pt_v = _unpack_scalar(site.patched)
        if st_v == pt_v:
            raise ValueError(f"No-op site (stock == patched == {st_v:#x}) at PA 0x{site.pa:08x}")
        return [
            UnifiedPatchEntry(
                pa=site.pa,
                stock=st_v,
                patched=pt_v,
                width=n,
                optional=opt,
                group_mask=group_mask,
                note=site.note,
            )
        ]

    # Multi-byte block (e.g., CamCore 0x44 uncrop structs): split into aligned U32/U16/U8 chunks,
    # omitting unchanged words so every table entry strictly has stock != patched.
    out: List[UnifiedPatchEntry] = []
    pos = 0
    while pos < n:
        cur_pa = site.pa + pos
        rem = n - pos
        if rem >= 4 and (cur_pa & 3) == 0:
            w = 4
        elif rem >= 2 and (cur_pa & 1) == 0:
            w = 2
        else:
            w = 1
        st_chunk = site.stock[pos : pos + w]
        pt_chunk = site.patched[pos : pos + w]
        if st_chunk != pt_chunk:
            out.append(
                UnifiedPatchEntry(
                    pa=cur_pa,
                    stock=_unpack_scalar(st_chunk),
                    patched=_unpack_scalar(pt_chunk),
                    width=w,
                    optional=opt,
                    group_mask=group_mask,
                    note=f"{site.note} [+0x{pos:x}]",
                )
            )
        pos += w

    if not out:
        raise ValueError(f"Multi-byte site at PA 0x{site.pa:08x} had zero changed bytes")
    return out


def _merge_and_validate_entries(entries: Sequence[UnifiedPatchEntry]) -> Tuple[UnifiedPatchEntry, ...]:
    """Merge identical entries (OR-ing ``group_mask``) and enforce zero overlaps/page crossings.

    Mutually exclusive ``optional == 1`` ``.bss`` variants at the exact same ``(pa, width)``
    with disjoint ``group_mask`` and disjoint ``{stock, patched}`` value sets (such as
    NTSC 24p vs PAL 25p ``rt_t14[10]``) are permitted and emitted in deterministic
    ``(pa, group_mask)`` order; all other conflicts or partial overlaps fail closed.
    """
    by_pa: Dict[int, List[UnifiedPatchEntry]] = {}
    for e in entries:
        if e.width not in (1, 2, 4):
            raise ValueError(f"Invalid width {e.width} at PA 0x{e.pa:08x}")
        if e.pa & (e.width - 1):
            raise ValueError(f"Unaligned width-{e.width} entry at PA 0x{e.pa:08x}")
        if (e.pa & 0xFFF) + e.width > 4096:
            raise ValueError(f"Entry crosses 4 KiB page boundary at PA 0x{e.pa:08x} (width={e.width})")
        if e.optional not in (0, 1):
            raise ValueError(f"Invalid optional flag {e.optional} at PA 0x{e.pa:08x}")
        if e.group_mask == 0 or (e.group_mask & ~0xFFFF):
            raise ValueError(f"Invalid group_mask 0x{e.group_mask:x} at PA 0x{e.pa:08x}")
        if e.stock == e.patched:
            raise ValueError(f"No-op entry (stock == patched == 0x{e.stock:x}) at PA 0x{e.pa:08x}")
        max_val = (1 << (8 * e.width)) - 1
        if not (0 <= e.stock <= max_val and 0 <= e.patched <= max_val):
            raise ValueError(f"Value out of range for width-{e.width} at PA 0x{e.pa:08x}")

        bucket = by_pa.setdefault(e.pa, [])
        merged = False
        for i, prev in enumerate(bucket):
            if (prev.width, prev.stock, prev.patched, prev.optional) == (
                e.width,
                e.stock,
                e.patched,
                e.optional,
            ):
                bucket[i] = UnifiedPatchEntry(
                    pa=prev.pa,
                    stock=prev.stock,
                    patched=prev.patched,
                    width=prev.width,
                    optional=prev.optional,
                    group_mask=prev.group_mask | e.group_mask,
                    note=prev.note,
                )
                merged = True
                break
        if not merged:
            for prev in bucket:
                if not (
                    prev.optional == 1
                    and e.optional == 1
                    and prev.width == e.width
                    and (prev.group_mask & e.group_mask) == 0
                    and {prev.stock, prev.patched}.isdisjoint({e.stock, e.patched})
                ):
                    raise ValueError(
                        f"Conflicting entries at PA 0x{e.pa:08x}: "
                        f"({prev.width}, {prev.stock:#x}->{prev.patched:#x}, opt={prev.optional}) vs "
                        f"({e.width}, {e.stock:#x}->{e.patched:#x}, opt={e.optional})"
                    )
            bucket.append(e)

    ordered: List[UnifiedPatchEntry] = []
    for pa in sorted(by_pa):
        ordered.extend(sorted(by_pa[pa], key=lambda item: item.group_mask))

    seen_bytes: Dict[int, Tuple[int, int]] = {}
    for e in ordered:
        for b_off in range(e.width):
            b_pa = e.pa + b_off
            prev_span = seen_bytes.get(b_pa)
            if prev_span is not None and prev_span != (e.pa, e.width):
                raise ValueError(
                    f"Overlapping entries at PA 0x{b_pa:08x} "
                    f"(0x{prev_span[0]:08x} and 0x{e.pa:08x})"
                )
            seen_bytes[b_pa] = (e.pa, e.width)
    return tuple(ordered)


def verify_unified_entries_against_image(
    entries: Sequence[UnifiedPatchEntry],
    image: bytes,
    target: str,
) -> None:
    """Fail-closed verification of all unified C-table entries against a pinned ``av-cam.bin``."""
    verify_oril_for_target(image, target)
    _merge_and_validate_entries(entries)

    for idx, e in enumerate(entries):
        off = e.va - AVCAM_ORIL_BASE
        if off < 0 or off + e.width > len(image):
            raise ValueError(f"{target}: entry {idx} VA 0x{e.va:08x} outside av-cam.bin")
        actual = image[off : off + e.width]
        if e.optional:
            if actual != b"\x00" * e.width:
                raise ValueError(
                    f"{target}: BSS entry {idx} at PA 0x{e.pa:08x} is non-zero in file: {actual.hex()}"
                )
        else:
            expected = _pack_scalar(e.stock, e.width)
            if actual != expected:
                raise ValueError(
                    f"{target}: stock mismatch at entry {idx} (PA 0x{e.pa:08x}, {e.note}): "
                    f"file={actual.hex()}, expected={expected.hex()}"
                )


def _load_xbuild_translator_dd8f_to_90d5():
    """Load ``avcam_xbuild.Translator`` mapping ``dd8f8d0c`` (8.2.6.0) -> ``90d515cf`` (8.2.5.7)."""
    from tools.research import avcam_xbuild as xbuild

    xb_dir = _resolve_repo_path(Path("artifacts") / "analysis" / "avcam-xbuild")
    old_img = resolve_target_avcam_path("ilce_6400_8257")
    old_db = _resolve_repo_path(Path("artifacts") / "analysis" / "avcam-map" / "avcam_map.sqlite")
    new_img = resolve_target_avcam_path("ilce_6400")
    new_db = _resolve_repo_path(Path("artifacts") / "analysis" / "avcam-map-dd8f8d0c" / "avcam_map.sqlite")

    old = xbuild.Build.load(old_img, old_db, xbuild.OLD_SHA256)
    new = xbuild.Build.load(new_img, new_db, xbuild.NEW_SHA256)
    pairs: Dict[int, int] = {}
    anchors: Dict[int, int] = {}
    for line in (xb_dir / "function_pairs.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        a, b, *_ = line.split("\t")
        pairs[int(a, 16)] = int(b, 16)
    for line in (xb_dir / "data_anchors.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        a, b = line.split("\t")
        anchors[int(a, 16)] = int(b, 16)
    return xbuild.Translator(new, old, xbuild.invert(pairs), xbuild.invert(anchors))


def _patch_a_group_mask(site: PatchSite) -> int:
    if site.group in ("hd_drive_key_mode10", "s_ele_guard"):
        return OG_GRP_HD_M10_CORE
    if site.group in (
        "exl_calc_crop_aspect",
        "camcore_mode10_uncrop",
        "camcore_mode10_uncrop_tail",
        "imx284_reglist_col12",
    ):
        return OG_GRP_HD_M10_UNCROP
    if site.group in ("mode10_24p_timing_ntsc", "mode10_24p_rt_t14_bss"):
        return OG_GRP_HD_M10_24P_TIME
    if site.group == "syncrccalc_nocrop":
        return OG_GRP_HD_SYNCRCCALC
    raise ValueError(f"Unmapped Patch A site group: {site.group!r}")


def _build_ilce7c_203_tier_a_entries() -> List[UnifiedPatchEntry]:
    """Return the verified Tier A OpenGate v3 entries for ILCE-7C FW 2.03 (0c77df57).

    Zero FE/sensor/VTOTAL bytes modified:
      - SyncRCCalc tbb[0] (16:9 -> 3:2) at PA 0x03964C8E (U16 0x1B14 -> 0x1B0E)
      - VphCalcPanelAutoAspectBars LCD (pa=1, 16:9) 16:9 -> 3:2 at PA 0x03DDEB38 (U16 0xD007 -> 0xD005)
      - VphCalcPanelAutoAspectBars EVF (pa=0) 16:9 -> 3:2 at PA 0x03DDEB52 (U16 0xD003 -> 0xD005)
      - VphCalcPanelAutoAspectBars 3:2 LCD (pa=2, ia=1) letterbox bypass at PA 0x03DDEB6E (U16 0xD103 -> 0xE003)
    """
    return [
        UnifiedPatchEntry(
            pa=0x03964C8E,
            stock=0x1B14,
            patched=0x1B0E,
            width=2,
            optional=0,
            group_mask=OG_GRP_4K_5K1,
            note="SyncRCCalc tbb[0] 16:9->3:2 redirect (ILCE-7C 2.03, 0 FE bytes)",
        ),
        UnifiedPatchEntry(
            pa=0x03DDEB38,
            stock=0xD007,
            patched=0xD005,
            width=2,
            optional=0,
            group_mask=OG_GRP_LCD_DESQUEEZE,
            note="VphCalcPanelAutoAspectBars LCD pa=1 16:9->3:2 (ILCE-7C 2.03)",
        ),
        UnifiedPatchEntry(
            pa=0x03DDEB52,
            stock=0xD003,
            patched=0xD005,
            width=2,
            optional=0,
            group_mask=OG_GRP_LCD_DESQUEEZE,
            note="VphCalcPanelAutoAspectBars EVF pa=0 16:9->3:2 (ILCE-7C 2.03)",
        ),
        UnifiedPatchEntry(
            pa=0x03DDEB6E,
            stock=0xD103,
            patched=0xE003,
            width=2,
            optional=0,
            group_mask=OG_GRP_LCD_DESQUEEZE,
            note="VphCalcPanelAutoAspectBars 3:2 LCD pa=2 ia=1 bypass letterbox (ILCE-7C 2.03)",
        ),
    ]


ILCE7C_203_FE_REC_0A_VA = 0x63E7D06C
ILCE7C_203_FE_REC_19_VA = 0x63E8246C
ILCE7C_203_TIER_C_DY = 624
ILCE7C_203_TIER_C_DY_NTSC_24P = 624
ILCE7C_203_TIER_C_DY_PAL_25P = 528
ILCE7C_203_TIER_C_VSTEP_STOCK = 5818
ILCE7C_203_TIER_C_VSTEP_6K = 6888

# Physically verified ILCE-7C FW 2.03 Tier C hardware invariants (v18..v31):
#   1. L0 (Lost CAMOUT_V) master frame budget: TrsSgc_H * (3436 + dy) < budget
#   2. L2 (0x820a CamCore Start Error) floor:  TrsSgc_H >= 722, SGC2_H == 1527 (stock)
#   3. L1 (0x2306 ParamSetError) guard:        FE_REC+0x2F0 output_aspect untouched (== 1)
#   4. Rolling-shutter AE/SHS latch guard:     TIMING hv1.V untouched stock, hv2.H == 723
ILCE7C_203_TRSSGC_H_6K = 722
ILCE7C_203_HV2_H_6K = 723
ILCE7C_203_SGC2_H_STOCK = 1527
ILCE7C_203_PAL_25P_FRAME_BUDGET = 2 * 525 * 2740   # 2,877,000 ticks (40.000 ms)
ILCE7C_203_NTSC_24P_FRAME_BUDGET = 2 * 525 * 2860  # 3,003,000 ticks (41.708 ms)

ILCE7C_203_FORBIDDEN_TIER_C_PAS: Tuple[int, ...] = (
    0x03E7D35C,  # FE_REC_0A+0x2F0 output_aspect (causes L1=0x2306 ParamSetError loop)
    0x03E8275C,  # FE_REC_19+0x2F0 output_aspect (causes L1=0x2306 ParamSetError loop)
    0x03E7D176,  # FE_REC_0A SGC2_H=1527 (lowering causes right-edge dark-green bar)
    0x03E82576,  # FE_REC_19 SGC2_H=1527 (lowering causes right-edge dark-green bar)
    0x03E91CC8,  # TIMING_NTSC[28] hv1.V=2860 (inflating causes mid-frame exposure step)
    0x03E92118,  # TIMING_PAL[27]  hv1.V=2740 (inflating causes mid-frame exposure step)
    0x042911C8,  # RT_T14[27]+0x0c hv1.V (inflating causes mid-frame exposure step)
    0x04291240,  # RT_T14[28]+0x0c hv1.V (inflating causes mid-frame exposure step)
    0x03BBC746,  # FUN_63bbc330 br1 (causes 67% wrap / stair-step / crash)
    0x03BBC74A,  # FUN_63bbc330 br1 (causes 67% wrap / stair-step / crash)
    0x03BBC75C,  # FUN_63bbc330 br1 (causes 67% wrap / stair-step / crash)
)

# Parametric patch formula kinds shared by Python build verification and C runtime.
OG_KIND_CONST = 0          # extra
OG_KIND_ADD_DY = 1         # stock + dy
OG_KIND_ADD_DY_HI16 = 2    # stock + (dy << 16)
OG_KIND_ADD_HALF_DY = 3    # stock + (dy // 2)
OG_KIND_SUB_HALF_DY = 4    # stock - (dy // 2)
OG_KIND_SUB_HALF_HI16 = 5  # stock - ((dy // 2) << 16)
OG_KIND_ADD_QTR_DY = 6     # stock + (dy // 4)
OG_KIND_VSTEP_FE = 7       # (5818 * (3392 + dy) + 1696) // 3392
OG_KIND_MWRAP_D314 = 8     # stock + 95 * dy
OG_KIND_OUTSGC_7018 = 9    # stock + 760 * dy
OG_KIND_IMX_YSTART_LO = 10 # (373 - dy // 2) & 0xFF
OG_KIND_IMX_YSTART_HI = 11 # ((373 - dy // 2) >> 8) & 0xFF
OG_KIND_IMX_YSIZE_LO = 12  # (1706 + dy // 2) & 0xFF
OG_KIND_IMX_YSIZE_HI = 13  # ((1706 + dy // 2) >> 8) & 0xFF


@dataclass(frozen=True)
class ParametricPatchEntry:
    """Single scalar patch entry parameterized by vertical height delta ``dy``."""

    pa: int
    stock: int
    extra: int
    width: int
    optional: int
    kind: int
    group_mask: int
    note: str = ""

    @property
    def va(self) -> int:
        return self.pa + AVCAM_PHYS_DELTA


def eval_parametric_patch(entry: ParametricPatchEntry, dy: int) -> int:
    """Evaluate the exact target register/table scalar for ``entry`` at delta ``dy``."""
    s = entry.stock
    half = dy // 2
    qtr = dy // 4
    k = entry.kind
    if k == OG_KIND_CONST:
        return entry.extra
    if k == OG_KIND_ADD_DY:
        return s + dy
    if k == OG_KIND_ADD_DY_HI16:
        return s + (dy << 16)
    if k == OG_KIND_ADD_HALF_DY:
        return s + half
    if k == OG_KIND_SUB_HALF_DY:
        return s - half
    if k == OG_KIND_SUB_HALF_HI16:
        return s - (half << 16)
    if k == OG_KIND_ADD_QTR_DY:
        return s + qtr
    if k == OG_KIND_VSTEP_FE:
        return (5818 * (3392 + dy) + 1696) // 3392
    if k == OG_KIND_MWRAP_D314:
        return s + 95 * dy
    if k == OG_KIND_OUTSGC_7018:
        return s + 760 * dy
    if k == OG_KIND_IMX_YSTART_LO:
        return (373 - half) & 0xFF
    if k == OG_KIND_IMX_YSTART_HI:
        return ((373 - half) >> 8) & 0xFF
    if k == OG_KIND_IMX_YSIZE_LO:
        return (1706 + half) & 0xFF
    if k == OG_KIND_IMX_YSIZE_HI:
        return ((1706 + half) >> 8) & 0xFF
    raise ValueError(f"Unsupported parametric patch kind {k}")


# Declarative ILCE-7C FW 2.03 Tier C hardware blocks (PA = VA - 0x60000000).
# (val_va, mmio_reg, stock_u32, kind) on DFE descriptor 0x645e2f80
ILCE7C_203_DFE_TIER_C_PARAM_U32: Tuple[Tuple[int, int, int, int], ...] = (
    # Ofmt_L (13 sites, descriptor +0x30 = 0x63e86318)
    (0x63E8632C, 0xFC0A1420, 0x035A0D71, OG_KIND_ADD_DY),
    (0x63E86344, 0xFC0A1434, 0x02FB0D71, OG_KIND_ADD_DY),
    (0x63E86354, 0xFC0A143C, 0x02C60D6C, OG_KIND_ADD_DY),
    (0x63E86384, 0xFC0A1454, 0x02FB0D61, OG_KIND_ADD_DY),
    (0x63E863CC, 0xFC0A1D14, 0x01440101, OG_KIND_SUB_HALF_HI16),
    (0x63E863D4, 0xFC0A1D20, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E86404, 0xFC0A1D44, 0x0D3F0000, OG_KIND_ADD_DY_HI16),
    (0x63E8641C, 0xFC0A1D50, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E8644C, 0xFC0A1D74, 0x0D3F0000, OG_KIND_ADD_DY_HI16),
    (0x63E8648C, 0xFC0A1E74, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E864B4, 0xFC0A1E88, 0x02FB0D3F, OG_KIND_ADD_DY),
    (0x63E864C4, 0xFC0A1E90, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E8653C, 0xFC0A1ECC, 0x02FB0D3F, OG_KIND_ADD_DY),
    # Ofmt_R (13 mirror sites, descriptor +0x34 = 0x63e8711c)
    (0x63E87130, 0xFC0A2420, 0x03910D71, OG_KIND_ADD_DY),
    (0x63E87148, 0xFC0A2434, 0x03320D71, OG_KIND_ADD_DY),
    (0x63E87158, 0xFC0A243C, 0x03320D6C, OG_KIND_ADD_DY),
    (0x63E87188, 0xFC0A2454, 0x032A0D61, OG_KIND_ADD_DY),
    (0x63E871D0, 0xFC0A2D14, 0x01440101, OG_KIND_SUB_HALF_HI16),
    (0x63E871D8, 0xFC0A2D20, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E87208, 0xFC0A2D44, 0x0D3F0000, OG_KIND_ADD_DY_HI16),
    (0x63E87220, 0xFC0A2D50, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E87250, 0xFC0A2D74, 0x0D3F0000, OG_KIND_ADD_DY_HI16),
    (0x63E87290, 0xFC0A2E74, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E872B8, 0xFC0A2E88, 0x032A0D3F, OG_KIND_ADD_DY),
    (0x63E872C8, 0xFC0A2E90, 0x0D710000, OG_KIND_ADD_DY_HI16),
    (0x63E87340, 0xFC0A2ECC, 0x032A0D3F, OG_KIND_ADD_DY),
    # Ofmt_Mwrap (4 sites, descriptor +0x3c = 0x63e86bc4)
    (0x63E86BD8, 0xFC0AD620, 0x02F80D6C, OG_KIND_ADD_DY),
    (0x63E86BE8, 0xFC0AD62C, 0x02F70D6C, OG_KIND_ADD_DY),
    (0x63E86BF8, 0xFC0AD63C, 0x3FFE0D62, OG_KIND_ADD_DY),
    (0x63E86C58, 0xFC0AD314, 0x0004FB72, OG_KIND_MWRAP_D314),
    # Ofmt_OutSgc (1 site, descriptor +0x50 = 0x63e8a290: 760 * (3426 + dy))
    (0x63E8A2AC, 0xFC0A7018, 0x0027BAF0, OG_KIND_OUTSGC_7018),
    # DrvSGC1_L (3 sites, descriptor +0x18 = 0x63e8b39c)
    (0x63E8B3B0, 0xFC0A1224, 0x00000DF1, OG_KIND_ADD_DY),
    (0x63E8B3E0, 0xFC0A1244, 0x02FA0DF1, OG_KIND_ADD_DY),
    (0x63E8B410, 0xFC0A125C, 0x017D0DEF, OG_KIND_ADD_DY),
    # DrvSGC1_R (3 sites, descriptor +0x1c = 0x63e8c9e4; 3 width regs untouched)
    (0x63E8C9F8, 0xFC0A2224, 0x00000DF1, OG_KIND_ADD_DY),
    (0x63E8CA28, 0xFC0A2244, 0x02FA0DF1, OG_KIND_ADD_DY),
    (0x63E8CA58, 0xFC0A225C, 0x02F90DEF, OG_KIND_ADD_DY),
    # Ifmt0_L (4 main + 2 +0xd0/+0xd8 sub-tables)
    (0x63E8ACE0, 0xFC0A1320, 0x03550DE3, OG_KIND_ADD_DY),
    (0x63E8AD18, 0xFC0A1344, 0x02FB0DE3, OG_KIND_ADD_DY),
    (0x63E8AD68, 0xFC0A137C, 0x02FB0DD3, OG_KIND_ADD_DY),
    (0x63E8ADE8, 0xFC0A13BC, 0x0DE30000, OG_KIND_ADD_DY_HI16),
    (0x63E88A24, 0xFC0A1354, 0x02FB0DE3, OG_KIND_ADD_DY),
    (0x63E8CF28, 0xFC0A1354, 0x02FB0DE3, OG_KIND_ADD_DY),
    # Ifmt0_R (4 main + 2 +0xd0/+0xd8 sub-tables)
    (0x63E8BAD0, 0xFC0A2320, 0x038C0DE3, OG_KIND_ADD_DY),
    (0x63E8BB08, 0xFC0A2344, 0x03320DE3, OG_KIND_ADD_DY),
    (0x63E8BB58, 0xFC0A237C, 0x032A0DD3, OG_KIND_ADD_DY),
    (0x63E8BBD8, 0xFC0A23BC, 0x0DE30000, OG_KIND_ADD_DY_HI16),
    (0x63E8C6F8, 0xFC0A2354, 0x03320DE3, OG_KIND_ADD_DY),
    (0x63E8D950, 0xFC0A2354, 0x03320DE3, OG_KIND_ADD_DY),
    # TrsSgc 0xFC0A1564 (NTSC 24p & PAL 25p; 0xFC0A1520 split into aligned U16 V/H below)
    (0x63E89CCC, 0xFC0A1564, 0x0D6C0000, OG_KIND_ADD_DY_HI16),
    (0x63E8A5EC, 0xFC0A1564, 0x0D6C0000, OG_KIND_ADD_DY_HI16),
)

# Backwards-compatible alias for tests inspecting the core 32 DFE U32 sites at dy=624.
ILCE7C_203_DFE_TIER_C_U32_SITES: Tuple[Tuple[int, int, int, int], ...] = tuple(
    (
        va,
        reg,
        stk,
        eval_parametric_patch(
            ParametricPatchEntry(va - AVCAM_PHYS_DELTA, stk, 0, 4, 0, kind, OG_GRP_4K_6K),
            ILCE7C_203_TIER_C_DY,
        ),
    )
    for va, reg, stk, kind in ILCE7C_203_DFE_TIER_C_PARAM_U32
)

# GetDfeDrvParam + RCV_A (4K24p @ 0x63e84a90) and RCV_B (4K25p @ 0x63e84fdc): 12 U16 offsets each.
ILCE7C_203_RCV_OFFSETS: Tuple[Tuple[int, int, str], ...] = (
    (0x34, 3392, "pipe0_in_h_a"),
    (0x48, 3392, "pipe0_in_h_b"),
    (0x54, 3392, "pipe1_in_h_a"),
    (0x68, 3392, "rcv+0x08"),
    (0x74, 3392, "rcv+0x14"),
    (0x78, 3376, "rcv+0x18"),
    (0x8A, 3392, "rcv+0x2a"),
    (0x90, 3437, "rcv+0x30"),
    (0x98, 3392, "rcv+0x38"),
    (0x9C, 3376, "rcv+0x3c"),
    (0xAE, 3392, "rcv+0x4e"),
    (0xB4, 3437, "rcv+0x54"),
)

# Pipe-height U16 descriptors on 0x645e2f80 (+0x44 left, +0x48 right, +0x54 full)
ILCE7C_203_DFE_PIPE_H_SITES: Tuple[Tuple[int, int, int, str], ...] = (
    (0x63E8AFA4, 3437, 4061, "DFE descriptor +0x44 left-pipe height 3437+dy (ILCE-7C 2.03)"),
    (0x63E8BD54, 3437, 4061, "DFE descriptor +0x48 right-pipe height 3437+dy (ILCE-7C 2.03)"),
    (0x63E8C49C, 3437, 4061, "DFE descriptor +0x54 full-width height 3437+dy (ILCE-7C 2.03)"),
)

# FUN_63bbc330 VTOTAL movw #0x1296 -> #0x1496 (3 core sites)
ILCE7C_203_VTOTAL_MOVW_SITES: Tuple[Tuple[int, int, int, str], ...] = (
    (0x63BBC774, 0xF241, 0x1296, "FUN_63bbc330 VTOTAL mode 4 movw r1,#0x1296->#0x1496"),
    (0x63BBC7A4, 0xF241, 0x1296, "FUN_63bbc330 VTOTAL mode 5 movw r1,#0x1296->#0x1496"),
    (0x63BBC81C, 0xF241, 0x1296, "FUN_63bbc330 VTOTAL default movw ip,#0x1296->#0x1496"),
)

# Full FUN_63bbc330 VTOTAL + mode4/mode5/branch6a/branch6b/default sites (14 U16 hw2 patches; br1 excluded!)
ILCE7C_203_VTOTAL_ALL_U16_SITES: Tuple[Tuple[int, int, int, str], ...] = (
    (0x03BBC768, 0x26A5, 0x46A5, "FUN_63bbc330 mode4 movw r6,#0x12a5->#0x14a5"),
    (0x03BBC76C, 0x2CE8, 0x4CE8, "FUN_63bbc330 mode4 movw ip,#0x12e8->#0x14e8"),
    (0x03BBC776, 0x2196, 0x4196, "FUN_63bbc330 VTOTAL mode 4 movw r1,#0x1296->#0x1496"),
    (0x03BBC77C, 0x6670, 0x5680, "FUN_63bbc330 mode4 mov.w r6,#0xf00->#0x1000"),
    (0x03BBC798, 0x26A5, 0x46A5, "FUN_63bbc330 mode5 movw r6,#0x12a5->#0x14a5"),
    (0x03BBC79C, 0x2CE8, 0x4CE8, "FUN_63bbc330 mode5 movw ip,#0x12e8->#0x14e8"),
    (0x03BBC7A6, 0x2196, 0x4196, "FUN_63bbc330 VTOTAL mode 5 movw r1,#0x1296->#0x1496"),
    (0x03BBC7AC, 0x6666, 0x5680, "FUN_63bbc330 mode5 mov.w r6,#0xe60->#0x1000"),
    (0x03BBC7CA, 0x2AA5, 0x4AA5, "FUN_63bbc330 branch6a movw sl,#0x12a5->#0x14a5"),
    (0x03BBC7CE, 0x2CE8, 0x4CE8, "FUN_63bbc330 branch6a movw ip,#0x12e8->#0x14e8"),
    (0x03BBC7D8, 0x6650, 0x5680, "FUN_63bbc330 branch6a mov.w r6,#0xd00->#0x1000"),
    (0x03BBC7E8, 0x6650, 0x5680, "FUN_63bbc330 branch6b mov.w r6,#0xd00->#0x1000"),
    (0x03BBC81A, 0x6666, 0x5680, "FUN_63bbc330 dflt mov.w r6,#0xe60->#0x1000"),
    (0x03BBC81E, 0x2C96, 0x4C96, "FUN_63bbc330 VTOTAL default movw ip,#0x1296->#0x1496"),
)


def _encode_thumb2_movw_hw2(rd: int, imm16: int) -> int:
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    return (imm3 << 12) | (rd << 8) | imm8


def _fe_offset_kind(offset: int) -> int:
    if offset == FE_OFFSET_SCALED:
        return OG_KIND_VSTEP_FE
    if offset in FE_OFFSETS_PLUS_HALF_DY:
        return OG_KIND_ADD_HALF_DY
    if offset in FE_OFFSETS_PLUS_QUARTER_DY:
        return OG_KIND_ADD_QTR_DY
    if offset in FE_OFFSETS_PLUS_DY:
        return OG_KIND_ADD_DY
    raise KeyError(f"Unsupported FE offset {offset:#x}")


def _verify_ilce7c_tier_c_invariants(
    entries: Sequence[ParametricPatchEntry],
    image: bytes,
) -> None:
    """Fail-closed enforcement of every physically verified ILCE-7C FW 2.03 6K invariant."""
    by_pa: Dict[int, ParametricPatchEntry] = {}
    for e in entries:
        if e.pa in by_pa:
            raise ValueError(f"Duplicate PA 0x{e.pa:08x} in ILCE-7C parametric table")
        if e.width not in (1, 2, 4) or (e.pa & (e.width - 1)) != 0:
            raise ValueError(f"Unaligned/invalid width PA 0x{e.pa:08x} w={e.width}")
        if (e.pa & 0xFFF) + e.width > 4096:
            raise ValueError(f"4 KiB page crossing at PA 0x{e.pa:08x} w={e.width}")
        if e.pa in ILCE7C_203_FORBIDDEN_TIER_C_PAS:
            raise ValueError(f"Forbidden Tier C PA 0x{e.pa:08x} ({e.note}) violates silicon invariant")
        by_pa[e.pa] = e

        file_off = e.va - AVCAM_ORIL_BASE
        actual = image[file_off : file_off + e.width]
        if e.optional:
            if actual != b"\x00" * e.width:
                raise ValueError(f"Non-zero optional .bss slot at PA 0x{e.pa:08x}: {actual.hex()}")
        else:
            exp = _pack_scalar(e.stock, e.width)
            if actual != exp:
                raise ValueError(
                    f"Stock mismatch at PA 0x{e.pa:08x} ({e.note}): got {actual.hex()}, expected {exp.hex()}"
                )

    # Verify hardware invariants directly against both verified operating points (NTSC 24p & PAL 25p).
    for pa in (0x03E89C56, 0x03E8A576):
        h = eval_parametric_patch(by_pa[pa], ILCE7C_203_TIER_C_DY_NTSC_24P)
        if h < 722:
            raise ValueError(f"TrsSgc_H at PA 0x{pa:08x} = {h} < 722 (triggers L2=0x820a)")
    for pa in (0x03E91CD0, 0x03E92120):
        h2 = eval_parametric_patch(by_pa[pa], ILCE7C_203_TIER_C_DY_NTSC_24P)
        if h2 != ILCE7C_203_HV2_H_6K:
            raise ValueError(f"TIMING hv2.H at PA 0x{pa:08x} = {h2} != {ILCE7C_203_HV2_H_6K}")

    # Master frame-budget check (>= 10,000 ticks blanking margin) for both NTSC 24p and PAL 25p.
    for label, dy, trs_h_pa, budget, hv1_budget in (
        ("NTSC 24p", ILCE7C_203_TIER_C_DY_NTSC_24P, 0x03E89C56, ILCE7C_203_NTSC_24P_FRAME_BUDGET, 525 * 2860),
        ("PAL 25p", ILCE7C_203_TIER_C_DY_PAL_25P, 0x03E8A576, ILCE7C_203_PAL_25P_FRAME_BUDGET, 525 * 2740),
    ):
        trh = eval_parametric_patch(by_pa[trs_h_pa], dy)
        used = (3436 + dy) * trh
        if budget - used < 10_000:
            raise ValueError(f"{label} frame budget margin too tight: {used} / {budget}")
        hv2_used = (1718 + dy // 2) * ILCE7C_203_HV2_H_6K
        if hv2_used >= hv1_budget:
            raise ValueError(f"{label} hv2 readout {hv2_used} exceeds stock hv1 {hv1_budget}")
        for e in entries:
            if not (e.group_mask & OG_GRP_4K_6K):
                continue
            pv = eval_parametric_patch(e, dy)
            if pv < 0 or pv >= (1 << (8 * e.width)):
                raise ValueError(f"{label} overflow at PA 0x{e.pa:08x}: {pv:#x} for width {e.width}")
            if pv == e.stock:
                raise ValueError(f"{label} no-op patch at PA 0x{e.pa:08x} ({e.note})")


def build_ilce7c_203_tier_c_parametric_entries(
    image: bytes,
    *,
    include_bss: bool = True,
) -> Tuple[ParametricPatchEntry, ...]:
    """Return all 250 verified parametric entries (Tier A + Tier C 6K) for ILCE-7C FW 2.03."""
    av_base = 0x635C6000
    entries: List[ParametricPatchEntry] = [
        ParametricPatchEntry(
            pa=e.pa,
            stock=e.stock,
            extra=e.patched,
            width=e.width,
            optional=e.optional,
            kind=OG_KIND_CONST,
            group_mask=e.group_mask,
            note=e.note,
        )
        for e in _build_ilce7c_203_tier_a_entries()
    ]

    # 1. Defensive S-Ele guard (se=0 under normal operation) + SyncRCCalc 3:2 full-frame bypass
    entries.extend(
        [
            ParametricPatchEntry(
                pa=0x0393CD08,
                stock=0x603F,
                extra=0xBF00,
                width=2,
                optional=0,
                kind=OG_KIND_CONST,
                group_mask=OG_GRP_4K_6K,
                note="S-Ele Refresh ng force exception defensive guard: str r7,[r7] -> nop",
            ),
            ParametricPatchEntry(
                pa=0x0396502E,
                stock=0xD01E,
                extra=0xBF00,
                width=2,
                optional=0,
                kind=OG_KIND_CONST,
                group_mask=OG_GRP_4K_6K,
                note="SyncRCCalc.cpp full-frame 3:2 no-crop bypass: beq -> nop",
            ),
        ]
    )

    # 2. FUN_63bbc330 VTOTAL + mode4/mode5/branch6a/branch6b/default (14 sites; br1 excluded)
    for pa, st, pt, note in ILCE7C_203_VTOTAL_ALL_U16_SITES:
        entries.append(ParametricPatchEntry(pa, st, pt, 2, 0, OG_KIND_CONST, OG_GRP_4K_6K, note))

    # 3. FE_REC_0A (PAL 25p) & FE_REC_19 (NTSC 24p): 65 vertical offsets each (0x0FA & 0x2F0 excluded)
    for rec_label, rec_va in (("FE_REC_0A", ILCE7C_203_FE_REC_0A_VA), ("FE_REC_19", ILCE7C_203_FE_REC_19_VA)):
        rec_off = rec_va - av_base
        for d in FE_ALL_OFFSETS:
            if d == 0x0FA:
                continue  # IMX410 has +0x0FA == 0
            stock_val = struct.unpack_from("<H", image, rec_off + d)[0]
            entries.append(
                ParametricPatchEntry(
                    pa=(rec_va + d) - AVCAM_PHYS_DELTA,
                    stock=stock_val,
                    extra=0,
                    width=2,
                    optional=0,
                    kind=_fe_offset_kind(d),
                    group_mask=OG_GRP_4K_6K,
                    note=f"{rec_label}+0x{d:03x} (ILCE-7C 2.03 Tier C)",
                )
            )

    # 4. GetDfeDrvParam + RCV_A (4K24p) / RCV_B (4K25p): 12 U16 height offsets each
    for label, base_va in (("4K24p/RCV_A", 0x63E84A90), ("4K25p/RCV_B", 0x63E84FDC)):
        for off_b, stk, field_name in ILCE7C_203_RCV_OFFSETS:
            entries.append(
                ParametricPatchEntry(
                    pa=(base_va + off_b) - AVCAM_PHYS_DELTA,
                    stock=stk,
                    extra=0,
                    width=2,
                    optional=0,
                    kind=OG_KIND_ADD_DY,
                    group_mask=OG_GRP_4K_6K,
                    note=f"GetDfeDrvParam {label} {field_name} ({stk}+dy)",
                )
            )

    # 5. DFE U32 register scripts (Ofmt_L/R, Mwrap, OutSgc, DrvSGC1_L/R, Ifmt0_L/R, TrsSgc 1564)
    for val_va, reg, stock_u32, kind in ILCE7C_203_DFE_TIER_C_PARAM_U32:
        entries.append(
            ParametricPatchEntry(
                pa=val_va - AVCAM_PHYS_DELTA,
                stock=stock_u32,
                extra=0,
                width=4,
                optional=0,
                kind=kind,
                group_mask=OG_GRP_4K_6K,
                note=f"DFE 0x{reg:08x} (ILCE-7C 2.03 Tier C)",
            )
        )

    # 6. TrsSgc 0xFC0A1520 split into aligned U16 V (3436+dy) and H (-> 722) for NTSC 24p & PAL 25p
    for label, pa_v, stk_h in (("NTSC 24p", 0x03E89C54, 835), ("PAL 25p", 0x03E8A574, 822)):
        entries.append(
            ParametricPatchEntry(
                pa=pa_v,
                stock=3436,
                extra=0,
                width=2,
                optional=0,
                kind=OG_KIND_ADD_DY,
                group_mask=OG_GRP_4K_6K,
                note=f"TrsSgc {label} 0xfc0a1520 V (3436+dy)",
            )
        )
        entries.append(
            ParametricPatchEntry(
                pa=pa_v + 2,
                stock=stk_h,
                extra=ILCE7C_203_TRSSGC_H_6K,
                width=2,
                optional=0,
                kind=OG_KIND_CONST,
                group_mask=OG_GRP_4K_6K,
                note=f"TrsSgc {label} 0xfc0a1520 H ({stk_h}->{ILCE7C_203_TRSSGC_H_6K})",
            )
        )

    # 7. DFE ROI pipe-height U16 descriptors (+0x44 left, +0x48 right, +0x54 full)
    for va, stock_u16, _patched_u16, note in ILCE7C_203_DFE_PIPE_H_SITES:
        entries.append(
            ParametricPatchEntry(
                pa=va - AVCAM_PHYS_DELTA,
                stock=stock_u16,
                extra=0,
                width=2,
                optional=0,
                kind=OG_KIND_ADD_DY,
                group_mask=OG_GRP_4K_6K,
                note=note,
            )
        )

    # 8. IMX410 t20 Y_START, TIMING hv2.H/hv2.V (hv1.V strictly untouched!), SIZE_ROWS, IMX410 REGLIST
    entries.extend(
        [
            ParametricPatchEntry(0x03E913AA, 324, 0, 2, 0, OG_KIND_SUB_HALF_DY, OG_GRP_4K_6K, "IMX410 t20[27] PAL Y_START (324-dy/2)"),
            ParametricPatchEntry(0x03E913B2, 324, 0, 2, 0, OG_KIND_SUB_HALF_DY, OG_GRP_4K_6K, "IMX410 t20[28] NTSC Y_START (324-dy/2)"),
            ParametricPatchEntry(0x03E91CD0, 836, ILCE7C_203_HV2_H_6K, 4, 0, OG_KIND_CONST, OG_GRP_4K_6K, f"TIMING_NTSC[28] hv2.H 836->{ILCE7C_203_HV2_H_6K} (hv1.V stock 2860)"),
            ParametricPatchEntry(0x03E91CD4, 1718, 0, 4, 0, OG_KIND_ADD_HALF_DY, OG_GRP_4K_6K, "TIMING_NTSC[28] hv2.V (1718+dy/2)"),
            ParametricPatchEntry(0x03E92120, 823, ILCE7C_203_HV2_H_6K, 4, 0, OG_KIND_CONST, OG_GRP_4K_6K, f"TIMING_PAL[27] hv2.H 823->{ILCE7C_203_HV2_H_6K} (hv1.V stock 2740)"),
            ParametricPatchEntry(0x03E92124, 1718, 0, 4, 0, OG_KIND_ADD_HALF_DY, OG_GRP_4K_6K, "TIMING_PAL[27] hv2.V (1718+dy/2)"),
            ParametricPatchEntry(0x03E92B4C, 3376, 0, 4, 0, OG_KIND_ADD_DY, OG_GRP_4K_6K, "SIZE_ROWS[27] PAL v_active (3376+dy)"),
            ParametricPatchEntry(0x03E92B98, 3376, 0, 4, 0, OG_KIND_ADD_DY, OG_GRP_4K_6K, "SIZE_ROWS[28] NTSC v_active (3376+dy)"),
            ParametricPatchEntry(0x045E5536, 0x75, 0, 1, 0, OG_KIND_IMX_YSTART_LO, OG_GRP_4K_6K, "IMX410 reg 0x0794 Y_START_lo (373-dy/2)"),
            ParametricPatchEntry(0x045E554E, 0x01, 0, 1, 0, OG_KIND_IMX_YSTART_HI, OG_GRP_4K_6K, "IMX410 reg 0x050c Y_START_hi (373-dy/2)"),
            ParametricPatchEntry(0x045E5566, 0xAA, 0, 1, 0, OG_KIND_IMX_YSIZE_LO, OG_GRP_4K_6K, "IMX410 reg 0x0236 Y_SIZE_lo (1706+dy/2)"),
            ParametricPatchEntry(0x045E557E, 0x06, 0, 1, 0, OG_KIND_IMX_YSIZE_HI, OG_GRP_4K_6K, "IMX410 reg 0x0237 Y_SIZE_hi (1706+dy/2)"),
        ]
    )

    if include_bss:
        entries.extend(
            [
                ParametricPatchEntry(0x0429120C, 3376, 0, 4, 1, OG_KIND_ADD_DY, OG_GRP_4K_6K, "RT_T14[27]+0x50 PAL v_active (3376+dy)"),
                ParametricPatchEntry(0x04291224, 823, ILCE7C_203_HV2_H_6K, 4, 1, OG_KIND_CONST, OG_GRP_4K_6K, f"RT_T14[27]+0x68 PAL hv2.H 823->{ILCE7C_203_HV2_H_6K}"),
                ParametricPatchEntry(0x04291228, 1718, 0, 4, 1, OG_KIND_ADD_HALF_DY, OG_GRP_4K_6K, "RT_T14[27]+0x6c PAL hv2.V (1718+dy/2)"),
                ParametricPatchEntry(0x04291284, 3376, 0, 4, 1, OG_KIND_ADD_DY, OG_GRP_4K_6K, "RT_T14[28]+0x50 NTSC v_active (3376+dy)"),
                ParametricPatchEntry(0x0429129C, 836, ILCE7C_203_HV2_H_6K, 4, 1, OG_KIND_CONST, OG_GRP_4K_6K, f"RT_T14[28]+0x68 NTSC hv2.H 836->{ILCE7C_203_HV2_H_6K}"),
                ParametricPatchEntry(0x042912A0, 1718, 0, 4, 1, OG_KIND_ADD_HALF_DY, OG_GRP_4K_6K, "RT_T14[28]+0x6c NTSC hv2.V (1718+dy/2)"),
            ]
        )

    entries.sort(key=lambda e: (e.pa, e.group_mask))
    _verify_ilce7c_tier_c_invariants(entries, image)
    return tuple(entries)


def _build_ilce7c_203_tier_c_entries(
    image: bytes,
    *,
    dy: int = ILCE7C_203_TIER_C_DY_NTSC_24P,
    include_bss: bool = True,
) -> List[UnifiedPatchEntry]:
    """Evaluate verified ILCE-7C FW 2.03 Tier C parametric entries at ``dy`` into flat entries."""
    return [
        UnifiedPatchEntry(
            pa=e.pa,
            stock=e.stock,
            patched=eval_parametric_patch(e, dy),
            width=e.width,
            optional=e.optional,
            group_mask=e.group_mask,
            note=e.note,
        )
        for e in build_ilce7c_203_tier_c_parametric_entries(image, include_bss=include_bss)
        if e.group_mask & OG_GRP_4K_6K
    ]


def build_unified_entries(
    target: str,
    *,
    include_bss: bool = True,
    extra_tier2_sites: Sequence[PatchSite] = (),
    dd8f_image: Optional[bytes] = None,
    target_image: Optional[bytes] = None,
    translator=None,
    verify_libmpr: bool = True,
    libmpr_bytes: Optional[bytes] = None,
    include_tier_c: bool = False,
    tier_c_dy: int = ILCE7C_203_TIER_C_DY_NTSC_24P,
) -> Tuple[UnifiedPatchEntry, ...]:
    """Build and fail-closed verify the unified OpenGate v3 scalar patch table for ``target``."""
    get_target_pin(target)

    if target == "ilce_7c_203":
        if target_image is None:
            target_image = (PROJECT_ROOT / TARGET_PINS["ilce_7c_203"].avcam_rel_path).read_bytes()
        verify_oril_for_target(target_image, "ilce_7c_203")
        raw_7c = list(_build_ilce7c_203_tier_a_entries())
        if include_tier_c:
            raw_7c.extend(_build_ilce7c_203_tier_c_entries(target_image, dy=tier_c_dy, include_bss=include_bss))
        final_entries = _merge_and_validate_entries(raw_7c)
        verify_unified_entries_against_image(final_entries, target_image, "ilce_7c_203")
        if verify_libmpr:
            if libmpr_bytes is None:
                libmpr_bytes = (PROJECT_ROOT / TARGET_PINS["ilce_7c_203"].libmpr_rel_path).read_bytes()
            verify_libmpr_for_target(libmpr_bytes, "ilce_7c_203")
        return final_entries

    if dd8f_image is None:
        dd8f_image = resolve_target_avcam_path("ilce_6400").read_bytes()
    verify_oril_for_target(dd8f_image, "ilce_6400")

    spec_t1 = build_patch_b_v4_spec(dd8f_image, include_bss=include_bss)
    spec_t2 = build_tier2_5k1_safe_spec(dd8f_image, extra_sites=extra_tier2_sites)
    spec_t3 = build_patch_a_v4_spec(
        dd8f_image,
        include_bss=include_bss,
        include_all_24p_exits=True,
        include_syncrccalc=False,
    )
    spec_25p = build_mode10_25p_pal_timing_spec(dd8f_image, include_bss=include_bss)
    spec_syncrc = build_syncrccalc_bypass_spec(dd8f_image)
    spec_lcd = build_lcd_desqueeze_spec(dd8f_image)

    raw_entries: List[UnifiedPatchEntry] = []
    for s in spec_t1.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, OG_GRP_4K_6K))
    for s in spec_t2.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, OG_GRP_4K_5K1))
    for s in spec_t3.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, _patch_a_group_mask(s)))
    for s in spec_25p.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, OG_GRP_HD_M10_25P_TIME))
    for s in spec_syncrc.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, OG_GRP_HD_SYNCRCCALC))
    for s in spec_lcd.sites:
        raw_entries.extend(_decompose_site_to_scalars(s, OG_GRP_LCD_DESQUEEZE))

    canonical = _merge_and_validate_entries(raw_entries)
    verify_unified_entries_against_image(canonical, dd8f_image, "ilce_6400")

    if target == "ilce_6400":
        final_entries = canonical
    elif target == "ilce_6400_8257":
        if translator is None:
            translator = _load_xbuild_translator_dd8f_to_90d5()
        if target_image is None:
            target_image = translator.new.image
        translated: List[UnifiedPatchEntry] = []
        unmatched: List[str] = []
        for e in canonical:
            tr = translator.translate(e.va)
            if tr.new is None:
                unmatched.append(f"PA 0x{e.pa:08x} ({e.note}: {tr.method})")
                continue
            dst_pa = tr.new - AVCAM_PHYS_DELTA
            translated.append(
                UnifiedPatchEntry(
                    pa=dst_pa,
                    stock=e.stock,
                    patched=e.patched,
                    width=e.width,
                    optional=e.optional,
                    group_mask=e.group_mask,
                    note=e.note,
                )
            )
        if unmatched:
            raise ValueError(
                f"Fail-closed: {len(unmatched)} unmatched site(s) translating "
                f"ilce_6400 -> ilce_6400_8257: " + "; ".join(unmatched[:10])
            )
        final_entries = _merge_and_validate_entries(translated)
        verify_unified_entries_against_image(final_entries, target_image, "ilce_6400_8257")
    else:
        raise ValueError(f"Unsupported target {target!r}")

    if verify_libmpr:
        if libmpr_bytes is None:
            libmpr_bytes = resolve_target_libmpr_path(target).read_bytes()
        verify_libmpr_for_target(libmpr_bytes, target)

    return final_entries


def _format_group_mask_expr(mask: int) -> str:
    parts: List[str] = []
    for bit, name in (
        (OG_GRP_4K_6K, "OG_GRP_4K_6K"),
        (OG_GRP_4K_5K1, "OG_GRP_4K_5K1"),
        (OG_GRP_HD_M10_CORE, "OG_GRP_HD_M10_CORE"),
        (OG_GRP_HD_M10_UNCROP, "OG_GRP_HD_M10_UNCROP"),
        (OG_GRP_HD_M10_24P_TIME, "OG_GRP_HD_M10_24P_TIME"),
        (OG_GRP_HD_SYNCRCCALC, "OG_GRP_HD_SYNCRCCALC"),
        (OG_GRP_HD_M10_25P_TIME, "OG_GRP_HD_M10_25P_TIME"),
        (OG_GRP_LCD_DESQUEEZE, "OG_GRP_LCD_DESQUEEZE"),
    ):
        if mask & bit:
            parts.append(name)
    return " | ".join(parts) if parts else f"0x{mask:04x}u"


def _format_scalar_hex(val: int, width: int) -> str:
    digits = width * 2
    return f"0x{val:0{digits}x}u"


def export_c_header(
    target: str,
    *,
    out_path: Optional[Path] = None,
    include_bss: bool = True,
    extra_tier2_sites: Sequence[PatchSite] = (),
    dd8f_image: Optional[bytes] = None,
    target_image: Optional[bytes] = None,
    translator=None,
    verify_libmpr: bool = True,
    libmpr_bytes: Optional[bytes] = None,
    include_tier_c: bool = False,
) -> str:
    """Generate a deterministic, self-contained OpenGate v3 C header for ``target``."""
    pin = get_target_pin(target)

    if target == "ilce_7c_203" and include_tier_c:
        if target_image is None:
            target_image = (PROJECT_ROOT / pin.avcam_rel_path).read_bytes()
        verify_oril_for_target(target_image, target)
        if verify_libmpr:
            if libmpr_bytes is None:
                libmpr_bytes = (PROJECT_ROOT / pin.libmpr_rel_path).read_bytes()
            verify_libmpr_for_target(libmpr_bytes, target)
        p_entries = build_ilce7c_203_tier_c_parametric_entries(target_image, include_bss=include_bss)
        cnt_4k_6k = sum(1 for e in p_entries if e.group_mask & OG_GRP_4K_6K)
        cnt_4k_5k1 = sum(1 for e in p_entries if e.group_mask & OG_GRP_4K_5K1)
        cnt_lcd_desq = sum(1 for e in p_entries if e.group_mask & OG_GRP_LCD_DESQUEEZE)
        lines: List[str] = [
            "/* Auto-generated by src/a6400/avcam/og_patch_specs.py (fail-closed, parametric Tier C). Do not edit manually. */",
            f"/* Target: {pin.name} -- ILCE-7C FW 2.03 (8.2.7.6, IMX410) Tier A 5.1K + Tier C 6K (24p 6000x4000 / 25p 6000x3920) */",
            f"/* av-cam.bin ({pin.avcam_build_id}) SHA-256: {pin.avcam_sha256} */",
            f"/* libmpr.so SHA-256: {pin.libmpr_sha256} */",
            "#ifndef OG_GENERATED_TABLES_H",
            "#define OG_GENERATED_TABLES_H",
            "",
            f'#define OG_TARGET_NAME           "{pin.name}"',
            f'#define OG_AVCAM_SHA256          "{pin.avcam_sha256}"',
            f'#define OG_LIBMPR_SHA256         "{pin.libmpr_sha256}"',
            "",
            f"#define AVCAM_PHYS_BASE          0x{pin.oril_pa:08X}u",
            f"#define ORIL_MAGIC_0             0x{ORIL_MAGIC_0:08X}u",
            f"#define ORIL_MAGIC_1             0x{ORIL_MAGIC_1:08X}u",
            f"#define ORIL_VERSION             0x{ORIL_VERSION:08X}u",
            f"#define ORIL_DATA_VA_EXP         0x{pin.oril_data_va:08X}u",
            f"#define ORIL_DATA_SZ_EXP         0x{pin.oril_data_sz:08X}u",
            "",
            f"#define LIBMPR_REF_BASE          0x{pin.libmpr_ref_base:08X}u",
            f"#define LIBMPR_TKHD_HOOK_OFF     0x{pin.libmpr_tkhd_hook_off:08X}u",
            f"#define LIBMPR_TKHD_HOOK_VA      0x{pin.libmpr_tkhd_hook_va:08X}u",
            f"#define LIBMPR_TKHD_RET_VA       0x{pin.libmpr_tkhd_ret_va:08X}u",
            f'#define LIBMPR_TKHD_PROLOGUE     "{pin.libmpr_tkhd_prologue}"',
            f"#define LIBMPR_TKHD_PROLOGUE_LEN {len(pin.libmpr_tkhd_prologue) // 2}u",
            "",
            "/* Target capabilities & physically verified 6K vertical deltas. */",
            "#define OG_HAS_6K_PARAMETRIC     1u",
            "#define OG_HAS_LCD_DESQUEEZE     1u",
            f"#define OG_TIER_C_DY_NTSC_24P    {ILCE7C_203_TIER_C_DY_NTSC_24P}",
            f"#define OG_TIER_C_DY_PAL_25P     {ILCE7C_203_TIER_C_DY_PAL_25P}",
            "",
            "/* Patch group bitmasks (select one 4K tier cleanly). */",
            "#define OG_GRP_4K_6K             (1u << 0) /* Tier C: 6K OpenGate (24p 6000x4000 / 25p 6000x3920) */",
            "#define OG_GRP_4K_5K1            (1u << 1) /* Tier A: 5.1K-Safe (1-site SyncRCCalc tbb[0], 0 FE bytes) */",
            "#define OG_GRP_HD_M10_CORE       (1u << 2)",
            "#define OG_GRP_HD_M10_UNCROP     (1u << 3)",
            "#define OG_GRP_HD_M10_24P_TIME   (1u << 4)",
            "#define OG_GRP_HD_SYNCRCCALC     (1u << 5)",
            "#define OG_GRP_HD_M10_25P_TIME   (1u << 6)",
            "#define OG_GRP_LCD_DESQUEEZE     (1u << 7) /* Display: Rear LCD & EVF 3:2 LiveView desqueeze (3 sites) */",
            f"#define OG_GRP_ALL               0x{OG_GRP_ALL:04X}u",
            "",
            f"#define OG_PATCH_COUNT                 {len(p_entries)}u",
            f"#define OG_PATCH_COUNT_4K_6K           {cnt_4k_6k}u",
            f"#define OG_PATCH_COUNT_4K_5K1          {cnt_4k_5k1}u",
            "#define OG_PATCH_COUNT_HD_M10_CORE     0u",
            "#define OG_PATCH_COUNT_HD_M10_UNCROP   0u",
            "#define OG_PATCH_COUNT_HD_M10_24P_TIME 0u",
            "#define OG_PATCH_COUNT_HD_SYNCRCCALC   0u",
            "#define OG_PATCH_COUNT_HD_M10_25P_TIME 0u",
            f"#define OG_PATCH_COUNT_LCD_DESQUEEZE   {cnt_lcd_desq}u",
            "",
            "#ifndef __ASSEMBLER__",
            "#include <stdint.h>",
            "",
            "typedef struct {",
            "    uint32_t pa;",
            "    uint32_t stock;",
            "    uint32_t extra;      /* target scalar when kind == 0 (CONST) */",
            "    uint8_t  width;      /* 1, 2, or 4 bytes */",
            "    uint8_t  optional;   /* 1 for runtime .bss slots */",
            "    uint8_t  kind;       /* OG_KIND_* parametric formula id (0..13) */",
            "    uint8_t  group_mask; /* bitmask of OG_GRP_* flags */",
            "} og_patch_entry_t;",
            "",
            "#ifndef OG_PATCH_TABLE_DECL",
            '#define OG_PATCH_TABLE_DECL __attribute__((visibility("default"), aligned(8))) const og_patch_entry_t OG_PATCHES[OG_PATCH_COUNT]',
            "#endif",
            "",
            "OG_PATCH_TABLE_DECL = {",
        ]
        for e in p_entries:
            st_s = _format_scalar_hex(e.stock, e.width)
            ex_s = _format_scalar_hex(e.extra, e.width) if e.kind == OG_KIND_CONST else "0x00000000u"
            grp_s = _format_group_mask_expr(e.group_mask)
            safe_note = e.note.replace("*/", "* /")
            lines.append(
                f"    {{0x{e.pa:08x}u, {st_s:>11s}, {ex_s:>11s}, {e.width}u, {e.optional}u, {e.kind:2d}u, (uint8_t)({grp_s})}}, /* {safe_note} */"
            )
        lines.extend(
            [
                "};",
                "",
                "#endif /* !__ASSEMBLER__ */",
                "#endif /* OG_GENERATED_TABLES_H */",
                "",
            ]
        )
        header = "\n".join(lines)
        if out_path is not None:
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(header, encoding="utf-8", newline="\n")
        return header

    entries = build_unified_entries(
        target,
        include_bss=include_bss,
        extra_tier2_sites=extra_tier2_sites,
        dd8f_image=dd8f_image,
        target_image=target_image,
        translator=translator,
        verify_libmpr=verify_libmpr,
        libmpr_bytes=libmpr_bytes,
        include_tier_c=include_tier_c,
    )

    cnt_4k_6k = sum(1 for e in entries if e.group_mask & OG_GRP_4K_6K)
    cnt_4k_5k1 = sum(1 for e in entries if e.group_mask & OG_GRP_4K_5K1)
    cnt_hd_core = sum(1 for e in entries if e.group_mask & OG_GRP_HD_M10_CORE)
    cnt_hd_uncrop = sum(1 for e in entries if e.group_mask & OG_GRP_HD_M10_UNCROP)
    cnt_hd_24p = sum(1 for e in entries if e.group_mask & OG_GRP_HD_M10_24P_TIME)
    cnt_hd_syncrc = sum(1 for e in entries if e.group_mask & OG_GRP_HD_SYNCRCCALC)
    cnt_hd_25p = sum(1 for e in entries if e.group_mask & OG_GRP_HD_M10_25P_TIME)
    cnt_lcd_desq = sum(1 for e in entries if e.group_mask & OG_GRP_LCD_DESQUEEZE)

    lines: List[str] = [
        "/* Auto-generated by src/a6400/avcam/og_patch_specs.py (fail-closed). Do not edit manually. */",
        f"/* Target: {pin.name} -- {pin.description} */",
        f"/* av-cam.bin ({pin.avcam_build_id}) SHA-256: {pin.avcam_sha256} */",
        f"/* libmpr.so SHA-256: {pin.libmpr_sha256} */",
        "#ifndef OG_GENERATED_TABLES_H",
        "#define OG_GENERATED_TABLES_H",
        "",
        f'#define OG_TARGET_NAME           "{pin.name}"',
        f'#define OG_AVCAM_SHA256          "{pin.avcam_sha256}"',
        f'#define OG_LIBMPR_SHA256         "{pin.libmpr_sha256}"',
        "",
        f"#define AVCAM_PHYS_BASE          0x{pin.oril_pa:08X}u",
        f"#define ORIL_MAGIC_0             0x{ORIL_MAGIC_0:08X}u",
        f"#define ORIL_MAGIC_1             0x{ORIL_MAGIC_1:08X}u",
        f"#define ORIL_VERSION             0x{ORIL_VERSION:08X}u",
        f"#define ORIL_DATA_VA_EXP         0x{pin.oril_data_va:08X}u",
        f"#define ORIL_DATA_SZ_EXP         0x{pin.oril_data_sz:08X}u",
        "",
        f"#define LIBMPR_REF_BASE          0x{pin.libmpr_ref_base:08X}u",
        f"#define LIBMPR_TKHD_HOOK_OFF     0x{pin.libmpr_tkhd_hook_off:08X}u",
        f"#define LIBMPR_TKHD_HOOK_VA      0x{pin.libmpr_tkhd_hook_va:08X}u",
        f"#define LIBMPR_TKHD_RET_VA       0x{pin.libmpr_tkhd_ret_va:08X}u",
        f'#define LIBMPR_TKHD_PROLOGUE     "{pin.libmpr_tkhd_prologue}"',
        f"#define LIBMPR_TKHD_PROLOGUE_LEN {len(pin.libmpr_tkhd_prologue) // 2}u",
        "",
        "/* Patch group bitmasks (select one 4K tier and/or one HD tier cleanly). */",
        "#define OG_GRP_4K_6K             (1u << 0) /* Tier 1: 4K 6K-FullGate (Patch B v4, 209 sites) */",
        "#define OG_GRP_4K_5K1            (1u << 1) /* Tier 2: 4K 5.1K-Safe (1-site post-RSZ6K SyncRCCalc tbb[0] 3:2 crop, 0 FE bytes) */",
        "#define OG_GRP_HD_M10_CORE       (1u << 2) /* Tier 3: HD M10 drive-key exits + S-Ele guard */",
        "#define OG_GRP_HD_M10_UNCROP     (1u << 3) /* Tier 3: Patch A v4 CamCore 0x44 uncrop + aspect + col 12 */",
        "#define OG_GRP_HD_M10_24P_TIME   (1u << 4) /* Tier 3: Mode 10 24p lockstep timing (1820 -> 2275) */",
        "#define OG_GRP_HD_SYNCRCCALC     (1u << 5) /* Tier 3 optional: SyncRCCalc full-frame no-crop bypass */",
        "#define OG_GRP_HD_M10_25P_TIME   (1u << 6) /* Tier 3: Mode 10 PAL 25p lockstep timing (660x2180 -> 600x2400) */",
        "#define OG_GRP_LCD_DESQUEEZE     (1u << 7) /* Display: Rear LCD & EVF 3:2 LiveView desqueeze (2 sites) */",
        "",
        "#define OG_GRP_HD_PATCH_A_V4     (OG_GRP_HD_M10_CORE | OG_GRP_HD_M10_UNCROP)",
        "#define OG_GRP_HD_A3_SYNCRC      (OG_GRP_HD_M10_CORE | OG_GRP_HD_SYNCRCCALC)",
        "#define OG_GRP_HD_COMBINED       (OG_GRP_HD_M10_CORE | OG_GRP_HD_M10_UNCROP | OG_GRP_HD_SYNCRCCALC)",
        f"#define OG_GRP_ALL               0x{OG_GRP_ALL:04X}u",
        "",
        f"#define OG_PATCH_COUNT                 {len(entries)}u",
        f"#define OG_PATCH_COUNT_4K_6K           {cnt_4k_6k}u",
        f"#define OG_PATCH_COUNT_4K_5K1          {cnt_4k_5k1}u",
        f"#define OG_PATCH_COUNT_HD_M10_CORE     {cnt_hd_core}u",
        f"#define OG_PATCH_COUNT_HD_M10_UNCROP   {cnt_hd_uncrop}u",
        f"#define OG_PATCH_COUNT_HD_M10_24P_TIME {cnt_hd_24p}u",
        f"#define OG_PATCH_COUNT_HD_SYNCRCCALC   {cnt_hd_syncrc}u",
        f"#define OG_PATCH_COUNT_HD_M10_25P_TIME {cnt_hd_25p}u",
        f"#define OG_PATCH_COUNT_LCD_DESQUEEZE   {cnt_lcd_desq}u",
        "",
        "#ifndef __ASSEMBLER__",
        "#include <stdint.h>",
        "",
        "typedef struct {",
        "    uint32_t pa;",
        "    uint32_t stock;",
        "    uint32_t patched;",
        "    uint8_t  width;      /* 1, 2, or 4 bytes */",
        "    uint8_t  optional;   /* 1 for runtime .bss slots that may be 0 pre-init */",
        "    uint16_t group_mask; /* bitmask of OG_GRP_* flags */",
        "} og_patch_entry_t;",
        "",
        "#ifndef OG_PATCH_TABLE_DECL",
        '#define OG_PATCH_TABLE_DECL __attribute__((visibility("default"))) const og_patch_entry_t OG_PATCHES[OG_PATCH_COUNT]',
        "#endif",
        "",
        "OG_PATCH_TABLE_DECL = {",
    ]

    for e in entries:
        st_s = _format_scalar_hex(e.stock, e.width)
        pt_s = _format_scalar_hex(e.patched, e.width)
        grp_s = _format_group_mask_expr(e.group_mask)
        safe_note = e.note.replace("*/", "* /")
        lines.append(
            f"    {{0x{e.pa:08x}u, {st_s:>11s}, {pt_s:>11s}, {e.width}u, {e.optional}u, (uint16_t)({grp_s})}}, /* {safe_note} */"
        )

    lines.extend(
        [
            "};",
            "",
            "#endif /* !__ASSEMBLER__ */",
            "#endif /* OG_GENERATED_TABLES_H */",
            "",
        ]
    )

    header = "\n".join(lines)
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(header, encoding="utf-8", newline="\n")
    return header


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic OpenGate v3 C-header table generator (fail-closed)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_hdr = sub.add_parser("export-c-header", help="Export verified C header for a pinned target.")
    p_hdr.add_argument("--target", required=True, choices=sorted(TARGET_PINS))
    p_hdr.add_argument("--out", type=Path, required=True, help="Output .h path")
    p_hdr.add_argument("--no-bss", action="store_true", help="Exclude runtime .bss slots")
    p_hdr.add_argument("--skip-libmpr-verify", action="store_true", help="Skip local libmpr.so verification")
    p_hdr.add_argument("--include-tier-c", action="store_true", help="Include opt-in Tier C 6K entries (ilce_7c_203)")

    args = parser.parse_args(argv)
    if args.cmd == "export-c-header":
        export_c_header(
            args.target,
            out_path=args.out,
            include_bss=not args.no_bss,
            verify_libmpr=not args.skip_libmpr_verify,
            include_tier_c=args.include_tier_c,
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
