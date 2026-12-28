"""Strict SMOD v1 / v2 binary parser and integrity validator."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import struct

SMOD_MAGIC = 0x444F4D53  # "SMOD"
SMOD_HEADER_SIZE = 68
SMOD_HOOK_SIZE = 40
SMOD_MAX_HOOKS = 8
SMOD_MAX_PATCH = 16
SMOD_V2_NO_FIXUP = 0xFF
SMOD_MAX_TOTAL_BYTES = 1024 * 1024
MAX_MOD_FILENAME_LEN = 47

SMOD_V1_FLAG_STATE_INIT = 1
SMOD_V1_FLAG_LIFECYCLE = 2
SMOD_V2_FLAG_RELOC = 4
SMOD_V2_FLAG_AUTO_ON = 8
SMOD_V2_FLAG_ACTION = 16
SMOD_V2_FLAG_SUBMENU = 32
SMOD_V2_FLAG_TARGETS = 64
SMOD_V2_FLAG_EXCL = 128
SMOD_V2_FLAG_BUS = 256
SMOD_V2_FLAG_REQUIRES_ACK = 512

SMOD_RELOC_MAGIC = 0x31434C52  # "RLC1"
SMOD_RELOC_MAX_LIBS = 8
SMOD_RELOC_MAX_RELOCS = 1024

SMOD_SUBMENU_MAGIC = 0x554E4D53  # "SMNU"
SMOD_SUBMENU_MAX_ITEMS = 8
SMOD_SUBMENU_MAX_OPTS = 6
SMOD_SUBMENU_FLAG_RADIO = 1
SMOD_SUBMENU_ITEM_TOGGLE = 1

SMOD_TARGET_MAGIC = 0x31544754  # "TGT1"
SMOD_MAX_TARGETS = 16
SMOD_MAX_TARGET_PATCHES = 8
SMOD_TARGET_NO_BSS = 0xFFFFFFFF

SMOD_EXCL_MAGIC = 0x31435845  # "EXC1"
SMOD_BUS_MAGIC = 0x31535542  # "BUS1"

_V1_HDR = struct.Struct("<III32s6I")
_V1_HOOK = struct.Struct("<II16s16s")
_V2_HDR = struct.Struct("<III32s6I")
_V2_HOOK = struct.Struct("<IBB2x16s16s")
_RELOC_HDR = struct.Struct("<IHH")
_RELOC_LIB = struct.Struct("<II24s")
_SUBMENU_HDR = struct.Struct("<IBBHI")
_SUBMENU_ITEM = struct.Struct("<BB2x24s108s")
_TARGET_HDR = struct.Struct("<IHHII")
_TARGET_ENTRY = struct.Struct("<IIBBH")
_TARGET_HOOK = struct.Struct("<24sIBBH16s16s")
_TARGET_WORD = struct.Struct("<I24sI")
_EXCL_TRAILER = struct.Struct("<IB3xI")

_SAFE_MOD_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.(?:mod|MOD)$")


class SmodError(ValueError):
    """Raised when an SMOD binary or filename violates loader invariants."""


def fnv1a_32(data: bytes) -> int:
    """Compute the 32-bit FNV-1a checksum used by Mod Loader v1/v2."""
    h = 0x811C9DC5
    for byte in data:
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return h


def validate_mod_filename(filename: str) -> str:
    """Validate a `.mod` filename against Mod Loader v2 naming and path bounds."""
    if not isinstance(filename, str) or not filename:
        raise SmodError("Mod filename must be a non-empty string")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise SmodError(f"Mod filename must not contain path separators: {filename!r}")
    if len(filename) > MAX_MOD_FILENAME_LEN:
        raise SmodError(
            f"Mod filename {filename!r} exceeds {MAX_MOD_FILENAME_LEN} characters"
        )
    if not _SAFE_MOD_FILENAME_RE.match(filename):
        raise SmodError(
            f"Mod filename {filename!r} must be ASCII alphanumeric/._- and end with .mod"
        )
    return filename


@dataclass(frozen=True)
class SmodInfo:
    """Validated metadata extracted from an SMOD v1 or v2 binary."""

    version: int
    name: str
    flags: int
    code_size: int
    bss_size: int
    hook_count: int
    fnv1a_32: int
    sha256: str
    file_size: int
    has_reloc: bool
    auto_on: bool
    lifecycle: bool
    state_init: bool
    code_addr: int
    hooks: tuple[dict[str, object], ...]
    has_targets: bool = False
    has_excl: bool = False
    excl_group: int = 0
    has_bus: bool = False
    requires_ack: bool = False
    has_submenu: bool = False
    targets_count: int = 0
    # Per-target (oril_b8, oril_bc, oril_aux48) from the TGT1 trailer; aux is 0 when the
    # entry carries no ORIL +0x48 disambiguator (see _validate_targets_table).
    target_orils: tuple[tuple[int, int, int], ...] = ()

    @property
    def code_aligned_8(self) -> bool:
        """True when ``code_size`` is 8-byte aligned (safe for Cortex-A5 LDRD/STRD, E2600006)."""
        return (self.code_size % 8) == 0

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "name": self.name,
            "flags": self.flags,
            "code_size": self.code_size,
            "code_aligned_8": self.code_aligned_8,
            "bss_size": self.bss_size,
            "hook_count": self.hook_count,
            "fnv1a_32": f"{self.fnv1a_32:#010x}",
            "sha256": self.sha256,
            "file_size": self.file_size,
            "has_reloc": self.has_reloc,
            "auto_on": self.auto_on,
            "lifecycle": self.lifecycle,
            "state_init": self.state_init,
            "code_addr": f"{self.code_addr:#010x}" if self.code_addr else None,
            "hooks": [dict(h) for h in self.hooks],
            "has_targets": self.has_targets,
            "has_excl": self.has_excl,
            "excl_group": self.excl_group,
            "has_bus": self.has_bus,
            "requires_ack": self.requires_ack,
            "has_submenu": self.has_submenu,
            "targets_count": self.targets_count,
            "target_orils": [
                {"oril_b8": f"{b8:#010x}", "oril_bc": f"{bc:#010x}", "oril_aux48": f"{aux:#010x}"}
                for b8, bc, aux in self.target_orils
            ],
        }


def _decode_cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _parse_v1(data: bytes) -> SmodInfo:
    magic, version, flags, raw_name, code_addr, code_size, state_addr, state_size, hook_count, expected_fnv = (
        _V1_HDR.unpack_from(data, 0)
    )
    del magic, version, state_addr
    if not code_size or (code_size & 3) or hook_count > SMOD_MAX_HOOKS:
        raise SmodError("SMOD v1 header outside loader limits")
    if code_size + state_size > SMOD_MAX_TOTAL_BYTES:
        raise SmodError("SMOD v1 payload exceeds 1 MiB loader bound")
    hooks_end = SMOD_HEADER_SIZE + hook_count * SMOD_HOOK_SIZE
    code_end = hooks_end + code_size
    if len(data) < code_end:
        raise SmodError("SMOD v1 file truncated before end of code")

    hooks: list[dict[str, object]] = []
    for index in range(hook_count):
        off = SMOD_HEADER_SIZE + index * SMOD_HOOK_SIZE
        target, patch_size, orig_bytes, hook_bytes = _V1_HOOK.unpack_from(data, off)
        if not 1 <= patch_size <= SMOD_MAX_PATCH:
            raise SmodError(f"SMOD v1 hook {index} patch size {patch_size} out of bounds")
        hooks.append(
            {
                "target": f"{target:#010x}",
                "size": patch_size,
                "orig_hex": orig_bytes[:patch_size].hex(),
                "patch_hex": hook_bytes[:patch_size].hex(),
            }
        )

    code = data[hooks_end:code_end]
    if fnv1a_32(code) != expected_fnv:
        raise SmodError("SMOD v1 code bytes fail FNV-1a checksum")
    if (flags & SMOD_V1_FLAG_STATE_INIT) and len(data) < code_end + state_size:
        raise SmodError("SMOD v1 file truncated before end of initial state")

    return SmodInfo(
        version=1,
        name=_decode_cstr(raw_name) or "Unnamed Mod",
        flags=flags,
        code_size=code_size,
        bss_size=state_size,
        hook_count=hook_count,
        fnv1a_32=expected_fnv,
        sha256=hashlib.sha256(data).hexdigest(),
        file_size=len(data),
        has_reloc=False,
        auto_on=False,
        lifecycle=bool(flags & SMOD_V1_FLAG_LIFECYCLE),
        state_init=bool(flags & SMOD_V1_FLAG_STATE_INIT),
        code_addr=code_addr,
        hooks=tuple(hooks),
    )


def _validate_reloc_table(data: bytes, offset: int) -> int:
    if len(data) < offset + _RELOC_HDR.size:
        raise SmodError("SMOD v2 relocation table header truncated")
    magic, nlib, nrel = _RELOC_HDR.unpack_from(data, offset)
    if magic != SMOD_RELOC_MAGIC:
        raise SmodError("Invalid SMOD v2 relocation table magic")
    if nlib == 0 or nlib > SMOD_RELOC_MAX_LIBS or nrel > SMOD_RELOC_MAX_RELOCS:
        raise SmodError("SMOD v2 relocation table has no libraries or exceeds loader limits")
    table_len = _RELOC_HDR.size + nlib * _RELOC_LIB.size + nrel * 4
    if len(data) < offset + table_len + 4:
        raise SmodError("SMOD v2 relocation table truncated")
    table_bytes = data[offset : offset + table_len]
    (expected_fnv,) = struct.unpack_from("<I", data, offset + table_len)
    if fnv1a_32(table_bytes) != expected_fnv:
        raise SmodError("SMOD v2 relocation table fails FNV-1a checksum")
    return offset + table_len + 4


def _validate_submenu_table(data: bytes, offset: int, code_size: int, bss_size: int) -> int:
    if len(data) < offset + _SUBMENU_HDR.size:
        raise SmodError("SMOD v2 submenu table header truncated")
    magic, item_count, bss_cfg_off, smnu_flags, cfg_call_off = _SUBMENU_HDR.unpack_from(data, offset)
    if magic != SMOD_SUBMENU_MAGIC:
        raise SmodError("Invalid SMOD v2 submenu table magic")
    if not 1 <= item_count <= SMOD_SUBMENU_MAX_ITEMS:
        raise SmodError("SMOD v2 submenu item count outside loader limits")
    is_radio = bool(smnu_flags & SMOD_SUBMENU_FLAG_RADIO)
    if not is_radio and bss_cfg_off + item_count > bss_size:
        raise SmodError("SMOD v2 submenu config slice exceeds bss_size")
    if cfg_call_off and ((cfg_call_off & 1) == 0 or cfg_call_off >= code_size):
        raise SmodError("SMOD v2 submenu callback offset outside valid Thumb code range")
    table_len = _SUBMENU_HDR.size + item_count * _SUBMENU_ITEM.size
    if len(data) < offset + table_len + 4:
        raise SmodError("SMOD v2 submenu table truncated")
    for idx in range(item_count):
        opt_count, default_val, reserved_bytes, _ = _SUBMENU_ITEM.unpack_from(
            data, offset + _SUBMENU_HDR.size + idx * _SUBMENU_ITEM.size
        )
        if is_radio:
            if opt_count > SMOD_SUBMENU_MAX_OPTS:
                raise SmodError(f"SMOD v2 radio submenu item {idx} opt_count out of bounds")
        elif not 2 <= opt_count <= SMOD_SUBMENU_MAX_OPTS or default_val >= opt_count:
            raise SmodError(f"SMOD v2 submenu item {idx} options out of bounds")
    table_bytes = data[offset : offset + table_len]
    (expected_fnv,) = struct.unpack_from("<I", data, offset + table_len)
    if fnv1a_32(table_bytes) != expected_fnv:
        raise SmodError("SMOD v2 submenu table fails FNV-1a checksum")
    return offset + table_len + 4


def _validate_targets_table(
    data: bytes, offset: int, code_size: int, bss_size: int, hook_count: int
) -> tuple[int, tuple[tuple[int, int, int], ...]]:
    """Validate a TGT1 trailer; return (end_offset, ((oril_b8, oril_bc, oril_aux48), ...)).

    Header.reserved is the optional aux-appendix offset from the TGT1 start (0 = none).
    The appendix sits immediately after the table FNV-1a: u32 count, count u32 aux words
    (expected ORIL header word at +0x48 per entry, 0 = don't care), u32 FNV-1a of the
    appendix words before it. It disambiguates entries sharing (oril_b8, oril_bc) --
    ILCE-6100 1.00 and ILCE-6400 8.2.6.0 share those words but differ at +0x48 (E9106).
    Loaders without aux support ignore the appendix and keep the first ORIL match, which
    is the pre-aux behaviour. Entries sharing (oril_b8, oril_bc) must carry distinct
    non-zero aux values; a zero aux next to a duplicate ORIL is ambiguous and rejected.
    """
    if hook_count != 0:
        raise SmodError("SMOD v2 TGT1 trailer requires header hook_count == 0")
    if len(data) < offset + _TARGET_HDR.size:
        raise SmodError("SMOD v2 TGT1 header truncated")
    magic, target_count, _tflags, bss_idx_off, aux_off = _TARGET_HDR.unpack_from(data, offset)
    if magic != SMOD_TARGET_MAGIC:
        raise SmodError("Invalid SMOD v2 TGT1 magic")
    if not 1 <= target_count <= SMOD_MAX_TARGETS:
        raise SmodError(f"SMOD v2 TGT1 target_count {target_count} outside loader limits")
    if bss_idx_off != SMOD_TARGET_NO_BSS and (bss_idx_off + 4 > bss_size or bss_idx_off > 0xFFFFFFFB):
        raise SmodError("SMOD v2 TGT1 bss_idx_off exceeds bss_size")
    cur = offset + _TARGET_HDR.size
    orils: list[tuple[int, int]] = []
    for t_idx in range(target_count):
        if len(data) < cur + _TARGET_ENTRY.size:
            raise SmodError(f"SMOD v2 TGT1 entry {t_idx} truncated")
        _b8, _bc, t_hooks, t_patches, _res = _TARGET_ENTRY.unpack_from(data, cur)
        orils.append((_b8, _bc))
        cur += _TARGET_ENTRY.size
        if t_hooks > SMOD_MAX_HOOKS or t_patches > SMOD_MAX_TARGET_PATCHES:
            raise SmodError(f"SMOD v2 TGT1 entry {t_idx} hook/patch count exceeds loader limits")
        need = t_hooks * _TARGET_HOOK.size + t_patches * _TARGET_WORD.size
        if len(data) < cur + need:
            raise SmodError(f"SMOD v2 TGT1 entry {t_idx} payload truncated")
        for h_idx in range(t_hooks):
            _lib, _loff, patch_size, fixup, _hres, _orig, _tmpl = _TARGET_HOOK.unpack_from(
                data, cur + h_idx * _TARGET_HOOK.size
            )
            if not 1 <= patch_size <= SMOD_MAX_PATCH:
                raise SmodError(f"SMOD v2 TGT1 target {t_idx} hook {h_idx} patch size out of bounds")
            if fixup != SMOD_V2_NO_FIXUP and fixup + 4 > patch_size:
                raise SmodError(f"SMOD v2 TGT1 target {t_idx} hook {h_idx} fixup out of bounds")
        cur += t_hooks * _TARGET_HOOK.size
        for w_idx in range(t_patches):
            code_off, _wlib, _val = _TARGET_WORD.unpack_from(data, cur + w_idx * _TARGET_WORD.size)
            if code_off + 4 > code_size or code_off > 0xFFFFFFFB:
                raise SmodError(f"SMOD v2 TGT1 target {t_idx} word patch {w_idx} outside code_size")
        cur += t_patches * _TARGET_WORD.size
    if len(data) < cur + 4:
        raise SmodError("SMOD v2 TGT1 checksum truncated")
    (expected_fnv,) = struct.unpack_from("<I", data, cur)
    if fnv1a_32(data[offset:cur]) != expected_fnv:
        raise SmodError("SMOD v2 TGT1 table fails FNV-1a checksum")
    cur += 4
    aux_words: tuple[int, ...] = (0,) * target_count
    if aux_off != 0:
        if aux_off != cur - offset:
            raise SmodError("SMOD v2 TGT1 aux appendix must follow the table checksum")
        aux_len = 4 + target_count * 4 + 4
        if len(data) < cur + aux_len:
            raise SmodError("SMOD v2 TGT1 aux appendix truncated")
        (aux_count,) = struct.unpack_from("<I", data, cur)
        if aux_count != target_count:
            raise SmodError("SMOD v2 TGT1 aux appendix count does not match target_count")
        aux_words = struct.unpack_from(f"<{target_count}I", data, cur + 4)
        (aux_fnv,) = struct.unpack_from("<I", data, cur + aux_len - 4)
        if fnv1a_32(data[cur : cur + aux_len - 4]) != aux_fnv:
            raise SmodError("SMOD v2 TGT1 aux appendix fails FNV-1a checksum")
        cur += aux_len
    targets: list[tuple[int, int, int]] = []
    seen: dict[tuple[int, int], set[int]] = {}
    for (b8, bc), aux in zip(orils, aux_words):
        if (b8, bc) == (0, 0):
            raise SmodError("SMOD v2 TGT1 target has (0, 0) ORIL signature")
        prev_auxes = seen.setdefault((b8, bc), set())
        if prev_auxes and (aux in prev_auxes or aux == 0 or 0 in prev_auxes):
            raise SmodError(
                f"SMOD v2 TGT1 duplicate ORIL signature ({b8:#x}, {bc:#x}) without distinct aux words"
            )
        prev_auxes.add(aux)
        targets.append((b8, bc, aux))
    return cur, tuple(targets)


def _validate_excl_trailer(data: bytes, offset: int) -> tuple[int, int]:
    if len(data) < offset + _EXCL_TRAILER.size:
        raise SmodError("SMOD v2 EXC1 trailer truncated")
    magic, group, expected_fnv = _EXCL_TRAILER.unpack_from(data, offset)
    if magic != SMOD_EXCL_MAGIC:
        raise SmodError("Invalid SMOD v2 EXC1 magic")
    if group == 0:
        raise SmodError("SMOD v2 EXC1 group must be non-zero")
    if fnv1a_32(data[offset : offset + 8]) != expected_fnv:
        raise SmodError("SMOD v2 EXC1 trailer fails FNV-1a checksum")
    return offset + _EXCL_TRAILER.size, group


def _parse_v2(data: bytes, *, require_align8: bool = False) -> SmodInfo:
    magic, version, flags, raw_name, code_size, expected_fnv, bss_size, on_off, off_off, hook_count = (
        _V2_HDR.unpack_from(data, 0)
    )
    del magic, version
    if not code_size or (code_size & 3) or hook_count > SMOD_MAX_HOOKS:
        raise SmodError("SMOD v2 header outside loader limits")
    if require_align8 and (code_size % 8) != 0:
        raise SmodError(
            f"SMOD v2 code_size {code_size} is not 8-byte aligned "
            "(Cortex-A5 STRD alignment hazard, E2600006)"
        )
    if code_size + bss_size > SMOD_MAX_TOTAL_BYTES:
        raise SmodError("SMOD v2 payload exceeds 1 MiB loader bound")
    for entry_off in (on_off, off_off):
        if entry_off and ((entry_off & 1) == 0 or entry_off >= code_size):
            raise SmodError("SMOD v2 lifecycle entry offset outside valid Thumb code range")

    hooks_end = SMOD_HEADER_SIZE + hook_count * SMOD_HOOK_SIZE
    code_end = hooks_end + code_size
    if len(data) < code_end:
        raise SmodError("SMOD v2 file truncated before end of code")

    hooks: list[dict[str, object]] = []
    for index in range(hook_count):
        off = SMOD_HEADER_SIZE + index * SMOD_HOOK_SIZE
        target, patch_size, fixup, orig_bytes, tmpl_bytes = _V2_HOOK.unpack_from(data, off)
        if not 1 <= patch_size <= SMOD_MAX_PATCH:
            raise SmodError(f"SMOD v2 hook {index} patch size {patch_size} out of bounds")
        if fixup != SMOD_V2_NO_FIXUP and fixup + 4 > patch_size:
            raise SmodError(f"SMOD v2 hook {index} fixup offset out of bounds")
        hooks.append(
            {
                "target": f"{target:#010x}",
                "size": patch_size,
                "fixup": fixup,
                "orig_hex": orig_bytes[:patch_size].hex(),
                "tmpl_hex": tmpl_bytes[:patch_size].hex(),
            }
        )

    code = data[hooks_end:code_end]
    if fnv1a_32(code) != expected_fnv:
        raise SmodError("SMOD v2 code bytes fail FNV-1a checksum")

    has_reloc = bool(flags & SMOD_V2_FLAG_RELOC)
    trail_off = code_end
    if has_reloc:
        trail_off = _validate_reloc_table(data, trail_off)
    if flags & SMOD_V2_FLAG_SUBMENU:
        if flags & SMOD_V2_FLAG_ACTION:
            raise SmodError("SMOD v2 submenu and action flags are mutually exclusive")
        trail_off = _validate_submenu_table(data, trail_off, code_size, bss_size)
    has_targets = bool(flags & SMOD_V2_FLAG_TARGETS)
    target_orils: tuple[tuple[int, int, int], ...] = ()
    if has_targets:
        trail_off, target_orils = _validate_targets_table(data, trail_off, code_size, bss_size, hook_count)
    has_excl = bool(flags & SMOD_V2_FLAG_EXCL)
    excl_group = 0
    if has_excl:
        trail_off, excl_group = _validate_excl_trailer(data, trail_off)

    return SmodInfo(
        version=2,
        name=_decode_cstr(raw_name) or "Unnamed Mod",
        flags=flags,
        code_size=code_size,
        bss_size=bss_size,
        hook_count=hook_count,
        fnv1a_32=expected_fnv,
        sha256=hashlib.sha256(data).hexdigest(),
        file_size=len(data),
        has_reloc=has_reloc,
        auto_on=bool(flags & SMOD_V2_FLAG_AUTO_ON),
        lifecycle=bool(on_off or off_off),
        state_init=False,
        code_addr=0,
        hooks=tuple(hooks),
        has_targets=has_targets,
        has_excl=has_excl,
        excl_group=excl_group,
        has_bus=bool(flags & SMOD_V2_FLAG_BUS),
        requires_ack=bool(flags & SMOD_V2_FLAG_REQUIRES_ACK),
        has_submenu=bool(flags & SMOD_V2_FLAG_SUBMENU),
        targets_count=len(target_orils),
        target_orils=target_orils,
    )


def parse_smod(data: bytes, filename: str | None = None, *, require_align8: bool = False) -> SmodInfo:
    """Validate and parse an SMOD v1 or v2 binary."""
    if filename is not None:
        validate_mod_filename(filename)
    if len(data) < SMOD_HEADER_SIZE:
        raise SmodError("File shorter than 68-byte SMOD header")
    if len(data) > SMOD_MAX_TOTAL_BYTES:
        raise SmodError("SMOD file exceeds 1 MiB loader bound")
    magic, version = struct.unpack_from("<II", data, 0)
    if magic != SMOD_MAGIC:
        raise SmodError(f"Invalid SMOD magic {magic:#010x}")
    if version == 1:
        return _parse_v1(data)
    if version == 2:
        return _parse_v2(data, require_align8=require_align8)
    raise SmodError(f"Unsupported SMOD version {version}")
