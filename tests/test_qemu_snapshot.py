"""Unit and native WSL2 QEMU VMState snapshot/instant-resume tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time
import unittest

from project_paths import PROJECT_ROOT
from tools.research.qemu_boot_probe import Qmp
from tools.research.qemu_snapshot import (
    _build_env,
    check_manifest,
    check_snapshot_identity,
    load_live,
    parse_env_overrides,
    parse_hmp_result,
    save_live,
    sha256_file,
    tree_sha256,
    validate_tag,
)
from tools.research.toolchain import toolchain_config

QEMU_VERSION = toolchain_config()["qemu"]["version"]
QEMU_DIR = Path(
    os.environ.get("A6400_QEMU_DIR", str(Path.home() / f"sony-a6400-qemu-{QEMU_VERSION}"))
)
QEMU_BIN = QEMU_DIR / "build" / "qemu-system-arm"
QEMU_IMG = QEMU_DIR / "build" / "qemu-img"
NATIVE_SNAPSHOT_AVAILABLE = os.name == "posix" and QEMU_BIN.is_file() and QEMU_IMG.is_file()


def _build_arm_snapshot_stub(
    extra_phase1: tuple[tuple[int, int], ...] = (),
    extra_phase2: tuple[tuple[int, int], ...] = (),
) -> bytes:
    """Assemble a self-contained ARMv7 bare-metal kernel for savevm/loadvm testing.

    Phase 1 writes known non-zero values to RAM and sony-a6400 MMIO devices, sets
    PA 0x00200004 = 0x11223344, and spins waiting for PA 0x00200008 != 0.
    Phase 2 overwrites RAM and those same MMIO devices with different values and
    sets PA 0x00200004 = 0x99887766, then spins forever.
    """
    code: list[int] = []
    pool: list[int] = []
    fixups: list[tuple[int, int]] = []  # (code_idx, pool_idx)

    def ldr_lit(rd: int, value: int) -> None:
        pool_idx = len(pool)
        pool.append(value & 0xFFFFFFFF)
        fixups.append((len(code), pool_idx))
        code.append(0xE59F0000 | (rd << 12))

    def str_word(rd: int, rn: int) -> None:
        code.append(0xE5800000 | (rn << 16) | (rd << 12))

    def ldr_word(rd: int, rn: int) -> None:
        code.append(0xE5900000 | (rn << 16) | (rd << 12))

    phase1_writes = (
        (0x00200000, 0xCAFEBABE),  # RAM0
        (0xF2403008, 0x12345678),  # cxd4115-timer ch0 cmp
        (0xF3420100, 0xA5A55A5A),  # cxd90014-regfile AudioIp +0x100
        (0xF3015020, 0xDEADBEEF),  # cxd90045-camcore RF register +0x5020
        (0xF3441220, 0x00500000),  # cxd90014-vph ch0 base
        (0xF2910040, 0x000000AA),  # cxd90014-gpio port0 out
        *extra_phase1,
        (0x00200004, 0x11223344),  # phase1 ready flag
    )
    for addr, val in phase1_writes:
        ldr_lit(0, addr)
        ldr_lit(1, val)
        str_word(1, 0)

    ldr_lit(2, 0x00200008)
    wait_idx = len(code)
    ldr_word(3, 2)
    code.append(0xE3530000)  # cmp r3, #0
    # beq wait_idx: target = wait_idx, current pc = (wait_idx + 2) + 2
    code.append(0x0A000000 | ((-4) & 0xFFFFFF))

    phase2_writes = (
        (0x00200000, 0xBAD00001),
        (0xF2403008, 0xBAD00002),
        (0xF3420100, 0xBAD00003),
        (0xF3015020, 0xBAD00004),
        (0xF3441220, 0xBAD00005),
        (0xF2910040, 0x00000055),
        *extra_phase2,
        (0x00200004, 0x99887766),  # phase2 mutated flag
    )
    for addr, val in phase2_writes:
        ldr_lit(0, addr)
        ldr_lit(1, val)
        str_word(1, 0)

    code.append(0xEAFFFFFE)  # b .

    pool_start_bytes = len(code) * 4
    for code_idx, pool_idx in fixups:
        target_bytes = pool_start_bytes + pool_idx * 4
        pc_bytes = code_idx * 4 + 8
        imm12 = target_bytes - pc_bytes
        if not 0 <= imm12 < 4096:
            raise AssertionError(f"Literal offset out of range: {imm12}")
        code[code_idx] |= imm12

    return b"".join(struct.pack("<I", word) for word in (*code, *pool))


def _gdb_write(sock_path: Path, addr: int, data: bytes) -> None:
    """Write raw bytes via QEMU GDB remote serial protocol."""
    payload = f"M{addr:x},{len(data)}:{data.hex()}".encode("ascii")
    checksum = sum(payload) & 0xFF
    pkt = b"$" + payload + f"#{checksum:02x}".encode("ascii")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5.0)
    try:
        sock.connect(str(sock_path))
        sock.sendall(pkt)
        reply = b""
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and b"OK" not in reply:
            chunk = sock.recv(256)
            if not chunk:
                break
            reply += chunk
        if b"OK" not in reply:
            raise RuntimeError(f"Unexpected GDB RSP write reply: {reply!r}")
    finally:
        sock.close()


def _gdb_write_u32(sock_path: Path, addr: int, value: int) -> None:
    """Write a little-endian 32-bit word via QEMU GDB remote serial protocol."""
    _gdb_write(sock_path, addr, struct.pack("<I", value))


def _xp_word(qmp: Qmp, paddr: int) -> int:
    """Read one 32-bit physical word via QMP HMP 'xp'."""
    out = qmp.request("human-monitor-command", {"command-line": f"xp /1wx 0x{paddr:x}"})
    match = re.search(r":\s*0x([0-9a-fA-F]+)", out)
    if not match:
        raise RuntimeError(f"Unable to parse xp output for 0x{paddr:x}: {out!r}")
    return int(match.group(1), 16)


def _xp_val(qmp: Qmp, paddr: int, size: str) -> int:
    """Read one byte/halfword/word via QMP HMP 'xp' (size: b, h or w)."""
    out = qmp.request("human-monitor-command", {"command-line": f"xp /1{size}x 0x{paddr:x}"})
    match = re.search(r":\s*0x([0-9a-fA-F]+)", out)
    if not match:
        raise RuntimeError(f"Unable to parse xp output for 0x{paddr:x}: {out!r}")
    return int(match.group(1), 16)


class QemuSnapshotUnitTests(unittest.TestCase):
    def test_validate_tag_accepts_safe_names_and_rejects_bad(self):
        for good in ("ready", "snap_01-a.b", "A"):
            self.assertEqual(validate_tag(good), good)
        for bad in ("", "../bad", "has space", "a" * 33, "bad;cmd", "a/b"):
            with self.assertRaises(ValueError):
                validate_tag(bad)

    def test_parse_hmp_result_fails_closed_on_error_markers(self):
        self.assertEqual(parse_hmp_result("info snapshots", "ID TAG\n1 ready\n"), "ID TAG\n1 ready")
        for err in (
            "Error while writing VM state: Invalid argument",
            "Device 'cxd' does not have the requested snapshot",
            "Snapshot 'missing' does not exist",
        ):
            with self.assertRaises(RuntimeError):
                parse_hmp_result("savevm test", err)

    def test_check_manifest_verifies_hash_and_machine_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            qcow = bundle / "snapshot.qcow2"
            qcow.write_bytes(b"QCOW-TEST-DATA")
            digest = sha256_file(qcow)
            manifest = {
                "schema_version": 1,
                "tag": "ready",
                "snapshot_qcow2": "snapshot.qcow2",
                "snapshot_qcow2_sha256": digest,
                "machine_env": {"REAR_CONTROLS": "1", "LIVEVIEW_SOURCE": "bars"},
            }
            (bundle / "snapshot-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            loaded, path, tag = check_manifest(
                bundle, expected_env={"REAR_CONTROLS": "1", "LIVEVIEW_SOURCE": "bars"}
            )
            self.assertEqual(tag, "ready")
            self.assertEqual(path, qcow.resolve())
            self.assertEqual(loaded["snapshot_qcow2_sha256"], digest)

            with self.assertRaises(ValueError):
                check_manifest(bundle, expected_env={"REAR_CONTROLS": "0"})

            qcow.write_bytes(b"CORRUPTED")
            with self.assertRaises(ValueError):
                check_manifest(bundle)

    def test_build_env_sets_snapshot_and_loadvm_flags(self):
        env = _build_env(
            inputs=None,
            run_dir=Path("/tmp/run"),
            qmp_sock=Path("/tmp/qmp.sock"),
            serial_sock=Path("/tmp/ser.sock"),
            machine_env={"REAR_CONTROLS": "1"},
            snapshot_qcow=Path("/tmp/snap.qcow2"),
            loadvm_tag="ready",
        )
        self.assertEqual(env["SNAPSHOT_OVERLAY"], str(Path("/tmp/snap.qcow2")))
        self.assertEqual(env["LOADVM"], "ready")
        self.assertEqual(env["REAR_CONTROLS"], "1")

    def test_build_env_pins_rtc_base_when_given(self):
        env = _build_env(
            inputs=None,
            run_dir=Path("/tmp/run"),
            qmp_sock=Path("/tmp/qmp.sock"),
            serial_sock=Path("/tmp/ser.sock"),
            machine_env={},
            rtc_base="2026-12-12T00:00:00",
        )
        self.assertIn("-rtc base=2026-12-12T00:00:00", env["QEMU_EXTRA"])
        no_rtc = _build_env(inputs=None, run_dir=Path("/tmp/run"), qmp_sock=Path("/tmp/q.sock"),
                            serial_sock=Path("/tmp/s.sock"), machine_env={}, rtc_base=None)
        self.assertNotIn("-rtc", no_rtc["QEMU_EXTRA"])

    def test_tree_sha256_is_order_independent_and_content_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b").mkdir()
            (root / "a.txt").write_text("a", encoding="utf-8")
            (root / "b" / "c.bin").write_bytes(b"c")
            first = tree_sha256(root)
            self.assertEqual(first, tree_sha256(root))
            (root / "a.txt").write_text("changed", encoding="utf-8")
            self.assertNotEqual(first, tree_sha256(root))

    def test_check_snapshot_identity_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            qemu = root / "qemu-system-arm"
            qemu.write_bytes(b"binary")
            inputs = root / "inputs"
            inputs.mkdir()
            (inputs / "fw.bin").write_bytes(b"fw")
            manifest = {"qemu_binary_sha256": sha256_file(qemu),
                        "inputs_sha256": tree_sha256(inputs)}
            check_snapshot_identity(manifest, qemu, inputs)  # matching identity
            with self.assertRaisesRegex(ValueError, "QEMU binary"):
                check_snapshot_identity(dict(manifest, qemu_binary_sha256="0" * 64), qemu, inputs)
            with self.assertRaisesRegex(ValueError, "inputs"):
                check_snapshot_identity(dict(manifest, inputs_sha256="0" * 64), qemu, inputs)
            with self.assertRaisesRegex(ValueError, "QEMU binary"):
                check_snapshot_identity({}, qemu, inputs)  # missing identity is not trusted
            check_snapshot_identity({}, qemu, inputs, skip=True)

    def test_parse_env_overrides_accepts_and_rejects(self):
        parsed = parse_env_overrides(["MOVIE_CODEC_HLE=1", "CODEC_REPORT=/tmp/a=b.json"])
        self.assertEqual(parsed, {"MOVIE_CODEC_HLE": "1", "CODEC_REPORT": "/tmp/a=b.json"})
        for bad in ("NO_EQUALS", "=val", "  =val"):
            with self.assertRaises(ValueError):
                parse_env_overrides([bad])

    def test_tempfile_module_imported(self):
        from tools.research import qemu_snapshot

        self.assertTrue(hasattr(qemu_snapshot, "tempfile"))
        self.assertTrue(callable(qemu_snapshot.tempfile.TemporaryDirectory))


@unittest.skipUnless(NATIVE_SNAPSHOT_AVAILABLE, "Requires WSL/Linux sony-a6400 QEMU build")
class QemuNativeSnapshotRoundtripTests(unittest.TestCase):
    EXPECTED_P1 = {
        0x00200000: 0xCAFEBABE,
        0x00200004: 0x11223344,
        0xF2403008: 0x12345678,
        0xF3420100: 0xA5A55A5A,
        0xF3015020: 0xDEADBEEF,
        0xF3441220: 0x00500000,
        0xF2910040: 0x000000AA,
    }
    EXPECTED_P2 = {
        0x00200000: 0xBAD00001,
        0x00200004: 0x99887766,
        0xF2403008: 0xBAD00002,
        0xF3420100: 0xBAD00003,
        0xF3015020: 0xBAD00004,
        0xF3441220: 0xBAD00005,
        0xF2910040: 0x00000055,
    }

    def _spawn_qemu(
        self,
        qcow: Path,
        stub: Path,
        qmp_sock: Path,
        gdb_sock: Path | None,
        *,
        loadvm_tag: str | None = None,
        machine: str = "sony-a6400",
    ) -> tuple[subprocess.Popen, Qmp]:
        cmd = [
            str(QEMU_BIN),
            "-M",
            machine,
            "-smp",
            "1",
            "-kernel",
            str(stub),
            "-drive",
            f"if=sd,id=emmc,file={qcow},format=qcow2",
            "-display",
            "none",
            "-monitor",
            "none",
            "-serial",
            "null",
            "-net",
            "none",
            "-no-reboot",
            "-qmp",
            f"unix:{qmp_sock},server=on,wait=off",
        ]
        if gdb_sock is not None:
            cmd.extend(["-gdb", f"unix:{gdb_sock},server=on,wait=off"])
        if loadvm_tag is not None:
            cmd.extend(["-loadvm", loadvm_tag])
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
                if proc.stdout is not None:
                    proc.stdout.close()
                raise RuntimeError(f"QEMU exited early ({proc.returncode}): {out}")
            if qmp_sock.exists():
                return proc, Qmp(qmp_sock, deadline)
            time.sleep(0.05)
        proc.terminate()
        if proc.stdout is not None:
            proc.stdout.close()
        raise TimeoutError("Timed out waiting for QMP socket")

    def _close_proc(self, proc: subprocess.Popen, qmp: Qmp | None) -> None:
        if qmp is not None:
            try:
                qmp.quit(proc, timeout=5)
            except Exception:
                pass
            qmp.close()
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()

    def _run_roundtrip_test(
        self,
        *,
        machine: str = "sony-a6400",
        extra_p1: tuple[tuple[int, int], ...] = (),
        extra_p2: tuple[tuple[int, int], ...] = (),
    ) -> None:
        expected_p1 = {**self.EXPECTED_P1, **dict(extra_p1)}
        expected_p2 = {**self.EXPECTED_P2, **dict(extra_p2)}
        # Keep Unix domain sockets on Linux tmpfs (/tmp), never Windows DrvFS (/mnt/c).
        with (
            tempfile.TemporaryDirectory(prefix="a6400-snap-test-") as tmp,
            tempfile.TemporaryDirectory(prefix="a6400-sock-") as sock_tmp,
        ):
            root = Path(tmp)
            sock_dir = Path(sock_tmp)
            qcow = root / "state.qcow2"
            stub = root / "stub.bin"
            stub.write_bytes(_build_arm_snapshot_stub(extra_p1, extra_p2))
            subprocess.run(
                [str(QEMU_IMG), "create", "-f", "qcow2", str(qcow), "64M"],
                check=True,
                capture_output=True,
            )

            qmp_sock = sock_dir / "qmp1.sock"
            gdb_sock = sock_dir / "gdb1.sock"
            proc, qmp = self._spawn_qemu(qcow, stub, qmp_sock, gdb_sock, machine=machine)
            try:
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    if _xp_word(qmp, 0x00200004) == 0x11223344:
                        break
                    time.sleep(0.02)
                self.assertEqual(_xp_word(qmp, 0x00200004), 0x11223344)
                qmp.request("stop")
                for addr, expected in expected_p1.items():
                    self.assertEqual(
                        _xp_word(qmp, addr), expected, f"Phase 1 mismatch at 0x{addr:08x}"
                    )

                save_res = save_live(qmp, "snap1")
                self.assertIn("snap1", save_res["snapshots"])

                _gdb_write_u32(gdb_sock, 0x00200008, 1)
                qmp.request("cont")
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    if _xp_word(qmp, 0x00200004) == 0x99887766:
                        break
                    time.sleep(0.02)
                self.assertEqual(_xp_word(qmp, 0x00200004), 0x99887766)
                qmp.request("stop")
                for addr, expected in expected_p2.items():
                    self.assertEqual(
                        _xp_word(qmp, addr), expected, f"Phase 2 mismatch at 0x{addr:08x}"
                    )

                load_live(qmp, "snap1")
                self.assertEqual(_xp_word(qmp, 0x00200008), 0)
                for addr, expected in expected_p1.items():
                    self.assertEqual(
                        _xp_word(qmp, addr), expected, f"Live loadvm mismatch at 0x{addr:08x}"
                    )
            finally:
                self._close_proc(proc, qmp)

            t0 = time.monotonic()
            proc2, qmp2 = self._spawn_qemu(
                qcow, stub, sock_dir / "qmp2.sock", None, loadvm_tag="snap1", machine=machine
            )
            resume_elapsed = time.monotonic() - t0
            try:
                qmp2.request("stop")
                self.assertEqual(_xp_word(qmp2, 0x00200008), 0)
                for addr, expected in expected_p1.items():
                    self.assertEqual(
                        _xp_word(qmp2, addr), expected, f"Fresh -loadvm mismatch at 0x{addr:08x}"
                    )
                self.assertLess(resume_elapsed, 3.0)
            finally:
                self._close_proc(proc2, qmp2)

    def test_savevm_loadvm_and_fresh_loadvm_preserve_ram_and_mmio(self):
        self._run_roundtrip_test()

    def test_savevm_loadvm_with_liveview_still_capture_imola_and_prc(self):
        self._run_roundtrip_test(
            machine="sony-a6400,liveview-source=bars,still-capture=on,movie-codec-hle=on,clkrst-model=on",
            extra_p1=(
                (0xF3040108, 0x13579BDF),  # Cxd90045Prc cfg_108
                (0xF4000090, 0x2468ACE0),  # cxd90045-imola packet_ofs
                (0xFC0AD004, 0x369CF024),  # cxd90045-fe ofmt0_regs[1]
                (0xF3030004, 0x48AE1357),  # cxd90045-rcraw-idt regs[1]
            ),
            extra_p2=(
                (0xF3040108, 0xBAD00010),
                (0xF4000090, 0xBAD00011),
                (0xFC0AD004, 0xBAD00012),
                (0xF3030004, 0xBAD00013),
            ),
        )

    # E0791: PERIPHERALS=1 five-device VMState coverage.  Register addresses
    # are the board's mappings (sony_a6400.c): i2c0/touch 0xF2401000,
    # emount-lens UART1 0xF2001000 + PL080 0xF0102000, bcm4339 SDIO
    # 0xF0301000, tpu 0xF2404000.
    PERIPH_MACHINE = "sony-a6400,peripherals=on"
    I2C0 = 0xF2401000
    I2C1 = 0xF2401800
    UART1 = 0xF2001000
    PL080 = 0xF0102000
    MMC1 = 0xF0301000
    TPU = 0xF2404000

    def _touch_write_reg0(self, gdb: Path, value: int) -> None:
        """I2C0 write transfer to the FocalTech 0x20 touch register 0x00."""
        _gdb_write_u32(gdb, self.I2C0 + 0x24, 0)  # message start
        # One TX byte per FIFO access: 0x40 = (0x20 << 1) | write, 0x00 =
        # register pointer, value = register data.
        for byte in (0x40, 0x00, value & 0xFF):
            _gdb_write(gdb, self.I2C0 + 0x0C, bytes([byte]))
        _gdb_write_u32(gdb, self.I2C0 + 0x04, 0x01)  # address phase (TX)

    def _touch_read_reg0(self, qmp: Qmp, gdb: Path) -> int:
        """I2C0 read transfer of the FocalTech 0x20 touch register 0x00."""
        _gdb_write_u32(gdb, self.I2C0 + 0x24, 0)  # message start
        _gdb_write(gdb, self.I2C0 + 0x0C, bytes([0x41]))  # (0x20 << 1) | read
        _gdb_write_u32(gdb, self.I2C0 + 0x08, 0)  # length field: 0 -> 1 byte
        _gdb_write_u32(gdb, self.I2C0 + 0x04, 0x08)  # address phase (RX)
        return _xp_word(qmp, self.I2C0 + 0x0C) & 0xFF

    def test_savevm_loadvm_restores_five_peripherals(self):
        """PERIPHERALS=1 savevm/loadvm roundtrip for the five E0791 devices."""
        with (
            tempfile.TemporaryDirectory(prefix="a6400-periph-snap-") as tmp,
            tempfile.TemporaryDirectory(prefix="a6400-sock-") as sock_tmp,
        ):
            root = Path(tmp)
            sock_dir = Path(sock_tmp)
            qcow = root / "state.qcow2"
            stub = root / "stub.bin"
            stub.write_bytes(_build_arm_snapshot_stub())
            subprocess.run(
                [str(QEMU_IMG), "create", "-f", "qcow2", str(qcow), "64M"],
                check=True,
                capture_output=True,
            )

            qmp_sock = sock_dir / "qmp1.sock"
            gdb_sock = sock_dir / "gdb1.sock"
            proc, qmp = self._spawn_qemu(
                qcow, stub, qmp_sock, gdb_sock, machine=self.PERIPH_MACHINE
            )

            def w8(addr: int, value: int) -> None:
                _gdb_write(gdb_sock, addr, bytes([value & 0xFF]))

            def w16(addr: int, value: int) -> None:
                _gdb_write(gdb_sock, addr, struct.pack("<H", value & 0xFFFF))

            def w32(addr: int, value: int) -> None:
                _gdb_write_u32(gdb_sock, addr, value)

            try:
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    if _xp_word(qmp, 0x00200004) == 0x11223344:
                        break
                    time.sleep(0.02)
                self.assertEqual(_xp_word(qmp, 0x00200004), 0x11223344)
                qmp.request("stop")

                # TPU / jog-dial: stored 16-bit registers + run bit.
                w16(self.TPU + 0x00, 0x1234)
                w16(self.TPU + 0x04, 0x5678)
                w16(self.TPU + 0x08, 0x9ABC)
                w16(self.TPU + 0x0C, 0x0DEF)
                w16(self.TPU + 0x14, 0x4321)
                w16(self.TPU + 0x18, 0x1111)
                w16(self.TPU + 0x28, 0x2222)
                w16(self.TPU + 0x2C, 0x0001)
                w16(self.TPU + 0x30, 0x0A0B)
                w16(self.TPU + 0x34, 0x0C0D)

                # BCM4339 SDHCI host registers.
                w16(self.MMC1 + 0x04, 0x0200)
                w16(self.MMC1 + 0x06, 0x0002)
                w32(self.MMC1 + 0x08, 0x12345678)
                w16(self.MMC1 + 0x0C, 0x0002)
                w8(self.MMC1 + 0x28, 0x07)
                w8(self.MMC1 + 0x29, 0x0F)
                w16(self.MMC1 + 0x2C, 0x0001)  # reads back | 0x0002 (stable)
                w8(self.MMC1 + 0x2E, 0x0E)
                w16(self.MMC1 + 0x34, 0x00FF)

                # E-mount lens UART1 config and PL080 channel 0 registers.
                w32(self.UART1 + 0x24, 0x0000000D)
                w32(self.UART1 + 0x28, 0x00000002)
                w32(self.UART1 + 0x2C, 0x00000070)
                w32(self.UART1 + 0x30, 0x00000301)
                w32(self.UART1 + 0x34, 0x00000012)
                w32(self.UART1 + 0x38, 0x00000500)
                w32(self.UART1 + 0x48, 0x00000002)
                w32(self.PL080 + 0x100, 0x00100000)
                w32(self.PL080 + 0x104, 0x00200000)
                w32(self.PL080 + 0x10C, 0x00000100)
                w32(self.PL080 + 0x110, 0x00000000)

                # Touch register 0x00 = 0x40 (test mode) through I2C0, then the
                # i2c-sony start/config set so +0x1038 reads 3; also configure I2C1.
                self._touch_write_reg0(gdb_sock, 0x40)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x28) & 1, 1)
                w32(self.I2C0 + 0x1C, 0x00000001)  # start
                w32(self.I2C0 + 0x2C, 0x00000001)  # aux cfg
                w32(self.I2C0 + 0x10, 0x00001234)  # T10 cfg
                w32(self.I2C0 + 0x14, 0x00005678)  # T14 cfg

                w32(self.I2C1 + 0x1C, 0x00000001)  # start
                w32(self.I2C1 + 0x2C, 0x00000001)  # aux cfg
                w32(self.I2C1 + 0x10, 0x00002345)  # T10 cfg
                w32(self.I2C1 + 0x14, 0x00006789)  # T14 cfg

                # Pre-savevm readback (touch is read after the snapshot).
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x1C) & 1, 1)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x10), 0x1234)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x14), 0x5678)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x28) & 1, 1)
                self.assertEqual(_xp_word(qmp, self.I2C1 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp, self.I2C1 + 0x10), 0x2345)
                for addr, expected in (
                    (self.TPU + 0x00, 0x1234),
                    (self.TPU + 0x04, 0x5678),
                    (self.TPU + 0x08, 0x9ABC),
                    (self.TPU + 0x0C, 0x0DEF),
                    (self.TPU + 0x14, 0x4321),
                    (self.TPU + 0x18, 0x1111),
                    (self.TPU + 0x28, 0x2222),
                    (self.TPU + 0x2C, 0x0001),
                    (self.TPU + 0x30, 0x0A0B),
                    (self.TPU + 0x34, 0x0C0D),
                ):
                    self.assertEqual(_xp_val(qmp, addr, "h"), expected, f"tpu 0x{addr:08x}")
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x04, "h"), 0x0200)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x06, "h"), 0x0002)
                self.assertEqual(_xp_word(qmp, self.MMC1 + 0x08), 0x12345678)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x0C, "h"), 0x0002)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x28, "b"), 0x07)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x29, "b"), 0x0F)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x2C, "h"), 0x0003)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x2E, "b"), 0x0E)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x34, "h"), 0x00FF)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x24), 0x0000000D)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x28), 0x00000002)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x2C), 0x00000070)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x30), 0x00000301)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x34), 0x00000012)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x38), 0x00000500)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x48), 0x00000002)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x100), 0x00100000)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x104), 0x00200000)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x10C), 0x00000100)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x110), 0x00000000)

                save_res = save_live(qmp, "periph")
                self.assertIn("periph", save_res["snapshots"])

                # The touch register is visible through I2C0 after the save.
                self.assertEqual(self._touch_read_reg0(qmp, gdb_sock), 0x40)

                # Mutate every device, then restore.
                self._touch_write_reg0(gdb_sock, 0x00)
                self.assertEqual(self._touch_read_reg0(qmp, gdb_sock), 0x00)
                w32(self.I2C0 + 0x28, 0x00000001)  # W1C irq_pending
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x28) & 1, 0)
                w32(self.I2C0 + 0x1C, 0x00000000)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x38), 0x0)
                w32(self.I2C1 + 0x1C, 0x00000000)
                self.assertEqual(_xp_word(qmp, self.I2C1 + 0x38), 0x0)
                w16(self.TPU + 0x00, 0x0000)
                w16(self.TPU + 0x14, 0x0000)
                self.assertEqual(_xp_val(qmp, self.TPU + 0x00, "h"), 0x0000)
                self.assertEqual(_xp_val(qmp, self.TPU + 0x14, "h"), 0x0000)
                w16(self.MMC1 + 0x04, 0x0000)
                w8(self.MMC1 + 0x28, 0x00)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x04, "h"), 0x0000)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x28, "b"), 0x00)
                w32(self.UART1 + 0x24, 0x00000000)
                w32(self.PL080 + 0x100, 0x00000000)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x24), 0x00000000)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x100), 0x00000000)

                load_live(qmp, "periph")
                self.assertEqual(_xp_word(qmp, 0x00200004), 0x11223344)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x1C) & 1, 1)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x10), 0x1234)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x14), 0x5678)
                self.assertEqual(_xp_word(qmp, self.I2C0 + 0x28) & 1, 1)
                self.assertEqual(_xp_word(qmp, self.I2C1 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp, self.I2C1 + 0x10), 0x2345)
                self.assertEqual(self._touch_read_reg0(qmp, gdb_sock), 0x40)
                self.assertEqual(_xp_val(qmp, self.TPU + 0x00, "h"), 0x1234)
                self.assertEqual(_xp_val(qmp, self.TPU + 0x14, "h"), 0x4321)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x04, "h"), 0x0200)
                self.assertEqual(_xp_val(qmp, self.MMC1 + 0x28, "b"), 0x07)
                self.assertEqual(_xp_word(qmp, self.UART1 + 0x24), 0x0000000D)
                self.assertEqual(_xp_word(qmp, self.PL080 + 0x100), 0x00100000)
            finally:
                self._close_proc(proc, qmp)

            t0 = time.monotonic()
            proc2, qmp2 = self._spawn_qemu(
                qcow,
                stub,
                sock_dir / "qmp2.sock",
                sock_dir / "gdb2.sock",
                loadvm_tag="periph",
                machine=self.PERIPH_MACHINE,
            )
            resume_elapsed = time.monotonic() - t0
            try:
                qmp2.request("stop")
                self.assertEqual(_xp_word(qmp2, 0x00200004), 0x11223344)
                self.assertEqual(_xp_word(qmp2, self.I2C0 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp2, self.I2C0 + 0x1C) & 1, 1)
                self.assertEqual(_xp_word(qmp2, self.I2C0 + 0x10), 0x1234)
                self.assertEqual(_xp_word(qmp2, self.I2C0 + 0x14), 0x5678)
                self.assertEqual(_xp_word(qmp2, self.I2C0 + 0x28) & 1, 1)
                self.assertEqual(_xp_word(qmp2, self.I2C1 + 0x38), 0x3)
                self.assertEqual(_xp_word(qmp2, self.I2C1 + 0x10), 0x2345)
                self.assertEqual(
                    self._touch_read_reg0(qmp2, sock_dir / "gdb2.sock"), 0x40
                )
                self.assertEqual(_xp_val(qmp2, self.TPU + 0x00, "h"), 0x1234)
                self.assertEqual(_xp_val(qmp2, self.TPU + 0x14, "h"), 0x4321)
                self.assertEqual(_xp_val(qmp2, self.MMC1 + 0x04, "h"), 0x0200)
                self.assertEqual(_xp_val(qmp2, self.MMC1 + 0x28, "b"), 0x07)
                self.assertEqual(_xp_word(qmp2, self.UART1 + 0x24), 0x0000000D)
                self.assertEqual(_xp_word(qmp2, self.PL080 + 0x100), 0x00100000)
                self.assertLess(resume_elapsed, 3.0)
            finally:
                self._close_proc(proc2, qmp2)


if __name__ == "__main__":
    unittest.main()
