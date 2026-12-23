"""Unicorn regression test verifying Mod Loader v2 hooks_revert() restores hooks in reverse order.

Both clean mod-off revert (hooks[N-1] .. hooks[0]) and partial-apply rollback when
mprotect fails on hook K (hooks[K-1] .. hooks[0]) must execute in strict reverse order
so cave-first apply-safe hook sequences (veneers -> alloc -> entry jumps) never expose
a live branch targeting restored bytes.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE, arm_const as A

from project_paths import PROJECT_ROOT
from tests.test_mlv2_bus_unicorn import BusHarness, _build_target, _find_arm_gcc_runner
from tools.research.pack_mod import fnv1a_32
from tools.research.pack_mod_v2 import NO_FIXUP, SMOD_MAGIC

ORIG_4 = bytes.fromhex("00bf00bf")
TMPL_4 = bytes.fromhex("01207047")


def _pack_three_hook_mod(name: str, targets: list[int]) -> bytes:
    code = b"\x70\x47\x00\xbf\x70\x47\x00\xbf"
    hdr = struct.pack(
        "<III32s6I",
        SMOD_MAGIC,
        2,
        0,
        name.encode("ascii")[:31].ljust(32, b"\0"),
        len(code),
        fnv1a_32(code),
        16,
        1,
        5,
        len(targets),
    )
    hooks = bytearray()
    for target in targets:
        hooks += struct.pack(
            "<IBB2x16s16s",
            target,
            len(ORIG_4),
            NO_FIXUP,
            ORIG_4.ljust(16, b"\0"),
            TMPL_4.ljust(16, b"\0"),
        )
    return hdr + bytes(hooks) + code


class TestHooksRevertOrderUnicorn(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="mlv2-revert-")
        out = Path(cls._tmp.name) / "a7c_203"
        runner = _find_arm_gcc_runner()
        if runner is not None:
            cls._builds = {"a7c_203": _build_target(runner, "a7c_203", out)}
        elif (
            Path("/opt/homebrew/opt/llvm@22/bin/clang").is_file()
            and Path("/opt/homebrew/opt/lld@22/bin/ld.lld").is_file()
        ):
            subprocess.run(
                ["bash", str(PROJECT_ROOT / "tools/native_camera/mlv2/build_macos.sh"), str(out), "--target", "a7c_203"],
                cwd=str(PROJECT_ROOT),
                check=True,
                capture_output=True,
            )
            cls._builds = {"a7c_203": out}
        else:
            cls._tmp.cleanup()
            raise unittest.SkipTest("ARM cross-compiler unavailable")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _make_harness(self, mod_bytes: bytes, targets: list[int]) -> BusHarness:
        h = BusHarness(
            self._builds["a7c_203"],
            "a7c_203",
            files={"/tmp_bt/mods/OrderMod.mod": mod_bytes},
        )
        # Map a dedicated scratch RWX page for hook targets outside libObj.so.
        base = 0x38000000
        h.m.mem_map(base, 0x3000)
        for t in targets:
            h.m.mem_write(t, ORIG_4)
        return h

    def test_off_reverts_hooks_in_reverse_order(self) -> None:
        targets = [0x38000100, 0x38000200, 0x38000300]
        h = self._make_harness(_pack_three_hook_mod("OrderMod", targets), targets)
        h.open_menu()
        h.press_item(0)  # ON: applies 0, 1, 2
        for t in targets:
            self.assertEqual(bytes(h.m.mem_read(t, 4)), TMPL_4)

        writes: list[int] = []

        def on_write(_uc, _access, addr, _size, _val, _user):
            if addr in targets:
                writes.append(addr)

        hk = h.m.hook_add(UC_HOOK_MEM_WRITE, on_write, begin=0x38000000, end=0x38000FFF)
        try:
            h.press_item(0)  # OFF: must revert 2, 1, 0
        finally:
            h.m.hook_del(hk)

        self.assertEqual(writes, list(reversed(targets)))
        for t in targets:
            self.assertEqual(bytes(h.m.mem_read(t, 4)), ORIG_4)

    def test_partial_apply_rollback_reverts_in_reverse_order(self) -> None:
        targets = [0x38000100, 0x38000200, 0x38001300]
        writes: list[int] = []

        class FailingMprotectHarness(BusHarness):
            def _syscall(self, m, intno: int, _user) -> None:
                nr = m.reg_read(A.UC_ARM_REG_R7)
                a0 = m.reg_read(A.UC_ARM_REG_R0)
                if nr == 125 and (a0 & ~0xFFF) == 0x38001000:
                    m.reg_write(A.UC_ARM_REG_R0, 0xFFFFFFEA)  # -EINVAL
                    return
                super()._syscall(m, intno, _user)

        h = FailingMprotectHarness(
            self._builds["a7c_203"],
            "a7c_203",
            files={"/tmp_bt/mods/OrderMod.mod": _pack_three_hook_mod("OrderMod", targets)},
        )
        h.m.mem_map(0x38000000, 0x3000)
        for t in targets:
            h.m.mem_write(t, ORIG_4)
        h.open_menu()

        def on_write(_uc, _access, addr, _size, _val, _user):
            if addr in targets:
                writes.append(addr)

        hk = h.m.hook_add(UC_HOOK_MEM_WRITE, on_write, begin=0x38000000, end=0x38001FFF)
        try:
            h.press_item(0)
        finally:
            h.m.hook_del(hk)

        # Applied 0, 1; mprotect failed on 2 -> reverted 1, 0.
        self.assertEqual(writes, [targets[0], targets[1], targets[1], targets[0]])
        for t in targets:
            self.assertEqual(bytes(h.m.mem_read(t, 4)), ORIG_4)


if __name__ == "__main__":
    unittest.main()
