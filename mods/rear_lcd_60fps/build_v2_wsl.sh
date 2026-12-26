#!/bin/bash
# Build RearLcd60fps as a relocatable or TGT1 universal SMOD v2 mod for Mod Loader v2.
# Usage: build_v2_wsl.sh OUTPUT_DIR [--target universal|ilce_6400|ilce_6400a|ilce_7c_203|ilce_7m3|ilce_7rm4a|ilce_6100]
set -euo pipefail
cd "$(dirname "$0")/../.."
if ! command -v arm-linux-gnueabi-gcc >/dev/null 2>&1 && [[ -d "$HOME/a6400-rea-tools/arm-gcc-15.2.0-prepush/bin" ]]; then
  export PATH="$HOME/a6400-rea-tools/arm-gcc-15.2.0-prepush/bin:$PATH"
fi
OUT=$1
shift
TARGET="${MOD_TARGET:-ilce_6400}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --target=*) TARGET="${1#*=}"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$OUT"
DIR=mods/rear_lcd_60fps
BSS=32
[[ "$TARGET" == "ilce_7m3" || "$TARGET" == "ilce_7c_203" || "$TARGET" == "a7c_203" || "$TARGET" == "universal" ]] && BSS=36
common=(-mthumb -mcpu=cortex-a5 -mno-unaligned-access -mfpu=vfpv3-d16 -mfloat-abi=softfp -Os
        -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector -fomit-frame-pointer
        -fno-tree-vectorize -fno-unwind-tables -fno-asynchronous-unwind-tables
        -Wall -Wextra -Werror -fpie -fvisibility=hidden)
if [[ -d /usr/arm-linux-gnueabi/bin ]]; then
  common+=(-B/usr/arm-linux-gnueabi/bin)
fi

target_defs=()
if [[ "$TARGET" == "universal" ]]; then
  target_defs=(-DRLCD_UNIVERSAL=1)
elif [[ "$TARGET" == "ilce_6400a" ]]; then
  target_defs=(-DTARGET_ILCE6400A=1)
  HOOK_TARGET=0x0405c204
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce6400a.txt
elif [[ "$TARGET" == "ilce_6400" ]]; then
  HOOK_TARGET=0x0401f204
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce6400.txt
elif [[ "$TARGET" == "ilce_7m3" ]]; then
  target_defs=(-DTARGET_ILCE7M3=1)
  HOOK_TARGET=0x040b5204
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce7m3.txt
elif [[ "$TARGET" == "ilce_7c_203" || "$TARGET" == "a7c_203" ]]; then
  target_defs=(-DTARGET_A7C_203=1)
  HOOK_TARGET=0x040b5204
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce7c_203.txt
elif [[ "$TARGET" == "ilce_7rm4a" ]]; then
  target_defs=(-DTARGET_ILCE7RM4A=1)
  HOOK_TARGET=0x04031204
  LAYOUT=tools/native_camera/mlv2/reference_layout_ilce7rm4a.txt
elif [[ "$TARGET" == "ilce_6100" || "$TARGET" == "a6100" ]]; then
  target_defs=(-DTARGET_A6100=1)
  HOOK_TARGET=0x0401f204
  LAYOUT=tools/native_camera/mlv2/reference_layout_a6100.txt
else
  echo "Unsupported target: $TARGET" >&2
  exit 2
fi

arm-linux-gnueabi-gcc "${common[@]}" "${target_defs[@]}" -c "$DIR/rear_lcd_60fps.c" -o "$OUT/rear_lcd_60fps.o"
arm-linux-gnueabi-gcc "${common[@]}" "${target_defs[@]}" -c "$DIR/rear_lcd_60fps_trampoline.S" -o "$OUT/rear_lcd_60fps_tramp.o"

for o in "$OUT/rear_lcd_60fps.o" "$OUT/rear_lcd_60fps_tramp.o"; do
  if arm-linux-gnueabi-readelf -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
    echo "$o has absolute or GOT relocations; it would not be position-independent" >&2
    exit 1
  fi
done

arm-linux-gnueabi-ld --build-id=none -T tools/native_camera/mlv2/mod_v2.ld \
  "$OUT/rear_lcd_60fps.o" "$OUT/rear_lcd_60fps_tramp.o" -o "$OUT/rear_lcd_60fps.elf"

if arm-linux-gnueabi-objdump -d "$OUT/rear_lcd_60fps.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*)>"; then
  echo "unexpected runtime helper in rear_lcd_60fps.elf" >&2
  exit 1
fi

arm-linux-gnueabi-objdump -d "$OUT/rear_lcd_60fps.elf" > "$OUT/rear_lcd_60fps.dis"
arm-linux-gnueabi-nm -n "$OUT/rear_lcd_60fps.elf" > "$OUT/rear_lcd_60fps.sym"

if [[ "$TARGET" == "universal" ]]; then
  python3 - "$OUT/targets.json" <<'PYEOF'
import json, sys
from pathlib import Path

def bases(fname):
    libs = {}
    for line in Path("tools/native_camera/mlv2", fname).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[5].startswith("/"):
            n = parts[5].rsplit("/", 1)[-1]
            lo = int(parts[0].split("-")[0], 16)
            libs[n] = min(libs.get(n, lo), lo)
    return libs

ORIG = "80b584b002af07f108034ff0ff32"
SPECS = [
    ("reference_layout_ilce6400.txt",   0x644F1000, 0x000D0798, 0x15890fe1, 0x159e9e21, 0x159e89a1),
    ("reference_layout_ilce6400.txt",   0x644D3380, 0x000CEE64, 0, 0, 0),
    ("reference_layout_ilce6400a.txt",  0x644F5B80, 0x000D079C, 0x131f3a0d, 0x1334de61, 0x1334c9e1),
    ("reference_layout_ilce7c_203.txt", 0x64588400, 0x000CA5C4, 0x15a3028f, 0x15a59f71, 0x15a1d665),
    ("reference_layout_ilce7m3.txt",    0x64696C80, 0x000BCC34, 0, 0, 0),
    ("reference_layout_ilce7rm4a.txt",  0x645B1A00, 0x000C8B1C, 0x1437ebf1, 0x14399d75, 0x14480ab9),
]

targets = []
for lfile, ob8, obc, g_mount, g_panel, s_fps in SPECS:
    b = bases(lfile)
    vu = b["viewUnified2.so"]
    wps = [{"symbol": "rlcd_resume_word", "lib": "libbackup.so", "value": 0x1213}]
    if g_mount:
        wps += [
            {"symbol": "rlcd_get_mount_word", "lib": "viewUnified2.so", "value": g_mount - vu},
            {"symbol": "rlcd_get_panel_word", "lib": "viewUnified2.so", "value": g_panel - vu},
            {"symbol": "rlcd_set_fps_word",   "lib": "viewUnified2.so", "value": s_fps - vu},
        ]
    else:
        wps += [
            {"symbol": "rlcd_get_mount_word", "lib": "", "value": 0},
            {"symbol": "rlcd_get_panel_word", "lib": "", "value": 0},
            {"symbol": "rlcd_set_fps_word",   "lib": "", "value": 0},
        ]
    targets.append({
        "oril_b8": ob8,
        "oril_bc": obc,
        "hooks": [{"lib": "libbackup.so", "offset": 0x1204, "orig_hex": ORIG, "handler_sym": "rlcd_hook_backup_read"}],
        "word_patches": wps,
    })
Path(sys.argv[1]).write_text(json.dumps({"targets": targets}, indent=2) + "\n")
PYEOF
  python3 -m tools.research.pack_mod_v2 \
    --elf "$OUT/rear_lcd_60fps.elf" \
    --name "Rear LCD 60fps" \
    --on rlcd_on \
    --off rlcd_off \
    --bss "$BSS" \
    --targets-json "$OUT/targets.json" \
    --out "$OUT/RearLcd60fps.mod" | tee "$OUT/pack.json"
  exit 0
fi

python3 -m tools.research.pack_mod_v2 \
  --elf "$OUT/rear_lcd_60fps.elf" \
  --name "Rear LCD 60fps" \
  --on rlcd_on \
  --off rlcd_off \
  --bss "$BSS" \
  --hook "${HOOK_TARGET}:80b584b002af07f108034ff0ff32:rlcd_hook_backup_read" \
  --reloc-layout "$LAYOUT" \
  --out "$OUT/RearLcd60fps.mod" | tee "$OUT/pack.json"
