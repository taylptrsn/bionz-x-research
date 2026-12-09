"""QEMU qtest/QMP verification for CXD90045 stateful clocks/resets, PMIC/SoC
reset, E0705 MMIO coverage, P2S Ch1 IMX284 sensor bank, sub-micro 256B + HDMI
cable reporting, and UHS-I U3 SD speed-class negotiation.
"""
from __future__ import annotations

import json
from pathlib import Path
import struct
import unittest

from src.a6400.sensor.imx284_p2s import (
    IMX284_CHIP_ID,
    P2sBurst,
    encode_p2s_frame,
)
from tests.test_qemu_emmc import NATIVE_AVAILABLE
from tests.test_qemu_media import (
    MMC0,
    SdHost,
    qtest_machine,
    sio3_exchange,
    submicro_crc,
    temporary_media,
)
from tools.research.qemu_boot_probe import QmpDisconnected, digest
from tools.research.qemu_media import create_sdhc_fat32_image, sd_blockdev, sd_event


@unittest.skipUnless(NATIVE_AVAILABLE, "Optional WSL/Linux sony-a6400 QEMU build absent")
class QemuPrerequisitesHardwareTests(unittest.TestCase):
    def test_e0705_remaining_mmio_windows_retire_cleanly(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a6400", "-d", "unimp") as (io, _):
                # GP-DMAC1 (0xF0103000)
                io.write(0xF0103030, 1)
                self.assertEqual(io.read(0xF0103030), 1)
                io.write(0xF0103110, 0x01000001)  # start auto-clears, busy bit 18 == 0
                self.assertEqual(io.read(0xF0103110) & ((1 << 18) | 1), 0)
                io.write(0xF0103008, 0x9)

                # emmc0 vendor wrapper (0xF0304100..0xF03044FC)
                io.write(0xF0304100, 7)
                io.write(0xF0304108, 0x0E010000)
                self.assertEqual(io.read(0xF0304108), 0x0E010000)
                self.assertEqual(io.read(0xF030410C), 0)
                io.write(0xF0304244, 0x8000)
                self.assertEqual(io.read(0xF0304244), 0x8000)

                # spi0, sircs, i2c0, tpu, combophy, pbl-aic0, dfe2, audioip+0x8000, cal-nor
                io.write(0xF2006000, 0x40)
                io.write(0xF2400000, 0x654C)
                io.write(0xF2400020, 0xA01)
                self.assertEqual(io.read(0xF2401010, "w") & 0x8000, 0)
                self.assertEqual(io.read(0xF2401014, "w") & 0x8000, 0)
                self.assertEqual(io.read(0xF2401000, "w"), 0)
                self.assertEqual(io.read(0xF2401020, "w"), 0)
                self.assertEqual(io.read(0xF2404010, "w"), 0)
                self.assertEqual(io.read(0xF2404110, "w"), 0)
                self.assertEqual(io.read(0xF2404210, "w"), 0)
                io.write(0xF2931100, 3)
                self.assertEqual(io.read(0xF29320C0), 0)
                io.write(0xF30A0000, 0x303)
                self.assertEqual(io.read(0xF30A0000), 0x303)
                io.write(0xF30A0004, 0x303)
                self.assertEqual(io.read(0xF30A0004), 0x303)
                io.write(0xF30A000C, 0x77FFF)
                self.assertEqual(io.read(0xF30A000C), 0x77FFF)
                io.write(0xF010318C, 0x1234)
                self.assertEqual(io.read(0xF010318C), 0x1234)
                io.write(0xF0103190, (1 << 18) | 0x41)
                self.assertEqual(io.read(0xF0103190), 0x40)
                io.write(0xF3203384, 0)
                io.write(0xF3215B00, 0)
                io.write(0xF3428000, 0x1000)
                self.assertEqual(io.read(0xF3428000), 0x1000)
                self.assertEqual(io.read(0xF6000000), 0)
                self.assertEqual(io.read(0xF6000010, "b"), 0)

            log_text = (root / "sony-a6400.log").read_text(errors="replace")
            self.assertNotIn(".unmodelled:", log_text)

    def test_stateful_clkrst_zma0_rc0_and_sa4_models(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a6400,clkrst-model=on") as (io, _):
                # clkrst3 0xF2900030/34/38 triplet (cxd900x0_pcie_powersave)
                io.write(0xF2900034, 0x11500000)
                self.assertEqual(io.read(0xF2900030), 0x11500000)
                io.write(0xF2900038, 0x01100000)
                self.assertEqual(io.read(0xF2900030), 0x10400000)
                self.assertEqual(io.read(0xF2900038), 0)
                io.write(0xF2900038, 0x10400000)
                self.assertEqual(io.read(0xF2900030) & 0x11500000, 0)

                # f2a0 triplet + CRCDC 0xF2A31000
                io.write(0xF2A00024, 0x0000000F)
                self.assertEqual(io.read(0xF2A00020), 0x0000000F)
                io.write(0xF2A00028, 0x00000005)
                self.assertEqual(io.read(0xF2A00020), 0x0000000A)
                self.assertEqual(io.read(0xF2A31190), 0x3F)
                io.write(0xF2A31030, 1)
                self.assertEqual(io.read(0xF2A31030) & 1, 0)

                # ZMA0 (0xF3500000) & RC0 (0xF3880000) PBL AIC/AIF semantics
                for base in (0xF3500000, 0xF3880000):
                    io.write(base + 0x0034, 0x101)
                    self.assertEqual(io.read(base + 0x0034) & 0x101, 0)
                    io.write(base + 0x1008, (1 << 24) | 0x1234)
                    self.assertEqual(io.read(base + 0x1008), 0x1234)
                    io.write(base + 0x1200, 0x10803)
                    self.assertEqual(io.read(base + 0x1200) & 1, 1)
                    io.write(base + 0x1204, 1 << 30)  # CH_STOP_ACK
                    self.assertEqual(io.read(base + 0x1204) >> 31, 0)
                    self.assertEqual(io.read(base + 0x1200) & 1, 0)

                # SA4 full DSP core at 0xF35D0000
                sa4_id = b"".join(
                    struct.pack("<I", io.read(0xF35D00F0 + 4 * k)) for k in range(4)
                )
                self.assertEqual(sa4_id, b"SA1_V1.0SA5_V1.0")
                io.write(0xF35D0000, 1)
                self.assertEqual(io.read(0xF35D0000), 1)

    def test_stateful_prc_stop_clears_run_bit_and_preserves_default_l0108(self):
        with temporary_media() as root:
            # Default L0108/E0761 baseline: +0x100=0 clears +0x110, but no stateful PRC timer runs
            with qtest_machine(root, "sony-a6400") as (io, _):
                io.write(0xF3040100, 1)
                io.write(0xF3040110, 1)
                io.step(500_000)
                self.assertEqual(io.read(0xF3040110), 1)
                io.write(0xF3040100, 0)
                self.assertEqual(io.read(0xF3040110), 0)

            # Opt-in clkrst-model=on: stateful Cxd90045Prc with completion timer + W1C IRQ status
            with qtest_machine(root, "sony-a6400,clkrst-model=on") as (io, _):
                io.write(0xF3040100, 1)
                io.write(0xF3040110, 1)
                self.assertEqual(io.read(0xF3040110), 1)
                io.write(0xF3040100, 0)
                self.assertEqual(io.read(0xF3040110), 0)
                io.write(0xF3040108, 0xA5A50001)
                self.assertEqual(io.read(0xF3040108), 0xA5A50001)
                io.write(0xF3040120, 0x00A00000)
                self.assertEqual(io.read(0xF3040120), 0x00A00000)
                io.write(0xF3040004, 0x5A5A)
                self.assertEqual(io.read(0xF3040004), 0)
                io.write(0xF3040284, (1 << 31) | (1 << 30))
                self.assertEqual(io.read(0xF3040284), 1 << 30)
                # Completion timer + W1C IRQ status
                io.write(0xF3040008, 0x6)
                io.write(0xF3040100, 1)
                io.write(0xF3040110, 1)
                io.step(500_000)
                self.assertEqual(io.read(0xF3040110), 0)
                self.assertEqual(io.read(0xF3040004), 0x2)
                io.write(0xF3040004, 0x2)
                self.assertEqual(io.read(0xF3040004), 0)

    def test_pmic_soc_warm_reset_and_sram_gpio_poweroff(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a6400,pmic-reset=on", "-no-shutdown") as (io, qmp):
                # Boot xrstreq=1 write (BIT(4) without BIT(0)) must NOT reset
                io.write(0xF2915044, 0x10)
                self.assertEqual(io.read(0xF2915040), 0x10)
                self.assertEqual([e for e in qmp.events if e.get("event") == "RESET"], [])

                # Warm reset (cxd900x0_reset writes 0x11) must emit QMP RESET
                io.write(0xF2915044, 0x11)
                io.step(10_000)
                qmp.request("query-status")
                self.assertTrue(
                    any(e.get("event") == "RESET" for e in qmp.events),
                    f"Expected RESET event in {qmp.events}",
                )

                # SRAM 0xFE020000 power-down sequence: DDR-A + DDR-B self-refresh
                io.write(0xF0104090, 0x1AE)
                self.assertEqual(io.read(0xF0104148) & 0x10, 0x10)
                io.write(0xF0105090, 0xEA)
                self.assertEqual(io.read(0xF0105148) & 0x10, 0x10)

                # Drive GPIO P10.5 high, clear XRSTREQ (0xF2915048=0x10), then
                # pull GPIO P10.5 low (0xF2910A48=0x20) -> guest SHUTDOWN
                io.write(0xF2910A04, 0x20)  # dir out
                io.write(0xF2910A44, 0x20)  # out high
                io.write(0xF2915048, 0x10)  # XRSTREQ_CLR arms power-off
                io.write(0xF2910A48, 0x20)  # P10.5 low -> cuts rails
                io.step(10_000)
                try:
                    qmp.request("query-status")
                except QmpDisconnected:
                    pass
                self.assertTrue(
                    any(e.get("event") == "SHUTDOWN" for e in qmp.events),
                    f"Expected SHUTDOWN event in {qmp.events}",
                )

    def test_p2s_ch1_imx284_recognizer_and_submicro_256b_hdmi(self):
        with temporary_media() as root:
            fixture = root / "micro.bin"
            slot_a = submicro_crc(bytes([0x20]) + bytes(27) + bytes([0x01, 0x02]) + bytes(98))
            slot_c = submicro_crc(bytes([0x60]) + bytes(127))
            slot_b = submicro_crc(
                struct.pack("<BBH", 0x30, 0, 8) + b"\x03\x04\x00\x00\x00\x00\x00\x03" + bytes(116)
            )
            fixture.write_bytes(slot_a + slot_c + slot_b)

            machine = f"sony-a6400,hdmi-cec=on,submicro-lens-power=on,submicro-frames={fixture}"
            with qtest_machine(root, machine) as (io, qmp):
                # 1. Verify 256-byte Mode 1 SPI poll (tx[0]=0x21, tx[128]=0x61)
                tx256 = (b"\x21" + bytes(127)) + (b"\x61" + bytes(127))
                rx256 = sio3_exchange(io, tx256)
                self.assertEqual(rx256[0], 0x20)
                self.assertEqual(rx256[128], 0x60)  # Slot C returned, not 0x30!
                # HDMI plugged by default with hdmi-cec=on -> Slot A[29] bit 6 == 1
                self.assertEqual(rx256[29] & 0x40, 0x40)
                self.assertEqual(rx256[:128], submicro_crc(rx256[:128]))
                self.assertEqual(io.read(0xF292C160), 1)
                self.assertEqual(io.read(0xF2A40000 + 0x3004 * 4) & 0xF3, 0xF3)
                self.assertEqual(io.read(0xF2A40000 + 0x0108 * 4) & 0x02, 0x02)
                self.assertEqual(io.read(0xF2A40000 + 0x0101 * 4) & 0x80, 0x80)

                # Unplug HDMI via QMP -> Slot A[29] bit 6 & oLWAITSTAT clear
                qmp.request(
                    "qom-set",
                    {
                        "path": "/machine/cxd90045-hdmi-cec",
                        "property": "hdmi-plugged",
                        "value": False,
                    },
                )
                rx_unplug = sio3_exchange(io, b"\x21" + bytes(127))
                self.assertEqual(rx_unplug[29] & 0x40, 0)
                self.assertEqual(io.read(0xF292C160), 0)

                # 2. Verify P2S Ch 1 (0xFC088000) IMX284 mode-table recognizer
                p2s_payload = encode_p2s_frame([
                    P2sBurst(IMX284_CHIP_ID, 0x0000, bytes([0x04, 0x04, 0x00])),
                    P2sBurst(IMX284_CHIP_ID, 0x0007, bytes([0x8F, 0x03])),
                    P2sBurst(IMX284_CHIP_ID, 0x000A, bytes([0x6A, 0x00, 0x6C, 0x04])),
                    P2sBurst(IMX284_CHIP_ID, 0x000F, bytes([0x30])),
                    P2sBurst(IMX284_CHIP_ID, 0x0017, bytes([0x1A])),
                    P2sBurst(IMX284_CHIP_ID, 0x00B3, bytes([0x90])),
                    P2sBurst(IMX284_CHIP_ID, 0x0420, bytes([0x7E, 0x00])),
                    P2sBurst(IMX284_CHIP_ID, 0x0803, bytes([0x80])),
                    P2sBurst(IMX284_CHIP_ID, 0x0924, bytes([0x00])),
                ])
                for slot_idx, b in enumerate(p2s_payload):
                    io.write(0xFC088340 + 4 * slot_idx, b)
                io.write(0xFC088E00, 1)
                io.write(0xFC088F08, 1)  # Ch 1 START
                io.step(100_000)
                self.assertEqual(io.read(0xFC088F08) & 1, 0)
                self.assertEqual(io.read(0xFC088F04) & 1, 1)
                self.assertEqual(
                    qmp.request(
                        "qom-get",
                        {"path": "/machine/cxd90014-p2s-ch1", "property": "imx284-active-col"},
                    ),
                    0,
                )
                self.assertEqual(
                    qmp.request(
                        "qom-get",
                        {"path": "/machine/cxd90014-p2s-ch1", "property": "imx284-mode"},
                    ),
                    "still_full_6000x4000_14bit",
                )
                self.assertTrue(
                    qmp.request(
                        "qom-get",
                        {"path": "/machine/cxd90014-p2s-ch1", "property": "imx284-streaming"},
                    )
                )
                self.assertEqual(
                    qmp.request(
                        "qom-get",
                        {"path": "/machine/cxd90014-p2s-ch1", "property": "imx284-pgc"},
                    ),
                    0x038F,
                )

    def test_uhs_u3_sd_voltage_switch_tuning_and_ssr_speed_class(self):
        with temporary_media() as root:
            card = root / "uhs_4g.img"
            create_sdhc_fat32_image(card, size_gib=4)
            node = sd_blockdev(card, digest(card), root / "inputs", root / "run")
            with qtest_machine(
                root,
                "sony-a6400,sd-uhs-u3=on",
                "-drive",
                "if=none,id=a6400-sd",
                "-blockdev",
                json.dumps(node),
            ) as (io, qmp):
                sd = SdHost(io, MMC0)
                sd.enable()
                sd_event(qmp, "insert")
                io.step(1_000_000)
                sd.command(0, 0, 0)
                self.assertEqual(sd.command(8, 0x1AA, 0x1A), 0x1AA)
                # ACMD41 with HCS (bit 30) + XPC (bit 28) + S18R (bit 24)
                sd.command(55, 0, 0x1A)
                ocr = sd.command(41, 0x51FF8000, 2)
                self.assertEqual(ocr & 0xC1000000, 0xC1000000)  # BUSY | CCS | S18A

                # CMD11 1.8V switch -> DAT[3:0] drops to 0x0, then rises to 0xF on V18_ENA
                sd.command(11, 0, 0x1A)
                self.assertEqual((sd.read(0x24) >> 20) & 0xF, 0x0)
                sd.write(0x3E, 0x0008, "w")  # SDHC_HOSTCTL2 V18_ENA
                self.assertEqual(sd.read(0x3E, "w") & 0x0008, 0x0008)
                self.assertEqual((sd.read(0x24) >> 20) & 0xF, 0xF)

                sd.command(2, 0, 9)
                rca = sd.command(3, 0, 0x1A) & 0xFFFF0000
                sd.command(7, rca, 0x1B)

                # CMD19 UHS-I tuning sets SAMPLING_CLKSEL (0x80), clears EXECUTE_TUNING (0x40),
                # and raises SDHC_NIS_RBUFRDY (0x20) without stranding card state
                sd.write(0x3E, 0x0008 | 0x00C0, "w")
                sd.write(0x30, 0xFFFFFFFF)
                sd.write(0x04, 64)
                sd.write(0x08, 0)
                sd.write(0x0C, ((19 << 8) | 0x3A) << 16 | 0x10)
                io.step(200_000)
                self.assertEqual(sd.read(0x3E, "w") & 0x00C0, 0x0080)
                self.assertEqual(sd.read(0x30) & 0x0020, 0x0020)

                # ACMD13 64-byte SD_STATUS (SSR): Class 10 (0x04) + UHS Grade 3 (0x39)
                sd.command(55, rca, 0x1A)
                sd.write(0x30, 0xFFFFFFFF)
                sd.write(0x04, 64)
                sd.write(0x08, 0)
                sd.write(0x0C, ((13 << 8) | 0x3A) << 16 | 0x10)
                io.step(200_000)
                ssr = b"".join(struct.pack("<I", sd.read(0x20)) for _ in range(16))
                self.assertEqual(ssr[8], 0x04)         # SPEED_CLASS = Class 10
                self.assertEqual(ssr[14] >> 4, 3)      # UHS_SPEED_GRADE = U3 (30 MB/s -> 0xF0 > 0x78)

    def test_zma_jpeg_decode_encode_rc0_vph_and_craw2_still_capture(self):
        import os
        from project_paths import PROJECT_ROOT

        env_sidecar = os.environ.get("A6400_ZMA1_STARTUP_SIDECAR")
        candidates = [
            Path(env_sidecar) if env_sidecar else None,
            PROJECT_ROOT / "firmware/extracted_a6400a_v101/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/sa_zima_startup_zma1.bin",
            PROJECT_ROOT / "firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/sa_zima_startup_zma1.bin",
        ]
        sidecar = next((p for p in candidates if p is not None and p.is_file()), candidates[1])
        if not sidecar.is_file():
            self.skipTest(f"Optional ZMA1 startup sidecar absent: {sidecar}")

        def build_minimal_422_color_jpeg() -> bytes:
            """Construct a pure-Python 32x16 4:2:2 baseline JPEG (left=red, right=cyan)."""
            # Standard Annex K DHT tables
            dc0_bits = bytes([0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0])
            dc0_val = bytes(range(12))
            dc1_bits = bytes([0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0])
            dc1_val = bytes(range(12))
            ac_bits = bytes([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
            ac_val = bytes([0x00])  # EOB = single '0' bit for flat DC-only blocks!

            dqt = b"\xff\xdb\x00\x84\x00" + bytes([8] * 64) + b"\x01" + bytes([8] * 64)
            sof0 = struct.pack(">2sHBHHB", b"\xff\xc0", 17, 8, 16, 32, 3) + bytes([
                1, 0x21, 0,  # Y: H=2, V=1 (4:2:2), QT=0
                2, 0x11, 1,  # Cb: H=1, V=1, QT=1
                3, 0x11, 1,  # Cr: H=1, V=1, QT=1
            ])

            def dht_seg(tc_th: int, bits16: bytes, vals: bytes) -> bytes:
                ln = 2 + 1 + 16 + len(vals)
                return struct.pack(">2sHB", b"\xff\xc4", ln, tc_th) + bits16 + vals

            dht = (
                dht_seg(0x00, dc0_bits, dc0_val)
                + dht_seg(0x01, dc1_bits, dc1_val)
                + dht_seg(0x10, ac_bits, ac_val)
                + dht_seg(0x11, ac_bits, ac_val)
            )
            sos = struct.pack(">2sHB", b"\xff\xda", 12, 3) + bytes([
                1, 0x00, 2, 0x11, 3, 0x11, 0, 63, 0,
            ])

            # Encode 4 MCUs (width=32 -> 2 MCUs across, height=16 -> 2 MCUs down):
            # MCU(x=0): Red (Y~82 -> dc=-6, Cb~90 -> dc=-5, Cr~240 -> dc=+14)
            # MCU(x=1): Cyan (Y~178 -> dc=+6, Cb~166 -> dc=+5, Cr~16 -> dc=-14)
            def build_huff_codes(bits16: bytes, vals: bytes):
                codes = {}
                code = 0
                k = 0
                for length in range(1, 17):
                    for _ in range(bits16[length - 1]):
                        codes[vals[k]] = (code, length)
                        code += 1
                        k += 1
                    code <<= 1
                return codes

            c_dc0 = build_huff_codes(dc0_bits, dc0_val)
            c_dc1 = build_huff_codes(dc1_bits, dc1_val)

            bitstream = []

            def put_bits(val: int, n: int):
                for shift in range(n - 1, -1, -1):
                    bitstream.append((val >> shift) & 1)

            def put_dc_block(target_dc: int, pred: list[int], idx: int, tbl: dict):
                diff = target_dc - pred[idx]
                pred[idx] = target_dc
                if diff == 0:
                    c, ln = tbl[0]
                    put_bits(c, ln)
                else:
                    a = abs(diff)
                    cat = a.bit_length()
                    mag = diff if diff > 0 else (diff + (1 << cat) - 1)
                    c, ln = tbl[cat]
                    put_bits(c, ln)
                    put_bits(mag, cat)
                put_bits(0, 1)  # AC EOB ('0')

            pred = [0, 0, 0]
            for _my in range(2):
                # In 2D DCT, F[0,0] = 8 * (pixel - 128); with Q[0] = 8, quantized dc = (pixel - 128)!
                # Left MCU (Red: Y=82 -> dc=-46, Cb=90 -> dc=-38, Cr=240 -> dc=+112)
                put_dc_block(-46, pred, 0, c_dc0)
                put_dc_block(-46, pred, 0, c_dc0)
                put_dc_block(-38, pred, 1, c_dc1)
                put_dc_block(112, pred, 2, c_dc1)
                # Right MCU (Cyan: Y=178 -> dc=+50, Cb=166 -> dc=+38, Cr=16 -> dc=-112)
                put_dc_block(50, pred, 0, c_dc0)
                put_dc_block(50, pred, 0, c_dc0)
                put_dc_block(38, pred, 1, c_dc1)
                put_dc_block(-112, pred, 2, c_dc1)

            while len(bitstream) % 8:
                bitstream.append(1)
            ecs = bytearray()
            for i in range(0, len(bitstream), 8):
                b = 0
                for bit in bitstream[i : i + 8]:
                    b = (b << 1) | bit
                ecs.append(b)
                if b == 0xFF:
                    ecs.append(0x00)
            return b"\xff\xd8" + dqt + sof0 + dht + sos + bytes(ecs) + b"\xff\xd9"

        jpg_bytes = build_minimal_422_color_jpeg()
        sof0_idx = jpg_bytes.index(b"\xff\xc0")
        self.assertEqual(jpg_bytes[sof0_idx + 11], 0x21)

        with temporary_media() as root:
            with qtest_machine(
                root,
                "sony-a6400,liveview-source=bars,still-capture=on",
                "-global",
                "cxd90014-sa.zma1-jpeg-decode=on",
            ) as (io, qmp):
                io.write(0xF3440028, 0x111)       # VPH clock on
                io.write(0xF3440140, 0x30000000)  # panel stage active
                io.write(0xF3440144, 0x01000231)  # YUV layer on

                zma1_prog = sidecar.read_bytes()[0x200 : 0x200 + 2692]

                prog_pa = 0x20200000
                src_jpg_pa = 0x18000000
                dec_yc_pa = 0x2BD5B800
                disp_yc_pa = 0x3C000000
                desc_pa = 0x15EF8000
                rpt_pa = 0x15EF8400
                io.write_memory(prog_pa, zma1_prog)
                io.write_memory(src_jpg_pa, jpg_bytes)

                # Boot ZMA1 (0xF34B0000)
                io.write(0xF34B0000, 1)
                io.write(0xF34B0008, 0x80000000)
                io.write(0xF34B0030, prog_pa)
                io.write(0xF34B0108, 0x80)
                io.write(0xF34B0004, 1)
                io.step(200_000)
                self.assertEqual(io.read(0xF34B0104), 0x80)
                io.write(0xF34B0104, 0x80)
                io.write(0xF34B0108, 0xFF)

                # Submit DGI JPEG Decode (op = 0x11 -> 0x01001100) into 320x240 UYVY
                desc = bytearray(0x180)
                struct.pack_into("<I", desc, 0x0C, (16 << 16) | 32)
                struct.pack_into("<I", desc, 0x18, 320)
                struct.pack_into("<I", desc, 0x1C, 240)
                struct.pack_into("<I", desc, 0x20, 320)
                struct.pack_into("<I", desc, 0x34, src_jpg_pa)
                struct.pack_into("<I", desc, 0x38, len(jpg_bytes))
                struct.pack_into("<I", desc, 0x44, dec_yc_pa)
                struct.pack_into("<I", desc, 0x5C, rpt_pa)
                io.write_memory(desc_pa, bytes(desc))
                io.write(0xF34B0110, 0x01001100)
                io.write(0xF34B0114, desc_pa)
                io.write(0xF34B000C, 1)
                io.step(200_000)
                self.assertEqual(io.read(rpt_pa + 4), 1)
                self.assertEqual(io.read(0xF34B0104), 1)
                io.write(0xF34B0104, 1)

                # Copy/resize via RC0 AIF (0xF3881000): ch0 DRAM-READ -> ch3 DRAM-WRITE
                io.write(0xF3881220, dec_yc_pa)
                io.write(0xF3881224, 320 * 2)
                io.write(0xF3881228, 0)
                io.write(0xF388122C, 240 - 1)
                io.write(0xF38813A0, disp_yc_pa)
                io.write(0xF38813A4, 320 * 2)
                io.write(0xF38813A8, 0)
                io.write(0xF38813AC, 240 - 1)
                io.write(0xF3881200, 0x801)
                io.write(0xF3881380, 0x001)
                io.step(3_000_000)
                self.assertEqual(io.read(0xF3881000) & 0x1001, 0x1001)

                # Scan out PA 0x3C000000 on VPH ch51 in packed UYVY mode
                io.write(0xF3441220, disp_yc_pa)
                io.write(0xF3441224, 320 * 2)
                io.write(0xF3441228, 0)
                io.write(0xF344122C, 240 - 1)
                io.write(0xF3441420, (240 << 16) | 320)
                io.step(20_000_000)
                play_ppm = root / "play.ppm"
                qmp.request(
                    "screendump", {"filename": str(play_ppm), "device": "vph", "head": 0}
                )
                ppm_raw = play_ppm.read_bytes()
                _, _, _, pixels = ppm_raw.split(b"\n", 3)
                # Left half (x=100, y=240 on 640x480) must be bright RED (R > 180, B < 60)
                off_l = (240 * 640 + 100) * 3
                r_l, g_l, b_l = pixels[off_l : off_l + 3]
                self.assertGreater(r_l, 180, f"Expected red left half, got {(r_l, g_l, b_l)}")
                self.assertLess(b_l, 60)
                # Right half (x=540, y=240) must be bright CYAN (R < 60, G > 180, B > 180)
                off_r = (240 * 640 + 540) * 3
                r_r, g_r, b_r = pixels[off_r : off_r + 3]
                self.assertLess(r_r, 60, f"Expected cyan right half, got {(r_r, g_r, b_r)}")
                self.assertGreater(g_r, 180)
                self.assertGreater(b_r, 180)

                # Test DGI JPEG Encode (op = 0x14 -> 0x02001400) + decode roundtrip!
                enc_desc_pa = 0x15EF8800
                enc_rpt_pa = 0x15EF8C00
                enc_out_pa = 0x19000000
                enc_desc = bytearray(0x180)
                struct.pack_into("<I", enc_desc, 0x04, 0x10)
                struct.pack_into("<I", enc_desc, 0x08, 4)
                struct.pack_into("<I", enc_desc, 0x0C, 4)
                struct.pack_into("<I", enc_desc, 0x18, 320)
                struct.pack_into("<I", enc_desc, 0x1C, 240)
                struct.pack_into("<I", enc_desc, 0x20, 320)
                struct.pack_into("<I", enc_desc, 0x34, disp_yc_pa)
                struct.pack_into("<I", enc_desc, 0x5C, enc_rpt_pa)
                for w in range(16):
                    struct.pack_into("<I", enc_desc, 0x80 + 4 * w, 0x08080808)
                    struct.pack_into("<I", enc_desc, 0xC0 + 4 * w, 0x08080808)
                struct.pack_into("<I", enc_desc, 0x110, 1)
                struct.pack_into("<I", enc_desc, 0x118, enc_out_pa)
                struct.pack_into("<II", enc_desc, 0x120, 0x40000 | 1, enc_out_pa)
                io.write_memory(enc_desc_pa, bytes(enc_desc))
                io.write(0xF34B0110, 0x02001400)
                io.write(0xF34B0114, enc_desc_pa)
                io.write(0xF34B000C, 1)
                io.step(200_000)
                self.assertEqual(io.read(enc_rpt_pa + 4), 1)
                reported_len = io.read(enc_rpt_pa + 8)
                self.assertGreater(reported_len, 64)
                ecs_data = io.read_memory(enc_out_pa, reported_len)
                self.assertEqual(ecs_data[-2:], b"\xff\xd9")

                # Test ZMA1 Source-C (0x210/0x214, kick +0x00C=2, factor[2] +0x204)
                # via tanz_ready (0x1800) + tanz_sort (0x1A00) on Source C
                tanz_ready_pa = 0x15EF8D00
                tanz_sort_pa = 0x15EF9000
                tanz_rpt_pa = 0x15EF9400
                tanz_out_pa = 0x19200000
                tanz_ready = bytearray(0x180)
                struct.pack_into("<I", tanz_ready, 0x18, 20)  # 320 px (20 * 16)
                struct.pack_into("<I", tanz_ready, 0x1C, 240)
                struct.pack_into("<I", tanz_ready, 0x20, 20)
                struct.pack_into("<I", tanz_ready, 0x34, disp_yc_pa)
                struct.pack_into("<I", tanz_ready, 0x5C, tanz_rpt_pa)
                for w in range(16):
                    struct.pack_into("<I", tanz_ready, 0x80 + 4 * w, 0x08080808)
                    struct.pack_into("<I", tanz_ready, 0xC0 + 4 * w, 0x08080808)
                io.write_memory(tanz_ready_pa, bytes(tanz_ready))
                io.write(0xF34B0104, 0xFF)
                io.write(0xF34B0110, 0x01001800)
                io.write(0xF34B0114, tanz_ready_pa)
                io.write(0xF34B000C, 1)
                io.step(200_000)
                self.assertEqual(io.read(0xF34B0104) & 1, 1)
                io.write(0xF34B0104, 1)

                tanz_sort = bytearray(0x200)
                struct.pack_into("<I", tanz_sort, 0x10, tanz_out_pa)
                struct.pack_into("<I", tanz_sort, 0x14, 0x40000)
                struct.pack_into("<I", tanz_sort, 0x24, tanz_rpt_pa)
                struct.pack_into("<I", tanz_sort, 0x28, 1)
                struct.pack_into("<II", tanz_sort, 0x34, 0x40000 | 1, tanz_out_pa)
                io.write_memory(tanz_sort_pa, bytes(tanz_sort))
                io.write(0xF34B0204, 0xFF)
                io.write(0xF34B0208, 0xFF)
                io.write(0xF34B0214, tanz_sort_pa)
                io.write(0xF34B0210, 0x01001A00)
                io.write(0xF34B000C, 0x00000002)
                io.step(200_000)
                self.assertEqual(io.read(0xF34B0204) & 1, 1)
                self.assertEqual(io.read(tanz_rpt_pa + 4), 1)
                self.assertGreater(io.read(tanz_rpt_pa + 8), 64)
                io.write(0xF34B0204, 1)
                self.assertEqual(io.read(0xF34B0204) & 1, 0)

                # Test active 0xF3030000 IDT/RCRAW CompressRaw + CAIF link
                craw_pa = 0x1A000000
                io.write(0xF3030108, 0xFF)
                io.write(0xF3030110, 0x00040000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF3030104) & 1, 1)
                self.assertEqual(io.read(0xF3030120), 0x00040000)
                io.write(0xF3030104, 1)

                io.write(0xF3031180, craw_pa)
                io.write(0xF3030110, 0x00060000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF30313F0), 24_000_000)
                self.assertEqual(io.read(0xF3030104) & 1, 1)
                blk0 = io.read_memory(craw_pa, 16)
                self.assertNotEqual(blk0, bytes(16))
                io.write(0xF3030104, 1)

                # Verify 0xF3030000 CompressRaw writes cRAW2 blocks into pure physical DDR-B
                # (0x80000000..0xBF800000) with no VA-alias rewrite, checks first + last rows,
                # and fails closed (0x13F0 == 0, no completion bit) for an overflow destination
                # (0xBF000000 + 24_000_000 B) and an unmapped destination (0x60000000).
                ddrb_pa = 0x88000000
                io.write(0xF3031180, ddrb_pa)
                io.write(0xF3030110, 0x00060000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF30313F0), 24_000_000)
                self.assertEqual(io.read(0xF3030104) & 1, 1)
                self.assertNotEqual(io.read_memory(ddrb_pa, 16), bytes(16))
                self.assertNotEqual(io.read_memory(ddrb_pa + 3999 * 6000, 16), bytes(16))
                io.write(0xF3030104, 1)

                upper_pa = 0xA9800000
                alias_pa = 0x89800000
                io.write(0xF3031180, upper_pa)
                io.write(0xF3030110, 0x00060000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF30313F0), 24_000_000)
                self.assertEqual(io.read(0xF3030104) & 1, 1)
                self.assertNotEqual(io.read_memory(upper_pa, 16), bytes(16))
                self.assertNotEqual(io.read_memory(upper_pa + 3999 * 6000, 16), bytes(16))
                self.assertEqual(io.read_memory(alias_pa, 16), bytes(16))
                self.assertEqual(io.read_memory(alias_pa + 3999 * 6000, 16), bytes(16))
                io.write(0xF3030104, 1)

                # 0xBF000000 + 24_000_000 B crosses 0xBF800000: reject, do not truncate or alias.
                io.write(0xF3031180, 0xBF000000)
                io.write(0xF3031164, 0xBF000000)
                io.write(0xF3030110, 0x00060000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF30313F0), 0)
                self.assertEqual(io.read(0xF3030104) & 1, 0)

                io.write(0xF3031180, 0x60000000)
                io.write(0xF3031164, 0x60000000)
                io.write(0xF3030110, 0x00060000)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF30313F0), 0)
                self.assertEqual(io.read(0xF3030104) & 1, 0)

                # Face Detection SA commands + async bank-1 slot completion + ch-B
                io.write(0xF3030110, 0x00040001)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF3030104) & 0xFF, 0x02)
                self.assertEqual(io.read(0xF3030120), 0x00040001)
                io.write(0xF3030104, 0x02)

                io.write(0xF3030148, 0xFF)
                io.write(0xF30313F8, 0x12345678)
                io.write(0xF3030110, 0x00050004)
                io.write(0xF303000C, 1)
                self.assertEqual(io.read(0xF3030104) & 0xFF, 0x04)
                io.write(0xF3030104, 0x04)
                io.step(1_000_000)
                self.assertEqual(io.read(0xF3030144) & 0xFF, 0x04)
                self.assertEqual(io.read(0xF30313F8), 0x12345678)
                io.write(0xF3030144, 0x04)

                io.write(0xF3030150, 0x00050005)
                io.write(0xF303000C, 1 << 16)
                self.assertEqual(io.read(0xF3030104) & 0xFF, 0x05)
                self.assertEqual(io.read(0xF3030164), 0x00050005)
                io.write(0xF3030104, 0x05)

                # IDT 4 KiB scratchpad SRAM (0x1000..0x1FFF, e.g. SMOD +0x1154..0x115C)
                # reads back written values, while control words in 0x0000..0x0FFF
                # preserve the E0702 self-clearing zero contract.
                io.write(0xF3031154, 0xA1B2C3D4)
                io.write(0xF3031158, 0x00000011)
                io.write(0xF303115C, 0x00000022)
                io.write(0xF3030030, 0xDEADBEEF)
                self.assertEqual(io.read(0xF3031154), 0xA1B2C3D4)
                self.assertEqual(io.read(0xF3031158), 0x00000011)
                self.assertEqual(io.read(0xF303115C), 0x00000022)
                self.assertEqual(io.read(0xF3030030), 0)

                # P7.15 rising edge enqueues (3,0), (3,2), and (3,10) in order.
                # (3,0) goes out as 24 B: caif-frame-pad is on by default (E0821).
                io.write(0xF2910704, 1 << 15)
                io.write(0xF2910744, 1 << 15)
                io.write(0xF2910748, 1 << 15)
                for idx, (exp_cat, exp_sub, exp_len) in enumerate((
                    (3, 0, 0x18),
                    (3, 2, 0x60),
                    (3, 10, 0x0A),
                )):
                    if idx == 2:
                        io.step(500_000)
                        self.assertEqual((io.read(0xF2910210) >> 5) & 1, 0)
                        io.step(2_000_000)
                    else:
                        io.step(2_500_000)
                    self.assertEqual((io.read(0xF2910210) >> 5) & 1, 1)
                    hdr8 = sio3_exchange(io, bytes(8))
                    self.assertEqual(
                        hdr8,
                        bytes([0x00, exp_cat, exp_sub, 0x00, exp_len, 0x00, 0x00, 0x00]),
                    )
                    _ = sio3_exchange(io, bytes((exp_len + 3) & ~3))
                self.assertEqual((io.read(0xF2910210) >> 5) & 1, 0)
                # After 3 CAIF messages (0->1->0->1), SM_STROBE (P0.8) stays asserted (=1) and
                # advancing 50 ms lets submicro_tick defer without clobbering SM_REQ.
                strobe_before = (io.read(0xF2910010) >> 8) & 1
                self.assertEqual(strobe_before, 1)
                io.step(55_000_000)
                self.assertEqual((io.read(0xF2910210) >> 5) & 1, 0)

                # Test real av-cam raw-ECS op=0x1100 descriptor (+0x04 offset, +0x18 width/16, +0x80/+0xC0 QTables)
                # using the Annex-K ECS produced by op=0x1B above (320x240, dri=4, Q=8).
                raw_pa = 0x1B000000
                raw_off = 3
                raw_dec_pa = 0x2C000000
                raw_desc_pa = 0x15EF9000
                raw_rpt_pa = 0x15EF9400
                io.write_memory(raw_pa, (b"\x00" * raw_off) + ecs_data)
                raw_desc = bytearray(0x180)
                struct.pack_into("<I", raw_desc, 0x04, raw_off)
                struct.pack_into("<I", raw_desc, 0x0C, 4)
                struct.pack_into("<I", raw_desc, 0x18, 320 // 16)
                struct.pack_into("<I", raw_desc, 0x1C, 240)
                struct.pack_into("<I", raw_desc, 0x20, 320)
                struct.pack_into("<I", raw_desc, 0x34, raw_pa)
                struct.pack_into("<I", raw_desc, 0x38, raw_off + len(ecs_data))
                struct.pack_into("<I", raw_desc, 0x44, raw_dec_pa)
                struct.pack_into("<I", raw_desc, 0x5C, raw_rpt_pa)
                for w in range(16):
                    struct.pack_into("<I", raw_desc, 0x80 + 4 * w, 0x08080808)
                    struct.pack_into("<I", raw_desc, 0xC0 + 4 * w, 0x08080808)
                io.write_memory(raw_desc_pa, bytes(raw_desc))
                io.write(0xF34B0104, 1)
                io.write(0xF34B0110, 0x01001100)
                io.write(0xF34B0114, raw_desc_pa)
                io.write(0xF34B000C, 1)
                io.step(200_000)
                self.assertEqual(io.read(raw_rpt_pa + 4), 1)
                off_l_uyvy = (120 * 320 + 40) * 2
                off_r_uyvy = (120 * 320 + 280) * 2
                px_l = io.read_memory(raw_dec_pa + off_l_uyvy, 4)
                px_r = io.read_memory(raw_dec_pa + off_r_uyvy, 4)
                self.assertGreater(px_l[2], 200)
                self.assertLess(px_l[0], 110)
                self.assertLess(px_r[2], 60)
                self.assertGreater(px_r[0], 140)

                # Test 2D sub-rectangle op=0x1300 neutral fill (width < pitch, dst > ext_base)
                fill_ext_pa = 0x2D000000
                fill_dst_pa = fill_ext_pa + 0x100
                fill_desc_pa = 0x15EF9800
                fill_rpt_pa = 0x15EF9C00
                io.write_memory(fill_ext_pa, b"\xaa" * 0x2000)
                fill_desc = bytearray(0x180)
                struct.pack_into("<I", fill_desc, 0x18, 16)
                struct.pack_into("<I", fill_desc, 0x1C, 4)
                struct.pack_into("<I", fill_desc, 0x20, 64)
                struct.pack_into("<I", fill_desc, 0x44, fill_dst_pa)
                struct.pack_into("<I", fill_desc, 0x5C, fill_rpt_pa)
                struct.pack_into("<I", fill_desc, 0x68, 0x00800080)
                struct.pack_into("<I", fill_desc, 0x110, 1)
                struct.pack_into("<I", fill_desc, 0x118, fill_ext_pa)
                struct.pack_into("<II", fill_desc, 0x120, 0x2000 | 1, fill_ext_pa)
                io.write_memory(fill_desc_pa, bytes(fill_desc))
                io.write(0xF34B0104, 1)
                io.write(0xF34B0110, 0x01001300)
                io.write(0xF34B0114, fill_desc_pa)
                io.write(0xF34B000C, 1)
                io.step(200_000)
                self.assertEqual(io.read(fill_rpt_pa + 4), 1)
                self.assertEqual(io.read_memory(fill_dst_pa, 8), b"\x80\x00\x80\x00" * 2)
                self.assertEqual(io.read_memory(fill_dst_pa + 32, 4), b"\xaa" * 4)
                self.assertEqual(io.read_memory(fill_dst_pa + 64 * 2, 4), b"\x80\x00\x80\x00")

    def test_imola_movie_codec_hle_boot_mailbox_and_subword_mmio(self):
        with temporary_media() as root:
            # Default baseline: movie-codec-hle is off
            with qtest_machine(root, "sony-a6400") as (io, _):
                io.write(0xF4004204, 0x1F0)
                io.write(0xF4000080, 0)
                io.step(600_000)
                self.assertEqual(io.read(0xF4004030), 0)

            with qtest_machine(root, "sony-a6400,movie-codec-hle=on") as (io, _):
                # Sub-word MMIO write/read on IMOLA host bank (irq_mask 0x1F0)
                io.write(0xF4004204, 0x01F0, "w")
                self.assertEqual(io.read(0xF4004204, "w"), 0x01F0)
                self.assertEqual(io.read(0xF4004206, "w"), 0)

                # Release VCD reset -> boot_done sets bit 31 and slot 0 IRQ status
                io.write(0xF4000080, 0)
                io.step(600_000)
                self.assertEqual(io.read(0xF4004200) & 0x10, 0x10)
                self.assertEqual(io.read(0xF4004030), 0x80000000)
                # Reading +0x4030 clears slot 0 IRQ status bit 4
                self.assertEqual(io.read(0xF4004200) & 0x10, 0)

                # Configure command/result ring in DRAM1 and test op=0x0F (CreateCh) & op=0x0D (Init)
                pkt_base_pa = 0x81D80000
                cmd_slot_pa = 0x81D81000
                res_slot_pa = 0x81D82000
                hdr = bytearray(0x40)
                struct.pack_into("<II", hdr, 0x18, cmd_slot_pa, res_slot_pa)
                io.write_memory(pkt_base_pa + 0xC0, bytes(hdr))
                io.write(0xF4000090, pkt_base_pa)

                # op=0x0F ImolaCreateCh
                cmd = bytearray(64)
                cmd[1] = 0x0F
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                ack = io.read(0xF4004020)
                self.assertNotEqual((ack >> 16) & 0xFF, 0)
                self.assertEqual(ack & 0xFFFF, 0)

                # op=0x0D -> queues IMOLA_INIT_DONE (type 0x0E) into result ring
                cmd[1] = 0x0D
                cmd[3] = 0x42
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                io.step(300_000)
                self.assertEqual(io.read(0xF4004030), 0x20000000)
                res_pkt = io.read_memory(res_slot_pa, 4)
                self.assertEqual(res_pkt, bytes([0, 0x0D, 0x0E, 0x42]))

                # VCD register bank read-back & polled-zero status registers
                io.write(0xF3850010, 0xCAFEBABE)
                self.assertEqual(io.read(0xF3850010), 0xCAFEBABE)
                io.write(0xF3850700, 0xFFFFFFFF)
                io.write(0xF38507C8, 0xFFFFFFFF)
                self.assertEqual(io.read(0xF3850700), 0)
                self.assertEqual(io.read(0xF38507C8), 0)

    def test_imola_enc_frame_avcc_es_and_aug_descriptors(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a6400,movie-codec-hle=on") as (io, _):
                io.write(0xF4004204, 0x1F0)
                io.write(0xF4000080, 0)
                io.step(600_000)
                self.assertEqual(io.read(0xF4004030), 0x80000000)

                pkt_base_pa = 0x81D80000
                cmd_slot_pa = 0x81D81000
                res_slot_pa = 0x81D82000
                es_base_pa = 0xB3800000
                aug_nv_pa = 0x81D90000
                aug_vcl_pa = 0x81D90100

                hdr = bytearray(0x40)
                struct.pack_into("<II", hdr, 0x18, cmd_slot_pa, res_slot_pa)
                io.write_memory(pkt_base_pa + 0xC0, bytes(hdr))
                io.write(0xF4000090, pkt_base_pa)

                # op=0x0F ImolaCreateCh with w8/w9 ES buffer
                cmd = bytearray(64)
                cmd[1] = 0x0F
                struct.pack_into("<II", cmd, 40, es_base_pa, 0x06400000)
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                ch_id = (io.read(0xF4004020) >> 16) & 0xFF
                self.assertNotEqual(ch_id, 0)

                # op=0x1E ENC_START with seq_id = cmd[5] = 0x2A
                cmd = bytearray(64)
                cmd[1] = 0x1E
                cmd[4] = ch_id
                cmd[5] = 0x2A
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                io.step(300_000)
                self.assertEqual(io.read(0xF4004030), 0x20000000)
                res0 = io.read_memory(res_slot_pa, 12)
                self.assertEqual(res0[2], 0x00)
                self.assertEqual(res0[8], 0x2A)
                io.write(0xF4004010, 0x80000000)

                # op=0x1F ENC_FRAME (IDR frame 0, non-final)
                cmd = bytearray(64)
                cmd[1] = 0x1F
                cmd[4] = ch_id
                cmd[5] = 0x2B
                struct.pack_into("<H", cmd, 6, 7)
                struct.pack_into("<II", cmd, 36, aug_nv_pa, aug_vcl_pa)
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                io.step(300_000)
                # First result: FMCRX_DONE (type 0x01)
                self.assertEqual(io.read(0xF4004030), 0x20000001)
                res1 = io.read_memory(res_slot_pa + 64, 12)
                self.assertEqual(res1[2], 0x01)
                self.assertEqual(res1[8], 0x2B)
                io.write(0xF4004010, 0x80000001)
                io.step(200_000)
                # Second result: ENC_BSO_DONE (type 0x02)
                self.assertEqual(io.read(0xF4004030), 0x20000002)
                res2 = io.read_memory(res_slot_pa + 128, 32)
                self.assertEqual(res2[2], 0x02)
                self.assertEqual(struct.unpack_from("<II", res2, 16), (aug_nv_pa, aug_vcl_pa))
                io.write(0xF4004010, 0x80000002)

                # Verify aug_nonvcl + aug_vcl + AVCC 4-byte BE SPS/PPS + IDR slice in ES buffer
                nv = io.read_memory(aug_nv_pa, 0x34)
                vcl = io.read_memory(aug_vcl_pa, 0x34)
                nv_off, nv_len = struct.unpack_from("<II", nv, 0)
                vcl_off, vcl_len = struct.unpack_from("<II", vcl, 0)
                self.assertEqual(nv_off, 0)
                self.assertGreater(nv_len, 8)
                self.assertEqual(nv[0x29], 1)  # sps_count
                self.assertEqual(nv[0x2D], 1)  # pps_count
                self.assertEqual(struct.unpack_from("<H", nv, 0x30)[0], 0x0083)
                self.assertGreater(vcl_off, nv_len)
                self.assertGreater(vcl_len, 8)
                self.assertEqual(struct.unpack_from("<H", vcl, 0x30)[0], 0x0001)

                es_nv = io.read_memory(es_base_pa + nv_off, nv_len)
                sps_len = struct.unpack_from(">I", es_nv, 0)[0]
                self.assertEqual(es_nv[4], 0x67)
                pps_len = struct.unpack_from(">I", es_nv, 4 + sps_len)[0]
                self.assertEqual(es_nv[8 + sps_len], 0x68)
                self.assertEqual(4 + sps_len + 4 + pps_len, nv_len)

                es_vcl = io.read_memory(es_base_pa + vcl_off, 8)
                self.assertEqual(es_vcl[4], 0x65)

                # op=0x21 ENC_STOP -> queues IMOLA_ENC_STOP_DONE (type 0x03)
                cmd = bytearray(64)
                cmd[1] = 0x21
                cmd[4] = ch_id
                cmd[5] = 0x2C
                io.write_memory(cmd_slot_pa, bytes(cmd))
                io.write(0xF4004000, 0x80000000)
                io.step(300_000)
                self.assertEqual(io.read(0xF4004030), 0x20000003)
                res3 = io.read_memory(res_slot_pa + 192, 12)
                self.assertEqual(res3[2], 0x03)
                self.assertEqual(res3[8], 0x2C)

    def test_audio_ip_3ch_capture_dma_and_sa3_audio_shm(self):
        with temporary_media() as root:
            with qtest_machine(
                root,
                "sony-a6400,clkrst-model=on,audio-io=on,movie-codec-hle=on",
                "-global",
                "cxd90014-sa.movie-codec-hle=on",
            ) as (io, _):
                # AudioIp 3-channel capture DMA rings at 0xF3421000, +0x400, +0x800
                pcm_pa = 0x1D008000
                pcm_sz = 0x10000
                io.write_memory(pcm_pa, b"\x00" * 0x2000)
                for ch in range(3):
                    base = 0xF3421000 + ch * 0x400
                    io.write(base + 0x00, pcm_pa + ch * 0x20000)
                    io.write(base + 0x04, pcm_sz)
                    io.write(base + 0x0C, 0)
                    io.write(base + 0x38, 1)  # START
                io.step(12_000_000)
                for ch in range(3):
                    base = 0xF3421000 + ch * 0x400
                    self.assertEqual(io.read(base + 0x1C), 1)
                    self.assertGreater(io.read(base + 0x14), pcm_pa + ch * 0x20000)

                # Concurrent rings sample the same tone through each DMA tick.
                pcm = io.read_memory(pcm_pa, 2048)
                self.assertTrue(any(pcm))
                for ch in (1, 2):
                    self.assertEqual(io.read_memory(pcm_pa + ch * 0x20000, 2048), pcm)

                # SA3 audio SHM HLE (0xF35C0000)
                shm_pa = 0x1D000000
                es_pa = 0x1D152000
                aaug_pa = 0x1180A000
                io.write_memory(shm_pa, b"\x00" * 0x500)
                io.write_memory(aaug_pa, b"\x00" * 0x400)

                cmds = (
                    struct.pack("<IIII", 0x01, 0x10, pcm_pa, pcm_sz)
                    + struct.pack("<IIII", 0x03, 0x10, es_pa, 0x40000)
                    + struct.pack("<IIII", 0x05, 0x10, aaug_pa, 0x400)
                    + struct.pack("<II", 0x35, 8)
                    + struct.pack("<6I", 0x41, 0x18, pcm_pa, 48000, 0, 6)
                )
                q = struct.pack("<III", 1, 0, 5) + cmds
                io.write_memory(shm_pa + 0x100, q)
                io.write(0xF35C0208, 0xFF)
                io.write(0xF35C0210, shm_pa)
                io.write(0xF35C000C, 2)
                self.assertEqual(io.read(shm_pa + 0x100), 0)
                self.assertEqual(io.read(shm_pa + 0x200), 1)
                self.assertEqual(io.read(shm_pa + 0x204), 0x36)
                self.assertEqual(io.read(shm_pa + 0x220), 1)
                self.assertEqual(io.read(shm_pa + 0x224), 0x42)

                # Advance 1 tick -> normal AAUGI written with flags=0 and size=0x1680
                io.step(35_000_000)
                a0 = io.read_memory(aaug_pa, 0x20)
                self.assertEqual(struct.unpack_from("<I", a0, 0)[0], 0)
                self.assertEqual(struct.unpack_from("<II", a0, 0x10), (es_pa, 0x1680))

                samples = struct.unpack("<1024h", pcm)
                self.assertEqual(io.read_memory(es_pa, 2048), struct.pack(">1024h", *samples))

                # Send 0x43 STOP_ENCODE -> writes EOS AAUGI (+0x00 = 0x80000000) and defers 0x44
                stop_q = struct.pack("<III", 1, 0, 1) + struct.pack("<II", 0x43, 8)
                io.write_memory(shm_pa + 0x100, stop_q)
                io.write(0xF35C0210, shm_pa)
                io.write(0xF35C000C, 2)
                eos_wp = io.read(shm_pa + 0x30)
                self.assertGreater(eos_wp, aaug_pa + 0x20)
                eos_entry = io.read_memory(eos_wp - 0x20, 0x20)
                self.assertEqual(struct.unpack_from("<I", eos_entry, 0)[0], 0x80000000)

                # Consumer catches up AVCON AAUGI read pointer -> deferred 0x44 report arrives
                io.write_memory(shm_pa + 0x10, struct.pack("<I", eos_wp))
                io.step(35_000_000)
                reports = [io.read(shm_pa + 0x200 + i * 0x20 + 4) for i in range(4)]
                self.assertIn(0x44, reports)

                # Send 0x23 ENTRY_IDLE -> 0x24 report
                idle_q = struct.pack("<III", 1, 0, 1) + struct.pack("<II", 0x23, 8)
                io.write_memory(shm_pa + 0x100, idle_q)
                io.write(0xF35C0210, shm_pa)
                io.write(0xF35C000C, 2)
                reports = [io.read(shm_pa + 0x200 + i * 0x20 + 4) for i in range(5)]
                self.assertIn(0x24, reports)

    def test_a7c_lpcm_stop_preserves_the_last_partial_au(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a7c,movie-codec-hle=on", "-global",
                               "cxd90014-sa.movie-codec-hle=on") as (io, _):
                shm, pcm, es, aaug = 0x1D000000, 0x1D008000, 0x1D152000, 0x1180A000

                def post(commands, count):
                    io.write_memory(shm + 0x100, struct.pack("<3I", 1, 0, count) + commands)
                    io.write(0xF35C0208, 0xFF)
                    io.write(0xF35C0210, shm)
                    io.write(0xF35C000C, 2)

                io.write_memory(pcm, struct.pack("<h", 1234) * 6000)
                buffers = b"".join(struct.pack("<4I", cmd, 16, base, size)
                                   for cmd, base, size in ((1, pcm, 0x10000),
                                                           (3, es, 0x40000),
                                                           (5, aaug, 0x400)))
                post(buffers + struct.pack("<6I", 0x41, 24, pcm, 0, 0, 6), 4)
                io.step(61_000_000)
                post(struct.pack("<IIQ", 0x43, 16, 3000), 1)
                io.step(61_000_000)
                io.step(61_000_000)
                # Two 1440-sample AUs, then 120 samples of original PCM at EOS.
                for i, samples in enumerate((1440, 1440, 120)):
                    entry = io.read_memory(aaug + i * 32, 32)
                    self.assertEqual(struct.unpack_from("<II", entry),
                                     (0x80000000 if i == 2 else 0, i * 1440))
                    self.assertEqual(struct.unpack_from("<II", entry, 16),
                                     (es + i * 5760, samples * 4))
                self.assertEqual(io.read_memory(es + 2999 * 4, 4), struct.pack(">hh", 1234, 1234))

    def test_pl330_dmaend_purges_full_lookahead_fifo(self):
        with temporary_media() as root:
            with qtest_machine(root, "sony-a6400,pl330-dma=on") as (io, _):
                src1_pa = 0x1C000000
                dst1_pa = 0x1C001000
                prog1_pa = 0x1C002000
                src2_pa = 0x1C003000
                dst2_pa = 0x1C004000
                prog2_pa = 0x1C005000

                io.write_memory(src1_pa, b"\x5A" * 128)
                io.write_memory(dst1_pa, b"\x00" * 64)
                io.write_memory(src2_pa, b"\xA5" * 32)
                io.write_memory(dst2_pa, b"\x00" * 64)

                # Program 1: DMAMOV SAR, src1; DMAMOV DAR, dst1; DMAMOV CCR, 0x000DC0F7 (128B rd, 32B wr);
                # DMALD; DMAST; DMAEND -> leaves 96 lookahead bytes in MFIFO that DMAEND must purge.
                prog1 = (
                    b"\xBC\x00" + struct.pack("<I", src1_pa)
                    + b"\xBC\x02" + struct.pack("<I", dst1_pa)
                    + b"\xBC\x01" + struct.pack("<I", 0x000DC0F7)
                    + b"\x04\x08\x00"
                )
                io.write_memory(prog1_pa, prog1)

                # Program 2: DMAMOV SAR, src2; DMAMOV DAR, dst2; DMAMOV CCR, 0x000DC037 (32B rd, 32B wr);
                # DMALD; DMAST; DMAEND
                prog2 = (
                    b"\xBC\x00" + struct.pack("<I", src2_pa)
                    + b"\xBC\x02" + struct.pack("<I", dst2_pa)
                    + b"\xBC\x01" + struct.pack("<I", 0x000DC037)
                    + b"\x04\x08\x00"
                )
                io.write_memory(prog2_pa, prog2)

                # Execute Program 1 on channel 0 via DBGINST0/1 + DBGCMD (DMAGO ns=0, ch=0)
                io.write(0xF0030D08, (0x00 << 24) | (0xA0 << 16))
                io.write(0xF0030D0C, prog1_pa)
                io.write(0xF0030D04, 0)
                io.step(100_000)
                self.assertEqual(io.read_memory(dst1_pa, 32), b"\x5A" * 32)

                # Execute Program 2 on channel 0 -> must read src2 (0xA5), never stale 0x5A lookahead
                io.write(0xF0030D08, (0x00 << 24) | (0xA0 << 16))
                io.write(0xF0030D0C, prog2_pa)
                io.write(0xF0030D04, 0)
                io.step(100_000)
                self.assertEqual(io.read_memory(dst2_pa, 32), b"\xA5" * 32)

    def test_subword_w1c_clkrst_audio_imola_reset_and_rcraw_edge_cases(self):
        with temporary_media() as root:
            with qtest_machine(
                root,
                "sony-a6400,clkrst-model=on,still-capture=on,movie-codec-hle=on,audio-io=on",
            ) as (io, _):
                # 1. ClkRst bank sub-word write respects byte lane and size
                io.write(0xF2900000, 0x11223344)
                io.write(0xF2900001, 0xAA, width="b")
                self.assertEqual(io.read(0xF2900000), 0x1122AA44)
                io.write(0xF2900006, 0x05, width="b")  # SET byte 2
                self.assertEqual(io.read(0xF2900000), 0x1127AA44)
                io.write(0xF290000A, 0x02, width="b")  # CLR byte 2
                self.assertEqual(io.read(0xF2900000), 0x1125AA44)

                # 2. AudioIp sub-word writes to bytes 1..3 of START/APPLY must not trigger bit 0
                io.write(0xF3421000, 0x1C800000)
                io.write(0xF3421004, 0x2000)
                io.write(0xF3421039, 0x01, width="b")  # byte 1 of START
                self.assertEqual(io.read(0xF342101C), 0)
                io.write(0xF3421038, 0x01)  # word START
                self.assertEqual(io.read(0xF342101C), 1)
                io.write(0xF3421030, 0x00)
                io.write(0xF342102D, 0x01, width="b")  # byte 1 of APPLY
                self.assertEqual(io.read(0xF342101C), 1)

                # 3. RCRAW/IDT clears consumed +0x00C trigger bit and preserves untouched W1C lanes
                io.write(0xF3030308, 0x01)
                io.write(0xF303000C, 1 << 2)
                self.assertEqual(io.read(0xF3030304) & 1, 1)
                self.assertEqual(io.read(0xF303000C) & (1 << 2), 0)
                io.write(0xF3030305, 0xFF, width="b")  # byte 1 W1C must NOT clear bit 0
                self.assertEqual(io.read(0xF3030304) & 1, 1)
                io.write(0xF3030304, 0x01)
                self.assertEqual(io.read(0xF3030304), 0)
                io.write(0xF3030308, 0x01)  # re-writing mask must NOT re-trigger
                io.step(1_000_000)
                self.assertEqual(io.read(0xF3030304), 0)

                # 4. IMOLA VCD re-reset clears res_inflight so next session delivers results
                pkt_base = 0x1D800000
                cmd_slot = 0x1D801000
                res_slot = 0x1D802000
                hdr = bytearray(0x40)
                struct.pack_into("<II", hdr, 0x18, cmd_slot, res_slot)
                io.write_memory(pkt_base + 0xC0, bytes(hdr))
                cmd = bytearray(64)
                cmd[0] = 0
                cmd[1] = 0x0D  # IMOLA_INIT
                io.write_memory(cmd_slot, bytes(cmd))
                io.write_memory(res_slot, b"\x00" * 64)

                io.write(0xF4004204, 0x1F0)
                io.write(0xF4000090, pkt_base)
                io.write(0xF4000080, 0)
                io.step(1_000_000)
                self.assertEqual(io.read(0xF4004030), 0x80000000)

                io.write(0xF4004000, 0x80000000)
                io.step(1_000_000)
                self.assertNotEqual(io.read(0xF4004030) & 0x20000000, 0)
                # Reset VCD WITHOUT acking 0xF4004010 (res_inflight[0] was true)
                io.write(0xF4000080, 1)
                self.assertEqual(io.read(0xF4004030), 0)
                self.assertEqual(io.read(0xF4004208), 0)

                # Re-boot and issue another command -> must deliver result without stalling
                io.write(0xF4000080, 0)
                io.step(1_000_000)
                self.assertEqual(io.read(0xF4004030), 0x80000000)
                io.write(0xF4004000, 0x80000000)
                io.step(1_000_000)
                self.assertNotEqual(io.read(0xF4004030) & 0x20000000, 0)


if __name__ == "__main__":
    unittest.main()
