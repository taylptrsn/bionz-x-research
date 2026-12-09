"""Offline unit tests for tools.camera_telemetry and camera_debugger CLI wiring."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

from unittest import mock
from tools import camera_debugger
from tools.camera_debugger import DebuggerError, OP_EXEC, OP_INFO, OP_THREADS, ProtocolError
from tools.camera_telemetry import (
    OSD_HEIGHT,
    OSD_WIDTH,
    build_preflight_report,
    capture_osd_png,
    collect_shell_inventory,
    collect_snapshot,
    decode_rgba4444_to_rgba8888,
    parse_cmdline,
    parse_im_maps,
    parse_interrupts,
    parse_meminfo,
    parse_modules,
    parse_mounts,
    parse_proc_status,
    watch_camera,
)
from tools.camera_transport import SimulatedTransportCamera


E0811_MEMINFO = (
    "MemTotal:         112512 kB\n"
    "MemFree:            1224 kB\n"
    "Buffers:               0 kB\n"
    "Cached:            45560 kB\n"
    "SwapCached:            0 kB\n"
)

SAMPLE_MAPS = (
    "00008000-00100000 r-xp 00000000 1f:03 123 /usr/bin/im.elf\n"
    "41000000-41800000 r-xp 00000000 1f:03 456 /usr/lib/viewUnified2.so\n"
    "42000000-42200000 r-xp 00000000 1f:03 457 /usr/lib/libtestcmd.so\n"
    "43000000-43100000 r-xp 00000000 1f:03 458 /usr/lib/libObj.so\n"
    "44000000-44100000 r-xp 00000000 1f:03 459 /usr/lib/libmpr.so\n"
    "50000000-50096000 rw-s 23a80000 00:05 999 /dev/stream\n"
    "50100000-50196000 rw-s 23b16000 00:05 999 /dev/stream\n"
)


class SimulatedTelemetryCamera(SimulatedTransportCamera):
    """Extends SimulatedTransportCamera with v2 telemetry, /proc, and OP_MEM fixtures."""

    def __init__(self, *, v2_supported: bool = True, warmboot_markers: int = 1, tracer_pid: int = 0) -> None:
        super().__init__(has_busybox_sha256=True, has_bare_sha256=False)
        self.v2_supported = v2_supported
        self.warmboot_markers = warmboot_markers
        self.ring_capture_calls = 0
        self.mem: dict[tuple[int, int], bytes] = {}
        self.dmesg_lines = [
            "[    0.000000] Booting Linux on physical CPU 0",
            "[   12.345678] usb_extcmd: ready",
        ]
        self.files.update(
            {
                "/proc/version": b"Linux version 3.0.27 (sony@build) #1 SMP PREEMPT\n",
                "/proc/cmdline": b"mem=128M memrsv=16M klog.addr=0x87000000 klog.size=0x40000 console=ttyS0\n",
                "/proc/meminfo": E0811_MEMINFO.encode(),
                "/proc/loadavg": b"0.42 0.30 0.25 1/120 456\n",
                "/proc/mounts": (
                    "rootfs / rootfs rw 0 0\n"
                    "tmpfs /tmp_bt tmpfs rw,relatime,size=16384k 0 0\n"
                ).encode(),
                "/proc/modules": (
                    "usb_extcmd 16384 0 - Live 0xbf000000\n"
                    "dmpgles2 65536 1 - Live 0xbf010000\n"
                ).encode(),
                "/proc/interrupts": (
                    "           CPU0\n"
                    " 42:       1234       GIC  dmpgles2\n"
                    " 55:        567       GIC  dwc3\n"
                    " 77:         89       GIC  mmc0\n"
                    " 88:         12       GIC  fusb_usb_vbus\n"
                ).encode(),
                "/proc/udm/dmm_rule": b"rule0=active\n",
                "/proc/udm/dmm_units": b"unit0\nunit1\n",
                "/proc/udm/dmm_info": b"dmm=ok\n",
                "/proc/udm/dmm_extents": b"extent0 0x1000\n",
                "/proc/udm/gpio": b"gpio0=1\ngpio1=0\n",
                "/proc/udm/input": b"key0=up\n",
                "/proc/udm/ma_memspace_info": b"ma0 0x80000000\n",
                "/proc/osal/minfo": b"minfo line 1\nminfo line 2\n",
                "/proc/osal/uipc": b"uipc line 1\n",
                "/proc/162/comm": b"im.elf\n",
                "/proc/162/status": (
                    f"Name:\tim.elf\n"
                    f"State:\tS (sleeping)\n"
                    f"Pid:\t162\n"
                    f"TracerPid:\t{tracer_pid}\n"
                    f"VmRSS:\t   24576 kB\n"
                    f"Threads:\t42\n"
                ).encode(),
                "/proc/162/maps": SAMPLE_MAPS.encode(),
                "/tmp_bt/mlv2/core.bin": b"MLV2CORE" * 32,
                "/tmp_bt/mlv2/reload.result": b"OK loaded=1\n",
                "/tmp_bt/mods/OpenGate.mod": b"SMOD" + b"\x00" * 60,
                "/tmp_bt/mods/mod_loader.log": b"[mlv2] init ok\n[mlv2] loaded OpenGate.mod\n",
                "/tmp_bt/mods/opengate.log": b"[og] ready\n",
            }
        )

    def memory(self, pid: int, address: int, size: int) -> bytes:
        for (m_pid, base), data in self.mem.items():
            if m_pid == pid and base <= address and address + size <= base + len(data):
                off = address - base
                return data[off : off + size]
        return b"\x00" * size

    def request(self, op, payload=b"", arg0=0, arg1=0):
        if op == OP_INFO:
            proto = 2 if self.v2_supported else 1
            return {
                "status": 0,
                "payload": f"daemon=usb_debugd protocol={proto} pid=55\n".encode(),
                "flags": 0,
            }
        if op == OP_THREADS:
            if not self.v2_supported:
                raise ProtocolError("unsupported op")
            return {"status": 0, "payload": b"100\n101\n102\n", "flags": 0}
        if op == OP_EXEC:
            cmd = payload.decode("utf-8", "replace")
            if "busybox --list" in cmd:
                return {"status": 0, "payload": b"awk\ndd\ngzip\nmd5sum\nsha256sum\ntail\n", "flags": 0}
            if "for a in " in cmd and "/bin/$a" in cmd:
                return {"status": 0, "payload": b"dd\ntail\n", "flags": 0}
            if "/tmp_bt/mods/*.mod" in cmd:
                mods = sorted(k for k in self.files if k.startswith("/tmp_bt/mods/") and k.endswith(".mod"))
                return {"status": 0, "payload": ("\n".join(mods) + ("\n" if mods else "")).encode(), "flags": 0}
            if "/tmp_bt/mods/*.log" in cmd:
                logs = sorted(k for k in self.files if k.startswith("/tmp_bt/mods/") and k.endswith(".log"))
                return {"status": 0, "payload": ("\n".join(logs) + ("\n" if logs else "")).encode(), "flags": 0}
            if "test -e /tmp_bt/mlv2/reload" in cmd:
                out = b"1\n" if "/tmp_bt/mlv2/reload" in self.files else b"0\n"
                return {"status": 0, "payload": out, "flags": 0}
        return super().request(op, payload, arg0, arg1)

    def usb_state(self) -> str:
        if not self.v2_supported:
            raise ProtocolError("OP_USB_STATE unsupported")
        return "mode=msc gadget=active\n"

    def dmesg(self):
        if not self.v2_supported:
            raise ProtocolError("OP_DMESG unsupported")
        data = ("\n".join(self.dmesg_lines) + "\n").encode()
        return data, len(data), False

    def ring_info(self) -> str:
        if not self.v2_supported:
            raise ProtocolError("OP_RING_INFO unsupported")
        return f"magic=ok capacity=262144 warmboot_markers={self.warmboot_markers}\n"

    def ring_capture(self):
        if not self.v2_supported:
            raise ProtocolError("OP_RING_DUMP unsupported")
        self.ring_capture_calls += 1
        raw = b"RINGDATA" * 16
        analysis = {
            "valid": True,
            "capacity": 262144,
            "data_bytes": len(raw),
            "crc32": 0x12345678,
            "boot_count": self.warmboot_markers,
            "preamble_bytes": 0,
            "header": {"magic_bit_distance": 0},
            "boots": [{"boot": 1}, {"boot": 2}][: self.warmboot_markers],
        }
        return raw, analysis, {"warmboot_markers": self.warmboot_markers}, {"ok": True}


class TelemetryParsersTests(unittest.TestCase):
    def test_parse_meminfo_e0811_reclaimable_ram(self):
        parsed = parse_meminfo(E0811_MEMINFO)
        self.assertEqual(parsed["mem_total_kib"], 112512)
        self.assertEqual(parsed["mem_free_kib"], 1224)
        self.assertEqual(parsed["buffers_kib"], 0)
        self.assertEqual(parsed["cached_kib"], 45560)
        self.assertEqual(parsed["avail_kib"], 46784)
        self.assertFalse(parsed["low_mem_warning"])

    def test_parse_meminfo_low_mem_warning(self):
        low = "MemTotal: 112512 kB\nMemFree: 1000 kB\nBuffers: 500 kB\nCached: 2000 kB\n"
        parsed = parse_meminfo(low)
        self.assertEqual(parsed["avail_kib"], 3500)
        self.assertTrue(parsed["low_mem_warning"])

    def test_parse_cmdline_mounts_modules_interrupts_status_maps(self):
        cmd = parse_cmdline("mem=128M memrsv=16M klog.addr=0x87000000 klog.size=0x40000")
        self.assertEqual(cmd["klog_addr"], "0x87000000")
        self.assertEqual(cmd["klog_size"], "0x40000")
        self.assertEqual(cmd["mem"], ["128M"])
        self.assertEqual(cmd["memrsv"], ["16M"])

        mnt = parse_mounts("rootfs / rootfs rw 0 0\ntmpfs /tmp_bt tmpfs rw,size=16384k 0 0\n")
        self.assertEqual(mnt["count"], 2)
        self.assertIsNotNone(mnt["tmp_bt"])
        self.assertEqual(mnt["tmp_bt"]["fstype"], "tmpfs")

        mods = parse_modules("usb_extcmd 16384 0 - Live 0xbf000000\ndmpgles2 65536 1 - Live 0xbf010000\n")
        self.assertEqual(mods["count"], 2)
        self.assertEqual(mods["names"], ["usb_extcmd", "dmpgles2"])
        self.assertEqual(len(mods["sha256"]), 64)

        irqs = parse_interrupts(" 42: 1234 GIC dmpgles2\n 55: 567 GIC dwc3\n")
        self.assertEqual(irqs["entries"]["42:GIC dmpgles2"]["total"], 1234)
        self.assertEqual(irqs["entries"]["55:GIC dwc3"]["total"], 567)

        st = parse_proc_status("Name:\tim.elf\nTracerPid:\t777\nVmRSS:\t 24576 kB\nThreads:\t42\n")
        self.assertEqual(st["tracer_pid"], 777)
        self.assertTrue(st["tracer_attached"])
        self.assertEqual(st["vm_rss_kib"], 24576)
        self.assertEqual(st["threads"], 42)

        mp = parse_im_maps(SAMPLE_MAPS)
        self.assertEqual(mp["libraries"]["viewUnified2.so"], "0x41000000")
        self.assertEqual(mp["libraries"]["libtestcmd.so"], "0x42000000")
        self.assertEqual(mp["osd_buffers"]["osd_a"]["vaddr"], 0x50000000)
        self.assertEqual(mp["osd_buffers"]["osd_b"]["vaddr"], 0x50100000)


class TelemetryOsdTests(unittest.TestCase):
    def test_decode_rgba4444_to_rgba8888_pixels(self):
        # Pixel 0: 0xF00F -> R=0xFF, G=0x00, B=0x00, A=0xFF
        # Pixel 1: 0x0F08 -> R=0x00, G=0xFF, B=0x00, A=0x88
        raw = struct.pack("<HH", 0xF00F, 0x0F08)
        rgba = decode_rgba4444_to_rgba8888(raw, width=2, height=1)
        self.assertEqual(rgba, bytes([0xFF, 0x00, 0x00, 0xFF, 0x00, 0xFF, 0x00, 0x88]))

    def test_capture_osd_png_uses_op_mem_never_reads_dev_stream(self):
        cam = SimulatedTelemetryCamera()
        pixel = struct.pack("<H", 0x00FF)  # Blue, full alpha
        cam.mem[(162, 0x50000000)] = pixel * (OSD_WIDTH * OSD_HEIGHT)
        with tempfile.TemporaryDirectory() as tmp:
            out = capture_osd_png(cam, 162, {"osd_a": {"vaddr": 0x50000000}}, Path(tmp))
            self.assertIn("osd_a", out)
            png_path = Path(out["osd_a"])
            self.assertTrue(png_path.is_file())
            self.assertEqual(png_path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            # Confirm /dev/stream was NEVER read via read_all (E0297 safety invariant)
            self.assertFalse(any("/dev/stream" in p for p in cam.read_all_calls))


class TelemetrySnapshotAndWatchTests(unittest.TestCase):
    def test_collect_snapshot_v2_happy_path_and_auto_ring_dump(self):
        cam = SimulatedTelemetryCamera(v2_supported=True, warmboot_markers=2, tracer_pid=0)
        with tempfile.TemporaryDirectory() as tmp:
            snap = collect_snapshot(cam, target_id="ilce_6400", dump_ring_dir=Path(tmp))
            self.assertEqual(snap["system"]["meminfo"]["avail_kib"], 46784)
            self.assertFalse(snap["system"]["meminfo"]["low_mem_warning"])
            self.assertEqual(snap["im_state"]["im_pid"], 162)
            self.assertEqual(snap["im_state"]["osd_buffers"]["osd_a"]["vaddr"], 0x50000000)
            self.assertIn("sha256sum", snap["shell"]["busybox_applets"])
            self.assertEqual(snap["sony_proc"]["interrupts"]["entries"]["42:GIC dmpgles2"]["total"], 1234)
            self.assertEqual(snap["v2_diagnostics"]["warmboot_markers"], 2)
            self.assertEqual(cam.ring_capture_calls, 1)
            self.assertTrue((Path(tmp) / "klog-ring.bin").is_file())
            self.assertTrue((Path(tmp) / "klog-ring.json").is_file())
            self.assertEqual(snap["warnings"], [])

    def test_collect_snapshot_flags_tracer_pid_and_degrades_on_v1(self):
        cam = SimulatedTelemetryCamera(v2_supported=False, tracer_pid=888)
        del cam.files["/proc/udm/dmm_rule"]
        snap = collect_snapshot(cam)
        self.assertTrue(any("TracerPid=888" in w for w in snap["warnings"]))
        self.assertIn("unsupported_or_error", snap["v2_diagnostics"]["usb_state"])
        self.assertIn("unsupported_or_error", snap["v2_diagnostics"]["ring_info"])
        self.assertEqual(snap["v2_diagnostics"]["dmesg_tail"], [])
        self.assertIn("dmesg_error", snap["v2_diagnostics"])
        self.assertNotIn("dmm_rule", snap["sony_proc"]["udm"])

    def test_watch_camera_emits_deltas_jsonl_and_restart_event(self):
        cam = SimulatedTelemetryCamera(v2_supported=True, warmboot_markers=2)
        poll_idx = {"n": 0}
        emitted: list[str] = []

        def fake_sleep(_sec: float) -> None:
            poll_idx["n"] += 1
            if poll_idx["n"] == 1:
                cam.uptime = 124.50
                cam.files["/tmp_bt/mods/mod_loader.log"] += b"[mlv2] tick 2\n"
                cam.dmesg_lines.append("[   15.000000] new kernel line")
            elif poll_idx["n"] == 2:
                cam.uptime = 4.10

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "watch.jsonl"
            ring_dir = Path(tmp) / "ring"
            events = watch_camera(
                cam,
                interval=0.01,
                count=3,
                log_path=log_path,
                dump_ring_dir=ring_dir,
                sleep_fn=fake_sleep,
                emit_fn=emitted.append,
            )
            self.assertEqual(len(events), 3)
            self.assertIn("[mlv2] tick 2", events[1]["deltas"]["mod_loader.log"])
            self.assertIn("[   15.000000] new kernel line", events[1]["deltas"]["dmesg"])
            self.assertTrue(events[2]["restarted"])
            self.assertEqual(cam.ring_capture_calls, 1)
            self.assertTrue((ring_dir / "klog-ring.bin").is_file())
            lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 3)
            self.assertTrue(any("RESTART" in line for line in emitted))


class PreflightReportTests(unittest.TestCase):
    def test_preflight_warns_on_auto_and_pc_remote_and_v1_upgrade(self):
        # 1. ILCE-7M3 in USB Connection=Auto (054C:0C01, E0809)
        r_auto = build_preflight_report(usb_devices=[{"vid": 0x054C, "pid": 0x0C01}])
        self.assertTrue(any("0x0c01" in w and "Auto" in w for w in r_auto["warnings"]))

        # 2. ILCE-6400 in PC Remote (054C:0CAA, E0401)
        r_pcr = build_preflight_report(usb_devices=[{"vid": 0x054C, "pid": 0x0CAA}])
        self.assertTrue(any("PC Remote" in w for w in r_pcr["warnings"]))

        # 3. ILCE-6400 in MSC with v1 debugger -> upgrade_v1_to_v2_available=True
        r_v1 = build_preflight_report(
            usb_devices=[{"vid": 0x054C, "pid": 0x0CA8}],
            model_info={"model_name": "ILCE-6400", "firmware_version": "2.00"},
            debugger_info={"raw": "daemon=usb_debugd protocol=1\n"},
        )
        self.assertTrue(r_v1["debugger"]["reachable"])
        self.assertEqual(r_v1["debugger"]["protocol"], 1)
        self.assertTrue(r_v1["debugger"]["upgrade_v1_to_v2_available"])
        self.assertEqual(r_v1["compat"]["target_id"], "ilce_6400")

        # 4. ILCE-7C FW 2.03 in MSC (054C:0D29)
        r_a7c = build_preflight_report(
            usb_devices=[{"vid": 0x054C, "pid": 0x0D29}],
            model_info={"model_name": "ILCE-7C", "firmware_version": "2.03"},
            debugger_info=None,
        )
        self.assertEqual(r_a7c["compat"]["target_id"], "ilce_7c_203")
        self.assertEqual(r_a7c["compat"]["bootstrap_mode"], "sd_boot_only")
        self.assertEqual(r_a7c["warnings"], [])

    def test_collect_shell_inventory_busybox_113_help_fallback(self):
        class OldBusyBoxCam(SimulatedTelemetryCamera):
            def request(self, op, payload=b"", arg0=0, arg1=0):
                if op == OP_EXEC:
                    cmd = payload.decode("utf-8", "replace")
                    if "busybox --list" in cmd:
                        return {"status": 0, "payload": b"", "flags": 0}
                    if cmd.startswith("busybox 2>&1"):
                        help_out = (
                            b"BusyBox v1.13.4 (2018-09-12) multi-call binary\n"
                            b"Currently defined functions:\n"
                            b"\t[, [[, ash, awk, dd, dmesg, gzip, md5sum, sha256sum, tail\n"
                        )
                        return {"status": 0, "payload": help_out, "flags": 0}
                    if cmd.startswith("ls -1 /bin /usr/bin"):
                        return {"status": 0, "payload": b"/bin:\ndd\ntail\n\n/usr/bin:\nawk\n", "flags": 0}
                return super().request(op, payload, arg0, arg1)

        inv = collect_shell_inventory(OldBusyBoxCam())
        self.assertIn("sha256sum", inv["busybox_applets"])
        self.assertTrue(inv["key_applets"]["sha256sum"]["busybox_applet"])
        self.assertFalse(inv["key_applets"]["sha256sum"]["linked_in_path"])
        self.assertTrue(inv["key_applets"]["dd"]["linked_in_path"])

    def test_target_alias_normalization_and_unknown_target_warning(self):
        mp_alias = parse_im_maps(SAMPLE_MAPS, target_id="a6400")
        mp_canon = parse_im_maps(SAMPLE_MAPS, target_id="ilce_6400")
        self.assertIsNotNone(mp_alias["view_bias"])
        self.assertEqual(mp_alias["view_bias"], mp_canon["view_bias"])
        self.assertEqual(mp_alias["testcmd_bias"], mp_canon["testcmd_bias"])

        cam = SimulatedTelemetryCamera(v2_supported=True, warmboot_markers=1)
        snap_ok = collect_snapshot(cam, target_id="a6400")
        self.assertEqual(snap_ok["target_id"], "ilce_6400")
        self.assertEqual(snap_ok["warnings"], [])
        self.assertIsNotNone(snap_ok["im_state"]["view_bias"])

        snap_bad = collect_snapshot(cam, target_id="unknown_body_xyz")
        self.assertTrue(any("unknown target_id" in w for w in snap_bad["warnings"]))

    def test_watch_camera_creates_missing_log_parent_and_disables_dmesg_after_enosys(self):
        cam = SimulatedTelemetryCamera(v2_supported=True)
        dmesg_calls = {"n": 0}

        def enosys_dmesg():
            dmesg_calls["n"] += 1
            raise DebuggerError(-38, b"ENOSYS")

        cam.dmesg = enosys_dmesg
        with tempfile.TemporaryDirectory() as tmp:
            nested_log = Path(tmp) / "nested" / "sub" / "watch.jsonl"
            events = watch_camera(
                cam,
                interval=0.0,
                count=3,
                log_path=nested_log,
                sleep_fn=lambda _s: None,
                emit_fn=lambda _line: None,
            )
            self.assertEqual(len(events), 3)
            self.assertTrue(nested_log.is_file())
            self.assertEqual(dmesg_calls["n"], 1)

    def test_query_msc_model_info_skips_scsi_on_windows_winusb_only(self):
        with (
            mock.patch.object(camera_debugger, "_ensure_pmca_path", return_value=Path(".")),
            mock.patch.object(camera_debugger.sys, "platform", "win32"),
        ):
            res = camera_debugger._query_msc_model_info(
                usb_devices=[{"vid": 0x054C, "pid": 0x0D29, "service": "WinUSB"}]
            )
            self.assertIsInstance(res, dict)
            self.assertIn("skipped", res)

    def test_enumerate_sony_usb_devices_unpacks_three_tuple_pmca_fallback(self):
        fake_dev = type("FakeDev", (), {"idProduct": 0x0CA8})()

        class FakeCtx:
            def __enter__(self):
                return [(fake_dev, 8, object())]

            def __exit__(self, *_a):
                return False

        with (
            mock.patch.object(camera_debugger.sys, "platform", "linux"),
            mock.patch.object(camera_debugger, "_ensure_pmca_path", return_value=Path(".")),
            mock.patch.object(camera_debugger, "pmca_device_with_fallback", return_value=FakeCtx()),
        ):
            devs = camera_debugger._enumerate_sony_usb_devices()
        self.assertEqual(devs, [{"vid": 0x054C, "pid": 0x0CA8}])


if __name__ == "__main__":
    unittest.main()
