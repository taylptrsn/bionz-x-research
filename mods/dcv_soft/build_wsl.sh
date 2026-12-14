#!/bin/bash
# Build DcvSoft.mod (SMOD v2, plain ON/OFF; optional TGT1 universal).
# The mod has no hooks: it rewrites /usr/sabin DCV tables only when their stock FNV-1a
# matches the expected image, so one TGT1 ORIL list gates it per body (same pattern as
# BitrateBoost). Prefer `python -m tools.build_mod dcv_soft --target universal --install`.
# Usage: build_wsl.sh OUTPUT_DIR [--target universal] [extra gcc -D flags, e.g. -DGAIN_NUM=3 -DGAIN_DEN=5 for a mutant whose tables do not match the expected hashes]
set -euo pipefail
cd "$(dirname "$0")/../.."

if ! command -v arm-linux-gnueabi-gcc >/dev/null 2>&1; then
  for cand in "$HOME/a6400-rea-tools/arm-gcc-15.2.0-prepush/bin" "$HOME/.local/bin"; do
    if [[ -x "$cand/arm-linux-gnueabi-gcc" ]]; then
      export PATH="$cand:$PATH"
      break
    fi
  done
fi

OUT=$1
shift
TARGET=""
if [[ "${1:-}" == "--target" ]]; then
  TARGET="$2"
  shift 2
fi
EXTRA=("$@")
mkdir -p "$OUT"
MD=mods/dcv_soft
common=(-mthumb -mcpu=cortex-a5 -mno-unaligned-access -mfpu=vfpv3-d16 -mfloat-abi=softfp -Os
        -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector -fomit-frame-pointer
        -fno-tree-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)
if [[ -d /usr/arm-linux-gnueabi/bin ]]; then
  common+=(-B/usr/arm-linux-gnueabi/bin)
fi
TGT_ARGS=()
if [[ "$TARGET" == "universal" ]]; then
  EXTRA=(-DDCV_UNIVERSAL=1 ${EXTRA[@]+"${EXTRA[@]}"})
  python3 - "$OUT/targets.json" <<'PYEOF'
import json, sys
from pathlib import Path
orils = [
    (0x644D3380, 0x000CEE64),
    (0x64560700, 0x000D7A20),
    (0x64588400, 0x000CA5C4),
    (0x64696C80, 0x000BCC34),
    (0x645B1A00, 0x000C8B1C),
    (0x644F1000, 0x000D0798),
]
targets = [{"oril_b8": b8, "oril_bc": bc, "hooks": [], "word_patches": []} for b8, bc in orils]
Path(sys.argv[1]).write_text(json.dumps({"bss_idx_off": 12, "targets": targets}, indent=2) + "\n")
PYEOF
  TGT_ARGS=(--targets-json "$OUT/targets.json")
elif [[ -n "$TARGET" ]]; then
  echo "Unsupported target: $TARGET (expected universal or none)" >&2
  exit 2
fi
arm-linux-gnueabi-gcc "${common[@]}" "${EXTRA[@]}" -c "$MD/dcv_soft.c" -o "$OUT/dcv_soft.o"
if arm-linux-gnueabi-readelf -rW "$OUT/dcv_soft.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "dcv_soft.o has absolute or GOT relocations; not position-independent" >&2
  exit 1
fi
arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/dcv_soft.o" -o "$OUT/dcv_soft.elf"
if arm-linux-gnueabi-objdump -d "$OUT/dcv_soft.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in dcv_soft.elf" >&2
  exit 1
fi
arm-linux-gnueabi-objdump -d "$OUT/dcv_soft.elf" > "$OUT/dcv_soft.dis"
arm-linux-gnueabi-nm -n "$OUT/dcv_soft.elf" > "$OUT/dcv_soft.sym"
python3 -m tools.research.pack_mod_v2 \
  --elf "$OUT/dcv_soft.elf" \
  --name "DCV Soft 50%" \
  --on dcv_on --off dcv_off \
  --bss 16 \
  "${TGT_ARGS[@]}" \
  --out "$OUT/DcvSoft.mod" | tee "$OUT/pack_dcv_soft.json"
sha256sum "$OUT/DcvSoft.mod"
