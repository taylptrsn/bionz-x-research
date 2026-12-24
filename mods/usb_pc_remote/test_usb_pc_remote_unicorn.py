"""Offline Unicorn ARM/Thumb tests for mods/usb_pc_remote/usb_pc_remote_stub.S (A1 + A2)."""
import struct
import unittest
from pathlib import Path
from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

ROOT = Path(__file__).resolve().parents[2]
STUB_BIN = ROOT / "artifacts/tests/usb_pc_remote_a7c_203/usb_stub.bin"

CAVE_BASE = 0x05662D00
VIEW_BASE = 0x155E6000
LIBOBJ_BASE = 0x12000000
STACK_TOP = 0x09000000
DATA_BASE = 0x09100000
SENTINEL_LR = 0x000FE000  # Thumb+ARM safe stop


@unittest.skipUnless(STUB_BIN.exists(), f"Missing {STUB_BIN}; run build_wsl.sh first")
class UsbPcRemoteStubUnicornTests(unittest.TestCase):
    def _make_uc(self):
        stub = bytearray(STUB_BIN.read_bytes())

        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for base, sz in [(0x05660000, 0x10000), (VIEW_BASE, 0x10000), (LIBOBJ_BASE, 0x10000), (0x08FF0000, 0x20000), (DATA_BASE, 0x10000), (0x000F0000, 0x10000)]:
            uc.mem_map(base, sz, UC_PROT_ALL)

        # Fake orig_bkup_read @ VIEW_BASE + 0x1000 (Thumb): writes 0x5A to *out, returns 0x77
        orig_bkup = VIEW_BASE + 0x1000
        # movs r3, #0x5A; strb r3, [r1]; movs r0, #0x77; bx lr
        uc.mem_write(orig_bkup, bytes.fromhex("5a230b7077207047"))

        # Fake startRemoteUSB @ VIEW_BASE + 0x2000 (Thumb): increments counter at DATA_BASE+0x100, returns 0
        start_usb = VIEW_BASE + 0x2000
        # ldr r2, [pc, #8]; ldr r3, [r2]; adds r3, #1; str r3, [r2]; movs r0, #0; bx lr; .word DATA_BASE+0x100
        uc.mem_write(start_usb, bytes.fromhex("024a13680133136000207047") + struct.pack("<I", DATA_BASE + 0x100))

        # Fake EventManager::push+0x10 @ LIBOBJ_BASE + 0x1010 (Thumb):
        # prologue pushed {r4..r8, lr} (24B) + sub sp, #0x10 (16B) = 40B on stack.
        # Record (r4=mgr, r5=ev, r6=flag) at DATA_BASE+0x200, then pop stack & return 0x42.
        ev_cont = LIBOBJ_BASE + 0x1010
        # ldr r3, [pc, #16]; str r4, [r3, #0]; str r5, [r3, #4]; str r6, [r3, #8];
        # movs r0, #0x42; add sp, #0x10; pop.w {r4..r8, pc}; .word DATA_BASE+0x200
        uc.mem_write(ev_cont, bytes.fromhex("034b1c605d609e60422004b0bde8f081") + struct.pack("<I", DATA_BASE + 0x200))

        # Fake UsbIfWrapper::GetInstance @ LIBOBJ_BASE + 0x2000 (Thumb): returns 0xCAFE0000
        usb_get = LIBOBJ_BASE + 0x2000
        # ldr r0, [pc, #4]; bx lr; nop; .word 0xCAFE0000
        uc.mem_write(usb_get, bytes.fromhex("0148704700bf") + b"\x00\x00" + struct.pack("<I", 0xCAFE0000))
        # Fake UsbControl::sendJackStatusToInput(ctrl, jack, status) @ LIBOBJ_BASE + 0x2100 (Thumb):
        # writes (r0, r1, r2) to DATA_BASE+0x104..0x110
        usb_stop = LIBOBJ_BASE + 0x2100
        # ldr r3, [pc, #8]; str r0, [r3, #0]; str r1, [r3, #4]; str r2, [r3, #8]; movs r0, #0; bx lr; .word DATA_BASE+0x104
        uc.mem_write(usb_stop, bytes.fromhex("024b186059609a6000207047") + struct.pack("<I", DATA_BASE + 0x104))

        # Fake orig_bkup_write @ VIEW_BASE + 0x1100 (Thumb): records (r0, r1) at DATA_BASE+0x120, returns 0x88
        orig_bkup_write = VIEW_BASE + 0x1100
        # ldr r3, [pc, #8]; str r0, [r3, #0]; str r1, [r3, #4]; movs r0, #0x88; bx lr; nop; .word DATA_BASE+0x120
        uc.mem_write(orig_bkup_write, bytes.fromhex("024b186059608820704700bf") + struct.pack("<I", DATA_BASE + 0x120))

        # Patch stub header
        struct.pack_into("<IIIII", stub, 0x00, orig_bkup | 1, start_usb | 1, ev_cont | 1, usb_get | 1, usb_stop | 1)
        struct.pack_into("<I", stub, 0x20, orig_bkup_write | 1)
        uc.mem_write(CAVE_BASE, bytes(stub))
        uc.reg_write(UC_ARM_REG_SP, STACK_TOP)
        return uc, stub

    def _run_thumb(self, uc, fn_va, args, fs_state):
        for i, v in enumerate(args):
            uc.reg_write(UC_ARM_REG_R0 + i, v)
        uc.reg_write(UC_ARM_REG_LR, SENTINEL_LR)
        uc.reg_write(UC_ARM_REG_CPSR, 0x33)  # SVC/Thumb (keeps SP)

        syscalls = []

        def hook_intr(u, intno, _):
            if intno != 2:  # SVC
                return
            nr = u.reg_read(UC_ARM_REG_R7)
            p_ptr = u.reg_read(UC_ARM_REG_R0)
            path = u.mem_read(p_ptr, 64).split(b"\x00", 1)[0].decode("ascii", "replace")
            syscalls.append((nr, path))
            if nr == 33:  # __NR_access
                u.reg_write(UC_ARM_REG_R0, 0 if fs_state.get(path, False) else (-2 & 0xFFFFFFFF))
            elif nr == 10:  # __NR_unlink
                existed = fs_state.pop(path, False)
                u.reg_write(UC_ARM_REG_R0, 0 if existed else (-2 & 0xFFFFFFFF))
            else:
                u.reg_write(UC_ARM_REG_R0, -38 & 0xFFFFFFFF)

        from unicorn import UC_HOOK_CODE, UC_HOOK_INTR
        callee_entries = {
            VIEW_BASE + 0x1000,
            VIEW_BASE + 0x1100,
            VIEW_BASE + 0x2000,
            LIBOBJ_BASE + 0x1010,
            LIBOBJ_BASE + 0x2000,
            LIBOBJ_BASE + 0x2100,
        }
        misaligned = []

        def hook_code(u, address, size, _):
            if address in callee_entries and (u.reg_read(UC_ARM_REG_SP) & 7) != 0:
                misaligned.append((hex(address), hex(u.reg_read(UC_ARM_REG_SP))))

        h = uc.hook_add(UC_HOOK_INTR, hook_intr)
        hc = uc.hook_add(UC_HOOK_CODE, hook_code)
        try:
            uc.emu_start(fn_va | 1, SENTINEL_LR, timeout=1_000_000, count=5000)
        finally:
            uc.hook_del(hc)
            uc.hook_del(h)
        self.assertEqual(misaligned, [], f"AAPCS 8-byte SP alignment violated at {misaligned}")
        return uc.reg_read(UC_ARM_REG_R0), syscalls

    def test_a1_bkup_read_passthrough_when_unarmed(self):
        uc, stub = self._make_uc()
        bkup_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x14)[0] & ~1)
        out_ptr = DATA_BASE + 0x10
        for key in (0x01071C92, 0x01071C93, 0x0107001F):
            uc.mem_write(out_ptr, b"\xFF")
            rc, _ = self._run_thumb(uc, bkup_entry, [key, out_ptr], {})
            self.assertEqual(rc, 0x77)
            self.assertEqual(uc.mem_read(out_ptr, 1)[0], 0x5A)

    def test_a1_bkup_read_overrides_only_pc_remote_keys_when_armed(self):
        uc, stub = self._make_uc()
        bkup_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x14)[0] & ~1)
        out_ptr = DATA_BASE + 0x10
        fs = {"/tmp_bt/mlv2/usb_pc_remote": True}

        for key, expected in [(0x0107001F, 4), (0x01071C92, 1), (0x01071C93, 0)]:
            uc.mem_write(out_ptr, b"\xFF")
            rc, sc = self._run_thumb(uc, bkup_entry, [key, out_ptr], fs)
            self.assertEqual(rc, 0)
            self.assertEqual(uc.mem_read(out_ptr, 1)[0], expected)
            self.assertEqual(sc, [(33, "/tmp_bt/mlv2/usb_pc_remote")])

        # Unrelated key must bypass syscall, preserve r2/r3, and call original Bkup_Read
        uc.mem_write(out_ptr, b"\xFF")
        rc, sc = self._run_thumb(uc, bkup_entry, [0x01070001, out_ptr, 0x12345678, 0x9ABCDEF0], fs)
        self.assertEqual(rc, 0x77)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R2), 0x12345678)
        self.assertEqual(uc.mem_read(out_ptr, 1)[0], 0x5A)
        self.assertEqual(sc, [])

    def test_a2_ev_push_wrapper_two_step_discon_then_start(self):
        uc, stub = self._make_uc()
        ev_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x18)[0] & ~1)
        fs = {"/tmp_bt/mlv2/usb_pc_remote_discon": True}

        # Step 1: discon trigger calls sendJackStatusToInput(ctrl, 1, 0), does NOT call startRemoteUSB yet
        rc, sc = self._run_thumb(uc, ev_entry, [0x1111, 0x2222, 1], fs)
        self.assertEqual(rc, 0x42)
        self.assertEqual(struct.unpack("<III", uc.mem_read(DATA_BASE + 0x104, 12)), (0xCAFE0000, 1, 0))
        self.assertEqual(struct.unpack("<I", uc.mem_read(DATA_BASE + 0x100, 4))[0], 0)
        self.assertNotIn("/tmp_bt/mlv2/usb_pc_remote_discon", fs)

        # Step 2: go trigger calls startRemoteUSB once
        fs["/tmp_bt/mlv2/usb_pc_remote_go"] = True
        rc2, _ = self._run_thumb(uc, ev_entry, [0x3333, 0x4444, 0], fs)
        self.assertEqual(rc2, 0x42)
        self.assertEqual(struct.unpack("<I", uc.mem_read(DATA_BASE + 0x100, 4))[0], 1)
        self.assertNotIn("/tmp_bt/mlv2/usb_pc_remote_go", fs)

        # Step 3: reconn trigger calls sendJackStatusToInput(ctrl, 1, 1)
        fs["/tmp_bt/mlv2/usb_pc_remote_reconn"] = True
        rc3, _ = self._run_thumb(uc, ev_entry, [0x5555, 0x6666, 0], fs)
        self.assertEqual(rc3, 0x42)
        self.assertEqual(struct.unpack("<III", uc.mem_read(DATA_BASE + 0x104, 12)), (0xCAFE0000, 1, 1))
        self.assertEqual(struct.unpack("<I", uc.mem_read(DATA_BASE + 0x100, 4))[0], 1)
        self.assertNotIn("/tmp_bt/mlv2/usb_pc_remote_reconn", fs)


    def test_a1_bkup_read_null_out_returns_error(self):
        uc, stub = self._make_uc()
        bkup_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x14)[0] & ~1)
        rc, sc = self._run_thumb(uc, bkup_entry, [0x0107001F, 0], {"/tmp_bt/mlv2/usb_pc_remote": True})
        self.assertEqual(rc, 0xFFFFFFFF)
        self.assertEqual(sc, [(33, "/tmp_bt/mlv2/usb_pc_remote")])


    def test_a2_ev_push_executes_at_most_one_step_per_call(self):
        uc, stub = self._make_uc()
        ev_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x18)[0] & ~1)
        fs = {
            "/tmp_bt/mlv2/usb_pc_remote_discon": True,
            "/tmp_bt/mlv2/usb_pc_remote_go": True,
            "/tmp_bt/mlv2/usb_pc_remote_reconn": True,
        }
        rc, _ = self._run_thumb(uc, ev_entry, [0x1111, 0x2222, 1], fs)
        self.assertEqual(rc, 0x42)
        self.assertNotIn("/tmp_bt/mlv2/usb_pc_remote_discon", fs)
        self.assertIn("/tmp_bt/mlv2/usb_pc_remote_go", fs)
        self.assertIn("/tmp_bt/mlv2/usb_pc_remote_reconn", fs)
        self.assertEqual(struct.unpack("<I", uc.mem_read(DATA_BASE + 0x100, 4))[0], 0)


    def test_a2_ilce7m3_null_start_remote_usb_two_step_discon_then_reconn(self):
        uc, stub = self._make_uc()
        # Zero hdr_start_remote_usb (+0x04), matching ilce_7m3 where ActionOpenUSB reads 0x0107001F directly
        uc.mem_write(CAVE_BASE + 0x04, b"\x00\x00\x00\x00")
        ev_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x18)[0] & ~1)
        fs = {"/tmp_bt/mlv2/usb_pc_remote_discon": True}
        rc1, _ = self._run_thumb(uc, ev_entry, [0x1111, 0x2222, 1], fs)
        self.assertEqual(rc1, 0x42)
        self.assertEqual(struct.unpack("<III", uc.mem_read(DATA_BASE + 0x104, 12)), (0xCAFE0000, 1, 0))
        fs["/tmp_bt/mlv2/usb_pc_remote_go"] = True
        rc2, _ = self._run_thumb(uc, ev_entry, [0x3333, 0x4444, 0], fs)
        self.assertEqual(rc2, 0x42)
        self.assertEqual(struct.unpack("<I", uc.mem_read(DATA_BASE + 0x100, 4))[0], 0)
        fs["/tmp_bt/mlv2/usb_pc_remote_reconn"] = True
        rc3, _ = self._run_thumb(uc, ev_entry, [0x5555, 0x6666, 0], fs)
        self.assertEqual(rc3, 0x42)
        self.assertEqual(struct.unpack("<III", uc.mem_read(DATA_BASE + 0x104, 12)), (0xCAFE0000, 1, 1))


    def test_a1_bkup_write_disarms_override_on_usb_and_pc_remote_keys(self):
        for key in (0x0107001F, 0x01071C92, 0x01071C93):
            uc, stub = self._make_uc()
            read_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x14)[0] & ~1)
            write_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x24)[0] & ~1)
            in_ptr = DATA_BASE + 0x20
            out_ptr = DATA_BASE + 0x10
            uc.mem_write(in_ptr, b"\x00")
            fs = {"/tmp_bt/mlv2/usb_pc_remote": True}

            # User writes USB/PC Remote key in GUI -> must unlink flag and forward to orig_bkup_write
            rc, sc = self._run_thumb(uc, write_entry, [key, in_ptr, 0x11223344, 0x55667788], fs)
            self.assertEqual(rc, 0x88)
            self.assertEqual(sc, [(10, "/tmp_bt/mlv2/usb_pc_remote")])
            self.assertNotIn("/tmp_bt/mlv2/usb_pc_remote", fs)
            self.assertEqual(struct.unpack("<II", uc.mem_read(DATA_BASE + 0x120, 8)), (key, in_ptr))

            # Subsequent Bkup_Read must pass through to orig_bkup_read (real GUI value)
            uc.mem_write(out_ptr, b"\xFF")
            rc_r, _ = self._run_thumb(uc, read_entry, [key, out_ptr], fs)
            self.assertEqual(rc_r, 0x77)
            self.assertEqual(uc.mem_read(out_ptr, 1)[0], 0x5A)

    def test_a1_bkup_write_ignores_unrelated_key(self):
        uc, stub = self._make_uc()
        write_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x24)[0] & ~1)
        in_ptr = DATA_BASE + 0x20
        fs = {"/tmp_bt/mlv2/usb_pc_remote": True}

        rc, sc = self._run_thumb(uc, write_entry, [0x01070001, in_ptr, 0xAABBCCDD, 0x12345678], fs)
        self.assertEqual(rc, 0x88)
        self.assertEqual(sc, [])
        self.assertTrue(fs["/tmp_bt/mlv2/usb_pc_remote"])
        self.assertEqual(struct.unpack("<II", uc.mem_read(DATA_BASE + 0x120, 8)), (0x01070001, in_ptr))

    def test_a2_auto_boot_zero_is_safe_noop(self):
        uc, stub = self._make_uc()
        uc.mem_write(CAVE_BASE + 0x1C, b"\x00\x00\x00\x00")
        ev_entry = CAVE_BASE + (struct.unpack_from("<I", stub, 0x18)[0] & ~1)
        fs = {"/tmp_bt/mlv2/auto_boot": True}
        rc, sc = self._run_thumb(uc, ev_entry, [0x1111, 0x2222, 1], fs)
        self.assertEqual(rc, 0x42)
        self.assertIn("/tmp_bt/mlv2/auto_boot", fs)
        self.assertEqual(
            [p for nr, p in sc if nr == 10],
            ["/tmp_bt/mlv2/usb_pc_remote_discon", "/tmp_bt/mlv2/usb_pc_remote_go", "/tmp_bt/mlv2/usb_pc_remote_reconn"],
        )

    def test_a2_resolve_bl_decode_matches_a7c_shim_elf(self):
        # Verify Thumb-2 BL decode formula on shim.bin ml_hook_set_root -> ml_before_set_root
        shim_bin = ROOT / "artifacts/tests/prism-link-phase2/mlv2-a7c203/shim.bin"
        if not shim_bin.is_file():
            self.skipTest(f"Missing {shim_bin}")
        raw = shim_bin.read_bytes()
        sr = 0x05662CDC
        off = sr - 0x05662800
        hw = struct.unpack_from("<4H", raw, off)
        self.assertEqual(hw[0] & 0xFD07, 0xB101)
        self.assertEqual(hw[1], 0xB507)
        self.assertEqual(hw[2] & 0xF800, 0xF000)
        self.assertEqual(hw[3] & 0xD000, 0xD000)
        s = (hw[2] >> 10) & 1
        j1 = (hw[3] >> 13) & 1
        j2 = (hw[3] >> 11) & 1
        i1 = (~(j1 ^ s)) & 1
        i2 = (~(j2 ^ s)) & 1
        imm = (s << 24) | (i1 << 23) | (i2 << 22) | ((hw[2] & 0x3FF) << 12) | ((hw[3] & 0x7FF) << 1)
        if s:
            imm |= 0xFE000000
        target = ((sr + 8) + imm) & 0xFFFFFFFF
        self.assertEqual(target | 1, 0x0566280D)

if __name__ == "__main__":
    unittest.main()
