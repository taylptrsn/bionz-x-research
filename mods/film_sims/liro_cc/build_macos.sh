#!/usr/bin/env bash
# Build clean-room MIT LIRO CC Thumb-2 hook blob on macOS (Homebrew llvm@22 + lld@22).
set -euo pipefail
cd "$(dirname "$0")/../../.."
OUT="artifacts/tests/liro_cc"
mkdir -p "$OUT"
LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
OBJCOPY="$LLVM/llvm-objcopy"
OBJDUMP="$LLVM/llvm-objdump"
NM="$LLVM/llvm-nm"

for tool in "$CC" "$LD" "$OBJCOPY" "$OBJDUMP" "$NM"; do
    [ -x "$tool" ] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

"$CC" --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mfpu=vfpv3-d16 -mfloat-abi=softfp \
    -Os -ffreestanding -fno-builtin -nostdlib -Wall -Wextra -Werror -fpie \
    -c mods/film_sims/liro_cc/bionz_cc_hook.c -o "$OUT/bionz_cc_hook.o"
"$CC" --target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mfpu=vfpv3-d16 -mfloat-abi=softfp \
    -Os -ffreestanding -fno-builtin -nostdlib \
    -c mods/film_sims/liro_cc/bionz_cc_trampoline.S -o "$OUT/bionz_cc_trampoline.o"
"$LD" -Ttext=0x0 -e _start "$OUT/bionz_cc_trampoline.o" "$OUT/bionz_cc_hook.o" -o "$OUT/bionz_cc_hook.elf"
"$OBJCOPY" -O binary "$OUT/bionz_cc_hook.elf" "$OUT/bionz_cc_hook.bin"
"$NM" "$OUT/bionz_cc_hook.elf" | grep -E "bionz_cc_pre|bionz_cc_post|cap_thunk_0|live_thunk_0" > "$OUT/syms.txt"

dis=$("$OBJDUMP" -d --no-show-raw-insn "$OUT/bionz_cc_hook.elf")
if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\.i|vorr|veor|vadd\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\b' <<< "$dis"; then
    echo "NEON instruction in $OUT/bionz_cc_hook.elf" >&2
    exit 1
fi
ls -la "$OUT/bionz_cc_hook.bin"
