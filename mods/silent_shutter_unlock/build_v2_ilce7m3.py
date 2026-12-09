#!/usr/bin/env python3
"""Build SilentShutterUnlock for ILCE-7M3 FW 4.04 (TARGET_ILCE7M3_404, E0871) as an SMOD v2 .mod.

Uses the Zig toolchain from PyPI (`pip install ziglang`) through `python -m ziglang`, like the other ILCE-7M3
builders (mods/ilce_7m3/color/*). Output is byte-reproducible for a given Zig version (checked with 0.17.1).

    python mods/silent_shutter_unlock/build_v2_ilce7m3.py [OUT_DIR]     (default: mods/silent_shutter_unlock/ilce_7m3)

The 7M3 variant keeps the ExcMgr bypass and the libObj strobe-OFF gate and writes no DefInh::sm_refTbl bits
(see the header of silent_shutter_unlock.c). Hook: libObj.so +0xb3f520 (ref VA 0x06dff520).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PY = os.environ.get("RE_PYTHON", sys.executable)
HOOK = "0x06dff520:2de9f04104464cf2460000af:silent_unlock_hook"
BAD_RELOCS = {2, 21, 22, 24, 25, 26, 27, 38, 43, 44, 47, 48}  # ABS32, GLOB_DAT, JUMP_SLOT, GOT*, PLT32, MOVW/MOVT
CFLAGS = [
    "-target", "thumb-linux-gnueabi", "-mthumb", "-mcpu=cortex_a5", "-mfloat-abi=soft",
    "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib", "-fno-stack-protector", "-fomit-frame-pointer",
    "-fno-unwind-tables", "-fno-asynchronous-unwind-tables", "-mno-unaligned-access",
    "-Wall", "-Wextra", "-Werror", "-fpie", "-fvisibility=hidden", "-DTARGET_ILCE7M3_404=1",
]


def run(cmd: list[str], cwd: Path | None = None) -> str:
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(r.returncode)
    return r.stdout


def check_relocs(obj: Path) -> None:
    with obj.open("rb") as f:
        for sec in ELFFile(f).iter_sections():
            if sec["sh_type"] == "SHT_REL":
                for rel in sec.iter_relocations():
                    if rel["r_info_type"] in BAD_RELOCS:
                        raise SystemExit(f"{obj.name}: non-PIC relocation type {rel['r_info_type']}")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "ilce_7m3"
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.TemporaryDirectory()
    work = Path(tmp.name)  # objects and ELF stay out of the tracked folder
    zcc = [PY, "-m", "ziglang", "cc", *CFLAGS]
    c_o, s_o, elf = work / "silent.o", work / "silent_tramp.o", work / "silent.elf"
    run(zcc + ["-c", HERE / "silent_shutter_unlock.c", "-o", c_o])
    run(zcc + ["-c", HERE / "silent_shutter_unlock_trampoline.S", "-o", s_o])
    check_relocs(c_o)
    check_relocs(s_o)
    # trampoline first: its literal pool stays apart from the C code (same order as build_v2_macos.sh)
    run([PY, "-m", "ziglang", "ld.lld", "--build-id=none", "-T", ROOT / "tools/native_camera/mlv2/mod_v2.ld",
         s_o, c_o, "-o", elf])
    mod = out / "SilentShutterUnlock.mod"
    meta = json.loads(run([
        PY, "-m", "tools.research.pack_mod_v2", "--elf", elf, "--name", "Silent Unlock",
        "--on", "silent_on", "--off", "silent_off", "--bss", "88", "--hook", HOOK,
        "--reloc-layout", ROOT / "tools/native_camera/mlv2/reference_layout_ilce7m3.txt", "--out", mod,
    ], cwd=ROOT))
    libs = sorted({r["lib"] for r in meta.get("reloc_words", [])})
    assert libs == ["libObj.so"] and len(meta["reloc_words"]) == 2, meta.get("reloc_words")
    b = mod.read_bytes()
    print(json.dumps(meta, indent=1))
    print(f"{mod}: {len(b)} B sha256 {hashlib.sha256(b).hexdigest()}")


if __name__ == "__main__":
    main()
