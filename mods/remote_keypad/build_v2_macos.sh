#!/bin/bash
# Build RemoteKeypad.mod (SMOD v2 + EXC1 group 3, ILCE-7C FW 2.03) on macOS.
# Usage: bash mods/remote_keypad/build_v2_macos.sh [OUT_DIR]
# Generates the cave payload (mrpw_c2k.S linked at 0x81ae68) and kp_mrpw_patch.h
# with the proven kpguard_mrpw tooling, then packs the dynamic-loader mod.
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-/tmp/remotekeypad-build}"
mkdir -p "$OUT"
LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CLANG="$LLVM/clang"
LD="$LLD/ld.lld"
READELF="$LLVM/llvm-readelf"
OBJDUMP="$LLVM/llvm-objdump"
OBJCOPY="$LLVM/llvm-objcopy"
NM="$LLVM/llvm-nm"
for tool in "$CLANG" "$LD" "$READELF" "$OBJDUMP" "$OBJCOPY" "$NM"; do
  [[ -x "$tool" ]] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

PY=python3
[[ -x "./venv/bin/python" ]] && PY="./venv/bin/python"
LIB="${LIBINFRAREMOTE_SO:-artifacts/ilce7c-203/libInfraRemote.so}"
[[ -f "$LIB" ]] || { echo "libInfraRemote.so not found at $LIB (set LIBINFRAREMOTE_SO)" >&2; exit 1; }

DIR=mods/remote_keypad

# Cave payload, linked at its real runtime file VA (see build_mrpw_macos.sh).
"$CLANG" -target armv7-linux-gnueabi -mcpu=cortex-a5 -mthumb -c "$DIR/mrpw_c2k.S" -o "$OUT/mrpw_c2k.o"
"$LD" -Ttext=0x81ae68 \
  --defsym=CTRL_DEV_NEXT=0x691d91 \
  --defsym=PLT_VALLOC=0x65feec \
  --defsym=PLT_SND=0x67412c \
  --defsym=PLT_VEC_PUSH=0x669e3c \
  -e ctrl_dev_hook \
  "$OUT/mrpw_c2k.o" -o "$OUT/mrpw_c2k.elf"
"$OBJCOPY" -O binary -j .text "$OUT/mrpw_c2k.elf" "$OUT/mrpw_c2k.bin"
ADV=$("$NM" "$OUT/mrpw_c2k.elf" | awk '$3=="adv_hook"{print $1}')
echo "mrpw_c2k.bin: $(wc -c < "$OUT/mrpw_c2k.bin" | tr -d ' ') B (cave limit 408 B), adv_hook=0x${ADV}"
"$PY" "$DIR/verify_mrpw.py" "$LIB" "$OUT/mrpw_c2k.bin" "0x$ADV"
"$PY" "$DIR/gen_patch_mrpw.py" "$LIB" "$OUT/mrpw_c2k.bin" "0x$ADV" "$OUT/kp_mrpw_patch.h"

common=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mno-unaligned-access
        -mfpu=vfpv3-d16 -mfloat-abi=softfp -mno-movt -Os -ffreestanding -fno-builtin
        -nostdlib -fno-stack-protector -fomit-frame-pointer -fno-tree-vectorize
        -Wall -Wextra -Werror -Wno-unused-parameter -fpie -fvisibility=hidden)

"$CLANG" "${common[@]}" -I"$OUT" -c "$DIR/remote_keypad.c" -o "$OUT/remote_keypad.o"
if "$READELF" -rW "$OUT/remote_keypad.o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
  echo "remote_keypad.o has absolute or GOT relocations" >&2
  exit 1
fi

"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/remote_keypad.o" -o "$OUT/remote_keypad.elf"
if "$OBJDUMP" -d "$OUT/remote_keypad.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
  echo "unexpected runtime helper in remote_keypad.elf" >&2
  exit 1
fi
if "$OBJDUMP" -d "$OUT/remote_keypad.elf" | grep -qE "\b(vmov|vldr|vstr|vadd|vsub|vmul|vdiv|veor|vpush|vpop|vstm|vldm)\b"; then
  echo "unexpected VFP instruction in remote_keypad.elf" >&2
  exit 1
fi

# EXC1 group 3: mutually exclusive with PrismLink (shared MrpwDeviceManager hooks);
# group 1 = Arrivederci/S-Log3 Ext, group 2 = StillsIQ (Astro.mod).
"$PY" -m tools.research.pack_mod_v2 \
  --elf "$OUT/remote_keypad.elf" \
  --name "RemoteKeypad" \
  --on rk_on \
  --off rk_off \
  --bss 32 \
  --excl-group 3 \
  --reloc-layout "tools/native_camera/mlv2/reference_layout_ilce7c_203.txt" \
  --out "$OUT/RemoteKeypad.mod"

cp "$OUT/RemoteKeypad.mod" "$DIR/RemoteKeypad.mod"
ls -la "$DIR/RemoteKeypad.mod"
