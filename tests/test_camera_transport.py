"""Offline unit tests for tools.camera_transport (Phase 1, flasher robustness plan)."""
from __future__ import annotations

import contextlib
import hashlib
import unittest

from tools.camera_debugger import OP_EXEC, OP_INFO, OP_PS, ProtocolError
from tools.camera_transport import (
    ResilientDebugger,
    _is_readonly_exec,
    SimulatedTransportCamera,
    TransportError,
    UptimeTracker,
    capture_failure_context,
    find_im_pid,
    probe_transport,
    push_atomic,
    read_memory,
    read_text,
    read_uptime,
    remote_sha256,
    remote_sha256_with_method,
    tail,
    timed_step,
)


class CameraTransportTests(unittest.TestCase):
    def test_remote_sha256_prefers_busybox_then_bare_then_read_all(self):
        payload = b"hello bionz-x" * 100
        expected = hashlib.sha256(payload).hexdigest()

        # 1. busybox sha256sum available (a6400 / a6400A / a7m3 / a7c)
        cam1 = SimulatedTransportCamera(has_busybox_sha256=True, has_bare_sha256=False)
        cam1.files["/tmp_bt/a.bin"] = payload
        digest, method = remote_sha256_with_method(cam1, "/tmp_bt/a.bin", size=len(payload))
        self.assertEqual(digest, expected)
        self.assertEqual(method, "busybox_sha256sum")
        self.assertEqual(cam1.read_all_calls, [])

        # 2. only bare sha256sum available
        cam2 = SimulatedTransportCamera(has_busybox_sha256=False, has_bare_sha256=True)
        cam2.files["/tmp_bt/a.bin"] = payload
        digest, method = remote_sha256_with_method(cam2, "/tmp_bt/a.bin", size=len(payload))
        self.assertEqual(digest, expected)
        self.assertEqual(method, "sha256sum")
        self.assertEqual(cam2.read_all_calls, [])

        # 3. neither applet available -> bounded read_all fallback
        cam3 = SimulatedTransportCamera(has_busybox_sha256=False, has_bare_sha256=False)
        cam3.files["/tmp_bt/a.bin"] = payload
        digest, method = remote_sha256_with_method(cam3, "/tmp_bt/a.bin", size=len(payload))
        self.assertEqual(digest, expected)
        self.assertEqual(method, "read_all")
        self.assertEqual(cam3.read_all_calls, ["/tmp_bt/a.bin"])

        # 4. missing file -> None
        self.assertIsNone(remote_sha256(cam3, "/tmp_bt/missing.bin", size=64))

    def test_push_atomic_verifies_with_busybox_without_readback(self):
        cam = SimulatedTransportCamera(has_busybox_sha256=True)
        payload = bytes(range(256)) * 8  # 2048 B -> 3 chunks
        res = push_atomic(cam, "/tmp_bt/mods/Test.mod", payload)
        self.assertEqual(res["bytes"], len(payload))
        self.assertEqual(res["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(res["verified_by"], "busybox_sha256sum")
        self.assertEqual(res["attempts"], 1)
        self.assertEqual(cam.files["/tmp_bt/mods/Test.mod"], payload)
        self.assertNotIn("/tmp_bt/mods/.Test.mod.part", cam.files)
        self.assertEqual([p for p in cam.read_all_calls if p != "/proc/uptime"], [])

    def test_push_atomic_falls_back_to_read_all_when_sha256sum_missing(self):
        cam = SimulatedTransportCamera(has_busybox_sha256=False, has_bare_sha256=False)
        payload = b"SMOD" + b"\x00\x01\x02\x03" * 200
        res = push_atomic(cam, "/tmp_bt/mods/NoSha.mod", payload)
        self.assertEqual(res["verified_by"], "read_all")
        self.assertEqual(cam.files["/tmp_bt/mods/NoSha.mod"], payload)
        self.assertNotIn("/tmp_bt/mods/.NoSha.mod.part", cam.files)

    def test_push_atomic_restarts_whole_file_on_lost_reply_without_duplicating_chunks(self):
        cam = SimulatedTransportCamera(has_busybox_sha256=True)
        payload = bytes((i * 37) & 0xFF for i in range(1800))  # 3 chunks
        # Fail on chunk 1 -> must rm .part and restart from chunk 0 (no duplicate append!)
        cam.fail_next_exec_count = 1
        res = push_atomic(cam, "/tmp_bt/mods/Retry.mod", payload, max_attempts=2)
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(cam.files["/tmp_bt/mods/Retry.mod"], payload)
        self.assertNotIn("/tmp_bt/mods/.Retry.mod.part", cam.files)
        self.assertTrue(any("rm -f /tmp_bt/mods/.Retry.mod.part" in c for c in cam.commands))

    def test_push_atomic_cleans_part_on_hash_mismatch(self):
        cam = SimulatedTransportCamera(has_busybox_sha256=True)
        cam.corrupt_next_sha = True
        with self.assertRaises(ProtocolError):
            push_atomic(cam, "/tmp_bt/mods/Bad.mod", b"abcd", max_attempts=1)
        self.assertNotIn("/tmp_bt/mods/.Bad.mod.part", cam.files)
        self.assertNotIn("/tmp_bt/mods/Bad.mod", cam.files)

    def test_push_atomic_detects_camera_restart_and_cleans_part(self):
        cam = SimulatedTransportCamera(has_busybox_sha256=True)
        cam.restart_on_next_write = True
        with self.assertRaisesRegex(TransportError, "restarted"):
            push_atomic(cam, "/tmp_bt/mods/Reboot.mod", b"payload", max_attempts=2, check_uptime=True)
        self.assertNotIn("/tmp_bt/mods/.Reboot.mod.part", cam.files)
        self.assertNotIn("/tmp_bt/mods/Reboot.mod", cam.files)

    def test_resilient_debugger_retries_readonly_only_not_writes(self):
        cam = SimulatedTransportCamera()
        drops = {"read": 1, "write": 1}

        class FlakyProxy:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def request(self, op, payload=b"", arg0=0, arg1=0):
                cmd = payload.decode("utf-8", "replace")
                if op == OP_EXEC and cmd.startswith("cat ") and drops["read"] > 0:
                    drops["read"] -= 1
                    raise OSError("transient read drop")
                if op == OP_EXEC and cmd.startswith("mv ") and drops["write"] > 0:
                    drops["write"] -= 1
                    raise OSError("transient write drop")
                return cam.request(op, payload, arg0, arg1)

            def read_all(self, path, limit=2 * 1024 * 1024):
                return cam.read_all(path, limit)

            def memory(self, pid, addr, size):
                return cam.memory(pid, addr, size)

            def push(self, path, data):
                return cam.push(path, data)

            def ping(self):
                return cam.ping()

        rd = ResilientDebugger(lambda: FlakyProxy())
        # Read-only OP_EXEC retries and succeeds
        res = rd.request(OP_EXEC, b"cat /proc/uptime")
        self.assertEqual(res["status"], 0)
        self.assertEqual(rd.retries, 1)
        # Mutating OP_EXEC must NOT retry
        with self.assertRaises(OSError):
            rd.request(OP_EXEC, b"mv -f /tmp_bt/a /tmp_bt/b")
        self.assertEqual(rd.retries, 1)
        rd.close()

    def test_probe_transport_find_pid_timings_uptime_and_failure_context(self):
        cam = SimulatedTransportCamera(im_pid=162, transport="tcp", ops="info,read,exec")
        with self.assertRaisesRegex(TransportError, "OP_MEM"):
            probe_transport(cam, require_mem=True)
        info = probe_transport(cam, require_mem=False)
        self.assertEqual(info["transport"], "tcp")
        self.assertEqual(find_im_pid(cam), 162)

        timings: dict[str, float] = {}
        with timed_step(timings, "step_a"):
            _ = read_uptime(cam)
        self.assertIn("step_a", timings)
        self.assertGreaterEqual(timings["step_a"], 0.0)

        tracker = UptimeTracker()
        u1, r1 = tracker.sample(cam)
        self.assertFalse(r1)
        cam.uptime = 1.0
        u2, r2 = tracker.sample(cam)
        self.assertTrue(r2)
        self.assertLess(u2, u1)

        cam.files["/tmp_bt/mods/mod_loader.log"] = b"line1\nline2\n"
        cam.files["/tmp_bt/mlv2/reload.result"] = b"reload_refused 00000001\n"
        ctx = capture_failure_context(cam)
        self.assertEqual(ctx["klog_tail"], ["sim dmesg line"])
        self.assertFalse(any("/proc/klog" in c for c in cam.commands))
        self.assertEqual(ctx["loader_log_tail"], ["line1", "line2"])
        self.assertEqual(ctx["reload_result"], "reload_refused 00000001")
        self.assertEqual(tail("a\nb\nc\n", 2), ["b", "c"])
        self.assertIsNone(read_text(cam, "/tmp_bt/nope"))
        cam.mem[0x1000] = 0xAA
        cam.mem[0x1001] = 0xBB
        self.assertEqual(read_memory(cam, 162, 0x1000, 2), b"\xaa\xbb")

    def test_is_readonly_exec_rejects_shell_metacharacters(self):
        self.assertTrue(_is_readonly_exec("cat /proc/uptime"))
        self.assertTrue(_is_readonly_exec("busybox sha256sum /tmp_bt/a.bin 2>/dev/null"))
        self.assertTrue(_is_readonly_exec("ls -1 /tmp_bt/mods 2>/dev/null"))
        for bad in (
            "cat /proc/uptime; rm -f /tmp_bt/a",
            "cat /proc/uptime > /tmp_bt/out",
            "cat /proc/uptime | tee /tmp_bt/out",
            "cat /proc/uptime && rm -f /tmp_bt/a",
            "cat /proc/uptime < /tmp_bt/in",
            "cat `echo /proc/uptime`",
            "cat $(echo /proc/uptime)",
            "cat /proc/uptime\nrm -f /tmp_bt/a",
            "cat /proc/uptime\rrm -f /tmp_bt/a",
            "mv -f /tmp_bt/a /tmp_bt/b",
        ):
            self.assertFalse(_is_readonly_exec(bad), f"should reject {bad!r}")

        # ResilientDebugger must NOT retry allowlisted prefix with shell chaining
        class FailingExec:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def request(self, op, payload=b"", arg0=0, arg1=0):
                raise OSError("drop")

        rd = ResilientDebugger(lambda: FailingExec())
        with self.assertRaises(OSError):
            rd.request(OP_EXEC, b"cat /proc/uptime; touch /tmp_bt/x")
        self.assertEqual(rd.retries, 0)
        rd.close()

    def test_read_memory_raises_on_empty_chunk_without_looping(self):
        class EmptyMemDbg:
            def memory(self, pid, addr, size):
                return b""

        with self.assertRaisesRegex(TransportError, "0 bytes"):
            read_memory(EmptyMemDbg(), 162, 0x1000, 16)

    def test_capture_failure_context_prefers_dmesg_op_and_never_touches_proc_klog(self):
        cam = SimulatedTransportCamera()
        cam.dmesg = lambda: (b"[ 1.0] dmesg line A\n[ 2.0] dmesg line B\n", 40, False)
        ctx = capture_failure_context(cam)
        self.assertEqual(ctx["klog_tail"], ["[ 1.0] dmesg line A", "[ 2.0] dmesg line B"])
        self.assertEqual(cam.commands, [])
        self.assertFalse(any("/proc/klog" in c for c in cam.commands))


if __name__ == "__main__":
    unittest.main()
