#!/bin/bash
# Build IsoMinSS.mod (SMOD v2 + 1-row SMNU, ZV-E10 + ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/iso_min_ss/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/isominss-build}"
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

MD=mods/iso_min_ss
"$CC" --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access \
  -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin -nostdlib \
  -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize -Wall -Wextra -Werror \
  -fpie -fvisibility=hidden -c "$MD/iso_min_ss.c" -o "$OUT/iso_min_ss.o"

if "$READELF" -rW "$OUT/iso_min_ss.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "absolute relocations: not position-independent" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/iso_min_ss.o" -o "$OUT/iso_min_ss.elf"
if "$OBJDUMP" -d "$OUT/iso_min_ss.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in iso_min_ss.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/iso_min_ss.elf" \
  --name "ISO Min SS" \
  --on min_ss_on \
  --off min_ss_off \
  --bss 64 \
  --submenu-bss-off 4 \
  --submenu-cfg min_ss_cfg \
  --submenu-item "Min Shutter:0:1/250 s|1/500 s|1/1000 s|1/8000 s|1/16000 s|1/25600 s" \
  --out "$OUT/IsoMinSS.mod"

cp "$OUT/IsoMinSS.mod" "$MD/IsoMinSS.mod"
cp "$OUT/IsoMinSS.mod" "mods/ilce_7c_203/IsoMinSS.mod"
ls -la "$MD/IsoMinSS.mod" "mods/ilce_7c_203/IsoMinSS.mod"
