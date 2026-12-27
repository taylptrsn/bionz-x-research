#!/usr/bin/env bash
set -euo pipefail

# Build FilmPost.mod (SMOD v2 + SMNU + RLC1) inside WSL for a Sony BIONZ X target.
#
# Usage:
#   bash mods/film_sims/film_post_mod/build_wsl.sh [out_dir] [--target ilce_6400|ilce_6400a|ilce_6400_8257|ilce_6400_8257_qemu|ilce_7c_203|ilce_7m3_404|ilce_7rm4a]
# Without the WSL arm-linux-gnueabi toolchain (macOS), build_macos.sh produces the same ilce_6400_8257 /
# ilce_6400_8257_qemu mods with Homebrew llvm@22 + lld@22 (same sources and pack arguments; a clang build,
# so not byte-identical to this gcc build; reproducible against its own earlier builds, E9277).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

TARGET="ilce_6400"
OUT_DIR_ARG=""
FOLLOW_FILMSIM=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --target)
            TARGET="${2:?missing value for --target}"
            shift 2
            ;;
        --target=*)
            TARGET="${1#--target=}"
            shift
            ;;
        --follow-filmsim)
            FOLLOW_FILMSIM=1
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [out_dir] [--target ilce_6400|ilce_6400a|ilce_6400_8257|ilce_6400_8257_qemu|ilce_7c_203|ilce_7m3_404|ilce_7rm4a] [--follow-filmsim]"
            exit 0
            ;;
        *)
            if [[ -z "$OUT_DIR_ARG" ]]; then
                OUT_DIR_ARG="$1"
                shift
            else
                echo "Unexpected argument: $1" >&2
                exit 2
            fi
            ;;
    esac
done

case "$TARGET" in
    ilce_6400)
        HOOK_SPEC="0x079d0a1a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079d099c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt"
        TARGET_CFLAGS=""
        FINAL_COPY="$SCRIPT_DIR/FilmPost.mod"
        ;;
    ilce_6400a)
        HOOK_SPEC="0x07e3fbe6:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x07e3fb68:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400a.txt"
        TARGET_CFLAGS="-DTARGET_ILCE6400A=1"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce6400a.mod"
        ;;
    ilce_6400_8257)
        # Retail 2.00 updater libmpr.so (40a86215…). The updater file carries the same
        # WriteStill/EncodeStill prologues as the captured 8.2.6.0 library, 0xF480 higher
        # (E0756/E0757: 0x89BE9A / 0x89BE1C under the reference layout base 0x07144000), so
        # both hook VAs are the ilce_6400 pair shifted by +0xF480.
        HOOK_SPEC="0x079dfe9a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079dfe1c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt"
        TARGET_CFLAGS="-DTARGET_A6400_8257=1"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce6400_8257.mod"
        ;;
    ilce_6400_8257_qemu)
        # DIAGNOSTIC / PROBE-CONTROL VARIANT (E9258), not the BM-4.2 enablement fix.
        # The packaged QEMU capture boot under `norandmaps` fixes libmpr.so at
        # 0x06D00000-0x07900000 r-xp (0xC00000), so the updater-file prologues at file
        # offsets 0x89BE9A / 0x89BE1C express as VAs 0x0759BE9A / 0x0759BE1C instead of the
        # E0756 reference base 0x07144000. The words are 0x444000 below the camera-layout
        # pair (0x07144000 - 0x06D00000 = 0x444000), which is what makes them the right
        # probe addresses for that boot and the wrong loaded-AON target: the RLC1 entry still
        # references 0x07144000, so a loader that slides by (actual - reference) would move
        # these words off the prologues. Use this mod as a prologue/trace control only.
        # The enablement fix is AUTO_ON on the existing camera-layout mod (E9258 review).
        HOOK_SPEC="0x0759be9a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x0759be1c:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt"
        TARGET_CFLAGS="-DTARGET_A6400_8257=1 -DTARGET_A6400_8257_QEMU=1"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce6400_8257_qemu.mod"
        ;;
    ilce_7c_203)
        # ILCE-7C Ver.2.03 libmpr.so (1ea528de..., ref base 0x07144000): WriteStill +0x8A59F4,
        # EncodeStill +0x8A5974 (note `79 60` / `03 c9 a2 69` vs 6400 `3a 60`).
        HOOK_SPEC="0x079e99f4:b0b582b000af044608467960:fp_hook_write_still"
        HOOK_ENC_SPEC="0x079e9974:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt"
        TARGET_CFLAGS="-DTARGET_ILCE7C_203=1"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce7c_203.mod"
        ;;
    ilce_7m3|ilce_7m3_404)
        # ILCE-7M3 Ver.4.04 libmpr.so (16b0260a..., ref base 0x075EF000 in reference_layout_ilce7m3.txt).
        HOOK_SPEC="0x07e4dd3a:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x07e4dcbc:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce7m3.txt"
        TARGET_CFLAGS="-DTARGET_ILCE7M3_404=1 -mfpu=vfpv3-d16"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce7m3_404.mod"
        ;;
    universal)
        TARGET_CFLAGS="-DTARGET_UNIVERSAL=1 -DFP_RUNTIME_MODE=1 -mfpu=vfpv3-d16"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce6400.txt"
        FINAL_COPY="$SCRIPT_DIR/FilmPost.mod"
        ;;
    ilce_7rm4a|ilce_7rm4a_113)
        # ILCE-7RM4A Ver.1.13 libmpr.so (ref base 0x078B9000 in reference_layout_ilce7rm4a.txt):
        # WriteStill +0x89D796, EncodeStill +0x89D718 (both unique; same prologues as the 6400).
        HOOK_SPEC="0x08156796:b0b582b000af044608463a60:fp_hook_write_still"
        HOOK_ENC_SPEC="0x08156718:b0b50c46054600af03c9a269:fp_hook_encode_still"
        RELOC_LAYOUT="$REPO_ROOT/tools/native_camera/mlv2/reference_layout_ilce7rm4a.txt"
        TARGET_CFLAGS="-DTARGET_ILCE7RM4A_113=1"
        FINAL_COPY="$SCRIPT_DIR/FilmPost_ilce7rm4a_113.mod"
        ;;
    *)
        echo "Unsupported target '$TARGET' (expected ilce_6400, ilce_6400a, ilce_6400_8257, ilce_6400_8257_qemu, ilce_7c_203, ilce_7m3_404 or ilce_7rm4a)" >&2
        exit 2
        ;;
esac

if [[ -n "$OUT_DIR_ARG" ]]; then
    if [[ "$OUT_DIR_ARG" = /* ]]; then
        OUT_DIR="$OUT_DIR_ARG"
    else
        OUT_DIR="$REPO_ROOT/$OUT_DIR_ARG"
    fi
else
    OUT_DIR="$REPO_ROOT/artifacts/mods/$TARGET/film_post"
fi

mkdir -p "$OUT_DIR"
mkdir -p "$(dirname "$FINAL_COPY")"

for tool in arm-linux-gnueabi-gcc arm-linux-gnueabi-ld arm-linux-gnueabi-objdump arm-linux-gnueabi-readelf python3; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "Missing required tool: $tool" >&2
        exit 1
    }
done

echo "[1/5] Generating LUT header for $TARGET..."
python3 "$SCRIPT_DIR/make_luts.py"

CFLAGS=(
    -mthumb
    -mcpu=cortex-a5
    -mno-unaligned-access
    -mfpu=vfpv3-d16
    -mfloat-abi=softfp
    -O2
    -fno-tree-vectorize
    -ffreestanding
    -fno-builtin
    -nostdlib
    -nostartfiles
    -fno-stack-protector
    -fomit-frame-pointer
    -Wall
    -Wextra
    -Werror
    -fpie
    -fvisibility=hidden
)

if [[ -n "$TARGET_CFLAGS" ]]; then
    CFLAGS+=("$TARGET_CFLAGS")
fi

if [[ "$FOLLOW_FILMSIM" -eq 1 ]]; then
    # Qualification build only: the Live Picker payload has no per-recipe cfg yet, so Follow has to
    # be asked for explicitly (see film_post_mod.c). Never overwrite the tracked artifact.
    CFLAGS+=(-DFP_FOLLOW_FILMSIM=1 -DFP_FOLLOW_ACK_STOCK_PRODUCER=1)
    FINAL_COPY="$OUT_DIR/FilmPost_follow.mod"
fi

echo "[2/5] Compiling Thumb-2 objects..."
arm-linux-gnueabi-gcc "${CFLAGS[@]}" -c "$SCRIPT_DIR/film_post_mod.c" -o "$OUT_DIR/film_post_mod.o"
arm-linux-gnueabi-gcc "${CFLAGS[@]}" -c "$SCRIPT_DIR/film_post_trampoline.S" -o "$OUT_DIR/film_post_trampoline.o"

echo "[3/5] Checking objects for forbidden relocs, helpers, and NEON..."
if arm-linux-gnueabi-readelf -r "$OUT_DIR/film_post_mod.o" "$OUT_DIR/film_post_trampoline.o" | grep -qE "R_ARM_(GOT|ABS32)"; then
    echo "ERROR: Forbidden GOT or ABS32 relocation detected!" >&2
    arm-linux-gnueabi-readelf -r "$OUT_DIR/film_post_mod.o" "$OUT_DIR/film_post_trampoline.o" >&2
    exit 1
fi

DISASM_TMP="$OUT_DIR/objects.disasm"
arm-linux-gnueabi-objdump -d "$OUT_DIR/film_post_mod.o" "$OUT_DIR/film_post_trampoline.o" > "$DISASM_TMP"

if grep -E "bl[[:space:]].*<(memcpy|memset|memmove|__aeabi_.*)>" "$DISASM_TMP" >&2; then
    echo "ERROR: Forbidden libc or __aeabi_* helper call emitted!" >&2
    exit 1
fi

# Check that no Advanced SIMD / NEON mnemonic or qN register is emitted in disassembly
if grep -iE '\b(vdup|vqmov|vshl|vshr|vld[1-4]|vst[1-4]|vmull|vmlal|vpadd|vext|vtbl|vzip|vuzp|vtrn|q[0-9]+)\b' "$DISASM_TMP" >&2; then
    echo "ERROR: Forbidden NEON instruction or Q-register detected (Cortex-A5 has no NEON)!" >&2
    exit 1
fi

echo "[4/5] Linking freestanding ELF at base 0..."
arm-linux-gnueabi-ld \
    -T "$REPO_ROOT/tools/native_camera/mlv2/mod_v2.ld" \
    -e fp_on \
    "$OUT_DIR/film_post_mod.o" \
    "$OUT_DIR/film_post_trampoline.o" \
    -o "$OUT_DIR/film_post.elf"

if arm-linux-gnueabi-readelf -r "$OUT_DIR/film_post.elf" | grep -qE "R_ARM_(RELATIVE|GLOB_DAT|JUMP_SLOT|ABS32)"; then
    echo "ERROR: Dynamic or non-PC-relative relocations remain in linked ELF!" >&2
    arm-linux-gnueabi-readelf -r "$OUT_DIR/film_post.elf" >&2
    exit 1
fi

arm-linux-gnueabi-objdump -d "$OUT_DIR/film_post.elf" > "$OUT_DIR/film_post.disasm"
arm-linux-gnueabi-readelf -S -s "$OUT_DIR/film_post.elf" > "$OUT_DIR/film_post.readelf.txt"

cd "$REPO_ROOT"
if [[ "$TARGET" == "universal" ]]; then
    echo "[5/5] Packing FilmPost.mod (SMOD v2 + SMNU + TGT1)..."
    cat > "$OUT_DIR/targets.json" <<'EOF'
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
    python3 -m tools.research.pack_mod_v2         --elf "$OUT_DIR/film_post.elf"         --name "Film Post"         --on fp_on         --off fp_off         --bss 69632         --targets-json "$OUT_DIR/targets.json"         --data-symbol fp_rodata_blob         --submenu-bss-off 4         --submenu-cfg fp_cfg         --submenu-item "Halation:4:35mm|35mm No Remjet|16mm|8mm No Remjet|Off (Default)"         --submenu-item "Halation Mix:0:100%|75%|50%|125%"         --submenu-item "Film Grain:0:35mm ISO 250|35mm ISO 500|16mm ISO 250|8mm ISO 500|Off"         --submenu-item "JPEG Quality:0:High (92)|Very High (96)|Medium (85)|Diag: Probe Only|Diag: No Write"         --submenu-item "Mode:0:Follow FilmSim|Manual|Off (Bypass)"         --out "$OUT_DIR/FilmPost.mod"
else
    echo "[5/5] Packing FilmPost.mod (SMOD v2 + SMNU + RLC1)..."
    python3 -m tools.research.pack_mod_v2         --elf "$OUT_DIR/film_post.elf"         --name "Film Post"         --on fp_on         --off fp_off         --bss 69632         --hook "$HOOK_SPEC"         --hook "$HOOK_ENC_SPEC"         --reloc-layout "$RELOC_LAYOUT"         --data-symbol fp_rodata_blob         --submenu-bss-off 4         --submenu-cfg fp_cfg         --submenu-item "Halation:4:35mm|35mm No Remjet|16mm|8mm No Remjet|Off (Default)"         --submenu-item "Halation Mix:0:100%|75%|50%|125%"         --submenu-item "Film Grain:0:35mm ISO 250|35mm ISO 500|16mm ISO 250|8mm ISO 500|Off"         --submenu-item "JPEG Quality:0:High (92)|Very High (96)|Medium (85)|Diag: Probe Only|Diag: No Write"         --out "$OUT_DIR/FilmPost.mod"
fi

cp "$OUT_DIR/FilmPost.mod" "$FINAL_COPY"
echo "Done ($TARGET): $OUT_DIR/FilmPost.mod ($(wc -c < "$OUT_DIR/FilmPost.mod") bytes) -> $FINAL_COPY"
