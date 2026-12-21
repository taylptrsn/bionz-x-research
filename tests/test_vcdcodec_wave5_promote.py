"""Tests for Wave 5 MIPS32 (Concolic V6 + strict REC_DAG_V5) and live fresh-Uc strings."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import unittest

from tools.research import cxd_mips32_isa as cxd
from tools.research import vcdcodec_dashboard as dashboard
from tools.research import vcdcodec_e9668_promote as e9668
from tools.research import vcdcodec_e9895_promote as e9895
from tools.research import vcdcodec_e9900_promote as e9900
from tools.research import vcdcodec_mips_replay as vr
from tools.research import vcdcodec_wave5_promote as w5

ROOT = Path(__file__).resolve().parents[1]
MAP_DIR = ROOT / "docs" / "vcdcodec-map"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestWave5ArtifactsOffline(unittest.TestCase):
    """Always-on offline integrity, LF normalization, conservation, and dashboard checks."""

    def test_wave5_ledgers_lf_and_sha256_pinned(self) -> None:
        for idx_name in (w5.FN_INDEX_NAME, w5.STR_INDEX_NAME):
            idx_path = MAP_DIR / idx_name
            self.assertTrue(idx_path.is_file(), f"missing {idx_name}")
            idx_bytes = idx_path.read_bytes()
            self.assertNotIn(b"\r", idx_bytes, f"CRLF found in {idx_name}")
            idx = json.loads(idx_bytes.decode("utf-8"))
            self.assertEqual(idx["vcd_sha256"], cxd.VCD_SHA256)
            for part in idx["parts"]:
                p = MAP_DIR / part["file"]
                self.assertTrue(p.is_file(), f"missing part {part['file']}")
                blob = p.read_bytes()
                self.assertNotIn(b"\r", blob, f"CRLF found in {part['file']}")
                self.assertEqual(len(blob), int(part["bytes"]))
                self.assertEqual(_sha256(blob), part["sha256"])
                rows = [json.loads(ln) for ln in blob.decode("utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(rows), int(part["rows"]))

    def test_wave5_offline_check_and_dashboard_conservation(self) -> None:
        fn_idx, fn_rows = w5.read_wave5_fn_ledger(MAP_DIR)
        self.assertEqual(int(fn_idx["unicorn_mismatches"]), 0)
        self.assertGreater(len(fn_rows), 0)

        summary = w5.check_wave5_artifacts(MAP_DIR)
        self.assertEqual(summary["fn_artifact_overlap"], 0)
        self.assertEqual(summary["str_curation_overlap"], 0)
        self.assertEqual(summary["str_prior_overlap"], 0)
        self.assertGreater(summary["str_live_cumulative"], 1507)

        # Verify shard totals are conserved against denominators.json
        base = dashboard.load_denominators(MAP_DIR)
        shards = dashboard.load_shards(MAP_DIR)
        total_fn = sum(int(s["coverage"]["functions"]["total"]) for s in shards.values())
        total_str = sum(int(s["coverage"]["strings"]["total"]) for s in shards.values())
        self.assertEqual(total_fn, int(base["denominators"]["functions"]))
        self.assertEqual(total_str, int(base["denominators"]["strings"]))
        w5.verify_shards_agree_wave5(MAP_DIR)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.assertEqual(dashboard.main(["--check", "--out", str(MAP_DIR)]), 0)
            self.assertEqual(dashboard.main(["--curated", "--out", str(MAP_DIR)]), 0)

    def test_wave5_new_ucp_regs_documented(self) -> None:
        fn_idx, _ = w5.read_wave5_fn_ledger(MAP_DIR)
        regs = fn_idx.get("new_ready_ucp_regs", {})
        for reg_hex in ("0x3db", "0x400", "0x700", "0x740"):
            self.assertIn(reg_hex, regs)
            self.assertTrue(str(regs[reg_hex]).startswith("0x80"))


class TestWave5LiveUnicornAndPurityAudit(unittest.TestCase):
    """Full-span opcode audit on every new SPEC_READY row + fresh-Uc live Unicorn replays."""

    def test_spec_ready_full_span_purity_and_fresh_unicorn_replays(self) -> None:
        try:
            vcd_path = e9668.resolve_vcd_path()
        except FileNotFoundError:
            self.skipTest("vcd_firmware.bin not present on this host")
        try:
            from unicorn import UC_ARCH_MIPS, UC_HOOK_CODE, UC_MODE_LITTLE_ENDIAN, UC_MODE_MIPS32, Uc
            from unicorn.mips_const import (
                UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3,
                UC_MIPS_REG_GP, UC_MIPS_REG_RA, UC_MIPS_REG_SP,
            )
        except ImportError:
            self.skipTest("Unicorn not installed in this Python environment")

        raw = vcd_path.read_bytes()
        self.assertEqual(_sha256(raw), cxd.VCD_SHA256)
        raw_len = len(raw)
        words = struct.unpack(f"<{raw_len // 4}I", raw[: (raw_len // 4) * 4])

        _fn_idx, fn_rows = w5.read_wave5_fn_ledger(MAP_DIR)
        spec_rows = [r for r in fn_rows if r[1] == "S"]
        self.assertGreater(len(spec_rows), 0)

        # 1. Full-span opcode purity audit on EVERY new SPEC_READY row
        for row in spec_rows:
            va = int(row[0], 16)
            sz = int(row[3])
            end_va = va + sz
            method = row[4]
            is_switch = method == "REC_DAG_V5_SWITCH_PURE"
            pure_ok, _callees = w5._full_span_purity_audit(
                va, end_va, words, allow_jr_switch=is_switch
            )
            self.assertTrue(pure_ok, f"SPEC_READY purity violation at 0x{va:08x} ({method})")
            if is_switch:
                sw_ok, tables = w5.discover_bounded_switch_tables(va, end_va, words, raw_len)
                self.assertTrue(sw_ok, f"switch-table check failed at 0x{va:08x}")
                self.assertGreater(len(tables), 0)

        # 2. Fresh-Uc live replay of every CONCOLIC_V6_* row (dual-engine Python == Unicorn 2.1.4)
        base_writes, _ = e9900.build_wave4b_mem_writes(raw, words, raw_len)
        ucp_ready_base, _ucp_idle_base, _ = e9668.build_ucp_hardware_banks(words)
        ucp_ready = dict(ucp_ready_base)
        ucp_ready[0x370] = 1
        for reg in w5.NEW_READY_UCP_REGS_V6:
            ucp_ready[reg] = 1

        concolic_rows = [r for r in fn_rows if str(r[4]).startswith("CONCOLIC_V6_")]
        self.assertGreater(len(concolic_rows), 0)
        replayed = 0
        for row in concolic_rows:
            va = int(row[0], 16)
            profs = row[6]
            v0s = row[7]
            for prof, exp_v0_hex in zip(profs[:2], v0s[:2]):
                args = [int(x, 16) for x in prof[0]]
                patches = [(int(m, 16), int(v, 16)) for m, v in prof[1]]
                mw = base_writes + tuple((addr, struct.pack("<I", val)) for addr, val in patches)
                py_res = cxd.run_cxd_mips_py(
                    words, raw_len, va, args[0], args[1], args[2], args[3], 0, 0, 0,
                    max_steps=12000, ucp_regs=ucp_ready, ucp_strict=True, mem_writes=mw,
                    ucp_fifo_ready_regs=w5.READY_BIT0_UCP_REGS_V6, cp0_unicorn_parity=True,
                )
                self.assertEqual(py_res["status"], "OK", f"Python replay failed at 0x{va:08x}")
                uc_ok, uc_v0, _ = w5.run_fresh_unicorn_cxd(
                    raw, words, raw_len, va, args[0], args[1], args[2], args[3],
                    mw, ucp_ready, w5.READY_BIT0_UCP_REGS_V6, max_steps=12000,
                )
                self.assertTrue(uc_ok, f"fresh-Uc replay failed at 0x{va:08x}")
                self.assertEqual(uc_v0, py_res["v0"], f"Py vs Uc mismatch at 0x{va:08x}")
                self.assertEqual(hex(uc_v0), exp_v0_hex, f"stored v0 mismatch at 0x{va:08x}")
                replayed += 1
        self.assertGreater(replayed, 0)

        # 3. Fresh-Uc live replay of every FN_ENTRY_ASSERT_V2 row in strings-wave5-01.jsonl
        _sidx, srows = w5.read_wave5_str_ledger(MAP_DIR)
        self.assertGreaterEqual(len(srows), 2)
        for srow in srows:
            str_va = int(srow[0], 16)
            method = srow[1]
            fn_va = int(srow[2], 16)
            meta_str = srow[3]
            self.assertEqual(method, "FN_ENTRY_ASSERT_V2")
            kv = dict(part.split("=", 1) for part in meta_str.split(";"))
            hook_va = int(kv["hook"], 16)
            bfill = int(kv["fill"], 16)
            args = [int(x, 16) for x in kv["args"].split(",")]
            extra_patches: list[tuple[int, int]] = []
            if "patches" in kv and kv["patches"]:
                for pair in kv["patches"].split(","):
                    pa_s, pv_s = pair.split(":", 1)
                    extra_patches.append((int(pa_s, 16), int(pv_s, 16)))

            uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
            uc.mem_map(0x00000000, 0x04000000)
            uc.mem_write(0x00000000, raw)
            uc.mem_map(0x1E000000, 0x02000000)
            bpat = struct.pack("<I", bfill) * 0x4000
            for p_base in (0x02000000, 0x02010000, 0x02020000):
                uc.mem_write(p_base, bpat)
            for addr, blob in base_writes:
                uc.mem_write(addr & 0x1FFFFFFF, blob)
            for pa, pv in extra_patches:
                uc.mem_write(pa & 0x1FFFFFFF, struct.pack("<I", pv))

            seen = [False]

            def on_hook(u: object, addr: int, _sz: int, _ud: object) -> None:
                if addr == hook_va:
                    for rid in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3):
                        if (u.reg_read(rid) & 0xFFFFFFFF) == str_va:  # type: ignore[attr-defined]
                            seen[0] = True
                    u.emu_stop()  # type: ignore[attr-defined]

            hh = uc.hook_add(UC_HOOK_CODE, on_hook)
            uc.reg_write(UC_MIPS_REG_GP, cxd.REAL_GP2 if fn_va >= cxd.IMG2_SPLIT else cxd.REAL_GP1)
            uc.reg_write(UC_MIPS_REG_SP, 0x83FF0000)
            uc.reg_write(UC_MIPS_REG_RA, cxd.SENTINEL)
            for rid, val in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3), args):
                uc.reg_write(rid, val)
            try:
                uc.emu_start(fn_va, cxd.SENTINEL, count=12000)
            except Exception:
                pass
            finally:
                uc.hook_del(hh)
            self.assertTrue(seen[0], f"fresh-Uc string assert replay failed for 0x{str_va:08x} via 0x{fn_va:08x}")


if __name__ == "__main__":
    unittest.main()
