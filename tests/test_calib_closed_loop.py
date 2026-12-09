"""Offline unit tests for Phase 0, Phase 1, and Phase 2 closed-loop ISP calibration."""
from __future__ import annotations

import json
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

from tools.research.a6400_pc_remote_switch import build_wifi_listener_cmd
from tools.research.calib_closed_loop import (
    BIONZ_CC_BANK_SIZE,
    BIONZ_CC_CH_COEF8,
    BIONZ_CC_CH_GAMMA96,
    BIONZ_CC_CH_MATRIX,
    BankParams,
    LccWifiClient,
    SyntheticBionzOracle,
    build_monotonic_ec,
    clamp_bank_params,
    pack_bionz_cc_bank,
    run_closed_loop_calibration,
    write_receipt,
)
from tools.research.calib_probe_mod import (
    DEFAULT_BASE_MODS,
    DEFAULT_TEMPLATE_JSON,
    LVL1_MAGIC,
    find_smod_code_slice,
    fnv1a_32,
    make_coef8_sweep,
    make_mat3x3_sweep,
    pack_probe_mod,
)
from tools.research.calib_target import (
    COLORCHECKER_24_SRGB,
    build_monitor_preset,
    check_repeatability,
    ciede2000,
    extract_patches,
    generate_patch_grid_image,
    srgb_to_lab,
)


class TestCalibTarget(unittest.TestCase):
    def test_ciede2000_sharma2005_reference_vectors(self) -> None:
        """Verify CIEDE2000 against published Sharma, Wu & Dalal (2005) Table 1 pairs."""
        # (Lab1, Lab2, expected_dE00) from Sharma et al. 2005 Table 1 (pairs 1, 2, 17, 19, 25)
        vectors = [
            ((50.0000, 2.6772, -79.7751), (50.0000, 0.0000, -82.7485), 2.0425),
            ((50.0000, 3.1571, -77.2803), (50.0000, 0.0000, -82.7485), 2.8615),
            ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0009), 7.1792),
            ((50.0000, -0.0010, 2.4900), (50.0000, 0.0009, -2.4900), 4.8045),
            ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
        ]
        for lab1, lab2, expected in vectors:
            got = float(ciede2000(np.array(lab1), np.array(lab2)))
            self.assertAlmostEqual(got, expected, places=4)
    def test_monitor_grid_and_extraction_roundtrip(self) -> None:
        patches, rows, cols, names = build_monitor_preset("colorchecker24")
        img, meta = generate_patch_grid_image(patches, rows, cols, width=960, height=640, names=names)
        arr = np.asarray(img, dtype=np.float64)
        measured = extract_patches(arr, meta["corners"], rows=rows, cols=cols, names=names)
        self.assertEqual(len(measured), 24)
        ref_lab = srgb_to_lab(np.asarray(COLORCHECKER_24_SRGB, dtype=np.float64))
        meas_lab = np.array([m.lab for m in measured], dtype=np.float64)
        max_de = float(np.max(ciede2000(meas_lab, ref_lab)))
        self.assertLess(max_de, 0.05)

    def test_repeatability_pass_and_fail_closed(self) -> None:
        patches, rows, cols, names = build_monitor_preset("hue_wheel_8")
        img, meta = generate_patch_grid_image(patches, rows, cols, width=640, height=480, names=names)
        base = np.asarray(img, dtype=np.float64)
        ok, max_de, _ = check_repeatability([base, base.copy(), base.copy()], meta["corners"], rows=rows, cols=cols)
        self.assertTrue(ok)
        self.assertEqual(max_de, 0.0)

        drifted = np.clip(base + 12.0, 0.0, 255.0)
        ok2, max_de2, _ = check_repeatability([base, base.copy(), drifted], meta["corners"], rows=rows, cols=cols)
        self.assertFalse(ok2)
        self.assertGreater(max_de2, 0.3)


class TestCalibProbeMod(unittest.TestCase):
    def test_pack_20_slot_coef8_and_mat3x3_probe_mod(self) -> None:
        base_mod = DEFAULT_BASE_MODS["a7c_203"]
        if not base_mod.is_file():
            self.skipTest(f"Base mod not present: {base_mod}")
        meta = json.loads(DEFAULT_TEMPLATE_JSON.read_text(encoding="utf-8"))
        fields = meta["payload"]["fields"]

        with tempfile.TemporaryDirectory() as td:
            out_mod = Path(td) / "probe_coef8.mod"
            cands = make_coef8_sweep(delta=128)
            self.assertEqual(len(cands), 20)
            info = pack_probe_mod(base_mod, cands, out_mod)
            self.assertEqual(info["n_presets"], 21)
            raw = out_mod.read_bytes()
            off = raw.find(struct.pack("<I", LVL1_MAGIC))
            self.assertGreater(off, 0)
            n_presets, n_looks = struct.unpack_from("<II", raw, off + fields["n_presets"])
            self.assertEqual((n_presets, n_looks), (21, 20))
            c8_slot0 = struct.unpack_from("<8h", raw, off + fields["liro_coef8"])
            self.assertEqual(c8_slot0, (128, 0, 0, 0, 0, 0, 0, 0))
            # Verify SMOD v2 loader FNV-1a checksum was recomputed and matches mutated code
            code_off, code_len = find_smod_code_slice(raw)
            hdr_fnv = struct.unpack_from("<I", raw, 48)[0]
            self.assertEqual(fnv1a_32(raw[code_off : code_off + code_len]), hdr_fnv)
            base_fnv = struct.unpack_from("<I", base_mod.read_bytes(), 48)[0]
            self.assertNotEqual(hdr_fnv, base_fnv)

            # Multi-bank universal base must fail closed unless allow_multibank=True
            univ_mod = DEFAULT_BASE_MODS["universal"]
            if univ_mod.is_file():
                with self.assertRaises(ValueError):
                    pack_probe_mod(univ_mod, cands, Path(td) / "should_fail.mod")
                ok_univ = Path(td) / "univ_ok.mod"
                pack_probe_mod(univ_mod, cands, ok_univ, allow_multibank=True)
                u_raw = ok_univ.read_bytes()
                u_off, u_len = find_smod_code_slice(u_raw)
                self.assertEqual(fnv1a_32(u_raw[u_off : u_off + u_len]), struct.unpack_from("<I", u_raw, 48)[0])

            out_mat = Path(td) / "probe_mat.mod"
            m_cands = make_mat3x3_sweep(delta=64)
            self.assertEqual(len(m_cands), 20)
            pack_probe_mod(base_mod, m_cands, out_mat)
            self.assertTrue(out_mat.is_file())


class TestCalibClosedLoop(unittest.TestCase):
    def test_bank_abi_size_and_fail_closed_clamping(self) -> None:
        bank = pack_bionz_cc_bank(BankParams(), generation=7)
        self.assertEqual(len(bank), BIONZ_CC_BANK_SIZE)
        gen, ch_mask, flags = struct.unpack_from("<III", bank, 0)
        self.assertEqual((gen, ch_mask, flags), (7, BIONZ_CC_CH_MATRIX, 0))

        # Non-finite must raise ValueError (fail-closed)
        with self.assertRaises(ValueError):
            clamp_bank_params(BankParams(mat3x3=(float("nan"), 0, 0, 0, 1024, 0, 0, 0, 1024)))

        # Monotonic EC enforcement + neutral row sum
        clamped = clamp_bank_params(
            BankParams(
                mat3x3=(1000, 100, 0, 0, 1024, 0, 0, 0, 1024),
                ec_y=tuple([5000] * 48 + [1000] * 48),
            )
        )
        self.assertEqual(sum(clamped.mat3x3[0:3]), 1024)
        self.assertTrue(all(clamped.ec_y[i] <= clamped.ec_y[i + 1] for i in range(95)))
        with self.assertRaises(ValueError):
            clamp_bank_params(BankParams(ec_exps=(3, 2, 3)))

    def test_offline_synthetic_convergence_under_0_5_de2000(self) -> None:
        oracle = SyntheticBionzOracle()
        gt = BankParams(
            ch_mask=BIONZ_CC_CH_GAMMA96 | BIONZ_CC_CH_MATRIX | BIONZ_CC_CH_COEF8,
            mat3x3=(960, 80, -16, -24, 1080, -32, 16, -48, 1056),
            coef8=(96, -64, 48, 0, -80, 64, 32, -48),
            ec_y=build_monotonic_ec(gamma=1.12, lift=0.02, gain=0.96),
        )
        target_lab = oracle.evaluate_patches_lab(gt)
        best, receipt = run_closed_loop_calibration(oracle, target_lab, target_name="a7c_203", look_name="unit_test")
        self.assertLess(receipt.final_mean_de2000, 0.5)
        self.assertEqual(receipt.stock_restore_de2000, 0.0)
        with tempfile.TemporaryDirectory() as td:
            write_receipt(td, receipt, pack_bionz_cc_bank(best, generation=1))
            self.assertTrue((Path(td) / "receipt.json").is_file())
            self.assertTrue((Path(td) / "report.md").is_file())
            self.assertEqual((Path(td) / "converged_bank.bin").stat().st_size, BIONZ_CC_BANK_SIZE)

    def test_wifi_client_loopback_protocol(self) -> None:
        received: list[bytes] = []
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(4)

        def _serve() -> None:
            for _ in range(2):
                conn, _ = srv.accept()
                with conn:
                    chunks = []
                    while True:
                        d = conn.recv(4096)
                        if not d:
                            break
                        chunks.append(d)
                    received.append(b"".join(chunks))
            srv.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        client = LccWifiClient("127.0.0.1", port=port)
        bank = pack_bionz_cc_bank(BankParams(), generation=3)
        client.send_bank(bank)
        client.send_bypass()
        t.join(timeout=3.0)
        self.assertEqual(len(received), 2)
        self.assertTrue(received[0].startswith(b"LCC_BANK\n"))
        self.assertEqual(len(received[0]) - len(b"LCC_BANK\n"), BIONZ_CC_BANK_SIZE)
        self.assertEqual(received[1], b"LCC_BYPASS\n")

    def test_a6400_wifi_listener_cmd(self) -> None:
        cmd = build_wifi_listener_cmd(port=49152)
        self.assertIn("LCC_BANK", cmd)
        self.assertIn("LCC_BYPASS", cmd)
        self.assertIn("LCC_STAT", cmd)
        self.assertIn("49152", cmd)


if __name__ == "__main__":
    unittest.main()
