#!/bin/bash
# Build Arrivederci (full) for ILCE-7M3 4.04: gamma (record 31) + colour matrix through the cc_out kit.
# Toolchain: ziglang (pip) in the given Python. Usage: build_macos.sh OUTPUT_DIR [PYTHON]
set -euo pipefail
HERE=$(cd "$(dirname "$0")"; pwd)
ROOT=$(cd "$HERE/../../../.."; pwd)
OUT=$(mkdir -p "$1"; cd "$1"; pwd)
PY=${2:-python3}
cd "$ROOT"

"$PY" "$HERE/build_hook.py"
"$PY" mods/arri_isp/arrivederci/make_data.py "$OUT/arrivederci_data.h" --from-v5-mod --u16-gamma --no-sabin --no-refadr
cp mods/arri_isp/arrivederci/arrivederci.c "$HERE/arri_cc_kit.h" "$HERE/arri_shm.h" "$HERE/arri_hook_blob.h" "$OUT/"

"$PY" -m ziglang cc -target thumb-linux-gnueabi -mthumb -mcpu=cortex_a5 -mfloat-abi=softfp -mfpu=vfpv3-d16 \
  -Os -ffreestanding -fno-builtin -nostdlib -fno-stack-protector -fomit-frame-pointer \
  -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-jump-tables -Wall -Wextra -Werror \
  -fpie -fvisibility=hidden -DTARGET_ILCE7M3=1 -DARRI_CC_KIT=1 -I"$OUT" \
  -c "$OUT/arrivederci.c" -o "$OUT/arrivederci.o"

if "$PY" -m ziglang readelf -rW "$OUT/arrivederci.o" 2>/dev/null | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "absolute or GOT relocations: not position-independent" >&2; exit 1
fi
"$PY" -m ziglang ld.lld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/arrivederci.o" -o "$OUT/arrivederci.elf"
"$PY" -m ziglang objdump -d --no-addresses --no-show-raw-insn "$OUT/arrivederci.elf" > "$OUT/arrivederci.dis" 2>/dev/null || true
if grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>" "$OUT/arrivederci.dis"; then
  echo "unexpected runtime helper" >&2; exit 1
fi
if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\\.i|vorr|veor|vadd\\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\\b' "$OUT/arrivederci.dis"; then
  echo "NEON instruction" >&2; exit 1
fi
"$PY" -m tools.research.pack_mod_v2 --elf "$OUT/arrivederci.elf" --name Arrivederci \
  --on arri_life --off arri_life --out "$OUT/Arrivederci.mod" | tee "$OUT/pack.json"
shasum -a 256 "$OUT/Arrivederci.mod"
