#!/bin/bash
# Build PerfFix.mod (SMOD v2 + RLC1, 7 libObj.so hooks + WidgetSystem 60 fps) on macOS (llvm@22 + lld@22).
# Usage: bash mods/perf_fix/build_v2_macos.sh [OUT_DIR] [--target ilce_7c_203|ilce_6400]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/perffix-build}"
shift || true
TARGET="ilce_7c_203"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --target=*) TARGET="${1#*=}"; shift ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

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

DIR=mods/perf_fix
EXTRA=()
if [[ "$TARGET" == "ilce_7c_203" ]]; then
  EXTRA+=(-DTARGET_ILCE7C_203)
  LAYOUT="tools/native_camera/mlv2/reference_layout_ilce7c_203.txt"
  HOOKS=(
    "0x05e34fd8:2de9f04782b002af06468846:pf_hook_set_key_repeat"
    "0x05e4cdc4:2de9f04100f5b67500af0446:pf_hook_start_animate"
    "0x05e4d0f6:2de9f04700f5b678044600af:pf_hook_init_animate"
    "0x05e83628:f0b583b000afc0f800330446:pf_hook_flex_req_anim"
    "0x05e4d82a:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir"
    "0x05e4e2b0:2de9f041044600af0d469046:pf_hook_grid_set_area_pos"
    "0x05e4fb0e:2de9f04782b002af04461546:pf_hook_grid_scroll_iib"
  )
elif [[ "$TARGET" == "ilce_6400" ]]; then
  LAYOUT="tools/native_camera/mlv2/reference_layout_ilce6400.txt"
  HOOKS=(
    "0x060e81d4:2de9f04782b002af06468846:pf_hook_set_key_repeat"
    "0x060ffb10:2de9f04100f5b67500af0446:pf_hook_start_animate"
    "0x060ffe42:2de9f04700f5b678044600af:pf_hook_init_animate"
    "0x061325c8:f0b583b000afc0f800330446:pf_hook_flex_req_anim"
    "0x06100576:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir"
    "0x06100ffc:2de9f041044600af0d469046:pf_hook_grid_set_area_pos"
    "0x0610285a:2de9f04782b002af04461546:pf_hook_grid_scroll_iib"
  )
else
  echo "unsupported target: $TARGET" >&2
  exit 2
fi

common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -fpie -fvisibility=hidden ${EXTRA[@]+"${EXTRA[@]}"})

"$CC" "${common[@]}" -c "$DIR/perf_fix.c" -o "$OUT/perf_fix.o"
"$CC" "${common[@]}" -c "$DIR/perf_fix_trampoline.S" -o "$OUT/perf_fix_tramp.o"
for o in "$OUT/perf_fix.o" "$OUT/perf_fix_tramp.o"; do
  if "$READELF" -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
    echo "$o has absolute or GOT relocations" >&2
    exit 1
  fi
done

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/perf_fix.o" "$OUT/perf_fix_tramp.o" -o "$OUT/perf_fix.elf"
if "$OBJDUMP" -d "$OUT/perf_fix.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in perf_fix.elf" >&2
  exit 1
fi

HOOK_ARGS=()
for h in "${HOOKS[@]}"; do HOOK_ARGS+=(--hook "$h"); done

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/perf_fix.elf" \
  --name "PerfFix" \
  --on perf_on \
  --off perf_off \
  --bss 84 \
  --submenu-bss-off 0 \
  --submenu-cfg pf_cfg_changed \
  --submenu-item 'Profile:0:Crisp (Default)|Snappy|Aggressive|Custom' \
  --submenu-item 'Key Repeat:0:Fast (60/25)|Faster (45/18)|Stock' \
  --submenu-item 'Anim Speed:0:3x (2-4f)|5x (1-2f)|Stock' \
  --submenu-item 'Scroll & Step:0:60fps + 0.65|60fps + 0.85|60fps + 1.0|Stock' \
  --submenu-item 'UXC Anims:0:On (Default)|Off' \
  "${HOOK_ARGS[@]}" \
  --reloc-layout "$LAYOUT" \
  --out "$OUT/PerfFix.mod"

if [[ "$TARGET" == "ilce_7c_203" ]]; then
  cp "$OUT/PerfFix.mod" "mods/ilce_7c_203/PerfFix.mod"
  ls -la "mods/ilce_7c_203/PerfFix.mod"
fi
