#!/bin/bash
# Build CameraQoL.mod (8/8 SMOD hooks, 6/8 SMNU rows, ILCE-7C FW 2.03) on macOS (llvm@22 + lld@22).
# Usage: bash mods/camera_qol/build_v2_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/camera-qol-build}"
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

DIR=mods/camera_qol
common=(
  --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
  -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
  -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
  -fno-unwind-tables -fno-asynchronous-unwind-tables -Wall -Wextra -Werror
  -fpie -fvisibility=hidden
)

"$CC" "${common[@]}" -c "$DIR/camera_qol.c" -o "$OUT/camera_qol.o"
"$CC" "${common[@]}" -c "$DIR/camera_qol_trampoline.S" -o "$OUT/camera_qol_tramp.o"
for o in "$OUT/camera_qol.o" "$OUT/camera_qol_tramp.o"; do
  if "$READELF" -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT|THM_MOVW_ABS_NC|THM_MOVT_ABS)"; then
    echo "$o has forbidden absolute/GOT relocation" >&2
    exit 1
  fi
done

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/camera_qol.o" "$OUT/camera_qol_tramp.o" -o "$OUT/camera_qol.elf"
if "$OBJDUMP" -d "$OUT/camera_qol.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in camera_qol.elf" >&2
  exit 1
fi

"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/camera_qol.elf" \
  --name "Camera QoL" \
  --on qol_on \
  --off qol_off \
  --bss 256 \
  --submenu-bss-off 0 \
  --submenu-cfg qol_cfg_changed \
  --submenu-item "UI PerfFix:0:Crisp (Default)|Snappy|Aggressive|Stock" \
  --submenu-item "UXC Anims:0:On (Default)|Off" \
  --submenu-item "LRU Cache:0:16 (Default)|24|8 (Stock)" \
  --submenu-item "Rear LCD 60fps:0:On (Default)|Off" \
  --submenu-item "ISO Min SS:0:Off|1/250 s|1/500 s|1/1000 s|1/8000 s|1/25600 s" \
  --submenu-item "Silent Unlock:0:On (Default)|Off" \
  --hook "0x05e34fd8:2de9f04782b002af06468846:pf_hook_set_key_repeat" \
  --hook "0x05e4cdc4:2de9f04100f5b67500af0446:pf_hook_start_animate" \
  --hook "0x05e4d0f6:2de9f04700f5b678044600af:pf_hook_init_animate" \
  --hook "0x05e83628:f0b583b000afc0f800330446:pf_hook_flex_req_anim" \
  --hook "0x05e4d82a:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir" \
  --hook "0x05e4e2b0:2de9f041044600af0d469046:pf_hook_grid_set_area_pos" \
  --hook "0x05e4fb0e:2de9f04782b002af04461546:pf_hook_grid_scroll_iib" \
  --hook "0x069a3d80:2de9f04104464cf23a0000af:silent_unlock_hook" \
  --data-symbol SILENT_FACTORS --data-symbol UNLOCK_FEAT_RANGES --data-symbol SILENT_MODE_FACTOR_RANGES \
  --reloc-layout tools/native_camera/mlv2/reference_layout_ilce7c_203.txt \
  --out "$OUT/CameraQoL.mod"

cp "$OUT/CameraQoL.mod" "$DIR/CameraQoL.mod"
cp "$OUT/CameraQoL.mod" "mods/ilce_7c_203/CameraQoL.mod"
ls -la "$DIR/CameraQoL.mod" "mods/ilce_7c_203/CameraQoL.mod"
