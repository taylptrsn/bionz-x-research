"""Offline tests for the ILCE-7C FW 2.03 MrpwDeviceManager keypad port."""
from __future__ import annotations

import pathlib
import struct
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / "mods" / "remote_keypad"
if str(MOD_DIR) not in sys.path:
    sys.path.insert(0, str(MOD_DIR))

import gen_patch_mrpw as gp  # noqa: E402


def _decode_b_w(src: int, insn: bytes) -> int:
    hi, lo = struct.unpack("<HH", insn)
    s = (hi >> 10) & 1
    j1, j2 = (lo >> 13) & 1, (lo >> 11) & 1
    i1, i2 = 1 - (j1 ^ s), 1 - (j2 ^ s)
    off = (s << 24) | (i1 << 23) | (i2 << 22) | ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
    return src + 4 + off - (s << 25)


def _decode_bl(src: int, insn: bytes) -> int:
    return _decode_b_w(src, insn)


class TestMrpwKeypadPort(unittest.TestCase):
    def test_thumb2_branch_encodings(self):
        b = gp.thumb_b_w(gp.CTRL_HOOK_AT, gp.CAVE_AT)
        self.assertEqual(len(b), 4)
        self.assertEqual(_decode_b_w(gp.CTRL_HOOK_AT, b), gp.CAVE_AT)
        bl = gp.thumb_bl(gp.ADV_HOOK_AT, gp.CAVE_AT + 0x84)
        self.assertEqual(len(bl), 4)
        self.assertEqual(_decode_bl(gp.ADV_HOOK_AT, bl), gp.CAVE_AT + 0x84)

    def test_check_inputs_rejects_wrong_hash_and_nonzero_cave(self):
        fake = bytearray(b"\x00" * 0x81B000)
        with self.assertRaises(AssertionError):
            gp.check_inputs(bytes(fake), b"\x00" * 16, gp.CAVE_AT + 4)

    def test_built_payload_passes_unicorn_proof_when_lib_present(self):
        lib = ROOT / "artifacts" / "ilce7c-203" / "libInfraRemote.so"
        bin_p = ROOT / "artifacts" / "tests" / "remote-keypad-a7c203" / "mrpw_c2k.bin"
        hdr_p = ROOT / "artifacts" / "tests" / "remote-keypad-a7c203" / "kp_mrpw_patch.h"
        if not (lib.is_file() and bin_p.is_file() and hdr_p.is_file()):
            self.skipTest("private ILCE-7C FW 2.03 libInfraRemote.so / built payload absent")
        import verify_mrpw

        raw_hdr = hdr_p.read_text(encoding="utf-8")
        adv_line = [ln for ln in raw_hdr.splitlines() if ln.startswith("#define MRPW_ADV_ENTRY ")][0]
        adv = int(adv_line.split()[-1].rstrip("u"), 16)
        verify_mrpw.verify_all(str(lib), str(bin_p), adv)


if __name__ == "__main__":
    unittest.main()
