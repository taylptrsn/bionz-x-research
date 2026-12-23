#!/bin/bash
# Build freestanding zero-libc static ARMv7 prism_usb_debugd.elf on macOS (Homebrew llvm@22 + lld@22).
# Output goes to git-ignored artifacts/native/prism-usb-debugd/prism_usb_debugd.elf by default.
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-artifacts/native/prism-usb-debugd/prism_usb_debugd.elf}"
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
    -c tools/native_camera/prism_usb_debugd.c -o "$TMP/prism_usb_debugd.o"

"$LD" --static --build-id=none -e _start "$TMP/prism_usb_debugd.o" -o "$OUT"
chmod 755 "$OUT"
ls -la "$OUT"
shasum -a 256 "$OUT"
