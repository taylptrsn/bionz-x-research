#!/bin/bash
# Build FocusBracket.mod (SMOD v2 + RLC1 + BUS1 v3, ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/focus_bracket_a7c/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/focusbracket-build}"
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

DIR=mods/focus_bracket_a7c
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -Wno-unused-parameter -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/focus_bracket.c" -o "$OUT/focus_bracket.o"
if "$READELF" -rW "$OUT/focus_bracket.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "focus_bracket.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/focus_bracket.o" -o "$OUT/focus_bracket.elf"
if "$OBJDUMP" -d "$OUT/focus_bracket.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in focus_bracket.elf" >&2
  exit 1
fi
# -mgeneral-regs-only equivalent for clang: no FP/SIMD register allocation in mod code.
if "$OBJDUMP" -d "$OUT/focus_bracket.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in focus_bracket.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/focus_bracket.elf" \
  --name "Focus Bracket" \
  --on fb_on \
  --off fb_off \
  --bss 96 \
  --submenu-bss-off 0 \
  --submenu-cfg fb_cfg_changed \
  --reloc-layout "tools/native_camera/mlv2/reference_layout_ilce7c_203.txt" \
  --hook "0x06623e24:2de9f04f0d46f5498fb00446:fb_write_still_hook" \
  --submenu-item 'Mode:0:Landscape|Macro|Custom' \
  --submenu-item 'Step Width:2:1 (Narrow)|2|4 (Default)|6|8|10 (Wide)' \
  --submenu-item 'Shots:2:5|15|35|40|60|100' \
  --submenu-item 'Order:0:0 -> +|0 -> - -> +' \
  --submenu-item 'Exp Smooth:0:Off|On' \
  --submenu-item 'Interval:0:Shortest|1 s|2 s|3 s|5 s|10 s' \
  --out "$OUT/FocusBracket.mod"

cp "$OUT/FocusBracket.mod" "$DIR/FocusBracket.mod"
ls -la "$DIR/FocusBracket.mod"
