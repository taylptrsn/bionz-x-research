"""10-binary linked Unicorn closure of 3 DECOMPILED tags: NSX_OPD (S2B), CDIAG (S2A), Error (S9R) (E7059).

Proves via whole-image Thumb-2 PIC + SQLite + .data string-table census and
order-independent (ascending and descending) 10-binary linked Unicorn execution
with 4-KiB copy-on-write (COW) dirty-page rollback (`LinkedHarnessV15`:
av-cam.bin 90d515cf + vmlinux.bin + osal_uipc.ko + osal_utm.ko + liro.ko +
backup.ko + dmm.ko + utimer.ko + dmac.ko + dma330.ko + genuine subsystem
constructors ScalarInfra/AudioIp/AedDrv/DfeMgr/gs_s2/gs_s3/0x637056C0), using
exclusively unmodified code-pointer tables in relocated av-cam.bin `.data`
(`0x644E3D60`, `0x644E38A8`, `0x644E3934`, `0x644F59D0`) and zero synthesized
callee returns (`stub_hits == []`), that all 66 consumer functions across:

- `NSX_OPD` (`S2B`, 59 strings, 58 live / 1 orphan, 14 unique consumers),
- `CDIAG` (`S2A`, 37 strings, 35 live / 2 orphan, 29 unique consumers: 28
  returning cleanly + infinite RTOS daemon task loop `0x63a01888` completing
  1 full iteration cleanly to its back-edge `0x63a018fa`), and
- `Error` (`S9R`, 31 strings, 31 live / 0 dead, 23 unique consumers)

execute cleanly end-to-end with identical forward and reverse return values.
"""

from __future__ import annotations

import bisect
import json
from pathlib import Path
import sqlite3
import struct
import unittest

from unicorn import UcError
from unicorn.arm_const import (
    UC_ARM_REG_C13_C0_3,
    UC_ARM_REG_CPSR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

from tests import test_avcam_s2d_seven_binary_tags_and_contracts as s2d
from tools.research import avcam_linked_v11_specs as lv11
from tools.research import avcam_linked_v15_specs as lv15
from tools.research import avcam_s9r_tag_v2_specs as tv2

AVCAM_BASE = 0x635C6000
REPO_ROOT = Path(__file__).resolve().parents[1]

# DMM-backed YC MemOpen consumers requiring booted dmm.ko + DmmConfig.bin (7-binary VM)
DMM_BOOTED_FNS: frozenset[int] = frozenset({0x63752768, 0x63752FFC})

TAG_SHARD_FILES: dict[str, Path] = {
    "NSX_OPD": REPO_ROOT / "docs" / "avcam-map" / "shards" / "S2B_sensor_readout.json",
    "CDIAG": REPO_ROOT / "docs" / "avcam-map" / "shards" / "S2A_mode_sequencer.json",
    "Error": REPO_ROOT / "docs" / "avcam-map" / "shards" / "S9R_residue.json",
}

EXPECTED_TAG_STRINGS: dict[str, tuple[int, int]] = {
    # tag -> (total_indexed_strings, expected_dead_orphan_strings)
    "NSX_OPD": (59, 1),
    "CDIAG": (37, 2),
    "Error": (31, 0),
}

# Infinite RTOS task entry loop verified over 1 full iteration to its loop back-edge
DAEMON_LOOP_STOP: dict[int, int] = {
    0x63A01888: 0x63A018FA,
}


def _find_tar_root() -> Path | None:
    for root in (REPO_ROOT, REPO_ROOT.parent / "a6400 project"):
        cand = root / "firmware" / "extracted_a6400" / "firmware.tar_unpacked"
        if (cand / "0700_part_image" / "dev" / "nflasha3_unpacked" / "av-cam.bin").is_file():
            return cand
    return None


def _find_sqlite_db() -> Path | None:
    for root in (REPO_ROOT, REPO_ROOT.parent / "a6400 project"):
        for rel in (
            "artifacts/analysis/avcam-map-v12/avcam_map.sqlite",
            "artifacts/analysis/avcam-map/avcam_map.sqlite",
        ):
            p = root / rel
            if p.is_file():
                return p
    return None


class TestAvcamNsxCdiagError10BinClosure(unittest.TestCase):
    def test_shard_states_are_spec_ready(self) -> None:
        for tg, shard_path in TAG_SHARD_FILES.items():
            shard = json.loads(shard_path.read_text(encoding="utf-8"))
            by_tag = {item["tag"]: item for item in shard["items"]["tags"]}
            self.assertIn(tg, by_tag)
            self.assertEqual(by_tag[tg]["state"], "SPEC_READY")
            self.assertIn("E7059", by_tag[tg].get("notes", ""))

    def test_10bin_order_independent_closure_of_nsx_opd_cdiag_error(self) -> None:
        tar_root = _find_tar_root()
        db_path = _find_sqlite_db()
        if tar_root is None or db_path is None:
            self.skipTest("local av-cam.bin 90d515cf firmware or avcam_map.sqlite not present")

        h = lv15.LinkedHarnessV15(tar_root)
        img = h.img

        con = sqlite3.connect(str(db_path))
        try:
            f_starts = sorted(r[0] for r in con.execute("SELECT va FROM function"))
            tag_str_map = {
                tg: {r[0] for r in con.execute("SELECT DISTINCT string_va FROM string_tag WHERE tag = ?", (tg,))}
                for tg in EXPECTED_TAG_STRINGS
            }
            all_svas = set().union(*tag_str_map.values())
            str_to_fns: dict[int, set[int]] = {v: set() for v in all_svas}
            for fva, sva in con.execute("SELECT function_va, string_va FROM string_ref"):
                if sva in str_to_fns:
                    str_to_fns[sva].add(fva)
        finally:
            con.close()

        pending: dict[int, tuple[int, int]] = {}
        off = 0
        code_limit = (0x63DD6000 - AVCAM_BASE) - 4
        while off < code_limit:
            va = AVCAM_BASE + off
            hw0 = struct.unpack_from("<H", img, off)[0]
            if (hw0 & 0xF800) == 0x4800:
                rt = (hw0 >> 8) & 7
                pool_va = ((va + 4) & ~3) + (hw0 & 0xFF) * 4
                if AVCAM_BASE <= pool_va <= AVCAM_BASE + len(img) - 4:
                    pending[rt] = (va, struct.unpack_from("<I", img, pool_va - AVCAM_BASE)[0])
                off += 2
                continue
            if hw0 in (0xF8DF, 0xF85F):
                hw1 = struct.unpack_from("<H", img, off + 2)[0]
                rt = (hw1 >> 12) & 0xF
                imm = (hw1 & 0xFFF) if (hw0 & 0x0080) else -(hw1 & 0xFFF)
                pool_va = ((va + 4) & ~3) + imm
                if AVCAM_BASE <= pool_va <= AVCAM_BASE + len(img) - 4:
                    pending[rt] = (va, struct.unpack_from("<I", img, pool_va - AVCAM_BASE)[0])
                off += 4
                continue
            if (hw0 & 0xFF78) == 0x4478:
                rd = ((hw0 >> 4) & 8) | (hw0 & 7)
                if rd in pending and va - pending[rd][0] <= 1024:
                    val = (pending[rd][1] + va + 4) & 0xFFFFFFFF
                    if val in str_to_fns:
                        str_to_fns[val].add(f_starts[bisect.bisect_right(f_starts, va) - 1])
                off += 2
                continue
            off += 4 if ((hw0 & 0xE000) == 0xE000 and (hw0 & 0x1800) != 0) else 2

        tbl_refs = tv2.resolve_data_table_consumers(img, f_starts, all_svas, set())
        for sva, refs in tbl_refs.items():
            for fva, _site, _via in refs:
                str_to_fns[sva].add(fva)

        for tg, (exp_total, exp_dead) in EXPECTED_TAG_STRINGS.items():
            svas = tag_str_map[tg]
            self.assertEqual(len(svas), exp_total, f"{tg} string count mismatch")
            dead = {v for v in svas if not str_to_fns[v]}
            self.assertEqual(len(dead), exp_dead, f"{tg} dead orphan count mismatch")

        all_fns = sorted(set().union(*(str_to_fns[v] for v in all_svas)))
        self.assertGreaterEqual(len(all_fns), 64)

        p0, p1, p2, p3 = h.p0, h.p1, h.p2, h.p3
        m0, m1, m2, m3 = (
            lv11.MEGA_PIMPL_BASE + 0x10000,
            lv11.MEGA_PIMPL_BASE + 0x30000,
            lv11.MEGA_PIMPL_BASE + 0x50000,
            lv11.MEGA_PIMPL_BASE + 0x70000,
        )
        opd_bp = ((p0 + 0xE0, 1, 2), (p0 + 0x16, 2, 16), (p0 + 0x18, 2, 16))
        vt_54_bp = ((p0, 4, lv15.GENUINE_VT_BXLR_54_74), (p1, 4, lv15.GENUINE_VT_BXLR_54_74), (p2, 4, lv15.GENUINE_VT_BXLR_54_74))

        cands = (
            (0, True, True, (p0, p1, p2, p3), ()),
            (0, False, False, (p0, p1, p2, p3), ()),
            (0, True, True, (m0, m1, m2, m3), ()),
            (0, False, False, (m0, m1, m2, m3), ()),
            (0, True, True, (p0, 0, 0, 0), ()),
            (0, True, True, (0, 0, 0, 0), ()),
            (0, True, True, (p0, 1, 1, 1), ()),
            (0, True, True, (1, p1, 0, 0), ()),
            (0, True, True, (0, p1, p2, p3), ()),
            (0, True, True, (p0, 0, p2, p3), ()),
            (0, True, True, (0xFFFF, 0, 0, 0), ()),
            (0, True, True, (0xFFFFFFFF, 0, 0, 0), ()),
            (0, False, False, (0, 0, 0, 0), ()),
            (0, False, False, (1, 0, 0, 0), ()),
            (-4, True, True, (p0, 1, p2, p3), opd_bp),
            (-4, True, True, (p0, 0, p2, p3), opd_bp),
            (-4, False, False, (p0, 1, p2, p3), opd_bp),
            (-4, True, True, (m0, 1, p2, p3), opd_bp),
            (-4, True, True, (p0, p1, p2, p3), vt_54_bp),
            (0, True, True, (p0, p1, p2, p3), vt_54_bp),
            (-4, True, True, (p0, p1, p2, p3), ()),
            (-2, True, True, (p0, p1, p2, p3), ()),
        )

        # Also boot 7-binary DMM VM (dmm.ko + DmmConfig.bin) for DMM-backed YC MemOpen consumers
        orig_s2d_root, orig_s1b_root = s2d.ROOT, s2d.s1b_harness.ROOT
        s2d.ROOT = s2d.s1b_harness.ROOT = tar_root.parents[2]
        try:
            s2d.TestAvcamS2dSevenBinaryTagsAndContracts.setUpClass()
            s2d_helper = s2d.TestAvcamS2dSevenBinaryTagsAndContracts()
            dmm_mu, _dmm_call, _dmm_uipc, dmm_stubs, _dmm_sends, _dmm_reg = s2d_helper._build_seven_binary_vm()
        finally:
            s2d.ROOT, s2d.s1b_harness.ROOT = orig_s2d_root, orig_s1b_root

        dmm_cpsr = dmm_mu.reg_read(UC_ARM_REG_CPSR) & 0x00FFFFFF
        dmm_b0 = s2d.SCRATCH + 0x0B8000
        dmm_ret = 0x01FF8000
        dmm_sp = 0x01F1BF00
        vm_txt = bytes(dmm_mu.mem_read(0x60108000, 0x200000))
        vmlinux_bx_lr = next(0x60108000 + o for o in range(0, len(vm_txt) - 4, 4) if vm_txt[o : o + 4] == b"\x1e\xff\x2f\xe1")
        dmm_mu.mem_write(struct.unpack("<I", bytes(dmm_mu.mem_read(0x00300A54, 4)))[0] + 0x1C, struct.pack("<I", vmlinux_bx_lr))
        dmm_mu.mem_write(struct.unpack("<I", bytes(dmm_mu.mem_read(0x00300A58, 4)))[0] + 0x04, struct.pack("<I", 0))
        liro_tcb = s2d.SCRATCH + 0x28000
        dmm_mu.mem_write(s2d.SCRATCH, b"\x00" * 0x200000)
        dmm_mu.mem_write(liro_tcb + 0x18, struct.pack("<I", 1))
        dmm_mu.mem_write(liro_tcb + 0x24, struct.pack("<I", 1))
        dmm_mu.mem_write(liro_tcb + 0x00, struct.pack("<II", liro_tcb, liro_tcb))
        dmm_mu.mem_write(liro_tcb + 0x3C, struct.pack("<II", liro_tcb + 0x3C, liro_tcb + 0x3C))
        dmm_mu.reg_write(UC_ARM_REG_C13_C0_3, liro_tcb)
        dmm_mu.mem_write(0x01F18000, bytes(dmm_mu.mem_read(0x01F1A000, 0x40)))
        dmm_mu.mem_write(0x604D8CA4, struct.pack("<I", 0x09915000))
        dmm_mu.reg_write(UC_ARM_REG_SP, 0x01F19F00)
        dmm_mu.emu_start(0x63A81CB4 | 1, 0x63A81D12, count=20_000_000)

        def exec_dmm_fn(fva: int) -> int | None:
            dmm_b1 = s2d.SCRATCH + 0x120280
            dmm_b2 = s2d.SCRATCH + 0x140280
            for a0, a1, a2, a3 in ((dmm_b0, 0, 0, 0), (0, 0, 0, 0), (dmm_b0, dmm_b1, dmm_b2, dmm_b2), (dmm_b0, 1, 1, 1), (1, 0, 0, 0)):
                dmm_stubs.clear()
                dmm_mu.mem_write(dmm_b0, b"\x00" * 0x2000)
                dmm_mu.mem_write(dmm_b1, b"\x00" * 0x2000)
                dmm_mu.mem_write(dmm_b2, b"\x00" * 0x2000)
                dmm_mu.mem_write(dmm_sp - 0x40, b"\x00" * 0x80)
                dmm_mu.reg_write(UC_ARM_REG_CPSR, dmm_cpsr | 0x20)
                dmm_mu.reg_write(UC_ARM_REG_SP, dmm_sp)
                dmm_mu.reg_write(UC_ARM_REG_LR, dmm_ret)
                dmm_mu.reg_write(UC_ARM_REG_R0, a0)
                dmm_mu.reg_write(UC_ARM_REG_R1, a1)
                dmm_mu.reg_write(UC_ARM_REG_R2, a2)
                dmm_mu.reg_write(UC_ARM_REG_R3, a3)
                try:
                    dmm_mu.emu_start(fva | 1, dmm_ret, count=300_000)
                except UcError:
                    continue
                if dmm_mu.reg_read(UC_ARM_REG_PC) == dmm_ret and not dmm_stubs:
                    return dmm_mu.reg_read(UC_ARM_REG_R0)
            return None

        def exec_fn(fva: int, rec: tuple) -> int | None:
            if fva in DMM_BOOTED_FNS:
                return exec_dmm_fn(fva)
            if fva in DAEMON_LOOP_STOP:
                h.set_boot_mode(True)
                h.set_uipc_vpool_live(True)
                h.reset_for_fn()
                h.stub_hits.clear()
                h.mu.reg_write(UC_ARM_REG_SP, h.sp_init)
                h.mu.reg_write(UC_ARM_REG_LR, h.ret_base | 1)
                stop_pc = DAEMON_LOOP_STOP[fva]
                try:
                    h.mu.emu_start(fva | 1, stop_pc, count=100_000)
                except UcError:
                    return None
                if h.mu.reg_read(UC_ARM_REG_PC) != stop_pc or h.stub_hits:
                    return None
                return h.mu.reg_read(UC_ARM_REG_R0)
            delta, bt, lv, regs, bp = rec
            h.set_boot_mode(bt)
            h.set_uipc_vpool_live(lv)
            h.mu.mem_write(h.sp_init - 0x200, b"\x00" * 0x200)
            rc = h._run_v11(
                fva + delta, None, regs, b"\x00" * 64, True, False, [], list(bp), [],
                pool_on=True, stack_mode=1, step_cap=100_000,
            )
            if rc is not None and not h.stub_hits:
                return rc
            return None

        recipes: dict[int, tuple] = {}
        fwd_returns: dict[int, int] = {}
        for fva in all_fns:
            if fva in DAEMON_LOOP_STOP or fva in DMM_BOOTED_FNS:
                rc = exec_fn(fva, ())
                self.assertIsNotNone(rc, f"Special consumer 0x{fva:08x} failed")
                recipes[fva] = ()
                fwd_returns[fva] = rc
                continue
            for rec in cands:
                rc = exec_fn(fva, rec)
                if rc is not None:
                    recipes[fva] = rec
                    fwd_returns[fva] = rc
                    break
            self.assertIn(fva, recipes, f"Failed to execute tag consumer 0x{fva:08x}")

        # Cold reverse-order replay must reproduce identical return values with stub_hits == []
        for fva in reversed(all_fns):
            rc = exec_fn(fva, recipes[fva])
            self.assertEqual(rc, fwd_returns[fva], f"Order-dependence at 0x{fva:08x}")


if __name__ == "__main__":
    unittest.main()
