#!/usr/bin/env python3
"""Dual-base Unicorn 2.1.4 proof for PrismLink.mod ("Prism Link (Dev)").

Verifies real linked machine code from mods/prism_link/PrismLink.mod at TWO load bases
(0x40000000 and 0x48123000) across both ILCE-7C FW 2.03 (MrpwDeviceManager) and
ILCE-6400 FW 2.00 (CtrlCode2InputKey), covering:
  - Header/TGT1 layout (7 entries, aux=0xFA005A12 on ILCE-6400 8.2.6.0, cave-first order)
  - 65,536-code pass-through when keypad_en=0 (both bodies)
  - 0xD2F1..0xD2FD dispatch (keys & signed wheels) + 0xD2FF/0xD2FE 8-bit latch & enqueue
  - adv_hook 15-code advertisement when keypad_en=1 and 0 codes when keypad_en=0
  - @end framing, @seq ack, atomic *.tmp -> rename() outputs, selftest 6/6
  - Exact read allowlist & non-device peek guard (E0647)
  - Sibling mod control (self-exclusion on unload-all), reload + post_menu_key
  - emit / tap / widget vtable resolution
  - HUD Live View gating (draws only when query_live_view() == 1)
  - Fail-closed debugger / usb on ilce_7c_203, clean pl_off teardown
"""
from __future__ import annotations

import json
import os
import struct
import sys
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_THUMB, Uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.a6400.testing.align_guard import install_arm_align8_trap
from tools.research.pack_mod import extract_elf_text, fnv1a_32

MOD_PATH = ROOT / "mods" / "prism_link" / "PrismLink.mod"
ELF_PATH = Path(os.environ.get("PRISM_LINK_ELF", str(ROOT / "artifacts" / "tests" / "prism-link-build" / "prism_link.elf")))

PL_OFF_TGT_IDX = 0
PL_OFF_KEYPAD_EN = 12
PL_OFF_LATCH = 16
PL_OFF_VALID = 17
PL_OFF_HOOK_HITS = 20
PL_OFF_CMD_HEAD = 24
PL_OFF_CMD_TAIL = 28
PL_OFF_CMD_RING = 32
PL_OFF_USB_OVERRIDE = 64
PL_OFF_ORIG_BKUP_READ = 68
PL_OFF_ORIG_BKUP_WRITE = 72
PL_OFF_USB_HITS = 76
PL_OFF_THREAD_ALIVE = 604  # after ui_head/ui_tail + 8*64 B ui_q + stop_flag

QUEUE_ID = 0x7A0020
MSG_ID = 0x016A8471

EXPECTED_PHYS = [
    0x01AB, 0x7095, 0x0066, 0x01F8, 0x01AC, 0x01F7, 0x0003,
    0x0030, 0x0015, 0x01AF, 0x01F9, 0x0016, 0x0017,
]

# Stock ILCE-6400 CtrlCode2InputKey reference mapping
A64_BYTETAB = [
    0x00, 0x0D, 0x0E, 0x01, 0x02, 0x00, 0x00, 0x00,
    0x14, 0x05, 0x00, 0x20, 0x20, 0x21, 0x22, 0x23,
    0x24, 0x25, 0x27, 0x28, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x29,
]
A64_STOCK_ROWS = {
    0x5007: (0x08, 0x09),
    0x5010: (0x03, 0x04),
    0xD200: (0x06, 0x07),
    0xD20D: (0x0F, 0x10),
    0xD21E: (0x0A, 0x0B),
}


def ref_a64_c2k(code: int, value: int) -> int:
    code &= 0xFFFF
    if 0xD2C0 <= code <= 0xD2D9:
        return A64_BYTETAB[code - 0xD2C0]
    row = A64_STOCK_ROWS.get(code)
    if row is None:
        return 0
    return row[1] if value > 0 else row[0]


def ref_a7m3_c2k(code: int, value: int) -> int:
    code &= 0xFFFF
    if 0xD2C0 <= code <= 0xD2D3:
        return A64_BYTETAB[code - 0xD2C0]
    row = A64_STOCK_ROWS.get(code)
    if row is None:
        return 0
    return row[1] if value > 0 else row[0]


def parse_mod_header_and_tgt1(raw: bytes) -> dict:
    magic, ver, flags, name, csz, fnv, bss, on_off, off_off, nh = struct.unpack_from("<III32s6I", raw)
    assert magic == 0x444F4D53 and ver == 2
    code = raw[68 : 68 + csz]
    assert fnv1a_32(code) == fnv
    tgt_off = 68 + csz
    tmagic, tcount, _tflags, tbss, aux_off = struct.unpack_from("<IHHII", raw, tgt_off)
    assert tmagic == 0x31544754
    pos = tgt_off + 16
    entries = []
    for _ in range(tcount):
        b8, bc, hc, pc, _ = struct.unpack_from("<IIBBH", raw, pos)
        pos += 12
        hooks = []
        for _ in range(hc):
            lib, loff, psz, fix, _, orig, tmpl = struct.unpack_from("<24sIBBH16s16s", raw, pos)
            pos += 64
            hooks.append((lib.split(b"\0", 1)[0].decode(), loff, psz, fix, orig[:psz], tmpl[:psz]))
        patches = []
        for _ in range(pc):
            coff, lib, val = struct.unpack_from("<I24sI", raw, pos)
            pos += 32
            patches.append((coff, lib.split(b"\0", 1)[0].decode(), val))
        entries.append({"oril_b8": b8, "oril_bc": bc, "hooks": hooks, "patches": patches})
    pos += 4  # fnv
    aux = []
    if aux_off:
        assert tgt_off + aux_off == pos
        cnt = struct.unpack_from("<I", raw, pos)[0]
        aux = list(struct.unpack_from(f"<{cnt}I", raw, pos + 4))
    return {
        "flags": flags,
        "name": name.split(b"\0", 1)[0].decode(),
        "code": code,
        "bss": bss,
        "on_off": on_off,
        "off_off": off_off,
        "nh": nh,
        "tbss": tbss,
        "entries": entries,
        "aux": aux,
    }


class PrismLinkUnicorn:
    STACK = 0x50000000
    STUBS = 0x32000000
    DATA = 0x36000000
    TESTCMD = 0x05660000
    VIEW = 0x155E6000
    LIBOBJ = 0x05D18000
    OSD = 0x3A000000
    STOP = 0x5F000000

    # Target Bkup_Read/Bkup_Write GOT offsets (must match prism_link.c).
    GOT_MAP = {
        0: (0xB84DE8, 0xB84EBC, 0x13D3918, 0x13D39F0),
        1: (0x945104, 0x9451BC, 0x136AE9C, 0x136AF6C),
        2: (0x945104, 0x9451BC, 0x136AE9C, 0x136AF6C),
        3: (0x8E42E4, 0x8E43A0, 0x126B9B0, 0x126BA84),
        6: (0xC1AF78, 0xC1B04C, 0x13D87B8, 0x13D8890),
    }

    def __init__(self, mod_base: int, tgt_idx: int, *, bus_ver: int = 2, ev_tid: int = 157) -> None:
        self.raw = MOD_PATH.read_bytes()
        self.info = parse_mod_header_and_tgt1(self.raw)
        _, _, self.syms = extract_elf_text(ELF_PATH.read_bytes(), expected_code_addr=0)
        self.mod_base = mod_base
        self.tgt_idx = tgt_idx
        self.bus_ver = bus_ver
        self.cur_tid = ev_tid
        self.bss = mod_base + len(self.info["code"])
        self.bss_size = self.info["bss"]

        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        total_mod = (len(self.info["code"]) + self.bss_size + 0xFFF) & ~0xFFF
        self.uc.mem_map(mod_base, total_mod)
        self.uc.mem_write(mod_base, self.info["code"])
        self.uc.mem_write(self.bss + PL_OFF_TGT_IDX, struct.pack("<I", tgt_idx))

        self.uc.mem_map(self.STACK, 0x20000)
        self.uc.mem_map(self.STUBS, 0x2000)
        self.uc.mem_map(self.DATA, 0x20000)
        self.uc.mem_map(self.TESTCMD, 0x4000)
        self.uc.mem_map(self.LIBOBJ, 0x4000)
        self.uc.mem_map(self.OSD, 640 * 480 * 2 + 0x1000)
        self.uc.mem_map(self.STOP, 0x1000)
        # Map compact writable GOT pages for viewUnified2.so and libObj.so.
        self.got_pages: list[tuple[int, int]] = []
        if tgt_idx in self.GOT_MAP:
            vr, vw, or_, ow = self.GOT_MAP[tgt_idx]
            for base_addr, offs in ((self.VIEW, (vr, vw)), (self.LIBOBJ, (or_, ow))):
                for off in offs:
                    pg = (base_addr + off) & ~0xFFF
                    if (pg, pg + 0x1000) not in self.got_pages:
                        self.uc.mem_map(pg, 0x1000)
                        self.got_pages.append((pg, pg + 0x1000))

        # Fake word-patch targets (stubs inside STUBS page)
        self.stub_a7c_next = self.STUBS + 0x100
        self.stub_valloc = self.STUBS + 0x120
        self.stub_snd = self.STUBS + 0x140
        self.stub_vec_push = self.STUBS + 0x160
        self.stub_memcpy = self.STUBS + 0x180
        # Write BX LR on stubs just in case (code hook intercepts them too)
        for a in (self.stub_a7c_next, self.stub_valloc, self.stub_snd, self.stub_vec_push, self.stub_memcpy):
            self.uc.mem_write(a, b"\x70\x47")
        for sym, target in (
            ("wp_a7c_ctrl_next", self.stub_a7c_next | 1),
            ("wp_valloc", self.stub_valloc | 1),
            ("wp_snd", self.stub_snd | 1),
            ("wp_a7c_vec_push", self.stub_vec_push | 1),
            ("wp_a64_memcpy", self.stub_memcpy | 1),
        ):
            self.uc.mem_write(mod_base + (self.syms[sym] & ~1), struct.pack("<I", target))

        # Populate ShimState, MlUiApi, MlBusApi
        self.shim_va = self.DATA + 0x1000
        self.ui_va = self.DATA + 0x2000
        self.bus_va = self.DATA + 0x3000
        self.uc.mem_write(self.TESTCMD + 0x2800, struct.pack("<I", self.shim_va))
        self.uc.mem_write(
            self.shim_va,
            struct.pack("<13I", 0x4853324D, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x31304955, self.ui_va)
            + struct.pack("<II", 0x31535542, self.bus_va),
        )
        # Mock UI/BUS stub table
        self.stubs_map: dict[int, callable] = {}
        self.live_view = 0
        self.on_mods_tab = 1
        self.enter_seq = 7
        self.mods_list = [
            {"name": "Prism Link (Dev)", "enabled": 1, "invalid": 0, "sub_count": 0, "subs": [0] * 8},
            {"name": "FilmSims.mod", "enabled": 1, "invalid": 0, "sub_count": 2, "subs": [1, 3, 0, 0, 0, 0, 0, 0]},
            {"name": "Touch.mod", "enabled": 0, "invalid": 0, "sub_count": 0, "subs": [0] * 8},
        ]
        self.pushed_events: list[tuple[int, int, int]] = []
        self.taps: list[tuple[int, int, int]] = []
        self.menu_keys_posted = 0
        self.cleanups: list[int] = []
        self.ev_subs: dict[int, tuple[int, int, int]] = {}
        self.ppf_subs: dict[int, tuple[int, int, int]] = {}
        self.tch_subs: dict[int, tuple[int, int, int]] = {}
        self.uxc_subs: dict[int, tuple[int, str, int, int]] = {}
        self.ui_drains: dict[int, tuple[int, int, int]] = {}
        self.bkup_read_calls: list[tuple[int, int]] = []
        self.bkup_write_calls: list[tuple[int, int]] = []
        self.vfork_calls: list[tuple[str, list[str], list[str]]] = []
        self.killed_pids: list[tuple[int, int]] = []
        self.chmod_calls: list[tuple[str, int]] = []
        self.syscall_events: list[str] = []
        self.next_sub = 1
        self._setup_apis()
        if tgt_idx in self.GOT_MAP:
            vr, vw, or_, ow = self.GOT_MAP[tgt_idx]
            self.uc.mem_write(self.VIEW + vr, struct.pack("<I", self.orig_bkup_r))
            self.uc.mem_write(self.LIBOBJ + or_, struct.pack("<I", self.orig_bkup_r))
            self.uc.mem_write(self.VIEW + vw, struct.pack("<I", self.orig_bkup_w))
            self.uc.mem_write(self.LIBOBJ + ow, struct.pack("<I", self.orig_bkup_w))

        # Syscall virtual filesystem
        got_lines = "".join(
            f"{lo:08x}-{hi:08x} rw-p 00000000 00:00 0 \n" for lo, hi in self.got_pages
        )
        self.files: dict[str, bytes] = {
            "/proc/uptime": b"123.45 456.78\n",
            "/proc/meminfo": b"MemTotal: 524288 kB\n",
            "/proc/self/status": b"Name:\tim.elf\nVmRSS:\t 42000 kB\nThreads:\t 12\n",
            "/proc/mounts": b"tmpfs /tmp_bt tmpfs rw 0 0\n/dev/mmca1 /mnt/sd vfat rw 0 0\n",
            "/tmp_bt/mods/mod_loader.log": b"core_init 7\n",
            "/proc/self/maps": (
                f"{self.TESTCMD:08x}-{self.TESTCMD+0x4000:08x} r-xp 00000000 00:01 1 /usr/lib/libtestcmd.so\n"
                f"{self.VIEW:08x}-{self.VIEW+0x4000:08x} r-xp 00000000 00:01 3 /usr/lib/viewUnified2.so\n"
                f"{self.LIBOBJ:08x}-{self.LIBOBJ+0x4000:08x} r-xp 00000000 00:01 2 /usr/lib/libObj.so\n"
                f"{got_lines}"
                f"{self.mod_base:08x}-{self.mod_base+total_mod:08x} rwxp 00000000 00:00 0 \n"
                f"{self.DATA:08x}-{self.DATA+0x20000:08x} rw-p 00000000 00:00 0 [heap]\n"
                f"{self.OSD:08x}-{self.OSD+640*480*2+0x1000:08x} rw-p 00000000 00:00 0 \n"
                f"f0000000-f0001000 rw-s 00000000 00:05 9 /dev/mem\n"
                f"ffff0000-ffff1000 r-xp 00000000 00:00 0 [vectors]\n"
            ).encode(),
        }
        self.fds: dict[int, list] = {}
        self.next_fd = 10
        self.pipe_bufs: dict[int, bytearray] = {}
        self.fail_vfork = False
        self.in_fork_child = False
        self.fork_child_exit: int | None = None
        self.fork_sigbus_handler: int = 0
        self.fork_parent_regs: dict[int, int] | None = None
        self.fork_child_fds: set[int] = set()
        self.phys_pages: dict[int, bytes] = {}
        self.phys_sigbus_pages: set[int] = set()
        self.phys_mmap_va = 0x62000000
        self.munmap_calls: list[tuple[int, int]] = []
        self.parent_sigactions: dict[int, tuple[int, ...]] = {}
        self.mknod_calls: list[tuple[str, int, int]] = []
        self.sigaltstack_calls: list[tuple[int, int, int]] = []
        self.tgkill_calls: list[tuple[int, int, int]] = []
        self.renames: list[tuple[str, str]] = []
        self.msg_pool = self.DATA + 0x10000
        self.msg_idx = 0
        self.posted_msgs: list[tuple[int, int, int, int]] = []
        self.a7c_stock_hits: list[tuple[int, int, int]] = []
        self.vec_items: list[int] = []
        self.memcpy_calls: list[tuple[int, int, int]] = []

        self.uc.hook_add(UC_HOOK_CODE, self._on_code)
        self.uc.hook_add(UC_HOOK_INTR, self._on_intr)
        # align=4 matches Cortex-A5 SCTLR.A=0 runtime semantics for mod code (see T-75).
        # Struct alignment and strict LDRD/STRD 8-byte checks are verified via pack_mod_v2/smod.py.
        install_arm_align8_trap(self.uc, begin=self.mod_base, end=self.mod_base + total_mod, align=4)

    def _alloc_stub(self, fn) -> int:
        addr = self.STUBS + 0x200 + len(self.stubs_map) * 4
        self.uc.mem_write(addr, b"\x70\x47\x00\xbf")
        self.stubs_map[addr] = fn
        return addr | 1

    def _setup_apis(self) -> None:
        def ui_get_mod(r0, r1, _r2, _r3):
            if r0 >= len(self.mods_list):
                return 0xFFFFFFFF
            m = self.mods_list[r0]
            # MlUiModInfo layout: name[32], folder[24], status[20], enabled, invalid, stale, flags, sub_count, is_action, has_off, pad, sub_vals[8]
            buf = bytearray(32 + 24 + 20 + 8 + 8 + 8 * 136)
            nm = m["name"].encode()
            buf[: len(nm)] = nm
            buf[76] = m["enabled"]
            buf[77] = m["invalid"]
            buf[80] = m["sub_count"]
            for i in range(8):
                buf[84 + i] = m["subs"][i]
            self.uc.mem_write(r1, bytes(buf))
            return 0

        def ui_toggle(r0, _r1, _r2, _r3):
            if r0 >= len(self.mods_list):
                return 0xFFFFFFFF
            self.mods_list[r0]["enabled"] ^= 1
            return self.mods_list[r0]["enabled"]

        def ui_set_sub(r0, r1, r2, _r3):
            if r0 >= len(self.mods_list) or r1 >= 8:
                return 0xFFFFFFFF
            self.mods_list[r0]["subs"][r1] = r2 & 0xFF
            return r2 & 0xFF

        def ui_post_menu(_r0, _r1, _r2, _r3):
            self.menu_keys_posted += 1
            return 1

        def ui_refresh(_r0, _r1, _r2, _r3):
            return 0

        # MlUiApi fields: magic, version, on_mods_tab, enter_seq, menu_ptr, ui_active, mod_count, folder_count, folder_names[4][24]
        self.uc.mem_write(
            self.ui_va,
            struct.pack("<8I", 0x31304955, 1, self.on_mods_tab, self.enter_seq, 0x1000, 0, len(self.mods_list), 0)
            + b"\x00" * (4 * 24)
            + struct.pack(
                "<5I",
                self._alloc_stub(ui_get_mod),
                self._alloc_stub(ui_toggle),
                self._alloc_stub(ui_set_sub),
                self._alloc_stub(ui_post_menu),
                self._alloc_stub(ui_refresh),
            ),
        )

        def ev_sub(r0, _r1, r2, r3):
            h = self.next_sub; self.next_sub += 1
            self.ev_subs[h] = (r0, r2, r3)
            return h

        def ev_unsub(r0, _r1, _r2, _r3):
            self.ev_subs.pop(r0, None)
            return 0

        def push_ev(r0, r1, r2, _r3):
            self.pushed_events.append((r0, r1 & 0xFF, r2 & 0xFF))
            return 1

        def ppf_sub(r0, _r1, r2, r3):
            h = self.next_sub; self.next_sub += 1
            self.ppf_subs[h] = (r0, r2, r3)
            return h

        def ppf_unsub(r0, _r1, _r2, _r3):
            self.ppf_subs.pop(r0, None)
            return 0

        def tch_sub(r0, _r1, r2, r3):
            h = self.next_sub; self.next_sub += 1
            self.tch_subs[h] = (r0, r2, r3)
            return h

        def tch_unsub(r0, _r1, _r2, _r3):
            self.tch_subs.pop(r0, None)
            return 0

        def tch_disp(r0, r1, r2, _r3):
            self.taps.append((r0, r1, r2))
            return 0

        def get_oril(_r0, _r1, _r2, _r3):
            return 0

        def query_lv(_r0, _r1, _r2, _r3):
            return self.live_view

        def get_wgt(r0, r1, r2, r3):
            self.uc.mem_write(r3, struct.pack("<I", 0))
            w_addr = self.DATA + 0x5000
            self.uc.mem_write(w_addr, struct.pack("<I", self.LIBOBJ + 0x1234))
            return w_addr

        def noop(_r0, _r1, _r2, _r3):
            return 0

        def uxc_reg(r0, r1, r2, r3):
            h = self.next_sub; self.next_sub += 1
            nm = self._read_cstr(r1) if r1 else ""
            self.uxc_subs[h] = (r0, nm, r2, r3)
            return h

        def uxc_unreg(r0, _r1, _r2, _r3):
            self.uxc_subs.pop(r0, None)
            return 0

        def ui_drain_reg(r0, r1, r2, _r3):
            h = self.next_sub; self.next_sub += 1
            self.ui_drains[h] = (r0, r1, r2)
            return h

        def ui_drain_unreg(r0, _r1, _r2, _r3):
            self.ui_drains.pop(r0, None)
            return 0

        def orig_bkup_r(r0, r1, _r2, _r3):
            self.bkup_read_calls.append((r0, r1))
            if r1:
                self.uc.mem_write(r1, b"\x5A")
            return 0

        def orig_bkup_w(r0, r1, _r2, _r3):
            self.bkup_write_calls.append((r0, r1))
            return 0

        self.orig_bkup_r = self._alloc_stub(orig_bkup_r)
        self.orig_bkup_w = self._alloc_stub(orig_bkup_w)

        def cleanup(r0, _r1, _r2, _r3):
            self.cleanups.append(r0)
            for d in (self.ev_subs, self.ppf_subs, self.tch_subs, self.uxc_subs, self.ui_drains):
                for k in [k for k, v in d.items() if v[0] == r0]:
                    del d[k]
            return 1

        # MlBusApi (v1 = 22 words, v2 = 24 words); BUS1 is append-only, so v3 keeps the same
        # v2 field offsets and adds v3 function pointers/caps after them.
        caps = 0x3F
        if self.bus_ver >= 3:
            caps |= (1 << 6) | (1 << 7)  # v2 UI_DISPATCH + v3 RAW_INPUT, matches core 0xFF
        words = [
            0x31535542, self.bus_ver, caps, 0,
            self._alloc_stub(ev_sub),
            self._alloc_stub(ev_unsub),
            self._alloc_stub(push_ev),
            self._alloc_stub(noop),
            self._alloc_stub(noop),
            self._alloc_stub(ppf_sub),
            self._alloc_stub(ppf_unsub),
            self._alloc_stub(tch_sub),
            self._alloc_stub(tch_unsub),
            self._alloc_stub(tch_disp),
            self._alloc_stub(get_oril),
            self._alloc_stub(query_lv),
            self._alloc_stub(get_wgt),
            self._alloc_stub(noop),
            self._alloc_stub(noop),
            self._alloc_stub(uxc_reg),
            self._alloc_stub(uxc_unreg),
            self._alloc_stub(cleanup),
        ]
        if self.bus_ver >= 2:
            words.extend([self._alloc_stub(ui_drain_reg), self._alloc_stub(ui_drain_unreg)])
        self.uc.mem_write(self.bus_va, struct.pack(f"<{len(words)}I", *words))

    def _ret(self, val: int = 0) -> None:
        self.uc.reg_write(A.UC_ARM_REG_R0, val & 0xFFFFFFFF)
        self.uc.reg_write(A.UC_ARM_REG_PC, self.uc.reg_read(A.UC_ARM_REG_LR))

    def _read_cstr(self, addr: int) -> str:
        out = bytearray()
        while True:
            b = bytes(self.uc.mem_read(addr, 1))
            if b == b"\0":
                break
            out += b
            addr += 1
        return out.decode("ascii", errors="replace")

    def _on_code(self, uc: Uc, pc: int, _sz: int, _user) -> None:
        if pc == self.STOP:
            uc.emu_stop()
        elif pc in self.stubs_map:
            r0 = uc.reg_read(A.UC_ARM_REG_R0)
            r1 = uc.reg_read(A.UC_ARM_REG_R1)
            r2 = uc.reg_read(A.UC_ARM_REG_R2)
            r3 = uc.reg_read(A.UC_ARM_REG_R3)
            self._ret(self.stubs_map[pc](r0, r1, r2, r3))
        elif pc == self.stub_a7c_next:
            self.a7c_stock_hits.append((
                uc.reg_read(A.UC_ARM_REG_R0),
                uc.reg_read(A.UC_ARM_REG_R1),
                uc.reg_read(A.UC_ARM_REG_R2),
            ))
            # Unwind displaced push.w {r4-r8, sb, lr} (7 words) and return 0x77.
            sp = uc.reg_read(A.UC_ARM_REG_SP)
            lr = struct.unpack("<I", uc.mem_read(sp + 24, 4))[0]
            uc.reg_write(A.UC_ARM_REG_SP, sp + 28)
            uc.reg_write(A.UC_ARM_REG_LR, lr)
            self._ret(0x77)
        elif pc == self.stub_valloc:
            slot = uc.reg_read(A.UC_ARM_REG_R1)
            msg = self.msg_pool + (self.msg_idx % 64) * 32
            self.msg_idx += 1
            uc.mem_write(slot, struct.pack("<I", msg + 4))
            self._ret(0)
        elif pc == self.stub_snd:
            q = uc.reg_read(A.UC_ARM_REG_R0)
            m = uc.reg_read(A.UC_ARM_REG_R1)
            mid = struct.unpack("<I", uc.mem_read(m - 4, 4))[0]
            phys, _p1, state, _p2 = struct.unpack("<4I", uc.mem_read(m, 16))
            self.posted_msgs.append((q, mid, phys, struct.unpack("<i", struct.pack("<I", state))[0]))
            self._ret(0)
        elif pc == self.stub_vec_push:
            ptr = uc.reg_read(A.UC_ARM_REG_R1)
            self.vec_items.append(struct.unpack("<H", uc.mem_read(ptr, 2))[0])
            self._ret(0)
        elif pc == self.stub_memcpy:
            dst = uc.reg_read(A.UC_ARM_REG_R0)
            src = uc.reg_read(A.UC_ARM_REG_R1)
            n = uc.reg_read(A.UC_ARM_REG_R2)
            self.memcpy_calls.append((dst, src, n))
            uc.mem_write(dst, bytes(uc.mem_read(src, n)))
            self._ret(dst)

    def _on_intr(self, uc: Uc, _intno: int, _user) -> None:
        nr = uc.reg_read(A.UC_ARM_REG_R7)
        a0 = uc.reg_read(A.UC_ARM_REG_R0)
        a1 = uc.reg_read(A.UC_ARM_REG_R1)
        a2 = uc.reg_read(A.UC_ARM_REG_R2)
        res = 0
        if nr == 1 and self.in_fork_child:  # _exit inside forked child -> restore parent
            self.fork_child_exit = a0 & 0xFF
            self.in_fork_child = False
            saved_regs, saved_fds, resume_pc, sp_lo, saved_stk = self.fork_parent_regs
            self.fork_parent_regs = None
            uc.mem_write(sp_lo, saved_stk)
            for reg, val in saved_regs.items():
                uc.reg_write(reg, val)
            self.fds = saved_fds
            self._last_fork_pid = 1001
            self._last_fork_ws = (self.fork_child_exit if self.fork_child_exit is not None else 1) << 8
            uc.reg_write(A.UC_ARM_REG_R0, self._last_fork_pid)
            uc.reg_write(A.UC_ARM_REG_PC, resume_pc)
            return
        if nr == 2:  # __NR_fork — run child in same emu_start loop, restore parent on _exit
            saved_regs = {
                reg: uc.reg_read(reg)
                for reg in (
                    A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3,
                    A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R6, A.UC_ARM_REG_R7,
                    A.UC_ARM_REG_R8, A.UC_ARM_REG_R9, A.UC_ARM_REG_R10, A.UC_ARM_REG_R11,
                    A.UC_ARM_REG_R12, A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC,
                    A.UC_ARM_REG_CPSR,
                )
            }
            sp_lo = saved_regs[A.UC_ARM_REG_SP]
            saved_stk = bytes(uc.mem_read(sp_lo, 0x400))
            resume_pc = saved_regs[A.UC_ARM_REG_PC] | 1  # Unicorn already points PC past svc #0
            self.fork_parent_regs = (saved_regs, dict(self.fds), resume_pc, sp_lo, saved_stk)
            self.in_fork_child = True
            self.fork_child_exit = None
            self.fork_sigbus_handler = 0
            self.fork_child_fds.clear()
            uc.reg_write(A.UC_ARM_REG_R0, 0)
            return
        if nr == 5:  # open
            path = self._read_cstr(a0)
            if path == "/dev/mem":
                if not self.in_fork_child:
                    raise AssertionError("forbidden open('/dev/mem') in parent process!")
                fd = self.next_fd; self.next_fd += 1
                self.fds[fd] = ["devmem", path]
                self.fork_child_fds.add(fd)
                res = fd
            elif path == "/dev/stream" or path.startswith("/sys/"):
                res = -13  # Should never even be opened by PrismLink!
                raise AssertionError(f"forbidden open({path!r})")
            elif a1 & 0x241 == 0x241:
                self.files[path] = b""
                fd = self.next_fd; self.next_fd += 1
                self.fds[fd] = ["w", path]
                res = fd
            elif a1 == 0x201:  # O_WRONLY | O_TRUNC (no O_CREAT)
                if path not in self.files:
                    res = -2
                else:
                    self.files[path] = b""
                    fd = self.next_fd; self.next_fd += 1
                    self.fds[fd] = ["w", path]
                    res = fd
            elif a1 & 0x441 == 0x441:
                self.files.setdefault(path, b"")
                fd = self.next_fd; self.next_fd += 1
                self.fds[fd] = ["w", path]
                res = fd
            elif path in self.files and (a1 & 3) == 1:  # O_WRONLY (e.g. char device node)
                fd = self.next_fd; self.next_fd += 1
                self.fds[fd] = ["w", path]
                res = fd
            elif path in self.files:
                fd = self.next_fd; self.next_fd += 1
                self.fds[fd] = ["r", path, 0]
                res = fd
            else:
                res = -2
        elif nr == 3:  # read
            ent = self.fds.get(a0)
            if not ent:
                res = -9
            elif ent[0] == "pr":
                buf = self.pipe_bufs[ent[1]]
                chunk = bytes(buf[:a2])
                del buf[: len(chunk)]
                uc.mem_write(a1, chunk)
                res = len(chunk)
            else:
                data = self.files.get(ent[1], b"")
                off = ent[2]
                chunk = data[off : off + a2]
                ent[2] = off + len(chunk)
                if chunk:
                    uc.mem_write(a1, chunk)
                res = len(chunk)
        elif nr == 4:  # write
            ent = self.fds.get(a0)
            if not ent:
                res = -9
            elif ent[0] == "pw":
                try:
                    data = bytes(uc.mem_read(a1, a2))
                except Exception:
                    res = -14  # -EFAULT (matches kernel pipe copy behavior)
                else:
                    self.pipe_bufs[ent[1]].extend(data)
                    res = len(data)
            else:
                self.files[ent[1]] = self.files.get(ent[1], b"") + bytes(uc.mem_read(a1, a2))
                res = a2
        elif nr == 6:  # close
            self.fds.pop(a0, None)
            res = 0
        elif nr == 10:  # unlink
            self.files.pop(self._read_cstr(a0), None)
            res = 0
        elif nr == 19:  # lseek
            ent = self.fds.get(a0)
            off = struct.unpack("<i", struct.pack("<I", a1))[0]
            if ent and ent[0] in ("r", "w"):
                cur = ent[2] if ent[0] == "r" else len(self.files.get(ent[1], b""))
                end = len(self.files.get(ent[1], b""))
                if a2 == 0:  # SEEK_SET
                    new_off = off
                elif a2 == 1:  # SEEK_CUR
                    new_off = cur + off
                elif a2 == 2:  # SEEK_END
                    new_off = end + off
                else:
                    new_off = -22  # -EINVAL
                if new_off < 0:
                    res = -22
                else:
                    if ent[0] == "r":
                        ent[2] = new_off
                    res = new_off
            else:
                res = -9
        elif nr == 38:  # rename
            oldp, newp = self._read_cstr(a0), self._read_cstr(a1)
            self.renames.append((oldp, newp))
            self.syscall_events.append(f"rename:{newp}")
            if oldp in self.files:
                self.files[newp] = self.files.pop(oldp)
                res = 0
            else:
                res = -2
        elif nr == 39:  # mkdir
            res = 0
        elif nr == 42:  # pipe
            rfd = self.next_fd; wfd = self.next_fd + 1; self.next_fd += 2
            self.pipe_bufs[rfd] = bytearray()
            self.fds[rfd] = ["pr", rfd]
            self.fds[wfd] = ["pw", rfd]
            uc.mem_write(a0, struct.pack("<2I", rfd, wfd))
            res = 0
        elif nr == 15:  # chmod
            self.chmod_calls.append((self._read_cstr(a0), a1))
            res = 0
        elif nr == 37:  # kill
            self.killed_pids.append((a0, a1))
            res = 0
        elif nr == 93:  # ftruncate
            ent = self.fds.get(a0)
            if ent and ent[0] == "w":
                cur = self.files.get(ent[1], b"")
                self.files[ent[1]] = cur[:a1]
                res = 0
            else:
                res = -9
        elif nr == 14:  # mknod
            path = self._read_cstr(a0)
            self.mknod_calls.append((path, a1, a2))
            self.files.setdefault(path, b"")
            res = 0
        elif nr == 174:  # rt_sigaction
            if self.in_fork_child:
                if a0 == 7:  # SIGBUS
                    self.fork_sigbus_handler = struct.unpack("<I", uc.mem_read(a1, 4))[0]
            else:
                if a2:
                    saved = self.parent_sigactions.get(a0, (0x11223300 + a0, 0, 0, 0, 0))
                    uc.mem_write(a2, struct.pack("<5I", *saved))
                if a1:
                    self.parent_sigactions[a0] = struct.unpack("<5I", uc.mem_read(a1, 20))
            res = 0
        elif nr == 186:  # sigaltstack
            if a0:
                self.sigaltstack_calls.append(struct.unpack("<3I", uc.mem_read(a0, 12)))
            res = 0
        elif nr == 268:  # tgkill
            self.tgkill_calls.append((a0, a1, a2))
            res = 0
        elif nr == 266:  # statfs64
            # f_type(4), f_bsize(4), f_blocks(8), f_bfree(8), f_bavail(8) -> 512 KiB free
            buf = bytearray(88)
            struct.pack_into("<IIQQQ", buf, 0, 0x01021994, 4096, 256, 128, 128)
            uc.mem_write(a2, bytes(buf))
            res = 0
        elif nr == 114:  # wait4 (return 0 on WNOHANG while child has not been killed)
            if hasattr(self, "_last_fork_pid") and a0 == self._last_fork_pid:
                if a1:
                    uc.mem_write(a1, struct.pack("<I", self._last_fork_ws))
                res = a0
            else:
                res = a0 if (not (a2 & 1) or any(p == a0 for p, _ in self.killed_pids)) else 0
        elif nr == 118:  # fsync
            res = 0
        elif nr == 11:  # execve (mocked child path inside pl_vfork_exec)
            path = self._read_cstr(a0)
            def read_strv(ptr):
                out = []
                while ptr:
                    sp = struct.unpack("<I", uc.mem_read(ptr, 4))[0]
                    if not sp:
                        break
                    out.append(self._read_cstr(sp))
                    ptr += 4
                return out
            self.vfork_calls.append((path, read_strv(a1), read_strv(a2)))
            res = 0
        elif nr == 120:  # clone (thread returns fake tid 777; vfork records child intent)
            if a0 & 0x4000:
                if self.fail_vfork:
                    self.syscall_events.append("vfork_fail")
                    res = -12  # -ENOMEM
                else:
                    self.syscall_events.append("vfork")
                    res = 999
            else:
                self.syscall_events.append("clone")
                res = 777
        elif nr == 162:  # nanosleep
            res = 0
        elif nr == 192:  # mmap2
            a4 = uc.reg_read(A.UC_ARM_REG_R4)
            a5 = uc.reg_read(A.UC_ARM_REG_R5)
            ent = self.fds.get(a4) if a4 != 0xFFFFFFFF else None
            if ent and ent[0] == "devmem":
                assert self.in_fork_child, "/dev/mem mmap2 only allowed in forked child!"
                pfn = a5 & 0xFFFFF
                if pfn in self.phys_sigbus_pages:
                    # Simulate Linux SIGBUS delivery: signum=7 in r0 -> handler.
                    assert self.fork_sigbus_handler, "SIGBUS with no handler!"
                    uc.reg_write(A.UC_ARM_REG_R0, 7)
                    uc.reg_write(A.UC_ARM_REG_PC, self.fork_sigbus_handler | 1)
                    return
                va = self.phys_mmap_va
                self.phys_mmap_va += 0x2000
                uc.mem_map(va, 0x1000)
                data = self.phys_pages.get(pfn, b"\x00" * 0x1000)
                uc.mem_write(va, (data + b"\x00" * 0x1000)[:0x1000])
                res = va
            else:
                if not hasattr(self, "_mmap_next"):
                    self._mmap_next = self.DATA + 0x20000
                sz = (a1 + 0xFFF) & ~0xFFF
                addr = self._mmap_next
                self._mmap_next += sz + 0x1000
                self.uc.mem_map(addr, sz)
                res = addr
        elif nr == 91:  # munmap
            self.munmap_calls.append((a0, a1))
            res = 0
        elif nr == 20:  # getpid
            res = 157
        elif nr == 224:  # gettid
            res = self.cur_tid
        uc.reg_write(A.UC_ARM_REG_R0, res & 0xFFFFFFFF)

    def call(self, addr: int, *args: int, max_insns: int = 500000) -> int:
        sp = self.STACK + 0x18000
        if len(args) > 4:
            extra = args[4:]
            sp -= len(extra) * 4
            sp &= ~7
            for i, val in enumerate(extra):
                self.uc.mem_write(sp + i * 4, struct.pack("<I", val & 0xFFFFFFFF))
        self.uc.reg_write(A.UC_ARM_REG_SP, sp)
        self.uc.reg_write(A.UC_ARM_REG_LR, self.STOP | 1)
        regs = (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3)
        for reg, val in zip(regs, args):
            self.uc.reg_write(reg, val & 0xFFFFFFFF)
        self.uc.emu_start(addr | 1, self.STOP, count=max_insns)
        return self.uc.reg_read(A.UC_ARM_REG_R0)

    def sym(self, name: str) -> int:
        return self.mod_base + (self.syms[name] & ~1)

    def set_keypad_en(self, val: int) -> None:
        self.uc.mem_write(self.bss + PL_OFF_KEYPAD_EN, struct.pack("<I", val))

    def read_u32(self, addr: int) -> int:
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def read_cmd_ring(self) -> list[int]:
        head = self.read_u32(self.bss + PL_OFF_CMD_HEAD)
        tail = self.read_u32(self.bss + PL_OFF_CMD_TAIL)
        out = []
        while tail != head:
            out.append(struct.unpack("<H", self.uc.mem_read(self.bss + PL_OFF_CMD_RING + (tail & 15) * 2, 2))[0])
            tail += 1
        self.uc.mem_write(self.bss + PL_OFF_CMD_TAIL, struct.pack("<I", tail))
        return out


class TestPrismLinkUnicorn(unittest.TestCase):
    def test_header_and_tgt1_contract(self) -> None:
        raw = MOD_PATH.read_bytes()
        self.assertLess(len(raw), 49152)
        self.assertLessEqual(len(raw), 33280)  # PR 1A.4 + E2600019 (15,872 B headroom to 48 KiB)
        self.assertEqual(struct.unpack_from("<I", raw, 44)[0] % 8, 0)  # code_size aligned 8 (E2600006)
        info = parse_mod_header_and_tgt1(raw)
        self.assertEqual(info["name"], "Prism Link (Dev)")
        self.assertEqual(info["flags"], 64 | 256)  # TGT1 | BUS1, NO AUTO_ON, NO SMNU
        self.assertEqual(info["nh"], 0)
        self.assertEqual(info["tbss"], 0)
        self.assertEqual(len(info["entries"]), 7)
        self.assertEqual(info["aux"][1], 0xFA005A12)
        self.assertEqual(info["aux"][3], 0xFA0072F6)
        self.assertEqual(info["aux"][6], 0xFA006288)
        # Cave-first ordering checks (all 8 hooks per target: 4 keypad + 4 PTP 0x9209/0x9205)
        self.assertEqual(
            [h[1] for h in info["entries"][0]["hooks"]],
            [0x81AE68, 0x81AE70, 0x691D8C, 0x6930BE, 0x81AE78, 0x81AE80, 0x6AF990, 0x6B1FB8],
        )
        self.assertEqual(
            [h[1] for h in info["entries"][1]["hooks"]],
            [0x11110, 0xD23E, 0xB522, 0xD28C, 0x11118, 0x11120, 0xFE46, 0xFC3C],
        )
        self.assertEqual(
            [h[1] for h in info["entries"][3]["hooks"]],
            [0x110EC, 0xD212, 0xB4FE, 0xD230, 0x110F4, 0x110FC, 0xFE22, 0xFC18],
        )
        self.assertEqual(
            [h[1] for h in info["entries"][6]["hooks"]],
            [0x81E394, 0x81E39C, 0x694794, 0x695ACE, 0x81E3A4, 0x81E3AC, 0x6B2378, 0x6B4A2C],
        )
        # Non-zero RX tail caves must record real original bytes!
        self.assertNotEqual(info["entries"][1]["hooks"][0][4], b"\x00" * 8)
        self.assertNotEqual(info["entries"][3]["hooks"][0][4], b"\x00" * 8)
        # Tools-only entries have zero hooks.
        for ti in (4, 5):
            self.assertEqual(info["entries"][ti]["hooks"], [])

    def test_a7c_hooks_dual_base(self) -> None:
        for base in (0x40000000, 0x48123000):
            h = PrismLinkUnicorn(base, tgt_idx=0)
            data_slot = h.DATA + 0x800
            val_slot = h.DATA + 0x804
            h.uc.mem_write(data_slot, struct.pack("<I", val_slot))

            # keypad_en = 0 -> ALL 65,536 codes pass through!
            h.set_keypad_en(0)
            h.uc.mem_write(val_slot, b"\x01\x00")
            for code in (0x0000, 0x5007, 0xD2F0, 0xD2F1, 0xD2FD, 0xD2FE, 0xD2FF, 0xD300, 0xFFFF):
                rc = h.call(h.sym("pl_a7c_ctrl"), code, 2, data_slot)
                self.assertEqual(rc, 0x77, f"base={base:#x} code={code:#x}")
            self.assertEqual(len(h.a7c_stock_hits), 9)
            self.assertEqual(h.posted_msgs, [])

            # adv_hook when keypad_en = 0 appends 0 codes (only terminator)
            h.vec_items.clear()
            zptr = h.DATA + 0x810
            h.uc.mem_write(zptr, b"\x00\x00")
            h.call(h.sym("pl_a7c_adv"), h.DATA + 0x900, zptr)
            self.assertEqual(h.vec_items, [0x0000])

            # keypad_en = 1 -> adv_hook appends 0xD2F1..0xD2FF + terminator
            h.set_keypad_en(1)
            h.vec_items.clear()
            h.call(h.sym("pl_a7c_adv"), h.DATA + 0x900, zptr)
            self.assertEqual(h.vec_items, list(range(0xD2F1, 0xD300)) + [0x0000])

            # Keypad dispatch 0xD2F1..0xD2FB (value=1 -> down+up, value=2 -> none)
            for idx, code in enumerate(range(0xD2F1, 0xD2FC)):
                h.posted_msgs.clear()
                h.uc.mem_write(val_slot, b"\x01\x00")
                self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), code, 2, data_slot), 0)
                self.assertEqual(h.posted_msgs, [(QUEUE_ID, MSG_ID, EXPECTED_PHYS[idx], 1), (QUEUE_ID, MSG_ID, EXPECTED_PHYS[idx], 0)])
                h.posted_msgs.clear()
                h.uc.mem_write(val_slot, b"\x02\x00")
                self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), code, 2, data_slot), 0)
                self.assertEqual(h.posted_msgs, [])

            # Wheel signed detents: +2 and -3
            h.posted_msgs.clear()
            h.uc.mem_write(val_slot, b"\x02\x00")
            h.call(h.sym("pl_a7c_ctrl"), 0xD2FC, 2, data_slot)
            self.assertEqual(h.posted_msgs, [(QUEUE_ID, MSG_ID, 0x10000016, 24), (QUEUE_ID, MSG_ID, 0x10000016, 0)] * 2)

            h.posted_msgs.clear()
            h.uc.mem_write(val_slot, b"\xfd\xff")  # -3
            h.call(h.sym("pl_a7c_ctrl"), 0xD2FD, 2, data_slot)
            self.assertEqual(h.posted_msgs, [(QUEUE_ID, MSG_ID, 0x10000017, -24), (QUEUE_ID, MSG_ID, 0x10000017, 0)] * 3)

            # 0xD2FF 8-bit latch + 0xD2FE 8-bit op (unsigned 0xAB, 0x0A -> 0x0AAB, then latch cleared!)
            h.uc.mem_write(val_slot, bytes([0xAB, 0]))
            self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), 0xD2FF, 2, data_slot), 0)
            h.uc.mem_write(val_slot, bytes([0x0A, 0]))
            self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), 0xD2FE, 2, data_slot), 0)
            h.uc.mem_write(val_slot, bytes([0x01, 0]))
            self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), 0xD2FE, 2, data_slot), 0)
            self.assertEqual(h.read_cmd_ring(), [0x0AAB, 0x0100])

            # Bad arg (size == 0) returns stock error 4
            self.assertEqual(h.call(h.sym("pl_a7c_ctrl"), 0xD2F1, 0, data_slot), 4)

    def test_a64_hooks_dual_base(self) -> None:
        for base in (0x40000000, 0x48123000):
            h = PrismLinkUnicorn(base, tgt_idx=1)

            # Exhaustive 65,536-code pass-through when keypad_en = 0
            h.set_keypad_en(0)
            interesting = set(range(0xD200, 0xD310)) | set(A64_STOCK_ROWS) | {0, 1, 0xFFFF}
            for code in sorted(interesting):
                for val in (-1, 0, 1):
                    # Match ARM AAPCS sign-extension of `schar value`.
                    got = h.call(h.sym("pl_a64_c2k"), code, val & 0xFFFFFFFF)
                    self.assertEqual(got, ref_a64_c2k(code, val), f"base={base:#x} code={code:#x} val={val}")

            # adv_hook bounds check: allocation grows from +1 to +16 (15 codes)
            dst, src = h.DATA + 0x100, h.DATA + 0x200
            stock = struct.pack("<3H", 0x5007, 0x5010, 0xD200)
            h.uc.mem_write(src, stock)
            h.uc.mem_write(dst, b"\xAA" * (len(stock) + 32))
            h.call(h.sym("pl_a64_adv"), dst, src, len(stock))
            self.assertEqual(bytes(h.uc.mem_read(dst, len(stock) + 2)), stock + b"\xAA\xAA")

            h.set_keypad_en(1)
            h.uc.mem_write(dst, b"\x00" * (len(stock) + 32))
            h.call(h.sym("pl_a64_adv"), dst, src, len(stock))
            expected = stock + struct.pack("<15H", *range(0xD2F1, 0xD300))
            self.assertEqual(bytes(h.uc.mem_read(dst, len(expected) + 2)), expected + b"\x00\x00")

            # 0xD2FF/0xD2FE full unsigned byte preservation (0xFE latch, 0x0C op)
            h.call(h.sym("pl_a64_c2k"), 0xD2FF, 0xFE)
            h.call(h.sym("pl_a64_c2k"), 0xD2FE, 0x0C)
            self.assertEqual(h.read_cmd_ring(), [0x0CFE])

    def test_a7m3_and_zve10_hooks(self) -> None:
        h7 = PrismLinkUnicorn(0x40000000, tgt_idx=3)
        h7.set_keypad_en(0)
        for code in sorted(set(range(0xD2B0, 0xD2E0)) | set(A64_STOCK_ROWS) | {0, 0xFFFF}):
            for val in (-1, 0, 1):
                got = h7.call(h7.sym("pl_a7m3_c2k"), code, val & 0xFFFFFFFF)
                self.assertEqual(got, ref_a7m3_c2k(code, val), f"code={code:#x} val={val}")
        # Key behavioral diff vs ILCE-6400: 0xD2D9 returns 0 on ILCE-7M3 4.04.
        self.assertEqual(h7.call(h7.sym("pl_a7m3_c2k"), 0xD2D9, 1), 0)
        h7.set_keypad_en(1)
        h7.call(h7.sym("pl_a7m3_c2k"), 0xD2FF, 0x01)
        h7.call(h7.sym("pl_a7m3_c2k"), 0xD2FE, 0x09)
        self.assertEqual(h7.read_cmd_ring(), [0x0901])

        hz = PrismLinkUnicorn(0x48123000, tgt_idx=6)
        hz.call(hz.sym("pl_on"), 1)
        st = json.loads(hz.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["body"], "zv_e10_203")
        self.assertTrue(st["hooks"])
        self.assertFalse(st["verified"])  # Honest: not yet live-verified on ZV-E10
        self.assertTrue(st["keypad_en"])

    def test_phase2_usb_gfx_hud_shot_uxc_uidrain_dbg_and_startup_order(self) -> None:
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.call(h.sym("pl_on"), 1)
        # Startup race fix: selftest.txt and status.json MUST be renamed before clone().
        ev_selftest = h.syscall_events.index("rename:/tmp_bt/prism/selftest.txt")
        ev_status = h.syscall_events.index("rename:/tmp_bt/prism/status.json")
        ev_clone = h.syscall_events.index("clone")
        self.assertLess(ev_selftest, ev_clone)
        self.assertLess(ev_status, ev_clone)

        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["ver"], 2)
        self.assertTrue(st["ml_ctrl_en"])
        self.assertEqual(len(h.ui_drains), 1)
        self.assertIn("shot", st["cmds"])
        self.assertNotIn("gfx-off", st["cmds"])

        # USB GOT override: pcremote -> msc -> Bkup_Write auto-clear -> stock restore
        h.files["/tmp_bt/prism/cmd"] = b"@70 usb pcremote\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("usb_pcremote", h.files["/tmp_bt/prism/results.txt"].decode())
        out_slot = h.DATA + 0x700
        vr, vw, or_, ow = h.GOT_MAP[0]
        self.assertEqual(h.read_u32(h.VIEW + vr), h.read_u32(h.LIBOBJ + or_))
        wrap_r = h.read_u32(h.VIEW + vr)
        wrap_w = h.read_u32(h.VIEW + vw)
        self.assertEqual(h.call(wrap_r, 0x0107001F, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x04")  # USBREMOTEPC
        self.assertEqual(h.call(wrap_r, 0x01071C92, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x01")  # On
        self.assertEqual(h.call(wrap_r, 0x01071C93, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x00")  # USB
        self.assertEqual(h.call(wrap_r, 0x01070001, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x5A")  # passthrough
        h.files["/tmp_bt/prism/cmd"] = b"@71 usb msc\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.call(wrap_r, 0x0107001F, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x02")  # USBMASSSTORAGE
        # Manual Bkup_Write clears usb_override back to 0!
        h.call(wrap_w, 0x0107001F, out_slot)
        self.assertEqual(h.read_u32(h.bss + PL_OFF_USB_OVERRIDE), 0)
        self.assertEqual(h.call(wrap_r, 0x0107001F, out_slot), 0)
        self.assertEqual(bytes(h.uc.mem_read(out_slot, 1)), b"\x5A")
        h.files["/tmp_bt/prism/cmd"] = b"@72 usb stock\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.read_u32(h.VIEW + vr), h.orig_bkup_r)
        self.assertEqual(h.read_u32(h.LIBOBJ + or_), h.orig_bkup_r)
        self.assertEqual(h.read_u32(h.VIEW + vw), h.orig_bkup_w)
        self.assertEqual(h.read_u32(h.LIBOBJ + ow), h.orig_bkup_w)

        # /dev/stream VMA discovery (osd_src=2): 640x480 RGBA4444 (gfx-off removed in Phase 1).
        h.files["/tmp_bt/prism/cmd"] = b"@73 gfx-off 0x100\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("ERR_ARGS unknown_cmd", h.files["/tmp_bt/prism/results.txt"].decode())

        h.files["/proc/self/maps"] += (
            f"{h.OSD:08x}-{h.OSD + 0x96000:08x} rw-s 23a80000 00:05 1 /dev/stream\n".encode()
        )
        # Seed OSD pixel 0 with RGBA4444 red (0xF00F) and pixel 1 with green (0x0F0F).
        h.uc.mem_write(h.OSD, struct.pack("<2H", 0xF00F, 0x0F0F))

        h.files["/tmp_bt/prism/cmd"] = b"@74 shot buf\n@741 shot cancel\n@end\n"
        h.call(h.sym("pl_test_tick"))
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual((st["osd_src"], st["osd_w"], st["osd_h"]), (2, 640, 480))

        # HUD pixel drawing on PPF when live_view == 1
        h.live_view = 1
        h.files["/tmp_bt/prism/cmd"] = b"@75 hud full\n@end\n"
        h.call(h.sym("pl_test_tick"))
        _owner, ppf_cb, ppf_user = next(iter(h.ppf_subs.values()))
        h.call(ppf_cb, 0, ppf_user)
        h.files["/tmp_bt/prism/cmd"] = b"@76 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["hud_draws"], 1)

        # Default shot ram: 320x240 raw RGBA4444 (153,616 B PLSH — fits comfortably in 1 MiB /tmp_bt)
        h.files["/tmp_bt/prism/cmd"] = b"@77 shot ram\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_armed_ram_raw", h.files["/tmp_bt/prism/results.txt"].decode())
        for _ in range(21):
            h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        h.call(h.sym("pl_test_tick"), max_insns=20_000_000)
        raw_shot = h.files["/tmp_bt/prism/shot.bin"]
        self.assertEqual(struct.unpack_from("<IIII", raw_shot, 0), (0x48534C50, 320, 240, 1))
        self.assertEqual(len(raw_shot), 16 + 320 * 240 * 2)
        self.assertNotIn("/tmp_bt/prism/shot.ppm", h.files)

        # Full-res raw PLSH RAM shot (640x480 RGBA4444, exact 0xF00F / 0x0F0F pixel check)
        h.files["/tmp_bt/prism/cmd"] = b"@770 shot ram full\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_armed_ram_raw", h.files["/tmp_bt/prism/results.txt"].decode())
        for _ in range(21):
            h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        h.call(h.sym("pl_test_tick"), max_insns=20_000_000)
        full_shot = h.files["/tmp_bt/prism/shot.bin"]
        self.assertEqual(struct.unpack_from("<IIII", full_shot, 0), (0x48534C50, 640, 480, 1))
        self.assertEqual(len(full_shot), 16 + 640 * 480 * 2)
        self.assertEqual(struct.unpack_from("<2H", full_shot, 16), (0xF00F, 0x0F0F))
        self.assertNotIn("/tmp_bt/prism/shot.ppm", h.files)

        # Backwards-compat alias: shot ram half -> 320x240 raw PLSH shot.bin (never writes shot.ppm)
        h.files["/tmp_bt/prism/cmd"] = b"@771 shot ram half\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_armed_ram_raw", h.files["/tmp_bt/prism/results.txt"].decode())
        for _ in range(21):
            h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        h.call(h.sym("pl_test_tick"), max_insns=20_000_000)
        half_shot = h.files["/tmp_bt/prism/shot.bin"]
        self.assertEqual(struct.unpack_from("<IIII", half_shot, 0), (0x48534C50, 320, 240, 1))
        self.assertEqual(len(half_shot), 16 + 320 * 240 * 2)
        self.assertNotIn("/tmp_bt/prism/shot.ppm", h.files)

        # Zero-tmpfs shot buf: sets shot_ready=1 with NO /tmp_bt write, streamed via 0x9203 chan 8
        h.files.pop("/tmp_bt/prism/shot.bin", None)
        h.files.pop("/tmp_bt/prism/shot.ppm", None)
        h.files["/tmp_bt/prism/cmd"] = b"@772 shot buf\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_armed_buf", h.files["/tmp_bt/prism/results.txt"].decode())
        for _ in range(21):
            h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        h.call(h.sym("pl_test_tick"), max_insns=20_000_000)
        self.assertIn("shot_buf_ready", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertNotIn("/tmp_bt/prism/shot.bin", h.files)
        self.assertNotIn("/tmp_bt/prism/shot.ppm", h.files)

        # Bidirectional PTP 0x9203/0x9205 (0xD2FE) trampolines
        in_ptr = h.DATA + 0x8000
        out_ptr_slot = h.DATA + 0x8400
        out_buf = h.DATA + 0x9000
        h.uc.mem_map(0x28000000, 0x10000)
        orig_gd_stub = 0x28000000
        orig_sv_stub = 0x28000020
        # Return 0x12345678 / 0x23456789 from stock stubs (ARM Thumb: ldr r0, [pc, #0]; bx lr)
        h.uc.mem_write(orig_gd_stub, struct.pack("<HHI", 0x4800, 0x4770, 0x12345678))
        h.uc.mem_write(orig_sv_stub, struct.pack("<HHI", 0x4800, 0x4770, 0x23456789))
        h.uc.mem_write(h.sym("wp_orig_get_desc"), struct.pack("<I", orig_gd_stub | 1))
        h.uc.mem_write(h.sym("wp_orig_set_val"), struct.pack("<I", orig_sv_stub | 1))
        get_desc_fn = h.sym("pl_ptp_get_desc") | 1
        set_val_fn = h.sym("pl_ptp_set_val") | 1
        # Disarmed 0x9209 and non-0xD2FE 0x9205 pass straight through to stock
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 0x1000), 0x12345678)
        self.assertEqual(h.call(set_val_fn, 0x5005, 8, out_ptr_slot), 0x23456789)
        # PLW0 writes /tmp_bt/prism/cmd
        plw = struct.pack("<I", 0x30574C50) + b"@773 status\n@end\n"
        h.uc.mem_write(in_ptr, plw)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plw), out_ptr_slot), 0)
        self.assertEqual(h.files["/tmp_bt/prism/cmd"], b"@773 status\n@end\n")
        h.call(h.sym("pl_test_tick"))
        # PLS0 seek chan=8 (shot_buf) arms 0x9209 -> returns PLR0 + PLSH header
        pls = struct.pack("<III", 0x30534C50, 8, 0)
        h.uc.mem_write(in_ptr, pls)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(pls), out_ptr_slot), 0)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", out_buf))
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 128), 0)
        new_end = struct.unpack("<I", h.uc.mem_read(out_ptr_slot, 4))[0]
        pkt = bytes(h.uc.mem_read(out_buf, new_end - out_buf))
        pmag, ptot, poff, pchk = struct.unpack_from("<IIII", pkt, 0)
        self.assertEqual((pmag, ptot, poff, pchk), (0x30524C50, 16 + 640 * 480 * 2, 0, 100))
        self.assertEqual(struct.unpack_from("<IIII", pkt, 16), (0x48534C50, 640, 480, 1))
        # Disarm via PLS0(0xFFFFFFFF, 0) -> 0x9209 returns to stock passthrough
        pls_off = struct.pack("<III", 0x30534C50, 0xFFFFFFFF, 0)
        h.uc.mem_write(in_ptr, pls_off)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(pls_off), out_ptr_slot), 0)
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 0x1000), 0x12345678)
        # Multi-chunk PLR0 EOF auto-disarm + re-seek + out-of-order PLU0 error counter (T-78)
        h.files["/tmp_bt/prism/read.bin"] = b"A" * 200
        h.uc.mem_write(in_ptr, struct.pack("<III", 0x30534C50, 6, 0))
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, 12, out_ptr_slot), 0)
        for expect_off, expect_len in ((0, 100), (100, 100)):
            h.uc.mem_write(out_ptr_slot, struct.pack("<I", out_buf))
            self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 128), 0)
            end_p = struct.unpack("<I", h.uc.mem_read(out_ptr_slot, 4))[0]
            pkt_c = bytes(h.uc.mem_read(out_buf, end_p - out_buf))
            pmag_c, ptot_c, poff_c, pchk_c = struct.unpack_from("<IIII", pkt_c, 0)
            self.assertEqual((pmag_c, ptot_c, poff_c, pchk_c), (0x30524C50, 200, expect_off, expect_len))
        # At EOF, rd_armed auto-disarms -> 0x9209 passes back to stock
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 0x1000), 0x12345678)
        # Re-seek to offset 50 reads trailing 150 B (capped by buf)
        h.uc.mem_write(in_ptr, struct.pack("<III", 0x30534C50, 6, 50))
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, 12, out_ptr_slot), 0)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", out_buf))
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 128), 0)
        end_r = struct.unpack("<I", h.uc.mem_read(out_ptr_slot, 4))[0]
        self.assertEqual(struct.unpack_from("<IIII", bytes(h.uc.mem_read(out_buf, end_r - out_buf)), 0), (0x30524C50, 200, 50, 100))
        h.uc.mem_write(in_ptr, pls_off)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(pls_off), out_ptr_slot), 0)
        # PLU0 out-of-order offset aborts temp file and increments plu0_errs
        plu_ooo = struct.pack("<III", 0x30554C50, 1, 99) + b"BadOff.mod\0ABCD"
        h.uc.mem_write(in_ptr, plu_ooo)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_ooo), out_ptr_slot), 0)
        self.assertNotIn("/tmp_bt/mods/BadOff.mod", h.files)
        h.files["/tmp_bt/prism/cmd"] = b"@774 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertGreaterEqual(json.loads(h.files["/tmp_bt/prism/status.json"].decode())["plu0_errs"], 1)
        # PLU0 uploads valid .mod chunk and rejects path traversal
        plu_bad = struct.pack("<III", 0x30554C50, 1, 0) + b"../evil.mod\0ABCD"
        h.uc.mem_write(in_ptr, plu_bad)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_bad), out_ptr_slot), 0)
        self.assertFalse(any("evil" in k for k in h.files))
        plu_ok = struct.pack("<III", 0x30554C50, 1, 0) + b"PtpTest.mod\0HELLO"
        h.uc.mem_write(in_ptr, plu_ok)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_ok), out_ptr_slot), 0)
        self.assertEqual(h.files["/tmp_bt/mods/PtpTest.mod"], b"HELLO")
        # PLU0 flags & 2 uploads valid .uxc/.uxd to /tmp_bt/mods/uxc/ and rejects traversal/dotfiles/bare/oversize
        for bad_name in (b"../bad.uxc", b".hidden.uxc", b".uxc", b"-bad.uxc"):
            plu_uxc_bad = struct.pack("<III", 0x30554C50, 3, 0) + bad_name + b"\0NOPE"
            h.uc.mem_write(in_ptr, plu_uxc_bad)
            h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
            self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_uxc_bad), out_ptr_slot), 0)
            self.assertFalse(any(bad_name.decode() in k for k in h.files))
        plu_uxc_big = struct.pack("<III", 0x30554C50, 3, 65536) + b"BIG_TEST.uxc\0ABCD"
        h.uc.mem_write(in_ptr, plu_uxc_big)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_uxc_big), out_ptr_slot), 0)
        self.assertNotIn("/tmp_bt/mods/uxc/BIG_TEST.uxc", h.files)
        plu_uxc_ok = struct.pack("<III", 0x30554C50, 3, 0) + b"MENU_TEST.uxc\0UXC1"
        h.uc.mem_write(in_ptr, plu_uxc_ok)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_uxc_ok), out_ptr_slot), 0)
        self.assertEqual(h.files["/tmp_bt/mods/uxc/MENU_TEST.uxc"], b"UXC1")
        plu_uxd_ok = struct.pack("<III", 0x30554C50, 3, 0) + b"RES_TEST.uxd\0UXD1"
        h.uc.mem_write(in_ptr, plu_uxd_ok)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        self.assertEqual(h.call(set_val_fn, 0xD2FE, len(plu_uxd_ok), out_ptr_slot), 0)
        self.assertEqual(h.files["/tmp_bt/mods/uxc/RES_TEST.uxd"], b"UXD1")
        h.uc.mem_unmap(0x28000000, 0x10000)

        # Async shot to SD refuses when only nflash is mounted
        h.files["/proc/mounts"] = b"/dev/nflasha23 /mnt/flash vfat rw 0 0\n"
        h.files["/tmp_bt/prism/cmd"] = b"@78 shot\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("no_sd", h.files["/tmp_bt/prism/results.txt"].decode())

        # events uxc passive registration & flush
        h.files["/tmp_bt/prism/cmd"] = b"@79 events uxc\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(len(h.uxc_subs), 1)
        _o, pat, uxc_cb, uxc_user = next(iter(h.uxc_subs.values()))
        self.assertEqual(pat, "*")
        nm_ptr = h.DATA + 0x1600
        h.uc.mem_write(nm_ptr, b"MENU_MAIN.uxc\0")
        self.assertEqual(h.call(uxc_cb, nm_ptr, h.DATA + 0x1700, 0, uxc_user), 0)
        h.files["/tmp_bt/prism/cmd"] = b"@80 events flush\n@80 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("UXC 0x", h.files["/tmp_bt/prism/events.txt"].decode())
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["last_uxc"], "MENU_MAIN.uxc")

        # BUS1 v2 ui_drain executes even when ev_tid != ui_tid
        _o, drain_cb, drain_user = next(iter(h.ui_drains.values()))
        h.cur_tid = 999  # Simulate different event thread
        h.files["/tmp_bt/prism/cmd"] = b"@81 unload-all\n@end\n"
        h.call(h.sym("pl_test_tick"))
        h.cur_tid = 157  # Back on UI thread inside core_before_set_root
        h.call(drain_cb, drain_user)
        self.assertEqual(h.mods_list[0]["enabled"], 1)  # self protected
        self.assertEqual(h.mods_list[1]["enabled"], 0)  # sibling disabled

        # Debugger launch with allow_dbg flag + A6400_EPHEMERAL_RAM=1
        h.files["/tmp_bt/prism/allow_dbg"] = b"1"
        h.files["/tmp_bt/usb_debugd.elf"] = b"\x7fELF"
        h.files["/tmp_bt/prism/cmd"] = b"@82 debugger on\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("dbg_running", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertIn(("/tmp_bt/usb_debugd.elf", 0o755), h.chmod_calls)
        self.assertIn("vfork", h.syscall_events)
        h.files["/tmp_bt/prism/cmd"] = b"@83 debugger off\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.killed_pids, [(999, 15)])

        # BUS1 v1 with ev_tid != ui_tid must refuse UI-thread commands!
        h1 = PrismLinkUnicorn(0x48123000, tgt_idx=0, bus_ver=1, ev_tid=157)
        h1.call(h1.sym("pl_on"), 1)
        _o, ev_cb, ev_user = next(iter(h1.ev_subs.values()))
        h1.cur_tid = 444
        sp_arg = h1.STACK + 0x18000
        h1.uc.mem_write(sp_arg, struct.pack("<I", ev_user))
        h1.uc.reg_write(A.UC_ARM_REG_SP, sp_arg)
        h1.uc.reg_write(A.UC_ARM_REG_LR, h1.STOP | 1)
        for reg, val in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), (0x15010102, 0, 0, 1)):
            h1.uc.reg_write(reg, val)
        h1.uc.emu_start(ev_cb | 1, h1.STOP, count=500000)  # record ev_tid=444 != ui_tid=157
        h1.files["/tmp_bt/prism/cmd"] = b"@90 mods\n@end\n"
        h1.call(h1.sym("pl_test_tick"))
        self.assertIn("ev_thread_mismatch", h1.files["/tmp_bt/prism/results.txt"].decode())

        h.call(h.sym("pl_off"), 0)
        self.assertEqual(h.uxc_subs, {})
        self.assertEqual(h.ui_drains, {})

    def test_services_guards_hud_and_teardown(self) -> None:
        for base in (0x40000000, 0x48123000):
            h = PrismLinkUnicorn(base, tgt_idx=0)
            h.call(h.sym("pl_on"), 1)
            # Initial status + selftest 6/6
            st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
            self.assertEqual(st["body"], "ilce_7c_203")
            self.assertEqual(st["verified"], True)
            self.assertEqual(st["live_view"], 0)
            self.assertEqual(st["on_mods_tab"], 1)
            self.assertEqual(st["enter_seq"], 7)
            self.assertEqual(st["rss_kb"], 42000)
            self.assertEqual(st["threads"], 12)
            self.assertIn("SUMMARY 6/6", h.files["/tmp_bt/prism/selftest.txt"].decode())
            self.assertIn(("/tmp_bt/prism/status.json.tmp", "/tmp_bt/prism/status.json"), h.renames)

            # @end framing: missing @end must NOT execute
            h.files["/tmp_bt/prism/cmd"] = b"@11 status\n"
            h.call(h.sym("pl_test_tick"))
            self.assertIn("/tmp_bt/prism/cmd", h.files)

            # @end present executes & updates ack_seq
            h.files["/tmp_bt/prism/cmd"] = b"@42 status\n@end\n"
            h.call(h.sym("pl_test_tick"))
            self.assertNotIn("/tmp_bt/prism/cmd", h.files)
            st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
            self.assertEqual(st["ack_seq"], 42)

            # read allowlist & denylist
            h.files["/tmp_bt/prism/cmd"] = b"@43 read /proc/uptime\n@end\n"
            h.call(h.sym("pl_test_tick"))
            self.assertEqual(h.files["/tmp_bt/prism/read.bin"], b"123.45 456.78\n")
            for bad in (
                "/dev/mem", "/dev/stream", "/sys/class/a", "/proc/kmsg",
                "/proc/self/mem", "/proc/1/pagemap", "/tmp_bt/../etc/passwd",
            ):
                h.files["/tmp_bt/prism/cmd"] = f"@44 read {bad}\n@end\n".encode()
                h.call(h.sym("pl_test_tick"))
                self.assertIn("ERR_RANGE", h.files["/tmp_bt/prism/results.txt"].decode(), bad)

            # peek allowed (heap) vs refused (/dev/mem, [vectors], unmapped)
            h.uc.mem_write(h.DATA + 0x400, b"PRISMLNK")
            h.files["/tmp_bt/prism/cmd"] = f"@45 peek {h.DATA + 0x400:#x} 8\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            self.assertEqual(h.files["/tmp_bt/prism/peek.bin"], b"PRISMLNK")
            for bad_va in (0x00000000, 0xF0000000, 0xFFFF0000):
                h.files["/tmp_bt/prism/cmd"] = f"@46 peek {bad_va:#x} 4\n@end\n".encode()
                h.call(h.sym("pl_test_tick"))
                self.assertIn("ERR_RANGE", h.files["/tmp_bt/prism/results.txt"].decode(), hex(bad_va))

            # Qualified ILCE-7C returns dbg_no_bin when binary is absent; unqualified body returns dbg_unqualified.
            h.files["/tmp_bt/prism/cmd"] = b"@47 debugger on\n@end\n"
            h.call(h.sym("pl_test_tick"))
            self.assertIn("dbg_no_bin", h.files["/tmp_bt/prism/results.txt"].decode())
            ht = PrismLinkUnicorn(0x40000000, tgt_idx=5)
            ht.call(ht.sym("pl_on"), 1)
            ht.files["/tmp_bt/prism/cmd"] = b"@47 debugger on\n@end\n"
            ht.call(ht.sym("pl_test_tick"))
            self.assertIn("dbg_unqualified", ht.files["/tmp_bt/prism/results.txt"].decode())
            ht.files["/tmp_bt/prism/cmd"] = b"@48 usb pcremote\n@end\n"
            ht.call(ht.sym("pl_test_tick"))
            self.assertIn("ERR_UNSUPPORTED", ht.files["/tmp_bt/prism/results.txt"].decode())

            # Sibling mod control (only if PL_ENABLE_ML_CTRL=1)
            if st["ml_ctrl_en"]:
                h.files["/tmp_bt/prism/cmd"] = (
                    b"@50 mod-set FilmSims.mod 0 2\n"
                    b"@51 reload FilmSims.mod\n"
                    b"@52 unload-all\n"
                    b"@53 emit 0x15010102 1 0\n"
                    b"@54 tap 120 80\n"
                    b"@55 widget 1 2 3\n"
                    b"@end\n"
                )
                h.call(h.sym("pl_test_tick"))
                self.assertEqual(h.mods_list[1]["subs"][0], 2)
                self.assertEqual(h.menu_keys_posted, 1)
                self.assertEqual(h.mods_list[0]["enabled"], 1)  # self protected!
                self.assertEqual(h.mods_list[1]["enabled"], 0)  # sibling disabled
                self.assertEqual(h.pushed_events, [(0x15010102, 1, 0)])
                self.assertEqual(h.taps, [(1, 120, 80), (2, 120, 80)])
                self.assertIn("libObj.so+0x1234", h.files["/tmp_bt/prism/results.txt"].decode())

            # HUD draws ONLY when live_view == 1 (T-77: assert live_view==0 draws nothing)
            h.files["/tmp_bt/prism/cmd"] = b"@60 hud full\n@end\n"
            h.call(h.sym("pl_test_tick"))
            self.assertEqual(len(h.ppf_subs), 1)
            _o_p, ppf_cb, ppf_user = next(iter(h.ppf_subs.values()))
            h.live_view = 0
            h.call(ppf_cb, 0, ppf_user)
            h.files["/tmp_bt/prism/cmd"] = b"@61 status\n@end\n"
            h.call(h.sym("pl_test_tick"))
            self.assertEqual(json.loads(h.files["/tmp_bt/prism/status.json"].decode())["hud_draws"], 0)
            # Verify thread_alive==1 refuses to clear magic/status.json (T-145).
            ht.call(ht.sym("pl_off"), 0)
            self.assertEqual(ht.read_u32(ht.bss + 4), 0x4B4E4C50)
            self.assertIn("thread_timeout", ht.files["/tmp_bt/prism/results.txt"].decode())
            self.assertIn("/tmp_bt/prism/status.json", ht.files)

            # Clear thread_alive to simulate clean helper exit & test pl_off cleanup (T-87/T-145).
            h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
            h.call(h.sym("pl_off"), 0)
            self.assertEqual(h.read_u32(h.bss + PL_OFF_KEYPAD_EN), 0)
            self.assertEqual(h.read_u32(h.bss + 4), 0)  # st->magic cleared
            self.assertNotIn("/tmp_bt/prism/status.json", h.files)
            self.assertIn(base, h.cleanups)
            self.assertEqual(h.ev_subs, {})
            self.assertEqual(h.ppf_subs, {})
            self.assertEqual(h.tch_subs, {})

    def test_phase2_multi_target_and_new_guards(self) -> None:
        # Parameterized Phase 2 smoke for ILCE-6400 (1), ILCE-7M3 (3), ZV-E10 (6) (T-76)
        for tid in (1, 3, 6):
            ht = PrismLinkUnicorn(0x40000000, tgt_idx=tid, bus_ver=2)
            ht.call(ht.sym("pl_on"), 1)
            st = json.loads(ht.files["/tmp_bt/prism/status.json"].decode())
            self.assertEqual(st["tgt_idx"], tid)
            self.assertIn("SUMMARY 6/6", ht.files["/tmp_bt/prism/selftest.txt"].decode())
            self.assertIn("plu0_errs", st)
            self.assertIn("cmd_drops", st)
            # shot cancel & prepare-off state reset (T-82 / T-83)
            ht.files["/tmp_bt/prism/cmd"] = b"@91 shot cancel\n@92 prepare-off\n@end\n"
            ht.call(ht.sym("pl_test_tick"))
            self.assertIn("prepare_off", ht.files["/tmp_bt/prism/results.txt"].decode())
            # Overlong reload name rejected cleanly (T-95)
            long_mod = b"A" * 44 + b".mod"
            ht.files["/tmp_bt/prism/cmd"] = b"@93 reload " + long_mod + b"\n@end\n"
            ht.call(ht.sym("pl_test_tick"))
            self.assertIn("reload_name_len", ht.files["/tmp_bt/prism/results.txt"].decode())
            ht.call(ht.sym("pl_off"), 0)

        # Negative syscall mock: vfork failure & PLU0/file ENOSPC surface errors cleanly (T-76)
        hn = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2)
        hn.call(hn.sym("pl_on"), 1)
        hn.files["/tmp_bt/prism/allow_dbg"] = b"1"
        hn.files["/tmp_bt/usb_debugd.elf"] = b"\x7fELF"
        hn.fail_vfork = True
        hn.files["/tmp_bt/prism/cmd"] = b"@95 debugger on\n@end\n"
        hn.call(hn.sym("pl_test_tick"))
        self.assertIn("ERR_IO", hn.files["/tmp_bt/prism/results.txt"].decode())
        hn.uc.mem_write(hn.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        hn.call(hn.sym("pl_off"), 0)

    def test_wave2_phys_peek_tmpfree_read_truncate_shotbuf(self) -> None:
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2)
        h.call(h.sym("pl_on"), 1)
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["tmp_free_kb"], 512)
        self.assertIn("phys-peek", st["cmds"])
        self.assertIn("truncate", st["cmds"])

        # phys-peek happy paths (width 1, 2, 4) in isolated forked child
        pfn = 0x10000
        page = bytearray(4096)
        page[0x20:0x28] = b"\x11\x22\x33\x44\x55\x66\x77\x88"
        h.phys_pages[pfn] = bytes(page)
        for w in (1, 2, 4):
            h.files["/tmp_bt/prism/cmd"] = f"@100 phys-peek 0x{pfn * 4096 + 0x20:x} 8 {w}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            self.assertIn("OK phys_peek 8", h.files["/tmp_bt/prism/results.txt"].decode())
            self.assertEqual(h.files["/tmp_bt/prism/read.bin"], b"\x11\x22\x33\x44\x55\x66\x77\x88")

        # phys-peek refusals (len 0, >256, bad width, unaligned, cross-page)
        for bad in (
            f"phys-peek 0x{pfn * 4096:x} 0 4",
            f"phys-peek 0x{pfn * 4096:x} 260 4",
            f"phys-peek 0x{pfn * 4096:x} 8 3",
            f"phys-peek 0x{pfn * 4096 + 2:x} 4 4",
            f"phys-peek 0x{pfn * 4096 + 0xFF0:x} 32 4",
        ):
            h.files["/tmp_bt/prism/cmd"] = f"@101 {bad}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            self.assertIn("ERR_", h.files["/tmp_bt/prism/results.txt"].decode(), bad)

        # phys-peek SIGBUS isolation: child runs SIGBUS handler, parent stays intact
        bad_pfn = 0x20000
        h.phys_sigbus_pages.add(bad_pfn)
        h.files["/tmp_bt/prism/cmd"] = f"@102 phys-peek 0x{bad_pfn * 4096:x} 4 4\n@end\n".encode()
        h.call(h.sym("pl_test_tick"))
        self.assertIn("ERR_IO phys_peek_sigbus", h.files["/tmp_bt/prism/results.txt"].decode())

        # read <got>/<total>
        h.files["/tmp_bt/mods/mod_loader.log"] = b"core_init 7\n"  # 12 B
        h.files["/tmp_bt/prism/cmd"] = b"@103 read /tmp_bt/mods/mod_loader.log 0 4\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK read 4/12", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertEqual(h.files["/tmp_bt/prism/read.bin"], b"core")

        # truncate allowlist & rejections
        h.files["/tmp_bt/prism/cmd"] = b"@104 truncate /tmp_bt/mods/mod_loader.log\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK truncated", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertEqual(h.files["/tmp_bt/mods/mod_loader.log"], b"")
        for bad_t in (
            "/tmp_bt/mods/foo.mod",
            "/tmp_bt/prism/../mods/mod_loader.log",
            "/tmp_bt/mods/sub/a.log",
            "/dev/mem",
            "/mnt/sd/a.log",
        ):
            h.files["/tmp_bt/prism/cmd"] = f"@105 truncate {bad_t}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            self.assertIn("ERR_RANGE trunc_denied", h.files["/tmp_bt/prism/results.txt"].decode(), bad_t)

        # shot buf exact-size allocation + shot cancel release (via /dev/stream map)
        h.files["/proc/self/maps"] += (
            f"{h.OSD:08x}-{h.OSD + 0x96000:08x} rw-s 23a80000 00:05 1 /dev/stream\n".encode()
        )
        h.files["/tmp_bt/prism/cmd"] = b"@107 shot buf\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_armed_buf", h.files["/tmp_bt/prism/results.txt"].decode())
        h.munmap_calls.clear()
        h.files["/tmp_bt/prism/cmd"] = b"@108 shot cancel\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("shot_cancelled", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertEqual(len(h.munmap_calls), 1)
        self.assertEqual(h.munmap_calls[0][1], 640 * 480 * 2)  # exact page-aligned 614,400 B (not 1 MiB)
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["shot_ready"], 0)
        self.assertEqual(st["shot_state"], 0)

        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)

    def test_phase1_command_table_and_status_cmds_parity(self) -> None:
        expected_base = [
            "status", "selftest", "maps", "peek", "phys-peek", "read", "truncate", "dump",
            "shot", "breadcrumbs", "hud", "events", "keypad", "debugger", "usb",
        ]
        expected_full = expected_base + [
            "mods", "mod-on", "mod-off", "mod-set", "reload", "unload-all", "prepare-off",
            "emit", "tap", "widget", "ui-ping", "flight", "crash-guard",
        ]
        # Full BUS1 v2 + UI API reports all 28 commands with no duplicates
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.call(h.sym("pl_on"), 1)
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["cmds"], expected_full)
        self.assertEqual(len(set(st["cmds"])), len(expected_full))

        # Verify every command table arm (valid + invalid args + unknown_cmd)
        checks = [
            (b"@1 status\n@end\n", "OK status"),
            (b"@2 selftest\n@end\n", "OK selftest"),
            (b"@3 maps\n@end\n", "OK maps_ok"),
            (b"@4 peek xyz 4\n@end\n", "ERR_ARGS peek_args"),
            (b"@5 phys-peek xyz 4\n@end\n", "ERR_ARGS phys_args"),
            (b"@6 read /proc/uptime bad\n@end\n", "ERR_ARGS read_off"),
            (b"@7 read /proc/uptime 0 bad\n@end\n", "ERR_ARGS read_len"),
            (b"@8 truncate /tmp_bt/mods/../x.log\n@end\n", "ERR_RANGE trunc_denied"),
            (b"@9 gfx-off 0x100\n@end\n", "ERR_ARGS unknown_cmd"),
            (b"@10 breadcrumbs maybe\n@end\n", "ERR_ARGS bc_arg"),
            (b"@11 hud bogus\n@end\n", "ERR_ARGS hud_arg"),
            (b"@12 hud corner\n@end\n", "OK hud"),
            (b"@13 hud full\n@end\n", "OK hud"),
            (b"@14 hud off\n@end\n", "OK hud"),
            (b"@15 events bogus\n@end\n", "ERR_ARGS events_arg"),
            (b"@16 events keys\n@end\n", "OK events"),
            (b"@17 events touch\n@end\n", "OK events"),
            (b"@18 events uxc\n@end\n", "OK events"),
            (b"@19 events all\n@end\n", "OK events"),
            (b"@20 events off\n@end\n", "OK events"),
            (b"@21 events flush\n@end\n", "OK events_flushed"),
            (b"@22 keypad nope\n@end\n", "ERR_ARGS keypad_arg"),
            (b"@23 keypad off\n@end\n", "OK keypad_off"),
            (b"@24 keypad on\n@end\n", "OK keypad_on"),
            (b"@25 debugger nope\n@end\n", "ERR_ARGS dbg_arg"),
            (b"@26 usb bogus\n@end\n", "ERR_ARGS usb_arg"),
            (b"@27 mod-on\n@end\n", "ERR_ARGS mod_arg"),
            (b"@28 mod-off\n@end\n", "ERR_ARGS mod_arg"),
            (b"@29 mod-set onlyname\n@end\n", "ERR_ARGS mod_set_args"),
            (b"@30 reload name extra\n@end\n", "ERR_ARGS reload_name_len"),
            (b"@31 emit nope\n@end\n", "ERR_ARGS emit_args"),
            (b"@32 tap nope 5\n@end\n", "ERR_ARGS tap_args"),
            (b"@33 widget 1 2 bad\n@end\n", "ERR_ARGS widget_args"),
            (b"@34 does-not-exist\n@end\n", "ERR_ARGS unknown_cmd"),
        ]
        for cmd_bytes, expect in checks:
            h.files["/tmp_bt/prism/cmd"] = cmd_bytes
            h.call(h.sym("pl_test_tick"))
            res = h.files["/tmp_bt/prism/results.txt"].decode()
            self.assertIn(expect, res, f"{cmd_bytes!r} -> {res!r}")

        # Base-only commands when ml_ctrl_en == 0 (no UI API)
        OFF_ML_CTRL_EN = 620
        h.uc.mem_write(h.bss + OFF_ML_CTRL_EN, struct.pack("<I", 0))
        h.files["/tmp_bt/prism/cmd"] = b"@35 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        st_base = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st_base["cmds"], expected_base + ["flight", "crash-guard"])

        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)

    def test_phase1_concurrency_and_safety_fixes(self) -> None:
        OFF_PTP_RD_ARMED = 18
        OFF_SHOT_STATE = 780
        OFF_IO_BUF = 6112
        OFF_SHOT_READY = 8548
        OFF_PTP_SHOT_READERS = 8796
        OFF_BOOT_WANT_PC = 8812
        OFF_UI_HEAD = 80
        OFF_UI_TAIL = 84

        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.call(h.sym("pl_on"), 1)

        # 1. /proc/self/task/<tid>/wchan allowed; /mem, non-numeric tid, and traversal denied
        h.files["/proc/self/task/162/wchan"] = b"futex_wait_queue_me"
        h.files["/tmp_bt/prism/cmd"] = b"@1 read /proc/self/task/162/wchan\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK read 19/19", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertEqual(h.files["/tmp_bt/prism/read.bin"], b"futex_wait_queue_me")
        for bad in ("/proc/self/task/162/mem", "/proc/self/task/abc/wchan", "/proc/self/task/162/../stat"):
            h.files["/tmp_bt/prism/cmd"] = f"@2 read {bad}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            self.assertIn("ERR_RANGE read_denied", h.files["/tmp_bt/prism/results.txt"].decode(), bad)

        # 2. 5-second ptp_rd_armed auto-expiry + active-read timestamp refresh
        in_ptr = h.DATA + 0x8000
        out_ptr_slot = h.DATA + 0x8400
        out_buf = h.DATA + 0x9000
        h.uc.mem_map(0x28000000, 0x10000)
        orig_gd_stub = 0x28000000
        h.uc.mem_write(orig_gd_stub, struct.pack("<HHI", 0x4800, 0x4770, 0x12345678))
        h.uc.mem_write(h.sym("wp_orig_get_desc"), struct.pack("<I", orig_gd_stub | 1))
        get_desc_fn = h.sym("pl_ptp_get_desc") | 1
        set_val_fn = h.sym("pl_ptp_set_val") | 1
        # Create a file larger than one 16 KiB chunk to test active-read refresh
        h.files["/tmp_bt/prism/maps.txt"] = b"A" * 20000
        h.files["/proc/uptime"] = b"123.45 456.78\n"
        h.call(h.sym("pl_test_tick"))
        pls = struct.pack("<III", 0x30534C50, 4, 0)  # PL_CH_MAPS, offset 0
        h.uc.mem_write(in_ptr, pls)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        h.call(set_val_fn, 0xD2FE, len(pls), out_ptr_slot)
        self.assertEqual(h.uc.mem_read(h.bss + OFF_PTP_RD_ARMED, 1), b"\x01")
        # Advance +3 s, read first chunk -> refreshes timer, does NOT expire at +5 s from start
        h.files["/proc/uptime"] = b"126.45 456.78\n"
        h.call(h.sym("pl_test_tick"))
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", out_buf))
        h.call(get_desc_fn, out_ptr_slot, 0x4100)
        self.assertEqual(h.uc.mem_read(h.bss + OFF_PTP_RD_ARMED, 1), b"\x01")
        h.files["/proc/uptime"] = b"129.45 456.78\n"  # +6 s from arm, +3 s from last read
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.uc.mem_read(h.bss + OFF_PTP_RD_ARMED, 1), b"\x01")
        # Advance +6 s from last read -> auto-expires and falls through to stock stub
        h.files["/proc/uptime"] = b"132.50 456.78\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.uc.mem_read(h.bss + OFF_PTP_RD_ARMED, 1), b"\x00")
        self.assertEqual(h.call(get_desc_fn, out_ptr_slot, 0x1000), 0x12345678)

        # 3. shot_state CAS exclusivity & shot_buf_va UAF reader guard (via /dev/stream map)
        h.files["/proc/self/maps"] += (
            f"{h.OSD:08x}-{h.OSD + 0x96000:08x} rw-s 23a80000 00:05 1 /dev/stream\n".encode()
        )
        h.uc.mem_write(h.OSD, struct.pack("<2H", 0xF00F, 0x0F0F))
        h.live_view = 1
        h.files["/tmp_bt/prism/cmd"] = b"@11 shot buf\n@12 hud full\n@end\n"
        h.call(h.sym("pl_test_tick"))
        _o, ppf_cb, ppf_user = next(iter(h.ppf_subs.values()))
        # Force shot_state == 3 (claimed by another thread) -> ppf_cb must NOT overwrite it
        h.uc.mem_write(h.bss + OFF_SHOT_STATE, struct.pack("<I", 3))
        h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        self.assertEqual(h.read_u32(h.bss + OFF_SHOT_STATE), 3)
        # Restore to 1, capture cleanly (21 PPF ticks for osd_src=2 fallback), then verify ptp_shot_readers blocks munmap
        h.uc.mem_write(h.bss + OFF_SHOT_STATE, struct.pack("<I", 1))
        for _ in range(21):
            h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        h.call(h.sym("pl_test_tick"), max_insns=20_000_000)
        self.assertEqual(h.read_u32(h.bss + OFF_SHOT_READY), 1)
        h.munmap_calls.clear()
        h.uc.mem_write(h.bss + OFF_PTP_SHOT_READERS, struct.pack("<I", 1))
        h.files["/tmp_bt/prism/cmd"] = b"@13 shot cancel\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertEqual(h.read_u32(h.bss + OFF_SHOT_READY), 0)
        self.assertEqual(h.munmap_calls, [])  # UAF prevented while reader active!
        h.uc.mem_write(h.bss + OFF_PTP_SHOT_READERS, struct.pack("<I", 0))

        # 4. hud_draw_to glyph LUT draws 0xFFFF pixels inside 0x112C box and hud off clears
        h.call(ppf_cb, 0, ppf_user, max_insns=5_000_000)
        box_px = bytes(h.uc.mem_read(h.OSD + 4 * 1280 + 8, 64))
        self.assertIn(struct.pack("<H", 0x112C), box_px)
        self.assertIn(struct.pack("<H", 0xFFFF), bytes(h.uc.mem_read(h.OSD + 6 * 1280 + 8, 128)))
        h.files["/tmp_bt/prism/cmd"] = b"@14 hud off\n@end\n"
        h.call(h.sym("pl_test_tick"))

        # 5. for_each_line stack isolation: st->io_buf sentinel survives PL_UI_WIDGET maps lookup
        sentinel = b"\xA5" * 128
        h.uc.mem_write(h.bss + OFF_IO_BUF, sentinel)
        h.files["/tmp_bt/prism/cmd"] = b"@15 widget 1 2 3\n@end\n"
        h.call(h.sym("pl_test_tick"))
        _o, drain_cb, drain_user = next(iter(h.ui_drains.values()))
        h.call(drain_cb, drain_user)
        self.assertEqual(bytes(h.uc.mem_read(h.bss + OFF_IO_BUF, 128)), sentinel)

        # 6. Silent internal UI ops (PL_UI_BOOT_CHECK_PC | PL_UI_FLAG_SILENT) do NOT clobber results.txt
        before_res = h.files["/tmp_bt/prism/results.txt"]
        q_idx = h.read_u32(h.bss + OFF_UI_HEAD) & 7
        q_off = h.bss + 88 + q_idx * 64
        h.uc.mem_write(q_off, struct.pack("<IIIII", 14 | 0x80000000, 0, 0, 0, 999))
        h.uc.mem_write(h.bss + OFF_UI_HEAD, struct.pack("<I", h.read_u32(h.bss + OFF_UI_HEAD) + 1))
        h.call(drain_cb, drain_user)
        self.assertEqual(h.files["/tmp_bt/prism/results.txt"], before_res)
        self.assertIn(h.read_u32(h.bss + OFF_BOOT_WANT_PC), (1, 2))
        self.assertEqual(h.read_u32(h.bss + OFF_UI_TAIL), h.read_u32(h.bss + OFF_UI_HEAD))

        # 7. SD diag helper writes under /mnt/sd/prism_diag/ and strictly refuses nflash
        h.files["/proc/mounts"] = b"/dev/mmca1 /mnt/sd vfat rw 0 0\n"
        h.files["/tmp_bt/prism/cmd"] = b"@16 breadcrumbs on\n@17 dump\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("/mnt/sd/prism_diag/breadcrumbs.log", h.files)
        self.assertTrue(any(k.startswith("/mnt/sd/prism_diag/diag_") for k in h.files))
        h.files["/proc/mounts"] = b"/dev/nflasha23 /setting vfat rw 0 0\n"
        h.files["/tmp_bt/prism/cmd"] = b"@18 dump\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("ERR_IO no_sd", h.files["/tmp_bt/prism/results.txt"].decode())

        # Clear reader guard & verify pl_off() now unmaps both thread stack and shot_buf_va cleanly
        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)
        self.assertIn(640 * 480 * 2, [sz for _va, sz in h.munmap_calls])

    def test_phase2_allowlist_heartbeat_and_power_off(self) -> None:
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.files["/proc/sys/kernel/random/boot_id"] = b"5586f0db-45f0-4f31-acfb-4ea687d0b31a\n"
        h.files["/proc/meminfo"] = (
            b"MemTotal:         128796 kB\n"
            b"MemFree:            5652 kB\n"
            b"Inactive(file):    40248 kB\n"
        )
        h.files["/proc/klog"] = b"[ 0.017174] WARMBOOT klog test\n"
        h.files["/proc/cmdline"] = b"exception.reboot=1 wdt.timeout=500\n"
        h.files["/proc/tmonitor"] = b"cpu=0 task=im.elf\n"
        h.files["/proc/osal/uipc"] = b"GMSGQ\n13A 1078 0\n"
        h.files["/proc/udm/dmm_info"] = b"dmm ok\n"
        h.files["/proc/udm/dmm_rule"] = b"rule ok\n"
        h.files["/proc/kmsg"] = b"SHOULD_NOT_READ\n"
        h.files["/proc/wdt"] = b"SHOULD_NOT_READ\n"
        h.files["/proc/osal/minfo"] = b"SHOULD_NOT_READ\n"
        h.files["/proc/osal/ulogio"] = b"SHOULD_NOT_READ\n"
        h.files["/proc/udm/dmm_global_que"] = b"SHOULD_NOT_READ\n"
        h.files["/proc/udm/dmm_local_que"] = b"SHOULD_NOT_READ\n"

        h.call(h.sym("pl_on"), 1)
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["boot_id"], "5586f0db-45f0-4f31-acfb-4ea687d0b31a")
        self.assertEqual(st["mem_avail_kb"], 5652 + 40248)

        # 1. Phase 2 allowlist matrix
        for p in (
            "/proc/klog",
            "/proc/cmdline",
            "/proc/tmonitor",
            "/proc/sys/kernel/random/boot_id",
            "/proc/osal/uipc",
            "/proc/udm/dmm_info",
            "/proc/udm/dmm_rule",
        ):
            h.files["/tmp_bt/prism/cmd"] = f"@1 read {p}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            res = h.files["/tmp_bt/prism/results.txt"].decode()
            self.assertIn("OK read ", res, f"{p} -> {res!r}")

        for p in (
            "/proc/kmsg",
            "/proc/wdt",
            "/proc/osal/minfo",
            "/proc/osal/ulogio",
            "/proc/udm/dmm_global_que",
            "/proc/udm/dmm_local_que",
        ):
            h.files["/tmp_bt/prism/cmd"] = f"@2 read {p}\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
            res = h.files["/tmp_bt/prism/results.txt"].decode()
            self.assertIn("ERR_RANGE read_denied", res, f"{p} -> {res!r}")

        # 2. Without watchd.pid: no hb.bin written on idle tick
        h.files.pop("/tmp_bt/prism/hb.bin", None)
        h.files["/proc/uptime"] = b"100.00 200.00\n"
        h.call(h.sym("pl_test_tick"))
        self.assertNotIn("/tmp_bt/prism/hb.bin", h.files)

        # 3. ui-ping queues PL_UI_PING, drains on UI thread, updates ui_hb_seq & last_cmd
        _o, drain_cb, drain_user = next(iter(h.ui_drains.values()))
        h.files["/tmp_bt/prism/cmd"] = b"@3 ui-ping\n@end\n"
        h.call(h.sym("pl_test_tick"))
        h.call(drain_cb, drain_user)
        h.files["/tmp_bt/prism/cmd"] = b"@4 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        st2 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertGreaterEqual(st2["ui_hb_seq"], 1)
        self.assertEqual(st2["last_cmd"], "status")

        # 4. With watchd.pid present: helper writes 32 B PLHB hb.bin
        h.files["/tmp_bt/prism/watchd.pid"] = b"999\n"
        h.files["/proc/uptime"] = b"103.00 206.00\n"
        h.call(h.sym("pl_test_tick"))
        hb_raw = h.files["/tmp_bt/prism/hb.bin"]
        self.assertEqual(len(hb_raw), 32)
        magic, ver, pid, _ut, _ht, ui_seq, hl_seq, flags = struct.unpack("<8I", hb_raw)
        self.assertEqual((magic, ver), (0x42484C50, 1))
        self.assertGreater(pid, 0)
        self.assertGreaterEqual(ui_seq, 1)
        self.assertGreaterEqual(hl_seq, 1)
        self.assertEqual(flags & 2, 0)

        # 5. PL_KEY_POWER_OFF (0x15010012) sets suspending=1 in status.json and hb.bin
        h.call(h.sym("pl_ev_cb"), 0x15010012, 0, 0, 0, h.bss)
        h.files["/proc/uptime"] = b"106.00 212.00\n"
        h.call(h.sym("pl_test_tick"))
        hb_susp = struct.unpack("<8I", h.files["/tmp_bt/prism/hb.bin"])
        self.assertEqual(hb_susp[7] & 2, 2)
        h.files["/tmp_bt/prism/cmd"] = b"@5 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        st3 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertTrue(st3["suspending"])

        # 6. pl_off() removes hb.bin
        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)
        self.assertNotIn("/tmp_bt/prism/hb.bin", h.files)

    def test_slice3_flight_recorder_ring(self) -> None:
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.files["/proc/uptime"] = b"200.00 400.00\n"
        h.call(h.sym("pl_on"), 1)
        _o, drain_cb, drain_user = next(iter(h.ui_drains.values()))

        # 1. Record CMD (status + ui-ping), UI_ENTER/UI_EXIT, POWER_OFF, and WAKE
        h.files["/tmp_bt/prism/cmd"] = b"@10 status\n@11 ui-ping\n@end\n"
        h.call(h.sym("pl_test_tick"))
        h.call(drain_cb, drain_user)
        h.call(h.sym("pl_ev_cb"), 0x15010012, 0, 0, 1, h.bss)
        h.call(h.sym("pl_ev_cb"), 0x00000100, 0, 0, 0, h.bss)
        h.call(h.sym("pl_ev_cb"), 0x00000101, 0, 0, 0, h.bss)  # second non-suspend event must not duplicate WAKE

        # 2. Invalid flight arg fails cleanly
        h.files["/tmp_bt/prism/cmd"] = b"@12 flight bogus\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("ERR_ARGS flight_arg", h.files["/tmp_bt/prism/results.txt"].decode())

        # 3. Flush flight.txt and verify tags/ordering
        h.files["/tmp_bt/prism/cmd"] = b"@13 flight\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK flight ", h.files["/tmp_bt/prism/results.txt"].decode())
        rows = [ln.split() for ln in h.files["/tmp_bt/prism/flight.txt"].decode().splitlines() if ln.strip()]
        kinds = [int(r[3]) for r in rows]
        self.assertIn(3, kinds)  # PL_FLT_CMD
        self.assertIn(1, kinds)  # PL_FLT_UI_ENTER
        self.assertIn(2, kinds)  # PL_FLT_UI_EXIT
        self.assertEqual(kinds.count(5), 1)  # PL_FLT_POWER_OFF
        self.assertEqual(kinds.count(6), 1)  # PL_FLT_WAKE (single 1->0 transition)
        seqs = [int(r[0]) for r in rows]
        self.assertEqual(seqs, list(range(len(seqs))))

        # 4. Read flight.txt back over PTP Data-In PL_CH_FLIGHT = 12
        h.uc.mem_map(0x28000000, 0x10000)
        in_ptr, out_ptr_slot, out_buf = 0x28001000, 0x28002000, 0x28003000
        get_desc_fn = h.sym("pl_ptp_get_desc") | 1
        set_val_fn = h.sym("pl_ptp_set_val") | 1
        pls = struct.pack("<III", 0x30534C50, 12, 0)  # PLS0, PL_CH_FLIGHT=12, off=0
        h.uc.mem_write(in_ptr, pls)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", in_ptr))
        h.call(set_val_fn, 0xD2FE, len(pls), out_ptr_slot)
        h.uc.mem_write(out_ptr_slot, struct.pack("<I", out_buf))
        h.call(get_desc_fn, out_ptr_slot, 0x2000)
        magic, total, off, got = struct.unpack("<4I", h.uc.mem_read(out_buf, 16))
        self.assertEqual((magic, off), (0x30524C50, 0))
        raw_fl = h.files["/tmp_bt/prism/flight.txt"]
        self.assertEqual((total, got), (len(raw_fl), len(raw_fl)))
        self.assertEqual(bytes(h.uc.mem_read(out_buf + 16, got)), raw_fl)

        # 5. flight clear resets flight_count to 0
        h.files["/tmp_bt/prism/cmd"] = b"@14 flight clear\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK flight_cleared", h.files["/tmp_bt/prism/results.txt"].decode())
        st_clr = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st_clr["flight_count"], 0)

        # 6. Wrap-around: >64 entries keeps newest 64 ordered by seq
        for i in range(70):
            h.files["/tmp_bt/prism/cmd"] = f"@{20 + i} status\n@end\n".encode()
            h.call(h.sym("pl_test_tick"))
        h.files["/tmp_bt/prism/cmd"] = b"@99 flight\n@end\n"
        h.call(h.sym("pl_test_tick"))
        rows_wrap = [ln.split() for ln in h.files["/tmp_bt/prism/flight.txt"].decode().splitlines() if ln.strip()]
        self.assertEqual(len(rows_wrap), 64)
        wseqs = [int(r[0]) for r in rows_wrap]
        self.assertEqual(wseqs, list(range(wseqs[0], wseqs[0] + 64)))
        self.assertGreaterEqual(wseqs[0], 6)
        st_wrap = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st_wrap["flight_count"], 64)

        # 7. pl_off() unlinks flight.txt
        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)
        self.assertNotIn("/tmp_bt/prism/flight.txt", h.files)

    def test_slice4_crash_guard_and_handler(self) -> None:
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=2, ev_tid=157)
        h.call(h.sym("pl_on"), 1)

        # 1. Default OFF: pl_on() installs zero parent signal handlers
        self.assertEqual(h.parent_sigactions, {})
        st0 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertFalse(st0["crash_guard"])

        # 2. Invalid arg refused
        h.files["/tmp_bt/prism/cmd"] = b"@1 crash-guard maybe\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("ERR_ARGS cg_arg", h.files["/tmp_bt/prism/results.txt"].decode())

        # 3. crash-guard on installs altstack, mknod char 1:11, and 4 SA_SIGINFO|SA_ONSTACK|SA_RESETHAND handlers
        h.files["/tmp_bt/prism/cmd"] = b"@2 crash-guard on\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK cg_on", h.files["/tmp_bt/prism/results.txt"].decode())
        st1 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertTrue(st1["crash_guard"])
        self.assertEqual(h.mknod_calls, [("/tmp_bt/prism/kmsg", 0o20600, 0x010B)])
        self.assertEqual(len(h.sigaltstack_calls), 1)
        self.assertEqual(h.sigaltstack_calls[0][1], 0)
        self.assertEqual(h.sigaltstack_calls[0][2], 4096)
        want_flags = 0x00000004 | 0x08000000 | 0x80000000
        for sig in (11, 7, 4, 6):
            self.assertIn(sig, h.parent_sigactions)
            self.assertEqual(h.parent_sigactions[sig][1], want_flags)

        # 4. Invoke pl_crash_handler directly with synthetic siginfo_t + ucontext_t
        h.uc.mem_map(0x29000000, 0x1000)
        si_va, uc_va = 0x29000100, 0x29000400
        si = [0] * 16
        si[3] = 0xDEADBEEF  # si_addr
        uc = [0] * 32
        uc[8:12] = [0x1111, 0x2222, 0x3333, 0x4444]  # r0..r3
        uc[21] = 0xBEEF0010  # sp
        uc[22] = 0x0D7CB121  # lr
        uc[23] = 0x0D7CB234  # pc
        uc[24] = 0x60000030  # cpsr
        uc[25] = 0xDEADBEEF  # fault_address
        h.uc.mem_write(si_va, struct.pack("<16I", *si))
        h.uc.mem_write(uc_va, struct.pack("<32I", *uc))
        h.call(h.sym("pl_crash_handler") | 1, 11, si_va, uc_va)

        crash_txt = h.files["/tmp_bt/prism/crash.txt"].decode()
        kmsg_txt = h.files["/tmp_bt/prism/kmsg"].decode()
        self.assertEqual(crash_txt, kmsg_txt)
        for tok in (
            "<2>PRISM_CRASH sig=11 ",
            "pc=0xd7cb234",
            "lr=0xd7cb121",
            "sp=0xbeef0010",
            "cpsr=0x60000030",
            "addr=0xdeadbeef",
            "r0=0x1111 r1=0x2222 r2=0x3333 r3=0x4444",
        ):
            self.assertIn(tok, crash_txt)
        self.assertEqual(len(h.tgkill_calls), 1)
        self.assertEqual(h.tgkill_calls[0][2], 11)

        # 5. crash-guard off restores handlers, disables & unmaps altstack, unlinks kmsg
        h.files["/tmp_bt/prism/cmd"] = b"@3 crash-guard off\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("OK cg_off", h.files["/tmp_bt/prism/results.txt"].decode())
        st2 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertFalse(st2["crash_guard"])
        for sig in (11, 7, 4, 6):
            self.assertEqual(h.parent_sigactions[sig][0], 0x11223300 + sig)
        self.assertEqual(h.sigaltstack_calls[-1][1], 2)  # SS_DISABLE
        self.assertNotIn("/tmp_bt/prism/kmsg", h.files)

        # 6. pl_off() unlinks crash.txt
        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)
        self.assertNotIn("/tmp_bt/prism/crash.txt", h.files)

    def test_bus1_v3_forward_compat_ui_drain_status_and_commands(self) -> None:
        """BUS1 v3 (CTX_VERSION 8, append-only over v2): PrismLink built against the v2
        layout still discovers ui_drain at its v2 offset, runs UI commands through it,
        and reports status/command table unchanged."""
        expected_cmds = [
            "status", "selftest", "maps", "peek", "phys-peek", "read", "truncate", "dump",
            "shot", "breadcrumbs", "hud", "events", "keypad", "debugger", "usb",
            "mods", "mod-on", "mod-off", "mod-set", "reload", "unload-all", "prepare-off",
            "emit", "tap", "widget", "ui-ping", "flight", "crash-guard",
        ]
        h = PrismLinkUnicorn(0x40000000, tgt_idx=0, bus_ver=3, ev_tid=157)
        hdr = struct.unpack("<4I", h.uc.mem_read(h.bus_va, 16))
        self.assertEqual(hdr[0], 0x31535542)  # "BUS1"
        self.assertEqual(hdr[1], 3)
        self.assertEqual(hdr[2], 0xFF)  # v2 UI_DISPATCH + v3 RAW_INPUT capabilities

        h.call(h.sym("pl_on"), 1)
        st = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st["body"], "ilce_7c_203")
        self.assertEqual(st["ver"], 2)
        self.assertTrue(st["ml_ctrl_en"])
        self.assertEqual(len(h.ui_drains), 1)  # registered from the unchanged v2 slot
        self.assertEqual(st["cmds"], expected_cmds)
        self.assertIn("SUMMARY 6/6", h.files["/tmp_bt/prism/selftest.txt"].decode())

        _owner, drain_cb, drain_user = next(iter(h.ui_drains.values()))

        # Directly enqueue PL_UI_PING and drain through the callback registered from the
        # unchanged v2 MlBusApi slot (v3 appends after it).
        q_idx = h.read_u32(h.bss + 80) & 7
        q_off = h.bss + 88 + q_idx * 64
        h.uc.mem_write(q_off, struct.pack("<IIIII", 15, 0, 0, 0, 7))  # PL_UI_PING, seq=7
        h.uc.mem_write(h.bss + 80, struct.pack("<I", h.read_u32(h.bss + 80) + 1))
        h.call(drain_cb, drain_user)
        self.assertIn("7 OK ui_pong", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertEqual(h.read_u32(h.bss + 84), h.read_u32(h.bss + 80))

        # Commands via the @end cmd file queue, signal the v3 drain sentinel via push_event,
        # and run on ui-drain with results/status intact.
        h.files["/tmp_bt/prism/cmd"] = b"@1 ui-ping\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("1 OK ui_pong", h.files["/tmp_bt/prism/results.txt"].decode())
        self.assertIn((0x150FFF01, 4, 3), h.pushed_events)

        h.files["/tmp_bt/prism/cmd"] = b"@2 mods\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("2 OK mods", h.files["/tmp_bt/prism/results.txt"].decode())
        mods = json.loads(h.files["/tmp_bt/prism/mods.json"].decode())["mods"]
        self.assertEqual([m["name"] for m in mods],
                         ["Prism Link (Dev)", "FilmSims.mod", "Touch.mod"])

        # Status and command table survive v3 ui_drain activity unchanged.
        h.files["/tmp_bt/prism/cmd"] = b"@3 status\n@end\n"
        h.call(h.sym("pl_test_tick"))
        self.assertIn("3 OK status", h.files["/tmp_bt/prism/results.txt"].decode())
        st2 = json.loads(h.files["/tmp_bt/prism/status.json"].decode())
        self.assertEqual(st2["cmds"], expected_cmds)
        self.assertEqual(st2["body"], "ilce_7c_203")
        self.assertTrue(st2["ml_ctrl_en"])

        h.uc.mem_write(h.bss + PL_OFF_THREAD_ALIVE, struct.pack("<I", 0))
        h.call(h.sym("pl_off"), 0)
        self.assertEqual(h.ui_drains, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
