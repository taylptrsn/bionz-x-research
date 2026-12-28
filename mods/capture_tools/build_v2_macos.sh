#!/bin/bash
# Build CaptureTools.mod (SMOD v2 + BUS1 v3, ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/capture_tools/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/capturetools-build}"
mkdir -p "$OUT"
LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
READELF="$LLVM/llvm-readelf"
OBJDUMP="$LLVM/llvm-objdump"
for tool in "$CC" "$LD" "$READELF" "$OBJDUMP"; do
  [[ -x "$tool" ]] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

PY=python3
[[ -x "./venv/bin/python" ]] && PY="./venv/bin/python"

DIR=mods/capture_tools
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -Wno-unused-parameter -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/capture_tools.c" -o "$OUT/capture_tools.o"
if "$READELF" -rW "$OUT/capture_tools.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "capture_tools.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/capture_tools.o" -o "$OUT/capture_tools.elf"
if "$OBJDUMP" -d "$OUT/capture_tools.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in capture_tools.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/capture_tools.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in capture_tools.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/capture_tools.elf" \
  --name "Capture Tools" \
  --on ct_on \
  --off ct_off \
  --bss 84 \
  --submenu-bss-off 0 \
  --submenu-cfg ct_cfg_changed \
  --reloc-layout "tools/native_camera/mlv2/reference_layout_ilce7c_203.txt" \
  --submenu-item 'Mode:0:Off|Bulb Timer|Interval' \
  --submenu-item 'Bulb Time:1:10 s|30 s|1 min|2 min|5 min|10 min' \
  --submenu-item 'Interval:2:1 s|2 s|5 s|10 s|30 s|60 s' \
  --submenu-item 'Shots:0:5|10|25|50|100|Cont' \
  --out "$OUT/CaptureTools.mod"

cp "$OUT/CaptureTools.mod" "$DIR/CaptureTools.mod"
ls -la "$DIR/CaptureTools.mod"
