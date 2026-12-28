#!/bin/bash
# Build ArrivederciLive.mod (SMOD v2 + ACTION Live-View Preset Selector) for ILCE-6400.
# Usage:
#   bash mods/arri_isp/arrivederci/build_live_wsl.sh [OUT_DIR] [PRESETS_DIR]
set -euo pipefail
cd "$(dirname "$0")/../../.."
export PATH="$PWD/artifacts/toolchain/arm-linux-gnueabi/bin:$PATH"

OUT="${1:-artifacts/tests/arrivederci-live-build}"
PRESETS_DIR="${2:-artifacts/tests/arrivederci-live-presets}"
mkdir -p "$OUT"

if [[ ! -f "$PRESETS_DIR/arrivederci_live_data.h" ]]; then
  echo "Missing $PRESETS_DIR/arrivederci_live_data.h (run fit_presets.py first)" >&2
  exit 1
fi
cp "$PRESETS_DIR/arrivederci_live_data.h" "$OUT/arrivederci_live_data.h"

COMMON=(-mthumb -mcpu=cortex-a5 -mfloat-abi=softfp -mgeneral-regs-only -Os
        -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector
        -fomit-frame-pointer -Wall -Wextra -Werror -fpie -fvisibility=hidden -I"$OUT")

arm-linux-gnueabi-gcc "${COMMON[@]}" -c mods/arri_isp/arrivederci/arrivederci_live.c -o "$OUT/arri_live.o"
for o in "$OUT/arri_live.o"; do
  if arm-linux-gnueabi-readelf -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
    echo "$o has absolute or GOT relocations" >&2
    exit 1
  fi
done

arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/arri_live.o" -o "$OUT/arri_live.elf"
arm-linux-gnueabi-nm -n "$OUT/arri_live.elf" > "$OUT/arri_live.sym"

# Verify zero libgcc / external undefined symbols
if arm-linux-gnueabi-nm -u "$OUT/arri_live.elf" | grep -v "__smod_bss" | grep -q " U "; then
  echo "Unexpected undefined symbols:" >&2
  arm-linux-gnueabi-nm -u "$OUT/arri_live.elf" >&2
  exit 1
fi

# Verify zero VFP/NEON instructions in linked ELF
if arm-linux-gnueabi-objdump -d "$OUT/arri_live.elf" | grep -E "\b(vmov|vldr|vstr|vpush|vpop|vadd|vsub|vmul|vdiv|vcvt|vldm|vstm)\b"; then
  echo "Unexpected VFP/NEON instructions in arri_live.elf" >&2
  exit 1
fi

DATA_SYMS=(
  --data-symbol ARRI_NAMES
  --data-symbol ARRI_SWATCH
  --data-symbol ARRI_CAT_NAMES
  --data-symbol ARRI_CAT_START
  --data-symbol ARRI_CAT_COUNT
  --data-symbol ARRI_SUB_NAMES
  --data-symbol GAMMA_STOCK
  --data-symbol COLOR_STOCK
  --data-symbol COLOR_LEGACY_AERO
  --data-symbol GAMMA_LOOKS
  --data-symbol COLOR_LOOKS
  --data-symbol REFADR_LOOKS
)
if grep -q "SABIN_DCV_BAYER" "$OUT/arri_live.sym"; then
  DATA_SYMS+=(--data-symbol SABIN_DCV_BAYER --data-symbol SABIN_DCV_4K)
fi
if grep -q "SABIN_Y_TAP_1" "$OUT/arri_live.sym"; then
  DATA_SYMS+=(--data-symbol SABIN_Y_TAP_1 --data-symbol SABIN_Y_TAP_2)
fi

python3 -m tools.research.pack_mod_v2 \
  --elf "$OUT/arri_live.elf" \
  --name "Arrivederci" \
  --on arri_live_life \
  --off arri_live_life \
  --bss 192 \
  --action \
  "${DATA_SYMS[@]}" \
  --out "$OUT/ArrivederciLive.mod" | tee "$OUT/pack.json"

# Set SMOD_V2_FLAG_BUS (256) in SmodV2Header.flags and verify zero direct hooks
python3 - "$OUT/ArrivederciLive.mod" <<'PYEOF'
import struct, sys
from pathlib import Path

p = Path(sys.argv[1])
raw = bytearray(p.read_bytes())
flags = struct.unpack_from("<I", raw, 8)[0] | 256
struct.pack_into("<I", raw, 8, flags)
p.write_bytes(bytes(raw))
magic, ver, flg, _nm, csz, _fnv, bss, _on, _off, nh = struct.unpack_from("<III32s6I", raw)
assert magic == 0x444F4D53 and ver == 2 and (flg & 256) and nh == 0
print(f"Verified {p.name}: flags=0x{flg:x} has_bus=True hooks={nh} bss={bss} size={len(raw)} B")
PYEOF
