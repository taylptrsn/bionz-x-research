"""Offline checks for tools.research.reload_mod (no camera access)."""
import struct
import unittest
from pathlib import Path

from tools.research.reload_mod import fnv1a_32, hook_bytes, parse_result, parse_smod_v2, resolve_im_pid

ROOT = Path(__file__).resolve().parents[1]
MTF = ROOT / "artifacts/tests/mtf-v2-build-1/MenuTouchFull.mod"


def make_mod(code=b"\x70\x47\x00\xbf", fixup=8, target=0x06309D48):
    tmpl = b"\xdf\xf8\x04\xf0\x00\xbf\x00\xbf" + struct.pack("<I", 1)
    orig = bytes.fromhex("2de9f04788b04ff014080122")
    hdr = struct.pack("<3I32s6I", 0x444F4D53, 2, 0, b"Test", len(code), fnv1a_32(code), 16, 1, 1, 1)
    hook = struct.pack("<IBB2x16s16s", target, 12, fixup, orig, tmpl)
    return hdr + hook + code


class ReloadModTest(unittest.TestCase):
    def test_parse_and_hook_bytes(self):
        m = parse_smod_v2(make_mod())
        self.assertEqual((m["name"], m["code_size"], m["bss_size"], len(m["hooks"])), ("Test", 4, 16, 1))
        self.assertEqual(hook_bytes(m["hooks"][0], 0x40010000)[8:], struct.pack("<I", 0x40010001))

    def test_rejects_bad_hash_and_fixup(self):
        bad = bytearray(make_mod())
        bad[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_smod_v2(bytes(bad))
        with self.assertRaises(ValueError):
            parse_smod_v2(make_mod(fixup=10))

    def test_parse_result(self):
        self.assertEqual(parse_result("reload_ok 40010000\n"), ("reload_ok", 0x40010000))
        self.assertIsNone(parse_result(""))
        self.assertIsNone(parse_result("PENDING"))

    def test_resolve_im_pid_auto_and_explicit(self):
        self.assertEqual(resolve_im_pid(lambda _cmd: "162/comm\n"), (162, "im.elf"))
        self.assertEqual(resolve_im_pid(lambda _cmd: "149/comm\n"), (149, "im.elf"))
        pid, msg = resolve_im_pid(lambda _cmd: "")
        self.assertIsNone(pid)
        self.assertIn("not found", msg)
        pid, msg = resolve_im_pid(lambda _cmd: "149/comm\n162/comm\n")
        self.assertIsNone(pid)
        self.assertIn("multiple", msg)
        self.assertEqual(resolve_im_pid(lambda _cmd: "im.elf\n", explicit_pid=162), (162, "im.elf"))
        pid, msg = resolve_im_pid(lambda _cmd: "ash\n", explicit_pid=162)
        self.assertIsNone(pid)
        self.assertIn("not im.elf", msg)

    @unittest.skipUnless(MTF.exists(), "MenuTouchFull v2 build not present")
    def test_menu_touch_full_build(self):
        m = parse_smod_v2(MTF.read_bytes())
        self.assertEqual([h["target"] for h in m["hooks"]], [0x06309D48, 0x06309E54])
        self.assertEqual(m["bss_size"], 632)

    def test_main_returns_nonzero_on_stopped_receipt(self):
        import tempfile
        from contextlib import nullcontext
        from unittest import mock
        from tools.research import reload_mod

        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "Test.mod"
            mp.write_bytes(make_mod())

            class _FakeDbg:
                def request(self, _op, _payload=b""):
                    return {"status": 0, "flags": 0, "payload": b"162/comm\n"}

                def ping(self):
                    return {"ok": True}

            with (
                mock.patch("tools.camera_debugger.connect", return_value=nullcontext(_FakeDbg())),
                mock.patch.object(reload_mod, "resolve_im_pid", return_value=(None, "im.elf not found")),
            ):
                rc = reload_mod.main(["--mod", str(mp), "--transport", "auto"])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
