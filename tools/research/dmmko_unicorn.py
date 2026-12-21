#!/usr/bin/env python3
"""Reusable ARMv7 ET_REL Unicorn harness & replay ledger tool for ILCE-6400 dmm.ko.

Extends the relocation model of ``tools.research.dmm_config_trace`` (without modifying it)
to relocate all SHF_ALLOC sections (.text, .init.text, .exit.text, .rodata, .rodata.str1.1,
.data, .bss, __ksymtab, __param, .gnu.linkonce.this_module) and provide an opt-in,
fail-closed deterministic runtime shim covering all 56 UND kernel/OSAL imports.

Stdlib-only at module import time so CI runners without ``unicorn``/``pyelftools``
can import ``read_ledger`` and ``verify_shards_agree`` cleanly.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_KO = (
    ROOT
    / "firmware"
    / "extracted_a6400"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha15_unpacked"
    / "kmod"
    / "dmm.ko"
)
DEFAULT_CONFIG = (
    ROOT
    / "firmware"
    / "extracted_a6400"
    / "firmware.tar_unpacked"
    / "0800_appli"
    / "setting"
    / "DmmConfig.bin"
)
DEFAULT_MAP_DIR = ROOT / "docs" / "dmmko-map"
INDEX_NAME = "dmmko-replay-index.json"
PART_NAME = "dmmko-replay-01.jsonl"
PINNED_KO_SHA256 = "c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f"

# Fixed virtual layout (disjoint, 16 MiB-aligned slots)
CODE_BASE = 0x01000000
INIT_BASE = 0x01100000
EXIT_BASE = 0x01200000
RODATA_BASE = 0x02000000
BSS_BASE = 0x03000000      # .bss is ~0x2f00b8 bytes (3 MiB)
CONFIG_BASE = 0x04000000   # DmmConfig.bin mapped read-only
HEAP_BASE = 0x05000000     # kmalloc / vmalloc / kmem_cache_alloc / osal msg arena (16 MiB)
HEAP_SIZE = 0x01000000
STUB_DATA_BASE = 0x06000000  # synthetic kernel data symbols (param_ops_*, malloc_sizes, etc.)
STUB_DATA_SIZE = 0x00010000
IMPORT_STUB_BASE = 0x07000000  # 16-byte executable stub slots for UND imports (when called via pointer)
IMPORT_STUB_SIZE = 0x00010000
STACK_BASE = 0x08000000
STACK_SIZE = 0x00040000
SCRATCH_BASE = 0x08100000
SCRATCH_SIZE = 0x00040000
NONCACHE_BASE = 0x20000000  # arch_phys_to_noncache(pa) -> NONCACHE_BASE + (pa & 0x1FFFFFFF)
CACHE_BASE = 0x40000000     # arch_phys_to_cache(pa) -> CACHE_BASE + (pa & 0x1FFFFFFF)
RETURN_ADDR = 0x09000000

_FMT_RE = re.compile(r"%(?:[-+ #0]*)(?:\*|\d+)?(?:\.(?:\*|\d+))?(?:hh|h|ll|l|z)?([%diuxXcspefg])")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


def _format_c(fmt: str, arg_reader) -> str:
    """Bounded C printf formatter supporting standard ARM EABI varargs."""
    out: list[str] = []
    pos = 0
    for m in _FMT_RE.finditer(fmt):
        out.append(fmt[pos:m.start()])
        spec = m.group(0)
        conv = m.group(1)
        if conv == "%":
            out.append("%")
        else:
            # Handle width/precision '*' if present
            if "*" in spec:
                for _ in range(spec.count("*")):
                    arg_reader("int")
            if "ll" in spec:
                val = arg_reader("u64")
                if conv in ("d", "i") and val >= (1 << 63):
                    val -= 1 << 64
                if conv in ("d", "i"):
                    out.append(str(val))
                elif conv == "u":
                    out.append(str(val & 0xFFFFFFFFFFFFFFFF))
                elif conv == "x":
                    out.append(f"{val & 0xFFFFFFFFFFFFFFFF:x}")
                elif conv == "X":
                    out.append(f"{val & 0xFFFFFFFFFFFFFFFF:X}")
                else:
                    out.append(hex(val))
            elif conv == "s":
                out.append(arg_reader("str"))
            elif conv == "c":
                out.append(chr(arg_reader("int") & 0xFF))
            elif conv in ("d", "i"):
                v = arg_reader("int") & 0xFFFFFFFF
                if v >= 0x80000000:
                    v -= 0x100000000
                out.append(str(v))
            elif conv == "u":
                out.append(str(arg_reader("int") & 0xFFFFFFFF))
            elif conv == "x":
                out.append(f"{arg_reader('int') & 0xFFFFFFFF:x}")
            elif conv == "X":
                out.append(f"{arg_reader('int') & 0xFFFFFFFF:X}")
            elif conv == "p":
                out.append(f"{arg_reader('int') & 0xFFFFFFFF:08x}")
            else:
                out.append(hex(arg_reader("int") & 0xFFFFFFFF))
        pos = m.end()
    out.append(fmt[pos:])
    return "".join(out)


class DmmKoHarness:
    """Full-section ELF32 ARM ET_REL Unicorn runner for ILCE-6400 dmm.ko."""

    def __init__(
        self,
        ko_bytes: bytes | None = None,
        config_bytes: bytes | None = None,
        extra_config_bytes: bytes | None = None,
        backup_map: dict[int, bytes] | None = None,
        strict_imports: bool = False,
        custom_import_handlers: dict[str, Any] | None = None,
        map_noncache: bool = False,
    ) -> None:
        import unicorn
        from unicorn import arm_const as arm
        from elftools.elf.elffile import ELFFile

        self.uc = unicorn
        self.arm = arm
        self.ko_bytes = ko_bytes if ko_bytes is not None else DEFAULT_KO.read_bytes()
        self.ko_sha256 = _sha256_bytes(self.ko_bytes)
        self.config_bytes = config_bytes if config_bytes is not None else (
            DEFAULT_CONFIG.read_bytes() if DEFAULT_CONFIG.exists() else b""
        )
        self.extra_config_bytes = extra_config_bytes
        self.backup_map: dict[int, bytes] = dict(backup_map or {})
        self.strict_imports = strict_imports
        self.custom_import_handlers = dict(custom_import_handlers or {})

        self.elf = ELFFile(io.BytesIO(self.ko_bytes))
        if (self.elf.elfclass, self.elf.little_endian, self.elf["e_machine"], self.elf["e_type"]) != (
            32, True, "EM_ARM", "ET_REL"
        ):
            raise ValueError("Expected ELF32 little-endian EM_ARM ET_REL module")

        self.mu = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
        self.mu.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A9)

        # Placements for all SHF_ALLOC sections
        fixed = {
            ".text": CODE_BASE,
            ".init.text": INIT_BASE,
            ".exit.text": EXIT_BASE,
            ".bss": BSS_BASE,
        }
        self.placements: dict[str, int] = {}
        self.section_sizes: dict[str, int] = {}
        other_va = RODATA_BASE
        for sec in self.elf.iter_sections():
            if not (sec["sh_flags"] & 2) or sec["sh_size"] == 0:
                continue
            va = fixed.get(sec.name)
            if va is None:
                va = other_va
                other_va += _align_up(sec["sh_size"], 0x10000)
            self.placements[sec.name] = va
            self.section_sizes[sec.name] = int(sec["sh_size"])
            perms = unicorn.UC_PROT_READ
            if sec["sh_flags"] & 4:
                perms |= unicorn.UC_PROT_EXEC
            if sec["sh_flags"] & 1:
                perms |= unicorn.UC_PROT_WRITE
            map_sz = _align_up(sec["sh_size"], 0x1000)
            self.mu.mem_map(va, map_sz, perms)
            if sec["sh_type"] != "SHT_NOBITS":
                self.mu.mem_write(va, sec.data())

        # Symbol index
        self.symtab = self.elf.get_section_by_name(".symtab")
        self.symbols: dict[str, dict[str, Any]] = {}
        self.func_ranges: list[tuple[int, int, str]] = []
        self.func_vas: dict[str, int] = {}
        self.object_ranges: dict[str, tuple[int, int, str, int]] = {}
        for sym in self.symtab.iter_symbols():
            if not sym.name:
                continue
            shndx = sym["st_shndx"]
            if isinstance(shndx, int):
                sec = self.elf.get_section(shndx)
                if sec.name in self.placements:
                    va = self.placements[sec.name] + int(sym["st_value"])
                    info = {
                        "name": sym.name,
                        "section": sec.name,
                        "offset": int(sym["st_value"]),
                        "size": int(sym["st_size"]),
                        "va": va,
                        "type": sym["st_info"]["type"],
                        "bind": sym["st_info"]["bind"],
                    }
                    self.symbols[sym.name] = info
                    if sym["st_info"]["type"] == "STT_FUNC" and sym["st_size"] > 0:
                        self.func_ranges.append((va, va + int(sym["st_size"]), sym.name))
                        self.func_vas[sym.name] = va
                    elif sym["st_info"]["type"] == "STT_OBJECT":
                        self.object_ranges[sym.name] = (va, int(sym["st_size"]), sec.name, int(sym["st_value"]))
        self.func_ranges.sort()
        self.func_entry_map = {va: name for va, _end, name in self.func_ranges}

        # String section range helpers
        self.str_sections: list[tuple[str, int, int]] = []
        for sname in (".rodata.str1.1", ".rodata"):
            if sname in self.placements:
                self.str_sections.append((sname, self.placements[sname], self.placements[sname] + self.section_sizes[sname]))

        # Map synthetic arenas
        self.mu.mem_map(CONFIG_BASE, max(0x1000, _align_up(len(self.config_bytes), 0x1000)), unicorn.UC_PROT_READ)
        if self.config_bytes:
            self.mu.mem_write(CONFIG_BASE, self.config_bytes)
        self.mu.mem_map(HEAP_BASE, HEAP_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
        self.mu.mem_map(STUB_DATA_BASE, STUB_DATA_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
        self.mu.mem_map(IMPORT_STUB_BASE, IMPORT_STUB_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
        self.mu.mem_map(STACK_BASE, STACK_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
        self.mu.mem_map(SCRATCH_BASE, SCRATCH_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
        self.mu.mem_map(RETURN_ADDR, 0x1000, unicorn.UC_PROT_READ | unicorn.UC_PROT_EXEC)
        if map_noncache:
            # Map a small bounded window for noncache/cache writes if caller requests it
            self.mu.mem_map(NONCACHE_BASE, 0x00100000, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
            self.mu.mem_map(CACHE_BASE, 0x00100000, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)

        # Kernel thread_info addr_limit = 0xffffffff so get_fs()/set_fs() passes
        self.mu.mem_write(STACK_BASE + 0x2008, struct.pack("<I", 0xFFFFFFFF))
        # Seed default stub data slots for UND data symbols
        self.stub_data_addrs: dict[str, int] = {}
        self.stub_code_addrs: dict[str, int] = {}
        self._next_stub_data = STUB_DATA_BASE
        self._next_stub_code = IMPORT_STUB_BASE
        # malloc_sizes[]: array of (size, cachep) pairs; allocate 16 entries with non-null cachep
        ms_va = self._alloc_stub_data("malloc_sizes", 256)
        for i in range(32):
            struct.pack_into("<I", b := bytearray(4), 0, STUB_DATA_BASE + 0x1000 + i * 0x40)
            self.mu.mem_write(ms_va + i * 8 + 4, bytes(b))
        self._alloc_stub_data("param_ops_charp", 64)
        self._alloc_stub_data("param_ops_string", 64)
        self._alloc_stub_data("udif_km_debug", 64)

        # Patch all relocations
        self.imports_by_callsite: dict[int, str] = {}
        self.imports_by_stub_va: dict[int, str] = {}
        self.unresolved_relocs: list[dict[str, Any]] = []
        self._apply_relocations()

        # Runtime state
        self._heap_ptr = HEAP_BASE
        self._allocs: dict[int, int] = {}
        self._next_fd = 3
        self._fds: dict[int, dict[str, Any]] = {}
        self._files: dict[str, bytes] = {}
        if self.config_bytes:
            self._files["/setting/DmmConfig.bin"] = self.config_bytes
        if self.extra_config_bytes is not None:
            self._files["/setting/DmmConfigExtra.bin"] = self.extra_config_bytes
        self.vfs_writes: list[dict[str, Any]] = []

        self.os_msgs: dict[int, list[int]] = defaultdict(list)
        self.os_sems: Counter[int] = Counter()
        self.os_cbs: dict[int, int] = {}
        self.os_sync_cbs: dict[int, int] = {}
        self.os_sync_direct_calls: list[dict[str, Any]] = []
        self.os_sync_msg_calls: list[dict[str, Any]] = []
        self.os_snd_msg_calls: list[dict[str, Any]] = []
        self.os_rcv_msg_queue: list[int] = []
        self.os_threads: list[dict[str, Any]] = []
        self.proc_entries: dict[str, dict[str, Any]] = {}
        self.registered_driver: int | None = None
        self.printk_log: list[str] = []

        # Telemetry
        self.observed_imports: Counter[str] = Counter()
        self.observed_strings: set[tuple[str, int]] = set()
        self.executed_functions: set[str] = set()
        self.func_calls: list[dict[str, Any]] = []
        self.obj_reads: Counter[str] = Counter()
        self.obj_writes: Counter[str] = Counter()
        self.active: dict[str, Any] | None = None

        self.mu.hook_add(unicorn.UC_HOOK_CODE, self._hook_code)
        self.mu.hook_add(unicorn.UC_HOOK_MEM_INVALID, self._hook_invalid)

        # Optionally allow callers to point DmmConfig buffer directly like dmm_config_trace
        self.default_sp = STACK_BASE + STACK_SIZE - 0x1000

    def _alloc_stub_data(self, name: str, size: int) -> int:
        if name not in self.stub_data_addrs:
            va = self._next_stub_data
            self._next_stub_data += _align_up(size, 64)
            self.stub_data_addrs[name] = va
        return self.stub_data_addrs[name]

    def _alloc_stub_code(self, name: str) -> int:
        if name not in self.stub_code_addrs:
            va = self._next_stub_code
            self._next_stub_code += 16
            # Write BX LR as fallback; _hook_code intercepts before execution
            self.mu.mem_write(va, struct.pack("<I", 0xE12FFF1E))
            self.stub_code_addrs[name] = va
            self.imports_by_stub_va[va] = name
        return self.stub_code_addrs[name]

    def _apply_relocations(self) -> None:
        for sec in self.elf.iter_sections():
            if sec["sh_type"] != "SHT_REL":
                continue
            target_sec = self.elf.get_section(sec["sh_info"])
            if target_sec.name not in self.placements:
                continue
            rel_symtab = self.elf.get_section(sec["sh_link"])
            tbase = self.placements[target_sec.name]
            for rel in sec.iter_relocations():
                off = int(rel["r_offset"])
                addr = tbase + off
                rtype = int(rel["r_info_type"])
                sym = rel_symtab.get_symbol(rel["r_info_sym"])
                shndx = sym["st_shndx"]
                if isinstance(shndx, int):
                    bsec = self.elf.get_section(shndx)
                    if bsec.name not in self.placements:
                        self.unresolved_relocs.append({"addr": addr, "sym": sym.name, "sec": bsec.name, "type": rtype})
                        continue
                    sbase = self.placements[bsec.name]
                    if rtype == 2:  # R_ARM_ABS32
                        addend = struct.unpack("<I", self.mu.mem_read(addr, 4))[0]
                        self.mu.mem_write(addr, struct.pack("<I", (sbase + int(sym["st_value"]) + addend) & 0xFFFFFFFF))
                    elif rtype == 28:  # R_ARM_CALL
                        word = struct.unpack("<I", self.mu.mem_read(addr, 4))[0]
                        addend = (word & 0xFFFFFF) << 2
                        if addend & 0x2000000:
                            addend -= 0x4000000
                        delta = (sbase + int(sym["st_value"]) + addend) - addr
                        if delta % 4 or not -(1 << 25) <= delta < (1 << 25):
                            raise ValueError(f"Unrepresentable R_ARM_CALL at {hex(addr)} -> {sym.name}")
                        self.mu.mem_write(addr, struct.pack("<I", (word & 0xFF000000) | ((delta >> 2) & 0xFFFFFF)))
                    else:
                        raise ValueError(f"Unsupported relocation type {rtype} at {hex(addr)}")
                else:
                    # UND import
                    if rtype == 28 and (target_sec["sh_flags"] & 4):
                        self.imports_by_callsite[addr] = sym.name
                    elif rtype == 2:
                        if sym.name in ("malloc_sizes", "param_ops_charp", "param_ops_string", "udif_km_debug"):
                            addend = struct.unpack("<I", self.mu.mem_read(addr, 4))[0]
                            self.mu.mem_write(addr, struct.pack("<I", self._alloc_stub_data(sym.name, 256) + addend))
                        else:
                            stub_va = self._alloc_stub_code(sym.name)
                            self.mu.mem_write(addr, struct.pack("<I", stub_va))
                    else:
                        self.unresolved_relocs.append({"addr": addr, "sym": sym.name, "sec": str(shndx), "type": rtype})

    def malloc(self, size: int, align: int = 16) -> int:
        if size <= 0:
            size = 16
        self._heap_ptr = _align_up(self._heap_ptr, align)
        va = self._heap_ptr
        sz = _align_up(size, align)
        if va + sz > HEAP_BASE + HEAP_SIZE:
            raise MemoryError(f"DmmKoHarness heap exhausted (requested {size})")
        self._heap_ptr += sz
        self.mu.mem_write(va, b"\x00" * sz)
        self._allocs[va] = size
        return va

    def read_cstr(self, va: int, max_len: int = 4096) -> str:
        if va == 0:
            return "(null)"
        self._record_string_va(va)
        try:
            raw = bytes(self.mu.mem_read(va, 256))
        except Exception:
            try:
                raw = bytes(self.mu.mem_read(va, 16))
            except Exception:
                return f"<unmapped:{va:#x}>"
        if b"\x00" in raw:
            return raw.split(b"\x00", 1)[0].decode("latin-1", "replace")
        buf = bytearray(raw)
        cur = va + len(raw)
        while len(buf) < max_len:
            try:
                chunk = bytes(self.mu.mem_read(cur, 256))
            except Exception:
                break
            if b"\x00" in chunk:
                buf.extend(chunk.split(b"\x00", 1)[0])
                break
            buf.extend(chunk)
            cur += len(chunk)
        return bytes(buf).decode("latin-1", "replace")

    def _record_string_va(self, va: int) -> None:
        for sname, lo, hi in self.str_sections:
            if lo <= va < hi:
                self.observed_strings.add((sname, va - lo))
                return

    def read_u32(self, va: int) -> int:
        return struct.unpack("<I", self.mu.mem_read(va, 4))[0]

    def write_u32(self, va: int, val: int) -> None:
        self.mu.mem_write(va, struct.pack("<I", val & 0xFFFFFFFF))

    def write_bytes(self, va: int, data: bytes) -> None:
        self.mu.mem_write(va, data)

    def read_bytes(self, va: int, size: int) -> bytes:
        return bytes(self.mu.mem_read(va, size))

    def set_file(self, path: str, data: bytes | None) -> None:
        if data is None:
            self._files.pop(path, None)
        else:
            self._files[path] = bytes(data)

    def _hook_invalid(self, mu, access, address, size, value, data) -> bool:
        if self.active is not None:
            self.active.update(
                status="memory_boundary",
                boundary={"access": access, "address": hex(address), "size": size, "pc": hex(mu.reg_read(self.arm.UC_ARM_REG_PC))},
            )
        mu.emu_stop()
        return False

    def _make_vararg_reader(self, mu, reg_start: int):
        """Read ARM EABI varargs starting at register r<reg_start>, then stack."""
        idx = [reg_start]

        def next_word() -> int:
            i = idx[0]
            idx[0] += 1
            if i < 4:
                return int(mu.reg_read(getattr(self.arm, f"UC_ARM_REG_R{i}")))
            sp = int(mu.reg_read(self.arm.UC_ARM_REG_SP))
            return struct.unpack("<I", mu.mem_read(sp + (i - 4) * 4, 4))[0]

        def read_arg(kind: str) -> Any:
            if kind == "u64":
                if idx[0] % 2 == 1:
                    idx[0] += 1
                lo = next_word()
                hi = next_word()
                return lo | (hi << 32)
            w = next_word()
            if kind == "str":
                return self.read_cstr(w)
            return w

        return read_arg

    def _service_import(self, mu, name: str, ret_va: int) -> bool:
        """Service one UND import call. Returns True if handled, False to stop."""
        arm = self.arm
        r0 = int(mu.reg_read(arm.UC_ARM_REG_R0))
        r1 = int(mu.reg_read(arm.UC_ARM_REG_R1))
        r2 = int(mu.reg_read(arm.UC_ARM_REG_R2))
        r3 = int(mu.reg_read(arm.UC_ARM_REG_R3))
        self.observed_imports[name] += 1
        if self.active is not None:
            self.active["imports"][name] += 1

        if name in self.custom_import_handlers:
            handled = self.custom_import_handlers[name](self, r0, r1, r2, r3)
            if handled is not False:
                mu.reg_write(arm.UC_ARM_REG_LR, ret_va)
                mu.reg_write(arm.UC_ARM_REG_PC, ret_va)
                return True

        # --- Memory & EABI helpers ---
        if name == "__memzero":
            if r1 > 4 * 1024 * 1024:
                raise ValueError(f"__memzero size too large: {r1}")
            if r1:
                mu.mem_write(r0, b"\x00" * r1)
        elif name == "memset":
            if r2 > 4 * 1024 * 1024:
                raise ValueError(f"memset size too large: {r2}")
            if r2:
                mu.mem_write(r0, bytes([r1 & 0xFF]) * r2)
            mu.reg_write(arm.UC_ARM_REG_R0, r0)
        elif name == "memcpy":
            if r2 > 4 * 1024 * 1024:
                raise ValueError(f"memcpy size too large: {r2}")
            if r2:
                self._record_string_va(r1)
                mu.mem_write(r0, bytes(mu.mem_read(r1, r2)))
            mu.reg_write(arm.UC_ARM_REG_R0, r0)
        elif name == "__copy_from_user":
            if r2 > 4 * 1024 * 1024:
                mu.reg_write(arm.UC_ARM_REG_R0, r2)
            else:
                if r2:
                    mu.mem_write(r0, bytes(mu.mem_read(r1, r2)))
                mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "strlen":
            s = self.read_cstr(r0, 65536)
            mu.reg_write(arm.UC_ARM_REG_R0, len(s))
        elif name == "__aeabi_uidiv":
            if r1 == 0:
                self._stop("division_by_zero", symbol=name)
                return False
            mu.reg_write(arm.UC_ARM_REG_R0, r0 // r1)
        elif name == "__aeabi_uidivmod":
            if r1 == 0:
                self._stop("division_by_zero", symbol=name)
                return False
            mu.reg_write(arm.UC_ARM_REG_R0, r0 // r1)
            mu.reg_write(arm.UC_ARM_REG_R1, r0 % r1)
        elif name == "__aeabi_idivmod":
            sr0 = r0 - 0x100000000 if r0 >= 0x80000000 else r0
            sr1 = r1 - 0x100000000 if r1 >= 0x80000000 else r1
            if sr1 == 0:
                self._stop("division_by_zero", symbol=name)
                return False
            q = int(sr0 / sr1)
            rem = sr0 - q * sr1
            mu.reg_write(arm.UC_ARM_REG_R0, q & 0xFFFFFFFF)
            mu.reg_write(arm.UC_ARM_REG_R1, rem & 0xFFFFFFFF)
        elif name == "__aeabi_uldivmod":
            num = r0 | (r1 << 32)
            den = r2 | (r3 << 32)
            if den == 0:
                self._stop("division_by_zero", symbol=name)
                return False
            q, rem = divmod(num, den)
            mu.reg_write(arm.UC_ARM_REG_R0, q & 0xFFFFFFFF)
            mu.reg_write(arm.UC_ARM_REG_R1, (q >> 32) & 0xFFFFFFFF)
            mu.reg_write(arm.UC_ARM_REG_R2, rem & 0xFFFFFFFF)
            mu.reg_write(arm.UC_ARM_REG_R3, (rem >> 32) & 0xFFFFFFFF)
        elif name in ("__kmalloc", "vmalloc"):
            mu.reg_write(arm.UC_ARM_REG_R0, self.malloc(r0))
        elif name == "__udif_kmalloc":
            # __udif_kmalloc(name, size, flags) -> size is in r1
            mu.reg_write(arm.UC_ARM_REG_R0, self.malloc(r1))
        elif name == "kmem_cache_alloc":
            mu.reg_write(arm.UC_ARM_REG_R0, self.malloc(128))
        elif name in ("kfree", "vfree", "__udif_kfree", "kmalloc_add_trace"):
            if name != "kmalloc_add_trace":
                self._allocs.pop(r0, None)
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        # --- Address translation ---
        elif name == "arch_phys_to_noncache":
            mu.reg_write(arm.UC_ARM_REG_R0, (NONCACHE_BASE + (r0 & 0x0FFFFFFF)) & 0xFFFFFFFF)
        elif name == "arch_phys_to_cache":
            mu.reg_write(arm.UC_ARM_REG_R0, (CACHE_BASE + (r0 & 0x0FFFFFFF)) & 0xFFFFFFFF)
        # --- Formatting & logging ---
        elif name in ("snprintf", "scnprintf"):
            fmt = self.read_cstr(r2)
            rendered = _format_c(fmt, self._make_vararg_reader(mu, 3))
            raw_out = rendered.encode("latin-1", "replace")
            if r1 > 0:
                if name == "scnprintf":
                    n_copy = min(len(raw_out), r1 - 1)
                    mu.mem_write(r0, raw_out[:n_copy] + b"\x00")
                    mu.reg_write(arm.UC_ARM_REG_R0, n_copy)
                else:
                    n_copy = min(len(raw_out), r1 - 1)
                    mu.mem_write(r0, raw_out[:n_copy] + b"\x00")
                    mu.reg_write(arm.UC_ARM_REG_R0, len(raw_out))
            else:
                mu.reg_write(arm.UC_ARM_REG_R0, 0 if name == "scnprintf" else len(raw_out))
        elif name == "printk":
            fmt = self.read_cstr(r0)
            rendered = _format_c(fmt, self._make_vararg_reader(mu, 1))
            if len(self.printk_log) < 512:
                self.printk_log.append(rendered)
            mu.reg_write(arm.UC_ARM_REG_R0, len(rendered))
        # --- Virtual files & Backup ---
        elif name == "filp_open":
            path = self.read_cstr(r0)
            if path in self._files:
                fd_va = self.malloc(128)
                self._fds[fd_va] = {"path": path, "data": bytearray(self._files[path]), "pos": 0}
                mu.reg_write(arm.UC_ARM_REG_R0, fd_va)
            else:
                # ERR_PTR(-ENOENT)
                mu.reg_write(arm.UC_ARM_REG_R0, (-2) & 0xFFFFFFFF)
        elif name == "vfs_read":
            ent = self._fds.get(r0)
            if ent is None:
                mu.reg_write(arm.UC_ARM_REG_R0, (-9) & 0xFFFFFFFF)
            else:
                off = struct.unpack("<Q", mu.mem_read(r3, 8))[0] if r3 else ent["pos"]
                data = bytes(ent["data"][off:off + r2])
                if data:
                    mu.mem_write(r1, data)
                new_off = off + len(data)
                ent["pos"] = new_off
                if r3:
                    mu.mem_write(r3, struct.pack("<Q", new_off))
                mu.reg_write(arm.UC_ARM_REG_R0, len(data))
        elif name == "vfs_write":
            ent = self._fds.get(r0)
            if ent is None:
                mu.reg_write(arm.UC_ARM_REG_R0, (-9) & 0xFFFFFFFF)
            else:
                chunk = bytes(mu.mem_read(r1, min(r2, 65536)))
                self.vfs_writes.append({"path": ent["path"], "bytes": len(chunk), "data_hex": chunk[:64].hex()})
                mu.reg_write(arm.UC_ARM_REG_R0, len(chunk))
        elif name == "filp_close":
            self._fds.pop(r0, None)
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "Backup_read":
            # Backup_read(uint32 id, void *buf, uint32 size)
            payload = self.backup_map.get(r0)
            if payload is None:
                mu.reg_write(arm.UC_ARM_REG_R0, (-1) & 0xFFFFFFFF)
            else:
                n = min(len(payload), r2)
                if n:
                    mu.mem_write(r1, payload[:n])
                mu.reg_write(arm.UC_ARM_REG_R0, n)
        # --- Spinlocks (single-threaded deterministic no-op) ---
        elif name in ("_raw_spin_lock", "_raw_spin_unlock", "_raw_spin_unlock_irqrestore"):
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "_raw_spin_lock_irqsave":
            mu.reg_write(arm.UC_ARM_REG_R0, 0x00000010)
        # --- UDIF driver & procfs ---
        elif name == "udif_driver_register":
            self.registered_driver = r0
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "udif_driver_unregister":
            self.registered_driver = None
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "udif_create_proc":
            # udif_create_proc(struct udif_proc_t *proc)
            name_ptr = self.read_u32(r0)
            pname = self.read_cstr(name_ptr) if name_ptr else f"proc_{r0:#x}"
            self.proc_entries[pname] = {
                "ptr": r0,
                "read_fn": self.read_u32(r0 + 8),
                "write_fn": self.read_u32(r0 + 12),
            }
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "udif_remove_proc":
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "udif_km_debug":
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        # --- OSAL IPC, semaphores & threads ---
        elif name == "osal_valloc_msg_wait":
            # Sony OSAL ABI: osal_valloc_msg_wait(qid, pp_msg, size, tmo)
            sz = max(r2, 64)
            msg_va = self.malloc(sz)
            if r1:
                self.write_u32(r1, msg_va)
            self._allocs[msg_va] = r2
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_free_msg":
            self._allocs.pop(r1, None)
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_msg_size":
            mu.reg_write(arm.UC_ARM_REG_R0, self._allocs.get(r0, 64))
        elif name == "osal_set_msg_pri":
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_snd_msg":
            self.os_msgs[r0].append(r1)
            self.os_snd_msg_calls.append({"qid": r0, "msg": r1})
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_rcv_msg_tmo":
            if self.os_rcv_msg_queue:
                m = self.os_rcv_msg_queue.pop(0)
                if r1:
                    self.write_u32(r1, m)
                mu.reg_write(arm.UC_ARM_REG_R0, 0)
            else:
                mu.reg_write(arm.UC_ARM_REG_R0, (-1) & 0xFFFFFFFF)
        elif name == "osal_snd_sync_msg":
            self.os_sync_msg_calls.append({"qid": r0, "msg": r1, "size": r2, "tmo": r3})
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_snd_sync_direct":
            prefix = bytes(mu.mem_read(r1, min(32, max(r2, 0)))).hex() if r1 and r2 else ""
            self.os_sync_direct_calls.append({"qid": r0, "msg": r1, "size": r2, "prefix_hex": prefix})
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_reg_msg_queue_cb":
            self.os_cbs[r0] = r1
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_unreg_msg_queue_cb":
            self.os_cbs.pop(r0, None)
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_reg_sync_msg_queue_cb":
            self.os_sync_cbs[r0] = r1
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_dynamic_id":
            mu.reg_write(arm.UC_ARM_REG_R0, 0x0061003C)
        elif name == "osal_sig_sem":
            self.os_sems[r0] += 1
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_wai_sem_tmo":
            if self.os_sems[r0] > 0:
                self.os_sems[r0] -= 1
                mu.reg_write(arm.UC_ARM_REG_R0, 0)
            else:
                mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_create_waitable_thread":
            self.os_threads.append({"arg0": r0, "arg1": r1, "arg2": r2, "arg3": r3})
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_exit_thread":
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        elif name == "osal_wait_thread_exit":
            mu.reg_write(arm.UC_ARM_REG_R0, 0)
        else:
            if self.strict_imports or True:
                self._stop("unsupported_kernel_import", symbol=name)
                return False

        mu.reg_write(arm.UC_ARM_REG_LR, ret_va)
        mu.reg_write(arm.UC_ARM_REG_PC, ret_va)
        return True

    def _stop(self, reason: str, **details: Any) -> None:
        if self.active is not None:
            self.active.update(
                status=reason,
                boundary={**details, "pc": hex(self.mu.reg_read(self.arm.UC_ARM_REG_PC))},
            )
        self.mu.emu_stop()

    def _hook_code(self, mu, address: int, size: int, data: Any) -> None:
        if address == RETURN_ADDR:
            self._stop("ok")
            return
        imp = self.imports_by_callsite.get(address)
        if imp is not None:
            self._service_import(mu, imp, address + 4)
            return
        imp_stub = self.imports_by_stub_va.get(address)
        if imp_stub is not None:
            lr = int(mu.reg_read(self.arm.UC_ARM_REG_LR))
            self._service_import(mu, imp_stub, lr)
            return
        fn = self.func_entry_map.get(address)
        if fn is not None:
            self.executed_functions.add(fn)
            if self.active is not None:
                self.active["funcs_entered"].add(fn)
        if self.active is not None:
            self.active["insns"] += 1

    def call_addr(
        self,
        addr: int,
        args: tuple[int, ...] = (),
        budget: int = 2_000_000,
        label: str = "",
    ) -> dict[str, Any]:
        self.active = {
            "function": label or hex(addr),
            "status": "running",
            "insns": 0,
            "imports": Counter(),
            "funcs_entered": set(),
            "return_value": 0,
        }
        self.mu.reg_write(self.arm.UC_ARM_REG_CPSR, 0x10)
        self.mu.reg_write(self.arm.UC_ARM_REG_SP, self.default_sp)
        self.mu.reg_write(self.arm.UC_ARM_REG_LR, RETURN_ADDR)
        for i in range(4):
            self.mu.reg_write(getattr(self.arm, f"UC_ARM_REG_R{i}"), args[i] if i < len(args) else 0)
        if len(args) > 4:
            sp = self.default_sp - _align_up((len(args) - 4) * 4, 8)
            for i, val in enumerate(args[4:]):
                self.write_u32(sp + i * 4, val)
            self.mu.reg_write(self.arm.UC_ARM_REG_SP, sp)
        try:
            self.mu.emu_start(addr, 0, count=budget, timeout=15_000_000)
        except Exception as exc:
            if self.active["status"] == "running":
                self.active.update(status="fault", error=str(exc))
        if self.active["status"] == "running":
            self.active["status"] = "budget_exhausted"
        self.active["return_value"] = int(self.mu.reg_read(self.arm.UC_ARM_REG_R0))
        self.active["imports"] = dict(self.active["imports"])
        self.active["funcs_entered"] = sorted(self.active["funcs_entered"])
        res = dict(self.active)
        self.func_calls.append(res)
        return res

    def call(
        self,
        name: str,
        args: tuple[int, ...] = (),
        budget: int = 2_000_000,
    ) -> dict[str, Any]:
        if name not in self.func_vas:
            raise KeyError(f"Unknown function symbol in dmm.ko: {name}")
        return self.call_addr(self.func_vas[name], args=args, budget=budget, label=name)

    def sym_va(self, name: str) -> int:
        return self.symbols[name]["va"]

    def read_bss_u32(self, offset: int) -> int:
        return self.read_u32(BSS_BASE + offset)

    def write_bss_u32(self, offset: int, val: int) -> None:
        self.write_u32(BSS_BASE + offset, val)

    def read_str_relocs_by_func(self) -> dict[str, set[tuple[str, int]]]:
        """Map every .symtab function name to the (.rodata*, offset) strings it references via R_ARM_ABS32."""
        sec_idx_to_name = {i: s.name for i, s in enumerate(self.elf.iter_sections())}
        by_func: dict[str, set[tuple[str, int]]] = defaultdict(set)
        for sec in self.elf.iter_sections():
            if sec["sh_type"] != "SHT_REL":
                continue
            target_sec = self.elf.get_section(sec["sh_info"])
            if target_sec.name not in self.placements:
                continue
            tbase = self.placements[target_sec.name]
            rel_symtab = self.elf.get_section(sec["sh_link"])
            tdata = target_sec.data()
            for rel in sec.iter_relocations():
                if int(rel["r_info_type"]) != 2:
                    continue
                sym = rel_symtab.get_symbol(rel["r_info_sym"])
                shndx = sym["st_shndx"]
                if not isinstance(shndx, int):
                    continue
                sname = sec_idx_to_name.get(shndx, "")
                if sname not in (".rodata.str1.1", ".rodata"):
                    continue
                addend = struct.unpack_from("<I", tdata, int(rel["r_offset"]))[0]
                str_off = int(sym["st_value"]) + addend
                va = tbase + int(rel["r_offset"])
                for start, end, fname in self.func_ranges:
                    if start <= va < end:
                        by_func[fname].add((sname, str_off))
                        break
        return by_func


# ---------------------------------------------------------------------------
# CRLF-safe SHA-256-pinned replay ledger (CI-safe, stdlib only)
# ---------------------------------------------------------------------------

def write_ledger(map_dir: Path, rows: list[dict[str, Any]], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write ``dmmko-replay-index.json`` and ``dmmko-replay-01.jsonl`` with LF SHA-256 pins."""
    map_dir = Path(map_dir)
    map_dir.mkdir(parents=True, exist_ok=True)
    part_path = map_dir / PART_NAME
    lines = [json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows]
    blob = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    part_path.write_bytes(blob)
    part_sha = _sha256_bytes(blob)
    counts = Counter(r.get("state", "UNMAPPED") for r in rows)
    by_domain: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "UNMAPPED": 0, "LOCATED": 0, "DECOMPILED": 0, "SPEC_READY": 0})
    for r in rows:
        d = by_domain[r["domain"]]
        d["total"] += 1
        st = r.get("state", "UNMAPPED")
        d[st] = d.get(st, 0) + 1
    index_doc = {
        "schema": "dmmko-replay-index-v1",
        "image_sha256": PINNED_KO_SHA256,
        "rows": len(rows),
        "states": dict(sorted(counts.items())),
        "by_domain": {k: by_domain[k] for k in sorted(by_domain)},
        "parts": [
            {
                "file": PART_NAME,
                "sha256": part_sha,
                "bytes": len(blob),
                "rows": len(rows),
            }
        ],
    }
    if meta:
        index_doc["meta"] = meta
    (map_dir / INDEX_NAME).write_text(json.dumps(index_doc, indent=2) + "\n", encoding="utf-8")
    return index_doc


def read_ledger(map_dir: Path = DEFAULT_MAP_DIR) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read and CRLF-normalized SHA-256-verify the pinned dmm.ko replay ledger."""
    map_dir = Path(map_dir)
    idx_path = map_dir / INDEX_NAME
    if not idx_path.exists():
        raise SystemExit(f"missing {idx_path}")
    index_doc = json.loads(idx_path.read_text(encoding="utf-8"))
    if index_doc.get("image_sha256") != PINNED_KO_SHA256:
        raise SystemExit(f"image_sha256 mismatch in {idx_path}")
    rows: list[dict[str, Any]] = []
    for part in index_doc.get("parts", []):
        p = map_dir / part["file"]
        if not p.exists():
            raise SystemExit(f"missing part {p}")
        blob = p.read_bytes().replace(b"\r\n", b"\n")
        if _sha256_bytes(blob) != part["sha256"] or len(blob) != part["bytes"]:
            raise SystemExit(f"sha256/size mismatch in {p}")
        part_rows = [json.loads(line) for line in blob.decode("utf-8").splitlines() if line.strip()]
        if len(part_rows) != part["rows"]:
            raise SystemExit(f"row count mismatch in {p}")
        rows.extend(part_rows)
    if len(rows) != index_doc.get("rows"):
        raise SystemExit(f"total row mismatch: {len(rows)} != {index_doc.get('rows')}")
    return index_doc, rows


def verify_shards_agree(map_dir: Path = DEFAULT_MAP_DIR) -> dict[str, int]:
    """Verify every item's state in docs/dmmko-map/shards/*.json matches the pinned replay ledger."""
    _idx, rows = read_ledger(map_dir)
    ledger_map = {(r["domain"], r["category"], r["key"]): r for r in rows}
    checked = 0
    for p in sorted((Path(map_dir) / "shards").glob("*.json")):
        sd = json.loads(p.read_text(encoding="utf-8"))
        dom = sd["domain"]
        for cat, key_field in (
            ("contracts", "id"),
            ("functions", "name"),
            ("objects", "name"),
            ("imports", "symbol"),
            ("strings", "id"),
        ):
            for it in sd.get(cat, []):
                lk = (dom, cat, it[key_field])
                if lk not in ledger_map:
                    raise SystemExit(f"missing ledger row for {lk}")
                want_state = ledger_map[lk]["state"]
                if it["state"] != want_state:
                    raise SystemExit(f"state mismatch for {lk}: shard={it['state']} != ledger={want_state}")
                checked += 1
    return {"checked_items": checked, "ledger_rows": len(rows)}


def _smoke() -> int:
    h = DmmKoHarness()
    crc_buf = h.malloc(16)
    h.write_bytes(crc_buf, b"123456789")
    r_crc = h.call("crc32", (crc_buf, 9))
    print(f"crc32('123456789', 9): status={r_crc['status']} ret={hex(r_crc['return_value'])} (~ret={hex((~r_crc['return_value']) & 0xFFFFFFFF)}) insns={r_crc['insns']}")
    h.write_bss_u32(0x14, CONFIG_BASE)
    r_ext = h.call("dmm_ext_tbl_Init")
    r_unit = h.call("dmm_unit_tbl_Init")
    print(f"dmm_ext_tbl_Init: status={r_ext['status']} ret={r_ext['return_value']} insns={r_ext['insns']}")
    print(f"dmm_unit_tbl_Init: status={r_unit['status']} ret={r_unit['return_value']} insns={r_unit['insns']}")
    print(f"unresolved_relocs={len(h.unresolved_relocs)}, executed_funcs={len(h.executed_functions)}, observed_strings={len(h.observed_strings)}")
    return 0 if (r_crc["status"] == "ok" and r_ext["status"] == "ok" and r_unit["status"] == "ok") else 1


def build_ledger(map_dir: Path = DEFAULT_MAP_DIR) -> dict[str, Any]:
    """Run all 7 shard verifiers and emit the SHA-256-pinned replay ledger."""
    from tools.research import dmmko_verify_k1ab as vk1ab
    from tools.research import dmmko_verify_k1c_k2b as vk1c2b
    from tools.research import dmmko_verify_k2a as vk2a
    from tools.research import dmmko_verify_k2cd as vk2cd

    rows: list[dict[str, Any]] = []
    for fn in (
        vk1ab.verify_k1a,
        vk1ab.verify_k1b,
        vk1c2b.verify_k1c,
        vk2a.verify_k2a,
        vk1c2b.verify_k2b,
        vk2cd.verify_k2c,
        vk2cd.verify_k2d,
    ):
        rows.extend(fn())
    rows.sort(key=lambda r: (r["domain"], r["category"], r["key"]))
    index_doc = write_ledger(
        map_dir,
        rows,
        meta={
            "evidence": [
                "E1600003", "E1600004", "E1600005", "E1600006",
                "E1600007", "E1600008", "E1600009",
            ],
            "note": "Original-code ARMv7 ET_REL Unicorn replay ledger for ILCE-6400 dmm.ko (LF-normalized SHA-256).",
        },
    )
    return index_doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="dmm.ko Unicorn ET_REL harness & replay ledger tool.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("smoke")
    sub.add_parser("build-ledger")
    sub.add_parser("verify")
    args = ap.parse_args(argv)
    if args.cmd == "smoke":
        return _smoke()
    if args.cmd == "build-ledger":
        idx = build_ledger(DEFAULT_MAP_DIR)
        print(f"built {DEFAULT_MAP_DIR / INDEX_NAME}: rows={idx['rows']} states={idx['states']}")
        res = verify_shards_agree(DEFAULT_MAP_DIR)
        print(f"dmmko replay ledger OK: {res}")
        return 0
    if args.cmd == "verify":
        res = verify_shards_agree(DEFAULT_MAP_DIR)
        print(f"dmmko replay ledger OK: {res}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
