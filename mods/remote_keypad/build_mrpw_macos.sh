#!/bin/bash
# Build and Unicorn-verify the ILCE-7C FW 2.03 MrpwDeviceManager keypad cave payload on macOS.
# Usage: build_mrpw_macos.sh [LIBINFRAREMOTE_SO] [OUTPUT_DIR]
#   LIBINFRAREMOTE_SO: your own copy of ILCE-7C 2.03 libInfraRemote.so (sha256 86f9ef51...d858)
#   OUTPUT_DIR: git-ignored directory (default: artifacts/tests/remote-keypad-a7c203)
set -euo pipefail

M=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$M/../.." && pwd)
LIB=${1:-"$ROOT/artifacts/ilce7c-203/libInfraRemote.so"}
OUT=${2:-"$ROOT/artifacts/tests/remote-keypad-a7c203"}
PY=${PYTHON:-"$ROOT/venv/bin/python"}

CLANG=${CLANG:-/opt/homebrew/opt/llvm@22/bin/clang}
LD=${LD:-/opt/homebrew/opt/lld@22/bin/ld.lld}
OBJCOPY=${OBJCOPY:-/opt/homebrew/opt/llvm@22/bin/llvm-objcopy}
NM=${NM:-/opt/homebrew/opt/llvm@22/bin/llvm-nm}

mkdir -p "$OUT"
"$CLANG" -target armv7-linux-gnueabi -mcpu=cortex-a5 -mthumb -c "$M/mrpw_c2k.S" -o "$OUT/mrpw_c2k.o"

# Link at the real RX page-tail cave address 0x81ae68 so all Thumb-2 branches and PLT blx
# displacements resolve identically to runtime in im.elf.
"$LD" -Ttext=0x81ae68 \
  --defsym=CTRL_DEV_NEXT=0x691d91 \
  --defsym=PLT_VALLOC=0x65feec \
  --defsym=PLT_SND=0x67412c \
  --defsym=PLT_VEC_PUSH=0x669e3c \
  -e ctrl_dev_hook \
  "$OUT/mrpw_c2k.o" -o "$OUT/mrpw_c2k.elf"

"$OBJCOPY" -O binary -j .text "$OUT/mrpw_c2k.elf" "$OUT/mrpw_c2k.bin"
ADV=$("$NM" "$OUT/mrpw_c2k.elf" | awk '$3=="adv_hook"{print $1}')
END=$("$NM" "$OUT/mrpw_c2k.elf" | awk '$3=="mrpw_end"{print $1}')
SZ=$(wc -c < "$OUT/mrpw_c2k.bin" | tr -d ' ')
echo "mrpw_c2k.bin: ${SZ} B (cave limit 408 B), adv_hook=0x${ADV}, end=0x${END}"

"$PY" "$M/verify_mrpw.py" "$LIB" "$OUT/mrpw_c2k.bin" "0x$ADV"
"$PY" "$M/gen_patch_mrpw.py" "$LIB" "$OUT/mrpw_c2k.bin" "0x$ADV" "$OUT/kp_mrpw_patch.h"

"$CLANG" -target armv7-linux-gnueabi -mcpu=cortex-a5 -mthumb -c "$M/start.S" -o "$OUT/start.o"
"$CLANG" -target armv7-linux-gnueabi -mcpu=cortex-a5 -mthumb -O2 -ffreestanding -fno-builtin -fno-stack-protector \
  -c "$M/libc_min.c" -o "$OUT/libc_min.o"
"$CLANG" -target armv7-linux-gnueabi -mcpu=cortex-a5 -mthumb -O2 -ffreestanding -fno-builtin -fno-stack-protector \
  -Wall -Wextra -Werror -Wno-unused-parameter -I"$OUT" \
  -c "$M/kpguard_mrpw.c" -o "$OUT/kpguard_mrpw.o"
"$LD" -static -e _start --build-id=none -z max-page-size=4096 \
  "$OUT/start.o" "$OUT/kpguard_mrpw.o" "$OUT/libc_min.o" -o "$OUT/kpguard_mrpw"
shasum -a 256 "$OUT/kpguard_mrpw" "$OUT/mrpw_c2k.bin" "$OUT/kp_mrpw_patch.h"
