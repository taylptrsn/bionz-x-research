#!/bin/bash
# Build Arrivederci (SMOD v2) with the fitted Classic matrix on macOS. Usage:
#   build_v3_macos.sh OUTPUT_DIR (MATRIX_FIT_JSON | --from-v5-mod) [--target ilce_6400|ilce_6400a|ilce_7m3|ilce_7c_203|ilce_7rm4a]
set -euo pipefail
cd "$(dirname "$0")/../../.."
OUT=$1
FIT=$2
shift 2
TARGET="${MOD_TARGET:-ilce_6400}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --target=*) TARGET="${1#*=}"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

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

target_defs=()
data_flags=()
if [[ "$TARGET" == "ilce_6400a" ]]; then
  target_defs=(-DTARGET_ILCE6400A=1)
elif [[ "$TARGET" == "ilce_7m3" ]]; then
  target_defs=(-DTARGET_ILCE7M3=1 -mfpu=vfpv3-d16)
  data_flags=(--u16-gamma --no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_7c_203" || "$TARGET" == "a7c_203" ]]; then
  target_defs=(-DTARGET_A7C_203=1)
  data_flags=(--a7c-203 --no-sabin --no-refadr)
elif [[ "$TARGET" == "ilce_7rm4a" || "$TARGET" == "ilce_7rm4a_113" ]]; then
  target_defs=(-DTARGET_ILCE7RM4A_113=1)
  data_flags=(--no-sabin --no-refadr)
elif [[ "$TARGET" != "ilce_6400" ]]; then
  echo "Unsupported target: $TARGET" >&2; exit 2
fi

mkdir -p "$OUT"
PY=python3
if [[ -x "./venv/bin/python" ]]; then
  PY="./venv/bin/python"
fi

if [[ "$FIT" == "--from-v5-mod" ]]; then
  "$PY" mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" --from-v5-mod ${data_flags[@]+"${data_flags[@]}"}
else
  cp "$FIT" "$OUT/arrivederci-matrix-fit.json"
  "$PY" mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" "$OUT/arrivederci-matrix-fit.json" ${data_flags[@]+"${data_flags[@]}"}
fi

cp mods/arri_isp/arrivederci/arrivederci.c "$OUT/arrivederci.c"
"$CC" --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mfloat-abi=softfp -mno-movt \
  -Os -ffreestanding -fno-builtin -nostdlib -fno-stack-protector -fomit-frame-pointer \
  -fno-unwind-tables -fno-asynchronous-unwind-tables -Wall -Wextra -Werror \
  -fpie -fvisibility=hidden ${target_defs[@]+"${target_defs[@]}"} -I"$OUT" \
  -c "$OUT/arrivederci.c" -o "$OUT/arrivederci.o"

if "$READELF" -rW "$OUT/arrivederci.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32)"; then
  echo "absolute relocations: not position-independent" >&2; exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/arrivederci.o" -o "$OUT/arrivederci.elf"

if [[ "$TARGET" == "ilce_7m3" ]]; then
  dis=$("$OBJDUMP" -d --no-addresses --no-show-raw-insn "$OUT/arrivederci.elf")
  if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\\.i|vorr|veor|vadd\\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\\b' <<< "$dis"; then
    echo "NEON instruction in $OUT/arrivederci.elf" >&2; exit 1
  fi
fi

"$NM" -n "$OUT/arrivederci.elf" > "$OUT/arrivederci.sym"
"$PY" -m tools.research.pack_mod_v2 --elf "$OUT/arrivederci.elf" --name Arrivederci \
  --on arri_life --off arri_life --out "$OUT/Arrivederci.mod" | tee "$OUT/pack.json"
