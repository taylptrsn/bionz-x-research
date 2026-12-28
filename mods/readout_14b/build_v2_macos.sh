#!/bin/bash
# Build Readout14b.mod (SMOD v2 + SMNU, no RLC1, ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/readout_14b/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/readout14b-build}"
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

DIR=mods/readout_14b
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/readout_14b.c" -o "$OUT/readout_14b.o"
if "$READELF" -rW "$OUT/readout_14b.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "readout_14b.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/readout_14b.o" -o "$OUT/readout_14b.elf"
if "$OBJDUMP" -d "$OUT/readout_14b.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in readout_14b.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/readout_14b.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in readout_14b.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/readout_14b.elf" \
  --name "Readout 14b" \
  --on r14_on \
  --off r14_off \
  --bss 16 \
  --submenu-bss-off 0 \
  --submenu-cfg r14_cfg_changed \
  --submenu-item 'Readout Mode:0:Force 1H2H (14b)|Auto (Stock)|Force 1H1H (12b)' \
  --out "$OUT/Readout14b.mod"

cp "$OUT/Readout14b.mod" "$DIR/Readout14b.mod"
ls -la "$DIR/Readout14b.mod"
