"""Real-QEMU receipt for the CP JPEG codec model (E9470), driven over qtest (no guest code runs).

The register sequence is the CP driver's decode programming (dgi_jpeg_decode 0x00527134 ->
0x00B5BA44, start 0x00B5B8D4 with 0x00B59B10), written from the host with qtest, against a JPEG
that the test places in CP DRAM.  Checked: the status bit 0x10000 and AIF bit 4 after the decode
delay, the IRQ line of the unit, the luma bytes of the 2-byte-per-pixel output (against Pillow's
libjpeg decode), untouched bytes outside the picture, write-1-to-clear, refusals (encode mode,
an undecoded offset) and that with the property off the window stays in the fail-closed catch-all.

Run deliberately: A6700_QEMU_TESTS=1, QBIN pointing at a binary with cp-jpeg (E9470).
"""

import base64
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.research import a6700_cp_run as cp

try:
    from PIL import Image
except ImportError:  # pragma: no cover - depends on the host
    Image = None

UNIT = 0xF55A0000 + 2 * 0x10000          # unit 2: INTID 0x90
STREAM_PA = 0x02000003                  # deliberately not 16-byte aligned (skip 3)
OUT_PA = 0x03000000
W, H = 200, 72                          # 4:2:0 -> MCU 16x16, padded 208x80, target 256x80


class Qtest:
    def __init__(self, qbin, machine_opts, stderr_path):
        self.err = open(stderr_path, "w")
        self.p = subprocess.Popen(
            [str(qbin), "-M", machine_opts, "-accel", "qtest", "-qtest", "stdio",
             "-display", "none", "-serial", "null", "-monitor", "none", "-no-reboot"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True)
        self.irqs = []

    def cmd(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        while True:
            out = self.p.stdout.readline()
            if not out:
                raise RuntimeError(f"qtest ended on {line!r}")
            out = out.strip()
            if out.startswith("IRQ"):
                self.irqs.append(out)
                continue
            if out.startswith("OK") or out.startswith("FAIL"):
                return out

    def w32(self, addr, val):
        self.assertok(self.cmd(f"writel 0x{addr:x} 0x{val & 0xFFFFFFFF:x}"))

    def r32(self, addr):
        return int(self.cmd(f"readl 0x{addr:x}").split()[1], 16)

    def r8(self, addr):
        return int(self.cmd(f"readb 0x{addr:x}").split()[1], 16)

    def write(self, addr, data):
        self.assertok(self.cmd(f"b64write 0x{addr:x} {len(data)} "
                               f"{base64.b64encode(data).decode()}"))

    def read(self, addr, size):
        return base64.b64decode(self.cmd(f"b64read 0x{addr:x} {size}").split()[1])

    @staticmethod
    def assertok(resp):
        if not resp.startswith("OK"):
            raise AssertionError(resp)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.terminate()              # qtest keeps QEMU up after stdin closes
            self.p.wait(timeout=20)
        except Exception:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()
        self.err.close()


def _jpeg():
    img = Image.new("RGB", (W, H))
    px = img.load()
    for y in range(H):
        for x in range(W):
            px[x, y] = ((x * 5 + y) & 255, (y * 3) & 255, (255 - x) & 255)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, subsampling=2)
    return buf.getvalue()


def _program(q, data, mode=3):
    """The 0x00B5BA44 sequence for a rate-1 decode into a 256-pixel-stride canvas."""
    skip = STREAM_PA & 15
    aligned = STREAM_PA & ~15
    length = (skip + len(data) + 15) & ~15
    stride, tw, th, mcu = 256, 256, 80, 16
    regs = {
        0x000: mode, 0x018: 0x011FF000, 0x07C: 0, 0x0B0: 0,
        0x080: th, 0x084: 208, 0x400: skip, 0x090: len(data) + 0x22,
        0x0A0: 0, 0x0A4: 0, 0x490: 0, 0x800: aligned, 0x804: length, 0x1218: 0,
        0x12A0: OUT_PA, 0x12A4: 256, 0x12A8: stride * 2 - 256, 0x12AC: mcu - 1,
        0x12B0: -(stride * 2 * (mcu - 1)), 0x12B4: tw * 2 // 256 - 1,
        0x12B8: (stride - tw) * 2, 0x12BC: th // mcu - 1, 0x1298: 0, 0x870: 1,
        0x2400: 256, 0x2414: 256, 0x2428: 256, 0x2450: 1,
    }
    for off, val in regs.items():
        q.w32(UNIT + off, val)
    q.w32(UNIT + 0x1008, 0x10)              # 0x00B59B10: AIF enable bit 4
    q.w32(UNIT + 0x1200, 0x2000)            #             slot 0 bit 13
    q.w32(UNIT + 0x1280, 3)                 #             slot 1 bits 1:0
    q.w32(UNIT + 0x008, 1)                  # 0x00B5B8D4: start


@unittest.skipUnless(os.environ.get("A6700_QEMU_TESTS") == "1",
                     "real-QEMU receipts; set A6700_QEMU_TESTS=1 to run")
@unittest.skipUnless(Image is not None, "Pillow not installed")
class CpJpegQtest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def machine(self, extra):
        return f"sony-a6700-cp,cp-image={cp.DEFAULT_IMAGE}{extra}"

    def test_decode_status_irq_output_and_clear(self):
        data = _jpeg()
        err = Path(self.tmp.name) / "stderr.log"
        q = Qtest(cp.QBIN, self.machine(",cp-jpeg=on"), err)
        try:
            q.assertok(q.cmd("irq_intercept_out /machine/cp-jpeg-dev sysbus-irq"))
            q.write(STREAM_PA, data)
            q.write(OUT_PA, b"\xee" * (512 * 80))
            _program(q, data)
            self.assertEqual(q.r32(UNIT + 0x10), 0)          # nothing before the delay
            q.assertok(q.cmd("clock_step 200000"))
            self.assertEqual(q.r32(UNIT + 0x10), 0x10000)
            self.assertEqual(q.r8(UNIT + 0x1000) & 0x10, 0x10)
            self.assertIn("IRQ raise 2", q.irqs)
            out = q.read(OUT_PA, 512 * 80)
            ref = Image.open(io.BytesIO(data))
            ref.draft("YCbCr", ref.size)
            ry = ref.split()[0].tobytes()
            for y in range(H):
                row = out[y * 512:(y + 1) * 512]
                self.assertEqual(row[0:2 * W:2], ry[y * W:(y + 1) * W], f"luma row {y}")
                self.assertEqual(row[2 * 208:], b"\xee" * (512 - 2 * 208), f"row {y} tail")
            for y in range(H, 80):                            # MCU padding rows are written
                self.assertNotEqual(out[y * 512:y * 512 + 2 * W], b"\xee" * (2 * W))
            q.w32(UNIT + 0x14, 0x10000)                       # ISR: write back the status
            q.assertok(q.cmd("writeb 0x%x 0x10" % (UNIT + 0x1000)))
            self.assertEqual(q.r32(UNIT + 0x10), 0)
            self.assertEqual(q.r8(UNIT + 0x1000) & 0x10, 0)
            self.assertIn("IRQ lower 2", q.irqs)
            # encode mode: refused, no status
            _program(q, data, mode=1)
            q.assertok(q.cmd("clock_step 200000"))
            self.assertEqual(q.r32(UNIT + 0x10), 0)
            q.cmd("readl 0x%x" % (UNIT + 0x3000))           # undecoded offset
        finally:
            q.close()
        log = err.read_text(errors="replace")
        self.assertIn("unit 2 job 1 done: 200x72 (4:2:0", log)
        self.assertIn("REFUSED unit 2 mode is not a decode mode", log)
        self.assertIn("REFUSED unit 2 read outside the decoded register windows", log)

    def test_off_window_is_unmapped(self):
        """cp-jpeg is default on since E9605; cp-jpeg=off is the flag-off control."""
        err = Path(self.tmp.name) / "stderr.log"
        q = Qtest(cp.QBIN, self.machine(",cp-jpeg=off"), err)
        try:
            try:
                q.cmd("readl 0x%x" % (UNIT + 0x10))
            except RuntimeError:
                pass                                          # the catch-all may end QEMU
        finally:
            q.close()
        log = err.read_text(errors="replace")
        self.assertIn("UNMAPPED", log)
        self.assertNotIn("a6700-cpjpeg", log)


if __name__ == "__main__":
    unittest.main()
