#!/bin/bash
# Build ModsUI as a relocatable SMOD v2 (--auto-on) mod for Mod Loader v2 on macOS.
# Usage: build_v2_macos.sh OUTPUT_DIR [--target ilce_6400|ilce_6400_8257|ilce_7c_203|ilce_7rm4a]
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=$1
shift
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

mkdir -p "$OUT"
common=(
  --target=thumbv7-linux-gnueabi
  -mthumb -mcpu=cortex-a5 -mfloat-abi=soft -mfpu=none -mno-movt -mno-unaligned-access
  -Os -ffreestanding -fno-builtin -nostdlib
  -fno-stack-protector -fomit-frame-pointer -fno-unwind-tables -fno-asynchronous-unwind-tables
  -Wall -Wextra -Werror -fpie -fvisibility=hidden
)

target_defs=()
no_reloc=()
if [[ "$TARGET" == "ilce_6400" ]]; then
  HOOK_ADDR=0x06578444
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce6400.txt
elif [[ "$TARGET" == "ilce_6400_8257" ]]; then
  target_defs=(-DTARGET_ILCE6400_8257=1)
  HOOK_ADDR=0x065784b4
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce6400.txt
elif [[ "$TARGET" == "ilce_7c_203" || "$TARGET" == "a7c_203" ]]; then
  target_defs=(-DTARGET_A7C_203=1)
  HOOK_ADDR=0x065da490
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce7c_203.txt
elif [[ "$TARGET" == "ilce_7rm4a" || "$TARGET" == "ilce_7rm4a_113" ]]; then
  target_defs=(-DTARGET_ILCE7RM4A_113=1)
  HOOK_ADDR=0x06a1cd60
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce7rm4a.txt
  # Key / touch codes 0x1101xxxx / 0x150xxxxx fall inside CautionConfig.so (0x14c71000..0x15b6f000) in
  # this layout; they are event codes, not pointers.
  for v in 0x11013001 0x11013004 0x15010040 0x15010050 0x15010060 0x15010070 0x1501007f 0x15010080 0x15010090 0x150100e0 0x150100f0 0x15010100 0x1501010f 0x15010110 0x15040010 0x1507002f 0x15070030 0x15070040 0x15070050; do no_reloc+=(--no-reloc "$v"); done
else
  echo "Unsupported target: $TARGET" >&2; exit 2
fi

"$CC" "${common[@]}" ${target_defs[@]+"${target_defs[@]}"} -c mods/mods_ui/mods_ui.c -o "$OUT/mui.o"
"$CC" "${common[@]}" ${target_defs[@]+"${target_defs[@]}"} -c mods/mods_ui/mods_ui_trampoline.S -o "$OUT/mui_tramp.o"

for o in "$OUT/mui.o" "$OUT/mui_tramp.o"; do
  if "$READELF" -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT|THM_MOVW_ABS_NC|THM_MOVT_ABS)"; then
    echo "$o has absolute or GOT relocations; it would not be position-independent" >&2
    exit 1
  fi
done

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/mui_tramp.o" "$OUT/mui.o" -o "$OUT/mui.elf"

if "$OBJDUMP" -d "$OUT/mui.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "Unexpected runtime helper in mui.elf" >&2
  exit 1
fi

"$OBJDUMP" -d "$OUT/mui.elf" > "$OUT/mui.dis"
if grep -E "^\s+[0-9a-f]+:\s+([0-9a-f]{4} ?){1,2}\s+v[a-z]" "$OUT/mui.dis"; then
  echo "VFP/NEON instruction found in mui.elf" >&2
  exit 1
fi
"$NM" -n "$OUT/mui.elf" > "$OUT/mui.sym"

PY=./venv/bin/python
[[ -x "$PY" ]] || PY=python3
"$PY" -m tools.research.pack_mod_v2 --elf "$OUT/mui.elf" --name "Mods UI" \
  --on mui_life --off mui_life --bss 2048 --auto-on \
  --hook "${HOOK_ADDR}:b0b584b00d4604af1446096a:mui_send_hook" \
  --no-reloc 0x06000001 --no-reloc 0x06000081 \
  --data-symbol mf24_meta --data-symbol mf24_data \
  --data-symbol mf19_meta --data-symbol mf19_data \
  --reloc-layout "$LAYOUT" \
  ${no_reloc[@]+"${no_reloc[@]}"} \
  --out "$OUT/ModsUI.mod" | tee "$OUT/pack.json"
