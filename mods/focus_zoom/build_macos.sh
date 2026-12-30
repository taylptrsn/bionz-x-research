#!/bin/bash
# Build FocusZoom.mod (SMOD v2 + 5-row SMNU, pure BUS1 v3) on macOS (Homebrew llvm@22 + lld@22).
# Usage: bash mods/focus_zoom/build_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/focus-zoom-build}"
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

PY="/Users/taylptrsn/bionz-x-research/venv/bin/python"
[[ -x "$PY" ]] || PY=python3

MD=mods/focus_zoom
FLAGS=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
       -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
       -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
       -fno-unwind-tables -fno-asynchronous-unwind-tables -Wall -Wextra -Werror
       -fpie -fvisibility=hidden)

"$CC" "${FLAGS[@]}" -c "$MD/focus_zoom.c" -o "$OUT/focus_zoom.o"
if "$READELF" -rW "$OUT/focus_zoom.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "focus_zoom.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none --defsym=_fz_bss_end=0 -T tools/native_camera/mlv2/mod_v2.ld "$OUT/focus_zoom.o" -o "$OUT/focus_zoom.elf"
CODE_END=$("$PY" - "$OUT/focus_zoom.elf" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tools.research.pack_mod import extract_elf_text
_, code, _ = extract_elf_text(Path(sys.argv[1]).read_bytes(), expected_code_addr=0)
print((len(code) + 7) & ~7)
PY
)
"$LD" --build-id=none --defsym=_fz_bss_end="$CODE_END" -T tools/native_camera/mlv2/mod_v2.ld "$OUT/focus_zoom.o" -o "$OUT/focus_zoom.elf"

if "$OBJDUMP" -d "$OUT/focus_zoom.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in focus_zoom.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/focus_zoom.elf" \
  --name "FocusZoom" \
  --on fz_on \
  --off fz_off \
  --bss 256 \
  --submenu-bss-off 4 \
  --submenu-cfg fz_cfg \
  --submenu-item "Trigger:0:Trash/C Tap|Top REC (Still)|AF-ON Dbl-Tap|Off" \
  --submenu-item "Zoom Mode:1:5.9x->11.7x->1x|5.9x <-> 1x|11.7x <-> 1x" \
  --submenu-item "Auto-Cancel:0:On S2 Release|On S1 Release|Off" \
  --submenu-item "Display Gate:0:LCD + EVF|EVF Only" \
  --submenu-item "Reset on MENU:0:On|Off" \
  --out "$OUT/FocusZoom.mod"

cp "$OUT/FocusZoom.mod" "$MD/FocusZoom.mod"
cp "$OUT/FocusZoom.mod" "mods/ilce_7c_203/FocusZoom.mod"
ls -la "$MD/FocusZoom.mod" "mods/ilce_7c_203/FocusZoom.mod"
