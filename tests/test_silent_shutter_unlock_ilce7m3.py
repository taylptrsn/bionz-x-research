"""Offline Unicorn test of the ILCE-7M3 4.04 SilentShutterUnlock build (TARGET_ILCE7M3_404, E0871).

Needs the private 4.04 libObj.so (firmware/extracted_a7iii_v4.04/..., not in Git) and the Zig toolchain from PyPI
(`ziglang`); the test is skipped when either is missing. Set SSU_7M3_MOD=<file> to test a prebuilt .mod instead
of building one.

The real libObj.so text is mapped at its reference base (0x062c0000) and at a shifted base. The SMOD v2 file is
relocated (RLC1) and hooked the way core.c does it. The ExcMgr evaluator body after the 12-byte prologue is
replaced by a stub that records its arguments, so the test checks: the hook preimage equals the live 4.04
prologue, unlocked pairs return 0 in both directions while ON, stock pairs and OFF reach the original body with
the original arguments, and ON/OFF swap the strobe gate halfword 0xd003 <-> 0xe00a with mprotect/cacheflush.
"""
from __future__ import annotations

import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBOBJ = ROOT / "firmware/extracted_a7iii_v4.04/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libObj.so"
REF_LO = 0x062C0000
HOOK_REF = 0x06DFF520
GATE_REF = 0x06DAE45A
GATE_STOCK = bytes.fromhex("40f25143984203d042f2e633984206d12046ab21")
GATE_PATCH = bytes.fromhex("40f2514398420ae042f2e633984206d12046ab21")
# stub at hook+0xc: r4 = self, r0 = 0xc046 (pivot), r1..r3 = args 2..4, [sp,#24] = dst_val, [sp,#28] = out_buf
STUB = bytes.fromhex("ddf81c50" "2c60" "6860" "a960" "eb60" "ddf81860" "2e61" "3a20" "bde8f081")
UNLOCKED = [(0x9983, 0x9A53), (0x9983, 0x9685), (0x9983, 0x9A4B), (0x9983, 0x9754), (0x9983, 0x95CE),
            (0x9983, 0x9811), (0x9983, 0x95C8), (0x9983, 0x956F), (0x9983, 0x9F62), (0x9F8B, 0x9A53),
            (0x9F8B, 0x9571), (0x9A53, 0x9983), (0x956F, 0x9F8B)]
STOCK = [(0x9983, 0x9500), (0x9983, 0xC00D), (0xA013, 0x9A53), (0x9A53, 0x9754), (0x9F88, 0x9A53),
         (0x9983, 0x9F8B)]


def have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def build_mod(tmp: Path) -> Path:
    subprocess.run([sys.executable, str(ROOT / "mods/silent_shutter_unlock/build_v2_ilce7m3.py"), str(tmp)],
                   check=True, cwd=ROOT, capture_output=True)
    return tmp / "SilentShutterUnlock.mod"


def fnv(b: bytes) -> int:
    h = 2166136261
    for c in b:
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return h


@unittest.skipUnless(LIBOBJ.is_file(), "private ILCE-7M3 4.04 libObj.so not present")
@unittest.skipUnless(have("unicorn") and have("elftools"), "unicorn / pyelftools not installed")
class SilentShutterUnlockIlce7m3(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        env = os.environ.get("SSU_7M3_MOD")
        if env:
            cls.mod = Path(env).read_bytes()
        else:
            if not have("ziglang"):
                raise unittest.SkipTest("ziglang not installed and SSU_7M3_MOD not set")
            cls._tmp = tempfile.TemporaryDirectory()
            cls.mod = build_mod(Path(cls._tmp.name)).read_bytes()
        cls.lib = LIBOBJ.read_bytes()

    def parse(self):
        b = self.mod
        magic, ver, flags = struct.unpack_from("<III", b, 0)
        csz, cfnv, bss, on_off, off_off, nh = struct.unpack_from("<6I", b, 44)
        self.assertEqual((magic, ver, nh), (0x444F4D53, 2, 1))
        t, ps, fx = struct.unpack_from("<IBB", b, 68)
        orig, tmpl = b[76:76 + ps], b[92:92 + ps]
        code = b[108:108 + csz]
        self.assertEqual(fnv(code), cfnv)
        rt = 108 + csz
        rmagic, nlib, nrel = struct.unpack_from("<IHH", b, rt)
        libs = [struct.unpack_from("<II24s", b, rt + 8 + 32 * i) for i in range(nlib)]
        rels = struct.unpack_from(f"<{nrel}I", b, rt + 8 + 32 * nlib)
        return dict(flags=flags, csz=csz, bss=bss, on=on_off, off=off_off, target=t, size=ps, fix=fx,
                    orig=orig, tmpl=tmpl, code=code, libs=libs, rels=rels)

    def test_header_and_signature(self) -> None:
        m = self.parse()
        self.assertEqual(m["target"], HOOK_REF)
        self.assertEqual(m["size"], 12)
        self.assertEqual(m["orig"], bytes.fromhex("2de9f04104464cf2460000af"))
        off = HOOK_REF - REF_LO
        self.assertEqual(self.lib[off:off + 12], m["orig"], "4.04 ExcMgr evaluator prologue")
        g = GATE_REF - REF_LO
        self.assertEqual(self.lib[g - 6:g + 14], GATE_STOCK, "4.04 strobe-OFF gate context")
        self.assertEqual(self.lib.count(m["orig"]), 1)
        self.assertEqual(self.lib.count(GATE_STOCK), 1)
        self.assertEqual(m["bss"], 88)
        self.assertEqual([n.rstrip(b"\0") for _, _, n in m["libs"]], [b"libObj.so"])
        self.assertEqual(len(m["rels"]), 2)
        self.assertNotIn(b"/setting", self.mod)
        self.assertIn(b"/tmp_bt/mods/silent_shutter_unlock.log\0", self.mod)

    def run_at(self, live_lo: int):
        import unicorn as uc
        from unicorn import arm_const as A
        m = self.parse()
        mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        bias = live_lo - REF_LO
        size = (len(self.lib) + 0xFFFF) & ~0xFFFF
        mu.mem_map(live_lo, size)
        mu.mem_write(live_lo, self.lib)
        live_hook = HOOK_REF + bias
        mu.mem_write(live_hook + 12, STUB)
        MB, ST, RET, OUT = 0x30000000, 0x70000000, 0x60000000, 0x50000000
        for a in (MB, ST - 0x10000, RET, OUT):
            mu.mem_map(a, 0x10000)
        img = bytearray(m["code"])
        for r in m["rels"]:
            off, li = r & 0xFFFFFF, r >> 24
            w = struct.unpack_from("<I", img, off)[0] + (live_lo - m["libs"][li][0])
            struct.pack_into("<I", img, off, w)
        mu.mem_write(MB, bytes(img))
        sc = {"mprotect": [], "flush": [], "log": []}

        def intr(mu, n, _):
            r7 = mu.reg_read(A.UC_ARM_REG_R7)
            r0, r1, r2 = (mu.reg_read(x) for x in (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2))
            if r7 == 125:
                sc["mprotect"].append((r0, r1, r2)); mu.reg_write(A.UC_ARM_REG_R0, 0)
            elif r7 == 0x0F0002:
                sc["flush"].append((r0, r1)); mu.reg_write(A.UC_ARM_REG_R0, 0)
            elif r7 == 5:
                path = bytes(mu.mem_read(r0, 64)).split(b"\0")[0]
                self.assertTrue(path.startswith(b"/tmp_bt/"), path)
                mu.reg_write(A.UC_ARM_REG_R0, 9)
            elif r7 == 4:
                sc["log"].append(bytes(mu.mem_read(r1, r2)).decode()); mu.reg_write(A.UC_ARM_REG_R0, r2)
            elif r7 == 6:
                mu.reg_write(A.UC_ARM_REG_R0, 0)
            else:
                raise AssertionError(f"unexpected syscall {r7}")

        mu.hook_add(uc.UC_HOOK_INTR, intr)

        def call(fn, *args, stack=()):
            sp = ST - 0x400
            mu.mem_write(sp, b"".join(struct.pack("<I", v) for v in stack) or b"\0\0\0\0")
            for reg, v in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), args):
                mu.reg_write(reg, v)
            mu.reg_write(A.UC_ARM_REG_SP, sp)
            mu.reg_write(A.UC_ARM_REG_LR, RET | 1)
            mu.emu_start(fn | 1, RET, count=200000)
            return mu.reg_read(A.UC_ARM_REG_R0)

        def evaluate(src, dst):
            mu.mem_write(OUT, b"\0" * 20)
            rc = call(live_hook, 0x1234, src, 0x451, dst, stack=(0x777, OUT))
            return rc, struct.unpack("<5I", mu.mem_read(OUT, 20))

        gate = GATE_REF + bias
        t = bytearray(m["tmpl"])
        e = struct.unpack_from("<I", t, m["fix"])[0]
        struct.pack_into("<I", t, m["fix"], MB + e)
        mu.mem_write(live_hook, bytes(t))
        mu.ctl_remove_cache(live_hook & ~0xFFF, (live_hook & ~0xFFF) + 0x1000)
        res = {"off_before": [evaluate(s, d) for s, d in UNLOCKED[:2]]}
        call(MB + m["on"], 1)
        res["gate_on"] = bytes(mu.mem_read(gate - 6, 20))
        res["on_unlocked"] = [evaluate(s, d) for s, d in UNLOCKED]
        res["on_stock"] = [evaluate(s, d) for s, d in STOCK]
        call(MB + m["on"], 1)  # second ON: gate already patched -> 'a', no write
        call(MB + m["off"], 0)
        res["gate_off"] = bytes(mu.mem_read(gate - 6, 20))
        res["off_after"] = [evaluate(s, d) for s, d in UNLOCKED[:2]]
        res["state"] = struct.unpack("<5I", mu.mem_read(MB + m["csz"], 20))
        res["gate_code"] = struct.unpack("<I", mu.mem_read(MB + m["csz"] + 84, 4))[0]
        res.update(sc)
        return res, gate

    def test_unicorn_two_bases(self) -> None:
        for lo in (REF_LO, REF_LO + 0x00A73000):
            with self.subTest(base=hex(lo)):
                r, gate = self.run_at(lo)
                orig = (0x3A, (0x1234, 0xC046, None, None, 0x777))
                for rc, out in r["off_before"] + r["off_after"] + r["on_stock"]:
                    self.assertEqual(rc, 0x3A)
                    self.assertEqual((out[0], out[1], out[4]), (orig[1][0], orig[1][1], orig[1][4]))
                for (s, d), (rc, out) in zip(UNLOCKED, r["on_unlocked"]):
                    self.assertEqual(rc, 0, (hex(s), hex(d)))
                    self.assertEqual(out, (0, 0, 0, 0, 0))
                for (s, d), (rc, out) in zip(STOCK, r["on_stock"]):
                    self.assertEqual((out[2], out[3]), (s, d))
                self.assertEqual(r["gate_on"], GATE_PATCH)
                self.assertEqual(r["gate_off"], GATE_STOCK)
                page = gate & ~0xFFF
                self.assertEqual(r["mprotect"], [(page, 4096, 7), (page, 4096, 5), (page, 4096, 7), (page, 4096, 5)])
                self.assertEqual(r["flush"], [(gate, gate + 4), (gate, gate + 4)])
                enabled, bypass, total, inh_patched, inh_cleared = r["state"]
                self.assertEqual((enabled, inh_patched, inh_cleared), (0, 0, 0))
                self.assertEqual(bypass, len(UNLOCKED))
                self.assertEqual(total, len(UNLOCKED) + len(STOCK))
                self.assertEqual(r["gate_code"], ord("w"))
                self.assertEqual(len(r["log"]), 3)
                self.assertTrue(r["log"][0].startswith("silent_unlock on=1") and "gate=w" in r["log"][0])
                self.assertIn("gate=a", r["log"][1])
                self.assertTrue(r["log"][2].startswith("silent_unlock on=0") and "inh=0x00000000" in r["log"][2])


if __name__ == "__main__":
    unittest.main()
