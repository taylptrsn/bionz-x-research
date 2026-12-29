#!/bin/bash
# Build CineHUD.mod (SMOD v2 + 8-row SMNU, pure BUS1 v3) on macOS (Homebrew llvm@22 + lld@22).
# Usage: bash mods/cine_hud/build_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/cine-hud-build}"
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

MD=mods/cine_hud
FLAGS=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
       -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
       -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
       -fno-slp-vectorize -mllvm -arm-load-store-opt=false
       -fno-unwind-tables -fno-asynchronous-unwind-tables -Wall -Wextra -Werror
       -fpie -fvisibility=hidden)

"$CC" "${FLAGS[@]}" -c "$MD/cine_hud.c" -o "$OUT/cine_hud.o"
if "$READELF" -rW "$OUT/cine_hud.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "cine_hud.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none --defsym=_ch_bss_end=0 -T tools/native_camera/mlv2/mod_v2.ld "$OUT/cine_hud.o" -o "$OUT/cine_hud.elf"
# Re-link with _ch_bss_end set to exact aligned code_size emitted by pack_mod_v2
CODE_END=$("$PY" - "$OUT/cine_hud.elf" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tools.research.pack_mod import extract_elf_text
_, code, _ = extract_elf_text(Path(sys.argv[1]).read_bytes(), expected_code_addr=0)
print((len(code) + 7) & ~7)
PY
)
"$LD" --build-id=none --defsym=_ch_bss_end="$CODE_END" -T tools/native_camera/mlv2/mod_v2.ld "$OUT/cine_hud.o" -o "$OUT/cine_hud.elf"

if "$OBJDUMP" -d "$OUT/cine_hud.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in cine_hud.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/cine_hud.elf" | grep -qE '\b(vldr|vstr|vmov|vadd|vsub|vmul|vdiv|vpush|vpop|vld1|vst1|vadd\.|vmul\.)'; then
  echo "unexpected VFP/NEON instruction in cine_hud.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/cine_hud.elf" \
  --name "CineHUD" \
  --on ch_on \
  --off ch_off \
  --bss 1024 \
  --submenu-bss-off 4 \
  --submenu-cfg ch_cfg \
  --submenu-item "Framelines:0:Off|16:9|9:16|Dual 16:9+9:16|2.39:1|4:3+1:1" \
  --submenu-item "Guide Style:0:White 1px|White 2px|Yellow|Matte 50%|Matte 75%" \
  --submenu-item "REC Tally:1:Off|Red Frame|Red+Blink" \
  --submenu-item "HudDock Z3:1:Off|Auto|Auto+FLK|Full+FLK" \
  --submenu-item "Exposure Z4:0:Off|11-Col WFM|Mini 9x11 FC|Sparse FC|ETTR|Spot IRE" \
  --submenu-item "Wake & Port.:0:Off|Wake Card|Portrait|Wake+Portrait" \
  --submenu-item "OSD Theme:0:Stock|High-Con|Astro Red" \
  --submenu-item "Telemetry Z3:0:Off|Batt+Temp|Card-Min|All" \
  --out "$OUT/CineHUD.mod"

cp "$OUT/CineHUD.mod" "$MD/CineHUD.mod"
cp "$OUT/CineHUD.mod" "mods/ilce_7c_203/CineHUD.mod"
ls -la "$MD/CineHUD.mod" "mods/ilce_7c_203/CineHUD.mod"
