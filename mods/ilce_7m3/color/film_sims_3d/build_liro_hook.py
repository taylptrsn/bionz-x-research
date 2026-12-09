#!/usr/bin/env python3
"""Build A7 III 4.04 LIRO 3D LUT hook binary (a7m3_color_hook.bin) and emit a7m3_color_blob.h."""
import pathlib
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
OUT_DIR = HERE / "build_liro"
RE_PYTHON = __import__("os").environ.get("RE_PYTHON", __import__("sys").executable)
ZVP_HOOK_C = HERE / "zvp_color_hook.c"  # local copy (stock restore, 2026-12-08); upstream: ZVE10-Plugin/liro

def run(cmd):
    print("+", " ".join(str(c) for c in cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout)
        print(r.stderr, file=sys.stderr)
        sys.exit(r.returncode)

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    obj = OUT_DIR / "a7m3_color_hook.o"
    elf = OUT_DIR / "a7m3_color_hook.elf"
    raw = OUT_DIR / "a7m3_color_hook.bin"

    run([
        RE_PYTHON, "-m", "ziglang", "cc",
        "-target", "thumb-linux-gnueabi",
        "-mthumb", "-mcpu=cortex_a5", "-mfloat-abi=softfp", "-mfpu=vfpv4-d16",
        "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wall", "-Wextra",
        f"-I{HERE}",
        "-c", str(ZVP_HOOK_C), "-o", str(obj),
    ])

    run([
        RE_PYTHON, "-m", "ziglang", "ld.lld",
        "--build-id=none",
        "-T", str(HERE / "a7m3_color.ld"),
        str(obj), "-o", str(elf),
    ])

    run([
        RE_PYTHON, "-m", "ziglang", "objcopy",
        "-O", "binary", str(elf), str(raw),
    ])

    blob = raw.read_bytes()
    assert len(blob) <= 0x4000, f"LIRO hook too large: {len(blob)} B"
    hdr_magic, proto_ver, code_vma, shm_vma, _, sync_fn = struct.unpack_from("<6I", blob, 0)
    assert hdr_magic == 0x5A504348, f"Bad hdr_magic {hdr_magic:#x}"
    assert code_vma == 0x64864000, f"Bad code_vma {code_vma:#x}"
    assert shm_vma == 0x64860000, f"Bad shm_vma {shm_vma:#x}"
    cap_thunks = struct.unpack_from("<7I", blob, 24)
    live_thunks = struct.unpack_from("<17I", blob, 24 + 28)
    print(f"LIRO Hook OK: {len(blob)} B, code_vma={code_vma:#x}, shm_vma={shm_vma:#x}, sync_fn={sync_fn:#x}")
    print(f"  cap_thunks[0..6]  = {[hex(x) for x in cap_thunks]}")
    print(f"  live_thunks[0..2] = {[hex(x) for x in live_thunks[:3]]} ...")

    # Emit C header
    lines = [
        "/* Auto-generated A7 III 4.04 LIRO 4-channel 3D LUT hook binary (VMA 0x64764000). */",
        "#ifndef A7M3_COLOR_BLOB_H",
        "#define A7M3_COLOR_BLOB_H",
        "#include <stdint.h>",
        f"#define A7M3_COLOR_BLOB_SIZE {len(blob)}u",
        f"__attribute__((visibility(\"hidden\")))\nconst uint8_t A7M3_COLOR_BLOB[{len(blob)}] = {{",
    ]
    for i in range(0, len(blob), 16):
        chunk = ", ".join(f"0x{b:02x}" for b in blob[i:i+16])
        lines.append(f"    {chunk},")
    lines.append("};")
    lines.append("#endif /* A7M3_COLOR_BLOB_H */")
    (HERE / "a7m3_color_blob.h").write_text("\n".join(lines) + "\n")
    print(f"Wrote {HERE / 'a7m3_color_blob.h'}")

if __name__ == "__main__":
    main()
