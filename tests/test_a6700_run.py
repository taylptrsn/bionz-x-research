import contextlib
import io
import os
import json
import re
import tempfile
import unittest
from pathlib import Path
import subprocess
from unittest import mock

try:  # discover -s tests puts tests/ on sys.path; `-m unittest tests.<module>` does not
    from cp_qemu_stub import write_qemu_stub
except ImportError:
    from tests.cp_qemu_stub import write_qemu_stub
from tools.research import a6700_run as r
from tools.research import a6700_runctl_run as rcr
from tools.research import a6700_verdict as verdicts


_REAL_SUBPROCESS_RUN = subprocess.run


def _fake_qemu_img(cmd, check=False, **kw):
    """Stand-in for `qemu-img create`: writes the overlay path; any other command runs for real.

    The runner also calls subprocess.run for `taskkill` on Windows (terminate_tree); treating that as
    qemu-img wrote files named after PIDs into the working directory and left the stub QEMU running.
    """
    if cmd and Path(str(cmd[0])).name.startswith("qemu-img"):
        Path(cmd[-1]).write_text("overlay")
        return mock.Mock(returncode=0)
    return _REAL_SUBPROCESS_RUN(cmd, check=check, **kw)


class A6700RunTests(unittest.TestCase):
    def test_overlay_command(self):
        cmd = r.make_overlay_cmd(r.EMMC_BASE, Path("/x/emmc.qcow2"))
        self.assertEqual(cmd[cmd.index("-b") + 1], str(r.EMMC_BASE))
        self.assertEqual(cmd[cmd.index("-F") + 1], "raw")
        self.assertEqual(cmd[cmd.index("-f") + 1], "qcow2")

    def test_qemu_command_has_no_observers(self):
        cmd = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "gpe-execute=on", True, False)
        self.assertNotIn("-gdb", cmd)
        self.assertEqual(cmd[cmd.index("-monitor") + 1], "none")
        self.assertIn("sony-a6700,gpe-execute=on", cmd)
        self.assertIn("unimp,guest_errors", cmd)
        hmp = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, True, "t5")
        self.assertTrue(hmp[hmp.index("-monitor") + 1].startswith("unix:"))
        self.assertEqual(hmp[-2:], ["-loadvm", "t5"])

    def test_rtc_is_pinned_and_configurable(self):
        # E9463: never host time; A6700_RTC_BASE overrides; a malformed base refuses.
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("A6700_RTC_BASE", None)
            qdir = tempfile.TemporaryDirectory()
            self.addCleanup(qdir.cleanup)
            patcher = mock.patch.object(r, "QBIN", write_qemu_stub(Path(qdir.name)))  # hermetic: no real build needed
            patcher.start()
            self.addCleanup(patcher.stop)
            cmd = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False)
            self.assertEqual(cmd[cmd.index("-rtc") + 1], f"base={r.RTC_BASE_DEFAULT},clock=vm")
            r.set_rtc_base("2030-05-06")
            cmd = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False)
            self.assertEqual(cmd[cmd.index("-rtc") + 1], "base=2030-05-06,clock=vm")
            # Identity hashes every boot input; stand in constructed files for the proprietary ones.
            for name in ("KERNEL", "DTB", "INITRD", "BACKUP", "AVCAM", "EMMC_BASE"):
                fixture = Path(qdir.name) / f"fixture-{name.lower()}"
                fixture.write_bytes(name.encode())
                fp = mock.patch.object(r, name, fixture)
                fp.start()
                self.addCleanup(fp.stop)
            sp = mock.patch.object(r, "SD_CARD", None)
            sp.start()
            self.addCleanup(sp.stop)
            self.assertEqual(r.ap_snapshot_identity("a=on", kemco_text="k")["rtc"], "base=2030-05-06,clock=vm")
            with self.assertRaises(SystemExit):
                r.set_rtc_base("utc")
            os.environ["A6700_RTC_BASE"] = "now"
            with self.assertRaises(ValueError):
                r.rtc_spec()

    def test_pc_gates_option_is_default_off_and_builds_plugin_arg(self):
        base = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False)
        self.assertNotIn("-plugin", base)
        cmd = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False,
                               pc_gates=(Path("/p/lib.dylib"), Path("/g/gates.txt")))
        self.assertEqual(cmd[cmd.index("-plugin") + 1],
                         "/p/lib.dylib,gates=/g/gates.txt,out=/x/pc_gates.log")
        self.assertNotIn("-gdb", cmd)
        with self.assertRaises(ValueError):
            r.pc_gate_plugin_arg(Path("/p,q/lib"), Path("/g"), Path("/o"))

    def test_parse_pc_gates_prefers_exit_table(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pc_gates.log"
            f.write_text("HIT name=G1 hits=1 seq=0 vcpu=2 pc=0x1 base=0x7f000 icount=5 wall_ns=1\n"
                         "HIT name=G2 hits=1 seq=1 vcpu=2 pc=0x2 base=0x7f000 icount=9 wall_ns=2\n"
                         "GATE name=G1 kind=rel va=0x1 hits=3 first_icount=5 last_icount=8\n")
            g = r.parse_pc_gates(f)
            self.assertEqual(g["G1"]["source"], "GATE")
            self.assertEqual(g["G1"]["hits"], "3")
            self.assertEqual(g["G2"]["source"], "HIT")
            self.assertEqual(r.parse_pc_gates(Path(d) / "none"), {})

    def test_refuses_raw_base(self):
        with self.assertRaises(ValueError):
            r.build_qemu_cmd(Path("/x"), r.EMMC_BASE, "a=on", False, False)
        with self.assertRaises(ValueError):
            r.build_qemu_cmd(Path("/x"), Path("/x/emmc.img"), "a=on", False, False)

    def test_summary_and_big_log_deletion(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "uart0.log").write_text("[    1.000000] a\n[   13.250000] last line\n\n")
            (d / "run.out").write_text("A6700GICDBG dist write off=104 val=40\n")
            (d / "unimp.log").write_text(
                "a6700-timer0: x\na6700-timer0: y\na6700-gpe0: z\nintid54 set\n")
            (d / "huge.log").write_text("x")
            (d / "emmc.qcow2").write_text("keep")
            old = r.BIG_LOG_BYTES
            r.BIG_LOG_BYTES = 0  # any non-empty log counts as big
            try:
                s = r.write_summary(d, {"command": ["q"], "exit_status": "exit 0"}, False)
            finally:
                r.BIG_LOG_BYTES = old
            self.assertEqual(s["last_uart_line"], "[   13.250000] last line")
            self.assertEqual(s["last_uart_guest_time"], 13.25)
            self.assertEqual(s["device_prefixes"], {"a6700-gpe0": 1, "a6700-timer0": 2})
            self.assertEqual(s["gic"], {"intid54": 1, "dist write off=104 val=40": 1})
            self.assertEqual(set(s["deleted_logs"]), {"unimp.log", "huge.log", "run.out", "uart0.log"})
            self.assertTrue((d / "emmc.qcow2").exists())
            self.assertEqual(json.loads((d / "summary.json").read_text())["exit_status"], "exit 0")
            self.assertTrue((d / "summary.txt").exists())

    def test_keep_big_logs(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "unimp.log").write_text("x")
            self.assertEqual(r.delete_big_logs(Path(d), True), {})
            self.assertTrue((Path(d) / "unimp.log").exists())

    def test_uart_guest_time(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "u.log"
            p.write_text("[    2.5] a\nno stamp\n")
            self.assertEqual(r.uart_guest_time(p), 2.5)

    def test_stop_rules_on_synthetic_streams(self):
        rules = r.StopRules(t0=0.0, success=re.compile("DONE"),
                            fail=(re.compile("Oops"),), stall_after=20.0, max_wall=120.0)
        self.assertIsNone(rules.on_uart_lines(["[ 1.0] boot", "[ 2.0] nothing"]))
        rules.on_uart_growth(10.0)
        self.assertIsNone(rules.check(29.9, {}))  # 19.9 s of silence
        self.assertEqual(rules.check(30.0, {})[0], "stall")  # 20 s of silence
        self.assertEqual(rules.on_uart_lines(["[ 3.0] DONE"])[0], "success-marker")
        self.assertEqual(rules.on_uart_lines(["Oops: x", "DONE"])[0], "fail-marker")
        self.assertEqual(rules.check(119.0, {"uart0.log": 1})[0], "stall")  # stall wins
        self.assertEqual(r.StopRules(t0=0.0, max_wall=120.0).check(121.0, {})[0], "max-wall")
        self.assertEqual(rules.check(5.0, {"run.out": r.LOG_CAP_BYTES + 1})[0], "log-cap")
        self.assertEqual(rules.check(5.0, {}, head_freeze="gate missed")[0], "head-freeze")
        self.assertIsNone(r.StopRules(t0=0.0).check(1e6, {}))  # all rules off by default


def fake_outcome(name, event=None):
    ctl = {"final": True, "verdict": name, "event": event, "end_guest_ns": 5, "end_icount": 2}
    return rcr.Outcome(verdicts.resolve(verdicts.parse_qom_json(ctl)), f"{name} (fake)", 1.5,
                       "qmp-stop", {"events": [], "windows": [], "truncated": False}, None)


class RunctlModeTests(unittest.TestCase):
    """runctl is the default; --legacy keeps v1 (no guest, QEMU and the overlay are stubbed)."""

    def run_main(self, extra, outcome=None, gates=None):
        d = Path(tempfile.mkdtemp(prefix="apr"))
        kemco = d / "kemco.txt"
        kemco.write_text("console=ttynull0\n")
        stub = write_qemu_stub(d)
        run = d / "run"
        calls = []

        def fake_drive(*a, **k):
            calls.append(a)
            return outcome or fake_outcome("budget")

        def fake_sub_run(cmd, check=False, **kw):
            return _fake_qemu_img(cmd, check=check, **kw)

        argv = [str(run)] + extra
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(r, "QBIN", stub))
            st.enter_context(mock.patch.object(r, "KEMCO", kemco))
            st.enter_context(mock.patch.object(r.subprocess, "run", fake_sub_run))
            st.enter_context(mock.patch.object(rcr, "drive", fake_drive))
            st.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = r.main(argv)
        summary = json.loads((run / "summary.json").read_text())
        return code, summary, calls

    def test_default_is_runctl_with_qmp_and_no_observers(self):
        code, s, calls = self.run_main(["--budget", "3", "--idle", "2", "--idle-max-insns", "7"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(code, 11)  # budget
        self.assertEqual(s["schema_version"], 2)
        self.assertEqual(s["mode"], "runctl")
        self.assertEqual(s["run_verdict"]["name"], "budget")
        self.assertEqual(s["verdict"], "budget")  # v1 key kept
        self.assertIn("exit_status", s)
        cmd = s["command"]
        machine = cmd[cmd.index("-M") + 1]
        self.assertIn(",runctl=on,", machine)
        self.assertIn("runctl-budget-ns=3000000000", machine)
        self.assertIn("runctl-idle-ns=2000000000", machine)
        self.assertIn("runctl-idle-max-insns=7", machine)
        self.assertIn("-qmp", cmd)
        self.assertEqual(cmd[cmd.index("-monitor") + 1], "none")
        self.assertNotIn("-gdb", cmd)
        self.assertEqual(s["runctl_config"]["guard_wall_s"], rcr.RUNCTL_GUARD_AP_S)

    def test_exit_codes_follow_the_verdict(self):
        for name, code in (("reached", 0), ("idle", 10), ("budget", 11), ("fault", 20),
                           ("refused", 30)):
            with self.subTest(name):
                got, s, _ = self.run_main([], fake_outcome(name))
                self.assertEqual(got, code)
                self.assertEqual(s["run_verdict"]["exit_code"], code)

    def test_explicit_max_wall_is_the_guard(self):
        _, s, calls = self.run_main(["--max-wall", "42"])
        self.assertEqual(s["runctl_config"]["guard_wall_s"], 42.0)
        self.assertEqual(calls[0][3], 42.0)

    def test_legacy_restores_v1(self):
        with mock.patch.object(r, "monitor", lambda *a, **k: ("exited", "qemu exited with status 0")):
            code, s, calls = self.run_main(["--legacy"])
        self.assertEqual((code, calls), (0, []))
        self.assertEqual(s["mode"], "legacy")
        self.assertNotIn("run_verdict", s)
        self.assertNotIn("schema_version", s)
        self.assertEqual(s["verdict"], "exited")
        machine = s["command"][s["command"].index("-M") + 1]
        self.assertNotIn("runctl", machine)
        self.assertNotIn("-qmp", s["command"])
        self.assertEqual(s["stop_rules"]["max_wall"], r.MAX_WALL_DEFAULT)

    def test_stall_flags_need_legacy(self):
        for flag in (["--stall-after", "5"], ["--stall-kill"]):
            with self.subTest(flag), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                r.main(["x"] + flag)

    def test_qmp_and_cp_link_imply_legacy_unless_forced(self):
        ap = mock.Mock()
        ns = lambda **k: mock.Mock(**dict(dict(legacy=False, runctl=False, qmp=None, cp_link=None,
                                              snapshot_at=None, load_snapshot=None, stall_after=None,
                                              stall_kill=False, snapshot_on=None, snapshot_tag=None,
                                              snapshot_dir=None), **k))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(r.resolve_legacy(ns(qmp="/q"), ap))
            self.assertTrue(r.resolve_legacy(ns(cp_link="/l"), ap))
            self.assertTrue(r.resolve_legacy(ns(snapshot_at=3.0), ap))
        self.assertFalse(r.resolve_legacy(ns(qmp="/q", runctl=True), ap))
        self.assertFalse(r.resolve_legacy(ns(), ap))

    def test_uart_markers_are_literal_and_add_uart_stop(self):
        _, s, _ = self.run_main(["--stop-on-uart", "boot done", "--fail-on-uart", "PANIC"])
        machine = s["command"][s["command"].index("-M") + 1]
        self.assertIn("runctl-uart-stop=boot done", machine)
        self.assertIn("runctl-uart-fail=PANIC", machine)
        self.assertIn("runctl-until=uart-stop", machine)
        with self.assertRaises(SystemExit):
            self.run_main(["--stop-on-uart", "a|b"])

    def test_gates_get_stop_tokens_and_plugin_sha_is_recorded(self):
        d = Path(tempfile.mkdtemp(prefix="apg"))
        gates, plugin = d / "gates.txt", d / "libpc_gate_trace.so"
        gates.write_text("G7 rel 1a2b3c deadbeef00112233\nG1 rel 1a2b3d deadbeef00112233\n")
        plugin.write_bytes(b"plugin")
        _, s, _ = self.run_main(["--gates", str(gates), "--pc-gate-plugin", str(plugin),
                                 "--until", "G7,content-frame"])
        cmd = s["command"]
        machine = cmd[cmd.index("-M") + 1]
        self.assertIn("runctl-until=G7,,content-frame", machine)
        eff = Path(s["pc_gates"]["gates_file"])
        self.assertEqual(eff.name, "gates.effective.txt")
        self.assertIn("G7 rel 1a2b3c deadbeef00112233 stop=target", eff.read_text())
        self.assertNotIn("G1 rel 1a2b3d deadbeef00112233 stop", eff.read_text())
        self.assertEqual(s["pc_gates"]["plugin_sha256"], rcr.sha256_file(plugin))
        self.assertEqual(s["pc_gates"]["gates_source_sha256"], rcr.sha256_file(gates))
        plugin_arg = cmd[cmd.index("-plugin") + 1]
        self.assertIn(f"gates={eff.as_posix()}", plugin_arg)

    def test_build_cmd_runctl_opts_default_off(self):
        base = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False)
        self.assertNotIn("runctl", base[base.index("-M") + 1])
        on = r.build_qemu_cmd(Path("/x"), Path("/x/emmc.qcow2"), "a=on", False, False,
                              runctl_opts=",runctl=on")
        self.assertEqual(on[on.index("-M") + 1], "sony-a6700,a=on,runctl=on")

    def test_default_gate_plugin_follows_the_build(self):
        with mock.patch.object(r, "QBIN", Path("/h/qemu-a6700-build/rc3/qemu-10.0.0/build/q")):
            self.assertEqual(r.default_gate_plugin(),
                             r.BOOT / "plugins" / "rc3" / rcr.plugin_filename())


class DefaultQemuBinaryTests(unittest.TestCase):
    """E9453: QEMU 11.1.4 is the default binary; 10.0.0 only as a noticed fallback."""

    def _make(self, root: Path, rel: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        return p

    def _pick(self, home: Path, host=None, env=None):
        with mock.patch.dict("os.environ", {"HOME": str(home), "USERPROFILE": str(home), **(env or {})}, clear=False), \
                mock.patch.object(r, "host_config", return_value=host or {}), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            if env is None:
                import os
                os.environ.pop("QBIN", None)
            return r._qemu_binary(), err.getvalue()

    @unittest.skipUnless(os.name != "nt", "needs symlink semantics; the a6700 runners run under WSL on Windows")
    def test_default_is_11_1_4_current_pointer_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            real = self._make(home, "qemu-a6700-build/bins/q11-a-deadbeef/qemu-system-aarch64")
            self._make(home, "qemu-a6700-build/qemu-10.0.0/build/qemu-system-aarch64")
            (home / "qemu-a6700-build/bins/current").symlink_to("q11-a-deadbeef")
            got, err = self._pick(home)
            self.assertEqual(got, real)
            self.assertEqual(rcr.build_id_of(got), "q11-a-deadbeef")
            self.assertEqual(err, "")

    def test_host_config_prefers_11_1_4_over_10_0_0(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            root = home / "hostroot"
            new = self._make(root, "q11.1.4/qemu-11.1.4/build/qemu-system-aarch64")
            self._make(root, "qemu-10.0.0/build/qemu-system-aarch64")
            got, err = self._pick(home, host={"qemu_build": str(root)})
            self.assertEqual(got, new)
            self.assertEqual(err, "")

    def test_fallback_to_10_0_0_prints_notice(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            old = self._make(home, "qemu-a6700-build/qemu-10.0.0/build/qemu-system-aarch64")
            got, err = self._pick(home)
            self.assertEqual(got, old)
            self.assertIn("11.1.4 not found", err)

    def test_qbin_override_wins_and_nothing_present_names_the_11_path(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            got, _ = self._pick(home, env={"QBIN": "/x/q"})
            self.assertEqual(got, Path("/x/q"))
            got, _ = self._pick(home)
            self.assertEqual(got, home / "qemu-a6700-build/bins/current/qemu-system-aarch64")

    def test_plugin_lookup_for_the_two_11_1_4_trees(self):
        base = Path("/h/qemu-a6700-build")
        self.assertEqual(rcr.build_id_of(base / "q11.1.4b/qemu-11.1.4/build/qemu-system-aarch64"), "q11.1.4b")
        self.assertEqual(rcr.build_id_of(base / "bins/q11-b-0123abcd/qemu-system-aarch64"), "q11-b-0123abcd")


class FakeQmp:
    """Records QMP commands; answers qom-get runctl-verdict and the savevm HMP calls."""

    def __init__(self, hmp_savevm="", listing="Snapshot list:\nID TAG\n1  {tag}\n", stop=None):
        self.calls, self.hmp_savevm, self.listing, self.tag = [], hmp_savevm, listing, None
        self.stop = stop or {"stop_guest_ns": 1000, "stop_icount": 500, "loaded_from_snapshot": False}

    def command(self, name, args=None, timeout_s=None):
        self.calls.append((name, args))
        if name == "qom-get":
            return json.dumps(dict(self.stop, verdict="reached"))
        line = (args or {}).get("command-line", "")
        if line.startswith("savevm"):
            self.tag = line.split()[1]
            return self.hmp_savevm
        return self.listing.format(tag=self.tag)


class SnapshotRunTests(unittest.TestCase):
    """--snapshot-on / --load-snapshot in runctl mode (QEMU, QMP and qemu-img are fakes)."""

    EVENT = {"name": "G1", "kind": "target", "guest_ns": 900, "icount": 450, "vcpu": 0, "pc": "0x10"}
    ENTRY = {"id": "1", "name": "ev-G1", "vm-state-size": 1234, "date-sec": 5, "date-nsec": 6,
             "vm-clock-sec": 0, "vm-clock-nsec": 1000}

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="aps"))
        self.inputs = {}
        for name in ("KERNEL", "DTB", "INITRD", "BACKUP", "AVCAM", "EMMC_BASE"):
            p = self.d / name.lower()
            p.write_bytes(name.encode())
            self.inputs[name] = p
        (self.d / "kemco.txt").write_text("console=ttynull0\n")
        self.gates = self.d / "gates.txt"
        self.gates.write_text("G1 abs 1000\nG2 abs 2000\n")
        self.plugin = self.d / "libpc_gate_trace.so"
        self.plugin.write_bytes(b"plugin")
        self.qbin = write_qemu_stub(self.d)
        self.snapdir = self.d / "snaps"
        self.drive_kwargs = []
        self.entries = [dict(self.ENTRY)]

    def run_main(self, extra, outcome=None, hook_final=None, qmp=None, snapdir=True):
        calls = []
        run = self.d / f"run{len(list(self.d.glob('run*')))}"

        def fake_drive(*a, **k):
            calls.append(a)
            self.drive_kwargs.append(k)
            if k.get("on_final") and hook_final:
                k["on_final"](qmp or FakeQmp(), hook_final)
            return outcome or fake_outcome("reached", self.EVENT)

        def fake_sub_run(cmd, check=False, **kw):
            return _fake_qemu_img(cmd, check=check, **kw)

        def fake_info(path, qemu_img=None, run=None):
            return {"snapshots": self.entries, "virtual-size": 1}

        argv = [str(run)] + (["--snapshot-dir", str(self.snapdir)] if snapdir else []) + extra
        out = io.StringIO()
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(r, "QBIN", self.qbin))
            st.enter_context(mock.patch.object(r, "KEMCO", self.d / "kemco.txt"))
            for name, p in self.inputs.items():
                st.enter_context(mock.patch.object(r, name, p))
            st.enter_context(mock.patch.object(r.subprocess, "run", fake_sub_run))
            st.enter_context(mock.patch.object(r.snapshots, "qcow2_info", fake_info))
            st.enter_context(mock.patch.object(rcr, "drive", fake_drive))
            st.enter_context(contextlib.redirect_stdout(out))
            code = r.main(argv)
        summary = json.loads((run / "summary.json").read_text())
        return code, summary, calls

    def snap_flags(self, tag="ev-G1"):
        return ["--snapshot-on", "G1", "--snapshot-tag", tag, "--gates", str(self.gates),
                "--pc-gate-plugin", str(self.plugin)]

    # -- flag parsing ---------------------------------------------------------------------
    def parse(self, argv):
        ap = mock.Mock()
        ns = mock.Mock(**dict(dict(legacy=False, runctl=False, qmp=None, cp_link=None, snapshot_at=None,
                                   load_snapshot=None, stall_after=None, stall_kill=False,
                                   snapshot_on=None, snapshot_tag=None, snapshot_dir=None),
                              **argv))
        return r.resolve_legacy(ns, ap), ap, ns

    def test_snapshot_on_forces_runctl(self):
        legacy, ap, ns = self.parse({"snapshot_on": "G1"})
        self.assertFalse(legacy)
        self.assertTrue(ns.runctl)
        ap.error.assert_not_called()

    def test_snapshot_on_excludes_legacy(self):
        _, ap, _ = self.parse({"snapshot_on": "G1", "legacy": True})
        ap.error.assert_called_once()

    def test_load_snapshot_stays_legacy_unless_runctl(self):
        self.assertTrue(self.parse({"load_snapshot": "t60"})[0])
        legacy, ap, _ = self.parse({"load_snapshot": "t60", "runctl": True})
        self.assertFalse(legacy)
        ap.error.assert_not_called()

    def test_snapshot_at_is_refused_in_runctl_mode(self):
        _, ap, _ = self.parse({"snapshot_at": 3.0, "runctl": True})
        ap.error.assert_called_once()

    def test_tag_or_dir_alone_is_an_error(self):
        _, ap, _ = self.parse({"snapshot_tag": "x"})
        ap.error.assert_called_once()

    def test_real_parser_accepts_the_flags(self):
        code, s, calls = self.run_main(self.snap_flags())
        self.assertEqual(len(calls), 1)
        self.assertEqual(s["mode"], "runctl")
        machine = s["command"][s["command"].index("-M") + 1]
        self.assertIn("runctl-until=G1", machine)       # the snapshot event is a target event
        eff = Path(s["pc_gates"]["gates_file"]).read_text()
        self.assertIn("G1 abs 1000 stop=target", eff)
        self.assertNotIn("-loadvm", s["command"])
        self.assertNotIn("-S", s["command"])

    # -- snapshot-on -----------------------------------------------------------------------
    def final(self, name="reached", event=None):
        return {"final": True, "verdict": name, "event": event or self.EVENT}

    def test_snapshot_on_saves_and_writes_manifest(self):
        code, s, _ = self.run_main(self.snap_flags(), hook_final=self.final())
        self.assertEqual(code, 0)
        snap = s["snapshot"]
        self.assertTrue(snap["saved"], snap)
        manifest = json.loads(Path(snap["manifest"]).read_text())
        self.assertEqual(manifest["tag"], "ev-G1")
        self.assertEqual(manifest["event"], "G1")
        self.assertEqual(manifest["guest_ns"], 1000)
        self.assertEqual(manifest["icount"], 500)
        self.assertEqual(manifest["qcow2"]["entry"], self.ENTRY)
        self.assertEqual(manifest["identity"]["qemu"]["sha256"], s["qemu_sha256"])
        self.assertEqual(manifest["identity"]["plugin"]["sha256"], rcr.sha256_file(self.plugin))
        self.assertEqual(snap["identity_sha256"], manifest["identity_sha256"])
        self.assertTrue((self.snapdir / "emmc.qcow2").exists())   # overlay lives in the snapshot dir
        self.assertFalse(list(Path(s["command"][0]).parent.glob("run*/emmc.qcow2")))

    def test_savevm_is_only_issued_at_the_stop(self):
        q = FakeQmp()
        self.run_main(self.snap_flags(), hook_final=self.final(), qmp=q)
        hmp = [c[1]["command-line"] for c in q.calls if c[0] == "human-monitor-command"]
        self.assertEqual(hmp, ["savevm ev-G1", "info snapshots"])

    def test_event_mismatch_takes_no_snapshot_and_exits_50(self):
        other = dict(self.EVENT, name="G2")
        code, s, _ = self.run_main(self.snap_flags(), hook_final=self.final(event=other),
                                   outcome=fake_outcome("reached", other))
        self.assertEqual(code, 50)
        self.assertFalse(s["snapshot"]["saved"])
        self.assertIn("G2", s["snapshot"]["reason"])
        self.assertFalse(list(self.snapdir.glob("*.manifest.json")))

    def test_failing_verdict_keeps_its_own_exit_code(self):
        code, s, _ = self.run_main(self.snap_flags(), hook_final=self.final("budget", None),
                                   outcome=fake_outcome("budget"))
        self.assertEqual(code, 11)
        self.assertFalse(s["snapshot"]["saved"])

    def test_hmp_error_is_not_a_snapshot(self):
        q = FakeQmp(hmp_savevm="Error: Device 'x' is writable but does not support snapshots")
        code, s, _ = self.run_main(self.snap_flags(), hook_final=self.final(), qmp=q)
        self.assertEqual(code, 50)
        self.assertIn("savevm failed", s["snapshot"]["reason"])
        self.assertFalse(list(self.snapdir.glob("*.manifest.json")))

    def test_unknown_event_is_refused_before_launch(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main(["--snapshot-on", "G9_typo", "--gates", str(self.gates),
                           "--pc-gate-plugin", str(self.plugin)])
        self.assertIn("G9_typo", str(cm.exception))
        with self.assertRaises(SystemExit):
            self.run_main(["--snapshot-on", "uart-stop"])      # needs --stop-on-uart

    def test_existing_overlay_is_not_reused_without_load(self):
        self.snapdir.mkdir()
        (self.snapdir / "emmc.qcow2").write_text("x")
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.snap_flags())
        self.assertIn("--load-snapshot", str(cm.exception))

    # -- load ------------------------------------------------------------------------------
    def build_parent(self):
        code, s, _ = self.run_main(self.snap_flags(), hook_final=self.final())
        self.assertEqual(code, 0)
        return s

    def load_flags(self):
        return ["--runctl", "--load-snapshot", "ev-G1"]

    def test_load_verifies_then_starts_paused_and_conts(self):
        self.build_parent()
        code, s, calls = self.run_main(self.load_flags() + ["--budget", "2"],
                                       outcome=fake_outcome("budget"))
        self.assertEqual(len(calls), 1)
        cmd = s["command"]
        self.assertEqual(cmd[cmd.index("-loadvm") + 1], "ev-G1")
        self.assertIn("-S", cmd)
        self.assertEqual(cmd[cmd.index("-monitor") + 1], "none")          # no HMP socket in runctl mode
        self.assertTrue(self.drive_kwargs[-1]["cont_on_connect"])
        loaded = s["snapshot_loaded"]
        self.assertEqual(loaded["tag"], "ev-G1")
        self.assertEqual(loaded["guest_ns"], 1000)
        self.assertEqual(s["run_verdict"]["name"], "budget")

    # -- automatic start from the ladder (owner order, E9396) --------------------------------
    def ladder_file(self):
        f = self.d / "ladder.toml"
        f.write_text(f'''[ladder]
name = "t"
snapshot_dir = "{self.snapdir.as_posix()}"
rundir_root = "{(self.d / 'runs').as_posix()}"
machine_opts = "{r.DEFAULT_OPTS}"
gates = "{self.gates.as_posix()}"
event_order = ["G1", "G2"]

[[rung]]
name = "ev-G1"
event = "G1"
''')
        return f

    def auto_flags(self, *extra):
        return ["--ladder", str(self.ladder_file()), "--gates", str(self.gates),
                "--pc-gate-plugin", str(self.plugin)] + list(extra)

    def test_auto_start_loads_the_latest_rung_from_a_clone(self):
        self.build_parent()
        code, s, _ = self.run_main(self.auto_flags("--until", "G2", "--budget", "5"),
                                   outcome=fake_outcome("reached", dict(self.EVENT, name="G2")), snapdir=False)
        self.assertEqual(s["start"], "snapshot:ev-G1")
        self.assertTrue(s["start_detail"]["auto"])
        cmd = s["command"]
        self.assertEqual(cmd[cmd.index("-loadvm") + 1], "ev-G1")
        self.assertIn("-S", cmd)
        rundir = Path(s["start_detail"]["overlay_clone"]["path"]).parent
        self.assertIn(f"file={rundir / 'emmc.qcow2'}", " ".join(cmd))  # the clone, never the ladder overlay
        self.assertAlmostEqual(s["start_detail"]["budget_s_effective"], 5 - 1000 / 1e9)
        machine = cmd[cmd.index("-M") + 1]
        self.assertIn("runctl-budget-ns=4999999000", machine)

    def test_target_at_or_before_the_rung_boots_cold(self):
        self.build_parent()
        code, s, _ = self.run_main(self.auto_flags("--until", "G1"), snapdir=False)
        self.assertEqual(s["start"], "cold")
        self.assertIn("rung", s["start_reason"])
        self.assertNotIn("-loadvm", s["command"])

    def test_cold_flag_records_the_reason(self):
        self.build_parent()
        code, s, _ = self.run_main(self.auto_flags("--until", "G2", "--cold", "boot under test"), snapdir=False)
        self.assertEqual(s["start"], "cold")
        self.assertIn("boot under test", s["start_reason"])
        self.assertNotIn("-loadvm", s["command"])

    def test_no_rung_is_a_notice_or_with_require_snapshot_a_refusal(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, s, _ = self.run_main(self.auto_flags("--until", "G2"), snapdir=False)
        self.assertEqual(s["start"], "cold")
        self.assertIn("a6700_snapshot_ladder build", err.getvalue())
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.auto_flags("--until", "G2", "--require-snapshot"), snapdir=False)
        self.assertIn("REFUSED", str(cm.exception))

    def test_cold_excludes_snapshot_flags(self):
        with self.assertRaises(SystemExit):
            self.run_main(["--cold", "x", "--require-snapshot"], snapdir=False)

    def test_load_refuses_without_manifest(self):
        self.snapdir.mkdir()
        (self.snapdir / "emmc.qcow2").write_text("x")
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.load_flags())
        self.assertIn("no snapshot manifest", str(cm.exception))

    def test_load_refuses_a_changed_qemu_binary(self):
        self.build_parent()
        self.qbin.write_bytes(self.qbin.read_bytes() + b"\n# rebuilt\n")
        calls = []
        with self.assertRaises(SystemExit) as cm:
            _, _, calls = self.run_main(self.load_flags())
        self.assertIn("does not match this run", str(cm.exception))
        self.assertIn("qemu binary", str(cm.exception))
        self.assertEqual(calls, [])                                     # QEMU was never started

    def test_load_refuses_changed_machine_options(self):
        self.build_parent()
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.load_flags() + ["--machine-opts", "gpe-execute=on"])
        self.assertIn("machine_opts", str(cm.exception))

    def test_load_refuses_a_changed_input(self):
        self.build_parent()
        self.inputs["AVCAM"].write_bytes(b"other av-cam")
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.load_flags())
        self.assertIn("input av-cam", str(cm.exception))

    def test_load_refuses_a_changed_qcow2_entry(self):
        self.build_parent()
        self.entries = [dict(self.ENTRY, **{"vm-state-size": 99})]
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.load_flags())
        self.assertIn("qcow2 snapshot entry changed", str(cm.exception))

    def test_load_refuses_a_missing_tag_in_the_qcow2(self):
        self.build_parent()
        self.entries = []
        with self.assertRaises(SystemExit) as cm:
            self.run_main(self.load_flags())
        self.assertIn("no snapshot tag", str(cm.exception))

    def test_chain_step_loads_the_parent_and_records_it(self):
        self.build_parent()
        self.entries = [dict(self.ENTRY), dict(self.ENTRY, id="2", name="ev-G2", **{"vm-state-size": 77})]
        other = dict(self.EVENT, name="G2")
        code, s, _ = self.run_main(
            ["--snapshot-on", "G2", "--snapshot-tag", "ev-G2", "--load-snapshot", "ev-G1",
             "--gates", str(self.gates), "--pc-gate-plugin", str(self.plugin)],
            hook_final=self.final(event=other), outcome=fake_outcome("reached", other))
        self.assertEqual(code, 0)
        self.assertTrue(s["snapshot"]["saved"], s["snapshot"])
        m = json.loads(Path(s["snapshot"]["manifest"]).read_text())
        self.assertEqual(m["parent"], "ev-G1")
        self.assertIn("-S", s["command"])


class PcGatesEventLineTests(unittest.TestCase):
    """The runctl plugin patch (AlphaPrism-dev/emulators) adds EVENT lines to pc_gates.log."""

    def test_pc_gates_parser_ignores_event_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "pc_gates.log"
            log.write_text(
                "HIT name=g1 hits=1 seq=0 vcpu=0 pc=0x10 base=- icount=5 wall_ns=1\n"
                "EVENT name=g1 kind=target icount=5 vcpu=0 pc=0x10 via=runctl\n")
            gates = r.parse_pc_gates(log)
            self.assertEqual(list(gates), ["g1"])
            self.assertEqual(gates["g1"]["icount"], "5")


if __name__ == "__main__":
    unittest.main()
