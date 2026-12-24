#!/bin/bash
# Build OpenGate v3 as a unified SMOD v2 + SMNU + RLC1 mod for Mod Loader v2.
# Usage: build_v2_wsl.sh OUTPUT_DIR [--target ilce_6400|ilce_6400_8257|ilce_7c_203]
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
shift || true
TARGET="${MOD_TARGET:-ilce_6400}"
while [ $# -gt 0 ]; do
  case "$1" in
    --target) TARGET=$2; shift 2 ;;
    --target=*) TARGET="${1#*=}"; shift ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$OUT"
DIR=mods/opengate_v3
EXTRA_CFLAGS=()
RELOC_LAYOUT="tools/native_camera/mlv2/reference_layout_ilce6400.txt"
EXPECT_SMNU=4
SMNU_ARGS=(
  --submenu-item "4K Gate:0:5.1K OpenGate|OFF"
  --submenu-item "HD Gate:0:1080p M10|OFF"
  --submenu-item "M10 Timing:0:24p (23.98)|25p (PAL)|30p (29.97)|Stock"
  --submenu-item "3/2 DAR:0:Auto (3/2)|OFF (16/9)"
)
if [ "$TARGET" = "ilce_6400_8257" ]; then
  EXTRA_CFLAGS+=(-DTARGET_ILCE6400_8257)
  HOOK_VA="0x0797afa4"
  MOD_NAME="Open Gate (8257)"
  GEN_HDR="$DIR/generated_tables_ilce_6400_8257.h"
elif [ "$TARGET" = "ilce_7c_203_tierc" ]; then
  EXTRA_CFLAGS+=(-DTARGET_ILCE7C_203_TIERC)
  HOOK_VA="0x079a12c4"
  MOD_NAME="Open Gate (6K)"
  GEN_HDR="$DIR/generated_tables_ilce_7c_203_tierc.h"
  RELOC_LAYOUT="tools/native_camera/mlv2/reference_layout_ilce7c_203.txt"
  EXPECT_SMNU=2
  SMNU_ARGS=(
    --submenu-item "4K Gate:0:5.1K OpenGate|6K 24p (NTSC)|6K 25p (PAL)|OFF"
    --submenu-item "3/2 DAR:0:Auto (3/2)|OFF (16/9)"
  )
elif [ "$TARGET" = "ilce_7c_203" ]; then
  EXTRA_CFLAGS+=(-DTARGET_ILCE7C_203)
  HOOK_VA="0x079a12c4"
  MOD_NAME="Open Gate"
  GEN_HDR="$DIR/generated_tables_ilce_7c_203.h"
  RELOC_LAYOUT="tools/native_camera/mlv2/reference_layout_ilce7c_203.txt"
  EXPECT_SMNU=2
  SMNU_ARGS=(
    --submenu-item "4K Gate:0:5.1K OpenGate|OFF"
    --submenu-item "3/2 DAR:0:Auto (3/2)|OFF (16/9)"
  )
elif [ "$TARGET" = "ilce_6400" ]; then
  HOOK_VA="0x0796bb24"
  MOD_NAME="Open Gate"
  GEN_HDR="$DIR/generated_tables_ilce_6400.h"
else
  echo "unsupported target: $TARGET (expected ilce_6400, ilce_6400_8257, or ilce_7c_203)" >&2
  exit 2
fi

if [ ! -f "$GEN_HDR" ]; then
  echo "missing generated header: $GEN_HDR" >&2
  echo "regenerate with: PYTHONPATH=.\\venv\\Lib\\site-packages C:\\Python314\\python.exe -m src.a6400.avcam.og_patch_specs export-c-header --target $TARGET --out $GEN_HDR" >&2
  exit 1
fi

common=(-mthumb -mcpu=cortex-a5 -mno-unaligned-access -mfloat-abi=softfp -Os
        -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector
        -fomit-frame-pointer -fno-tree-vectorize -fno-unwind-tables
        -fno-asynchronous-unwind-tables -Wall -Wextra -Werror
        -fpie -fvisibility=hidden "${EXTRA_CFLAGS[@]}")
if [[ -d /usr/arm-linux-gnueabi/bin ]]; then
  common+=(-B/usr/arm-linux-gnueabi/bin)
fi

arm-linux-gnueabi-gcc "${common[@]}" -I"$DIR" -c "$DIR/opengate_v3.c" -o "$OUT/ogv3.o"
arm-linux-gnueabi-gcc "${common[@]}" -I"$DIR" -c "$DIR/opengate_v3_trampoline.S" -o "$OUT/ogv3_tramp.o"

for o in "$OUT/ogv3.o" "$OUT/ogv3_tramp.o"; do
  if arm-linux-gnueabi-readelf -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
    echo "$o has absolute or GOT relocations; it would not be position-independent" >&2
    exit 1
  fi
done

arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/ogv3.o" "$OUT/ogv3_tramp.o" -o "$OUT/ogv3.elf"

if arm-linux-gnueabi-objdump -d "$OUT/ogv3.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in ogv3.elf" >&2
  exit 1
fi

arm-linux-gnueabi-objdump -d "$OUT/ogv3.elf" > "$OUT/ogv3.dis"
arm-linux-gnueabi-nm -n "$OUT/ogv3.elf" > "$OUT/ogv3.sym"

python3 -m tools.research.pack_mod_v2 \
  --elf "$OUT/ogv3.elf" \
  --name "$MOD_NAME" \
  --on ogv3_on \
  --off ogv3_off \
  --bss 64 \
  --submenu-bss-off 4 \
  --submenu-cfg ogv3_cfg \
  "${SMNU_ARGS[@]}" \
  --hook "${HOOK_VA}:2de9f04fb7b004af4ff00008:tkhd_ser_tramp" \
  --data-symbol OG_PATCHES \
  --no-reloc 0x0800f04f \
  --reloc-layout "$RELOC_LAYOUT" \
  --out "$OUT/OpenGate.mod" | tee "$OUT/pack.json"

python3 - "$OUT/pack.json" "$OUT/ogv3.sym" "$EXPECT_SMNU" <<'PY'
import json
import sys
from pathlib import Path

pack = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
expect_smnu = int(sys.argv[3])
relocs = pack.get("reloc_words", [])
if len(relocs) != 1:
    raise SystemExit(f"expected exactly 1 relocation, got {len(relocs)}: {relocs}")
if relocs[0].get("lib") != "libmpr.so":
    raise SystemExit(f"expected libmpr.so relocation, got {relocs[0]}")
sym_off = None
for line in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines():
    parts = line.split()
    if len(parts) >= 3 and parts[2] == "ml_ret_tkhd_ser":
        sym_off = int(parts[0], 16)
        break
if sym_off is None or int(relocs[0]["offset"], 16) != sym_off:
    raise SystemExit(f"relocation offset {relocs[0]['offset']} does not match ml_ret_tkhd_ser ({sym_off})")
if pack.get("submenu_items") != expect_smnu:
    raise SystemExit(f"expected {expect_smnu} SMNU option items, got {pack.get('submenu_items')}")
print(f"VERIFY_OK: reloc=1 (ml_ret_tkhd_ser @ {relocs[0]['offset']} -> {relocs[0]['value']} in libmpr.so), submenu_items={expect_smnu}, size={pack['size']}")
PY
