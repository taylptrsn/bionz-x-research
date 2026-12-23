#!/bin/bash
# Build freestanding zero-libc ARMv7 PIC libJit.so for touchless Prism Link cold-boot (macOS llvm@22).
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT_DIR="artifacts/native/prism-autoboot"
OUT="$OUT_DIR/libJit.so"
mkdir -p "$OUT_DIR"

LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
STRIP="$LLVM/llvm-strip"
READELF="$LLVM/llvm-readelf"

for tool in "$CC" "$LD" "$STRIP" "$READELF"; do
    [ -x "$tool" ] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done

"$CC" --target=armv7a-linux-gnueabi -O2 -ffreestanding -fno-builtin \
    -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp -mfpu=vfpv3-d16 -nostdlib -fPIC -shared \
    --ld-path="$LD" \
    -Wl,-soname,libJit.so,-Bsymbolic,-z,defs,-z,noexecstack,--build-id=none,-z,max-page-size=4096,--hash-style=both \
    tools/native_camera/prism_autoboot_jit.c -o "$OUT"
"$STRIP" -s "$OUT"

"$READELF" -h "$OUT" | grep -E "Type:|Machine:"
"$READELF" -d "$OUT" | grep -E "INIT_ARRAY|NEEDED" || true
"$READELF" --dyn-syms "$OUT" | grep "UND" || true
ls -lh "$OUT"
shasum -a 256 "$OUT"
