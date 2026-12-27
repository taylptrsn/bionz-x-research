#!/bin/bash
# Build FilmPost for the packaged 8.2.5.7 retail body on macOS (Homebrew llvm@22 clang + lld@22).
# Same sources, checks, link script and pack_mod_v2 arguments as build_wsl.sh for the same target,
# for hosts without the WSL arm-linux-gnueabi toolchain (qualified in
# docs/evidence/notes/ilce6400-fw200-8257-macos-patch-notes.md, section 3.1; E9255).
#
# Usage:
#   bash mods/film_sims/film_post_mod/build_macos.sh [out_dir] \
#       [--target ilce_6400|ilce_6400_8257|ilce_6400_8257_qemu] [--auto-on]
#
# --auto-on sets SMOD_V2_FLAG_AUTO_ON (flags 0x2C) so MLV2 enables the mod on its rescan without a
# MENU -> Mods -> ON step (headless QEMU runs, E9259). The output is written only under out_dir
# (default artifacts/mods/<target>/film_post_macos); the tracked FilmPost*.mod files stay owned by
# build_wsl.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
cd "$REPO_ROOT"

TARGET="ilce_6400_8257"
OUT_DIR_ARG=""
AUTO_ON=0
FOLLOW_FILMSIM=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --target) TARGET="${2:?missing value for --target}"; shift 2 ;;
        --target=*) TARGET="${1#--target=}"; shift ;;
        --auto-on) AUTO_ON=1; shift ;;
        --follow-filmsim) FOLLOW_FILMSIM=1; shift ;;
        -h|--help)
            echo "Usage: $0 [out_dir] [--target ilce_6400|ilce_6400_8257|ilce_6400_8257_qemu] [--auto-on] [--follow-filmsim]"
            echo ""
            echo "  --follow-filmsim  QUALIFICATION/TEST VARIANT: compile the consumer in"
            echo "                    Follow FilmSim mode (-DFP_FOLLOW_FILMSIM=1 plus the explicit"
            echo "                    stock-producer acknowledgement). The default build is Manual."
            exit 0 ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
        *)
            if [[ -n "$OUT_DIR_ARG" ]]; then echo "Unexpected argument: $1" >&2; exit 2; fi
            OUT_DIR_ARG="$1"; shift ;;
    esac
done

case "$TARGET" in
    ilce_6400)
        HOOK_SPEC="0x079d0a1a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079d099c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        TARGET_CFLAGS=()
        MOD_NAME="FilmPost"
        ;;
    ilce_6400_8257)
        # Updater libmpr.so 40a86215...: the ilce_6400 prologue pair + 0xF480 (E0802).
        HOOK_SPEC="0x079dfe9a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079dfe1c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        TARGET_CFLAGS=(-DTARGET_A6400_8257=1)
        MOD_NAME="FilmPost_ilce6400_8257"
        ;;
    ilce_6400_8257_qemu)
        # Diagnostic probe-control variant (see build_wsl.sh): the norandmaps libmpr base.
        HOOK_SPEC="0x0759be9a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x0759be1c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        TARGET_CFLAGS=(-DTARGET_A6400_8257=1 -DTARGET_A6400_8257_QEMU=1)
        MOD_NAME="FilmPost_ilce6400_8257_qemu"
        ;;
    ilce_7c_203)
        # ILCE-7C Ver.2.03 libmpr.so (1ea528de..., ref base 0x07144000).
        HOOK_SPEC="0x079e99f4:b0b582b000af044608467960:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079e9974:b0b50c46054600af03c9a269:fp_hook_encode_still"
        TARGET_CFLAGS=(-DTARGET_ILCE7C_203=1)
        MOD_NAME="FilmPost_ilce7c_203"
        ;;
    ilce_7m3|ilce_7m3_404)
        # ILCE-7M3 Ver.4.04 libmpr.so (16b0260a..., ref base 0x075EF000).
        HOOK_SPEC="0x07e4dd3a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x07e4dcbc:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce7m3.txt"
        TARGET_CFLAGS=(-DTARGET_ILCE7M3_404=1 -mfpu=vfpv3-d16)
        MOD_NAME="FilmPost_ilce7m3_404"
        ;;
    ilce_7rm4a|ilce_7rm4a_113)
        # ILCE-7RM4A Ver.1.13 libmpr.so (ref base 0x078B9000).
        HOOK_SPEC="0x08156796:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x08156718:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce7rm4a.txt"
        TARGET_CFLAGS=(-DTARGET_ILCE7RM4A_113=1 -mfpu=vfpv3-d16)
        MOD_NAME="FilmPost_ilce7rm4a_113"
        ;;
    universal)
        # TARGET_UNIVERSAL patches fp_orig_ws_w2 per target (0x60794608 for ilce_7c_203, 0x603a4608 otherwise).
        TARGET_CFLAGS=(-DTARGET_UNIVERSAL=1 -DFP_RUNTIME_MODE=1 -mfpu=vfpv3-d16)
        MOD_NAME="FilmPost"
        ;;
    *)
        echo "Unsupported target '$TARGET' (expected ilce_6400, ilce_6400_8257, ilce_6400_8257_qemu, ilce_7c_203, ilce_7m3_404, ilce_7rm4a, or universal)" >&2
        exit 2 ;;
esac
RELOC_LAYOUT="${RELOC_LAYOUT:-$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt}"

if [[ "$FOLLOW_FILMSIM" -eq 1 ]]; then
    # Follow FilmSim is a qualification build until the picker payload carries a per-recipe cfg;
    # the acknowledgement define is what keeps a production build from following the shipped
    # default {4,0,0,0} record silently (see film_post_mod.c).
    TARGET_CFLAGS+=(-DFP_FOLLOW_FILMSIM=1 -DFP_FOLLOW_ACK_STOCK_PRODUCER=1)
    MOD_NAME="${MOD_NAME}_follow"
    MODE_DEFAULT=0
elif [[ "$TARGET" == "universal" ]]; then
    MODE_DEFAULT=0
else
    MODE_DEFAULT=1
fi

if [[ -n "$OUT_DIR_ARG" ]]; then
    if [[ "$OUT_DIR_ARG" = /* ]]; then OUT="$OUT_DIR_ARG"; else OUT="$REPO_ROOT/$OUT_DIR_ARG"; fi
else
    OUT="$REPO_ROOT/artifacts/mods/$TARGET/film_post_macos"
fi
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
command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }

# -mno-movt: the guest's Thumb-2 patch layout forbids MOVW/MOVT literal pairs.
CFLAGS=(
    --target=thumbv7-linux-gnueabi
    -mthumb -mcpu=cortex-a5 -mfpu=vfpv4-d16 -mfloat-abi=softfp -mno-movt -mno-unaligned-access
    -Os -ffreestanding -fno-builtin -nostdlib
    -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector
    -fomit-frame-pointer -fpie -fvisibility=hidden
    -Wall -Wextra -Werror
    ${TARGET_CFLAGS[@]+"${TARGET_CFLAGS[@]}"}
)

echo "[1/4] Compiling $TARGET with $("$CC" --version | head -1)"
"$CC" "${CFLAGS[@]}" -c "$SCRIPT_DIR/film_post_mod.c" -o "$OUT/film_post_mod.o"
"$CC" "${CFLAGS[@]}" -c "$SCRIPT_DIR/film_post_trampoline.S" -o "$OUT/film_post_trampoline.o"

echo "[2/4] Forbidden reloc / helper / NEON checks"
"$READELF" -r "$OUT/film_post_mod.o" "$OUT/film_post_trampoline.o" > "$OUT/objects.relocs"
if grep -qE "R_ARM_(GOT|ABS32)" "$OUT/objects.relocs"; then
    echo "ERROR: forbidden GOT/ABS32 relocation" >&2
    grep -E "R_ARM_(GOT|ABS32)" "$OUT/objects.relocs" >&2
    exit 1
fi
"$OBJDUMP" -d "$OUT/film_post_mod.o" "$OUT/film_post_trampoline.o" > "$OUT/objects.disasm"
if grep -E "bl[[:space:]].*<(memcpy|memset|memmove|__aeabi_.*)>" "$OUT/objects.disasm" >&2; then
    echo "ERROR: forbidden libc or __aeabi_* helper call" >&2
    exit 1
fi
if grep -iE '\b(vdup|vqmov|vshl|vshr|vld[1-4]|vst[1-4]|vmull|vmlal|vpadd|vext|vtbl|vzip|vuzp|vtrn|q[0-9]+)\b' "$OUT/objects.disasm" >&2; then
    echo "ERROR: NEON instruction or Q register (Cortex-A5 has no NEON)" >&2
    exit 1
fi

echo "[3/4] Linking with ld.lld -T mod_v2.ld -e fp_on"
"$LD" -T "$REPO_ROOT/tools/native_camera/mlv2/mod_v2.ld" -e fp_on \
    "$OUT/film_post_mod.o" "$OUT/film_post_trampoline.o" -o "$OUT/film_post.elf"
"$READELF" -r "$OUT/film_post.elf" > "$OUT/film_post.relocs"
if grep -qE "R_ARM_(RELATIVE|GLOB_DAT|JUMP_SLOT|ABS32)" "$OUT/film_post.relocs"; then
    echo "ERROR: dynamic or non-PC-relative relocation in the linked ELF" >&2
    exit 1
fi
"$OBJDUMP" -d "$OUT/film_post.elf" > "$OUT/film_post.disasm"
"$READELF" -S -s "$OUT/film_post.elf" > "$OUT/film_post.readelf.txt"

PACK_EXTRA=()
if [[ "$AUTO_ON" -eq 1 ]]; then
    PACK_EXTRA=(--auto-on)
    MOD_NAME="${MOD_NAME}_auto"
fi

if [[ "$TARGET" == "universal" ]]; then
    cat > "$OUT/targets.json" <<'EOF'
{
  "targets": [
    {
      "name": "ilce_6400",
      "oril_b8": "0x644F1000",
      "oril_bc": "0x000D0798",
      "hooks": [
        {"lib": "libmpr.so", "offset": "0x0088CA1A", "orig_hex": "b0b582b000af044608463a60", "handler_sym": "fp_hook_write_still"},
        {"lib": "libmpr.so", "offset": "0x0088C99C", "orig_hex": "b0b50c46054600af03c9a269", "handler_sym": "fp_hook_encode_still"}
      ],
      "word_patches": [
        {"symbol": "fp_resume_write_still", "lib": "libmpr.so", "value": "0x0088CA27"},
        {"symbol": "fp_resume_encode_still", "lib": "libmpr.so", "value": "0x0088C9A9"},
        {"symbol": "fp_orig_ws_w2", "lib": "", "value": "0x603a4608"}
      ]
    },
    {
      "name": "ilce_6400_8257",
      "oril_b8": "0x644D3380",
      "oril_bc": "0x000CEE64",
      "hooks": [
        {"lib": "libmpr.so", "offset": "0x0089BE9A", "orig_hex": "b0b582b000af044608463a60", "handler_sym": "fp_hook_write_still"},
        {"lib": "libmpr.so", "offset": "0x0089BE1C", "orig_hex": "b0b50c46054600af03c9a269", "handler_sym": "fp_hook_encode_still"}
      ],
      "word_patches": [
        {"symbol": "fp_resume_write_still", "lib": "libmpr.so", "value": "0x0089BEA7"},
        {"symbol": "fp_resume_encode_still", "lib": "libmpr.so", "value": "0x0089BE29"},
        {"symbol": "fp_orig_ws_w2", "lib": "", "value": "0x603a4608"}
      ]
    },
    {
      "name": "ilce_6400a",
      "oril_b8": "0x644F5B80",
      "oril_bc": "0x000D079C",
      "hooks": [
        {"lib": "libmpr.so", "offset": "0x00871BE6", "orig_hex": "b0b582b000af044608463a60", "handler_sym": "fp_hook_write_still"},
        {"lib": "libmpr.so", "offset": "0x00871B68", "orig_hex": "b0b50c46054600af03c9a269", "handler_sym": "fp_hook_encode_still"}
      ],
      "word_patches": [
        {"symbol": "fp_resume_write_still", "lib": "libmpr.so", "value": "0x00871BF3"},
        {"symbol": "fp_resume_encode_still", "lib": "libmpr.so", "value": "0x00871B75"},
        {"symbol": "fp_orig_ws_w2", "lib": "", "value": "0x603a4608"}
      ]
    },
    {
      "name": "ilce_7m3_404",
      "oril_b8": "0x64696C80",
      "oril_bc": "0x000BCC34",
      "hooks": [
        {"lib": "libmpr.so", "offset": "0x0085ED3A", "orig_hex": "b0b582b000af044608463a60", "handler_sym": "fp_hook_write_still"},
        {"lib": "libmpr.so", "offset": "0x0085ECBC", "orig_hex": "b0b50c46054600af03c9a269", "handler_sym": "fp_hook_encode_still"}
      ],
      "word_patches": [
        {"symbol": "fp_resume_write_still", "lib": "libmpr.so", "value": "0x0085ED47"},
        {"symbol": "fp_resume_encode_still", "lib": "libmpr.so", "value": "0x0085ECC9"},
        {"symbol": "fp_orig_ws_w2", "lib": "", "value": "0x603a4608"}
      ]
    },
    {
      "name": "ilce_7c_203",
      "oril_b8": "0x64588400",
      "oril_bc": "0x000CA5C4",
      "hooks": [
        {"lib": "libmpr.so", "offset": "0x008A59F4", "orig_hex": "b0b582b000af044608467960", "handler_sym": "fp_hook_write_still"},
        {"lib": "libmpr.so", "offset": "0x0089ED48", "orig_hex": "80b500afbde8804001f052bd", "handler_sym": "fp_hook_make_write_still"}
      ],
      "word_patches": [
        {"symbol": "fp_resume_write_still", "lib": "libmpr.so", "value": "0x008A5A01"},
        {"symbol": "fp_resume_make_write_still", "lib": "libmpr.so", "value": "0x008A07F9"},
        {"symbol": "fp_orig_ws_w2", "lib": "", "value": "0x60794608"}
      ]
    }
  ]
}
EOF
    echo "[4/4] Packing $MOD_NAME.mod (SMOD v2 + SMNU + TGT1)"
    python3 -m tools.research.pack_mod_v2 \
        --elf "$OUT/film_post.elf" \
        --name "Film Post" \
        --on fp_on --off fp_off --bss 69632 \
        --targets-json "$OUT/targets.json" \
        --data-symbol fp_rodata_blob \
        --submenu-bss-off 4 --submenu-cfg fp_cfg \
        --submenu-item "Halation:4:35mm|35mm No Remjet|16mm|8mm No Remjet|Off (Default)" \
        --submenu-item "Halation Mix:0:100%|75%|50%|125%" \
        --submenu-item "Film Grain:0:35mm ISO 250|35mm ISO 500|16mm ISO 250|8mm ISO 500|Off" \
        --submenu-item "JPEG Quality:0:High (92)|Very High (96)|Medium (85)|Diag: Probe Only|Diag: No Write" \
        --submenu-item "Mode:${MODE_DEFAULT}:Follow FilmSim|Manual|Off (Bypass)" \
        ${PACK_EXTRA[@]+"${PACK_EXTRA[@]}"} \
        --out "$OUT/$MOD_NAME.mod"
else
    echo "[4/4] Packing $MOD_NAME.mod (SMOD v2 + SMNU + RLC1)"
    python3 -m tools.research.pack_mod_v2 \
        --elf "$OUT/film_post.elf" \
        --name "Film Post" \
        --on fp_on --off fp_off --bss 69632 \
        --hook "$HOOK_SPEC" \
        --hook "$HOOK_ENC_SPEC" \
        --reloc-layout "$RELOC_LAYOUT" \
        --data-symbol fp_rodata_blob \
        --submenu-bss-off 4 --submenu-cfg fp_cfg \
        --submenu-item "Halation:4:35mm|35mm No Remjet|16mm|8mm No Remjet|Off (Default)" \
        --submenu-item "Halation Mix:0:100%|75%|50%|125%" \
        --submenu-item "Film Grain:0:35mm ISO 250|35mm ISO 500|16mm ISO 250|8mm ISO 500|Off" \
        --submenu-item "JPEG Quality:0:High (92)|Very High (96)|Medium (85)|Diag: Probe Only|Diag: No Write" \
        --submenu-item "Mode:${MODE_DEFAULT}:Follow FilmSim|Manual|Off (Bypass)" \
        ${PACK_EXTRA[@]+"${PACK_EXTRA[@]}"} \
        --out "$OUT/$MOD_NAME.mod"
fi
ls -l "$OUT/$MOD_NAME.mod"
shasum -a 256 "$OUT/$MOD_NAME.mod"
