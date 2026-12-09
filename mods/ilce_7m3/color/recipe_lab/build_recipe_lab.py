#!/usr/bin/env python3
"""Build and pack RecipeLab.mod (SMOD v2 + ACTION + RLC1) for Sony A7 III (ILCE-7M3 FW 4.04)."""
import json
import pathlib
import shutil
import subprocess
import sys
from elftools.elf.elffile import ELFFile

HERE = pathlib.Path(__file__).resolve().parent
OUT_DIR = HERE / "build"
BANNER_DIR = HERE.parent / "banner"   # shared a7_banner.h + font atlas

RE_PYTHON = __import__("os").environ.get("RE_PYTHON", __import__("sys").executable)
BIONZ_ROOT = pathlib.Path(
    __import__("os").environ.get("BIONZ_ROOT", HERE.parents[3])   # repository root
)
MOD_LD = BIONZ_ROOT / "tools/native_camera/mlv2/mod_v2.ld"
REF_LAYOUT = BIONZ_ROOT / "tools/native_camera/mlv2/reference_layout_ilce7m3.txt"

HOOK_ADDR = "0x06b23f88"
HOOK_ORIG = "2de9f04184b0044602af0846"

BAD_RELOCS = {2, 24, 25, 26, 27, 21, 22, 38}  # ABS32, GOTOFF32, GOTPC, GOT32, PLT32, GLOB_DAT, JUMP_SLOT, TARGET1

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

def main():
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

    obj_c = OUT_DIR / "recipe_lab.o"
    obj_s = OUT_DIR / "recipe_lab_tramp.o"
    elf_out = OUT_DIR / "recipe_lab.elf"
    mod_out = OUT_DIR / "RecipeLab.mod"

    run(cc_flags + ["-c", str(HERE / "recipe_lab.c"), "-o", str(obj_c)])
    run(cc_flags + ["-c", str(HERE / "recipe_lab_trampoline.S"), "-o", str(obj_s)])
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
        "--name", "Recipe Lab",
        "--on", "rl_life",
        "--off", "rl_life",
        "--bss", "768",
        "--action",
        "--hook", f"{HOOK_ADDR}:{HOOK_ORIG}:rl_event_push",
        "--reloc-layout", str(REF_LAYOUT),
        "--out", str(mod_out),
    ], cwd=BIONZ_ROOT)

    meta = json.loads(pack_out)
    print(json.dumps(meta, indent=2))
    relocs = meta.get("reloc_words", [])
    assert len(relocs) == 12, f"Expected 12 relocated words (1 libObj + 11 viewUnified2), got {len(relocs)}: {relocs}"

    print(f"\nBuilt {mod_out} ({mod_out.stat().st_size} B)")

if __name__ == "__main__":
    main()
