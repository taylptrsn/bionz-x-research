#!/usr/bin/env python3
"""Build and pack FilmSims3D.mod (SMOD v2 + ACTION + RLC1) for Sony A7 III (ILCE-7M3 FW 4.04)."""
import json
import pathlib
import re
import shutil
import subprocess
import sys
from elftools.elf.elffile import ELFFile

HERE = pathlib.Path(__file__).resolve().parent
OUT_DIR = HERE / "build"
BANNER_DIR = HERE.parent / "banner"   # shared a7_banner.h + font atlas

RE_PYTHON = __import__("os").environ.get("RE_PYTHON", __import__("sys").executable)
ZVP_BUILTINS = pathlib.Path(__import__("os").environ.get("ZVE10_PLUGIN", "../ZVE10-Plugin")) / "include/zvp_zplook_builtins.h"
BIONZ_ROOT = pathlib.Path(
    __import__("os").environ.get("BIONZ_ROOT", HERE.parents[3])   # repository root
)
MOD_LD = BIONZ_ROOT / "tools/native_camera/mlv2/mod_v2.ld"
REF_LAYOUT = BIONZ_ROOT / "tools/native_camera/mlv2/reference_layout_ilce7m3.txt"

HOOK_ADDR = "0x06b23f9c"   # push+0x14: chains behind RecipeLab's push+0 hook
HOOK_ORIG = "0128804601d0032836d12046"
BAD_RELOCS = {2, 24, 25, 26, 27, 21, 22, 38}

def run(cmd, cwd=None):
    print("+", " ".join(str(c) for c in cmd))
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout)
        print(r.stderr, file=sys.stderr)
        sys.exit(r.returncode)
    return r.stdout

def check_relocs(obj_path: pathlib.Path):
    with obj_path.open("rb") as f:
        elf = ELFFile(f)
        for sec in elf.iter_sections():
            if sec["sh_type"] == "SHT_REL":
                for rel in sec.iter_relocations():
                    rtype = rel["r_info_type"]
                    if rtype in BAD_RELOCS:
                        raise SystemExit(f"FAIL: forbidden relocation type {rtype} in {obj_path.name}")
    print(f"  Relocs OK: {obj_path.name}")

def extract_default_blob_header():
    out_h = HERE / "zvp_zplook_default_only.h"
    if out_h.exists():
        return
    src = ZVP_BUILTINS.read_text(encoding="utf-8")
    m = re.search(r"static const uint8_t g_zvp_zplook_default_blob\[(\d+)\]\s*=\s*\{([^}]+)\};", src)
    assert m, "Could not find g_zvp_zplook_default_blob in zvp_zplook_builtins.h"
    sz = int(m.group(1))
    body = m.group(2)
    out_h.write_text(
        f"#ifndef ZVP_ZPLOOK_DEFAULT_ONLY_H\n"
        f"#define ZVP_ZPLOOK_DEFAULT_ONLY_H\n"
        f"#include <stdint.h>\n"
        f"#define G_ZVP_ZPLOOK_DEFAULT_BLOB_SIZE {sz}u\n"
        f"__attribute__((visibility(\"hidden\")))\n"
        f"const uint8_t g_zvp_zplook_default_blob[{sz}] = {{{body}}};\n"
        f"#endif\n",
        encoding="utf-8",
    )
    print(f"Extracted {out_h.name} ({sz} B)")

def main():
    extract_default_blob_header()
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True)

    cc_flags = [
        RE_PYTHON, "-m", "ziglang", "cc",
        "-target", "thumb-linux-gnueabi",
        "-mthumb", "-mcpu=cortex_a5", "-mfloat-abi=softfp", "-mfpu=vfpv4-d16",
        "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wall", "-Wextra", "-Werror", "-fpie", "-fvisibility=hidden",
        f"-I{HERE}",
        f"-I{BANNER_DIR}",
    ]

    obj_c = OUT_DIR / "film_sims_3d.o"
    obj_s = OUT_DIR / "film_sims_3d_tramp.o"
    elf_out = OUT_DIR / "film_sims_3d.elf"
    mod_out = OUT_DIR / "FilmSims3D.mod"

    run(cc_flags + ["-c", str(HERE / "film_sims_3d.c"), "-o", str(obj_c)])
    run(cc_flags + ["-c", str(HERE / "film_sims_3d_trampoline.S"), "-o", str(obj_s)])
    check_relocs(obj_c)
    check_relocs(obj_s)

    run([
        RE_PYTHON, "-m", "ziglang", "ld.lld",
        "--build-id=none",
        "-T", str(MOD_LD),
        str(obj_c), str(obj_s),
        "-o", str(elf_out),
    ])

    pack_out = run([
        RE_PYTHON, "-m", "tools.research.pack_mod_v2",
        "--elf", str(elf_out),
        "--name", "Film Sims 3D",
        "--on", "fs3d_life",
        "--off", "fs3d_life",
        "--bss", "768",
        "--action",
        "--hook", f"{HOOK_ADDR}:{HOOK_ORIG}:fs3d_hook_entry",
        "--reloc-layout", str(REF_LAYOUT),
        "--data-symbol", "g_zvp_zplook_default_blob",
        "--data-symbol", "A7M3_COLOR_BLOB",
        "--out", str(mod_out),
    ], cwd=BIONZ_ROOT)

    meta = json.loads(pack_out)
    print(json.dumps(meta, indent=2))
    relocs = meta.get("reloc_words", [])
    libs = [r["lib"] for r in relocs]
    assert len(relocs) == 6 and libs.count("libObj.so") == 2 and libs.count("viewUnified2.so") == 4, \
        f"Unexpected relocs (want 2 libObj resume words + 4 viewUnified2 PP-read words): {relocs}"

    print(f"\nBuilt {mod_out} ({mod_out.stat().st_size} B)")

if __name__ == "__main__":
    main()
