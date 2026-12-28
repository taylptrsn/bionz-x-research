#!/bin/bash
# Build LruBump.mod (SMOD v2 + SMNU, no RLC1, ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/lru_bump/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/lrubump-build}"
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

DIR=mods/lru_bump
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/lru_bump.c" -o "$OUT/lru_bump.o"
if "$READELF" -rW "$OUT/lru_bump.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "lru_bump.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/lru_bump.o" -o "$OUT/lru_bump.elf"
if "$OBJDUMP" -d "$OUT/lru_bump.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in lru_bump.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/lru_bump.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in lru_bump.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/lru_bump.elf" \
  --name "LRU Bump" \
  --on lb_on \
  --off lb_off \
  --bss 32 \
  --submenu-bss-off 0 \
  --submenu-cfg lb_cfg_changed \
  --submenu-item 'LRU Slots:0:16 (Default)|24|8 (Stock)' \
  --out "$OUT/LruBump.mod"

cp "$OUT/LruBump.mod" "$DIR/LruBump.mod"
ls -la "$DIR/LruBump.mod"
