#!/bin/bash
# Build StillDetail.mod (SMOD v2 + SMNU, no RLC1, zero embedded table) on macOS (llvm@22 + lld@22).
# Usage: bash mods/still_detail/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/stilldetail-build}"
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

DIR=mods/still_detail
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/still_detail.c" -o "$OUT/still_detail.o"
if "$READELF" -rW "$OUT/still_detail.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "still_detail.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/still_detail.o" -o "$OUT/still_detail.elf"
if "$OBJDUMP" -d "$OUT/still_detail.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in still_detail.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/still_detail.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in still_detail.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/still_detail.elf" \
  --name "Still Detail" \
  --on sd_on \
  --off sd_off \
  --bss 32 \
  --submenu-bss-off 0 \
  --submenu-cfg sd_cfg_changed \
  --submenu-item 'Strength:0:Natural 75%|Soft 50%|Subtle 87.5%' \
  --out "$OUT/StillDetail.mod"

cp "$OUT/StillDetail.mod" "$DIR/StillDetail.mod"
ls -la "$DIR/StillDetail.mod"
