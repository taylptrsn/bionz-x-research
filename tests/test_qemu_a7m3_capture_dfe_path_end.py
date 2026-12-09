"""ILCE-7M3 power-off capture: DFE path-end events and the channel-5 FE-DMAC.

The CaptureManager RAW capture that av-cam 4.04 starts at power-off registers
a DFECore complex callback (setComplexCallBack 0x637A6594, cond 0x12): the
callback that ends WaitCallback(0x200) runs only when DfeTop 0xFC0A0014 bit 20
and 0xFC0A002C bit 12 are pending (0x637A61E0 reads them as status).

* dfe-path-end=on (needs dfe-sensor=on): +0x14/+0x20/+0x2C read the latched
  status words and newly enabled path-end bits latch after 5 ms.  Off, those
  reads stay 0.
* still-capture=on together with fe-dmac-poll=on: the Front-End model keeps
  DMAC channels 0..4 and fe-dmac-poll answers channel 5 only, so the ILCE-7M3
  polled channel-5 register read still completes.
* submicro-mem=on: a CPU sub-micro frame of type 0x41 (memory request:
  address bytes 1..4, length byte 5, bit 7 = write) is answered in the same
  position of the next exchange with type 0x40 (sony-a6000 / qemu-a7c
  contract); the power-off path reads 0x20000500 and 0x00030100.
"""

import struct
import subprocess
import unittest

from tests.test_qemu_emmc import NATIVE_AVAILABLE, QEMU
from tests import test_qemu_liveview
from project_paths import PROJECT_ROOT
from tests.test_qemu_media import qtest_machine, sio3_exchange, submicro_crc, temporary_media

DFE_TOP = 0xFC0A0000
FE_DMAC = 0xFC01D000
SRC = 0xFC000100      # FE-local 0x01000100 (imager register file)
DST = 0xFC000200      # FE-local 0x01000200
STEP_NS = 6_000_000   # one 5 ms latch delay plus margin


@unittest.skipUnless(NATIVE_AVAILABLE, 'Optional WSL/Linux sony-a6400 QEMU build absent')
class QemuA7m3CaptureDfePathEndTests(unittest.TestCase):
    start_qtest = test_qemu_liveview.QemuLiveViewPipelineTests.start_qtest
    _stop_proc = test_qemu_liveview.QemuLiveViewPipelineTests._stop_proc
    qtest = test_qemu_liveview.QemuLiveViewPipelineTests.qtest

    def path_end(self, machine):
        proc, _ = self.start_qtest(machine)
        pending = [b'']
        q = lambda text: self.qtest(proc, pending, text)
        # setComplexCallBack(0x12): ack, then enable +0x14 bit 20 / +0x2C bit 12.
        q(f'writel {DFE_TOP + 0x14:#x} 0x100000')
        q(f'writel {DFE_TOP + 0x2C:#x} 0x1000')
        q(f'writel {DFE_TOP + 0x18:#x} 0x100002')   # bit 1 = SGC0 VD0, not a path end
        q(f'writel {DFE_TOP + 0x30:#x} 0x1000')
        before = (q(f'readl {DFE_TOP + 0x14:#x}'), q(f'readl {DFE_TOP + 0x2C:#x}'))
        q(f'clock_step {STEP_NS}')
        latched = (q(f'readl {DFE_TOP + 0x14:#x}'), q(f'readl {DFE_TOP + 0x2C:#x}'))
        # The guest acks by writing the bits back.
        q(f'writel {DFE_TOP + 0x14:#x} 0x100000')
        q(f'writel {DFE_TOP + 0x2C:#x} 0x1000')
        acked = (q(f'readl {DFE_TOP + 0x14:#x}'), q(f'readl {DFE_TOP + 0x2C:#x}'))
        return before, latched, acked

    def test_path_end_bits_latch_after_enable_and_clear_on_ack(self):
        before, latched, acked = self.path_end('sony-a7m3,dfe-sensor=on,dfe-path-end=on')
        self.assertEqual(before, (0, 0))
        # Only the enabled path-end bits are visible (no SGC/SyncSeq sources).
        self.assertEqual(latched, (0x100000, 0x1000))
        self.assertEqual(acked, (0, 0))

    def test_default_dfe_sensor_status_reads_stay_zero(self):
        self.assertEqual(self.path_end('sony-a7m3,dfe-sensor=on'),
                         ((0, 0), (0, 0), (0, 0)))

    def test_path_end_needs_dfe_sensor(self):
        result = subprocess.run(
            [str(QEMU), '-M', 'sony-a7m3,dfe-path-end=on', '-accel', 'qtest',
             '-display', 'none', '-monitor', 'none', '-serial', 'none', '-net', 'none',
             '-qtest', 'stdio'],
            input=b'', capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'dfe-path-end=on requires dfe-sensor=on', result.stderr)

    def test_channel5_poll_works_next_to_the_front_end_model(self):
        proc, _ = self.start_qtest('sony-a7m3,still-capture=on,fe-dmac-poll=on')
        pending = [b'']
        q = lambda text: self.qtest(proc, pending, text)
        q(f'writel {SRC:#x} 0x1234abcd')
        ch5 = FE_DMAC + 0x60
        q(f'writel {ch5 + 0x4:#x} 0x08000000')
        q(f'writel {ch5 + 0x8:#x} 0x01000100')
        q(f'writel {ch5 + 0xC:#x} 0x01000200')
        q(f'writel {ch5:#x} 0xa0800000')
        self.assertEqual(q(f'readl {ch5:#x}') & 0x80000000, 0)
        self.assertEqual((q(f'readl {ch5 + 0x4:#x}') >> 16) & 7, 5)
        self.assertEqual(q(f'readl {DST:#x}'), 0x1234ABCD)


def _frame(kind, body=b''):
    return submicro_crc(bytes([kind]) + body + bytes(127 - len(body)))


def _mem_request(addr, length, data=b''):
    return _frame(0x41, struct.pack('<IB', addr, length) + data)


def _mem_answer(addr, length, data=b''):
    body = struct.pack('<IB', addr, length) + data
    return submicro_crc(b'\x40' + body + bytes(127 - len(body)))


@unittest.skipUnless(NATIVE_AVAILABLE, 'Optional WSL/Linux sony-a6400 QEMU build absent')
class QemuSubmicroMemTests(unittest.TestCase):
    def frames(self, root):
        fixture = root / 'micro.bin'
        a, c = _frame(0x20), _frame(0x60)
        b = submicro_crc(b'\x30\x00\x00\x00' + bytes(124))
        fixture.write_bytes(a + c + b)
        return fixture, a, b

    def test_requests_are_answered_in_both_halves_of_the_next_exchange(self):
        with temporary_media() as root:
            fixture, a, b = self.frames(root)
            machine = f'sony-a7m3,submicro-frames={fixture},submicro-mem=on'
            with qtest_machine(root, machine) as (io, _):
                req = _mem_request(0x200005F0, 0x10) + _mem_request(0, 0)
                first = sio3_exchange(io, req)
                self.assertEqual((first[0], first[128]), (0x20, 0x60))
                second = sio3_exchange(io, _frame(0x21) + _frame(0x61))
                self.assertEqual(second[:128], _mem_answer(0x200005F0, 0x10, bytes(0x10)))
                self.assertEqual(second[128:], _mem_answer(0, 0))
                # No request pending: the replayed slots come back.
                third = sio3_exchange(io, _frame(0x21) + _frame(0x61))
                self.assertEqual((third[0], third[128]), (0x20, 0x60))

    def test_split_128_byte_transfers_keep_the_pair_aligned(self):
        """av-cam sends the 256-byte exchange as two 128-byte transfers."""
        with temporary_media() as root:
            fixture, _, _ = self.frames(root)
            machine = f'sony-a7m3,submicro-frames={fixture},submicro-mem=on'
            with qtest_machine(root, machine) as (io, _):
                sio3_exchange(io, _frame(0x21))
                sio3_exchange(io, _frame(0x61))
                idle_a = sio3_exchange(io, _mem_request(0x20000500, 0x78))
                idle_c = sio3_exchange(io, _mem_request(0x20000578, 0x78))
                self.assertEqual((idle_a[0], idle_c[0]), (0x20, 0x60))
                got0 = sio3_exchange(io, _mem_request(0x200005F0, 0x10))
                got1 = sio3_exchange(io, _mem_request(0, 0))
                self.assertEqual(got0, _mem_answer(0x20000500, 0x78, bytes(0x78)))
                self.assertEqual(got1, _mem_answer(0x20000578, 0x78, bytes(0x78)))
                got2 = sio3_exchange(io, _frame(0x21))
                got3 = sio3_exchange(io, _frame(0x61))
                self.assertEqual(got2, _mem_answer(0x200005F0, 0x10, bytes(0x10)))
                self.assertEqual(got3, _mem_answer(0, 0))
                # A slot-B frame is neither answered nor moves the pair.
                self.assertEqual(sio3_exchange(io, _frame(0x31))[0], 0x30)

    def test_write_is_acked_with_length_zero_and_read_back(self):
        with temporary_media() as root:
            fixture, _, _ = self.frames(root)
            machine = f'sony-a7m3,submicro-frames={fixture},submicro-mem=on'
            with qtest_machine(root, machine) as (io, _):
                data = b'\x11\x22\x33\x44'
                sio3_exchange(io, _mem_request(0x00030100, 0x80 | 4, data))
                sio3_exchange(io, _mem_request(0x00030100, 4))
                self.assertEqual(sio3_exchange(io, _frame(0x21)), _mem_answer(0x00030100, 0))
                self.assertEqual(sio3_exchange(io, _frame(0x61)),
                                 _mem_answer(0x00030100, 4, data))

    def test_default_replays_slots_for_memory_requests(self):
        with temporary_media() as root:
            fixture, _, _ = self.frames(root)
            with qtest_machine(root, f'sony-a7m3,submicro-frames={fixture}') as (io, _):
                sio3_exchange(io, _mem_request(0x20000500, 0x78))
                self.assertEqual(sio3_exchange(io, _frame(0x21))[0], 0x20)


class RunShWiringTests(unittest.TestCase):
    def test_run_sh_maps_dfe_path_end(self):
        text = (PROJECT_ROOT / 'emulators/qemu-a6400/run.sh').read_text(encoding='utf-8')
        self.assertIn('MACHINE="$MACHINE,dfe-path-end=on"', text)
        self.assertIn('DFE_PATH_END=1', text)
        self.assertIn('MACHINE="$MACHINE,submicro-mem=on"', text)


if __name__ == '__main__':
    unittest.main()
