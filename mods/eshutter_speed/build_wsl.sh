#!/bin/bash
# Build EShutterSpeed.mod (SMOD v2 + 8-row SMNU submenu) for ILCE-7C FW 2.03 (a7c_203).
# Usage: build_wsl.sh OUTPUT_DIR [--install]
# Toolchain: clang + ld.lld for armv7a-linux-gnueabi (LLVM 22 or PATH).
set -euo pipefail
cd "$(dirname "$0")/../.."

for d in /opt/homebrew/opt/llvm@22/bin /opt/homebrew/opt/lld@22/bin; do
  if [[ -d "$d" ]]; then export PATH="$PATH:$d"; fi
done
CLANG=${CLANG:-clang}
LD_LLD=${LD_LLD:-ld.lld}
OBJCOPY=${OBJCOPY:-llvm-objcopy}
OBJDUMP=${OBJDUMP:-llvm-objdump}
NM=${NM:-llvm-nm}
READELF=${READELF:-llvm-readelf}
for tool in "$CLANG" "$LD_LLD" "$OBJCOPY" "$OBJDUMP" "$NM" "$READELF"; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Missing required tool: $tool" >&2
    exit 1
  fi
done
TARGET=armv7a-linux-gnueabi

OUT=$1
shift
INSTALL=0
if [[ "${1:-}" == "--install" ]]; then
  INSTALL=1
  shift
fi

mkdir -p "$OUT"
MD=mods/eshutter_speed

"$CLANG" --target="$TARGET" -mthumb -mcpu=cortex-a5 -c "$MD/cave_a7c_203.S" -o "$OUT/cave.o"
"$LD_LLD" -m armelf_linux_eabi --build-id=none -T "$MD/cave_a7c_203.ld" "$OUT/cave.o" -o "$OUT/cave.elf"
"$OBJCOPY" -O binary "$OUT/cave.elf" "$OUT/cave.bin"
python3 "$MD/gen_cave_header.py" --elf "$OUT/cave.elf" --bin "$OUT/cave.bin" --out "$OUT/cave_a7c_203_bytes.h"

common=(--target="$TARGET" -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=none -mfloat-abi=soft -Os
        -ffreestanding -fno-builtin -nostdlib -fno-stack-protector -fomit-frame-pointer
        -fno-vectorize -fno-slp-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
        -mllvm -arm-load-store-opt=false
        -Wall -Wextra -Werror -fpie -fvisibility=hidden -I"$OUT")

"$CLANG" "${common[@]}" -c "$MD/eshutter_speed.c" -o "$OUT/eshutter_speed.o"
if "$READELF" -rW "$OUT/eshutter_speed.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "eshutter_speed.o has absolute or GOT relocations; not position-independent" >&2
  exit 1
fi

"$LD_LLD" -m armelf_linux_eabi --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/eshutter_speed.o" -o "$OUT/eshutter_speed.elf"
if "$OBJDUMP" -d "$OUT/eshutter_speed.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in eshutter_speed.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/eshutter_speed.elf" | grep -qE '\b(vldr|vstr|vmov|vadd|vsub|vmul|vdiv|vpush|vpop|vld1|vst1|vadd\.|vmul\.)'; then
  echo "unexpected VFP/NEON instruction in eshutter_speed.elf" >&2
  exit 1
fi

"$OBJDUMP" -d "$OUT/eshutter_speed.elf" > "$OUT/eshutter_speed.dis"
"$NM" -n "$OUT/eshutter_speed.elf" > "$OUT/eshutter_speed.sym"
if grep -nE '\b(ldrd|strd)\b' "$OUT/eshutter_speed.dis" >/dev/null 2>&1; then
  echo "INFO: ldrd/strd instructions in eshutter_speed.dis (review alignment):"
  grep -nE '\b(ldrd|strd)\b' "$OUT/eshutter_speed.dis" || true
fi

python3 -m tools.research.pack_mod_v2 \
  --elf "$OUT/eshutter_speed.elf" \
  --name "E-Shutter Speed" \
  --on es_on \
  --off es_off \
  --bss 256 \
  --submenu-bss-off 4 \
  --submenu-cfg es_cfg \
  --submenu-item "Max E-Shutter:0:1/8000 s|1/16000 s|1/25000 s|Stock (1/4000)" \
  --submenu-item "Var. Shutter:0:Off|Live Tune|180 Auto|1/50 (50Hz)|1/100 (50Hz)|1/120 (60Hz)" \
  --submenu-item "Auto Silent:0:On|Off (Warn)" \
  --submenu-item "Fine Step:0:0.1 Fine|0.5 Medium|Exact 1H" \
  --submenu-item "Live HUD/Key:0:Menu+Dpad|Menu Only|HUD Off" \
  --submenu-item "Dial Sync:0:On (Harmonic)|Off" \
  --submenu-item "Auto Scan:0:Off|Ready 1 Oct|Ready +-10%|Run 1 Oct|Run +-10%" \
  --submenu-item "Bokeh Guard:0:Off|<=f/2.0|<=f/2.8" \
  --out "$OUT/EShutterSpeed.mod" | tee "$OUT/pack_eshutter_speed.json"

sha256sum "$OUT/EShutterSpeed.mod"

if [[ "$INSTALL" -eq 1 ]]; then
  cp "$OUT/EShutterSpeed.mod" "mods/ilce_7c_203/EShutterSpeed.mod"
  echo "Installed mods/ilce_7c_203/EShutterSpeed.mod"
fi
