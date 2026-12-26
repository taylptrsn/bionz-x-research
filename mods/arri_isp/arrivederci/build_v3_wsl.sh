#!/bin/bash
# Build Arrivederci (SMOD v2) with the fitted Classic or v6 Phantom G4 data. Usage:
#   build_v3_wsl.sh NEW_OUTPUT_DIR (MATRIX_FIT_JSON | --from-v5-mod | --fit-v6 FIT_V6_JSON) [--sabin-dir DIR] [--target ilce_6400|ilce_6400_8257|ilce_6400a|ilce_7m3|ilce_7c_203|ilce_7rm4a]
# MATRIX_FIT_JSON comes from fit_matrix.py; FIT_V6_JSON comes from fit_phantom_g4.py.
set -euo pipefail
cd "$(dirname "$0")/../../.."
OUT=$1
FIT=$2
shift 2
FIT_V6_JSON=""
if [[ "$FIT" == "--fit-v6" ]]; then
  FIT_V6_JSON="$1"
  shift 1
fi
TARGET="${MOD_TARGET:-ilce_6400}"
SABIN_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --target=*) TARGET="${1#*=}"; shift ;;
    --sabin-dir) SABIN_DIR="$2"; shift 2 ;;
    --sabin-dir=*) SABIN_DIR="${1#*=}"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
target_defs=()
data_flags=()
if [[ "$TARGET" == "ilce_6400a" ]]; then
  target_defs=(-DTARGET_ILCE6400A=1)
elif [[ "$TARGET" == "ilce_6400_8257" ]]; then
  # Curve only: no B8 (COLOR_PA unset), no sabin mounts, no REFADR/CC tuning write (README).
  target_defs=(-DTARGET_A6400_8257=1)
  data_flags=(--target a6400_8257 --no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_7m3" ]]; then
  target_defs=(-DTARGET_ILCE7M3=1 -mfpu=vfpv3-d16)
  data_flags=(--u16-gamma --no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_7c_203" || "$TARGET" == "a7c_203" ]]; then
  target_defs=(-DTARGET_A7C_203=1)
  data_flags=(--a7c-203 --no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_7rm4a" || "$TARGET" == "ilce_7rm4a_113" ]]; then
  target_defs=(-DTARGET_ILCE7RM4A_113=1)
  data_flags=(--no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_6100" || "$TARGET" == "a6100" ]]; then
  target_defs=(-DTARGET_A6100=1)
  data_flags=(--no-sabin --no-refadr)
elif [[ "$TARGET" != "ilce_6400" ]]; then
  echo "Unsupported target: $TARGET" >&2; exit 2
fi
mkdir -p "$OUT"
if [[ "$FIT" == "--from-v5-mod" ]]; then
  python3 mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" --from-v5-mod ${data_flags[@]+"${data_flags[@]}"}
elif [[ "$FIT" == "--fit-v6" ]]; then
  sabin_args=()
  if [[ -n "$SABIN_DIR" ]]; then
    sabin_args=(--sabin-dir "$SABIN_DIR")
  fi
  python3 mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" --fit-v6 "$FIT_V6_JSON" ${sabin_args[@]+"${sabin_args[@]}"} ${data_flags[@]+"${data_flags[@]}"}
else
  cp "$FIT" "$OUT/arrivederci-matrix-fit.json"
  python3 mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" "$OUT/arrivederci-matrix-fit.json" ${data_flags[@]+"${data_flags[@]}"}
fi
# Compile a copy beside the generated header: `#include "arrivederci_data.h"` searches the source
# file's own directory first, so compiling it in place would pick up the tracked v5 header.
cp mods/arri_isp/arrivederci/arrivederci.c "$OUT/arrivederci.c"
arm-linux-gnueabi-gcc -mthumb -mcpu=cortex-a5 -mfloat-abi=softfp -Os -ffreestanding -fno-builtin \
  -nostdlib -nostartfiles -fno-stack-protector -fomit-frame-pointer -Wall -Wextra -Werror \
  -fpie -fvisibility=hidden "${target_defs[@]}" -I"$OUT" -c "$OUT/arrivederci.c" -o "$OUT/arrivederci.o"
if arm-linux-gnueabi-readelf -rW "$OUT/arrivederci.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32)"; then
  echo "absolute relocations: not position-independent" >&2; exit 1
fi
arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/arrivederci.o" -o "$OUT/arrivederci.elf"
arm-linux-gnueabi-nm -n "$OUT/arrivederci.elf" > "$OUT/arrivederci.sym"
python3 -m tools.research.pack_mod_v2 --elf "$OUT/arrivederci.elf" --name Arrivederci \
  --on arri_life --off arri_life --excl-group 1 --out "$OUT/Arrivederci.mod" | tee "$OUT/pack.json"
