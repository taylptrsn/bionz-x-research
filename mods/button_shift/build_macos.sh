#!/bin/bash
# Build ButtonShift.mod (SMOD v2 + 7-row SMNU, pure BUS1 v3) on macOS (llvm@22 + lld@22).
# Usage: bash mods/button_shift/build_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/button-shift-build}"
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

MD=mods/button_shift
FLAGS=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
       -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
       -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
       -fno-vectorize -fno-slp-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
       -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${FLAGS[@]}" -c "$MD/button_shift.c" -o "$OUT/button_shift.o"
if "$READELF" -rW "$OUT/button_shift.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "button_shift.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none --defsym=_bs_bss_end=0 -T tools/native_camera/mlv2/mod_v2.ld "$OUT/button_shift.o" -o "$OUT/button_shift.elf"
CODE_END=$("$PY" - "$OUT/button_shift.elf" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tools.research.pack_mod import extract_elf_text
_, code, _ = extract_elf_text(Path(sys.argv[1]).read_bytes(), expected_code_addr=0)
print((len(code) + 7) & ~7)
PY
)
"$LD" --build-id=none --defsym=_bs_bss_end="$CODE_END" -T tools/native_camera/mlv2/mod_v2.ld "$OUT/button_shift.o" -o "$OUT/button_shift.elf"

if "$OBJDUMP" -d "$OUT/button_shift.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in button_shift.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/button_shift.elf" | grep -qE '\b(vadd|vsub|vmul|vdiv|vldr|vstr|vpush|vpop|vfp|neon)'; then
  echo "unexpected VFP/NEON instruction in button_shift.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/button_shift.elf" \
  --name "ButtonShift" \
  --on bs_on \
  --off bs_off \
  --bss 1024 \
  --submenu-bss-off 4 \
  --submenu-cfg bs_cfg \
  --bus \
  --submenu-item "Top REC Still:0:Stock REC|Pure Shift|Shift+TapREC|Latch MyDial|Tap FilmSim" \
  --submenu-item "Trash/C LV:0:Stock|Hold C (350ms)|Tap C LV" \
  --submenu-item "My Dial Func:0:ISO|Aperture|Shutter|Kelvin WB" \
  --submenu-item "My Dial Hold:0:3s|5s|10s|Latch|5s+Beep" \
  --submenu-item "EV Dial M-Fix:0:Stock|ISO|Aperture|Shutter|Kelvin WB" \
  --submenu-item "EV Bomb Guard:0:Soft-Hold 0|Warn Only" \
  --submenu-item "Wheel Lock:0:Off|Rear Wheel|Wheel+L/R" \
  --out "$OUT/ButtonShift.mod"

cp "$OUT/ButtonShift.mod" "$MD/ButtonShift.mod"
cp "$OUT/ButtonShift.mod" "mods/ilce_7c_203/ButtonShift.mod"
ls -la "$MD/ButtonShift.mod" "mods/ilce_7c_203/ButtonShift.mod"
