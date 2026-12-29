#!/bin/bash
# Build StillsIQ.mod (SMOD v2 + SMNU, no RLC1, ALIGN(8), AUTO_ON=0) on macOS (llvm@22 + lld@22).
# Target: Sony ILCE-7C FW 2.03 only. SD filename: STILLSIQ.MOD.
# Usage: bash mods/stills_iq/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/stillsiq-build}"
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

DIR=mods/stills_iq
common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${common[@]}" -c "$DIR/stills_iq.c" -o "$OUT/stills_iq.o"
if "$READELF" -rW "$OUT/stills_iq.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "stills_iq.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/stills_iq.o" -o "$OUT/stills_iq.elf"
if "$OBJDUMP" -d "$OUT/stills_iq.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in stills_iq.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/stills_iq.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in stills_iq.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/stills_iq.elf" \
  --name "StillsIQ" \
  --on siq_on \
  --off siq_off \
  --excl-group 2 \
  --bss 128 \
  --submenu-bss-off 0 \
  --submenu-cfg siq_cfg_changed \
  --submenu-item 'DualGain:0:Auto (OPD)|Stock|Force HCG|Force LCG' \
  --submenu-item 'ETTR Margin:0:-0.5 EV|-1.0 EV|0.0 EV' \
  --submenu-item 'Still Detail:0:Stock|Natural 75%|Soft 50%|Subtle 87.5%' \
  --submenu-item 'ETTR HUD:0:On|Off' \
  --submenu-item 'Auto-ETTR:0:Off (HUD)|On (0.2% Sp)|On (0.5% Sp)|On (OPD)' \
  --out "$OUT/StillsIQ.mod"

cp "$OUT/StillsIQ.mod" "$DIR/StillsIQ.mod"
ls -la "$DIR/StillsIQ.mod"
