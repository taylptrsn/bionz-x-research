#!/bin/bash
# Build freestanding zero-libc static ARMv7 prism_watchd.elf on macOS (Homebrew llvm@22 + lld@22).
# Output goes to git-ignored artifacts/native/prism-watchd/prism_watchd.elf by default.
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-artifacts/native/prism-watchd/prism_watchd.elf}"
mkdir -p "$(dirname "$OUT")"

LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
for tool in "$CC" "$LD"; do
    [[ -x "$tool" ]] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

"$CC" \
    --target=armv7-linux-gnueabi \
    -marm -mcpu=cortex-a5 -mfloat-abi=soft \
    -Oz -ffreestanding -fno-builtin -nostdlib \
    -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector \
    -Wall -Wextra -Werror \
    -c tools/native_camera/prism_watchd.c -o "$TMP/prism_watchd.o"

"$LD" --static --build-id=none --gc-sections -s -e _start "$TMP/prism_watchd.o" -o "$OUT"
chmod 755 "$OUT"
ls -la "$OUT"
shasum -a 256 "$OUT"
