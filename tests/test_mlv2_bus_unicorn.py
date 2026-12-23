"""Offline Unicorn 2.1.4 verification suite for Mod Loader v2 MlBusApi ("BUS1", CTX_VERSION 7).

Builds real ARM Thumb-2 shim.elf + core.bin from tools/native_camera/mlv2/{mlv2.h,core.c}
across ilce_6400, a7c_203, ilce_7m3, and a6100 (via native arm-linux-gnueabi-gcc or WSL),
then executes real core.bin machine code in Unicorn to verify:
  1. BUS1 marker embedding, core_init publication, caps bitmask, and ORIL 8.2.6.0 / 8.2.5.7 / unknown fail-closed;
  2. EventManager::push priority ordering, PASS vs SWALLOW, unswallowable H01 KEY_POWER_OFF (0x15010012), push_event;
  3. Refcounted lazy single-detour & clean revert (A-on, B-on, A-off keeps B, stale handle, B-off restores stock, foreign-byte refusal);
  4. Render-end (2-byte aligned BEFORE/AFTER phases) and Sugilite PPF multi-subscriber dispatch & revert;
  5. In-memory priority-ordered touch bus (touch_subscribe / touch_unsubscribe / touch_dispatch);
  6. get_oril_info, topmost-category-wins query_live_view (USB-below-live allowed!), get_widget, set_label_text, set_widget_mode, uxc_register_override;
  7. Automatic cleanup_owner(m->addr) on mod_off and reload_mod (SMOD_V2_FLAG_BUS = 256);
  8. Live CTX_VERSION 6 -> 7 migration preserving enabled mods while bringing MlBusApi online;
  9. Multi-target caps parity (a7c_203, ilce_7m3) and fail-closed refusal on unverified a6100;
 10. Bounded pre-im.elf UXC bind-mount guard across all 5 sd_boot*.sh worker scripts.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

import unicorn as uc
from unicorn import arm_const as A

from project_paths import PROJECT_ROOT
from tools.research.pack_mod import extract_elf_text, fnv1a_32

MLV2_DIR = PROJECT_ROOT / "tools" / "native_camera" / "mlv2"

# Shared ABI constants (must match mlv2.h)
SHIM_MAGIC = 0x4853324D
BUS_API_MAGIC = 0x31535542  # "BUS1"
BUS_API_VER = 1
SMOD_MAGIC = 0x444F4D53
SMOD_V2_FLAG_BUS = 256

CAP_EV = 1 << 0
CAP_RENDER = 1 << 1
CAP_PPF = 1 << 2
CAP_TOUCH = 1 << 3
CAP_VIEW = 1 << 4
CAP_UXC = 1 << 5
CAP_ALL = CAP_EV | CAP_RENDER | CAP_PPF | CAP_TOUCH | CAP_VIEW | CAP_UXC

EVT_PASS = 0
EVT_SWALLOW = 1
KEY_POWER_OFF = 0x15010012
KEY_MENU_EVENT = 0x15010102
RENDER_BEFORE = 0
RENDER_AFTER = 1

# Verified 12-byte Thumb-2 prologues across CXD90045 targets
ORIG_EV = bytes.fromhex("2de9f04184b0044602af0846")
ORIG_RENDER = bytes.fromhex("2de9f04700f1080800af0446")
ORIG_PPF = bytes.fromhex("2de9f04184b0054604af036b")

# MlBusApi field byte offsets (ARM32)
BUS_OFF = {
    "magic": 0x00,
    "version": 0x04,
    "caps": 0x08,
    "reserved0": 0x0C,
    "ev_subscribe": 0x10,
    "ev_unsubscribe": 0x14,
    "push_event": 0x18,
    "render_subscribe": 0x1C,
    "render_unsubscribe": 0x20,
    "ppf_subscribe": 0x24,
    "ppf_unsubscribe": 0x28,
    "touch_subscribe": 0x2C,
    "touch_unsubscribe": 0x30,
    "touch_dispatch": 0x34,
    "get_oril_info": 0x38,
    "query_live_view": 0x3C,
    "get_widget": 0x40,
    "set_label_text": 0x44,
    "set_widget_mode": 0x48,
    "uxc_register_override": 0x4C,
    "uxc_unregister_override": 0x50,
    "cleanup_owner": 0x54,
}

# Target layout constants matching mlv2.h & core.c
TARGET_SPECS = {
    "ilce_6400": {
        "shim": 0x05662800,
        "set_text": 0x157356D0,
        "set_mode": 0x1573BA68,
        "menu_refresh": 0x15B92110,
        "view_base": 0x15700000,
        "anchor": 0x1615EC40,
        "libobj_ref": 0x05D18000,
        "ev_off": 0x00842528,
        "ev_off_8257": 0x00842598,
        "render_off": 0x0070AB22,
        "ppf_off": 0x0072B3C0,
        "vm_off": 0x014257EC,
        "idg_off": 0x00402D3C,
        "wgt_off": 0x005CA7DE,
        "evmgr_slot": 0x07089984,
        "evmgr_direct": False,
        "op_new": 0x05E15974,
        "ev_ctor": 0x05E14E20,
        "evmgr_push": 0x05E18D5C,
        "oril_b8": 0x644F1000,
        "oril_bc": 0x000D0798,
        "oril_aux48": 0xFA005A12,
        "expect_caps": CAP_ALL,
    },
    "a7c_203": {
        "shim": 0x05662800,
        "set_text": 0x155E6000 + 0x1821EC,
        "set_mode": 0x155E6000 + 0x18910C,
        "menu_refresh": 0x15DE7688,
        "view_base": 0x15700000,
        "anchor": 0x155E6000 + 0xD9F98C,
        "libobj_ref": 0x05D18000,
        "ev_off": 0x008A1894,
        "render_off": 0x006F6E0E,
        "ppf_off": 0x00774FF0,
        "vm_off": 0x0148D34C,
        "idg_off": 0x0015193A,
        "wgt_off": 0x005F05EE,
        "evmgr_slot": 0x05D18000 + 0x0148D210,
        "evmgr_direct": True,
        "op_new": 0x05D18000 + 0x00108C40,
        "ev_ctor": 0x05D18000 + 0x008A02E8,
        "evmgr_push": 0x05D18000 + 0x008A1894,
        "oril_b8": 0x64588400,
        "oril_bc": 0x000CA5C4,
        "oril_aux48": 0,
        "expect_caps": CAP_ALL,
    },
    "ilce_7m3": {
        "shim": 0x05662800,
        "set_text": 0x155E6000 + 0x158B48,
        "set_mode": 0x155E6000 + 0x15EFF8,
        "menu_refresh": 0x15B6908C,
        "view_base": 0x15700000,
        "anchor": 0x155E6000 + 0xA8DF9C,
        "libobj_ref": 0x05D18000,
        "ev_off": 0x00863F88,
        "render_off": 0x006BADFE,
        "ppf_off": 0x0073A100,
        "vm_off": 0x013289F4,
        "idg_off": 0x0014518C,
        "wgt_off": 0x005BC42E,
        "evmgr_slot": 0x05D18000 + 0x013288B8,
        "evmgr_direct": True,
        "op_new": 0x05D18000 + 0x00100A54,
        "ev_ctor": 0x05D18000 + 0x008629DC,
        "evmgr_push": 0x05D18000 + 0x00863F88,
        "oril_b8": 0x64696C80,
        "oril_bc": 0x000BCC34,
        "oril_aux48": 0,
        "expect_caps": CAP_ALL,
    },
    "a6100": {
        "shim": 0x05662800,
        "set_text": 0x155E6000 + 0x150030,
        "set_mode": 0x155E6000 + 0x1563C8,
        "menu_refresh": 0x15B936C4,
        "view_base": 0x15700000,
        "anchor": 0x155E6000 + 0xB7A658,
        "libobj_ref": 0x05D18000,
        "ev_off": 0x00842528,
        "render_off": 0,
        "ppf_off": 0,
        "vm_off": 0x01425DAC,
        "idg_off": 0,
        "wgt_off": 0x005CA7DE,
        "evmgr_slot": 0x05D18000 + 0x01425C70,
        "evmgr_direct": True,
        "op_new": 0x05D18000 + 0x000FD974,
        "ev_ctor": 0x05D18000 + 0x00840FDC,
        "evmgr_push": 0x05D18000 + 0x00842528,
        "oril_b8": 0x644F1000,
        "oril_bc": 0x000D0798,
        "oril_aux48": 0xFA005A0E,
        "expect_caps": CAP_EV | CAP_TOUCH | CAP_UXC,
    },
}


def _to_wsl_path(p: Path) -> str:
    s = str(p.resolve())
    if len(s) >= 2 and s[1] == ":":
        drive = s[0].lower()
        rest = s[2:].replace("\\", "/")
        return f"/mnt/{drive}{rest}"
    return s.replace("\\", "/")


def _find_arm_gcc_runner() -> tuple[str, list[str]] | None:
    if shutil.which("arm-linux-gnueabi-gcc"):
        return ("native", [])
    if os.name == "nt" and shutil.which("wsl"):
        for distro in ("Ubuntu-24.04", "Ubuntu-22.04", "Ubuntu", None):
            cmd = ["wsl"] + (["-d", distro] if distro else []) + ["--", "arm-linux-gnueabi-gcc", "--version"]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
                if r.returncode == 0 and "arm-linux-gnueabi-gcc" in r.stdout:
                    return ("wsl", ["wsl"] + (["-d", distro] if distro else []) + ["--"])
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def _build_target(runner: tuple[str, list[str]], target: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    mode, prefix = runner
    if mode == "native":
        env = dict(os.environ, CI_SKIP_SYSROOT="1")
        subprocess.run(
            ["bash", str(MLV2_DIR / "build_wsl.sh"), str(out_dir), "--target", target],
            cwd=str(PROJECT_ROOT),
            env=env,
            check=True,
            capture_output=True,
        )
    else:
        script = out_dir / "_build.sh"
        script.write_text(
            "#!/bin/bash\n"
            "set -euo pipefail\n"
            f"cd '{_to_wsl_path(PROJECT_ROOT)}'\n"
            f"CI_SKIP_SYSROOT=1 bash tools/native_camera/mlv2/build_wsl.sh '{_to_wsl_path(out_dir)}' --target '{target}'\n",
            encoding="utf-8",
            newline="\n",
        )
        subprocess.run(
            prefix + ["bash", _to_wsl_path(script)],
            check=True,
            capture_output=True,
        )
    return out_dir


def _pack_smod_v2_bus_mod(name: str, code: bytes, flags: int = SMOD_V2_FLAG_BUS, bss_size: int = 16) -> bytes:
    """Pack a minimal hookless SMOD v2 mod (e.g. a BUS1 subscriber mod) with Thumb on()/off()."""
    if len(code) % 4:
        code = code + b"\x00" * (4 - (len(code) % 4))
    hdr = struct.pack(
        "<III32s6I",
        SMOD_MAGIC,
        2,
        flags,
        name.encode("ascii")[:31].ljust(32, b"\0"),
        len(code),
        fnv1a_32(code),
        bss_size,
        1,  # on_off = +0 | 1
        5,  # off_off = +4 | 1
        0,  # hook_count = 0 (uses MlBusApi!)
    )
    return hdr + code


class BusHarness:
    """Unicorn 2.1.4 harness running real compiled shim.elf + core.bin with synthetic libObj.so hooks."""

    MENU = 0x30000000
    NODES = 0x31000000
    STUBS = 0x32000000
    CBS = 0x35000000
    DATA = 0x36000000
    MMAP0 = 0x40000000
    STACK = 0x50000000
    STOP = 0x5F000000

    def __init__(
        self,
        build_dir: Path,
        target: str = "ilce_6400",
        *,
        files: dict[str, bytes] | None = None,
        oril_b8: int | None = None,
        oril_bc: int | None = None,
        oril_aux48: int | None = None,
        oril_valid: bool = True,
        map_libobj: bool = True,
    ) -> None:
        self.spec = TARGET_SPECS[target]
        self.target = target
        self.shim_addr, shim_code, self.shim_syms = extract_elf_text((build_dir / "shim.elf").read_bytes())
        self.core_bin = (build_dir / "core.bin").read_bytes()
        self.oril_b8 = self.spec["oril_b8"] if oril_b8 is None else oril_b8
        self.oril_bc = self.spec["oril_bc"] if oril_bc is None else oril_bc
        self.oril_aux48 = self.spec["oril_aux48"] if oril_aux48 is None else oril_aux48
        self.oril_valid = oril_valid

        self.libobj_base = self.spec["libobj_ref"]
        self.files: dict[str, bytes] = {"/tmp_bt/mlv2/core.bin": self.core_bin}
        if map_libobj:
            self.files["/proc/self/maps"] = (
                f"{self.libobj_base:08x}-{self.libobj_base + 0x01600000:08x} "
                "r-xp 00000000 fc:0f 22409 /usr/lib/libObj.so\n"
            ).encode("ascii")
        if files:
            self.files.update(files)

        self.fds: dict[int, list] = {}
        self.next_fd = 3
        self.mm_next = self.MMAP0
        self.log: list[str] = []
        self.texts: list[tuple[int, str]] = []
        self.mode_calls: list[tuple[int, int]] = []
        self.pushed_events: list[tuple[str, tuple]] = []
        self.widget_lookups: list[tuple[int, int, int]] = []
        self.widget_ret = 0x36004000
        self.widget_err = 0

        # Per-callback Python handlers mapped inside self.CBS (each 4B: bx lr; nop)
        self.cb_handlers: dict[int, callable] = {}
        self.cb_next = self.CBS

        # Synthetic ViewManager + IdGenerator mapping
        self.view_name_to_id: dict[str, int] = {
            "view/STLREC": 101,
            "view/MOVIE_REC_PATCH": 102,
            "view/GLOBAL_MENU": 201,
            "view/SINGLEPB": 202,
            "view/USBAUTO": 203,
            "view/USBMTP": 204,
        }
        self.view_stack: list[tuple[int, int]] = []  # (view_ptr, view_id)

        # Track stock firmware body hits
        self.fw_ev_calls: list[tuple[int, int, int]] = []
        self.fw_ev_ret = 0xCAFE0001
        self.fw_render_calls: list[tuple[int, int, int]] = []
        self.fw_ppf_calls: list[int] = []
        self.fw_ppf_ret = 0xBEEF0002

        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        m.mem_map(self.shim_addr & ~0xFFF, 0x2000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(self.shim_addr, shim_code)

        # Map view, menu, nodes, stubs, callbacks, data, stack, stop
        mapped_ranges = [
            (self.spec["view_base"], 0x100000),
            (self.spec["menu_refresh"] & ~0xFFF, 0x2000),
            (self.spec["anchor"] & ~0xFFF, 0x1000),
            (self.MENU, 0x20000),
            (self.NODES, 0x10000),
            (self.STUBS, 0x1000),
            (self.CBS, 0x2000),
            (self.DATA, 0x10000),
            (self.STACK - 0x10000, 0x10000),
            (self.STOP, 0x1000),
        ]
        # Map libObj.so synthetic pages
        self.ev_va = 0
        self.render_va = 0
        self.ppf_va = 0
        self.vm_va = 0
        self.idg_va = 0
        self.wgt_va = 0
        if map_libobj:
            ev_off = self.spec["ev_off_8257"] if (target == "ilce_6400" and self.oril_b8 == 0x644D3380) else self.spec["ev_off"]
            self.ev_va = self.libobj_base + ev_off if ev_off else 0
            if target == "ilce_6400" and self.oril_b8 == 0x644D3380:
                self.render_va = self.libobj_base + 0x0070AB9A
                self.ppf_va = self.libobj_base + 0x0072B430
                self.vm_va = self.libobj_base + 0x01424EAC
                self.idg_va = self.libobj_base + 0x00402DB4
                self.wgt_va = self.libobj_base + 0x005CA856
            else:
                self.render_va = self.libobj_base + self.spec["render_off"] if self.spec["render_off"] else 0
                self.ppf_va = self.libobj_base + self.spec["ppf_off"] if self.spec["ppf_off"] else 0
                self.vm_va = self.libobj_base + self.spec["vm_off"] if self.spec["vm_off"] else 0
                self.idg_va = self.libobj_base + self.spec["idg_off"] if self.spec["idg_off"] else 0
                self.wgt_va = self.libobj_base + self.spec["wgt_off"] if self.spec["wgt_off"] else 0

            pages = set()
            for a in (
                self.ev_va,
                self.render_va,
                self.ppf_va,
                self.vm_va,
                self.idg_va,
                self.wgt_va,
                self.spec["evmgr_slot"],
                self.spec["op_new"],
                self.spec["ev_ctor"],
                self.spec["evmgr_push"],
                0x064B5000,  # MTL_HOOK_ADDR page on ilce_6400
                0x0652D000,  # MTL_HOOK_ADDR page on ilce_7m3
                self.libobj_base + 0x85F000,
            ):
                if a:
                    pages.add(a & ~0xFFF)
            for pg in sorted(pages):
                mapped_ranges.append((pg, 0x2000))

        # Merge overlapping/adjacent ranges and map contiguously for fast Unicorn execution
        intervals = sorted((base & ~0xFFF, (base + sz + 0xFFF) & ~0xFFF) for base, sz in mapped_ranges)
        merged: list[list[int]] = []
        shim_lo, shim_hi = self.shim_addr & ~0xFFF, (self.shim_addr & ~0xFFF) + 0x2000
        for lo, hi in intervals:
            if merged and lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        for lo, hi in merged:
            if hi <= shim_lo or lo >= shim_hi:
                m.mem_map(lo, hi - lo)
            else:
                if lo < shim_lo:
                    m.mem_map(lo, shim_lo - lo)
                if hi > shim_hi:
                    m.mem_map(shim_hi, hi - shim_hi)

        # Write menu_refresh stub that calls ml_after_refresh
        after_rf = self.shim_syms["ml_after_refresh"] | 1
        m.mem_write(
            self.spec["menu_refresh"],
            bytes.fromhex("10b50446014a904710bd00bf") + struct.pack("<I", after_rf),
        )

        # Write firmware menu root node (6 stock tabs)
        vt = self.NODES + 0x1000
        m.mem_write(vt, struct.pack("<72I", *[(self.STUBS + 4 * i) | 1 for i in range(72)]))
        kids = self.NODES + 0x2000
        tabs = [self.NODES + 0x3000 + 0x40 * i for i in range(6)]
        for t in tabs:
            m.mem_write(t, struct.pack("<10I", vt, 0, 0, 0, 0, 2, 1, 0, 0, 0))
        m.mem_write(kids, struct.pack("<6I", *tabs))
        self.root = self.NODES
        m.mem_write(self.NODES, struct.pack("<10I", vt, kids, 6, 0, 0, 1, 1, 0, 0, 0))
        m.mem_write(self.MENU + 0x1F0, struct.pack("<I", 7))
        m.mem_write(self.MENU + 0x1F4, struct.pack("<I", 1))

        # Write stock 12-byte prologues + body-return hooks for EV / RENDER / PPF
        if self.ev_va:
            m.mem_write(self.ev_va, ORIG_EV + bytes.fromhex("00bf00bf"))
        if self.render_va:
            m.mem_write(self.render_va, ORIG_RENDER + bytes.fromhex("00bf00bf"))
        if self.ppf_va:
            m.mem_write(self.ppf_va, ORIG_PPF + bytes.fromhex("00bf00bf"))

        # Wire synthetic g_pEvtMgr for push_event
        if map_libobj:
            self.evmgr_obj = self.DATA + 0x1000
            if self.spec["evmgr_direct"]:
                m.mem_write(self.spec["evmgr_slot"], struct.pack("<I", self.evmgr_obj))
            else:
                ptr_slot = self.DATA + 0x1040
                m.mem_write(ptr_slot, struct.pack("<I", self.evmgr_obj))
                m.mem_write(self.spec["evmgr_slot"], struct.pack("<I", ptr_slot))

        # Wire synthetic ViewManager
        self.vm_obj = self.DATA + 0x2000
        self.vm_slots = self.DATA + 0x2100
        if self.vm_va:
            m.mem_write(self.vm_va, struct.pack("<I", self.vm_obj))

        m.hook_add(uc.UC_HOOK_INTR, self._syscall)
        m.hook_add(uc.UC_HOOK_CODE, self._code)

    def register_cb(self, py_fn) -> int:
        addr = self.cb_next
        self.cb_next += 4
        self.m.mem_write(addr, b"\x70\x47\x00\xbf")  # bx lr; nop
        self.cb_handlers[addr] = py_fn
        return addr | 1

    def set_view_stack(self, entries: list[tuple[int, int]]) -> None:
        self.view_stack = list(entries)
        self.m.mem_write(self.vm_obj, struct.pack("<I", len(entries)))
        self.m.mem_write(self.vm_obj + 0x20, struct.pack("<I", self.vm_slots))
        buf = bytearray()
        for vptr, vid in entries:
            buf += struct.pack("<4I", 0, vptr, vid & 0xFFFFFFFF, 0)
        self.m.mem_write(self.vm_slots, bytes(buf))

    def mmap(self, n: int) -> int:
        a = self.mm_next
        n = (n + 0xFFF) & ~0xFFF
        self.m.mem_map(a, n)
        self.mm_next += n + 0x1000
        return a

    def u32(self, a: int) -> int:
        return struct.unpack("<I", self.m.mem_read(a, 4))[0]

    def read_cstr(self, a: int, max_len: int = 128) -> str:
        raw = bytearray()
        for off in range(max_len):
            b = bytes(self.m.mem_read(a + off, 1))
            if b == b"\0":
                break
            raw += b
        return raw.decode("ascii", errors="replace")

    def _ret(self, val: int = 0) -> None:
        self.m.reg_write(A.UC_ARM_REG_R0, val & 0xFFFFFFFF)
        self.m.reg_write(A.UC_ARM_REG_PC, self.m.reg_read(A.UC_ARM_REG_LR))

    def _code(self, m, pc: int, size: int, _) -> None:
        r0 = m.reg_read(A.UC_ARM_REG_R0)
        r1 = m.reg_read(A.UC_ARM_REG_R1)
        r2 = m.reg_read(A.UC_ARM_REG_R2)
        r3 = m.reg_read(A.UC_ARM_REG_R3)
        sp = m.reg_read(A.UC_ARM_REG_SP)
        if pc == self.STOP:
            m.emu_stop()
        elif pc in self.cb_handlers:
            s0 = self.u32(sp)
            s1 = self.u32(sp + 4)
            rc = self.cb_handlers[pc](r0, r1, r2, r3, s0, s1)
            self._ret(0 if rc is None else rc)
        elif self.ev_va and pc == self.ev_va + 12:
            # Executed after ORIG_EV prologue: r4=mgr, r0=ev, r2=notify; unwind push.w {r4-r8,lr} + sub sp,#16
            self.fw_ev_calls.append((m.reg_read(A.UC_ARM_REG_R4), r0, r2))
            m.reg_write(A.UC_ARM_REG_SP, sp + 16)
            regs = struct.unpack("<6I", m.mem_read(sp + 16, 24))
            m.reg_write(A.UC_ARM_REG_SP, sp + 40)
            for reg, val in zip(
                (A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R6, A.UC_ARM_REG_R7, A.UC_ARM_REG_R8, A.UC_ARM_REG_LR),
                regs,
            ):
                m.reg_write(reg, val)
            self._ret(self.fw_ev_ret)
        elif self.render_va and pc == self.render_va + 12:
            # Executed after ORIG_RENDER prologue: r4=cmd, r1=records, r2=count; unwind push.w {r4-r10,lr}
            self.fw_render_calls.append((m.reg_read(A.UC_ARM_REG_R4), r1, r2))
            regs = struct.unpack("<8I", m.mem_read(sp, 32))
            m.reg_write(A.UC_ARM_REG_SP, sp + 32)
            for reg, val in zip(
                (
                    A.UC_ARM_REG_R4,
                    A.UC_ARM_REG_R5,
                    A.UC_ARM_REG_R6,
                    A.UC_ARM_REG_R7,
                    A.UC_ARM_REG_R8,
                    A.UC_ARM_REG_R9,
                    A.UC_ARM_REG_R10,
                    A.UC_ARM_REG_LR,
                ),
                regs,
            ):
                m.reg_write(reg, val)
            self._ret(0)
        elif self.ppf_va and pc == self.ppf_va + 12:
            # Executed after ORIG_PPF prologue: r5=job; unwind push.w {r4-r8,lr} + sub sp,#16
            self.fw_ppf_calls.append(m.reg_read(A.UC_ARM_REG_R5))
            regs = struct.unpack("<6I", m.mem_read(sp + 16, 24))
            m.reg_write(A.UC_ARM_REG_SP, sp + 40)
            for reg, val in zip(
                (A.UC_ARM_REG_R4, A.UC_ARM_REG_R5, A.UC_ARM_REG_R6, A.UC_ARM_REG_R7, A.UC_ARM_REG_R8, A.UC_ARM_REG_LR),
                regs,
            ):
                m.reg_write(reg, val)
            self._ret(self.fw_ppf_ret)
        elif pc == self.spec["set_text"]:
            self.texts.append((r0, self.read_cstr(r1)))
            self._ret()
        elif pc == self.spec["set_mode"]:
            self.mode_calls.append((r0, r1))
            self._ret()
        elif self.idg_va and pc == self.idg_va:
            name = self.read_cstr(r0)
            self._ret(self.view_name_to_id.get(name, 0))
        elif self.wgt_va and pc == self.wgt_va:
            self.widget_lookups.append((r0, r1, r2))
            m.mem_write(r3, struct.pack("<I", self.widget_err))
            self._ret(0 if self.widget_err else self.widget_ret)
        elif pc == self.spec["op_new"]:
            ev_buf = self.DATA + 0x3000
            self.pushed_events.append(("new", (r0, ev_buf)))
            self._ret(ev_buf)
        elif pc == self.spec["ev_ctor"]:
            m.mem_write(r0, struct.pack("<4I", 0, r1, r2, r3))
            self.pushed_events.append(("ctor", (r0, r1, r2, r3)))
            self._ret(r0)
        elif pc == self.spec["evmgr_push"] and self.spec["evmgr_push"] != self.ev_va:
            self.pushed_events.append(("push", (r0, r1, r2)))
            self._ret(1)
        elif self.STUBS <= pc < self.STUBS + 0x1000:
            idx = (pc - self.STUBS) // 4
            if idx in (23, 32):
                m.mem_write(r2, struct.pack("<I", 7))
                self._ret(1)
            else:
                self._ret(0)

    def _syscall(self, m, intno: int, _) -> None:
        n = m.reg_read(A.UC_ARM_REG_R7)
        a = [
            m.reg_read(x)
            for x in (
                A.UC_ARM_REG_R0,
                A.UC_ARM_REG_R1,
                A.UC_ARM_REG_R2,
                A.UC_ARM_REG_R3,
                A.UC_ARM_REG_R4,
                A.UC_ARM_REG_R5,
            )
        ]
        res = 0
        if n == 5:  # open
            path = self.read_cstr(a[0])
            if path.endswith("mod_loader.log"):
                res = 99
            elif path == "/dev/mem":
                res = self.next_fd
                self.next_fd += 1
                self.fds[res] = ["devmem", 0, 0]
            elif a[1] in (0x241, 0x441):
                if a[1] == 0x241 or path not in self.files:
                    self.files[path] = b""
                res = self.next_fd
                self.next_fd += 1
                self.fds[res] = ["wfile", path, 0]
            elif a[1] & 0o40000:
                entries: dict[str, int] = {}
                prefix = path + "/"
                for p in self.files:
                    if p.startswith(prefix):
                        rem = p[len(prefix):]
                        if "/" in rem:
                            entries[rem.split("/", 1)[0]] = 4
                        else:
                            entries.setdefault(rem, 8)
                if entries or path == "/tmp_bt/mods":
                    res = self.next_fd
                    self.next_fd += 1
                    self.fds[res] = ["dir", sorted(entries.items()), False]
                else:
                    res = -2
            elif path in self.files:
                res = self.next_fd
                self.next_fd += 1
                self.fds[res] = ["file", self.files[path], 0]
            else:
                res = -2
        elif n == 3:  # read
            f = self.fds[a[0]]
            data = f[1][f[2]:f[2] + a[2]]
            m.mem_write(a[1], data)
            f[2] += len(data)
            res = len(data)
        elif n == 4:  # write
            data = bytes(m.mem_read(a[1], a[2]))
            if a[0] == 99:
                self.log.append(data.decode("ascii", errors="replace").strip())
            elif self.fds.get(a[0], [None])[0] == "wfile":
                self.files[self.fds[a[0]][1]] += data
            res = a[2]
        elif n == 6:  # close
            self.fds.pop(a[0], None)
        elif n == 10:  # unlink
            path = self.read_cstr(a[0])
            res = 0 if self.files.pop(path, None) is not None else -2
        elif n == 19:  # lseek
            res = 0 if a[0] == 99 else a[1]
            if a[0] != 99:
                self.fds[a[0]][2] = a[1]
        elif n == 91:  # munmap
            res = 0
        elif n == 125:  # mprotect
            m.mem_protect(a[0], a[1], uc.UC_PROT_ALL)
            res = 0
        elif n == 158:  # sched_yield
            res = 0
        elif n == 192:  # mmap2
            if a[4] in self.fds and self.fds[a[4]][0] == "devmem":
                if a[5] == (0x035C6000 >> 12) and self.oril_valid:
                    pg = self.mmap(4096)
                    hdr = bytearray(4096)
                    struct.pack_into("<3I", hdr, 0, 0xEA00000A, 0x4C49524F, 4)
                    struct.pack_into("<2I", hdr, 0xB8, self.oril_b8, self.oril_bc)
                    struct.pack_into("<I", hdr, 0x48, self.oril_aux48)
                    m.mem_write(pg, bytes(hdr))
                    res = pg
                else:
                    res = 0xFFFFFFFF
            else:
                res = self.mmap(a[1])
        elif n == 217:  # getdents64
            f = self.fds[a[0]]
            if f[2]:
                res = 0
            else:
                buf = b""
                for name, dtype in f[1]:
                    nm = name.encode("ascii") + b"\0"
                    rl = (19 + len(nm) + 7) & ~7
                    buf += struct.pack("<QqHB", 1, 0, rl, dtype) + nm.ljust(rl - 19, b"\0")
                m.mem_write(a[1], buf)
                f[2] = True
                res = len(buf)
        elif n == 242:  # sched_getaffinity
            m.mem_write(a[2], struct.pack("<I", 1))
        elif n == 241:  # sched_setaffinity
            res = 0
        elif n == 0x0F0002:  # cacheflush
            res = 0
        else:
            raise AssertionError(f"unexpected syscall {n}")
        m.reg_write(A.UC_ARM_REG_R0, res & 0xFFFFFFFF)

    def call_at(self, addr: int, *args: int) -> int:
        m = self.m
        sp = self.STACK - 0x100
        if len(args) > 4:
            stack_args = args[4:]
            # Keep 8-byte SP alignment
            pad = len(stack_args) + (len(stack_args) & 1)
            sp -= pad * 4
            for i, v in enumerate(stack_args):
                m.mem_write(sp + i * 4, struct.pack("<I", v & 0xFFFFFFFF))
        for reg, v in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), args[:4]):
            m.reg_write(reg, v & 0xFFFFFFFF)
        m.reg_write(A.UC_ARM_REG_SP, sp)
        m.reg_write(A.UC_ARM_REG_LR, self.STOP | 1)
        m.emu_start(addr | 1, self.STOP, count=5_000_000)
        return m.reg_read(A.UC_ARM_REG_R0)

    def call_shim(self, sym: str, *args: int) -> int:
        return self.call_at(self.shim_syms[sym], *args)

    def open_menu(self) -> None:
        self.call_shim("ml_before_set_root", self.MENU, self.root)
        self.call_shim("ml_after_refresh", self.MENU)

    def press_item(self, idx: int) -> int:
        tab = self.u32(self.u32(self.root + 4) + 24)
        page = self.u32(self.u32(tab + 4) + (idx // 6) * 4)
        item = self.u32(self.u32(page + 4) + (idx % 6) * 4)
        return self.call_shim("ml_before_enter", self.MENU, item)

    def shim_state_addr(self) -> int:
        return self.u32(self.shim_addr)

    def bus_api_addr(self) -> int:
        s = self.shim_state_addr()
        assert s != 0 and self.u32(s) == SHIM_MAGIC
        assert self.u32(s + 0x34) == BUS_API_MAGIC
        bus = self.u32(s + 0x38)
        assert bus != 0
        return bus

    def bus_call(self, method: str, *args: int) -> int:
        fn = self.u32(self.bus_api_addr() + BUS_OFF[method])
        assert fn != 0, f"MlBusApi.{method} is NULL"
        return self.call_at(fn, *args)

    @staticmethod
    def i32(v: int) -> int:
        return v - 0x100000000 if v >= 0x80000000 else v


_RUNNER = _find_arm_gcc_runner()


@unittest.skipUnless(_RUNNER is not None, "arm-linux-gnueabi-gcc (native or WSL) required")
class TestMlBusApiUnicorn(unittest.TestCase):
    """End-to-end Unicorn 2.1.4 tests against compiled ARM Thumb-2 core.bin targets."""

    _tmp: tempfile.TemporaryDirectory
    _builds: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="mlv2_bus1_test_")
        base = Path(cls._tmp.name)
        cls._builds = {}
        for target in ("ilce_6400", "a7c_203", "ilce_7m3", "a6100"):
            cls._builds[target] = _build_target(_RUNNER, target, base / target)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_bus1_marker_init_and_oril_variants(self) -> None:
        for target, bdir in self._builds.items():
            core_bytes = (bdir / "core.bin").read_bytes()
            self.assertIn(b"BUS1", core_bytes, f"{target} core.bin missing BUS1 marker")
            self.assertLessEqual(len(core_bytes), 64 * 1024 + 20)

        # 1. ILCE-6400 8.2.6.0 full caps
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()
        bus = h.bus_api_addr()
        self.assertEqual(h.u32(bus + BUS_OFF["magic"]), BUS_API_MAGIC)
        self.assertEqual(h.u32(bus + BUS_OFF["version"]), BUS_API_VER)
        self.assertEqual(h.u32(bus + BUS_OFF["caps"]), CAP_ALL)
        self.assertIn("bus_init 0000003f", h.log)

        # 2. ILCE-6400 8.2.5.7 runtime ORIL disambiguation
        h2 = BusHarness(
            self._builds["ilce_6400"],
            "ilce_6400",
            oril_b8=0x644D3380,
            oril_bc=0x000CEE64,
            oril_aux48=0,
        )
        h2.open_menu()
        self.assertEqual(h2.u32(h2.bus_api_addr() + BUS_OFF["caps"]), CAP_ALL)
        cb = h2.register_cb(lambda *_: EVT_PASS)
        hdl = h2.i32(h2.bus_call("ev_subscribe", 0x41000000, 0, cb, 0))
        self.assertGreater(hdl, 0)
        # Verify 8.2.5.7 target patched (not Stock)
        self.assertNotEqual(bytes(h2.m.mem_read(h2.ev_va, 12)), ORIG_EV)
        self.assertEqual(h2.i32(h2.bus_call("ev_unsubscribe", hdl)), 0)
        self.assertEqual(bytes(h2.m.mem_read(h2.ev_va, 12)), ORIG_EV)

        # 3. Unknown ORIL on ILCE-6400 fails closed
        h_unk = BusHarness(
            self._builds["ilce_6400"],
            "ilce_6400",
            oril_b8=0x11111111,
            oril_bc=0x22222222,
            oril_aux48=0,
        )
        h_unk.open_menu()
        self.assertEqual(h_unk.u32(h_unk.bus_api_addr() + BUS_OFF["caps"]), CAP_TOUCH | CAP_UXC)
        cb_u = h_unk.register_cb(lambda *_: EVT_PASS)
        self.assertEqual(h_unk.i32(h_unk.bus_call("ev_subscribe", 0x41000000, 0, cb_u, 0)), -1)
        self.assertEqual(h_unk.i32(h_unk.bus_call("render_subscribe", 0x41000000, RENDER_BEFORE, 0, cb_u, 0)), -1)
        self.assertEqual(h_unk.i32(h_unk.bus_call("ppf_subscribe", 0x41000000, 0, cb_u, 0)), -1)
        self.assertEqual(h_unk.i32(h_unk.bus_call("query_live_view")), -1)

    def test_event_bus_priority_swallow_pass_and_h01_power_off(self) -> None:
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()

        seen: list[tuple[str, int, int]] = []
        swallow_mid = [False]
        swallow_hi = [False]

        def make_cb(tag: str, sw_flag: list[bool] | None = None):
            def _fn(ev_id, mgr, ev, notify, user, _s1):
                seen.append((tag, ev_id, user))
                return EVT_SWALLOW if (sw_flag and sw_flag[0]) else EVT_PASS
            return h.register_cb(_fn)

        # Register out of priority order: +10, -5, 0
        h_lo = h.i32(h.bus_call("ev_subscribe", 0x41000000, 10, make_cb("lo"), 0x10))
        h_hi = h.i32(h.bus_call("ev_subscribe", 0x42000000, -5 & 0xFF, make_cb("hi", swallow_hi), 0x20))
        h_mid = h.i32(h.bus_call("ev_subscribe", 0x43000000, 0, make_cb("mid", swallow_mid), 0x30))
        self.assertTrue(h_lo > 0 and h_hi > 0 and h_mid > 0)

        ev_ptr = h.DATA + 0x4000
        mgr_ptr = h.DATA + 0x4100

        # 1. All PASS -> priority order [-5, 0, +10] + firmware runs
        h.m.mem_write(ev_ptr, struct.pack("<4I", 0, 0x15010052, 4, 1))
        rc = h.call_at(h.ev_va, mgr_ptr, ev_ptr, 1)
        self.assertEqual(seen, [("hi", 0x15010052, 0x20), ("mid", 0x15010052, 0x30), ("lo", 0x15010052, 0x10)])
        self.assertEqual(h.fw_ev_calls, [(mgr_ptr, ev_ptr, 1)])
        self.assertEqual(rc, h.fw_ev_ret)

        # 2. Mid returns SWALLOW -> lo skipped, firmware skipped, return 0
        seen.clear()
        h.fw_ev_calls.clear()
        swallow_mid[0] = True
        rc = h.call_at(h.ev_va, mgr_ptr, ev_ptr, 1)
        self.assertEqual(seen, [("hi", 0x15010052, 0x20), ("mid", 0x15010052, 0x30)])
        self.assertEqual(h.fw_ev_calls, [])
        self.assertEqual(rc, 0)

        # 3. H01 KEY_POWER_OFF (0x15010012): even if highest-priority subscriber returns SWALLOW,
        #    ALL subscribers MUST receive it AND stock firmware MUST run!
        seen.clear()
        h.fw_ev_calls.clear()
        swallow_hi[0] = True
        swallow_mid[0] = True
        h.m.mem_write(ev_ptr, struct.pack("<4I", 0, KEY_POWER_OFF, 4, 1))
        rc = h.call_at(h.ev_va, mgr_ptr, ev_ptr, 1)
        self.assertEqual(seen, [("hi", KEY_POWER_OFF, 0x20), ("mid", KEY_POWER_OFF, 0x30), ("lo", KEY_POWER_OFF, 0x10)])
        self.assertEqual(h.fw_ev_calls, [(mgr_ptr, ev_ptr, 1)])
        self.assertEqual(rc, h.fw_ev_ret)

        # 4. push_event allocates, constructs, and queues event
        h.pushed_events.clear()
        prc = h.bus_call("push_event", KEY_MENU_EVENT, 4, 1)
        self.assertEqual(prc, 1)
        self.assertEqual(h.pushed_events[0][0], "new")
        self.assertEqual(h.pushed_events[1], ("ctor", (h.DATA + 0x3000, KEY_MENU_EVENT, 4, 1)))
        self.assertEqual(h.pushed_events[2], ("push", (h.evmgr_obj, h.DATA + 0x3000, 1)))

    def test_lazy_detour_refcounted_revert_a_on_b_on_a_off_b_off(self) -> None:
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()

        # Before any subscriber: stock bytes untouched
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)

        seen: list[str] = []
        cb_a = h.register_cb(lambda *_: (seen.append("A"), EVT_PASS)[1])
        cb_b = h.register_cb(lambda *_: (seen.append("B"), EVT_PASS)[1])

        # A-on: patches target
        ha = h.i32(h.bus_call("ev_subscribe", 0x41000000, 0, cb_a, 0))
        self.assertGreater(ha, 0)
        detour_a = bytes(h.m.mem_read(h.ev_va, 12))
        self.assertNotEqual(detour_a, ORIG_EV)

        # B-on: keeps the exact same single detour
        hb = h.i32(h.bus_call("ev_subscribe", 0x42000000, 1, cb_b, 0))
        self.assertGreater(hb, 0)
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), detour_a)

        ev_ptr = h.DATA + 0x4000
        h.m.mem_write(ev_ptr, struct.pack("<4I", 0, 0x15010062, 4, 1))
        h.call_at(h.ev_va, h.DATA + 0x4100, ev_ptr, 1)
        self.assertEqual(seen, ["A", "B"])

        # A-off: detour stays active for B!
        self.assertEqual(h.i32(h.bus_call("ev_unsubscribe", ha)), 0)
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), detour_a)
        # Stale handle double-unsubscribe rejected without disturbing B
        self.assertEqual(h.i32(h.bus_call("ev_unsubscribe", ha)), -1)

        seen.clear()
        h.call_at(h.ev_va, h.DATA + 0x4100, ev_ptr, 1)
        self.assertEqual(seen, ["B"])

        # B-off: restores exact stock 12-byte prologue!
        self.assertEqual(h.i32(h.bus_call("ev_unsubscribe", hb)), 0)
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)

        # Foreign bytes at target: fail-closed refusal (-2), bytes preserved
        foreign = b"\x00\xbf" * 6
        h.m.mem_write(h.ev_va, foreign)
        self.assertEqual(h.i32(h.bus_call("ev_subscribe", 0x41000000, 0, cb_a, 0)), -2)
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), foreign)

    def test_render_before_after_and_ppf_buses(self) -> None:
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()

        # Verify render_end is 2-byte aligned (addr % 4 == 2)
        self.assertEqual(h.render_va % 4, 2)
        self.assertEqual(bytes(h.m.mem_read(h.render_va, 12)), ORIG_RENDER)

        order: list[tuple] = []

        # Intercept stock render_end completion to record exact ordering against BEFORE/AFTER
        orig_fw_render = h.fw_render_calls
        def _ren_cb(tag):
            def _fn(cmd, recs, cnt, phase, user, _s1):
                order.append((tag, phase, cmd, recs, cnt, user, len(orig_fw_render)))
                return 0
            return h.register_cb(_fn)

        r_b2 = h.i32(h.bus_call("render_subscribe", 0x41000000, RENDER_BEFORE, 5, _ren_cb("B2"), 2))
        r_a2 = h.i32(h.bus_call("render_subscribe", 0x41000000, RENDER_AFTER, 10, _ren_cb("A2"), 4))
        r_b1 = h.i32(h.bus_call("render_subscribe", 0x42000000, RENDER_BEFORE, -1 & 0xFF, _ren_cb("B1"), 1))
        r_a1 = h.i32(h.bus_call("render_subscribe", 0x42000000, RENDER_AFTER, -2 & 0xFF, _ren_cb("A1"), 3))
        self.assertTrue(min(r_b2, r_a2, r_b1, r_a1) > 0)
        # Invalid phase rejected
        self.assertEqual(h.i32(h.bus_call("render_subscribe", 0x41000000, 99, 0, _ren_cb("X"), 0)), -1)

        h.call_at(h.render_va, 0x36000100, 0x36000200, 3)
        self.assertEqual(h.fw_render_calls, [(0x36000100, 0x36000200, 3)])
        # B1, B2 ran BEFORE firmware (len(fw_render_calls) == 0); A1, A2 ran AFTER (len == 1)
        self.assertEqual(
            order,
            [
                ("B1", RENDER_BEFORE, 0x36000100, 0x36000200, 3, 1, 0),
                ("B2", RENDER_BEFORE, 0x36000100, 0x36000200, 3, 2, 0),
                ("A1", RENDER_AFTER, 0x36000100, 0x36000200, 3, 3, 1),
                ("A2", RENDER_AFTER, 0x36000100, 0x36000200, 3, 4, 1),
            ],
        )

        # Unsubscribe all 4 -> exact ORIG_RENDER restored
        for hdl in (r_b2, r_a2, r_b1, r_a1):
            self.assertEqual(h.i32(h.bus_call("render_unsubscribe", hdl)), 0)
        self.assertEqual(bytes(h.m.mem_read(h.render_va, 12)), ORIG_RENDER)

        # PPF bus (4-byte aligned)
        self.assertEqual(h.ppf_va % 4, 0)
        ppf_order: list[tuple[str, int, int]] = []
        p1 = h.i32(h.bus_call("ppf_subscribe", 0x41000000, 2, h.register_cb(lambda job, u, *_: ppf_order.append(("P2", job, u))), 0x22))
        p2 = h.i32(h.bus_call("ppf_subscribe", 0x42000000, -3 & 0xFF, h.register_cb(lambda job, u, *_: ppf_order.append(("P1", job, u))), 0x11))
        self.assertTrue(p1 > 0 and p2 > 0)
        job_ptr = h.DATA + 0x5000
        h.m.mem_write(job_ptr + 0x30, struct.pack("<I", 0x12345678))
        prc = h.call_at(h.ppf_va, job_ptr)
        self.assertEqual(ppf_order, [("P1", job_ptr, 0x11), ("P2", job_ptr, 0x22)])
        self.assertEqual(h.fw_ppf_calls, [job_ptr])
        self.assertEqual(prc, h.fw_ppf_ret)
        self.assertEqual(h.i32(h.bus_call("ppf_unsubscribe", p1)), 0)
        self.assertNotEqual(bytes(h.m.mem_read(h.ppf_va, 12)), ORIG_PPF)
        self.assertEqual(h.i32(h.bus_call("ppf_unsubscribe", p2)), 0)
        self.assertEqual(bytes(h.m.mem_read(h.ppf_va, 12)), ORIG_PPF)

    def test_touch_bus_priority_and_consumption(self) -> None:
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()

        seen: list[tuple] = []
        consume_mid = [False]

        def mk(tag: str, flag: list[bool] | None = None):
            def _fn(kind, px, py, rx, ry, user):
                seen.append((tag, kind, px, py, rx, ry, user))
                return 1 if (flag and flag[0]) else 0
            return h.register_cb(_fn)

        t_lo = h.i32(h.bus_call("touch_subscribe", 0x41000000, 5, mk("lo"), 3))
        t_hi = h.i32(h.bus_call("touch_subscribe", 0x42000000, -10 & 0xFF, mk("hi"), 1))
        t_mid = h.i32(h.bus_call("touch_subscribe", 0x43000000, 0, mk("mid", consume_mid), 2))
        self.assertTrue(min(t_lo, t_hi, t_mid) > 0)

        # Unconsumed: all 3 called in priority order
        rc = h.bus_call("touch_dispatch", 1, 100, 200, 105, 205)
        self.assertEqual(rc, 0)
        self.assertEqual(
            seen,
            [
                ("hi", 1, 100, 200, 105, 205, 1),
                ("mid", 1, 100, 200, 105, 205, 2),
                ("lo", 1, 100, 200, 105, 205, 3),
            ],
        )

        # Consumed by mid: lo skipped, returns 1
        seen.clear()
        consume_mid[0] = True
        rc = h.bus_call("touch_dispatch", 2, 10, 440, 12, 442)
        self.assertEqual(rc, 1)
        self.assertEqual(seen, [("hi", 2, 10, 440, 12, 442, 1), ("mid", 2, 10, 440, 12, 442, 2)])

        # Unsubscribe mid: lo now runs
        self.assertEqual(h.i32(h.bus_call("touch_unsubscribe", t_mid)), 0)
        seen.clear()
        rc = h.bus_call("touch_dispatch", 2, 10, 440, 12, 442)
        self.assertEqual(rc, 0)
        self.assertEqual([x[0] for x in seen], ["hi", "lo"])

    def test_oril_info_query_live_view_widgets_and_uxc_override(self) -> None:
        h = BusHarness(self._builds["ilce_6400"], "ilce_6400")
        h.open_menu()

        # 1. get_oril_info
        out_buf = h.DATA + 0x6000
        self.assertEqual(h.i32(h.bus_call("get_oril_info", out_buf)), 0)
        valid, b8, bc, aux48 = struct.unpack("<B3x3I", h.m.mem_read(out_buf, 16))
        self.assertEqual((valid, b8, bc, aux48), (1, 0x644F1000, 0x000D0798, 0xFA005A12))

        # 2. query_live_view: topmost-category-wins (last_live > last_block)
        # USB below Live View (PC Remote): MUST return 1!
        h.set_view_stack([(0x36008000, 203), (0x36008010, 101)])  # [USBAUTO, STLREC]
        self.assertEqual(h.i32(h.bus_call("query_live_view")), 1)
        # MENU above Live View: MUST return 0!
        h.set_view_stack([(0x36008000, 101), (0x36008010, 201)])  # [STLREC, GLOBAL_MENU]
        self.assertEqual(h.i32(h.bus_call("query_live_view")), 0)
        # USB above Live View: MUST return 0!
        h.set_view_stack([(0x36008000, 101), (0x36008010, 204)])  # [STLREC, USBMTP]
        self.assertEqual(h.i32(h.bus_call("query_live_view")), 0)
        # Neutral view above Live View: MUST return 1!
        h.set_view_stack([(0x36008000, 203), (0x36008010, 101), (0x36008020, 9999)])
        self.assertEqual(h.i32(h.bus_call("query_live_view")), 1)

        # 3. get_widget / set_label_text / set_widget_mode
        err_buf = h.DATA + 0x6100
        w = h.bus_call("get_widget", 0xAADCA2C7, 0xDFDC8DDD, 0xA056F604, err_buf)
        self.assertEqual(w, h.widget_ret)
        self.assertEqual(h.u32(err_buf), 0)
        self.assertEqual(h.widget_lookups[-1], (0xAADCA2C7, 0xDFDC8DDD, 0xA056F604))
        # NULL err_out handled safely without crashing
        w2 = h.bus_call("get_widget", 1, 2, 3, 0)
        self.assertEqual(w2, h.widget_ret)

        txt_buf = h.DATA + 0x6200
        h.m.mem_write(txt_buf, b"Classic Chrome\0")
        h.texts.clear()
        self.assertEqual(h.i32(h.bus_call("set_label_text", w, txt_buf)), 0)
        self.assertEqual(h.texts, [(w, "Classic Chrome")])
        self.assertEqual(h.i32(h.bus_call("set_label_text", 0, txt_buf)), -1)

        h.mode_calls.clear()
        self.assertEqual(h.i32(h.bus_call("set_widget_mode", w, 3)), 0)
        self.assertEqual(h.mode_calls, [(w, 3)])
        self.assertEqual(h.i32(h.bus_call("set_widget_mode", 0, 3)), -1)

        # 4. uxc_register_override / uxc_unregister_override
        name_buf = h.DATA + 0x6300
        h.m.mem_write(name_buf, b"viewStlrec.uxc\0")
        uxc_cb = h.register_cb(lambda *_: 0)
        uh = h.i32(h.bus_call("uxc_register_override", 0x41000000, name_buf, uxc_cb, 0))
        self.assertGreater(uh, 0)
        self.assertEqual(h.i32(h.bus_call("uxc_unregister_override", uh)), 0)
        self.assertEqual(h.i32(h.bus_call("uxc_unregister_override", uh)), -1)

    def test_owner_auto_cleanup_on_mod_off_and_reload(self) -> None:
        # Two tiny SMOD v2 BUS1 mods (v1 and v2 with different NOP padding so FNV differs for reload)
        mod_v1 = _pack_smod_v2_bus_mod("BusLeak", b"\x70\x47\x00\xbf\x70\x47\x00\xbf", flags=SMOD_V2_FLAG_BUS)
        mod_v2 = _pack_smod_v2_bus_mod("BusLeak", b"\x70\x47\x00\xbf\x70\x47\x00\xbf\x00\xbf\x00\xbf", flags=SMOD_V2_FLAG_BUS)
        h = BusHarness(
            self._builds["ilce_6400"],
            "ilce_6400",
            files={"/tmp_bt/mods/BusLeak.mod": mod_v1},
        )
        h.open_menu()
        h.press_item(0)  # Turn BusLeak ON
        mod_on_lines = [l for l in h.log if l.startswith("mod_on ")]
        self.assertEqual(len(mod_on_lines), 1)
        owner1 = int(mod_on_lines[0].split()[1], 16)

        # Subscribe to all 5 buses under owner1, then deliberately do NOT unsubscribe before mod_off!
        cb = h.register_cb(lambda *_: EVT_PASS)
        name_buf = h.DATA + 0x6400
        h.m.mem_write(name_buf, b"viewStlrec.uxc\0")
        self.assertGreater(h.i32(h.bus_call("ev_subscribe", owner1, 0, cb, 0)), 0)
        self.assertGreater(h.i32(h.bus_call("render_subscribe", owner1, RENDER_BEFORE, 0, cb, 0)), 0)
        self.assertGreater(h.i32(h.bus_call("ppf_subscribe", owner1, 0, cb, 0)), 0)
        self.assertGreater(h.i32(h.bus_call("touch_subscribe", owner1, 0, cb, 0)), 0)
        self.assertGreater(h.i32(h.bus_call("uxc_register_override", owner1, name_buf, cb, 0)), 0)

        self.assertNotEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)
        self.assertNotEqual(bytes(h.m.mem_read(h.render_va, 12)), ORIG_RENDER)
        self.assertNotEqual(bytes(h.m.mem_read(h.ppf_va, 12)), ORIG_PPF)

        # 1. Turn BusLeak OFF -> core automatically cleans up all 5 subscriptions & reverts all 3 detours!
        h.press_item(0)
        self.assertIn("bus_cleanup 00000005", h.log)
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)
        self.assertEqual(bytes(h.m.mem_read(h.render_va, 12)), ORIG_RENDER)
        self.assertEqual(bytes(h.m.mem_read(h.ppf_va, 12)), ORIG_PPF)

        # 2. Turn ON again, subscribe under owner1, then trigger reload_mod -> old owner auto-cleaned!
        h.log.clear()
        h.press_item(0)
        owner2 = int([l for l in h.log if l.startswith("mod_on ")][0].split()[1], 16)
        self.assertGreater(h.i32(h.bus_call("ev_subscribe", owner2, 0, cb, 0)), 0)
        self.assertNotEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)
        h.files["/tmp_bt/mods/BusLeak.mod"] = mod_v2
        h.files["/tmp_bt/mlv2/reload"] = b"BusLeak.mod\n"
        h.open_menu()
        self.assertIn("bus_cleanup 00000001", h.log)
        self.assertTrue(any(l.startswith("reload_ok ") for l in h.log))
        self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV)

    def test_ctx_v6_to_v7_live_upgrade(self) -> None:
        # First boot core normally to get a valid CTX, then downgrade its header version 7 -> 6
        # and clear ShimState.bus_api_magic/bus_api + core_fnv to simulate a live upgrade from build 6!
        mod_v1 = _pack_smod_v2_bus_mod("KeepAlive", b"\x70\x47\x00\xbf\x70\x47\x00\xbf", flags=0)
        h = BusHarness(
            self._builds["ilce_6400"],
            "ilce_6400",
            files={"/tmp_bt/mods/KeepAlive.mod": mod_v1},
        )
        h.open_menu()
        h.press_item(0)  # Enable KeepAlive under "old" core
        s = h.shim_state_addr()
        ctx_addr = h.u32(s + 0x10)
        # Simulate pre-BUS1 build-6 state: ctx->version = 6, bus_api_magic = 0, bus_api = 0, core_fnv = 0x11223344
        h.m.mem_write(ctx_addr + 4, struct.pack("<I", 6))
        h.m.mem_write(s + 0x04, struct.pack("<I", 0x11223344))
        h.m.mem_write(s + 0x34, struct.pack("<2I", 0, 0))
        h.log.clear()

        # Re-open menu -> shim reloads core.bin and performs live CTX 6 -> 7 migration!
        h.open_menu()
        self.assertIn("ctx_v6_migrated 00000001", h.log)
        self.assertIn("bus_init 0000003f", h.log)
        self.assertEqual(h.u32(ctx_addr + 4), 7)
        self.assertEqual(h.u32(s + 0x34), BUS_API_MAGIC)
        self.assertNotEqual(h.u32(s + 0x38), 0)
        # Migrated mod stayed ON and can cleanly toggle OFF!
        h.log.clear()
        h.press_item(0)
        self.assertTrue(any(l.startswith("mod_off ") for l in h.log))

    def test_multi_target_a7c203_ilce7m3_and_fail_closed_a6100(self) -> None:
        # Verified multi-hook bodies: a7c_203 and ilce_7m3
        for target in ("a7c_203", "ilce_7m3"):
            h = BusHarness(self._builds[target], target)
            h.open_menu()
            self.assertEqual(h.u32(h.bus_api_addr() + BUS_OFF["caps"]), CAP_ALL, target)
            cb = h.register_cb(lambda *_: EVT_PASS)
            eh = h.i32(h.bus_call("ev_subscribe", 0x41000000, 0, cb, 0))
            rh = h.i32(h.bus_call("render_subscribe", 0x41000000, RENDER_BEFORE, 0, cb, 0))
            ph = h.i32(h.bus_call("ppf_subscribe", 0x41000000, 0, cb, 0))
            self.assertTrue(min(eh, rh, ph) > 0, target)
            self.assertEqual(h.bus_call("cleanup_owner", 0x41000000), 3, target)
            self.assertEqual(bytes(h.m.mem_read(h.ev_va, 12)), ORIG_EV, target)
            self.assertEqual(bytes(h.m.mem_read(h.render_va, 12)), ORIG_RENDER, target)
            self.assertEqual(bytes(h.m.mem_read(h.ppf_va, 12)), ORIG_PPF, target)

        # Unverified RENDER/PPF/VIEW body: a6100 MUST fail closed!
        h61 = BusHarness(self._builds["a6100"], "a6100")
        h61.open_menu()
        self.assertEqual(h61.u32(h61.bus_api_addr() + BUS_OFF["caps"]), CAP_EV | CAP_TOUCH | CAP_UXC)
        cb = h61.register_cb(lambda *_: EVT_PASS)
        self.assertGreater(h61.i32(h61.bus_call("ev_subscribe", 0x41000000, 0, cb, 0)), 0)
        self.assertEqual(h61.i32(h61.bus_call("render_subscribe", 0x41000000, RENDER_BEFORE, 0, cb, 0)), -1)
        self.assertEqual(h61.i32(h61.bus_call("ppf_subscribe", 0x41000000, 0, cb, 0)), -1)
        self.assertEqual(h61.i32(h61.bus_call("query_live_view")), -1)
        self.assertEqual(h61.bus_call("cleanup_owner", 0x41000000), 1)
        self.assertEqual(bytes(h61.m.mem_read(h61.ev_va, 12)), ORIG_EV)


    def test_stale_mod_toggle_off_then_on_reparses_instead_of_err(self) -> None:
        """Re-enabling a disabled stale (ON*) mod in the same MENU session re-parses the new file."""
        mod_v1 = _pack_smod_v2_bus_mod("TouchMod", b"\x70\x47\x00\xbf\x70\x47\x00\xbf", flags=0)
        mod_v2 = _pack_smod_v2_bus_mod("TouchMod", b"\x70\x47\x00\xbf\x00\xbf\x70\x47", flags=0)
        fnv_v2 = f"{fnv1a_32(b'\x70\x47\x00\xbf\x00\xbf\x70\x47'):08x}"
        h = BusHarness(
            self._builds["a7c_203"],
            "a7c_203",
            files={"/tmp_bt/mods/TouchMod.mod": mod_v1},
        )
        h.open_menu()
        h.press_item(0)  # Enable v1
        # Overwrite file on disk without reload request -> next MENU marks it stale (ON*).
        h.files["/tmp_bt/mods/TouchMod.mod"] = mod_v2
        h.open_menu()
        h.log.clear()
        h.press_item(0)  # Toggle OFF while stale
        self.assertTrue(any(l.startswith("mod_off ") for l in h.log))
        h.log.clear()
        h.press_item(0)  # Toggle back ON in same MENU session -> must re-parse & load v2, not ERR!
        self.assertTrue(any(l.startswith("mod_on ") for l in h.log), h.log)
        self.assertIn(f"mod_fnv {fnv_v2}", h.log)
        self.assertFalse(any(l.startswith("tgl_err ") for l in h.log), h.log)

    def test_multiline_reload_request_reloads_all_queued_mods(self) -> None:
        """Multi-line /tmp_bt/mlv2/reload reloads every queued mod in one MENU open."""
        a_v1 = _pack_smod_v2_bus_mod("ModA", b"\x70\x47\x00\xbf\x70\x47\x00\xbf", flags=0)
        a_v2 = _pack_smod_v2_bus_mod("ModA", b"\x70\x47\x00\xbf\x00\xbf\x70\x47", flags=0)
        b_v1 = _pack_smod_v2_bus_mod("ModB", b"\x70\x47\x00\xbf\x70\x47\x00\xbf", flags=0)
        b_v2 = _pack_smod_v2_bus_mod("ModB", b"\x00\xbf\x70\x47\x70\x47\x00\xbf", flags=0)
        fnv_a2 = f"{fnv1a_32(b'\x70\x47\x00\xbf\x00\xbf\x70\x47'):08x}"
        fnv_b2 = f"{fnv1a_32(b'\x00\xbf\x70\x47\x70\x47\x00\xbf'):08x}"
        h = BusHarness(
            self._builds["a7c_203"],
            "a7c_203",
            files={"/tmp_bt/mods/ModA.mod": a_v1, "/tmp_bt/mods/ModB.mod": b_v1},
        )
        h.open_menu()
        h.press_item(0)
        h.press_item(1)
        h.files["/tmp_bt/mods/ModA.mod"] = a_v2
        h.files["/tmp_bt/mods/ModB.mod"] = b_v2
        h.files["/tmp_bt/mlv2/reload"] = b"ModA.mod\nModB.mod\n"
        h.log.clear()
        h.open_menu()
        reload_oks = [l for l in h.log if l.startswith("reload_ok ")]
        self.assertEqual(len(reload_oks), 2, h.log)
        self.assertIn(f"mod_fnv {fnv_a2}", h.log)
        self.assertIn(f"mod_fnv {fnv_b2}", h.log)


class TestMlBusStaticAndSdBootContracts(unittest.TestCase):
    """Static ABI & sd_boot*.sh UXC bind-mount guard tests (always run, no compiler needed)."""

    def test_mlv2_header_bus1_abi_constants(self) -> None:
        hdr = (MLV2_DIR / "mlv2.h").read_text(encoding="utf-8")
        for needle in (
            "SMOD_V2_FLAG_BUS          256u",
            "MLV2_BUS_API_MAGIC    0x31535542u",
            "MLV2_BUS_API_VER      2u",
            "ui_drain_register",
            "ui_drain_unregister",
            "MLV2_BUS_MAX_SUBS     16u",
            "MLV2_KEY_POWER_OFF     0x15010012u",
            "uint32_t bus_api_magic;",
            "void    *bus_api;",
            '_Static_assert(sizeof(ShimState) <= 4096u',
            '_Static_assert(sizeof(MlBusApi) <= 4096u',
        ):
            self.assertIn(needle, hdr)

    def test_sd_boot_uxc_bind_mount_guard(self) -> None:
        scripts = sorted(MLV2_DIR.glob("sd_boot*.sh"))
        self.assertEqual(len(scripts), 5)
        for path in scripts:
            text = path.read_text(encoding="ascii")
            self.assertIn("bind_uxc_overrides()", text, path.name)
            self.assertIn(r"printf 'uxc\007'", text, path.name)
            self.assertIn(r"printf 'uxd\007'", text, path.name)
            self.assertIn('[ -f "/usr/share/app/$uxc_base" ] || continue', text, path.name)
            self.assertIn('[ "$uxc_n" -le 16 ] || break', text, path.name)
            self.assertIn('mount -o bind "$uxc_f" "/usr/share/app/$uxc_base"', text, path.name)
            self.assertNotIn("\r\n", path.read_bytes().decode("ascii"), path.name)


if __name__ == "__main__":
    unittest.main()
