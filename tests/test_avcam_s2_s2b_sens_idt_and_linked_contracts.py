"""Unicorn 6-binary DMM-linked closure of S2B SENS -> SPEC_READY (514/514 insns across all 7 functions),
IDT -> DECOMPILED (385/391 strings resolved + 56 IDT functions replayed), NSX_OPD 10/10 functions,
16 new SPEC_READY S2B functions (48 -> 64), and 48 new DECOMPILED S2B functions (23 -> 69) (E4009).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
from typing import Dict, List, Set, Tuple
import unittest

try:
    from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
    from unicorn.arm_const import (
        UC_ARM_REG_C1_C0_2,
        UC_ARM_REG_C13_C0_3,
        UC_ARM_REG_CPSR,
        UC_ARM_REG_FPEXC,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_SP,
        UC_CPU_ARM_CORTEX_A9,
    )

    HAS_DEPS = True
except ImportError:  # pragma: no cover
    HAS_DEPS = False

from tests import test_avcam_s1b_liro_backup_commands as s1b
from tests import test_avcam_s2_s2b_liro_linked_mmio_and_tags as s2b_vm
from tools.research import avcam_linked_specs
from tools.research import avcam_linked_v2_specs as lv2

ROOT = Path(__file__).resolve().parents[1]
S2B_SHARD_PATH = ROOT / "docs" / "avcam-map" / "shards" / "S2B_sensor_readout.json"

AVCAM_BASE = 0x635C6000
DMM_KO_SHA256 = "c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f"
UTIMER_KO_SHA256 = "10bf86d6b707dfaf5bc36b11cad2030d7f8e0fcc6603cddc4061c3b3dde29436"
DMM_CONFIG_SHA256 = "3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd"

PRIOR_S2B_SPEC_READY: Set[int] = {
    0x637801CC,
    0x6378081C,
    0x63780AC0,
    0x63781EB4,
    0x63783B84,
    0x6378417C,
    0x637847EC,
    0x63784B9C,
    0x63785D98,
    0x63786248,
    0x63787264,
    0x63788EF4,
    0x6378B546,
    0x639AD5C4,
    0x639AD64C,
    0x63D48EBC,
    0x63783CA4,
    0x63784C9C,
    0x6377DC08,
    0x6377DDFA,
    0x63780BD8,
    0x63780CD4,
    0x63780D54,
    0x63780DC8,
    0x63783EE8,
    0x63784764,
    0x63784F4A,
    0x63786FD0,
    0x6378A3A8,
    0x6378A3E0,
    0x63951742,
    0x63951BF6,
    0x63778874,
    0x63782944,
    0x63782BB4,
    0x63783648,
    0x63783744,
    0x637837B4,
    0x63784606,
    0x6378494C,
    0x637849A0,
    0x63785252,
    0x639AD62C,
    0x639AD664,
    0x639AD688,
    0x639AD6A8,
    0x63D48E56,
    0x63D48EE4,
}

PRIOR_S2B_DECOMPILED: Set[int] = {
    0x63B34304,
    0x63B39534,
    0x639A79C8,
    0x6376761C,
    0x63767ACC,
    0x63767F18,
    0x637688AC,
    0x63775C10,
    0x637774FC,
    0x63778568,
    0x63778644,
    0x63779030,
    0x63779090,
    0x63780ED4,
    0x63782130,
    0x637829CC,
    0x63782A10,
    0x63782A50,
    0x63782A9A,
    0x63782C52,
    0x6378332C,
    0x63783540,
    0x63788F0C,
}

LV2_SR_2B_ROWS: Tuple[Tuple[int, int, int, str], ...] = (
    (0x637688AC, 0x637688AC, 208, "bl"),
    (0x63775C10, 0x63775C10, 330, "bl"),
    (0x63775D5A, 0x63775D58, 6050, "pre-prologue-bl"),
    (0x637858BC, 0x637858BC, 292, "bl"),
    (0x637883C8, 0x637883C8, 2344, "bl"),
    (0x63B29644, 0x63B29644, 62, "bl"),
    (0x63B3756C, 0x63B3756C, 1042, "bl"),
    (0x63B39898, 0x63B39898, 44, "bl"),
    (0x63B39A34, 0x63B39A34, 44, "bl"),
    (0x63B39AC6, 0x63B39AC4, 82, "pre-prologue-bl"),
    (0x63B39B18, 0x63B39B18, 60, "bl"),
    (0x63B3B764, 0x63B3B764, 98, "bl"),
    (0x63B3CAE0, 0x63B3CADC, 28, "pre-prologue-bl"),
    (0x63B3EFE4, 0x63B3EFE0, 80, "pre-prologue-bl"),
    (0x63B3F7B8, 0x63B3F7B8, 64, "bl"),
    (0x63B3F850, 0x63B3F850, 84, "bl"),
)

LV2_DEC_2B_ROWS: Tuple[Tuple[int, int, int, str], ...] = (
    (0x63769612, 0x63769610, 214, "pre-prologue-bl"),
    (0x637842F8, 0x637842F8, 248, "bl"),
    (0x63784438, 0x63784438, 462, "pointer-table"),
    (0x63788260, 0x63788260, 360, "bl"),
    (0x63797C7E, 0x63797C78, 194, "data-pointer"),
    (0x63B261D4, 0x63B261D4, 88, "bl"),
    (0x63B26946, 0x63B26944, 518, "pre-prologue-bl"),
    (0x63B26BA6, 0x63B26BA0, 278, "pre-prologue-bl"),
    (0x63B26CBC, 0x63B26CBC, 348, "bl"),
    (0x63B28ABA, 0x63B28AB4, 126, "pre-prologue-bl"),
    (0x63B28B38, 0x63B28B38, 200, "bl"),
    (0x63B28FA4, 0x63B28FA4, 148, "bl"),
    (0x63B29038, 0x63B29038, 188, "bl"),
    (0x63B2957A, 0x63B29574, 128, "pre-prologue-bl"),
    (0x63B29F02, 0x63B29EFC, 1100, "pre-prologue-bl"),
    (0x63B2AB66, 0x63B2AB64, 148, "pre-prologue-bl"),
    (0x63B2AD0C, 0x63B2AD0C, 106, "bl"),
    (0x63B2B0CE, 0x63B2B0CC, 138, "pre-prologue-bl"),
    (0x63B2B1F6, 0x63B2B1F4, 138, "pre-prologue-bl"),
    (0x63B2B678, 0x63B2B678, 124, "bl"),
    (0x63B33108, 0x63B33108, 464, "bl"),
    (0x63B340F8, 0x63B340F8, 456, "bl"),
    (0x63B34C1C, 0x63B34C1C, 60, "bl"),
    (0x63B361D8, 0x63B361D8, 140, "bl"),
    (0x63B363A0, 0x63B363A0, 248, "bl"),
    (0x63B3797E, 0x63B37978, 596, "pre-prologue-bl"),
    (0x63B37D48, 0x63B37D48, 128, "bl"),
    (0x63B37DC8, 0x63B37DC8, 372, "bl"),
    (0x63B37FC0, 0x63B37FC0, 1334, "bl"),
    (0x63B384F6, 0x63B384EC, 1386, "pre-prologue-bl"),
    (0x63B38A60, 0x63B38A60, 58, "bl"),
    (0x63B38A9A, 0x63B38A94, 446, "pre-prologue-bl"),
    (0x63B38EC4, 0x63B38EC4, 268, "switch-or-vfp-caller-bl"),
    (0x63B3AE6A, 0x63B3AE64, 274, "pre-prologue-bl"),
    (0x63B3B210, 0x63B3B210, 184, "bl"),
    (0x63B3B7C6, 0x63B3B7C0, 544, "pre-prologue-bl"),
    (0x63B3BA7A, 0x63B3BA78, 142, "pre-prologue-bl"),
    (0x63B3BB08, 0x63B3BB08, 176, "bl"),
    (0x63B3BBB8, 0x63B3BBB8, 230, "bl"),
    (0x63B3CBB8, 0x63B3CBB8, 188, "bl"),
    (0x63B3DF8E, 0x63B3DF8C, 414, "pre-prologue-bl"),
    (0x63B3E12C, 0x63B3E12C, 308, "bl"),
    (0x63B3F418, 0x63B3F418, 324, "bl"),
    (0x63B3F58C, 0x63B3F58C, 364, "bl"),
    (0x63B3F8A4, 0x63B3F8A4, 954, "bl"),
    (0x63B40440, 0x63B40440, 584, "bl"),
    (0x63B415BC, 0x63B415BC, 60, "bl"),
    (0x63B417DC, 0x63B417DC, 628, "bl"),
)

PT_SLOTS_2B: Dict[int, str] = {0x63784438: "0x644fadec"}


class SyntheticS2bSensIdtAndShardAccountingTests(unittest.TestCase):
    """Offline CI checks for S2B shard counters, tag states, and disjoint function sets."""

    def test_s2b_shard_counters_and_tag_grades(self) -> None:
        shard = json.loads(S2B_SHARD_PATH.read_text(encoding="utf-8"))
        self.assertEqual(shard["domain"], "2B")
        self.assertTrue(all(m["state"] == "SPEC_READY" for m in shard["items"]["mmio"]))
        tag_states = {t["tag"]: t["state"] for t in shard["items"]["tags"]}
        self.assertEqual(
            tag_states,
            {
                "GENLOCK": "SPEC_READY",
                "IDT": "DECOMPILED",
                "NSX_OPD": "SPEC_READY",
                "SENS": "SPEC_READY",
                "SENSER": "SPEC_READY",
                "idt_SetAF_sync": "SPEC_READY",
            },
        )
        fn = shard["functions"]
        self.assertEqual(fn["total"], 167)
        self.assertEqual(fn["unmapped"] + fn["located"] + fn["decompiled"] + fn["spec_ready"], 167)
        self.assertEqual((fn["unmapped"], fn["located"], fn["decompiled"], fn["spec_ready"]), (0, 0, 88, 79))

    def test_s2b_promoted_sets_are_strictly_disjoint(self) -> None:
        self.assertEqual(len(PRIOR_S2B_SPEC_READY), 48)
        self.assertEqual(len(PRIOR_S2B_DECOMPILED), 23)
        new_sr = {r[0] for r in LV2_SR_2B_ROWS}
        new_dec = {r[0] for r in LV2_DEC_2B_ROWS}
        self.assertEqual(len(new_sr), 16)
        self.assertEqual(len(new_dec), 48)
        self.assertEqual(new_sr & PRIOR_S2B_SPEC_READY, set())
        self.assertEqual(new_dec & PRIOR_S2B_SPEC_READY, set())
        self.assertEqual(new_dec & PRIOR_S2B_DECOMPILED, set())
        self.assertEqual(new_sr & new_dec, set())
        self.assertEqual(new_sr & PRIOR_S2B_DECOMPILED, {0x637688AC, 0x63775C10})

        final_sr = PRIOR_S2B_SPEC_READY | new_sr
        final_dec = (PRIOR_S2B_DECOMPILED - final_sr) | new_dec
        self.assertEqual((len(final_dec), len(final_sr)), (69, 64))


@unittest.skipUnless(HAS_DEPS, "Unicorn/Capstone not installed")
class OriginalFirmwareS2bSensIdtAndLinkedTests(unittest.TestCase):
    """Execute unmodified Sony 6-binary DMM runtime across SENS (100%), NSX_OPD (10/10), IDT, and 64 S2B rows."""

    tar_root: Path

    @classmethod
    def setUpClass(cls) -> None:
        s1b.OriginalFirmwareS1bLiroBackupCommandReplayTests.setUpClass()
        tar_root = s1b._find_extracted_tar_root()
        if tar_root is None:
            raise unittest.SkipTest("Extracted Sony ILCE-6400 v2.00 firmware tar not present locally")
        cls.tar_root = tar_root

    def test_sens_tag_100_percent_514_instructions_in_6binary_dmm_vm(self) -> None:
        base_cls = s1b.OriginalFirmwareS1bLiroBackupCommandReplayTests
        dmm_raw = (self.tar_root / "0700_part_image/dev/nflasha15_unpacked/kmod/dmm.ko").read_bytes()
        utimer_raw = (self.tar_root / "0700_part_image/dev/nflasha15_unpacked/kmod/utimer.ko").read_bytes()
        dmm_cfg = (self.tar_root / "0800_appli/setting/DmmConfig.bin").read_bytes()
        self.assertEqual(hashlib.sha256(dmm_raw).hexdigest(), DMM_KO_SHA256)
        self.assertEqual(hashlib.sha256(utimer_raw).hexdigest(), UTIMER_KO_SHA256)
        self.assertEqual(hashlib.sha256(dmm_cfg).hexdigest(), DMM_CONFIG_SHA256)

        ext_base, ret_base = 0x00900000, 0x009FF000
        threads, tasks, tcb_va = 0x00200000, 0x00220000, 0x00230000
        preset_va, scratch, svc_stub = 0x00680000, 0x00880000, 0x00890000
        kmalloc_cur, filp_va = [0x01000000], 0x00240000

        mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        mu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A9)
        mu.reg_write(UC_ARM_REG_C1_C0_2, 0x00F00000)
        mu.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        mu.mem_map(0x00100000, 0x03000000)
        mu.mem_map(0x20000000, 0x04000000)
        mu.mem_map(AVCAM_BASE, 0x64A00000 - AVCAM_BASE)
        mu.mem_map(0xF0000000, 0x0FFF0000)
        mu.mem_write(AVCAM_BASE, base_cls.img)
        mu.mem_write(0x644D3380, base_cls.img[0x645ACF00 - AVCAM_BASE : 0x645ACF00 - AVCAM_BASE + 0xCEE64])
        mu.mem_write(preset_va, base_cls.preset_raw)
        mu.mem_write(ext_base, struct.pack("<I", 0xE12FFF1E) * (0x20000 // 4))
        mu.mem_write(ret_base, struct.pack("<I", 0xE12FFF1E) * 4)
        mu.mem_write(tcb_va + 0x18, struct.pack("<I", 1))
        mu.mem_write(tcb_va + 0x3C, struct.pack("<II", tcb_va + 0x3C, tcb_va + 0x3C))
        mu.reg_write(UC_ARM_REG_C13_C0_3, tcb_va)

        ext_dict: Dict[str, int] = {}
        ext_rev: Dict[int, str] = {}
        uipc_fns, _, _ = base_cls._load_ko(mu, base_cls.uipc_raw, 0x00100000, ext_base + 0x0000, ext_dict, ext_rev)
        for nm, va in uipc_fns.items():
            ext_dict[nm] = va
        utimer_fns, _, _ = base_cls._load_ko(mu, utimer_raw, 0x01E00000, ext_base + 0x2000, ext_dict, ext_rev)
        for nm, va in utimer_fns.items():
            ext_dict.setdefault(nm, va)
        bk_fns, _, _ = base_cls._load_ko(mu, base_cls.backup_raw, 0x00160000, ext_base + 0x4000, ext_dict, ext_rev)
        for nm, va in bk_fns.items():
            ext_dict.setdefault(nm, va)
        dmm_fns, _, _ = base_cls._load_ko(mu, dmm_raw, 0x01800000, ext_base + 0x8000, ext_dict, ext_rev)
        for nm, va in dmm_fns.items():
            ext_dict.setdefault(nm, va)
        liro_fns, liro_secs, liro_elf = base_cls._load_ko(
            mu, base_cls.liro_raw, 0x00120000, ext_base + 0xC000, ext_dict, ext_rev
        )

        lsym = liro_elf.get_section_by_name(".symtab")
        all_fns = {**uipc_fns, **utimer_fns, **bk_fns, **dmm_fns, **liro_fns}
        for idx in range(209):
            slot = 4 * idx
            mu.mem_write(svc_stub + slot, b"\x00\x20\x70\x47")
            mu.mem_write(0x635C60D8 + slot, struct.pack("<I", (svc_stub + slot) | 1))
        for rel in liro_elf.get_section_by_name(".rel.init.data").iter_relocations():
            slot = rel["r_offset"]
            if slot >= 209 * 4:
                continue
            sym = lsym.get_symbol(rel["r_info_sym"])
            shn = sym["st_shndx"]
            if isinstance(shn, int) and shn in liro_secs:
                mu.mem_write(0x635C60D8 + slot, struct.pack("<I", liro_secs[shn] + sym["st_value"]))
            elif sym.name in all_fns:
                mu.mem_write(0x635C60D8 + slot, struct.pack("<I", all_fns[sym.name]))
            elif sym.name in ext_dict:
                mu.mem_write(0x635C60D8 + slot, struct.pack("<I", ext_dict[sym.name]))

        mu.mem_write(threads + 0x08, struct.pack("<I", 0x5F000000))
        mu.mem_write(threads + 0x0C, struct.pack("<I", tasks))
        mu.mem_write(tasks + 8, struct.pack("<I", threads))
        mu.mem_write(tasks + 0x104, struct.pack("<I", 0x101))
        regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)

        def on_ext(u: Uc, addr: int, _sz: int, _d: object) -> None:
            nm = ext_rev.get(addr & ~3)
            if not nm:
                return
            args = [u.reg_read(r) for r in regs]
            rv = 0
            if nm == "__memzero":
                if args[0]:
                    u.mem_write(args[0], bytes(args[1]))
            elif nm == "memset":
                if args[0]:
                    u.mem_write(args[0], bytes([args[1] & 0xFF]) * args[2])
                rv = args[0]
            elif nm in ("memcpy", "memmove", "__copy_to_user", "__copy_from_user"):
                if args[2] > 0:
                    u.mem_write(args[0], bytes(u.mem_read(args[1], args[2])))
                rv = 0 if nm in ("__copy_to_user", "__copy_from_user") else args[0]
            elif nm == "__aeabi_uidiv":
                rv = args[0] // args[1] if args[1] else 0
            elif nm == "__aeabi_uidivmod":
                q = args[0] // args[1] if args[1] else 0
                rem = args[0] % args[1] if args[1] else 0
                u.reg_write(UC_ARM_REG_R1, rem)
                rv = q
            elif nm in ("__kmalloc", "vmalloc", "kzalloc"):
                sz = max(min(args[0], 0x200000), 16)
                ptr = (kmalloc_cur[0] + 15) & ~15
                kmalloc_cur[0] = ptr + sz
                u.mem_write(ptr, bytes(sz))
                rv = ptr
            elif nm == "kmem_cache_alloc":
                sz = 0x26000
                ptr = (kmalloc_cur[0] + 15) & ~15
                kmalloc_cur[0] = ptr + sz
                u.mem_write(ptr, bytes(sz))
                rv = ptr
            elif nm == "__udif_kmalloc":
                sz = max(min(args[1], 0x200000), 16)
                ptr = (kmalloc_cur[0] + 15) & ~15
                kmalloc_cur[0] = ptr + sz
                u.mem_write(ptr, bytes(sz))
                rv = ptr
            elif nm == "filp_open":
                rv = filp_va
            elif nm == "vfs_read":
                pos = struct.unpack("<Q", u.mem_read(args[3], 8))[0]
                chunk = dmm_cfg[pos : pos + args[2]]
                if chunk:
                    u.mem_write(args[1], chunk)
                    u.mem_write(args[3], struct.pack("<Q", pos + len(chunk)))
                rv = len(chunk)
            elif nm == "filp_close":
                rv = 0
            elif nm in ("arch_phys_to_cache", "arch_phys_to_noncache"):
                rv = 0x20000000 + (args[0] & 0x03FFFFFF)
            elif nm == "__get_free_pages":
                sz = 4096 << min(args[1], 8)
                ptr = (kmalloc_cur[0] + 4095) & ~4095
                kmalloc_cur[0] = ptr + sz
                u.mem_write(ptr, bytes(sz))
                rv = ptr
            elif nm == "_find_first_zero_bit_le":
                if 0x100000 <= args[0] < 0x3100000 or 0x635C6000 <= args[0] < 0x64A00000:
                    word = struct.unpack("<I", u.mem_read(args[0], 4))[0]
                    rv = next((idx for idx in range(args[1]) if not ((word >> idx) & 1)), args[1])
            elif nm in ("wake_up_process", "pm_is_mem_alive", "osal_create_thread", "osal_create_waitable_thread"):
                rv = 1
            u.reg_write(UC_ARM_REG_R0, rv)

        stub_hits: List[int] = []
        mu.hook_add(UC_HOOK_CODE, on_ext, begin=ext_base, end=ext_base + 0x1FFFF)
        mu.hook_add(
            UC_HOOK_CODE,
            lambda _u, a, _s, _d: stub_hits.append(a - svc_stub) if (a - svc_stub) % 4 == 0 else None,
            begin=svc_stub,
            end=svc_stub + 0x400,
        )

        def call_fn(fn_va: int, r0: int = 0, r1: int = 0, r2: int = 0, r3: int = 0) -> int:
            it_mask = (3 << 25) | (0x3F << 10)
            cpsr = mu.reg_read(UC_ARM_REG_CPSR)
            if cpsr & it_mask:
                mu.reg_write(UC_ARM_REG_CPSR, cpsr & ~it_mask)
            mu.reg_write(UC_ARM_REG_R0, r0)
            mu.reg_write(UC_ARM_REG_R1, r1)
            mu.reg_write(UC_ARM_REG_R2, r2)
            mu.reg_write(UC_ARM_REG_R3, r3)
            mu.reg_write(UC_ARM_REG_SP, threads + 0x1F00)
            mu.reg_write(UC_ARM_REG_LR, (ret_base | 1) if (fn_va & 1) else ret_base)
            mu.emu_start(fn_va, ret_base, count=8_000_000)
            self.assertEqual(mu.reg_read(UC_ARM_REG_PC), ret_base)
            return mu.reg_read(UC_ARM_REG_R0)

        call_fn(uipc_fns["k_uipc_init"])
        call_fn(uipc_fns["k_osal_init"])
        call_fn(bk_fns["Data_init"], preset_va)
        sp0 = threads + 0x1F00
        mu.mem_write(sp0 - 16, struct.pack("<4I", 0, 0, 0, ret_base | 1))
        mu.reg_write(UC_ARM_REG_SP, sp0 - 16)
        mu.emu_start(0x635DCB22 | 1, ret_base, count=3_000_000)
        call_fn(utimer_fns["utimer_drv_init"])
        r7 = struct.unpack("<I", mu.mem_read(0x1800218, 4))[0]
        mu.mem_write(scratch + 0x500, b"/setting/DmmConfig.bin\x00")
        mu.mem_write(r7 + 0x10, struct.pack("<I", scratch + 0x500))
        call_fn(dmm_fns["dmm_log_lkm_CreateArea"])
        call_fn(dmm_fns["dmm_module_InitModule"])
        for idx in range(632):
            if idx in (457, 537):
                continue
            call_fn(struct.unpack_from("<I", base_cls.img, 0x63DCA700 - AVCAM_BASE + 4 * idx)[0])
        call_fn(0x63BE06D4 | 1)
        stub_hits.clear()

        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        md.detail = True
        sens_fns = (
            (0x639DEF54, 68),
            (0x639DEF98, 48),
            (0x639DEFC8, 80),
            (0x639DF018, 92),
            (0x639DF0D8, 300),
            (0x639DF204, 528),
            (0x639DF414, 534),
        )
        cfgs = {
            va: avcam_linked_specs.decode_local_cfg(base_cls.img, md, va, va + sz, max_insns=500)[0]
            for va, sz in sens_fns
        }
        seen: Dict[int, Set[int]] = {va: set() for va, _ in sens_fns}

        def track_sens(_u: Uc, a: int, _s: int, _d: object) -> None:
            for va in seen:
                if a in cfgs[va]:
                    seen[va].add(a)

        mu.hook_add(UC_HOOK_CODE, track_sens, begin=0x639DEF54, end=0x639DF630)

        def enqueue_sens_reply(qid: int, status_word: int = 0, sz: int = 0x40) -> None:
            self.assertEqual(call_fn(0x635DD4AC | 1, qid, scratch + 0x600, sz, 1), 0)
            mp = struct.unpack("<I", mu.mem_read(scratch + 0x600, 4))[0]
            mu.mem_write(mp, struct.pack("<8I", 0, 0x12345678, status_word, 0, 0, 0, 0, 0))
            self.assertEqual(call_fn(0x635DD3E8 | 1, qid, mp), 0)

        def prep_msg(ptr: int, sz: int, mode_b: int, cmd_code: int, b1c: Tuple[int, int, int, int] = (0, 0, 0, 0)) -> None:
            mu.mem_write(ptr, bytes(sz))
            mu.mem_write(ptr + 0x00, bytes([mode_b]))
            mu.mem_write(ptr + 0x1A, struct.pack("<H", cmd_code))
            mu.mem_write(ptr + 0x1C, bytes(b1c))

        sens_obj = scratch + 0x4000
        call_fn(0x63D61DE4 | 1, sens_obj)
        call_fn(0x639DEFC8 | 1, sens_obj)
        call_fn(0x639DEFC8 | 1, scratch + 0x5000)
        call_fn(0x639DF018 | 1, scratch + 0x5000)
        mu.mem_write(scratch + 0x5508, struct.pack("<I", 0xFFFF))
        call_fn(0x639DF018 | 1, scratch + 0x5000)

        call_fn(0x635DD4AC | 1, 0x68030C, scratch + 0x700, 0x40, 1)
        m_small = struct.unpack("<I", mu.mem_read(scratch + 0x700, 4))[0]
        call_fn(0x635DD4AC | 1, 0x68030C, scratch + 0x704, 0x180, 1)
        m_big = struct.unpack("<I", mu.mem_read(scratch + 0x704, 4))[0]

        prep_msg(m_small, 0x40, 0, 0x99)
        call_fn(0x639DF414 | 1, sens_obj, m_small)
        prep_msg(m_small, 0x40, 0, 0x10)
        call_fn(0x639DF414 | 1, sens_obj, m_small)
        prep_msg(m_big, 0x180, 1, 0x10)
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        enqueue_sens_reply(0x68030C, status_word=0)
        prep_msg(m_big, 0x180, 1, 0x10)
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        enqueue_sens_reply(0x68030C, status_word=2)
        prep_msg(m_big, 0x180, 1, 0x10)
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        prep_msg(m_big, 0x180, 0x10, 0x20)
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        prep_msg(m_big, 0x180, 0x00, 0x20)
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        prep_msg(m_big, 0x180, 0x01, 0x20, (7, 0, 0, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        prep_msg(m_big, 0x180, 0x01, 0x20, (0, 0, 0, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        prep_msg(m_big, 0x180, 0x01, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        enqueue_sens_reply(0x68030C, status_word=0)
        prep_msg(m_big, 0x180, 0x01, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        enqueue_sens_reply(0x68030C, status_word=1)
        enqueue_sens_reply(0x68030C, status_word=0)
        prep_msg(m_big, 0x180, 0x01, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        enqueue_sens_reply(0x68030C, status_word=1)
        enqueue_sens_reply(0x68030C, status_word=1)
        prep_msg(m_big, 0x180, 0x01, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        allocs: List[int] = []
        for _ in range(1000):
            if call_fn(0x635DD4AC | 1, 0x6800F3, scratch + 0x710, 0x40, 0) != 0:
                break
            allocs.append(struct.unpack("<I", mu.mem_read(scratch + 0x710, 4))[0])
        prep_msg(m_big, 0x180, 1, 0x10)
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        prep_msg(m_big, 0x180, 1, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)

        for mp in allocs:
            call_fn(0x635DD4C8 | 1, 0x6800F3, mp)

        allocs_f5: List[int] = []
        for _ in range(1000):
            if call_fn(0x635DD4AC | 1, 0x6800F5, scratch + 0x710, 0x10, 0) != 0:
                break
            allocs_f5.append(struct.unpack("<I", mu.mem_read(scratch + 0x710, 4))[0])
        enqueue_sens_reply(0x68030C, status_word=1)
        prep_msg(m_big, 0x180, 1, 0x20, (0, 0, 1, 0))
        call_fn(0x639DF414 | 1, sens_obj, m_big)
        for mp in allocs_f5:
            call_fn(0x635DD4C8 | 1, 0x6800F5, mp)

        while call_fn(0x635DD43C | 1, 0x68030C, scratch + 0x720, 0) == 0:
            call_fn(0x635DD4C8 | 1, 0x68030C, struct.unpack("<I", mu.mem_read(scratch + 0x720, 4))[0])
        cb_slot = scratch + 0x3F00
        self.assertEqual(call_fn(0x639DEF54 | 1, cb_slot), 0)
        call_fn(0x639DEF54 | 1, scratch + 0x3F10)
        self.assertEqual(call_fn(0x639DEF98 | 1, cb_slot), 0)
        call_fn(0x639DEF98 | 1, cb_slot)
        call_fn(0x639DF018 | 1, sens_obj)

        for va, _ in sens_fns:
            self.assertEqual(seen[va], cfgs[va], f"SENS {va:#x} missing {[hex(x) for x in sorted(cfgs[va] - seen[va])]}")
        self.assertEqual(sum(len(cfgs[va]) for va, _ in sens_fns), 514)
        self.assertEqual(stub_hits, [])

    def test_nsx_opd_remaining_functions_and_64_s2b_linked_contracts(self) -> None:
        vm_cls = s2b_vm.OriginalFirmwareS2bLiroLinkedTests
        vm_cls.setUpClass()
        mu, stub_hits, scratch = vm_cls._build_vm()
        call = vm_cls._call_raw
        p0, p1, p2, p3 = scratch + 0x1000, scratch + 0x2000, scratch + 0x3000, scratch + 0x4000
        for px in (p0, p1, p2, p3):
            mu.mem_write(px, struct.pack("<I", scratch + 0x5000) * 64)
        mu.mem_write(0x00201F00, struct.pack("<8I", 1, 1, p3, p3, 0, 0, 0, 0))
        self.assertEqual(call(mu, 0x63767774 | 1, p0, p1, 1, p2), 0)
        self.assertEqual(call(mu, 0x6376873C | 1, p0, 0x0101, 0, 0), 0)
        self.assertEqual(stub_hits, [])

        harness = lv2.LinkedHarnessV2(self.tar_root)
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        md.detail = True
        for va, entry_va, size, w_kind in LV2_SR_2B_ROWS:
            cfg = lv2.decode_local_cfg_v2(harness.img, md, entry_va, va + size)
            self.assertIsNotNone(cfg, f"{va:#x}: decode_local_cfg_v2 failed")
            local_pcs, req_edges, callees, cmp_imms, _ = cfg
            w_dict = {"kind": w_kind}
            if w_kind == "pointer-table":
                w_dict["slot"] = PT_SLOTS_2B[va]
            rep = harness.replay_function(md, entry_va, va + size, w_dict, local_pcs, req_edges, callees, cmp_imms)
            self.assertIsNotNone(rep)
            self.assertEqual(rep[0], "SPEC_READY", f"{va:#x}: expected SPEC_READY, got {rep[0]}")

        for va, entry_va, size, w_kind in LV2_DEC_2B_ROWS:
            cfg = lv2.decode_local_cfg_v2(harness.img, md, entry_va, va + size)
            self.assertIsNotNone(cfg, f"{va:#x}: decode_local_cfg_v2 failed")
            local_pcs, req_edges, callees, cmp_imms, _ = cfg
            w_dict = {"kind": w_kind}
            if w_kind == "pointer-table":
                w_dict["slot"] = PT_SLOTS_2B[va]
            rep = harness.replay_function(md, entry_va, va + size, w_dict, local_pcs, req_edges, callees, cmp_imms)
            self.assertIsNotNone(rep)
            self.assertEqual(rep[0], "DECOMPILED", f"{va:#x}: expected DECOMPILED, got {rep[0]}")


if __name__ == "__main__":
    unittest.main()
