#!/bin/bash
# Build RAM-only USB PC Remote auto-switch helper (A1 + A2) for a7c_203 or ilce_7m3.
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

TARGET_DEFS=()
FPU_FLAGS=()
if [[ "$TARGET" == "ilce_7m3" ]]; then
    TARGET_DEFS=(-DUSB_PC_REMOTE_TARGET_ILCE7M3=1)
    FPU_FLAGS=(-mfpu=vfpv3-d16)
elif [[ "$TARGET" == "a6400" ]]; then
    TARGET_DEFS=(-DUSB_PC_REMOTE_TARGET_A6400=1)
    FPU_FLAGS=(-mfpu=vfpv3-d16)
fi

arm-linux-gnueabi-gcc -mthumb -mcpu=cortex-a5 "${FPU_FLAGS[@]}" -nostdlib -nostartfiles \
    -Wl,-Ttext=0 -Wl,--build-id=none "$D/usb_pc_remote_stub.S" -o "$OUT/usb_stub.elf"
arm-linux-gnueabi-objcopy -O binary "$OUT/usb_stub.elf" "$OUT/usb_stub.bin"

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
        "/home/taylptrsn/a7m3-404-unpacked/fw/firmware.tar_unpacked/0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so" \
        "artifacts/native/usb-debugger-e0401/libc.so.6"; do
        if [[ -f "$cand" ]]; then
            COMPACT_LIBC="$cand"
            break
        fi
    done
fi

if [[ -n "$COMPACT_LIBC" && -f "$COMPACT_LIBC" ]]; then
    arm-linux-gnueabi-gcc -std=gnu11 -O2 -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp "${FPU_FLAGS[@]}" \
        "${TARGET_DEFS[@]}" -nostdlib -fno-stack-protector \
        -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -U_TIME_BITS -D_TIME_BITS=32 \
        -U_FILE_OFFSET_BITS -D_FILE_OFFSET_BITS=32 \
        -I"$OUT" \
        -Wl,-e,_start,-z,defs,-z,max-page-size=4096,--dynamic-linker=/lib/ld-linux.so.3,--build-id=none,--hash-style=both \
        tools/native_camera/probe_start.S "$D/usb_pc_remote_a7c_203.c" \
        "$COMPACT_LIBC" -lgcc \
        -o "$OUT/usb_pc_remote_arm"
    arm-linux-gnueabi-strip -s "$OUT/usb_pc_remote_arm"
else
    arm-linux-gnueabi-gcc -static -O2 -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp "${FPU_FLAGS[@]}" \
        "${TARGET_DEFS[@]}" -I"$OUT" "$D/usb_pc_remote_a7c_203.c" -o "$OUT/usb_pc_remote_arm"
    arm-linux-gnueabi-strip -s "$OUT/usb_pc_remote_arm"
fi

if [[ "$TARGET" == "ilce_7m3" ]]; then
    for f in "$OUT/usb_stub.elf" "$OUT/usb_pc_remote_arm"; do
        dis=$(arm-linux-gnueabi-objdump -d --no-addresses --no-show-raw-insn "$f")
        if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\.i|vorr|veor|vadd\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\b' <<< "$dis"; then
            echo "NEON instruction in $f" >&2
            exit 1
        fi
    done
fi
ls -la "$OUT/usb_stub.bin" "$OUT/usb_pc_remote_arm"
