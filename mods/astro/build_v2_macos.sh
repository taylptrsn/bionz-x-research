#!/bin/bash
# Build Astro.mod (SMOD v2 + SMNU + EXC1, no RLC1, ALIGN(8), AUTO_ON=0) on macOS (llvm@22 + lld@22).
# Target: Sony ILCE-7C FW 2.03 only. SD filename: ASTRO.MOD.
# Usage: bash mods/astro/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/astro-build}"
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

DIR=mods/astro
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/astro.c" -o "$OUT/astro.o"
if "$READELF" -rW "$OUT/astro.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "astro.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/astro.o" -o "$OUT/astro.elf"
if "$OBJDUMP" -d "$OUT/astro.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in astro.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/astro.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in astro.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/astro.elf" \
  --name "Astro" \
  --on ast_on \
  --off ast_off \
  --excl-group 2 \
  --bss 96 \
  --submenu-bss-off 0 \
  --submenu-cfg ast_cfg_changed \
  --submenu-item 'Star-Eater:0:Bypass|Stock' \
  --submenu-item 'Astro Gain:0:Force HCG|Stock|Force LCG' \
  --submenu-item 'Bulb 14-bit:0:Stock|Force 1H2H' \
  --submenu-item 'Night HUD:0:Red Pill|Dim Red Tint|Off' \
  --submenu-item 'Thermal Log:0:On|Off' \
  --out "$OUT/Astro.mod"

cp "$OUT/Astro.mod" "$DIR/Astro.mod"
ls -la "$DIR/Astro.mod"
