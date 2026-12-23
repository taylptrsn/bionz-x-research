#!/bin/bash
# Build RAM-only USB PC Remote auto-switch helper (A1 + A2) on macOS (llvm@22) for a7c_203, ilce_7m3, or a6400.
set -euo pipefail
cd "$(dirname "$0")/../.."
TARGET=a7c_203
OUT=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --target) TARGET="$2"; shift 2 ;;
        --target=*) TARGET="${1#*=}"; shift ;;
        *) OUT="$1"; shift ;;
    esac
done
if [[ "$TARGET" == "a7m3" || "$TARGET" == "a7m3_404" ]]; then TARGET="ilce_7m3"; fi
if [[ "$TARGET" == "ilce_6400" || "$TARGET" == "a6400_8257" ]]; then TARGET="a6400"; fi
if [[ -z "$OUT" ]]; then
    if [[ "$TARGET" == "ilce_7m3" ]]; then
        OUT=artifacts/tests/usb_pc_remote_ilce_7m3
    elif [[ "$TARGET" == "a6400" ]]; then
        OUT=artifacts/tests/usb_pc_remote_a6400
    else
        OUT=artifacts/tests/usb_pc_remote_a7c_203
    fi
fi
mkdir -p "$OUT"
D=mods/usb_pc_remote

LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
OBJCOPY="$LLVM/llvm-objcopy"
OBJDUMP="$LLVM/llvm-objdump"

for tool in "$CC" "$LD" "$OBJCOPY" "$OBJDUMP"; do
    [ -x "$tool" ] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

TARGET_DEFS=()
FPU_FLAGS=(-mfpu=vfpv3-d16)
if [[ "$TARGET" == "ilce_7m3" ]]; then
    TARGET_DEFS=(-DUSB_PC_REMOTE_TARGET_ILCE7M3=1)
elif [[ "$TARGET" == "a6400" ]]; then
    TARGET_DEFS=(-DUSB_PC_REMOTE_TARGET_A6400=1)
fi

"$CC" --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 "${FPU_FLAGS[@]}" -nostdlib -static \
    -Wl,--image-base=0 -Wl,-Ttext=0 -Wl,--build-id=none --ld-path="$LD" "$D/usb_pc_remote_stub.S" -o "$OUT/usb_stub.elf"
"$OBJCOPY" -O binary -j .text "$OUT/usb_stub.elf" "$OUT/usb_stub.bin"

python3 - "$OUT/usb_stub.bin" "$OUT/usb_pc_remote_stub.h" << 'PY'
import sys, pathlib
raw = pathlib.Path(sys.argv[1]).read_bytes()
lines = [f"static const unsigned char usb_stub_bytes[{len(raw)}] = {{"]
for i in range(0, len(raw), 12):
    lines.append("    " + ", ".join(f"0x{b:02x}" for b in raw[i:i+12]) + ",")
lines.append("};")
pathlib.Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

COMPACT_LIBC="${MLV2_COMPACT_LIBC:-}"
if [[ -z "$COMPACT_LIBC" ]]; then
    for cand in \
        "firmware/extracted_a7c_203/firmware.tar_unpacked/0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so" \
        "firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so" \
        "firmware/extracted_a7m3_404/firmware.tar_unpacked/0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so" \
        "artifacts/native/usb-debugger-e0401/libc.so.6"; do
        if [[ -f "$cand" ]]; then
            COMPACT_LIBC="$cand"
            break
        fi
    done
fi

INC_FLAGS=()
if [[ -n "${MLV2_SYSROOT_INC:-}" && -d "$MLV2_SYSROOT_INC" ]]; then
    INC_FLAGS+=(-isystem "$MLV2_SYSROOT_INC")
elif command -v zig >/dev/null 2>&1; then
    ZIG_LIB_DIR=$(zig env | sed -n 's/.*\.lib_dir = "\([^"]*\)".*/\1/p' | head -n 1)
    if [[ -n "$ZIG_LIB_DIR" && -d "$ZIG_LIB_DIR/libc/include/arm-linux-gnu" ]]; then
        INC_FLAGS+=(
            -isystem "$ZIG_LIB_DIR/libc/include/arm-linux-gnu"
            -isystem "$ZIG_LIB_DIR/libc/include/generic-glibc"
            -isystem "$ZIG_LIB_DIR/libc/include/arm-linux-any"
            -isystem "$ZIG_LIB_DIR/libc/include/any-linux-any"
        )
    fi
fi

if [[ -n "$COMPACT_LIBC" && -f "$COMPACT_LIBC" ]]; then
    "$CC" --target=armv7a-linux-gnueabi -std=gnu11 -O2 -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp "${FPU_FLAGS[@]}" \
        ${TARGET_DEFS[@]+"${TARGET_DEFS[@]}"} -nostdlib -fno-stack-protector \
        -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -U_TIME_BITS -D_TIME_BITS=32 \
        -U_FILE_OFFSET_BITS -D_FILE_OFFSET_BITS=32 \
        ${INC_FLAGS[@]+"${INC_FLAGS[@]}"} \
        -I"$OUT" --ld-path="$LD" \
        -Wl,-e,_start,-z,defs,-z,max-page-size=4096,--dynamic-linker=/lib/ld-linux.so.3,--build-id=none,--hash-style=both \
        tools/native_camera/probe_start.S "$D/usb_pc_remote_a7c_203.c" \
        "$COMPACT_LIBC" \
        -o "$OUT/usb_pc_remote_arm"
    "$LLVM/llvm-strip" -s "$OUT/usb_pc_remote_arm"
else
    echo "MLV2_COMPACT_LIBC not found; set MLV2_COMPACT_LIBC to libc-2.11.2.so for macOS cross-link" >&2
    exit 1
fi

if [[ "$TARGET" == "ilce_7m3" ]]; then
    for f in "$OUT/usb_stub.elf" "$OUT/usb_pc_remote_arm"; do
        dis=$("$OBJDUMP" -d --no-show-raw-insn "$f")
        if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\.i|vorr|veor|vadd\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\b' <<< "$dis"; then
            echo "NEON instruction in $f" >&2
            exit 1
        fi
    done
fi
ls -la "$OUT/usb_stub.bin" "$OUT/usb_pc_remote_arm"
