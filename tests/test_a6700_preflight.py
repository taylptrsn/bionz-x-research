import unittest

from tools.research import a6700_preflight as p

PS = """\
  101 01:02:03 /Users/x/qemu-10.0.0/build/qemu-system-aarch64 -M sony-a6700,gpe-execute=on -smp 4 -m 4G -display none -monitor unix:/r/run-a/hmp.sock,server,nowait -drive if=sd,format=qcow2,file=/r/run-a/emmc.qcow2 -icount shift=1,sleep=off
  202    05:02 /opt/qemu-system-aarch64 -M sony-a6700 -smp 4 -chardev socket,id=ser0,path=/r/run-b/serial.sock,server=on,wait=off -drive if=sd,format=qcow2,file=/r/run-b/emmc.qcow2 -s -S
  303    00:09 /opt/qemu-system-aarch64 -M sony-a6700 -gdb tcp:127.0.0.1:1236 -drive if=sd,format=qcow2,file=/r/run-c/emmc.qcow2
  404    00:01 grep qemu-system-aarch64
  505    00:01 /usr/bin/python3 -m tools.research.a6700_run /r/run-d
"""

class FreeGdbPortTests(unittest.TestCase):
    def test_picks_first_free(self):
        busy = {1234, 1235}
        self.assertEqual(p.free_gdb_port(is_free=lambda port: port not in busy), 1236)

    def test_honours_custom_range(self):
        self.assertEqual(p.free_gdb_port(range(2000, 2003), is_free=lambda port: port == 2002), 2002)

    def test_raises_when_all_busy(self):
        with self.assertRaises(RuntimeError):
            p.free_gdb_port(is_free=lambda port: False)

    def test_gdb_args_bind_loopback(self):
        self.assertEqual(p.gdb_args(1237), ["-gdb", "tcp:127.0.0.1:1237"])


class ParseQemuPsTests(unittest.TestCase):
    def setUp(self):
        self.procs = {q["pid"]: q for q in p.parse_qemu_ps(PS)}

    def test_only_qemu_binaries(self):
        self.assertEqual(sorted(self.procs), [101, 202, 303])

    def test_rundir_and_sockets(self):
        a = self.procs[101]
        self.assertEqual(a["etime"], "01:02:03")
        self.assertEqual(a["rundir"], "/r/run-a")
        self.assertEqual(a["sockets"], ["/r/run-a/hmp.sock"])
        self.assertIsNone(a["gdb_port"])
        self.assertEqual(self.procs[202]["sockets"], ["/r/run-b/serial.sock"])

    def test_gdb_ports(self):
        self.assertEqual(self.procs[202]["gdb_port"], 1234)
        self.assertTrue(self.procs[202]["waits_for_gdb"])
        self.assertEqual(self.procs[303]["gdb_port"], 1236)
        self.assertFalse(self.procs[303]["waits_for_gdb"])

    def test_no_drive(self):
        q = p.parse_qemu_ps("9 00:01 /bin/qemu-system-aarch64 -M virt\n")
        self.assertIsNone(q[0]["drive"])
        self.assertIsNone(q[0]["rundir"])


class GhidraAndBinaryAgeTests(unittest.TestCase):
    def test_wrong_project_on_a_registry_port_warns(self):
        def info(port):
            return {"project": "a6700-headless", "pid": 1} if port == 8089 else (
                {"project": "a6700-headless", "pid": 2} if port == 8090 else None)
        check = p.check_ghidra(info)[0]
        self.assertEqual(check.status, "WARN")
        self.assertIn("expected 'a6700-appfw-full'", check.detail)

    def test_all_shared_servers_up_passes_with_on_demand_loader_down(self):
        names = {s.port: s.name for s in p.A6700_SERVERS}
        check = p.check_ghidra(lambda port: None if port == 8092 else
                               {"project": names[port], "pid": port})[0]
        self.assertEqual(check.status, "PASS")

    def test_source_newer_than_binary_is_stale(self):
        import os, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            binary, src = Path(d) / "qemu", Path(d) / "sony-a6700.c"
            binary.write_bytes(b"")
            src.write_text("")
            os.utime(binary, (1000, 1000))
            os.utime(src, (2000, 2000))
            self.assertEqual(p.stale_sources(binary, [src]), [src])
            os.utime(binary, (3000, 3000))
            self.assertEqual(p.stale_sources(binary, [src]), [])


class EmulatorSourcesTests(unittest.TestCase):
    def _tree(self, parent, name, text):
        import pathlib
        arm = pathlib.Path(parent) / name / "qemu-a6700" / "hw" / "arm"
        arm.mkdir(parents=True)
        for source in p.MACHINE_NAMES:
            (arm / source).write_text(text)
        return arm.parents[2], arm.parents[1]

    def test_in_tree_copy_warns_and_split_clone_passes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            split_root, _ = self._tree(d, "split", "new")
            in_tree_root, in_tree = self._tree(d, "research", "new")
            self.assertEqual(p.check_emulator_sources((in_tree_root, "in-tree"), in_tree).status, "WARN")
            self.assertEqual(p.check_emulator_sources((split_root, "sibling"), in_tree).status, "PASS")

    def test_diverged_in_tree_copy_is_reported(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            split_root, _ = self._tree(d, "split", "new")
            _, in_tree = self._tree(d, "research", "old")
            check = p.check_emulator_sources((split_root, "sibling"), in_tree)
            self.assertEqual(check.status, "WARN")
            self.assertIn("sony-a6700.c", check.detail)

    def test_missing_sources_fail(self):
        import pathlib, tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(p.check_emulator_sources((pathlib.Path(d), "env")).status, "FAIL")


class TableTests(unittest.TestCase):
    def test_format_and_overall(self):
        checks = [p.Check("qemu binary", "PASS", "/q (1 bytes)"),
                  p.Check("running QEMU (1)", "WARN", "pid 1\n  socket /s (absent)")]
        lines = p.format_table(checks).splitlines()
        self.assertTrue(lines[0].startswith("check"))
        self.assertIn("PASS", lines[2])
        self.assertTrue(lines[4].strip().startswith("socket /s"))
        self.assertEqual(lines[4][lines[3].index("pid"):], "  socket /s (absent)")
        self.assertEqual(p.overall(checks), "WARN")
        self.assertEqual(p.overall(checks + [p.Check("x", "FAIL", "")]), "FAIL")
        self.assertEqual(p.overall([]), "PASS")

    def test_human(self):
        self.assertEqual(p.human(3 * p.GIB), "3.0 GiB")
        self.assertEqual(p.human(5 * 1024 ** 2), "5 MiB")

    def test_rel(self):
        from pathlib import Path
        self.assertEqual(p.rel("/r/a/b.md", Path("/r")), "a/b.md")
        self.assertEqual(p.rel("/elsewhere/x", Path("/r")), "/elsewhere/x")


if __name__ == "__main__":
    unittest.main()
