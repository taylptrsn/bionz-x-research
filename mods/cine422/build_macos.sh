#!/bin/bash
# Build Cine422.mod (SMOD v2 + SMNU submenu) on macOS.
# Usage: build_macos.sh OUTPUT_DIR [--target universal|ilce_6400|ilce_6400_8257|ilce_7c_203|ilce_7m3|ilce_7rm4a] [extra clang -D flags]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT=$1
shift
TARGET=ilce_6400
if [[ "${1:-}" == "--target" ]]; then TARGET=$2; shift 2; fi
EXTRA=("$@")
items=(--submenu-item "Video Mode:0:4K 10b 420|4K 10b 422 I|4K 8b 422|6K-1080 10b|Stock 420"
       --submenu-item "4K Bitrate:2:Stock 100M|150 Mbps|200 Mbps|240 Mbps"
       --submenu-item "GOP:0:Short no-B|Short|Stock"
       --submenu-item "Debayer:0:Soft 50%|Stock"
       --submenu-item "Movie NR:0:Off|Stock")
TGT_ARGS=()
if [[ "$TARGET" == "universal" ]]; then
  EXTRA=(-DCINE_UNIVERSAL=1 ${EXTRA[@]+"${EXTRA[@]}"})
elif [[ "$TARGET" == "ilce_6400_8257" ]]; then
  EXTRA=(-DTARGET_ILCE6400_8257=1 ${EXTRA[@]+"${EXTRA[@]}"})
elif [[ "$TARGET" == "ilce_7c_203" ]]; then
  EXTRA=(-DTARGET_ILCE7C_203=1 ${EXTRA[@]+"${EXTRA[@]}"})
elif [[ "$TARGET" == "ilce_7m3" ]]; then
  EXTRA=(-DTARGET_ILCE7M3=1 ${EXTRA[@]+"${EXTRA[@]}"})
  items=(--submenu-item "Video Mode:0:4K 422|HD 422 unc|Stock 420"
         --submenu-item "4K Bitrate:0:Stock 100M|150 Mbps|200 Mbps|240 Mbps"
         --submenu-item "GOP:0:Short no-B|Short|Stock"
         --submenu-item "Debayer:0:Soft 50%|Stock")
elif [[ "$TARGET" == "ilce_7rm4a" || "$TARGET" == "ilce_7rm4a_113" ]]; then
  EXTRA=(-DTARGET_ILCE7RM4A_113=1 ${EXTRA[@]+"${EXTRA[@]}"})
  items=(--submenu-item "Video Mode:0:4K 10b 420|4K 10b 422 I|4K 8b 422|Stock 420"
         --submenu-item "4K Bitrate:2:Stock 100M|150 Mbps|200 Mbps|240 Mbps"
         --submenu-item "GOP:0:Short no-B|Short|Stock"
         --submenu-item "Debayer:0:Soft 50%|Stock"
         --submenu-item "Movie NR:0:Off|Stock")
elif [[ "$TARGET" != "ilce_6400" ]]; then
  echo "Unsupported target: $TARGET" >&2; exit 2
fi

LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
READELF="$LLVM/llvm-readelf"
OBJDUMP="$LLVM/llvm-objdump"
NM="$LLVM/llvm-nm"
for tool in "$CC" "$LD" "$READELF" "$OBJDUMP" "$NM"; do
  [[ -x "$tool" ]] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

mkdir -p "$OUT"
MD=mods/cine422
common=(
  --target=thumbv7-linux-gnueabi
  -mthumb -mcpu=cortex-a5 -mno-unaligned-access -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os
  -ffreestanding -fno-builtin -nostdlib
  -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
  -Wall -Wextra -Werror -fpie -fvisibility=hidden
)

"$CC" "${common[@]}" ${EXTRA[@]+"${EXTRA[@]}"} -c "$MD/cine422.c" -o "$OUT/cine422.o"
if "$READELF" -rW "$OUT/cine422.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT|THM_MOVW_ABS_NC|THM_MOVT_ABS)"; then
  echo "cine422.o has absolute or GOT relocations; not position-independent" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/cine422.o" -o "$OUT/cine422.elf"
if "$OBJDUMP" -d "$OUT/cine422.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in cine422.elf" >&2
  exit 1
fi

"$OBJDUMP" -d "$OUT/cine422.elf" > "$OUT/cine422.dis"
"$NM" -n "$OUT/cine422.elf" > "$OUT/cine422.sym"

PY=./venv/bin/python
[[ -x "$PY" ]] || PY=python3
if [[ "$TARGET" == "universal" ]]; then
  "$PY" - "$OUT/targets.json" <<'PYEOF'
import json, sys
from pathlib import Path
orils = [
    (0x644F1000, 0x000D0798),
    (0x644D3380, 0x000CEE64),
    (0x64588400, 0x000CA5C4),
    (0x64696C80, 0x000BCC34),
    (0x645B1A00, 0x000C8B1C),
]
targets = [{"oril_b8": b8, "oril_bc": bc, "hooks": [], "word_patches": []} for b8, bc in orils]
Path(sys.argv[1]).write_text(json.dumps({"bss_idx_off": 40, "targets": targets}, indent=2) + "\n")
PYEOF
  TGT_ARGS=(--targets-json "$OUT/targets.json")
fi
"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/cine422.elf" \
  --name "Cine422" \
  --on cine_on --off cine_off \
  --bss 128 \
  --submenu-bss-off 4 \
  --submenu-cfg cine_cfg \
  "${items[@]}" \
  ${TGT_ARGS[@]+"${TGT_ARGS[@]}"} \
  --out "$OUT/Cine422.mod" | tee "$OUT/pack_cine422.json"
shasum -a 256 "$OUT/Cine422.mod"
