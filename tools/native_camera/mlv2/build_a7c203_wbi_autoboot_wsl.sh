#!/usr/bin/env bash
# Build Sony ILCE-7C FW 2.03 (a7c_203) post-WBI-resume Fsys SD auto-boot companion bundle.
#
# Outputs under OUT_DIR:
#   mlv2_sd_boot_hook.so   freestanding -nostdlib preload hook matching /usr/bin/bsa_serve
#   exec_stage_libjit.so   freestanding -nostdlib Jiritsu 0x4007 worker launche
#   MLV2.TAR               ~40 KiB compact archive (mlv2_guard_compact + BUS1/Fsys core.bin + mlv2.req)
#   boot_pinned.sh         sd_boot_a7c203_fsys.sh with pinned MLV2.TAR SHA-256
#   manifest.json          sizes and SHA-256 digests of all built artifacts
#
# Usage:
#   bash tools/native_camera/mlv2/build_a7c203_wbi_autoboot_wsl.sh OUT_DIR [FW_LIBC_SO]
set -euo pipefail

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 OUT_DIR [FW_LIBC_SO]" >&2
    exit 2
fi

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/../../.." && pwd)
OUT=$(mkdir -p "$1" && cd "$1" && pwd)
FW_LIBC=${2:-"$REPO/firmware/extracted_Update_ILCE7CV203/firmware.tar_unpacked/0700_part_image/dev/nflasha7_unpacked/lib/libc-2.11.2.so"}
CC=${ARM_CC:-arm-linux-gnueabi-gcc}
STRIP=${ARM_STRIP:-arm-linux-gnueabi-strip}

BUILD="$OUT/mlv2_build"
rm -rf "$BUILD"

# 1. Build BUS1 + Fsys core.bin, shim, and mlv2.req for a7c_203
( cd "$REPO" && PYTHONPATH="$REPO" bash tools/native_camera/mlv2/build_wsl.sh "$BUILD" --target a7c_203 )
grep -qa "BUS1" "$BUILD/core.bin"
grep -qa "libInfraFsys.so" "$BUILD/core.bin"

# 2. Build compact dynamic mlv2_guard (~14 KiB) linked against camera libc-2.11.2.so when available
if [ -f "$FW_LIBC" ]; then
    "$CC" -O2 -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp \
      -DMLV2_TARGET_A7C_203=1 -fno-stack-protector \
      -Wl,--dynamic-linker=//lib/ld-linux.so.3,--build-id=none,-z,max-page-size=4096,--hash-style=both \
      "$SCRIPT_DIR/mlv2_guard.c" -nodefaultlibs "$FW_LIBC" -lgcc -o "$BUILD/mlv2_guard_compact"
    "$STRIP" -s "$BUILD/mlv2_guard_compact"
    GUARD_BIN="$BUILD/mlv2_guard_compact"
else
    echo "NOTE: $FW_LIBC not found; falling back to static mlv2_guard_arm" >&2
    GUARD_BIN="$BUILD/mlv2_guard_arm"
fi

# 3. Build freestanding -nostdlib preload hook (bsa_server) and Jiritsu exec_stage_libjit.so
"$CC" -O2 -ffreestanding -fno-builtin -fno-tree-loop-distribute-patterns \
  -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp -nostdlib -fPIC -shared \
  -Wl,-soname,mlv2_sd_boot_hook.so,-Bsymbolic,-z,defs,-z,noexecstack,--build-id=none,-z,max-page-size=4096,--hash-style=both \
  "$SCRIPT_DIR/sd_boot_hook_a7c203.c" -lgcc -o "$OUT/mlv2_sd_boot_hook.so"
"$STRIP" -s "$OUT/mlv2_sd_boot_hook.so"

"$CC" -O2 -ffreestanding -fno-builtin -fno-tree-loop-distribute-patterns \
  -Wall -Wextra -Werror -march=armv7-a -mfloat-abi=softfp -nostdlib -fPIC -shared \
  -Wl,-soname,libJit.so,-Bsymbolic,-z,defs,-z,noexecstack,--build-id=none,-z,max-page-size=4096,--hash-style=both \
  "$SCRIPT_DIR/exec_stage_libjit.c" -lgcc -o "$OUT/exec_stage_libjit.so"
"$STRIP" -s "$OUT/exec_stage_libjit.so"

# 4. Pack compact MLV2.TAR (guard + core.bin + mlv2.req; .mod files live on SD <drv>:/MODS/)
STAGE="$OUT/tar_stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp "$GUARD_BIN" "$STAGE/guard"
cp "$BUILD/core.bin" "$STAGE/core.bin"
cp "$BUILD/mlv2.req" "$STAGE/mlv2.req"
( cd "$STAGE" && tar --format=ustar --owner=0 --group=0 -cf "$OUT/MLV2.TAR" guard core.bin mlv2.req )
rm -rf "$STAGE"

TAR_SHA=$(sha256sum "$OUT/MLV2.TAR" | cut -d' ' -f1)

# 5. Pin MLV2.TAR SHA-256 into boot_pinned.sh and write manifest.json
python3 - "$SCRIPT_DIR/sd_boot_a7c203_fsys.sh" "$OUT/boot_pinned.sh" "$TAR_SHA" "$OUT" <<'PY'
import hashlib, json, sys
from pathlib import Path

src = Path(sys.argv[1]).read_text(encoding="ascii")
head, sep, body = src.partition("\nset -eu\n")
assert sep, "missing set -eu"
out_boot = Path(sys.argv[2])
out_boot.write_text(f"{head}\nset -- {sys.argv[3]}{sep}{body}", encoding="ascii", newline="\n")

out_dir = Path(sys.argv[4])
manifest = {"target": "ilce_7c_203", "files": {}}
for key, name in (
    ("hook", "mlv2_sd_boot_hook.so"),
    ("boot", "boot_pinned.sh"),
    ("tar", "MLV2.TAR"),
    ("exec_jit", "exec_stage_libjit.so"),
):
    data = (out_dir / name).read_bytes()
    manifest["files"][key] = {
        "name": name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
(out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(json.dumps(manifest, indent=2))
PY
sh -n "$OUT/boot_pinned.sh"
