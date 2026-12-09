"""Hermetic tests for tools.research.a6700_gate_threads (synthetic fixtures only)."""
from __future__ import annotations

import gzip
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.research import a6700_gate_threads as gt

T_WORKER = "0x7f2000"
T_MAIN = "0x7f1000"

SYNTH_LOG = """\
HIT name=E9559_QUEUE_02de924c hits=1 seq=10 vcpu=0 pc=0x7f00 base=0x7f00 icount=1000 wall_ns=1
TKEY name=E9559_QUEUE_02de924c hit=1 vcpu=0 sp=0x1 tpidr=0x7f1000 TPIDR_EL1=0x4 TPIDR_EL0=0x7f1000 TPIDR_EL2=0x0
REGS name=E9559_QUEUE_02de924c hit=1 x0=0x7f685853c8 x1=0x1 x30=0x7f6b4ed808
HIT name=E9560_W_ENQUEUE hits=1 seq=11 vcpu=0 pc=0x7f00 base=0x7f00 icount=1100 wall_ns=2
TKEY name=E9560_W_ENQUEUE hit=1 vcpu=0 sp=0x1 tpidr=0x7f1000 TPIDR_EL1=0x4 TPIDR_EL0=0x7f1000 TPIDR_EL2=0x0
REGS name=E9560_W_ENQUEUE hit=1 x0=0x7f7c805180 x1=0xf02fe0 x2=0x20 x30=0x7f6b38c648
HIT name=E9560_W_RUN_BLR hits=1 seq=12 vcpu=1 pc=0x7f00 base=0x7f00 icount=1200 wall_ns=3
TKEY name=E9560_W_RUN_BLR hit=1 vcpu=1 sp=0x1 tpidr=0x7f2000 TPIDR_EL1=0x4 TPIDR_EL0=0x7f2000 TPIDR_EL2=0x0
REGS name=E9560_W_RUN_BLR hit=1 x0=0x7f6d4ddae8 x1=0x0 x30=0x7f6b936578
HIT name=E9560_W_POST_RUN hits=1 seq=13 vcpu=1 pc=0x7f00 base=0x7f00 icount=1500 wall_ns=4
TKEY name=E9560_W_POST_RUN hit=1 vcpu=1 sp=0x1 tpidr=0x7f2000 TPIDR_EL1=0x4 TPIDR_EL0=0x7f2000 TPIDR_EL2=0x0
HIT name=E9560_W_RUN_BLR hits=2 seq=14 vcpu=1 pc=0x7f00 base=0x7f00 icount=1600 wall_ns=5
TKEY name=E9560_W_RUN_BLR hit=2 vcpu=1 sp=0x1 tpidr=0x7f2000 TPIDR_EL1=0x4 TPIDR_EL0=0x7f2000 TPIDR_EL2=0x0
REGS name=E9560_W_RUN_BLR hit=2 x0=0x7f6d4e0ae0 x1=0x0 x30=0x7f6b936578
HIT name=E9554_LIBC_SYSCALL_c54e0 hits=1 seq=15 vcpu=1 pc=0x7faa base=0x7faa icount=1700 wall_ns=6
DEREF name=E9560_W_ENQUEUE hit=1 addr=0x7f685859a0 len=8 data=0300000000000000
BOGUS record here
GATE name=E9559_QUEUE_02de924c kind=rel va=0x2ce924c hits=1 first_vcpu=0 last_icount=1000 sig_miss=0
GATE name=E9560_W_ENQUEUE kind=rel va=0x32c78d4 hits=1 first_vcpu=0 last_icount=1100 sig_miss=0
GATE name=E9560_W_RUN_BLR kind=rel va=0x3291580 hits=2 first_vcpu=1 last_icount=1600 sig_miss=0
GATE name=E9560_W_POST_RUN kind=rel va=0x329158c hits=1 first_vcpu=1 last_icount=1500 sig_miss=0
GATE name=E9559_SEQBOOT_RUN_03330fd8 kind=rel va=0x3230fd8 hits=0 first_vcpu=-1 last_icount=- sig_miss=0
EXIT total_icount=2000 gates=5 reached=4
"""

SYNTH_DEFS = """\
# header comment: NAME rel ELFVA SIG16
E9560_W_RUN_BLR rel 3291580 010840f9e00314aa20003fd6e003182a tkey regs=x0,x1,x30 max=64  # Ghidra 0x03391580
E9560_W_MGR_INIT rel 328b440 fd7bbca9fd030091f55b02a995e300b0f35301a9f60300aa tkey regs=x0,x30 max=8
E9560_W_POST_RUN rel 329158c e003182a95170e94e1031baae003182a tkey regs=x0,x30 max=64
"""


def _parse(text: str) -> gt.GateLog:
    return gt.parse_log(io.StringIO(text))


class ParseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.log = _parse(SYNTH_LOG)

    def test_hits_joined_with_tkey_regs_and_derefs(self) -> None:
        by = {(h.name, h.hit): h for h in self.log.hits}
        self.assertEqual(len(self.log.hits), 6)
        run1 = by[("E9560_W_RUN_BLR", 1)]
        self.assertEqual(run1.icount, 1200)
        self.assertEqual(run1.vcpu, 1)
        self.assertEqual(run1.thread, T_WORKER)
        self.assertEqual(run1.regs, {"x0": 0x7F6D4DDAE8, "x1": 0, "x30": 0x7F6B936578})
        enq = by[("E9560_W_ENQUEUE", 1)]
        self.assertEqual(enq.thread, T_MAIN)
        self.assertEqual(enq.regs["x2"], 0x20)
        self.assertEqual(enq.derefs[0]["addr"], 0x7F685859A0)
        self.assertEqual(enq.derefs[0]["len"], 8)
        self.assertEqual(enq.derefs[0]["kind"], "DEREF")
        # A HIT without TKEY keeps a vCPU-based label instead of a fake thread key.
        self.assertEqual(by[("E9554_LIBC_SYSCALL_c54e0", 1)].thread, "no-tkey(vcpu1)")

    def test_summary_exit_and_unknown_records(self) -> None:
        self.assertEqual(self.log.summary["E9560_W_RUN_BLR"]["hits"], "2")
        self.assertEqual(self.log.exit["total_icount"], "2000")
        self.assertTrue(any("unrecognized record type 'BOGUS'" in w for w in self.log.warnings))

    def test_side_record_without_hit_is_warned(self) -> None:
        log = _parse("TKEY name=X hit=9 vcpu=0 TPIDR_EL0=0x1\n")
        self.assertEqual(log.hits, [])
        self.assertTrue(any("side record without a HIT line: X hit=9" in w for w in log.warnings))

    def test_gate_rows_flag_max_cap(self) -> None:
        log = _parse(
            "HIT name=E9560_W_MGR_INIT hits=1 seq=1 vcpu=0 pc=0x1 base=0x1 icount=5\n"
            "HIT name=E9560_W_MGR_INIT hits=2 seq=2 vcpu=0 pc=0x1 base=0x1 icount=6\n"
            "GATE name=E9560_W_MGR_INIT kind=rel va=0x1 hits=3 first_vcpu=0 last_icount=9 sig_miss=0\n")
        defs = gt.parse_gate_defs(io.StringIO("E9560_W_MGR_INIT rel 328b440 abcd max=2\n"))
        rows = {r["gate"]: r for r in gt.gate_rows(log, ("E9560_",), defs)}
        self.assertEqual(rows["E9560_W_MGR_INIT"]["logged"], 2)
        self.assertEqual(rows["E9560_W_MGR_INIT"]["summary_hits"], 3)
        self.assertEqual(rows["E9560_W_MGR_INIT"]["note"], "HIT lines capped by max=2")


class GateDefTests(unittest.TestCase):
    def test_parse_gate_definitions(self) -> None:
        defs = gt.parse_gate_defs(io.StringIO(SYNTH_DEFS))
        self.assertEqual(set(defs), {"E9560_W_RUN_BLR", "E9560_W_MGR_INIT", "E9560_W_POST_RUN"})
        run = defs["E9560_W_RUN_BLR"]
        self.assertEqual(run.kind, "rel")
        self.assertEqual(run.va, 0x3291580)
        self.assertTrue(run.tkey)
        self.assertEqual(run.regs, ("x0", "x1", "x30"))
        self.assertEqual(run.max_hits, 64)
        self.assertIsNone(run.deref)
        self.assertEqual(defs["E9560_W_MGR_INIT"].max_hits, 8)


class RunPairingTests(unittest.TestCase):
    def test_returned_and_unreturned_runs(self) -> None:
        hits = sorted(_parse(SYNTH_LOG).hits, key=lambda h: h.icount)
        runs, warnings = gt.pair_runs(hits, "E9560_W_RUN_BLR", "E9560_W_POST_RUN")
        self.assertEqual(warnings, [])
        self.assertEqual(len(runs), 2)
        first, second = runs
        self.assertEqual((first.thread, first.index), (T_WORKER, 1))
        self.assertTrue(first.returned)
        self.assertEqual((first.start_icount, first.end_icount), (1200, 1500))
        self.assertFalse(second.returned)
        self.assertEqual(second.start_icount, 1600)
        self.assertEqual(second.regs["x0"], 0x7F6D4E0AE0)
        self.assertEqual(second.note, "")

    def test_superseded_run_and_unmatched_end(self) -> None:
        log = _parse(
            "HIT name=RB hits=1 seq=1 vcpu=0 pc=0x1 base=0x1 icount=10\n"
            "TKEY name=RB hit=1 vcpu=0 TPIDR_EL0=0x9\n"
            "HIT name=RB hits=2 seq=2 vcpu=0 pc=0x1 base=0x1 icount=20\n"
            "TKEY name=RB hit=2 vcpu=0 TPIDR_EL0=0x9\n"
            "HIT name=PR hits=1 seq=3 vcpu=0 pc=0x1 base=0x1 icount=5\n"
            "TKEY name=PR hit=1 vcpu=0 TPIDR_EL0=0x8\n"
            "HIT name=PR hits=2 seq=4 vcpu=0 pc=0x1 base=0x1 icount=30\n"
            "TKEY name=PR hit=2 vcpu=0 TPIDR_EL0=0x9\n")
        runs, warnings = gt.pair_runs(log.hits, "RB", "PR")
        self.assertEqual(len(runs), 2)
        self.assertFalse(runs[0].returned)
        self.assertIn("superseded", runs[0].note)
        # The second start is paired with the PR at icount 30.
        self.assertEqual(runs[1].end_icount, 30)
        self.assertEqual(len(warnings), 1)
        self.assertIn("PR hit=1 icount=5 has no open run", warnings[0])


class CliTests(unittest.TestCase):
    def test_cli_reads_gzip_and_writes_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            log_path = tmp_dir / "pc_gates.log.gz"
            with gzip.open(log_path, "wt", encoding="utf-8") as fh:
                fh.write(SYNTH_LOG)
            defs_path = tmp_dir / "gates.effective.txt"
            defs_path.write_text(SYNTH_DEFS, encoding="utf-8")
            json_path = tmp_dir / "out.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                rc = gt.main([str(log_path), "--gates", str(defs_path), "--json", str(json_path)])
            self.assertEqual(rc, 0)
            text = buffer.getvalue()
            self.assertIn("NOT RETURNED", text)
            self.assertIn("returned at icount 1500", text)
            self.assertIn("E9560_W_ENQUEUE", text)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["hit_lines"], 6)
            self.assertEqual(payload["last_logged_icount"], 1700)
            self.assertEqual([r["returned"] for r in payload["runs"]], [True, False])
            self.assertEqual(payload["enqueues"][0]["regs"]["x2"], 0x20)


if __name__ == "__main__":
    unittest.main()
