"""Offline tests for the a6700 AP<->CP link harness (tools.research.a6700_link_harness).

Offline only: no QEMU, no camera, USB, SD or /dev/mem.  Every socket is a
``socket.socketpair`` or a temp-directory UNIX socket created and closed by
the test; every child process is a short-lived interpreter started and killed
through the harness's own :class:`ProcessSet`; the dry-run path starts nothing.
The live AP-only proof run with the fake peer is a preserved receipt under
``artifacts/a6700-boot/analysis/a6700-link-harness/``, not a test (see
docs/evidence/9243-a6700-link-harness.md).
"""

import dataclasses
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tools.research import a6700_link as link
from tools.research import a6700_link_harness as h


def pack_u32(value):
    return struct.pack("<I", value)


# The harness owns UNIX-domain sockets and POSIX child process groups (see its
# docstring), so the cases that exercise those primitives need the host to
# provide them; a platform without them cannot run that path at all.
UNIX_SOCKETS = hasattr(socket, "AF_UNIX")
PROCESS_GROUPS = hasattr(os, "killpg") and hasattr(os, "getpgid")


def _tmp_dir(case):
    d = Path(tempfile.mkdtemp(prefix="a6700-link-harness-test-"))
    case.addCleanup(shutil.rmtree, str(d), ignore_errors=True)
    return d


def _golden_body():
    """The documented first AP bank-A publish as a decoded Write body."""
    return link.decode_frame(h.GOLDEN_WRITE[:16], h.GOLDEN_WRITE[16:]).body


# Condensed [O] lines of run-cp-link-5 (E9225 4.1/4.2), exact formats.
MODEL_LOG_TEXT = "\n".join([
    "a6700-cp: stub enabled (read-only observer, handshake pulses only)",
    "a6700-cp-link: typed link backend on chardev 'chl' "
    "(HELLO/WRITE/READ_REQ/READ_RESP/BELL/ERROR)",
    "a6700-cp-link: enabled (chardev 'chl'): pciedma bank A publishes leave as "
    "one WRITE frame, bank B pulls await READ_RESP; snapshots blocked",
    "a6700-cp-link: chardev opened; sending HELLO (AP role, max payload 4096)",
    "a6700-cp-link: handshake open (CP role, max payload 4096)",
    "a6700-pciedma: issue bank A <- q=0 (count 1)",
    "a6700-cp-link: WRITE #1 to peer: parts 3 bytes 40",
    "a6700-cp-link:   part 0 PA 0x3f82020 len 32",
    "a6700-cp-link:   part 1 PA 0x3f82004 len 4",
    "a6700-cp-link:   part 2 PA 0x3f83ce8 len 4",
    "a6700-pciedma: link route bank A q=0 cmd=0x300: A1 AP send -> CP ring "
    "HIGH window page 0 slot 0",
    "a6700-cp-link: WRITE #1 space AP parts 3: [PA 0x403f80020 len 32] "
    "[PA 0x403f80004 len 4] [PA 0x403f81ce8 len 4] first 32 bytes: c0 f8 1f 08 "
    "04 00 00 00 60 00 00 00 fc 08 a2 92 a5 a5 a5 a5 00 00 00 00 00 00 00 00 "
    "00 00 00 00",
    "a6700-cp-link: BELL ch 0 kind 1 level 1 -> P17.4 (bell 1)",
    "a6700-pciedma: write +0x054 <- 0xffffffff (n=14)",
    "a6700-cp-link: WRITE #2 to peer: parts 3 bytes 40",
    "a6700-cp-link:   part 0 PA 0x3f82040 len 32",
    "a6700-cp-link:   part 1 PA 0x3f82004 len 4",
    "a6700-cp-link:   part 2 PA 0x3f83ce8 len 4",
]) + "\n"

# The fail-closed probe of run-cp-link-bad-3 (E9225 5).
MODEL_LOG_BAD_TEXT = "\n".join([
    "a6700-cp-link: chardev opened; sending HELLO (AP role, max payload 4096)",
    "a6700-cp-link: handshake open (CP role, max payload 4096)",
    "a6700-cp-link: ERROR: WRITE is outside the AP-page allow-list (error 1); "
    "no further frame is applied",
    "a6700-cp-link: chardev closed; the peer is no longer ready",
]) + "\n"


class PlanTests(unittest.TestCase):
    def _plan(self, **kwargs):
        d = _tmp_dir(self) / "run"
        # dry-run keeps the command building identical but skips the
        # host-dependent QBIN/eMMC/peer-script existence checks, so the plan
        # tests run on a machine without the QEMU build.
        defaults = dict(harness_dir=d, dry_run=True)
        defaults.update(kwargs)
        return h.build_plan(**defaults)

    def test_ap_fake_plan_builds_the_documented_commands(self):
        # Host paths are spelled by the host ("/tmp/x.sock" is not a Windows
        # path); the plan must carry the given path verbatim into both commands.
        sock = Path("/tmp/x.sock")
        plan = self._plan(socket_path=sock)
        self.assertEqual(plan.ap.rundir, plan.harness_dir / "ap")
        cmd = plan.ap.runner_command
        self.assertEqual(cmd[:3], [sys.executable, "-m", "tools.research.a6700_run"])
        self.assertEqual(cmd[cmd.index("--cp-link") + 1], str(sock))
        self.assertIn("--keep-big-logs", cmd)
        self.assertEqual(cmd[cmd.index("--machine-opts") + 1], h.AP_MACHINE_OPTS)
        peer = plan.peer_command
        self.assertEqual(peer[:2], [sys.executable, str(h.PEER_SCRIPT)])
        self.assertEqual(peer[peer.index("--socket") + 1], str(sock))
        self.assertEqual(Path(peer[peer.index("--receipt") + 1]),
                         plan.harness_dir / "peer.json")

    def test_default_socket_is_short_and_outside_the_repo(self):
        plan = self._plan()
        self.assertEqual(plan.socket_path.parent, h.default_socket_dir())
        self.assertEqual(plan.socket_path.name, "a6700-link-harness-run.sock")
        self.assertLess(len(str(plan.socket_path)), 104, "macOS sun_path limit")

    def test_expanded_qemu_command_is_observer_free(self):
        plan = self._plan()
        cmd = plan.ap.qemu_command
        machine = cmd[cmd.index("-M") + 1]
        self.assertTrue(machine.startswith("sony-a6700,"))
        self.assertTrue(machine.endswith(",cp-link=chl"))
        self.assertIn("cp-stub=on", machine)
        chardev = cmd[cmd.index("-chardev") + 1]
        self.assertEqual(chardev, f"socket,id=chl,path={plan.socket_path},"
                                  "server=on,wait=off,telnet=off")
        self.assertEqual(cmd[cmd.index("-monitor") + 1], "none")
        self.assertNotIn("-gdb", cmd)
        self.assertNotIn("-s", cmd)
        self.assertIn("-icount", cmd)

    def test_cp_endpoint_gate_is_on_and_can_still_refuse(self):
        self.assertTrue(h.CP_ENDPOINT_IMPLEMENTED)
        saved = h.CP_ENDPOINT_IMPLEMENTED
        try:
            h.CP_ENDPOINT_IMPLEMENTED = False
            with self.assertRaises(h.HarnessError) as ctx:
                self._plan(side="cp")
        finally:
            h.CP_ENDPOINT_IMPLEMENTED = saved
        self.assertIn("CP_ENDPOINT_IMPLEMENTED", str(ctx.exception))

    def test_both_plan_has_two_sides_and_two_sockets(self):
        plan = self._plan(side="both", socket_path="/tmp/ap.sock")
        self.assertEqual(plan.effective_peer, "bridge")
        self.assertEqual(plan.ap.name, "ap")
        self.assertEqual(plan.cp.name, "cp")
        self.assertEqual(plan.socket_path, Path("/tmp/ap.sock"))
        self.assertEqual(plan.socket_cp, Path("/tmp/ap-cp.sock"))
        self.assertEqual(plan.cp.socket_path, plan.socket_cp)
        self.assertIsNone(plan.peer_command)
        ap_cmd = plan.ap.runner_command
        self.assertEqual(ap_cmd[:3], [sys.executable, "-m", "tools.research.a6700_run"])
        # The plan carries the host's spelling of the path verbatim (see
        # test_ap_fake_plan_builds_the_documented_commands).
        self.assertEqual(ap_cmd[ap_cmd.index("--cp-link") + 1],
                         str(Path("/tmp/ap.sock")))
        cp_cmd = plan.cp.runner_command
        self.assertEqual(cp_cmd[:3], [sys.executable, "-m", "tools.research.a6700_cp_run"])
        self.assertEqual(cp_cmd[cp_cmd.index("--cp-link") + 1],
                         str(Path("/tmp/ap-cp.sock")))
        self.assertIn("--loader-exec", cp_cmd)
        self.assertIn("--pcie-ep-respond", cp_cmd)
        self.assertIn("--cp-dmac-model", cp_cmd)
        self.assertIn("--cp-aif-window2", cp_cmd)
        self.assertEqual(cp_cmd[cp_cmd.index("--cp-aif-family") + 1],
                         str(h.CP_AIF_FAMILY))
        for flag in ("--cp-f348-window", "--cp-zpd-window",
                     "--cp-camtdl-window"):
            self.assertIn(flag, cp_cmd)
        self.assertEqual(cp_cmd[cp_cmd.index("--cp-camtdl-ports") + 1],
                         str(h.CP_CAMTDL_PORTS))
        # E9281 replaced the boolean --cp-tdlaif-window with the counted
        # --cp-tdlaif-ports N (pages 0xF3A2E000/0xF3A2F000/0xF3A58000); the
        # runner refuses the old flag, so the plan must never carry it.
        self.assertNotIn("--cp-tdlaif-window", cp_cmd)
        self.assertEqual(cp_cmd[cp_cmd.index("--cp-tdlaif-ports") + 1],
                         str(h.CP_TDLAIF_PORTS))
        self.assertEqual(h.CP_TDLAIF_PORTS, 1)
        self.assertIn("--no-hmp-sample", cp_cmd)
        self.assertEqual(cp_cmd[cp_cmd.index("--cores") + 1], "4")
        self.assertEqual(cp_cmd[cp_cmd.index("--backup") + 1], str(h.CP_BACKUP))
        preloads = [cp_cmd[i + 1] for i, arg in enumerate(cp_cmd) if arg == "--preload"]
        self.assertEqual(len(preloads), len(h.CP_PRELOADS))
        machine = plan.cp.qemu_command[plan.cp.qemu_command.index("-M") + 1]
        self.assertTrue(machine.startswith("sony-a6700-cp,"))
        self.assertIn("cp-link=chl_2", machine)
        self.assertIn("cp-dmac-model=on", machine)
        self.assertIn("cp-aif-window2=on", machine)
        self.assertIn("cp-aif-family=9", machine)
        # E9281: cp-tdlaif-ports=1 replaces the retired cp-tdlaif-window=on.
        self.assertIn(
            ",cp-aif-family=9,cp-f348-window=on,cp-zpd-window=on,"
            "cp-camtdl-window=on,cp-tdlaif-ports=1,cp-camtdl-ports=1,"
            "cp-dmac-model=on,cp-link=chl_2,", machine)
        self.assertNotIn("cp-tdlaif-window", machine)
        chardev = plan.cp.qemu_command[plan.cp.qemu_command.index("-chardev") + 1]
        self.assertEqual(chardev, "socket,id=chl_2,path=" +
                         str(Path("/tmp/ap-cp.sock")) +
                         ",server=on,wait=off,telnet=off")

    def test_cp_plan_uses_the_cp_runner_and_one_socket(self):
        plan = self._plan(side="cp", socket_path="/tmp/cp.sock")
        self.assertIsNone(plan.ap)
        self.assertEqual(plan.effective_peer, "protocol-ap")
        self.assertEqual(plan.socket_path, Path("/tmp/cp.sock"))
        self.assertIsNone(plan.socket_cp)
        self.assertEqual(plan.cp.socket_path, Path("/tmp/cp.sock"))
        self.assertIsNone(plan.peer_command)
        self.assertEqual(plan.cp.runner_command[:3],
                         [sys.executable, "-m", "tools.research.a6700_cp_run"])

    def test_main_writes_the_cp_plan_on_dry_run(self):
        d = _tmp_dir(self) / "run"
        rc = h.main([str(d), "--side", "cp", "--dry-run"])
        self.assertEqual(rc, 0)
        receipt = json.loads((d / "harness.json").read_text())
        self.assertEqual(receipt["verdict"], "dry-run")
        self.assertEqual(receipt["commands"]["runner"][2],
                         "tools.research.a6700_cp_run")
        self.assertEqual(receipt["commands"]["cp_runner"][2],
                         "tools.research.a6700_cp_run")
        self.assertEqual(receipt["effective_peer"], "protocol-ap")
        self.assertIsNone(receipt["socket_cp"])
        self.assertFalse((d / "cp").exists(), "no run directory may be created")

    def test_cp_link_in_machine_opts_is_refused(self):
        with self.assertRaises(h.HarnessError):
            self._plan(machine_opts="gpio-model=on,cp-stub=on,cp-link=chl")

    def test_existing_harness_dir_is_refused(self):
        d = _tmp_dir(self)
        with self.assertRaises(h.HarnessError):
            h.build_plan(harness_dir=d)

    def test_bad_timeouts_sides_and_peer_names_are_refused(self):
        with self.assertRaises(h.HarnessError):
            self._plan(qemu_timeout=0)
        with self.assertRaises(h.HarnessError):
            self._plan(peer_mode="real")
        with self.assertRaises(h.HarnessError):
            self._plan(side="quad")

    def test_an_over_long_socket_path_is_refused(self):
        with self.assertRaises(h.HarnessError) as ctx:
            self._plan(socket_path="/" + "x" * 120 + ".sock")
        self.assertIn("sun_path", str(ctx.exception))

    def test_dry_run_writes_a_plan_receipt_and_starts_nothing(self):
        d = _tmp_dir(self) / "run"
        rc = h.main([str(d), "--dry-run"])
        self.assertEqual(rc, 0)
        receipt = json.loads((d / "harness.json").read_text())
        self.assertEqual(receipt["verdict"], "dry-run")
        self.assertTrue(receipt["dry_run"])
        self.assertEqual(receipt["commands"]["runner"][2], "tools.research.a6700_run")
        self.assertIn("qemu", receipt["commands"])
        self.assertNotIn("processes", receipt)
        self.assertFalse((d / "ap").exists(), "no run directory may be created")
        self.assertTrue((d / "harness.log").exists())


class SocketTests(unittest.TestCase):
    @unittest.skipUnless(UNIX_SOCKETS, "requires UNIX-domain sockets")
    def test_prepare_removes_a_stale_entry_and_creates_the_parent(self):
        d = _tmp_dir(self)
        sock_path = d / "sub" / "ap.sock"
        sock_path.parent.mkdir(parents=True)
        listening = socket.socket(socket.AF_UNIX)
        listening.bind(str(sock_path))
        listening.close()
        self.assertTrue(sock_path.exists())
        self.assertIs(h.prepare_socket_path(sock_path), sock_path)
        self.assertFalse(sock_path.exists())

    def test_prepare_refuses_a_directory(self):
        d = _tmp_dir(self)
        (d / "ap.sock").mkdir()
        with self.assertRaises(h.HarnessError):
            h.prepare_socket_path(d / "ap.sock")
        self.assertTrue((d / "ap.sock").is_dir())

    @unittest.skipUnless(UNIX_SOCKETS, "requires UNIX-domain sockets")
    def test_connect_bounded_connects_once_listening(self):
        d = _tmp_dir(self)
        path = d / "s.sock"
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(path))
        srv.listen(1)
        self.addCleanup(srv.close)
        sock = h.connect_bounded(path, time.monotonic() + 5)
        self.addCleanup(sock.close)
        conn, _ = srv.accept()
        self.addCleanup(conn.close)
        conn.sendall(b"x")
        self.assertEqual(sock.recv(1), b"x")

    @unittest.skipUnless(UNIX_SOCKETS, "requires UNIX-domain sockets")
    def test_connect_bounded_is_bounded_when_nothing_listens(self):
        d = _tmp_dir(self)
        t0 = time.monotonic()
        with self.assertRaises(h.HarnessError):
            h.connect_bounded(d / "missing.sock", time.monotonic() + 0.4)
        self.assertLess(time.monotonic() - t0, 5.0)

    @unittest.skipUnless(UNIX_SOCKETS, "requires UNIX-domain sockets")
    def test_connect_bounded_ends_at_once_when_the_owning_runner_exits(self):
        # E9579: a runner that refuses its rung must not leave the harness in the 940 s window
        import subprocess
        import sys
        d = _tmp_dir(self)
        log = d / "runner.out"
        log.write_text("a6700_run: snapshot 'x' does not match this run; refusing to load it\n")
        proc = subprocess.Popen([sys.executable, "-c", "raise SystemExit(2)"])
        proc.wait()
        t0 = time.monotonic()
        with self.assertRaises(h.HarnessError) as cm:
            h.connect_bounded(d / "missing.sock", time.monotonic() + 60,
                              owner=("AP runner", proc, log))
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertIn("AP runner exited (rc 2)", str(cm.exception))
        self.assertIn("refusing to load", str(cm.exception))


class ProcessSetTests(unittest.TestCase):
    def _sleeper(self):
        return [sys.executable, "-c", "import time; time.sleep(30)"]

    @unittest.skipUnless(PROCESS_GROUPS, "requires POSIX process groups")
    def test_kill_all_kills_only_its_own_children(self):
        d = _tmp_dir(self)
        procs = h.ProcessSet()
        first = procs.spawn("first", self._sleeper(), d / "first.out")
        second = procs.spawn("second", self._sleeper(), d / "second.out")
        self.assertEqual([row["name"] for row in procs.snapshot()],
                         ["first", "second"])
        self.assertTrue(all(row["running"] for row in procs.snapshot()))
        outcomes = procs.kill_all()
        self.assertEqual([row["name"] for row in outcomes], ["first", "second"])
        self.assertTrue(all(row["killed"] for row in outcomes))
        self.assertIsNotNone(first.poll())
        self.assertIsNotNone(second.poll())
        # Idempotent: a second pass finds only dead children, does not raise,
        # and the receipt rows still say the harness ended them.
        again = procs.kill_all()
        self.assertTrue(all(row["killed"] for row in again))
        self.assertEqual([row["returncode"] for row in again],
                         [row["returncode"] for row in outcomes])

    def test_kill_all_leaves_an_exited_child_alone(self):
        d = _tmp_dir(self)
        procs = h.ProcessSet()
        quick = procs.spawn("quick", [sys.executable, "-c", "print('done')"],
                            d / "quick.out")
        quick.wait(timeout=10)
        outcomes = procs.kill_all()
        self.assertEqual(outcomes[0]["killed"], False)
        self.assertEqual(outcomes[0]["returncode"], 0)

    @unittest.skipUnless(PROCESS_GROUPS, "requires POSIX process groups")
    def test_spawn_uses_own_process_groups(self):
        d = _tmp_dir(self)
        procs = h.ProcessSet()
        proc = procs.spawn("child", self._sleeper(), d / "c.out")
        self.addCleanup(procs.kill_all)
        self.assertNotEqual(os.getpgid(proc.pid), os.getpgid(0))
        procs.kill("child")
        self.assertIsNotNone(proc.poll())

    @unittest.skipUnless(PROCESS_GROUPS, "requires POSIX process groups")
    def test_a_targeted_kill_is_reported_by_the_final_pass(self):
        # The mid-run kill("peer") path: the receipt row from the finally
        # kill_all() must still say the harness ended the process.
        d = _tmp_dir(self)
        procs = h.ProcessSet()
        proc = procs.spawn("peer", self._sleeper(), d / "p.out")
        self.assertTrue(procs.kill("peer"))
        outcomes = procs.kill_all()
        self.assertIs(outcomes[0]["killed"], True)
        self.assertLess(outcomes[0]["returncode"], 0)   # ended by a signal


RUNNER_STANDIN = """\
import subprocess, sys, time
from pathlib import Path
from tools.research import a6700_run as r
r.install_term_handler()
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                         **r._detach_kwargs())   # like QEMU: its own process group
Path(sys.argv[1]).write_text(str(child.pid))
try:
    time.sleep(60)
finally:
    r.terminate_tree(child)
"""


class RunnerTermTests(unittest.TestCase):
    @unittest.skipUnless(PROCESS_GROUPS, "requires POSIX process groups")
    def test_killing_a_runner_does_not_orphan_its_qemu(self):
        # The runners put QEMU in its own group, out of reach of the harness's group
        # kill; the harness must TERM first so the runner's finally stops QEMU.
        d = _tmp_dir(self)
        pid_file = d / "grandchild.pid"
        procs = h.ProcessSet()
        procs.spawn("runner", [sys.executable, "-c", RUNNER_STANDIN, str(pid_file)],
                    d / "runner.out")
        self.addCleanup(procs.kill_all)
        deadline = time.monotonic() + 20
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        grandchild = int(pid_file.read_text())
        procs.kill("runner")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(grandchild, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            os.kill(grandchild, 9)
            self.fail("the runner's own-group child outlived the harness kill")


class ModelLogTests(unittest.TestCase):
    def test_parse_the_recorded_first_receipt(self):
        parsed = h.parse_ap_model_log(MODEL_LOG_TEXT)
        self.assertEqual(parsed["hello_sent"], 4096)
        self.assertEqual(parsed["handshake_open"], 4096)
        self.assertEqual(len(parsed["publishes"]), 2)
        self.assertEqual(parsed["publishes"][0],
                         {"seq": 1, "parts": [[0x3F82020, 32], [0x3F82004, 4],
                                              [0x3F83CE8, 4]]})
        self.assertEqual(parsed["publishes"][1]["parts"][0], [0x3F82040, 32])
        self.assertEqual(parsed["applied"][0]["parts"],
                         [[0x403F80020, 32], [0x403F80004, 4], [0x403F81CE8, 4]])
        self.assertTrue(parsed["applied"][0]["first_bytes"].startswith("c0 f8 1f 08"))
        self.assertEqual(parsed["bells"],
                         [{"ch": 0, "kind": 1, "level": 1}])
        self.assertEqual(parsed["errors"], [])
        self.assertFalse(parsed["chardev_closed"])

    def test_parse_the_fail_closed_probe(self):
        parsed = h.parse_ap_model_log(MODEL_LOG_BAD_TEXT)
        self.assertEqual(len(parsed["errors"]), 1)
        self.assertIn("outside the AP-page allow-list", parsed["errors"][0])
        self.assertTrue(parsed["chardev_closed"])
        self.assertEqual(parsed["publishes"], [])



class GeometryTests(unittest.TestCase):
    def test_golden_publish_is_the_high_window_slot_zero(self):
        geo = h.validate_publish_geometry([(0x3F82020, 32), (0x3F82004, 4),
                                           (0x3F83CE8, 4)])
        self.assertTrue(geo["ok"], geo["failures"])
        self.assertEqual(geo["window"], {"side": "CP", "ch": 0, "mode": 0,
                                        "window": "HIGH", "page": "0x3f80000"})
        self.assertEqual(geo["slot_index"], 0)

    def test_every_recorded_slot_offset_is_accepted(self):
        # run-cp-link-5 publish #8 sits at slot 7 (offset 0x400: the measured
        # non-linear slot arithmetic of 9242-a6700-link-protocol.md 5.2).
        geo = h.validate_publish_geometry([(0x3F82400, 32), (0x3F82004, 4),
                                           (0x3F83CE8, 4)])
        self.assertTrue(geo["ok"], geo["failures"])
        self.assertEqual(geo["slot_index"], 7)

    def test_wrong_shape_window_or_offset_is_refused(self):
        cases = {
            "lengths": [(0x3F82020, 32), (0x3F82004, 5), (0x3F83CE8, 4)],
            "not-a-slot": [(0x3F82010, 32), (0x3F82004, 4), (0x3F83CE8, 4)],
            "not-the-tail": [(0x3F82020, 32), (0x3F82008, 4), (0x3F83CE8, 4)],
            "not-the-flag": [(0x3F82020, 32), (0x3F82004, 4), (0x3F83CE0, 4)],
            "scratch-window": [(0x3F80020, 32), (0x3F80004, 4), (0x3F81CE8, 4)],
            "two-windows": [(0x3F82020, 32), (0x3F82004, 4), (0x3F81CE8, 4)],
            "outside-pages": [(0x50000020, 32), (0x50000004, 4), (0x5001CE8, 4)],
            "part-count": [(0x3F82020, 32), (0x3F82004, 4)],
        }
        for name, parts in cases.items():
            with self.subTest(case=name):
                geo = h.validate_publish_geometry(parts)
                self.assertFalse(geo["ok"])
                self.assertTrue(geo["failures"])

    def test_expected_ack_shape_matches_the_applied_receipt(self):
        expected = h.expected_ack_parts([(0x3F82020, 32), (0x3F82004, 4),
                                          (0x3F83CE8, 4)])
        self.assertEqual(expected, [[0x403F80020, 32], [0x403F80004, 4],
                                    [0x403F81CE8, 4]])


def _ap_server(case, path, script):
    """Run an in-process AP endpoint over a fresh UNIX server socket.

    ``script(ap, conn, out)`` drives the AP side after the accepted connection
    is wrapped in a link.Peer; its results land in ``out``.  The server socket
    is bound and listening before the returned event is set, so the session's
    bounded connect succeeds immediately.
    """
    ready = threading.Event()
    out: dict = {}

    def worker():
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(1)
        ready.set()
        try:
            conn, _ = srv.accept()
            ap = link.Peer(conn, link.Role.AP)
            script(ap, conn, out)
            ap.close()
        except OSError as exc:            # the test ended first / socket closed
            out.setdefault("error", str(exc))
        finally:
            srv.close()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    case.addCleanup(thread.join, timeout=10)
    ready.wait(timeout=10)
    return out


@unittest.skipUnless(UNIX_SOCKETS, "requires UNIX-domain sockets")
class SessionTests(unittest.TestCase):
    """The protocol peer against an in-process AP endpoint: no QEMU needed."""

    def _run_session(self, script, deadline_s=10.0):
        path = _tmp_dir(self) / "ap.sock"
        out = _ap_server(self, path, script)
        sock = h.connect_bounded(path, time.monotonic() + 5)
        session = h.ProtocolPeerSession(sock, time.monotonic() + deadline_s,
                                        lambda message: None)
        summary = session.run()
        sock.close()
        return summary, out

    def test_handshake_first_publish_ack_and_bell(self):
        def script(ap, conn, out):
            ap.send_hello()
            ap.recv_hello()
            ap.write(body.space, body.parts)
            out["ack"] = ap.recv()
            out["bell"] = ap.recv()

        body = _golden_body()
        summary, out = self._run_session(script)
        self.assertIsNone(summary["error"])
        self.assertEqual(summary["remote_hello"], {"role": "AP", "max_payload": 4096})
        self.assertEqual(summary["frames_rx"], 2)        # HELLO + WRITE
        self.assertEqual(summary["frames_tx"], 3)        # HELLO + ack WRITE + BELL
        self.assertTrue(summary["acked_first_publish"])
        self.assertTrue(summary["bell_sent"])
        self.assertEqual(summary["first_write"]["matches_golden"], True)
        self.assertEqual(summary["first_write"]["descriptor"]["status"], 1)
        # The ack is the E9215 shape into the AP LOW window of the same page.
        ack = out["ack"]
        self.assertIsInstance(ack, link.Write)
        self.assertIs(ack.space, link.Space.AP)
        self.assertEqual([(p.pa, p.length) for p in ack.parts],
                         [(0x403F80020, 32), (0x403F80004, 4), (0x403F81CE8, 4)])
        self.assertEqual(ack.parts[0].data[:0x14], body.parts[0].data[:0x14])
        self.assertEqual(ack.parts[0].data[0x14:0x18], b"\x00\x00\x00\x00")
        self.assertEqual(ack.parts[1].data, pack_u32(1))
        self.assertEqual(out["bell"], link.Doorbell(0, link.DoorbellKind.EDGE, 1))
        self.assertIn("frame boundary", summary["closed_by"])

    def test_only_the_first_publish_is_acked(self):
        def script(ap, conn, out):
            ap.send_hello()
            ap.recv_hello()
            ap.write(body.space, body.parts)
            second = link.Write(link.Space.CP_RING, (
                link.WritePart(0x3F82040, b"\x11" * 32),
                link.WritePart(0x3F82004, pack_u32(2)),
                link.WritePart(0x3F83CE8, pack_u32(1))))
            ap.write(second.space, second.parts)
            out["ack"] = ap.recv()
            out["bell"] = ap.recv()

        body = _golden_body()
        summary, out = self._run_session(script)
        self.assertIsNone(summary["error"])
        self.assertEqual(summary["writes_received"], 2)
        self.assertTrue(summary["acked_first_publish"])
        self.assertEqual(summary["frames_tx"], 3)        # HELLO + one ack + one bell

    def test_sequence_gap_fails_closed(self):
        def script(ap, conn, out):
            ap.send_hello()
            ap.recv_hello()
            # A skipped sequence (1 -> 3): the Peer must refuse it terminally.
            conn.sendall(link.encode_frame(body, 3))

        body = _golden_body()
        summary, _ = self._run_session(script)
        self.assertIsNotNone(summary["error"])
        self.assertIn("SequenceError", summary["error"])
        self.assertFalse(summary["acked_first_publish"])

    def test_same_role_hello_fails_closed(self):
        def script(ap, conn, out):
            conn.sendall(link.encode_frame(link.Hello(link.Role.CP, 4096), 0))

        summary, _ = self._run_session(script)
        self.assertIsNotNone(summary["error"])
        self.assertIn("HandshakeError", summary["error"])
        self.assertIn("same role", summary["error"])

    def test_bad_geometry_fails_closed(self):
        def script(ap, conn, out):
            ap.send_hello()
            ap.recv_hello()
            bad = link.Write(link.Space.CP_RING, (
                link.WritePart(0x3F82010, b"\x00" * 32),      # not a slot offset
                link.WritePart(0x3F82004, pack_u32(1)),
                link.WritePart(0x3F83CE8, pack_u32(1))))
            ap.write(bad.space, bad.parts)

        summary, _ = self._run_session(script)
        self.assertIsNotNone(summary["error"])
        self.assertIn("geometry refused", summary["error"])
        self.assertFalse(summary["acked_first_publish"])


class PeerReceiptTests(unittest.TestCase):
    GOOD = {
        "socket": "/x/ap.sock", "read_buffer_sha256": "0" * 64, "started": 1.0,
        "acked_first_publish": True, "bad_writes": 0, "error_received": None,
        "finished": 2.0, "frames": 30, "hellos": 1, "reads_served": 0,
        "status": 1,
    }

    def test_acceptable_peer_log_tails(self):
        self.assertTrue(h.acceptable_peer_tail("refused/closed: peer disconnected"))
        self.assertTrue(h.acceptable_peer_tail("timeout: no more frames"))
        self.assertFalse(h.acceptable_peer_tail("refused/closed: NACK seq 3 reason 7"))
        self.assertFalse(h.acceptable_peer_tail(None))
        # The stamp is stripped before classification.
        self.assertTrue(h.acceptable_peer_tail("[1795998194.563] refused/closed: peer disconnected"))

    def test_collect_fake_peer_reads_the_receipt_and_classifies_the_tail(self):
        d = _tmp_dir(self)
        (d / "peer.json").write_text(json.dumps(self.GOOD))
        (d / "peer.log").write_text(
            "[1.0] AP HELLO: role 1, max payload 4096\n"
            "[2.0] refused/closed: peer disconnected\n")
        # build_plan refuses an existing directory; collect_fake_peer only
        # reads plan.harness_dir, so relocate a fresh dry-run plan onto d.
        plan = dataclasses.replace(
            h.build_plan(harness_dir=d / "plan", dry_run=True), harness_dir=d)
        collected = h.collect_fake_peer(plan)
        self.assertEqual(collected["receipt"]["hellos"], 1)
        self.assertEqual(collected["log_tail"], "refused/closed: peer disconnected")
        self.assertTrue(collected["log_tail_ok"])

    def test_missing_peer_receipt_is_reported_not_crashed(self):
        d = _tmp_dir(self)
        plan = dataclasses.replace(
            h.build_plan(harness_dir=d / "plan", dry_run=True), harness_dir=d)
        collected = h.collect_fake_peer(plan)
        self.assertIn("receipt_error", collected)
        self.assertFalse(collected["log_tail_ok"])


class ValidationTests(unittest.TestCase):
    def _receipt(self):
        peer = {"mode": "fake",
                "receipt": dict(PeerReceiptTests.GOOD),
                "log_tail": "refused/closed: peer disconnected",
                "log_tail_ok": True}
        ap = {"summary": {"exit_status": "timeout after 35.0 s (killed)"},
              "model_log": h.parse_ap_model_log(MODEL_LOG_TEXT),
              "uart_transfer_fail": 0}
        return {"validation": [], "failures": [], "ap": ap, "peer": peer}

    def _plan(self, peer_mode="fake"):
        return h.build_plan(harness_dir=_tmp_dir(self) / "r", peer_mode=peer_mode,
                            dry_run=True)

    def test_recorded_run_passes_every_check(self):
        receipt = self._receipt()
        h.validate_run(receipt, self._plan())
        self.assertEqual(receipt["failures"], [])
        self.assertTrue(all(check["ok"] for check in receipt["validation"]))
        self.assertEqual([check["check"] for check in receipt["validation"]], [
            "runner-summary", "handshake", "hello", "sequence", "first-publish",
            "ack-applied", "bell-raised", "no-link-error", "no-dma-fail",
            "peer-receipt"])

    def test_each_broken_evidence_fails_its_own_check(self):
        def mutate(name, fn):
            receipt = self._receipt()
            fn(receipt)
            h.validate_run(receipt, self._plan())
            failed = {c["check"] for c in receipt["validation"] if not c["ok"]}
            self.assertIn(name, failed, f"{name} did not fail: {failed}")

        mutate("handshake", lambda r: r["ap"]["model_log"].__setitem__("handshake_open", None))
        mutate("hello", lambda r: r["peer"]["receipt"].__setitem__("hellos", 0))
        mutate("sequence", lambda r: r["peer"].__setitem__("log_tail_ok", False))
        mutate("first-publish", lambda r: r["ap"]["model_log"]["publishes"][0]["parts"]
               .__setitem__(0, [0x3F82010, 32]))
        mutate("ack-applied", lambda r: r["ap"]["model_log"]["applied"].clear())
        mutate("bell-raised", lambda r: r["ap"]["model_log"]["bells"].clear())
        mutate("no-link-error", lambda r: r["ap"]["model_log"]["errors"]
               .append("WRITE is outside the AP-page allow-list (error 1)"))
        mutate("no-dma-fail", lambda r: r["ap"].__setitem__("uart_transfer_fail", 2))
        mutate("peer-receipt", lambda r: r["peer"]["receipt"].__setitem__("bad_writes", 1))
        mutate("runner-summary", lambda r: r["ap"].pop("summary"))

    def test_protocol_mode_checks_the_session_summary(self):
        receipt = {
            "validation": [], "failures": [],
            "ap": self._receipt()["ap"],
            "peer": {"mode": "protocol", "remote_hello": {"role": "AP", "max_payload": 4096},
                     "error": None, "frames_rx": 3,
                     "first_write": {"geometry": {"ok": True}},
                     "acked_first_publish": True, "bell_sent": True},
        }
        h.validate_run(receipt, self._plan(peer_mode="protocol"))
        self.assertEqual(receipt["failures"], [])
        names = [c["check"] for c in receipt["validation"]]
        self.assertIn("peer-frames", names)
        self.assertIn("peer-acks", names)
        receipt["peer"]["error"] = "SequenceError: expected 1, got 3"
        receipt["validation"], receipt["failures"] = [], []
        h.validate_run(receipt, self._plan(peer_mode="protocol"))
        self.assertIn("sequence", {c["check"] for c in receipt["validation"] if not c["ok"]})


class HarnessVerdictTests(unittest.TestCase):
    """P3: the harness verdict block and exit codes (pure function over a receipt)."""

    def plan(self):
        return h.build_plan(Path(tempfile.mkdtemp(prefix="hv")) / "h", side="both", dry_run=True,
                            timebase="lockstep", runctl=True)

    class Clock:
        epochs, terminal = 7, None

    def test_machine_verdict_wins_and_maps_to_the_exit_code(self):
        clock = self.Clock()
        clock.terminal = {"machine": "cp", "epoch": 7, "mid_quantum": True, "all": {"cp": {
            "verdict": "fault", "end_guest_ns": 7500, "end_icount": 3, "event": {"name": "cp_fault"}}},
            "verdict": {"verdict": "fault", "event": {"name": "cp_fault"}}}
        v = h.harness_verdict(self.plan(), {"bridge": {}}, clock, h.CrossEvents(["link-first-ap-publish"]))
        self.assertEqual((v["name"], v["exit_code"], v["source"], v["epochs"]), ("fault", 20, "cp", 7))
        self.assertEqual(v["event"]["name"], "cp_fault")

    def test_cross_event_refusal_guard_and_error(self):
        cross = h.CrossEvents(["link-first-cp-read-req"])
        cross.observe({"writes": {}, "reads": {"ap->cp": 1}}, 4, 4000)
        v = h.harness_verdict(self.plan(), {"bridge": {}}, self.Clock(), cross)
        self.assertEqual((v["name"], v["exit_code"], v["source"], v["event"]["epoch"]),
                         ("reached", 0, "bridge", 4))
        v = h.harness_verdict(self.plan(), {"bridge": {"refusals": [{"reason": "no route"}]}}, self.Clock())
        self.assertEqual((v["name"], v["exit_code"]), ("refused", 30))
        v = h.harness_verdict(self.plan(), {"bridge": {"guard": "relay deadline"}}, self.Clock())
        self.assertEqual((v["name"], v["exit_code"]), ("guard", 40))
        v = h.harness_verdict(self.plan(), {"bridge": {"error": "link broke"}, "failures": []}, self.Clock())
        self.assertEqual((v["name"], v["exit_code"]), ("error", 2))

    def test_runner_summary_verdict_is_used_when_nothing_was_read_over_qmp(self):
        receipt = {"bridge": {}, "ap": {"summary": {"run_verdict": {
            "name": "budget", "source": "controller", "event": None}}},
            "cp": {"summary": {"run_verdict": {"name": "peer-stop", "source": "legacy"}}}}
        v = h.harness_verdict(self.plan(), receipt, self.Clock())
        self.assertEqual((v["name"], v["source"], v["exit_code"]), ("budget", "ap", 11))


class GoldenFrameTests(unittest.TestCase):
    def test_the_pinned_first_write_decodes_and_reencodes(self):
        frame = link.decode_frame(h.GOLDEN_WRITE[:16], h.GOLDEN_WRITE[16:])
        self.assertIs(frame.ftype, link.FrameType.WRITE)
        self.assertEqual(frame.sequence, 1)
        self.assertIs(frame.body.space, link.Space.CP_RING)
        self.assertEqual([(p.pa, p.length) for p in frame.body.parts],
                         [(0x3F82020, 32), (0x3F82004, 4), (0x3F83CE8, 4)])
        self.assertEqual(link.encode_frame(frame.body, frame.sequence, frame.flags),
                         h.GOLDEN_WRITE)


if __name__ == "__main__":
    unittest.main()
