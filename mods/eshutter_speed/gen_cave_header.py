#!/usr/bin/env python3
"""Generate cave_a7c_203_bytes.h from linked cave_a7c_203.elf and cave_a7c_203.bin."""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys

CAVE_VA = 0x635C6600
CAVE_PA = 0x035C6600
CAVE_SIZE = 0x280
CAVE_WORDS = CAVE_SIZE // 4
ES_MAGIC = 0x32535345  # "ESS2"
CAVE_VERSION = 0x00000004
DEFAULT_TV = 0x00001D00

IDX_VAR_US_Q8 = 155  # 0x26C
IDX_VAR_TV_Q8 = 156  # 0x270
IDX_VERSION = 157    # 0x274
IDX_MAGIC = 158      # 0x278
IDX_TV_MAX = 159     # 0x27C

# (name, kind, va, stock_word, prev_word, next_word, target_sym)
HOOK_SITES = [
    ("SITE1_GET_TV_MAX", "b.w", 0x63BA9CB8, 0x29024B08, 0x000003A0, 0x447B4A08, "stub_get_tv_max"),
    ("SITE2_BK4_30085", "bl", 0x63BB1AA8, 0x3134F8AD, 0xB1133016, 0xF44FE003, "stub_30085"),
    ("SITE3_BK4_30079", "b.w", 0x63BDFFF0, 0xBC93F21F, 0x4070E8BD, 0xBF00BD70, "stub_30079_tail"),
    ("SITE4_BK4_3012B_BAE", "bl", 0x63BAE258, 0x12E6F8A4, 0xB92A2470, 0x46424648, "stub_3012b_bae"),
    ("SITE5_BK4_3012B_EA0", "bl", 0x63BB1EA0, 0x012CF8AD, 0xB2804630, 0x02E6F8A5, "stub_3012b_ea0"),
    ("SITE6_VAR_TV_PRI", "bl", 0x63BA0448, 0xFCD2F291, 0x0047F894, 0x8F209911, "stub_var_tv_primary"),
    ("SITE7_VAR_US64", "bl", 0x63B9F948, 0xFB74F009, 0x460CB538, 0x23004622, "stub_var_tv_to_us64"),
    ("SITE8_VAR_US32", "bl", 0x63B9F9C0, 0xFB10F009, 0x60334A0B, 0x46296833, "stub_var_tv_to_us32"),
    ("SITE9_VAR_TV_SEC", "bl", 0x63B9FAB8, 0x0044F8AD, 0x920D0A38, 0xFF42F7FF, "stub_var_tv_secondary"),
    ("SITE10_VAR_DELTA1", "bl", 0x63E26BC8, 0xFFF1F7FF, 0x0246F8B0, 0xF8B4B190, "stub_var_fast_delta"),
    ("SITE11_VAR_DELTA2", "b.w", 0x63E26C68, 0x4604B5F8, 0x477002B4, 0x4616460D, "stub_var_fast_delta2"),
    ("SITE12_EE_SOLVE", "b.w", 0x63BD5B14, 0x47F0E92D, 0x000006C0, 0x4F384698, "stub_var_ee_svr_shr"),
    ("SITE13_EE_DELTA", "b.w", 0x63E2C824, 0x43F8E92D, 0xBD08E9C6, 0xF8934605, "stub_var_ee_delta"),
    ("SITE14_EE_TV32_6FA4", "bl", 0x63BD6FA4, 0xF81EF7D2, 0x6EAA10DC, 0x0344F8C7, "stub_var_ee_tv32"),
    ("SITE15_EE_TV32_78D4", "bl", 0x63BD78D4, 0xFB86F7D1, 0x0B02F836, 0x02E8F107, "stub_var_ee_tv32"),
    ("SITE16_EE_TV32_4828", "bl", 0x63BE4828, 0xFBDCF7C4, 0x007AF8B5, 0x6E6B686A, "stub_var_ee_tv32"),
]


def encode_thumb2_branch(kind: str, site_va: int, target_va: int) -> int:
    imm = target_va - (site_va + 4)
    if (imm & 1) != 0:
        raise ValueError(f"Unaligned branch target 0x{target_va:08x} from 0x{site_va:08x}")
    if not (-(1 << 24) <= imm < (1 << 24)):
        raise ValueError(f"Branch out of 24-bit Thumb-2 range: {imm}")
    s = (imm >> 24) & 1
    i1 = (imm >> 23) & 1
    i2 = (imm >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (imm >> 12) & 0x3FF
    imm11 = (imm >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    if kind == "b.w":
        hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    elif kind == "bl":
        hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    else:
        raise ValueError(f"Unknown branch kind: {kind}")
    return (hw2 << 16) | hw1


def decode_thumb2_branch(word: int, site_va: int) -> tuple[str, int]:
    hw1 = word & 0xFFFF
    hw2 = (word >> 16) & 0xFFFF
    if (hw1 & 0xF800) != 0xF000:
        raise ValueError(f"Not a Thumb-2 32-bit branch hw1=0x{hw1:04x}")
    if (hw2 & 0xD000) == 0x9000:
        kind = "b.w"
    elif (hw2 & 0xD000) == 0xD000:
        kind = "bl"
    else:
        raise ValueError(f"Not a Thumb-2 b.w/bl hw2=0x{hw2:04x}")
    s = (hw1 >> 10) & 1
    imm10 = hw1 & 0x3FF
    j1 = (hw2 >> 13) & 1
    j2 = (hw2 >> 11) & 1
    imm11 = hw2 & 0x7FF
    i1 = (~(j1 ^ s)) & 1
    i2 = (~(j2 ^ s)) & 1
    imm = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | (imm11 << 1)
    if s:
        imm -= (1 << 25)
    return kind, site_va + 4 + imm


def load_elf32_symbols(elf_path: pathlib.Path) -> dict[str, int]:
    raw = elf_path.read_bytes()
    if raw[:4] != b"\x7fELF" or raw[4] != 1 or raw[5] != 1:
        raise ValueError(f"{elf_path} is not a 32-bit little-endian ELF")
    e_shoff = struct.unpack_from("<I", raw, 0x20)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", raw, 0x2E)
    shdrs = [struct.unpack_from("<10I", raw, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    syms: dict[str, int] = {}
    for _sh_name, sh_type, _f, _a, sh_off, sh_size, sh_link, _i, _al, sh_entsize in shdrs:
        if sh_type == 2:  # SHT_SYMTAB
            str_off = shdrs[sh_link][4]
            str_sz = shdrs[sh_link][5]
            strtab = raw[str_off : str_off + str_sz]
            entsz = sh_entsize or 16
            for off in range(sh_off, sh_off + sh_size, entsz):
                st_name, st_value, _st_size, _info, _other, _shndx = struct.unpack_from("<IIIBBH", raw, off)
                if st_name:
                    end = strtab.find(b"\x00", st_name)
                    name = strtab[st_name:end].decode("ascii", errors="replace")
                    if name:
                        syms[name] = st_value & ~1
    return syms


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--elf", required=True, type=pathlib.Path)
    ap.add_argument("--bin", required=True, type=pathlib.Path)
    ap.add_argument("--out", required=True, type=pathlib.Path)
    args = ap.parse_args()

    cave = args.bin.read_bytes()
    if len(cave) != CAVE_SIZE:
        raise SystemExit(f"Expected {CAVE_SIZE} B cave binary, got {len(cave)} B")

    words = list(struct.unpack(f"<{CAVE_WORDS}I", cave))
    if words[IDX_VAR_US_Q8] != 0:
        raise SystemExit(f"Cave var_us_q8 mismatch at word[{IDX_VAR_US_Q8}]: 0x{words[IDX_VAR_US_Q8]:08x}")
    if words[IDX_VAR_TV_Q8] != 0:
        raise SystemExit(f"Cave var_tv_q8 mismatch at word[{IDX_VAR_TV_Q8}]: 0x{words[IDX_VAR_TV_Q8]:08x}")
    if words[IDX_VERSION] != CAVE_VERSION:
        raise SystemExit(f"Cave version mismatch at word[{IDX_VERSION}]: 0x{words[IDX_VERSION]:08x}")
    if words[IDX_MAGIC] != ES_MAGIC:
        raise SystemExit(f"Cave magic mismatch at word[{IDX_MAGIC}]: 0x{words[IDX_MAGIC]:08x} != 0x{ES_MAGIC:08x}")
    if words[IDX_TV_MAX] != DEFAULT_TV:
        raise SystemExit(f"Cave default Tv mismatch at word[{IDX_TV_MAX}]: 0x{words[IDX_TV_MAX]:08x} != 0x{DEFAULT_TV:08x}")

    syms = load_elf32_symbols(args.elf)
    try:
        from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    except ImportError:
        md = None

    site_rows = []
    for name, kind, site_va, stock_w, prev_w, next_w, target_sym in HOOK_SITES:
        if target_sym not in syms:
            raise SystemExit(f"Missing symbol {target_sym} in {args.elf}")
        target_va = syms[target_sym]
        patch_w = encode_thumb2_branch(kind, site_va, target_va)
        dec_kind, dec_target = decode_thumb2_branch(patch_w, site_va)
        if dec_kind != kind or dec_target != target_va:
            raise SystemExit(f"{name}: decode check failed ({dec_kind} 0x{dec_target:08x})")
        if md is not None:
            insns = list(md.disasm(struct.pack("<I", patch_w), site_va))
            if len(insns) != 1 or insns[0].mnemonic != kind or insns[0].op_str != f"#0x{target_va:x}":
                raise SystemExit(f"{name}: Capstone mismatch for 0x{patch_w:08x}")
        site_rows.append((name, site_va - 0x60000000, stock_w, patch_w, prev_w, next_w))

    lines = [
        "/* Auto-generated by gen_cave_header.py — do not edit manually. */",
        "#ifndef CAVE_A7C_203_BYTES_H",
        "#define CAVE_A7C_203_BYTES_H",
        "#include <stdint.h>",
        "",
        f"#define ES_CAVE_PA           0x{CAVE_PA:08X}u",
        f"#define ES_CAVE_WORDS_COUNT  {CAVE_WORDS}u",
        f"#define ES_CAVE_CODE_WORDS   {IDX_VAR_US_Q8}u",
        f"#define ES_CAVE_IDX_VAR_US_Q8 {IDX_VAR_US_Q8}u",
        f"#define ES_CAVE_IDX_VAR_TV_Q8 {IDX_VAR_TV_Q8}u",
        f"#define ES_CAVE_IDX_VERSION  {IDX_VERSION}u",
        f"#define ES_CAVE_IDX_MAGIC    {IDX_MAGIC}u",
        f"#define ES_CAVE_IDX_TV_MAX   {IDX_TV_MAX}u",
        f"#define ES_CAVE_VERSION      0x{CAVE_VERSION:08X}u",
        f"#define ES_CAVE_MAGIC        0x{ES_MAGIC:08X}u",
        "#define ES_TV_1_4000         0x00001C00u",
        "#define ES_TV_1_8000         0x00001D00u",
        "#define ES_TV_1_16000        0x00001E00u",
        "#define ES_TV_1_25000        0x00001EAAu",
        "",
        "typedef struct {",
        "    uint32_t pa;",
        "    uint32_t stock_word;",
        "    uint32_t patch_word;",
        "    uint32_t prev_word;",
        "    uint32_t next_word;",
        "} es_hook_site_t;",
        "",
        f"static const uint32_t ES_CAVE_WORDS[{CAVE_WORDS}] = {{",
    ]
    for i in range(0, CAVE_WORDS, 4):
        chunk = ", ".join(f"0x{words[i + j]:08X}u" for j in range(4))
        lines.append(f"    {chunk},")
    lines.append("};")
    lines.append("")
    lines.append(f"#define ES_HOOK_COUNT {len(site_rows)}u")
    lines.append("static const es_hook_site_t ES_HOOK_SITES[ES_HOOK_COUNT] = {")
    for name, pa, stock_w, patch_w, prev_w, next_w in site_rows:
        lines.append(
            f"    {{ 0x{pa:08X}u, 0x{stock_w:08X}u, 0x{patch_w:08X}u, 0x{prev_w:08X}u, 0x{next_w:08X}u }}, /* {name} */"
        )
    lines.append("};")
    lines.append("")
    lines.append("#endif /* CAVE_A7C_203_BYTES_H */")
    lines.append("")

    args.out.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Generated {args.out} ({len(site_rows)} sites verified, {CAVE_SIZE} B cave)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
