#!/bin/bash
# Build EShutterSpeed.mod (SMOD v2 + 8-row SMNU submenu) for ILCE-7C FW 2.03 (a7c_203).
# Usage: build_wsl.sh OUTPUT_DIR [--install]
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
INSTALL=0
if [[ "${1:-}" == "--install" ]]; then
  INSTALL=1
  shift
fi

mkdir -p "$OUT"
MD=mods/eshutter_speed

arm-linux-gnueabi-gcc -mthumb -mcpu=cortex-a5 -c "$MD/cave_a7c_203.S" -o "$OUT/cave.o"
arm-linux-gnueabi-ld --build-id=none -T "$MD/cave_a7c_203.ld" "$OUT/cave.o" -o "$OUT/cave.elf"
arm-linux-gnueabi-objcopy -O binary "$OUT/cave.elf" "$OUT/cave.bin"
python3 "$MD/gen_cave_header.py" --elf "$OUT/cave.elf" --bin "$OUT/cave.bin" --out "$OUT/cave_a7c_203_bytes.h"

common=(-mthumb -mcpu=cortex-a5 -mno-unaligned-access -mfpu=vfpv3-d16 -mfloat-abi=softfp -Os
        -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector -fomit-frame-pointer
        -fno-tree-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
        -Wall -Wextra -Werror -fpie -fvisibility=hidden -I"$OUT")
if [[ -d /usr/arm-linux-gnueabi/bin ]]; then
  common+=(-B/usr/arm-linux-gnueabi/bin)
fi

arm-linux-gnueabi-gcc "${common[@]}" -c "$MD/eshutter_speed.c" -o "$OUT/eshutter_speed.o"
if arm-linux-gnueabi-readelf -rW "$OUT/eshutter_speed.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "eshutter_speed.o has absolute or GOT relocations; not position-independent" >&2
  exit 1
fi

arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/eshutter_speed.o" -o "$OUT/eshutter_speed.elf"
if arm-linux-gnueabi-objdump -d "$OUT/eshutter_speed.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in eshutter_speed.elf" >&2
  exit 1
fi

arm-linux-gnueabi-objdump -d "$OUT/eshutter_speed.elf" > "$OUT/eshutter_speed.dis"
arm-linux-gnueabi-nm -n "$OUT/eshutter_speed.elf" > "$OUT/eshutter_speed.sym"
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
  --submenu-item "Var. Shutter:0:Off|On (Live Tune)|1/48.0 (24p)|1/47.95 (23.98)|1/100.0 (50Hz)|1/120.0 (60Hz)" \
  --submenu-item "Auto Silent:0:On|Off (Warn)" \
  --submenu-item "Fine Step:0:0.1 Fine|0.5 Medium|Exact 1H" \
  --submenu-item "Live HUD/Key:0:Menu+Dpad|Menu Only|HUD Off" \
  --submenu-item "Dial Sync:0:On (Harmonic)|Off" \
  --submenu-item "Auto Scan:0:Ready|Run Now" \
  --submenu-item "Scan Range:0:1 Oct (All)|+-10% (Fast)" \
  --out "$OUT/EShutterSpeed.mod" | tee "$OUT/pack_eshutter_speed.json"

sha256sum "$OUT/EShutterSpeed.mod"

if [[ "$INSTALL" -eq 1 ]]; then
  cp "$OUT/EShutterSpeed.mod" "mods/ilce_7c_203/EShutterSpeed.mod"
  echo "Installed mods/ilce_7c_203/EShutterSpeed.mod"
fi
