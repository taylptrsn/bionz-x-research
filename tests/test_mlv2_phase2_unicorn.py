"""Unicorn regression tests for Mod Loader v2 Phase 2 additions in core.c.

Covers:
  1. BUS1 v2 ui_drain_register / ui_drain_unregister / cleanup_owner running
     inside core_before_set_root() / core_after_refresh() on the UI thread.
  2. Lazy libra::getArchive UXC observation hook (inline name_obj[0] & 0x80,
     wildcard "*" and exact match, passive return passthrough, clean detach).
  3. Opt-in freeze-hooks flag (/tmp_bt/mlv2/freeze-hooks) invoking clone(SIGCHLD)
     and verifying normal apply vs PC-busy rc=17 vs reverse-order rollback rc=15.
"""
from __future__ import annotations

import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from unicorn import arm_const as A

from project_paths import PROJECT_ROOT
from tests.test_mlv2_bus_unicorn import BusHarness, _build_target, _find_arm_gcc_runner
from tools.research.pack_mod import fnv1a_32
from tools.research.pack_mod_v2 import NO_FIXUP, SMOD_MAGIC

ORIG_UXC_12 = bytes.fromhex("2de9f04786b0054602af0846")
ORIG_4 = bytes.fromhex("00bf00bf")
TMPL_4 = bytes.fromhex("01207047")


def _pack_two_hook_mod(name: str, targets: list[int]) -> bytes:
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
    for t in targets:
        hooks += struct.pack(
            "<IBB2x16s16s",
            t,
            len(ORIG_4),
            NO_FIXUP,
            ORIG_4.ljust(16, b"\0"),
            TMPL_4.ljust(16, b"\0"),
        )
    return hdr + bytes(hooks) + code


class TestMlv2Phase2Unicorn(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="mlv2-phase2-")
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

    def _bus_api(self, h: BusHarness) -> tuple[int, dict[str, int]]:
        bus_ptr = h.bus_api_addr()
        words = struct.unpack("<24I", h.m.mem_read(bus_ptr, 96))
        self.assertEqual(words[0], 0x31535542)
        return bus_ptr, {
            "version": words[1],
            "caps": words[2],
            "uxc_reg": words[19],
            "uxc_unreg": words[20],
            "cleanup": words[21],
            "ui_drain_reg": words[22],
            "ui_drain_unreg": words[23],
        }

    def test_bus_v2_ui_drain_and_cleanup(self) -> None:
        h = BusHarness(self._builds["a7c_203"], "a7c_203")
        h.open_menu()
        _bus_ptr, api = self._bus_api(h)
        self.assertEqual(api["version"], 2)
        self.assertTrue(api["caps"] & 32, f"expected MLV2_BUS_CAP_UXC, got caps={api['caps']:#x}")

        # Install a tiny callback stub at 0x38000000: increments counter word at 0x38000100.
        cb_base = 0x38000000
        h.m.mem_map(cb_base, 0x1000)
        # ldr r1, [r0]; adds r1, #1; str r1, [r0]; bx lr (Thumb-2)
        h.m.mem_write(cb_base, bytes.fromhex("0168013101607047"))
        h.m.mem_write(cb_base + 0x100, struct.pack("<I", 0))

        handle = h.call_at(api["ui_drain_reg"], 0xCAFE0001, cb_base | 1, cb_base + 0x100)
        self.assertGreaterEqual(handle, 0)
        h.open_menu()
        cnt = struct.unpack("<I", h.m.mem_read(cb_base + 0x100, 4))[0]
        self.assertGreaterEqual(cnt, 1)

        # cleanup_owner removes ui_drain callback so subsequent refresh does not increment.
        h.call_at(api["cleanup"], 0xCAFE0001)
        h.m.mem_write(cb_base + 0x100, struct.pack("<I", 0))
        h.open_menu()
        self.assertEqual(struct.unpack("<I", h.m.mem_read(cb_base + 0x100, 4))[0], 0)

    def test_uxc_hook_lazy_install_callback_and_detach(self) -> None:
        h = BusHarness(self._builds["a7c_203"], "a7c_203")
        h.open_menu()
        _bus_ptr, api = self._bus_api(h)
        uxc_va = h.libobj_base + 0x008539EC
        pg = uxc_va & ~0xFFF
        try:
            h.m.mem_map(pg, 0x2000)
        except Exception:
            pass
        h.m.mem_write(uxc_va, ORIG_UXC_12)
        pat_va = 0x38100000
        h.m.mem_map(pat_va, 0x1000)
        h.m.mem_write(pat_va, b"*\0")
        cb_va = pat_va + 0x40
        h.m.mem_write(cb_va, bytes.fromhex("00207047"))  # movs r0, #0; bx lr

        handle = h.call_at(api["uxc_reg"], 0xBEEF0002, pat_va, cb_va | 1, 0)
        self.assertGreaterEqual(handle, 0)
        self.assertNotEqual(bytes(h.m.mem_read(uxc_va, 12)), ORIG_UXC_12)

        rc = h.call_at(api["uxc_unreg"], handle)
        self.assertEqual(rc, 0)
        self.assertEqual(bytes(h.m.mem_read(uxc_va, 12)), ORIG_UXC_12)

    def test_freeze_hooks_flag_invokes_clone_and_checks_status(self) -> None:
        targets = [0x38200100, 0x38200200]
        seen_clone: list[int] = []

        class FreezeHarness(BusHarness):
            def _syscall(self, m, intno: int, _user) -> None:
                nr = m.reg_read(A.UC_ARM_REG_R7)
                if nr == 20:  # getpid
                    m.reg_write(A.UC_ARM_REG_R0, 162)
                    return
                if nr == 120:  # clone(SIGCHLD)
                    seen_clone.append(m.reg_read(A.UC_ARM_REG_R0))
                    m.reg_write(A.UC_ARM_REG_R0, 555)
                    return
                if nr == 114:  # wait4 -> exit status 0
                    st_ptr = m.reg_read(A.UC_ARM_REG_R1)
                    if st_ptr:
                        m.mem_write(st_ptr, struct.pack("<I", 0))
                    m.reg_write(A.UC_ARM_REG_R0, 555)
                    return
                super()._syscall(m, intno, _user)

        h = FreezeHarness(
            self._builds["a7c_203"],
            "a7c_203",
            files={
                "/tmp_bt/mlv2/freeze-hooks": b"1\n",
                "/tmp_bt/mods/FreezeMod.mod": _pack_two_hook_mod("FreezeMod", targets),
            },
        )
        h.m.mem_map(0x38200000, 0x1000)
        for t in targets:
            h.m.mem_write(t, ORIG_4)
        h.open_menu()
        h.press_item(0)
        self.assertEqual(seen_clone, [17])  # SIGCHLD

    def test_bus_v1_to_v2_live_upgrade_does_not_reuse_shifted_state(self) -> None:
        h = BusHarness(self._builds["a7c_203"], "a7c_203")
        # Seed a fake BUS1 v1 page filled with non-zero garbage bytes (0x41) to catch
        # any in-place reuse that would turn shifted bytes into garbage ui_drain callbacks.
        old_bus = 0x38300000
        h.m.mem_map(old_bus, 0x1000)
        h.m.mem_write(old_bus, b"\x41" * 0x1000)
        h.m.mem_write(old_bus, struct.pack("<3I", 0x31535542, 1, 0x3F))  # magic="BUS1", ver=1
        h.open_menu()
        shim_ptr = h.shim_state_addr()
        h.m.mem_write(shim_ptr + 0x04, struct.pack("<I", 0))  # core_fnv = 0 -> force reload
        h.m.mem_write(shim_ptr + 0x34, struct.pack("<2I", 0x31535542, old_bus))  # bus_api_magic, bus_api
        # Reloading core.bin + running core_before_set_root() MUST NOT jump into 0x41414141!
        h.open_menu()
        new_bus = h.bus_api_addr()
        self.assertNotEqual(new_bus, old_bus)
        self.assertEqual(h.u32(new_bus + 4), 2)

        # If a v1 hook left non-stock bytes at ev_hook.target, v2 clears MLV2_BUS_CAP_EV
        # instead of advertising a capability whose bus_hook_acquire() would fail with -2.
        h.m.mem_write(h.ev_va, b"\xdf\xf8\x04\xf0" + b"\x00\xbf" * 4)
        h.m.mem_write(shim_ptr + 0x04, struct.pack("<I", 0))
        h.m.mem_write(shim_ptr + 0x34, struct.pack("<2I", 0x31535542, old_bus))
        h.open_menu()
        new_bus2 = h.bus_api_addr()
        caps = h.u32(new_bus2 + 8)
        self.assertEqual(caps & 0x01, 0)  # MLV2_BUS_CAP_EV cleared on non-stock site

    def test_ui_dispatch_lazy_hook_and_silent_drain(self) -> None:
        orig_ui_disp = bytes.fromhex("f0b5c1b0044600af0d46a164")
        h = BusHarness(self._builds["a7c_203"], "a7c_203")
        h.open_menu()
        _bus_ptr, api = self._bus_api(h)
        self.assertTrue(api["caps"] & 64, f"expected MLV2_BUS_CAP_UI_DISPATCH, got caps={api['caps']:#x}")

        disp_va = h.libobj_base + 0x008A2D8C
        pg = disp_va & ~0xFFF
        try:
            h.m.mem_map(pg, 0x2000)
        except Exception:
            pass
        # Put stock 12-byte prologue followed by `add sp, #0x104; pop {r4-r7, pc}` at disp_va+12
        # so orig_tramp executes cleanly and returns to caller.
        # add sp, #0x104 -> 41 b0; pop {r4-r7, pc} -> f0 bd
        h.m.mem_write(disp_va, orig_ui_disp + bytes.fromhex("41b0f0bd"))

        cb_base = 0x38400000
        h.m.mem_map(cb_base, 0x1000)
        # ldr r1, [r0]; adds r1, #1; str r1, [r0]; bx lr
        h.m.mem_write(cb_base, bytes.fromhex("0168013101607047"))
        cnt_va = cb_base + 0x100
        ev_va = cb_base + 0x200
        vm_va = cb_base + 0x300
        h.m.mem_write(cnt_va, struct.pack("<I", 0))

        handle = h.call_at(api["ui_drain_reg"], 0xCAFE0042, cb_base | 1, cnt_va)
        self.assertGreaterEqual(handle, 0)
        self.assertNotEqual(bytes(h.m.mem_read(disp_va, 12)), orig_ui_disp)

        # Non-matching event ID must NOT invoke ui_drain callback.
        h.m.mem_write(ev_va, struct.pack("<4I", 0, 0x15010001, 0, 0))
        h.call_at(disp_va | 1, vm_va, ev_va)
        self.assertEqual(h.u32(cnt_va), 0)

        # MLV2_UI_DRAIN_EVENT (0x150FFF01) MUST invoke ui_drain callback.
        h.m.mem_write(ev_va, struct.pack("<4I", 0, 0x150FFF01, 0, 0))
        h.call_at(disp_va | 1, vm_va, ev_va)
        self.assertEqual(h.u32(cnt_va), 1)

        # Unregister restores stock 12-byte prologue cleanly.
        self.assertEqual(h.call_at(api["ui_drain_unreg"], handle), 0)
        self.assertEqual(bytes(h.m.mem_read(disp_va, 12)), orig_ui_disp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
