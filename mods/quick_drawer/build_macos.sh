#!/bin/bash
# Build QuickDrawer.mod (SMOD v2 + 6-row SMNU, pure BUS1 v3) on macOS (llvm@22 + lld@22).
# Usage: bash mods/quick_drawer/build_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/quick-drawer-build}"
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

MD=mods/quick_drawer
FLAGS=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
       -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
       -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
       -fno-vectorize -fno-slp-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
       -Wall -Wextra -Werror -fpie -fvisibility=hidden)

"$CC" "${FLAGS[@]}" -c "$MD/quick_drawer.c" -o "$OUT/quick_drawer.o"
if "$READELF" -rW "$OUT/quick_drawer.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "quick_drawer.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none --defsym=_qd_bss_end=0 -T tools/native_camera/mlv2/mod_v2.ld "$OUT/quick_drawer.o" -o "$OUT/quick_drawer.elf"
CODE_END=$("$PY" - "$OUT/quick_drawer.elf" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tools.research.pack_mod import extract_elf_text
_, code, _ = extract_elf_text(Path(sys.argv[1]).read_bytes(), expected_code_addr=0)
print((len(code) + 7) & ~7)
PY
)
"$LD" --build-id=none --defsym=_qd_bss_end="$CODE_END" -T tools/native_camera/mlv2/mod_v2.ld "$OUT/quick_drawer.o" -o "$OUT/quick_drawer.elf"

if "$OBJDUMP" -d "$OUT/quick_drawer.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in quick_drawer.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/quick_drawer.elf" \
  --name "QuickDrawer" \
  --on qd_on \
  --off qd_off \
  --bss 1024 \
  --submenu-bss-off 4 \
  --submenu-cfg qd_cfg \
  --bus \
  --submenu-item "Fn Double-Tap:2:Off|350ms|500ms|650ms" \
  --submenu-item "Bezel Swipe:0:Auto 3-Pose|Right Only|Off" \
  --submenu-item "Glove Hold C:0:Off|500ms" \
  --submenu-item "3-Domain Split:0:Off|Still/Mv/SQ" \
  --submenu-item "Auto-Close:0:Actions|Always|Manual" \
  --submenu-item "Default Page:0:Page 1|Last Page" \
  --out "$OUT/QuickDrawer.mod"

cp "$OUT/QuickDrawer.mod" "$MD/QuickDrawer.mod"
cp "$OUT/QuickDrawer.mod" "mods/ilce_7c_203/QuickDrawer.mod"
ls -la "$MD/QuickDrawer.mod" "mods/ilce_7c_203/QuickDrawer.mod"
